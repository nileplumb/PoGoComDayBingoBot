import unittest
from datetime import date

from bingobot.verify.judge import PendingSquare, SquareSpec, judge_group, judge_pokemon
from bingobot.verify.screens import FEMALE, MALE, Appraisal, CpReading, GroupCell, GroupScreen

DAYS = [date(2026, 12, 12), date(2026, 12, 13)]


def appraisal(cps=(535,), confident=True, hints=None, caught=None, tag=None, checked=True, gender=MALE, raw=None):
    return Appraisal(
        cp=CpReading(list(cps), {c: 4 for c in cps}, confident),
        species_hints=hints if hints is not None else {"caught_line": "NICKIT", "name": "NICKIT", "candy": "IT"},
        caught_on=caught or [], caught_raw=raw, tag=tag, tag_checked=checked, gender=gender,
    )


def sq(index, low, high, clue=None, species="NICKIT"):
    return SquareSpec(index, species, species, low, high, clue)


class PokemonJudgementTests(unittest.TestCase):
    def test_good_submission_waits_for_the_group_image(self):
        verdict = judge_pokemon(appraisal(), [sq(0, 500, 560)], DAYS)
        self.assertEqual((verdict.outcome, verdict.square), ("pending_group", 0))

    def test_wrong_pokemon_is_rejected_when_the_evidence_is_clear(self):
        v = judge_pokemon(appraisal(hints={"caught_line": "PYUKUMUKU", "candy": "PYUKUMUKU"}), [sq(0, 500, 560)], DAYS)
        self.assertEqual(v.outcome, "reject")
        self.assertIn("PYUKUMUKU", v.reason)

    def test_a_nickname_alone_never_rejects(self):
        v = judge_pokemon(appraisal(hints={"name": "XXL"}), [sq(0, 500, 560)], DAYS)  # renamed Pokémon, single-species day
        self.assertEqual(v.outcome, "review")  # a human can confirm it
        two_species = [sq(0, 500, 560), sq(1, 500, 560, species="SOBBLE")]
        self.assertEqual(judge_pokemon(appraisal(hints={"name": "XXL"}), two_species, DAYS).outcome, "review")

    def test_half_hidden_labels_are_ignored(self):
        v = judge_pokemon(appraisal(hints={"candy": "IT", "caught_line": "NICKIT"}), [sq(0, 500, 560)], DAYS)
        self.assertEqual(v.outcome, "pending_group")  # the garbled 'IT' did not cause a rejection

    def test_cp_confidently_outside_every_range_is_rejected(self):
        v = judge_pokemon(appraisal(cps=(1526,)), [sq(0, 500, 560)], DAYS)
        self.assertEqual(v.outcome, "reject")
        self.assertIn("1526", v.reason)

    def test_uncertain_or_borderline_cp_goes_to_staff(self):
        self.assertEqual(judge_pokemon(appraisal(cps=(1546, 1526), confident=False), [sq(0, 500, 560)], DAYS).outcome, "review")
        self.assertEqual(judge_pokemon(appraisal(cps=(562,)), [sq(0, 500, 560)], DAYS).outcome, "review")  # 2 over the edge
        self.assertEqual(judge_pokemon(appraisal(cps=()), [sq(0, 500, 560)], DAYS).outcome, "review")

    def test_ambiguous_cp_matches_when_any_reading_fits(self):
        v = judge_pokemon(appraisal(cps=(1546, 1526), confident=False), [sq(0, 1500, 1530)], DAYS)
        self.assertEqual((v.outcome, v.square, v.cps), ("pending_group", 0, [1546, 1526]))

    def test_event_day_is_enforced_when_the_date_is_visible(self):
        late = judge_pokemon(appraisal(caught=[date(2026, 12, 4), date(2026, 4, 12)], raw="04/12/2026"), [sq(0, 500, 560)], DAYS)
        self.assertEqual(late.outcome, "reject")
        self.assertIn("04/12/2026", late.reason)
        ok = judge_pokemon(appraisal(caught=[date(2026, 12, 12), date(2026, 12, 12)]), [sq(0, 500, 560)], DAYS)
        self.assertEqual(ok.outcome, "pending_group")
        one_reading = judge_pokemon(appraisal(caught=[date(2026, 12, 4), date(2026, 4, 12)]), [sq(0, 500, 560)], [date(2026, 4, 12)])
        self.assertEqual(one_reading.outcome, "review")  # only one reading is an event day and the format is unknown: staff decide
        both = judge_pokemon(appraisal(caught=[date(2026, 12, 4), date(2026, 4, 12)]), [sq(0, 500, 560)], [date(2026, 4, 12), date(2026, 12, 4)])
        self.assertEqual((both.outcome, both.date_ok), ("pending_group", True))  # both readings are event days, so it can't matter

    def test_the_players_own_date_format_settles_an_ambiguous_date(self):
        ambiguous = appraisal(caught=[date(2026, 12, 4), date(2026, 4, 12)], raw="04/12/2026")
        days = [date(2026, 12, 4)]
        self.assertEqual(judge_pokemon(ambiguous, [sq(0, 500, 560)], days, "dmy").outcome, "pending_group")  # 4 December
        self.assertEqual(judge_pokemon(ambiguous, [sq(0, 500, 560)], days, "mdy").outcome, "reject")  # 12 April: not an event day

    def test_a_date_the_screenshot_proves_is_reported_so_it_can_be_remembered(self):
        a = appraisal(caught=[date(2026, 12, 13)], raw="13/12/2026")
        a.date_order = "dmy"
        v = judge_pokemon(a, [sq(0, 500, 560)], DAYS)
        self.assertEqual((v.outcome, v.date_ok, v.date_order), ("pending_group", True, "dmy"))

    def test_an_unread_date_is_not_counted_as_confirmed(self):
        v = judge_pokemon(appraisal(), [sq(0, 500, 560)], DAYS)
        self.assertEqual((v.outcome, v.date_ok), ("pending_group", False))

    def test_no_icon_on_a_genderless_species_is_not_a_reading_failure(self):
        genderless = SquareSpec(0, "KLINK", "KLINK", 10, 20, MALE, genderless=True)
        v = judge_pokemon(appraisal(cps=(11,), hints={"caught_line": "KLINK"}, gender=None), [genderless], DAYS)
        self.assertEqual(v.outcome, "reject")  # a genderless Pokémon can never satisfy a ♂ clue
        gendered = sq(0, 10, 20, MALE, species="KLINK")
        v = judge_pokemon(appraisal(cps=(11,), hints={"caught_line": "KLINK"}, gender=None), [gendered], DAYS)
        self.assertEqual(v.outcome, "review")  # but on a species that has genders, no icon just means we couldn't see one
        self.assertEqual(judge_pokemon(appraisal(caught=[]), [sq(0, 500, 560)], DAYS).outcome, "pending_group")  # no date shown: group glow decides
        self.assertEqual(judge_pokemon(appraisal(caught=[date(2020, 1, 1)]), [sq(0, 500, 560)], None).outcome, "pending_group")  # unknown event days

    def test_clue_squares_are_used_first_and_must_match(self):
        squares = [sq(0, 500, 560), sq(3, 500, 560, MALE)]
        self.assertEqual(judge_pokemon(appraisal(gender=MALE), squares, DAYS).square, 3)
        self.assertEqual(judge_pokemon(appraisal(gender=None), squares, DAYS).square, 0)  # fits the plain square instead
        only_clue = [sq(3, 500, 560, FEMALE)]
        self.assertEqual(judge_pokemon(appraisal(gender=MALE), only_clue, DAYS).outcome, "reject")
        self.assertEqual(judge_pokemon(appraisal(gender=None), only_clue, DAYS).outcome, "review")  # icon not recognised

    def test_a_gold_record_badge_matches_a_size_clue_just_like_the_teal_one(self):
        xxl = [sq(1, 500, 560, "XXL")]
        for record in (False, True):
            a = appraisal(tag="XXL")
            a.tag_record = record  # a personal record is still an XXL: the colour never changes whether a square matches
            self.assertEqual(judge_pokemon(a, xxl, DAYS).outcome, "pending_group")

    def test_size_tags(self):
        xxl = [sq(1, 500, 560, "XXL")]
        self.assertEqual(judge_pokemon(appraisal(tag="XXL"), xxl, DAYS).outcome, "pending_group")
        self.assertEqual(judge_pokemon(appraisal(tag=None), xxl, DAYS).outcome, "reject")  # XXL always shows a badge
        self.assertEqual(judge_pokemon(appraisal(tag="XXS"), xxl, DAYS).outcome, "reject")
        self.assertEqual(judge_pokemon(appraisal(tag=None, checked=False), xxl, DAYS).outcome, "review")  # couldn't look
        xl = [sq(1, 500, 560, "XL")]
        self.assertEqual(judge_pokemon(appraisal(tag=None), xl, DAYS).outcome, "review")  # unsure XL shows a badge
        self.assertEqual(judge_pokemon(appraisal(tag="XL"), xl, DAYS).outcome, "pending_group")

    def test_no_open_squares(self):
        self.assertEqual(judge_pokemon(appraisal(), [], DAYS).outcome, "reject")

    def test_unreadable_species_on_a_multi_species_card_asks_for_a_new_screenshot(self):
        v = judge_pokemon(appraisal(hints={}), [sq(0, 500, 560), sq(1, 500, 560, species="SOBBLE")], DAYS)
        self.assertEqual((v.outcome, v.square), ("review", None))


