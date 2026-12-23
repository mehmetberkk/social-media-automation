"""Yerel Pillow tabanlı görsel kalite (Visual QA) servisi: piksel denetimi, rapor şeması ve Vision denetimi."""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from PIL import Image, ImageFilter, ImageStat, UnidentifiedImageError

EXPECTED_WIDTH = 1080
EXPECTED_HEIGHT = 1350
SAFE_MARGIN_PX = 60

# Instagram Reels 9:16 (1080x1920) güvenli alan ve arayüz tehlikeli bölge sabitleri
REELS_WIDTH = 1080
REELS_HEIGHT = 1920
REELS_SAFE_TOP = 220
REELS_SAFE_BOTTOM = 420
REELS_SAFE_LEFT = 60
REELS_SAFE_RIGHT = 140
MIN_REELS_SAFE_LUMA_STDDEV = 20.0
MIN_REELS_SAFE_CONTRAST_RATIO = 0.06
MAX_REELS_BOTTOM_STRONG_EDGE_RATIO = 0.04
MAX_REELS_BOTTOM_CARD_EDGE_RATIO = 0.025
MAX_REELS_BOTTOM_CARD_STDDEV = 60.0
MAX_REELS_RIGHT_STRONG_EDGE_RATIO = 0.12

VALID_DESIGN_VARIANTS: frozenset[str] = frozenset(
    {"top_hero", "split_left", "center_stage", "bottom_band"}
)
CENTER_CHECK_VARIANTS: frozenset[str] = frozenset({"top_hero", "center_stage"})

# Orta bant (x: %15-%85, y: %35-%72) ölü boşluk eşikleri
MIN_CENTER_LUMA_STDDEV = 24.0
MIN_CENTER_CONTRAST_RATIO = 0.06
CENTER_CONTRAST_DELTA = 35

# Alt logo bandı (x: %20-%80, y: %82-%96) doluluk eşikleri
MIN_LOGO_LUMA_STDDEV = 10.0
MIN_LOGO_CONTRAST_RATIO = 0.02
LOGO_CONTRAST_DELTA = 25

# AgencyPosterPost üst/orta gövde (%4-%84) boş/düz gradyan eşikleri
MIN_AGENCY_BODY_LUMA_STDDEV = 14.0
MIN_AGENCY_BODY_EDGE_MEAN = 1.5

# Dış 4px kenar şeridinde aşırı yüksek-kontrast kesilme eşiği (60px güvenli alan taşma sinyali)
MAX_BOUNDARY_HIGH_CONTRAST_RATIO = 0.35
MAX_AGENCY_BOUNDARY_CLIP_RATIO = 0.52


def _histogram_median(hist: list[int]) -> int:
    total = sum(hist)
    if total == 0:
        return 0
    midpoint = total // 2
    acc = 0
    for idx, count in enumerate(hist):
        acc += count
        if acc >= midpoint:
            return idx
    return 0


def _contrast_ratio_from_hist(gray_crop: Image.Image, delta: int) -> tuple[float, int]:
    hist = gray_crop.histogram()
    total = sum(hist)
    if total == 0:
        return 0.0, 0
    median = _histogram_median(hist)
    diff_pixels = sum(
        count for val, count in enumerate(hist) if abs(val - median) > delta
    )
    return diff_pixels / total, median


def _edge_clip_ratio(
    full_edges: Image.Image,
    full_gray: Image.Image,
    box: tuple[int, int, int, int],
) -> float:
    """Dış kenar bandında (1..8px) kesik yüksek-kontrast öğe/metin oranını ölçer."""
    edge_strip = full_edges.crop(box)
    hist = edge_strip.histogram()
    total = sum(hist)
    if total == 0:
        return 0.0
    # Çok keskin kenar (metin veya kutu kenarı kesilmesi: > 110)
    strong_edges = sum(count for val, count in enumerate(hist) if val > 110)
    gray_strip = full_gray.crop(box)
    strip_contrast, _ = _contrast_ratio_from_hist(gray_strip, delta=60)
    return min(1.0, max(strong_edges / total, strip_contrast * 0.6))


def _validate_background_source(
    background_path: Path | str | None,
    *,
    base_dir: Path | None = None,
) -> str | None:
    """Zorunlu arka plan/afiş kaynağının mevcut ve okunabilir bir görsel olduğunu doğrular."""
    raw = str(background_path or "").strip()
    if not raw:
        return "MISSING_BACKGROUND: Arka plan/afiş görseli tanımlanmamış; düz zeminle çıktı kabul edilemez."
    lower = raw.lower()
    if lower.startswith(("http://", "https://", "data:")):
        return None
    candidate = Path(raw)
    if not candidate.is_absolute():
        if base_dir is not None:
            candidate = Path(base_dir) / candidate
        else:
            from app.config import BASE_DIR as _BASE_DIR

            candidate = Path(_BASE_DIR) / candidate
    try:
        resolved = candidate.resolve()
    except (OSError, ValueError) as exc:
        return f"MISSING_BACKGROUND: Arka plan görsel yolu çözümlenemedi ({exc})."
    if not resolved.is_file() or resolved.stat().st_size == 0:
        return f"MISSING_BACKGROUND: Arka plan görseli diskte bulunamadı veya boş ({Path(raw).name})."
    try:
        with Image.open(resolved) as bg_img:
            bg_img.verify()
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        return f"MISSING_BACKGROUND: Arka plan görseli okunamadı ({Path(raw).name}: {exc})."
    return None


