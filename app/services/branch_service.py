"""Şube ve marka profili CRUD, pasife alma ve toplu üretim öncesi doğrulama servisi."""

from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

from app.config import BASE_DIR
from app.db.models import BranchAccount, BranchAccountCreate, slugify_tr

_HEX_COLOR_PATTERN = re.compile(r"^#[0-9A-Fa-f]{6}$")


class BranchServiceError(Exception):
    """Şube yönetimi işlemlerinde oluşan temel hata."""


class BranchNotFoundError(BranchServiceError):
    """İstenen şube kaydı bulunamadığında fırlatılır."""


class BranchConflictError(BranchServiceError):
    """Yinelenen slug/@handle veya ilişkili kayıt nedeniyle işlem engellendiğinde fırlatılır."""


class BranchSlugLockedError(BranchServiceError, ValueError):
    """Bağlı iş kaydı bulunan şubenin slug değeri değiştirilmek istendiğinde fırlatılır."""


class BranchValidationError(BranchServiceError):
    """Şube profili veya toplu üretim seçimi doğrulamadan geçemediğinde fırlatılır."""

    def __init__(
        self,
        message: str,
        *,
        issues_by_branch: dict[int, list[str]] | None = None,
    ) -> None:
        super().__init__(message)
        self.issues_by_branch: dict[int, list[str]] = issues_by_branch or {}


class BranchCreateInput(BaseModel):
    """Yeni şube oluşturmak için servis girdi modeli (slug opsiyoneldir)."""

    slug: str | None = None
    handle: str | None = None
    ig_handle: str | None = None
    display_name: str
    city: str
    district: str
    phone: str = ""
    phone_primary: str = ""
    phone_secondary: str = ""
    address: str = ""
    application_url: str = ""
    brand_tagline: str = ""
    logo_path: str | None = None
    logo_dark_path: str | None = None
    primary_color: str
    secondary_color: str
    font_family: str | None = None
    tone_notes: str = ""
    default_hashtags: list[str] = Field(default_factory=list)
    is_active: bool = True

    @model_validator(mode="after")
    def _resolve_handle_alias(self) -> BranchCreateInput:
        resolved = self.handle if self.handle is not None else self.ig_handle
        if resolved is None:
            raise ValueError("Instagram kullanıcı adı (handle veya ig_handle) zorunludur.")
        self.handle = resolved
        return self


class BranchUpdateInput(BaseModel):
    """Mevcut şube kaydını kısmi olarak güncellemek için girdi modeli."""

    slug: str | None = None
    handle: str | None = None
    ig_handle: str | None = None
    display_name: str | None = None
    city: str | None = None
    district: str | None = None
    phone: str | None = None
    phone_primary: str | None = None
    phone_secondary: str | None = None
    address: str | None = None
    application_url: str | None = None
    brand_tagline: str | None = None
    logo_path: str | None = None
    logo_dark_path: str | None = None
    primary_color: str | None = None
    secondary_color: str | None = None
    font_family: str | None = None
    tone_notes: str | None = None
    default_hashtags: list[str] | None = None
    is_active: bool | None = None


class BranchProfileValidation(BaseModel):
    """Tek bir şube profilinin marka bütünlüğü ve parti uygunluk sonucu."""

    branch_id: int
    slug: str
    display_name: str
    is_active: bool
    is_complete: bool
    is_ready_for_batch: bool
    missing_fields: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    status_label: Literal["Hazır", "Eksik Profil", "Pasif"]


class BranchGenerationValidation(BaseModel):
    """Şablon bağlamlarına göre şube üretim uygunluğu doğrulama sonucu."""

    branch_id: int
    slug: str
    display_name: str
    template_code: str | None = None
    is_valid: bool
    errors: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


def _normalize_hashtags(tags: Sequence[str]) -> list[str]:
    """Hashtag listesini kırpar, '#' öneki ekler ve sırayı koruyarak tekrarları eler."""
    normalized: list[str] = []
    seen: set[str] = set()
    for raw in tags:
        cleaned = raw.strip()
        if not cleaned:
            continue
        if not cleaned.startswith("#"):
            cleaned = f"#{cleaned}"
        key = cleaned.casefold()
        if key in seen:
            continue
        seen.add(key)
        normalized.append(cleaned)
    return normalized


