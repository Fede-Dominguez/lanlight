"""The app icon, drawn in code (no image assets to ship).

Needs Pillow. Used for the tray icon, the window icon and, at build time, the
Windows .ico (see packaging/windows/build.py).
"""
import math


def make_icon(size=256, active=True):
    """A light bulb ringed by an RGB gradient; grey ring when ``active`` is False."""
    from PIL import Image, ImageDraw

    s = size * 4   # draw big, then downsample: cheap antialiasing
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    c = s / 2
    ring_r, ring_w = s * 0.46, s * 0.11
    steps = 180
    for i in range(steps):
        a0 = 360 * i / steps - 90
        if active:
            r, g, b = _hue(i / steps)
        else:
            r = g = b = 130
        d.arc([c - ring_r, c - ring_r, c + ring_r, c + ring_r], a0, a0 + 360 / steps + 1,
              fill=(r, g, b, 255), width=int(ring_w))
    # bulb
    br = s * 0.2
    by = c - s * 0.04
    d.ellipse([c - br, by - br, c + br, by + br], fill=(255, 244, 214, 255))
    d.polygon([(c - br * 0.62, by + br * 0.7), (c + br * 0.62, by + br * 0.7),
               (c + br * 0.42, by + br * 1.35), (c - br * 0.42, by + br * 1.35)],
              fill=(255, 244, 214, 255))
    d.rounded_rectangle([c - br * 0.45, by + br * 1.42, c + br * 0.45, by + br * 1.85],
                        radius=br * 0.12, fill=(160, 160, 170, 255))
    return img.resize((size, size), Image.LANCZOS)


def _hue(h):
    """Fully saturated color for hue 0..1."""
    h6 = (h % 1.0) * 6
    x = 1 - abs(h6 % 2 - 1)
    r, g, b = [(1, x, 0), (x, 1, 0), (0, 1, x), (0, x, 1), (x, 0, 1), (1, 0, x)][int(h6) % 6]
    return int(r * 255), int(g * 255), int(b * 255)


def save_ico(path):
    make_icon(256).save(path, sizes=[(16, 16), (24, 24), (32, 32), (48, 48),
                                     (64, 64), (128, 128), (256, 256)])


if __name__ == "__main__":
    import sys
    save_ico(sys.argv[1] if len(sys.argv) > 1 else "lanlight.ico")
    print("ok")
