"""Pydantic veri modelleri, çıktı profilleri ve ContentJob durum makinesi."""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping
from datetime import date, datetime, timezone
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

_TR_CHAR_MAP = str.maketrans(
    {
        "ç": "c",
        "Ç": "c",
        "ğ": "g",
        "Ğ": "g",
        "ı": "i",
        "I": "i",
        "İ": "i",
        "ö": "o",
        "Ö": "o",
        "ş": "s",
        "Ş": "s",
        "ü": "u",
        "Ü": "u",
    }
)

_HANDLE_PATTERN = re.compile(r"^[A-Za-z0-9._]{1,30}$")

DEFAULT_FONT_FAMILY = "Inter"
ALLOWED_FONT_FAMILIES: tuple[str, ...] = (
    "Inter",
    "Montserrat",
    "Plus Jakarta Sans",
    "Poppins",
    "Playfair Display",
)
_ALLOWED_FONT_LOOKUP: dict[str, str] = {
    font.casefold(): font for font in ALLOWED_FONT_FAMILIES
}


class JobStatus(StrEnum):
    """Üretim işinin yaşam döngüsü durumları."""

    TASLAK = "TASLAK"
    METIN_HAZIR = "METIN_HAZIR"
    RENDER_KUYRUKTA = "RENDER_KUYRUKTA"
    RENDER_EDILDI = "RENDER_EDILDI"
    ONAYLANDI = "ONAYLANDI"
    PAYLASILDI = "PAYLASILDI"
    REVIZE_GEREKLI = "REVIZE_GEREKLI"
    HATA = "HATA"


ALLOWED_TRANSITIONS: dict[JobStatus, frozenset[JobStatus]] = {
    JobStatus.TASLAK: frozenset(
        {JobStatus.METIN_HAZIR, JobStatus.HATA, JobStatus.REVIZE_GEREKLI}
    ),
    JobStatus.METIN_HAZIR: frozenset(
        {JobStatus.RENDER_KUYRUKTA, JobStatus.HATA, JobStatus.REVIZE_GEREKLI}
    ),
    JobStatus.RENDER_KUYRUKTA: frozenset({JobStatus.RENDER_EDILDI, JobStatus.HATA}),
    JobStatus.RENDER_EDILDI: frozenset(
        {JobStatus.ONAYLANDI, JobStatus.REVIZE_GEREKLI}
    ),
    JobStatus.ONAYLANDI: frozenset({JobStatus.PAYLASILDI, JobStatus.REVIZE_GEREKLI}),
    JobStatus.PAYLASILDI: frozenset({JobStatus.REVIZE_GEREKLI}),
    JobStatus.REVIZE_GEREKLI: frozenset({JobStatus.METIN_HAZIR, JobStatus.HATA}),
    JobStatus.HATA: frozenset({JobStatus.RENDER_KUYRUKTA, JobStatus.METIN_HAZIR}),
}

OPERATOR_ONLY_TRANSITIONS: frozenset[tuple[JobStatus, JobStatus]] = frozenset(
    {
        (JobStatus.METIN_HAZIR, JobStatus.RENDER_KUYRUKTA),
        (JobStatus.RENDER_EDILDI, JobStatus.ONAYLANDI),
        (JobStatus.ONAYLANDI, JobStatus.PAYLASILDI),
        (JobStatus.PAYLASILDI, JobStatus.REVIZE_GEREKLI),
    }
)


class InvalidTransitionError(ValueError):
    """İzin verilmeyen veya operatör onayı eksik durum geçişi hatası."""


def can_transition(current: JobStatus, target: JobStatus) -> bool:
    """Hedef duruma geçişin durum makinesi tarafından tanımlanıp tanımlanmadığını döndürür."""
    if current == target:
        return False
    return target in ALLOWED_TRANSITIONS.get(current, frozenset())


def validate_transition(
    current: JobStatus,
    target: JobStatus,
    *,
    by_operator: bool = False,
) -> None:
    """Durum geçişini doğrular; geçersizse InvalidTransitionError fırlatır."""
    if not can_transition(current, target):
        raise InvalidTransitionError(
            f"Geçersiz durum geçişi: '{current.value}' -> '{target.value}' izinli değil."
        )
    if (current, target) in OPERATOR_ONLY_TRANSITIONS and not by_operator:
        raise InvalidTransitionError(
            f"Operatör onayı gerekli: '{current.value}' -> '{target.value}' "
            "yalnızca açık operatör eylemiyle tetiklenebilir."
        )


