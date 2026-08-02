"""Generates Store *listing* image assets (uploaded directly in Partner
Center's Store listings page) - distinct from the in-package tile assets
in generate_store_assets.py, which live inside the MSIX itself.
"""
import os
from PIL import Image, ImageDraw

OUT_DIR = os.path.join(os.path.dirname(__file__), "store_logos")
os.makedirs(OUT_DIR, exist_ok=True)

BG = (79, 70, 229, 255)  # brand indigo


def make_badge(size, padding_frac=0.0):
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    pad = size * padding_frac
    inner = size - 2 * pad
    margin = pad + inner * 0.04
    draw.ellipse(
        [margin, margin, size - margin, size - margin],
        fill=BG,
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


def make_portrait(w, h):
    # Transparent canvas, badge centered - same treatment as the squares.
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    badge_size = int(min(w, h) * 0.55)
    badge = make_badge(badge_size, padding_frac=0.0)
    x = (w - badge_size) // 2
    y = (h - badge_size) // 2
    img.paste(badge, (x, y), badge)
    return img


TARGETS = {
    "StoreLogo-1080x1080.png": 1080,
    "StoreLogo-300x300.png": 300,
    "StoreLogo-150x150.png": 150,
    "StoreLogo-71x71.png": 71,
}

for name, size in TARGETS.items():
    make_badge(size, padding_frac=0.12).save(os.path.join(OUT_DIR, name))
    print("Wrote", name)

make_portrait(720, 1080).save(os.path.join(OUT_DIR, "StoreLogo-720x1080.png"))
print("Wrote StoreLogo-720x1080.png")
