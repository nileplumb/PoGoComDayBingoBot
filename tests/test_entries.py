import datetime as dt
import tempfile
import unittest
from pathlib import Path

from bingobot.entries import (BRONZE, FINISHER, GOLD, SILVER, EntryBook, Placement, format_results, format_time,
                              medal_for_rank, rank_placements)
from bingobot.retention import Retention, purge_date
from bingobot.staff import StaffRegistry
from bingobot.store import JsonStore


class StoreCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = JsonStore(Path(self.tmp.name) / "state.json")
        self.book = EntryBook(self.store)


class RankingTests(unittest.TestCase):
    def test_earliest_completion_wins(self):
        ranked = rank_placements({1: 3000, 2: 1000, 3: 2000})
        self.assertEqual([(p.user_id, p.rank) for p in ranked], [(2, 1), (3, 2), (1, 3)])

    def test_exact_same_timestamp_is_a_draw(self):
        ranked = rank_placements({1: 1000, 2: 1000, 3: 2000})
        self.assertEqual([(p.user_id, p.rank) for p in ranked], [(1, 1), (2, 1), (3, 3)])  # 1st, 1st, then 3rd

    def test_a_draw_for_second_place(self):
        ranked = rank_placements({1: 10, 2: 20, 3: 20, 4: 30})
        self.assertEqual([p.rank for p in ranked], [1, 2, 2, 4])

    def test_milliseconds_matter(self):
        self.assertEqual([p.rank for p in rank_placements({1: 1000, 2: 1001})], [1, 2])

    def test_medals(self):
        self.assertEqual((GOLD, SILVER, BRONZE, FINISHER), ("🥇", "🥈", "🥉", "🏅"))
        self.assertEqual([medal_for_rank(r) for r in (1, 2, 3, 4, 40)], ["🥇", "🥈", "🥉", "🏅", "🏅"])

    def test_results_text(self):
        ranked = rank_placements({1: 1_000, 2: 1_000, 3: 5_000, 4: 6_000, 5: 7_000})
        text = format_results("December Roundup", ranked, lambda u: f"@u{u}", entrants=9)
        lines = text.splitlines()
        self.assertEqual(lines[0], "**December Roundup**")
        self.assertTrue(lines[1].startswith("🥇 @u1") and lines[1].endswith("(draw)"))
        self.assertTrue(lines[2].startswith("🥇 @u2") and lines[2].endswith("(draw)"))
        self.assertTrue(lines[3].startswith("🥉 @u3"))  # no silver when two share gold
        self.assertEqual(lines[4], "🏅 Finishers: @u4, @u5")

    def test_empty_results(self):
        self.assertIn("No one has completed", format_results("T", [], str, entrants=4))

    def test_time_format_is_utc(self):
        self.assertEqual(format_time(1_797_000_000_000), "11 Dec 14:40:00 UTC")


class EntryBookTests(StoreCase):
    META = {"title": "Dec", "month": "2026-12", "purge_after": "2026-12-20"}

    def test_opt_in_is_per_event_and_not_automatic(self):
        self.assertTrue(self.book.join(1, "2026-12-gible", 7, "now", self.META))
        self.assertFalse(self.book.join(1, "2026-12-gible", 7, "later", self.META))  # idempotent
        self.assertTrue(self.book.is_joined(1, "2026-12-gible", 7))
        self.assertFalse(self.book.is_joined(1, "2027-01-seedot", 7))  # next month: not joined
        self.assertFalse(self.book.is_joined(2, "2026-12-gible", 7))  # other server: not joined
        self.assertFalse(self.book.is_joined(1, "2026-12-gible", 8))

    def test_completion_time_is_the_latest_evidence(self):
        self.book.join(1, "e", 7, "now", self.META)
        for i, at in enumerate((100, 300, 200)):
            self.book.put_square(1, "e", 7, i, {"status": "verified", "evidence_at": at})
        self.assertIsNone(self.book.finish_if_done(1, "e", 7, total=4))  # one square outstanding
        self.book.put_square(1, "e", 7, 3, {"status": "pending_group"})
        self.assertIsNone(self.book.finish_if_done(1, "e", 7, total=4))
        self.book.put_square(1, "e", 7, 3, {"status": "verified", "evidence_at": 250})
        self.assertEqual(self.book.finish_if_done(1, "e", 7, total=4), 300)

    def test_rankings_and_archive(self):
        for user, at in ((1, 500), (2, 500), (3, 900)):
            self.book.join(1, "e", user, "now", self.META)
            self.book.put_square(1, "e", user, 0, {"status": "verified", "evidence_at": at})
            self.book.finish_if_done(1, "e", user, total=1)
        self.book.join(1, "e", 4, "now", self.META)  # joined but never finished
        self.assertEqual([(p.user_id, p.rank) for p in self.book.rankings(1, "e")], [(1, 1), (2, 1), (3, 3)])
        self.assertTrue(self.book.archive(1, "e", "Dec", "2026-12", "2026-12-14T00:00:00"))
        self.assertFalse(self.book.archive(1, "e", "Dec", "2026-12", "x"))  # only once
        archived = self.book.archived(1)[0]
        self.assertEqual((archived["title"], archived["entrants"]), ("Dec", 4))
        self.assertEqual([p.rank for p in EntryBook.placements_of(archived)], [1, 1, 3])

    def test_archive_survives_the_entries_being_purged(self):
        self.book.join(1, "e", 1, "now", self.META)
        self.book.put_square(1, "e", 1, 0, {"status": "verified", "evidence_at": 5})
        self.book.finish_if_done(1, "e", 1, 1)
        self.book.archive(1, "e", "Dec", "2026-12", "t")
        self.book.remove_event(1, "e")
        self.assertEqual(self.book.users(1, "e"), [])
        self.assertEqual(len(self.book.archived(1)), 1)  # the winners table is kept

    def test_archive_by_month(self):
        for key, month in (("a", "2026-11"), ("b", "2026-12"), ("c", "2026-12")):
            self.book.join(1, key, 1, "n", {"title": key})
            self.book.archive(1, key, key, month, f"t-{key}")
        self.assertEqual([w["title"] for w in self.book.archived(1, "2026-12")], ["b", "c"])
        self.assertEqual([w["title"] for w in self.book.archived(1)], ["c"])  # default: latest
        self.assertEqual(self.book.archived(1, "2020-01"), [])

    def test_state_is_persisted(self):
        self.book.join(1, "e", 7, "now", self.META)
        self.assertTrue(EntryBook(JsonStore(Path(self.tmp.name) / "state.json")).is_joined(1, "e", 7))