def evaluate_poster_image(
    image_path: Path | str,
    design_variant: str,
    *,
    agency_mode: str | None = None,
    free_layout: dict[str, Any] | None = None,
    background_path: Path | str | None = None,
    require_background: bool = False,
    engine_mode: str | None = None,
    base_dir: Path | None = None,
) -> dict[str, Any]:
    """Render edilmiş 1080x1350 afiş JPG/PNG dosyasını rubrik kurallarına göre denetler."""
    path = Path(image_path)
    variant = (design_variant or "").strip()
    is_structured_card = (engine_mode or "").strip() == "structured_card"
    is_agency_full_art = agency_mode == "ai_full_art" and not is_structured_card
    is_agency_vision = agency_mode == "vision_layout" and not is_structured_card
    enforce_bg = bool(require_background and not is_structured_card)
    failures: list[str] = []
    warnings: list[str] = []

    if enforce_bg:
        bg_error = _validate_background_source(background_path, base_dir=base_dir)
        if bg_error is not None:
            failures.append(bg_error)

    if not is_agency_full_art and not is_agency_vision and not is_structured_card and variant not in VALID_DESIGN_VARIANTS:
        warnings.append(f"Bilinmeyen designVariant: '{variant}'")

    if not path.is_file() or path.stat().st_size == 0:
        return {
            "status": "FAIL",
            "image_path": str(path),
            "design_variant": variant,
            "resolution": None,
            "metrics": {},
            "failures": ["CORRUPT_IMAGE: Dosya bulunamadı veya boş."],
            "warnings": warnings,
        }

    try:
        with Image.open(path) as img:
            img.load()
            width, height = img.size
            rgb = img.convert("RGB")
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        return {
            "status": "FAIL",
            "image_path": str(path),
            "design_variant": variant,
            "resolution": None,
            "metrics": {},
            "failures": [f"CORRUPT_IMAGE: Görsel okunamadı ({exc})."],
            "warnings": warnings,
        }

    if (width, height) != (EXPECTED_WIDTH, EXPECTED_HEIGHT):
        failures.append(
            f"INVALID_RESOLUTION: Beklenen {EXPECTED_WIDTH}x{EXPECTED_HEIGHT}, "
            f"bulunan {width}x{height}."
        )
        return {
            "status": "FAIL",
            "image_path": str(path),
            "design_variant": variant,
            "resolution": [width, height],
            "metrics": {},
            "failures": failures,
            "warnings": warnings,
        }

    gray = rgb.convert("L")

    # 1. Orta bant kontrolü (x: %15-%85, y: %35-%72) ve ajans gövde kontrolü (x: %4-%96, y: %4-%84)
    full_edges = gray.filter(ImageFilter.FIND_EDGES)
    center_box = (
        int(width * 0.15),
        int(height * 0.35),
        int(width * 0.85),
        int(height * 0.72),
    )
    center_crop = gray.crop(center_box)
    center_stddev = float(ImageStat.Stat(center_crop).stddev[0])
    center_edge_mean = float(
        ImageStat.Stat(full_edges.crop(center_box)).mean[0]
    )
    center_contrast_ratio, center_median = _contrast_ratio_from_hist(
        center_crop, CENTER_CONTRAST_DELTA
    )

    body_box = (
        int(width * 0.04),
        int(height * 0.04),
        int(width * 0.96),
        int(height * 0.84),
    )
    body_crop = gray.crop(body_box)
    body_luma_stddev = float(ImageStat.Stat(body_crop).stddev[0])
    body_edge_mean = float(ImageStat.Stat(full_edges.crop(body_box)).mean[0])

    if (
        (is_agency_full_art or is_agency_vision)
        and body_luma_stddev < MIN_AGENCY_BODY_LUMA_STDDEV
        and body_edge_mean < MIN_AGENCY_BODY_EDGE_MEAN
    ):
        failures.append(
            "EMPTY_AI_POSTER: Üst/orta gövde (%4-%84) düz/boş gradyan görünüyor "
            f"(body_stddev={body_luma_stddev:.2f}, body_edge_mean={body_edge_mean:.2f})."
        )

    if not is_agency_full_art and not is_agency_vision and not is_structured_card and variant in CENTER_CHECK_VARIANTS:
        if (
            center_stddev < MIN_CENTER_LUMA_STDDEV
            or center_contrast_ratio < MIN_CENTER_CONTRAST_RATIO
        ):
            failures.append(
                "DEAD_CENTER_VOID: Orta bant (%35-%72) boş/tekdüze görünüyor "
                f"(stddev={center_stddev:.2f}, contrast_ratio={center_contrast_ratio:.4f})."
            )

    if is_agency_vision and isinstance(free_layout, dict):
        from app.services.vision_layout_service import compute_text_avoid_overlap

        overlaps = compute_text_avoid_overlap(free_layout)
        if overlaps:
            failures.append(
                "SUBJECT_OCCLUSION: Metin kutusu görseldeki ana özne/yüz bölgesiyle çakışıyor "
                f"(ratio={overlaps[0]['overlap_ratio']:.2f})."
            )

    # 2. Alt logo bandı kontrolü (ajans serbest tuvalde sol/sağ yatay imza: x %5-%95, y %86-%98.5; klasik şablonlarda x %20-%80, y %82-%96)
    if is_agency_full_art or is_agency_vision or is_structured_card:
        logo_box = (
            int(width * 0.05),
            int(height * 0.86),
            int(width * 0.95),
            int(height * 0.985),
        )
    else:
        logo_box = (
            int(width * 0.20),
            int(height * 0.82),
            int(width * 0.80),
            int(height * 0.96),
        )
    logo_crop = gray.crop(logo_box)
    logo_stddev = float(ImageStat.Stat(logo_crop).stddev[0])
    logo_contrast_ratio, logo_median = _contrast_ratio_from_hist(
        logo_crop, LOGO_CONTRAST_DELTA
    )

    if (
        logo_stddev < MIN_LOGO_LUMA_STDDEV
        or logo_contrast_ratio < MIN_LOGO_CONTRAST_RATIO
    ):
        failures.append(
            "EMPTY_LOGO_BAND: Alt logo bandı (%82-%96) boş veya okunaksız "
            f"(stddev={logo_stddev:.2f}, contrast_ratio={logo_contrast_ratio:.4f})."
        )

    # 3. 60px kenar güvenli alan & dış 8px taşma kontrolü (1px dış çerçeve artefaktı hariç)
    inset_pad = 1
    outer_band = 8
    edge_clip_ratios = {
        "top": round(
            _edge_clip_ratio(
                full_edges,
                gray,
                (SAFE_MARGIN_PX, inset_pad, width - SAFE_MARGIN_PX, outer_band),
            ),
            4,
        ),
        "bottom": round(
            _edge_clip_ratio(
                full_edges,
                gray,
                (
                    SAFE_MARGIN_PX,
                    height - outer_band,
                    width - SAFE_MARGIN_PX,
                    height - inset_pad,
                ),
            ),
            4,
        ),
        "left": round(
            _edge_clip_ratio(
                full_edges,
                gray,
                (inset_pad, SAFE_MARGIN_PX, outer_band, height - SAFE_MARGIN_PX),
            ),
            4,
        ),
        "right": round(
            _edge_clip_ratio(
                full_edges,
                gray,
                (
                    width - outer_band,
                    SAFE_MARGIN_PX,
                    width - inset_pad,
                    height - SAFE_MARGIN_PX,
                ),
            ),
            4,
        ),
    }

    clip_threshold = (
        MAX_AGENCY_BOUNDARY_CLIP_RATIO
        if (is_agency_full_art or is_agency_vision or is_structured_card)
        else MAX_BOUNDARY_HIGH_CONTRAST_RATIO
    )
    overflow_edges = [
        edge_name
        for edge_name, ratio in edge_clip_ratios.items()
        if ratio > clip_threshold
    ]
    if overflow_edges:
        failures.append(
            "EDGE_OVERFLOW: 60px güvenli alan dışında yüksek kontrastlı kenar taşması "
            f"tespit edildi ({', '.join(overflow_edges)})."
        )

    metrics = {
        "file_size_bytes": path.stat().st_size,
        "margin_px": SAFE_MARGIN_PX,
        "center_luma_stddev": round(center_stddev, 2),
        "center_edge_mean": round(center_edge_mean, 2),
        "center_contrast_ratio": round(center_contrast_ratio, 4),
        "body_luma_stddev": round(body_luma_stddev, 2),
        "body_edge_mean": round(body_edge_mean, 2),
        "logo_band_luma_stddev": round(logo_stddev, 2),
        "logo_band_contrast_ratio": round(logo_contrast_ratio, 4),
        "edge_clip_ratios": edge_clip_ratios,
    }

    return {
        "status": "PASS" if not failures else "FAIL",
        "image_path": str(path),
        "design_variant": variant,
        "resolution": [width, height],
        "metrics": metrics,
        "failures": failures,
        "warnings": warnings,
    }


def _strong_edge_ratio(edge_crop: Image.Image, threshold: int = 110) -> float:
    hist = edge_crop.histogram()
    total = sum(hist)
    if total == 0:
        return 0.0
    strong = sum(count for val, count in enumerate(hist) if val > threshold)
    return strong / total