def _resolve_logo_path(logo_path: str, base_dir: Path | None = None) -> Path:
    """Göreli logo yolunu çalışma köküne göre mutlak Path nesnesine çözer."""
    candidate = Path(logo_path.strip())
    if candidate.is_absolute():
        return candidate
    root = base_dir if base_dir is not None else BASE_DIR
    return root / candidate


def has_content_jobs(conn: sqlite3.Connection, branch_id: int) -> bool:
    """Şubeye bağlı en az bir ContentJob kaydı bulunup bulunmadığını döndürür."""
    row = conn.execute(
        "SELECT 1 FROM content_jobs WHERE branch_id = ? LIMIT 1",
        (branch_id,),
    ).fetchone()
    return row is not None


def _clean_optional_str(value: str | None) -> str | None:
    if value is None:
        return None
    stripped = value.strip()
    return stripped or None


def _raise_for_uniqueness_conflict(
    conn: sqlite3.Connection,
    *,
    slug: str,
    handle: str,
    exclude_branch_id: int | None = None,
) -> None:
    if exclude_branch_id is None:
        row = conn.execute(
            "SELECT slug, handle FROM branch_accounts WHERE slug = ? OR handle = ? LIMIT 1",
            (slug, handle),
        ).fetchone()
    else:
        row = conn.execute(
            """
            SELECT slug, handle
            FROM branch_accounts
            WHERE id != ? AND (slug = ? OR handle = ?)
            LIMIT 1
            """,
            (exclude_branch_id, slug, handle),
        ).fetchone()

    if row is None:
        return
    if row["slug"] == slug:
        raise BranchConflictError(
            f"'{slug}' kısa adına (slug) sahip bir şube zaten kayıtlı."
        )
    raise BranchConflictError(
        f"'@{handle}' Instagram kullanıcı adına sahip bir şube zaten kayıtlı."
    )


