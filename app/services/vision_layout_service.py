"""Vision ve yerel Pillow tabanlı otomatik kompozisyon / boş alan yerleşim çözümleyici."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Literal

from PIL import Image, ImageFilter, ImageStat, UnidentifiedImageError
from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)

# Güvenli tipografi bölgesi sınırları (alt %16 kurumsal bant = y >= 84% ile asla çakışmaz)
SAFE_X_MIN = 6.0
SAFE_X_MAX = 60.0
SAFE_Y_MIN = 6.0
SAFE_Y_MAX = 62.0
SAFE_BOTTOM_LIMIT = 82.0  # Alt %16 (84-100) + %2 tampon
FOOTER_BAND_START_PCT = 84.0


class FreeLayoutTextBox(BaseModel):
    x_pct: float = Field(..., ge=SAFE_X_MIN, le=SAFE_X_MAX)
    y_pct: float = Field(..., ge=SAFE_Y_MIN, le=SAFE_Y_MAX)
    width_pct: float = Field(..., ge=24.0, le=88.0)
    align: Literal["left", "center", "right"] = "left"


class FreeLayoutPalette(BaseModel):
    text_color: str = Field(..., pattern=r"^#[0-9A-Fa-f]{6}$")
    accent_color: str = Field(..., pattern=r"^#[0-9A-Fa-f]{6}$")
    badge_bg: str = Field(..., pattern=r"^#[0-9A-Fa-f]{6}$")
    badge_text: str = Field(..., pattern=r"^#[0-9A-Fa-f]{6}$")
    footer_tone: Literal["dark", "light"] = "light"


class FreeLayoutScrim(BaseModel):
    direction: Literal["top", "bottom", "left", "right", "radial", "none"] = "top"
    opacity: float = Field(..., ge=0.0, le=0.65)
    color: str = Field(..., pattern=r"^#[0-9A-Fa-f]{6}$")


class SubjectAvoidBox(BaseModel):
    x_pct: float = Field(..., ge=0.0, le=100.0)
    y_pct: float = Field(..., ge=0.0, le=100.0)
    width_pct: float = Field(..., ge=0.5, le=100.0)
    height_pct: float = Field(..., ge=0.5, le=100.0)
    label: str = "subject"


class FreeLayoutSpec(BaseModel):
    text_box: FreeLayoutTextBox
    palette: FreeLayoutPalette
    scrim: FreeLayoutScrim
    subject_avoid_boxes: list[SubjectAvoidBox] = Field(default_factory=list)
    confidence: float = Field(..., ge=0.0, le=1.0)
    reasoning_tr: str = Field(..., min_length=1)


_CANDIDATE_ZONES: tuple[dict[str, Any], ...] = (
    {
        "name": "üst-sol",
        "x_pct": 7.0,
        "y_pct": 7.0,
        "width_pct": 46.0,
        "height_pct": 28.0,
        "align": "left",
        "scrim_direction": "left",
        "bias": 0.0,
    },
    {
        "name": "üst-orta",
        "x_pct": 12.0,
        "y_pct": 7.0,
        "width_pct": 76.0,
        "height_pct": 26.0,
        "align": "center",
        "scrim_direction": "top",
        "bias": 0.004,
    },
    {
        "name": "üst-sağ",
        "x_pct": 48.0,
        "y_pct": 7.0,
        "width_pct": 45.0,
        "height_pct": 28.0,
        "align": "right",
        "scrim_direction": "right",
        "bias": 0.006,
    },
    {
        "name": "orta-sol",
        "x_pct": 7.0,
        "y_pct": 28.0,
        "width_pct": 44.0,
        "height_pct": 30.0,
        "align": "left",
        "scrim_direction": "left",
        "bias": 0.012,
    },
    {
        "name": "orta-sağ",
        "x_pct": 50.0,
        "y_pct": 28.0,
        "width_pct": 43.0,
        "height_pct": 30.0,
        "align": "right",
        "scrim_direction": "right",
        "bias": 0.014,
    },
    {
        "name": "üst-orta-geniş",
        "x_pct": 14.0,
        "y_pct": 22.0,
        "width_pct": 72.0,
        "height_pct": 24.0,
        "align": "center",
        "scrim_direction": "radial",
        "bias": 0.018,
    },
    {
        "name": "alt-üst-sol",
        "x_pct": 7.0,
        "y_pct": 52.0,
        "width_pct": 46.0,
        "height_pct": 24.0,
        "align": "left",
        "scrim_direction": "left",
        "bias": 0.022,
    },
    {
        "name": "alt-üst-orta",
        "x_pct": 12.0,
        "y_pct": 54.0,
        "width_pct": 76.0,
        "height_pct": 22.0,
        "align": "center",
        "scrim_direction": "bottom",
        "bias": 0.024,
    },
    {
        "name": "alt-üst-sağ",
        "x_pct": 48.0,
        "y_pct": 52.0,
        "width_pct": 45.0,
        "height_pct": 24.0,
        "align": "right",
        "scrim_direction": "right",
        "bias": 0.026,
    },
)


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _clamp_layout_spec(raw: dict[str, Any]) -> dict[str, Any]:
    """Dönen veya Gemini'den gelen yerleşim sözlüğünü güvenli sınırlar içine sıkıştırır."""
    text_box_raw = raw.get("text_box") if isinstance(raw.get("text_box"), dict) else {}
    x_pct = _clamp(float(text_box_raw.get("x_pct", 8.0)), SAFE_X_MIN, SAFE_X_MAX)
    y_pct = _clamp(float(text_box_raw.get("y_pct", 8.0)), SAFE_Y_MIN, SAFE_Y_MAX)
    max_width = max(24.0, min(88.0, 94.0 - x_pct))
    width_pct = _clamp(float(text_box_raw.get("width_pct", 52.0)), 24.0, max_width)
    align_raw = str(text_box_raw.get("align", "left")).strip().lower()
    align: Literal["left", "center", "right"] = (
        align_raw if align_raw in ("left", "center", "right") else "left"  # type: ignore[assignment]
    )

    palette_raw = raw.get("palette") if isinstance(raw.get("palette"), dict) else {}
    footer_raw = str(palette_raw.get("footer_tone", "light")).strip().lower()
    footer_tone: Literal["dark", "light"] = "dark" if footer_raw == "dark" else "light"

    scrim_raw = raw.get("scrim") if isinstance(raw.get("scrim"), dict) else {}
    dir_raw = str(scrim_raw.get("direction", "top")).strip().lower()
    direction: Literal["top", "bottom", "left", "right", "radial", "none"] = (
        dir_raw
        if dir_raw in ("top", "bottom", "left", "right", "radial", "none")
        else "top"  # type: ignore[assignment]
    )
    opacity = _clamp(float(scrim_raw.get("opacity", 0.35)), 0.0, 0.65)

    avoid_boxes: list[dict[str, Any]] = []
    for box in raw.get("subject_avoid_boxes") or []:
        if not isinstance(box, dict):
            continue
        bx = _clamp(float(box.get("x_pct", 0.0)), 0.0, 99.0)
        by = _clamp(float(box.get("y_pct", 0.0)), 0.0, 99.0)
        bw = _clamp(float(box.get("width_pct", 10.0)), 1.0, 100.0 - bx)
        bh = _clamp(float(box.get("height_pct", 10.0)), 1.0, 100.0 - by)
        avoid_boxes.append(
            {
                "x_pct": round(bx, 1),
                "y_pct": round(by, 1),
                "width_pct": round(bw, 1),
                "height_pct": round(bh, 1),
                "label": str(box.get("label") or "subject")[:40],
            }
        )

    confidence = _clamp(float(raw.get("confidence", 0.72)), 0.0, 1.0)
    reasoning_tr = str(raw.get("reasoning_tr") or "Görsel parlaklık ve kenar yoğunluğuna göre en temiz boş alan seçildi.").strip()

    spec = FreeLayoutSpec(
        text_box=FreeLayoutTextBox(
            x_pct=round(x_pct, 1),
            y_pct=round(y_pct, 1),
            width_pct=round(width_pct, 1),
            align=align,
        ),
        palette=FreeLayoutPalette(
            text_color=str(palette_raw.get("text_color") or "#FFFFFF"),
            accent_color=str(palette_raw.get("accent_color") or "#FFD400"),
            badge_bg=str(palette_raw.get("badge_bg") or "#D91E2A"),
            badge_text=str(palette_raw.get("badge_text") or "#FFFFFF"),
            footer_tone=footer_tone,
        ),
        scrim=FreeLayoutScrim(
            direction=direction,
            opacity=round(opacity, 2),
            color=str(scrim_raw.get("color") or "#071A52"),
        ),
        subject_avoid_boxes=[SubjectAvoidBox.model_validate(b) for b in avoid_boxes[:8]],
        confidence=round(confidence, 2),
        reasoning_tr=reasoning_tr[:280],
    )
    return spec.model_dump(mode="json")


