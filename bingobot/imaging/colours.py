from __future__ import annotations

import colorsys

from PIL import Image

from .base import RGB

DEFAULT_COLOURS: list[RGB] = [(255, 205, 40), (50, 130, 235)]  # yellow / blue, as on the December cards


def dominant_colour(image: Image.Image) -> RGB:
    """A sprite's main colour: the average of its saturated pixels, or of all pixels for grey sprites."""
    small = image.convert("RGBA").resize((48, 48), Image.BOX)
    raw = small.tobytes()  # (not getdata(): deprecated in newer Pillow)
    pixels = [tuple(raw[i : i + 4]) for i in range(0, len(raw), 4) if raw[i + 3] > 200]
    if not pixels:
        return DEFAULT_COLOURS[0]
    vivid = []
    for r, g, b, _ in pixels:
        _, s, v = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
        if s > 0.3 and v > 0.3:
            vivid.append((r, g, b))
    chosen = vivid if len(vivid) >= max(3, len(pixels) * 0.05) else [p[:3] for p in pixels]
    return tuple(sum(c[i] for c in chosen) // len(chosen) for i in range(3))  # type: ignore[return-value]


def shade(colour: RGB, factor: float) -> RGB:
    return tuple(max(0, min(255, int(c * factor))) for c in colour)  # type: ignore[return-value]
