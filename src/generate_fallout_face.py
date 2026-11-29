# SPDX-License-Identifier: AGPL-3.0-or-later
"""Generate a Fallout/Pip-Boy themed watchface .bin.

Creates original art programmatically (no vendor assets) and assembles
the watchface .bin using the watchface_bin builder.

Usage:
    uv run python src/generate_fallout_face.py [OUTPUT]
"""

from __future__ import annotations

import struct
import sys

try:
    from PIL import Image, ImageDraw, ImageFont
except ImportError:
    print("Pillow required; install with: pip install Pillow", file=sys.stderr)
    sys.exit(1)

from watchface_bin import FORMAT_RGB565

DISPLAY_W, DISPLAY_H = 320, 385
# Colour constants are RGB888 tuples: PIL draws on an RGB canvas, and the pixels
# are converted to RGB565 only when the image payload is built.
COLOR_BLACK = (0, 0, 0)
COLOR_DARK_GREEN = (0, 72, 0)
COLOR_GREEN = (0, 255, 0)
COLOR_BRIGHT_GREEN = (0, 255, 128)
COLOR_AMBER = (255, 176, 0)


def rgb565(r: int, g: int, b: int) -> int:
    """Convert RGB888 to RGB565."""
    return ((r >> 3) << 11) | ((g >> 2) << 5) | (b >> 3)


def make_image(w: int, h: int, fill: tuple[int, int, int] = COLOR_BLACK) -> Image.Image:
    """Create an RGB PIL Image with a solid fill."""
    return Image.new("RGB", (w, h), fill)


def image_to_rgb565(img: Image.Image) -> bytes:
    """Convert a PIL Image to RGB565 bytes."""
    pixels = img.load()
    result = bytearray()
    for y in range(img.height):
        for x in range(img.width):
            r, g, b = pixels[x, y]
            # Clamp to valid range
            r = min(r, 255)
            g = min(g, 255)
            b = min(b, 255)
            # Convert RGB888 to RGB565
            val = ((r >> 3) << 11) | ((g >> 2) << 5) | (b >> 3)
            result += struct.pack("<H", val)
    return bytes(result)


def draw_scanlines(img: Image.Image, spacing: int = 4, alpha: int = 30) -> None:
    """Draw scanline overlay on an RGB565 image."""
    pixels = img.load()
    for y in range(img.height):
        if y % spacing == 0:
            for x in range(img.width):
                r, g, b = pixels[x, y]
                pixels[x, y] = (
                    max(0, r - alpha),
                    max(0, g - alpha),
                    max(0, b - alpha),
                )