def evaluate_reels_frame(
    image_path: Path | str,
    scene_label: str = "",
) -> dict[str, Any]:
    """Render edilmiş 1080x1920 (9:16) Reels karesini Instagram SafeZone rubriğine göre denetler."""
    path = Path(image_path)
    label = (scene_label or "").strip() or "reels"
    failures: list[str] = []
    warnings: list[str] = []

    if not path.is_file() or path.stat().st_size == 0:
        return {
            "status": "FAIL",
            "format": "reels",
            "image_path": str(path),
            "design_variant": label,
            "resolution": None,
            "metrics": {},
            "failures": ["CORRUPT_IMAGE: Dosya bulunamadı veya boş."],
            "warnings": warnings,
        }

    try:
        with Image.open(path) as img:
            img.load()
            width, height = img.size
            rgb = img.convert("RGB")
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        return {
            "status": "FAIL",
            "format": "reels",
            "image_path": str(path),
            "design_variant": label,
            "resolution": None,
            "metrics": {},
            "failures": [f"CORRUPT_IMAGE: Görsel okunamadı ({exc})."],
            "warnings": warnings,
        }

    if (width, height) != (REELS_WIDTH, REELS_HEIGHT):
        failures.append(
            f"INVALID_RESOLUTION: Beklenen {REELS_WIDTH}x{REELS_HEIGHT} (9:16 Reels), "
            f"bulunan {width}x{height}."
        )
        return {
            "status": "FAIL",
            "format": "reels",
            "image_path": str(path),
            "design_variant": label,
            "resolution": [width, height],
            "metrics": {},
            "failures": failures,
            "warnings": warnings,
        }

    gray = rgb.convert("L")
    full_edges = gray.filter(ImageFilter.FIND_EDGES)

    # 1. Güvenli merkez alan (x: 60..940, y: 220..1500) doluluk/kontrast kontrolü
    safe_box = (
        REELS_SAFE_LEFT,
        REELS_SAFE_TOP,
        width - REELS_SAFE_RIGHT,
        height - REELS_SAFE_BOTTOM,
    )
    safe_crop = gray.crop(safe_box)
    safe_stddev = float(ImageStat.Stat(safe_crop).stddev[0])
    safe_contrast_ratio, _ = _contrast_ratio_from_hist(safe_crop, CENTER_CONTRAST_DELTA)
    safe_edge_mean = float(ImageStat.Stat(full_edges.crop(safe_box)).mean[0])

    if (
        safe_stddev < MIN_REELS_SAFE_LUMA_STDDEV
        or safe_contrast_ratio < MIN_REELS_SAFE_CONTRAST_RATIO
    ):
        failures.append(
            "REELS_EMPTY_SAFE_ZONE: Güvenli merkez alan (x:60-940, y:220-1500) boş veya tekdüze "
            f"(stddev={safe_stddev:.2f}, contrast_ratio={safe_contrast_ratio:.4f})."
        )

    # 2. Alt tehlikeli Instagram UI bölgesi (y: 1500..1920) çakışma/okunurluk kontrolü
    bottom_ui_box = (REELS_SAFE_LEFT, height - REELS_SAFE_BOTTOM, width - REELS_SAFE_RIGHT, height)
    bottom_ui_gray = gray.crop(bottom_ui_box)
    bottom_ui_edges = full_edges.crop(bottom_ui_box)
    bottom_ui_stddev = float(ImageStat.Stat(bottom_ui_gray).stddev[0])
    bottom_ui_contrast_ratio, _ = _contrast_ratio_from_hist(bottom_ui_gray, LOGO_CONTRAST_DELTA)
    bottom_ui_strong_edge = _strong_edge_ratio(bottom_ui_edges, threshold=110)

    if bottom_ui_strong_edge > MAX_REELS_BOTTOM_STRONG_EDGE_RATIO or (
        bottom_ui_strong_edge > MAX_REELS_BOTTOM_CARD_EDGE_RATIO
        and bottom_ui_stddev > MAX_REELS_BOTTOM_CARD_STDDEV
    ):
        failures.append(
            "REELS_BOTTOM_UI_OVERLAP: Alt Instagram UI bölgesinde (y:1500-1920) yüksek keskinlikte "
            f"metin/kart çakışma riski (strong_edge_ratio={bottom_ui_strong_edge:.4f}, "
            f"stddev={bottom_ui_stddev:.2f})."
        )

    # 3. Sağ Instagram aksiyon bölgesi (x: 940..1080, y: 900..1500) uyarı kontrolü
    right_ui_box = (width - REELS_SAFE_RIGHT, 900, width, height - REELS_SAFE_BOTTOM)
    right_ui_strong_edge = _strong_edge_ratio(full_edges.crop(right_ui_box), threshold=110)
    if right_ui_strong_edge > MAX_REELS_RIGHT_STRONG_EDGE_RATIO:
        warnings.append(
            "REELS_RIGHT_UI_RISK: Sağ Reels arayüz bölgesinde (x:940-1080, y:900-1500) "
            f"keskin öğe yoğunluğu yüksek (strong_edge_ratio={right_ui_strong_edge:.4f})."
        )

    metrics = {
        "file_size_bytes": path.stat().st_size,
        "format": "reels",
        "safe_zone": {
            "top": REELS_SAFE_TOP,
            "bottom": REELS_SAFE_BOTTOM,
            "left": REELS_SAFE_LEFT,
            "right": REELS_SAFE_RIGHT,
        },
        "safe_center_luma_stddev": round(safe_stddev, 2),
        "safe_center_contrast_ratio": round(safe_contrast_ratio, 4),
        "safe_center_edge_mean": round(safe_edge_mean, 2),
        "bottom_ui_luma_stddev": round(bottom_ui_stddev, 2),
        "bottom_ui_contrast_ratio": round(bottom_ui_contrast_ratio, 4),
        "bottom_ui_strong_edge_ratio": round(bottom_ui_strong_edge, 4),
        "right_ui_strong_edge_ratio": round(right_ui_strong_edge, 4),
    }

    return {
        "status": "PASS" if not failures else "FAIL",
        "format": "reels",
        "image_path": str(path),
        "design_variant": label,
        "resolution": [width, height],
        "metrics": metrics,
        "failures": failures,
        "warnings": warnings,
    }

logger = logging.getLogger(__name__)

REPORT_SOURCE_PIXEL = "pixel"
REPORT_SOURCE_VISION = "vision"
SKIPPED_STATUS = "SKIPPED"

RUBRIC_PATH = (
    Path(__file__).resolve().parent.parent.parent
    / ".specify"
    / "memory"
    / "visual_qa_rubric.md"
)

QA_ISSUE_LABELS_TR: dict[str, str] = {
    "DEAD_CENTER_VOID": "Orta alan boş veya tekdüze görünüyor.",
    "EMPTY_LOGO_BAND": "Alt logo bandı boş veya okunaksız görünüyor.",
    "OUTDATED_YEAR": "Afiş metninde geçmiş yıl tespit edildi.",
    "INVALID_RESOLUTION": "Çözünürlük standart 4:5 (1080×1350) ölçüsüne uymuyor.",
    "EDGE_CLIP": "Metin veya rozet güvenli kenar boşluğuna taşıyor.",
    "SAFE_ZONE_VIOLATION": "Metin veya rozet güvenli kenar boşluğuna taşıyor.",
    "EDGE_OVERFLOW": "Metin veya rozet güvenli kenar boşluğuna taşıyor.",
    "BACKGROUND_MISMATCH": "Seçili iskelet ile arka plan kompozisyonu uyumsuz.",
    "BACKGROUND_VARIANT_MISMATCH": "Seçili iskelet ile arka plan kompozisyonu uyumsuz.",
    "MISSING_INSTITUTION_TYPE": "Logo alanında kurum türü (KURS) veya marka bilgisi eksik.",
    "MISSING_LOGO_TEXT": "Logo alanında kurum türü (KURS) veya marka bilgisi eksik.",
    "LOW_CONTRAST": "Metin ve arka plan arasındaki kontrast yetersiz.",
    "TEXT_OVERFLOW": "Başlık veya rozet kenarlarla çakışıyor.",
    "BADGE_CLIP": "Başlık veya rozet kenarlarla çakışıyor.",
    "CORRUPT_IMAGE": "Görsel dosyası okunamadı veya bozuk.",
    "UNKNOWN_VARIANT": "Bilinmeyen iskelet; iskelete özgü kontroller atlandı.",
    "REELS_EMPTY_SAFE_ZONE": "Reels güvenli merkez alanı boş veya tekdüze görünüyor.",
    "REELS_BOTTOM_UI_OVERLAP": "Alt Reels arayüz bölgesinde (y:1500–1920) içerik çakışma riski var.",
    "REELS_RIGHT_UI_RISK": "Sağ Reels arayüz bölgesinde (x:940–1080) yüksek kenar yoğunluğu var.",
    "TURKISH_TYPO_IN_IMAGE": "Görsele gömülü Türkçe tipografide imla veya harf (Ç, Ğ, İ, Ö, Ş, Ü) hatası şüphesi var.",
    "IN_SCENE_GIBBERISH_TEXT": "Görsel içindeki defter, kitap, tahta veya kağıtta okunaksız/bozuk AI yazısı tespit edildi.",
    "FORBIDDEN_PALETTE_LEAK": "Yasaklı renk paleti (terrakota, kiremit, şampanya altını, kahve/bej vb.) sızıntısı tespit edildi.",
    "SUBJECT_OCCLUSION": "Dinamik metin kutusu görseldeki yüz veya ana özneyle çakışıyor.",
    "MISSING_BACKGROUND": "Afiş arka plan/sanat görseli eksik veya yüklenemedi.",
    "EMPTY_AI_POSTER": "AI afiş çıktısı düz/boş görünüyor; görsel katmanı render edilememiş.",
    "REELS_FRAME_EXTRACTION_FAILED": "Reels videosundan QA için kare çıkarılamadı veya video dosyası bozuk.",
}

