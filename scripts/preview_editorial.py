from __future__ import annotations

import json
import shutil
import struct
import subprocess
import zlib
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
BG_DIR = ROOT / "data" / "assets" / "backgrounds" / "editorial_card_post"
LOGO_DIR = ROOT / "data" / "assets" / "logos"
RENDERER_DIR = ROOT / "renderer"
PUBLIC_JOB_ASSETS = RENDERER_DIR / "public" / "_job_assets"
EXPORTS_DIR = ROOT / "exports"
OUTPUT_FILE = EXPORTS_DIR / "_preview_editorial.jpg"
PROPS_FILENAME = "_preview_editorial_props.json"
PROPS_FILE = RENDERER_DIR / PROPS_FILENAME

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def _is_real_png(path: Path) -> bool:
    if not path.is_file() or path.suffix.lower() != ".png":
        return False
    try:
        with path.open("rb") as fh:
            return fh.read(8) == PNG_SIGNATURE
    except OSError:
        return False


def _has_png_transparency(path: Path) -> bool:
    """PNG başlığı ve ilk tarama satırından şeffaflık (alpha < 255 / tRNS) olup olmadığını kontrol eder."""
    if not _is_real_png(path):
        return False
    try:
        data = path.read_bytes()
    except OSError:
        return False
    if len(data) < 33 or data[12:16] != b"IHDR":
        return False

    width, _height, bit_depth, color_type = struct.unpack(">IIBB", data[16:26])
    pos = 8
    idat = bytearray()
    has_trns = False
    while pos + 8 <= len(data):
        length, chunk_type = struct.unpack(">I4s", data[pos : pos + 8])
        chunk_start = pos + 8
        chunk_end = chunk_start + length
        if chunk_end > len(data):
            break
        if chunk_type == b"tRNS":
            has_trns = True
        elif chunk_type == b"IDAT":
            idat.extend(data[chunk_start:chunk_end])
        elif chunk_type == b"IEND":
            break
        pos = chunk_end + 4

    if has_trns:
        return True
    if color_type not in (4, 6) or bit_depth != 8 or not idat:
        return False

    channels = 4 if color_type == 6 else 2
    stride = 1 + width * channels
    try:
        raw = zlib.decompressobj().decompress(bytes(idat), stride)
    except zlib.error:
        return False
    if len(raw) < stride:
        return False

    filt = raw[0]
    row = bytearray(raw[1:stride])
    if filt == 1:
        for idx in range(channels, len(row)):
            row[idx] = (row[idx] + row[idx - channels]) & 0xFF
    alphas = row[channels - 1 :: channels]
    return bool(alphas) and min(alphas) < 255


def pick_first_real_png(directory: Path) -> Path | None:
    if not directory.is_dir():
        return None
    for candidate in sorted(directory.iterdir()):
        if _is_real_png(candidate):
            return candidate
    return None


def pick_transparent_final_logo(directory: Path) -> Path | None:
    if not directory.is_dir():
        return None
    pngs = [p for p in sorted(directory.iterdir()) if _is_real_png(p)]
    if not pngs:
        return None

    transparent_pngs = [p for p in pngs if _has_png_transparency(p)]
    final_transparent = [p for p in transparent_pngs if "final" in p.stem.lower()]
    if final_transparent:
        return final_transparent[0]
    if transparent_pngs:
        return transparent_pngs[0]

    final_any = [p for p in pngs if "final" in p.stem.lower()]
    return final_any[0] if final_any else pngs[0]