def create_branch(
    conn: sqlite3.Connection,
    data: BranchAccountCreate | BranchCreateInput,
    *,
    now: datetime | None = None,
) -> BranchAccount:
    """Yeni şube profilini doğrular, gerekirse slug üretir ve veritabanına kaydeder."""
    display_name = data.display_name.strip()
    city = data.city.strip()
    district = data.district.strip()
    raw_slug = data.slug.strip() if isinstance(data.slug, str) else ""
    resolved_slug = raw_slug or slugify_tr(display_name)

    raw_phone = data.phone.strip()
    raw_phone_primary = data.phone_primary.strip()
    phone_primary = raw_phone_primary or raw_phone
    phone = raw_phone or raw_phone_primary

    validated = BranchAccountCreate(
        slug=resolved_slug,
        handle=data.handle,
        display_name=display_name,
        city=city,
        district=district,
        phone=phone,
        phone_primary=phone_primary,
        phone_secondary=data.phone_secondary.strip(),
        address=data.address.strip(),
        application_url=data.application_url.strip(),
        brand_tagline=data.brand_tagline.strip(),
        logo_path=_clean_optional_str(data.logo_path),
        logo_dark_path=_clean_optional_str(data.logo_dark_path),
        primary_color=data.primary_color.strip(),
        secondary_color=data.secondary_color.strip(),
        font_family=_clean_optional_str(data.font_family),
        tone_notes=data.tone_notes.strip(),
        default_hashtags=_normalize_hashtags(data.default_hashtags),
        is_active=data.is_active,
    )

    _raise_for_uniqueness_conflict(
        conn, slug=validated.slug, handle=validated.handle
    )

    timestamp = (now or datetime.now(timezone.utc)).isoformat()
    try:
        with conn:
            cursor = conn.execute(
                """
                INSERT INTO branch_accounts (
                    slug, handle, display_name, city, district,
                    phone, phone_primary, phone_secondary, address,
                    application_url, brand_tagline, logo_path, logo_dark_path,
                    primary_color, secondary_color, font_family, tone_notes,
                    default_hashtags, is_active, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    validated.slug,
                    validated.handle,
                    validated.display_name,
                    validated.city,
                    validated.district,
                    validated.phone,
                    validated.phone_primary,
                    validated.phone_secondary,
                    validated.address,
                    validated.application_url,
                    validated.brand_tagline,
                    validated.logo_path,
                    validated.logo_dark_path,
                    validated.primary_color,
                    validated.secondary_color,
                    validated.font_family,
                    validated.tone_notes,
                    json.dumps(validated.default_hashtags, ensure_ascii=False),
                    1 if validated.is_active else 0,
                    timestamp,
                    timestamp,
                ),
            )
    except sqlite3.IntegrityError as exc:
        raise BranchConflictError(
            "Şube kaydedilemedi: slug veya Instagram kullanıcı adı benzersiz olmalıdır."
        ) from exc

    return get_branch(conn, int(cursor.lastrowid))


def get_branch(conn: sqlite3.Connection, branch_id: int) -> BranchAccount:
    """Kimliği verilen şubeyi döndürür; bulunamazsa BranchNotFoundError fırlatır."""
    row = conn.execute(
        "SELECT * FROM branch_accounts WHERE id = ?",
        (branch_id,),
    ).fetchone()
    if row is None:
        raise BranchNotFoundError(f"Şube bulunamadı (id={branch_id}).")
    return BranchAccount.from_row(row)


def get_branch_by_slug(conn: sqlite3.Connection, slug: str) -> BranchAccount:
    """Slug değeri verilen şubeyi döndürür; bulunamazsa BranchNotFoundError fırlatır."""
    row = conn.execute(
        "SELECT * FROM branch_accounts WHERE slug = ?",
        (slug,),
    ).fetchone()
    if row is None:
        raise BranchNotFoundError(f"Şube bulunamadı (slug='{slug}').")
    return BranchAccount.from_row(row)


def list_branches(
    conn: sqlite3.Connection,
    *,
    active_only: bool = False,
) -> list[BranchAccount]:
    """Kayıtlı şubeleri görünen ada göre sıralı döndürür."""
    query = "SELECT * FROM branch_accounts"
    if active_only:
        query += " WHERE is_active = 1"
    query += " ORDER BY display_name ASC, id ASC"
    rows = conn.execute(query).fetchall()
    return [BranchAccount.from_row(row) for row in rows]


def update_branch(
    conn: sqlite3.Connection,
    branch_id: int,
    updates: BranchUpdateInput,
    *,
    now: datetime | None = None,
) -> BranchAccount:
    """Mevcut şube kaydını günceller; bağlı işi varsa slug değişikliğini engeller."""
    existing = get_branch(conn, branch_id)
    patch = updates.model_dump(exclude_unset=True)
    if "ig_handle" in patch:
        ig_val = patch.pop("ig_handle")
        if "handle" not in patch:
            patch["handle"] = ig_val

    if not patch:
        return existing

    merged = existing.model_dump(
        include={
            "slug",
            "handle",
            "display_name",
            "city",
            "district",
            "phone",
            "phone_primary",
            "phone_secondary",
            "address",
            "application_url",
            "brand_tagline",
            "logo_path",
            "logo_dark_path",
            "primary_color",
            "secondary_color",
            "font_family",
            "tone_notes",
            "default_hashtags",
            "is_active",
        }
    )
    merged.update(patch)

    for text_key in (
        "slug",
        "display_name",
        "city",
        "district",
        "phone",
        "phone_primary",
        "phone_secondary",
        "address",
        "application_url",
        "brand_tagline",
        "primary_color",
        "secondary_color",
        "tone_notes",
    ):
        if isinstance(merged[text_key], str):
            merged[text_key] = merged[text_key].strip()

    if "phone_primary" in patch and "phone" not in patch and not merged["phone"]:
        merged["phone"] = merged["phone_primary"]
    elif "phone" in patch and "phone_primary" not in patch and not merged["phone_primary"]:
        merged["phone_primary"] = merged["phone"]

    merged["logo_path"] = _clean_optional_str(merged["logo_path"])
    merged["logo_dark_path"] = _clean_optional_str(merged["logo_dark_path"])
    merged["font_family"] = _clean_optional_str(merged["font_family"])
    if isinstance(merged["default_hashtags"], list):
        merged["default_hashtags"] = _normalize_hashtags(merged["default_hashtags"])

    validated = BranchAccountCreate.model_validate(merged)

    if validated.slug != existing.slug and has_content_jobs(conn, branch_id):
        raise BranchSlugLockedError(
            f"'{existing.slug}' şubesine bağlı üretim işleri bulunduğu için slug değiştirilemez."
        )

    _raise_for_uniqueness_conflict(
        conn,
        slug=validated.slug,
        handle=validated.handle,
        exclude_branch_id=branch_id,
    )

    timestamp = (now or datetime.now(timezone.utc)).isoformat()
    try:
        with conn:
            conn.execute(
                """
                UPDATE branch_accounts
                SET slug = ?,
                    handle = ?,
                    display_name = ?,
                    city = ?,
                    district = ?,
                    phone = ?,
                    phone_primary = ?,
                    phone_secondary = ?,
                    address = ?,
                    application_url = ?,
                    brand_tagline = ?,
                    logo_path = ?,
                    logo_dark_path = ?,
                    primary_color = ?,
                    secondary_color = ?,
                    font_family = ?,
                    tone_notes = ?,
                    default_hashtags = ?,
                    is_active = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    validated.slug,
                    validated.handle,
                    validated.display_name,
                    validated.city,
                    validated.district,
                    validated.phone,
                    validated.phone_primary,
                    validated.phone_secondary,
                    validated.address,
                    validated.application_url,
                    validated.brand_tagline,
                    validated.logo_path,
                    validated.logo_dark_path,
                    validated.primary_color,
                    validated.secondary_color,
                    validated.font_family,
                    validated.tone_notes,
                    json.dumps(validated.default_hashtags, ensure_ascii=False),
                    1 if validated.is_active else 0,
                    timestamp,
                    branch_id,
                ),
            )
    except sqlite3.IntegrityError as exc:
        raise BranchConflictError(
            "Şube güncellenemedi: slug veya Instagram kullanıcı adı benzersiz olmalıdır."
        ) from exc

    return get_branch(conn, branch_id)


