from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol


@dataclass
class ScrapedPokemon:
    name: str
    day: str | None = None
    bonus: bool = False
    shiny: bool = False


@dataclass
class ScrapedAttack:
    """'Evolve Bisharp ... to get a Kingambit that knows the Charged Attack Kowtow Cleave.'"""

    from_name: str  # Bisharp: what the player evolves
    to_name: str  # Kingambit (or "Alolan Ninetales"): the result
    category: str  # "fast" | "charged"
    move: str  # Kowtow Cleave
    parent_name: str | None = None  # Pawniard, when the article says "(Pawniard's Evolution)"


@dataclass
class ScrapedEvent:
    title: str
    url: str
    kind: str  # "monthly" | "year_end"
    pokemon: list[ScrapedPokemon] = field(default_factory=list)
    year: int | None = None
    month: int | None = None
    hero_url: str | None = None  # og:image of the news post
    attacks: list[ScrapedAttack] = field(default_factory=list)
    dates: list = field(default_factory=list)  # datetime.date of each event day mentioned in the featured section
    variant: str = "community_day"  # "community_day" | "classic" (Community Day Classic)


class Scraper(Protocol):
    """Anything that can produce upcoming events. Swap implementations in config."""

    def fetch(self) -> list[ScrapedEvent]: ...