def _default_fallback_layout(reason: str) -> dict[str, Any]:
    return _clamp_layout_spec(
        {
            "text_box": {"x_pct": 8.0, "y_pct": 8.0, "width_pct": 80.0, "align": "center"},
            "palette": {
                "text_color": "#FFFFFF",
                "accent_color": "#FFD400",
                "badge_bg": "#D91E2A",
                "badge_text": "#FFFFFF",
                "footer_tone": "light",
            },
            "scrim": {"direction": "top", "opacity": 0.48, "color": "#071A52"},
            "subject_avoid_boxes": [],
            "confidence": 0.45,
            "reasoning_tr": reason,
        }
    )


def _crop_pct(img: Image.Image, x_pct: float, y_pct: float, w_pct: float, h_pct: float) -> Image.Image:
    w, h = img.size
    left = int(_clamp(x_pct, 0.0, 99.0) * w / 100.0)
    top = int(_clamp(y_pct, 0.0, 99.0) * h / 100.0)
    right = int(_clamp(x_pct + w_pct, left * 100.0 / w + 1.0, 100.0) * w / 100.0)
    bottom = int(_clamp(y_pct + h_pct, top * 100.0 / h + 1.0, 100.0) * h / 100.0)
    return img.crop((left, top, max(left + 1, right), max(top + 1, bottom)))


