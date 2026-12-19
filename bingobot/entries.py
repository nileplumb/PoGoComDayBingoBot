"""Who joined which event, how far each member's checklist is, and the standings.

All state lives in the JSON store:
  entries/<guild>/<event_key>/meta                    title, ends_on, purge_after
  entries/<guild>/<event_key>/users/<user>            joined_at, squares{index: {...}}, complete_at
  winners/<guild>/<event_key>                         archived final standings (kept; entries are purged after the retention period)
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from typing import Callable

from .store import JsonStore

GOLD, SILVER, BRONZE, FINISHER = "\U0001F947", "\U0001F948", "\U0001F949", "\U0001F3C5"  # 🥇 🥈 🥉 🏅

VERIFIED, PENDING_GROUP, REVIEW = "verified", "pending_group", "review"


def medal_for_rank(rank: int) -> str:
    return {1: GOLD, 2: SILVER, 3: BRONZE}.get(rank, FINISHER)


@dataclass(frozen=True)
class Placement:
    user_id: int
    complete_at: int  # epoch milliseconds of the evidence that completed the card
    rank: int  # equal times share a rank (a draw): 1, 1, 3, ...


def rank_placements(times: dict[int, int]) -> list[Placement]:
    ordered = sorted(times.items(), key=lambda kv: (kv[1], kv[0]))
    return [Placement(user, at, 1 + sum(1 for _, other in ordered if other < at)) for user, at in ordered]


def format_time(ms: int) -> str:
    return dt.datetime.fromtimestamp(ms / 1000, dt.timezone.utc).strftime("%d %b %H:%M:%S UTC")


def format_results(title: str, placements: list[Placement], mention: Callable[[int], str], entrants: int | None = None) -> str:
    if not placements:
        extra = f" ({entrants} joined)" if entrants else ""
        return f"**{title}**\nNo one has completed their card yet{extra}."
    lines = [f"**{title}**"]
    for rank in (1, 2, 3):
        group = [p for p in placements if p.rank == rank]
        for p in group:
            draw = " (draw)" if len(group) > 1 else ""
            lines.append(f"{medal_for_rank(rank)} {mention(p.user_id)} \u2014 {format_time(p.complete_at)}{draw}")
    finishers = [p for p in placements if p.rank > 3]
    if finishers:
        lines.append(f"{FINISHER} Finishers: " + ", ".join(mention(p.user_id) for p in finishers))
    return "\n".join(lines)


class EntryBook:
    def __init__(self, store: JsonStore) -> None:
        self.store = store

    # ---- membership ---------------------------------------------------------------------------
    def join(self, guild: int, event_key: str, user: int, joined_at: str, meta: dict) -> bool:
        """Opt a member in to this one event. Returns False if they were already in."""
        base = ("entries", str(guild), event_key)
        if self.store.get(*base, "users", str(user)) is not None:
            return False
        if self.store.get(*base, "meta") is None:
            self.store.set(*base, "meta", meta)
        self.store.set(*base, "users", str(user), {"joined_at": joined_at, "squares": {}, "complete_at": None})
        return True

    def is_joined(self, guild: int, event_key: str, user: int) -> bool:
        return self.store.get("entries", str(guild), event_key, "users", str(user)) is not None

    def users(self, guild: int, event_key: str) -> list[int]:
        return [int(u) for u in (self.store.get("entries", str(guild), event_key, "users", default={}) or {})]

    def meta(self, guild: int, event_key: str) -> dict:
        return self.store.get("entries", str(guild), event_key, "meta", default={}) or {}

    def events(self, guild: int) -> list[str]:
        return list((self.store.get("entries", str(guild), default={}) or {}).keys())

    def guilds(self) -> list[int]:
        return [int(g) for g in (self.store.get("entries", default={}) or {})]

    def remove_event(self, guild: int, event_key: str) -> None:
        self.store.delete("entries", str(guild), event_key)

    # ---- the checklist ------------------------------------------------------------------------
    def squares(self, guild: int, event_key: str, user: int) -> dict[int, dict]:
        raw = self.store.get("entries", str(guild), event_key, "users", str(user), "squares", default={}) or {}
        return {int(k): v for k, v in raw.items()}

    def put_square(self, guild: int, event_key: str, user: int, index: int, data: dict) -> None:
        self.store.set("entries", str(guild), event_key, "users", str(user), "squares", str(index), data)

    def clear_square(self, guild: int, event_key: str, user: int, index: int) -> None:
        self.store.delete("entries", str(guild), event_key, "users", str(user), "squares", str(index))

    def finish_if_done(self, guild: int, event_key: str, user: int, total: int) -> int | None:
        """When every square is verified, the card's completion time is the latest evidence submission time."""
        squares = self.squares(guild, event_key, user)
        done = [s for s in squares.values() if s.get("status") == VERIFIED]
        if len(done) < total:
            return None
        at = max(int(s["evidence_at"]) for s in done)
        self.store.set("entries", str(guild), event_key, "users", str(user), "complete_at", at)
        return at

    def clear_completion(self, guild: int, event_key: str, user: int) -> None:
        """Take a card out of the standings (a verified square was reopened by staff)."""
        self.store.set("entries", str(guild), event_key, "users", str(user), "complete_at", None)

    def complete_at(self, guild: int, event_key: str, user: int) -> int | None:
        return self.store.get("entries", str(guild), event_key, "users", str(user), "complete_at")

    # ---- standings ----------------------------------------------------------------------------
    def rankings(self, guild: int, event_key: str) -> list[Placement]:
        times = {u: at for u in self.users(guild, event_key) if (at := self.complete_at(guild, event_key, u)) is not None}
        return rank_placements(times)

    def archive(self, guild: int, event_key: str, title: str, month: str, now_iso: str) -> bool:
        users = self.users(guild, event_key)
        if not users or self.store.get("winners", str(guild), event_key) is not None:
            return False
        placements = self.rankings(guild, event_key)
        self.store.set("winners", str(guild), event_key, {
            "title": title, "month": month, "entrants": len(users), "archived_at": now_iso,
            "placements": [{"user": p.user_id, "rank": p.rank, "complete_at": p.complete_at} for p in placements],
        })
        return True

    def archived(self, guild: int, month: str | None = None) -> list[dict]:
        raw = self.store.get("winners", str(guild), default={}) or {}
        items = sorted(raw.values(), key=lambda w: (w["month"], w["archived_at"]))
        if month:
            return [w for w in items if w["month"] == month]
        return items[-1:] if items else []

    @staticmethod
    def placements_of(archived: dict) -> list[Placement]:
        return [Placement(p["user"], p["complete_at"], p["rank"]) for p in archived["placements"]]
