"""Decide what a parsed screenshot means for a card. Conservative by design:

  reject         only when the evidence is clear (wrong Pokémon, not an event day, CP confidently outside every range)
  review         whenever something needed is unreadable or uncertain: a staff member decides
  pending_group  looks right; the group image must confirm the CP wasn't changed (levelled up) since
  verified       the group image shows the same CP, and the catch date was read inside the event (or, failing that, the same-day glow
                 is there). The glow is only ever a bonus: its absence never blocks a Pokémon whose date was read.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date

from .screens import FEMALE, MALE, Appraisal, GroupCell, GroupScreen, normalise_name

CP_MARGIN = 3  # a confident CP this close to a range edge still goes to a human


@dataclass(frozen=True)
class SquareSpec:
    index: int
    key: str  # Game Master key, e.g. VULPIX_ALOLA
    species: str  # base species, e.g. VULPIX (what the game prints on the candy / "caught on" line)
    low: int
    high: int
    clue: str | None = None  # "♂" / "♀" / "XXL" / "XXS" / "XL" / "XS"
    genderless: bool = False  # the species has no gender, so the game shows no ♂/♀ icon at all

    @property
    def label(self) -> str:
        return f"CP {self.low}-{self.high}" + (f" {self.clue}" if self.clue else "")


@dataclass
class Verdict:
    outcome: str  # reject | review | pending_group
    reason: str
    square: int | None = None
    cps: list[int] = field(default_factory=list)
    date_ok: bool = False  # the catch date was read on the page and lies inside the event
    date_order: str | None = None  # "dmy" / "mdy" when this screenshot proves the player's date format


def squares_from_card(card, stats) -> list[SquareSpec]:
    """Open-square descriptions (index, species, CP range, clue) from a generated card."""
    specs = []
    for index, cell in enumerate(card.cells):
        if cell.free or not cell.lines:
            continue
        m = re.match(r"CP:\s*(\d+)-(\d+)", cell.lines[0])
        if not m:
            continue
        known = stats.species.get(cell.key)
        species = normalise_name(known.species) if known else normalise_name(cell.key)
        specs.append(SquareSpec(index, cell.key, species, int(m.group(1)), int(m.group(2)),
                                cell.lines[1] if len(cell.lines) > 1 else None, bool(known and known.genderless)))
    return specs


def _clue_state(square: SquareSpec, a: Appraisal) -> str:
    """ok | unknown | mismatch"""
    clue = square.clue
    if clue is None:
        return "ok"
    if clue in (MALE, FEMALE):
        if a.gender is None:
            # No icon is what a genderless species looks like, but on any other species it just means we couldn't see one.
            return "mismatch" if square.genderless else "unknown"
        return "ok" if a.gender == clue else "mismatch"
    # size tags
    if not a.tag_checked:
        return "unknown"
    if a.tag == clue:
        return "ok"
    if a.tag is not None:
        return "mismatch"
    return "mismatch" if clue in ("XXL", "XXS") else "unknown"  # XXL/XXS always show a badge; XL/XS may not


def judge_pokemon(a: Appraisal, open_squares: list[SquareSpec], event_days: list[date] | None, date_order: str | None = None) -> Verdict:
    """``date_order`` is the player's own date format ("dmy" / "mdy") if an earlier screenshot of theirs already proved it."""
    if not open_squares:
        return Verdict("reject", "Every square on your card already has a Pokémon submitted.")

    # Species. A hint shorter than 4 letters is usually a half-hidden label, so it is ignored. The nickname ("name") is only a
    # supporting hint: players rename Pokémon, so a mismatch there never rejects on its own.
    hints = {k: v for k, v in a.species_hints.items() if len(v) >= 4}
    reliable = {k: v for k, v in hints.items() if k in ("caught_line", "candy")}
    matching = [s for s in open_squares if any(h in (s.species, s.key) for h in hints.values())]
    if not matching:
        if reliable:
            return Verdict("reject", f"That doesn't look like one of this event's Pokémon (the screenshot says {', '.join(sorted(set(reliable.values())))}).")
        if len({s.species for s in open_squares}) == 1:
            matching = list(open_squares)  # single-species day and nothing contradicts it: staff can eyeball the rest
            species_certain = False
        else:
            return Verdict("review", "I couldn't read which Pokémon this is.")
    else:
        species_certain = bool(reliable) and any(h in (s.species, s.key) for s in matching for h in reliable.values())

    # Date: only judged when the appraisal overlay shows it. A date like 04/12 reads two ways (4 December / 12 April); the screenshot
    # itself settles it when the day is above 12, otherwise the player's known format does. If neither does, the date only counts when
    # *both* readings are event days: one fitting is not enough, so a stray 12/03 can't slip through as 03/12.
    date_ok = False
    candidates = list(dict.fromkeys(a.caught_on))
    if event_days and candidates:
        order = a.date_order or date_order
        if len(candidates) == 2 and order in ("dmy", "mdy"):
            candidates = [candidates[0] if order == "dmy" else candidates[1]]  # the reader lists day-first first
        inside = [d in event_days for d in candidates]
        shown = a.caught_raw or "an earlier date"
        if not any(inside):
            return Verdict("reject", f"That Pokémon was caught on {shown}, which isn't an event day.")
        if not all(inside):
            return Verdict("review", f"The catch date {shown} could be day/month or month/day and only one reading is an event day.", matching[0].index)
        date_ok = True

    # CP
    cps = a.cp.candidates
    in_range = [s for s in matching if any(s.low <= cp <= s.high for cp in cps)]
    if not in_range:
        if not cps:
            return Verdict("review", "I couldn't read the CP.", matching[0].index)
        near = any(s.low - CP_MARGIN <= cp <= s.high + CP_MARGIN for s in matching for cp in cps)
        if a.cp.confident and not near:
            return Verdict("reject", f"CP {a.cp.best} isn't in the range of any open square for that Pokémon.", cps=cps)
        return Verdict("review", f"The CP reading ({', '.join(map(str, cps))}) is uncertain or close to a range edge.", matching[0].index, cps)

    # Clues (gender / size)
    states = [(s, _clue_state(s, a)) for s in in_range]
    ok = [s for s, state in states if state == "ok"]
    if ok:
        best = sorted(ok, key=lambda s: (s.clue is None, s.index))[0]  # use up a clue square before a plain one
        if not species_certain:
            return Verdict("review", "The CP and clue fit, but I couldn't confirm the species from the screenshot.", best.index, cps)
        return Verdict("pending_group", "Looks good.", best.index, cps, date_ok=date_ok, date_order=a.date_order)
    unknown = [s for s, state in states if state == "unknown"]
    if unknown:
        what = unknown[0].clue
        return Verdict("review", f"I couldn't confirm the clue ({what}) from the screenshot.", unknown[0].index, cps)
    needs = sorted({s.clue for s in in_range if s.clue})
    return Verdict("reject", f"That Pokémon doesn't match the clue on the square it fits ({', '.join(needs)}).", cps=cps)