def _detect_subject_avoid_boxes(edges: Image.Image, gray: Image.Image) -> list[dict[str, Any]]:
    """5x5 ızgarada kenar yoğunluğu + varyansı yüksek hücreleri özne kaçınma kutusu olarak çıkarır."""
    cols, rows = 5, 5
    cell_w = 100.0 / cols
    cell_h = 100.0 / rows
    scores: list[tuple[float, int, int]] = []
    for r in range(rows):
        for c in range(cols):
            # Alt %16 kurumsal bant ayrı yönetilir; özne tespitinde y < 84 hücrelerine odaklan
            if r * cell_h >= FOOTER_BAND_START_PCT:
                continue
            edge_cell = _crop_pct(edges, c * cell_w, r * cell_h, cell_w, cell_h)
            gray_cell = _crop_pct(gray, c * cell_w, r * cell_h, cell_w, cell_h)
            edge_mean = float(ImageStat.Stat(edge_cell).mean[0]) / 255.0
            stddev = float(ImageStat.Stat(gray_cell).stddev[0]) / 128.0
            score = edge_mean * 0.72 + stddev * 0.28
            scores.append((score, c, r))

    if not scores:
        return []

    max_score = max(s[0] for s in scores)
    avg_score = sum(s[0] for s in scores) / len(scores)
    threshold = max(0.08, avg_score * 1.45, max_score * 0.58)
    hot_cells = [(c, r) for s, c, r in scores if s >= threshold]
    if not hot_cells:
        return []

    min_c = min(c for c, _ in hot_cells)
    max_c = max(c for c, _ in hot_cells)
    min_r = min(r for _, r in hot_cells)
    max_r = max(r for _, r in hot_cells)
    return [
        {
            "x_pct": round(min_c * cell_w, 1),
            "y_pct": round(min_r * cell_h, 1),
            "width_pct": round((max_c - min_c + 1) * cell_w, 1),
            "height_pct": round((max_r - min_r + 1) * cell_h, 1),
            "label": "dense_subject_region",
        }
    ]


# Gerçek ajans arşivi kurumsal marka renk kilidi sabitleri (Final VIP Kurs Brand DNA)
BRAND_NAVY = "#001CA8"
BRAND_YELLOW = "#FFDE00"
BRAND_RED = "#E30613"
BRAND_WHITE = "#FFFFFF"
BRAND_OFFWHITE = "#F7F8FA"

# Yüksek kenar/varyans eşikleri (pencere çıtası, kitaplık, yoğun kolaj vb.)
SCRIM_BUSY_EDGE_THRESHOLD = 0.032
SCRIM_BUSY_STD_THRESHOLD = 0.16
SCRIM_MIN_BUSY_OPACITY = 0.42
SCRIM_MAX_BUSY_OPACITY = 0.58


def _safe_hex_color(value: str | None, fallback: str) -> str:
    raw = str(value or "").strip().upper()
    if len(raw) == 7 and raw.startswith("#"):
        try:
            int(raw[1:], 16)
            return raw
        except ValueError:
            pass
    return fallback


def _fallback_scrim_direction(align: str, y_pct: float) -> Literal["top", "bottom", "left", "right", "radial"]:
    if align == "left":
        return "left"
    if align == "right":
        return "right"
    if y_pct >= 46.0:
        return "bottom"
    if y_pct >= 18.0:
        return "radial"
    return "top"


def _measure_region_busyness(
    image_path: Path,
    text_box: dict[str, Any],
) -> tuple[float, float, float]:
    """Metin kutusu bölgesinin (luma_mean, luma_std_norm, edge_mean_norm) metriklerini ölçer."""
    with Image.open(image_path) as img:
        resized = img.convert("RGB").copy()
        resized.thumbnail((420, 525), Image.Resampling.LANCZOS)
        gray = resized.convert("L")
        edges = gray.filter(ImageFilter.FIND_EDGES)
        x_pct = float(text_box.get("x_pct", 8.0))
        y_pct = float(text_box.get("y_pct", 8.0))
        w_pct = float(text_box.get("width_pct", 52.0))
        h_pct = min(28.0, max(12.0, SAFE_BOTTOM_LIMIT - y_pct))
        crop_gray = _crop_pct(gray, x_pct, y_pct, w_pct, h_pct)
        crop_edge = _crop_pct(edges, x_pct, y_pct, w_pct, h_pct)
        luma_mean = float(ImageStat.Stat(crop_gray).mean[0])
        luma_std = float(ImageStat.Stat(crop_gray).stddev[0]) / 128.0
        edge_mean = float(ImageStat.Stat(crop_edge).mean[0]) / 255.0
        return luma_mean, luma_std, edge_mean


