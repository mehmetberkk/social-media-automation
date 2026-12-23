"""Google GenAI (AI Studio & Vertex AI) tabanlı şablon farkındalıklı 4:5 görsel üretim ve düzenleme servisi."""

from __future__ import annotations

import base64
import json
import os
import re
import tempfile
import time
import unicodedata
import uuid
from io import BytesIO
from pathlib import Path
from typing import Any, Literal
from urllib.parse import quote

from google import genai
from google.genai import types
from PIL import Image, ImageFilter, UnidentifiedImageError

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


def _aspect_ratio_from_media_type(media_type: Any) -> Literal["4:5", "9:16"] | None:
    if media_type is None:
        return None
    raw = str(getattr(media_type, "value", media_type) or "").strip().lower()
    if not raw:
        return None
    if raw in ("reels", "story_video", "video_story", "story_image", "static_story"):
        return "9:16"
    if raw in ("post", "post_image"):
        return "4:5"
    return None


def resolve_concept_aspect_ratio(
    concept_code: str,
    *,
    media_type: Any | None = None,
    aspect_ratio: str | None = None,
    db_path: Path | None = None,
    conn: Any | None = None,
    templates_dir: Path | None = None,
) -> Literal["4:5", "9:16"]:
    """Şablon medya tipi, SQLite kaydı veya disk manifestine göre (`4:5` / `9:16`) çözer."""
    explicit_ratio = str(aspect_ratio or "").strip()
    if explicit_ratio in ("4:5", "9:16"):
        return explicit_ratio  # type: ignore[return-value]

    from_mt = _aspect_ratio_from_media_type(media_type)
    if from_mt is not None:
        return from_mt

    clean_code = str(concept_code or "").strip()
    if not clean_code or not _CONCEPT_CODE_RE.match(clean_code):
        return "4:5"

    # 1) SQLite DB fallback (diskte template.json olmayan custom_* şablonlar için)
    db_conn = conn
    opened_local = False
    try:
        if db_conn is None:
            target_db = Path(db_path) if db_path is not None else Path(get_settings().db_path)
            if target_db.is_file():
                import sqlite3

                db_conn = sqlite3.connect(str(target_db), timeout=5)
                db_conn.row_factory = sqlite3.Row
                opened_local = True
        if db_conn is not None:
            row = db_conn.execute(
                "SELECT media_type, width, height FROM concept_templates WHERE code = ?",
                (clean_code,),
            ).fetchone()
            if row is not None:
                db_mt = _aspect_ratio_from_media_type(row["media_type"])
                if db_mt is not None:
                    return db_mt
                w = int(row["width"] or 0)
                h = int(row["height"] or 0)
                if w > 0 and h > 0 and (h / w) >= 1.5:
                    return "9:16"
    except Exception:
        pass
    finally:
        if opened_local and db_conn is not None:
            try:
                db_conn.close()
            except Exception:
                pass

    # 2) Disk manifest fallback
    root = Path(templates_dir) if templates_dir is not None else Path(app_config.TEMPLATES_DIR)
    manifest_path = root / clean_code / "template.json"
    if manifest_path.is_file():
        try:
            raw = json.loads(manifest_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                disk_mt = _aspect_ratio_from_media_type(raw.get("media_type"))
                if disk_mt is not None:
                    return disk_mt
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
    "agency_poster_post": (
        "Award-winning agency-grade 4:5 vertical Turkish education campaign poster with bold visual hierarchy, "
        "editorial art direction, authentic lighting and tactile finish, and a calm natural bottom 13-14% zone "
        "reserved for a subtle corporate branch signature."
    ),
}


CORPORATE_BRAND_NAVY = "#071A52"
CORPORATE_ROYAL_BLUE = "#001CA8"
CORPORATE_ROYAL_BLUE_MID = "#0022B8"
CORPORATE_ROYAL_BLUE_DEEP = "#000B4F"
CORPORATE_BRAND_YELLOW = "#FFDE00"
CORPORATE_BRAND_YELLOW_ALT = "#FFD400"
CORPORATE_BRAND_RED = "#E30613"
CORPORATE_BRAND_RED_ALT = "#D91E2A"
CORPORATE_BRAND_WHITE = "#FFFFFF"
CORPORATE_BRAND_OFFWHITE = "#F7F8FA"

FORBIDDEN_PALETTE_RULE_EN = (
    "FORBIDDEN PALETTES (STRICTLY BANNED): terracotta, brick orange, burnt orange, "
    "muted peach, warm ochre, champagne gold, brushed brass gold, bronze, muddy brown, "
    "warm coffee brown, sepia, pastel beige, cream-beige, cool grey-slate dominance, "
    "and muted sage/grey-green dominance."
)

STYLE_REFERENCE_NEGATIVE_RULE_EN = (
    "Inherit faithfully the electric royal blue (#001CA8/#0022B8), crisp notebook-white (#FFFFFF/#F7F8FA), "
    "or high-impact Final VIP flag-red (#E30613) & vivid electric yellow (#FFDE00) campaign block energy, "
    "sharp red (#E30613) and vivid yellow (#FFDE00) highlight strips, hand-drawn doodle/arrow/collage spirit, "
    "and crisp agency graphic polish from the attached moodboard reference images (NEVER dull #1E3A8A navy or #F59E0B amber). "
    "DO NOT copy any text, numbers, phone numbers, URLs, faces, people, poses, hands, tablets, gifts, cutout silhouettes, props, "
    "illustrations, arrows, or logos from the reference images; "
    "create a 100% ORIGINAL scene and composition from scratch, inheriting ONLY the brand color palette, "
    "saturation, lighting energy, graphic craft, and visual identity. "
    "Leave the bottom 14% center zone completely clean, calm, and uncluttered for the original branch logo lockup overlay."
)


