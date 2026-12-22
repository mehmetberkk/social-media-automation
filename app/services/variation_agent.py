"""Şube bazlı metin varyasyon ajan katmanı, marka izolasyonu ve kopya koruması."""

from __future__ import annotations

import inspect
import json
import re
import sqlite3
from abc import ABC, abstractmethod
from collections.abc import Mapping, Sequence
from datetime import date, datetime, timezone
from typing import Any

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError, create_model

from app.config import Settings, get_settings
from app.db.database import record_status_transition
from app.db.models import (
    _TR_CHAR_MAP,
    BranchAccount,
    CampaignBatch,
    ContentJob,
    InvalidTransitionError,
    JobStatus,
    can_transition,
)
from app.services.branch_service import get_branch
from app.services.template_registry import (
    FORBIDDEN_TEXT_FIELD_NAMES,
    CaptionRules,
    ConceptManifest,
    get_template_manifest,
)

_CODE_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)
STOCK_QUERY_EN_MAX_CHARS = 80
_STOCK_QUERY_ALLOWED_RE = re.compile(r"^[A-Za-z0-9 ,'\-]+$")
_STOCK_QUERY_WORD_RE = re.compile(r"[A-Za-z]{2,}")
_STOCK_QUERY_URL_OR_EMAIL_RE = re.compile(
    r"(@|https?://|www\.|\b\S+\.(?:com|net|org|edu|gov|tr|io)\b)",
    re.IGNORECASE,
)
_STOCK_QUERY_PHONE_RE = re.compile(r"(\+90|\b0\d{3}\b|\d{3}[\s\-]\d{3}|\d{6,})")
_GENERIC_ENGLISH_EDUCATION_WORDS: frozenset[str] = frozenset(
    {
        "school",
        "education",
        "center",
        "academy",
        "course",
        "college",
        "study",
        "studying",
        "student",
        "students",
        "campus",
        "class",
        "classroom",
        "learning",
        "training",
        "institute",
        "high",
        "exam",
        "university",
        "library",
        "teacher",
        "desk",
        "notebook",
        "building",
        "vertical",
        "portrait",
        "landscape",
        "office",
        "book",
        "books",
    }
)

_FORBIDDEN_TURKISH_PHRASES: tuple[str, ...] = (
    "hava suyunu hedef alan",
    "yaklaşıyın",
    "eski sınav",
    "kendi kendini hedef alan",
    "birebir yaklaşıyın",
    "kaydedin hemen",
)
_FOREIGN_SCRIPT_RE = re.compile(r"[\u0400-\u04FF\u4E00-\u9FFF\u3040-\u30FF\uAC00-\uD7AF]")
_LEAK_PHONE_RE = re.compile(r"(?:\+90\s*\d{3}|0\s*\d{3}[\s\-]?\d{3}|\b\d{3}[\s\-]\d{2,3}[\s\-]\d{2,4}\b|\d{7,})")
_LEAK_URL_RE = re.compile(
    r"(?:https?://|www\.|\b[a-z0-9\-]+\.(?:com|net|org|edu|gov|tr|io)\b)",
    re.IGNORECASE,
)
_LEAK_HANDLE_RE = re.compile(r"(?<!\S)@[A-Za-z0-9_.]{2,}")
_SENTENCE_SPLIT_RE = re.compile(r"[.!?]+")

_CONCEPT_WRITING_GUIDES: dict[str, str] = {
    "brand_overlay_post": (
        "`brand_overlay_post` şablonu için Türkçe reklam yazarlığı kuralları: "
        "1) `headline` 3–6 vurucu kelimeden (22–48 karakter arası) oluşmalıdır; "
        "'Online Sınav' gibi 2 kelimelik kuru etiketler yasaktır "
        "(örn. 'PUSULAN ELİNDE, HEDEFİN NET!' veya 'DOĞRU SİSTEM SENİ HEDEFE TAŞIR'). "
        "2) `subheadline` 1 tam, doğal ve akıcı Türkçe cümle (45–95 karakter arası) olmalıdır "
        "(örn. 'Planlı çalışma, tam odaklanma ve birebir rehberlikle sınav yolculuğunda fark yarat.'). "
        "3) `caption_hook` şubeye özel kısa davet açılışı olmalıdır."
    ),
    "editorial_card_post": (
        "`editorial_card_post` şablonu için kurallar: "
        "1) `headline` 2–5 kelimelik ilham verici/editoryal başlık olmalı ve `max_chars` (45) sınırını aşmamalıdır. "
        "2) `body_or_quote` öğrenciye değer katan, akıcı 1–2 tam Türkçe cümle olmalıdır. "
        "3) `pill_tags` varsa nokta ayraçlı kısa 2–3 kavram içermelidir (örn. 'NOT AL • PEKİŞTİR • ÇÖZÜMLE')."
    ),
    "scholarship_exam_post": (
        "`scholarship_exam_post` şablonu için kurallar: "
        "1) `headline` (maks. 42 krk), `caption_hook`, `caption_body` ve `badge_text` alanları şube adı/ilçesi "
        "ve iletişim ton notuna göre doğal ve özgün biçimde farklılaşmalıdır. "
        "2) `exam_date`, `exam_days`, `target_grades` ve `cta_text` tüm şubelerde ortak olan olgusal/yapısal "
        "alanlardır; `shared_params` veya `locked_factual_fields` içindeki değerlerle birebir sabit kalmalıdır "
        "(şubeler için farklı sınav ayı veya günü uydurma). "
        "3) Görsel metinlere telefon veya adres yazma; şube iletişim bloğu şablonda otomatik eklenir."
    ),
    "exam_schedule_post": (
        "`exam_schedule_post` şablonu için kurallar: "
        "1) `headline` net sınav takvimi başlığı olmalıdır (maks. 45 karakter). "
        "2) `footer_tagline` varsa resmi marka adı içermeyen kısa destekleyici not olmalıdır. "
        "3) `caption_body` takvimin önemini ve başvuru yönlendirmesini iki tam cümlede özetlemelidir."
    ),
    "branded_reel_video": (
        "`branded_reel_video` Reels şablonu için kurallar: "
        "1) `intro_banner_text` ilk saniyede dikkat çeken kısa ve enerjik Türkçe kanca olmalıdır (maks. 60 karakter). "
        "2) `mid_quote_text` orta sahnede okunaklı, anlamlı tam bir motivasyon/rehberlik cümlesi olmalıdır. "
        "3) `mid_quote_author` varsa kurumun resmi adını yazmadan yalnızca '<İlçe> Eğitim Kadrosu' gibi genel bir imza kullan."
    ),
}


class VariationError(Exception):
    """Metin varyasyonu üretiminde oluşan temel hata."""


class VariationProviderError(VariationError):
    """LLM/HTTP sağlayıcı çağrısı veya yanıt ayrıştırması başarısız olduğunda fırlatılır."""


class VariationSchemaError(VariationError):
    """Üretilen metin manifest kurallarına veya karakter sınırlarına uymadığında fırlatılır."""


class VariationOutput(BaseModel):
    """Varyasyon sağlayıcısından beklenen yapılandırılmış çıktı şeması."""

    model_config = ConfigDict(extra="ignore")

    text_fields: dict[str, str] = Field(default_factory=dict)
    caption_body: str = ""
    hashtags: list[str] = Field(default_factory=list)
    stock_query_en: str = ""


class BranchVariationResult(BaseModel):
    """Tek bir şube işi için varyasyon üretim sonucu."""

    job: ContentJob
    branch_id: int
    branch_slug: str
    attempts: int
    succeeded: bool
    duplicate_detected: bool = False
    error: str | None = None


class BatchVariationResult(BaseModel):
    """Bir CampaignBatch içindeki tüm şubelerin varyasyon üretim özeti."""

    batch_id: int
    results: list[BranchVariationResult] = Field(default_factory=list)

    @property
    def ready_count(self) -> int:
        """METIN_HAZIR durumuna geçen iş sayısı."""
        return sum(1 for item in self.results if item.job.status == JobStatus.METIN_HAZIR)

    @property
    def revision_required_count(self) -> int:
        """REVIZE_GEREKLI durumuna düşen iş sayısı."""
        return sum(
            1 for item in self.results if item.job.status == JobStatus.REVIZE_GEREKLI
        )

    @property
    def error_count(self) -> int:
        """HATA durumuna düşen iş sayısı."""
        return sum(1 for item in self.results if item.job.status == JobStatus.HATA)


def normalize_for_dedup(text: str) -> str:
    """Türkçe duyarlı küçük harf, noktalama ve boşluk temizliği ile metni normalize eder."""
    lowered = text.replace("İ", "i").replace("I", "ı").lower()
    without_punct = re.sub(r"[^\w\s]|_", " ", lowered)
    return re.sub(r"\s+", " ", without_punct).strip()


def get_primary_text_field_name(manifest: ConceptManifest) -> str:
    """Çakışma kontrolünde esas alınacak birincil metin alanı adını döndürür."""
    for field in manifest.text_fields:
        if field.name == "headline":
            return field.name
    for field in manifest.text_fields:
        if field.required:
            return field.name
    return manifest.text_fields[0].name


def merge_hashtags(
    local_hashtags: Sequence[str],
    llm_hashtags: Sequence[str],
    *,
    max_hashtags: int,
) -> list[str]:
    """Şubenin yerel hashtag'lerini önceliklendirerek temizler ve sınırlar."""
    if max_hashtags <= 0:
        return []
    merged: list[str] = []
    seen: set[str] = set()
    for raw in (*local_hashtags, *llm_hashtags):
        cleaned = str(raw).strip()
        if not cleaned:
            continue
        if not cleaned.startswith("#"):
            cleaned = f"#{cleaned}"
        key = cleaned.casefold()
        if key in seen:
            continue
        seen.add(key)
        merged.append(cleaned)
        if len(merged) >= max_hashtags:
            break
    return merged


def compose_caption(
    caption_body: str,
    branch: BranchAccount,
    caption_rules: CaptionRules,
    llm_hashtags: Sequence[str] = (),
) -> str:
    """LLM gövde metnini, şablon kurallarını ve SQLite şube bilgilerini deterministik birleştirir."""
    blocks: list[str] = []

    body = caption_body.strip()
    if body:
        blocks.append(body)

    if caption_rules.include_brand_tagline and branch.brand_tagline.strip():
        blocks.append(branch.brand_tagline.strip())

    if caption_rules.include_contact_block:
        contact_lines: list[str] = []
        p1 = branch.phone_primary.strip() or branch.phone.strip()
        p2 = branch.phone_secondary.strip()
        if p1 and p2:
            contact_lines.append(f"📞 {p1} | {p2}")
        elif p1:
            contact_lines.append(f"📞 {p1}")

        if branch.application_url.strip():
            contact_lines.append(f"🌐 {branch.application_url.strip()}")

        if contact_lines:
            blocks.append("\n".join(contact_lines))

    if caption_rules.include_address and branch.address.strip():
        blocks.append(f"📍 {branch.address.strip()}")

    if caption_rules.max_hashtags > 0:
        tags = merge_hashtags(
            branch.default_hashtags,
            llm_hashtags,
            max_hashtags=caption_rules.max_hashtags,
        )
        if tags:
            blocks.append(" ".join(tags))

    return "\n\n".join(blocks)