def _enforce_brand_palette_and_scrim(
    spec: dict[str, Any],
    *,
    image_path: Path | None = None,
    lock_brand_palette: bool = True,
    primary_color: str | None = None,
    secondary_color: str | None = None,
) -> dict[str, Any]:
    """Kurumsal palet kilidini ve yüksek kenar/varyanslı metin bölgesinde zorunlu okunurluk perdesini uygular."""
    updated = {
        **spec,
        "text_box": dict(spec.get("text_box") or {}),
        "palette": dict(spec.get("palette") or {}),
        "scrim": dict(spec.get("scrim") or {}),
    }

    # Renk kilidi açıkken şube renkleri (örn. Tailwind #1E3A8A/#F59E0B) kurumsal DNA paletini ezemez.
    brand_navy = BRAND_NAVY if lock_brand_palette else _safe_hex_color(primary_color, BRAND_NAVY)
    brand_yellow = BRAND_YELLOW if lock_brand_palette else _safe_hex_color(secondary_color, BRAND_YELLOW)
    brand_red = BRAND_RED

    luma_mean = 90.0
    luma_std = 0.0
    edge_mean = 0.0
    measured = False
    if image_path is not None and image_path.is_file() and image_path.stat().st_size > 0:
        try:
            luma_mean, luma_std, edge_mean = _measure_region_busyness(image_path, updated["text_box"])
            measured = True
        except (UnidentifiedImageError, OSError, ValueError):
            measured = False

    if lock_brand_palette:
        is_light_bg = luma_mean >= 142.0 if measured else (
            str(updated["palette"].get("text_color") or "").upper() in (brand_navy, BRAND_NAVY, "#071A52", "#0B1736", "#18181B")
        )
        if is_light_bg:
            updated["palette"]["text_color"] = brand_navy
            # Açık zeminde kurumsal vurgu: bayrak kırmızısı (#E30613)
            raw_accent = str(updated["palette"].get("accent_color") or "").upper()
            updated["palette"]["accent_color"] = brand_red if raw_accent not in (brand_red, brand_navy) else raw_accent
            updated["palette"]["badge_bg"] = brand_navy
            updated["palette"]["badge_text"] = BRAND_WHITE
            updated["scrim"]["color"] = BRAND_OFFWHITE
        else:
            updated["palette"]["text_color"] = BRAND_WHITE
            # Koyu zeminde kurumsal vurgu: canlı sarı (#FFDE00) veya bayrak kırmızısı (#E30613)
            raw_accent = str(updated["palette"].get("accent_color") or "").upper()
            updated["palette"]["accent_color"] = brand_yellow if raw_accent not in (brand_yellow, brand_red) else raw_accent
            updated["palette"]["badge_bg"] = brand_red
            updated["palette"]["badge_text"] = BRAND_WHITE
            updated["scrim"]["color"] = brand_navy

    if measured and (luma_std >= SCRIM_BUSY_STD_THRESHOLD or edge_mean >= SCRIM_BUSY_EDGE_THRESHOLD):
        cur_dir = str(updated["scrim"].get("direction") or "none").lower()
        if cur_dir == "none":
            updated["scrim"]["direction"] = _fallback_scrim_direction(
                str(updated["text_box"].get("align") or "left"),
                float(updated["text_box"].get("y_pct", 8.0)),
            )
        busy_factor = max(
            0.0,
            min(1.0, max((luma_std - SCRIM_BUSY_STD_THRESHOLD) / 0.35, (edge_mean - SCRIM_BUSY_EDGE_THRESHOLD) / 0.14)),
        )
        required_opacity = SCRIM_MIN_BUSY_OPACITY + busy_factor * (SCRIM_MAX_BUSY_OPACITY - SCRIM_MIN_BUSY_OPACITY)
        current_opacity = float(updated["scrim"].get("opacity") or 0.0)
        updated["scrim"]["opacity"] = round(_clamp(max(current_opacity, required_opacity), SCRIM_MIN_BUSY_OPACITY, 0.62), 2)

    return _clamp_layout_spec(updated)


