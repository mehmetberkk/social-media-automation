"""Özel şablon reçetesi (CustomTemplateRecipe), AI/Mock şablon mimarı, prova ve CRUD servisi."""

from __future__ import annotations

import copy
import json
import logging
import os
import re
import sqlite3
import tempfile
import uuid
from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from typing import Any, Literal

from PIL import Image, ImageDraw, ImageEnhance, ImageFont, ImageOps, ImageStat, UnidentifiedImageError
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from app import config as app_config
from app.config import Settings, get_settings
from app.db.models import BranchAccount, MediaType, slugify_custom_code
from app.services import art_direction_service, google_ai_service, style_reference_service
from app.services.template_registry import (
    ALLOWED_BRANCH_BINDINGS,
    FORBIDDEN_TEXT_FIELD_NAMES,
    CaptionRules,
    ConceptManifest,
    EditorManifestSpec,
    RegisteredConceptTemplate,
    SharedFieldSpec,
    TextFieldSpec,
    _get_longest_branch_name,
    get_default_safe_zone,
    get_template,
    parse_template_manifest,
    validate_template_layout_constraints,
)
from app.services.variation_agent import _sanitize_gemini_schema

logger = logging.getLogger(__name__)

_FALLBACK_PRIMARY_PRESETS: frozenset[str] = frozenset(
    {
        "royal_blue_doodle",
        "white_notebook_collage",
        "red_yellow_campaign",
        "conceptual_flatlay",
        "special_day",
        "custom_free",
    }
)
_FALLBACK_PRESET_ALIASES: dict[str, str] = dict(
    art_direction_service.LEGACY_PRESET_ALIASES
)
_FALLBACK_REF_CATEGORY_MAP: dict[str, str] = {
    "royal_blue_doodle": "royal_blue_doodle",
    "white_notebook_collage": "white_notebook_collage",
    "red_yellow_announcement": "red_yellow_campaign",
    "red_yellow_campaign": "red_yellow_campaign",
    "conceptual_flatlay": "conceptual_flatlay",
    "special_day": "special_day",
}


def _load_valid_art_presets(
    templates_dir: Path | None = None,
) -> tuple[set[str], dict[str, str], dict[str, str]]:
    """`art_direction_presets.json` içinden birincil anahtar, alias ve referans kategori eşlemelerini yükler."""
    presets = None
    for candidate_dir in (templates_dir, None):
        try:
            presets = art_direction_service.load_art_direction_presets(
                templates_dir=candidate_dir
            )
            break
        except art_direction_service.ArtDirectionRegistryError:
            continue
        if candidate_dir is None:
            break

    if not presets:
        return (
            set(_FALLBACK_PRIMARY_PRESETS),
            dict(_FALLBACK_PRESET_ALIASES),
            dict(_FALLBACK_REF_CATEGORY_MAP),
        )

    primary_ids = {p.id for p in presets if p.is_primary} or {p.id for p in presets}
    alias_map: dict[str, str] = {}
    for k, v in _FALLBACK_PRESET_ALIASES.items():
        if v in primary_ids:
            alias_map[k] = v
    for p in presets:
        if not p.is_primary and p.alias_of and p.alias_of in primary_ids:
            alias_map[p.id] = p.alias_of

    cat_map: dict[str, str] = {}
    for p in presets:
        if not p.is_primary:
            continue
        for cat in p.reference_categories:
            clean_cat = str(cat or "").strip().lower()
            if clean_cat and clean_cat not in cat_map:
                cat_map[clean_cat] = p.id
    for k, v in _FALLBACK_REF_CATEGORY_MAP.items():
        if v in primary_ids and k not in cat_map:
            cat_map[k] = v

    return primary_ids, alias_map, cat_map


def _normalize_art_preset(
    raw_preset: Any,
    *,
    brief_tr: str = "",
    name: str = "",
    ref_items: Sequence[Mapping[str, Any]] = (),
    templates_dir: Path | None = None,
) -> str:
    """`art_preset` değerini her zaman `art_direction_presets.json` içindeki geçerli bir anahtara eşler."""
    primary_ids, alias_map, cat_map = _load_valid_art_presets(templates_dir)
    fallback_id = (
        "custom_free"
        if "custom_free" in primary_ids
        else ("royal_blue_doodle" if "royal_blue_doodle" in primary_ids else sorted(primary_ids)[0])
    )

    cleaned = str(raw_preset or "").strip().lower()
    if cleaned in primary_ids:
        return cleaned
    if cleaned in alias_map:
        return alias_map[cleaned]

    combined = _tr_lower(f"{cleaned} {name} {brief_tr}")
    folded = combined.translate(_TR_FOLD_ASCII_MAP)

    keyword_groups: tuple[tuple[str, tuple[str, ...]], ...] = (
        (
            "special_day",
            (
                "special_day",
                "special day",
                "ozel gun",
                "24 kasim",
                "23 nisan",
                "30 agustos",
                "10 kasim",
                "19 mayis",
                "1 mayis",
                "anma",
                "bayram",
                "ogretmenler",
                "ataturk",
            ),
        ),
        (
            "white_notebook_collage",
            (
                "white_notebook",
                "notebook",
                "collage",
                "paper",
                "defter",
                "beyaz zemin",
                "kolaj",
                "kagit",
            ),
        ),
        (
            "red_yellow_campaign",
            (
                "red_yellow",
                "scholarship",
                "coupon",
                "ticket",
                "banner",
                "promo",
                "campaign",
                "announcement",
                "award",
                "reward",
                "prize",
                "gift",
                "badge",
                "bursluluk",
                "burs",
                "kupon",
                "bilet",
                "kampanya",
                "erken kayit",
                "duyuru",
                "kirmizi",
                "indirim",
                "odul",
                "hediye",
                "rozet",
                "tablet",
                "basvuru",
            ),
        ),
        (
            "conceptual_flatlay",
            (
                "flatlay",
                "desk",
                "minimal_3d",
                "3d",
                "masa",
                "pusula",
                "obje",
                "kronometre",
            ),
        ),
        (
            "royal_blue_doodle",
            (
                "royal_blue",
                "doodle",
                "elektrik mavi",
                "kraliyet",
                "electric blue",
            ),
        ),
    )
    for target_id, keywords in keyword_groups:
        if target_id in primary_ids and any(kw in folded for kw in keywords):
            return target_id

    for item in ref_items:
        rec_presets = item.get("recommended_presets")
        if isinstance(rec_presets, (list, tuple)):
            for rec in rec_presets:
                rc = str(rec or "").strip().lower()
                if rc in primary_ids:
                    return rc
                if rc in alias_map:
                    return alias_map[rc]
        raw_cat = str(item.get("category") or "").strip().lower()
        if raw_cat in cat_map:
            return cat_map[raw_cat]

    if cleaned and cleaned not in primary_ids:
        logger.info(
            "Geçersiz art_preset '%s' algılandı; '%s' olarak normalize edildi.",
            cleaned,
            fallback_id,
        )
    return fallback_id

CustomFormat = Literal["POST", "REELS"]
CustomEngineMode = Literal["ai_full_art", "vision_layout", "structured_card", "video_overlay"]
CustomEnginePreference = Literal[
    "auto", "ai_full_art", "vision_layout", "structured_card", "video_overlay"
]
HeadlineHighlight = Literal["none", "red_strip", "yellow_strip"]
FooterStyle = Literal["centered_emblem", "minimal_transparent", "floating_pill", "solid_bar"]
FieldType = Literal["text", "textarea", "list", "number", "date"]

_DEFAULT_CUSTOM_TEMPLATE_PREVIEWS_DIR: Path = app_config.CUSTOM_TEMPLATE_PREVIEWS_DIR
CUSTOM_TEMPLATE_PREVIEWS_DIR: Path = app_config.CUSTOM_TEMPLATE_PREVIEWS_DIR

_FIELD_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,47}$")
_PREVIEW_FILENAME_RE = re.compile(r"^[A-Za-z0-9_-]{4,80}\.(jpg|jpeg|png|webp)$", re.IGNORECASE)
_CODE_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)
_VALID_PREVIEW_SUFFIXES: frozenset[str] = frozenset({".jpg", ".jpeg", ".png", ".webp"})

_DEFAULT_MAX_CHARS_BY_TYPE: dict[str, int] = {
    "text": 80,
    "textarea": 240,
    "list": 400,
    "number": 20,
    "date": 32,
}

_POST_ENGINE_MODES: frozenset[str] = frozenset(
    {"ai_full_art", "vision_layout", "structured_card"}
)
_REELS_ENGINE_MODES: frozenset[str] = frozenset({"video_overlay"})

_POST_RESERVED_TEXT_FIELDS: frozenset[str] = frozenset(
    {"headline", "subheadline", "badge_text"}
)
_REELS_RESERVED_TEXT_FIELDS: frozenset[str] = frozenset(
    {"overlay_title", "caption_hook"}
)

_DESIGN_CONFIG_FIELD_NAMES: frozenset[str] = frozenset(
    {
        "engine_mode",
        "agency_mode",
        "headline_highlight",
        "footer_style",
        "lock_brand_palette",
        "art_preset",
        "style_reference_ids",
        "use_style_references",
        "base_image_path",
        "source_video_path",
        "overlay_style",
        "include_outro",
        "keep_original_audio",
        "auto_hide_top_title",
        "audio_path",
        "background_tone",
    }
)

_TR_LOWER_MAP = str.maketrans({"İ": "i", "I": "ı"})
_TR_FOLD_ASCII_MAP = str.maketrans(
    {
        "ç": "c",
        "Ç": "c",
        "ğ": "g",
        "Ğ": "g",
        "ı": "i",
        "İ": "i",
        "I": "i",
        "ö": "o",
        "Ö": "o",
        "ş": "s",
        "Ş": "s",
        "ü": "u",
        "Ü": "u",
    }
)
_REFERENCE_LABEL_STOPWORDS: frozenset[str] = frozenset(
    {
        "final",
        "kurs",
        "egitim",
        "kurumlari",
        "ogrenci",
        "ogrenciler",
        "sinav",
        "sinavi",
        "mavi",
        "elektrik",
        "kraliyet",
        "beyaz",
        "zemin",
        "defter",
        "kolaj",
        "kirmizi",
        "sari",
        "doodle",
        "duyuru",
        "kampanya",
        "bursluluk",
        "kayit",
        "rehberlik",
        "takvim",
        "takvimi",
        "basari",
        "tercih",
        "gunu",
        "bayrami",
        "yeni",
        "donem",
        "afis",
        "poster",
        "banner",
        "kart",
        "ozel",
        "enerji",
        "derin",
        "vurgu",
        "yirtik",
        "kagit",
        "royal",
        "blue",
        "white",
        "notebook",
        "collage",
        "yellow",
        "announcement",
        "special",
    }
)


def _tr_lower(text: str) -> str:
    return str(text or "").translate(_TR_LOWER_MAP).lower()


def _tokenize_folded_words(text: str) -> set[str]:
    folded = str(text or "").translate(_TR_FOLD_ASCII_MAP).lower()
    return {tok for tok in re.findall(r"[a-z0-9]{4,}", folded)}


def _extract_distinctive_ref_tokens(
    ref_items: Sequence[Mapping[str, Any]],
    *,
    brief_tr: str,
    name: str,
) -> list[set[str]]:
    """Her referansın kullanıcı brief'inde geçmeyen ayırt edici etiket/dosya kelimelerini çıkarır."""
    user_tokens = _tokenize_folded_words(f"{name} {brief_tr}")
    per_ref_tokens: list[set[str]] = []
    for item in ref_items:
        raw_label = str(item.get("label") or "")
        raw_stem = Path(str(item.get("filename") or "")).stem
        tokens = (_tokenize_folded_words(raw_label) | _tokenize_folded_words(raw_stem))
        distinctive = tokens - _REFERENCE_LABEL_STOPWORDS - user_tokens
        if distinctive:
            per_ref_tokens.append(distinctive)
    return per_ref_tokens


def _has_reference_text_leak(
    candidate_text: str,
    per_ref_tokens: Sequence[set[str]],
) -> bool:
    if not candidate_text or not per_ref_tokens:
        return False
    cand_tokens = _tokenize_folded_words(candidate_text)
    if not cand_tokens:
        return False
    for ref_tokens in per_ref_tokens:
        overlap = cand_tokens & ref_tokens
        if not overlap:
            continue
        if len(overlap) >= 2:
            return True
        if len(ref_tokens) >= 2 and (len(overlap) / len(ref_tokens)) >= 0.5 and (len(overlap) / len(cand_tokens)) >= 0.5:
            return True
        if len(cand_tokens) <= 2 and len(overlap) >= 1 and (len(overlap) / len(cand_tokens)) >= 0.5:
            return True
    return False


def _guard_reference_cloning(
    decoded: dict[str, Any],
    *,
    ref_items: Sequence[Mapping[str, Any]],
    brief_tr: str,
    name: str,
) -> dict[str, Any]:
    """Referans etiketiyle yüksek metin örtüşmesi (klonlama) varsa örnek metinleri brief'ten özgünleştirir."""
    if not ref_items:
        return decoded
    per_ref_tokens = _extract_distinctive_ref_tokens(
        ref_items,
        brief_tr=brief_tr,
        name=name,
    )
    if not per_ref_tokens:
        return decoded

    guarded = copy.deepcopy(decoded)
    fields = guarded.get("fields")
    samples = guarded.get("sample_values")
    if not isinstance(samples, dict):
        samples = {}
        guarded["sample_values"] = samples

    field_type_by_name: dict[str, str] = {}
    if isinstance(fields, list):
        for field in fields:
            if not isinstance(field, dict):
                continue
            fname = str(field.get("name") or "")
            ftype = str(field.get("type") or "text")
            field_type_by_name[fname] = ftype
            default_val = field.get("default")
            if isinstance(default_val, str) and _has_reference_text_leak(default_val, per_ref_tokens):
                field["default"] = (
                    brief_tr[:180]
                    if ftype == "textarea"
                    else name[:80]
                )
            placeholder_val = field.get("placeholder")
            if isinstance(placeholder_val, str) and _has_reference_text_leak(placeholder_val, per_ref_tokens):
                field["placeholder"] = f"Örn: {name[:60]}"

    for key, val in list(samples.items()):
        if isinstance(val, str) and _has_reference_text_leak(val, per_ref_tokens):
            ftype = field_type_by_name.get(str(key), "text")
            samples[key] = brief_tr[:180] if ftype == "textarea" else name[:80]
        elif isinstance(val, list):
            cleaned_list = [
                item for item in val
                if not (isinstance(item, str) and _has_reference_text_leak(item, per_ref_tokens))
            ]
            if len(cleaned_list) != len(val):
                samples[key] = cleaned_list or [name[:80]]

    art_tr = str(guarded.get("art_direction_tr") or "").strip()
    if art_tr and _has_reference_text_leak(art_tr, per_ref_tokens):
        guarded["art_direction_tr"] = (
            f"Özgün kompozisyon ({brief_tr}) — Referanstan yalnızca renk paleti, ışık enerjisi ve grafik dili alınır; alt %14 logo alanı temiz bırakılır."
        )[:1200]

    art_en = str(guarded.get("art_direction_en") or "").strip()
    anti_clone_en = (
        "100% original scene and typography derived solely from the user's brief; "
        "NEVER copy faces, poses, objects, or old text from style references."
    )
    if anti_clone_en.lower() not in art_en.lower():
        guarded["art_direction_en"] = f"{art_en} {anti_clone_en}".strip()[:1200]

    return guarded