def _normalize_hex_color(raw: Any, fallback: str) -> str:
    val = str(raw or "").strip().upper()
    if re.fullmatch(r"#[0-9A-F]{6}", val):
        return val
    return fallback


def resolve_brand_palette_colors(
    brand_colors: list[str] | tuple[str, ...] | str | None = None,
    *,
    lock_brand_palette: bool = True,
    templates_dir: Path | None = None,
) -> dict[str, str]:
    """`brand_dna.json` (kilit açıkken salt kurumsal DNA) veya şube renklerinden palet döndürür."""
    from app.services.art_direction_service import load_brand_dna

    dna = load_brand_dna(templates_dir=templates_dir)
    pal_cfg = dna.get("palette") if isinstance(dna.get("palette"), dict) else {}

    royal_blue = _normalize_hex_color(pal_cfg.get("royal_blue"), CORPORATE_ROYAL_BLUE)
    royal_blue_mid = _normalize_hex_color(pal_cfg.get("royal_blue_mid"), CORPORATE_ROYAL_BLUE_MID)
    royal_blue_deep = _normalize_hex_color(pal_cfg.get("royal_blue_deep"), CORPORATE_ROYAL_BLUE_DEEP)
    primary = _normalize_hex_color(pal_cfg.get("anchor_navy"), CORPORATE_BRAND_NAVY)
    secondary = _normalize_hex_color(pal_cfg.get("vivid_yellow"), CORPORATE_BRAND_YELLOW)
    accent_red = _normalize_hex_color(pal_cfg.get("flag_red"), CORPORATE_BRAND_RED)
    clean_white = _normalize_hex_color(pal_cfg.get("clean_white"), CORPORATE_BRAND_WHITE)
    clean_offwhite = _normalize_hex_color(pal_cfg.get("notebook_white"), CORPORATE_BRAND_OFFWHITE)

    if not lock_brand_palette:
        tokens: list[str] = []
        if isinstance(brand_colors, (list, tuple)):
            tokens = [str(c).strip() for c in brand_colors if str(c).strip()]
        elif isinstance(brand_colors, str) and brand_colors.strip():
            tokens = [part.strip() for part in re.split(r"[,;\s]+", brand_colors) if part.strip()]

        hex_tokens = [t.upper() for t in tokens if re.fullmatch(r"#[0-9A-Fa-f]{6}", t)]
        if len(hex_tokens) >= 1:
            primary = hex_tokens[0]
        if len(hex_tokens) >= 2:
            secondary = hex_tokens[1]
        if len(hex_tokens) >= 3:
            accent_red = hex_tokens[2]

    return {
        "royal_blue": royal_blue,
        "royal_blue_mid": royal_blue_mid,
        "royal_blue_deep": royal_blue_deep,
        "primary": primary,
        "secondary": secondary,
        "accent_red": accent_red,
        "white": clean_white,
        "offwhite": clean_offwhite,
    }


def build_brand_palette_lock_clause(
    brand_colors: list[str] | tuple[str, ...] | str | None = None,
    *,
    templates_dir: Path | None = None,
) -> str:
    """`brand_dna.json` kurallarından Art Director ve Nano Banana için sert kurumsal renk kilidi üretir."""
    from app.services.art_direction_service import load_brand_dna

    dna = load_brand_dna(templates_dir=templates_dir)
    pal = resolve_brand_palette_colors(
        brand_colors,
        lock_brand_palette=True,
        templates_dir=templates_dir,
    )
    gfx = dna.get("typography_and_graphic_language") if isinstance(dna.get("typography_and_graphic_language"), dict) else {}
    forbidden_list = dna.get("forbidden_palettes_en")
    forbidden_clause = (
        f"FORBIDDEN PALETTES (STRICTLY BANNED): {', '.join(str(x) for x in forbidden_list)}."
        if isinstance(forbidden_list, list) and forbidden_list
        else FORBIDDEN_PALETTE_RULE_EN
    )
    highlight_note = str(
        gfx.get("highlight_strips")
        or f"Sharp flag-red ({pal['accent_red']}) or vivid-yellow ({pal['secondary']}) solid highlight strips behind key words/lines."
    )
    return (
        "MANDATORY CORPORATE BRAND PALETTE LOCK (NON-NEGOTIABLE): "
        f"Dominant background/atmosphere/main graphic blocks MUST strictly use authentic Final VIP brand DNA colors: "
        f"vibrant electric royal blue ({pal['royal_blue']} / {pal['royal_blue_mid']} gradient with deep anchor {pal['primary']} / {pal['royal_blue_deep']}), "
        f"crisp clean white / notebook paper ({pal['white']} / {pal['offwhite']}), "
        f"or high-contrast campaign blocks in flag red ({pal['accent_red']} / {CORPORATE_BRAND_RED_ALT}) and vivid electric yellow ({pal['secondary']} / {CORPORATE_BRAND_YELLOW_ALT}) "
        "— NEVER dull legacy navy (#1E3A8A), dull amber/ochre (#F59E0B), or charcoal slate. "
        f"All accent strips, focal badges, hand-drawn doodle arrows, studio rim lights, and headline highlights MUST strictly use "
        f"vivid electric yellow ({pal['secondary']} / {CORPORATE_BRAND_YELLOW_ALT}), flag red ({pal['accent_red']} / {CORPORATE_BRAND_RED_ALT}), "
        f"electric royal blue ({pal['royal_blue']}), and clean white ({pal['white']}). "
        f"Graphic language: {highlight_note} "
        f"Bottom signature rule: Leave the bottom 14% CENTER zone clean, calm, and uncluttered for the original branch logo emblem. "
        f"{forbidden_clause}"
    )