class GroupJudgementTests(unittest.TestCase):
    @staticmethod
    def group(*cells):
        return GroupScreen([GroupCell(i // 3, i % 3, cp, True, glow) for i, (cp, glow) in enumerate(cells)])

    def test_same_cp_with_glow_verifies(self):
        r = judge_group(self.group((775, True), (535, True)), [PendingSquare(2, [535], 500, 560)])
        self.assertEqual((r.verified, r.review, r.unmatched), ([2], [], []))

    def test_cp_without_glow_goes_to_staff(self):
        r = judge_group(self.group((535, False)), [PendingSquare(2, [535], 500, 560)])
        self.assertEqual((r.verified, [i for i, _ in r.review]), ([], [2]))

    def test_missing_pokemon_stays_pending_for_a_later_image(self):
        r = judge_group(self.group((775, True)), [PendingSquare(2, [535], 500, 560)])
        self.assertEqual(r.unmatched, [2])

    def test_a_list_cell_confirms_only_one_square(self):
        pending = [PendingSquare(0, [535], 500, 560), PendingSquare(1, [535], 500, 560)]
        one = judge_group(self.group((535, True)), pending)
        self.assertEqual((one.verified, one.unmatched), ([0], [1]))
        two = judge_group(self.group((535, True), (535, True)), pending)
        self.assertEqual(two.verified, [0, 1])

    def test_either_reading_of_an_ambiguous_cp_can_match(self):
        r = judge_group(self.group((1526, True)), [PendingSquare(0, [1546, 1526], 1500, 1530)])
        self.assertEqual(r.verified, [0])

    def test_staff_approved_squares_without_a_cp_match_any_cp_in_range(self):
        r = judge_group(self.group((535, True)), [PendingSquare(0, [], 500, 560)])
        self.assertEqual(r.verified, [0])
        self.assertEqual(judge_group(self.group((900, True)), [PendingSquare(0, [], 500, 560)]).unmatched, [0])

    def test_cp_outside_the_square_range_never_matches(self):
        self.assertEqual(judge_group(self.group((900, True)), [PendingSquare(0, [900], 500, 560)]).unmatched, [0])


if __name__ == "__main__":
    unittest.main()


class GroupConfirmationWithoutGlowTests(unittest.TestCase):
    def cells(self, *items):
        return GroupScreen([GroupCell(i // 3, i % 3, cp, True, glow, shiny) for i, (cp, glow, shiny) in enumerate(items)])

    def test_a_confirmed_date_plus_the_same_cp_verifies_without_any_glow(self):
        r = judge_group(self.cells((535, False, False)), [PendingSquare(0, [535], 500, 560, date_ok=True)])
        self.assertEqual((r.verified, r.review), ([0], []))  # multi-day events never show the same-day glow

    def test_without_a_date_or_a_glow_staff_decide(self):
        r = judge_group(self.cells((535, False, False)), [PendingSquare(0, [535], 500, 560)])
        self.assertEqual((r.verified, [i for i, _ in r.review]), ([], [0]))

    def test_the_glow_can_stand_in_when_the_date_was_unreadable(self):
        r = judge_group(self.cells((535, True, False)), [PendingSquare(0, [535], 500, 560)])
        self.assertEqual(r.verified, [0])

    def test_a_shinys_cyan_sprite_is_never_a_glow(self):
        r = judge_group(self.cells((535, True, True)), [PendingSquare(0, [535], 500, 560)])
        self.assertEqual((r.verified, [i for i, _ in r.review]), ([], [0]))

    def test_a_changed_cp_still_does_not_match_even_with_a_confirmed_date(self):
        r = judge_group(self.cells((561, False, False)), [PendingSquare(0, [535], 500, 560, date_ok=True)])
        self.assertEqual((r.verified, r.unmatched), ([], [0]))  # powered up since: the list no longer shows that CP