_ISSUE_SUGGESTIONS_TR: dict[str, str] = {
    "DEAD_CENTER_VOID": "Arka planı orta alanı dolduran bir görselle değiştirin veya başlık/tarih bloklarını dengeleyin.",
    "EMPTY_LOGO_BAND": "Şube logosunu ve kurum türü yazısını kontrol edin; alt bantta yeterli kontrast sağlayın.",
    "OUTDATED_YEAR": "Afiş metnindeki yılı güncel yıla göre güncelleyin.",
    "INVALID_RESOLUTION": "İşi yeniden render edin.",
    "EDGE_CLIP": "Metni kısaltın veya blokları iç güvenli alana taşıyın.",
    "SAFE_ZONE_VIOLATION": "Metni kısaltın veya blokları iç güvenli alana taşıyın.",
    "EDGE_OVERFLOW": "Metni kısaltın veya blokları iç güvenli alana taşıyın.",
    "BACKGROUND_MISMATCH": "İskeletle aynı önekli (top/split/center/bottom) bir arka plan seçin.",
    "BACKGROUND_VARIANT_MISMATCH": "İskeletle aynı önekli (top/split/center/bottom) bir arka plan seçin.",
    "MISSING_INSTITUTION_TYPE": "Şube ayarlarından logo ve kurum türü bilgisini doğrulayın.",
    "MISSING_LOGO_TEXT": "Şube ayarlarından logo ve kurum türü bilgisini doğrulayın.",
    "LOW_CONTRAST": "Tema veya logo tonunu arka planla kontrast oluşturacak şekilde ayarlayın.",
    "TEXT_OVERFLOW": "Başlık veya rozet metnini kısaltın.",
    "BADGE_CLIP": "Rozet konumunu veya metin uzunluğunu düzenleyin.",
    "CORRUPT_IMAGE": "İşi yeniden render edin.",
    "UNKNOWN_VARIANT": "Editörden geçerli bir iskelet seçin.",
    "REELS_EMPTY_SAFE_ZONE": "Metin kartı, başlık veya arka plan görselini Reels güvenli merkez alanına dengeli yerleştirin.",
    "REELS_BOTTOM_UI_OVERLAP": "Metin/logo bloklarını y:1500 üstünde tutun ve alt bölgeye yumuşak gradient perde uygulayın.",
    "REELS_RIGHT_UI_RISK": "Kritik öğeleri sağ 140px Reels aksiyon alanının dışında konumlandırın.",
    "TURKISH_TYPO_IN_IMAGE": "AI görseli Türkçe yazım düzeltme talimatıyla tek cümle revize edin veya Mod A (Akıllı Serbest Tuval) kullanın.",
    "IN_SCENE_GIBBERISH_TEXT": "Açık defter/kitap/tahta sayfaları tamamen boş veya sade çizgili olacak şekilde görseli yeniden üretin.",
    "FORBIDDEN_PALETTE_LEAK": "Marka Renk Kilidi açık olarak elektrik mavisi (#001CA8) veya temiz beyaz zeminle görseli yeniden üretin.",
    "SUBJECT_OCCLUSION": "Editörde 'Görsele Göre Yeniden Konumlandır' düğmesine basın veya X/Y kaydırıcılarıyla metni boş alana taşıyın.",
    "MISSING_BACKGROUND": "AI görsel üretimini yeniden çalıştırın veya kampanyaya hazır bir arka plan/afiş görseli yükleyin.",
    "EMPTY_AI_POSTER": "Arka plan/afiş görselinin Remotion'a ulaştığını ve bozuk olmadığını doğrulayıp yeniden render edin.",
    "REELS_FRAME_EXTRACTION_FAILED": "Reels videosunu yeniden render edin veya geçerli bir MP4 kaynağı yükleyin.",
}

AUTO_FIX_YEAR_FIELDS: tuple[str, ...] = (
    "headline",
    "exam_date",
    "caption_hook",
    "caption_body",
    "badge_text",
)
_YEAR_RE = re.compile(r"(?<!\d)(20\d{2})(?!\d)")


def resolve_issue_label_tr(code: str, fallback: str = "") -> str:
    """Ham QA kodunu Türkçe etikete dönüştürür; bilinmiyorsa fallback döndürür."""
    normalized = (code or "").strip().upper()
    return QA_ISSUE_LABELS_TR.get(normalized, fallback)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _split_code(message: str) -> tuple[str, str]:
    code, sep, rest = message.partition(":")
    if sep and code.strip().replace("_", "").isalnum() and code.strip().isupper():
        return code.strip(), rest.strip()
    return "UNKNOWN_VARIANT" if "designVariant" in message else "GENERIC", message.strip()


def _make_issue(severity: str, message: str) -> dict[str, Any]:
    code, detail = _split_code(message)
    normalized = code.strip().upper()
    msg_tr = QA_ISSUE_LABELS_TR.get(normalized, detail)
    suggestion_tr = _ISSUE_SUGGESTIONS_TR.get(normalized, "")
    return {
        "code": normalized or code,
        "severity": severity,
        "message": detail,
        "message_tr": msg_tr,
        "suggestion_tr": suggestion_tr,
    }


def normalize_report_issues(report: dict[str, Any] | None) -> dict[str, Any] | None:
    """Kayıtlı QA raporundaki sorunları güncel Türkçe etiket sözlüğüyle zenginleştirir."""
    if not isinstance(report, dict):
        return report
    raw_issues = report.get("issues")
    if not isinstance(raw_issues, list):
        return report
    normalized_issues: list[dict[str, Any]] = []
    for item in raw_issues:
        if not isinstance(item, dict):
            continue
        code = str(item.get("code") or "").strip().upper()
        label_tr = QA_ISSUE_LABELS_TR.get(code, "")
        existing_tr = str(item.get("message_tr") or "").strip()
        existing_msg = str(item.get("message") or "").strip()
        if label_tr:
            effective_tr = label_tr
            effective_msg = (
                existing_msg
                if existing_msg and existing_msg.upper() != code
                else label_tr
            )
        else:
            effective_tr = existing_tr if existing_tr.upper() != code else ""
            effective_msg = existing_msg
        updated = dict(item)
        if code:
            updated["code"] = code
        updated["message"] = effective_msg
        updated["message_tr"] = effective_tr
        if not str(updated.get("suggestion_tr") or "").strip() and code in _ISSUE_SUGGESTIONS_TR:
            updated["suggestion_tr"] = _ISSUE_SUGGESTIONS_TR[code]
        normalized_issues.append(updated)
    copy_report = dict(report)
    copy_report["issues"] = normalized_issues
    return copy_report


