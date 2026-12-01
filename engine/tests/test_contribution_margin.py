#!/usr/bin/env python3
"""tests/test_contribution_margin.py — proof that the MMM target is real contribution margin.

The old model was ``contribution_margin = revenue * contribution_margin_pct``, a flat per-tour constant.
That is only correct at whatever headcount the percentage was averaged over, so
it over-counts a full departure and under-counts a thin one. This file asserts
the per-departure model instead:

    revenue       = price_adult*adults + price_child*children
                  + price_senior*seniors + price_student*students
    variable_cost = fixed_cost + per_guest_cost * (adults+children+seniors+students)
    contribution_margin        = revenue - variable_cost

Every expected number below is hand-computed from the cost sources in
``clientco/darpa-research/nov21-TRACKING-MATRIX.md`` ("Variable-cost source"):

  * Gaviota        "Haskells 2023"          $161 + $1/guest
  * Harbor/SUP/Sunset "Fun Paddle"          $121.34 per departure (flat)
  * Santa Ynez Wine "Wine Spring 2026"      $415.97 + $78.76/guest
  * Ferry Scorpion  resale                  ~$66.96 seat (93% of the $72 ticket)

Run with no arguments, no network, no credentials:

    python3 -m unittest discover -s tests -v
    python3 tests/test_contribution_margin.py
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC = REPO_ROOT / "src"
sys.path.insert(0, str(SRC))

import module  # noqa: E402


def buckets(adults=0, children=0, seniors=0, students=0) -> dict:
    """One clientco manifest booking row, as the passenger buckets."""
    return {"adults": adults, "children": children,
            "seniors": seniors, "students": students}


# dim_activity_contribution_margin rows exactly as the loader hands them over. Kept here (not
# read from BigQuery) so the test needs no credentials and pins the numbers.
DIM_ROWS = [
    # Gaviota — fixed + per-guest ("Haskells 2023": $161 + $1/guest)
    dict(activity_id="6", price_model="per_person", price_adult=122.00,
         price_child=122.00, price_senior=122.00, price_student=122.00,
         fixed_cost=161.00, per_guest_cost=1.00, is_tour=True),
    # Harbor — flat per departure ("Fun Paddle": $121.34 single block)
    dict(activity_id="18", price_model="per_person", price_adult=59.00,
         price_child=59.00, price_senior=59.00, price_student=59.00,
         fixed_cost=121.34, per_guest_cost=0.0, is_tour=True),
    # Santa Ynez — winery block + per-guest fee ($415.97 + $78.76)
    dict(activity_id="57", price_model="per_person", price_adult=219.88,
         price_child=219.88, price_senior=219.88, price_student=219.88,
         fixed_cost=415.97, per_guest_cost=78.76, is_tour=True),
    # Ferry — resale: the cost is the seat we buy (93% of the $72 adult ticket)
    dict(activity_id="197", price_model="per_person", price_adult=72.00,
         price_child=57.00, price_senior=72.00, price_student=72.00,
         fixed_cost=0.0, per_guest_cost=66.96, is_tour=True),
    # Adventure Sea Caves — $499.55 per-unit + ~15% NPS royalty (= $32.85 at $219)
    dict(activity_id="168", price_model="per_person", price_adult=219.00,
         price_child=199.00, price_senior=219.00, price_student=219.00,
         fixed_cost=499.55, per_guest_cost=32.85, is_tour=True),
    # Private flat-rate tour — whole-group price, and NO cost source
    dict(activity_id="184", price_model="flat", price_adult=976.00,
         price_child=976.00, price_senior=976.00, price_student=976.00,
         fixed_cost=None, per_guest_cost=None, is_tour=True),
    # Gratuity — a non-tour SKU that must never reach daily_contribution_margin
    dict(activity_id="145", price_model="unpriced", price_adult=None,
         price_child=None, price_senior=None, price_student=None,
         fixed_cost=None, per_guest_cost=None, is_tour=False),
]

TABLES = ("price_adult", "price_child", "price_senior", "price_student",
          "price_model", "fixed_cost", "per_guest_cost", "is_tour",
          "has_cost_source")


class MarginModelTest(unittest.TestCase):
    """Load the dim rows once, then assert the hand-computed contribution_margins."""

    def setUp(self) -> None:
        self._saved = {name: dict(getattr(module, name)) for name in TABLES}
        for name in TABLES:
            getattr(module, name).clear()
        loaded = module.load_dim_rows(DIM_ROWS)
        self.assertEqual(loaded, len(DIM_ROWS))

    def tearDown(self) -> None:
        for name, saved in self._saved.items():
            table = getattr(module, name)
            table.clear()
            table.update(saved)

    # ---------------------------------------------------------- per-guest cost
    def test_gaviota_5_adults_contribution_margin_is_444(self):
        """The worked example: 5 adults on Gaviota → $444 contribution_margin."""
        booking = buckets(adults=5)
        self.assertEqual(module.revenue(booking, "6"), 610.00)        # 5 * 122
        self.assertEqual(module.variable_cost(booking, "6"), 166.00)  # 161 + 1*5
        self.assertEqual(module.contribution_margin(booking, "6"), 444.00)

    def test_contribution_margin_per_guest_is_not_a_constant_percentage(self):
        """The bug the flat pct hid: contribution_margin% moves with headcount."""
        two = buckets(adults=2)
        six = buckets(adults=6)
        self.assertEqual(module.contribution_margin(two, "6"), 81.00)    # 244 - 163
        self.assertEqual(module.contribution_margin(six, "6"), 565.00)   # 732 - 167
        self.assertNotAlmostEqual(module.contribution_margin(two, "6") / 244.00,
                                  module.contribution_margin(six, "6") / 732.00, places=2)
        # 33% vs 77%: no single contribution_margin_pct could have served both bookings.
        self.assertAlmostEqual(module.contribution_margin(two, "6") / 244.00, 0.3319, places=3)
        self.assertAlmostEqual(module.contribution_margin(six, "6") / 732.00, 0.7719, places=3)

    # ------------------------------------------------- flat per-departure cost
    def test_harbor_flat_cost_does_not_move_with_headcount(self):
        """$121.34 leaves the door once, whether 1 guest or 8 are on it."""
        one = buckets(adults=1)
        eight = buckets(adults=8)
        self.assertEqual(module.variable_cost(one, "18"), 121.34)
        self.assertEqual(module.variable_cost(eight, "18"), 121.34)
        self.assertAlmostEqual(module.contribution_margin(eight, "18"), 350.66, places=2)
        # 472 - 121.34; a one-guest departure genuinely loses money
        self.assertAlmostEqual(module.contribution_margin(one, "18"), -62.34, places=2)

    def test_a_departure_past_one_boat_pays_another_block(self):
        """MAX_TOUR_SIZE = 8 (cost-sheet cap): 9 guests need a second boat."""
        self.assertEqual(module.MAX_TOUR_SIZE, 8)
        self.assertEqual(module.ran_tours(1), 1)
        self.assertEqual(module.ran_tours(8), 1)
        self.assertEqual(module.ran_tours(9), 2)
        self.assertEqual(module.ran_tours(17), 3)
        nine = buckets(adults=9)
        # 9 * 59 = 531 - (2 * 121.34)
        self.assertAlmostEqual(module.contribution_margin(nine, "18"), 288.32, places=2)

    def test_santa_ynez_thin_departure_is_negative(self):
        """$415.97 block + $78.76/guest: 2 guests cannot cover the winery."""
        two = buckets(adults=2)
        four = buckets(adults=4)
        self.assertAlmostEqual(module.revenue(two, "57"), 439.76, places=2)
        self.assertAlmostEqual(module.variable_cost(two, "57"), 573.49, places=2)
        self.assertAlmostEqual(module.contribution_margin(two, "57"), -133.73, places=2)
        # 4 guests: 879.52 - (415.97 + 315.04)
        self.assertAlmostEqual(module.contribution_margin(four, "57"), 148.51, places=2)

    # ---------------------------------------------------------------- resale
    def test_ferry_resale_is_a_seat_cost_not_a_tour_structure(self):
        """Resale: no per-departure block, we buy one seat per guest."""
        two = buckets(adults=2)
        self.assertEqual(module.revenue(two, "197"), 144.00)  # 2 * 72
        self.assertAlmostEqual(module.variable_cost(two, "197"), 133.92, places=2)
        self.assertAlmostEqual(module.contribution_margin(two, "197"), 10.08, places=2)
        # ~7% of revenue, the figure the tracking matrix gives for the ferry
        self.assertAlmostEqual(module.contribution_margin(two, "197") / 144.00, 0.07, places=3)

    def test_sea_caves_royalty_rides_on_guests(self):
        """$499.55 + 15% NPS royalty; 6 adults = 1314 revenue, 696.65 cost."""
        six = buckets(adults=6)
        self.assertAlmostEqual(module.revenue(six, "168"), 1314.00, places=2)
        self.assertAlmostEqual(module.variable_cost(six, "168"), 696.65, places=2)
        self.assertAlmostEqual(module.contribution_margin(six, "168"), 617.35, places=2)

    # ----------------------------------------------------------- price models
    def test_flat_private_tour_is_not_multiplied_by_headcount(self):
        seven = buckets(adults=7)
        self.assertEqual(module.revenue(seven, "184"), 976.00)  # group rate, once

    def test_mixed_buckets_use_the_per_bucket_price(self):
        mixed = buckets(adults=2, children=3)
        self.assertAlmostEqual(module.revenue(mixed, "197"), 315.00, places=2)
        # 5 guests * 66.96 seat cost > 315 revenue → loss on a 3-child split
        self.assertAlmostEqual(module.contribution_margin(mixed, "197"), -19.80, places=2)

    def test_infants_are_free_and_add_no_cost(self):
        booking = buckets(adults=5)
        booking["infants"] = 2
        self.assertEqual(module.contribution_margin(booking, "6"), 444.00)

    # ------------------------------------------------------------- guardrails
    def test_missing_cost_source_raises_instead_of_faking_a_percentage(self):
        with self.assertRaises(module.MissingCostSource):
            module.variable_cost(buckets(adults=5), "184")
        with self.assertRaises(module.MissingCostSource):
            module.contribution_margin(buckets(adults=5), "184")

    def test_non_tour_skus_never_contribute_to_the_target(self):
        self.assertTrue(module.contributes_to_target("6"))
        self.assertFalse(module.contributes_to_target("145"))   # gratuity
        self.assertFalse(module.contributes_to_target("184"))   # no cost source
        self.assertFalse(module.contributes_to_target("999"))   # unknown id

    def test_close_won_deal_contribution_margin_is_value_in_cents(self):
        """Group/team-building deals are quote-only: extra contribution_margin, not clientco."""
        self.assertEqual(module.close_contribution_margin(250000), 2500.00)
        self.assertEqual(module.close_contribution_margin(None), 0.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
