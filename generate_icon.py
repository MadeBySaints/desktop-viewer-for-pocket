"""Generates app_icon.ico — a simple waveform badge, no external assets."""
from PIL import Image, ImageDraw


def make_icon(size):
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    margin = int(size * 0.04)
    draw.ellipse(
        [margin, margin, size - margin, size - margin],
        fill=(79, 70, 229, 255),  # indigo
        outline=(49, 46, 129, 255),
        width=max(1, size // 64),
    )

    # Waveform bars, centered, varying heights for visual rhythm.
    bar_heights = [0.28, 0.5, 0.72, 0.95, 0.72, 0.5, 0.28]
    n = len(bar_heights)
    bar_w = size * 0.055
    gap = size * 0.035
    total_w = n * bar_w + (n - 1) * gap
    start_x = (size - total_w) / 2
    cy = size / 2
    radius = bar_w / 2

    for i, h_frac in enumerate(bar_heights):
        bar_h = size * 0.62 * h_frac
        x0 = start_x + i * (bar_w + gap)
        x1 = x0 + bar_w
        y0 = cy - bar_h / 2
        y1 = cy + bar_h / 2
        draw.rounded_rectangle([x0, y0, x1, y1], radius=radius, fill=(255, 255, 255, 255))

    return img


sizes = [16, 24, 32, 48, 64, 128, 256]
base = make_icon(256)
imgs = [base.resize((s, s), Image.LANCZOS) for s in sizes]
base.save("app_icon.ico", format="ICO", sizes=[(s, s) for s in sizes])
print("Wrote app_icon.ico")