def build_report(
    status: str,
    issues: list[dict[str, Any]] | None = None,
    metrics: dict[str, Any] | None = None,
    *,
    source: str = REPORT_SOURCE_PIXEL,
    **extra: Any,
) -> dict[str, Any]:
    """Standart QA rapor şemasını üretir."""
    report: dict[str, Any] = {
        "status": status,
        "issues": issues or [],
        "metrics": metrics or {},
        "checked_at": _now_iso(),
        "source": source,
    }
    report.update(extra)
    return report


def check_poster_image(
    image_path: Path | str,
    design_variant: str | None,
    *,
    background_path: Path | str | None = None,
    agency_mode: str | None = None,
    free_layout: dict[str, Any] | None = None,
    require_background: bool = False,
    engine_mode: str | None = None,
    base_dir: Path | None = None,
) -> dict[str, Any]:
    """4:5 afiş çıktısını denetler ve standart rapor şemasını döndürür."""
    from app.services.background_pool import (
        is_background_compatible_with_variant,
        parse_background_preset,
    )

    variant = (design_variant or "").strip()
    if not agency_mode and not variant and background_path:
        preset = parse_background_preset(background_path)
        if preset is not None:
            variant = preset["designVariant"]

    raw = evaluate_poster_image(
        image_path,
        variant,
        agency_mode=agency_mode,
        free_layout=free_layout,
        background_path=background_path,
        require_background=require_background,
        engine_mode=engine_mode,
        base_dir=base_dir,
    )
    issues = [_make_issue("FAIL", item) for item in raw["failures"]]
    issues += [_make_issue("WARN", item) for item in raw["warnings"]]

    if (
        not agency_mode
        and background_path
        and variant in VALID_DESIGN_VARIANTS
        and not is_background_compatible_with_variant(background_path, variant)  # type: ignore[arg-type]
    ):
        issues.append(
            _make_issue(
                "FAIL",
                "BACKGROUND_VARIANT_MISMATCH: "
                f"'{Path(str(background_path)).name}' arka planı '{variant}' iskeletiyle uyumsuz.",
            )
        )

    if any(i["severity"] == "FAIL" for i in issues):
        status = "FAIL"
    elif issues:
        status = "WARN"
    else:
        status = "PASS"

    metrics = dict(raw.get("metrics") or {})
    metrics["design_variant"] = variant
    if agency_mode:
        metrics["agency_mode"] = agency_mode
    if engine_mode:
        metrics["engine_mode"] = engine_mode
    metrics["resolution"] = raw.get("resolution")
    return build_report(status, issues, metrics, source=REPORT_SOURCE_PIXEL)


def check_reels_frame(
    image_path: Path | str,
    scene_label: str = "",
) -> dict[str, Any]:
    """9:16 Reels karesini denetler ve standart QA rapor şemasını döndürür."""
    raw = evaluate_reels_frame(image_path, scene_label)
    issues = [_make_issue("FAIL", item) for item in raw["failures"]]
    issues += [_make_issue("WARN", item) for item in raw["warnings"]]
    if any(i["severity"] == "FAIL" for i in issues):
        status = "FAIL"
    elif issues:
        status = "WARN"
    else:
        status = "PASS"
    metrics = dict(raw.get("metrics") or {})
    metrics["resolution"] = raw.get("resolution")
    return build_report(status, issues, metrics, source=REPORT_SOURCE_PIXEL)


_IMAGE_QA_SUFFIXES: frozenset[str] = frozenset({".jpg", ".jpeg", ".png", ".webp"})


def _find_ffmpeg_bin() -> str | None:
    found = shutil.which("ffmpeg")
    if found:
        return found
    try:
        from app.config import RENDERER_DIR

        node_modules = Path(RENDERER_DIR) / "node_modules" / "@remotion"
        if node_modules.is_dir():
            for name in ("ffmpeg.exe", "ffmpeg"):
                for hit in node_modules.glob(f"compositor-*/{name}"):
                    if hit.is_file():
                        return str(hit)
    except Exception:
        pass
    return None


def extract_reels_qa_frames(
    video_path: Path | str,
    *,
    output_dir: Path,
) -> list[tuple[str, Path]]:
    """Reels MP4 videosundan orta (%45) ve kapanış (%88) JPEG karelerini çıkarır."""
    source = Path(video_path)
    if not source.is_file() or source.stat().st_size == 0:
        return []
    ffmpeg_bin = _find_ffmpeg_bin()
    if not ffmpeg_bin:
        return []

    duration_sec = 4.0
    try:
        from app.services.media_probe import probe_video_metadata

        meta = probe_video_metadata(source)
        if meta.duration_seconds > 0.2:
            duration_sec = float(meta.duration_seconds)
    except Exception:
        duration_sec = 4.0

    targets = [
        ("reels_mid", max(0.2, duration_sec * 0.45)),
        ("reels_outro", max(0.4, duration_sec * 0.88)),
    ]
    extracted: list[tuple[str, Path]] = []
    for label, ts in targets:
        out_jpg = output_dir / f"{label}.jpg"
        cmd = [
            ffmpeg_bin,
            "-y",
            "-ss",
            f"{ts:.2f}",
            "-i",
            str(source),
            "-frames:v",
            "1",
            "-q:v",
            "2",
            str(out_jpg),
        ]
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=20,
            )
            if proc.returncode == 0 and out_jpg.is_file() and out_jpg.stat().st_size > 0:
                extracted.append((label, out_jpg))
        except (subprocess.TimeoutExpired, OSError):
            continue
    return extracted


def check_reels_video(
    media_path: Path | str | None,
    *,
    reels_frames: list[tuple[str, Path | str] | Path | str] | None = None,
) -> dict[str, Any]:
    """9:16 Reels videosunu (veya hazır orta/outro karelerini) `evaluate_reels_frame` ile denetler."""
    if reels_frames:
        valid_frames: list[tuple[str, Path]] = []
        for idx, item in enumerate(reels_frames, start=1):
            if isinstance(item, tuple) and len(item) == 2:
                lbl, p = str(item[0]), item[1]
            else:
                lbl, p = f"frame_{idx}", item
            if p and Path(p).is_file():
                valid_frames.append((lbl, Path(p)))
        if valid_frames:
            return _aggregate_reels_frame_reports(valid_frames)

    if not media_path:
        return build_report(
            "FAIL",
            [_make_issue("FAIL", "CORRUPT_IMAGE: Reels medya dosyası bulunamadı veya boş.")],
            {"format": "reels"},
            source=REPORT_SOURCE_PIXEL,
        )

    path = Path(media_path)
    if not path.is_file() or path.stat().st_size == 0:
        return build_report(
            "FAIL",
            [_make_issue("FAIL", "CORRUPT_IMAGE: Reels medya dosyası bulunamadı veya boş.")],
            {"format": "reels"},
            source=REPORT_SOURCE_PIXEL,
        )

    if path.suffix.lower() in _IMAGE_QA_SUFFIXES:
        return check_reels_frame(path, "reels_frame")

    with tempfile.TemporaryDirectory(prefix="reels_qa_") as tmp_dir:
        extracted = extract_reels_qa_frames(path, output_dir=Path(tmp_dir))
        if not extracted:
            return build_report(
                "FAIL",
                [
                    _make_issue(
                        "FAIL",
                        f"REELS_FRAME_EXTRACTION_FAILED: '{path.name}' dosyasından orta/outro karesi çıkarılamadı.",
                    )
                ],
                {"format": "reels", "file_size_bytes": path.stat().st_size},
                source=REPORT_SOURCE_PIXEL,
            )
        return _aggregate_reels_frame_reports(extracted)


