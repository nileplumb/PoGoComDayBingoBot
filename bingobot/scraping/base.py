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
class ScrapedEvent:
    title: str
    url: str
    kind: str  # "monthly" | "year_end"
    pokemon: list[ScrapedPokemon] = field(default_factory=list)
    year: int | None = None
    month: int | None = None
    hero_url: str | None = None  # og:image of the news post
    dates: list = field(default_factory=list)  # datetime.date of each event day mentioned in the featured section


class Scraper(Protocol):
    """Anything that can produce upcoming events. Swap implementations in config."""

    def fetch(self) -> list[ScrapedEvent]: ...
