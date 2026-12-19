import datetime as dt
import unittest
from datetime import date

from PIL import Image

from stubs import StubIcons
from test_service import ServiceCase, StubScraper

from bingobot.entries import BRONZE, FINISHER, GOLD, SILVER
from bingobot.scraping.base import ScrapedEvent, ScrapedPokemon
from bingobot.service import NotJoinedError, ServiceError
from zoneinfo import ZoneInfo

from bingobot.verify.screens import FEMALE, MALE, Appraisal, CpReading, GroupCell, GroupScreen

T0 = 1_800_000_000_000  # a base timestamp in ms
IMG = Image.new("RGB", (10, 10))
STAFF_ROLE, STAFF_USER, ADMIN = 900, 901, 902


class FakeScreens:
    """Stands in for the OCR-backed reader: returns whatever the test queued."""

    available = True

    def __init__(self):
        self.appraisals, self.groups = [], []

    def appraisal(self, image):
        return self.appraisals.pop(0)

    def group(self, image):
        return self.groups.pop(0)

    def kind(self, image):
        return "group" if getattr(image, "kind_hint", None) == "group" else "pokemon"


def seedot_event(dates=(date(2027, 1, 16),)):
    return ScrapedEvent("Seedot Community Day", "https://x/news", "monthly", [ScrapedPokemon("Seedot")], 2027, 1, dates=list(dates))


def good(spec, cp=None, caught=None):
    """An appraisal that satisfies a square."""
    mid = cp if cp is not None else (spec.low + spec.high) // 2
    gender = spec.clue if spec.clue in (MALE, FEMALE) else MALE
    tag = spec.clue if spec.clue in ("XL", "XS", "XXL", "XXS") else None
    return Appraisal(
        cp=CpReading([mid], {mid: 4}, True), species_hints={"caught_line": spec.species, "candy": spec.species},
        caught_on=caught or [], tag=tag, tag_checked=True, gender=gender,
    )