def _aggregate_reels_frame_reports(
    frames: list[tuple[str, Path]],
) -> dict[str, Any]:
    all_issues: list[dict[str, Any]] = []
    seen_codes: set[tuple[str, str]] = set()
    frame_metrics: dict[str, Any] = {}
    last_resolution: Any = None

    for label, frame_path in frames:
        raw = evaluate_reels_frame(frame_path, scene_label=label)
        if raw.get("resolution"):
            last_resolution = raw["resolution"]
        frame_metrics[label] = dict(raw.get("metrics") or {})
        for fail_msg in raw.get("failures") or []:
            issue = _make_issue("FAIL", fail_msg)
            key = (issue["code"], "FAIL")
            if key not in seen_codes:
                seen_codes.add(key)
                all_issues.append(issue)
        for warn_msg in raw.get("warnings") or []:
            issue = _make_issue("WARN", warn_msg)
            key = (issue["code"], "WARN")
            if key not in seen_codes:
                seen_codes.add(key)
                all_issues.append(issue)

    if any(i["severity"] == "FAIL" for i in all_issues):
        status = "FAIL"
    elif all_issues:
        status = "WARN"
    else:
        status = "PASS"

    first_metrics = frame_metrics.get(frames[0][0], {}) if frames else {}
    metrics: dict[str, Any] = {
        "format": "reels",
        "resolution": last_resolution,
        "frames_checked": [lbl for lbl, _ in frames],
        "frame_metrics": frame_metrics,
        **{
            k: v
            for k, v in first_metrics.items()
            if k not in ("format", "safe_zone")
        },
    }
    return build_report(status, all_issues, metrics, source=REPORT_SOURCE_PIXEL)


def check_job_media(
    image_path: Path | str | None,
    media_type: str,
    design_variant: str | None,
    *,
    background_path: Path | str | None = None,
    agency_mode: str | None = None,
    free_layout: dict[str, Any] | None = None,
    require_background: bool | None = None,
    engine_mode: str | None = None,
    base_dir: Path | None = None,
    reels_frames: list[tuple[str, Path | str]] | None = None,
) -> dict[str, Any]:
    """Medya türüne göre denetler: POST → 4:5 piksel QA, REELS/VIDEO_STORY → 9:16 kare QA."""
    normalized_type = str(media_type or "").strip().upper()
    if normalized_type in ("REELS", "VIDEO_STORY"):
        return check_reels_video(image_path, reels_frames=reels_frames)
    if normalized_type != "POST":
        return build_report(
            SKIPPED_STATUS,
            [],
            {"reason": "Bu medya türü için görsel QA henüz desteklenmiyor."},
        )
    effective_engine = (engine_mode or agency_mode or "").strip()
    should_require_bg = (
        bool(require_background)
        if require_background is not None
        else effective_engine in ("ai_full_art", "vision_layout")
    )
    if not image_path:
        return check_poster_image(
            "",
            design_variant,
            background_path=background_path,
            agency_mode=agency_mode,
            free_layout=free_layout,
            require_background=should_require_bg,
            engine_mode=engine_mode,
            base_dir=base_dir,
        )
    return check_poster_image(
        image_path,
        design_variant,
        background_path=background_path,
        agency_mode=agency_mode,
        free_layout=free_layout,
        require_background=should_require_bg,
        engine_mode=engine_mode,
        base_dir=base_dir,
    )


def persist_report(
    conn: Any,
    job_id: int,
    report: dict[str, Any],
    *,
    retry_count: int | None = None,
) -> None:
    """Raporu `content_jobs` satırına yazar (retry_count verilmezse dokunmaz)."""
    payload = json.dumps(report, ensure_ascii=False)
    with conn:
        if retry_count is None:
            conn.execute(
                "UPDATE content_jobs SET visual_qa_status = ?, visual_qa_report_json = ? WHERE id = ?",
                (report["status"], payload, job_id),
            )
        else:
            conn.execute(
                "UPDATE content_jobs SET visual_qa_status = ?, visual_qa_report_json = ?,"
                " visual_qa_retry_count = ? WHERE id = ?",
                (report["status"], payload, retry_count, job_id),
            )


def _normalize_bg_key(path: str | None) -> str:
    return str(path or "").strip().replace("\\", "/")


def find_cached_batch_vision_report(
    conn: Any,
    *,
    batch_id: int,
    background_image_path: str | None,
    exclude_job_id: int | None = None,
) -> tuple[int, dict[str, Any]] | None:
    """Aynı parti ve aynı ana arka plan görseli için kaydedilmiş Vision QA raporunu bulur."""
    target_key = _normalize_bg_key(background_image_path)
    if not target_key:
        return None
    if exclude_job_id is not None:
        rows = conn.execute(
            """
            SELECT id, background_image_path, visual_qa_report_json
            FROM content_jobs
            WHERE batch_id = ? AND id != ?
              AND visual_qa_report_json IS NOT NULL
              AND background_image_path IS NOT NULL
            ORDER BY id ASC
            """,
            (batch_id, exclude_job_id),
        ).fetchall()
    else:
        rows = conn.execute(
            """
            SELECT id, background_image_path, visual_qa_report_json
            FROM content_jobs
            WHERE batch_id = ?
              AND visual_qa_report_json IS NOT NULL
              AND background_image_path IS NOT NULL
            ORDER BY id ASC
            """,
            (batch_id,),
        ).fetchall()

    for row in rows:
        if _normalize_bg_key(row["background_image_path"]) != target_key:
            continue
        raw_report = row["visual_qa_report_json"]
        if not raw_report:
            continue
        try:
            parsed = json.loads(raw_report)
        except json.JSONDecodeError:
            continue
        if (
            isinstance(parsed, dict)
            and parsed.get("source") == REPORT_SOURCE_VISION
            and str(parsed.get("status") or "").upper() in ("PASS", "WARN", "FAIL")
        ):
            return int(row["id"]), parsed
    return None


def build_reused_vision_report(
    cached_report: dict[str, Any],
    pixel_report: dict[str, Any] | None = None,
    *,
    source_job_id: int,
) -> dict[str, Any]:
    """Kardeş işin Vision QA raporunu yerel piksel kontrolü sonucuyla birleştirerek kopyalar."""
    reused = dict(cached_report)
    reused["checked_at"] = _now_iso()
    reused["cached_from_job_id"] = source_job_id
    reused["reused_for_logo_only"] = True
    if isinstance(pixel_report, dict):
        reused["local_pixel_status"] = pixel_report.get("status")
        reused["local_pixel_metrics"] = dict(pixel_report.get("metrics") or {})
        pixel_issues = [
            item for item in (pixel_report.get("issues") or []) if isinstance(item, dict)
        ]
        if pixel_report.get("status") == "FAIL":
            existing_issues = [
                item for item in (reused.get("issues") or []) if isinstance(item, dict)
            ]
            seen_codes = {str(i.get("code") or "").upper() for i in existing_issues}
            for p_issue in pixel_issues:
                code = str(p_issue.get("code") or "").upper()
                if code and code not in seen_codes:
                    existing_issues.append(p_issue)
                    seen_codes.add(code)
            reused["issues"] = existing_issues
            reused["status"] = "FAIL"
    return reused


# ---------------------------------------------------------------------------
# Vision (isteğe bağlı) denetimi
# ---------------------------------------------------------------------------

