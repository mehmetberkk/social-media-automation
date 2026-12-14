"""Google GenAI (AI Studio & Vertex AI) tabanlı şablon farkındalıklı 4:5 görsel üretim ve düzenleme servisi."""

from __future__ import annotations

import base64
import json
import os
import re
import tempfile
import unicodedata
import uuid
from io import BytesIO
from pathlib import Path
from typing import Any, Literal
from urllib.parse import quote

from google import genai
from google.genai import types
from PIL import Image, UnidentifiedImageError

from app import config as app_config
from app.config import Settings, get_settings
from app.services.background_pool import parse_background_preset

_DEFAULT_AI_DRAFTS_DIR: Path = app_config.AI_DRAFTS_DIR
AI_DRAFTS_DIR: Path = app_config.AI_DRAFTS_DIR

_CONCEPT_CODE_RE = re.compile(r"^[a-z0-9_]+$")
_DRAFT_ID_RE = re.compile(r"^[A-Za-z0-9_-]{4,64}$")
_SAFE_STEM_RE = re.compile(r"[^A-Za-z0-9_]+")
_TR_ASCII_MAP = str.maketrans(
    {
        "ç": "c",
        "Ç": "C",
        "ğ": "g",
        "Ğ": "G",
        "ı": "i",
        "İ": "I",
        "ö": "o",
        "Ö": "O",
        "ş": "s",
        "Ş": "S",
        "ü": "u",
        "Ü": "U",
    }
)

MANDATORY_NEGATIVE_PROMPT = (
    "4:5 vertical poster background, ZERO text, ZERO letters, ZERO numbers, "
    "ZERO watermarks, ZERO logos, keep the designated negative space completely "
    "clean and uncluttered."
)

MANDATORY_NEGATIVE_PROMPT_9_16 = (
    "9:16 vertical Reels video background, ZERO text, ZERO letters, ZERO numbers, "
    "ZERO watermarks, ZERO logos, keep the center stage and designated negative space "
    "completely clean and uncluttered."
)


