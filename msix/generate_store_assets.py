"""Generates the PNG tile assets MSIX/Store manifests require, reusing the
same waveform badge design as app_icon.ico (drawn fresh at each target size
for crisp edges rather than resizing the .ico).
"""
import os
import sys

from PIL import Image, ImageDraw

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

OUT_DIR = os.path.join(os.path.dirname(__file__), "PackageFiles", "Assets")
os.makedirs(OUT_DIR, exist_ok=True)


def make_badge(size, padding_frac=0.0):
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    pad = size * padding_frac
    inner = size - 2 * pad
    margin = pad + inner * 0.04
    draw.ellipse(
        [margin, margin, size - margin, size - margin],
        fill=(79, 70, 229, 255),
        outline=(49, 46, 129, 255),
        width=max(1, int(size // 64)),
    )

    bar_heights = [0.28, 0.5, 0.72, 0.95, 0.72, 0.5, 0.28]
    n = len(bar_heights)
    bar_w = inner * 0.055
    gap = inner * 0.035
    total_w = n * bar_w + (n - 1) * gap
    start_x = pad + (inner - total_w) / 2
    cy = size / 2
    radius = bar_w / 2

    for i, h_frac in enumerate(bar_heights):
        bar_h = inner * 0.62 * h_frac
        x0 = start_x + i * (bar_w + gap)
        x1 = x0 + bar_w
        y0 = cy - bar_h / 2
        y1 = cy + bar_h / 2
        draw.rounded_rectangle([x0, y0, x1, y1], radius=radius, fill=(255, 255, 255, 255))

    return img


def make_wide(w, h):
    img = Image.new("RGBA", (w, h), (79, 70, 229, 255))
    draw = ImageDraw.Draw(img)
    badge_size = int(h * 0.8)
    badge = make_badge(badge_size)
    img.paste(badge, (int(h * 0.1), int(h * 0.1)), badge)
    return img


# name -> (width, height, padding_frac). Padding leaves safe margin for
# Windows' rounded-corner / hover-scale treatment on tiles (not needed for
# the small target-size icons or the store logo).
SQUARE_TARGETS = {
    "Square44x44Logo.png": (44, 44, 0.0),
    "Square71x71Logo.png": (71, 71, 0.15),
    "Square150x150Logo.png": (150, 150, 0.15),
    "Square310x310Logo.png": (310, 310, 0.15),
    "StoreLogo.png": (50, 50, 0.0),
}

for name, (w, h, pad) in SQUARE_TARGETS.items():
    make_badge(w, pad).save(os.path.join(OUT_DIR, name))
    print("Wrote", name)

make_wide(310, 150).save(os.path.join(OUT_DIR, "Wide310x150Logo.png"))
print("Wrote Wide310x150Logo.png")

# Unplated target-size asset (used for taskbar/start at 44x44, no backplate)
make_badge(44, 0.0).save(os.path.join(OUT_DIR, "Square44x44Logo.targetsize-44.png"))
print("Wrote Square44x44Logo.targetsize-44.png")