VISION_PASS_SCORE = 8.0
VISION_WARN_SCORE = 6.0
_CRITICAL_VISION_RED_FLAGS: frozenset[str] = frozenset(
    {
        "TURKISH_TYPO_IN_IMAGE",
        "IN_SCENE_GIBBERISH_TEXT",
        "FORBIDDEN_PALETTE_LEAK",
        "MISSING_BACKGROUND",
        "EMPTY_AI_POSTER",
        "EMPTY_LOGO_BAND",
        "SUBJECT_OCCLUSION",
        "EDGE_OVERFLOW",
        "CORRUPT_IMAGE",
        "DEAD_CENTER_VOID",
        "BACKGROUND_VARIANT_MISMATCH",
        "BACKGROUND_MISMATCH",
    }
)


class VisualQAVisionError(Exception):
    """Vision denetimi başarısız oldu."""


def _vision_output_model() -> Any:
    from typing import Literal

    from pydantic import BaseModel, Field

    class VisionQAOutput(BaseModel):
        score_10: float = Field(ge=0, le=10)
        status: Literal["PASS", "WARN", "FAIL"]
        red_flags: list[str] = Field(default_factory=list)
        suggestions_tr: list[str] = Field(default_factory=list)

    return VisionQAOutput


def build_vision_response_schema() -> dict[str, Any]:
    """Gemini için `additional_properties` içermeyen temizlenmiş yanıt şeması."""
    from app.services.variation_agent import _sanitize_gemini_schema

    return _sanitize_gemini_schema(_vision_output_model().model_json_schema())


def load_rubric_summary(max_chars: int = 3500) -> str:
    try:
        return RUBRIC_PATH.read_text(encoding="utf-8")[:max_chars]
    except OSError:
        return "Kırmızı bayraklar: ölü orta boşluk, iskelet–zemin çelişkisi, logo/kurum kimliği eksikliği, kenar taşması."


def status_from_score(score: float, red_flags: list[str]) -> str:
    """Deterministik Vision QA karar kuralı: < 8.0 veya kritik kırmızı bayrak asla PASS olamaz."""
    norm_flags = {str(x).strip().upper() for x in (red_flags or []) if str(x).strip()}
    if norm_flags & _CRITICAL_VISION_RED_FLAGS:
        return "FAIL"
    if score < VISION_WARN_SCORE:
        return "FAIL"
    if score < VISION_PASS_SCORE or norm_flags:
        return "WARN"
    return "PASS"


def _vision_report(parsed: dict[str, Any]) -> dict[str, Any]:
    score = float(parsed.get("score_10", 0))
    flags = [str(x).strip() for x in parsed.get("red_flags") or [] if str(x).strip()]
    suggestions = [str(x) for x in parsed.get("suggestions_tr") or []]
    # Modelin serbest status metnine güvenme; her zaman deterministik skor/bayrak kuralıyla hesapla
    status = status_from_score(score, flags)
    issues = []
    for flag in flags:
        normalized = flag.upper()
        label_tr = QA_ISSUE_LABELS_TR.get(normalized, "")
        issues.append(
            {
                "code": normalized,
                "severity": "FAIL" if status == "FAIL" else "WARN",
                "message": label_tr or flag,
                "message_tr": label_tr,
                "suggestion_tr": _ISSUE_SUGGESTIONS_TR.get(normalized, ""),
            }
        )
    return build_report(
        status,
        issues,
        {"score_10": score},
        source=REPORT_SOURCE_VISION,
        score_10=score,
        red_flags=flags,
        suggestions_tr=suggestions,
    )


def run_vision_check(
    image_path: Path | str | None,
    design_variant: str | None,
    *,
    agency_mode: str | None = None,
    expected_headline: str | None = None,
    settings: Any | None = None,
    client: Any | None = None,
) -> dict[str, Any]:
    """Vision denetimi: `mock` sağlayıcıda deterministik, `gemini` modunda google-genai ile."""
    from app.config import get_settings

    active = settings or get_settings()
    if active.llm_provider == "mock":
        return _vision_report(
            {
                "score_10": 8.5,
                "status": "PASS",
                "red_flags": [],
                "suggestions_tr": [
                    "Mock Vision: kompozisyon dengeli görünüyor; gerçek denetim için Gemini sağlayıcısını etkinleştirin."
                ],
            }
        )
    if active.llm_provider != "gemini":
        raise VisualQAVisionError(
            "AI Vision denetimi yalnızca 'gemini' veya 'mock' sağlayıcısında desteklenir."
        )

    path = Path(str(image_path or ""))
    if not path.is_file():
        raise VisualQAVisionError("Denetlenecek görsel dosyası bulunamadı.")

    from google.genai import types

    from app.services.google_ai_service import _sanitize_error_message, create_genai_client

    if agency_mode == "ai_full_art":
        prompt = (
            "Aşağıdaki 1080x1350 'Komple AI Ajans Afişi' (ai_full_art) çıktısını Türkçe kalite, "
            "yazım doğruluğu ve marka DNA disiplini açısından denetle.\n"
            f"Beklenen ana başlık (varsa): {expected_headline or '-'}\n"
            "Özellikle kontrol et:\n"
            "1) Görselin içindeki gömülü Türkçe kelimelerde imla, bozuk karakter veya eksik noktalama/harf "
            "(Ç, Ğ, İ, Ö, Ş, Ü) varsa red_flags içine 'TURKISH_TYPO_IN_IMAGE' ekle.\n"
            "2) En alt %16 kurumsal logo/iletişim bandı görselin ana tipografisini veya ana öznesini kesiyorsa "
            "red_flags içine 'EDGE_OVERFLOW' veya 'SUBJECT_OCCLUSION' ekle.\n"
            "3) Alt logo ve kurum türü (KURS) okunaksızsa 'EMPTY_LOGO_BAND' ekle.\n"
            "4) Görselin sahnesindeki açık defter, kitap, kağıt, tablet veya yazı tahtası üzerinde okunaksız, "
            "anlamsız veya bozuk AI harfleri (gibberish) varsa red_flags içine 'IN_SCENE_GIBBERISH_TEXT' ekle.\n"
            "5) Final VIP marka paleti (elektrik kraliyet mavisi #001CA8, temiz beyaz, bayrak kırmızısı #E30613, "
            "canlı sarı #FFDE00) yerine baskın terrakota, kiremit turuncusu, şampanya altını, çamurlu kahve veya "
            "bej sızıntısı varsa red_flags içine 'FORBIDDEN_PALETTE_LEAK' ekle.\n"
            "6) DEAD_CENTER_VOID kuralını bu serbest sanat afişinde uygulama.\n"
            "score_10 (0-10), status (PASS/WARN/FAIL), red_flags ve suggestions_tr döndür."
        )
    else:
        prompt = (
            "Aşağıdaki 1080x1350 afişi Türkçe rubriğe göre denetle. "
            f"designVariant: {design_variant or 'bilinmiyor'}.\n\nRUBRİK ÖZETİ:\n{load_rubric_summary()}\n\n"
            "score_10 (0-10), status (PASS/WARN/FAIL), red_flags (kod listesi: DEAD_CENTER_VOID, "
            "EMPTY_LOGO_BAND, EDGE_OVERFLOW, BACKGROUND_VARIANT_MISMATCH, SUBJECT_OCCLUSION vb.) ve suggestions_tr (Türkçe öneriler) döndür."
        )
    from app.config import DEFAULT_GEMINI_TEXT_MODEL

    api_key = active.gemini_api_key.get_secret_value().strip()
    try:
        active_client = client or create_genai_client(active)
        response = active_client.models.generate_content(
            model=(active.gemini_text_model or DEFAULT_GEMINI_TEXT_MODEL).strip(),
            contents=[
                types.Part.from_bytes(data=path.read_bytes(), mime_type="image/jpeg"),
                prompt,
            ],
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                response_schema=build_vision_response_schema(),
                temperature=0.2,
            ),
        )
    except Exception as exc:  # noqa: BLE001 - sağlayıcı hataları tek tipe indirgenir
        raise VisualQAVisionError(
            f"Gemini Vision denetimi başarısız: {_sanitize_error_message(exc, api_key)}"
        ) from exc

    raw_text = getattr(response, "text", None)
    if not isinstance(raw_text, str) or not raw_text.strip():
        raise VisualQAVisionError("Gemini Vision yanıtında JSON bulunamadı.")
    try:
        parsed = json.loads(raw_text)
        model = _vision_output_model().model_validate(parsed)
    except Exception as exc:  # noqa: BLE001
        raise VisualQAVisionError(f"Gemini Vision yanıtı şemaya uymuyor: {exc}") from exc
    return _vision_report(model.model_dump())