def resolve_concept_aspect_ratio(
    concept_code: str,
    *,
    templates_dir: Path | None = None,
) -> Literal["4:5", "9:16"]:
    """Şablon manifest formatına göre otomatik en-boy oranı (`4:5` veya `9:16`) çözer."""
    clean_code = str(concept_code or "").strip()
    if not clean_code or not _CONCEPT_CODE_RE.match(clean_code):
        return "4:5"
    root = Path(templates_dir) if templates_dir is not None else Path(app_config.TEMPLATES_DIR)
    manifest_path = root / clean_code / "template.json"
    if manifest_path.is_file():
        try:
            raw = json.loads(manifest_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                media_type = str(raw.get("media_type") or "").strip().lower()
                if media_type in ("reels", "story_video", "video_story", "story_image", "static_story"):
                    return "9:16"
                width = int(raw.get("width") or 0)
                height = int(raw.get("height") or 0)
                if width > 0 and height > 0 and (height / width) >= 1.5:
                    return "9:16"
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            pass
    if "reel" in clean_code or "story" in clean_code:
        return "9:16"
    return "4:5"


def _mandatory_negative_prompt_for_ratio(aspect_ratio: str) -> str:
    if aspect_ratio == "9:16":
        return MANDATORY_NEGATIVE_PROMPT_9_16
    return MANDATORY_NEGATIVE_PROMPT

LAYOUT_PROMPTS: dict[str, str] = {
    "top_hero": (
        "Top 45-50% completely clean, smooth, solid negative space for typography; "
        "bottom 50% vibrant photorealistic scene or educational environment."
    ),
    "split_left": (
        "Left 55% completely clean, solid uniform negative space background for headline and details; "
        "right 45% expressive subject or dynamic composition facing or gesturing left toward the negative space."
    ),
    "center_stage": (
        "Center 60% completely clean, calm, uncluttered minimal stage for centered typography; "
        "dynamic graphic accents, light flares, or subtle framing elements strictly along the outer edges and corners."
    ),
    "bottom_band": (
        "Top 62% main photorealistic hero scene or editorial visual; "
        "bottom 38% completely clean, smooth solid background band for overlay typography."
    ),
}

THEME_PALETTES: dict[str, dict[str, str]] = {
    "navy": {
        "hex": "#0E1F54",
        "description": "deep navy blue (#0E1F54) dominant negative space with refined cool contrast",
    },
    "yellow": {
        "hex": "#FFD100",
        "description": "warm golden yellow (#FFD100) dominant negative space with energetic bright contrast",
    },
    "light": {
        "hex": "#F7F8FA",
        "description": "clean off-white (#F7F8FA) dominant negative space with soft modern daylight clarity",
    },
}

LAYOUT_TO_PREFIX: dict[str, str] = {
    "top_hero": "top",
    "split_left": "split",
    "center_stage": "center",
    "bottom_band": "bottom",
}

CONCEPT_STYLE_HINTS: dict[str, str] = {
    "scholarship_exam_post": (
        "Energetic Turkish scholarship and exam campaign atmosphere; crisp focal subject, "
        "aspirational student momentum, and high-contrast modern education campaign visual."
    ),
    "editorial_card_post": (
        "Editorial guidance, motivation, or special-day poster atmosphere; warm, balanced, "
        "airy, non-distracting modern photography or refined illustration with generous calm "
        "negative space for longer quotes and editorial typography."
    ),
    "brand_overlay_post": (
        "Corporate education academy announcement; clean, trustworthy modern campus or "
        "architectural setting or refined geometric graphic composition with authoritative brand polish."
    ),
    "exam_schedule_post": (
        "4:5 vertical exam and trial schedule poster backdrop; clean, low-noise, high-contrast "
        "negative space across the middle 65% of the frame so multi-row schedule tables stay "
        "effortlessly legible, with subtle academic textures or soft architectural accents strictly "
        "along the outer perimeter."
    ),
    "branded_reel_video": (
        "9:16 full-height vertical Reels video backdrop; deep cinematic Turkish education studio "
        "and campus atmosphere with smooth tonal depth, keeping the center stage completely clean "
        "and uncluttered outside Instagram Reels UI zones (top 220px, bottom 420px, right 140px)."
    ),
}


def _get_concept_style_hint(concept_code: str) -> str:
    return CONCEPT_STYLE_HINTS.get(
        concept_code,
        "Clean, trustworthy modern Turkish education academy poster aesthetic.",
    )


class GoogleAIError(Exception):
    """Google AI servis katmanı temel hatası."""


class GoogleAIConfigError(GoogleAIError):
    """Google AI yapılandırması eksik veya geçersiz olduğunda fırlatılır."""


class GoogleAIValidationError(GoogleAIError):
    """İstek parametreleri veya dosya kimliği geçersiz olduğunda fırlatılır."""


class GoogleAIDraftNotFoundError(GoogleAIError):
    """İstenen geçici taslak görseli bulunamadığında fırlatılır."""


class GoogleAIExternalError(GoogleAIError):
    """Google GenAI API çağrısı başarısız olduğunda fırlatılır."""


def _resolve_drafts_dir(
    drafts_dir: Path | None = None,
    settings: Settings | None = None,
) -> Path:
    if drafts_dir is not None:
        return Path(drafts_dir)
    if AI_DRAFTS_DIR != _DEFAULT_AI_DRAFTS_DIR:
        return Path(AI_DRAFTS_DIR)
    if settings is not None:
        return Path(settings.ai_drafts_dir)
    return Path(app_config.AI_DRAFTS_DIR)


def _validate_concept_code(concept_code: str) -> str:
    cleaned = str(concept_code or "").strip()
    if not cleaned or not _CONCEPT_CODE_RE.match(cleaned):
        raise GoogleAIValidationError(
            f"Geçersiz konsept kodu: '{concept_code}'. Yalnızca küçük harf, rakam ve '_' kullanılabilir."
        )
    return cleaned


def _validate_layout_and_theme(layout: str, theme: str) -> tuple[str, str]:
    clean_layout = str(layout or "").strip().lower()
    clean_theme = str(theme or "").strip().lower()
    if clean_layout not in LAYOUT_PROMPTS:
        allowed = ", ".join(LAYOUT_PROMPTS)
        raise GoogleAIValidationError(
            f"Geçersiz yerleşim (layout): '{layout}'. Desteklenenler: {allowed}."
        )
    if clean_theme not in THEME_PALETTES:
        allowed = ", ".join(THEME_PALETTES)
        raise GoogleAIValidationError(
            f"Geçersiz tema (theme): '{theme}'. Desteklenenler: {allowed}."
        )
    return clean_layout, clean_theme


def _sanitize_error_message(exc: Exception, api_key: str = "") -> str:
    msg = str(exc) or exc.__class__.__name__
    if api_key and api_key in msg:
        msg = msg.replace(api_key, "***")
    return msg[:300]


def create_genai_client(settings: Settings | None = None) -> genai.Client:
    """AI Studio veya opsiyonel Vertex AI moduna göre tek noktadan `genai.Client` üretir."""
    active = settings or get_settings()
    if active.google_genai_use_vertexai:
        project = active.google_cloud_project.strip()
        if not project:
            raise GoogleAIConfigError(
                "Vertex AI modu etkin ancak GOOGLE_CLOUD_PROJECT tanımlı değil."
            )
        location = (active.google_cloud_location or "us-central1").strip()
        return genai.Client(vertexai=True, project=project, location=location)

    api_key = active.gemini_api_key.get_secret_value().strip()
    if not api_key:
        raise GoogleAIConfigError(
            "Google AI yapılandırması eksik: .env dosyasında GEMINI_API_KEY tanımlı değil."
        )
    return genai.Client(api_key=api_key)


def get_ai_status(settings: Settings | None = None) -> dict[str, Any]:
    """Aktif Google AI yapılandırma durumunu ve model adlarını (anahtar olmadan) döndürür."""
    active = settings or get_settings()
    if active.google_genai_use_vertexai:
        configured = bool(active.google_cloud_project.strip())
        mode = "vertex_ai" if configured else "unconfigured"
    elif active.gemini_api_key.get_secret_value().strip():
        configured = True
        mode = "ai_studio"
    else:
        configured = False
        mode = "unconfigured"

    return {
        "configured": configured,
        "mode": mode,
        "llm_provider": active.llm_provider,
        "default_ui": active.default_ui,
        "text_model": (active.gemini_text_model or "gemini-2.5-flash").strip(),
        "image_model": (active.gemini_image_model or "gemini-2.5-flash-image").strip(),
    }


def _build_deterministic_poster_prompt(
    concept_code: str,
    layout: str,
    theme: str,
    idea_text: str,
    *,
    aspect_ratio: Literal["4:5", "9:16"] = "4:5",
) -> str:
    layout_rule = LAYOUT_PROMPTS[layout]
    theme_info = THEME_PALETTES[theme]
    concept_hint = _get_concept_style_hint(concept_code)
    subject = re.sub(r"\s+", " ", str(idea_text or "").strip()) or f"{concept_code} educational campaign scene"
    format_label = (
        "9:16 vertical Instagram Reels video background"
        if aspect_ratio == "9:16"
        else "4:5 vertical social media poster background"
    )
    negative_rule = _mandatory_negative_prompt_for_ratio(aspect_ratio)
    return (
        f"Commercial {format_label} for Turkish education academy concept '{concept_code}'. "
        f"Concept art direction: {concept_hint} "
        f"Visual subject/mood: {subject}. "
        f"Composition layout rule: {layout_rule} "
        f"Color palette & theme: {theme_info['description']}. "
        f"High-craft studio lighting, crisp depth of field, seamless color transition into the negative space. "
        f"{negative_rule}"
    )


def _ensure_mandatory_rules(
    prompt: str,
    layout: str,
    theme: str,
    *,
    aspect_ratio: Literal["4:5", "9:16"] = "4:5",
) -> str:
    cleaned = re.sub(r"\s+", " ", prompt or "").strip()
    theme_hex = THEME_PALETTES[theme]["hex"]
    negative_rule = _mandatory_negative_prompt_for_ratio(aspect_ratio)
    additions: list[str] = []
    if theme_hex.lower() not in cleaned.lower():
        additions.append(f"Theme palette: {THEME_PALETTES[theme]['description']}.")
    if negative_rule.lower() not in cleaned.lower():
        additions.append(negative_rule)
    if not additions:
        return cleaned
    return f"{cleaned} {' '.join(additions)}".strip()


def build_poster_prompt(
    concept_code: str,
    layout: str,
    theme: str,
    user_idea_tr: str,
    *,
    settings: Settings | None = None,
    client: Any | None = None,
    aspect_ratio: Literal["4:5", "9:16"] | None = None,
    templates_dir: Path | None = None,
) -> str:
    """Türkçe kullanıcı fikrini Gemini Flash ile şablon kurallı İngilizce görsel promptuna çevirir."""
    clean_code = _validate_concept_code(concept_code)
    clean_layout, clean_theme = _validate_layout_and_theme(layout, theme)
    effective_ratio = aspect_ratio or resolve_concept_aspect_ratio(
        clean_code, templates_dir=templates_dir
    )
    idea_tr = str(user_idea_tr or "").strip()
    fallback = _build_deterministic_poster_prompt(
        clean_code, clean_layout, clean_theme, idea_tr, aspect_ratio=effective_ratio
    )

    if not idea_tr:
        return fallback

    active = settings or get_settings()
    text_model = (active.gemini_text_model or "gemini-2.5-flash").strip()
    format_desc = (
        "9:16 Instagram Reels vertical video backgrounds"
        if effective_ratio == "9:16"
        else "4:5 Instagram poster backgrounds"
    )
    try:
        active_client = client or create_genai_client(active)
        concept_hint = _get_concept_style_hint(clean_code)
        instruction = (
            "You are an expert commercial art director writing English image-generation prompts "
            f"for {format_desc} of a Turkish private education academy.\n"
            f"Concept code: {clean_code}\n"
            f"Target aspect ratio: {effective_ratio}\n"
            f"Concept style direction: {concept_hint}\n"
            f"Layout rule ({clean_layout}): {LAYOUT_PROMPTS[clean_layout]}\n"
            f"Theme ({clean_theme}): {THEME_PALETTES[clean_theme]['description']}\n"
            f"User idea (Turkish): {idea_tr}\n"
            "Write ONE concise, vivid technical English prompt (60-110 words) describing lighting, "
            "subject placement, camera framing, and clean negative space. Do NOT include any text, "
            "words, letters, logos, or watermarks in the scene. Output ONLY the prompt string."
        )
        response = active_client.models.generate_content(
            model=text_model,
            contents=instruction,
            config=types.GenerateContentConfig(temperature=0.4),
        )
        candidate_text = getattr(response, "text", None)
        if isinstance(candidate_text, str) and candidate_text.strip():
            return _ensure_mandatory_rules(
                candidate_text, clean_layout, clean_theme, aspect_ratio=effective_ratio
            )
    except Exception:
        return fallback

    return fallback


def _extract_image_bytes(response: Any, *, is_imagen: bool = False) -> bytes:
    if is_imagen:
        generated = getattr(response, "generated_images", None) or []
        for item in generated:
            image_obj = getattr(item, "image", None)
            raw = getattr(image_obj, "image_bytes", None)
            if isinstance(raw, (bytes, bytearray)) and raw:
                return bytes(raw)
        raise GoogleAIExternalError("Imagen yanıtında görsel verisi bulunamadı.")

    candidates = getattr(response, "candidates", None) or []
    for candidate in candidates:
        content = getattr(candidate, "content", None)
        parts = getattr(content, "parts", None) or []
        for part in parts:
            inline_data = getattr(part, "inline_data", None)
            if inline_data is None:
                continue
            raw_data = getattr(inline_data, "data", None)
            if isinstance(raw_data, (bytes, bytearray)) and raw_data:
                return bytes(raw_data)
            if isinstance(raw_data, str) and raw_data.strip():
                return base64.b64decode(raw_data)

    direct_parts = getattr(response, "parts", None) or []
    for part in direct_parts:
        inline_data = getattr(part, "inline_data", None)
        raw_data = getattr(inline_data, "data", None) if inline_data is not None else None
        if isinstance(raw_data, (bytes, bytearray)) and raw_data:
            return bytes(raw_data)
        if isinstance(raw_data, str) and raw_data.strip():
            return base64.b64decode(raw_data)

    raise GoogleAIExternalError("Google AI görsel yanıtında PNG/görüntü verisi bulunamadı.")


def _normalize_to_png_bytes(raw_bytes: bytes) -> bytes:
    try:
        with Image.open(BytesIO(raw_bytes)) as img:
            out = BytesIO()
            converted = img.convert("RGBA") if img.mode in ("P", "LA", "RGBA") else img.convert("RGB")
            converted.save(out, format="PNG")
            return out.getvalue()
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise GoogleAIExternalError(f"Üretilen görsel baytları geçerli bir resim değil: {exc}") from exc


def _atomic_write_bytes(target_path: Path, payload: bytes) -> None:
    target_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=target_path.parent,
            prefix=".ai_tmp_",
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


def _generate_single_image_bytes(
    active_client: Any,
    *,
    image_model: str,
    contents: Any,
    aspect_ratio: Literal["4:5", "9:16"] = "4:5",
    api_key: str = "",
) -> bytes:
    is_imagen = image_model.lower().startswith("imagen-") or "/imagen-" in image_model.lower()
    try:
        if is_imagen and isinstance(contents, str):
            response = active_client.models.generate_images(
                model=image_model,
                prompt=contents,
                config=types.GenerateImagesConfig(
                    number_of_images=1,
                    aspect_ratio=aspect_ratio,
                    output_mime_type="image/png",
                ),
            )
            raw = _extract_image_bytes(response, is_imagen=True)
        else:
            response = active_client.models.generate_content(
                model=image_model,
                contents=contents,
                config=types.GenerateContentConfig(
                    response_modalities=["IMAGE"],
                    image_config=types.ImageConfig(aspect_ratio=aspect_ratio),
                ),
            )
            raw = _extract_image_bytes(response, is_imagen=False)
    except GoogleAIExternalError:
        raise
    except Exception as exc:
        raise GoogleAIExternalError(
            f"Google AI görsel üretimi başarısız oldu: {_sanitize_error_message(exc, api_key)}"
        ) from exc

    return _normalize_to_png_bytes(raw)


def resolve_draft_path(
    draft_id: str,
    *,
    drafts_dir: Path | None = None,
    settings: Settings | None = None,
    must_exist: bool = True,
) -> Path:
    """`draft_id` için path-traversal korumalı PNG dosya yolunu çözer."""
    raw_id = str(draft_id or "").strip()
    if (
        not raw_id
        or "\x00" in raw_id
        or "/" in raw_id
        or "\\" in raw_id
        or ".." in raw_id
        or not _DRAFT_ID_RE.match(raw_id)
    ):
        raise GoogleAIValidationError(f"Geçersiz taslak kimliği: '{draft_id}'.")

    root = _resolve_drafts_dir(drafts_dir, settings).resolve()
    candidate = (root / f"{raw_id}.png").resolve()
    if not candidate.is_relative_to(root) or candidate.parent != root:
        raise GoogleAIValidationError("Yetkisiz taslak yolu.")

    if must_exist and not candidate.is_file():
        raise GoogleAIDraftNotFoundError(f"AI taslak görseli bulunamadı: '{raw_id}'.")
    return candidate


def generate_background_candidates(
    concept_code: str,
    layout: str,
    theme: str,
    user_idea_tr: str,
    count: int = 1,
    custom_prompt: str | None = None,
    *,
    settings: Settings | None = None,
    client: Any | None = None,
    drafts_dir: Path | None = None,
    templates_dir: Path | None = None,
) -> list[dict[str, Any]]:
    """Şablon formatına uygun (`4:5` veya `9:16`) arka plan aday(lar)ı üretir."""
    clean_code = _validate_concept_code(concept_code)
    clean_layout, clean_theme = _validate_layout_and_theme(layout, theme)
    if count < 1 or count > 4:
        raise GoogleAIValidationError("Üretilecek aday sayısı 1 ile 4 arasında olmalıdır.")

    active = settings or get_settings()
    active_client = client or create_genai_client(active)
    api_key = active.gemini_api_key.get_secret_value().strip()
    image_model = (active.gemini_image_model or "gemini-2.5-flash-image").strip()
    aspect_ratio = resolve_concept_aspect_ratio(clean_code, templates_dir=templates_dir)

    if custom_prompt and custom_prompt.strip():
        prompt_used = _ensure_mandatory_rules(
            custom_prompt, clean_layout, clean_theme, aspect_ratio=aspect_ratio
        )
    else:
        prompt_used = build_poster_prompt(
            clean_code,
            clean_layout,
            clean_theme,
            user_idea_tr,
            settings=active,
            client=active_client,
            aspect_ratio=aspect_ratio,
            templates_dir=templates_dir,
        )

    resolved_drafts_dir = _resolve_drafts_dir(drafts_dir, active).resolve()
    results: list[dict[str, Any]] = []
    for _ in range(count):
        png_bytes = _generate_single_image_bytes(
            active_client,
            image_model=image_model,
            contents=prompt_used,
            aspect_ratio=aspect_ratio,
            api_key=api_key,
        )
        draft_id = f"draft_{uuid.uuid4().hex[:12]}"
        target_path = resolve_draft_path(
            draft_id,
            drafts_dir=resolved_drafts_dir,
            settings=active,
            must_exist=False,
        )
        _atomic_write_bytes(target_path, png_bytes)
        results.append(
            {
                "draft_id": draft_id,
                "preview_url": f"/api/v1/ai/drafts/{draft_id}",
                "prompt_used": prompt_used,
                "layout": clean_layout,
                "theme": clean_theme,
                "concept_code": clean_code,
                "aspect_ratio": aspect_ratio,
                "model": image_model,
            }
        )
    return results


def edit_background_draft(
    draft_id: str,
    instruction_tr: str,
    concept_code: str,
    layout: str,
    theme: str,
    *,
    settings: Settings | None = None,
    client: Any | None = None,
    drafts_dir: Path | None = None,
    templates_dir: Path | None = None,
) -> dict[str, Any]:
    """Mevcut taslak PNG'yi Türkçe revize talimatıyla düzenleyip yeni `draft_id` olarak kaydeder."""
    clean_code = _validate_concept_code(concept_code)
    clean_layout, clean_theme = _validate_layout_and_theme(layout, theme)
    clean_instruction = str(instruction_tr or "").strip()
    if not clean_instruction:
        raise GoogleAIValidationError("Revize talimatı (instruction_tr) boş olamaz.")

    active = settings or get_settings()
    resolved_drafts_dir = _resolve_drafts_dir(drafts_dir, active).resolve()
    source_path = resolve_draft_path(
        draft_id,
        drafts_dir=resolved_drafts_dir,
        settings=active,
        must_exist=True,
    )
    active_client = client or create_genai_client(active)
    api_key = active.gemini_api_key.get_secret_value().strip()
    image_model = (active.gemini_image_model or "gemini-2.5-flash-image").strip()
    aspect_ratio = resolve_concept_aspect_ratio(clean_code, templates_dir=templates_dir)
    format_label = (
        "9:16 vertical Reels video background"
        if aspect_ratio == "9:16"
        else "4:5 vertical poster background"
    )
    negative_rule = _mandatory_negative_prompt_for_ratio(aspect_ratio)

    source_bytes = source_path.read_bytes()
    concept_hint = _get_concept_style_hint(clean_code)
    edit_prompt = (
        f"Edit this {format_label} for concept '{clean_code}' according to this Turkish "
        f"revision instruction: '{clean_instruction}'. "
        f"Concept style direction: {concept_hint} "
        f"Preserve the exact composition and layout structure: {LAYOUT_PROMPTS[clean_layout]} "
        f"Preserve the theme palette: {THEME_PALETTES[clean_theme]['description']}. "
        f"{negative_rule}"
    )
    image_part = types.Part.from_bytes(data=source_bytes, mime_type="image/png")
    png_bytes = _generate_single_image_bytes(
        active_client,
        image_model=image_model,
        contents=[image_part, edit_prompt],
        aspect_ratio=aspect_ratio,
        api_key=api_key,
    )

    new_draft_id = f"draft_{uuid.uuid4().hex[:12]}"
    target_path = resolve_draft_path(
        new_draft_id,
        drafts_dir=resolved_drafts_dir,
        settings=active,
        must_exist=False,
    )
    _atomic_write_bytes(target_path, png_bytes)

    return {
        "draft_id": new_draft_id,
        "source_draft_id": draft_id,
        "preview_url": f"/api/v1/ai/drafts/{new_draft_id}",
        "prompt_used": edit_prompt,
        "layout": clean_layout,
        "theme": clean_theme,
        "concept_code": clean_code,
        "aspect_ratio": aspect_ratio,
        "model": image_model,
    }


def _sanitize_pool_label(label: str | None) -> str:
    raw = str(label or "").strip().translate(_TR_ASCII_MAP)
    if not raw:
        return f"ai_{uuid.uuid4().hex[:6]}"
    ascii_text = unicodedata.normalize("NFKD", raw).encode("ascii", "ignore").decode("ascii")
    cleaned = _SAFE_STEM_RE.sub("_", ascii_text.lower())
    cleaned = re.sub(r"_+", "_", cleaned).strip("_")
    if not cleaned:
        return f"ai_{uuid.uuid4().hex[:6]}"
    return cleaned[:48]


def save_draft_to_pool(
    draft_id: str,
    concept_code: str,
    layout: str,
    theme: str,
    label: str | None = None,
    *,
    drafts_dir: Path | None = None,
    backgrounds_dir: Path | None = None,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Taslağı `background_pool.parse_background_preset` uyumlu dosya adıyla havuza atomik kaydeder."""
    clean_code = _validate_concept_code(concept_code)
    clean_layout, clean_theme = _validate_layout_and_theme(layout, theme)

    active = settings or get_settings()
    source_path = resolve_draft_path(
        draft_id,
        drafts_dir=drafts_dir,
        settings=active,
        must_exist=True,
    )

    bg_root = Path(backgrounds_dir or app_config.BACKGROUNDS_DIR).resolve()
    concept_dir = (bg_root / clean_code).resolve()
    if not concept_dir.is_relative_to(bg_root) or concept_dir.parent != bg_root:
        raise GoogleAIValidationError("Yetkisiz arka plan havuzu dizini.")
    concept_dir.mkdir(parents=True, exist_ok=True)

    prefix = LAYOUT_TO_PREFIX[clean_layout]
    slug = _sanitize_pool_label(label)
    base_stem = f"{prefix}_{clean_theme}_{slug}"
    candidate_name = f"{base_stem}.png"
    counter = 1
    while (concept_dir / candidate_name).exists():
        candidate_name = f"{base_stem}_{counter}.png"
        counter += 1

    target_path = (concept_dir / candidate_name).resolve()
    if not target_path.is_relative_to(concept_dir) or target_path.parent != concept_dir:
        raise GoogleAIValidationError("Yetkisiz hedef dosya yolu.")

    _atomic_write_bytes(target_path, source_path.read_bytes())
    preset = parse_background_preset(target_path.name)

    return {
        "ok": True,
        "draft_id": draft_id,
        "concept_code": clean_code,
        "filename": target_path.name,
        "path": str(target_path),
        "url": f"/api/v1/backgrounds/{quote(clean_code)}/{quote(target_path.name)}",
        "size_bytes": target_path.stat().st_size,
        "preset": preset,
    }