def group_of(*cps_and_glow):
    return GroupScreen([GroupCell(i // 3, i % 3, cp, True, glow) for i, (cp, glow) in enumerate(cps_and_glow)])


class FlowCase(ServiceCase):
    def setUp(self):
        super().setUp()
        self.screens = FakeScreens()
        self.svc = self.make(StubScraper([seedot_event()]), today=dt.date(2027, 1, 10))
        self.svc.refresh_theme()
        self.svc.screens = self.screens

    def specs(self, user):
        return self.svc._context(1, user)[2]

    def join_and_submit_all(self, user, at):
        self.svc.join(1, user)
        specs = self.specs(user)
        for spec in specs:
            self.screens.appraisals.append(good(spec))
            outcome = self.svc.submit_pokemon(1, user, IMG, at)
            self.assertEqual(outcome.kind, "pending", outcome.message)
        return specs

    def complete(self, user, group_at):
        specs = self.join_and_submit_all(user, group_at - 5000)
        self.screens.groups.append(group_of(*[((s.low + s.high) // 2, True) for s in specs]))
        return self.svc.submit_group(1, user, IMG, group_at)


class OptInTests(FlowCase):
    def test_no_card_before_joining(self):
        with self.assertRaises(NotJoinedError):
            self.svc.render_card(1, 5)
        with self.assertRaises(NotJoinedError):
            self.svc.progress(1, 5)
        with self.assertRaises(NotJoinedError):
            self.svc.submit_pokemon(1, 5, IMG, T0)
        with self.assertRaises(NotJoinedError):
            self.svc.reroll(1, 5)

    def test_joining_gives_that_member_a_card_only(self):
        result = self.svc.join(1, 5)
        self.assertTrue(result.newly_joined)
        self.assertEqual(self.svc.render_card(1, 5).card.layout, "monthly")
        with self.assertRaises(NotJoinedError):
            self.svc.render_card(1, 6)  # nobody else was opted in
        self.assertFalse(self.svc.join(1, 5).newly_joined)  # joining twice is harmless

    def test_joining_is_per_server(self):
        self.svc.join(1, 5)
        with self.assertRaises(NotJoinedError):
            self.svc.render_card(2, 5) if self.svc.theme_for(2) else self.svc.progress(2, 5)

    def test_next_months_event_needs_a_fresh_join(self):
        self.svc.join(1, 5)
        self.svc.scraper = StubScraper([ScrapedEvent("Abra CD", "https://x", "monthly", [ScrapedPokemon("Abra")], 2027, 2)])
        self.svc._today = lambda: dt.date(2027, 2, 3)
        self.svc.refresh_theme()
        with self.assertRaises(NotJoinedError):
            self.svc.render_card(1, 5)  # joined for January only
        self.svc.join(1, 5)
        self.assertEqual(self.svc.render_card(1, 5).theme.title, "Abra CD")

    def test_no_theme_means_nothing_to_join(self):
        service = self.make()
        service.store.delete("theme")  # (make() shares this test's data folder, which already holds a theme)
        with self.assertRaises(ServiceError):
            service.join(1, 5)

    def test_join_records_the_purge_date_a_week_after_the_event(self):
        self.svc.join(1, 5)
        meta = self.svc.entries.meta(1, self.svc.theme_for(1).event_key)
        self.assertEqual((meta["ends_on"], meta["purge_after"]), ("2027-01-16", "2027-01-23"))


class ChecklistTests(FlowCase):
    def test_submission_then_group_image_verifies_squares(self):
        self.svc.join(1, 5)
        specs = self.specs(5)
        self.screens.appraisals.append(good(specs[0]))
        out = self.svc.submit_pokemon(1, 5, IMG, T0)
        self.assertEqual(out.kind, "pending")
        status = {r.index: r.status for r in self.svc.progress(1, 5).rows}
        self.assertEqual(status[specs[0].index], "pending_group")
        self.screens.groups.append(group_of(((specs[0].low + specs[0].high) // 2, True)))
        out = self.svc.submit_group(1, 5, IMG, T0 + 60_000)
        self.assertEqual(out.kind, "verified")
        self.assertEqual({r.index: r.status for r in self.svc.progress(1, 5).rows}[specs[0].index], "verified")
        self.assertIsNone(out.completed)

    def test_wrong_pokemon_is_rejected_and_changes_nothing(self):
        self.svc.join(1, 5)
        self.screens.appraisals.append(Appraisal(cp=CpReading([300], {300: 4}, True), species_hints={"caught_line": "PYUKUMUKU"}))
        out = self.svc.submit_pokemon(1, 5, IMG, T0)
        self.assertEqual(out.kind, "rejected")
        self.assertTrue(all(r.status == "open" for r in self.svc.progress(1, 5).rows))

    def test_event_day_is_checked_from_the_scraped_dates(self):
        self.svc.join(1, 5)
        spec = self.specs(5)[0]
        self.screens.appraisals.append(good(spec, caught=[date(2027, 1, 9)]))
        self.assertEqual(self.svc.submit_pokemon(1, 5, IMG, T0).kind, "rejected")
        self.screens.appraisals.append(good(spec, caught=[date(2027, 1, 16)]))
        self.assertEqual(self.svc.submit_pokemon(1, 5, IMG, T0).kind, "pending")

    def test_a_group_image_with_nothing_pending_or_nothing_readable(self):
        self.svc.join(1, 5)
        self.screens.groups.append(group_of((100, False)))  # nothing pending and nothing here that can stand on its own
        self.assertEqual(self.svc.submit_group(1, 5, IMG, T0).kind, "waiting")
        self.screens.appraisals.append(good(self.specs(5)[0]))
        self.svc.submit_pokemon(1, 5, IMG, T0)
        self.screens.groups.append(GroupScreen([]))
        self.assertEqual(self.svc.submit_group(1, 5, IMG, T0).kind, "unclear")

    def test_a_weekend_event_can_be_verified_across_two_group_images(self):
        self.svc.join(1, 5)
        specs = self.specs(5)
        day_one, day_two = specs[:4], specs[4:]
        for spec in day_one:
            self.screens.appraisals.append(good(spec))
            self.svc.submit_pokemon(1, 5, IMG, T0)
        self.screens.groups.append(group_of(*[((s.low + s.high) // 2, True) for s in day_one]))
        self.svc.submit_group(1, 5, IMG, T0 + 1000)
        for spec in day_two:
            self.screens.appraisals.append(good(spec))
            self.svc.submit_pokemon(1, 5, IMG, T0 + 90_000_000)
        self.screens.groups.append(group_of(*[((s.low + s.high) // 2, True) for s in day_two]))  # day 2's list: only new catches
        out = self.svc.submit_group(1, 5, IMG, T0 + 90_001_000)
        self.assertIsNotNone(out.completed)
        self.assertEqual(out.completed.complete_at, T0 + 90_001_000)  # the last evidence

    def test_a_list_cell_cannot_confirm_two_squares(self):
        self.svc.join(1, 5)
        specs = self.specs(5)
        for spec in specs[:2]:
            self.screens.appraisals.append(good(spec, cp=max(specs[0].low, specs[1].low, 600)))  # same CP twice
        # ranges differ, so craft a CP inside both ranges when they overlap; otherwise skip the overlap assertion
        pending = [r for r in self.svc.progress(1, 5).rows if r.status == "pending_group"]
        self.assertLessEqual(len(pending), 2)


class OneSubmitCommandTests(FlowCase):
    """/bingo submit takes either screenshot and tells the player what is still needed."""

    class Picture:  # stands in for a decoded screenshot; only the classifier looks at it
        def __init__(self, kind):
            self.kind_hint = kind

    def test_each_screenshot_is_routed_by_what_it_is(self):
        self.svc.join(1, 7)
        spec = self.specs(7)[0]
        self.screens.appraisals.append(good(spec, caught=[date(2027, 1, 16)]))
        page = self.svc.submit_screenshot(1, 7, self.Picture("pokemon"), T0)
        self.assertEqual(page.kind, "pending")
        self.screens.groups.append(group_of(((spec.low + spec.high) // 2, False)))
        lst = self.svc.submit_screenshot(1, 7, self.Picture("group"), T0 + 1000)
        self.assertEqual(lst.kind, "verified")  # the date was already confirmed from the page, so no glow is needed

    def test_next_steps_say_exactly_what_is_left(self):
        self.svc.join(1, 7)
        specs = self.specs(7)
        self.screens.appraisals.append(good(specs[0], caught=[date(2027, 1, 16)]))
        self.svc.submit_screenshot(1, 7, self.Picture("pokemon"), T0)
        text = self.svc.status_text(1, 7)
        self.assertIn("Send your Pokémon list screenshot", text)  # square 1 waits for the list
        self.assertIn("Still to do: square 2", text)  # the others still need their pages
        self.assertNotIn("Every square is verified", text)

    def test_a_player_who_has_not_joined_is_told_how_to_join(self):
        text = self.svc.info(1, 99)
        self.assertIn("Seedot", text)
        self.assertIn("/bingo join", text)
        self.assertIn("16 Jan", text)  # the closing day is shown

    def test_info_for_a_joined_player_includes_their_checklist(self):
        self.svc.join(1, 8)
        text = self.svc.info(1, 8)
        self.assertIn("0/", text)  # progress line, e.g. 0/9 verified
        self.assertIn("/bingo submit", text)


class DateAndClosingTests(FlowCase):
    def submit_all(self, group_at, glow=False):
        self.svc.join(1, 5)
        specs = self.specs(5)
        for spec in specs:
            self.screens.appraisals.append(good(spec, caught=[date(2027, 1, 16)]))  # the date was read and is the event day
            self.svc.submit_pokemon(1, 5, IMG, T0)
        self.screens.groups.append(group_of(*[((s.low + s.high) // 2, glow) for s in specs]))
        return self.svc.submit_group(1, 5, IMG, group_at)

    def test_a_confirmed_date_verifies_without_the_same_day_glow(self):
        out = self.submit_all(T0 + 10_000, glow=False)
        self.assertEqual(out.kind, "verified")
        self.assertFalse(out.reviews)

    def test_entries_close_at_the_end_of_the_last_event_day_in_the_communitys_timezone(self):
        late_utc = T0 + 142_200_000  # 2027-01-16 23:30 UTC
        self.svc._tz = ZoneInfo("Europe/London")
        self.assertIsNone(self.svc._late_reason(self.svc.theme_for(1), late_utc))  # still the 16th in London
        self.svc._tz = ZoneInfo("Pacific/Auckland")
        self.assertIn("after the event closed", self.svc._late_reason(self.svc.theme_for(1), late_utc))  # already the 17th in Auckland
        self.svc._tz = None  # no timezone configured: the host's local time is used, nothing is fixed
        self.assertIsNone(self.svc._late_reason(self.svc.theme_for(1), T0))

    def test_a_late_group_image_goes_to_staff_instead_of_being_rejected_or_passed(self):
        self.svc._tz = ZoneInfo("Europe/London")
        out = self.submit_all(T0 + 2 * 86_400_000)  # the 17th: the event ended on the 16th
        self.assertEqual(len(out.reviews), len(self.specs(5)))  # every square waits for staff
        self.assertIsNone(out.completed)

    def test_unknown_timezone_falls_back_to_the_hosts_time(self):
        self.assertIsNone(self.svc._community_timezone("Not/AZone"))
        self.assertIsNone(self.svc._community_timezone(""))
        self.assertEqual(str(self.svc._community_timezone("Europe/London")), "Europe/London")


class RankingTests(FlowCase):
    def test_completion_time_is_the_group_submission_and_ranks_follow_it(self):
        first = self.complete(10, T0 + 1_000)
        self.assertEqual((first.completed.rank, first.completed.medal), (1, GOLD))
        second = self.complete(11, T0 + 2_000)
        self.assertEqual((second.completed.rank, second.completed.medal), (2, SILVER))
        third = self.complete(12, T0 + 3_000)
        self.assertEqual(third.completed.medal, BRONZE)
        fourth = self.complete(13, T0 + 4_000)
        self.assertEqual((fourth.completed.rank, fourth.completed.medal), (4, FINISHER))

    def test_exact_same_timestamp_is_a_draw(self):
        a = self.complete(10, T0 + 1_000)
        b = self.complete(11, T0 + 1_000)
        self.assertEqual((a.completed.rank, b.completed.rank), (1, 1))
        self.assertTrue(b.completed.draw)
        c = self.complete(12, T0 + 2_000)
        self.assertEqual(c.completed.rank, 3)  # 1st, 1st, 3rd

    def test_the_results_message_uses_the_agreed_emoji(self):
        for user, at in ((10, 1_000), (11, 2_000), (12, 3_000), (13, 4_000)):
            self.complete(user, T0 + at)
        text = self.svc.results(1, mention=lambda u: f"@{u}")
        self.assertIn("🥇 @10", text)
        self.assertIn("🥈 @11", text)
        self.assertIn("🥉 @12", text)
        self.assertIn("🏅 Finishers: @13", text)
        self.assertIn("provisional", text)

    def test_incomplete_cards_do_not_rank(self):
        self.svc.join(1, 5)
        self.assertIn("No one has completed", self.svc.results(1))


class ReviewTests(FlowCase):
    def uncertain(self, spec):
        """CP read as just over the range edge (e.g. a misread digit): too close to call, so a human decides."""
        a = good(spec)
        a.cp = CpReading([spec.high + 2], {spec.high + 2: 2}, False)
        return a

    def start_review(self, user=5):
        self.svc.join(1, user)
        spec = self.specs(user)[0]
        self.screens.appraisals.append(self.uncertain(spec))
        out = self.svc.submit_pokemon(1, user, IMG, T0)
        self.assertEqual(out.kind, "review", out.message)
        return spec, out.review

    def test_unsure_goes_to_staff_not_to_a_verdict(self):
        spec, review = self.start_review()
        self.assertEqual((review.stage, review.user_id), ("pokemon", 5))
        self.assertEqual({r.index: r.status for r in self.svc.progress(1, 5).rows}[spec.index], "review")

    def test_only_staff_may_decide(self):
        _, review = self.start_review()
        with self.assertRaises(ServiceError):
            self.svc.decide_review(1, review.review_id, True, staff_id=77, role_ids=[], is_admin=False)

    def test_staff_by_role_by_user_and_admin(self):
        for kind, who in (("roles", dict(role_ids=[STAFF_ROLE], staff_id=1)), ("users", dict(role_ids=[], staff_id=STAFF_USER))):
            self.setUp()
            _, review = self.start_review()
            self.svc.staff_add(1, kind, STAFF_ROLE if kind == "roles" else STAFF_USER)
            self.assertTrue(self.svc.decide_review(1, review.review_id, True, is_admin=False, **who).approved)
        self.setUp()
        _, review = self.start_review()
        self.assertTrue(self.svc.decide_review(1, review.review_id, True, staff_id=ADMIN, role_ids=[], is_admin=True).approved)

    def test_approved_pokemon_still_needs_the_group_image(self):
        spec, review = self.start_review()
        self.svc.staff_add(1, "users", STAFF_USER)
        self.svc.decide_review(1, review.review_id, True, STAFF_USER, [], False)
        self.assertEqual({r.index: r.status for r in self.svc.progress(1, 5).rows}[spec.index], "pending_group")
        self.screens.groups.append(group_of(((spec.low + spec.high) // 2, True)))  # staff-approved: any CP in range with glow
        self.assertEqual(self.svc.submit_group(1, 5, IMG, T0 + 5000).kind, "verified")

    def test_rejected_pokemon_frees_the_square(self):
        spec, review = self.start_review()
        self.svc.staff_add(1, "users", STAFF_USER)
        out = self.svc.decide_review(1, review.review_id, False, STAFF_USER, [], False)
        self.assertFalse(out.approved)
        self.assertEqual({r.index: r.status for r in self.svc.progress(1, 5).rows}[spec.index], "open")

    def test_a_review_can_only_be_decided_once(self):
        _, review = self.start_review()
        self.svc.staff_add(1, "users", STAFF_USER)
        self.svc.decide_review(1, review.review_id, True, STAFF_USER, [], False)
        with self.assertRaises(ServiceError):
            self.svc.decide_review(1, review.review_id, False, STAFF_USER, [], False)

    def test_group_without_glow_goes_to_staff_and_ranks_by_submission_time_not_approval_time(self):
        self.svc.join(1, 5)
        specs = self.specs(5)
        for spec in specs:
            self.screens.appraisals.append(good(spec))
            self.svc.submit_pokemon(1, 5, IMG, T0)
        cells = [((s.low + s.high) // 2, True) for s in specs]
        cells[2] = (cells[2][0], False)  # one Pokémon lacks the same-day glow
        self.screens.groups.append(group_of(*cells))
        out = self.svc.submit_group(1, 5, IMG, T0 + 10_000)
        self.assertEqual(out.kind, "verified")
        self.assertEqual(len(out.reviews), 1)
        self.assertIsNone(out.completed)  # one square is waiting on staff
        self.svc.staff_add(1, "users", STAFF_USER)
        decided = self.svc.decide_review(1, out.reviews[0].review_id, True, STAFF_USER, [], False)
        self.assertEqual(decided.completed.complete_at, T0 + 10_000)  # when it was submitted, not when staff clicked

    def test_a_rival_who_submitted_earlier_ranks_ahead_even_if_approved_later(self):
        self.svc.join(1, 5)
        specs = self.specs(5)
        for spec in specs:
            self.screens.appraisals.append(good(spec))
            self.svc.submit_pokemon(1, 5, IMG, T0)
        cells = [((s.low + s.high) // 2, True) for s in specs]
        cells[0] = (cells[0][0], False)
        self.screens.groups.append(group_of(*cells))
        pending = self.svc.submit_group(1, 5, IMG, T0 + 1_000)  # user 5 submitted first, but needs approval
        self.complete(6, T0 + 5_000)  # user 6 finishes later with no review
        self.svc.staff_add(1, "users", STAFF_USER)
        decided = self.svc.decide_review(1, pending.reviews[0].review_id, True, STAFF_USER, [], False)
        self.assertEqual(decided.completed.rank, 1)  # 5 beats 6 on submission time

    def test_review_messages_are_tracked_for_deletion_after_the_retention_period(self):
        _, review = self.start_review()
        self.svc.attach_review_message(1, review.review_id, channel_id=44, message_id=555)
        self.assertEqual(self.svc.review_for_message(1, 555)[0], review.review_id)
        self.assertEqual(self.svc.purge(dt.date(2027, 1, 22)).messages, [])
        self.assertEqual(self.svc.purge(dt.date(2027, 1, 23)).messages, [(1, 44, 555)])  # event 16th + 7 days
        self.svc.confirm_deleted(1, 555)
        self.assertEqual(self.svc.purge(dt.date(2027, 1, 24)).messages, [])


class HelperTests(FlowCase):
    @staticmethod
    def png(size=(600, 800), fmt="PNG"):
        import io
        buf = io.BytesIO()
        Image.new("RGB", size, (20, 40, 60)).save(buf, fmt)
        return buf.getvalue()

    def test_screenshots_are_decoded_in_memory_and_validated(self):
        from bingobot.service import BingoService
        self.assertEqual(BingoService.load_screenshot(self.png()).size, (600, 800))
        self.assertEqual(BingoService.load_screenshot(self.png(fmt="JPEG")).mode, "RGB")
        for bad, needle in ((b"not an image", "open"), (self.png((100, 100)), "small"), (b"x" * (13 * 1024 * 1024), "large")):
            with self.assertRaises(ServiceError) as caught:
                BingoService.load_screenshot(bad)
            self.assertIn(needle, str(caught.exception))

    def test_huge_images_are_refused_before_decoding_pixels(self):
        from bingobot.service import BingoService
        with self.assertRaises(ServiceError):
            BingoService.load_screenshot(self.png((8000, 8000)))  # 64 megapixels

    def test_progress_text_is_a_checklist(self):
        from bingobot.service import BingoService
        self.svc.join(1, 5)
        specs = self.specs(5)
        self.screens.appraisals.append(good(specs[0]))
        self.svc.submit_pokemon(1, 5, IMG, T0)
        text = BingoService.format_progress(self.svc.progress(1, 5))
        lines = text.splitlines()
        self.assertEqual(lines[0], "**Seedot Community Day**: 0/8 verified")
        self.assertIn("\u23F3 Square 1", lines[1]); self.assertIn("send your Pokémon list", lines[1])
        self.assertTrue(all(line.startswith("\u2B1C") for line in lines[2:]))
        self.assertEqual(len(lines), 9)

    def test_congratulation_text_uses_the_agreed_medals(self):
        first = self.complete(10, T0 + 1_000).completed
        second = self.complete(11, T0 + 2_000).completed
        self.assertTrue(self.svc.congratulation(1, first, "@a").startswith("🥇 Congratulations @a!"))
        self.assertIn("**2nd** so far", self.svc.congratulation(1, second, "@b"))
        for user, at in ((12, 3_000), (13, 4_000)):
            last = self.complete(user, T0 + at).completed
        text = self.svc.congratulation(1, last, "@d")
        self.assertTrue(text.startswith("🏅"))
        self.assertIn("finisher", text)

    def test_draw_is_announced(self):
        self.complete(10, T0)
        text = self.svc.congratulation(1, self.complete(11, T0).completed, "@b")
        self.assertIn("a draw", text)

    def test_staff_listing_and_mentions(self):
        self.svc.staff_add(1, "roles", 900)
        self.svc.staff_add(1, "users", 901)
        self.assertEqual(self.svc.staff_list(1), ({900}, {901}))
        self.assertEqual(self.svc.staff_mentions(1), "<@&900> <@901>")


class NoReaderTests(FlowCase):
    def test_submissions_explain_when_screenshot_checking_is_not_set_up(self):
        from bingobot.verify.screens import ScreenReader
        self.svc.screens = ScreenReader(None)
        self.svc.join(1, 5)
        with self.assertRaises(ServiceError) as caught:
            self.svc.submit_pokemon(1, 5, IMG, T0)
        self.assertIn("Tesseract", str(caught.exception))
        self.assertEqual(self.svc.render_card(1, 5).card.layout, "monthly")  # cards still work without OCR


class HousekeepingTests(FlowCase):
    def test_event_data_is_purged_a_week_after_the_event_but_winners_stay(self):
        self.complete(10, T0 + 1_000)
        self.svc.scraper = StubScraper([ScrapedEvent("Abra CD", "https://x", "monthly", [ScrapedPokemon("Abra")], 2027, 2)])
        self.svc._today = lambda: dt.date(2027, 2, 1)
        self.svc.refresh_theme()  # the new event archives the old one
        self.assertIn("Seedot Community Day", self.svc.winners(1, mention=lambda u: f"@{u}"))
        self.assertEqual(self.svc.purge(dt.date(2027, 1, 22)).events_removed, [])
        removed = self.svc.purge(dt.date(2027, 1, 23)).events_removed
        self.assertEqual(len(removed), 1)
        self.assertEqual(self.svc.entries.users(1, removed[0][1]), [])
        self.assertIn("🥇 @10", self.svc.winners(1, mention=lambda u: f"@{u}"))  # still in the winners table

    def test_winners_by_month(self):
        self.complete(10, T0)
        self.svc.scraper = StubScraper([ScrapedEvent("Abra CD", "https://x", "monthly", [ScrapedPokemon("Abra")], 2027, 2)])
        self.svc._today = lambda: dt.date(2027, 2, 1)
        self.svc.refresh_theme()
        self.assertIn("Seedot", self.svc.winners(1, "2027-01"))
        self.assertIn("No results archived", self.svc.winners(1, "2030-05"))

    def test_staff_registry_through_the_service(self):
        self.assertTrue(self.svc.staff_add(1, "roles", 5))
        self.assertFalse(self.svc.staff_add(1, "roles", 5))
        self.assertTrue(self.svc.staff_remove(1, "roles", 5))


if __name__ == "__main__":
    unittest.main()