def analyze_image_locally(
    image_path: Path | str,
    headline: str = "",
    subtext: str | None = None,
    *,
    lock_brand_palette: bool = True,
    primary_color: str | None = None,
    secondary_color: str | None = None,
) -> dict[str, Any]:
    """Pillow ile pikselleri tarayarak deterministik en temiz boş alan ve kontrast paleti döndürür."""
    path = Path(image_path)
    if not path.is_file() or path.stat().st_size == 0:
        return _default_fallback_layout("Görsel dosyası bulunamadığı için güvenli üst-orta yerleşim uygulandı.")

    try:
        with Image.open(path) as img:
            img.load()
            # Hızlı ve deterministik piksel analizi için makul boyuta küçült
            resized = img.convert("RGB").copy()
            resized.thumbnail((420, 525), Image.Resampling.LANCZOS)
            gray = resized.convert("L")
            edges = gray.filter(ImageFilter.FIND_EDGES)
    except (UnidentifiedImageError, OSError, ValueError):
        return _default_fallback_layout("Görsel okunamadığı için güvenli üst-orta yerleşim uygulandı.")

    best_zone: dict[str, Any] = _CANDIDATE_ZONES[0]
    best_score = float("inf")
    second_score = float("inf")
    zone_metrics: dict[str, tuple[float, float, float]] = {}

    for zone in _CANDIDATE_ZONES:
        crop_gray = _crop_pct(gray, zone["x_pct"], zone["y_pct"], zone["width_pct"], zone["height_pct"])
        crop_edge = _crop_pct(edges, zone["x_pct"], zone["y_pct"], zone["width_pct"], zone["height_pct"])
        luma_mean = float(ImageStat.Stat(crop_gray).mean[0])
        luma_std = float(ImageStat.Stat(crop_gray).stddev[0]) / 128.0
        edge_mean = float(ImageStat.Stat(crop_edge).mean[0]) / 255.0

        clutter_score = edge_mean * 0.72 + luma_std * 0.28 + float(zone["bias"])
        zone_metrics[zone["name"]] = (clutter_score, luma_mean, edge_mean)
        if clutter_score < best_score:
            second_score = best_score
            best_score = clutter_score
            best_zone = zone
        elif clutter_score < second_score:
            second_score = clutter_score

    chosen_clutter, chosen_luma, chosen_edge = zone_metrics[best_zone["name"]]
    avoid_boxes = _detect_subject_avoid_boxes(edges, gray)

    # Seçili bölge yatayda özne kutusuna yakınsa güvenli nefes payı (%3) bırak
    box_x = float(best_zone["x_pct"])
    box_y = float(best_zone["y_pct"])
    box_w = float(best_zone["width_pct"])
    for ab in avoid_boxes:
        ab_x1 = float(ab["x_pct"])
        ab_y1 = float(ab["y_pct"])
        ab_y2 = ab_y1 + float(ab["height_pct"])
        # Dikeyde örtüşüyor mu?
        if ab_y2 > box_y and ab_y1 < box_y + float(best_zone["height_pct"]):
            if best_zone["align"] == "left" and ab_x1 > box_x + 26.0:
                safe_w = ab_x1 - box_x - 2.0
                if safe_w >= 28.0:
                    box_w = min(box_w, safe_w)
            elif best_zone["align"] == "right":
                ab_x2 = ab_x1 + float(ab["width_pct"])
                if ab_x2 > box_x and ab_x2 < box_x + box_w - 26.0:
                    desired_x = _clamp(ab_x2 + 2.0, SAFE_X_MIN, SAFE_X_MAX)
                    right_edge = box_x + box_w
                    box_x = desired_x
                    box_w = max(28.0, right_edge - box_x)

    # Sol/sağ tek kolonlu geniş boş alanlarda metni hafif aşağı indirip ajans dikey dengesi kur
    if best_zone["name"] in ("üst-sol", "üst-sağ"):
        mid_check_name = "orta-sol" if best_zone["name"] == "üst-sol" else "orta-sağ"
        mid_clutter = zone_metrics.get(mid_check_name, (1.0, 0.0, 1.0))[0]
        if mid_clutter < 0.08:
            box_y = 14.0

    # Alt %16 kurumsal bant parlaklığından logo tonu (BranchLogoLockup konvansiyonu):
    # Koyu zeminde beyaz yazı/logo ("light"), açık zeminde koyu lacivert yazı/logo ("dark")
    footer_crop = _crop_pct(gray, 8.0, FOOTER_BAND_START_PCT, 84.0, 16.0)
    footer_luma = float(ImageStat.Stat(footer_crop).mean[0])
    footer_tone: Literal["dark", "light"] = "dark" if footer_luma >= 145.0 else "light"

    # Metin ve vurgu renkleri seçili boş alanın parlaklığına göre belirlenir
    if chosen_luma >= 142.0:
        text_color = BRAND_NAVY
        accent_color = BRAND_RED
        badge_bg = BRAND_NAVY
        badge_text = BRAND_WHITE
        scrim_color = BRAND_OFFWHITE
    else:
        text_color = BRAND_WHITE
        accent_color = BRAND_YELLOW
        badge_bg = BRAND_RED
        badge_text = BRAND_WHITE
        scrim_color = BRAND_NAVY

    # Karmaşıklık düşükse perdeyi incelt veya kaldır; karmaşıksa yumuşak okunurluk perdesi ekle
    chosen_std = float(ImageStat.Stat(_crop_pct(gray, box_x, box_y, box_w, min(28.0, SAFE_BOTTOM_LIMIT - box_y))).stddev[0]) / 128.0
    if chosen_edge < 0.015 and chosen_clutter < 0.04 and chosen_std < SCRIM_BUSY_STD_THRESHOLD:
        scrim_direction = "none"
        scrim_opacity = 0.0
    else:
        scrim_direction = best_zone["scrim_direction"]
        if chosen_std >= SCRIM_BUSY_STD_THRESHOLD or chosen_edge >= SCRIM_BUSY_EDGE_THRESHOLD:
            busy_ratio = max(
                0.0,
                min(1.0, max((chosen_std - SCRIM_BUSY_STD_THRESHOLD) / 0.35, (chosen_edge - SCRIM_BUSY_EDGE_THRESHOLD) / 0.14)),
            )
            scrim_opacity = _clamp(
                SCRIM_MIN_BUSY_OPACITY + busy_ratio * (SCRIM_MAX_BUSY_OPACITY - SCRIM_MIN_BUSY_OPACITY),
                SCRIM_MIN_BUSY_OPACITY,
                0.62,
            )
        else:
            scrim_opacity = _clamp(0.24 + chosen_edge * 1.15, 0.24, 0.58)

    # Güven skoru: en iyi bölge ile ikinci bölge farkına ve mutlak temizliğine bağlı
    spread = 0.0 if second_score == float("inf") else max(0.0, second_score - best_score)
    confidence = _clamp(0.62 + spread * 1.8 - chosen_edge * 0.45, 0.48, 0.96)

    headline_note = " (başlık + alt mesaj)" if (headline and subtext) else ""
    reasoning_tr = (
        f"Görsel taramasında en düşük yoğunluklu temiz alan '{best_zone['name']}' "
        f"bölgesi olarak seçildi{headline_note}; zemin parlaklığına göre "
        f"{'koyu' if chosen_luma >= 142 else 'açık'} metin kontrastı ve "
        f"{'koyu' if footer_tone == 'dark' else 'açık'} alt logo tonu uygulandı."
    )

    raw_spec = _clamp_layout_spec(
        {
            "text_box": {
                "x_pct": box_x,
                "y_pct": box_y,
                "width_pct": box_w,
                "align": best_zone["align"],
            },
            "palette": {
                "text_color": text_color,
                "accent_color": accent_color,
                "badge_bg": badge_bg,
                "badge_text": badge_text,
                "footer_tone": footer_tone,
            },
            "scrim": {
                "direction": scrim_direction,
                "opacity": scrim_opacity,
                "color": scrim_color,
            },
            "subject_avoid_boxes": avoid_boxes,
            "confidence": confidence,
            "reasoning_tr": reasoning_tr,
        }
    )
    return _enforce_brand_palette_and_scrim(
        raw_spec,
        image_path=path,
        lock_brand_palette=lock_brand_palette,
        primary_color=primary_color,
        secondary_color=secondary_color,
    )


