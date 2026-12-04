from __future__ import annotations

import math

from .models import SpeciesStats


def level_multiplier(cp_multipliers: list[float], level: float) -> float:
    """CP multiplier for a whole or half level (half = root-mean-square of neighbours)."""
    whole = int(level)
    low = cp_multipliers[whole - 1]
    if level == whole:
        return low
    high = cp_multipliers[whole]
    return math.sqrt((low * low + high * high) / 2)


def cp_for_level(
    stats: SpeciesStats,
    cp_multipliers: list[float],
    level: float,
    attack_iv: int = 15,
    defense_iv: int = 15,
    stamina_iv: int = 15,
) -> int:
    m = level_multiplier(cp_multipliers, level)
    attack = (stats.attack + attack_iv) * m
    defense = (stats.defense + defense_iv) * m
    stamina = (stats.stamina + stamina_iv) * m
    return max(10, math.floor(0.1 * math.sqrt(attack * attack * defense * stamina)))
