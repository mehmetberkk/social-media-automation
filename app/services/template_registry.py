"""Eklenti konsept şablonu manifest tarama, doğrulama ve SQLite senkronizasyon servisi."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError, field_validator, model_validator

from app.config import TEMPLATES_DIR
from app.db.models import (
    OUTPUT_PROFILES,
    ConceptTemplateRecord,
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
    shared_fields: list[SharedFieldSpec] = Field(default_factory=list)
    text_fields: list[TextFieldSpec] = Field(..., min_length=1)
    branch_bindings: list[str] = Field(default_factory=list)
    caption_rules: CaptionRules = Field(default_factory=CaptionRules)
    reference_screenshots: list[str] = Field(default_factory=list)
    overflow_validated: bool = False
    is_active: bool = False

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

    synced: list[ConceptTemplateRecord] = Field(default_factory=list)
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

    with conn:
        for manifest_path, manifest in valid_manifests:
            seen_codes.add(manifest.code)
            existing = conn.execute(
                "SELECT version, is_active, overflow_validated FROM concept_templates WHERE code = ?",
                (manifest.code,),
            ).fetchone()

            if existing is None:
                overflow_validated = manifest.overflow_validated
                is_active = manifest.is_active and overflow_validated
                conn.execute(
                    """
                    INSERT INTO concept_templates (
                        code, name, version, media_type, width, height,
                        duration_seconds, fps, manifest_json, manifest_path,
                        is_active, overflow_validated, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                        json.dumps(manifest.model_dump(mode="json"), ensure_ascii=False),
                        str(manifest_path),
                        1 if is_active else 0,
                        1 if overflow_validated else 0,
                        timestamp,
                        timestamp,
                    ),
                )
            else:
                if existing["version"] == manifest.version:
                    overflow_validated = (
                        bool(existing["overflow_validated"]) or manifest.overflow_validated
                    )
                    is_active = (
                        bool(existing["is_active"]) or manifest.is_active
                    ) and overflow_validated
                else:
                    overflow_validated = manifest.overflow_validated
                    is_active = manifest.is_active and overflow_validated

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
                        json.dumps(manifest.model_dump(mode="json"), ensure_ascii=False),
                        str(manifest_path),
                        1 if is_active else 0,
                        1 if overflow_validated else 0,
                        timestamp,
                        manifest.code,
                    ),
                )
            synced_codes.append(manifest.code)

        existing_rows = conn.execute(
            "SELECT code, is_active FROM concept_templates ORDER BY code ASC"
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


def list_templates(
    conn: sqlite3.Connection,
    *,
    active_only: bool = False,
) -> list[ConceptTemplateRecord]:
    """Kayıtlı konsept şablonlarını ada göre sıralı döndürür."""
    query = "SELECT * FROM concept_templates"
    if active_only:
        query += " WHERE is_active = 1"
    query += " ORDER BY name ASC, code ASC"
    rows = conn.execute(query).fetchall()
    return [ConceptTemplateRecord.from_row(row) for row in rows]


def list_active_templates(conn: sqlite3.Connection) -> list[ConceptTemplateRecord]:
    """Yalnızca aktif konsept şablonlarını döndürür."""
    return list_templates(conn, active_only=True)


def get_template(conn: sqlite3.Connection, code: str) -> ConceptTemplateRecord:
    """Kodu verilen konsept şablonunu döndürür; bulunamazsa TemplateNotFoundError fırlatır."""
    row = conn.execute(
        "SELECT * FROM concept_templates WHERE code = ?",
        (code,),
    ).fetchone()
    if row is None:
        raise TemplateNotFoundError(f"Konsept şablonu bulunamadı: '{code}'.")
    return ConceptTemplateRecord.from_row(row)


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
) -> ConceptTemplateRecord:
    """Şablonun taşma/güvenli alan doğrulama durumunu günceller."""
    existing = get_template(conn, code)
    timestamp = (now or datetime.now(timezone.utc)).isoformat()
    next_active = existing.is_active if validated else False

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


def set_template_active(
    conn: sqlite3.Connection,
    code: str,
    is_active: bool,
    *,
    now: datetime | None = None,
) -> ConceptTemplateRecord:
    """Şablonu aktif veya pasif yapar; taşma doğrulaması yoksa aktivasyonu reddeder."""
    existing = get_template(conn, code)
    if is_active and not existing.overflow_validated:
        raise TemplateActivationError(
            f"'{code}' şablonu taşma ve güvenli alan doğrulamasından geçmeden aktif edilemez."
        )

    timestamp = (now or datetime.now(timezone.utc)).isoformat()
    with conn:
        conn.execute(
            "UPDATE concept_templates SET is_active = ?, updated_at = ? WHERE code = ?",
            (1 if is_active else 0, timestamp, code),
        )
    return get_template(conn, code)