def main() -> None:
    PUBLIC_JOB_ASSETS.mkdir(parents=True, exist_ok=True)
    EXPORTS_DIR.mkdir(parents=True, exist_ok=True)

    bg_src = pick_first_real_png(BG_DIR)
    bg_dest: Path | None = None
    bg_rel = ""
    if bg_src is not None:
        bg_dest = PUBLIC_JOB_ASSETS / "preview_editorial_bg.png"
        shutil.copy2(bg_src, bg_dest)
        bg_rel = "_job_assets/preview_editorial_bg.png"
    else:
        print(f"UYARI: {BG_DIR} içinde gerçek PNG görseli bulunamadı; arka plansız devam ediliyor.")

    logo_src = pick_transparent_final_logo(LOGO_DIR)
    logo_dest: Path | None = None
    logo_rel = ""
    if logo_src is not None:
        logo_dest = PUBLIC_JOB_ASSETS / "preview_logo.png"
        shutil.copy2(logo_src, logo_dest)
        logo_rel = "_job_assets/preview_logo.png"
    else:
        print("UYARI: data/assets/logos/ içinde gerçek PNG logo bulunamadı; logosuz devam ediliyor.")

    shared_params: dict[str, Any] = {
        "card_mode": "motivation",
        "background_tone": "dark",
        "corporate_title": "final eğitim kurumları",
    }
    if bg_rel:
        shared_params["background_image"] = bg_rel
        shared_params["background_asset_path"] = bg_rel

    brand_props: dict[str, Any] = {
        "display_name": "natavega final vip kurs",
        "brand_tagline": "final eğitim kurumları",
        "primary_color": "#0026A8",
        "secondary_color": "#FFDE00",
    }
    if logo_rel:
        brand_props["logo_path"] = logo_rel
        brand_props["logo_dark_path"] = logo_rel
        brand_props["effective_logo_path"] = logo_rel

    props: dict[str, Any] = {
        "shared_params": shared_params,
        "text_fields": {
            "headline": "BİLGİYİ KENDİ DİLİNE ÇEVİR.",
            "subheadline": "",
            "body_or_quote": (
                "Anladıklarını not al, pratiğe dökerek test et, "
                "eksik kalan yerleri rehberlikle tamamla."
            ),
            "quote_author": "",
            "pill_tags": "NOT AL • PEKİŞTİR • ÇÖZÜMLE",
            "corporate_title": "final eğitim kurumları",
        },
        "brand_props": brand_props,
    }
    if bg_rel:
        props["background_image"] = bg_rel

    OUTPUT_FILE.unlink(missing_ok=True)

    npx_bin = shutil.which("npx")
    if not npx_bin:
        raise RuntimeError("Node.js 'npx' ikilisi PATH içinde bulunamadı.")

    PROPS_FILE.write_text(
        json.dumps(props, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    try:
        cmd = [
            npx_bin,
            "remotion",
            "still",
            "src/index.ts",
            "EditorialCardPost",
            "../exports/_preview_editorial.jpg",
            "--image-format=jpeg",
            f"--props={PROPS_FILENAME}",
        ]
        proc = subprocess.run(
            cmd,
            cwd=str(RENDERER_DIR),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    finally:
        PROPS_FILE.unlink(missing_ok=True)

    if proc.returncode != 0:
        raise RuntimeError(
            f"Remotion render başarısız (returncode={proc.returncode}):\n"
            f"STDERR:\n{proc.stderr}\nSTDOUT:\n{proc.stdout}"
        )

    if not OUTPUT_FILE.is_file() or OUTPUT_FILE.stat().st_size == 0:
        raise RuntimeError(f"Çıktı dosyası oluşturulamadı veya boş: {OUTPUT_FILE}")

    print("PROPS_JSON_START")
    print(json.dumps(props, ensure_ascii=False, indent=2))
    print("PROPS_JSON_END")
    print(f"BG_SRC={bg_src if bg_src is not None else 'NONE'}")
    print(f"BG_DEST={bg_dest if bg_dest is not None else 'NONE'}")
    print(f"LOGO_SRC={logo_src if logo_src is not None else 'NONE'}")
    print(f"LOGO_DEST={logo_dest if logo_dest is not None else 'NONE'}")
    print(f"REMOTION_EXIT_CODE={proc.returncode}")
    print(f"OUTPUT={OUTPUT_FILE}")


if __name__ == "__main__":
    main()