class CustomTemplateError(Exception):
    """Özel şablon servisi temel hatası."""

    status_code: int = 400

    def __init__(
        self,
        detail: str,
        *,
        status_code: int | None = None,
        extra: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(detail)
        self.detail = detail
        if status_code is not None:
            self.status_code = status_code
        self.extra: dict[str, Any] = dict(extra or {})

    def to_payload(self) -> dict[str, Any]:
        return {"detail": self.detail, **self.extra}


class CustomTemplateValidationError(CustomTemplateError):
    """Reçete, brief veya alan doğrulama hatası (422)."""

    status_code: int = 422


class CustomTemplateBuiltinError(CustomTemplateError):
    """Yerleşik şablon üzerinde doğrudan değişiklik girişimi hatası (400)."""

    status_code: int = 400


class CustomTemplateFormatLockedError(CustomTemplateError):
    """Bağlı kampanya/iş varken format değişikliği yapıldığında fırlatılır (409)."""

    status_code: int = 409


class CustomTemplatePreviewForbiddenError(CustomTemplateError):
    """Geçersiz veya path-traversal içeren önizleme dosya yolu (403)."""

    status_code: int = 403


class CustomTemplatePreviewNotFoundError(CustomTemplateError):
    """Geçici önizleme dosyası bulunamadığında fırlatılır (404)."""

    status_code: int = 404


class CustomTemplatePreviewPathError(CustomTemplateError, ValueError):
    """Geçersiz önizleme düzenleme/kadraj dosya yolu veya var olmayan kaynak hatası (400)."""

    status_code: int = 400


class PreviewRegionBox(BaseModel):
    """Görsel düzenleme için yüzde koordinatlı (0..100) bölgesel seçim kutusu."""

    model_config = ConfigDict(extra="ignore")

    x: float = Field(..., ge=0.0, le=100.0)
    y: float = Field(..., ge=0.0, le=100.0)
    width: float = Field(..., gt=0.0, le=100.0)
    height: float = Field(..., gt=0.0, le=100.0)

    @model_validator(mode="after")
    def _validate_bounds(self) -> PreviewRegionBox:
        if (self.x + self.width) > 100.5 or (self.y + self.height) > 100.5:
            raise ValueError(
                "Seçim kutusu (x + width, y + height) %100 görsel sınırını aşamaz."
            )
        return self


class CustomTemplateFieldSpec(BaseModel):
    """Özel şablon reçetesindeki dinamik kampanya form alanı tanımı."""

    model_config = ConfigDict(extra="ignore")

    name: str = Field(..., pattern=r"^[a-z][a-z0-9_]{0,47}$")
    label: str = Field(..., min_length=1, max_length=80)
    type: FieldType
    required: bool = False
    max_chars: int | None = Field(default=None, ge=1, le=600)
    placeholder: str = Field(default="", max_length=160)
    default: str | int | list[str] | None = None

    @field_validator("name", mode="before")
    @classmethod
    def _validate_field_name(cls, value: Any) -> str:
        if not isinstance(value, str):
            raise ValueError("Alan adı (name) metin olmalıdır.")
        cleaned = value.strip()
        if not _FIELD_NAME_RE.match(cleaned):
            raise ValueError(
                f"Geçersiz alan adı '{cleaned}'. Küçük harf ile başlamalı, yalnızca "
                "a-z, 0-9 ve '_' içermelidir (maks. 48 karakter)."
            )
        if cleaned in FORBIDDEN_TEXT_FIELD_NAMES:
            raise ValueError(
                f"Sabit marka alanı '{cleaned}' reçete alanlarında kullanılamaz; "
                "marka bilgileri yalnızca SQLite veritabanından okunur."
            )
        return cleaned

    @field_validator("label", mode="before")
    @classmethod
    def _clean_label(cls, value: Any) -> str:
        if not isinstance(value, str) or not value.strip():
            raise ValueError("Alan etiketi (label) boş olamaz.")
        return value.strip()

    @field_validator("placeholder", mode="before")
    @classmethod
    def _clean_placeholder(cls, value: Any) -> str:
        if value is None:
            return ""
        return str(value).strip()[:160]

    @model_validator(mode="after")
    def _apply_default_max_chars(self) -> CustomTemplateFieldSpec:
        if self.max_chars is None:
            self.max_chars = _DEFAULT_MAX_CHARS_BY_TYPE[self.type]
        return self


class ReelOverlayDefaults(BaseModel):
    """Özel 9:16 Reels şablonları için video giydirme varsayılanları."""

    model_config = ConfigDict(extra="ignore")

    overlay_style: Literal["minimal_bottom", "top_title_and_bottom", "frame_band"] = (
        "top_title_and_bottom"
    )
    include_outro: bool = True
    keep_original_audio: bool = True
    auto_hide_top_title: bool = True
    theme_variant: Literal["navy", "yellow", "light"] = "navy"


class CustomTemplateRecipe(BaseModel):
    """Kod üretmeden özel şablon davranışını tanımlayan JSON reçete sözleşmesi."""

    model_config = ConfigDict(extra="ignore")

    schema_version: Literal[1] = 1
    format: CustomFormat
    engine_mode: CustomEngineMode
    engine_rationale_tr: str = Field(..., min_length=1, max_length=400)
    headline_highlight: HeadlineHighlight = "none"
    footer_style: FooterStyle = "centered_emblem"
    lock_brand_palette: bool = True
    style_reference_ids: list[str] = Field(default_factory=list, max_length=3)
    art_preset: str = Field(default="royal_blue_doodle", min_length=1, max_length=64)
    art_direction_tr: str = Field(default="", max_length=1200)
    art_direction_en: str = Field(default="", max_length=1200)
    fields: list[CustomTemplateFieldSpec] = Field(..., min_length=1, max_length=12)
    sample_values: dict[str, Any] = Field(default_factory=dict)
    overlay_defaults: ReelOverlayDefaults = Field(default_factory=ReelOverlayDefaults)

    @field_validator("engine_rationale_tr", mode="before")
    @classmethod
    def _clean_rationale(cls, value: Any) -> str:
        if not isinstance(value, str) or not value.strip():
            raise ValueError("Motor seçim gerekçesi (engine_rationale_tr) boş olamaz.")
        return value.strip()[:400]

    @field_validator("style_reference_ids", mode="before")
    @classmethod
    def _validate_style_refs(cls, value: Any) -> list[str]:
        if value is None:
            return []
        if not isinstance(value, (list, tuple)):
            raise ValueError("style_reference_ids bir liste olmalıdır.")
        if len(value) > 3:
            raise ValueError("En fazla 3 stil referansı seçilebilir.")
        cleaned: list[str] = []
        for raw_id in value:
            ref_id = style_reference_service._validate_ref_id(str(raw_id or ""))
            if ref_id not in cleaned:
                cleaned.append(ref_id)
        return cleaned

    @field_validator("art_preset", mode="before")
    @classmethod
    def _clean_art_preset(cls, value: Any) -> str:
        cleaned = str(value or "").strip() or "royal_blue_doodle"
        return cleaned[:64]

    @field_validator("art_direction_tr", "art_direction_en", mode="before")
    @classmethod
    def _clean_art_directions(cls, value: Any) -> str:
        if value is None:
            return ""
        return str(value).strip()[:1200]

    @model_validator(mode="after")
    def _validate_recipe_constraints(self) -> CustomTemplateRecipe:
        if self.format == "REELS" and self.engine_mode not in _REELS_ENGINE_MODES:
            raise ValueError(
                "9:16 Reels formatı yalnızca 'video_overlay' motor modu ile uyumludur."
            )
        if self.format == "POST" and self.engine_mode not in _POST_ENGINE_MODES:
            raise ValueError(
                "4:5 Post formatı için 'video_overlay' kullanılamaz; "
                "'ai_full_art', 'vision_layout' veya 'structured_card' seçin."
            )

        seen_names: set[str] = set()
        for field in self.fields:
            if field.name in seen_names:
                raise ValueError(f"Reçetede yinelenen alan adı tespit edildi: '{field.name}'.")
            seen_names.add(field.name)

        self.art_preset = _normalize_art_preset(
            self.art_preset,
            brief_tr=self.art_direction_tr,
        )
        return self


def _validate_brief_tr(brief_tr: str) -> str:
    cleaned = re.sub(r"\s+", " ", str(brief_tr or "")).strip()
    if len(cleaned) < 5:
        raise CustomTemplateValidationError(
            "Türkçe şablon tarifi (brief_tr) en az 5 karakter olmalıdır."
        )
    if len(cleaned) > 2000:
        raise CustomTemplateValidationError(
            "Türkçe şablon tarifi (brief_tr) en fazla 2000 karakter olabilir."
        )
    return cleaned


def _validate_template_name(name: str) -> str:
    cleaned = re.sub(r"\s+", " ", str(name or "")).strip()
    if not cleaned:
        raise CustomTemplateValidationError("Şablon adı boş bırakılamaz.")
    if len(cleaned) > 120:
        raise CustomTemplateValidationError("Şablon adı en fazla 120 karakter olabilir.")
    return cleaned


def _validate_format_and_engine_preference(
    fmt: CustomFormat,
    engine_preference: CustomEnginePreference,
) -> None:
    if engine_preference == "auto":
        return
    if fmt == "REELS" and engine_preference not in _REELS_ENGINE_MODES:
        raise CustomTemplateValidationError(
            "9:16 Reels formatı yalnızca 'video_overlay' (veya 'auto') motor tercihiyle uyumludur."
        )
    if fmt == "POST" and engine_preference not in _POST_ENGINE_MODES:
        raise CustomTemplateValidationError(
            "4:5 Post formatında 'video_overlay' seçilemez; 'auto', 'ai_full_art', "
            "'vision_layout' veya 'structured_card' kullanın."
        )


def _validate_style_reference_ids_input(raw_ids: Iterable[str] | None) -> list[str]:
    if raw_ids is None:
        return []
    items = list(raw_ids)
    if len(items) > 3:
        raise CustomTemplateValidationError("En fazla 3 stil referansı seçilebilir.")
    cleaned: list[str] = []
    for raw in items:
        try:
            ref_id = style_reference_service._validate_ref_id(str(raw or ""))
        except style_reference_service.StyleReferenceValidationError as exc:
            raise CustomTemplateValidationError(str(exc)) from exc
        if ref_id not in cleaned:
            cleaned.append(ref_id)
    return cleaned


def _load_existing_style_references_safe(
    ref_ids: list[str],
    *,
    style_references_dir: Path | None = None,
) -> list[dict[str, Any]]:
    """Kayıtlı/mevcut stil referanslarını yükler; havuzdan silinen ID'lerde çökmez."""
    if not ref_ids:
        return []
    loaded: list[dict[str, Any]] = []
    root = style_reference_service._resolve_root(style_references_dir)
    if not root.is_dir():
        return loaded
    manifest = style_reference_service._load_manifest(root)
    by_name = style_reference_service._manifest_by_filename(manifest)
    for rid in ref_ids[:3]:
        try:
            path = style_reference_service.resolve_style_reference_path(
                rid, style_refs_dir=root, must_exist=True
            )
            item = style_reference_service._serialize_item(path, by_name.get(path.name))
            item["bytes"] = path.read_bytes()
            loaded.append(item)
        except style_reference_service.StyleReferenceError:
            continue
    return loaded


def _choose_engine_mode_from_brief(
    fmt: CustomFormat,
    engine_preference: CustomEnginePreference,
    brief_tr: str,
    name: str,
) -> tuple[CustomEngineMode, str]:
    if fmt == "REELS":
        return (
            "video_overlay",
            "9:16 dikey video formatı seçildiği için kurumsal Reels video giydirme motoru (BrandedReelVideo) seçildi.",
        )
    if engine_preference != "auto":
        rationales = {
            "ai_full_art": "Operatör tercihiyle tam sanat görseli ve gömülü tipografi motoru (ai_full_art) seçildi.",
            "vision_layout": "Operatör tercihiyle akıllı serbest tuval ve deterministik tipografi yerleşim motoru (vision_layout) seçildi.",
            "structured_card": "Operatör tercihiyle düzenli madde/takvim kartı motoru (structured_card) seçildi.",
        }
        return engine_preference, rationales[engine_preference]

    combined = _tr_lower(f"{name} {brief_tr}")
    structured_keywords = (
        "madde",
        "liste",
        "takvim",
        "program",
        "tablo",
        "karşılaştırma",
        "karsilastirma",
        "sıralama",
        "siralama",
        "saat",
        "satır",
        "satir",
        "adım",
        "adim",
        "ders",
        "deneme",
    )
    if any(kw in combined for kw in structured_keywords):
        return (
            "structured_card",
            "Tarifte madde listesi, program veya takvim satırları yer aldığı için yüksek okunaklı yapılandırılmış kart motoru seçildi.",
        )

    full_art_keywords = (
        "tam sanat",
        "komple afiş",
        "komple afis",
        "illüstrasyon",
        "illustrasyon",
        "dergi kapağı",
        "dergi kapagi",
        "gömülü tipografi",
        "gomulu tipografi",
        "yoğun tipografi",
        "yogun tipografi",
        "full art",
        "sanatsal afiş",
        "sanatsal afis",
        "bilet",
        "kupon",
        "rozet",
        "ödül",
        "odul",
        "hediye",
        "kolaj",
        "bursluluk",
        "karmaşık",
        "karmasik",
        "grafik",
        "ticket",
        "coupon",
        "badge",
        "collage",
        "banner",
    )
    if any(kw in combined for kw in full_art_keywords):
        return (
            "ai_full_art",
            "Bilet, rozet, kolaj veya yoğun tipografi içeren afiş yapısı nedeniyle tam sanat motoru (ai_full_art) önerildi.",
        )

    return (
        "vision_layout",
        "Türkçe metinlerin netliğini koruyarak görsel boşluklara akıllı yerleşim sağlayan serbest tuval motoru (vision_layout) seçildi.",
    )


def _infer_headline_highlight(brief_tr: str) -> HeadlineHighlight:
    lowered = _tr_lower(brief_tr)
    if "kırmızı" in lowered or "kirmizi" in lowered:
        return "red_strip"
    if "sarı" in lowered or "sari" in lowered:
        return "yellow_strip"
    return "none"


def _infer_art_preset(
    brief_tr: str,
    name: str,
    *,
    ref_items: Sequence[Mapping[str, Any]] = (),
    templates_dir: Path | None = None,
) -> str:
    combined = _tr_lower(f"{name} {brief_tr}")
    folded = combined.translate(_TR_FOLD_ASCII_MAP)
    if any(
        kw in folded
        for kw in (
            "ozel gun",
            "24 kasim",
            "23 nisan",
            "30 agustos",
            "10 kasim",
            "19 mayis",
            "anma",
            "bayram",
        )
    ):
        return _normalize_art_preset("special_day", templates_dir=templates_dir)
    if any(kw in folded for kw in ("defter", "beyaz zemin", "kolaj", "kagit")):
        return _normalize_art_preset("white_notebook_collage", templates_dir=templates_dir)
    if any(
        kw in folded
        for kw in ("bursluluk", "kampanya", "erken kayit", "duyuru", "kirmizi", "kupon", "bilet", "rozet", "odul", "hediye")
    ):
        return _normalize_art_preset("red_yellow_campaign", templates_dir=templates_dir)
    if any(kw in folded for kw in ("masa", "flatlay", "pusula", "obje", "kronometre")):
        return _normalize_art_preset("conceptual_flatlay", templates_dir=templates_dir)
    if ref_items:
        return _normalize_art_preset(
            "",
            brief_tr=brief_tr,
            name=name,
            ref_items=ref_items,
            templates_dir=templates_dir,
        )
    return _normalize_art_preset("royal_blue_doodle", templates_dir=templates_dir)


def _infer_fields_and_samples(
    *,
    name: str,
    fmt: CustomFormat,
    engine_mode: CustomEngineMode,
    brief_tr: str,
) -> tuple[list[CustomTemplateFieldSpec], dict[str, Any]]:
    combined = _tr_lower(f"{name} {brief_tr}")
    fields: list[CustomTemplateFieldSpec] = []
    samples: dict[str, Any] = {}

    if fmt == "REELS":
        fields.append(
            CustomTemplateFieldSpec(
                name="campaign_topic",
                label="Reels Konu Başlığı",
                type="text",
                required=True,
                max_chars=60,
                placeholder="Örn: YKS Hızlandırma Programı",
            )
        )
        samples["campaign_topic"] = name[:60]
        fields.append(
            CustomTemplateFieldSpec(
                name="key_message",
                label="Ana Mesaj / Vurgu",
                type="textarea",
                required=False,
                max_chars=180,
                placeholder="Videonun öne çıkardığı ana faydayı yazın",
            )
        )
        samples["key_message"] = "Birebir rehberlik ve haftalık deneme analiziyle hedeflerine ulaş."
        if any(kw in combined for kw in ("tarih", "son gün", "son gun", "sınav", "sinav")):
            fields.append(
                CustomTemplateFieldSpec(
                    name="target_date_note",
                    label="Hedef Tarih / Dönem",
                    type="date",
                    required=False,
                    max_chars=32,
                    placeholder="Örn: 2026-12-30",
                )
            )
            samples["target_date_note"] = "2026-12-30"
        return fields, samples

    if engine_mode == "structured_card":
        fields.append(
            CustomTemplateFieldSpec(
                name="campaign_title",
                label="Kart Ana Başlığı",
                type="text",
                required=True,
                max_chars=70,
                placeholder="Örn: Haftalık Deneme Programı",
            )
        )
        samples["campaign_title"] = name[:70]
        fields.append(
            CustomTemplateFieldSpec(
                name="program_items",
                label="Program / Madde Satırları",
                type="list",
                required=True,
                max_chars=400,
                placeholder="Her satıra bir madde yazın",
            )
        )
        samples["program_items"] = [
            "Cumartesi 10:00 — TYT Genel Deneme Sınavı",
            "Pazar 10:00 — AYT Alan Denemesi",
            "Salı 16:30 — Birebir Soru Çözüm & Analiz",
        ]
        if any(kw in combined for kw in ("tarih", "takvim", "saat", "sınav", "sinav")):
            fields.append(
                CustomTemplateFieldSpec(
                    name="event_date",
                    label="Tarih / Dönem",
                    type="date",
                    required=False,
                    max_chars=32,
                    placeholder="Örn: 16 - 17 Ocak",
                )
            )
            samples["event_date"] = "16 - 17 Ocak"
        if any(kw in combined for kw in ("kontenjan", "oran", "indirim", "puan", "sayı", "sayi")):
            fields.append(
                CustomTemplateFieldSpec(
                    name="quota_count",
                    label="Kontenjan / Sayı",
                    type="number",
                    required=False,
                    max_chars=20,
                    placeholder="Örn: 40",
                )
            )
            samples["quota_count"] = 40
        return fields, samples

    fields.append(
        CustomTemplateFieldSpec(
            name="campaign_topic",
            label="Ana Başlık / Kampanya Konusu",
            type="text",
            required=True,
            max_chars=80,
            placeholder="Örn: Yeni Dönem Başarı Kampanyası",
        )
    )
    samples["campaign_topic"] = name[:80]
    fields.append(
        CustomTemplateFieldSpec(
            name="campaign_detail",
            label="Alt Mesaj / Açıklama",
            type="textarea",
            required=False,
            max_chars=220,
            placeholder="Kampanyanın sunduğu temel avantajı özetleyin",
        )
    )
    samples["campaign_detail"] = (
        "Düzenli deneme analizi ve birebir rehberlik desteğiyle sınav sürecinde fark yaratın."
    )
    if any(kw in combined for kw in ("tarih", "sınav", "sinav", "takvim", "son gün", "son gun")):
        fields.append(
            CustomTemplateFieldSpec(
                name="event_date",
                label="Etkinlik / Sınav Tarihi",
                type="date",
                required=False,
                max_chars=32,
                placeholder="Örn: 2026-12-30",
            )
        )
        samples["event_date"] = "2026-12-30"
    if any(kw in combined for kw in ("indirim", "burs", "oran", "kontenjan", "sayı", "sayi", "%")):
        fields.append(
            CustomTemplateFieldSpec(
                name="highlight_number",
                label="Öne Çıkan Oran / Sayı",
                type="number",
                required=False,
                max_chars=20,
                placeholder="Örn: 50",
            )
        )
        samples["highlight_number"] = 50
    return fields, samples


def _build_deterministic_recipe(
    *,
    name: str,
    fmt: CustomFormat,
    engine_preference: CustomEnginePreference,
    brief_tr: str,
    lock_brand_palette: bool,
    footer_style: FooterStyle,
    style_reference_ids: list[str],
    templates_dir: Path | None = None,
) -> CustomTemplateRecipe:
    engine_mode, rationale = _choose_engine_mode_from_brief(
        fmt, engine_preference, brief_tr, name
    )
    highlight = _infer_headline_highlight(brief_tr)
    art_preset = _infer_art_preset(brief_tr, name)
    fields, samples = _infer_fields_and_samples(
        name=name, fmt=fmt, engine_mode=engine_mode, brief_tr=brief_tr
    )

    preset_obj = None
    try:
        preset_obj = art_direction_service.get_art_direction_preset(
            art_preset, templates_dir=templates_dir
        )
    except art_direction_service.ArtDirectionRegistryError:
        try:
            preset_obj = art_direction_service.get_art_direction_preset(art_preset)
        except art_direction_service.ArtDirectionRegistryError:
            preset_obj = None
    preset_en = (
        preset_obj.prompt_directive_en
        if preset_obj is not None
        else "Electric royal blue (#001CA8) and crisp white (#FFFFFF) Turkish education poster."
    )
    palette_en = (
        "Locked to corporate Final VIP palette (#001CA8 electric blue, #E30613 flag red, #FFDE00 yellow, #FFFFFF white)."
        if lock_brand_palette
        else "Flexible balanced palette harmonious with studio brand identity."
    )
    art_direction_tr = (
        f"{brief_tr} — Alt %14 ortalanmış şube imza alanı temiz bırakılır."
    )[:1200]
    art_direction_en = (
        f"{preset_en} {palette_en} Leave bottom 14% center uncluttered for branch lockup."
    )[:1200]

    overlay_defaults = ReelOverlayDefaults()
    lowered_brief = _tr_lower(brief_tr)
    if fmt == "REELS":
        if "sarı" in lowered_brief or "sari" in lowered_brief:
            overlay_defaults.theme_variant = "yellow"
        elif "açık" in lowered_brief or "acik" in lowered_brief or "beyaz" in lowered_brief:
            overlay_defaults.theme_variant = "light"
        if "çerçeve" in lowered_brief or "cerceve" in lowered_brief or "şerit" in lowered_brief:
            overlay_defaults.overlay_style = "frame_band"
        elif "sade" in lowered_brief or "minimal" in lowered_brief:
            overlay_defaults.overlay_style = "minimal_bottom"

    return CustomTemplateRecipe(
        schema_version=1,
        format=fmt,
        engine_mode=engine_mode,
        engine_rationale_tr=rationale,
        headline_highlight=highlight,
        footer_style=footer_style,
        lock_brand_palette=lock_brand_palette,
        style_reference_ids=style_reference_ids,
        art_preset=art_preset,
        art_direction_tr=art_direction_tr,
        art_direction_en=art_direction_en,
        fields=fields,
        sample_values=samples,
        overlay_defaults=overlay_defaults,
    )


def _apply_deterministic_revision(
    base_recipe: CustomTemplateRecipe,
    revision_note: str,
) -> CustomTemplateRecipe:
    note = re.sub(r"\s+", " ", str(revision_note or "")).strip()
    if not note:
        return base_recipe

    lowered = _tr_lower(note)
    updated_data = copy.deepcopy(base_recipe.model_dump(mode="json"))
    fields_list: list[dict[str, Any]] = list(updated_data.get("fields") or [])
    samples: dict[str, Any] = dict(updated_data.get("sample_values") or {})
    existing_names = {str(f.get("name") or "") for f in fields_list}

    # 1. Başlık vurgu şeridi revizeleri
    if any(kw in lowered for kw in ("vurgusuz", "şeridi kaldır", "seridi kaldir", "şerit yok", "serit yok")):
        updated_data["headline_highlight"] = "none"
    elif any(kw in lowered for kw in ("kırmızı", "kirmizi")):
        updated_data["headline_highlight"] = "red_strip"
    elif any(kw in lowered for kw in ("sarı", "sari")):
        updated_data["headline_highlight"] = "yellow_strip"

    # 2. Post motor geçişleri
    if updated_data["format"] == "POST":
        if any(kw in lowered for kw in ("yapılandırılmış kart", "yapilandirilmis kart", "liste kart", "madde kart")):
            updated_data["engine_mode"] = "structured_card"
            updated_data["engine_rationale_tr"] = (
                "Revize notu doğrultusunda yapılandırılmış kart motoruna geçildi."
            )
        elif any(kw in lowered for kw in ("tam sanat", "komple ai", "full art")):
            updated_data["engine_mode"] = "ai_full_art"
            updated_data["engine_rationale_tr"] = (
                "Revize notu doğrultusunda tam sanat motoruna (ai_full_art) geçildi."
            )
        elif any(kw in lowered for kw in ("vision", "serbest tuval")):
            updated_data["engine_mode"] = "vision_layout"
            updated_data["engine_rationale_tr"] = (
                "Revize notu doğrultusunda serbest tuval motoruna (vision_layout) geçildi."
            )

    # 3. Alt imza stili
    if any(kw in lowered for kw in ("ortalanmış", "ortalanmis", "amblem")):
        updated_data["footer_style"] = "centered_emblem"
    elif any(kw in lowered for kw in ("dolu bant", "solid")):
        updated_data["footer_style"] = "solid_bar"
    elif any(kw in lowered for kw in ("hap", "pill")):
        updated_data["footer_style"] = "floating_pill"
    elif any(kw in lowered for kw in ("şeffaf", "seffaf")):
        updated_data["footer_style"] = "minimal_transparent"

    # 4. Marka renk kilidi
    if any(kw in lowered for kw in ("renk kilidini aç", "renk kilidi kapalı", "serbest renk")):
        updated_data["lock_brand_palette"] = False
    elif "renk kilidi" in lowered and ("açık" in lowered or "acik" in lowered or "etkin" in lowered):
        updated_data["lock_brand_palette"] = True

    # 5. Alan ekleme revizeleri
    if ("tarih" in lowered) and ("ekle" in lowered or "alan" in lowered):
        if "event_date" not in existing_names and len(fields_list) < 12:
            fields_list.append(
                {
                    "name": "event_date",
                    "label": "Tarih",
                    "type": "date",
                    "required": False,
                    "max_chars": 32,
                    "placeholder": "Örn: 2026-12-30",
                }
            )
            samples.setdefault("event_date", "2026-12-30")
    if ("liste" in lowered or "madde" in lowered) and ("ekle" in lowered or "alan" in lowered):
        if "extra_items" not in existing_names and len(fields_list) < 12:
            fields_list.append(
                {
                    "name": "extra_items",
                    "label": "Maddeler",
                    "type": "list",
                    "required": False,
                    "max_chars": 400,
                    "placeholder": "Her satıra bir madde yazın",
                }
            )
            samples.setdefault("extra_items", ["Örnek Madde 1", "Örnek Madde 2"])
    if ("sayı" in lowered or "sayi" in lowered or "kontenjan" in lowered) and (
        "ekle" in lowered or "alan" in lowered
    ):
        if "target_number" not in existing_names and len(fields_list) < 12:
            fields_list.append(
                {
                    "name": "target_number",
                    "label": "Kontenjan / Sayı",
                    "type": "number",
                    "required": False,
                    "max_chars": 20,
                    "placeholder": "Örn: 30",
                }
            )
            samples.setdefault("target_number", 30)

    updated_data["fields"] = fields_list
    updated_data["sample_values"] = samples

    existing_dir_tr = str(updated_data.get("art_direction_tr") or "").strip()
    revision_suffix = f"Revize: {note}"
    if revision_suffix not in existing_dir_tr:
        combined_tr = f"{existing_dir_tr} | {revision_suffix}".strip(" |")
        updated_data["art_direction_tr"] = combined_tr[:1200]

    existing_dir_en = str(updated_data.get("art_direction_en") or "").strip()
    combined_en = f"{existing_dir_en} Revision instruction (TR): {note}".strip()
    updated_data["art_direction_en"] = combined_en[:1200]

    return CustomTemplateRecipe.model_validate(updated_data)


def _design_with_gemini(
    *,
    name: str,
    fmt: CustomFormat,
    engine_preference: CustomEnginePreference,
    brief_tr: str,
    lock_brand_palette: bool,
    footer_style: FooterStyle,
    style_reference_ids: list[str],
    current_recipe: CustomTemplateRecipe | None,
    revision_note: str | None,
    settings: Settings,
    client: Any | None,
    style_references_dir: Path | None,
    templates_dir: Path | None,
) -> CustomTemplateRecipe:
    from google.genai import types

    active_client = client or google_ai_service.create_genai_client(settings)
    text_model = (settings.gemini_text_model or app_config.DEFAULT_GEMINI_TEXT_MODEL).strip()

    brand_dna = art_direction_service.load_brand_dna(templates_dir=templates_dir)
    brand_dna_summary = (
        json.dumps(brand_dna, ensure_ascii=False)
        if lock_brand_palette and brand_dna
        else "Marka Renk Kilidi kapalı; ancak yüksek kontrast ve okunaklılık korunmalıdır."
    )

    ref_items = _load_existing_style_references_safe(
        style_reference_ids,
        style_references_dir=style_references_dir,
    )
    ref_parts: list[Any] = []
    for item in ref_items:
        raw_bytes = item.get("bytes")
        if isinstance(raw_bytes, (bytes, bytearray)) and raw_bytes:
            ref_parts.append(
                types.Part.from_bytes(
                    data=bytes(raw_bytes),
                    mime_type=str(item.get("mime_type") or "image/jpeg"),
                )
            )

    allowed_modes = (
        sorted(_REELS_ENGINE_MODES) if fmt == "REELS" else sorted(_POST_ENGINE_MODES)
    )
    primary_preset_ids, _alias_map, _cat_map = _load_valid_art_presets(templates_dir)
    allowed_presets = sorted(primary_preset_ids)
    anti_clone_instruction = (
        "REFERANS KLONLAMA YASAĞI (KESİN KURAL): Ekli stil referansı görselleri YALNIZCA "
        "renk paleti, ışık enerjisi, vurgu şeridi ve grafik işçiliği (doodle/kolaj ruhu) ilhamı içindir. "
        "Referans afişlerdeki eski başlıkları, sloganları, alt metinleri, cümleleri, kişileri/yüzleri, "
        "pozları, kıyafetleri ve birebir sahne objelerini ASLA `fields`, `sample_values`, `art_direction_tr` "
        "veya `art_direction_en` içine kopyalama. Tüm form alanlarını, örnek metinleri ve görsel sahne "
        "kurgusunu %100 kullanıcının `brief_tr` ve `template_name` girdisinden sıfırdan özgün tasarla. "
    )
    engine_guidance_instruction = (
        "MOTOR SEÇİM KURALI: Bilet, kupon, rozet, ödül, kolaj, bursluluk duyurusu, karmaşık grafik "
        "veya yoğun tipografi içeren afişlerde `engine_mode` varsayılan olarak `'ai_full_art'` seç. "
        "Sadece sade/temiz fotoğraf üstüne kısa başlık ve alt bilgi isteniyorsa `'vision_layout'`, "
        "madde listesi/ders programı/takvim satırları gerekiyorsa `'structured_card'` seç. "
    ) if fmt == "POST" else ""
    preset_whitelist_instruction = (
        f"GEÇERLİ `art_preset` ANAHTARLARI (KESİN WHITELIST): Yalnızca {allowed_presets} listesinden "
        "birebir bir anahtar seç; ASLA bu listede olmayan yeni İngilizce anahtar uydurma. "
        "Hiçbiri tam uymuyorsa `'custom_free'` seç. "
    )
    system_instruction = (
        "Sen Final VIP Eğitim Kurumları için sosyal medya şablon mimarısın. "
        "Görevin kullanıcının Türkçe tarifinden yapılandırılmış `CustomTemplateRecipe` JSON üretmektir. "
        f"Format: '{fmt}'. İzin verilen engine_mode değerleri: {allowed_modes}. "
        f"{engine_guidance_instruction}"
        f"{preset_whitelist_instruction}"
        "Sabit marka alanları (display_name, phone, phone_primary, logo_path, primary_color, secondary_color, "
        "address, application_url, brand_tagline vb.) ASLA `fields` içine konulmaz; bunlar SQLite'tan gelir. "
        "Desteklenen alan tipleri: text, textarea, list, number, date. "
        f"{anti_clone_instruction}"
        f"Marka Görsel DNA kuralı: {brand_dna_summary}. "
        "Yalnızca geçerli JSON döndür."
    )

    user_payload: dict[str, Any] = {
        "template_name": name,
        "format": fmt,
        "engine_preference": engine_preference,
        "brief_tr": brief_tr,
        "lock_brand_palette": lock_brand_palette,
        "footer_style": footer_style,
        "style_reference_ids": style_reference_ids,
    }
    if current_recipe is not None:
        user_payload["current_recipe"] = current_recipe.model_dump(mode="json")
    if revision_note and revision_note.strip():
        user_payload["revision_note"] = revision_note.strip()

    prompt_text = json.dumps(user_payload, ensure_ascii=False)
    contents: Any = [*ref_parts, prompt_text] if ref_parts else prompt_text
    sanitized_schema = _sanitize_gemini_schema(CustomTemplateRecipe.model_json_schema())
    props_map = sanitized_schema.get("properties")
    if isinstance(props_map, dict) and "sample_values" in props_map:
        props_map["sample_values"] = {
            "type": "string",
            "description": "JSON object string mapping field names to realistic Turkish sample values.",
        }

    response = active_client.models.generate_content(
        model=text_model,
        contents=contents,
        config=types.GenerateContentConfig(
            system_instruction=system_instruction,
            response_mime_type="application/json",
            response_schema=sanitized_schema,
            temperature=0.35,
        ),
    )

    raw_text = getattr(response, "text", None)
    if not isinstance(raw_text, str) or not raw_text.strip():
        raise ValueError("Gemini yanıtında geçerli JSON metni bulunamadı.")

    cleaned_json = _CODE_FENCE_RE.sub("", raw_text.strip()).strip()
    decoded = json.loads(cleaned_json)
    if not isinstance(decoded, dict):
        raise ValueError("Gemini yanıtı JSON nesnesi olmalıdır.")

    raw_samples = decoded.get("sample_values")
    if isinstance(raw_samples, str):
        stripped_samples = raw_samples.strip()
        if stripped_samples:
            try:
                parsed_samples = json.loads(stripped_samples)
                decoded["sample_values"] = parsed_samples if isinstance(parsed_samples, dict) else {}
            except json.JSONDecodeError:
                decoded["sample_values"] = {}
        else:
            decoded["sample_values"] = {}
    elif not isinstance(raw_samples, dict):
        decoded["sample_values"] = {}

    # İstemci tarafından sabitlenen uyumluluk kurallarını güvenceye al
    decoded["schema_version"] = 1
    decoded["format"] = fmt
    if engine_preference != "auto":
        decoded["engine_mode"] = engine_preference
    elif fmt == "REELS":
        decoded["engine_mode"] = "video_overlay"
    decoded["style_reference_ids"] = style_reference_ids
    if current_recipe is None:
        decoded["lock_brand_palette"] = lock_brand_palette
        decoded["footer_style"] = footer_style

    decoded = _guard_reference_cloning(
        decoded,
        ref_items=ref_items,
        brief_tr=brief_tr,
        name=name,
    )
    decoded["art_preset"] = _normalize_art_preset(
        decoded.get("art_preset"),
        brief_tr=brief_tr,
        name=name,
        ref_items=ref_items,
        templates_dir=templates_dir,
    )

    return CustomTemplateRecipe.model_validate(decoded)


def design_template_draft(
    *,
    name: str,
    format: CustomFormat = "POST",
    engine_preference: CustomEnginePreference = "auto",
    brief_tr: str,
    lock_brand_palette: bool = True,
    footer_style: FooterStyle = "centered_emblem",
    style_reference_ids: Iterable[str] = (),
    current_recipe: CustomTemplateRecipe | Mapping[str, Any] | None = None,
    revision_note: str | None = None,
    existing_codes: Iterable[str] | None = None,
    settings: Settings | None = None,
    client: Any | None = None,
    style_references_dir: Path | None = None,
    templates_dir: Path | None = None,
) -> dict[str, Any]:
    """Türkçe tariften AI veya deterministik mock destekli özel şablon reçete taslağı üretir."""
    clean_name = _validate_template_name(name)
    clean_brief = _validate_brief_tr(brief_tr)
    _validate_format_and_engine_preference(format, engine_preference)
    clean_refs = _validate_style_reference_ids_input(style_reference_ids)

    parsed_current: CustomTemplateRecipe | None = None
    if current_recipe is not None:
        try:
            parsed_current = (
                current_recipe
                if isinstance(current_recipe, CustomTemplateRecipe)
                else CustomTemplateRecipe.model_validate(dict(current_recipe))
            )
            normalized_curr_preset = _normalize_art_preset(
                parsed_current.art_preset,
                brief_tr=clean_brief,
                name=clean_name,
                templates_dir=templates_dir,
            )
            if normalized_curr_preset != parsed_current.art_preset:
                parsed_current = parsed_current.model_copy(
                    update={"art_preset": normalized_curr_preset}
                )
        except ValidationError as exc:
            raise CustomTemplateValidationError(f"Mevcut reçete geçersiz: {exc}") from exc

    active_settings = settings or get_settings()
    provider_name = active_settings.llm_provider
    fallback_used = False
    fallback_reason: str | None = None

    if parsed_current is not None and revision_note and revision_note.strip():
        deterministic_recipe = _apply_deterministic_revision(
            parsed_current, revision_note.strip()
        )
    elif parsed_current is not None:
        deterministic_recipe = parsed_current
    else:
        deterministic_recipe = _build_deterministic_recipe(
            name=clean_name,
            fmt=format,
            engine_preference=engine_preference,
            brief_tr=clean_brief,
            lock_brand_palette=lock_brand_palette,
            footer_style=footer_style,
            style_reference_ids=clean_refs,
            templates_dir=templates_dir,
        )

    final_recipe = deterministic_recipe
    if provider_name == "gemini":
        try:
            final_recipe = _design_with_gemini(
                name=clean_name,
                fmt=format,
                engine_preference=engine_preference,
                brief_tr=clean_brief,
                lock_brand_palette=lock_brand_palette,
                footer_style=footer_style,
                style_reference_ids=clean_refs,
                current_recipe=parsed_current,
                revision_note=revision_note,
                settings=active_settings,
                client=client,
                style_references_dir=style_references_dir,
                templates_dir=templates_dir,
            )
        except Exception as exc:
            fallback_used = True
            fallback_reason = str(exc)[:280]
            final_recipe = deterministic_recipe

    ref_items_for_norm = _load_existing_style_references_safe(
        clean_refs,
        style_references_dir=style_references_dir,
    )
    normalized_final_preset = _normalize_art_preset(
        final_recipe.art_preset,
        brief_tr=clean_brief,
        name=clean_name,
        ref_items=ref_items_for_norm,
        templates_dir=templates_dir,
    )
    if normalized_final_preset != final_recipe.art_preset:
        final_recipe = final_recipe.model_copy(
            update={"art_preset": normalized_final_preset}
        )

    suggested_code = slugify_custom_code(clean_name, existing_codes=existing_codes)
    render_engine = "BrandedReelVideo" if final_recipe.format == "REELS" else "AgencyPosterPost"
    return {
        "ok": True,
        "provider": provider_name,
        "fallback_used": fallback_used,
        "fallback_reason": fallback_reason,
        "suggested_code": suggested_code,
        "render_engine": render_engine,
        "recipe": final_recipe.model_dump(mode="json"),
    }


def _atomic_write_bytes(target_path: Path, payload: bytes) -> None:
    target_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=target_path.parent,
            prefix=".custom_tpl_tmp_",
            suffix=".tmp",
            delete=False,
        ) as tmp_file:
            tmp_path = Path(tmp_file.name)
            tmp_file.write(payload)
            tmp_file.flush()
        os.replace(tmp_path, target_path)
    except Exception:
        if tmp_path is not None and tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


