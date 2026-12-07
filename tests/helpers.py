"""Shared test helpers: placeholder sprites (no network needed) and the bundled stats."""

import json
from pathlib import Path

from PIL import Image, ImageDraw

from bingobot.stats import StatsData

ROOT = Path(__file__).resolve().parent.parent


def fake_sprite(color=(70, 140, 220), size=256, shiny=False) -> Image.Image:
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    body = (230, 190, 60) if shiny else color
    d.ellipse((30, 60, size - 30, size - 20), fill=body + (255,))
    d.polygon([(60, 90), (90, 10), (130, 80)], fill=body + (255,))
    d.polygon([(130, 80), (170, 10), (200, 90)], fill=body + (255,))
    d.ellipse((90, 120, 110, 140), fill=(0, 0, 0, 255))
    d.ellipse((150, 120, 170, 140), fill=(0, 0, 0, 255))
    return img


def bundled_stats() -> StatsData:
    return StatsData.from_json(json.loads((ROOT / "bingobot/stats/snapshot.json").read_text()))


def pixels(img: Image.Image) -> list[tuple[int, ...]]:
    """All pixels as tuples (getdata() is deprecated in newer Pillow)."""
    img = img.convert("RGB")
    raw = img.tobytes()
    return [tuple(raw[i : i + 3]) for i in range(0, len(raw), 3)]


def load_hero() -> Image.Image:
    """The blog header from the workflow example (downscaled), as an in-memory copy."""
    with Image.open(ROOT / "tests/fixtures/hero_example.jpg") as im:
        return im.copy()