class MediaType(StrEnum):
    """Desteklenen içerik formatı profilleri."""

    REELS = "REELS"
    VIDEO_STORY = "VIDEO_STORY"
    STATIC_STORY = "STATIC_STORY"
    POST = "POST"

    @classmethod
    def _missing_(cls, value: object) -> MediaType | None:
        if isinstance(value, str):
            return _MEDIA_TYPE_ALIASES.get(value.strip().lower())
        return None


_MEDIA_TYPE_ALIASES: dict[str, MediaType] = {
    "reels": MediaType.REELS,
    "story_video": MediaType.VIDEO_STORY,
    "video_story": MediaType.VIDEO_STORY,
    "story_image": MediaType.STATIC_STORY,
    "static_story": MediaType.STATIC_STORY,
    "post_image": MediaType.POST,
    "post": MediaType.POST,
}


def normalize_media_type(value: Any) -> MediaType:
    """Farklı medya tipi adlandırmalarını (ör. post_image, story_video) MediaType değerine çevirir."""
    if isinstance(value, MediaType):
        return value
    if isinstance(value, str):
        cleaned = value.strip()
        alias = _MEDIA_TYPE_ALIASES.get(cleaned.lower())
        if alias is not None:
            return alias
    raise ValueError(
        f"Desteklenmeyen medya tipi: {value!r}. "
        "Geçerli tipler: reels, story_video, story_image, post_image."
    )


class OutputProfile(BaseModel):
    """Standart çıktı çözünürlüğü ve dosya uzantısı tanımı."""

    model_config = ConfigDict(frozen=True)

    width: int
    height: int
    extension: str


OUTPUT_PROFILES: dict[MediaType | str, OutputProfile] = {
    MediaType.REELS: OutputProfile(width=1080, height=1920, extension="mp4"),
    MediaType.VIDEO_STORY: OutputProfile(width=1080, height=1920, extension="mp4"),
    MediaType.STATIC_STORY: OutputProfile(width=1080, height=1920, extension="jpg"),
    MediaType.POST: OutputProfile(width=1080, height=1350, extension="jpg"),
    "reels": OutputProfile(width=1080, height=1920, extension="mp4"),
    "story_video": OutputProfile(width=1080, height=1920, extension="mp4"),
    "story_image": OutputProfile(width=1080, height=1920, extension="jpg"),
    "post_image": OutputProfile(width=1080, height=1350, extension="jpg"),
}


def get_output_profile(media_type: MediaType | str) -> OutputProfile:
    """Verilen medya tipi veya takma adı için standart çıktı profilini döndürür."""
    normalized = normalize_media_type(media_type)
    return OUTPUT_PROFILES[normalized]


def slugify_tr(text: str) -> str:
    """Türkçe metni küçük ASCII harf, rakam ve tire içeren slug değerine dönüştürür."""
    normalized = text.translate(_TR_CHAR_MAP).lower()
    slug = re.sub(r"[^a-z0-9]+", "-", normalized).strip("-")
    if not slug:
        raise ValueError("Geçerli bir slug oluşturulamadı: metin en az bir harf veya rakam içermelidir.")
    return slug


def slugify_custom_code(
    name: str,
    existing_codes: Iterable[str] | None = None,
) -> str:
    """Türkçe şablon adını `custom_<slug>` (`^[a-z0-9_]+$`) koduna çevirir."""
    normalized = str(name or "").translate(_TR_CHAR_MAP).lower()
    slug = re.sub(r"[^a-z0-9]+", "_", normalized)
    slug = re.sub(r"_+", "_", slug).strip("_")
    if len(slug) > 54:
        slug = slug[:54].rstrip("_")
    if not slug:
        slug = "sablon"

    base_code = f"custom_{slug}"
    if not existing_codes:
        return base_code

    existing_set = {str(c).strip() for c in existing_codes if str(c).strip()}
    if base_code not in existing_set:
        return base_code

    idx = 2
    while True:
        suffix = f"_{idx}"
        trimmed_slug = slug[: max(1, 54 - len(suffix))].rstrip("_") or "sablon"
        candidate = f"custom_{trimmed_slug}{suffix}"
        if candidate not in existing_set:
            return candidate
        idx += 1


