"""Card generation: pure, seeded, no I/O.

Ported from Clembot's BingoDataGenerator. Differences: cards are seeded per
(guild, event, user), no level below ``min_level`` (weather boosting starts at 6) is ever
shown, and gender comes from the Game Master instead of hardcoded lists.
"""

from __future__ import annotations

import random
from dataclasses import asdict, dataclass, field

from .models import Theme
from .stats.cp import cp_for_level
from .stats.models import StatsData

MALE, FEMALE = "\u2642", "\u2640"
DEFAULT_SIZE_WEIGHTS = {"XL": 45, "XS": 45, "XXL": 5, "XXS": 5}
CHASE_TAGS = ("XXL", "XXS")  # only the height clue can roll these
MAX_LEVEL = 35
MAX_FEATURED = 4  # featured Pokémon shown on one monthly card


class CardError(Exception):
    """Raised when a card cannot be generated (e.g. no Pokémon with known stats)."""


@dataclass
class Cell:
    lines: list[str] = field(default_factory=list)
    label: str | None = None  # Pokémon name shown above a year-end square
    key: str | None = None  # Game Master key, used for the faint silhouette
    free: bool = False


@dataclass
class Card:
    layout: str  # "monthly" | "year_end"
    event_key: str
    columns: int
    cells: list[Cell]
    keys: list[str] = field(default_factory=list)  # featured species (monthly), in display order

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: dict) -> Card:
        return cls(**{**raw, "cells": [Cell(**c) for c in raw["cells"]]})


def make_rng(salt: str, guild_id: int, event_key: str, user_id: int, reroll: int = 0) -> random.Random:
    # Seeding Random with a str is stable across runs (unlike hash()).
    return random.Random(f"{salt}|{guild_id}|{event_key}|{user_id}|{reroll}")


