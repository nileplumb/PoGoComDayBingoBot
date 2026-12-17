"""Which CP columns an extended card needs, and what to show above each one.

A CP column belongs to a *stat profile*, not to a name or a typing: forms whose attack/defense/stamina are identical share one
column (Vulpix and Alolan Vulpix), forms whose stats differ get their own (Diglett and Alolan Diglett, male and female Indeedee,
the four Pumpkaboo sizes). Everything is derived from the resolved forms in the stats data; no Pokémon is named here.

What identifies a column when there is more than one (``differentiation`` in config/squares.yaml):
  auto     type icons when the typings tell the profiles apart, else gender icons when the forms are male/female,
           else the Pokémon's own artwork
  type     always the form's type icon(s)
  gender   male/female icons where every profile is a male or female form, otherwise as ``auto``
  pokemon  always the Pokémon / form artwork

When there are more profiles than the card has room for columns, the extended card shows a line-up (one row per profile)
instead of a table.
"""

from __future__ import annotations

from dataclasses import dataclass

from .models import StatsData

MALE, FEMALE = "\u2642", "\u2640"
METHODS = ("auto", "type", "gender", "pokemon")
DEFAULT_REGIONAL = ("alola", "galar", "hisui", "paldea")  # forms an article always names, so they are never implied
DEFAULT_MAX_COLUMNS = 2  # what the extended table's geometry can hold


@dataclass(frozen=True)
class Profile:
    """Every form that shares one set of base stats. ``keys[0]`` is the representative (the first featured one)."""

    keys: tuple[str, ...]

    @property
    def key(self) -> str:
        return self.keys[0]


@dataclass(frozen=True)
class ExtendedPlan:
    profiles: tuple[Profile, ...]
    marker: str  # what is drawn above each column: "none" | "type" | "gender" | "pokemon"
    genders: tuple[str | None, ...]  # per profile, only meaningful when marker == "gender"
    layout: str  # "table" (one or two CP columns) | "lineup" (too many profiles for a table)
    types: tuple[tuple[int, ...], ...] = ()  # per profile, the type ids to draw when marker == "type" (see distinguishing_types)


def _is_regional(stats: StatsData, key: str, markers: tuple[str, ...]) -> bool:
    form = stats.species[key]
    text = f"{form.form_name or ''} {form.key}".lower()
    return any(m in text for m in markers)


def implied_variants(stats: StatsData, key: str, markers: tuple[str, ...] = DEFAULT_REGIONAL) -> list[str]:
    """Other forms that come with a plainly named species. Only species whose *default* form is itself a variant (Indeedee
    "Male", Pumpkaboo "Small", Basculin "Red Striped") have any: their siblings are not separate announcements. A species
    whose default form is just "Normal" implies nothing, and regional forms are never implied (an article names them)."""
    form = stats.species[key]
    if not form.default_form or (form.form_name or "").strip().lower() in ("", "normal"):
        return []
    return [f.key for f in stats.forms_of(form.dex) if f.key != key and not _is_regional(stats, f.key, markers)]


def variant_keys(stats: StatsData, featured: list[str], markers: tuple[str, ...] = DEFAULT_REGIONAL) -> list[str]:
    """The featured forms, then the forms they imply, without repeats."""
    out = [k for k in dict.fromkeys(featured) if k in stats.species]
    for key in list(out):
        for implied in implied_variants(stats, key, markers):
            if implied not in out:
                out.append(implied)
    return out


def stat_profiles(stats: StatsData, keys: list[str]) -> list[Profile]:
    """Group forms by their base stats, keeping first-seen order."""
    groups: dict[tuple[int, int, int], list[str]] = {}
    for key in keys:
        s = stats.species[key]
        groups.setdefault((s.attack, s.defense, s.stamina), []).append(key)
    return [Profile(tuple(members)) for members in groups.values()]


def _gender_of(stats: StatsData, profile: Profile) -> str | None:
    found = set()
    for key in profile.keys:
        name = (stats.species[key].form_name or "").strip().lower()
        if name == "male":
            found.add(MALE)
        elif name == "female":
            found.add(FEMALE)
    return found.pop() if len(found) == 1 else None


def _types_tell_apart(stats: StatsData, profiles: tuple[Profile, ...]) -> bool:
    """Each profile has exactly one typing and no two profiles share it (Diglett: Ground / Ground+Steel)."""
    typings = []
    for p in profiles:
        own = {stats.species[k].types for k in p.keys}
        if len(own) != 1:
            return False
        typings.append(own.pop())
    return len(set(typings)) == len(typings)


def distinguishing_types(stats: StatsData, profiles: tuple[Profile, ...]) -> tuple[tuple[int, ...], ...]:
    """The type icon(s) each column needs: only what sets it apart from the other columns. Alolan Diglett (Ground/Steel) against
    Diglett (Ground) is just Steel; Slowpoke (Water/Psychic) against Galarian Slowpoke (Psychic) is Water. A column with nothing
    of its own keeps its full typing (Diglett: Ground; Galarian Slowpoke: Psychic) so it is still identified."""
    typings = [stats.species[p.key].types for p in profiles]
    marks = []
    for n, own in enumerate(typings):
        others = {t for m, other in enumerate(typings) if m != n for t in other}
        marks.append(tuple(t for t in own if t not in others) or own)
    return tuple(marks)


def plan_extended(
    stats: StatsData,
    featured: list[str],
    method: str = "auto",
    max_columns: int = DEFAULT_MAX_COLUMNS,
    markers: tuple[str, ...] = DEFAULT_REGIONAL,
) -> ExtendedPlan:
    if method not in METHODS:
        raise ValueError(f"differentiation must be one of {', '.join(METHODS)}")
    profiles = tuple(stat_profiles(stats, variant_keys(stats, featured, markers)))
    if not profiles:
        return ExtendedPlan((), "none", (), "table")
    genders = tuple(_gender_of(stats, p) for p in profiles)
    if len(profiles) == 1:
        # one shared column: nothing differs, so there is nothing to identify (no icons above it)
        return ExtendedPlan(profiles, "none", genders, "table")
    if len(profiles) > max(1, int(max_columns)):
        return ExtendedPlan(profiles, "pokemon", genders, "lineup")

    gender_ok = all(genders) and len(set(genders)) == len(genders)
    if method == "type":
        marker = "type"
    elif method == "pokemon":
        marker = "pokemon"
    elif method == "gender" and gender_ok:
        marker = "gender"
    elif _types_tell_apart(stats, profiles):
        marker = "type"
    elif gender_ok:
        marker = "gender"
    else:
        marker = "pokemon"
    types = distinguishing_types(stats, profiles) if marker == "type" else ()
    return ExtendedPlan(profiles, marker, genders, "table", types)