@dataclass
class PendingSquare:
    index: int
    cps: list[int]
    low: int
    high: int
    date_ok: bool = False  # the catch date was already confirmed from the Pokémon's own page


@dataclass
class GroupResult:
    verified: list[int] = field(default_factory=list)
    review: list[tuple[int, str]] = field(default_factory=list)  # (square, reason)
    unmatched: list[int] = field(default_factory=list)  # still waiting for a group image that shows them
    used: set[tuple[int, int]] = field(default_factory=set)  # list cells already spoken for, so one Pokémon can't confirm two squares


def judge_group(group: GroupScreen, pending: list[PendingSquare]) -> GroupResult:
    """Confirm pending squares: the same CP must appear in the list (so it wasn't powered up since). That CP plus a catch date already
    read inside the event is enough. If the date couldn't be read, the same-day glow can stand in for it; with neither, staff decide.
    A missing glow is never held against a Pokémon (multi-day events never have it), and a shiny never counts as glowing because its
    sprite is cyan too. Each list cell confirms one square."""
    result = GroupResult()
    used: set[tuple[int, int]] = set()
    for square in pending:
        cells = [
            c for c in group.cells
            if c.cp is not None and (not square.cps or c.cp in square.cps) and square.low <= c.cp <= square.high and (c.row, c.col) not in used
        ]
        glowing = [c for c in cells if c.glow and not c.shiny]
        if cells and (square.date_ok or glowing):
            chosen = glowing[0] if glowing else cells[0]
            used.add((chosen.row, chosen.col))
            result.verified.append(square.index)
        elif cells:
            used.add((cells[0].row, cells[0].col))
            result.review.append((square.index, "That CP is in your list, but I couldn't confirm the catch date (it wasn't readable on the Pokémon's page) and there's no same-day glow."))
        else:
            result.unmatched.append(square.index)
    result.used = used
    return result


def name_matches_species(name: str | None, species: str) -> bool:
    """Whether the name printed under a list cell is (a close misreading of) the species. A renamed Pokémon simply won't match."""
    from difflib import SequenceMatcher

    seen, want = normalise_name(name or ""), normalise_name(species)
    if not seen or not want:
        return False
    if seen == want:
        return True
    # one misread letter is fine for a longer name; a short name (Aron, Abra, Onix) must be exact so neighbours can't be confused
    return min(len(seen), len(want)) >= 5 and abs(len(seen) - len(want)) <= 1 and SequenceMatcher(None, seen, want).ratio() >= 0.8


def group_only_matches(group: GroupScreen, open_squares: list[SquareSpec], used: set[tuple[int, int]], today_is_event_day: bool) -> list[tuple[int, GroupCell]]:
    """Plain squares the Pokémon list alone can confirm, so only the chase squares (♂/♀, XL/XS ...) need a Pokémon's own page.

    A cell confirms a square only when everything the list can show agrees: it carries the blue same-day halo and today is an event
    day (that proves the catch date), it isn't shiny (a shiny's cyan sprite can't prove the halo), its CP was read clearly and lies in
    the square's range, and its name is still the species (the list shows no species otherwise). Squares with a clue, or whose
    species has regional/other forms, are left for the Pokémon's page."""
    if not today_is_event_day:
        return []
    taken, found = set(used), []
    for square in open_squares:
        if square.clue is not None or "_" in square.key:
            continue
        for cell in group.cells:
            if (cell.row, cell.col) in taken or cell.cp is None or not cell.cp_confident or cell.shiny or not cell.glow:
                continue
            if square.low <= cell.cp <= square.high and name_matches_species(cell.name, square.species):
                taken.add((cell.row, cell.col))
                found.append((square.index, cell))
                break
    return found