def draw_text_centered(
    img: Image.Image,
    text: str,
    x: int,
    y: int,
    font: ImageFont.FreeTypeFont | None = None,
    color: int = COLOR_GREEN,
) -> None:
    """Draw text centered at (x, y)."""
    draw = ImageDraw.Draw(img)
    bbox = draw.textbbox((0, 0), text, font=font)
    tw = bbox[2] - bbox[0]
    th = bbox[3] - bbox[1]
    draw.text((x - tw // 2, y - th // 2), text, font=font, fill=color)


def generate_background() -> bytes:
    """Generate the dark CRT background."""
    img = make_image(DISPLAY_W, DISPLAY_H, COLOR_BLACK)
    draw_scanlines(img, spacing=3, alpha=20)
    return image_to_rgb565(img)


def generate_border() -> bytes:
    """Generate a subtle border frame."""
    img = make_image(DISPLAY_W, DISPLAY_H, COLOR_BLACK)
    draw = ImageDraw.Draw(img)
    # Outer border
    draw.rectangle([2, 2, DISPLAY_W - 3, DISPLAY_H - 3], outline=COLOR_DARK_GREEN, width=2)
    # Inner subtle border
    draw.rectangle([4, 4, DISPLAY_W - 5, DISPLAY_H - 5], outline=COLOR_DARK_GREEN, width=1)
    return image_to_rgb565(img)


def generate_header_text() -> bytes:
    """Generate the VAULT-TEC style header."""
    img = make_image(DISPLAY_W, 50, COLOR_BLACK)
    draw = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 28)
    except OSError:
        font = ImageFont.load_default()
    draw.text((10, 10), "VAULT-TEC", fill=COLOR_BRIGHT_GREEN, font=font)
    draw.text((10, 38), "SYSTEMS", fill=COLOR_DARK_GREEN, font=font)
    return image_to_rgb565(img)


def generate_time_digits(time_str: str = "12:34") -> bytes:
    """Generate large time display."""
    img = make_image(DISPLAY_W, 120, COLOR_BLACK)
    ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 72)
    except OSError:
        font = ImageFont.load_default()
    draw_text_centered(img, time_str, DISPLAY_W // 2, 60, font=font, color=COLOR_GREEN)
    return image_to_rgb565(img)


def generate_date_text(date_str: str = "2026.11.29") -> bytes:
    """Generate date display under time."""
    img = make_image(DISPLAY_W, 40, COLOR_BLACK)
    ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 24)
    except OSError:
        font = ImageFont.load_default()
    draw_text_centered(img, date_str, DISPLAY_W // 2, 20, font=font, color=COLOR_DARK_GREEN)
    return image_to_rgb565(img)


def generate_status_row() -> bytes:
    """Generate status row with battery icon, heart icon, steps."""
    img = make_image(DISPLAY_W, 40, COLOR_BLACK)
    draw = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 18)
    except OSError:
        font = ImageFont.load_default()

    # Battery icon (left)
    draw.rectangle([10, 8, 30, 28], outline=COLOR_GREEN, width=2)
    draw.rectangle([32, 14, 36, 22], fill=COLOR_GREEN)
    draw.text((42, 10), "85%", fill=COLOR_GREEN, font=font)

    # Heart icon (center)
    draw.text((140, 8), "♥", fill=COLOR_GREEN, font=font)
    draw.text((160, 10), "72", fill=COLOR_GREEN, font=font)

    # Steps icon (right)
    draw.text((240, 8), "👟", fill=COLOR_GREEN, font=font)
    draw.text((260, 10), "8432", fill=COLOR_GREEN, font=font)

    return image_to_rgb565(img)


def generate_rads_bar() -> bytes:
    """Generate the RADS/HP bar at bottom."""
    img = make_image(DISPLAY_W, 60, COLOR_BLACK)
    draw = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 20)
    except OSError:
        font = ImageFont.load_default()

    # Bar background
    draw.rectangle([20, 10, DISPLAY_W - 20, 40], outline=COLOR_DARK_GREEN, width=2)
    # Fill (80% full)
    fill_w = int((DISPLAY_W - 40) * 0.8)
    draw.rectangle([22, 12, 22 + fill_w - 2, 38], fill=COLOR_GREEN)
    # Label
    draw.text((20, 42), "RADS: 80%", fill=COLOR_GREEN, font=font)
    return image_to_rgb565(img)


