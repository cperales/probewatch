"""Generate the app icon: a 3x3 teal grid on black, matching the UI.

Our own asset, no vendor material. Run: python3 scripts/gen_icon.py
Writes src/common/logo.png (192x192, the size Vela expects).
"""

from pathlib import Path

from PIL import Image, ImageDraw

SIZE = 192
BG = (0, 0, 0, 255)
CELL = (51, 221, 170, 255)  # #33ddaa, the lit-cell colour


def main() -> None:
    img = Image.new("RGBA", (SIZE, SIZE), BG)
    draw = ImageDraw.Draw(img)
    margin, gap, radius = 24, 12, 8
    span = SIZE - 2 * margin
    cell = (span - 2 * gap) // 3
    for row in range(3):
        for col in range(3):
            x0 = margin + col * (cell + gap)
            y0 = margin + row * (cell + gap)
            draw.rounded_rectangle([x0, y0, x0 + cell, y0 + cell], radius=radius, fill=CELL)
    out = Path(__file__).resolve().parent.parent / "src" / "common" / "logo.png"
    img.save(out)
    print(f"wrote {out} ({SIZE}x{SIZE})")


if __name__ == "__main__":
    main()