# ---------------------------------------------------------------------------
# Deterministik ($0) otomatik görsel QA onarımı
# ---------------------------------------------------------------------------


def _extract_report_issue_codes(raw_report_json: str | None) -> set[str]:
    if not raw_report_json:
        return set()
    try:
        parsed = json.loads(raw_report_json)
    except json.JSONDecodeError:
        return set()
    if not isinstance(parsed, dict):
        return set()
    codes: set[str] = set()
    for item in parsed.get("issues") or []:
        if isinstance(item, dict):
            code = str(item.get("code") or "").strip().upper()
            if code:
                codes.add(code)
    for flag in parsed.get("red_flags") or []:
        cleaned = str(flag or "").strip().upper()
        if cleaned:
            codes.add(cleaned)
    return codes


def apply_deterministic_auto_fix(
    conn: Any,
    job: Any,
    concept_code: str,
    *,
    backgrounds_dir: Path | None = None,
    current_year: int | None = None,
) -> tuple[dict[str, Any], dict[str, Any], str | None, str | None, list[str]]:
    """Geçmiş yıl, iskelet-zemin uyumu ve logo kontrastını $0 maliyetle deterministik onarır."""
    from app.services import background_pool

    year = current_year if current_year is not None else datetime.now().year
    fixed_actions_tr: list[str] = []

    # 1. Geçmiş yıl onarımı (headline, exam_date, caption_hook, caption_body, badge_text)
    updated_text_fields: dict[str, Any] = dict(job.text_fields or {})
    updated_year_fields: list[str] = []

    def _replace_outdated_year(match: re.Match[str]) -> str:
        found = int(match.group(1))
        return str(year) if found < year else match.group(1)

    for field_name in AUTO_FIX_YEAR_FIELDS:
        raw_val = updated_text_fields.get(field_name)
        if not isinstance(raw_val, str) or not raw_val:
            continue
        replaced = _YEAR_RE.sub(_replace_outdated_year, raw_val)
        if replaced != raw_val:
            updated_text_fields[field_name] = replaced
            updated_year_fields.append(field_name)

    updated_generated_props: dict[str, Any] = dict(job.generated_props or {})
    if updated_year_fields:
        fixed_actions_tr.append(
            f"Metin alanlarındaki geçmiş yıl {year} olarak güncellendi ({', '.join(updated_year_fields)})."
        )
        if isinstance(updated_generated_props.get("text_fields"), dict):
            merged_prop_texts = dict(updated_generated_props["text_fields"])
            for field_name in updated_year_fields:
                merged_prop_texts[field_name] = updated_text_fields[field_name]
            updated_generated_props["text_fields"] = merged_prop_texts

    # 2. İskelet–zemin senkronu
    overrides: dict[str, Any] = {}
    if isinstance(job.layout_overrides_json, str) and job.layout_overrides_json.strip():
        try:
            loaded = json.loads(job.layout_overrides_json)
            if isinstance(loaded, dict):
                overrides = dict(loaded)
        except json.JSONDecodeError:
            overrides = {}

    overrides_changed = False
    design_variant_raw = overrides.get("designVariant")
    design_variant = (
        str(design_variant_raw).strip()
        if isinstance(design_variant_raw, str) and str(design_variant_raw).strip() in VALID_DESIGN_VARIANTS
        else None
    )
    new_bg_path: str | None = (
        job.background_image_path.strip()
        if isinstance(job.background_image_path, str) and job.background_image_path.strip()
        else None
    )

    issue_codes = _extract_report_issue_codes(job.visual_qa_report_json)
    bg_incompatible = bool(
        new_bg_path
        and design_variant is not None
        and not background_pool.is_background_compatible_with_variant(new_bg_path, design_variant)  # type: ignore[arg-type]
    )
    has_bg_or_void_issue = bool(
        issue_codes & {"DEAD_CENTER_VOID", "BACKGROUND_MISMATCH", "BACKGROUND_VARIANT_MISMATCH"}
    )

    if bg_incompatible or has_bg_or_void_issue:
        current_preset = background_pool.parse_background_preset(new_bg_path)
        target_variant = (
            design_variant
            or (current_preset["designVariant"] if current_preset is not None else "top_hero")
        )
        picked = background_pool.pick_next_background(
            conn,
            concept_code,
            job_id=job.id,
            backgrounds_dir=backgrounds_dir,
            design_variant=target_variant,  # type: ignore[arg-type]
        )
        if picked is not None:
            new_bg_path = str(picked)
            picked_preset = background_pool.parse_background_preset(picked)
            overrides["version"] = 1
            if picked_preset is not None:
                overrides["designVariant"] = picked_preset["designVariant"]
                overrides["themeVariant"] = picked_preset["themeVariant"]
                overrides["logoTone"] = picked_preset["logoTone"]
                overrides["overlayMode"] = overrides.get("overlayMode") or "clean"
            else:
                overrides["designVariant"] = target_variant
            overrides_changed = True
            fixed_actions_tr.append(
                f"Seçili iskelet ({overrides.get('designVariant', target_variant)}) ile uyumlu yeni arka plan seçildi: {picked.name}."
            )
        elif current_preset is not None and current_preset["designVariant"] != design_variant:
            overrides["version"] = 1
            overrides["designVariant"] = current_preset["designVariant"]
            overrides["themeVariant"] = current_preset["themeVariant"]
            overrides["logoTone"] = current_preset["logoTone"]
            overrides["overlayMode"] = overrides.get("overlayMode") or "clean"
            overrides_changed = True
            fixed_actions_tr.append(
                f"Havuzda uyumlu görsel bulunamadığı için iskelet mevcut zemine göre '{current_preset['designVariant']}' olarak güncellendi."
            )

    # 3. Logo kontrastı senkronu
    theme_variant = overrides.get("themeVariant")
    if theme_variant == "navy" and overrides.get("logoTone") != "light":
        overrides["version"] = 1
        overrides["logoTone"] = "light"
        overrides_changed = True
        fixed_actions_tr.append(
            "Koyu (navy) tema için logo tonu açık (light) olarak senkronlandı."
        )
    elif theme_variant in ("light", "yellow") and overrides.get("logoTone") != "dark":
        overrides["version"] = 1
        overrides["logoTone"] = "dark"
        overrides_changed = True
        fixed_actions_tr.append(
            f"Açık ({theme_variant}) tema için logo tonu koyu (dark) olarak senkronlandı."
        )

    updated_overrides_json = (
        json.dumps(overrides, ensure_ascii=False)
        if overrides_changed
        else job.layout_overrides_json
    )

    return (
        updated_text_fields,
        updated_generated_props,
        new_bg_path,
        updated_overrides_json,
        fixed_actions_tr,
    )