def generate_flat_image(time_str: str = "12:34", date_str: str = "2026.11.29") -> bytes:
    """Flatten the whole design into one 320x385 RGB565 image."""
    img = make_image(DISPLAY_W, DISPLAY_H, COLOR_BLACK)
    draw_scanlines(img, spacing=3, alpha=20)
    draw = ImageDraw.Draw(img)
    draw.rectangle([2, 2, DISPLAY_W - 3, DISPLAY_H - 3], outline=COLOR_DARK_GREEN, width=2)

    try:
        big = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 72)
        mid = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 24)
        small = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 18)
    except OSError:
        big = mid = small = ImageFont.load_default()

    draw.text((10, 10), "VAULT-TEC", fill=COLOR_BRIGHT_GREEN, font=mid)
    draw_text_centered(img, time_str, DISPLAY_W // 2, 150, font=big, color=COLOR_GREEN)
    draw_text_centered(img, date_str, DISPLAY_W // 2, 230, font=mid, color=COLOR_DARK_GREEN)

    # Status row
    draw.rectangle([10, 270, 30, 290], outline=COLOR_GREEN, width=2)
    draw.rectangle([32, 276, 36, 284], fill=COLOR_GREEN)
    draw.text((42, 272), "85%", fill=COLOR_GREEN, font=small)
    draw.text((140, 272), "HR 72", fill=COLOR_GREEN, font=small)
    draw.text((240, 272), "8432", fill=COLOR_GREEN, font=small)

    # RADS/HP bar
    draw.rectangle([20, 320, DISPLAY_W - 20, 350], outline=COLOR_DARK_GREEN, width=2)
    fill_w = int((DISPLAY_W - 40) * 0.8)
    draw.rectangle([22, 322, 22 + fill_w - 2, 348], fill=COLOR_GREEN)
    draw.text((20, 354), "RADS: 80%", fill=COLOR_GREEN, font=small)
    return image_to_rgb565(img)


def generate_fallout_face(
    face_id: str = "fallout_pipboy_001",
    name: str = "Pip-Boy",
    time_str: str = "12:34",
    date_str: str = "2026.11.29",
    flat: bool = False,
) -> bytes:
    """Generate the complete Fallout watchface .bin."""
    if flat:
        resources = [
            {
                "data": generate_flat_image(time_str, date_str),
                "width": DISPLAY_W,
                "height": DISPLAY_H,
                "format": FORMAT_RGB565,
            }
        ]
    else:
        # Generate all image resources as raw RGB565 pixels + their dimensions.
        resources = [
            {
                "data": generate_background(),
                "width": DISPLAY_W,
                "height": DISPLAY_H,
                "format": FORMAT_RGB565,
            },
            {
                "data": generate_border(),
                "width": DISPLAY_W,
                "height": DISPLAY_H,
                "format": FORMAT_RGB565,
            },
            {
                "data": generate_header_text(),
                "width": DISPLAY_W,
                "height": 50,
                "format": FORMAT_RGB565,
            },
            {
                "data": generate_time_digits(time_str),
                "width": DISPLAY_W,
                "height": 120,
                "format": FORMAT_RGB565,
            },
            {
                "data": generate_date_text(date_str),
                "width": DISPLAY_W,
                "height": 40,
                "format": FORMAT_RGB565,
            },
            {
                "data": generate_status_row(),
                "width": DISPLAY_W,
                "height": 40,
                "format": FORMAT_RGB565,
            },
            {
                "data": generate_rads_bar(),
                "width": DISPLAY_W,
                "height": 60,
                "format": FORMAT_RGB565,
            },
        ]

    # Build using watchface_bin
    from watchface_bin import build

    spec = {
        "face_id": face_id,
        "name": name,
        "flags": 0x00010000,
        "resources": resources,
    }
    return build(spec)


def main() -> None:
    p = __import__("argparse").ArgumentParser(
        description="Generate a Fallout/Pip-Boy themed watchface .bin."
    )
    p.add_argument("output", nargs="?", default="fallout_watchface.bin", help="Output .bin file")
    p.add_argument("--time", default="12:34", help="Time string to display")
    p.add_argument("--date", default="2026.11.29", help="Date string to display")
    p.add_argument("--id", default="fallout_pipboy_001", help="Watchface ID")
    p.add_argument("--name", default="Pip-Boy", help="Watchface name")
    p.add_argument("--flat", action="store_true", help="Emit one flattened image instead of layers")
    a = p.parse_args()

    data = generate_fallout_face(
        face_id=a.id,
        name=a.name,
        time_str=a.time,
        date_str=a.date,
        flat=a.flat,
    )

    with open(a.output, "wb") as f:
        f.write(data)

    print(f"Generated {len(data)} B -> {a.output}")

    # Validate
    from watchface_bin import WatchFaceInfo

    info = WatchFaceInfo.inspect_bytes(data)
    errors = WatchFaceInfo.validate_bytes(data)
    if errors:
        print("Validation errors:", file=sys.stderr)
        for e in errors:
            print(f"  - {e}", file=sys.stderr)
        sys.exit(1)
    else:
        print("Validation: OK")
        print(f"Resources: {info.resource_count}")
        for i, res in enumerate(info.resources):
            print(f"  [{i}] type=0x{res.type:02x} offset=0x{res.res_offset:x} size={res.res_size}")


if __name__ == "__main__":
    main()