def _resolve_custom_previews_root(custom_previews_dir: Path | None = None) -> Path:
    if custom_previews_dir is not None:
        return Path(custom_previews_dir).resolve()
    if CUSTOM_TEMPLATE_PREVIEWS_DIR != _DEFAULT_CUSTOM_TEMPLATE_PREVIEWS_DIR:
        return Path(CUSTOM_TEMPLATE_PREVIEWS_DIR).resolve()
    return Path(app_config.CUSTOM_TEMPLATE_PREVIEWS_DIR).resolve()


def _format_preview_image_path(target_path: Path, *, base_dir: Path | None = None) -> str:
    resolved_base = Path(base_dir if base_dir is not None else app_config.BASE_DIR).resolve()
    resolved_target = target_path.resolve()
    if resolved_target.is_relative_to(resolved_base):
        return resolved_target.relative_to(resolved_base).as_posix()
    return resolved_target.name


def _resolve_safe_preview_path(
    preview_image_path: str | Path,
    *,
    custom_previews_dir: Path | None = None,
    base_dir: Path | None = None,
    prefer_raw: bool = True,
) -> Path:
    """Düzenleme ve kadraj işlemleri için `CUSTOM_TEMPLATE_PREVIEWS_DIR` altında güvenli kaynak yol çözer.

    - `..`, harici mutlak yollar, yetkisiz dizinler veya var olmayan dosyalar için `400` fırlatır.
    - Çift logo oluşumunu engellemek için eşleşen `<stem>_raw.jpg` varsa onu döndürür.
    """
    raw = str(preview_image_path or "").strip()
    if not raw or "\x00" in raw:
        raise CustomTemplatePreviewPathError("Önizleme dosya yolu boş veya geçersiz.")

    normalized_slashes = raw.replace("\\", "/")
    if ".." in normalized_slashes.split("/") or ".." in raw:
        raise CustomTemplatePreviewPathError(
            "Geçersiz önizleme yolu: üst dizin geçişine ('..') izin verilmez."
        )

    root = _resolve_custom_previews_root(custom_previews_dir)
    resolved_base = Path(base_dir if base_dir is not None else app_config.BASE_DIR).resolve()
    raw_path = Path(raw)

    if raw_path.is_absolute():
        candidate = raw_path.resolve()
    elif len(Path(normalized_slashes).parts) == 1:
        candidate = (root / normalized_slashes).resolve()
    else:
        rel_parts = Path(normalized_slashes).parts
        base_candidate = (resolved_base / raw_path).resolve()
        if base_candidate.is_relative_to(root):
            candidate = base_candidate
        elif rel_parts[:3] == ("data", "tmp", "custom_template_previews") and len(rel_parts) == 4:
            candidate = (root / rel_parts[3]).resolve()
        else:
            candidate = base_candidate

    if not candidate.is_relative_to(root) or candidate.parent != root:
        raise CustomTemplatePreviewPathError(
            "Yetkisiz önizleme yolu: yalnızca geçici özel şablon önizleme dizini altındaki dosyalar düzenlenebilir."
        )
    if candidate.suffix.lower() not in _VALID_PREVIEW_SUFFIXES:
        raise CustomTemplatePreviewPathError("Desteklenmeyen önizleme dosya uzantısı.")
    if not candidate.is_file():
        raise CustomTemplatePreviewPathError(
            f"Düzenlenecek önizleme dosyası bulunamadı: '{candidate.name}'."
        )

    if prefer_raw and not candidate.stem.endswith("_raw"):
        raw_candidate = (candidate.parent / f"{candidate.stem}_raw.jpg").resolve()
        if (
            raw_candidate.is_relative_to(root)
            and raw_candidate.parent == root
            and raw_candidate.is_file()
        ):
            return raw_candidate

    return candidate


