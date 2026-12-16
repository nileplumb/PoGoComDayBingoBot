from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

from PIL import Image

from ..cards import Card

RGB = tuple[int, int, int]


@dataclass
class AttackAsset:
    """A featured evolution attack, ready to draw: the evolved Pokémon, the attack's name and its type icon."""

    evolution: Image.Image | None
    move_name: str
    move_icon: Image.Image | None
    owner: int = 0  # index (in the card's featured Pokémon order) of the Pokémon whose evolution line this belongs to
    category: str = "charged"


@dataclass
class LineupRow:
    """One stat profile in the extended line-up (used instead of a CP table when there are too many profiles)."""

    icon: Image.Image | None
    label: str
    cps: dict[int, int]  # max-IV CP at the headline levels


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
    attacks: list[AttackAsset] = field(default_factory=list)  # featured evolution attacks (hero and multi-Pokémon cards)
    # Extended mode (monthly): one CP table per featured Pokémon, plus that form's type icon(s): one or two per Pokémon.
    cp_tables: list[dict[int, int]] = field(default_factory=list)
    type_icons: list[list[Image.Image]] = field(default_factory=list)  # per column: its marker images (type icons, or Pokémon art)
    marker: str = "type"  # what the marker above each column is: "type" | "gender" | "pokemon" | "none"
    column_genders: list[str | None] = field(default_factory=list)  # per column, when marker == "gender"
    lineup: list[LineupRow] = field(default_factory=list)  # too many stat profiles for a table: one row each instead
    lineup_more: int = 0  # profiles that did not fit in the line-up


class ImageGenerator(Protocol):
    """Swap implementations in code or config without touching the bot."""

    def generate(self, card: Card, assets: RenderAssets, extended: bool = False) -> bytes: ...
