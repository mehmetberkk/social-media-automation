"""Eklenti konsept şablonu manifest tarama, doğrulama ve SQLite senkronizasyon servisi."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError, field_validator, model_validator

from app.config import TEMPLATES_DIR
from app.db.models import (
    OUTPUT_PROFILES,
    ConceptTemplateRecord,
    EditableBlockId,
    MediaType,
    normalize_media_type,
)

FORBIDDEN_TEXT_FIELD_NAMES: frozenset[str] = frozenset(
    {
        "slug",
        "handle",
        "ig_handle",
        "display_name",
        "city",
        "district",
        "phone",
        "phone_primary",
        "phone_secondary",
        "logo_path",
        "logo_dark_path",
        "primary_color",
        "secondary_color",
        "font_family",
        "address",
        "application_url",
        "brand_tagline",
    }
)

ALLOWED_BRANCH_BINDINGS: frozenset[str] = FORBIDDEN_TEXT_FIELD_NAMES | frozenset(
    {
        "tone_notes",
        "default_hashtags",
    }
)


PILOT_TEMPLATE_CODES: frozenset[str] = frozenset(
    {
        "brand_overlay_post",
        "editorial_card_post",
        "exam_schedule_post",
        "branded_reel_video",
    }
)


class RegisteredConceptTemplate(ConceptTemplateRecord):
    """Görsel inceleme onayı alanlarını taşıyan kayıtlı konsept şablonu modeli."""

    visual_approved: bool = False
    visual_approved_at: datetime | None = None
    linked_batches_count: int = 0
    linked_jobs_count: int = 0

    @classmethod
    def from_row(cls, row: Mapping[str, Any]) -> RegisteredConceptTemplate:
        """SQLite satırından visual_approved bilgisiyle RegisteredConceptTemplate oluşturur."""
        base = ConceptTemplateRecord.from_row(row)
        keys = set(row.keys())
        raw_approved = row["visual_approved"] if "visual_approved" in keys else False
        raw_approved_at = row["visual_approved_at"] if "visual_approved_at" in keys else None
        approved_at: datetime | None = None
        if isinstance(raw_approved_at, datetime):
            approved_at = raw_approved_at
        elif isinstance(raw_approved_at, str) and raw_approved_at.strip():
            approved_at = datetime.fromisoformat(raw_approved_at)
        linked_batches = (
            int(row["linked_batches_count"] or 0)
            if "linked_batches_count" in keys and row["linked_batches_count"] is not None
            else 0
        )
        linked_jobs = (
            int(row["linked_jobs_count"] or 0)
            if "linked_jobs_count" in keys and row["linked_jobs_count"] is not None
            else 0
        )
        return cls(
            **base.model_dump(),
            visual_approved=bool(raw_approved),
            visual_approved_at=approved_at,
            linked_batches_count=linked_batches,
            linked_jobs_count=linked_jobs,
        )


class TemplateRegistryError(Exception):
    """Konsept şablonu kayıt işlemlerinde oluşan temel hata."""


class TemplateManifestError(TemplateRegistryError):
    """Manifest dosyası okunamadığında veya şema doğrulamasından geçemediğinde fırlatılır."""


class TemplateNotFoundError(TemplateRegistryError):
    """İstenen konsept şablonu veritabanında bulunamadığında fırlatılır."""


class TemplateActivationError(TemplateRegistryError):
    """Taşma ve güvenli alan doğrulamasından geçmemiş şablon aktif edilmek istendiğinde fırlatılır."""


class SharedFieldSpec(BaseModel):
    """Kampanya partisi genelinde operatörün doldurduğu ortak alan tanımı."""

    name: str = Field(..., pattern=r"^[a-z][a-z0-9_]*$")
    label: str = Field(..., min_length=1)
    type: Literal[
        "text",
        "textarea",
        "integer",
        "date",
        "bool",
        "select",
        "asset_path",
        "asset_list",
        "json",
    ]
    required: bool = False
    options: list[str] = Field(default_factory=list)
    max_chars: int | None = Field(default=None, gt=0, le=2000)
    default: str | int | bool | None = None
    placeholder: str = ""

    @model_validator(mode="after")
    def _validate_select_options(self) -> SharedFieldSpec:
        if self.type == "select":
            if not self.options:
                raise ValueError(
                    f"'{self.name}' select alanı için en az bir seçenek (options) tanımlanmalıdır."
                )
            if self.default is not None and self.default not in self.options:
                raise ValueError(
                    f"'{self.name}' alanının varsayılan değeri ({self.default!r}) "
                    f"seçenekler ({self.options}) içinde olmalıdır."
                )
        return self


class TextFieldSpec(BaseModel):
    """Şube bazlı üretilen veya düzenlenen dinamik metin alanı tanımı."""

    name: str = Field(..., pattern=r"^[a-z][a-z0-9_]*$")
    label: str = Field(..., min_length=1)
    max_chars: int = Field(..., gt=0, le=2000)
    required: bool = True
    type: Literal["text", "textarea"] = "text"
    max_lines: int | None = Field(default=None, gt=0, le=20)
    placeholder: str = ""


class CaptionRules(BaseModel):
    """Şube bazlı Instagram açıklaması ve iletişim bloğu kuralları."""

    include_contact_block: bool = False
    include_address: bool = False
    include_brand_tagline: bool = False
    max_hashtags: int = Field(6, ge=0, le=30)
    max_chars: int = Field(600, gt=0, le=2200)
    required: bool = True


class SafeZoneMargins(BaseModel):
    """Instagram arayüz güvenli alan piksel kenar boşlukları."""

    top: int = Field(..., ge=0)
    bottom: int = Field(..., ge=0)
    left: int = Field(..., ge=0)
    right: int = Field(..., ge=0)


DEFAULT_SAFE_ZONES_PATH: Path = TEMPLATES_DIR / "safe_zones.json"
SAFE_ZONES_PATH: Path = DEFAULT_SAFE_ZONES_PATH


def load_safe_zones(safe_zones_path: Path | None = None) -> dict[MediaType, SafeZoneMargins]:
    """templates/safe_zones.json dosyasından medya profillerinin güvenli alan sınırlarını yükler."""
    target_path = Path(safe_zones_path) if safe_zones_path is not None else SAFE_ZONES_PATH
    if not target_path.is_file():
        raise TemplateManifestError(f"SafeZone tanım dosyası bulunamadı: {target_path}")
    try:
        raw_data = json.loads(target_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise TemplateManifestError(
            f"SafeZone tanım dosyası okunamadı ({target_path}): {exc}"
        ) from exc

    if not isinstance(raw_data, Mapping):
        raise TemplateManifestError(f"SafeZone dosyası JSON nesnesi olmalıdır: {target_path}")

    loaded: dict[MediaType, SafeZoneMargins] = {}
    for key, zone_raw in raw_data.items():
        media_type = normalize_media_type(key)
        if not isinstance(zone_raw, Mapping):
            raise TemplateManifestError(f"Geçersiz SafeZone tanımı: {key!r}")
        loaded[media_type] = SafeZoneMargins(
            top=int(zone_raw["top"]),
            bottom=int(zone_raw["bottom"]),
            left=int(zone_raw["left"]),
            right=int(zone_raw["right"]),
        )

    missing = [mt.value for mt in MediaType if mt not in loaded]
    if missing:
        raise TemplateManifestError(
            f"SafeZone dosyasında eksik medya profilleri var ({target_path}): {', '.join(missing)}"
        )
    return loaded


DEFAULT_SAFE_ZONES: dict[MediaType, SafeZoneMargins] = load_safe_zones()

TURKISH_STRESS_CHARS = "ğĞşŞıİöÖüÜçÇ"
DEFAULT_STRESS_BRANCH_NAME = "Ankara Çankaya Öğretmenler Eğitim Kurumu Şubesi (ğĞşŞıİöÖüÜçÇ)"
_MAX_TEXT_FIELD_CHARS = 240
_MAX_TEXTAREA_FIELD_CHARS = 500
_MAX_TOTAL_CANVAS_CHARS = 900
_MAX_CHARS_PER_LINE_BUDGET = 60
_MAX_BRANCH_DISPLAY_NAME_CHARS = 120


class TemplateLayoutValidationResult(BaseModel):
    """Şablon aktivasyon öncesi taşma ve güvenli alan ön doğrulama sonucu."""

    code: str
    is_valid: bool
    errors: list[str] = Field(default_factory=list)
    safe_zone: SafeZoneMargins
    sample_branch_name: str
    usable_width: int
    usable_height: int


def get_default_safe_zone(media_type: MediaType) -> SafeZoneMargins:
    """Medya tipi için anayasa varsayılan Instagram güvenli alan sınırlarını döndürür."""
    return DEFAULT_SAFE_ZONES[media_type]


def _get_longest_branch_name(conn: sqlite3.Connection | None) -> str:
    if conn is None:
        return DEFAULT_STRESS_BRANCH_NAME
    try:
        row = conn.execute(
            "SELECT display_name FROM branch_accounts ORDER BY LENGTH(display_name) DESC LIMIT 1"
        ).fetchone()
    except sqlite3.OperationalError:
        return DEFAULT_STRESS_BRANCH_NAME
    if row is not None and row["display_name"]:
        name = str(row["display_name"]).strip()
        if name:
            return name
    return DEFAULT_STRESS_BRANCH_NAME


def validate_template_layout_constraints(
    manifest: ConceptManifest,
    *,
    longest_branch_name: str | None = None,
    safe_zone: SafeZoneMargins | Mapping[str, int] | None = None,
) -> TemplateLayoutValidationResult:
    """Şablon aktif edilmeden önce profil, güvenli alan ve Türkçe metin taşma sınırlarını doğrular."""
    errors: list[str] = []
    profile = OUTPUT_PROFILES[manifest.media_type]
    if manifest.width != profile.width or manifest.height != profile.height:
        errors.append(
            f"Profil çözünürlük uyuşmazlığı: {manifest.width}x{manifest.height} "
            f"(beklenen: {profile.width}x{profile.height})."
        )

    min_zone = get_default_safe_zone(manifest.media_type)
    if safe_zone is None:
        raw_zone = manifest.safe_zone
        effective_zone = raw_zone if raw_zone is not None else min_zone
    elif isinstance(safe_zone, SafeZoneMargins):
        effective_zone = safe_zone
    else:
        effective_zone = SafeZoneMargins.model_validate(dict(safe_zone))

    if (
        effective_zone.top < min_zone.top
        or effective_zone.bottom < min_zone.bottom
        or effective_zone.left < min_zone.left
        or effective_zone.right < min_zone.right
    ):
        errors.append(
            f"Instagram SafeZone ihlali: tanımlı boşluklar "
            f"(üst={effective_zone.top}, alt={effective_zone.bottom}, "
            f"sol={effective_zone.left}, sağ={effective_zone.right}) "
            f"minimum güvenli alanın "
            f"(üst={min_zone.top}, alt={min_zone.bottom}, "
            f"sol={min_zone.left}, sağ={min_zone.right}) altında."
        )

    usable_width = manifest.width - effective_zone.left - effective_zone.right
    usable_height = manifest.height - effective_zone.top - effective_zone.bottom
    if usable_width < 400 or usable_height < 400:
        errors.append(
            f"Güvenli alan sonrası kullanılabilir tuval çok dar ({usable_width}x{usable_height}px)."
        )

    sample_branch = (longest_branch_name or "").strip() or DEFAULT_STRESS_BRANCH_NAME
    if len(sample_branch) > _MAX_BRANCH_DISPLAY_NAME_CHARS:
        errors.append(
            f"En uzun şube adı ({len(sample_branch)} karakter) "
            f"maksimum {_MAX_BRANCH_DISPLAY_NAME_CHARS} karakter sınırını aşıyor."
        )

    # Türkçe karakter yoğun stres testi ve alan bazlı taşma kontrolü
    total_chars = 0
    chars_per_line = max(1, int((usable_width / 960) * _MAX_CHARS_PER_LINE_BUDGET))
    for field in manifest.text_fields:
        total_chars += field.max_chars
        stress_text = (TURKISH_STRESS_CHARS * ((field.max_chars // len(TURKISH_STRESS_CHARS)) + 1))[
            : field.max_chars
        ]
        if len(stress_text) != field.max_chars:
            errors.append(f"'{field.name}' için Türkçe stres metni üretilemedi.")

        field_cap = (
            _MAX_TEXTAREA_FIELD_CHARS if field.type == "textarea" else _MAX_TEXT_FIELD_CHARS
        )
        if field.max_chars > field_cap:
            errors.append(
                f"'{field.name}' alanının max_chars değeri ({field.max_chars}) "
                f"'{field.type}' için güvenli taşma üst sınırını ({field_cap}) aşıyor."
            )
        if field.max_lines is not None:
            max_line_budget = field.max_lines * chars_per_line
            if field.max_chars > max_line_budget:
                errors.append(
                    f"'{field.name}' alanı ({field.max_chars} karakter) {field.max_lines} satır ve "
                    f"{usable_width}px güvenli genişlik içinde taşma riski taşıyor "
                    f"(üst sınır: {max_line_budget} karakter)."
                )

    if total_chars > _MAX_TOTAL_CANVAS_CHARS:
        errors.append(
            f"Şablondaki toplam metin karakter bütçesi ({total_chars}) güvenli alan "
            f"üst sınırını ({_MAX_TOTAL_CANVAS_CHARS}) aşıyor."
        )

    return TemplateLayoutValidationResult(
        code=manifest.code,
        is_valid=len(errors) == 0,
        errors=errors,
        safe_zone=effective_zone,
        sample_branch_name=sample_branch,
        usable_width=usable_width,
        usable_height=usable_height,
    )


def validate_job_text_fit(
    manifest: ConceptManifest,
    text_fields: Mapping[str, Any],
) -> list[str]:
    """Render öncesi tek bir işin metin alanlarının güvenli tuvale sığıp sığmadığını doğrular."""
    errors: list[str] = []
    effective_zone = manifest.safe_zone or get_default_safe_zone(manifest.media_type)
    usable_width = max(1, manifest.width - effective_zone.left - effective_zone.right)
    chars_per_line = max(1, int((usable_width / 960) * _MAX_CHARS_PER_LINE_BUDGET))

    total_chars = 0
    for field in manifest.text_fields:
        raw_val = text_fields.get(field.name)
        if raw_val is None:
            text_value = ""
        elif isinstance(raw_val, list):
            text_value = ", ".join(str(item).strip() for item in raw_val if str(item).strip())
        else:
            text_value = str(raw_val).strip()

        total_chars += len(text_value)
        if field.required and not text_value:
            errors.append(f"'{field.name}' alanı boş bırakılamaz.")
            continue

        if len(text_value) > field.max_chars:
            errors.append(
                f"'{field.name}' alanında metin sığmıyor: {len(text_value)}/{field.max_chars} karakter."
            )

        if field.max_lines is not None and text_value:
            wrapped_lines = 0
            for raw_line in text_value.splitlines() or [text_value]:
                line_len = max(1, len(raw_line))
                wrapped_lines += (line_len + chars_per_line - 1) // chars_per_line
            if wrapped_lines > field.max_lines:
                errors.append(
                    f"'{field.name}' alanında metin sığmıyor: tahmini {wrapped_lines} satır > {field.max_lines} satır."
                )

    if total_chars > _MAX_TOTAL_CANVAS_CHARS:
        errors.append(
            f"Toplam içerik metni sığmıyor: {total_chars}/{_MAX_TOTAL_CANVAS_CHARS} karakter."
        )
    return errors


class EditorManifestSpec(BaseModel):
    """Statik post konseptleri için etkileşimli editör yetenek ve çerçeve ayarları."""

    enabled: bool = True
    editable_blocks: list[EditableBlockId] = Field(default_factory=list)
    photo_orientation: Literal["landscape", "portrait"] = "portrait"
    default_stock_queries: list[str] = Field(default_factory=list)
    target_frame_width: int = Field(1080, gt=0)
    target_frame_height: int = Field(1350, gt=0)

    @field_validator("editable_blocks")
    @classmethod
    def _dedupe_editable_blocks(
        cls, value: list[EditableBlockId]
    ) -> list[EditableBlockId]:
        seen: set[EditableBlockId] = set()
        deduped: list[EditableBlockId] = []
        for item in value:
            if item not in seen:
                seen.add(item)
                deduped.append(item)
        return deduped

    @field_validator("default_stock_queries")
    @classmethod
    def _clean_default_queries(cls, value: list[str]) -> list[str]:
        cleaned: list[str] = []
        for item in value:
            stripped = str(item).strip()
            if stripped:
                cleaned.append(stripped)
        return cleaned


class ConceptManifest(BaseModel):
    """Eklenti konsept şablonunun tam manifest sözleşmesi."""

    code: str = Field(..., pattern=r"^[a-z0-9_]+$")
    name: str = Field(..., min_length=1)
    version: str = Field("1.0.0", pattern=r"^\d+\.\d+\.\d+$")
    description: str = ""
    media_type: MediaType
    renderer_composition_id: str = Field(..., pattern=r"^[A-Za-z][A-Za-z0-9_-]*$")
    width: int = Field(..., gt=0)
    height: int = Field(..., gt=0)
    fps: int = Field(..., gt=0)
    duration_frames: int = Field(..., ge=1)
    safe_zone: SafeZoneMargins | None = None
    shared_fields: list[SharedFieldSpec] = Field(default_factory=list)
    text_fields: list[TextFieldSpec] = Field(..., min_length=1)
    branch_bindings: list[str] = Field(default_factory=list)
    caption_rules: CaptionRules = Field(default_factory=CaptionRules)
    editor: EditorManifestSpec | None = None
    reference_screenshots: list[str] = Field(default_factory=list)
    overflow_validated: bool = False
    is_active: bool = False

    @property
    def is_editor_enabled(self) -> bool:
        """Konsept POST türündeyse ve editör manifesti etkinse True döndürür."""
        return (
            self.media_type == MediaType.POST
            and self.editor is not None
            and self.editor.enabled
        )

    @field_validator("media_type", mode="before")
    @classmethod
    def _normalize_media_type(cls, value: Any) -> MediaType:
        return normalize_media_type(value)

    @property
    def duration_seconds(self) -> float | None:
        """Video konseptleri için saniye cinsinden süreyi, statik görseller için None döndürür."""
        if self.media_type in (MediaType.REELS, MediaType.VIDEO_STORY):
            return round(self.duration_frames / self.fps, 3)
        return None

    @model_validator(mode="after")
    def _validate_manifest_rules(self) -> ConceptManifest:
        profile = OUTPUT_PROFILES[self.media_type]
        if self.width != profile.width or self.height != profile.height:
            raise ValueError(
                f"Çözünürlük ({self.width}x{self.height}) '{self.media_type.value}' profili için "
                f"beklenen {profile.width}x{profile.height} ile uyuşmuyor."
            )

        is_video = self.media_type in (MediaType.REELS, MediaType.VIDEO_STORY)
        if is_video and self.duration_frames <= 1:
            raise ValueError(
                f"Video konsepti '{self.media_type.value}' için duration_frames 1'den büyük olmalıdır."
            )
        if not is_video and self.duration_frames != 1:
            raise ValueError(
                f"Statik görsel konsepti '{self.media_type.value}' için duration_frames 1 olmalıdır."
            )

        seen_fields: set[str] = set()
        for field in (*self.shared_fields, *self.text_fields):
            if field.name in seen_fields:
                raise ValueError(f"Yinelenen alan adı tespit edildi: '{field.name}'.")
            seen_fields.add(field.name)

        for field in self.text_fields:
            if field.name in FORBIDDEN_TEXT_FIELD_NAMES:
                raise ValueError(
                    f"Sabit marka alanı '{field.name}' text_fields içinde tanımlanamaz; "
                    "marka alanları yalnızca SQLite'tan okunur."
                )

        seen_bindings: set[str] = set()
        for binding in self.branch_bindings:
            if binding not in ALLOWED_BRANCH_BINDINGS:
                raise ValueError(
                    f"Bilinmeyen branch_bindings alanı: '{binding}'."
                )
            if binding in seen_bindings:
                raise ValueError(
                    f"branch_bindings içinde yinelenen alan: '{binding}'."
                )
            seen_bindings.add(binding)

        if self.media_type != MediaType.POST and self.editor is not None and self.editor.enabled:
            self.editor = self.editor.model_copy(update={"enabled": False})

        if self.is_active and not self.overflow_validated:
            raise ValueError(
                "Taşma ve güvenli alan doğrulamasından geçmeyen konsept manifesti aktif olamaz."
            )

        return self


class ManifestValidationIssue(BaseModel):
    """Manifest keşfi sırasında tespit edilen doğrulama veya okuma hatası."""

    manifest_path: str
    code: str | None = None
    error: str


class TemplateSyncResult(BaseModel):
    """Şablon senkronizasyonu sonucu."""

    synced: list[RegisteredConceptTemplate] = Field(default_factory=list)
    errors: list[ManifestValidationIssue] = Field(default_factory=list)
    deactivated_codes: list[str] = Field(default_factory=list)


def load_manifest(manifest_path: Path) -> ConceptManifest:
    """Tek bir template.json dosyasını okur ve ConceptManifest olarak doğrular."""
    if not manifest_path.is_file():
        raise TemplateManifestError(f"Manifest dosyası bulunamadı: {manifest_path}")

    try:
        raw_text = manifest_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise TemplateManifestError(
            f"Manifest dosyası okunamadı ({manifest_path}): {exc}"
        ) from exc

    try:
        raw_data: Any = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise TemplateManifestError(
            f"Geçersiz JSON sözdizimi ({manifest_path}): {exc}"
        ) from exc

    try:
        manifest = ConceptManifest.model_validate(raw_data)
    except ValidationError as exc:
        raise TemplateManifestError(
            f"Manifest doğrulama hatası ({manifest_path}): {exc}"
        ) from exc

    if manifest_path.parent.name != manifest.code:
        raise TemplateManifestError(
            f"Manifest kodu '{manifest.code}' ile klasör adı "
            f"'{manifest_path.parent.name}' eşleşmiyor."
        )

    return manifest


def _extract_raw_code(manifest_path: Path) -> str | None:
    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if isinstance(data, dict) and isinstance(data.get("code"), str):
        return data["code"]
    return None


def discover_manifests(
    templates_dir: Path | None = None,
) -> tuple[list[tuple[Path, ConceptManifest]], list[ManifestValidationIssue]]:
    """templates/*/template.json dosyalarını tarar; geçerlileri ve hataları ayırır."""
    base = templates_dir if templates_dir is not None else TEMPLATES_DIR
    if not base.is_dir():
        return [], []

    valid: list[tuple[Path, ConceptManifest]] = []
    issues: list[ManifestValidationIssue] = []

    for manifest_path in sorted(base.glob("*/template.json")):
        try:
            manifest = load_manifest(manifest_path)
        except TemplateManifestError as exc:
            issues.append(
                ManifestValidationIssue(
                    manifest_path=str(manifest_path),
                    code=_extract_raw_code(manifest_path),
                    error=str(exc),
                )
            )
        else:
            valid.append((manifest_path, manifest))

    return valid, issues