LAYOUT_OVERRIDES_VERSION: Literal[1] = 1
PHOTO_CROP_DEFAULT_FOCAL_X = 50.0
PHOTO_CROP_DEFAULT_FOCAL_Y = 20.0
PHOTO_CROP_DEFAULT_ZOOM = 1.0
PHOTO_CROP_FOCAL_MIN = 0.0
PHOTO_CROP_FOCAL_MAX = 100.0
PHOTO_CROP_ZOOM_MIN = 1.0
PHOTO_CROP_ZOOM_MAX = 2.0
BLOCK_DX_MIN = -1080.0
BLOCK_DX_MAX = 1080.0
BLOCK_DY_MIN = -1350.0
BLOCK_DY_MAX = 1350.0
BLOCK_SCALE_MIN = 0.80
BLOCK_SCALE_MAX = 1.20

EditableBlockId = Literal[
    "headline",
    "subheadline",
    "exam_date",
    "target_grades",
    "badge_text",
    "media_block",
    "pill_tags",
    "footer_logo",
]

EDITABLE_BLOCK_IDS: tuple[EditableBlockId, ...] = (
    "headline",
    "subheadline",
    "exam_date",
    "target_grades",
    "badge_text",
    "media_block",
    "pill_tags",
    "footer_logo",
)


def _reject_bool(value: Any) -> Any:
    if isinstance(value, bool):
        raise ValueError("Sayısal alan boolean olamaz.")
    return value


class PhotoCropOverride(BaseModel):
    """Arka plan / medya kartı fotoğraf kadraj ayarları."""

    model_config = ConfigDict(extra="forbid")

    focalX: float = Field(
        default=PHOTO_CROP_DEFAULT_FOCAL_X,
        ge=PHOTO_CROP_FOCAL_MIN,
        le=PHOTO_CROP_FOCAL_MAX,
        allow_inf_nan=False,
    )
    focalY: float = Field(
        default=PHOTO_CROP_DEFAULT_FOCAL_Y,
        ge=PHOTO_CROP_FOCAL_MIN,
        le=PHOTO_CROP_FOCAL_MAX,
        allow_inf_nan=False,
    )
    zoom: float = Field(
        default=PHOTO_CROP_DEFAULT_ZOOM,
        ge=PHOTO_CROP_ZOOM_MIN,
        le=PHOTO_CROP_ZOOM_MAX,
        allow_inf_nan=False,
    )

    @field_validator("focalX", "focalY", "zoom", mode="before")
    @classmethod
    def _reject_bool_values(cls, value: Any) -> Any:
        return _reject_bool(value)


class BlockTransformOverride(BaseModel):
    """1080x1350 referans tuval üzerinde düzenlenebilir blok ofset ve ölçeği."""

    model_config = ConfigDict(extra="forbid")

    dx: float = Field(
        default=0.0,
        ge=BLOCK_DX_MIN,
        le=BLOCK_DX_MAX,
        allow_inf_nan=False,
    )
    dy: float = Field(
        default=0.0,
        ge=BLOCK_DY_MIN,
        le=BLOCK_DY_MAX,
        allow_inf_nan=False,
    )
    scale: float = Field(
        default=1.0,
        ge=BLOCK_SCALE_MIN,
        le=BLOCK_SCALE_MAX,
        allow_inf_nan=False,
    )

    @field_validator("dx", "dy", "scale", mode="before")
    @classmethod
    def _reject_bool_values(cls, value: Any) -> Any:
        return _reject_bool(value)


ThemeVariant = Literal["navy", "yellow", "light"]
OverlayMode = Literal["themed", "clean"]
LogoToneOverride = Literal["auto", "light", "dark"]
FontPreset = Literal["modern", "poster", "editorial"]
DesignVariant = Literal["top_hero", "split_left", "center_stage", "bottom_band"]
AgencyMode = Literal["vision_layout", "ai_full_art"]
EngineMode = Literal["ai_full_art", "vision_layout", "structured_card"]
HeadlineHighlight = Literal["none", "red_strip", "yellow_strip"]
FooterStyle = Literal["centered_emblem", "solid_bar", "floating_pill", "minimal_transparent"]
BranchMode = Literal["logo_only", "branch_varied"]
VALID_BRANCH_MODES: frozenset[str] = frozenset({"logo_only", "branch_varied"})