def build_free_layout_response_schema() -> dict[str, Any]:
    """Gemini Vision için `additional_properties` temizlenmiş `FreeLayoutSpec` şeması."""
    from app.services.variation_agent import _sanitize_gemini_schema

    return _sanitize_gemini_schema(FreeLayoutSpec.model_json_schema())


def _refine_live_vision_layout(
    parsed: dict[str, Any],
    image_path: Path,
    headline: str,
    subtext: str | None,
    *,
    lock_brand_palette: bool = True,
    primary_color: str | None = None,
    secondary_color: str | None = None,
) -> dict[str, Any]:
    """Canlı Gemini Vision çıktısında dengeli genişlik (42%–82%), özne çakışmasızlığı ve alt imza kontrastını garanti eder."""
    refined = dict(parsed)
    raw_tb = dict(refined.get("text_box") or {})
    width_pct = _clamp(float(raw_tb.get("width_pct", 58.0)), 42.0, 82.0)
    align_raw = str(raw_tb.get("align", "left")).strip().lower()
    raw_x = float(raw_tb.get("x_pct", 8.0))
    if align_raw == "center" and raw_x + width_pct > 94.0:
        x_pct = _clamp((100.0 - width_pct) / 2.0, SAFE_X_MIN, min(SAFE_X_MAX, 94.0 - width_pct))
    elif align_raw == "right" and raw_x + width_pct < 86.0:
        x_pct = _clamp(92.0 - width_pct, SAFE_X_MIN, min(SAFE_X_MAX, 94.0 - width_pct))
    else:
        x_pct = _clamp(raw_x, SAFE_X_MIN, min(SAFE_X_MAX, 94.0 - width_pct))
    raw_tb["x_pct"] = round(x_pct, 1)
    raw_tb["width_pct"] = round(width_pct, 1)
    refined["text_box"] = raw_tb

    # Alt %14 gerçek piksel parlaklığıyla aşırı ters footer_tone hatasını önle
    try:
        with Image.open(image_path) as img:
            gray = img.convert("L")
            footer_crop = _crop_pct(gray, 8.0, 86.0, 84.0, 14.0)
            footer_luma = float(ImageStat.Stat(footer_crop).mean[0])
        raw_pal = dict(refined.get("palette") or {})
        if footer_luma >= 180.0:
            raw_pal["footer_tone"] = "dark"
        elif footer_luma <= 85.0:
            raw_pal["footer_tone"] = "light"
        refined["palette"] = raw_pal
    except (UnidentifiedImageError, OSError, ValueError):
        pass

    clamped = _clamp_layout_spec(refined)

    # Eğer Vision kutusu kendi tespit ettiği yüz/özne kutusuyla çakışıyorsa yerel temiz bölge koordinatına kaydır,
    # ancak Gemini'nin görselden türettiği uyumlu renk paletini koru.
    if compute_text_avoid_overlap(clamped):
        local_fallback = analyze_image_locally(image_path, headline=headline, subtext=subtext)
        local_tb = dict(local_fallback["text_box"])
        local_tb["width_pct"] = round(_clamp(float(local_tb["width_pct"]), 42.0, 82.0), 1)
        local_tb["x_pct"] = round(
            _clamp(float(local_tb["x_pct"]), SAFE_X_MIN, min(SAFE_X_MAX, 94.0 - local_tb["width_pct"])),
            1,
        )
        clamped["text_box"] = local_tb
        clamped["scrim"]["direction"] = local_fallback["scrim"]["direction"]

    return _enforce_brand_palette_and_scrim(
        clamped,
        image_path=image_path,
        lock_brand_palette=lock_brand_palette,
        primary_color=primary_color,
        secondary_color=secondary_color,
    )