def resolve_custom_preview_path(
    filename: str,
    *,
    custom_previews_dir: Path | None = None,
    must_exist: bool = True,
) -> Path:
    """`data/tmp/custom_template_previews/` için katı path-traversal korumalı dosya yolu çözer."""
    raw = str(filename or "").strip()
    if (
        not raw
        or "\x00" in raw
        or "/" in raw
        or "\\" in raw
        or ".." in raw
        or not _PREVIEW_FILENAME_RE.match(raw)
    ):
        raise CustomTemplatePreviewForbiddenError("Yetkisiz özel şablon önizleme dosya yolu.")

    root = _resolve_custom_previews_root(custom_previews_dir)
    candidate = (root / raw).resolve()
    if not candidate.is_relative_to(root) or candidate.parent != root:
        raise CustomTemplatePreviewForbiddenError("Yetkisiz özel şablon önizleme dosya yolu.")

    if must_exist and not candidate.is_file():
        raise CustomTemplatePreviewNotFoundError(
            f"Özel şablon prova görseli bulunamadı: '{raw}'."
        )
    return candidate


def _load_tr_font(size: int, *, bold: bool = False) -> Any:
    candidates = (
        [
            "C:/Windows/Fonts/segoeuib.ttf",
            "C:/Windows/Fonts/arialbd.ttf",
            "C:/Windows/Fonts/calibrib.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        ]
        if bold
        else [
            "C:/Windows/Fonts/segoeui.ttf",
            "C:/Windows/Fonts/arial.ttf",
            "C:/Windows/Fonts/calibri.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        ]
    )
    for font_path in candidates:
        if Path(font_path).is_file():
            try:
                return ImageFont.truetype(font_path, size)
            except OSError:
                continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def _wrap_text_to_width(
    draw: ImageDraw.ImageDraw,
    text: str,
    font: Any,
    max_width: int,
    *,
    max_lines: int = 4,
) -> list[str]:
    words = re.sub(r"\s+", " ", str(text or "")).strip().split(" ")
    words = [w for w in words if w]
    if not words:
        return []
    lines: list[str] = []
    current = words[0]
    for word in words[1:]:
        candidate = f"{current} {word}"
        bbox = draw.textbbox((0, 0), candidate, font=font)
        if (bbox[2] - bbox[0]) <= max_width:
            current = candidate
        else:
            lines.append(current)
            current = word
            if len(lines) >= max_lines:
                break
    if len(lines) < max_lines and current:
        lines.append(current)
    return lines[:max_lines]


def _pick_sample_branch_for_proof(conn: sqlite3.Connection | None) -> BranchAccount:
    if conn is not None:
        try:
            row = conn.execute(
                """
                SELECT * FROM branch_accounts
                WHERE is_active = 1
                ORDER BY id ASC
                LIMIT 1
                """
            ).fetchone()
            if row is None:
                row = conn.execute(
                    "SELECT * FROM branch_accounts ORDER BY id ASC LIMIT 1"
                ).fetchone()
            if row is not None:
                return BranchAccount.from_row(row)
        except sqlite3.Error:
            pass
    now = datetime.now(timezone.utc)
    return BranchAccount(
        id=0,
        slug="ornek-sube",
        handle="finalvipkurs",
        display_name="Final VIP Kurs Örnek Şube",
        city="Ankara",
        district="Çankaya",
        phone="0312 000 00 00",
        phone_primary="0312 000 00 00",
        brand_tagline="final eğitim kurumları",
        primary_color="#001CA8",
        secondary_color="#FFDE00",
        font_family="Inter",
        is_active=True,
        created_at=now,
        updated_at=now,
    )


def _extract_proof_hierarchy(
    recipe: CustomTemplateRecipe,
    sample_values: Mapping[str, Any],
    name: str,
) -> dict[str, Any]:
    """Reçetedeki tüm anlamlı alanları (başlık, rozet, alt mesaj, meta satırlar, CTA, liste) hiyerarşik çıkarır."""
    merged: dict[str, Any] = {**dict(recipe.sample_values), **dict(sample_values)}
    headline_text = ""
    badge_text = ""
    subtext_text = ""
    cta_text = ""
    date_parts: list[str] = []
    meta_parts: list[str] = []
    list_items: list[str] = []
    used_keys: set[str] = set()

    for key in ("headline", "shared_headline", "campaign_topic", "campaign_title", "overlay_title"):
        raw = merged.get(key)
        if isinstance(raw, str) and raw.strip():
            headline_text = raw.strip()
            used_keys.add(key)
            break

    headline_parts: list[str] = []
    if not headline_text:
        for field in recipe.fields:
            if field.type == "text" and "headline" in field.name:
                val = merged.get(field.name)
                if val is not None and str(val).strip():
                    headline_parts.append(str(val).strip())
                    used_keys.add(field.name)
        if headline_parts:
            headline_text = " ".join(headline_parts)

    def _field_str(val: Any) -> str:
        if isinstance(val, (int, float)):
            return str(val)
        return re.sub(r"\s+", " ", str(val or "")).strip()

    def _matches_any(text: str, terms: tuple[str, ...]) -> bool:
        folded = _tr_lower(text).translate(_TR_FOLD_ASCII_MAP)
        return any(t in folded for t in terms)

    for field in recipe.fields:
        val = merged.get(field.name)
        if val is None:
            continue
        if field.type == "list":
            if isinstance(val, list):
                list_items.extend(str(item).strip() for item in val if str(item).strip())
            elif isinstance(val, str):
                list_items.extend(line.strip() for line in val.splitlines() if line.strip())
            used_keys.add(field.name)
            continue

        text_val = _field_str(val)
        if not text_val:
            continue
        if field.name in used_keys or text_val == headline_text:
            used_keys.add(field.name)
            continue

        hint = f"{field.name} {field.label}"
        if not headline_text and field.type == "text":
            headline_text = text_val
            used_keys.add(field.name)
        elif not badge_text and _matches_any(hint, ("badge", "rozet", "odul", "prize", "reward", "hediye", "vurgu")):
            badge_text = text_val
            used_keys.add(field.name)
        elif not cta_text and _matches_any(hint, ("cta", "cagri", "basvuru", "hemen", "ara")):
            cta_text = text_val
            used_keys.add(field.name)
        elif field.type == "date" or _matches_any(hint, ("date", "tarih", "day", "gun", "saat", "donem")):
            if text_val not in date_parts:
                date_parts.append(text_val)
            used_keys.add(field.name)
        elif not subtext_text and field.type == "textarea":
            subtext_text = text_val
            used_keys.add(field.name)
        else:
            if text_val not in meta_parts:
                meta_parts.append(text_val)
            used_keys.add(field.name)

    # Reçete alan listesi dışında sample_values içinde kalmış önemli anahtarları da koru
    for extra_key, raw_val in merged.items():
        if extra_key in used_keys or extra_key in _DESIGN_CONFIG_FIELD_NAMES:
            continue
        if extra_key in ("bullet_list", "rows"):
            if not list_items:
                if isinstance(raw_val, list):
                    list_items.extend(str(item).strip() for item in raw_val if str(item).strip())
                elif isinstance(raw_val, str) and raw_val.strip():
                    list_items.extend(line.strip() for line in raw_val.splitlines() if line.strip())
            continue
        if isinstance(raw_val, (bool, dict, list)):
            continue
        extra_str = _field_str(raw_val)
        if not extra_str or extra_str == headline_text:
            continue
        if not badge_text and _matches_any(extra_key, ("badge", "rozet", "odul", "prize", "reward")):
            badge_text = extra_str
        elif not cta_text and _matches_any(extra_key, ("cta", "cagri")):
            cta_text = extra_str
        elif not subtext_text and extra_key in ("subheadline", "subtext", "campaign_detail"):
            subtext_text = extra_str
        elif _matches_any(extra_key, ("date", "tarih", "day", "gun")) and extra_str not in date_parts:
            date_parts.append(extra_str)

    if not headline_text:
        headline_text = name.strip() or "Özel Şablon Örneği"

    meta_lines: list[str] = []
    if date_parts:
        meta_lines.append(" · ".join(date_parts[:2]))
    for part in meta_parts:
        if part not in meta_lines and part != subtext_text:
            meta_lines.append(part)

    if not subtext_text:
        if meta_lines:
            subtext_text = meta_lines.pop(0)
        elif cta_text:
            subtext_text = cta_text
        else:
            subtext_text = "Birebir rehberlik ve planlı çalışma sistemiyle hedeflerine ulaş."

    return {
        "headline": headline_text,
        "badge": badge_text,
        "subtext": subtext_text,
        "meta_lines": meta_lines[:4],
        "cta": cta_text,
        "list_items": list_items[:6],
    }


def _extract_proof_copy(
    recipe: CustomTemplateRecipe,
    sample_values: Mapping[str, Any],
    name: str,
) -> tuple[str, str, list[str]]:
    hierarchy = _extract_proof_hierarchy(recipe, sample_values, name)
    sub_parts: list[str] = []
    for line in hierarchy["meta_lines"]:
        if line and line not in sub_parts:
            sub_parts.append(line)
    if hierarchy["subtext"] and hierarchy["subtext"] not in sub_parts:
        sub_parts.insert(0, hierarchy["subtext"])
    if hierarchy.get("badge") and hierarchy["badge"] not in sub_parts and hierarchy["badge"] != hierarchy["headline"]:
        sub_parts.append(str(hierarchy["badge"]))
    if hierarchy["cta"] and hierarchy["cta"] not in sub_parts:
        sub_parts.append(hierarchy["cta"])
    combined_subtext = " · ".join(p for p in sub_parts if p)[:220]
    return hierarchy["headline"], combined_subtext, hierarchy["list_items"]


_LIGHT_ART_PRESETS: frozenset[str] = frozenset(
    {"white_notebook_collage", "special_day", "paper_collage"}
)


def _is_light_recipe_background(recipe: CustomTemplateRecipe) -> bool:
    return (
        recipe.art_preset in _LIGHT_ART_PRESETS
        or (recipe.format == "REELS" and recipe.overlay_defaults.theme_variant == "light")
    )


def detect_light_footer_background(
    img: Image.Image | None,
    recipe: CustomTemplateRecipe,
) -> bool:
    """Alt %14 imza bandının gerçek ortalama piksel parlaklığı (luma) ve `art_preset` ile açık/koyu zemini çözer."""
    preset_light = _is_light_recipe_background(recipe)
    if img is None:
        return preset_light
    try:
        width, height = img.size
        if width <= 0 or height <= 0:
            return preset_light
        left = int(width * 0.08)
        right = max(left + 1, int(width * 0.92))
        top = int(height * 0.86)
        bottom = max(top + 1, height)
        footer_gray = img.crop((left, top, right, bottom)).convert("L")
        mean_luma = float(ImageStat.Stat(footer_gray).mean[0])
        if mean_luma >= 145.0:
            return True
        if mean_luma <= 115.0:
            return False
        return preset_light
    except Exception:
        return preset_light


def _render_remotion_proof_with_reason(
    raw_img: Image.Image | None,
    recipe: CustomTemplateRecipe,
    *,
    name: str,
    sample_values: Mapping[str, Any],
    branch: BranchAccount,
    is_light_bg: bool,
    settings: Settings | None = None,
    renderer: Any | None = None,
    custom_previews_dir: Path | None = None,
    base_dir: Path | None = None,
) -> tuple[Image.Image | None, str | None]:
    """Canlı modda (`llm_provider=='gemini'`) Post provalarını gerçek Remotion `AgencyPosterPost` ile üretir.

    Hata durumunda nedeni loglar ve `(None, reason)` döndürür.
    """
    active_settings = settings or get_settings()
    if active_settings.llm_provider != "gemini" or recipe.format != "POST":
        return None, None

    from app.db.models import ConceptTemplateRecord, ContentJob, JobStatus
    from app.services import vision_layout_service
    from app.services.render_worker import RemotionRenderer
    from app.services.variation_agent import build_brand_props

    active_renderer = renderer
    if active_renderer is None or not getattr(active_renderer, "produces_real_media", False):
        resolved_base = Path(base_dir) if base_dir is not None else Path(app_config.BASE_DIR)
        active_renderer = RemotionRenderer(
            renderer_dir=app_config.RENDERER_DIR,
            base_dir=resolved_base,
        )

    hierarchy = _extract_proof_hierarchy(recipe, sample_values, name)
    headline_text, subtext_text, list_items = _extract_proof_copy(recipe, sample_values, name)
    badge_text = str(hierarchy.get("badge") or "").strip()
    now = datetime.now(timezone.utc)
    proof_code = slugify_custom_code(name)
    manifest = build_manifest_from_recipe(
        code=proof_code,
        name=name,
        recipe=recipe,
        brief_tr=recipe.art_direction_tr or name,
        activate_immediately=True,
    )
    tpl_record = ConceptTemplateRecord(
        id=0,
        code=proof_code,
        name=name,
        version="1.0.0",
        media_type=MediaType.POST,
        width=1080,
        height=1350,
        duration_seconds=0.0,
        fps=30,
        manifest=manifest.model_dump(mode="json"),
        manifest_path=None,
        origin="custom",
        recipe=recipe.model_dump(mode="json"),
        render_engine="AgencyPosterPost",
        brief_tr=recipe.art_direction_tr or name,
        is_active=True,
        overflow_validated=True,
        visual_approved=True,
        created_at=now,
        updated_at=now,
    )
    text_fields_payload: dict[str, str] = {
        "headline": headline_text,
        "subheadline": subtext_text,
    }
    if badge_text:
        text_fields_payload["badge_text"] = badge_text

    dummy_job = ContentJob(
        id=0,
        batch_id=0,
        branch_id=branch.id or 0,
        status=JobStatus.METIN_HAZIR,
        text_fields=text_fields_payload,
        created_at=now,
        updated_at=now,
    )

    tmp_dir_root = _resolve_custom_previews_root(custom_previews_dir)
    tmp_dir_root.mkdir(parents=True, exist_ok=True)
    tmp_raw_path: Path | None = None
    tmp_out_path: Path | None = None
    try:
        bg_path_str: str | None = None
        free_layout: dict[str, Any] | None = None
        if raw_img is not None:
            with tempfile.NamedTemporaryFile(
                dir=tmp_dir_root,
                prefix=".remotion_proof_raw_",
                suffix=".png",
                delete=False,
            ) as tmp_raw:
                tmp_raw_path = Path(tmp_raw.name)
                raw_img.convert("RGB").save(tmp_raw, format="PNG")
            bg_path_str = str(tmp_raw_path)
            if recipe.engine_mode == "vision_layout":
                try:
                    free_layout = vision_layout_service.analyze_image_for_layout(
                        tmp_raw_path,
                        headline=headline_text,
                        subtext=subtext_text,
                        lock_brand_palette=recipe.lock_brand_palette,
                        primary_color=branch.primary_color,
                        secondary_color=branch.secondary_color,
                        settings=active_settings,
                    )
                except Exception as layout_exc:
                    logger.warning(
                        "Vision layout analizi başarısız; yerel yerleşim yedeği ile Remotion devam ediyor: %s",
                        layout_exc,
                    )
                    free_layout = vision_layout_service.analyze_image_locally(
                        tmp_raw_path,
                        headline=headline_text,
                        subtext=subtext_text,
                        lock_brand_palette=recipe.lock_brand_palette,
                        primary_color=branch.primary_color,
                        secondary_color=branch.secondary_color,
                    )

        shared_params: dict[str, Any] = {
            **dict(recipe.sample_values),
            **dict(sample_values),
            "engine_mode": recipe.engine_mode,
            "agency_mode": "ai_full_art" if recipe.engine_mode == "ai_full_art" else "vision_layout",
            "headline_highlight": recipe.headline_highlight,
            "footer_style": recipe.footer_style,
            "lock_brand_palette": recipe.lock_brand_palette,
            "art_preset": recipe.art_preset,
            "background_tone": "light" if is_light_bg else "navy",
        }
        if list_items:
            shared_params.setdefault("bullet_list", list_items)

        layout_overrides: dict[str, Any] = {
            "version": 1,
            "engineMode": recipe.engine_mode,
            "agencyMode": "ai_full_art" if recipe.engine_mode == "ai_full_art" else "vision_layout",
            "headlineHighlight": recipe.headline_highlight,
            "artPreset": recipe.art_preset,
            "footerStyle": recipe.footer_style,
            "logoTone": "dark" if is_light_bg else "light",
            "showTextOverlay": recipe.engine_mode != "ai_full_art",
        }
        if free_layout is not None:
            layout_overrides["freeLayout"] = free_layout

        props: dict[str, Any] = {
            "shared_params": shared_params,
            "text_fields": text_fields_payload,
            "brand_props": build_brand_props(branch, shared_params=shared_params),
            "layout_overrides": layout_overrides,
        }
        if bg_path_str:
            props["background_image"] = bg_path_str

        tmp_out_path = tmp_dir_root / f".remotion_proof_out_{uuid.uuid4().hex[:10]}.jpg"
        active_renderer.render_still_frame(
            job=dummy_job,
            template=tpl_record,
            props=props,
            output_path=tmp_out_path,
            frame=0,
        )
        if not tmp_out_path.is_file() or tmp_out_path.stat().st_size == 0:
            logger.warning(
                "Remotion prova çıktısı oluşturulamadı veya boş (engine=%s, path=%s)",
                recipe.engine_mode,
                tmp_out_path,
            )
            return None, "Remotion boş çıktı üretti."
        with Image.open(tmp_out_path) as rendered:
            return rendered.convert("RGB").copy(), None
    except Exception as exc:
        reason = str(exc)[:280]
        logger.warning(
            "Remotion prova render hatası; Pillow yedeğine düşülüyor (engine=%s): %s",
            recipe.engine_mode,
            reason,
            exc_info=True,
        )
        return None, reason
    finally:
        if tmp_raw_path is not None and tmp_raw_path.exists():
            tmp_raw_path.unlink(missing_ok=True)
        if tmp_out_path is not None and tmp_out_path.exists():
            tmp_out_path.unlink(missing_ok=True)


def _render_remotion_proof_image(
    raw_img: Image.Image | None,
    recipe: CustomTemplateRecipe,
    *,
    name: str,
    sample_values: Mapping[str, Any],
    branch: BranchAccount,
    is_light_bg: bool,
    settings: Settings | None = None,
    renderer: Any | None = None,
    custom_previews_dir: Path | None = None,
    base_dir: Path | None = None,
) -> Image.Image | None:
    """Canlı modda (`llm_provider=='gemini'`) Post provalarını gerçek Remotion `AgencyPosterPost` ile üretir."""
    rendered_img, _reason = _render_remotion_proof_with_reason(
        raw_img,
        recipe,
        name=name,
        sample_values=sample_values,
        branch=branch,
        is_light_bg=is_light_bg,
        settings=settings,
        renderer=renderer,
        custom_previews_dir=custom_previews_dir,
        base_dir=base_dir,
    )
    return rendered_img


def _composite_branch_footer(
    img: Image.Image,
    branch: BranchAccount,
    *,
    footer_style: FooterStyle = "centered_emblem",
    is_light_bg: bool = False,
    base_dir: Path | None = None,
) -> Image.Image:
    """Reçetenin `footer_style` seçimine göre alt %14 deterministik şube imza bandını basar."""
    if footer_style == "centered_emblem":
        return _composite_centered_emblem_signature(
            img, branch, is_light_bg=is_light_bg, base_dir=base_dir
        )

    width, height = img.size
    canvas = img.convert("RGBA")
    overlay = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    ov_draw = ImageDraw.Draw(overlay)
    band_top = int(height * 0.855)

    if footer_style == "solid_bar":
        bar_fill = (255, 255, 255, 248) if is_light_bg else (7, 26, 82, 248)
        ov_draw.rectangle([0, band_top, width, height], fill=bar_fill)
    elif footer_style == "floating_pill":
        pill_fill = (248, 250, 252, 225) if is_light_bg else (7, 26, 82, 215)
        pill_border = (0, 28, 168, 90) if is_light_bg else (255, 222, 0, 140)
        ov_draw.rounded_rectangle(
            [48, band_top + 10, width - 48, height - 18],
            radius=28,
            fill=pill_fill,
            outline=pill_border,
            width=2,
        )
    else:  # minimal_transparent
        for y in range(band_top, height):
            progress = (y - band_top) / max(1, height - band_top)
            alpha = int(95 * progress)
            fill = (248, 250, 252, alpha) if is_light_bg else (4, 14, 52, alpha)
            ov_draw.line([(0, y), (width, y)], fill=fill)

    canvas = Image.alpha_composite(canvas, overlay)
    draw = ImageDraw.Draw(canvas)
    center_x = width // 2

    use_dark_text = is_light_bg and footer_style in ("solid_bar", "floating_pill", "minimal_transparent")
    raw_logo = (
        branch.logo_dark_path if (use_dark_text and branch.logo_dark_path) else branch.logo_path
    ) or branch.logo_path
    logo_bottom_y = band_top + 20
    if raw_logo and str(raw_logo).strip():
        cand = Path(str(raw_logo).strip())
        if not cand.is_absolute() and base_dir is not None:
            cand = base_dir / cand
        if cand.is_file():
            try:
                with Image.open(cand) as logo_img:
                    rgba_logo = logo_img.convert("RGBA")
                    target_h = 46 if footer_style == "floating_pill" else 52
                    ratio = target_h / max(1, rgba_logo.height)
                    target_w = max(1, min(240, int(rgba_logo.width * ratio)))
                    resized = rgba_logo.resize((target_w, target_h), Image.Resampling.LANCZOS)
                    paste_x = center_x - (target_w // 2)
                    paste_y = band_top + 18
                    canvas.paste(resized, (paste_x, paste_y), resized)
                    logo_bottom_y = paste_y + target_h + 6
            except (UnidentifiedImageError, OSError, ValueError):
                pass

    text_color = (7, 26, 82, 255) if use_dark_text else (255, 255, 255, 255)
    eyebrow_color = (7, 26, 82, 210) if use_dark_text else (255, 222, 0, 240)
    eyebrow = (branch.brand_tagline or "final eğitim kurumları").strip()
    eyebrow_font = _load_tr_font(18, bold=False)
    eb_box = draw.textbbox((0, 0), eyebrow, font=eyebrow_font)
    eb_w = eb_box[2] - eb_box[0]
    eb_y = max(band_top + 20, logo_bottom_y)
    draw.text((center_x - eb_w // 2, eb_y), eyebrow, font=eyebrow_font, fill=eyebrow_color)

    branch_font = _load_tr_font(26, bold=True)
    b_name = (branch.display_name or "Final VIP Kurs").strip()
    b_box = draw.textbbox((0, 0), b_name, font=branch_font)
    b_w = b_box[2] - b_box[0]
    b_y = eb_y + (eb_box[3] - eb_box[1]) + 5
    draw.text((center_x - b_w // 2, b_y), b_name, font=branch_font, fill=text_color)

    return canvas.convert("RGB")


def _composite_centered_emblem_signature(
    img: Image.Image,
    branch: BranchAccount,
    *,
    is_light_bg: bool = False,
    base_dir: Path | None = None,
) -> Image.Image:
    """Görselin alt %14 bandına deterministik `centered_emblem` şube imza kompoziti uygular."""
    width, height = img.size
    canvas = img.convert("RGBA")
    overlay = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    ov_draw = ImageDraw.Draw(overlay)

    band_top = int(height * 0.855)
    # Alt %14 okunabilirlik degrade bandı
    for y in range(band_top, height):
        progress = (y - band_top) / max(1, height - band_top)
        alpha = int(170 * progress) if not is_light_bg else int(120 * progress)
        fill = (248, 250, 252, alpha) if is_light_bg else (4, 14, 52, alpha)
        ov_draw.line([(0, y), (width, y)], fill=fill)
    canvas = Image.alpha_composite(canvas, overlay)

    draw = ImageDraw.Draw(canvas)
    center_x = width // 2

    # Logo yerleştirme (varsa dosya sisteminden yükle)
    raw_logo = (
        branch.logo_dark_path if (is_light_bg and branch.logo_dark_path) else branch.logo_path
    ) or branch.logo_path
    logo_bottom_y = band_top + 18
    if raw_logo and str(raw_logo).strip():
        cand = Path(str(raw_logo).strip())
        if not cand.is_absolute() and base_dir is not None:
            cand = base_dir / cand
        if cand.is_file():
            try:
                with Image.open(cand) as logo_img:
                    rgba_logo = logo_img.convert("RGBA")
                    target_h = 54 if height <= 1400 else 64
                    ratio = target_h / max(1, rgba_logo.height)
                    target_w = max(1, min(260, int(rgba_logo.width * ratio)))
                    resized = rgba_logo.resize((target_w, target_h), Image.Resampling.LANCZOS)
                    paste_x = center_x - (target_w // 2)
                    paste_y = band_top + 10
                    canvas.paste(resized, (paste_x, paste_y), resized)
                    logo_bottom_y = paste_y + target_h + 6
            except (UnidentifiedImageError, OSError, ValueError):
                pass

    text_color = (7, 26, 82, 255) if is_light_bg else (255, 255, 255, 255)
    eyebrow_color = (7, 26, 82, 225) if is_light_bg else (255, 222, 0, 245)

    eyebrow = (branch.brand_tagline or "final eğitim kurumları").strip()
    eyebrow_font = _load_tr_font(20, bold=False)
    eb_box = draw.textbbox((0, 0), eyebrow, font=eyebrow_font)
    eb_w = eb_box[2] - eb_box[0]
    eb_y = max(band_top + 18, logo_bottom_y)
    draw.text((center_x - eb_w // 2, eb_y), eyebrow, font=eyebrow_font, fill=eyebrow_color)

    branch_font = _load_tr_font(28, bold=True)
    b_name = (branch.display_name or "Final VIP Kurs").strip()
    b_box = draw.textbbox((0, 0), b_name, font=branch_font)
    b_w = b_box[2] - b_box[0]
    b_y = eb_y + (eb_box[3] - eb_box[1]) + 6
    draw.text((center_x - b_w // 2, b_y), b_name, font=branch_font, fill=text_color)

    return canvas.convert("RGB")


def _draw_headline_with_highlight(
    draw: ImageDraw.ImageDraw,
    lines: list[str],
    *,
    x: int,
    y: int,
    font: Any,
    highlight: HeadlineHighlight,
    default_text_color: tuple[int, int, int],
) -> int:
    curr_y = y
    for line in lines:
        bbox = draw.textbbox((0, 0), line, font=font)
        line_w = bbox[2] - bbox[0]
        line_h = bbox[3] - bbox[1]
        pad_x = 18
        pad_y = 8
        if highlight == "red_strip":
            draw.rectangle(
                [x - 4, curr_y, x + line_w + pad_x * 2, curr_y + line_h + pad_y * 2],
                fill=(227, 6, 19),
            )
            draw.text((x + pad_x - 4, curr_y + pad_y - bbox[1]), line, font=font, fill=(255, 255, 255))
            curr_y += line_h + pad_y * 2 + 12
        elif highlight == "yellow_strip":
            draw.rectangle(
                [x - 4, curr_y, x + line_w + pad_x * 2, curr_y + line_h + pad_y * 2],
                fill=(255, 222, 0),
            )
            draw.text((x + pad_x - 4, curr_y + pad_y - bbox[1]), line, font=font, fill=(0, 28, 168))
            curr_y += line_h + pad_y * 2 + 12
        else:
            draw.text((x, curr_y - bbox[1]), line, font=font, fill=default_text_color)
            curr_y += line_h + 16
    return curr_y


def _encode_jpeg_bytes(img: Image.Image, *, quality: int = 92) -> bytes:
    buf = BytesIO()
    img.convert("RGB").save(buf, format="JPEG", quality=quality)
    return buf.getvalue()


def _composite_vision_text_overlay(
    canvas: Image.Image,
    recipe: CustomTemplateRecipe,
    *,
    name: str,
    sample_values: Mapping[str, Any],
    is_light_bg: bool = False,
) -> Image.Image:
    """`vision_layout` modu için sabit konumlu üst scrim + hiyerarşik Türkçe tipografi katmanını basar."""
    width, height = canvas.size
    hierarchy = _extract_proof_hierarchy(recipe, sample_values, name)
    headline_text = str(hierarchy["headline"])
    badge_text = str(hierarchy["badge"])
    subtext_text = str(hierarchy["subtext"])
    meta_lines: list[str] = list(hierarchy["meta_lines"])
    cta_text = str(hierarchy["cta"])

    rgba = canvas.convert("RGBA")
    scrim = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    scrim_draw = ImageDraw.Draw(scrim)
    scrim_h = min(700, int(height * 0.46))
    scrim_rgb = (248, 250, 252) if is_light_bg else (4, 14, 52)
    for y in range(0, scrim_h):
        alpha = int(175 * (1.0 - y / max(1, scrim_h)))
        scrim_draw.line([(0, y), (width, y)], fill=(*scrim_rgb, alpha))
    composited = Image.alpha_composite(rgba, scrim).convert("RGB")
    draw = ImageDraw.Draw(composited)

    margin_x = 76
    usable_w = width - (margin_x * 2)
    curr_y = 220 if height >= 1600 else 72

    if badge_text:
        badge_font = _load_tr_font(22, bold=True)
        b_label = badge_text[:44]
        b_box = draw.textbbox((0, 0), b_label, font=badge_font)
        b_w = min(usable_w, (b_box[2] - b_box[0]) + 34)
        draw.rounded_rectangle(
            [margin_x, curr_y, margin_x + b_w, curr_y + 44],
            radius=8,
            fill=(227, 6, 19),
        )
        draw.text(
            (margin_x + 17, curr_y + 9),
            b_label,
            font=badge_font,
            fill=(255, 255, 255),
        )
        curr_y += 58

    head_font = _load_tr_font(58 if height < 1600 else 54, bold=True)
    head_lines = _wrap_text_to_width(draw, headline_text, head_font, usable_w - 28, max_lines=3)
    text_rgb = (0, 28, 168) if is_light_bg else (255, 255, 255)
    sub_rgb = (30, 41, 59) if is_light_bg else (241, 245, 249)
    meta_rgb = (0, 28, 168) if is_light_bg else (255, 222, 0)

    next_y = _draw_headline_with_highlight(
        draw,
        head_lines,
        x=margin_x,
        y=curr_y,
        font=head_font,
        highlight=recipe.headline_highlight,
        default_text_color=text_rgb,
    )

    sub_font = _load_tr_font(28, bold=True if meta_lines else False)
    sub_lines = _wrap_text_to_width(draw, subtext_text, sub_font, usable_w, max_lines=2)
    curr_y = next_y + 12
    for sline in sub_lines:
        draw.text((margin_x, curr_y), sline, font=sub_font, fill=meta_rgb if meta_lines else sub_rgb)
        curr_y += 38

    meta_font = _load_tr_font(24, bold=False)
    max_top_area_y = int(height * 0.44)
    for mline in meta_lines:
        if curr_y + 32 > max_top_area_y:
            break
        wrapped = _wrap_text_to_width(draw, mline, meta_font, usable_w, max_lines=1)
        if wrapped:
            draw.text((margin_x, curr_y), wrapped[0], font=meta_font, fill=sub_rgb)
            curr_y += 34

    # CTA metni alt %14 imza bandının hemen üzerinde sade hap şerit olarak gösterilir
    if cta_text and cta_text != subtext_text:
        cta_font = _load_tr_font(23, bold=True)
        c_label = cta_text[:52]
        c_box = draw.textbbox((0, 0), c_label, font=cta_font)
        c_w = min(usable_w, (c_box[2] - c_box[0]) + 44)
        c_h = 46
        c_x = (width - c_w) // 2
        c_y = int(height * 0.835) - c_h - 10
        pill_bg = (0, 28, 168) if is_light_bg else (255, 222, 0)
        pill_fg = (255, 255, 255) if is_light_bg else (7, 26, 82)
        draw.rounded_rectangle(
            [c_x, c_y, c_x + c_w, c_y + c_h],
            radius=23,
            fill=pill_bg,
        )
        draw.text(
            (c_x + 22, c_y + 10),
            c_label,
            font=cta_font,
            fill=pill_fg,
        )

    return composited


def _composite_recipe_preview(
    raw_img: Image.Image,
    recipe: CustomTemplateRecipe,
    *,
    name: str,
    sample_values: Mapping[str, Any],
    branch: BranchAccount,
    is_light_bg: bool | None = None,
    base_dir: Path | None = None,
) -> Image.Image:
    """Ham görsel üzerine (`vision_layout` metni +) sabit alt şube imzasını basar."""
    light_flag = (
        detect_light_footer_background(raw_img, recipe)
        if is_light_bg is None
        else is_light_bg
    )
    working = raw_img.convert("RGB")
    if recipe.engine_mode == "vision_layout":
        working = _composite_vision_text_overlay(
            working,
            recipe,
            name=name,
            sample_values=sample_values,
            is_light_bg=light_flag,
        )
    return _composite_branch_footer(
        working,
        branch,
        footer_style=recipe.footer_style,
        is_light_bg=light_flag,
        base_dir=base_dir,
    )


def _render_local_visual_raw_canvas(
    recipe: CustomTemplateRecipe,
    *,
    name: str,
    sample_values: Mapping[str, Any],
) -> Image.Image:
    """`ai_full_art` ve `vision_layout` için logosuz yerel/mock ham görsel katmanını üretir."""
    width, height = (1080, 1920) if recipe.format == "REELS" else (1080, 1350)
    is_light_bg = _is_light_recipe_background(recipe)
    is_yellow_bg = recipe.format == "REELS" and recipe.overlay_defaults.theme_variant == "yellow"

    if is_light_bg:
        top_rgb, bot_rgb = (255, 255, 255), (240, 244, 250)
        text_rgb = (0, 28, 168)
        sub_rgb = (30, 41, 59)
        accent_rgb = (219, 234, 254)
    elif is_yellow_bg:
        top_rgb, bot_rgb = (255, 222, 0), (242, 194, 0)
        text_rgb = (7, 26, 82)
        sub_rgb = (15, 23, 42)
        accent_rgb = (254, 240, 138)
    else:
        top_rgb, bot_rgb = (0, 34, 184), (7, 26, 82)
        text_rgb = (255, 255, 255)
        sub_rgb = (226, 232, 240)
        accent_rgb = (29, 78, 216)

    img = Image.new("RGB", (width, height), top_rgb)
    draw = ImageDraw.Draw(img)
    for y in range(height):
        t = y / max(1, height - 1)
        r = int(top_rgb[0] + (bot_rgb[0] - top_rgb[0]) * t)
        g = int(top_rgb[1] + (bot_rgb[1] - top_rgb[1]) * t)
        b = int(top_rgb[2] + (bot_rgb[2] - top_rgb[2]) * t)
        draw.line([(0, y), (width, y)], fill=(r, g, b))

    # Üst/orta alanda kadraj kaydırmada belirgin görsel referans sağlayan temiz stüdyo vurgusu
    # (Alt %16 imza bölgesi bilinçli olarak tamamen temiz bırakılır)
    draw.ellipse(
        [int(width * 0.52), int(height * 0.36), int(width * 0.96), int(height * 0.72)],
        outline=accent_rgb,
        width=6,
    )
    draw.ellipse(
        [int(width * 0.60), int(height * 0.42), int(width * 0.88), int(height * 0.66)],
        fill=accent_rgb,
    )

    if recipe.engine_mode == "ai_full_art":
        headline_text, subtext_text, _ = _extract_proof_copy(recipe, sample_values, name)
        margin_x = 76
        usable_w = width - (margin_x * 2)
        badge_font = _load_tr_font(22, bold=True)
        badge_label = f"{'9:16 REELS' if recipe.format == 'REELS' else '4:5 POST'} • AI_FULL_ART"
        badge_y = 225 if recipe.format == "REELS" else 76
        b_box = draw.textbbox((0, 0), badge_label, font=badge_font)
        draw.rectangle(
            [margin_x, badge_y, margin_x + (b_box[2] - b_box[0]) + 32, badge_y + 46],
            fill=(227, 6, 19),
        )
        draw.text((margin_x + 16, badge_y + 10), badge_label, font=badge_font, fill=(255, 255, 255))

        head_font = _load_tr_font(62 if recipe.format == "POST" else 56, bold=True)
        head_lines = _wrap_text_to_width(draw, headline_text, head_font, usable_w - 36, max_lines=3)
        next_y = _draw_headline_with_highlight(
            draw,
            head_lines,
            x=margin_x,
            y=badge_y + 80,
            font=head_font,
            highlight=recipe.headline_highlight,
            default_text_color=text_rgb,
        )
        sub_font = _load_tr_font(28, bold=False)
        sub_lines = _wrap_text_to_width(draw, subtext_text, sub_font, usable_w, max_lines=3)
        curr_y = next_y + 16
        for sline in sub_lines:
            draw.text((margin_x, curr_y), sline, font=sub_font, fill=sub_rgb)
            curr_y += 38

    return img


def _render_local_pillow_proof_layers(
    recipe: CustomTemplateRecipe,
    *,
    name: str,
    sample_values: Mapping[str, Any],
    branch: BranchAccount,
    base_dir: Path | None = None,
) -> tuple[Image.Image | None, Image.Image, int, int]:
    """Yerel Pillow prova katmanlarını üretir; `ai_full_art`/`vision_layout` için logosuz ham katman da döndürür."""
    if recipe.engine_mode in ("ai_full_art", "vision_layout"):
        raw_img = _render_local_visual_raw_canvas(
            recipe,
            name=name,
            sample_values=sample_values,
        )
        final_img = _composite_recipe_preview(
            raw_img,
            recipe,
            name=name,
            sample_values=sample_values,
            branch=branch,
            base_dir=base_dir,
        )
        w, h = final_img.size
        return raw_img, final_img, w, h

    width, height = (1080, 1920) if recipe.format == "REELS" else (1080, 1350)
    is_light_bg = _is_light_recipe_background(recipe)
    is_yellow_bg = recipe.format == "REELS" and recipe.overlay_defaults.theme_variant == "yellow"

    if is_light_bg:
        top_rgb, bot_rgb = (255, 255, 255), (240, 244, 250)
        text_rgb = (0, 28, 168)
        sub_rgb = (30, 41, 59)
    elif is_yellow_bg:
        top_rgb, bot_rgb = (255, 222, 0), (242, 194, 0)
        text_rgb = (7, 26, 82)
        sub_rgb = (15, 23, 42)
    else:
        top_rgb, bot_rgb = (0, 34, 184), (7, 26, 82)
        text_rgb = (255, 255, 255)
        sub_rgb = (226, 232, 240)

    img = Image.new("RGB", (width, height), top_rgb)
    draw = ImageDraw.Draw(img)
    for y in range(height):
        t = y / max(1, height - 1)
        r = int(top_rgb[0] + (bot_rgb[0] - top_rgb[0]) * t)
        g = int(top_rgb[1] + (bot_rgb[1] - top_rgb[1]) * t)
        b = int(top_rgb[2] + (bot_rgb[2] - top_rgb[2]) * t)
        draw.line([(0, y), (width, y)], fill=(r, g, b))

    headline_text, subtext_text, list_items = _extract_proof_copy(recipe, sample_values, name)
    margin_x = 76
    usable_w = width - (margin_x * 2)

    badge_font = _load_tr_font(22, bold=True)
    badge_label = f"{'9:16 REELS' if recipe.format == 'REELS' else '4:5 POST'} • {recipe.engine_mode.upper()}"
    badge_y = 225 if recipe.format == "REELS" else 76
    b_box = draw.textbbox((0, 0), badge_label, font=badge_font)
    draw.rectangle(
        [margin_x, badge_y, margin_x + (b_box[2] - b_box[0]) + 32, badge_y + 46],
        fill=(227, 6, 19),
    )
    draw.text((margin_x + 16, badge_y + 10), badge_label, font=badge_font, fill=(255, 255, 255))

    head_font = _load_tr_font(62 if recipe.format == "POST" else 56, bold=True)
    head_lines = _wrap_text_to_width(draw, headline_text, head_font, usable_w - 36, max_lines=3)
    next_y = _draw_headline_with_highlight(
        draw,
        head_lines,
        x=margin_x,
        y=badge_y + 80,
        font=head_font,
        highlight=recipe.headline_highlight,
        default_text_color=text_rgb,
    )

    sub_font = _load_tr_font(28, bold=False)
    sub_lines = _wrap_text_to_width(draw, subtext_text, sub_font, usable_w, max_lines=3)
    curr_y = next_y + 16
    for sline in sub_lines:
        draw.text((margin_x, curr_y), sline, font=sub_font, fill=sub_rgb)
        curr_y += 38

    if recipe.engine_mode == "structured_card":
        rows_to_draw = list_items or [
            "1. Haftalık düzenli konu ve soru çözüm programı",
            "2. Birebir rehberlik ve deneme analiz seansları",
            "3. Türkiye geneli ölçme değerlendirme sınavları",
        ]
        card_y = max(curr_y + 34, 480)
        row_font = _load_tr_font(26, bold=True)
        safe_bottom_limit = int(height * 0.83)
        for idx, item in enumerate(rows_to_draw[:6], start=1):
            if card_y + 86 > safe_bottom_limit:
                break
            card_fill = (255, 255, 255) if not is_light_bg else (239, 246, 255)
            draw.rounded_rectangle(
                [margin_x, card_y, width - margin_x, card_y + 74],
                radius=14,
                fill=card_fill,
                outline=(255, 222, 0) if not is_light_bg else (0, 28, 168),
                width=2,
            )
            draw.rectangle([margin_x, card_y, margin_x + 12, card_y + 74], fill=(227, 6, 19))
            row_label = item if len(item) <= 58 else item[:55] + "..."
            draw.text(
                (margin_x + 32, card_y + 20),
                f"{idx}. {row_label}",
                font=row_font,
                fill=(7, 26, 82),
            )
            card_y += 90
    elif recipe.format == "REELS":
        frame_top = max(curr_y + 40, 620)
        frame_bottom = height - 450
        draw.rounded_rectangle(
            [margin_x, frame_top, width - margin_x, frame_bottom],
            radius=24,
            outline=(255, 222, 0),
            width=4,
        )
        center_font = _load_tr_font(30, bold=True)
        msg = f"Video Giydirme Alanı ({recipe.overlay_defaults.overlay_style})"
        mbox = draw.textbbox((0, 0), msg, font=center_font)
        draw.text(
            ((width - (mbox[2] - mbox[0])) // 2, (frame_top + frame_bottom) // 2 - 18),
            msg,
            font=center_font,
            fill=text_rgb,
        )

    composited = _composite_branch_footer(
        img,
        branch,
        footer_style=recipe.footer_style,
        is_light_bg=is_light_bg,
        base_dir=base_dir,
    )
    return None, composited, width, height


def _render_local_pillow_proof(
    recipe: CustomTemplateRecipe,
    *,
    name: str,
    sample_values: Mapping[str, Any],
    branch: BranchAccount,
    base_dir: Path | None = None,
) -> tuple[bytes, int, int]:
    _, final_img, width, height = _render_local_pillow_proof_layers(
        recipe,
        name=name,
        sample_values=sample_values,
        branch=branch,
        base_dir=base_dir,
    )
    return _encode_jpeg_bytes(final_img), width, height


def _composite_live_ai_proof(
    raw_png_bytes: bytes,
    recipe: CustomTemplateRecipe,
    *,
    name: str,
    sample_values: Mapping[str, Any],
    branch: BranchAccount,
    base_dir: Path | None = None,
) -> tuple[bytes, int, int]:
    """Canlı AI görselini 1080×1350 profiline oturtup dinamik açık/koyu alt %14 imza bandıyla birleştirir."""
    with Image.open(BytesIO(raw_png_bytes)) as src_img:
        canvas = ImageOps.fit(
            src_img.convert("RGB"),
            (1080, 1350),
            method=Image.Resampling.LANCZOS,
        )

    detected_light = detect_light_footer_background(canvas, recipe)
    composited = _composite_recipe_preview(
        canvas,
        recipe,
        name=name,
        sample_values=sample_values,
        branch=branch,
        is_light_bg=detected_light,
        base_dir=base_dir,
    )
    return _encode_jpeg_bytes(composited), 1080, 1350


def _save_preview_pair(
    *,
    raw_img: Image.Image | None,
    final_img: Image.Image,
    custom_previews_dir: Path | None = None,
    base_dir: Path | None = None,
) -> dict[str, Any]:
    """Son önizlemeyi (`<stem>.jpg`) ve varsa logosuz ham görseli (`<stem>_raw.jpg`) atomik kaydeder."""
    preview_id = f"prev_{uuid.uuid4().hex[:12]}"
    preview_filename = f"{preview_id}.jpg"
    target_path = resolve_custom_preview_path(
        preview_filename,
        custom_previews_dir=custom_previews_dir,
        must_exist=False,
    )
    _atomic_write_bytes(target_path, _encode_jpeg_bytes(final_img))

    raw_preview_url: str | None = None
    if raw_img is not None:
        raw_filename = f"{preview_id}_raw.jpg"
        raw_target_path = resolve_custom_preview_path(
            raw_filename,
            custom_previews_dir=custom_previews_dir,
            must_exist=False,
        )
        _atomic_write_bytes(raw_target_path, _encode_jpeg_bytes(raw_img))
        raw_preview_url = f"/api/v1/templates/custom-previews/{raw_filename}"

    out_w, out_h = final_img.size
    return {
        "preview_id": preview_id,
        "preview_filename": preview_filename,
        "preview_image_path": _format_preview_image_path(target_path, base_dir=base_dir),
        "preview_url": f"/api/v1/templates/custom-previews/{preview_filename}",
        "raw_preview_url": raw_preview_url,
        "width": out_w,
        "height": out_h,
    }


def generate_recipe_proof_preview(
    *,
    name: str = "Özel Şablon",
    brief_tr: str = "",
    recipe: CustomTemplateRecipe | Mapping[str, Any],
    sample_values: Mapping[str, Any] | None = None,
    revision_note: str | None = None,
    conn: sqlite3.Connection | None = None,
    settings: Settings | None = None,
    client: Any | None = None,
    renderer: Any | None = None,
    custom_previews_dir: Path | None = None,
    ai_drafts_dir: Path | None = None,
    style_references_dir: Path | None = None,
    templates_dir: Path | None = None,
    base_dir: Path | None = None,
) -> dict[str, Any]:
    """Reçete için Q2→B ayrımına göre canlı AI veya $0 yerel deterministik örnek prova üretir."""
    try:
        active_recipe = (
            recipe
            if isinstance(recipe, CustomTemplateRecipe)
            else CustomTemplateRecipe.model_validate(dict(recipe))
        )
    except ValidationError as exc:
        raise CustomTemplateValidationError(f"Geçersiz şablon reçetesi: {exc}") from exc

    active_settings = settings or get_settings()
    clean_name = str(name or "").strip() or "Özel Şablon"
    clean_brief = str(brief_tr or "").strip() or active_recipe.art_direction_tr or clean_name
    normalized_preset = _normalize_art_preset(
        active_recipe.art_preset,
        brief_tr=clean_brief,
        name=clean_name,
        templates_dir=templates_dir,
    )
    if normalized_preset != active_recipe.art_preset:
        active_recipe = active_recipe.model_copy(update={"art_preset": normalized_preset})
    fallback_used = False
    fallback_reason: str | None = None

    if revision_note and revision_note.strip():
        if len(clean_brief) < 5:
            clean_brief = f"{clean_name} şablon tarifi"
        draft_res = design_template_draft(
            name=clean_name,
            format=active_recipe.format,
            engine_preference=active_recipe.engine_mode,
            brief_tr=clean_brief,
            lock_brand_palette=active_recipe.lock_brand_palette,
            footer_style=active_recipe.footer_style,
            style_reference_ids=active_recipe.style_reference_ids,
            current_recipe=active_recipe,
            revision_note=revision_note.strip(),
            settings=active_settings,
            client=client,
            style_references_dir=style_references_dir,
            templates_dir=templates_dir,
        )
        active_recipe = CustomTemplateRecipe.model_validate(draft_res["recipe"])
        if draft_res.get("fallback_used"):
            fallback_used = True
            fallback_reason = draft_res.get("fallback_reason")

    merged_samples: dict[str, Any] = {
        **dict(active_recipe.sample_values),
        **dict(sample_values or {}),
    }
    branch = _pick_sample_branch_for_proof(conn)
    use_live_ai = (
        active_settings.llm_provider == "gemini"
        and active_recipe.engine_mode in ("ai_full_art", "vision_layout")
    )

    raw_img: Image.Image | None = None
    final_img: Image.Image
    proof_source: str

    if use_live_ai:
        try:
            headline_text, subtext_text, _ = _extract_proof_copy(
                active_recipe, merged_samples, clean_name
            )
            valid_ref_items = _load_existing_style_references_safe(
                active_recipe.style_reference_ids,
                style_references_dir=style_references_dir,
            )
            valid_ref_ids = [
                str(item["id"]) for item in valid_ref_items if item.get("id")
            ]
            agency_mode: Literal["vision_layout", "ai_full_art"] = (
                "ai_full_art"
                if active_recipe.engine_mode == "ai_full_art"
                else "vision_layout"
            )
            effective_templates_dir = (
                templates_dir
                if templates_dir is not None
                and (Path(templates_dir) / "agency_poster_post" / "art_direction_presets.json").is_file()
                else None
            )
            ai_theme = "light" if _is_light_recipe_background(active_recipe) else "navy"
            candidates = google_ai_service.generate_background_candidates(
                concept_code=slugify_custom_code(clean_name),
                layout="top_hero",
                theme=ai_theme,
                user_idea_tr=active_recipe.art_direction_tr or clean_brief,
                count=1,
                agency_mode=agency_mode,
                art_preset=active_recipe.art_preset,
                headline_tr=headline_text,
                subtext_tr=subtext_text,
                lock_brand_palette=active_recipe.lock_brand_palette,
                style_reference_ids=valid_ref_ids or None,
                style_reference_items=valid_ref_items if valid_ref_items else None,
                style_references_dir=style_references_dir,
                media_type=MediaType.POST,
                aspect_ratio="4:5",
                settings=active_settings,
                client=client,
                drafts_dir=ai_drafts_dir,
                templates_dir=effective_templates_dir,
            )
            draft_path = google_ai_service.resolve_draft_path(
                candidates[0]["draft_id"],
                drafts_dir=ai_drafts_dir,
                settings=active_settings,
                must_exist=True,
            )
            with Image.open(draft_path) as src_img:
                raw_img = ImageOps.fit(
                    src_img.convert("RGB"),
                    (1080, 1350),
                    method=Image.Resampling.LANCZOS,
                )
            detected_light = detect_light_footer_background(raw_img, active_recipe)
            remotion_img, remotion_err = _render_remotion_proof_with_reason(
                raw_img,
                active_recipe,
                name=clean_name,
                sample_values=merged_samples,
                branch=branch,
                is_light_bg=detected_light,
                settings=active_settings,
                renderer=renderer,
                custom_previews_dir=custom_previews_dir,
                base_dir=base_dir,
            )
            if remotion_img is not None:
                final_img = remotion_img
                proof_renderer = "remotion"
                preview_renderer = "remotion"
            else:
                final_img = _composite_recipe_preview(
                    raw_img,
                    active_recipe,
                    name=clean_name,
                    sample_values=merged_samples,
                    branch=branch,
                    is_light_bg=detected_light,
                    base_dir=base_dir,
                )
                proof_renderer = "pillow"
                preview_renderer = "pillow_fallback"
                if remotion_err and not fallback_reason:
                    fallback_reason = f"Remotion yedeğe düştü: {remotion_err}"[:280]
            proof_source = "live_gemini"
        except Exception as exc:
            fallback_used = True
            fallback_reason = str(exc)[:280]
            raw_img, final_img, _, _ = _render_local_pillow_proof_layers(
                active_recipe,
                name=clean_name,
                sample_values=merged_samples,
                branch=branch,
                base_dir=base_dir,
            )
            detected_light = detect_light_footer_background(raw_img, active_recipe)
            proof_renderer = "pillow"
            preview_renderer = "pillow_fallback"
            proof_source = "local_fallback"
    else:
        detected_light = _is_light_recipe_background(active_recipe)
        remotion_img, remotion_err = (
            _render_remotion_proof_with_reason(
                None,
                active_recipe,
                name=clean_name,
                sample_values=merged_samples,
                branch=branch,
                is_light_bg=detected_light,
                settings=active_settings,
                renderer=renderer,
                custom_previews_dir=custom_previews_dir,
                base_dir=base_dir,
            )
            if (active_settings.llm_provider == "gemini" and active_recipe.format == "POST")
            else (None, None)
        )
        if remotion_img is not None:
            raw_img = None
            final_img = remotion_img
            proof_renderer = "remotion"
            preview_renderer = "remotion"
        else:
            raw_img, final_img, _, _ = _render_local_pillow_proof_layers(
                active_recipe,
                name=clean_name,
                sample_values=merged_samples,
                branch=branch,
                base_dir=base_dir,
            )
            detected_light = detect_light_footer_background(raw_img, active_recipe)
            proof_renderer = "pillow"
            preview_renderer = "pillow_fallback"
            if remotion_err and not fallback_reason:
                fallback_reason = f"Remotion yedeğe düştü: {remotion_err}"[:280]
        proof_source = (
            "local_mock"
            if active_settings.llm_provider == "mock"
            else "local_deterministic"
        )

    saved = _save_preview_pair(
        raw_img=raw_img,
        final_img=final_img,
        custom_previews_dir=custom_previews_dir,
        base_dir=base_dir,
    )

    return {
        "ok": True,
        **saved,
        "recipe": active_recipe.model_dump(mode="json"),
        "sample_values": merged_samples,
        "provider": active_settings.llm_provider,
        "proof_source": proof_source,
        "proof_renderer": proof_renderer,
        "preview_renderer": preview_renderer,
        "detected_light_bg": detected_light,
        "fallback_used": fallback_used,
        "fallback_reason": fallback_reason,
    }


render_custom_template_preview = generate_recipe_proof_preview


def _apply_mock_preview_edit(
    source_img: Image.Image,
    *,
    is_light_bg: bool,
    region_box: PreviewRegionBox | None,
) -> Image.Image:
    """`STUDIO_LLM_PROVIDER=mock` iken ($0) alt güvenli alan temizliği + hafif ton/bölge uyarlaması yapar."""
    width, height = source_img.size
    working = source_img.convert("RGB")

    # 1. Hedef bölge seçiliyse o bölgeye hafif parlaklık/kontrast vurgusu uygula; değilse genel tonu hafifçe dengeler
    if region_box is not None:
        x1 = max(0, min(width - 1, int(round((region_box.x / 100.0) * width))))
        y1 = max(0, min(height - 1, int(round((region_box.y / 100.0) * height))))
        x2 = max(x1 + 1, min(width, int(round(((region_box.x + region_box.width) / 100.0) * width))))
        y2 = max(y1 + 1, min(height, int(round(((region_box.y + region_box.height) / 100.0) * height))))
        crop = working.crop((x1, y1, x2, y2))
        crop = ImageEnhance.Contrast(crop).enhance(1.08)
        crop = ImageEnhance.Brightness(crop).enhance(1.04)
        working.paste(crop, (x1, y1))
    else:
        working = ImageEnhance.Contrast(working).enhance(1.05)

    # 2. Alt %16 logo güvenli alanını temizleyen yumuşak stüdyo gradyan geçişi (logosuz!)
    rgba = working.convert("RGBA")
    sweep = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    sweep_draw = ImageDraw.Draw(sweep)
    band_top = int(height * 0.84)
    target_rgb = (247, 248, 250) if is_light_bg else (0, 28, 168)
    for y in range(band_top, height):
        progress = (y - band_top) / max(1, height - band_top)
        alpha = int(135 * progress)
        sweep_draw.line([(0, y), (width, y)], fill=(*target_rgb, alpha))
    return Image.alpha_composite(rgba, sweep).convert("RGB")


def edit_custom_template_preview(
    *,
    preview_image_path: str | Path,
    recipe: CustomTemplateRecipe | Mapping[str, Any],
    edit_instruction_tr: str,
    region_box: PreviewRegionBox | Mapping[str, Any] | None = None,
    name: str = "Özel Şablon",
    sample_values: Mapping[str, Any] | None = None,
    conn: sqlite3.Connection | None = None,
    settings: Settings | None = None,
    client: Any | None = None,
    renderer: Any | None = None,
    custom_previews_dir: Path | None = None,
    base_dir: Path | None = None,
) -> dict[str, Any]:
    """Bölgesel veya genel talimatla önizleme görselini düzenler ve temiz alt imza kompozitini yeniden basar."""
    try:
        active_recipe = (
            recipe
            if isinstance(recipe, CustomTemplateRecipe)
            else CustomTemplateRecipe.model_validate(dict(recipe))
        )
    except ValidationError as exc:
        raise CustomTemplateValidationError(f"Geçersiz şablon reçetesi: {exc}") from exc

    clean_instruction = re.sub(r"\s+", " ", str(edit_instruction_tr or "")).strip()
    if len(clean_instruction) < 3:
        raise CustomTemplateValidationError(
            "Düzenleme talimatı (edit_instruction_tr) en az 3 karakter olmalıdır."
        )
    if len(clean_instruction) > 1000:
        raise CustomTemplateValidationError(
            "Düzenleme talimatı en fazla 1000 karakter olabilir."
        )

    validated_box: PreviewRegionBox | None = None
    if region_box is not None:
        try:
            validated_box = (
                region_box
                if isinstance(region_box, PreviewRegionBox)
                else PreviewRegionBox.model_validate(dict(region_box))
            )
        except ValidationError as exc:
            raise CustomTemplateValidationError(f"Geçersiz bölge koordinatı: {exc}") from exc

    source_path = _resolve_safe_preview_path(
        preview_image_path,
        custom_previews_dir=custom_previews_dir,
        base_dir=base_dir,
        prefer_raw=True,
    )

    target_w, target_h = (1080, 1920) if active_recipe.format == "REELS" else (1080, 1350)
    aspect_ratio: Literal["4:5", "9:16"] = "9:16" if active_recipe.format == "REELS" else "4:5"
    active_settings = settings or get_settings()
    clean_name = str(name or "").strip() or "Özel Şablon"
    merged_samples: dict[str, Any] = {
        **dict(active_recipe.sample_values),
        **dict(sample_values or {}),
    }
    branch = _pick_sample_branch_for_proof(conn)
    is_light_bg = _is_light_recipe_background(active_recipe)

    if validated_box is not None:
        x1 = round(validated_box.x, 1)
        x2 = round(min(100.0, validated_box.x + validated_box.width), 1)
        y1 = round(validated_box.y, 1)
        y2 = round(min(100.0, validated_box.y + validated_box.height), 1)
        positional_prompt = (
            f"Keep overall style, subject identity, and typography intact; "
            f"focus the edit on region x={x1}%-{x2}%, y={y1}%-{y2}%; "
            f"apply this edit instruction (Turkish): '{clean_instruction}'; "
            "keep the bottom 16% clean for the deterministic branch footer."
        )
    else:
        positional_prompt = (
            f"Keep overall style, subject identity, and typography intact; "
            f"apply this edit instruction (Turkish): '{clean_instruction}'; "
            "keep the bottom 16% clean for the deterministic branch footer."
        )

    if active_settings.llm_provider == "gemini":
        palette_clause = (
            f" {google_ai_service.build_brand_palette_lock_clause()}"
            if active_recipe.lock_brand_palette
            else ""
        )
        if active_recipe.engine_mode == "vision_layout":
            mode_clause = (
                " Preserve ZERO embedded text, ZERO letters, ZERO watermarks, and ZERO logos."
            )
        else:
            mode_clause = (
                " Keep all Turkish diacritics (Ç, Ğ, İ, Ö, Ş, Ü, ç, ğ, ı, ö, ş, ü) accurate; "
                "ZERO fake logos, ZERO watermarks."
            )
        full_prompt = f"{positional_prompt}{mode_clause}{palette_clause}".strip()
        mime_type = (
            "image/png" if source_path.suffix.lower() == ".png" else "image/jpeg"
        )
        try:
            edited_png = google_ai_service.edit_image_bytes_with_prompt(
                source_path.read_bytes(),
                full_prompt,
                aspect_ratio=aspect_ratio,
                mime_type=mime_type,
                settings=active_settings,
                client=client,
            )
        except google_ai_service.GoogleAIConfigError as exc:
            raise CustomTemplateError(str(exc), status_code=400) from exc
        except google_ai_service.GoogleAIValidationError as exc:
            raise CustomTemplateValidationError(str(exc)) from exc
        except google_ai_service.GoogleAIExternalError as exc:
            raise CustomTemplateError(str(exc), status_code=502) from exc

        with Image.open(BytesIO(edited_png)) as ai_img:
            edited_raw_img = ImageOps.fit(
                ai_img.convert("RGB"),
                (target_w, target_h),
                method=Image.Resampling.LANCZOS,
            )
        preview_source = "ai_edit"
    else:
        try:
            with Image.open(source_path) as src_img:
                fitted = ImageOps.fit(
                    src_img.convert("RGB"),
                    (target_w, target_h),
                    method=Image.Resampling.LANCZOS,
                )
        except (UnidentifiedImageError, OSError, ValueError) as exc:
            raise CustomTemplatePreviewPathError(
                f"Önizleme görseli okunamadı: {exc}"
            ) from exc
        edited_raw_img = _apply_mock_preview_edit(
            fitted,
            is_light_bg=is_light_bg,
            region_box=validated_box,
        )
        preview_source = "mock_edit"

    detected_light = detect_light_footer_background(edited_raw_img, active_recipe)
    remotion_img, remotion_err = _render_remotion_proof_with_reason(
        edited_raw_img,
        active_recipe,
        name=clean_name,
        sample_values=merged_samples,
        branch=branch,
        is_light_bg=detected_light,
        settings=active_settings,
        renderer=renderer,
        custom_previews_dir=custom_previews_dir,
        base_dir=base_dir,
    )
    if remotion_img is not None:
        final_img = remotion_img
        proof_renderer = "remotion"
        preview_renderer = "remotion"
    else:
        final_img = _composite_recipe_preview(
            edited_raw_img,
            active_recipe,
            name=clean_name,
            sample_values=merged_samples,
            branch=branch,
            is_light_bg=detected_light,
            base_dir=base_dir,
        )
        proof_renderer = "pillow"
        preview_renderer = "pillow_fallback"
    saved = _save_preview_pair(
        raw_img=edited_raw_img,
        final_img=final_img,
        custom_previews_dir=custom_previews_dir,
        base_dir=base_dir,
    )
    return {
        "ok": True,
        **saved,
        "preview_source": preview_source,
        "proof_renderer": proof_renderer,
        "preview_renderer": preview_renderer,
        "fallback_reason": f"Remotion yedeğe düştü: {remotion_err}"[:280] if remotion_err else None,
        "detected_light_bg": detected_light,
    }


def _sample_edge_fill_color(
    img: Image.Image,
    *,
    is_light_bg: bool,
    lock_brand_palette: bool,
) -> tuple[int, int, int]:
    """Kadraj kaydırmada tuval dışı boşluklar için baskın/Marka DNA veya kenar rengini döndürür."""
    if is_light_bg:
        return (247, 248, 250)
    if lock_brand_palette:
        return (0, 28, 168)
    w, h = img.size
    samples: list[tuple[int, int, int]] = []
    for x in range(0, w, max(1, w // 12)):
        samples.append(img.getpixel((x, 0))[:3])
        samples.append(img.getpixel((x, h - 1))[:3])
    if not samples:
        return (0, 28, 168)
    avg_r = sum(c[0] for c in samples) // len(samples)
    avg_g = sum(c[1] for c in samples) // len(samples)
    avg_b = sum(c[2] for c in samples) // len(samples)
    return (avg_r, avg_g, avg_b)


def reframe_custom_template_preview(
    *,
    preview_image_path: str | Path,
    recipe: CustomTemplateRecipe | Mapping[str, Any],
    scale: float = 1.0,
    offset_x: float = 0.0,
    offset_y: float = 0.0,
    name: str = "Özel Şablon",
    sample_values: Mapping[str, Any] | None = None,
    conn: sqlite3.Connection | None = None,
    settings: Settings | None = None,
    renderer: Any | None = None,
    custom_previews_dir: Path | None = None,
    base_dir: Path | None = None,
) -> dict[str, Any]:
    """$0 maliyetli saf Pillow kadraj/ölçek kaydırma uygular ve başlık/alt imzayı sabit konumda yeniden basar."""
    import math

    try:
        active_recipe = (
            recipe
            if isinstance(recipe, CustomTemplateRecipe)
            else CustomTemplateRecipe.model_validate(dict(recipe))
        )
    except ValidationError as exc:
        raise CustomTemplateValidationError(f"Geçersiz şablon reçetesi: {exc}") from exc

    for label, val, lo, hi in (
        ("scale", scale, 1.0, 1.6),
        ("offset_x", offset_x, -40.0, 40.0),
        ("offset_y", offset_y, -40.0, 40.0),
    ):
        if not isinstance(val, (int, float)) or not math.isfinite(float(val)):
            raise CustomTemplateValidationError(f"'{label}' geçerli bir sayı olmalıdır.")
        if float(val) < lo or float(val) > hi:
            raise CustomTemplateValidationError(
                f"'{label}' değeri {lo} ile {hi} arasında olmalıdır (girilen: {val})."
            )

    source_path = _resolve_safe_preview_path(
        preview_image_path,
        custom_previews_dir=custom_previews_dir,
        base_dir=base_dir,
        prefer_raw=True,
    )

    target_w, target_h = (1080, 1920) if active_recipe.format == "REELS" else (1080, 1350)
    clean_name = str(name or "").strip() or "Özel Şablon"
    merged_samples: dict[str, Any] = {
        **dict(active_recipe.sample_values),
        **dict(sample_values or {}),
    }
    branch = _pick_sample_branch_for_proof(conn)
    is_light_bg = _is_light_recipe_background(active_recipe)

    try:
        with Image.open(source_path) as src_img:
            base_img = ImageOps.fit(
                src_img.convert("RGB"),
                (target_w, target_h),
                method=Image.Resampling.LANCZOS,
            )
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise CustomTemplatePreviewPathError(
            f"Kadrajlanacak önizleme görseli okunamadı: {exc}"
        ) from exc

    scaled_w = max(1, int(round(target_w * float(scale))))
    scaled_h = max(1, int(round(target_h * float(scale))))
    scaled_img = (
        base_img.resize((scaled_w, scaled_h), Image.Resampling.LANCZOS)
        if (scaled_w, scaled_h) != (target_w, target_h)
        else base_img
    )

    fill_rgb = _sample_edge_fill_color(
        base_img,
        is_light_bg=is_light_bg,
        lock_brand_palette=active_recipe.lock_brand_palette,
    )
    reframed_raw = Image.new("RGB", (target_w, target_h), fill_rgb)
    paste_x = int(round((target_w - scaled_w) / 2.0 + (float(offset_x) / 100.0) * target_w))
    paste_y = int(round((target_h - scaled_h) / 2.0 + (float(offset_y) / 100.0) * target_h))
    reframed_raw.paste(scaled_img, (paste_x, paste_y))

    detected_light = detect_light_footer_background(reframed_raw, active_recipe)
    active_settings = settings or get_settings()
    remotion_img, remotion_err = _render_remotion_proof_with_reason(
        reframed_raw,
        active_recipe,
        name=clean_name,
        sample_values=merged_samples,
        branch=branch,
        is_light_bg=detected_light,
        settings=active_settings,
        renderer=renderer,
        custom_previews_dir=custom_previews_dir,
        base_dir=base_dir,
    )
    if remotion_img is not None:
        final_img = remotion_img
        proof_renderer = "remotion"
        preview_renderer = "remotion"
    else:
        final_img = _composite_recipe_preview(
            reframed_raw,
            active_recipe,
            name=clean_name,
            sample_values=merged_samples,
            branch=branch,
            is_light_bg=detected_light,
            base_dir=base_dir,
        )
        proof_renderer = "pillow"
        preview_renderer = "pillow_fallback"
    saved = _save_preview_pair(
        raw_img=reframed_raw,
        final_img=final_img,
        custom_previews_dir=custom_previews_dir,
        base_dir=base_dir,
    )
    return {
        "ok": True,
        **saved,
        "preview_source": "local_reframe",
        "proof_renderer": proof_renderer,
        "preview_renderer": preview_renderer,
        "fallback_reason": f"Remotion yedeğe düştü: {remotion_err}"[:280] if remotion_err else None,
        "detected_light_bg": detected_light,
        "scale": float(scale),
        "offset_x": float(offset_x),
        "offset_y": float(offset_y),
    }


def _map_field_default(field: CustomTemplateFieldSpec) -> str | int | bool | None:
    if field.default is None:
        return None
    if isinstance(field.default, list):
        return "\n".join(str(item).strip() for item in field.default if str(item).strip())
    if field.type == "number":
        try:
            return int(field.default)
        except (ValueError, TypeError):
            return None
    return str(field.default)


def build_manifest_from_recipe(
    *,
    code: str,
    name: str,
    recipe: CustomTemplateRecipe,
    brief_tr: str = "",
    version: str = "1.0.0",
    activate_immediately: bool = False,
    longest_branch_name: str | None = None,
) -> ConceptManifest:
    """Doğrulanmış CustomTemplateRecipe reçetesinden ConceptManifest derler ve taşma/SafeZone doğrular."""
    media_type = MediaType.REELS if recipe.format == "REELS" else MediaType.POST
    width, height = (1080, 1920) if media_type == MediaType.REELS else (1080, 1350)
    duration_frames = 540 if media_type == MediaType.REELS else 1
    composition_id = "BrandedReelVideo" if media_type == MediaType.REELS else "AgencyPosterPost"
    safe_zone = get_default_safe_zone(media_type)

    reserved_text = (
        _REELS_RESERVED_TEXT_FIELDS
        if media_type == MediaType.REELS
        else _POST_RESERVED_TEXT_FIELDS
    )

    shared_fields: list[SharedFieldSpec] = []
    seen_shared_names: set[str] = set()

    for r_field in recipe.fields:
        mapped_name = (
            f"shared_{r_field.name}"
            if r_field.name in reserved_text
            else r_field.name
        )
        while mapped_name in seen_shared_names or mapped_name in reserved_text:
            mapped_name = f"{mapped_name}_param"
        seen_shared_names.add(mapped_name)

        mapped_type: Literal[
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
        if r_field.type == "list":
            mapped_type = "textarea"
        elif r_field.type == "number":
            mapped_type = "integer"
        elif r_field.type == "date":
            mapped_type = "date"
        elif r_field.type == "textarea":
            mapped_type = "textarea"
        else:
            mapped_type = "text"

        shared_fields.append(
            SharedFieldSpec(
                name=mapped_name,
                label=r_field.label,
                type=mapped_type,
                required=r_field.required,
                max_chars=None if mapped_type in ("integer", "date") else r_field.max_chars,
                default=_map_field_default(r_field),
                placeholder=r_field.placeholder,
            )
        )

    def _add_design_shared_field(spec: SharedFieldSpec) -> None:
        if spec.name in seen_shared_names or spec.name in reserved_text:
            return
        seen_shared_names.add(spec.name)
        shared_fields.append(spec)

    if media_type == MediaType.POST:
        _add_design_shared_field(
            SharedFieldSpec(
                name="engine_mode",
                label="Üretim Motoru Modu",
                type="select",
                options=["ai_full_art", "vision_layout", "structured_card"],
                required=False,
                default=recipe.engine_mode,
            )
        )
        _add_design_shared_field(
            SharedFieldSpec(
                name="agency_mode",
                label="Ajans Yerleşim Modu",
                type="select",
                options=["vision_layout", "ai_full_art"],
                required=False,
                default="ai_full_art" if recipe.engine_mode == "ai_full_art" else "vision_layout",
            )
        )
        _add_design_shared_field(
            SharedFieldSpec(
                name="headline_highlight",
                label="Başlık Vurgu Şeridi",
                type="select",
                options=["none", "red_strip", "yellow_strip"],
                required=False,
                default=recipe.headline_highlight,
            )
        )
        _add_design_shared_field(
            SharedFieldSpec(
                name="footer_style",
                label="Alt İmza Stili",
                type="select",
                options=[
                    "centered_emblem",
                    "minimal_transparent",
                    "floating_pill",
                    "solid_bar",
                ],
                required=False,
                default=recipe.footer_style,
            )
        )
        _add_design_shared_field(
            SharedFieldSpec(
                name="lock_brand_palette",
                label="Marka Renk Kilidi",
                type="bool",
                required=False,
                default=recipe.lock_brand_palette,
            )
        )
        _add_design_shared_field(
            SharedFieldSpec(
                name="art_preset",
                label="Sanat Stili",
                type="text",
                required=False,
                max_chars=64,
                default=recipe.art_preset,
            )
        )
        _add_design_shared_field(
            SharedFieldSpec(
                name="style_reference_ids",
                label="Stil Referansları",
                type="text",
                required=False,
                max_chars=160,
                default=",".join(recipe.style_reference_ids),
            )
        )
        _add_design_shared_field(
            SharedFieldSpec(
                name="base_image_path",
                label="Hazır Arka Plan / Afiş Görseli",
                type="asset_path",
                required=False,
            )
        )
        text_fields = [
            TextFieldSpec(
                name="headline",
                label="Ana Başlık",
                type="text",
                required=True,
                max_chars=70,
                max_lines=3,
            ),
            TextFieldSpec(
                name="subheadline",
                label="Alt Mesaj",
                type="textarea",
                required=False,
                max_chars=140,
                max_lines=3,
            ),
            TextFieldSpec(
                name="badge_text",
                label="Vurgu Rozeti",
                type="text",
                required=False,
                max_chars=36,
                max_lines=1,
            ),
        ]
        caption_rules = CaptionRules(
            include_contact_block=True,
            include_address=False,
            include_brand_tagline=True,
            max_hashtags=6,
            max_chars=600,
            required=True,
        )
        editor_spec: EditorManifestSpec | None = EditorManifestSpec(
            enabled=True,
            editable_blocks=[
                "headline",
                "subheadline",
                "badge_text",
                "media_block",
                "footer_logo",
            ],
            photo_orientation="portrait",
            target_frame_width=1080,
            target_frame_height=1350,
        )
    else:
        _add_design_shared_field(
            SharedFieldSpec(
                name="source_video_path",
                label="Ham Video Dosyası (.mp4, .mov, .webm)",
                type="asset_path",
                required=False,
            )
        )
        _add_design_shared_field(
            SharedFieldSpec(
                name="overlay_style",
                label="Giydirme Stili",
                type="select",
                options=["minimal_bottom", "top_title_and_bottom", "frame_band"],
                required=False,
                default=recipe.overlay_defaults.overlay_style,
            )
        )
        _add_design_shared_field(
            SharedFieldSpec(
                name="include_outro",
                label="2 sn Kapanış Kartı (Outro) Ekle",
                type="bool",
                required=False,
                default=recipe.overlay_defaults.include_outro,
            )
        )
        _add_design_shared_field(
            SharedFieldSpec(
                name="keep_original_audio",
                label="Ham Videonun Orijinal Sesini Koru",
                type="bool",
                required=False,
                default=recipe.overlay_defaults.keep_original_audio,
            )
        )
        _add_design_shared_field(
            SharedFieldSpec(
                name="auto_hide_top_title",
                label="Üst Başlığı 4 sn Sonra Gizle",
                type="bool",
                required=False,
                default=recipe.overlay_defaults.auto_hide_top_title,
            )
        )
        _add_design_shared_field(
            SharedFieldSpec(
                name="audio_path",
                label="Ek Arka Plan Müziği (Opsiyonel)",
                type="asset_path",
                required=False,
            )
        )
        text_fields = [
            TextFieldSpec(
                name="overlay_title",
                label="Üst Konu Başlığı",
                type="text",
                required=True,
                max_chars=60,
                max_lines=2,
            ),
            TextFieldSpec(
                name="caption_hook",
                label="Açıklama Kancası",
                type="textarea",
                required=True,
                max_chars=120,
                max_lines=3,
            ),
        ]
        caption_rules = CaptionRules(
            include_contact_block=False,
            include_address=False,
            include_brand_tagline=True,
            max_hashtags=5,
            max_chars=600,
            required=True,
        )
        editor_spec = None

    branch_bindings = [
        binding
        for binding in (
            "display_name",
            "city",
            "district",
            "phone_primary",
            "application_url",
            "logo_path",
            "logo_dark_path",
            "primary_color",
            "secondary_color",
            "font_family",
        )
        if binding in ALLOWED_BRANCH_BINDINGS
    ]

    try:
        draft_manifest = ConceptManifest(
            code=code,
            name=name,
            version=version,
            description=(brief_tr or recipe.art_direction_tr or name)[:300],
            media_type=media_type,
            renderer_composition_id=composition_id,
            width=width,
            height=height,
            fps=30,
            duration_frames=duration_frames,
            safe_zone=safe_zone,
            shared_fields=shared_fields,
            text_fields=text_fields,
            branch_bindings=branch_bindings,
            caption_rules=caption_rules,
            editor=editor_spec,
            reference_screenshots=[],
            overflow_validated=False,
            is_active=False,
        )
    except ValidationError as exc:
        raise CustomTemplateValidationError(f"Manifest derleme hatası: {exc}") from exc

    layout_check = validate_template_layout_constraints(
        draft_manifest,
        longest_branch_name=longest_branch_name,
    )
    if not layout_check.is_valid:
        raise CustomTemplateValidationError(
            "Şablon taşma ve güvenli alan doğrulamasından geçemedi: "
            + " | ".join(layout_check.errors)
        )

    return draft_manifest.model_copy(
        update={
            "overflow_validated": True,
            "is_active": bool(activate_immediately),
        }
    )


def _persist_preview_for_template(
    *,
    code: str,
    fmt: CustomFormat,
    preview_filename: str | None,
    custom_previews_dir: Path | None,
    previews_dir: Path | None,
    base_dir: Path | None,
) -> str | None:
    if not preview_filename or not preview_filename.strip():
        return None
    source_path = resolve_custom_preview_path(
        preview_filename.strip(),
        custom_previews_dir=custom_previews_dir,
        must_exist=True,
    )
    resolved_previews = Path(
        previews_dir if previews_dir is not None else app_config.PREVIEWS_DIR
    ).resolve()
    target_filename = "poster.jpg" if fmt == "REELS" else "sample.jpg"
    target_dir = (resolved_previews / code).resolve()
    if not target_dir.is_relative_to(resolved_previews) or target_dir.parent != resolved_previews:
        raise CustomTemplatePreviewForbiddenError("Yetkisiz önizleme hedef dizini.")
    target_path = (target_dir / target_filename).resolve()
    _atomic_write_bytes(target_path, source_path.read_bytes())

    resolved_base = Path(base_dir if base_dir is not None else app_config.BASE_DIR).resolve()
    if target_path.is_relative_to(resolved_base):
        return target_path.relative_to(resolved_base).as_posix()
    return f"data/assets/previews/{code}/{target_filename}"


def create_custom_template(
    conn: sqlite3.Connection,
    *,
    name: str,
    brief_tr: str,
    recipe: CustomTemplateRecipe | Mapping[str, Any],
    preview_filename: str | None = None,
    activate_immediately: bool = True,
    custom_previews_dir: Path | None = None,
    previews_dir: Path | None = None,
    base_dir: Path | None = None,
    now: datetime | None = None,
) -> RegisteredConceptTemplate:
    """Onaylanan özel şablonu `origin='custom'` olarak kalıcı veritabanına kaydeder."""
    clean_name = _validate_template_name(name)
    clean_brief = _validate_brief_tr(brief_tr)
    try:
        validated_recipe = (
            recipe
            if isinstance(recipe, CustomTemplateRecipe)
            else CustomTemplateRecipe.model_validate(dict(recipe))
        )
    except ValidationError as exc:
        raise CustomTemplateValidationError(f"Geçersiz şablon reçetesi: {exc}") from exc

    existing_codes = [
        str(r["code"]) for r in conn.execute("SELECT code FROM concept_templates").fetchall()
    ]
    code = slugify_custom_code(clean_name, existing_codes=existing_codes)
    longest_branch = _get_longest_branch_name(conn)
    manifest = build_manifest_from_recipe(
        code=code,
        name=clean_name,
        recipe=validated_recipe,
        brief_tr=clean_brief,
        version="1.0.0",
        activate_immediately=activate_immediately,
        longest_branch_name=longest_branch,
    )

    preview_image_path = _persist_preview_for_template(
        code=code,
        fmt=validated_recipe.format,
        preview_filename=preview_filename,
        custom_previews_dir=custom_previews_dir,
        previews_dir=previews_dir,
        base_dir=base_dir,
    )

    timestamp = (now or datetime.now(timezone.utc)).isoformat()
    serialized_manifest = json.dumps(manifest.model_dump(mode="json"), ensure_ascii=False)
    serialized_recipe = json.dumps(validated_recipe.model_dump(mode="json"), ensure_ascii=False)
    render_engine = manifest.renderer_composition_id

    with conn:
        conn.execute(
            """
            INSERT INTO concept_templates (
                code, name, version, media_type, width, height,
                duration_seconds, fps, manifest_json, manifest_path,
                origin, recipe_json, render_engine, brief_tr, preview_image_path,
                is_active, overflow_validated, visual_approved, visual_approved_at,
                is_deleted, deleted_at, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, 'custom', ?, ?, ?, ?, ?, 1, ?, ?, 0, NULL, ?, ?)
            """,
            (
                code,
                clean_name,
                manifest.version,
                manifest.media_type.value,
                manifest.width,
                manifest.height,
                manifest.duration_seconds,
                manifest.fps,
                serialized_manifest,
                serialized_recipe,
                render_engine,
                clean_brief,
                preview_image_path,
                1 if activate_immediately else 0,
                1 if activate_immediately else 0,
                timestamp if activate_immediately else None,
                timestamp,
                timestamp,
            ),
        )
    return get_template(conn, code)


def _bump_patch_version(raw_version: str) -> str:
    match = re.match(r"^(\d+)\.(\d+)\.(\d+)$", str(raw_version or "").strip())
    if not match:
        return "1.0.1"
    major, minor, patch = int(match.group(1)), int(match.group(2)), int(match.group(3))
    return f"{major}.{minor}.{patch + 1}"


def update_custom_template(
    conn: sqlite3.Connection,
    concept_code: str,
    *,
    name: str,
    brief_tr: str,
    recipe: CustomTemplateRecipe | Mapping[str, Any],
    preview_filename: str | None = None,
    activate_immediately: bool | None = None,
    custom_previews_dir: Path | None = None,
    previews_dir: Path | None = None,
    base_dir: Path | None = None,
    now: datetime | None = None,
) -> RegisteredConceptTemplate:
    """Mevcut özel şablonu günceller; yerleşik için 400, bağlı işte format değişikliği için 409 döner."""
    existing = get_template(conn, concept_code)
    if existing.origin != "custom":
        raise CustomTemplateBuiltinError(
            "Yerleşik şablonlar doğrudan değiştirilemez; önce çoğaltın."
        )

    clean_name = _validate_template_name(name)
    clean_brief = _validate_brief_tr(brief_tr)
    try:
        validated_recipe = (
            recipe
            if isinstance(recipe, CustomTemplateRecipe)
            else CustomTemplateRecipe.model_validate(dict(recipe))
        )
    except ValidationError as exc:
        raise CustomTemplateValidationError(f"Geçersiz şablon reçetesi: {exc}") from exc

    current_format: CustomFormat = (
        "REELS"
        if existing.media_type in (MediaType.REELS, MediaType.VIDEO_STORY)
        else "POST"
    )
    if validated_recipe.format != current_format and (
        existing.linked_batches_count > 0 or existing.linked_jobs_count > 0
    ):
        raise CustomTemplateFormatLockedError(
            f"Bu şablona bağlı {existing.linked_batches_count} kampanya ve "
            f"{existing.linked_jobs_count} iş bulunduğu için format değiştirilemez.",
            extra={
                "format_locked": True,
                "linked_batches_count": existing.linked_batches_count,
                "linked_jobs_count": existing.linked_jobs_count,
            },
        )

    next_version = _bump_patch_version(existing.version)
    next_active = (
        bool(activate_immediately)
        if activate_immediately is not None
        else bool(existing.is_active)
    )
    next_visual_approved = (
        bool(activate_immediately)
        if activate_immediately is not None
        else bool(existing.visual_approved)
    )

    longest_branch = _get_longest_branch_name(conn)
    manifest = build_manifest_from_recipe(
        code=existing.code,
        name=clean_name,
        recipe=validated_recipe,
        brief_tr=clean_brief,
        version=next_version,
        activate_immediately=next_active,
        longest_branch_name=longest_branch,
    )

    new_preview_path = _persist_preview_for_template(
        code=existing.code,
        fmt=validated_recipe.format,
        preview_filename=preview_filename,
        custom_previews_dir=custom_previews_dir,
        previews_dir=previews_dir,
        base_dir=base_dir,
    )
    effective_preview_path = (
        new_preview_path if new_preview_path is not None else existing.preview_image_path
    )

    timestamp = (now or datetime.now(timezone.utc)).isoformat()
    next_approved_at = (
        (existing.visual_approved_at.isoformat() if existing.visual_approved_at else timestamp)
        if next_visual_approved
        else None
    )
    serialized_manifest = json.dumps(manifest.model_dump(mode="json"), ensure_ascii=False)
    serialized_recipe = json.dumps(validated_recipe.model_dump(mode="json"), ensure_ascii=False)

    with conn:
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
                recipe_json = ?,
                render_engine = ?,
                brief_tr = ?,
                preview_image_path = ?,
                is_active = ?,
                overflow_validated = 1,
                visual_approved = ?,
                visual_approved_at = ?,
                updated_at = ?
            WHERE code = ?
            """,
            (
                clean_name,
                next_version,
                manifest.media_type.value,
                manifest.width,
                manifest.height,
                manifest.duration_seconds,
                manifest.fps,
                serialized_manifest,
                serialized_recipe,
                manifest.renderer_composition_id,
                clean_brief,
                effective_preview_path,
                1 if next_active else 0,
                1 if next_visual_approved else 0,
                next_approved_at,
                timestamp,
                existing.code,
            ),
        )
    return get_template(conn, existing.code)


def _resolve_duplicate_name(
    conn: sqlite3.Connection,
    source_name: str,
    requested_name: str | None,
) -> str:
    if requested_name is not None and requested_name.strip():
        return _validate_template_name(requested_name)
    base_name = re.sub(r"\s+", " ", source_name.strip())[:105] or "Özel Şablon"
    existing_names = {
        str(r["name"]).strip()
        for r in conn.execute("SELECT name FROM concept_templates").fetchall()
    }
    candidate = f"{base_name} (Kopya)"
    if candidate not in existing_names:
        return candidate
    idx = 2
    while True:
        candidate = f"{base_name} (Kopya {idx})"
        if candidate not in existing_names:
            return candidate
        idx += 1


_BUILTIN_FRIENDLY_SUMMARIES: dict[str, str] = {
    "scholarship_exam_post": "Bursluluk ve kabul sınavı duyuru afişi; sınav tarihi, hedef sınıflar, ödül rozeti ve başvuru çağrısı.",
    "agency_poster_post": "Kurumsal marka renkleriyle güçlü başlık ve alt bilgi içeren duyuru afişi.",
    "exam_schedule_post": "Deneme ve sınav tarihlerini düzenli satırlar halinde gösteren program kartı.",
    "editorial_card_post": "Başlık, alt metin ve vurgu alanlı düzenli bilgi kartı.",
    "brand_overlay_post": "Temiz fotoğraf üzerine net başlık ve kurumsal alt bilgi eklenen paylaşım.",
    "branded_reel_video": "Dikey video üzerine üst başlık ve kurumsal alt şube imzası eklenen Reels.",
}


def _friendly_builtin_summary(
    source: RegisteredConceptTemplate,
    manifest: ConceptManifest,
) -> str:
    if source.code in _BUILTIN_FRIENDLY_SUMMARIES:
        return _BUILTIN_FRIENDLY_SUMMARIES[source.code]
    raw = str(manifest.description or source.name or "").strip()
    folded = _tr_lower(raw).translate(_TR_FOLD_ASCII_MAP)
    if any(
        tech in folded
        for tech in (
            "havuz gorseli uzerine",
            "tasarim iskeletiyle",
            "1080x1350",
            "1080x1920",
            "post sablonu",
            "reels sablonu",
            "basan ",
        )
    ):
        clean_title = re.sub(r"\s*\(havuzlu\)\s*", "", source.name, flags=re.IGNORECASE).strip()
        return f"{clean_title} için özelleştirilebilir kurumsal tasarım."
    return raw[:300] or f"{source.name} için özelleştirilebilir kurumsal tasarım."


def _derive_recipe_from_manifest(
    source: RegisteredConceptTemplate,
    manifest: ConceptManifest,
) -> CustomTemplateRecipe:
    fmt: CustomFormat = (
        "REELS"
        if manifest.media_type in (MediaType.REELS, MediaType.VIDEO_STORY)
        else "POST"
    )
    friendly_summary = _friendly_builtin_summary(source, manifest)
    if fmt == "REELS":
        engine_mode: CustomEngineMode = "video_overlay"
        rationale = f"{source.name} Reels şablonundan çoğaltıldı."
    elif source.code == "exam_schedule_post" or source.code == "editorial_card_post" or any(
        f.name in ("schedule_rows", "sections_json") for f in manifest.shared_fields
    ):
        engine_mode = "structured_card"
        rationale = f"{source.name} şablonundan çoğaltıldı; düzenli liste kartı yapısı seçildi."
    elif source.code in ("scholarship_exam_post", "agency_poster_post") or any(
        kw in _tr_lower(f"{source.code} {source.name} {friendly_summary}")
        for kw in ("bursluluk", "bilet", "kupon", "rozet", "ödül", "odul", "kolaj")
    ):
        engine_mode = "ai_full_art"
        rationale = "Bilet, rozet ve duyuru tipografisi için hazır afiş (AI tasarımı) modu varsayılan olarak seçildi."
    else:
        engine_mode = "vision_layout"
        rationale = f"{source.name} şablonundan çoğaltıldı; fotoğraf üstü net yazı modu seçildi."

    fields: list[CustomTemplateFieldSpec] = []
    seen_names: set[str] = set()
    samples: dict[str, Any] = {}

    for sfield in manifest.shared_fields:
        if sfield.name in _DESIGN_CONFIG_FIELD_NAMES or sfield.name in FORBIDDEN_TEXT_FIELD_NAMES:
            continue
        if not _FIELD_NAME_RE.match(sfield.name) or sfield.name in seen_names:
            continue
        if sfield.type in ("asset_path", "asset_list", "bool", "select"):
            continue
        seen_names.add(sfield.name)
        mapped_type: FieldType
        if sfield.type == "integer":
            mapped_type = "number"
        elif sfield.type == "date":
            mapped_type = "date"
        elif sfield.type == "json":
            mapped_type = "list"
        elif sfield.type == "textarea":
            mapped_type = "textarea"
        else:
            mapped_type = "text"
        fields.append(
            CustomTemplateFieldSpec(
                name=sfield.name,
                label=sfield.label[:80],
                type=mapped_type,
                required=sfield.required,
                max_chars=min(600, sfield.max_chars) if sfield.max_chars else None,
                placeholder=sfield.placeholder[:160],
                default=(
                    sfield.default
                    if isinstance(sfield.default, (str, int))
                    else None
                ),
            )
        )
        if sfield.placeholder or sfield.default:
            samples[sfield.name] = sfield.default or sfield.placeholder
        if len(fields) >= 12:
            break

    if not fields:
        for tfield in manifest.text_fields:
            if tfield.name in FORBIDDEN_TEXT_FIELD_NAMES or tfield.name in seen_names:
                continue
            seen_names.add(tfield.name)
            fields.append(
                CustomTemplateFieldSpec(
                    name=tfield.name,
                    label=tfield.label[:80],
                    type="textarea" if tfield.type == "textarea" else "text",
                    required=tfield.required,
                    max_chars=min(600, tfield.max_chars),
                    placeholder=tfield.placeholder[:160],
                )
            )
            if tfield.placeholder:
                samples[tfield.name] = tfield.placeholder
            if len(fields) >= 12:
                break

    if not fields:
        fields.append(
            CustomTemplateFieldSpec(
                name="campaign_topic",
                label="Kampanya Konusu",
                type="text",
                required=True,
                max_chars=80,
                placeholder="Örn: Yeni Dönem Kayıt Duyurusu",
            )
        )
        samples["campaign_topic"] = source.name[:80]

    shared_defaults = {f.name: f.default for f in manifest.shared_fields if f.default is not None}
    overlay_defaults = ReelOverlayDefaults(
        overlay_style=(
            shared_defaults.get("overlay_style")
            if shared_defaults.get("overlay_style")
            in ("minimal_bottom", "top_title_and_bottom", "frame_band")
            else "top_title_and_bottom"
        ),
        include_outro=bool(shared_defaults.get("include_outro", True)),
        keep_original_audio=bool(shared_defaults.get("keep_original_audio", True)),
        auto_hide_top_title=bool(shared_defaults.get("auto_hide_top_title", True)),
        theme_variant="navy",
    )

    footer_default = shared_defaults.get("footer_style")
    footer_style: FooterStyle = (
        footer_default
        if footer_default
        in ("centered_emblem", "minimal_transparent", "floating_pill", "solid_bar")
        else "centered_emblem"
    )
    art_preset = _normalize_art_preset(
        shared_defaults.get("art_preset"),
        brief_tr=friendly_summary,
        name=source.name,
    )
    headline_highlight: HeadlineHighlight = (
        "yellow_strip"
        if source.code == "scholarship_exam_post"
        else "none"
    )

    return CustomTemplateRecipe(
        schema_version=1,
        format=fmt,
        engine_mode=engine_mode,
        engine_rationale_tr=rationale[:400],
        headline_highlight=headline_highlight,
        footer_style=footer_style,
        lock_brand_palette=bool(shared_defaults.get("lock_brand_palette", True)),
        style_reference_ids=[],
        art_preset=art_preset,
        art_direction_tr=friendly_summary[:1200],
        art_direction_en=f"Derived from builtin template '{source.code}'.",
        fields=fields,
        sample_values=samples,
        overlay_defaults=overlay_defaults,
    )


def _copy_source_preview_for_duplicate(
    *,
    source: RegisteredConceptTemplate,
    target_code: str,
    target_format: CustomFormat,
    previews_dir: Path | None,
    base_dir: Path | None,
) -> str | None:
    resolved_previews = Path(
        previews_dir if previews_dir is not None else app_config.PREVIEWS_DIR
    ).resolve()
    resolved_base = Path(base_dir if base_dir is not None else app_config.BASE_DIR).resolve()

    candidates: list[Path] = []
    if source.preview_image_path:
        raw_p = Path(source.preview_image_path)
        candidates.append(raw_p if raw_p.is_absolute() else (resolved_base / raw_p))
    candidates.append(resolved_previews / source.code / "sample.jpg")
    candidates.append(resolved_previews / source.code / "poster.jpg")

    src_file = next((c.resolve() for c in candidates if c.is_file() and c.stat().st_size > 0), None)
    if src_file is None:
        return None

    target_filename = "poster.jpg" if target_format == "REELS" else "sample.jpg"
    target_dir = (resolved_previews / target_code).resolve()
    if not target_dir.is_relative_to(resolved_previews) or target_dir.parent != resolved_previews:
        return None
    target_path = (target_dir / target_filename).resolve()
    _atomic_write_bytes(target_path, src_file.read_bytes())

    if target_path.is_relative_to(resolved_base):
        return target_path.relative_to(resolved_base).as_posix()
    return f"data/assets/previews/{target_code}/{target_filename}"


def duplicate_template(
    conn: sqlite3.Connection,
    source_code: str,
    *,
    name: str | None = None,
    activate_immediately: bool = False,
    previews_dir: Path | None = None,
    base_dir: Path | None = None,
    now: datetime | None = None,
) -> RegisteredConceptTemplate:
    """Aktif, bekleyen veya silinmiş herhangi bir şablonu bağımsız `origin='custom'` kaydına kopyalar."""
    source = get_template(conn, source_code)
    source_manifest = parse_template_manifest(source)

    if isinstance(source.recipe, Mapping):
        cloned_recipe = CustomTemplateRecipe.model_validate(copy.deepcopy(dict(source.recipe)))
    else:
        cloned_recipe = _derive_recipe_from_manifest(source, source_manifest)

    dup_name = _resolve_duplicate_name(conn, source.name, name)
    if source.origin == "custom":
        dup_brief = (
            source.brief_tr
            or cloned_recipe.art_direction_tr
            or source_manifest.description
            or f"{source.name} şablonundan çoğaltılmış özel şablon."
        )
    else:
        dup_brief = cloned_recipe.art_direction_tr or _friendly_builtin_summary(
            source, source_manifest
        )
    if len(dup_brief.strip()) < 5:
        dup_brief = f"{dup_name} özel şablon tarifi"

    created = create_custom_template(
        conn,
        name=dup_name,
        brief_tr=dup_brief,
        recipe=cloned_recipe,
        preview_filename=None,
        activate_immediately=activate_immediately,
        previews_dir=previews_dir,
        base_dir=base_dir,
        now=now,
    )

    copied_preview = _copy_source_preview_for_duplicate(
        source=source,
        target_code=created.code,
        target_format=cloned_recipe.format,
        previews_dir=previews_dir,
        base_dir=base_dir,
    )
    if copied_preview:
        with conn:
            conn.execute(
                "UPDATE concept_templates SET preview_image_path = ? WHERE code = ?",
                (copied_preview, created.code),
            )
        created = get_template(conn, created.code)

    return created