class LayoutOverrides(BaseModel):
    """Sürüm numaralı (v1) etkileşimli düzen ince ayar şeması."""

    model_config = ConfigDict(extra="forbid")

    version: Literal[1] = 1
    themeVariant: ThemeVariant = "navy"
    overlayMode: OverlayMode = "themed"
    showTextOverlay: bool = True
    showContactStrip: bool = True
    logoTone: LogoToneOverride = "auto"
    fontPreset: FontPreset = "modern"
    designVariant: DesignVariant = "top_hero"
    agencyMode: AgencyMode | None = None
    engineMode: EngineMode | None = None
    headlineHighlight: HeadlineHighlight | None = None
    artPreset: str | None = None
    footerStyle: FooterStyle | None = None
    freeLayout: dict[str, Any] | None = None
    photoCrop: PhotoCropOverride | None = None
    blocks: dict[EditableBlockId, BlockTransformOverride] = Field(default_factory=dict)

    @field_validator("version", mode="before")
    @classmethod
    def _reject_bool_version(cls, value: Any) -> Any:
        return _reject_bool(value)

    @property
    def is_empty(self) -> bool:
        """Hiçbir kadraj, blok, tema veya giydirme ayarı tanımlı değilse True döndürür."""
        return (
            self.photoCrop is None
            and not self.blocks
            and self.themeVariant == "navy"
            and self.overlayMode == "themed"
            and self.showTextOverlay is True
            and self.showContactStrip is True
            and self.logoTone == "auto"
            and self.fontPreset == "modern"
            and self.designVariant == "top_hero"
            and self.agencyMode is None
            and self.engineMode is None
            and self.headlineHighlight is None
            and self.artPreset is None
            and self.footerStyle is None
            and self.freeLayout is None
        )


def parse_layout_overrides(
    raw: str | Mapping[str, Any] | LayoutOverrides | None,
) -> LayoutOverrides | None:
    """Ham layout_overrides JSON metnini veya sözlüğünü katı v1 şemasıyla ayrıştırır."""
    if raw is None:
        return None
    if isinstance(raw, LayoutOverrides):
        return raw
    if isinstance(raw, str):
        cleaned = raw.strip()
        if not cleaned:
            return None
        try:
            decoded = json.loads(cleaned)
        except json.JSONDecodeError as exc:
            raise ValueError(
                f"Geçersiz layout_overrides JSON sözdizimi: {exc}"
            ) from exc
        if not isinstance(decoded, Mapping):
            raise ValueError(
                "layout_overrides JSON verisi bir nesne (object) olmalıdır."
            )
        if not decoded:
            return None
        return LayoutOverrides.model_validate(dict(decoded))
    if isinstance(raw, Mapping):
        if not raw:
            return None
        return LayoutOverrides.model_validate(dict(raw))
    raise ValueError(
        f"Desteklenmeyen layout_overrides veri tipi: {type(raw).__name__}."
    )


class StatusHistoryEntry(BaseModel):
    """ContentJob üzerindeki tek bir durum geçişi kaydı."""

    from_status: JobStatus | None = None
    to_status: JobStatus
    at: datetime
    note: str | None = None