def analyze_image_for_layout(
    image_path: Path | str,
    headline: str,
    subtext: str | None = None,
    *,
    lock_brand_palette: bool = True,
    primary_color: str | None = None,
    secondary_color: str | None = None,
    settings: Any | None = None,
    client: Any | None = None,
) -> dict[str, Any]:
    """Görselde yüz/özne ile çakışmayan en temiz metin alanını ve kurumsal kontrast paletini hesaplar."""
    from app.config import get_settings

    active = settings or get_settings()
    if active.llm_provider != "gemini":
        return analyze_image_locally(
            image_path,
            headline=headline,
            subtext=subtext,
            lock_brand_palette=lock_brand_palette,
            primary_color=primary_color,
            secondary_color=secondary_color,
        )

    path = Path(image_path)
    if not path.is_file() or path.stat().st_size == 0:
        return analyze_image_locally(
            path,
            headline=headline,
            subtext=subtext,
            lock_brand_palette=lock_brand_palette,
            primary_color=primary_color,
            secondary_color=secondary_color,
        )

    brand_navy = BRAND_NAVY if lock_brand_palette else _safe_hex_color(primary_color, BRAND_NAVY)
    brand_yellow = BRAND_YELLOW if lock_brand_palette else _safe_hex_color(secondary_color, BRAND_YELLOW)
    palette_prompt_rule = (
        "4) KURUMSAL MARKA RENK PALETİ KİLİDİ (ZORUNLU): Rastgele turuncu, kiremit, terrakota, şeftali veya bej tonları ASLA kullanma!\n"
        f"   - Koyu/sinematik zeminde text_color='{BRAND_WHITE}', accent_color='{brand_yellow}' (veya '{BRAND_RED}'), badge_bg='{BRAND_RED}', badge_text='{BRAND_WHITE}', scrim.color='{brand_navy}'.\n"
        f"   - Açık/beyaz/kağıt zeminde text_color='{brand_navy}', accent_color='{BRAND_RED}', badge_bg='{brand_navy}', badge_text='{BRAND_WHITE}', scrim.color='{BRAND_OFFWHITE}'.\n"
        "   - palette.footer_tone: en alt %14 zemin KOYU ise 'light' (beyaz logo/yazı), AÇIK ise 'dark' (koyu logo/yazı).\n"
        if lock_brand_palette
        else (
            "4) UYUMLU PALET: Görselin gerçek ana ve yardımcı tonlarından yüksek kontrastlı hex renkler seç:\n"
            f"   - Koyu zeminde text_color='{BRAND_WHITE}', açık zeminde text_color='{brand_navy}'.\n"
            "   - palette.footer_tone: en alt %14 zemin KOYU ise 'light', AÇIK ise 'dark'.\n"
        )
    )

    try:
        from google.genai import types

        from app.services.google_ai_service import create_genai_client

        active_client = client or create_genai_client(active)
        mime_type = "image/png" if path.suffix.lower() == ".png" else "image/jpeg"
        prompt = (
            "Sen ödüllü bir reklam ajansı kıdemli sanat yönetmenisin. Bu 4:5 (1080x1350) dikey afiş "
            "görselinin ışık akışını, perspektifini, ana özne/yüz konumunu ve negatif boşluğunu analiz ederek "
            "Türkçe editoryal tipografinin en estetik, ferah ve dengeli oturacağı yerleşimi ve renk paletini çıkar.\n"
            f"Ana başlık: {headline or '-'}\n"
            f"Alt metin: {subtext or '-'}\n"
            "Sıkı Sanat Yönetimi Kuralları:\n"
            "1) DENGELİ GENİŞLİK (KRİTİK): Metni asla dar bir köşeye (örn. %25-%35) sıkıştırma! "
            "text_box.width_pct MUTLAKA 42 ile 82 arasında olmalıdır (asimetrik sol/sağ boşluklarda 44..60, "
            "geniş üst/orta negatif boşluklarda 58..80 arası; x_pct 6..52 arası ve x_pct + width_pct <= 94; y_pct 7..56 arası).\n"
            "2) ÖZNE KORUMASI: subject_avoid_boxes içinde yüz, insan figürü veya ana odak objelerini işaretle; "
            "text_box bu alanlarla ASLA çakışmamalıdır.\n"
            "3) ALT İMZA KORUMASI: En alt %14-%16 (y: 84..100) şeffaf kurumsal logo/iletişim imzasına ayrılmıştır; "
            "metin bloğu y=82 altına sarkmamalıdır.\n"
            f"{palette_prompt_rule}"
            "5) YUMUŞAK OKUNURLUK PERDESİ (scrim): Temiz düz boşlukta direction='none' ve opacity=0.0..0.15; "
            "pencere çıtası, kitaplık, yoğun doku veya parlaklık varyansı olan bölgelerde scrim ASLA 'none' olmamalı, "
            "metin yönüne göre 'top'|'bottom'|'left'|'right'|'radial' ve opacity=0.42..0.58 uygulanmalıdır.\n"
            "6) reasoning_tr: Görsel akış ve renk uyumu kararını açıklayan kısa Türkçe sanat yönetmeni notu."
        )
        from app.config import DEFAULT_GEMINI_TEXT_MODEL

        response = active_client.models.generate_content(
            model=(active.gemini_text_model or DEFAULT_GEMINI_TEXT_MODEL).strip(),
            contents=[
                types.Part.from_bytes(data=path.read_bytes(), mime_type=mime_type),
                prompt,
            ],
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                response_schema=build_free_layout_response_schema(),
                temperature=0.2,
            ),
        )
        raw_text = getattr(response, "text", None)
        if not isinstance(raw_text, str) or not raw_text.strip():
            raise ValueError("Gemini Vision yanıtında JSON yok.")
        parsed = json.loads(raw_text)
        if not isinstance(parsed, dict):
            raise ValueError("Gemini Vision yanıtı sözlük değil.")
        return _refine_live_vision_layout(
            parsed,
            path,
            headline=headline,
            subtext=subtext,
            lock_brand_palette=lock_brand_palette,
            primary_color=primary_color,
            secondary_color=secondary_color,
        )
    except Exception as exc:  # noqa: BLE001 - API hatalarında yerel Pillow analizine güvenli düşüş
        logger.warning("Gemini Vision yerleşim analizi başarısız, yerel Pillow analizine düşülüyor: %s", exc)
        return analyze_image_locally(
            path,
            headline=headline,
            subtext=subtext,
            lock_brand_palette=lock_brand_palette,
            primary_color=primary_color,
            secondary_color=secondary_color,
        )


