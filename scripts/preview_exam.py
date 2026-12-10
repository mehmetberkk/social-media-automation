from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
BG_DIR = ROOT / "data" / "assets" / "backgrounds" / "exam_schedule_post"
LOGO_DIR = ROOT / "data" / "assets" / "logos"
RENDERER_DIR = ROOT / "renderer"
PUBLIC_JOB_ASSETS = RENDERER_DIR / "public" / "_job_assets"
EXPORTS_DIR = ROOT / "exports"
OUTPUT_FILE = EXPORTS_DIR / "_preview_exam.jpg"
PROPS_FILENAME = "_preview_props.json"
PROPS_FILE = RENDERER_DIR / PROPS_FILENAME


def pick_first_image(directory: Path, extensions: set[str]) -> Path | None:
    if not directory.is_dir():
        return None
    candidates = sorted(
        p
        for p in directory.iterdir()
        if p.is_file() and p.suffix.lower() in extensions
    )
    return candidates[0] if candidates else None


def main() -> None:
    PUBLIC_JOB_ASSETS.mkdir(parents=True, exist_ok=True)
    EXPORTS_DIR.mkdir(parents=True, exist_ok=True)

    bg_src = pick_first_image(BG_DIR, {".png", ".jpg", ".jpeg", ".webp"})
    bg_dest: Path | None = None
    bg_rel = ""
    if bg_src is not None:
        bg_dest = PUBLIC_JOB_ASSETS / "preview_bg.png"
        shutil.copy2(bg_src, bg_dest)
        bg_rel = "_job_assets/preview_bg.png"
    else:
        print(f"UYARI: {BG_DIR} içinde görsel bulunamadı; arka plansız devam ediliyor.")

    logo_src = pick_first_image(LOGO_DIR, {".png", ".jpg", ".jpeg"})
    logo_dest: Path | None = None
    logo_rel = ""
    if logo_src is not None:
        logo_dest = PUBLIC_JOB_ASSETS / "preview_logo.png"
        shutil.copy2(logo_src, logo_dest)
        logo_rel = "_job_assets/preview_logo.png"
    else:
        print("UYARI: data/assets/logos/ içinde PNG/JPG logo bulunamadı; logosuz devam ediliyor.")

    shared_params: dict[str, Any] = {
        "sections_json": [
            {
                "title": "2027 MSÜ",
                "rows": [
                    {"label": "Başvuru Tarihi", "date": "13 OCAK - 10 ŞUBAT 2027"},
                    {"label": "Sınav Tarihi", "date": "27 MART 2027"},
                ],
            },
            {
                "title": "2027 YKS",
                "rows": [
                    {"label": "Başvuru Tarihi", "date": "4 ŞUBAT - 2 MART 2027"},
                    {"label": "TYT Tarihi", "date": "19 HAZİRAN CUMARTESİ 2027"},
                    {"label": "AYT Tarihi", "date": "20 HAZİRAN PAZAR 2027"},
                ],
            },
            {
                "title": "YKS SONUÇ",
                "rows": [
                    {"label": "Sonuç Tarihi", "date": "27 TEMMUZ 2027"},
                ],
            },
        ],
        "corporate_title": "final eğitim kurumları",
    }
    if bg_rel:
        shared_params["background_image"] = bg_rel

    brand_props: dict[str, Any] = {
        "display_name": "natavega final vip kurs",
        "brand_tagline": "final eğitim kurumları",
        "primary_color": "#001266",
        "secondary_color": "#FFE600",
    }
    if logo_rel:
        brand_props["logo_path"] = logo_rel
        brand_props["logo_dark_path"] = logo_rel
        brand_props["effective_logo_path"] = logo_rel

    props: dict[str, Any] = {
        "shared_params": shared_params,
        "text_fields": {
            "headline": "ÖSYM'NİN 2027 SINAV TAKVİMİ",
            "footer_tagline": "Türkiye'nin eğitim markası final",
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
            "ExamSchedulePost",
            "../exports/_preview_exam.jpg",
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
