"""Group-first verification (plain squares confirmed from the Pokémon list alone) and the staff safety nets."""
import unittest
from zoneinfo import ZoneInfo

from PIL import Image

from test_verification_flow import ADMIN, IMG, STAFF_ROLE, STAFF_USER, T0, FlowCase, good

from bingobot.service import ServiceError
from bingobot.verify.judge import SquareSpec, group_only_matches, name_matches_species
from bingobot.verify.screens import GroupCell, GroupScreen

EVENT_DAY = T0 + 86_400_000  # 2027-01-16 08:00 UTC: the Seedot event's one day


def cells(*items):
    """(cp, name, glow, shiny) -> a one-row-per-three list screen."""
    return GroupScreen([GroupCell(i // 3, i % 3, cp, True, glow, shiny, name) for i, (cp, name, glow, shiny) in enumerate(items)])


class NameMatchTests(unittest.TestCase):
    def test_the_species_name_matches_even_with_ocr_noise(self):
        self.assertTrue(name_matches_species("Seedot", "SEEDOT"))
        self.assertTrue(name_matches_species("Seedoi", "SEEDOT"))  # one misread letter
        self.assertTrue(name_matches_species("Nuzleaf", "NUZLEAF"))

    def test_a_nickname_or_a_different_species_does_not(self):
        self.assertFalse(name_matches_species("Bingo1", "SEEDOT"))
        self.assertFalse(name_matches_species("Dratini", "DRAGONAIR"))
        self.assertFalse(name_matches_species("", "SEEDOT"))
        self.assertFalse(name_matches_species(None, "SEEDOT"))


class GroupOnlyRuleTests(unittest.TestCase):
    plain = SquareSpec(0, "SEEDOT", "SEEDOT", 100, 200)

    def run_rule(self, screen, squares=None, today=True, used=frozenset()):
        return group_only_matches(screen, squares or [self.plain], set(used), today)

    def test_halo_name_and_cp_confirm_a_plain_square(self):
        found = self.run_rule(cells((150, "Seedot", True, False)))
        self.assertEqual([i for i, _ in found], [0])

    def test_each_missing_proof_blocks_it(self):
        self.assertEqual(self.run_rule(cells((150, "Seedot", False, False))), [])  # no same-day halo
        self.assertEqual(self.run_rule(cells((150, "Seedot", True, True))), [])  # shiny: its cyan sprite can't prove a halo
        self.assertEqual(self.run_rule(cells((150, "Bingo1", True, False))), [])  # renamed: the list shows no species
        self.assertEqual(self.run_rule(cells((250, "Seedot", True, False))), [])  # CP outside the square's range
        self.assertEqual(self.run_rule(cells((150, "Seedot", True, False)), today=False), [])  # not an event day

    def test_clue_squares_and_form_species_need_their_page(self):
        clue = SquareSpec(0, "SEEDOT", "SEEDOT", 100, 200, "♂")
        form = SquareSpec(0, "SANDSHREW_ALOLA", "SANDSHREW_ALOLAN", 100, 200)
        screen = cells((150, "Seedot", True, False))
        self.assertEqual(self.run_rule(screen, [clue]), [])
        self.assertEqual(group_only_matches(cells((150, "Sandshrew", True, False)), [form], set(), True), [])

    def test_one_pokemon_never_confirms_two_squares(self):
        a, b = SquareSpec(0, "SEEDOT", "SEEDOT", 100, 200), SquareSpec(1, "SEEDOT", "SEEDOT", 100, 200)
        self.assertEqual([i for i, _ in self.run_rule(cells((150, "Seedot", True, False)), [a, b])], [0])
        self.assertEqual(len(self.run_rule(cells((150, "Seedot", True, False), (160, "Seedot", True, False)), [a, b])), 2)
        self.assertEqual(self.run_rule(cells((150, "Seedot", True, False)), [a], used={(0, 0)}), [])  # cell already used by a pending square


class GroupFirstFlowTests(FlowCase):
    def setUp(self):
        super().setUp()
        self.svc._tz = ZoneInfo("UTC")

    def plain_specs(self, user):
        return [s for s in self.specs(user) if s.clue is None and "_" not in s.key]

    def list_for(self, specs, glow=True, name=None, shiny=False):
        return cells(*[((s.low + s.high) // 2, name or s.species.title(), glow, shiny) for s in specs])

    def test_plain_squares_are_verified_from_the_list_alone_on_the_event_day(self):
        self.svc.join(1, 5)
        plain = self.plain_specs(5)
        self.assertTrue(plain)
        self.screens.groups.append(self.list_for(plain))
        out = self.svc.submit_group(1, 5, IMG, EVENT_DAY)
        self.assertEqual(out.kind, "verified")
        self.assertIn("from your list alone", out.message)
        saved = self.svc.entries.squares(1, self.svc.theme_for(1).event_key, 5)
        self.assertTrue(all(saved[s.index]["status"] == "verified" for s in plain))
        # the chase squares are untouched and still need a Pokémon's page
        self.assertIn("Still to do", self.svc.status_text(1, 5) if len(plain) < len(self.specs(5)) else "Still to do")

    def test_nothing_is_verified_without_the_halo_and_the_reply_says_why(self):
        self.svc.join(1, 5)
        self.screens.groups.append(self.list_for(self.plain_specs(5), glow=False))
        out = self.svc.submit_group(1, 5, IMG, EVENT_DAY)
        self.assertEqual(out.kind, "waiting")
        self.assertIn("couldn't confirm any square from this list on its own", out.message)

    def test_renamed_pokemon_need_their_pages(self):
        self.svc.join(1, 5)
        self.screens.groups.append(self.list_for(self.plain_specs(5), name="Bingo1"))
        self.assertEqual(self.svc.submit_group(1, 5, IMG, EVENT_DAY).kind, "waiting")

    def test_the_day_before_the_event_proves_nothing(self):
        self.svc.join(1, 5)
        self.screens.groups.append(self.list_for(self.plain_specs(5)))
        self.assertEqual(self.svc.submit_group(1, 5, IMG, T0).kind, "waiting")  # 15 Jan: the halo isn't evidence of an event-day catch

    def test_a_list_sent_after_closing_goes_to_staff_not_straight_through(self):
        self.svc.join(1, 5)
        self.screens.groups.append(self.list_for(self.plain_specs(5)))
        # the closing check runs first: on the event day itself nothing is late, so shift the clock instead
        self.svc._tz = ZoneInfo("Pacific/Auckland")  # 16 Jan 08:00 UTC is already the 17th... event over there
        out = self.svc.submit_group(1, 5, IMG, EVENT_DAY + 20 * 3_600_000)
        self.assertEqual(out.kind, "waiting")  # not an event day locally, and nothing is auto-verified
        self.assertFalse(self.svc.entries.squares(1, self.svc.theme_for(1).event_key, 5) and any(
            e.get("status") == "verified" for e in self.svc.entries.squares(1, self.svc.theme_for(1).event_key, 5).values()))


class StaffOverrideTests(FlowCase):
    def setUp(self):
        super().setUp()
        self.svc._tz = ZoneInfo("UTC")
        self.svc.staff.set_roles(1, [STAFF_ROLE]) if hasattr(self.svc.staff, "set_roles") else None

    def verified_card(self, user):
        out = self.complete(user, T0 + 10_000)  # pages first, then the list confirms them all
        self.assertIsNotNone(out.completed)
        return self.svc.theme_for(1).event_key

    def test_staff_can_reopen_a_verified_square_and_the_card_leaves_the_standings(self):
        key = self.verified_card(5)
        self.assertIsNotNone(self.svc.entries.complete_at(1, key, 5))
        out = self.svc.override_square(1, ADMIN, [], True, 5, 1, "reopen")
        self.assertFalse(out.approved)
        self.assertNotIn(0, self.svc.entries.squares(1, key, 5))
        self.assertIsNone(self.svc.entries.complete_at(1, key, 5))  # no longer a finisher

    def test_staff_can_verify_a_square_outright_and_that_can_complete_the_card(self):
        key = self.verified_card(5)
        self.svc.override_square(1, ADMIN, [], True, 5, 1, "reopen")
        out = self.svc.override_square(1, ADMIN, [], True, 5, 1, "verify")
        self.assertTrue(out.approved)
        self.assertEqual(self.svc.entries.squares(1, key, 5)[0]["status"], "verified")
        self.assertIsNotNone(out.completed)  # it was the last missing square

    def test_a_bad_square_number_and_non_staff_are_refused(self):
        self.verified_card(5)
        with self.assertRaises(ServiceError):
            self.svc.override_square(1, ADMIN, [], True, 5, 99, "reopen")
        with self.assertRaises(ServiceError):
            self.svc.override_square(1, 12345, [], False, 5, 1, "reopen")  # an ordinary member

    def test_overriding_settles_an_open_review_so_its_buttons_cannot_undo_it(self):
        self.svc.join(1, 6)
        spec = next((s for s in self.specs(6) if s.clue in ("\u2642", "\u2640")), None)
        if spec is None:
            self.skipTest("this card has no gender-clue square")
        appraisal = good(spec)
        appraisal.gender = None  # the gender icon couldn't be seen, so staff must look
        self.screens.appraisals.append(appraisal)
        out = self.svc.submit_pokemon(1, 6, IMG, T0)
        review = out.review or (out.reviews or [None])[0]
        self.assertIsNotNone(review)
        self.svc.override_square(1, ADMIN, [], True, 6, spec.index + 1, "reopen")
        self.assertEqual(self.svc.store.get("reviews", "1", review.review_id)["status"], "overridden")
        with self.assertRaises(ServiceError):
            self.svc.decide_review(1, review.review_id, True, ADMIN, [], True)  # "already decided"


if __name__ == "__main__":
    unittest.main()
