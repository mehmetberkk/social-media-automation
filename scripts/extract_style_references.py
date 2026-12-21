"""Gerçek ajans arşivi (raw_grids & single_posts) otomatik ızgara dilimleyici ve referans çıkarıcı.

Güvenlik: `data/assets/agency_archive/` altındaki kullanıcı dosyaları SADECE okunur;
asla silinmez veya üzerine yazılmaz.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import statistics
import sys
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from PIL import Image, ImageFilter, ImageStat, UnidentifiedImageError

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from app import config as app_config  # noqa: E402

VALID_IMAGE_EXTS: frozenset[str] = frozenset({".png", ".jpg", ".jpeg", ".webp"})
CATEGORIES: tuple[str, ...] = (
    "royal_blue_doodle",
    "white_notebook_collage",
    "red_yellow_announcement",
    "special_day",
)

CATEGORY_TO_PRESETS: dict[str, list[str]] = {
    "royal_blue_doodle": [
        "royal_blue_doodle",
        "conceptual_flatlay",
        "editorial_magazine",
        "minimal_3d",
        "cinematic_photo",
    ],
    "white_notebook_collage": [
        "white_notebook_collage",
        "paper_collage",
        "conceptual_flatlay",
    ],
    "red_yellow_announcement": [
        "red_yellow_campaign",
        "royal_blue_doodle",
    ],
    "special_day": [
        "special_day",
    ],
}

# Bilinen ham 6×3 Instagram profil ekran görüntülerinden yüksek grafik kaliteli tekil afiş haritası.
# Format: (source_filename_substring, row_0based, col_0based) -> (category, slug, label_tr)
# Yalnızca gerçek grafik tasarım afişleri seçilmiştir; bulanık sınıf içi fotoğraf, video/reels
# kapakları, Instagram arayüz ekran görüntüleri, yangın/trajedi görselleri ve tekrarlı satırlar dışlanır.
CURATED_ARCHIVE_TILES: dict[tuple[str, int, int], tuple[str, str, str]] = {
    # 174453
    ("174453", 0, 0): ("red_yellow_announcement", "bursluluk_red_blue", "Bursluluk Kırmızı Mavi Duyuru"),
    ("174453", 0, 3): ("red_yellow_announcement", "bursluluk_purple_banner", "Bursluluk Öğrenci Banner"),
    ("174453", 0, 4): ("special_day", "3_aralik_engelliler", "3 Aralık Dünya Engelliler Günü"),
    ("174453", 0, 5): ("royal_blue_doodle", "dogru_sistem_hedef", "Doğru Sistem Seni Hedefe Taşır"),
    ("174453", 1, 0): ("white_notebook_collage", "bursluluk_white_clean", "Bursluluk Beyaz Zemin Duyuru"),
    ("174453", 1, 1): ("royal_blue_doodle", "pusulan_elinde", "Pusulan Elinde Elektrik Mavi"),
    ("174453", 1, 4): ("special_day", "24_kasim_ogretmenler", "24 Kasım Öğretmenler Günü"),
    ("174453", 1, 5): ("red_yellow_announcement", "bursluluk_yellow_red", "Bursluluk Sarı Kırmızı Enerji"),
    ("174453", 2, 0): ("royal_blue_doodle", "denklemini_dogru_kur", "Denklemini Doğru Kur Doodle"),
    ("174453", 2, 3): ("royal_blue_doodle", "bilgiyi_kendi_diline_cevir", "Bilgiyi Kendi Diline Çevir"),
    ("174453", 2, 4): ("red_yellow_announcement", "bursluluk_white_hands", "Bursluluk Beyaz Kart Duyuru"),
    ("174453", 2, 5): ("royal_blue_doodle", "ezberleme_dogrusunu_kavra", "Ezberleme Doğrusunu Kavra Kolaj"),
    # 174509
    ("174509", 0, 1): ("red_yellow_announcement", "bursluluk_crimson", "Bursluluk Derin Kırmızı Duyuru"),
    ("174509", 1, 1): ("royal_blue_doodle", "sakin_bir_zihin_ister", "Sakin Bir Zihin İster Doodle"),
    ("174509", 1, 2): ("royal_blue_doodle", "meb_lgs_takvimi", "LGS Sınav Takvimi Mavi"),
    ("174509", 1, 3): ("red_yellow_announcement", "osym_sinav_takvimi", "ÖSYM Sınav Takvimi Sarı Kırmızı"),
    ("174509", 1, 5): ("royal_blue_doodle", "birebir_rehberlik", "Birebir Rehberlik Mavi"),
    ("174509", 2, 0): ("royal_blue_doodle", "neti_unut_eksigi_kapat", "Neti Unut Eksiği Kapat Doodle"),
    ("174509", 2, 1): ("royal_blue_doodle", "dogru_strateji_kolaj", "Doğru Strateji Kolaj"),
    ("174509", 2, 2): ("royal_blue_doodle", "zirve_tesaduf_degil", "Zirve Tesadüf Değil Kolaj"),
    ("174509", 2, 3): ("royal_blue_doodle", "kahve_davet_mavi", "Kahve Daveti Elektrik Mavi"),
    ("174509", 2, 5): ("royal_blue_doodle", "deneme_bitti_teshis", "Deneme Bitti Peki Ya Teşhis"),
    # 174521
    ("174521", 0, 2): ("royal_blue_doodle", "uzman_rehberlikle", "Uzman Rehberlikle Elektrik Mavi"),
    ("174521", 0, 3): ("royal_blue_doodle", "nereden_baslayacagini_bil", "Nereden Başlayacağını Bil Masa"),
    ("174521", 0, 5): ("royal_blue_doodle", "yolunu_sec_kapilar", "Yolunu Seç İki Kapı Konsept"),
    ("174521", 1, 1): ("white_notebook_collage", "kariyer_spiral_defter", "Kariyer Spiral Defter Kolaj"),
    ("174521", 1, 2): ("special_day", "26_eylul_turk_dil_bayrami", "26 Eylül Türk Dil Bayramı"),
    ("174521", 1, 3): ("white_notebook_collage", "hayallerine_bir_adim_kala", "Hayallerine Bir Adım Kala Defter"),
    ("174521", 1, 5): ("white_notebook_collage", "final_size_neler_sunuyor", "Final Size Neler Sunuyor Kolaj"),
    ("174521", 2, 1): ("red_yellow_announcement", "kayit_avantajlari_kacirmayin", "Kayıt Avantajlarını Kaçırmayın"),
    ("174521", 2, 2): ("white_notebook_collage", "zil_caldi_dersler_basliyor", "Zil Çaldı Dersler Başlıyor"),
    ("174521", 2, 5): ("white_notebook_collage", "final_dikey_harf_kolaj", "Final Dikey Harf Kolaj"),
    # 174535
    ("174535", 0, 2): ("royal_blue_doodle", "yanlis_secim_rehberlik", "Doğru Rehberlik Yırtık Kağıt Kolaj"),
    ("174535", 0, 4): ("special_day", "30_agustos_zafer_bayrami", "30 Ağustos Zafer Bayramı"),
    ("174535", 0, 5): ("white_notebook_collage", "zirveye_odaklan_merdiven", "Zirveye Odaklan Merdiven"),
    ("174535", 1, 1): ("white_notebook_collage", "hamle_satranc_kolaj", "Hamle Satranç Yırtık Kağıt"),
    ("174535", 1, 4): ("royal_blue_doodle", "yks_tercih_megafon", "YKS Tercih Sonuçları Megafon"),
    ("174535", 1, 5): ("white_notebook_collage", "ezberleyerek_degil_kavrayarak", "Ezberleyerek Değil Kavrayarak"),
    ("174535", 2, 0): ("white_notebook_collage", "birebir_takip_ok_doodle", "Birebir Takip Ok Doodle Beyaz"),
    ("174535", 2, 3): ("white_notebook_collage", "yks_tercih_son_gun_defter", "YKS Tercih Son Gün Defter"),
    ("174535", 2, 4): ("royal_blue_doodle", "ziller_calmadan_yerini_ayir", "Ziller Çalmadan Sarı Şerit"),
    ("174535", 2, 5): ("white_notebook_collage", "bugunun_cabasi_okcu", "Bugünün Çabası Okçu Hedef"),
    # 174548
    ("174548", 0, 1): ("white_notebook_collage", "lgs_tercih_megafon", "LGS Tercih Megafon Beyaz"),
    ("174548", 0, 2): ("white_notebook_collage", "yeni_donem_avantaj", "Yeni Dönemde Final Avantajı"),
    ("174548", 0, 5): ("white_notebook_collage", "yeni_donem_kayit_beyaz", "Yeni Dönem Kayıtlarımız Devam"),
    ("174548", 1, 1): ("white_notebook_collage", "yks_tercih_takvim_ikon", "YKS Tercih Takvim İkonlu"),
    ("174548", 1, 3): ("royal_blue_doodle", "finalde_46_yildir", "Finalde 46 Yıldır Mavi Sarı"),
    ("174548", 1, 4): ("red_yellow_announcement", "yks_basari_tablomuz", "YKS Başarı Tablomuz Kırmızı"),
    ("174548", 2, 1): ("red_yellow_announcement", "lgs_gurur_tablosu", "LGS Gurur Tablosu Rozetli"),
    ("174548", 2, 2): ("red_yellow_announcement", "lgs_basari_gelenegi", "LGS Başarı Geleneği Kırmızı"),
    ("174548", 2, 4): ("white_notebook_collage", "basariya_giden_yolculuk", "Başarıya Giden Yolculuk Harita"),
    ("174548", 2, 5): ("white_notebook_collage", "lgs_tercih_basladi", "LGS Tercih Dönemi Başladı"),
    # 174614 (row 0 skipped as duplicate of 174548 row 2)
    ("174614", 1, 4): ("white_notebook_collage", "uzman_kadro_sari_vurgu", "Uzman Kadro Sarı Vurgu Defter"),
    ("174614", 1, 5): ("red_yellow_announcement", "kayitlarimiz_devam_ediyor", "Kayıtlarımız Devam Ediyor Kırmızı"),
    ("174614", 2, 3): ("white_notebook_collage", "msu_tercih_sonuclari", "MSÜ Tercih Sonuçları Açıklandı"),
    ("174614", 2, 4): ("white_notebook_collage", "tercih_yirtik_kagit_sari", "Tercih Yırtık Kağıt Kolaj"),
    # 174626
    ("174626", 0, 0): ("royal_blue_doodle", "lgs_geri_sayim_kronometre", "LGS Geri Sayım Kronometre"),
    ("174626", 0, 1): ("royal_blue_doodle", "birlikte_eksikleri_analiz", "Birlikte Eksiklerinizi Analiz"),
    ("174626", 0, 2): ("royal_blue_doodle", "hedefinle_arandaki_fark_yol", "Hedefinle Arandaki Fark Yol Doodle"),
    ("174626", 1, 1): ("royal_blue_doodle", "birebir_ogrenci_takip", "Birebir Öğrenci Takip Sistemi"),
    ("174626", 1, 2): ("royal_blue_doodle", "biz_neredeyiz_konum", "Biz Neredeyiz Sarı İğne"),
    ("174626", 1, 3): ("special_day", "1_mayis_emek_dayanisma", "1 Mayıs Emek ve Dayanışma Günü"),
    ("174626", 1, 5): ("royal_blue_doodle", "kayit_avantaj_hediye_kutusu", "Kayıt Avantaj Hediye Kutusu"),
    ("174626", 2, 3): ("special_day", "23_nisan_ulusal_egemenlik", "23 Nisan Ulusal Egemenlik Bayramı"),
    ("174626", 2, 4): ("red_yellow_announcement", "msu_tercih_son_gun", "MSÜ Tercihlerinde Son Gün"),
    ("174626", 2, 5): ("royal_blue_doodle", "potansiyelini_hareketle_kesfet", "Potansiyelini Hareketle Keşfet"),
}

CURATED_SINGLE_FILES: dict[str, tuple[str, str, str]] = {
    "211042": ("royal_blue_doodle", "calisma_masasi_iki_yolculuk", "Aynı Çalışma Masasında İki Yolculuk"),
}

TARGET_OUTPUT_SIZE = (480, 600)  # Exact 4:5 portrait ratio


def _slugify(raw: str) -> str:
    tr_map = str.maketrans("çÇğĞıİöÖşŞüÜ", "cCgGiIoOsSuU")
    text = raw.translate(tr_map)
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    text = re.sub(r"[^a-zA-Z0-9_]+", "_", text.lower())
    return re.sub(r"_+", "_", text).strip("_")[:48] or "ref"


def _dhash(img: Image.Image, hash_size: int = 8) -> int:
    small = img.convert("L").resize((hash_size + 1, hash_size), Image.Resampling.LANCZOS)
    px = list(small.get_flattened_data() if hasattr(small, "get_flattened_data") else small.getdata())
    bits = 0
    for r in range(hash_size):
        row_off = r * (hash_size + 1)
        for c in range(hash_size):
            bits = (bits << 1) | (1 if px[row_off + c] > px[row_off + c + 1] else 0)
    return bits


def _hamming(a: int, b: int) -> int:
    return bin(a ^ b).count("1")


def _dominant_palette_summary(img: Image.Image) -> dict[str, Any]:
    """Basit piksel analiziyle baskın marka rengi oranlarını çıkarır (NumPy'sız)."""
    sample = img.convert("RGB").resize((80, 100), Image.Resampling.BILINEAR)
    px = list(sample.get_flattened_data() if hasattr(sample, "get_flattened_data") else sample.getdata())
    total = len(px)
    blue = red = yellow = white = dark_neutral = warm_muted = 0
    for r, g, b in px:
        lum = 0.299 * r + 0.587 * g + 0.114 * b
        if b > 95 and b > r * 1.45 and b > g * 1.25:
            blue += 1
        elif r > 165 and g < 75 and b < 75:
            red += 1
        elif r > 195 and g > 165 and b < 95:
            yellow += 1
        elif lum > 220 and max(r, g, b) - min(r, g, b) < 28:
            white += 1
        elif lum < 55 and max(r, g, b) - min(r, g, b) < 25:
            dark_neutral += 1
        elif r > g + 18 and g > b + 15 and r < 225 and g > 70 and b > 40:
            warm_muted += 1

    ratios = {
        "royal_blue": round(blue / total, 3),
        "flag_red": round(red / total, 3),
        "vivid_yellow": round(yellow / total, 3),
        "clean_white": round(white / total, 3),
        "dark_neutral": round(dark_neutral / total, 3),
        "warm_muted": round(warm_muted / total, 3),
    }

    quant = sample.quantize(colors=4, method=Image.Quantize.MEDIANCUT)
    pal = quant.getpalette() or []
    counts = sorted(quant.getcolors() or [], reverse=True)
    hexes: list[str] = []
    for _cnt, idx in counts[:4]:
        base = idx * 3
        if base + 2 < len(pal):
            hexes.append(f"#{pal[base]:02X}{pal[base + 1]:02X}{pal[base + 2]:02X}")

    return {"ratios": ratios, "hexes": hexes}


def _classify_unmapped_tile(img: Image.Image) -> tuple[str | None, float]:
    """Haritada olmayan yeni arşiv görsellerini marka DNA'sına göre otomatik sınıflandırır."""
    gray = img.convert("L")
    edge_mean = float(ImageStat.Stat(gray.filter(ImageFilter.FIND_EDGES)).mean[0]) / 255.0
    luma_std = float(ImageStat.Stat(gray).stddev[0]) / 128.0
    dom = _dominant_palette_summary(img)["ratios"]

    # Çok karanlık, aşırı bulanık/düz veya yasaklı sıcak-bej/kahve baskın görselleri ele
    if dom["dark_neutral"] > 0.58 or edge_mean < 0.025 or luma_std < 0.16:
        return None, 0.0
    if dom["warm_muted"] > 0.34 and (dom["royal_blue"] + dom["flag_red"] + dom["vivid_yellow"]) < 0.16:
        return None, 0.0

    brand_score = dom["royal_blue"] * 1.4 + dom["flag_red"] * 1.5 + dom["vivid_yellow"] * 1.5 + dom["clean_white"] * 0.45
    if brand_score < 0.28:
        return None, brand_score

    if dom["royal_blue"] >= 0.22:
        return "royal_blue_doodle", brand_score
    if dom["flag_red"] >= 0.16 or dom["vivid_yellow"] >= 0.16:
        return "red_yellow_announcement", brand_score
    if dom["clean_white"] >= 0.34:
        return "white_notebook_collage", brand_score
    return "royal_blue_doodle", brand_score


def _group_contiguous(indices: list[int]) -> list[tuple[int, int]]:
    if not indices:
        return []
    groups: list[tuple[int, int]] = []
    start = prev = indices[0]
    for v in indices[1:]:
        if v == prev + 1:
            prev = v
        else:
            groups.append((start, prev))
            start = prev = v
    groups.append((start, prev))
    return groups


def _find_internal_separators(
    values: list[int],
    total_len: int,
    expected_count: int,
) -> list[int]:
    """Koyu ızgara ayraçlarını tespit eder; eksik ayraç varsa eşit aralıkla tamamlar."""
    edge_margin = max(8, int(total_len * 0.06))
    groups = [
        g for g in _group_contiguous(values)
        if g[0] > edge_margin and g[1] < (total_len - edge_margin)
    ]
    centers = [(a + b) // 2 for a, b in groups]

    # Beklenen aralık ≈ total_len / expected_count
    step = total_len / expected_count
    if len(centers) >= expected_count - 1:
        # En iyi eşit aralıklı (expected_count - 1) alt kümesini seç
        picked: list[int] = []
        for idx in range(1, expected_count):
            target = idx * step
            best = min(centers, key=lambda c: abs(c - target))
            if best not in picked and abs(best - target) < step * 0.35:
                picked.append(best)
        if len(picked) == expected_count - 1:
            return sorted(picked)

    # Ayraçların bir kısmı kaybolduysa tespit edilen adımı kullanarak tamamla
    if len(centers) >= 2:
        diffs = [b - a for a, b in zip(centers, centers[1:]) if step * 0.7 <= (b - a) <= step * 1.3]
        if diffs:
            est_step = statistics.median(diffs)
            # İlk tespit edilen ayracı en yakın 1..N-1 indeksine oturt
            best_anchor_k = min(
                range(1, expected_count),
                key=lambda k: abs(centers[0] - k * est_step),
            )
            origin = centers[0] - best_anchor_k * est_step
            return [
                int(round(max(1, min(total_len - 2, origin + k * est_step))))
                for k in range(1, expected_count)
            ]
    elif len(centers) == 1:
        est_step = step
        best_anchor_k = min(
            range(1, expected_count),
            key=lambda k: abs(centers[0] - k * est_step),
        )
        origin = centers[0] - best_anchor_k * est_step
        return [
            int(round(max(1, min(total_len - 2, origin + k * est_step))))
            for k in range(1, expected_count)
        ]

    return [int(round(idx * step)) for idx in range(1, expected_count)]


def _detect_grid_bounds(img: Image.Image, cols: int = 6, rows: int = 3) -> tuple[list[int], list[int]]:
    """6×3 Instagram profil ekran görüntüsünde sütun ve satır sınırlarını tespit eder."""
    rgb = img.convert("RGB")
    w, h = rgb.size
    px = rgb.load()

    # Dış koyu ekran görüntüsü çerçevesini belirle (sol/sağ kenar boşlukları)
    col_is_dark: list[bool] = []
    for x in range(w):
        samples = [px[x, y] for y in range(0, h, max(1, h // 120))]
        lums = [0.299 * r + 0.587 * g + 0.114 * b for r, g, b in samples]
        col_is_dark.append(max(lums) < 62 and statistics.mean(lums) < 38)

    left_edge = 0
    while left_edge < w // 6 and col_is_dark[left_edge]:
        left_edge += 1
    right_edge = w - 1
    while right_edge > (w * 5) // 6 and col_is_dark[right_edge]:
        right_edge -= 1
    active_w = max(1, right_edge - left_edge + 1)

    row_is_dark: list[bool] = []
    for y in range(h):
        samples = [px[x, y] for x in range(left_edge, right_edge + 1, max(1, active_w // 120))]
        lums = [0.299 * r + 0.587 * g + 0.114 * b for r, g, b in samples]
        row_is_dark.append(max(lums) < 62 and statistics.mean(lums) < 38)

    top_edge = 0
    while top_edge < h // 8 and row_is_dark[top_edge]:
        top_edge += 1
    bottom_edge = h - 1
    while bottom_edge > (h * 7) // 8 and row_is_dark[bottom_edge]:
        bottom_edge -= 1

    # Aktif alan içindeki koyu ayraç çizgilerini bul
    active_h = max(1, bottom_edge - top_edge + 1)
    inner_dark_cols = [x - left_edge for x in range(left_edge, right_edge + 1) if col_is_dark[x]]
    inner_dark_rows = [y - top_edge for y in range(top_edge, bottom_edge + 1) if row_is_dark[y]]

    # Üst/alt kaydırma taşma dilimlerini temizle: ilk/son ayraç dış kenara çok yakınsa onu başlangıç/bitiş say
    raw_v_seps = [left_edge + x for x in _find_internal_separators(inner_dark_cols, active_w, cols)]
    raw_h_seps = [top_edge + y for y in _find_internal_separators(inner_dark_rows, active_h, rows)]

    # İlk veya son satırda üstten küçük kaydırma şeridi (ör. 11px) veya alttan boşluk (ör. 23px) varsa
    # detect edilen ayraçların gerçek satır yüksekliğini baz alarak düzelt
    h_groups = [
        (a + b) // 2
        for a, b in _group_contiguous(inner_dark_rows)
        if 3 <= (top_edge + a) <= int(h * 0.08)
    ]
    effective_top = top_edge + h_groups[0] if h_groups else top_edge
    effective_bottom = bottom_edge + 1
    if len(raw_h_seps) >= 2:
        row_step = int(round(statistics.median([b - a for a, b in zip(raw_h_seps, raw_h_seps[1:])])))
        if row_step > 40:
            if (raw_h_seps[0] - effective_top) > int(row_step * 1.04):
                effective_top = max(0, raw_h_seps[0] - row_step)
            if (effective_bottom - raw_h_seps[-1]) > int(row_step * 1.04):
                effective_bottom = min(h, raw_h_seps[-1] + row_step)
        h_seps = [s for s in raw_h_seps if effective_top + 20 < s < effective_bottom - 20]
        if len(h_seps) == rows - 1:
            raw_h_seps = h_seps

    x_bounds = [left_edge, *raw_v_seps, right_edge + 1]
    y_bounds = [effective_top, *raw_h_seps, effective_bottom]
    return x_bounds, y_bounds


def _crop_to_4_5(img: Image.Image, target_size: tuple[int, int] | None = TARGET_OUTPUT_SIZE) -> Image.Image:
    """Görseli merkezden 4:5 (0.80) en-boy oranına temizce kırpar ve istenirse yeniden boyutlandırır."""
    w, h = img.size
    target_ratio = 4.0 / 5.0
    cur_ratio = w / h if h else target_ratio
    if abs(cur_ratio - target_ratio) > 0.01:
        if cur_ratio > target_ratio:
            new_w = max(1, int(round(h * target_ratio)))
            left = (w - new_w) // 2
            img = img.crop((left, 0, left + new_w, h))
        else:
            new_h = max(1, int(round(w / target_ratio)))
            top = (h - new_h) // 2
            img = img.crop((0, top, w, top + new_h))
    if target_size is not None:
        return img.resize(target_size, Image.Resampling.LANCZOS)
    return img


def slice_grid_image(
    image_path: Path | str,
    *,
    cols: int = 6,
    rows: int = 3,
    inner_crop_pct: float = 0.04,
    target_size: tuple[int, int] | None = TARGET_OUTPUT_SIZE,
) -> list[dict[str, Any]]:
    """6×3 Instagram profil ekran görüntüsünden %4–%5 iç kırpmalı tekil 4:5 kareler çıkarır."""
    path = Path(image_path)
    crop_ratio = max(0.0, min(0.15, float(inner_crop_pct)))
    tiles: list[dict[str, Any]] = []

    with Image.open(path) as raw_img:
        img = raw_img.convert("RGB")
        x_bounds, y_bounds = _detect_grid_bounds(img, cols=cols, rows=rows)
        for r in range(rows):
            y1, y2 = y_bounds[r], y_bounds[r + 1]
            cell_h = y2 - y1
            for c in range(cols):
                x1, x2 = x_bounds[c], x_bounds[c + 1]
                cell_w = x2 - x1
                if cell_w < 20 or cell_h < 20:
                    continue
                pad_x = max(1, int(round(cell_w * crop_ratio)))
                pad_y = max(1, int(round(cell_h * crop_ratio)))
                cx1 = min(x2 - 2, x1 + pad_x)
                cy1 = min(y2 - 2, y1 + pad_y)
                cx2 = max(cx1 + 1, x2 - pad_x)
                cy2 = max(cy1 + 1, y2 - pad_y)
                cropped = img.crop((cx1, cy1, cx2, cy2))
                tile_4_5 = _crop_to_4_5(cropped, target_size=target_size)
                tiles.append(
                    {
                        "row": r,
                        "col": c,
                        "bbox": [cx1, cy1, cx2, cy2],
                        "image": tile_4_5,
                    }
                )
    return tiles


def _is_grid_screenshot(img: Image.Image) -> bool:
    """Geniş ekran görüntüsü (6×3 ızgara) mı yoksa tekil afiş mi olduğunu belirler."""
    w, h = img.size
    if h <= 0:
        return False
    ratio = w / h
    return ratio >= 1.25 and w >= 800


def _match_curated_tile(filename: str, row: int, col: int) -> tuple[str, str, str] | None:
    for (token, r, c), meta in CURATED_ARCHIVE_TILES.items():
        if token in filename and r == row and c == col:
            return meta
    return None


def _match_curated_single(filename: str) -> tuple[str, str, str] | None:
    for token, meta in CURATED_SINGLE_FILES.items():
        if token in filename:
            return meta
    return None


def sync_agency_archive(
    *,
    archive_dir: Path | None = None,
    output_dir: Path | None = None,
    inner_crop_pct: float = 0.04,
    preserve_manual_uploads: bool = True,
    target_size: tuple[int, int] | None = TARGET_OUTPUT_SIZE,
) -> dict[str, Any]:
    """`data/assets/agency_archive/` altındaki tüm gerçek görsellerden tekil 4:5 referans havuzu üretir."""
    arch_root = Path(archive_dir) if archive_dir is not None else (app_config.DATA_DIR / "assets" / "agency_archive")
    out_root = Path(output_dir) if output_dir is not None else Path(app_config.STYLE_REFERENCES_DIR)
    out_root.mkdir(parents=True, exist_ok=True)

    raw_grids_dir = arch_root / "raw_grids"
    single_posts_dir = arch_root / "single_posts"

    grid_files: list[Path] = []
    single_files: list[Path] = []
    for folder, is_grid_folder in ((single_posts_dir, False), (raw_grids_dir, True)):
        if not folder.is_dir():
            continue
        for f in sorted(folder.iterdir()):
            if not f.is_file() or f.name.startswith(".") or f.suffix.lower() not in VALID_IMAGE_EXTS:
                continue
            try:
                with Image.open(f) as probe:
                    if _is_grid_screenshot(probe) and is_grid_folder:
                        grid_files.append(f)
                    elif _is_grid_screenshot(probe):
                        grid_files.append(f)
                    else:
                        single_files.append(f)
            except (UnidentifiedImageError, OSError, ValueError):
                continue

    # Eski otomatik arşiv çıktılarını yenile (kullanıcının elle yüklediği ref_*__ dosyalarına dokunma!)
    for existing in list(out_root.iterdir()):
        if not existing.is_file() or existing.name.startswith("."):
            continue
        if preserve_manual_uploads and re.match(r"^ref_[a-f0-9]{8,16}__", existing.name):
            continue
        if existing.name == "manifest.json":
            continue
        if existing.suffix.lower() in VALID_IMAGE_EXTS and any(
            existing.name.startswith(f"{cat}_") for cat in CATEGORIES
        ):
            existing.unlink(missing_ok=True)

    seen_hashes: list[int] = []
    extracted_entries: list[dict[str, Any]] = []
    used_filenames: set[str] = set()
    category_counts: dict[str, int] = {c: 0 for c in CATEGORIES}
    skipped_duplicates = 0
    skipped_low_quality = 0

    def _register_reference(
        tile_img: Image.Image,
        *,
        category: str,
        slug: str,
        label_tr: str,
        source_file: Path,
        source_cell: str,
        is_hero: bool = False,
    ) -> bool:
        nonlocal skipped_duplicates
        tile_hash = _dhash(tile_img)
        if any(_hamming(tile_hash, prev) <= 4 for prev in seen_hashes):
            skipped_duplicates += 1
            return False
        seen_hashes.append(tile_hash)

        safe_slug = _slugify(slug)
        base_name = f"{category}_{safe_slug}.jpg"
        counter = 2
        while base_name in used_filenames:
            base_name = f"{category}_{safe_slug}_{counter}.jpg"
            counter += 1
        used_filenames.add(base_name)

        dest_path = out_root / base_name
        tile_img.convert("RGB").save(dest_path, format="JPEG", quality=92, optimize=True)
        dom = _dominant_palette_summary(tile_img)
        ref_id = f"ref_{hashlib.sha1(base_name.encode('utf-8')).hexdigest()[:12]}"

        category_counts[category] = category_counts.get(category, 0) + 1
        extracted_entries.append(
            {
                "id": ref_id,
                "filename": base_name,
                "category": category,
                "label": label_tr,
                "source_file": source_file.name,
                "source_cell": source_cell,
                "width": tile_img.size[0],
                "height": tile_img.size[1],
                "aspect_ratio": round(tile_img.size[0] / tile_img.size[1], 3),
                "is_sliced_single": True,
                "is_hero": is_hero,
                "dominant_hexes": dom["hexes"],
                "color_ratios": dom["ratios"],
                "recommended_presets": CATEGORY_TO_PRESETS.get(category, ["royal_blue_doodle"]),
                "dhash": f"{tile_hash:016x}",
            }
        )
        return True

    # 1) Öncelik: yüksek çözünürlüklü tekil afişler (single_posts/ ve tekil raw_grids/ dosyaları)
    for sf in single_files:
        try:
            with Image.open(sf) as raw_img:
                img = raw_img.convert("RGB")
                # Tekil ekran görüntüsü alt kenarında küçük boşluk olabilir -> 1.5% hafif temizleme
                w, h = img.size
                if "Ekran" in sf.name:
                    pad_x = int(round(w * 0.01))
                    pad_y = int(round(h * 0.01))
                    img = img.crop((pad_x, pad_y, w - pad_x, h - pad_y))
                tile_4_5 = _crop_to_4_5(img, target_size=(640, 800) if w >= 600 else target_size)
        except (UnidentifiedImageError, OSError, ValueError):
            skipped_low_quality += 1
            continue

        curated = _match_curated_single(sf.name)
        if curated is not None:
            cat, slug, label = curated
            _register_reference(
                tile_4_5,
                category=cat,
                slug=slug,
                label_tr=label,
                source_file=sf,
                source_cell="single",
                is_hero=True,
            )
        else:
            cat, score = _classify_unmapped_tile(tile_4_5)
            if cat is None:
                skipped_low_quality += 1
                continue
            _register_reference(
                tile_4_5,
                category=cat,
                slug=_slugify(sf.stem),
                label_tr=sf.stem,
                source_file=sf,
                source_cell="single",
                is_hero=score >= 0.65,
            )

    # 2) 6×3 Instagram profil ızgara ekran görüntüleri
    for gf in grid_files:
        is_known_grid = any(tok in gf.name for (tok, _r, _c) in CURATED_ARCHIVE_TILES)
        tiles = slice_grid_image(
            gf,
            cols=6,
            rows=3,
            inner_crop_pct=inner_crop_pct,
            target_size=target_size,
        )
        for tile in tiles:
            r, c = tile["row"], tile["col"]
            tile_img: Image.Image = tile["image"]
            curated = _match_curated_tile(gf.name, r, c)
            if curated is not None:
                cat, slug, label = curated
                _register_reference(
                    tile_img,
                    category=cat,
                    slug=slug,
                    label_tr=label,
                    source_file=gf,
                    source_cell=f"r{r}c{c}",
                    is_hero=(slug in {"pusulan_elinde", "denklemini_dogru_kur", "bilgiyi_kendi_diline_cevir", "kariyer_spiral_defter", "yks_tercih_son_gun_defter", "23_nisan_ulusal_egemenlik"}),
                )
            elif is_known_grid:
                # Kürasyon yapılan ızgaralarda özellikle atlanan sınıf/video/yangın/tekrarlı kareleri ekleme
                skipped_low_quality += 1
                continue
            else:
                # Kullanıcı gelecekte yeni bir ızgara eklediğinde otomatik kalite filtresiyle çıkar
                cat, _score = _classify_unmapped_tile(tile_img)
                if cat is None:
                    skipped_low_quality += 1
                    continue
                _register_reference(
                    tile_img,
                    category=cat,
                    slug=f"auto_{_slugify(gf.stem)[-10:]}_{r}_{c}",
                    label_tr=f"Arşiv {cat.replace('_', ' ').title()} ({r+1},{c+1})",
                    source_file=gf,
                    source_cell=f"r{r}c{c}",
                    is_hero=False,
                )

    manifest_path = out_root / "manifest.json"
    manifest = {
        "version": "1.0.0",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source_archive": str(arch_root.name),
        "inner_crop_pct": inner_crop_pct,
        "total_references": len(extracted_entries),
        "category_counts": category_counts,
        "sources_scanned": {
            "grid_files": [p.name for p in grid_files],
            "single_files": [p.name for p in single_files],
        },
        "skipped_duplicates": skipped_duplicates,
        "skipped_low_quality": skipped_low_quality,
        "references": extracted_entries,
    }
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return manifest


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Gerçek ajans arşivindeki 6x3 ızgara ve tekil afişlerden temiz 4:5 stil referansları çıkarır."
    )
    parser.add_argument(
        "--archive-dir",
        type=Path,
        default=app_config.DATA_DIR / "assets" / "agency_archive",
        help="Ham ajans arşivi klasörü (yalnızca okunur).",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=app_config.STYLE_REFERENCES_DIR,
        help="Çıkarılan tekil stil referanslarının ve manifest.json dosyasının yazılacağı klasör.",
    )
    parser.add_argument(
        "--inner-crop-pct",
        type=float,
        default=0.04,
        help="Izgara karelerinden kenar/ikon temizleme için iç kırpma oranı (0.04-0.05 önerilir).",
    )
    args = parser.parse_args()

    manifest = sync_agency_archive(
        archive_dir=args.archive_dir,
        output_dir=args.output_dir,
        inner_crop_pct=args.inner_crop_pct,
    )
    print(
        json.dumps(
            {
                "ok": True,
                "total_references": manifest["total_references"],
                "category_counts": manifest["category_counts"],
                "skipped_duplicates": manifest["skipped_duplicates"],
                "skipped_low_quality": manifest["skipped_low_quality"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