def build_brand_props(
    branch: BranchAccount,
    *,
    shared_params: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Yalnızca SQLite BranchAccount kaydından sabit marka varlıkları sözlüğünü üretir."""
    tone = (shared_params or {}).get("background_tone")
    effective_logo = (
        branch.logo_dark_path
        if tone == "light" and branch.logo_dark_path
        else branch.logo_path
    )
    return {
        "branch_id": branch.id,
        "slug": branch.slug,
        "handle": branch.handle,
        "ig_handle": branch.ig_handle,
        "display_name": branch.display_name,
        "city": branch.city,
        "district": branch.district,
        "phone": branch.phone,
        "phone_primary": branch.phone_primary or branch.phone,
        "phone_secondary": branch.phone_secondary,
        "address": branch.address,
        "application_url": branch.application_url,
        "brand_tagline": branch.brand_tagline,
        "logo_path": branch.logo_path,
        "logo_dark_path": branch.logo_dark_path,
        "effective_logo_path": effective_logo,
        "primary_color": branch.primary_color,
        "secondary_color": branch.secondary_color,
        "font_family": branch.font_family,
        "default_hashtags": list(branch.default_hashtags),
    }


_CAPTION_PLACEHOLDER_NORMS: frozenset[str] = frozenset(
    {
        "caption",
        "caption body",
        "aciklama",
        "açıklama",
        "paylasim aciklamasi",
        "paylaşım açıklaması",
        "paylasim aciklamasi govde metni",
        "paylaşım açıklaması gövde metni",
    }
)
_NON_TOPIC_SHARED_PARAM_KEYS: frozenset[str] = frozenset(
    {
        "background_tone",
        "aspect_ratio",
        "media_type",
        "layout_variant",
        "engine_mode",
        "agency_mode",
        "headline_highlight",
        "footer_style",
        "art_preset",
        "style_reference_ids",
        "overlay_style",
        "lock_brand_palette",
        "use_style_references",
        "include_outro",
        "keep_original_audio",
        "auto_hide_top_title",
        "base_image_path",
        "source_video_path",
        "audio_path",
        "theme_variant",
        "overlay_defaults",
    }
)
_INTERNAL_VIDEO_PARAM_KEYS: frozenset[str] = frozenset(
    {
        "source_video_duration_seconds",
        "source_video_fps",
        "source_video_width",
        "source_video_height",
        "source_video_has_audio",
        "main_duration_frames",
        "outro_duration_frames",
        "duration_frames",
    }
)
_YEAR_4DIGIT_RE = re.compile(r"\b(20\d{2})\b")

# Çapraz-şube kopya kontrolüne tabi yaratıcı metin alanları (plus caption_body/caption)
CREATIVE_UNIQUE_TEXT_FIELDS: frozenset[str] = frozenset(
    {
        "headline",
        "overlay_title",
        "caption_hook",
        "badge_text",
        "intro_banner_text",
    }
)

# Tüm şubelerde ortak olması beklenen olgusal/yapısal metin alanları (kopya reddinden muaf)
FACTUAL_SHARED_TEXT_FIELDS: frozenset[str] = frozenset(
    {
        "exam_date",
        "exam_days",
        "target_grades",
        "cta_text",
        "schedule_rows",
        "sections_json",
        "date_badge",
    }
)

# Çok şubeli partide tüm şubelere birebir sabit kilitlenen olgusal alanlar
FACTUAL_LOCKABLE_TEXT_FIELDS: tuple[str, ...] = (
    "exam_date",
    "exam_days",
    "target_grades",
    "cta_text",
)

# Ortak kampanya konusu / brief anahtarları
_CAMPAIGN_TOPIC_KEYS: tuple[str, ...] = (
    "campaign_topic",
    "exam_name",
    "occasion_name",
    "campaign_title",
    "card_mode",
)


def is_cross_branch_unique_field(
    field_name: str,
    manifest: ConceptManifest | None = None,
) -> bool:
    """Alan adının şubeler arası kopya kontrolüne tabi yaratıcı bir alan olup olmadığını döndürür."""
    if field_name in FACTUAL_SHARED_TEXT_FIELDS:
        return False
    if field_name in CREATIVE_UNIQUE_TEXT_FIELDS:
        return True
    if manifest is not None and field_name == get_primary_text_field_name(manifest):
        return True
    return False


_SHARED_TO_FACTUAL_ALIASES: dict[str, str] = {
    "exam_date": "exam_date",
    "shared_exam_date": "exam_date",
    "exam_days": "exam_days",
    "shared_exam_days": "exam_days",
    "target_grades": "target_grades",
    "shared_target_grades": "target_grades",
    "cta_text": "cta_text",
    "shared_cta_text": "cta_text",
}


def extract_factual_shared_fields(
    shared_params: Mapping[str, Any] | None,
) -> dict[str, str]:
    """shared_params içindeki dolu ortak olgusal alanları ayıklar."""
    if not shared_params:
        return {}
    locked: dict[str, str] = {}
    for source_key, target_key in _SHARED_TO_FACTUAL_ALIASES.items():
        raw = shared_params.get(source_key)
        if isinstance(raw, str):
            cleaned = re.sub(r"\s+", " ", raw).strip()
            if cleaned and target_key not in locked:
                locked[target_key] = cleaned
    raw_badge = shared_params.get("date_badge")
    if isinstance(raw_badge, str) and raw_badge.strip():
        locked["date_badge"] = re.sub(r"\s+", " ", raw_badge).strip()
    for topic_key in _CAMPAIGN_TOPIC_KEYS:
        raw_topic = shared_params.get(topic_key)
        if isinstance(raw_topic, str):
            cleaned_topic = re.sub(r"\s+", " ", raw_topic).strip()
            if cleaned_topic and topic_key != "card_mode":
                locked[topic_key] = cleaned_topic
    return locked


def _extract_custom_campaign_context(
    manifest: ConceptManifest,
    shared_params: Mapping[str, Any] | None,
) -> dict[str, str]:
    """Kampanya düzeyindeki dinamik shared_params girdilerini ortak bağlam sözlüğüne çıkarır."""
    if not shared_params:
        return {}
    label_by_name = {field.name: field.label for field in manifest.shared_fields}
    context: dict[str, str] = {}
    ignored_keys = _NON_TOPIC_SHARED_PARAM_KEYS | _INTERNAL_VIDEO_PARAM_KEYS
    for key, raw_val in shared_params.items():
        if key in ignored_keys or raw_val is None or isinstance(raw_val, bool):
            continue
        if isinstance(raw_val, list):
            items = [
                re.sub(r"\s+", " ", str(item)).strip()
                for item in raw_val
                if str(item).strip()
            ]
            cleaned = ", ".join(items)
        elif isinstance(raw_val, Mapping):
            continue
        else:
            cleaned = re.sub(r"\s+", " ", str(raw_val)).strip()
        if cleaned:
            label = label_by_name.get(key, key)
            context[key] = f"{label}: {cleaned}" if label != key else cleaned
    return context


def _extract_custom_raw_values(shared_params: Mapping[str, Any] | None) -> dict[str, str]:
    """Tasarım anahtarları dışındaki ham kampanya girdi değerlerini döndürür."""
    if not shared_params:
        return {}
    ignored_keys = _NON_TOPIC_SHARED_PARAM_KEYS | _INTERNAL_VIDEO_PARAM_KEYS
    values: dict[str, str] = {}
    for key, raw_val in shared_params.items():
        if key in ignored_keys or raw_val is None or isinstance(raw_val, (bool, Mapping)):
            continue
        if isinstance(raw_val, list):
            items = [
                re.sub(r"\s+", " ", str(item)).strip()
                for item in raw_val
                if str(item).strip()
            ]
            cleaned = ", ".join(items)
        else:
            cleaned = re.sub(r"\s+", " ", str(raw_val)).strip()
        if cleaned:
            values[key] = cleaned
    return values


def _extract_explicit_years(
    shared_params: Mapping[str, Any] | None,
    branch: BranchAccount | None = None,
) -> set[str]:
    """Kampanya brief'inde veya şube marka sloganında açıkça geçen 4 haneli yılları toplar."""
    allowed: set[str] = set()

    def _scan(obj: Any) -> None:
        if isinstance(obj, str):
            for match in _YEAR_4DIGIT_RE.finditer(obj):
                allowed.add(match.group(1))
        elif isinstance(obj, Mapping):
            for val in obj.values():
                _scan(val)
        elif isinstance(obj, Sequence) and not isinstance(obj, (bytes, bytearray)):
            for item in obj:
                _scan(item)

    if shared_params:
        _scan(shared_params)
    if branch is not None and branch.brand_tagline:
        _scan(branch.brand_tagline)
    return allowed


def _check_past_years(
    field_label: str,
    value: str,
    *,
    active_year: int,
    allowed_explicit_years: set[str],
) -> None:
    if not value:
        return
    for match in _YEAR_4DIGIT_RE.finditer(value):
        year_str = match.group(1)
        year_num = int(year_str)
        if year_num < active_year and year_str not in allowed_explicit_years:
            raise VariationSchemaError(
                f"'{field_label}' alanında geçmiş yıl ({year_str}) tespit edildi; "
                f"aktif yıl {active_year} olup kampanya brief'inde açıkça belirtilmedikçe "
                "geçmiş yıl yazılamaz."
            )


def _to_ascii_lower(text: str) -> str:
    return text.translate(_TR_CHAR_MAP).lower()


def sanitize_stock_query_en(
    raw_query: str | None,
    *,
    branch: BranchAccount | None = None,
) -> str:
    """Opsiyonel İngilizce stok arama terimini doğrular, 80 karakterle sınırlar ve marka sızıntısını temizler."""
    if not isinstance(raw_query, str):
        return ""
    cleaned = re.sub(r"[\x00-\x1f\x7f]+", " ", raw_query)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if not cleaned:
        return ""

    if len(cleaned) > STOCK_QUERY_EN_MAX_CHARS:
        truncated = cleaned[:STOCK_QUERY_EN_MAX_CHARS].rstrip()
        if " " in truncated:
            candidate = truncated.rsplit(" ", 1)[0].strip()
            cleaned = candidate or truncated
        else:
            cleaned = truncated

    if not _STOCK_QUERY_ALLOWED_RE.match(cleaned):
        return ""
    if not _STOCK_QUERY_WORD_RE.search(cleaned):
        return ""
    if _STOCK_QUERY_URL_OR_EMAIL_RE.search(cleaned):
        return ""
    if _STOCK_QUERY_PHONE_RE.search(cleaned):
        return ""

    if branch is not None:
        lowered_query = _to_ascii_lower(cleaned)
        query_digits = re.sub(r"\D+", "", cleaned)
        for phone_raw in (branch.phone, branch.phone_primary, branch.phone_secondary):
            phone_digits = re.sub(r"\D+", "", phone_raw or "")
            if len(phone_digits) >= 5 and phone_digits in query_digits:
                return ""

        brand_phrases = [
            branch.display_name,
            branch.slug,
            branch.handle,
            branch.city,
            branch.district,
            branch.address,
            branch.application_url,
            branch.brand_tagline,
        ]
        forbidden_tokens: set[str] = set()
        for phrase in brand_phrases:
            ascii_phrase = _to_ascii_lower(phrase or "").strip()
            if not ascii_phrase:
                continue
            normalized_phrase = re.sub(r"[^a-z0-9]+", " ", ascii_phrase).strip()
            if len(normalized_phrase) >= 4 and normalized_phrase not in _GENERIC_ENGLISH_EDUCATION_WORDS:
                if re.search(rf"\b{re.escape(normalized_phrase)}\b", lowered_query):
                    return ""
            for token in normalized_phrase.split():
                if len(token) >= 4 and token not in _GENERIC_ENGLISH_EDUCATION_WORDS:
                    forbidden_tokens.add(token)

        for token in forbidden_tokens:
            if re.search(rf"\b{re.escape(token)}\b", lowered_query):
                return ""

    return cleaned


def _has_two_meaningful_sentences(text: str) -> bool:
    sentences = [
        seg.strip()
        for seg in _SENTENCE_SPLIT_RE.split(text.strip())
        if len(seg.strip().split()) >= 2 or len(seg.strip()) >= 10
    ]
    return len(sentences) >= 2


def _check_turkish_text_quality(
    field_label: str,
    value: str,
    *,
    branch: BranchAccount | None,
    strict_turkish_quality: bool,
) -> None:
    if not value:
        return
    if _FOREIGN_SCRIPT_RE.search(value):
        raise VariationSchemaError(
            f"'{field_label}' alanında Türkçe dışı alfabe/karakter sızıntısı tespit edildi."
        )
    lowered_tr = value.replace("İ", "i").replace("I", "ı").lower()
    for bad_phrase in _FORBIDDEN_TURKISH_PHRASES:
        if bad_phrase in lowered_tr:
            raise VariationSchemaError(
                f"'{field_label}' alanında anlamsız veya bozuk Türkçe ifade ('{bad_phrase}') tespit edildi."
            )
    if _LEAK_PHONE_RE.search(value):
        raise VariationSchemaError(
            f"'{field_label}' alanında ham telefon numarası/rakam dizisi yer alamaz; "
            "iletişim bilgileri şube kaydından otomatik eklenir."
        )
    if _LEAK_URL_RE.search(value):
        raise VariationSchemaError(
            f"'{field_label}' alanında web adresi/URL yer alamaz; "
            "başvuru bağlantısı şube kaydından otomatik eklenir."
        )
    if _LEAK_HANDLE_RE.search(value):
        raise VariationSchemaError(
            f"'{field_label}' alanında '@kullanici' etiketi yer alamaz."
        )
    if branch is not None:
        tone_norm = normalize_for_dedup(branch.tone_notes)
        if tone_norm and normalize_for_dedup(value) == tone_norm:
            raise VariationSchemaError(
                f"'{field_label}' alanı şube ton notlarını ('{branch.tone_notes}') "
                "birebir çıktı olarak kopyalayamaz."
            )
    if strict_turkish_quality and (value.endswith("...") or value.endswith("…")):
        raise VariationSchemaError(
            f"'{field_label}' alanı yarım kesilmiş ('...') ifade ile bitemez; "
            "karakter sınırına sığan tam bir Türkçe ifade yazın."
        )


def validate_variation_output(
    output: VariationOutput,
    manifest: ConceptManifest,
    *,
    shared_params: Mapping[str, Any] | None = None,
    branch: BranchAccount | None = None,
    strict_turkish_quality: bool = False,
    current_year: int | None = None,
) -> VariationOutput:
    """Sağlayıcı çıktısını manifest kurallarına göre doğrular; marka alanlarını yok sayar."""
    active_year = current_year if current_year is not None else date.today().year
    allowed_explicit_years = _extract_explicit_years(shared_params, branch)
    locked_factual = extract_factual_shared_fields(shared_params)

    allowed_names = {field.name for field in manifest.text_fields} - FORBIDDEN_TEXT_FIELD_NAMES
    cleaned_fields: dict[str, str] = {}

    for spec in manifest.text_fields:
        if spec.name not in allowed_names:
            continue
        if spec.name in FACTUAL_LOCKABLE_TEXT_FIELDS and spec.name in locked_factual:
            raw_value: Any = locked_factual[spec.name]
        else:
            raw_value = output.text_fields.get(spec.name, "")
        if not isinstance(raw_value, str):
            raise VariationSchemaError(
                f"'{spec.name}' alanı metin olmalıdır (alınan: {type(raw_value).__name__})."
            )
        value = re.sub(r"\s+", " ", raw_value).strip()
        if spec.name in FACTUAL_LOCKABLE_TEXT_FIELDS and spec.name in locked_factual:
            value = value[: spec.max_chars].strip()
        if spec.required and not value:
            raise VariationSchemaError(
                f"Zorunlu metin alanı '{spec.name}' boş olamaz."
            )
        if len(value) > spec.max_chars:
            raise VariationSchemaError(
                f"'{spec.name}' alanı maksimum {spec.max_chars} karakter sınırını "
                f"aşıyor ({len(value)} karakter)."
            )
        if value:
            norm_val = normalize_for_dedup(value)
            field_placeholders = {
                normalize_for_dedup(spec.name),
                normalize_for_dedup(spec.label),
            } - {""}
            if norm_val in field_placeholders:
                raise VariationSchemaError(
                    f"'{spec.name}' alanı kendi manifest etiketi veya alan adıyla ('{value}') "
                    "birebir aynı olamaz; şubeye ve kampanyaya uygun özgün Türkçe metin üretin."
                )
            _check_past_years(
                spec.name,
                value,
                active_year=active_year,
                allowed_explicit_years=allowed_explicit_years,
            )
            _check_turkish_text_quality(
                spec.name,
                value,
                branch=branch,
                strict_turkish_quality=strict_turkish_quality,
            )
        cleaned_fields[spec.name] = value

    if strict_turkish_quality:
        headline_norm = normalize_for_dedup(cleaned_fields.get("headline", ""))
        for other_key in ("subheadline", "caption_hook"):
            other_val = cleaned_fields.get(other_key, "")
            if headline_norm and other_val and normalize_for_dedup(other_val) == headline_norm:
                raise VariationSchemaError(
                    f"'{other_key}' alanı 'headline' ile birebir aynı olamaz; farklı tamamlayıcı metin yazın."
                )

    caption_body = re.sub(r"\s+", " ", output.caption_body).strip()
    if manifest.caption_rules.required and not caption_body:
        raise VariationSchemaError("caption_body alanı zorunludur ve boş olamaz.")

    if caption_body:
        norm_caption = normalize_for_dedup(caption_body)
        if norm_caption in _CAPTION_PLACEHOLDER_NORMS:
            raise VariationSchemaError(
                f"'caption_body' alanı yer tutucu veya alan etiketi ('{caption_body}') "
                "olamaz; bilgilendirme ve harekete geçirici çağrı içeren en az 2 anlamlı "
                "Türkçe cümle üretin."
            )
        raw_topics: list[str] = []
        if shared_params:
            for key, raw_val in shared_params.items():
                if (
                    key not in _NON_TOPIC_SHARED_PARAM_KEYS
                    and isinstance(raw_val, str)
                    and raw_val.strip()
                ):
                    raw_topics.append(raw_val.strip())
        if manifest.name.strip():
            raw_topics.append(manifest.name.strip())
        for raw_topic in raw_topics:
            norm_topic = normalize_for_dedup(raw_topic)
            if norm_topic and norm_caption == norm_topic:
                raise VariationSchemaError(
                    f"'caption_body' yalnızca ham kampanya konusunun ('{raw_topic}') aynısı "
                    "olamaz; bilgilendirme ve harekete geçirici çağrı içeren en az 2 anlamlı "
                    "Türkçe cümle üretin."
                )
        _check_past_years(
            "caption_body",
            caption_body,
            active_year=active_year,
            allowed_explicit_years=allowed_explicit_years,
        )
        _check_turkish_text_quality(
            "caption_body",
            caption_body,
            branch=branch,
            strict_turkish_quality=strict_turkish_quality,
        )
        if strict_turkish_quality:
            if not _has_two_meaningful_sentences(caption_body):
                raise VariationSchemaError(
                    "'caption_body' en az 2 anlamlı Türkçe cümle (bilgilendirme + harekete geçirici çağrı) içermelidir."
                )
            primary_name = get_primary_text_field_name(manifest)
            for dup_key in (primary_name, "caption_hook"):
                dup_val = cleaned_fields.get(dup_key, "")
                if dup_val and norm_caption == normalize_for_dedup(dup_val):
                    raise VariationSchemaError(
                        f"'caption_body' alanı '{dup_key}' ile birebir aynı olamaz."
                    )

    cleaned_hashtags = merge_hashtags(
        (),
        output.hashtags,
        max_hashtags=max(manifest.caption_rules.max_hashtags, 0),
    )
    for tag in cleaned_hashtags:
        _check_past_years(
            "hashtags",
            tag,
            active_year=active_year,
            allowed_explicit_years=allowed_explicit_years,
        )
    cleaned_stock_query = sanitize_stock_query_en(
        output.stock_query_en,
        branch=branch,
    )

    return VariationOutput(
        text_fields=cleaned_fields,
        caption_body=caption_body,
        hashtags=cleaned_hashtags,
        stock_query_en=cleaned_stock_query,
    )


def build_generated_props(
    branch: BranchAccount,
    manifest: ConceptManifest,
    shared_params: Mapping[str, Any],
    validated_output: VariationOutput,
    caption_text: str,
) -> dict[str, Any]:
    """Render ve önizleme için birleşik generated_props yapısını oluşturur."""
    props: dict[str, Any] = {
        "concept_code": manifest.code,
        "concept_version": manifest.version,
        "composition_id": manifest.renderer_composition_id,
        "shared_params": dict(shared_params),
        "text_fields": dict(validated_output.text_fields),
        "brand_props": build_brand_props(branch, shared_params=shared_params),
        "caption_body": validated_output.caption_body,
        "caption_text": caption_text,
        "hashtags": merge_hashtags(
            branch.default_hashtags,
            validated_output.hashtags,
            max_hashtags=manifest.caption_rules.max_hashtags,
        ),
    }
    cleaned_stock_query = sanitize_stock_query_en(
        validated_output.stock_query_en,
        branch=branch,
    )
    if cleaned_stock_query:
        props["stock_query_en"] = cleaned_stock_query
    return props


def build_variation_response_model(manifest: ConceptManifest) -> type[BaseModel]:
    """Konsept manifestinden Ollama yapısal çıktısı için dinamik Pydantic modeli türetir."""
    allowed_specs = [
        f for f in manifest.text_fields if f.name not in FORBIDDEN_TEXT_FIELD_NAMES
    ]
    dynamic_fields: dict[str, Any] = {}
    for spec in allowed_specs:
        if spec.required:
            dynamic_fields[spec.name] = (
                str,
                Field(
                    ...,
                    min_length=1,
                    max_length=spec.max_chars,
                    description=f"{spec.label} (en fazla {spec.max_chars} karakter)",
                ),
            )
        else:
            dynamic_fields[spec.name] = (
                str,
                Field(
                    default="",
                    max_length=spec.max_chars,
                    description=f"{spec.label} (opsiyonel, en fazla {spec.max_chars} karakter)",
                ),
            )

    text_fields_model = create_model(
        f"{manifest.code}_TextFields",
        __config__=ConfigDict(extra="forbid"),
        **dynamic_fields,
    )

    if manifest.caption_rules.required:
        caption_field: Any = (
            str,
            Field(
                ...,
                min_length=1,
                description=(
                    "Paylaşım açıklaması gövde metni (telefon, adres, marka sloganı hariç)."
                ),
            ),
        )
    else:
        caption_field = (
            str,
            Field(
                default="",
                description=(
                    "Paylaşım açıklaması gövde metni (telefon, adres, marka sloganı hariç)."
                ),
            ),
        )

    max_hashtags = max(manifest.caption_rules.max_hashtags, 0)
    hashtags_field: Any = (
        list[str],
        Field(
            default_factory=list,
            max_length=max_hashtags,
            description=f"En fazla {max_hashtags} adet hashtag.",
        ),
    )

    stock_query_en_field: Any = (
        str,
        Field(
            default="",
            max_length=STOCK_QUERY_EN_MAX_CHARS,
            description=(
                "Konuyla ilgili kısa İngilizce stok fotoğraf arama terimi (2-5 kelime); "
                "marka/şube/telefon içermez."
            ),
        ),
    )

    return create_model(
        f"{manifest.code}_VariationResponse",
        __config__=ConfigDict(extra="forbid"),
        text_fields=(text_fields_model, ...),
        caption_body=caption_field,
        hashtags=hashtags_field,
        stock_query_en=stock_query_en_field,
    )


def build_ollama_json_schema(manifest: ConceptManifest) -> dict[str, Any]:
    """Konsept manifesti için Ollama `format` parametresine uygun JSON şeması döndürür."""
    return build_variation_response_model(manifest).model_json_schema()


def _fit_text(text: str, max_chars: int) -> str:
    cleaned = re.sub(r"\s+", " ", text).strip()
    if len(cleaned) <= max_chars:
        return cleaned
    if max_chars <= 3:
        return cleaned[:max_chars]
    return cleaned[: max_chars - 3].rstrip() + "..."


class VariationProvider(ABC):
    """Şube bazlı metin varyasyonu üreten sağlayıcı arayüzü."""

    @abstractmethod
    def generate(
        self,
        *,
        branch: BranchAccount,
        manifest: ConceptManifest,
        shared_params: Mapping[str, Any],
        avoid_texts: Sequence[str] = (),
        attempt: int = 1,
    ) -> VariationOutput:
        """Verilen şube ve konsept manifesti için metin varyasyonu üretir."""


class MockVariationProvider(VariationProvider):
    """Çevrimdışı, sıfır maliyetli ve şubeye özel deterministik metin üreticisi."""

    _ANGLE_PHRASES: tuple[str, ...] = (
        "hedefe odaklı çalışma planıyla",
        "birebir rehberlik ve deneme analiziyle",
        "disiplinli konu tekrarıyla",
        "güçlü akademik kadro desteğiyle",
        "planlı soru çözüm seanslarıyla",
    )

    _BADGE_PHRASES: tuple[str, ...] = (
        "Sınırlı Kontenjan",
        "Erken Kayıt Avantajı",
        "Burs Fırsatı",
        "Özel Sınav Programı",
        "Hemen Başvur",
    )

    def generate(
        self,
        *,
        branch: BranchAccount,
        manifest: ConceptManifest,
        shared_params: Mapping[str, Any],
        avoid_texts: Sequence[str] = (),
        attempt: int = 1,
        retry_reason: str | None = None,
    ) -> VariationOutput:
        district = branch.district.strip()
        city = branch.city.strip()
        tone = branch.tone_notes.strip() or "samimi ve motive edici"
        variant_idx = (branch.id + attempt + len(avoid_texts)) % len(self._ANGLE_PHRASES)
        angle = self._ANGLE_PHRASES[variant_idx]
        retry_tag = f" [V{attempt}.{len(avoid_texts) + 1}]" if attempt > 1 or avoid_texts else ""
        active_year = date.today().year

        custom_raw_values = _extract_custom_raw_values(shared_params)
        custom_context = _extract_custom_campaign_context(manifest, shared_params)
        is_custom = manifest.code.startswith("custom_")
        fallback_custom_topic = ""
        if is_custom and custom_raw_values:
            fallback_custom_topic = str(
                custom_raw_values.get("shared_headline")
                or custom_raw_values.get("headline")
                or next(iter(custom_raw_values.values()), "")
            ).strip()
        topic = str(
            shared_params.get("campaign_topic")
            or shared_params.get("occasion_name")
            or shared_params.get("exam_name")
            or shared_params.get("campaign_title")
            or shared_params.get("card_mode")
            or fallback_custom_topic
            or manifest.name
        ).strip()
        locked_factual = extract_factual_shared_fields(shared_params)
        factual_defaults = {
            "exam_date": "16 - 17 OCAK",
            "exam_days": "Cumartesi - Pazar",
            "target_grades": "4, 5, 6, 7, 9, 10 ve 11. Sınıflar",
            "cta_text": "Başvuru için Hemen Bizi Arayın!",
        }

        text_fields: dict[str, str] = {}
        for spec in manifest.text_fields:
            if spec.name in FACTUAL_LOCKABLE_TEXT_FIELDS:
                candidate = locked_factual.get(spec.name) or factual_defaults[spec.name]
            elif spec.name in ("headline", "intro_banner_text", "overlay_title"):
                candidate = f"{district}: {topic}{retry_tag}"
            elif spec.name == "caption_hook":
                candidate = f"{district} şubemizde {angle} yeni döneme hazırız.{retry_tag}"
            elif spec.name == "badge_text":
                badge_phrase = self._BADGE_PHRASES[variant_idx % len(self._BADGE_PHRASES)]
                candidate = f"{district} {badge_phrase}{retry_tag}"
            elif spec.name == "subheadline":
                if is_custom:
                    candidate = f"{branch.display_name} ile {angle}{retry_tag}"
                else:
                    candidate = f"{city} / {district} öğrencileri için özel program"
            elif spec.name in ("body_or_quote", "mid_quote_text"):
                candidate = (
                    f"{branch.display_name} ile {district} merkezde {angle} "
                    f"hedeflerine emin adımlarla ilerle.{retry_tag}"
                )
            elif spec.name in ("quote_author", "mid_quote_author"):
                candidate = f"{district} Eğitim Kadrosu"
            elif spec.name == "pill_tags":
                candidate = f"#{branch.slug.replace('-', '')} #{manifest.code[:12]}"
            elif spec.name == "footer_tagline":
                candidate = f"{district} şubemizden bilgi alabilirsiniz."
            else:
                candidate = f"{district} {spec.label}{retry_tag}"

            text_fields[spec.name] = _fit_text(candidate, spec.max_chars)

        context_clause = ""
        if is_custom and custom_context:
            joined_ctx = "; ".join(custom_context.values())
            if len(joined_ctx) > 180:
                joined_ctx = joined_ctx[:177].rstrip() + "..."
            context_clause = f" Kampanya detayları: {joined_ctx}."
        caption_body = (
            f"{branch.display_name} ({district}/{city}) olarak {topic} kapsamında "
            f"{angle} yanınızdayız.{context_clause} İletişim tonu: {tone}.{retry_tag}"
        )

        district_tag = re.sub(r"[^a-z0-9]", "", branch.slug.split("-")[0]) or "sube"
        hashtags = [f"#{district_tag}egitim", f"#yks{active_year}", "#basari"]

        return VariationOutput(
            text_fields=text_fields,
            caption_body=caption_body,
            hashtags=hashtags,
        )


class HttpLLMVariationProvider(VariationProvider):
    """httpx REST istemcisi ile Gemini, OpenAI-uyumlu veya Ollama uç noktalarını çağırır."""

    def __init__(
        self,
        *,
        provider: str,
        api_key: str = "",
        model: str = "",
        base_url: str = "",
        timeout_sec: float = 30.0,
        client: httpx.Client | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.provider = provider.strip().lower()
        self.api_key = api_key
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.timeout_sec = timeout_sec
        self._client = client
        self._transport = transport

    def _build_prompts(
        self,
        *,
        branch: BranchAccount,
        manifest: ConceptManifest,
        shared_params: Mapping[str, Any],
        avoid_texts: Sequence[str],
        attempt: int,
    ) -> tuple[str, str]:
        system_prompt = (
            "Sen bir eğitim kurumu (dershane) sosyal medya metin yazarısın. "
            "İçerik her zaman Türkiye'deki bir eğitim kurumu / kurs / sınav hazırlık şubesi "
            "(YKS, LGS, bursluluk, rehberlik, kayıt) içindir. "
            "Yalnızca geçerli JSON üret. Şube logosu, telefon numarası, adres, renk veya "
            "URL gibi sabit marka alanlarını üretme; bunları sistem veritabanından ekler. "
            "JSON anahtarları: text_fields (nesne), caption_body (metin), hashtags (dizi), "
            "stock_query_en (opsiyonel 2-5 kelimelik İngilizce stok fotoğraf arama terimi, marka verisi içermez; "
            "her zaman eğitim/öğrenci/çalışma/okul/sınav temalı temiz İngilizce kelimeler üret, moda/kıyafet vb. alakasız konular yasak)."
        )
        fields_desc = [
            {
                "name": f.name,
                "label": f.label,
                "required": f.required,
                "max_chars": f.max_chars,
            }
            for f in manifest.text_fields
        ]
        user_payload: dict[str, Any] = {
            "concept_code": manifest.code,
            "concept_name": manifest.name,
            "branch_context": {
                "city": branch.city,
                "district": branch.district,
                "tone_notes": branch.tone_notes,
            },
            "shared_params": dict(shared_params),
            "required_text_fields": fields_desc,
            "max_hashtags": manifest.caption_rules.max_hashtags,
            "attempt": attempt,
        }
        if avoid_texts:
            user_payload["avoid_exact_texts"] = list(avoid_texts)
        return system_prompt, json.dumps(user_payload, ensure_ascii=False)

    def _post_json(
        self,
        url: str,
        *,
        headers: dict[str, str],
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        if self._client is not None:
            response = self._client.post(url, headers=headers, json=payload)
            response.raise_for_status()
            return response.json()

        with httpx.Client(
            timeout=self.timeout_sec,
            transport=self._transport,
        ) as client:
            response = client.post(url, headers=headers, json=payload)
            response.raise_for_status()
            return response.json()

    def _extract_raw_content(self, data: dict[str, Any]) -> str:
        if self.provider == "gemini":
            return data["candidates"][0]["content"]["parts"][0]["text"]
        if self.provider in ("openai_compatible", "openai"):
            return data["choices"][0]["message"]["content"]
        if self.provider == "ollama":
            return data["message"]["content"]
        raise VariationProviderError(f"Desteklenmeyen LLM sağlayıcı: '{self.provider}'.")

    def generate(
        self,
        *,
        branch: BranchAccount,
        manifest: ConceptManifest,
        shared_params: Mapping[str, Any],
        avoid_texts: Sequence[str] = (),
        attempt: int = 1,
        retry_reason: str | None = None,
    ) -> VariationOutput:
        system_prompt, user_prompt = self._build_prompts(
            branch=branch,
            manifest=manifest,
            shared_params=shared_params,
            avoid_texts=avoid_texts,
            attempt=attempt,
        )

        if self.provider == "gemini":
            base = self.base_url or "https://generativelanguage.googleapis.com"
            model = self.model or "gemini-2.0-flash"
            url = f"{base}/v1beta/models/{model}:generateContent?key={self.api_key}"
            headers = {"Content-Type": "application/json"}
            payload: dict[str, Any] = {
                "systemInstruction": {"parts": [{"text": system_prompt}]},
                "contents": [{"parts": [{"text": user_prompt}]}],
                "generationConfig": {"responseMimeType": "application/json"},
            }
        elif self.provider in ("openai_compatible", "openai"):
            base = self.base_url or "https://api.openai.com/v1"
            model = self.model or "gpt-4o-mini"
            url = f"{base}/chat/completions"
            headers = {
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.api_key}",
            }
            payload = {
                "model": model,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                "response_format": {"type": "json_object"},
            }
        elif self.provider == "ollama":
            base = self.base_url or "http://localhost:11434"
            model = self.model or "llama3.1"
            url = f"{base}/api/chat"
            headers = {"Content-Type": "application/json"}
            payload = {
                "model": model,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                "format": "json",
                "stream": False,
            }
        else:
            raise VariationProviderError(
                f"Desteklenmeyen LLM sağlayıcı: '{self.provider}'."
            )

        try:
            response_data = self._post_json(url, headers=headers, payload=payload)
            raw_text = self._extract_raw_content(response_data)
            cleaned_json = _CODE_FENCE_RE.sub("", raw_text.strip()).strip()
            parsed = json.loads(cleaned_json)
            return VariationOutput.model_validate(parsed)
        except (
            httpx.HTTPError,
            KeyError,
            IndexError,
            TypeError,
            json.JSONDecodeError,
            ValidationError,
        ) as exc:
            raise VariationProviderError(
                f"LLM sağlayıcı yanıtı alınamadı veya doğrulanamadı ({self.provider}): {exc}"
            ) from exc


def _build_structured_variation_prompts(
    *,
    branch: BranchAccount,
    manifest: ConceptManifest,
    shared_params: Mapping[str, Any],
    avoid_texts: Sequence[str],
    attempt: int,
    retry_reason: str | None,
    today: date | None = None,
) -> tuple[str, str]:
    active_date = today or date.today()
    active_year = active_date.year
    locked_factual = extract_factual_shared_fields(shared_params)
    custom_context = _extract_custom_campaign_context(manifest, shared_params)
    one_shot_example = json.dumps(
        {
            "text_fields": {
                "headline": "Bakırköy'de Ara Tatil Etütleri",
                "subheadline": "Eksik konular için planlı çalışma fırsatı",
                "body_or_quote": (
                    "Düzenli deneme analizi ve birebir soru çözüm dersleriyle "
                    "sınav hedeflerinize emin adımlarla hazırlanın."
                ),
                "quote_author": "Bakırköy Rehberlik Birimi",
                "pill_tags": "Etüt • Deneme • Rehberlik",
            },
            "caption_body": (
                "Bakırköy şubemizde ara tatil hızlandırma ve soru çözüm grupları "
                "için erken kayıt dönemi başladı. Sınırlı kontenjan fırsatlarından "
                "yararlanmak için şubemizden bilgi alın ve hemen kayıt olun."
            ),
            "hashtags": ["#erkenkayit", "#dershane", f"#yks{active_year}"],
            "stock_query_en": "students studying classroom desk",
        },
        ensure_ascii=False,
    )
    system_parts = [
        "Sen Türkiye'deki bir eğitim kurumu (dershane / kurs merkezi) için "
        "Instagram içerikleri hazırlayan deneyimli bir Türkçe sosyal medya metin yazarısın. "
        "İçerik her zaman Türkiye'deki bir eğitim kurumu / kurs / sınav hazırlık şubesi "
        "(YKS, LGS, bursluluk, rehberlik, kayıt) içindir.",
        f"TARİH VE YIL KURALI: Bugünün tarihi: {active_date.isoformat()}, aktif yıl: {active_year}. "
        f"Kampanya brief'inde / `shared_params` içinde açıkça belirtilmedikçe geçmiş yıl "
        f"(ör. {active_year - 1} veya daha eski yıllar) yazmak KESİNLİKLE YASAKTIR; her zaman aktif "
        f"yıl ({active_year}) veya yaklaşan dönem ({active_year}/{active_year + 1}) tarihlerini kullan.",
        "Yalnızca manifestte tanımlanan dinamik metin alanlarını (`text_fields`), "
        "`caption_body`, `hashtags` ve opsiyonel `stock_query_en` (marka/şube bilgisi içermeyen "
        "2-5 kelimelik İngilizce stok arama terimi, en fazla 80 karakter; her zaman "
        "eğitim/öğrenci/çalışma/okul/sınav temalı temiz İngilizce kelimeler üretmelidir, "
        "moda/kıyafet vb. alakasız konular yasaktır) alanlarını üret.",
        "ASLA marka adı, logo yolu, renk kodu, telefon numarası, adres, font adı, "
        "başvuru URL'i veya sabit marka sloganı üretme/uydurma; bu sabit marka "
        "varlıkları Python tarafında SQLite veritabanından otomatik enjekte edilir.",
        "KURALLAR:",
        "1) Alan etiketlerini ve yer tutucuları ('Ana Başlık', 'Alt Başlık', 'Kanca', "
        "'Alıntı veya Gövde Metni', 'Caption', 'Etiketler' veya 'headline' gibi alan adlarını) "
        "AYNEN ÇIKTI OLARAK YAZMA. Her alana kampanya konusuna ve şube ilçesine uygun özgün "
        "bir Türkçe metin yaz.",
        "2) `branch_context.tone_notes` içindeki iletişim tonu sıfatlarını ('Akademik, Dinamik', "
        "'Samimi', 'Disiplinli' gibi) kelimesi kelimesine başlığa veya gövde metnine kopyalama; "
        "bunları yalnızca yazım üslubunu belirleyen bir rehber olarak kullan.",
        "3) Yalnızca ham kampanya adını/konusunu tek başına başlık ya da caption olarak AYNEN "
        "TEKRAR ETME. Başlık (`headline`) kısa, vurucu ve tam anlamlı 3-5 kelimelik olsun; "
        "`max_chars` sınırına sığdırmak için son kelimeyi yarıda kesme.",
        "4) Türkiye'deki dershane ve kurs merkezi Instagram paylaşımlarına uygun, doğal, "
        "dil bilgisi hatasız ve akıcı Türkçe kullan. 'kaydedin', 'yaklaşıyın', "
        "'hava suyunu hedef alan' veya 'eski sınav' gibi uydurma/anlamsız/çeviri kokan "
        "ifadeler ASLA kullanma; yabancı alfabe karakteri ekleme; temiz 'siz' kipiyle "
        "'kayıt olun', 'bilgi alın', 'kontenjan', 'erken kayıt', 'birebir rehberlik', "
        "'deneme analizi' gibi doğal ifadeler tercih et.",
        "5) `caption_body` en az 2 anlamlı ve eksiksiz Türkçe cümle içermelidir "
        "(1. cümle: şube ilçe bağlamına uygun bilgilendirme; 2. cümle: harekete geçirici çağrı) "
        "ve kampanya başlığının veya kanca cümlenin birebir kopyası olmamalıdır. "
        "`caption_rules.include_contact_block` veya `include_address` doğruysa telefon/adres "
        "zaten otomatik eklenir; metin içinde ham telefon, URL veya `@handle` yazma.",
        "6) `hashtags` alanına yalnızca kısa, okunaklı ve anlamlı Türkçe eğitim etiketleri yaz "
        f"(örn. '#erkenkayit', '#dershane', '#yks{active_year}'); harf hatası veya bitişik anlamsız kelimeler üretme.",
        "7) Her alan için manifestteki `max_chars` maksimum karakter sınırına (boşluklar "
        "ve noktalama işaretleri dahil) kesinlikle uy ve sonuna '...' koyarak kelime kesme.",
        "8) ŞUBE ÖZGÜNLÜĞÜ VE OLGUSAL SABİTLİK: `headline`, `caption_hook`, `caption_body` ve "
        "`badge_text` alanlarını şubenin `branch_context.district` ilçesine ve `branch_context.tone_notes` "
        "üslubuna göre her şube için doğal ve özgün biçimde farklılaştır. Buna karşın kampanya formundan "
        "gelen ortak olgusal/yapısal alanlar (`exam_date`, `exam_days`, `target_grades`, `cta_text`, "
        "ortak kampanya konusu) tüm şubelerde BİREBİR AYNI kalmalıdır; şubeye göre farklı sınav ayı, "
        "farklı gün veya farklı sınıf seviyesi ASLA uydurma.",
        f"ÖRNEK ÇIKTI STİLİ (buradaki ilçe ve kampanya adını kopyalama; yalnızca mevcut "
        f"şemada istenen `text_fields` anahtarlarını doldur): {one_shot_example}",
        "Yalnızca verilen JSON şemasına birebir uyan geçerli JSON döndür; açıklama "
        "veya markdown kod çiti ekleme.",
    ]
    if locked_factual:
        system_parts.append(
            "KİLİTLİ KAMPANYA BİLGİLERİ: `locked_factual_fields` içindeki alanlar "
            "(sınav tarihi, günler, hedef sınıflar, ortak kampanya konusu vb.) partideki TÜM "
            "şubeler için sabitlenmiştir; ilgili `text_fields` alanlarında ve `caption_body` içinde "
            "bu bilgilere birebir sadık kal."
        )
    if custom_context or manifest.code.startswith("custom_"):
        system_parts.append(
            "KAMPANYA DÜZEYİNDE ORTAK BAĞLAM (Q1→A): `campaign_shared_context` içindeki dinamik "
            "alan girdileri tüm şubeler için ortak olgusal/kampanya bağlamıdır; bu veriyi koruyarak "
            "her şube için `headline` / `overlay_title`, `subheadline`, `badge_text` ve `caption_body` "
            "metinlerini şubenin ilçesine ve iletişim tonuna göre özgün çeşitlendir."
        )
    concept_guide = _CONCEPT_WRITING_GUIDES.get(manifest.code)
    if concept_guide:
        system_parts.append(concept_guide)
    if retry_reason or avoid_texts:
        system_parts.append(
            "YENİDEN DENEME KURALI: Verilen `retry_reason` sorununu mutlaka düzelt; "
            "alan etiketlerini ('Ana Başlık' vb.), ton sıfatlarını veya ham kampanya adını "
            "aynen yazma, geçmiş yıl kullanma, karakter sınırını aşma ve `forbidden_texts` "
            "listesindeki önceki metinlerden belirgin biçimde farklı bir ifade kullan."
        )
    system_prompt = " ".join(system_parts)

    fields_desc = [
        {
            "name": f.name,
            "label": f.label,
            "required": f.required,
            "max_chars": f.max_chars,
            **({"placeholder": f.placeholder} if f.placeholder else {}),
        }
        for f in manifest.text_fields
        if f.name not in FORBIDDEN_TEXT_FIELD_NAMES
    ]
    primary_phone = (branch.phone_primary or branch.phone or "").strip()
    user_payload: dict[str, Any] = {
        "current_date": active_date.isoformat(),
        "current_year": active_year,
        "concept_code": manifest.code,
        "concept_name": manifest.name,
        "branch_context": {
            "city": branch.city,
            "district": branch.district,
            "handle": branch.handle,
            "has_phone": bool(primary_phone),
            "has_address": bool(branch.address.strip()),
            "tone_notes": branch.tone_notes,
        },
        "shared_params": dict(shared_params),
        **({"campaign_shared_context": custom_context} if custom_context else {}),
        **({"locked_factual_fields": locked_factual} if locked_factual else {}),
        "text_fields": fields_desc,
        "caption_rules": {
            "required": manifest.caption_rules.required,
            "include_contact_block": manifest.caption_rules.include_contact_block,
            "include_address": manifest.caption_rules.include_address,
            "include_brand_tagline": manifest.caption_rules.include_brand_tagline,
            "max_hashtags": manifest.caption_rules.max_hashtags,
        },
        "attempt": attempt,
    }
    if avoid_texts:
        user_payload["forbidden_texts"] = list(avoid_texts)
        user_payload["instruction"] = (
            "forbidden_texts listesindeki metinlerle aynı veya çok benzer ifadeler kullanma."
        )
    if retry_reason:
        user_payload["retry_reason"] = retry_reason

    return system_prompt, json.dumps(user_payload, ensure_ascii=False)


class OllamaVariationProvider(VariationProvider):
    """Yerel Ollama `/api/chat` uç noktasını yapısal JSON şeması ile çağıran sağlayıcı."""

    DEFAULT_BASE_URL = "http://localhost:11434"
    DEFAULT_MODEL = "qwen2.5:7b"
    DEFAULT_TIMEOUT_SEC = 60.0

    def __init__(
        self,
        *,
        base_url: str = DEFAULT_BASE_URL,
        model: str = DEFAULT_MODEL,
        timeout_sec: float = DEFAULT_TIMEOUT_SEC,
        temperature: float = 0.7,
        client: httpx.Client | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.strip().rstrip("/") or self.DEFAULT_BASE_URL
        self.model = model.strip() or self.DEFAULT_MODEL
        if timeout_sec <= 0:
            raise ValueError("Ollama zaman aşımı (timeout_sec) pozitif olmalıdır.")
        self.timeout_sec = float(timeout_sec)
        self.temperature = temperature
        self._client = client
        self._transport = transport

    def _build_prompts(
        self,
        *,
        branch: BranchAccount,
        manifest: ConceptManifest,
        shared_params: Mapping[str, Any],
        avoid_texts: Sequence[str],
        attempt: int,
        retry_reason: str | None,
    ) -> tuple[str, str]:
        return _build_structured_variation_prompts(
            branch=branch,
            manifest=manifest,
            shared_params=shared_params,
            avoid_texts=avoid_texts,
            attempt=attempt,
            retry_reason=retry_reason,
        )

    def _post_chat(self, url: str, payload: dict[str, Any]) -> dict[str, Any]:
        headers = {"Content-Type": "application/json"}
        try:
            if self._client is not None:
                response = self._client.post(
                    url,
                    headers=headers,
                    json=payload,
                    timeout=self.timeout_sec,
                )
            else:
                with httpx.Client(
                    timeout=self.timeout_sec,
                    transport=self._transport,
                ) as client:
                    response = client.post(url, headers=headers, json=payload)
            response.raise_for_status()
        except httpx.TimeoutException as exc:
            raise VariationProviderError(
                f"Ollama yanıtı {self.timeout_sec:g} saniye içinde zaman aşımına uğradı "
                f"(model: '{self.model}'). Daha hızlı bir model (örn. qwen2.5:3b) seçebilir, "
                "STUDIO_LLM_TIMEOUT süresini artırabilir veya çevrimdışı manuel metin "
                "girişini kullanabilirsiniz."
            ) from exc
        except httpx.ConnectError as exc:
            raise VariationProviderError(
                f"Ollama servisine bağlanılamadı ({url}). Ollama kapalı veya erişilemiyor "
                "olabilir; servisi başlatın ya da çevrimdışı manuel metin girişini kullanın."
            ) from exc
        except httpx.HTTPStatusError as exc:
            status_code = exc.response.status_code
            if status_code == 404:
                raise VariationProviderError(
                    f"Ollama modeli bulunamadı (HTTP 404, model: '{self.model}'). "
                    f"Modeli indirmek için 'ollama pull {self.model}' komutunu çalıştırın "
                    "veya çevrimdışı manuel metin girişini kullanın."
                ) from exc
            detail = exc.response.text.strip()[:200]
            raise VariationProviderError(
                f"Ollama sunucusu HTTP {status_code} hatası döndürdü "
                f"(model: '{self.model}'): {detail}. Çevrimdışı manuel metin girişini "
                "kullanabilirsiniz."
            ) from exc
        except httpx.HTTPError as exc:
            raise VariationProviderError(
                f"Ollama iletişim hatası ({url}): {exc}. Çevrimdışı manuel metin "
                "girişini kullanabilirsiniz."
            ) from exc

        try:
            data = response.json()
        except ValueError as exc:
            raise VariationProviderError(
                "Ollama sunucusundan geçerli JSON gövdesi alınamadı. Çevrimdışı manuel "
                "metin girişini kullanabilirsiniz."
            ) from exc

        if not isinstance(data, dict):
            raise VariationProviderError(
                "Ollama yanıtı beklenen JSON nesnesi biçiminde değil."
            )
        if data.get("error"):
            raise VariationProviderError(
                f"Ollama hata bildirdi (model: '{self.model}'): {data['error']}. "
                "Çevrimdışı manuel metin girişini kullanabilirsiniz."
            )
        return data

    def generate(
        self,
        *,
        branch: BranchAccount,
        manifest: ConceptManifest,
        shared_params: Mapping[str, Any],
        avoid_texts: Sequence[str] = (),
        attempt: int = 1,
        retry_reason: str | None = None,
    ) -> VariationOutput:
        system_prompt, user_prompt = self._build_prompts(
            branch=branch,
            manifest=manifest,
            shared_params=shared_params,
            avoid_texts=avoid_texts,
            attempt=attempt,
            retry_reason=retry_reason,
        )
        url = f"{self.base_url}/api/chat"
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "format": build_ollama_json_schema(manifest),
            "stream": False,
            "options": {
                "temperature": self.temperature,
                "top_p": 0.9,
                "repeat_penalty": 1.1,
                "num_ctx": 4096,
            },
        }

        data = self._post_chat(url, payload)
        message = data.get("message")
        raw_text = message.get("content") if isinstance(message, dict) else None
        if not isinstance(raw_text, str) or not raw_text.strip():
            raise VariationProviderError(
                "Ollama yanıtında beklenen 'message.content' metni bulunamadı."
            )

        cleaned_json = _CODE_FENCE_RE.sub("", raw_text.strip()).strip()
        try:
            parsed = json.loads(cleaned_json)
        except json.JSONDecodeError as exc:
            raise VariationSchemaError(
                f"Ollama yanıtı geçerli JSON değil: {exc}"
            ) from exc

        if not isinstance(parsed, dict) or not isinstance(parsed.get("text_fields"), dict):
            raise VariationSchemaError(
                "Ollama JSON yanıtında 'text_fields' nesnesi eksik veya geçersiz."
            )

        try:
            output = VariationOutput.model_validate(parsed)
        except ValidationError as exc:
            raise VariationSchemaError(
                f"Ollama yanıtı temel çıktı şemasına uymuyor: {exc}"
            ) from exc

        return validate_variation_output(
            output,
            manifest,
            shared_params=shared_params,
            branch=branch,
        )


_GEMINI_UNSUPPORTED_SCHEMA_KEYS: frozenset[str] = frozenset(
    {
        "additionalProperties",
        "additional_properties",
        "$schema",
        "$defs",
        "definitions",
        "$ref",
        "default",
        "title",
        "const",
        "exclusiveMinimum",
        "exclusiveMaximum",
    }
)


def _sanitize_gemini_schema(schema: Mapping[str, Any]) -> dict[str, Any]:
    """Gemini `response_schema` için Pydantic JSON şemasındaki desteklenmeyen anahtarları temizler."""
    defs = schema.get("$defs")
    if not isinstance(defs, Mapping):
        defs = schema.get("definitions")
    defs_map: Mapping[str, Any] = defs if isinstance(defs, Mapping) else {}

    def _resolve_node(node: Any, seen_refs: frozenset[str] = frozenset()) -> Any:
        if isinstance(node, Mapping):
            ref = node.get("$ref")
            if isinstance(ref, str) and ref not in seen_refs:
                ref_name = ref.split("/")[-1]
                target = defs_map.get(ref_name)
                if isinstance(target, Mapping):
                    merged = dict(target)
                    for k, v in node.items():
                        if k != "$ref":
                            merged[k] = v
                    return _resolve_node(merged, seen_refs | {ref})

            cleaned: dict[str, Any] = {}
            for key, value in node.items():
                if key in _GEMINI_UNSUPPORTED_SCHEMA_KEYS:
                    continue
                if key == "properties" and isinstance(value, Mapping):
                    cleaned[key] = {
                        str(prop_name): _resolve_node(prop_schema, seen_refs)
                        for prop_name, prop_schema in value.items()
                    }
                elif key in ("items", "prefixItems"):
                    if isinstance(value, Mapping):
                        cleaned[key] = _resolve_node(value, seen_refs)
                    elif isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
                        cleaned[key] = [_resolve_node(item, seen_refs) for item in value]
                    else:
                        cleaned[key] = value
                elif key in ("anyOf", "any_of", "oneOf", "allOf") and isinstance(
                    value, Sequence
                ) and not isinstance(value, (str, bytes)):
                    cleaned[key] = [_resolve_node(item, seen_refs) for item in value]
                else:
                    cleaned[key] = _resolve_node(value, seen_refs)
            return cleaned
        if isinstance(node, Sequence) and not isinstance(node, (str, bytes)):
            return [_resolve_node(item, seen_refs) for item in node]
        return node

    sanitized = _resolve_node(schema)
    return sanitized if isinstance(sanitized, dict) else {}


class GeminiVariationProvider(VariationProvider):
    """Resmi `google-genai` SDK'sı ile Gemini metin varyasyonu üreten sağlayıcı."""

    DEFAULT_MODEL = "gemini-2.5-flash"

    def __init__(
        self,
        *,
        settings: Settings | None = None,
        model: str = DEFAULT_MODEL,
        temperature: float = 0.7,
        client: Any | None = None,
    ) -> None:
        self.settings = settings
        candidate_model = (model or "").strip()
        if not candidate_model or "gemini" not in candidate_model.lower():
            fallback_model = (
                (settings.gemini_text_model if settings is not None else "") or ""
            ).strip()
            if fallback_model and "gemini" in fallback_model.lower():
                candidate_model = fallback_model
            else:
                candidate_model = self.DEFAULT_MODEL
        self.model = candidate_model
        self.temperature = temperature
        self._client = client

    def _call_gemini(
        self,
        active_client: Any,
        *,
        system_prompt: str,
        user_prompt: str,
        response_schema: Mapping[str, Any] | type[BaseModel],
    ) -> str:
        from google.genai import types

        from app.services.google_ai_service import GoogleAIError

        if isinstance(response_schema, type) and issubclass(response_schema, BaseModel):
            sanitized_schema = _sanitize_gemini_schema(response_schema.model_json_schema())
        else:
            sanitized_schema = _sanitize_gemini_schema(response_schema)

        try:
            response = active_client.models.generate_content(
                model=self.model,
                contents=user_prompt,
                config=types.GenerateContentConfig(
                    system_instruction=system_prompt,
                    response_mime_type="application/json",
                    response_schema=sanitized_schema,
                    temperature=self.temperature,
                ),
            )
        except GoogleAIError as exc:
            raise VariationProviderError(str(exc)) from exc
        except Exception as exc:
            raise VariationProviderError(
                f"Gemini metin varyasyonu çağrısı başarısız oldu (model: '{self.model}'): {exc}"
            ) from exc

        raw_text = getattr(response, "text", None)
        if not isinstance(raw_text, str) or not raw_text.strip():
            raise VariationProviderError(
                "Gemini yanıtında beklenen JSON metni bulunamadı."
            )
        return raw_text

    def _parse_and_validate(
        self,
        raw_text: str,
        *,
        manifest: ConceptManifest,
        shared_params: Mapping[str, Any],
        branch: BranchAccount,
    ) -> VariationOutput:
        cleaned_json = _CODE_FENCE_RE.sub("", raw_text.strip()).strip()
        try:
            parsed = json.loads(cleaned_json)
        except json.JSONDecodeError as exc:
            raise VariationSchemaError(
                f"Gemini yanıtı geçerli JSON değil: {exc}"
            ) from exc

        if not isinstance(parsed, dict) or not isinstance(parsed.get("text_fields"), dict):
            raise VariationSchemaError(
                "Gemini JSON yanıtında 'text_fields' nesnesi eksik veya geçersiz."
            )

        normalized_fields: dict[str, Any] = dict(parsed["text_fields"])
        for spec in manifest.text_fields:
            if spec.name in FORBIDDEN_TEXT_FIELD_NAMES:
                continue
            val = normalized_fields.get(spec.name)
            if val is None and not spec.required:
                normalized_fields[spec.name] = ""
            elif isinstance(val, str):
                normalized_fields[spec.name] = re.sub(r"\s+", " ", val).strip()
        parsed["text_fields"] = normalized_fields
        if parsed.get("caption_body") is None:
            parsed["caption_body"] = ""
        if parsed.get("hashtags") is None:
            parsed["hashtags"] = []
        if parsed.get("stock_query_en") is None:
            parsed["stock_query_en"] = ""

        try:
            output = VariationOutput.model_validate(parsed)
        except ValidationError as exc:
            raise VariationSchemaError(
                f"Gemini yanıtı temel çıktı şemasına uymuyor: {exc}"
            ) from exc

        return validate_variation_output(
            output,
            manifest,
            shared_params=shared_params,
            branch=branch,
            strict_turkish_quality=True,
        )

    def _repair_variation_output(
        self,
        active_client: Any,
        *,
        system_prompt: str,
        user_prompt: str,
        previous_raw: str,
        error_reason: str,
        response_schema: Mapping[str, Any] | type[BaseModel],
    ) -> str:
        repair_payload = {
            "task": "Önceki JSON çıktısındaki şema/kalite hatasını yalnızca bozuk alanları düzelterek onar.",
            "error_reason": error_reason,
            "previous_output": previous_raw[:1500],
            "original_request": json.loads(user_prompt),
        }
        return self._call_gemini(
            active_client,
            system_prompt=system_prompt,
            user_prompt=json.dumps(repair_payload, ensure_ascii=False),
            response_schema=response_schema,
        )

    def generate(
        self,
        *,
        branch: BranchAccount,
        manifest: ConceptManifest,
        shared_params: Mapping[str, Any],
        avoid_texts: Sequence[str] = (),
        attempt: int = 1,
        retry_reason: str | None = None,
    ) -> VariationOutput:
        from app.services.google_ai_service import GoogleAIError, create_genai_client

        system_prompt, user_prompt = _build_structured_variation_prompts(
            branch=branch,
            manifest=manifest,
            shared_params=shared_params,
            avoid_texts=avoid_texts,
            attempt=attempt,
            retry_reason=retry_reason,
        )
        raw_schema = build_variation_response_model(manifest).model_json_schema()
        response_schema = _sanitize_gemini_schema(raw_schema)

        try:
            active_client = self._client or create_genai_client(self.settings)
        except GoogleAIError as exc:
            raise VariationProviderError(str(exc)) from exc

        raw_text = self._call_gemini(
            active_client,
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            response_schema=response_schema,
        )
        try:
            return self._parse_and_validate(
                raw_text,
                manifest=manifest,
                shared_params=shared_params,
                branch=branch,
            )
        except VariationSchemaError as first_exc:
            repaired_raw = self._repair_variation_output(
                active_client,
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                previous_raw=raw_text,
                error_reason=str(first_exc),
                response_schema=response_schema,
            )
            return self._parse_and_validate(
                repaired_raw,
                manifest=manifest,
                shared_params=shared_params,
                branch=branch,
            )


def create_variation_provider(settings: Settings | None = None) -> VariationProvider:
    """Yapılandırma ayarlarına göre uygun VariationProvider örneğini oluşturur."""
    active = settings or get_settings()
    if active.llm_provider == "mock":
        return MockVariationProvider()
    if active.llm_provider == "gemini":
        effective_settings = active
        if (
            not active.gemini_api_key.get_secret_value().strip()
            and active.llm_api_key.get_secret_value().strip()
        ):
            effective_settings = active.model_copy(
                update={"gemini_api_key": active.llm_api_key}
            )
        return GeminiVariationProvider(
            settings=effective_settings,
            model=(
                active.gemini_text_model
                or GeminiVariationProvider.DEFAULT_MODEL
            ).strip(),
        )
    if active.llm_provider == "ollama":
        return OllamaVariationProvider(
            base_url=active.llm_base_url or active.ollama_base_url,
            model=active.llm_model or OllamaVariationProvider.DEFAULT_MODEL,
            timeout_sec=active.llm_timeout_sec,
        )
    return HttpLLMVariationProvider(
        provider=active.llm_provider,
        api_key=active.llm_api_key.get_secret_value(),
        model=active.llm_model,
        base_url=active.llm_base_url,
        timeout_sec=active.llm_timeout_sec,
    )


def _invoke_provider_generate(
    provider: VariationProvider,
    *,
    branch: BranchAccount,
    manifest: ConceptManifest,
    shared_params: Mapping[str, Any],
    avoid_texts: Sequence[str],
    attempt: int,
    retry_reason: str | None,
) -> VariationOutput:
    kwargs: dict[str, Any] = {
        "branch": branch,
        "manifest": manifest,
        "shared_params": shared_params,
        "avoid_texts": avoid_texts,
        "attempt": attempt,
    }
    try:
        sig = inspect.signature(provider.generate)
        if "retry_reason" in sig.parameters or any(
            p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
        ):
            kwargs["retry_reason"] = retry_reason
    except (TypeError, ValueError):
        pass
    return provider.generate(**kwargs)


class VariationService:
    """CampaignBatch içindeki şubeler için metin üretimi ve kopya koruma servisi."""

    def __init__(
        self,
        provider: VariationProvider,
        *,
        max_duplicate_retries: int = 3,
        max_schema_retries: int = 2,
    ) -> None:
        self.provider = provider
        self.max_duplicate_retries = max_duplicate_retries
        self.max_schema_retries = max_schema_retries

    def generate_for_batch(
        self,
        conn: sqlite3.Connection,
        batch_id: int,
        *,
        now: datetime | None = None,
    ) -> BatchVariationResult:
        """Partideki bekleyen işler için özgün metinler üretir; çakışmada tekrar dener."""
        batch_row = conn.execute(
            "SELECT * FROM campaign_batches WHERE id = ?",
            (batch_id,),
        ).fetchone()
        if batch_row is None:
            raise VariationError(f"Üretim partisi bulunamadı (batch_id={batch_id}).")

        batch = CampaignBatch.from_row(batch_row)
        manifest = get_template_manifest(conn, batch.concept_code)
        primary_field = get_primary_text_field_name(manifest)

        job_rows = conn.execute(
            "SELECT * FROM content_jobs WHERE batch_id = ? ORDER BY id ASC",
            (batch_id,),
        ).fetchall()
        jobs = [ContentJob.from_row(row) for row in job_rows]

        seen_fields: dict[str, set[str]] = {
            spec.name: set()
            for spec in manifest.text_fields
            if is_cross_branch_unique_field(spec.name, manifest)
        }
        seen_captions: set[str] = set()
        locked_factual_fields: dict[str, str] = extract_factual_shared_fields(
            batch.shared_params
        )
        target_statuses = {
            JobStatus.TASLAK,
            JobStatus.REVIZE_GEREKLI,
            JobStatus.HATA,
        }

        for existing_job in jobs:
            if existing_job.status not in target_statuses:
                for fname, seen_set in seen_fields.items():
                    f_val = existing_job.text_fields.get(fname, "")
                    if f_val:
                        seen_set.add(normalize_for_dedup(f_val))
                c_val = str(
                    existing_job.generated_props.get("caption_body")
                    or existing_job.caption
                )
                if c_val:
                    seen_captions.add(normalize_for_dedup(c_val))
                for fkey in FACTUAL_LOCKABLE_TEXT_FIELDS:
                    if fkey not in locked_factual_fields:
                        locked_val = str(existing_job.text_fields.get(fkey, "")).strip()
                        if locked_val:
                            locked_factual_fields[fkey] = locked_val

        results: list[BranchVariationResult] = []
        for job in jobs:
            if job.status not in target_statuses:
                continue

            finished_result = self._generate_for_single_job(
                conn,
                job=job,
                batch=batch,
                manifest=manifest,
                primary_field=primary_field,
                seen_fields=seen_fields,
                seen_captions=seen_captions,
                locked_factual_fields=locked_factual_fields,
                initial_avoid_texts=(),
                now=now,
            )
            results.append(finished_result)

        return BatchVariationResult(batch_id=batch_id, results=results)

    def generate_for_job(
        self,
        conn: sqlite3.Connection,
        job_id: int,
        *,
        now: datetime | None = None,
    ) -> BranchVariationResult:
        """Tek bir şube işi için kopya-korumalı metin yeniden üretimi yapar."""
        row = conn.execute(
            "SELECT * FROM content_jobs WHERE id = ?",
            (job_id,),
        ).fetchone()
        if row is None:
            raise VariationError(f"İçerik işi bulunamadı (job_id={job_id}).")

        job = ContentJob.from_row(row)
        if job.status == JobStatus.RENDER_KUYRUKTA:
            raise InvalidTransitionError(
                "Render kuyruğundaki iş için metin yeniden üretilemez."
            )

        batch_row = conn.execute(
            "SELECT * FROM campaign_batches WHERE id = ?",
            (job.batch_id,),
        ).fetchone()
        if batch_row is None:
            raise VariationError(f"Üretim partisi bulunamadı (batch_id={job.batch_id}).")

        batch = CampaignBatch.from_row(batch_row)
        manifest = get_template_manifest(conn, batch.concept_code)
        primary_field = get_primary_text_field_name(manifest)
        timestamp = now or datetime.now(timezone.utc)

        initial_avoid_texts: list[str] = []
        old_primary = job.text_fields.get(primary_field, "").strip()
        if old_primary:
            initial_avoid_texts.append(old_primary)
        old_caption_body = str(
            job.generated_props.get("caption_body") or job.caption or ""
        ).strip()
        if old_caption_body and old_caption_body not in initial_avoid_texts:
            initial_avoid_texts.append(old_caption_body)

        if job.status == JobStatus.METIN_HAZIR:
            prev_status = job.status
            job = job.transition_to(
                JobStatus.REVIZE_GEREKLI,
                note="Tek şube yeniden üretim istendi.",
                now=timestamp,
            )
            _persist_job_update(
                conn,
                job,
                from_status=prev_status,
                actor="operator",
                note="Tek şube yeniden üretim istendi.",
            )
        elif job.status in (
            JobStatus.RENDER_EDILDI,
            JobStatus.ONAYLANDI,
            JobStatus.PAYLASILDI,
        ):
            prev_status = job.status
            job = job.transition_to(
                JobStatus.REVIZE_GEREKLI,
                by_operator=True,
                note="Tek şube yeniden üretim istendi.",
                now=timestamp,
            )
            _persist_job_update(
                conn,
                job,
                from_status=prev_status,
                actor="operator",
                note="Tek şube yeniden üretim istendi.",
            )

        sibling_rows = conn.execute(
            "SELECT * FROM content_jobs WHERE batch_id = ? AND id != ? ORDER BY id ASC",
            (batch.id, job_id),
        ).fetchall()
        seen_fields: dict[str, set[str]] = {
            spec.name: set()
            for spec in manifest.text_fields
            if is_cross_branch_unique_field(spec.name, manifest)
        }
        seen_captions: set[str] = set()
        locked_factual_fields: dict[str, str] = extract_factual_shared_fields(
            batch.shared_params
        )
        for sib_row in sibling_rows:
            sib = ContentJob.from_row(sib_row)
            if sib.status in (JobStatus.TASLAK, JobStatus.HATA):
                continue
            for fname, seen_set in seen_fields.items():
                f_val = sib.text_fields.get(fname, "")
                if f_val:
                    seen_set.add(normalize_for_dedup(f_val))
            c_val = str(sib.generated_props.get("caption_body") or sib.caption)
            if c_val:
                seen_captions.add(normalize_for_dedup(c_val))
            for fkey in FACTUAL_LOCKABLE_TEXT_FIELDS:
                if fkey not in locked_factual_fields:
                    locked_val = str(sib.text_fields.get(fkey, "")).strip()
                    if locked_val:
                        locked_factual_fields[fkey] = locked_val

        return self._generate_for_single_job(
            conn,
            job=job,
            batch=batch,
            manifest=manifest,
            primary_field=primary_field,
            seen_fields=seen_fields,
            seen_captions=seen_captions,
            locked_factual_fields=locked_factual_fields,
            initial_avoid_texts=initial_avoid_texts,
            now=timestamp,
        )

    def _generate_for_single_job(
        self,
        conn: sqlite3.Connection,
        *,
        job: ContentJob,
        batch: CampaignBatch,
        manifest: ConceptManifest,
        primary_field: str,
        seen_fields: dict[str, set[str]],
        seen_captions: set[str],
        locked_factual_fields: dict[str, str],
        initial_avoid_texts: Sequence[str],
        now: datetime | None,
    ) -> BranchVariationResult:
        branch = get_branch(conn, job.branch_id)
        timestamp = now or datetime.now(timezone.utc)
        avoid_texts = list(initial_avoid_texts)
        duplicate_seen = False
        attempt = 0
        duplicate_retries_used = 0
        schema_retries_used = 0
        retry_reason: str | None = None

        while True:
            attempt += 1
            effective_shared_params: dict[str, Any] = dict(batch.shared_params)
            for fkey, fval in locked_factual_fields.items():
                if fval and not str(effective_shared_params.get(fkey) or "").strip():
                    effective_shared_params[fkey] = fval
            try:
                raw_output = _invoke_provider_generate(
                    self.provider,
                    branch=branch,
                    manifest=manifest,
                    shared_params=effective_shared_params,
                    avoid_texts=tuple(avoid_texts),
                    attempt=attempt,
                    retry_reason=retry_reason,
                )
                validated = validate_variation_output(
                    raw_output,
                    manifest,
                    shared_params=effective_shared_params,
                    branch=branch,
                )
            except VariationSchemaError as exc:
                if schema_retries_used < self.max_schema_retries:
                    schema_retries_used += 1
                    retry_reason = (
                        f"Önceki çıktı doğrulama veya karakter sınırı kuralını ihlal etti: {exc} "
                        "Alan etiketlerini ('Ana Başlık' vb.) veya yalnızca ham kampanya adını "
                        "aynen yazma; geçmiş yıl kullanma; tüm alan kurallarına, en az 2 cümlelik "
                        "caption şartına ve max_chars sınırlarına uy."
                    )
                    continue
                err_msg = str(exc)
                updated_job = _mark_job_error(
                    conn,
                    job,
                    error_msg=err_msg,
                    now=timestamp,
                )
                return BranchVariationResult(
                    job=updated_job,
                    branch_id=branch.id,
                    branch_slug=branch.slug,
                    attempts=attempt,
                    succeeded=False,
                    duplicate_detected=duplicate_seen,
                    error=err_msg,
                )
            except VariationError as exc:
                err_msg = str(exc)
                updated_job = _mark_job_error(
                    conn,
                    job,
                    error_msg=err_msg,
                    now=timestamp,
                )
                return BranchVariationResult(
                    job=updated_job,
                    branch_id=branch.id,
                    branch_slug=branch.slug,
                    attempts=attempt,
                    succeeded=False,
                    duplicate_detected=duplicate_seen,
                    error=err_msg,
                )

            colliding_fields: list[str] = []
            for fname, seen_set in seen_fields.items():
                f_val = validated.text_fields.get(fname, "")
                norm_f = normalize_for_dedup(f_val)
                if norm_f and norm_f in seen_set:
                    colliding_fields.append(fname)

            norm_caption = normalize_for_dedup(validated.caption_body)
            is_caption_dup = bool(norm_caption) and norm_caption in seen_captions
            if is_caption_dup:
                colliding_fields.append("caption_body")

            if colliding_fields:
                duplicate_seen = True
                for fname in seen_fields:
                    candidate = validated.text_fields.get(fname, "")
                    if candidate and candidate not in avoid_texts:
                        avoid_texts.append(candidate)
                if validated.caption_body and validated.caption_body not in avoid_texts:
                    avoid_texts.append(validated.caption_body)

                dup_labels = ", ".join(colliding_fields)
                if duplicate_retries_used < self.max_duplicate_retries:
                    duplicate_retries_used += 1
                    retry_reason = (
                        f"Önceki üretim kampanya içindeki başka bir şubeyle çakıştı "
                        f"({dup_labels}). Yasaklı metinlerden belirgin biçimde farklı, "
                        "şubenin ilçesine ve tonuna uygun yeni bir ifade kullan."
                    )
                    continue

                dup_reason = (
                    f"Kampanya içi kopya metin çakışması {1 + self.max_duplicate_retries} "
                    f"denemede çözülemedi ({dup_labels} benzersiz değil)."
                )
                updated_job = _mark_job_revision_required(
                    conn,
                    job,
                    reason=dup_reason,
                    now=timestamp,
                )
                return BranchVariationResult(
                    job=updated_job,
                    branch_id=branch.id,
                    branch_slug=branch.slug,
                    attempts=attempt,
                    succeeded=False,
                    duplicate_detected=True,
                    error=dup_reason,
                )

            final_hashtags = merge_hashtags(
                branch.default_hashtags,
                validated.hashtags,
                max_hashtags=manifest.caption_rules.max_hashtags,
            )
            caption_text = compose_caption(
                validated.caption_body,
                branch,
                manifest.caption_rules,
                final_hashtags,
            )
            generated_props = build_generated_props(
                branch,
                manifest,
                batch.shared_params,
                validated,
                caption_text,
            )

            transition_note = f"Metin varyasyonu üretildi (deneme {attempt})."
            updated_job = job.transition_to(
                JobStatus.METIN_HAZIR,
                note=transition_note,
                now=timestamp,
            ).model_copy(
                update={
                    "text_fields": validated.text_fields,
                    "caption": caption_text,
                    "hashtags": final_hashtags,
                    "generated_props": generated_props,
                    "error_message": None,
                    "error_log": None,
                }
            )
            _persist_job_update(
                conn,
                updated_job,
                from_status=job.status,
                actor="system",
                note=transition_note,
            )

            for fname, seen_set in seen_fields.items():
                f_val = validated.text_fields.get(fname, "")
                norm_f = normalize_for_dedup(f_val)
                if norm_f:
                    seen_set.add(norm_f)
            if norm_caption:
                seen_captions.add(norm_caption)
            for fkey in FACTUAL_LOCKABLE_TEXT_FIELDS:
                if fkey not in locked_factual_fields:
                    locked_val = str(validated.text_fields.get(fkey, "")).strip()
                    if locked_val:
                        locked_factual_fields[fkey] = locked_val

            return BranchVariationResult(
                job=updated_job,
                branch_id=branch.id,
                branch_slug=branch.slug,
                attempts=attempt,
                succeeded=True,
                duplicate_detected=duplicate_seen,
            )

        raise VariationError("Beklenmeyen varyasyon üretim durumu.")


def _persist_job_update(
    conn: sqlite3.Connection,
    job: ContentJob,
    *,
    from_status: JobStatus | None = None,
    actor: str = "system",
    note: str | None = None,
) -> None:
    timestamp = job.updated_at or datetime.now(timezone.utc)
    timestamp_iso = timestamp.isoformat()
    history_payload = [entry.model_dump(mode="json") for entry in job.status_history]
    with conn:
        conn.execute(
            """
            UPDATE content_jobs
            SET status = ?,
                text_fields = ?,
                caption = ?,
                hashtags = ?,
                generated_props_json = ?,
                error_message = ?,
                error_log = ?,
                status_history = ?,
                updated_at = ?
            WHERE id = ?
            """,
            (
                job.status.value,
                json.dumps(job.text_fields, ensure_ascii=False),
                job.caption,
                json.dumps(job.hashtags, ensure_ascii=False),
                job.generated_props_json,
                job.error_message,
                job.error_log,
                json.dumps(history_payload, ensure_ascii=False),
                timestamp_iso,
                job.id,
            ),
        )
        if from_status is not None and from_status != job.status:
            record_status_transition(
                conn,
                job_id=job.id,
                from_status=from_status,
                to_status=job.status,
                actor=actor,
                note=note,
                created_at=timestamp,
            )


def _mark_job_error(
    conn: sqlite3.Connection,
    job: ContentJob,
    *,
    error_msg: str,
    now: datetime,
) -> ContentJob:
    transitioned = can_transition(job.status, JobStatus.HATA)
    if transitioned:
        updated = job.transition_to(JobStatus.HATA, note=error_msg, now=now)
    else:
        updated = job.model_copy(
            update={
                "error_message": error_msg,
                "error_log": error_msg,
                "updated_at": now,
            }
        )
    _persist_job_update(
        conn,
        updated,
        from_status=job.status if transitioned else None,
        actor="system",
        note=error_msg if transitioned else None,
    )
    return updated


def _mark_job_revision_required(
    conn: sqlite3.Connection,
    job: ContentJob,
    *,
    reason: str,
    now: datetime,
) -> ContentJob:
    transitioned = can_transition(job.status, JobStatus.REVIZE_GEREKLI)
    if transitioned:
        updated = job.transition_to(JobStatus.REVIZE_GEREKLI, note=reason, now=now)
    else:
        updated = job.model_copy(
            update={
                "error_message": reason,
                "error_log": reason,
                "updated_at": now,
            }
        )
    _persist_job_update(
        conn,
        updated,
        from_status=job.status if transitioned else None,
        actor="system",
        note=reason if transitioned else None,
    )
    return updated