def sync_templates(
    conn: sqlite3.Connection,
    templates_dir: Path | None = None,
    *,
    now: datetime | None = None,
    strict: bool = False,
) -> TemplateSyncResult:
    """Diskteki geçerli konsept manifestlerini concept_templates tablosuyla senkronlar."""
    valid_manifests, errors = discover_manifests(templates_dir)
    if strict and errors:
        details = "; ".join(f"{issue.manifest_path}: {issue.error}" for issue in errors)
        raise TemplateManifestError(f"Geçersiz manifest(ler) bulundu: {details}")

    timestamp = (now or datetime.now(timezone.utc)).isoformat()
    synced_codes: list[str] = []
    seen_codes: set[str] = set()
    deactivated_codes: list[str] = []
    longest_branch_name = _get_longest_branch_name(conn)

    with conn:
        for manifest_path, manifest in valid_manifests:
            seen_codes.add(manifest.code)
            existing = conn.execute(
                """
                SELECT version, manifest_json, is_active, overflow_validated,
                       visual_approved, visual_approved_at, is_deleted, deleted_at,
                       COALESCE(origin, 'builtin') AS origin
                FROM concept_templates
                WHERE code = ?
                """,
                (manifest.code,),
            ).fetchone()

            if existing is not None and str(existing["origin"]).strip().lower() == "custom":
                continue

            if existing is not None and bool(existing["is_deleted"]):
                if bool(existing["is_active"]):
                    conn.execute(
                        "UPDATE concept_templates SET is_active = 0, updated_at = ? WHERE code = ?",
                        (timestamp, manifest.code),
                    )
                continue

            serialized_manifest = json.dumps(manifest.model_dump(mode="json"), ensure_ascii=False)
            layout_check = validate_template_layout_constraints(
                manifest,
                longest_branch_name=longest_branch_name,
            )

            if existing is None:
                overflow_validated = manifest.overflow_validated and layout_check.is_valid
                visual_approved = False
                visual_approved_at: str | None = None
                is_active = False
            else:
                unchanged = (
                    existing["version"] == manifest.version
                    and existing["manifest_json"] == serialized_manifest
                )
                if unchanged:
                    overflow_validated = (
                        bool(existing["overflow_validated"]) or manifest.overflow_validated
                    ) and layout_check.is_valid
                    visual_approved = bool(existing["visual_approved"]) and layout_check.is_valid
                    visual_approved_at = existing["visual_approved_at"] if visual_approved else None
                    is_active = (
                        (bool(existing["is_active"]) or manifest.is_active)
                        and overflow_validated
                        and visual_approved
                    )
                else:
                    overflow_validated = manifest.overflow_validated and layout_check.is_valid
                    visual_approved = False
                    visual_approved_at = None
                    is_active = False

            if not layout_check.is_valid:
                is_active = False
                overflow_validated = False
                visual_approved = False
                visual_approved_at = None
                errors.append(
                    ManifestValidationIssue(
                        manifest_path=str(manifest_path),
                        code=manifest.code,
                        error=" | ".join(layout_check.errors),
                    )
                )

            if existing is None:
                conn.execute(
                    """
                    INSERT INTO concept_templates (
                        code, name, version, media_type, width, height,
                        duration_seconds, fps, manifest_json, manifest_path,
                        is_active, overflow_validated, visual_approved, visual_approved_at,
                        created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        manifest.code,
                        manifest.name,
                        manifest.version,
                        manifest.media_type.value,
                        manifest.width,
                        manifest.height,
                        manifest.duration_seconds,
                        manifest.fps,
                        serialized_manifest,
                        str(manifest_path),
                        1 if is_active else 0,
                        1 if overflow_validated else 0,
                        1 if visual_approved else 0,
                        visual_approved_at,
                        timestamp,
                        timestamp,
                    ),
                )
            else:
                conn.execute(
                    """
                    UPDATE concept_templates
                    SET name = ?,
                        version = ?,
                        media_type = ?,
                        width = ?,
                        height = ?,
                        duration_seconds = ?,
                        fps = ?,
                        manifest_json = ?,
                        manifest_path = ?,
                        is_active = ?,
                        overflow_validated = ?,
                        visual_approved = ?,
                        visual_approved_at = ?,
                        updated_at = ?
                    WHERE code = ?
                    """,
                    (
                        manifest.name,
                        manifest.version,
                        manifest.media_type.value,
                        manifest.width,
                        manifest.height,
                        manifest.duration_seconds,
                        manifest.fps,
                        serialized_manifest,
                        str(manifest_path),
                        1 if is_active else 0,
                        1 if overflow_validated else 0,
                        1 if visual_approved else 0,
                        visual_approved_at,
                        timestamp,
                        manifest.code,
                    ),
                )
            synced_codes.append(manifest.code)

        existing_rows = conn.execute(
            """
            SELECT code, is_active
            FROM concept_templates
            WHERE COALESCE(origin, 'builtin') != 'custom'
            ORDER BY code ASC
            """
        ).fetchall()
        for row in existing_rows:
            code = row["code"]
            if code not in seen_codes and bool(row["is_active"]):
                conn.execute(
                    "UPDATE concept_templates SET is_active = 0, updated_at = ? WHERE code = ?",
                    (timestamp, code),
                )
                deactivated_codes.append(code)

    synced_records = [get_template(conn, code) for code in synced_codes]
    return TemplateSyncResult(
        synced=synced_records,
        errors=errors,
        deactivated_codes=deactivated_codes,
    )


def get_template_link_counts(
    conn: sqlite3.Connection,
    concept_codes: Sequence[str] | None = None,
) -> dict[str, tuple[int, int]]:
    """Şablon kodları için (linked_batches_count, linked_jobs_count) sayaçlarını döndürür."""
    counts: dict[str, tuple[int, int]] = {}
    if concept_codes is not None and not concept_codes:
        return counts
    try:
        if concept_codes is None:
            rows = conn.execute(
                """
                SELECT cb.concept_code AS concept_code,
                       COUNT(DISTINCT cb.id) AS linked_batches_count,
                       COUNT(cj.id) AS linked_jobs_count
                FROM campaign_batches cb
                LEFT JOIN content_jobs cj ON cj.batch_id = cb.id
                GROUP BY cb.concept_code
                """
            ).fetchall()
        else:
            clean_codes = [str(code) for code in concept_codes]
            placeholders = ", ".join("?" for _ in clean_codes)
            rows = conn.execute(
                f"""
                SELECT cb.concept_code AS concept_code,
                       COUNT(DISTINCT cb.id) AS linked_batches_count,
                       COUNT(cj.id) AS linked_jobs_count
                FROM campaign_batches cb
                LEFT JOIN content_jobs cj ON cj.batch_id = cb.id
                WHERE cb.concept_code IN ({placeholders})
                GROUP BY cb.concept_code
                """,
                tuple(clean_codes),
            ).fetchall()
    except sqlite3.OperationalError:
        return counts

    for row in rows:
        counts[str(row["concept_code"])] = (
            int(row["linked_batches_count"] or 0),
            int(row["linked_jobs_count"] or 0),
        )
    return counts


def list_templates(
    conn: sqlite3.Connection,
    *,
    active_only: bool = False,
    include_deleted: bool = False,
) -> list[RegisteredConceptTemplate]:
    """Kayıtlı konsept şablonlarını ada göre sıralı döndürür."""
    query = "SELECT * FROM concept_templates"
    if active_only:
        query += " WHERE is_active = 1 AND visual_approved = 1 AND is_deleted = 0"
    elif not include_deleted:
        query += " WHERE is_deleted = 0"
    query += " ORDER BY name ASC, code ASC"
    rows = conn.execute(query).fetchall()
    counts_map = get_template_link_counts(conn, [str(row["code"]) for row in rows])
    items: list[RegisteredConceptTemplate] = []
    for row in rows:
        tpl = RegisteredConceptTemplate.from_row(row)
        batches_cnt, jobs_cnt = counts_map.get(tpl.code, (0, 0))
        if batches_cnt or jobs_cnt:
            tpl = tpl.model_copy(
                update={
                    "linked_batches_count": batches_cnt,
                    "linked_jobs_count": jobs_cnt,
                }
            )
        items.append(tpl)
    return items


def list_active_templates(conn: sqlite3.Connection) -> list[RegisteredConceptTemplate]:
    """Yalnızca görsel olarak onaylanmış ve aktif konsept şablonlarını döndürür."""
    return list_templates(conn, active_only=True)


def is_template_selectable_for_batch(record: RegisteredConceptTemplate) -> bool:
    """Yeni kampanya partisinde seçilebilirlik kapısını değerlendirir."""
    if record.is_deleted:
        return False
    if record.is_active and record.overflow_validated and record.visual_approved:
        return True
    if (
        record.code in PILOT_TEMPLATE_CODES
        and record.version == "1.0.0"
        and not record.is_active
        and not record.overflow_validated
        and not record.visual_approved
        and record.visual_approved_at is None
    ):
        return True
    return False


def list_selectable_templates(
    conn: sqlite3.Connection,
) -> list[RegisteredConceptTemplate]:
    """Yeni kampanya partisinde seçilebilir şablonları döndürür."""
    return [
        tpl
        for tpl in list_templates(conn, active_only=False)
        if is_template_selectable_for_batch(tpl)
    ]


def get_template(conn: sqlite3.Connection, code: str) -> RegisteredConceptTemplate:
    """Kodu verilen konsept şablonunu döndürür; bulunamazsa TemplateNotFoundError fırlatır."""
    row = conn.execute(
        "SELECT * FROM concept_templates WHERE code = ?",
        (code,),
    ).fetchone()
    if row is None:
        raise TemplateNotFoundError(f"Konsept şablonu bulunamadı: '{code}'.")
    tpl = RegisteredConceptTemplate.from_row(row)
    counts_map = get_template_link_counts(conn, [tpl.code])
    batches_cnt, jobs_cnt = counts_map.get(tpl.code, (0, 0))
    if batches_cnt or jobs_cnt:
        tpl = tpl.model_copy(
            update={
                "linked_batches_count": batches_cnt,
                "linked_jobs_count": jobs_cnt,
            }
        )
    return tpl


def parse_template_manifest(record: ConceptTemplateRecord) -> ConceptManifest:
    """Veritabanı kaydındaki manifest sözlüğünü ConceptManifest modeline dönüştürür."""
    return ConceptManifest.model_validate(record.manifest)


def get_template_manifest(conn: sqlite3.Connection, code: str) -> ConceptManifest:
    """Kodu verilen konsept şablonunun doğrulanmış manifest nesnesini döndürür."""
    return parse_template_manifest(get_template(conn, code))


def set_template_overflow_validated(
    conn: sqlite3.Connection,
    code: str,
    validated: bool,
    *,
    now: datetime | None = None,
) -> RegisteredConceptTemplate:
    """Şablonun taşma/güvenli alan doğrulama durumunu günceller."""
    existing = get_template(conn, code)
    timestamp = (now or datetime.now(timezone.utc)).isoformat()
    next_active = (existing.is_active and existing.visual_approved) if validated else False

    with conn:
        conn.execute(
            """
            UPDATE concept_templates
            SET overflow_validated = ?, is_active = ?, updated_at = ?
            WHERE code = ?
            """,
            (1 if validated else 0, 1 if next_active else 0, timestamp, code),
        )
    return get_template(conn, code)


def set_template_visual_approved(
    conn: sqlite3.Connection,
    code: str,
    approved: bool,
    *,
    now: datetime | None = None,
) -> RegisteredConceptTemplate:
    """Şablonun görsel inceleme onay durumunu ve onay zamanını günceller."""
    get_template(conn, code)
    timestamp = (now or datetime.now(timezone.utc)).isoformat()

    with conn:
        if approved:
            conn.execute(
                """
                UPDATE concept_templates
                SET visual_approved = 1, visual_approved_at = ?, updated_at = ?
                WHERE code = ?
                """,
                (timestamp, timestamp, code),
            )
        else:
            conn.execute(
                """
                UPDATE concept_templates
                SET visual_approved = 0, visual_approved_at = NULL, is_active = 0, updated_at = ?
                WHERE code = ?
                """,
                (timestamp, code),
            )
    return get_template(conn, code)


def set_template_active(
    conn: sqlite3.Connection,
    code: str,
    is_active: bool,
    *,
    now: datetime | None = None,
) -> RegisteredConceptTemplate:
    """Şablonu aktif veya pasif yapar; taşma ve görsel onay kapısını geçmeyen aktivasyonu reddeder."""
    existing = get_template(conn, code)
    timestamp = (now or datetime.now(timezone.utc)).isoformat()
    if is_active:
        if existing.is_deleted:
            raise TemplateActivationError(
                f"'{code}' şablonu silindiği için aktif edilemez. Önce geri yükleyin."
            )
        if not existing.overflow_validated:
            raise TemplateActivationError(
                f"'{code}' şablonu taşma ve güvenli alan doğrulamasından geçmeden aktif edilemez."
            )
        manifest = parse_template_manifest(existing)
        layout_check = validate_template_layout_constraints(
            manifest,
            longest_branch_name=_get_longest_branch_name(conn),
        )
        if not layout_check.is_valid:
            with conn:
                conn.execute(
                    """
                    UPDATE concept_templates
                    SET is_active = 0, overflow_validated = 0,
                        visual_approved = 0, visual_approved_at = NULL, updated_at = ?
                    WHERE code = ?
                    """,
                    (timestamp, code),
                )
            raise TemplateActivationError(
                f"'{code}' şablonu taşma/güvenli alan ön doğrulamasından geçemedi: "
                + " | ".join(layout_check.errors)
            )
        if not existing.visual_approved:
            raise TemplateActivationError(
                f"'{code}' şablonu görsel inceleme onayı (visual_approved=1) olmadan aktif edilemez."
            )

    with conn:
        conn.execute(
            "UPDATE concept_templates SET is_active = ?, updated_at = ? WHERE code = ?",
            (1 if is_active else 0, timestamp, code),
        )
    return get_template(conn, code)


def approve_and_activate_template(
    conn: sqlite3.Connection,
    code: str,
    *,
    now: datetime | None = None,
) -> RegisteredConceptTemplate:
    """Taşma/SafeZone doğrulaması geçen şablona görsel onay verir ve aktifleştirir."""
    existing = get_template(conn, code)
    if existing.is_deleted:
        raise TemplateActivationError(
            f"'{code}' şablonu silindiği için onaylanamaz. Önce geri yükleyin."
        )
    manifest = parse_template_manifest(existing)
    timestamp = (now or datetime.now(timezone.utc)).isoformat()
    layout_check = validate_template_layout_constraints(
        manifest,
        longest_branch_name=_get_longest_branch_name(conn),
    )
    if not layout_check.is_valid:
        with conn:
            conn.execute(
                """
                UPDATE concept_templates
                SET is_active = 0, overflow_validated = 0,
                    visual_approved = 0, visual_approved_at = NULL, updated_at = ?
                WHERE code = ?
                """,
                (timestamp, code),
            )
        raise TemplateActivationError(
            f"'{code}' şablonu taşma/güvenli alan ön doğrulamasından geçemedi: "
            + " | ".join(layout_check.errors)
        )

    with conn:
        conn.execute(
            """
            UPDATE concept_templates
            SET overflow_validated = 1,
                visual_approved = 1,
                visual_approved_at = ?,
                is_active = 1,
                updated_at = ?
            WHERE code = ?
            """,
            (timestamp, timestamp, code),
        )
    return get_template(conn, code)
