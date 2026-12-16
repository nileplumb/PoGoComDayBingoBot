"""What the WatWowMap masterfile does not contain: CP multipliers (needed for CP ranges) and gender ratios.

A small bundled copy (supplementary.json, from a Game Master) keeps everything working offline; if `supplementary_sources`
are configured in config/sources.yaml, the provider refreshes it from a Game Master URL and keeps the newest good copy.
Gender ratios only exist for species that were in the Game Master used; newer species have none (the card rules then use
the configured/default split). CP multipliers do not change from release to release.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field, replace
from pathlib import Path

from .models import StatsData


@dataclass
class Supplementary:
    cp_multipliers: list[float] = field(default_factory=list)
    gender: dict[int, tuple[float | None, float | None]] = field(default_factory=dict)  # dex -> (male, female)
    source: str = "bundled"

    def to_json(self) -> dict:
        return {"source": self.source, "cp_multipliers": self.cp_multipliers,
                "gender": {str(d): list(v) for d, v in self.gender.items()}}

    @classmethod
    def from_json(cls, raw: dict) -> Supplementary:
        return cls([float(x) for x in raw["cp_multipliers"]],
                   {int(d): (v[0], v[1]) for d, v in raw.get("gender", {}).items()}, raw.get("source", "bundled"))

    @classmethod
    def load(cls, path: Path) -> Supplementary | None:
        try:
            return cls.from_json(json.loads(Path(path).read_text()))
        except (OSError, ValueError, KeyError, TypeError):
            return None


def from_game_master(data: StatsData) -> Supplementary:
    """Pull CP multipliers and per-species gender ratios out of a parsed Game Master."""
    gender = {s.dex: (s.male, s.female) for s in data.species.values()
              if s.key == s.species and (s.male is not None or s.female is not None)}
    return Supplementary(list(data.cp_multipliers), gender, f"game master ({data.source})")


def apply(data: StatsData, supp: Supplementary | None) -> StatsData:
    """Fill in missing CP multipliers and gender ratios. Never overrides data the source itself provided."""
    if supp is None:
        return data
    if not data.cp_multipliers:
        data.cp_multipliers = list(supp.cp_multipliers)
    for key, s in list(data.species.items()):
        if s.male is None and s.female is None and s.dex in supp.gender:
            male, female = supp.gender[s.dex]
            data.species[key] = replace(s, male=male, female=female)
    return data
