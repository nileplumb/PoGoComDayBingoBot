"""Decide what a parsed screenshot means for a card. Conservative by design:

  reject         only when the evidence is clear (wrong Pokémon, not an event day, CP confidently outside every range)
  review         whenever something needed is unreadable or uncertain: a staff member decides
  pending_group  looks right; the group image must confirm it was caught today and the CP wasn't levelled up
  verified       the group image shows the same CP with the same-day glow
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date

from .screens import FEMALE, MALE, Appraisal, GroupScreen, normalise_name

CP_MARGIN = 3  # a confident CP this close to a range edge still goes to a human


@dataclass(frozen=True)
class SquareSpec:
    index: int
    key: str  # Game Master key, e.g. VULPIX_ALOLA
    species: str  # base species, e.g. VULPIX (what the game prints on the candy / "caught on" line)
    low: int
    high: int
    clue: str | None = None  # "♂" / "♀" / "XXL" / "XXS" / "XL" / "XS"

    @property
    def label(self) -> str:
        return f"CP {self.low}-{self.high}" + (f" {self.clue}" if self.clue else "")


@dataclass
class Verdict:
    outcome: str  # reject | review | pending_group
    reason: str
    square: int | None = None
    cps: list[int] = field(default_factory=list)


def squares_from_card(card, stats) -> list[SquareSpec]:
    """Open-square descriptions (index, species, CP range, clue) from a generated card."""
    specs = []
    for index, cell in enumerate(card.cells):
        if cell.free or not cell.lines:
            continue
        m = re.match(r"CP:\s*(\d+)-(\d+)", cell.lines[0])
        if not m:
            continue
        species = normalise_name(stats.species[cell.key].species) if cell.key in stats.species else normalise_name(cell.key)
        specs.append(SquareSpec(index, cell.key, species, int(m.group(1)), int(m.group(2)), cell.lines[1] if len(cell.lines) > 1 else None))
    return specs


def _clue_state(square: SquareSpec, a: Appraisal) -> str:
    """ok | unknown | mismatch"""
    clue = square.clue
    if clue is None:
        return "ok"
    if clue in (MALE, FEMALE):
        if a.gender is None:
            return "unknown"  # we can only recognise icons we have a template for
        return "ok" if a.gender == clue else "mismatch"
    # size tags
    if not a.tag_checked:
        return "unknown"
    if a.tag == clue:
        return "ok"
    if a.tag is not None:
        return "mismatch"
    return "mismatch" if clue in ("XXL", "XXS") else "unknown"  # XXL/XXS always show a badge; XL/XS may not


def judge_pokemon(a: Appraisal, open_squares: list[SquareSpec], event_days: list[date] | None) -> Verdict:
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

    # Date: only judged when the appraisal overlay shows it.
    if event_days and a.caught_on and not any(d in event_days for d in a.caught_on):
        shown = a.caught_raw or "an earlier date"
        return Verdict("reject", f"That Pokémon was caught on {shown}, which isn't an event day.")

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
        return Verdict("pending_group", "Looks good.", best.index, cps)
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


@dataclass
class GroupResult:
    verified: list[int] = field(default_factory=list)
    review: list[tuple[int, str]] = field(default_factory=list)  # (square, reason)
    unmatched: list[int] = field(default_factory=list)  # still waiting for a group image that shows them


def judge_group(group: GroupScreen, pending: list[PendingSquare]) -> GroupResult:
    """Confirm pending squares: the same CP must appear in the list with the same-day glow. Each list cell confirms one square."""
    result = GroupResult()
    used: set[tuple[int, int]] = set()
    for square in pending:
        cells = [
            c for c in group.cells
            if c.cp is not None and (not square.cps or c.cp in square.cps) and square.low <= c.cp <= square.high and (c.row, c.col) not in used
        ]
        glowing = [c for c in cells if c.glow]
        if glowing:
            used.add((glowing[0].row, glowing[0].col))
            result.verified.append(square.index)
        elif cells:
            used.add((cells[0].row, cells[0].col))
            result.review.append((square.index, "That CP is in your list, but without the same-day glow."))
        else:
            result.unmatched.append(square.index)
    return result