def _resolve_active_style_references(
    *,
    preset_id: str | None = None,
    style_reference_ids: list[str] | tuple[str, ...] | None = None,
    use_style_references: bool = False,
    style_references_dir: Path | None = None,
    style_reference_items: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Açık geçilen bellek-içi referansları veya kategoriye uygun tekil referansları yükler (asla ham 6×3 ızgara değil)."""
    from app.services.style_reference_service import (
        MAX_STYLE_REFERENCES_PER_REQUEST,
        StyleReferenceError,
        load_style_reference_items,
    )

    if style_reference_items is not None:
        return list(style_reference_items)[:MAX_STYLE_REFERENCES_PER_REQUEST]

    if not style_reference_ids and not use_style_references:
        return []

    try:
        return load_style_reference_items(
            ref_ids=style_reference_ids,
            preset_id=preset_id,
            use_default_pool=use_style_references and not bool(style_reference_ids),
            max_items=2 if (use_style_references and not bool(style_reference_ids)) else MAX_STYLE_REFERENCES_PER_REQUEST,
            style_refs_dir=style_references_dir,
        )
    except StyleReferenceError:
        if style_reference_ids:
            raise
        return []


def _build_moodboard_swatch_bytes(raw_bytes: bytes, mime_type: str) -> tuple[bytes, str]:
    """Stil referansını alt %26 iletişim/logo bandını kırpıp yumuşatarak klonlamayı fiziksel olarak engeller.

    Küçük test görsellerini (< 64px) birim test uyumluluğu için olduğu gibi korur.
    """
    try:
        with Image.open(BytesIO(raw_bytes)) as img:
            width, height = img.size
            if width < 64 or height < 64:
                return raw_bytes, mime_type
            rgb = img.convert("RGB")
            crop_h = max(48, int(round(height * 0.72)))
            upper = rgb.crop((0, 0, width, crop_h))
            upper.thumbnail((320, 320), Image.Resampling.LANCZOS)
            swatch = upper.filter(ImageFilter.GaussianBlur(radius=9))
            buf = BytesIO()
            swatch.save(buf, format="JPEG", quality=84)
            return buf.getvalue(), "image/jpeg"
    except Exception:
        return raw_bytes, mime_type


def _to_genai_image_parts(
    ref_items: list[dict[str, Any]],
    *,
    as_moodboard_swatch: bool = True,
) -> list[Any]:
    parts: list[Any] = []
    for item in ref_items:
        raw = item.get("bytes")
        if isinstance(raw, (bytes, bytearray)) and raw:
            mime = str(item.get("mime_type") or "image/jpeg")
            payload_bytes, payload_mime = (
                _build_moodboard_swatch_bytes(bytes(raw), mime)
                if as_moodboard_swatch
                else (bytes(raw), mime)
            )
            parts.append(types.Part.from_bytes(data=payload_bytes, mime_type=payload_mime))
    return parts


def build_agency_poster_prompt(
    *,
    agency_mode: Literal["vision_layout", "ai_full_art"],
    art_preset: str | None = None,
    user_idea_tr: str = "",
    headline_tr: str | None = None,
    subtext_tr: str | None = None,
    theme: str = "navy",
    brand_colors: list[str] | tuple[str, ...] | str | None = None,
    lock_brand_palette: bool = True,
    style_reference_labels: list[str] | None = None,
    templates_dir: Path | None = None,
) -> str:
    """`agency_poster_post` için deterministik Mod A (sıfır yazı) veya Mod B (gömülü Türkçe tipografi) promptu üretir."""
    from app.services.art_direction_service import get_art_direction_preset

    preset = get_art_direction_preset(art_preset or "royal_blue_doodle", templates_dir=templates_dir)
    preset_directive = (
        preset.prompt_directive_en
        if preset is not None
        else "Authentic Final VIP electric royal blue and clean white agency poster art direction with crisp editorial hierarchy."
    )
    idea = re.sub(r"\s+", " ", str(user_idea_tr or "").strip()) or "modern Turkish education campaign visual"
    clean_theme = theme if theme in THEME_PALETTES else "navy"
    palette_desc = (
        f"vibrant electric royal blue ({CORPORATE_ROYAL_BLUE}/{CORPORATE_ROYAL_BLUE_MID}, deep anchor {CORPORATE_BRAND_NAVY}) dominant atmosphere with crisp white ({CORPORATE_BRAND_WHITE}), vivid yellow ({CORPORATE_BRAND_YELLOW}), and flag-red ({CORPORATE_BRAND_RED}) highlight strips"
        if lock_brand_palette and clean_theme == "navy"
        else (
            f"clean optical notebook white ({CORPORATE_BRAND_OFFWHITE}/{CORPORATE_BRAND_WHITE}) dominant canvas with electric royal blue ({CORPORATE_ROYAL_BLUE}/{CORPORATE_BRAND_NAVY}) structure and vivid yellow ({CORPORATE_BRAND_YELLOW}) / flag-red ({CORPORATE_BRAND_RED}) highlight strips"
            if lock_brand_palette and clean_theme == "light"
            else THEME_PALETTES[clean_theme]["description"]
        )
    )
    if lock_brand_palette:
        brand_color_clause = f" {build_brand_palette_lock_clause(brand_colors, templates_dir=templates_dir)}"
    elif isinstance(brand_colors, (list, tuple)):
        cleaned_colors = [str(c).strip() for c in brand_colors if str(c).strip()]
        brand_color_clause = f" Subtle brand palette accents: {', '.join(cleaned_colors)}." if cleaned_colors else ""
    elif isinstance(brand_colors, str) and brand_colors.strip():
        brand_color_clause = f" Subtle brand palette accents: {brand_colors.strip()}."
    else:
        brand_color_clause = ""

    style_ref_clause = ""
    if style_reference_labels:
        joined = ", ".join(str(lbl).strip() for lbl in style_reference_labels if str(lbl).strip())
        style_ref_clause = (
            f" Style references attached ({joined}): {STYLE_REFERENCE_NEGATIVE_RULE_EN}"
        )

    if agency_mode == "ai_full_art":
        headline_clean = re.sub(r"\s+", " ", str(headline_tr or "").strip())
        subtext_clean = re.sub(r"\s+", " ", str(subtext_tr or "").strip())
        copy_instruction = (
            f"Integrate crisp, award-winning Turkish editorial advertising typography directly inside the upper/middle 86% artwork reading EXACTLY: "
            f"Main headline: \"{headline_clean}\""
            + (f" and secondary line: \"{subtext_clean}\"." if subtext_clean else ".")
            if headline_clean
            else "Integrate bold, minimal Turkish campaign typography in the upper/middle 86% of the artwork."
        )
        return (
            f"Full-art 4:5 vertical award-winning agency advertising poster for a Turkish education academy. "
            f"Art direction: {preset_directive} "
            f"Creative brief: {idea}. "
            f"Color mood: {palette_desc}.{brand_color_clause}{style_ref_clause} "
            f"{copy_instruction} "
            "FORBIDDEN AESTHETICS: NO cheap PowerPoint slide look, NO stock template banners, NO clip-art, "
            "NO confetti borders, NO yellow-outlined text boxes, NO hard footer rectangles. "
            "Spell ALL Turkish diacritics with 100% accuracy (Ç, Ğ, İ, Ö, Ş, Ü, ç, ğ, ı, ö, ş, ü) and add ZERO extra words. "
            "IN-SCENE PROPS RULE: Any open notebooks, books, papers, tablets, screens, or whiteboards in the scene MUST be completely blank, clean ruled/grid lines only, or simple abstract shapes — NEVER draw tiny unreadable handwriting, faux printed paragraphs, or gibberish letters on props. "
            "CRITICAL LAYOUT RULE: Keep the bottom 13-16% band (bottom 16% safe zone) of the 4:5 canvas as a natural, "
            "seamless, calm continuation of the artwork's ambient background (ZERO text, ZERO objects, ZERO hard divider lines or boxes) "
            "for subtle corporate branch logo signature overlay. "
            "ZERO fake logos, ZERO institution emblems, ZERO watermarks, ZERO URLs, ZERO phone numbers, ZERO gibberish text."
        )

    return (
        f"Full-bleed 4:5 vertical agency poster artwork/photography for a Turkish education academy. "
        f"Art direction: {preset_directive} "
        f"Creative brief: {idea}. "
        f"Color mood: {palette_desc}.{brand_color_clause}{style_ref_clause} "
        "Compose an authentic, full-bleed scene with natural depth, lighting, and organic negative space across 35-40% "
        "of the frame for editorial headline typography (NEVER a cutout person pasted on a flat solid navy background, "
        "NEVER hard split boxes). Keep the bottom 14-16% band (bottom 16% safe zone) calm and naturally blended for a "
        "transparent corporate branch signature. "
        f"{MANDATORY_NEGATIVE_PROMPT}"
    )


def expand_agency_art_prompt(
    brief_tr: str,
    headline_tr: str | None = None,
    subtext_tr: str | None = None,
    art_preset: str | None = None,
    agency_mode: Literal["vision_layout", "ai_full_art"] = "vision_layout",
    brand_colors: list[str] | tuple[str, ...] | str | None = None,
    *,
    theme: str = "navy",
    lock_brand_palette: bool = True,
    style_reference_ids: list[str] | tuple[str, ...] | None = None,
    use_style_references: bool = False,
    style_references_dir: Path | None = None,
    style_reference_items: list[dict[str, Any]] | None = None,
    settings: Settings | None = None,
    client: Any | None = None,
    templates_dir: Path | None = None,
) -> str:
    """İki aşamalı Art Director prompt zenginleştirici (Marka DNA kilidi + çok modlu stil referansı destekli).

    - `STUDIO_LLM_PROVIDER=mock` iken deterministik `build_agency_poster_prompt` döndürür ($0 test uyumu).
    - `STUDIO_LLM_PROVIDER=gemini` iken önce Gemini metin/vision modelini kıdemli bir reklam ajansı
      sanat yönetmeni olarak çağırıp kısa Türkçe fikri kurumsal renk paleti kilidi ve varsa referans
      afiş analiziyle zengin İngilizce sanat yönetmenliği promptuna dönüştürür.
    """
    from app.services.art_direction_service import get_art_direction_preset

    effective_mode: Literal["vision_layout", "ai_full_art"] = (
        "ai_full_art" if agency_mode == "ai_full_art" else "vision_layout"
    )
    clean_theme = theme if theme in THEME_PALETTES else "navy"
    resolved_refs = _resolve_active_style_references(
        preset_id=art_preset or "royal_blue_doodle",
        style_reference_ids=style_reference_ids,
        use_style_references=use_style_references,
        style_references_dir=style_references_dir,
        style_reference_items=style_reference_items,
    )
    ref_labels = [str(item.get("label") or item.get("id") or "ref") for item in resolved_refs]

    deterministic_fallback = build_agency_poster_prompt(
        agency_mode=effective_mode,
        art_preset=art_preset,
        user_idea_tr=brief_tr,
        headline_tr=headline_tr,
        subtext_tr=subtext_tr,
        theme=clean_theme,
        brand_colors=brand_colors,
        lock_brand_palette=lock_brand_palette,
        style_reference_labels=ref_labels or None,
        templates_dir=templates_dir,
    )

    active = settings or get_settings()
    if active.llm_provider != "gemini":
        return deterministic_fallback

    preset = get_art_direction_preset(art_preset or "royal_blue_doodle", templates_dir=templates_dir)
    preset_id = preset.id if preset is not None else (art_preset or "royal_blue_doodle")
    preset_directive = (
        preset.prompt_directive_en
        if preset is not None
        else "Award-winning commercial poster art direction with refined editorial hierarchy."
    )
    idea_clean = re.sub(r"\s+", " ", str(brief_tr or "").strip()) or "Modern, prestijli eğitim ve başarı kampanyası"
    headline_clean = re.sub(r"\s+", " ", str(headline_tr or "").strip())
    subtext_clean = re.sub(r"\s+", " ", str(subtext_tr or "").strip())

    pal = resolve_brand_palette_colors(
        brand_colors,
        lock_brand_palette=lock_brand_palette,
        templates_dir=templates_dir,
    )
    if lock_brand_palette:
        palette_section = build_brand_palette_lock_clause(brand_colors, templates_dir=templates_dir)
        colors_str = (
            f"Electric Royal Blue {pal['royal_blue']}/{pal['royal_blue_mid']} (anchor {pal['primary']}), "
            f"Vivid Yellow {pal['secondary']}, Flag Red {pal['accent_red']}, Clean White {pal['white']}/{pal['offwhite']}"
        )
    elif isinstance(brand_colors, (list, tuple)):
        palette_section = ""
        colors_str = ", ".join(str(c).strip() for c in brand_colors if str(c).strip()) or f"{pal['primary']}, {pal['secondary']}"
    elif isinstance(brand_colors, str) and brand_colors.strip():
        palette_section = ""
        colors_str = brand_colors.strip()
    else:
        palette_section = ""
        colors_str = f"{THEME_PALETTES[clean_theme]['hex']} ({THEME_PALETTES[clean_theme]['description']})"

    text_model = (active.gemini_text_model or app_config.DEFAULT_GEMINI_TEXT_MODEL).strip()

    if effective_mode == "ai_full_art":
        exact_copy_spec = (
            f"- EXACT TURKISH COPY TO RENDER (letter-for-letter, 100% accurate Turkish diacritics Ç, Ğ, İ, Ö, Ş, Ü, ı):\n"
            f"  * Primary Headline: \"{headline_clean}\"\n"
            + (f"  * Secondary Subline: \"{subtext_clean}\"\n" if subtext_clean else "  * No secondary subline.\n")
            + "  * Render NO OTHER WORDS anywhere on the poster (no extra slogans, no tiny Latin filler text, no fake dates, no URLs, no phone numbers, no brand logos).\n"
        )
        mode_rules = (
            "MODE B (ai_full_art — Complete Award-Winning Graphic Design / Magazine Poster):\n"
            f"{exact_copy_spec}"
            "- Design a Cannes Lions / Behance Featured / luxury print magazine caliber 4:5 vertical poster.\n"
            "- Typography must feel art-directed and integrated into the 3D/photographic depth of the scene (e.g., bold Swiss/editorial grotesk or refined display type interacting naturally with light, shadow, or subject depth—such as partially passing behind the focal subject's shoulder/head while staying 100% legible).\n"
            "- IN-SCENE PROPS ZERO-GIBBERISH RULE: Any open notebooks, books, planners, papers, tablets, phones, or whiteboards visible in the scene MUST have blank pages, clean ruled/grid lines only, or simple abstract geometric diagrams — NEVER tiny unreadable handwriting, faux printed paragraphs, or garbled AI letters.\n"
            "- STRICTLY FORBID cheap PowerPoint templates, clip-art icons, confetti borders, yellow-outlined boxes, tacky badges, ribbon banners, or stock flyer frames.\n"
            "- BOTTOM 13-14% SIGNATURE ZONE: Let the bottom 13-14% of the canvas flow naturally as a clean, calm, uncluttered continuation of the scene's ambient shadow, floor, or tonal gradient (dark or light) so a real transparent corporate logo signature can be composited later. Do NOT draw any hard horizontal line, box, bar, or text in the bottom 14%.\n"
            "- ZERO fake logos, ZERO school crests, ZERO watermarks, ZERO phone numbers, ZERO URLs."
        )
    else:
        mode_rules = (
            "MODE A (vision_layout — Textless Full-Bleed Editorial Artwork / Photography):\n"
            "- ABSOLUTELY ZERO text, ZERO letters, ZERO numbers, ZERO symbols, ZERO logos, ZERO watermarks, ZERO signage anywhere in the image (even on book spines, walls, papers, or clothing).\n"
            "- Compose a true full-bleed 4:5 edge-to-edge scene with rich lighting, lens depth, and tactile materiality.\n"
            "- STRICTLY FORBID cheap cutout portraits pasted onto a flat solid navy backdrop, split-screen PowerPoint blocks, clip-art, confetti, or border frames.\n"
            "- Create an organic, breathable 35-40% negative-space zone (via shallow depth-of-field bokeh, architectural light/shadow gradient, clean wall texture, or intentional paper-zine negative space) where bold editorial Turkish typography will later sit effortlessly without touching any face or focal subject.\n"
            "- Keep the bottom 13-14% of the frame calm and naturally blended (no clutter or hard boxes) for a subtle transparent brand signature."
        )

    style_ref_instruction = ""
    if resolved_refs:
        style_ref_instruction = (
            "\n\nSTYLE REFERENCE ANALYSIS (ATTACHED BLURRED COLOR/GRAPHIC MOODBOARD SWATCHES):\n"
            "Inherit ONLY the color palette harmony (#001CA8 electric royal blue, #E30613 flag red, #FFDE00 vivid yellow, #FFFFFF crisp white), "
            "contrast block ratios, sharp highlight strip treatment, and graphic craft energy from the attached moodboard swatches. "
            "NEVER copy or describe any old text, headlines, dates, phone numbers, URLs, faces, hands, tablets, gift boxes, poses, or logos from the references — "
            "invent a 100% fresh, original graphic composition strictly tailored to the Turkish Creative Brief! "
            "Keep the bottom 14% CENTER zone clean and uncluttered for the original branch logo lockup overlay.\n"
        )

    director_instruction = (
        "You are an award-winning Senior Advertising Art Director (Pentagram / TBWA / Behance Editorial level) "
        "crafting a master English image-generation prompt for a 4:5 vertical (1080x1350) campaign poster.\n\n"
        f"Selected Art Preset ({preset_id}): {preset_directive}\n"
        f"Turkish Creative Brief: {idea_clean}\n"
        f"Headline Context (Turkish): {headline_clean or '(none)'}\n"
        f"Subtext Context (Turkish): {subtext_clean or '(none)'}\n"
        f"Color Harmony / Brand Accent Reference: {colors_str}\n"
        f"{palette_section}\n\n"
        f"{mode_rules}"
        f"{style_ref_instruction}\n\n"
        "Write ONE cohesive, richly detailed English art-direction prompt (125-195 words) specifying:\n"
        "1) Subject & staging (authentic, non-stock, emotionally resonant composition),\n"
        "2) Lighting & optics (key/rim lighting, lens focal length, depth of field, filmic/tactile surface grain),\n"
        "3) Strict brand color palette harmony & tonal transitions (explicit hex codes if Brand Palette Lock is active),\n"
        "4) Negative-space architecture (and exact Turkish typographic integration if Mode B, or strict zero-text rule if Mode A),\n"
        "5) Seamless, uncluttered bottom 13-14% natural continuation without boxes or divider lines.\n"
        "Output ONLY the final English prompt text, with no markdown headings or commentary."
    )

    try:
        active_client = client or create_genai_client(active)
        ref_parts = _to_genai_image_parts(resolved_refs)
        contents_payload: Any = [*ref_parts, director_instruction] if ref_parts else director_instruction
        response = active_client.models.generate_content(
            model=text_model,
            contents=contents_payload,
            config=types.GenerateContentConfig(temperature=0.45),
        )
        expanded = re.sub(r"\s+", " ", str(getattr(response, "text", "") or "")).strip()
        if not expanded:
            return deterministic_fallback

        tail_parts: list[str] = []
        if lock_brand_palette and pal["primary"].lower() not in expanded.lower():
            tail_parts.append(build_brand_palette_lock_clause(brand_colors))
        elif lock_brand_palette and "terracotta" not in expanded.lower():
            tail_parts.append(FORBIDDEN_PALETTE_RULE_EN)

        if resolved_refs:
            tail_parts.append(STYLE_REFERENCE_NEGATIVE_RULE_EN)

        if effective_mode == "ai_full_art":
            if headline_clean and headline_clean not in expanded:
                tail_parts.append(f'Exact main Turkish headline text: "{headline_clean}".')
            if subtext_clean and subtext_clean not in expanded:
                tail_parts.append(f'Exact secondary Turkish text: "{subtext_clean}".')
            tail_parts.append(
                "Render ONLY the specified Turkish text with 100% accurate Turkish characters (Ç, Ğ, İ, Ö, Ş, Ü, ç, ğ, ı, ö, ş, ü) "
                "and ZERO extra words, ZERO fake logos, ZERO URLs, ZERO phone numbers. "
                "Keep all open notebooks, books, papers, tablets, and whiteboards in the scene completely blank or clean grid/lined only — ZERO tiny unreadable or gibberish text on props. "
                "No cheap PowerPoint boxes, no confetti borders, no yellow-bordered frames. "
                "Keep the bottom 14% calm, text-free, and naturally blended without hard lines or boxes."
            )
            return f"{expanded} {' '.join(tail_parts)}".strip()

        tail_parts.append(
            "Full-bleed edge-to-edge 4:5 artwork, keep the bottom 14% calm and naturally blended "
            "without boxes or divider lines. ABSOLUTELY ZERO text, ZERO letters, ZERO numbers, ZERO book/sign lettering, "
            "ZERO watermarks, ZERO logos."
        )
        return f"{expanded} {' '.join(tail_parts)}".strip()
    except Exception:
        return deterministic_fallback


def _get_concept_style_hint(
    concept_code: str,
    *,
    aspect_ratio: Literal["4:5", "9:16"] = "4:5",
) -> str:
    if concept_code in CONCEPT_STYLE_HINTS:
        return CONCEPT_STYLE_HINTS[concept_code]
    if aspect_ratio == "9:16":
        return CONCEPT_STYLE_HINTS["branded_reel_video"]
    return "Clean, trustworthy modern Turkish education academy poster aesthetic."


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
        "text_model": (active.gemini_text_model or app_config.DEFAULT_GEMINI_TEXT_MODEL).strip(),
        "image_model": (active.gemini_image_model or app_config.DEFAULT_GEMINI_IMAGE_MODEL).strip(),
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
    concept_hint = _get_concept_style_hint(concept_code, aspect_ratio=aspect_ratio)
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
    media_type: Any | None = None,
    db_path: Path | None = None,
    conn: Any | None = None,
    templates_dir: Path | None = None,
) -> str:
    """Türkçe kullanıcı fikrini Gemini Flash ile şablon kurallı İngilizce görsel promptuna çevirir."""
    clean_code = _validate_concept_code(concept_code)
    clean_layout, clean_theme = _validate_layout_and_theme(layout, theme)
    effective_ratio = resolve_concept_aspect_ratio(
        clean_code,
        media_type=media_type,
        aspect_ratio=aspect_ratio,
        db_path=db_path,
        conn=conn,
        templates_dir=templates_dir,
    )
    idea_tr = str(user_idea_tr or "").strip()
    fallback = _build_deterministic_poster_prompt(
        clean_code, clean_layout, clean_theme, idea_tr, aspect_ratio=effective_ratio
    )

    if not idea_tr:
        return fallback

    active = settings or get_settings()
    text_model = (active.gemini_text_model or app_config.DEFAULT_GEMINI_TEXT_MODEL).strip()
    format_desc = (
        "9:16 Instagram Reels vertical video backgrounds"
        if effective_ratio == "9:16"
        else "4:5 Instagram poster backgrounds"
    )
    try:
        active_client = client or create_genai_client(active)
        concept_hint = _get_concept_style_hint(clean_code, aspect_ratio=effective_ratio)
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


def _is_transient_socket_error(exc: Exception) -> bool:
    if isinstance(exc, (ConnectionError, TimeoutError)):
        return True
    msg = f"{type(exc).__name__}: {exc}".lower()
    transient_markers = (
        "10054",
        "10053",
        "connectionreset",
        "connection aborted",
        "broken pipe",
        "server disconnected",
        "remotely closed",
        "zorla kapat",
        "eof occurred in violation of protocol",
        "timed out",
    )
    return any(marker in msg for marker in transient_markers)


def _generate_single_image_bytes(
    active_client: Any,
    *,
    image_model: str,
    contents: Any,
    aspect_ratio: Literal["4:5", "9:16"] = "4:5",
    api_key: str = "",
    settings: Settings | None = None,
) -> bytes:
    is_imagen = image_model.lower().startswith("imagen-") or "/imagen-" in image_model.lower()
    client_to_use = active_client
    last_exc: Exception | None = None
    for attempt in range(2):
        try:
            if is_imagen and isinstance(contents, str):
                response = client_to_use.models.generate_images(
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
                response = client_to_use.models.generate_content(
                    model=image_model,
                    contents=contents,
                    config=types.GenerateContentConfig(
                        response_modalities=["IMAGE"],
                        image_config=types.ImageConfig(aspect_ratio=aspect_ratio),
                    ),
                )
                raw = _extract_image_bytes(response, is_imagen=False)
            return _normalize_to_png_bytes(raw)
        except GoogleAIExternalError:
            raise
        except Exception as exc:
            last_exc = exc
            if attempt == 0 and _is_transient_socket_error(exc):
                time.sleep(1.5)
                if isinstance(active_client, genai.Client):
                    try:
                        client_to_use = create_genai_client(settings)
                    except Exception:
                        client_to_use = active_client
                continue
            raise GoogleAIExternalError(
                f"Google AI görsel üretimi başarısız oldu: {_sanitize_error_message(exc, api_key)}"
            ) from exc

    raise GoogleAIExternalError(
        f"Google AI görsel üretimi başarısız oldu: {_sanitize_error_message(last_exc or RuntimeError('Bilinmeyen hata'), api_key)}"
    )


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
    agency_mode: Literal["vision_layout", "ai_full_art"] | None = None,
    art_preset: str | None = None,
    headline_tr: str | None = None,
    subtext_tr: str | None = None,
    brand_colors: list[str] | tuple[str, ...] | str | None = None,
    lock_brand_palette: bool = True,
    style_reference_ids: list[str] | tuple[str, ...] | None = None,
    use_style_references: bool = False,
    style_references_dir: Path | None = None,
    style_reference_items: list[dict[str, Any]] | None = None,
    media_type: Any | None = None,
    aspect_ratio: Literal["4:5", "9:16"] | None = None,
    db_path: Path | None = None,
    conn: Any | None = None,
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
    image_model = (active.gemini_image_model or app_config.DEFAULT_GEMINI_IMAGE_MODEL).strip()
    resolved_ratio = resolve_concept_aspect_ratio(
        clean_code,
        media_type=media_type,
        aspect_ratio=aspect_ratio,
        db_path=db_path or active.db_path,
        conn=conn,
        templates_dir=templates_dir,
    )
    effective_agency_mode: Literal["vision_layout", "ai_full_art"] | None = (
        agency_mode
        if agency_mode in ("vision_layout", "ai_full_art")
        else ("vision_layout" if clean_code == "agency_poster_post" else None)
    )

    resolved_refs = (
        _resolve_active_style_references(
            preset_id=art_preset or "royal_blue_doodle",
            style_reference_ids=style_reference_ids,
            use_style_references=use_style_references,
            style_references_dir=style_references_dir,
            style_reference_items=style_reference_items,
        )
        if (effective_agency_mode is not None or style_reference_ids or style_reference_items)
        else []
    )
    used_ref_ids = [str(item.get("id") or "") for item in resolved_refs if item.get("id")]

    if effective_agency_mode is not None and not (custom_prompt and custom_prompt.strip()):
        prompt_used = expand_agency_art_prompt(
            brief_tr=user_idea_tr,
            headline_tr=headline_tr,
            subtext_tr=subtext_tr,
            art_preset=art_preset,
            agency_mode=effective_agency_mode,
            brand_colors=brand_colors,
            theme=clean_theme,
            lock_brand_palette=lock_brand_palette,
            style_reference_items=resolved_refs,
            settings=active,
            client=active_client,
            templates_dir=templates_dir,
        )
    elif custom_prompt and custom_prompt.strip():
        cleaned_custom = re.sub(r"\s+", " ", custom_prompt).strip()
        if effective_agency_mode == "ai_full_art":
            prompt_used = cleaned_custom
            if lock_brand_palette:
                prompt_used = f"{prompt_used} {build_brand_palette_lock_clause(brand_colors)}".strip()
        else:
            prompt_used = _ensure_mandatory_rules(
                cleaned_custom, clean_layout, clean_theme, aspect_ratio=resolved_ratio
            )
            if effective_agency_mode is not None and lock_brand_palette:
                prompt_used = f"{prompt_used} {build_brand_palette_lock_clause(brand_colors)}".strip()
        if resolved_refs and STYLE_REFERENCE_NEGATIVE_RULE_EN.lower() not in prompt_used.lower():
            prompt_used = f"{prompt_used} {STYLE_REFERENCE_NEGATIVE_RULE_EN}".strip()
    else:
        prompt_used = build_poster_prompt(
            clean_code,
            clean_layout,
            clean_theme,
            user_idea_tr,
            settings=active,
            client=active_client,
            aspect_ratio=resolved_ratio,
            media_type=media_type,
            db_path=db_path or active.db_path,
            conn=conn,
            templates_dir=templates_dir,
        )

    image_contents: Any = prompt_used
    if resolved_refs:
        ref_parts = _to_genai_image_parts(resolved_refs, as_moodboard_swatch=True)
        if ref_parts:
            base_prompt = (
                prompt_used
                if STYLE_REFERENCE_NEGATIVE_RULE_EN.lower() in prompt_used.lower()
                else f"{prompt_used} {STYLE_REFERENCE_NEGATIVE_RULE_EN}".strip()
            )
            prompt_for_image = (
                "GENERATE A 100% NEW ORIGINAL 4:5 POSTER FROM SCRATCH "
                "(NOT AN IMAGE EDIT — attached blurred moodboard swatch(es) are for color palette & graphic energy ONLY; "
                "NEVER reproduce any reference objects, hands, people, phones, URLs, or bottom logos): "
                f"{base_prompt}"
            )
            image_contents = [prompt_for_image, *ref_parts]

    resolved_drafts_dir = _resolve_drafts_dir(drafts_dir, active).resolve()
    results: list[dict[str, Any]] = []
    for _ in range(count):
        png_bytes = _generate_single_image_bytes(
            active_client,
            image_model=image_model,
            contents=image_contents,
            aspect_ratio=resolved_ratio,
            api_key=api_key,
            settings=active,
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
                "aspect_ratio": resolved_ratio,
                "model": image_model,
                "lock_brand_palette": bool(lock_brand_palette),
                "style_reference_ids": used_ref_ids,
                "style_references_count": len(used_ref_ids),
            }
        )
    return results


def edit_image_bytes_with_prompt(
    source_bytes: bytes,
    edit_prompt: str,
    *,
    aspect_ratio: Literal["4:5", "9:16"] = "4:5",
    mime_type: str = "image/png",
    settings: Settings | None = None,
    client: Any | None = None,
) -> bytes:
    """Mevcut görsel baytları üzerinde Nano Banana image-edit çağrısı yapar ve PNG baytları döndürür."""
    if not source_bytes:
        raise GoogleAIValidationError("Düzenlenecek kaynak görsel verisi boş.")
    clean_prompt = re.sub(r"\s+", " ", str(edit_prompt or "")).strip()
    if not clean_prompt:
        raise GoogleAIValidationError("Düzenleme talimatı boş olamaz.")

    active = settings or get_settings()
    active_client = client or create_genai_client(active)
    api_key = active.gemini_api_key.get_secret_value().strip()
    image_model = (active.gemini_image_model or app_config.DEFAULT_GEMINI_IMAGE_MODEL).strip()
    image_part = types.Part.from_bytes(data=source_bytes, mime_type=mime_type)
    return _generate_single_image_bytes(
        active_client,
        image_model=image_model,
        contents=[image_part, clean_prompt],
        aspect_ratio=aspect_ratio,
        api_key=api_key,
    )


def edit_background_draft(
    draft_id: str,
    instruction_tr: str,
    concept_code: str,
    layout: str,
    theme: str,
    *,
    agency_mode: Literal["vision_layout", "ai_full_art"] | None = None,
    art_preset: str | None = None,
    brand_colors: list[str] | tuple[str, ...] | str | None = None,
    lock_brand_palette: bool = True,
    media_type: Any | None = None,
    aspect_ratio: Literal["4:5", "9:16"] | None = None,
    db_path: Path | None = None,
    conn: Any | None = None,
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
    image_model = (active.gemini_image_model or app_config.DEFAULT_GEMINI_IMAGE_MODEL).strip()
    resolved_ratio = resolve_concept_aspect_ratio(
        clean_code,
        media_type=media_type,
        aspect_ratio=aspect_ratio,
        db_path=db_path or active.db_path,
        conn=conn,
        templates_dir=templates_dir,
    )
    format_label = (
        "9:16 vertical Reels video background"
        if resolved_ratio == "9:16"
        else "4:5 vertical poster background"
    )
    negative_rule = _mandatory_negative_prompt_for_ratio(resolved_ratio)

    source_bytes = source_path.read_bytes()
    concept_hint = _get_concept_style_hint(clean_code, aspect_ratio=resolved_ratio)
    palette_clause = (
        f" {build_brand_palette_lock_clause(brand_colors)}"
        if (lock_brand_palette and (clean_code == "agency_poster_post" or agency_mode is not None))
        else ""
    )
    if agency_mode == "ai_full_art":
        preset_clause = f"Art direction preset: {art_preset}. " if art_preset else ""
        edit_prompt = (
            f"Edit this full-art 4:5 vertical Turkish agency poster according to this Turkish "
            f"revision instruction: '{clean_instruction}'. "
            f"{preset_clause}"
            "Keep all Turkish diacritics (Ç, Ğ, İ, Ö, Ş, Ü, ç, ğ, ı, ö, ş, ü) spelled with 100% accuracy and render ZERO extra words. "
            "No cheap boxes, borders, or clip-art. Preserve the bottom 14-16% zone completely calm, natural, and text-free "
            "without hard divider lines for transparent corporate branch logo signature overlay. "
            f"ZERO fake logos, ZERO watermarks, ZERO URLs, ZERO phone numbers.{palette_clause}"
        )
    else:
        edit_prompt = (
            f"Edit this {format_label} for concept '{clean_code}' according to this Turkish "
            f"revision instruction: '{clean_instruction}'. "
            f"Concept style direction: {concept_hint} "
            f"Preserve the exact composition and layout structure: {LAYOUT_PROMPTS[clean_layout]} "
            f"Preserve the theme palette: {THEME_PALETTES[clean_theme]['description']}. "
            f"{negative_rule}{palette_clause}"
        )
    png_bytes = edit_image_bytes_with_prompt(
        source_bytes,
        edit_prompt,
        aspect_ratio=resolved_ratio,
        mime_type="image/png",
        settings=active,
        client=client,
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
        "aspect_ratio": resolved_ratio,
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