class BranchAccountBase(BaseModel):
    """Şube marka profili ve Instagram hesap bilgileri."""

    slug: str = Field(..., max_length=64, pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
    handle: str
    display_name: str = Field(..., min_length=1, max_length=120)
    city: str = Field(..., min_length=1)
    district: str = Field(..., min_length=1)
    phone: str = ""
    phone_primary: str = ""
    phone_secondary: str = ""
    address: str = ""
    application_url: str = ""
    brand_tagline: str = ""
    logo_path: str | None = None
    logo_dark_path: str | None = None
    primary_color: str = Field(..., pattern=r"^#[0-9A-Fa-f]{6}$")
    secondary_color: str = Field(..., pattern=r"^#[0-9A-Fa-f]{6}$")
    font_family: str = DEFAULT_FONT_FAMILY
    tone_notes: str = ""
    default_hashtags: list[str] = Field(default_factory=list)
    is_active: bool = True

    @property
    def ig_handle(self) -> str:
        """Instagram kullanıcı adı takma özelliği."""
        return self.handle

    @field_validator("slug", mode="before")
    @classmethod
    def _normalize_slug(cls, value: Any) -> str:
        if not isinstance(value, str):
            raise ValueError("Kısa ad (slug) metin olmalıdır.")
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Kısa ad (slug) boş bırakılamaz.")
        normalized = slugify_tr(cleaned)
        if len(normalized) > 64:
            normalized = normalized[:64].rstrip("-")
        return normalized

    @field_validator("handle", mode="before")
    @classmethod
    def _normalize_handle(cls, value: Any) -> str:
        if not isinstance(value, str):
            raise ValueError("Instagram kullanıcı adı metin olmalıdır.")
        cleaned = value.strip().lstrip("@")
        if not _HANDLE_PATTERN.match(cleaned):
            raise ValueError(
                "Instagram kullanıcı adı yalnızca harf, rakam, nokta ve alt çizgi "
                "içerebilir (1-30 karakter)."
            )
        return cleaned.lower()

    @field_validator("font_family", mode="before")
    @classmethod
    def _validate_font_family(cls, value: Any) -> str:
        if value is None:
            return DEFAULT_FONT_FAMILY
        if not isinstance(value, str):
            raise ValueError("Yazı tipi (font_family) metin olmalıdır.")
        cleaned = value.strip()
        if not cleaned:
            return DEFAULT_FONT_FAMILY
        canonical = _ALLOWED_FONT_LOOKUP.get(cleaned.casefold())
        if canonical is None:
            allowed_list = ", ".join(ALLOWED_FONT_FAMILIES)
            raise ValueError(
                f"Desteklenmeyen yazı tipi: '{cleaned}'. İzin verilen yerel fontlar: {allowed_list}."
            )
        return canonical


class BranchAccountCreate(BranchAccountBase):
    """Yeni şube oluşturma modeli."""


class BranchAccount(BranchAccountBase):
    """Veritabanında saklanan şube kaydı."""

    id: int
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_row(cls, row: Mapping[str, Any]) -> BranchAccount:
        """SQLite satırından BranchAccount modeli oluşturur."""
        keys = set(row.keys())
        raw_hashtags = row["default_hashtags"]
        hashtags = (
            json.loads(raw_hashtags) if isinstance(raw_hashtags, str) else list(raw_hashtags)
        )
        return cls(
            id=row["id"],
            slug=row["slug"],
            handle=row["handle"],
            display_name=row["display_name"],
            city=row["city"],
            district=row["district"],
            phone=row["phone"],
            phone_primary=row["phone_primary"] if "phone_primary" in keys and row["phone_primary"] is not None else "",
            phone_secondary=row["phone_secondary"] if "phone_secondary" in keys and row["phone_secondary"] is not None else "",
            address=row["address"] if "address" in keys and row["address"] is not None else "",
            application_url=row["application_url"] if "application_url" in keys and row["application_url"] is not None else "",
            brand_tagline=row["brand_tagline"] if "brand_tagline" in keys and row["brand_tagline"] is not None else "",
            logo_path=row["logo_path"],
            logo_dark_path=row["logo_dark_path"] if "logo_dark_path" in keys else None,
            primary_color=row["primary_color"],
            secondary_color=row["secondary_color"],
            font_family=row["font_family"] if "font_family" in keys else None,
            tone_notes=row["tone_notes"],
            default_hashtags=hashtags,
            is_active=bool(row["is_active"]),
            created_at=datetime.fromisoformat(row["created_at"]),
            updated_at=datetime.fromisoformat(row["updated_at"]),
        )


class ConceptTemplateRecord(BaseModel):
    """Eklenti konsept şablonu kaydı."""

    id: int | None = None
    code: str = Field(..., min_length=1, pattern=r"^[a-z0-9_]+$")
    name: str = Field(..., min_length=1)
    version: str = Field(..., min_length=1)
    media_type: MediaType
    width: int = Field(..., gt=0)
    height: int = Field(..., gt=0)
    duration_seconds: float | None = None
    fps: int | None = None
    manifest: dict[str, Any] = Field(default_factory=dict)
    manifest_path: str | None = None
    origin: Literal["builtin", "custom"] = "builtin"
    recipe: dict[str, Any] | None = None
    render_engine: str | None = None
    brief_tr: str | None = None
    preview_image_path: str | None = None
    is_active: bool = False
    overflow_validated: bool = False
    is_deleted: bool = False
    deleted_at: datetime | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None

    @field_validator("media_type", mode="before")
    @classmethod
    def _normalize_media_type(cls, value: Any) -> MediaType:
        return normalize_media_type(value)

    @model_validator(mode="after")
    def _ensure_overflow_validated_when_active(self) -> ConceptTemplateRecord:
        if self.is_active and not self.overflow_validated:
            raise ValueError(
                "Taşma ve güvenli alan doğrulamasından geçmeyen konsept şablonu aktif edilemez."
            )
        return self

    @classmethod
    def from_row(cls, row: Mapping[str, Any]) -> ConceptTemplateRecord:
        """SQLite satırından ConceptTemplateRecord modeli oluşturur."""
        keys = set(row.keys())
        if "manifest" in keys and row["manifest"] is not None:
            raw_manifest = row["manifest"]
        else:
            raw_manifest = row["manifest_json"]
        manifest = (
            json.loads(raw_manifest)
            if isinstance(raw_manifest, str)
            else dict(raw_manifest)
        )

        created_at = (
            datetime.fromisoformat(row["created_at"]) if row["created_at"] else None
        )
        updated_at = (
            datetime.fromisoformat(row["updated_at"]) if row["updated_at"] else None
        )
        is_deleted = bool(row["is_deleted"]) if "is_deleted" in keys and row["is_deleted"] is not None else False
        raw_deleted_at = row["deleted_at"] if "deleted_at" in keys else None
        deleted_at = (
            datetime.fromisoformat(raw_deleted_at)
            if isinstance(raw_deleted_at, str) and raw_deleted_at.strip()
            else (raw_deleted_at if isinstance(raw_deleted_at, datetime) else None)
        )

        raw_origin = row["origin"] if "origin" in keys and row["origin"] else "builtin"
        origin: Literal["builtin", "custom"] = (
            "custom" if str(raw_origin).strip().lower() == "custom" else "builtin"
        )

        recipe: dict[str, Any] | None = None
        raw_recipe: Any = None
        if "recipe" in keys and row["recipe"] is not None:
            raw_recipe = row["recipe"]
        elif "recipe_json" in keys and row["recipe_json"] is not None:
            raw_recipe = row["recipe_json"]
        if isinstance(raw_recipe, str):
            cleaned_recipe = raw_recipe.strip()
            if cleaned_recipe:
                try:
                    decoded_recipe = json.loads(cleaned_recipe)
                    if isinstance(decoded_recipe, dict):
                        recipe = decoded_recipe
                except json.JSONDecodeError:
                    recipe = None
        elif isinstance(raw_recipe, Mapping):
            recipe = dict(raw_recipe)

        raw_render_engine = row["render_engine"] if "render_engine" in keys else None
        render_engine = (
            str(raw_render_engine).strip()
            if isinstance(raw_render_engine, str) and raw_render_engine.strip()
            else None
        )
        if render_engine is None and origin == "custom" and isinstance(manifest, Mapping):
            comp_id = manifest.get("renderer_composition_id")
            if isinstance(comp_id, str) and comp_id.strip():
                render_engine = comp_id.strip()

        raw_brief_tr = row["brief_tr"] if "brief_tr" in keys else None
        brief_tr = (
            str(raw_brief_tr)
            if isinstance(raw_brief_tr, str) and raw_brief_tr.strip()
            else None
        )
        raw_preview_path = row["preview_image_path"] if "preview_image_path" in keys else None
        preview_image_path = (
            str(raw_preview_path).strip()
            if isinstance(raw_preview_path, str) and raw_preview_path.strip()
            else None
        )

        return cls(
            id=row["id"],
            code=row["code"],
            name=row["name"],
            version=row["version"],
            media_type=MediaType(row["media_type"]),
            width=row["width"],
            height=row["height"],
            duration_seconds=row["duration_seconds"],
            fps=row["fps"],
            manifest=manifest,
            manifest_path=row["manifest_path"],
            origin=origin,
            recipe=recipe,
            render_engine=render_engine,
            brief_tr=brief_tr,
            preview_image_path=preview_image_path,
            is_active=bool(row["is_active"]),
            overflow_validated=bool(row["overflow_validated"]),
            is_deleted=is_deleted,
            deleted_at=deleted_at,
            created_at=created_at,
            updated_at=updated_at,
        )


class CampaignBatch(BaseModel):
    """Belirli bir tarih ve konsept için toplu üretim partisi."""

    id: int | None = None
    concept_code: str = Field(..., min_length=1)
    concept_version: str = Field(..., min_length=1)
    target_date: date
    shared_params: dict[str, Any] = Field(default_factory=dict)
    branch_mode: BranchMode = "branch_varied"
    created_at: datetime | None = None

    @classmethod
    def from_row(cls, row: Mapping[str, Any]) -> CampaignBatch:
        """SQLite satırından CampaignBatch modeli oluşturur."""
        keys = set(row.keys())
        raw_params = row["shared_params"]
        shared_params = (
            json.loads(raw_params) if isinstance(raw_params, str) else dict(raw_params)
        )
        raw_date = row["target_date"]
        target_date = (
            raw_date if isinstance(raw_date, date) else date.fromisoformat(raw_date)
        )
        raw_branch_mode = (
            str(row["branch_mode"]).strip().lower()
            if "branch_mode" in keys and row["branch_mode"]
            else "branch_varied"
        )
        branch_mode: BranchMode = (
            "logo_only" if raw_branch_mode == "logo_only" else "branch_varied"
        )
        created_at = (
            datetime.fromisoformat(row["created_at"]) if row["created_at"] else None
        )
        return cls(
            id=row["id"],
            concept_code=row["concept_code"],
            concept_version=row["concept_version"],
            target_date=target_date,
            shared_params=shared_params,
            branch_mode=branch_mode,
            created_at=created_at,
        )


class ContentJob(BaseModel):
    """Tek bir şube için içerik üretim işi (sabit marka alanları içermez)."""

    id: int | None = None
    batch_id: int
    branch_id: int
    status: JobStatus = JobStatus.TASLAK
    text_fields: dict[str, str] = Field(default_factory=dict)
    caption: str = ""
    hashtags: list[str] = Field(default_factory=list)
    generated_props: dict[str, Any] = Field(default_factory=dict)
    background_image_path: str | None = None
    layout_overrides_json: str = "{}"
    stock_photo_query: str | None = None
    visual_qa_status: str | None = None
    visual_qa_report_json: str | None = None
    visual_qa_retry_count: int = Field(0, ge=0)
    revision: int = Field(0, ge=0)
    error_message: str | None = None
    error_log: str | None = None
    output_dir: str | None = None
    output_media_path: str | None = None
    output_caption_path: str | None = None
    output_metadata_path: str | None = None
    render_started_at: datetime | None = None
    published_at: datetime | None = None
    status_history: list[StatusHistoryEntry] = Field(default_factory=list)
    created_at: datetime | None = None
    updated_at: datetime | None = None

    @property
    def generated_props_json(self) -> str:
        """Render için hazırlanan birleşik props sözlüğünü JSON metni olarak döndürür."""
        return json.dumps(self.generated_props, ensure_ascii=False)

    @property
    def layout_overrides(self) -> LayoutOverrides | None:
        """layout_overrides_json alanını doğrulanmış LayoutOverrides v1 modeline ayrıştırır."""
        return parse_layout_overrides(self.layout_overrides_json)

    @classmethod
    def from_row(cls, row: Mapping[str, Any]) -> ContentJob:
        """SQLite satırından ContentJob modeli oluşturur."""
        keys = set(row.keys())
        text_fields = (
            json.loads(row["text_fields"])
            if isinstance(row["text_fields"], str)
            else dict(row["text_fields"])
        )
        hashtags = (
            json.loads(row["hashtags"])
            if isinstance(row["hashtags"], str)
            else list(row["hashtags"])
        )
        if "generated_props_json" in keys and row["generated_props_json"] is not None:
            raw_props = row["generated_props_json"]
            generated_props = (
                json.loads(raw_props) if isinstance(raw_props, str) else dict(raw_props)
            )
        elif "generated_props" in keys and row["generated_props"] is not None:
            raw_props = row["generated_props"]
            generated_props = (
                json.loads(raw_props) if isinstance(raw_props, str) else dict(raw_props)
            )
        else:
            generated_props = {}

        raw_history = (
            json.loads(row["status_history"])
            if isinstance(row["status_history"], str)
            else list(row["status_history"])
        )
        history = [StatusHistoryEntry.model_validate(item) for item in raw_history]
        render_started_at = (
            datetime.fromisoformat(row["render_started_at"])
            if "render_started_at" in keys and row["render_started_at"]
            else None
        )
        published_at = (
            datetime.fromisoformat(row["published_at"]) if row["published_at"] else None
        )
        created_at = datetime.fromisoformat(row["created_at"]) if row["created_at"] else None
        updated_at = datetime.fromisoformat(row["updated_at"]) if row["updated_at"] else None

        raw_layout_overrides = (
            row["layout_overrides_json"]
            if "layout_overrides_json" in keys and row["layout_overrides_json"] is not None
            else "{}"
        )
        return cls(
            id=row["id"],
            batch_id=row["batch_id"],
            branch_id=row["branch_id"],
            status=JobStatus(row["status"]),
            text_fields=text_fields,
            caption=row["caption"],
            hashtags=hashtags,
            generated_props=generated_props,
            background_image_path=(
                row["background_image_path"] if "background_image_path" in keys else None
            ),
            layout_overrides_json=(
                raw_layout_overrides
                if isinstance(raw_layout_overrides, str)
                else json.dumps(raw_layout_overrides, ensure_ascii=False)
            ),
            stock_photo_query=(
                row["stock_photo_query"] if "stock_photo_query" in keys else None
            ),
            visual_qa_status=(
                row["visual_qa_status"] if "visual_qa_status" in keys else None
            ),
            visual_qa_report_json=(
                row["visual_qa_report_json"] if "visual_qa_report_json" in keys else None
            ),
            visual_qa_retry_count=(
                int(row["visual_qa_retry_count"] or 0)
                if "visual_qa_retry_count" in keys
                else 0
            ),
            revision=row["revision"],
            error_message=row["error_message"],
            error_log=row["error_log"] if "error_log" in keys else None,
            output_dir=row["output_dir"] if "output_dir" in keys else None,
            output_media_path=row["output_media_path"],
            output_caption_path=row["output_caption_path"],
            output_metadata_path=row["output_metadata_path"],
            render_started_at=render_started_at,
            published_at=published_at,
            status_history=history,
            created_at=created_at,
            updated_at=updated_at,
        )

    def transition_to(
        self,
        target: JobStatus,
        *,
        note: str | None = None,
        by_operator: bool = False,
        now: datetime | None = None,
    ) -> ContentJob:
        """Durum geçişini doğrular ve güncellenmiş yeni bir ContentJob kopyası döndürür."""
        validate_transition(self.status, target, by_operator=by_operator)
        timestamp = now or datetime.now(timezone.utc)
        entry = StatusHistoryEntry(
            from_status=self.status,
            to_status=target,
            at=timestamp,
            note=note,
        )
        next_error = note if target == JobStatus.HATA else (
            None if self.status == JobStatus.HATA else self.error_message
        )
        if target in (JobStatus.HATA, JobStatus.REVIZE_GEREKLI) and note:
            next_error_log: str | None = note
        elif target == JobStatus.METIN_HAZIR:
            next_error_log = None
        else:
            next_error_log = self.error_log
        return self.model_copy(
            update={
                "status": target,
                "status_history": [*self.status_history, entry],
                "error_message": next_error,
                "error_log": next_error_log,
                "updated_at": timestamp,
            }
        )


class PublicationRecord(BaseModel):
    """Dışa aktarma veya yayın adaptörü sonucu oluşan paylaşım kaydı."""

    id: int | None = None
    job_id: int
    adapter_name: str = Field(..., min_length=1)
    output_dir: str | None = None
    media_path: str | None = None
    status: str = "PUBLISHED"
    external_post_id: str | None = None
    published_at: datetime
    metadata: dict[str, Any] = Field(default_factory=dict)

    @classmethod
    def from_row(cls, row: Mapping[str, Any]) -> PublicationRecord:
        """SQLite satırından PublicationRecord modeli oluşturur."""
        keys = set(row.keys())
        raw_meta = row["metadata"] if "metadata" in keys else row["metadata_json"]
        metadata = (
            json.loads(raw_meta)
            if isinstance(raw_meta, str)
            else (dict(raw_meta) if raw_meta is not None else {})
        )
        raw_published = row["published_at"]
        published_at = (
            raw_published
            if isinstance(raw_published, datetime)
            else datetime.fromisoformat(raw_published)
        )
        raw_status = row["status"] if "status" in keys and row["status"] else "PUBLISHED"
        return cls(
            id=row["id"],
            job_id=row["job_id"],
            adapter_name=row["adapter_name"],
            output_dir=row["output_dir"] if "output_dir" in keys else None,
            media_path=row["media_path"] if "media_path" in keys else None,
            status=raw_status,
            external_post_id=row["external_post_id"] if "external_post_id" in keys else None,
            published_at=published_at,
            metadata=metadata,
        )
