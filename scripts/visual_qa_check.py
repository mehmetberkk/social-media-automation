"""Pillow tabanlı 1080x1350 afiş ve 1080x1920 (9:16) Reels görsel kalite denetçisi (Visual QA CLI).

Analiz motoru `app/services/visual_qa_service.py` içindedir; bu betik yalnızca ince bir CLI sarmalayıcısıdır.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from PIL import Image, UnidentifiedImageError

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from app.services.visual_qa_service import (  # noqa: E402
    EXPECTED_HEIGHT,
    EXPECTED_WIDTH,
    REELS_HEIGHT,
    REELS_WIDTH,
    evaluate_poster_image,
    evaluate_reels_frame,
)

__all__ = [
    "EXPECTED_HEIGHT",
    "EXPECTED_WIDTH",
    "REELS_HEIGHT",
    "REELS_WIDTH",
    "evaluate_poster_image",
    "evaluate_reels_frame",
    "main",
]


def _detect_format(image_path: Path) -> str:
    try:
        with Image.open(image_path) as img:
            w, h = img.size
            if (w, h) == (REELS_WIDTH, REELS_HEIGHT):
                return "reels"
    except (UnidentifiedImageError, OSError, ValueError):
        pass
    return "post"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="1080x1350 afiş ve 1080x1920 (9:16) Reels kareleri için otomatik görsel kalite denetimi."
    )
    parser.add_argument("image_path", help="Denetlenecek JPG/PNG dosya yolu.")
    parser.add_argument(
        "design_variant",
        nargs="?",
        default="",
        help="Kullanılan designVariant (post için: top_hero, split_left, center_stage, bottom_band; reels için opsiyonel sahne etiketi).",
    )
    parser.add_argument(
        "--format",
        choices=("auto", "post", "reels"),
        default="auto",
        help="Denetim formatı: auto (boyuta göre algılar), post (1080x1350), reels (1080x1920).",
    )
    args = parser.parse_args(argv)

    path = Path(args.image_path)
    target_format = args.format if args.format != "auto" else _detect_format(path)
    if target_format == "reels":
        result = evaluate_reels_frame(path, args.design_variant or "reels")
    else:
        variant = args.design_variant or "center_stage"
        result = evaluate_poster_image(path, variant)

    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["status"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
