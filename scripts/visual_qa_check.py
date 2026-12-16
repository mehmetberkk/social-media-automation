"""Pillow tabanlı 1080x1350 afiş görsel kalite denetçisi (Visual QA CLI).

Analiz motoru `app/services/visual_qa_service.py` içindedir; bu betik yalnızca ince bir CLI sarmalayıcısıdır.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from app.services.visual_qa_service import (  # noqa: E402
    EXPECTED_HEIGHT,
    EXPECTED_WIDTH,
    evaluate_poster_image,
)

__all__ = ["EXPECTED_HEIGHT", "EXPECTED_WIDTH", "evaluate_poster_image", "main"]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="1080x1350 afiş JPG dosyaları için otomatik görsel kalite denetimi."
    )
    parser.add_argument("image_path", help="Denetlenecek afiş JPG/PNG dosya yolu.")
    parser.add_argument(
        "design_variant",
        help="Kullanılan designVariant (top_hero, split_left, center_stage, bottom_band).",
    )
    args = parser.parse_args(argv)

    result = evaluate_poster_image(Path(args.image_path), args.design_variant)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["status"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())