def deactivate_branch(
    conn: sqlite3.Connection,
    branch_id: int,
    *,
    now: datetime | None = None,
) -> BranchAccount:
    """Şubeyi pasife alır; mevcut üretim işleri korunur."""
    return update_branch(conn, branch_id, BranchUpdateInput(is_active=False), now=now)


def activate_branch(
    conn: sqlite3.Connection,
    branch_id: int,
    *,
    now: datetime | None = None,
) -> BranchAccount:
    """Pasif şubeyi yeniden aktif duruma getirir."""
    return update_branch(conn, branch_id, BranchUpdateInput(is_active=True), now=now)


def delete_branch(conn: sqlite3.Connection, branch_id: int) -> None:
    """Bağlı işi olmayan şubeyi siler; işi varsa BranchConflictError fırlatır."""
    get_branch(conn, branch_id)
    if has_content_jobs(conn, branch_id):
        raise BranchConflictError(
            "Bağlı iş kayıtları bulunan şube silinemez; pasife alın."
        )
    with conn:
        conn.execute("DELETE FROM branch_accounts WHERE id = ?", (branch_id,))


def validate_branch_profile(
    branch: BranchAccount,
    *,
    base_dir: Path | None = None,
) -> BranchProfileValidation:
    """Şube profilinin zorunlu marka alanlarını ve diskteki logo dosyasını doğrular."""
    missing_fields: list[str] = []
    errors: list[str] = []

    required_labels = (
        ("display_name", "Görünen ad"),
        ("handle", "Instagram kullanıcı adı"),
        ("city", "İl"),
        ("district", "İlçe"),
    )
    for field_name, label in required_labels:
        value = getattr(branch, field_name)
        if not isinstance(value, str) or not value.strip():
            missing_fields.append(field_name)
            errors.append(f"{label} alanı boş olamaz.")

    for color_field, label in (
        ("primary_color", "Birincil renk"),
        ("secondary_color", "İkincil renk"),
    ):
        color_value = getattr(branch, color_field)
        if not isinstance(color_value, str) or not _HEX_COLOR_PATTERN.match(color_value):
            missing_fields.append(color_field)
            errors.append(f"{label} geçerli bir #RRGGBB hex kodu olmalıdır.")

    if not branch.logo_path or not branch.logo_path.strip():
        missing_fields.append("logo_path")
        errors.append("Logo dosyası seçilmemiş.")
    else:
        resolved = _resolve_logo_path(branch.logo_path, base_dir=base_dir)
        if not resolved.is_file():
            missing_fields.append("logo_path")
            errors.append(f"Logo dosyası diskte bulunamadı: {resolved}")

    is_complete = len(missing_fields) == 0
    is_ready_for_batch = branch.is_active and is_complete
    if not is_complete:
        status_label: Literal["Hazır", "Eksik Profil", "Pasif"] = "Eksik Profil"
    elif not branch.is_active:
        status_label = "Pasif"
    else:
        status_label = "Hazır"

    return BranchProfileValidation(
        branch_id=branch.id,
        slug=branch.slug,
        display_name=branch.display_name,
        is_active=branch.is_active,
        is_complete=is_complete,
        is_ready_for_batch=is_ready_for_batch,
        missing_fields=missing_fields,
        errors=errors,
        status_label=status_label,
    )


