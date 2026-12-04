from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

from PIL import Image

from ..cards import Card


@dataclass
class RenderAssets:
    """Everything the renderer needs, already fetched. The renderer does no I/O."""

    sprite: Image.Image | None = None  # normal icon (header left, centre square)
    shiny: Image.Image | None = None  # shiny icon (header right)
    cell_sprites: dict[int, Image.Image] = field(default_factory=dict)  # year-end silhouettes
    cp_table: dict[int, int] | None = None  # max-IV CP by level (monthly)
    title: str | None = None


class ImageGenerator(Protocol):
    """Swap implementations in code or config without touching the bot."""

    def generate(self, card: Card, assets: RenderAssets) -> bytes: ...
