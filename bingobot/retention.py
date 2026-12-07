"""How long submitted material is kept.

Screenshots are never written to disk by the bot. The only copies are the ones re-posted in a staff review message (removed when
a decision is made) and Discord's own. Everything tied to an event (checklists, review records, tracked messages) is deleted a
set number of days after the event ends (default 7). Archived winners tables are kept.
"""

from __future__ import annotations

import calendar
import datetime as dt

from .entries import EntryBook
from .store import JsonStore


def purge_date(ends_on: dt.date | None, fallback: dt.date, days: int) -> dt.date:
    """Event end (or the last day of the fallback month when the end is unknown) plus the retention period."""
    end = ends_on or fallback.replace(day=calendar.monthrange(fallback.year, fallback.month)[1])
    return end + dt.timedelta(days=days)


class Retention:
    def __init__(self, store: JsonStore, days: int = 7) -> None:
        self.store = store
        self.days = days

    def track(self, guild: int, channel_id: int, message_id: int, delete_after: dt.date) -> None:
        self.store.set("tracked", str(guild), str(message_id), {"channel": channel_id, "delete_after": delete_after.isoformat()})

    def due(self, today: dt.date) -> list[tuple[int, int, int]]:
        out = []
        for guild, items in (self.store.get("tracked", default={}) or {}).items():
            for message_id, info in items.items():
                if dt.date.fromisoformat(info["delete_after"]) <= today:
                    out.append((int(guild), int(info["channel"]), int(message_id)))
        return out

    def forget(self, guild: int, message_id: int) -> None:
        self.store.delete("tracked", str(guild), str(message_id))

    def purge_expired_data(self, book: EntryBook, today: dt.date) -> list[tuple[int, str]]:
        """Remove checklists and review records of events past their purge date. Returns (guild, event_key) pairs."""
        removed = []
        for guild in book.guilds():
            for event_key in book.events(guild):
                after = book.meta(guild, event_key).get("purge_after")
                if after and dt.date.fromisoformat(after) <= today:
                    book.remove_event(guild, event_key)
                    for review_id, review in list((self.store.get("reviews", str(guild), default={}) or {}).items()):
                        if review.get("event_key") == event_key:
                            self.store.delete("reviews", str(guild), review_id)
                    removed.append((guild, event_key))
        return removed
