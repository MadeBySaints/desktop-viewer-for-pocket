"""Generates Store *listing* image assets (uploaded directly in Partner
Center's Store listings page) - distinct from the in-package tile assets
in generate_store_assets.py, which live inside the MSIX itself.
"""
import os
from PIL import Image, ImageDraw

OUT_DIR = os.path.join(os.path.dirname(__file__), "store_logos")
os.makedirs(OUT_DIR, exist_ok=True)

BG = (79, 70, 229, 255)  # brand indigo


def make_full_bleed(w, h, mark_frac=0.55):
    # Solid, fully opaque brand-color canvas with the waveform mark centered.
    # Store listing logos are displayed as flat images (not OS tiles), so no
    # transparency - unlike the in-package Assets/*.png which Windows
    # composites onto AppxManifest's BackgroundColor itself.
    img = Image.new("RGBA", (w, h), BG)
    draw = ImageDraw.Draw(img)

    mark_size = int(min(w, h) * mark_frac)
    bar_heights = [0.28, 0.5, 0.72, 0.95, 0.72, 0.5, 0.28]
    n = len(bar_heights)
    bar_w = mark_size * 0.09
    gap = mark_size * 0.05
    total_w = n * bar_w + (n - 1) * gap
    start_x = (w - total_w) / 2
    cy = h / 2
    radius = bar_w / 2

    for i, h_frac in enumerate(bar_heights):
        bar_h = mark_size * h_frac
        x0 = start_x + i * (bar_w + gap)
        x1 = x0 + bar_w
        y0 = cy - bar_h / 2
        y1 = cy + bar_h / 2
        draw.rounded_rectangle([x0, y0, x1, y1], radius=radius, fill=(255, 255, 255, 255))

    return img


TARGETS = {
    "StoreLogo-1080x1080.png": (1080, 1080, 0.55),
    "StoreLogo-300x300.png": (300, 300, 0.55),
    "StoreLogo-150x150.png": (150, 150, 0.55),
    "StoreLogo-71x71.png": (71, 71, 0.6),
}

for name, (w, h, frac) in TARGETS.items():
    make_full_bleed(w, h, frac).save(os.path.join(OUT_DIR, name))
    print("Wrote", name)

make_full_bleed(720, 1080, 0.45).save(os.path.join(OUT_DIR, "StoreLogo-720x1080.png"))
print("Wrote StoreLogo-720x1080.png")