class StaffTests(StoreCase):
    def test_roles_and_individual_users(self):
        staff = StaffRegistry(self.store)
        self.assertFalse(staff.is_staff(1, 10, [5]))
        staff.add(1, "roles", 5)
        staff.add(1, "users", 11)
        self.assertTrue(staff.is_staff(1, 10, [5, 6]))  # has the role
        self.assertTrue(staff.is_staff(1, 11, []))  # named individually
        self.assertFalse(staff.is_staff(1, 12, [6]))
        self.assertFalse(staff.is_staff(2, 10, [5]))  # per server
        self.assertTrue(staff.is_staff(2, 99, [], is_admin=True))  # Manage Server always counts

    def test_config_ids_work_alongside_commands(self):
        staff = StaffRegistry(self.store, {"staff_role_ids": [111], "staff_user_ids": ["222"]})
        self.assertTrue(staff.is_staff(1, 5, [111]))
        self.assertTrue(staff.is_staff(1, 222, []))
        staff.add(1, "roles", 333)
        self.assertEqual(staff.roles(1), {111, 333})

    def test_add_remove_are_idempotent(self):
        staff = StaffRegistry(self.store)
        self.assertTrue(staff.add(1, "roles", 5))
        self.assertFalse(staff.add(1, "roles", 5))
        self.assertTrue(staff.remove(1, "roles", 5))
        self.assertFalse(staff.remove(1, "roles", 5))
        self.assertFalse(staff.is_staff(1, 10, [5]))

    def test_config_ids_cannot_be_removed_by_command(self):
        staff = StaffRegistry(self.store, {"staff_role_ids": [111]})
        self.assertFalse(staff.remove(1, "roles", 111))
        self.assertTrue(staff.is_staff(1, 1, [111]))


class RetentionTests(StoreCase):
    def test_purge_date_is_a_week_after_the_event(self):
        self.assertEqual(purge_date(dt.date(2026, 12, 13), dt.date(2026, 12, 1), 7), dt.date(2026, 12, 20))
        self.assertEqual(purge_date(None, dt.date(2026, 12, 4), 7), dt.date(2027, 1, 7))  # unknown end: month end + 7

    def test_tracked_messages_become_due(self):
        retention = Retention(self.store, 7)
        retention.track(1, 100, 555, dt.date(2026, 12, 20))
        self.assertEqual(retention.due(dt.date(2026, 12, 19)), [])
        self.assertEqual(retention.due(dt.date(2026, 12, 20)), [(1, 100, 555)])
        retention.forget(1, 555)
        self.assertEqual(retention.due(dt.date(2027, 1, 1)), [])

    def test_expired_events_are_purged_with_their_reviews(self):
        retention = Retention(self.store, 7)
        self.book.join(1, "old", 1, "n", {"purge_after": "2026-12-20"})
        self.book.join(1, "new", 1, "n", {"purge_after": "2027-02-01"})
        self.store.set("reviews", "1", "r1", {"event_key": "old", "status": "open"})
        self.store.set("reviews", "1", "r2", {"event_key": "new", "status": "open"})
        removed = retention.purge_expired_data(self.book, dt.date(2026, 12, 21))
        self.assertEqual(removed, [(1, "old")])
        self.assertEqual(self.book.events(1), ["new"])
        self.assertEqual(list(self.store.get("reviews", "1")), ["r2"])

    def test_nothing_is_purged_early(self):
        self.book.join(1, "e", 1, "n", {"purge_after": "2026-12-20"})
        self.assertEqual(Retention(self.store).purge_expired_data(self.book, dt.date(2026, 12, 20)), [(1, "e")])  # on the day
        self.book.join(1, "f", 1, "n", {"purge_after": "2026-12-20"})
        self.assertEqual(Retention(self.store).purge_expired_data(self.book, dt.date(2026, 12, 19)), [])


if __name__ == "__main__":
    unittest.main()