class CardGenerator:
    def __init__(self, stats: StatsData, rules: dict) -> None:
        self.stats = stats
        self.rules = rules
        self.min_level = int(rules.get("min_level", 6))
        self.min_iv = int(rules.get("min_iv", 0))
        self.gender_overrides: dict[str, float] = rules.get("gender_overrides") or {}
        weights = rules.get("size_weights") or DEFAULT_SIZE_WEIGHTS
        usable = {name: w for name, w in weights.items() if w > 0}
        if not usable:
            raise ValueError("size_weights needs at least one size with a weight above 0")
        self._height_tags = list(usable)
        self._height_weights = list(usable.values())
        plain = {name: w for name, w in usable.items() if name not in CHASE_TAGS}
        # The weight clue never rolls XXL/XXS; if the config leaves nothing else, fall back to XL/XS.
        self._weight_tags = list(plain) or ["XL", "XS"]
        self._weight_weights = list(plain.values()) or [1, 1]

    # ---- CP helpers -------------------------------------------------------
    def cp(self, key: str, level: float, iv: int) -> int:
        return cp_for_level(self.stats.species[key], self.stats.cp_multipliers, level, iv, iv, iv)

    def level_min(self, key: str, level: int) -> int:
        return self.cp(key, level, 0)

    def level_max(self, key: str, level: int) -> int:
        return self.cp(key, level, 15)

    def level_spread(self, key: str, level: int) -> int:
        return int((self.level_max(key, level) - self.level_min(key, level)) / 6) + 1

    def floor(self, key: str) -> int:
        """Lowest CP any square may show: a level-``min_level`` Pokémon."""
        return self.cp(key, self.min_level, self.min_iv)

    def cp_table(self, key: str) -> dict[int, int]:
        """Max-IV CP per level, for the table on the monthly card."""
        return {level: self.level_max(key, level) for level in range(1, MAX_LEVEL + 1)}

    # ---- helpers ----------------------------------------------------------
    @staticmethod
    def window(number: int, spread: int, low_bound: int, high_bound: int, floor: int) -> tuple[int, int]:
        """Clembot's keep_number_in_range, plus a hard floor."""
        low_bound = max(low_bound, floor)
        low, high = number - spread // 2, number + spread // 2
        if low < low_bound:
            low, high = low_bound, low_bound + spread
        if high > high_bound:
            low, high = high_bound - spread, high_bound
        low = max(low, low_bound)
        return low, max(high, low)

    def _clamp_level(self, level: int) -> int:
        return max(self.min_level, min(MAX_LEVEL, level))

    def _tag(self, kind: str, rng: random.Random) -> str:
        """Size tag for a clue square. Height may roll the rare XXL/XXS chase tags; weight sticks to XL/XS."""
        if kind == "height":
            return rng.choices(self._height_tags, weights=self._height_weights)[0]
        return rng.choices(self._weight_tags, weights=self._weight_weights)[0]

    def _gender(self, key: str, rng: random.Random) -> str | None:
        stat = self.stats.species[key]
        if stat.genderless:
            return None
        male = self.gender_overrides.get(key)
        if male is None and stat.male is not None and stat.female is not None and stat.male + stat.female > 0:
            male = stat.male / (stat.male + stat.female)
        if male is None:
            male = 0.5
        return MALE if rng.random() < male else FEMALE

    def _extra(self, kind: str | None, key: str, rng: random.Random) -> list[str]:
        if kind in ("weight", "height"):
            return [self._tag(kind, rng)]  # just the tag, e.g. "XL" or "XXS"
        if kind == "gender":
            symbol = self._gender(key, rng)
            return [symbol] if symbol else []
        return []

    # ---- monthly ----------------------------------------------------------
    def monthly(self, keys: list[str], event_key: str, rng: random.Random) -> Card:
        """3x3 card. With several featured Pokémon (e.g. a form and its original) squares alternate
        between them, so each square's CP range, gender and size clue belong to its own species."""
        spec = self.rules["monthly"]["cells"]
        cells: list[Cell] = []
        for index, cell in enumerate(spec):
            key = keys[index % len(keys)]
            if cell in (None, "free"):
                cells.append(Cell(free=True, key=key))
                continue
            floor = self.floor(key)
            low_level, high_level = cell["level"]
            low_level = self._clamp_level(low_level)
            high_level = max(self._clamp_level(high_level), low_level)
            level = rng.randint(low_level, high_level)
            number = rng.randint(self.level_min(key, level), self.level_max(key, level))
            if cell.get("spread_levels"):
                base = sum(self.level_spread(key, self._clamp_level(lv)) for lv in cell["spread_levels"])
            else:
                base = self.level_spread(key, level)
            spread = base * cell.get("spread_mult", 1)
            reach = cell.get("window", 0)
            lo_bound = self.level_min(key, self._clamp_level(level - reach))
            hi_bound = self.level_max(key, self._clamp_level(level + reach))
            low, high = self.window(number, spread, lo_bound, hi_bound, floor)
            cells.append(Cell(lines=[f"CP: {low}-{high}", *self._extra(cell.get("extra"), key, rng)], key=key))
        return Card("monthly", event_key, 3, cells, keys=list(keys))

    # ---- year end ---------------------------------------------------------
    def year_end(self, pool: list[tuple[str, str]], event_key: str, rng: random.Random) -> Card:
        """pool is a list of (game master key, display name)."""
        cfg = self.rules["year_end"]
        columns, rows = int(cfg["columns"]), int(cfg["rows"])
        count = columns * rows
        if len(pool) >= count:
            picks = rng.sample(pool, count)
        else:  # small pool: use everything, repeat some to fill the grid
            picks = pool + rng.choices(pool, k=count - len(pool))
            rng.shuffle(picks)
        extras = cfg.get("extras", {})
        marked = rng.sample(range(count), min(count, sum(extras.values())))
        kinds: dict[int, str] = {}
        cursor = 0
        for kind, amount in extras.items():
            for index in marked[cursor : cursor + amount]:
                kinds[index] = kind
            cursor += amount
        big = float(cfg.get("big_multiplier", 1.6))
        cells: list[Cell] = []
        for index, (key, name) in enumerate(picks):
            mult = big if index in kinds else 1.0
            low_a, low_b = cfg["level_low"]
            high_a, high_b = cfg["level_high"]
            lower = self._clamp_level(int(rng.randint(low_a, low_b) * mult))
            upper = max(self._clamp_level(rng.randint(high_a, high_b)), lower)
            level = rng.randint(lower, min(upper, MAX_LEVEL))
            number = rng.randint(self.level_min(key, level), self.level_max(key, level))
            spread = int(rng.randint(*cfg["spread"]) * mult)
            low, high = self.window(
                number, spread, self.level_min(key, level), self.level_max(key, level), self.floor(key)
            )
            cells.append(Cell(lines=[f"CP: {low}-{high}", *self._extra(kinds.get(index), key, rng)], label=name, key=key))
        return Card("year_end", event_key, columns, cells)

    # ---- entry point ------------------------------------------------------
    def generate(self, theme: Theme, guild_id: int, user_id: int, salt: str, reroll: int = 0) -> Card:
        rng = make_rng(salt, guild_id, theme.event_key, user_id, reroll)
        usable = [p for p in theme.pokemon if p.key and p.key in self.stats.species]
        if not usable:
            raise CardError(
                "None of this event's Pokémon have known stats yet. "
                "The stats source may be out of date; an admin can run /bingo stats-refresh."
            )
        if theme.kind == "year_end":
            return self.year_end([(p.key, p.name) for p in usable], theme.event_key, rng)
        featured = [p.key for p in usable if not p.bonus][:MAX_FEATURED] or [usable[0].key]
        return self.monthly(featured, theme.event_key, rng)