def compute_text_avoid_overlap(
    free_layout: dict[str, Any] | None,
    *,
    estimated_text_height_pct: float = 20.0,
) -> list[dict[str, Any]]:
    """`text_box` ile `subject_avoid_boxes` arasındaki anlamlı çakışmaları döndürür."""
    if not isinstance(free_layout, dict):
        return []
    text_box = free_layout.get("text_box")
    avoid_boxes = free_layout.get("subject_avoid_boxes")
    if not isinstance(text_box, dict) or not isinstance(avoid_boxes, list):
        return []

    tx1 = float(text_box.get("x_pct", 0.0))
    ty1 = float(text_box.get("y_pct", 0.0))
    tw = float(text_box.get("width_pct", 0.0))
    th = max(8.0, min(estimated_text_height_pct, SAFE_BOTTOM_LIMIT - ty1))
    tx2 = tx1 + tw
    ty2 = ty1 + th
    text_area = max(1.0, tw * th)

    overlaps: list[dict[str, Any]] = []
    for box in avoid_boxes:
        if not isinstance(box, dict):
            continue
        bx1 = float(box.get("x_pct", 0.0))
        by1 = float(box.get("y_pct", 0.0))
        bx2 = bx1 + float(box.get("width_pct", 0.0))
        by2 = by1 + float(box.get("height_pct", 0.0))

        ix = max(0.0, min(tx2, bx2) - max(tx1, bx1))
        iy = max(0.0, min(ty2, by2) - max(ty1, by1))
        inter_area = ix * iy
        if inter_area <= 0.0:
            continue
        ratio = inter_area / text_area
        if ratio >= 0.25:
            overlaps.append(
                {
                    "label": str(box.get("label") or "subject"),
                    "overlap_ratio": round(ratio, 3),
                }
            )
    return overlaps
