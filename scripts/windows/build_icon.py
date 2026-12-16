"""Pillow kullanarak yerel favicon.svg tasarımından çoklu boyutlu studio.ico üretir."""

from __future__ import annotations

import argparse
import re
import xml.etree.ElementTree as ET
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

BASE_DIR = Path(__file__).resolve().parents[2]
DEFAULT_SVG_PATH = BASE_DIR / "app" / "web" / "static" / "img" / "favicon.svg"
DEFAULT_ICO_PATH = BASE_DIR / "app" / "web" / "static" / "img" / "studio.ico"
ICO_SIZES = [(16, 16), (32, 32), (48, 48), (256, 256)]

_HEX_COLOR_RE = re.compile(r"^#(?:[0-9a-fA-F]{6}|[0-9a-fA-F]{3})$")


def _parse_hex_color(value: str | None, fallback: str) -> str:
    raw = (value or "").strip()
    if _HEX_COLOR_RE.match(raw):
        return raw
    return fallback


def _extract_svg_theme(svg_path: Path | None) -> tuple[str, str, str]:
    bg_color = "#09090b"
    fg_color = "#fafafa"
    label = "İS"
    if svg_path is None or not svg_path.is_file():
        return bg_color, fg_color, label

    try:
        tree = ET.parse(svg_path)
        root = tree.getroot()
        for elem in root.iter():
            tag = elem.tag.split("}")[-1].lower()
            if tag == "rect":
                fill = elem.attrib.get("fill", "")
                if fill and fill.lower() != "none":
                    bg_color = _parse_hex_color(fill, bg_color)
                    break
        for elem in root.iter():
            tag = elem.tag.split("}")[-1].lower()
            if tag == "text":
                fg_color = _parse_hex_color(elem.attrib.get("fill"), fg_color)
                text_val = "".join(elem.itertext()).strip()
                if text_val:
                    label = text_val
                break
    except (ET.ParseError, OSError):
        pass

    return bg_color, fg_color, label


def _load_bold_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    font_candidates = (
        Path(r"C:\Windows\Fonts\segoeuib.ttf"),
        Path(r"C:\Windows\Fonts\arialbd.ttf"),
        Path(r"C:\Windows\Fonts\segoeui.ttf"),
        Path(r"C:\Windows\Fonts\arial.ttf"),
    )
    for candidate in font_candidates:
        if candidate.is_file():
            try:
                return ImageFont.truetype(str(candidate), size=size)
            except OSError:
                continue
    return ImageFont.load_default()


def build_studio_icon(
    output_path: Path | None = None,
    svg_path: Path | None = None,
) -> Path:
    """Çoklu boyutlu (16, 32, 48, 256) monokrom studio.ico dosyasını oluşturur."""
    target_path = Path(output_path) if output_path is not None else DEFAULT_ICO_PATH
    source_svg = Path(svg_path) if svg_path is not None else DEFAULT_SVG_PATH
    bg_color, fg_color, label = _extract_svg_theme(source_svg)

    canvas_size = 512
    image = Image.new("RGBA", (canvas_size, canvas_size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)

    radius = int(canvas_size * (14 / 64))
    draw.rounded_rectangle(
        [(0, 0), (canvas_size - 1, canvas_size - 1)],
        radius=radius,
        fill=bg_color,
    )

    inset = 16
    draw.rounded_rectangle(
        [(inset, inset), (canvas_size - 1 - inset, canvas_size - 1 - inset)],
        radius=max(16, radius - inset),
        outline=(250, 250, 250, 41),
        width=14,
    )

    font = _load_bold_font(size=228)
    bbox = draw.textbbox((0, 0), label, font=font)
    text_w = bbox[2] - bbox[0]
    text_h = bbox[3] - bbox[1]
    text_x = (canvas_size - text_w) / 2 - bbox[0]
    text_y = (canvas_size - text_h) / 2 - bbox[1]
    draw.text((text_x, text_y), label, font=font, fill=fg_color)

    master = image.resize((256, 256), Image.Resampling.LANCZOS)
    target_path.parent.mkdir(parents=True, exist_ok=True)
    master.save(target_path, format="ICO", sizes=ICO_SIZES)
    return target_path


def main() -> int:
    parser = argparse.ArgumentParser(
        description="app/web/static/img/studio.ico simgesini üretir."
    )
    parser.add_argument("--output", type=Path, default=DEFAULT_ICO_PATH)
    parser.add_argument("--svg", type=Path, default=DEFAULT_SVG_PATH)
    args = parser.parse_args()

    result = build_studio_icon(output_path=args.output, svg_path=args.svg)
    print(f"Simge oluşturuldu: {result}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
