from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

from PIL import Image

from ..cards import Card

RGB = tuple[int, int, int]


@dataclass
class RenderAssets:
    """Everything the renderer needs, already fetched. The renderer does no I/O."""

    # Header sprites. Several can sit on each side (December: a day's whole line-up).
    left: list[Image.Image] = field(default_factory=list)
    right: list[Image.Image] = field(default_factory=list)  # mirrored by the renderer so they face the logo
    day_labels: tuple[str, str] | None = None  # pills over the two header groups, e.g. ("Day 1", "Day 2")
    centre: list[Image.Image] = field(default_factory=list)  # outlines in the free square (monthly)
    cell_sprites: dict[int, Image.Image] = field(default_factory=dict)  # per-square art (year-end)
    colours: list[RGB] = field(default_factory=list)  # square tints: [even squares, odd squares]
    hero: Image.Image | None = None  # news-post header image (monthly, single Pokémon)
    evolution: Image.Image | None = None  # featured evolution shown top right in hero mode
    move_name: str | None = None  # featured charge move, drawn in a box under the evolution
    move_icon: Image.Image | None = None  # that move's type icon
    # Extended mode (monthly): one CP table per featured Pokémon, plus its type icon for dual days.
    cp_tables: list[dict[int, int]] = field(default_factory=list)
    type_icons: list[Image.Image | None] = field(default_factory=list)


class ImageGenerator(Protocol):
    """Swap implementations in code or config without touching the bot."""

    def generate(self, card: Card, assets: RenderAssets, extended: bool = False) -> bytes: ...