def _extract_manifest_dict(manifest: Any) -> dict[str, Any]:
    if isinstance(manifest, Mapping):
        return dict(manifest)
    if hasattr(manifest, "manifest") and isinstance(manifest.manifest, Mapping):
        return dict(manifest.manifest)
    if hasattr(manifest, "model_dump"):
        return manifest.model_dump()
    raise TypeError(f"Desteklenmeyen manifest nesnesi: {type(manifest)!r}")


def _manifest_supports_light_tone(shared_fields: Sequence[Any]) -> bool:
    for field in shared_fields:
        if isinstance(field, Mapping):
            name = field.get("name")
            options = field.get("options") or []
        else:
            name = getattr(field, "name", None)
            options = getattr(field, "options", None) or []
        if name == "background_tone" and "light" in options:
            return True
    return False


def validate_branch_for_generation(
    branch: BranchAccount,
    manifest: Any | None = None,
    *,
    shared_params: Mapping[str, Any] | None = None,
    base_dir: Path | None = None,
) -> BranchGenerationValidation:
    """Toplu üretim öncesi şubenin zorunlu alanlarını ve şablon bağlam gereksinimlerini doğrular."""
    errors: list[str] = []
    warnings: list[str] = []

    if not branch.is_active:
        errors.append("Şube pasif durumda; üretim için aktif edilmelidir.")

    if not branch.display_name.strip():
        errors.append("Görünen ad (display_name) alanı boş olamaz.")

    if not branch.ig_handle.strip():
        errors.append("Instagram kullanıcı adı (ig_handle) alanı boş olamaz.")

    if not branch.logo_path or not branch.logo_path.strip():
        errors.append("Logo dosyası (logo_path) seçilmemiş.")
    else:
        resolved_logo = _resolve_logo_path(branch.logo_path, base_dir=base_dir)
        if not resolved_logo.is_file():
            errors.append(f"Logo dosyası diskte bulunamadı: {resolved_logo}")

    template_code: str | None = None
    if manifest is not None:
        manifest_data = _extract_manifest_dict(manifest)
        template_code = manifest_data.get("code")
        bindings = set(manifest_data.get("branch_bindings") or [])
        shared_fields = manifest_data.get("shared_fields") or []
        caption_rules = manifest_data.get("caption_rules") or {}
        params = shared_params or {}
        background_tone = params.get("background_tone")

        if "primary_color" in bindings and not _HEX_COLOR_PATTERN.match(branch.primary_color):
            errors.append("Şablon primary_color gerektiriyor ancak geçerli #RRGGBB hex kodu yok.")

        if "secondary_color" in bindings and not _HEX_COLOR_PATTERN.match(branch.secondary_color):
            errors.append("Şablon secondary_color gerektiriyor ancak geçerli #RRGGBB hex kodu yok.")

        if "logo_dark_path" in bindings:
            dark_path_raw = branch.logo_dark_path.strip() if branch.logo_dark_path else ""
            dark_exists = (
                _resolve_logo_path(dark_path_raw, base_dir=base_dir).is_file()
                if dark_path_raw
                else False
            )
            if background_tone == "light":
                if not dark_path_raw:
                    warnings.append(
                        "Açık zeminli ('light') tasarımda logo_dark_path eksik; "
                        "varsayılan logo_path fallback olarak kullanılacak."
                    )
                elif not dark_exists:
                    resolved_dark = _resolve_logo_path(dark_path_raw, base_dir=base_dir)
                    warnings.append(
                        f"Açık zeminli ('light') tasarımda logo_dark_path diskte bulunamadı "
                        f"({resolved_dark}); varsayılan logo_path fallback olarak kullanılacak."
                    )
            elif background_tone != "dark" and _manifest_supports_light_tone(shared_fields):
                if not dark_path_raw or not dark_exists:
                    warnings.append(
                        "Şablon açık zemin ('light') seçeneği içeriyor ancak logo_dark_path "
                        "eksik veya diskte bulunamadı; açık zeminde logo_path fallback kullanılacak."
                    )

        if "phone_primary" in bindings:
            effective_phone = branch.phone_primary.strip() or branch.phone.strip()
            if not effective_phone:
                show_phones = params.get("show_phones")
                if show_phones is True:
                    errors.append(
                        "Şablon telefon gösterimi ('show_phones') istiyor ancak "
                        "birincil telefon (phone_primary) boş."
                    )
                elif show_phones is not False:
                    warnings.append(
                        "Birincil telefon (phone_primary) tanımlı değil; "
                        "telefon kutusu boş bırakılacak."
                    )

        if "application_url" in bindings and not branch.application_url.strip():
            show_url = params.get("show_url")
            if show_url is True:
                errors.append(
                    "Şablon başvuru adresi ('show_url') istiyor ancak "
                    "application_url alanı boş."
                )
            elif show_url is not False:
                warnings.append("Başvuru/web adresi (application_url) tanımlı değil.")

        if (
            "address" in bindings
            and isinstance(caption_rules, Mapping)
            and caption_rules.get("include_address") is True
            and not branch.address.strip()
        ):
            warnings.append(
                "Caption kuralları adres içeriyor ancak şube adresi (address) boş."
            )

        if "brand_tagline" in bindings and not branch.brand_tagline.strip():
            warnings.append("Kurumsal slogan (brand_tagline) tanımlı değil.")

    return BranchGenerationValidation(
        branch_id=branch.id,
        slug=branch.slug,
        display_name=branch.display_name,
        template_code=template_code,
        is_valid=len(errors) == 0,
        errors=errors,
        warnings=warnings,
    )


def list_batch_eligible_branches(
    conn: sqlite3.Connection,
    *,
    base_dir: Path | None = None,
) -> list[BranchAccount]:
    """Toplu üretim partisinde hedef seçilebilecek aktif ve eksiksiz şubeleri döndürür."""
    eligible: list[BranchAccount] = []
    for branch in list_branches(conn, active_only=True):
        if validate_branch_profile(branch, base_dir=base_dir).is_complete:
            eligible.append(branch)
    return eligible


def validate_branches_for_batch(
    conn: sqlite3.Connection,
    branch_ids: Sequence[int],
    *,
    manifest: Any | None = None,
    shared_params: Mapping[str, Any] | None = None,
    base_dir: Path | None = None,
) -> list[BranchAccount]:
    """Seçilen hedef şubeleri toplu üretim öncesi aktiflik ve profil bütünlüğü için doğrular."""
    if not branch_ids:
        raise BranchValidationError("Toplu üretim için en az bir hedef şube seçilmelidir.")

    seen_ids: set[int] = set()
    duplicates: list[int] = []
    for bid in branch_ids:
        if bid in seen_ids and bid not in duplicates:
            duplicates.append(bid)
        seen_ids.add(bid)

    if duplicates:
        dup_text = ", ".join(str(bid) for bid in duplicates)
        raise BranchValidationError(
            f"Aynı şube tek üretim partisinde birden fazla seçilemez (tekrar eden id: {dup_text})."
        )

    branches: list[BranchAccount] = []
    issues_by_branch: dict[int, list[str]] = {}
    summary_parts: list[str] = []

    for bid in branch_ids:
        branch = get_branch(conn, bid)
        if manifest is not None:
            gen_check = validate_branch_for_generation(
                branch,
                manifest,
                shared_params=shared_params,
                base_dir=base_dir,
            )
            branch_issues = list(gen_check.errors)
        else:
            validation = validate_branch_profile(branch, base_dir=base_dir)
            branch_issues = []
            if not branch.is_active:
                branch_issues.append("Şube pasif durumda; yeni üretim partisine seçilemez.")
            branch_issues.extend(validation.errors)

        if branch_issues:
            issues_by_branch[branch.id] = branch_issues
            summary_parts.append(f"{branch.display_name} ({branch.slug}): {'; '.join(branch_issues)}")
        else:
            branches.append(branch)

    if issues_by_branch:
        raise BranchValidationError(
            "Seçilen şubelerden bazıları toplu üretim için uygun değil: "
            + " | ".join(summary_parts),
            issues_by_branch=issues_by_branch,
        )

    return branches
