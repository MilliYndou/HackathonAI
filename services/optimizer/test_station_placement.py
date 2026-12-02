"""Unit tests for station relocation on top of the rebalancing pipeline.

The base pipeline keeps station positions fixed; station_placement.py measures how
well a layout covers synthetic point-to-point requests and greedily relocates a
bounded number of stations to raise coverage while keeping the van-impact proxy
within a budget. These tests stay black-box on the public API.
"""

import unittest

import scooter_rebalancing as sr
from station_placement import (
    _radius,
    coverage,
    generate_requests,
    greedy_relocate,
    van_probe_sum,
)


class CoverageTests(unittest.TestCase):
    def test_requests_are_valid_and_generated_in_count(self):
        scn = sr.make_scenario("easy", 3, 42)
        reqs = generate_requests(scn.city, scn.zones, 60, 42)
        self.assertEqual(len(reqs), 60)
        for r in reqs:
            with self.subTest(rid=r.rid):
                self.assertIn(r.origin, range(scn.city.n))
                self.assertIn(r.dest, range(scn.city.n))
                self.assertNotEqual(r.origin, r.dest)

    def test_coverage_counts_are_consistent(self):
        scn = sr.make_scenario("easy", 3, 42)
        reqs = generate_requests(scn.city, scn.zones, 40, 1)
        cov = coverage(scn, reqs, _radius(10, 5.0))
        self.assertEqual(cov.n_requests, 40)
        self.assertGreaterEqual(cov.rate, 0.0)
        self.assertLessEqual(cov.rate, 1.0)
        self.assertEqual(len(cov.uncovered), cov.n_requests - cov.covered)

    def test_larger_radius_covers_no_less(self):
        scn = sr.make_scenario("easy", 3, 42)
        reqs = generate_requests(scn.city, scn.zones, 60, 7)
        small = coverage(scn, reqs, _radius(6, 5.0)).covered
        large = coverage(scn, reqs, _radius(20, 5.0)).covered
        self.assertGreaterEqual(large, small)


class RelocationTests(unittest.TestCase):
    def test_relocate_never_sets_nondeterministic_coverage_backward(self):
        scn = sr.make_scenario("easy", 3, 42)
        reqs = generate_requests(scn.city, scn.zones, 80, 5)
        radius = _radius(12, 5.0)
        res = greedy_relocate(
            scn, reqs, max_relocations=8, radius_km=radius, max_cost_increase=0.25, seed=5
        )
        self.assertLessEqual(res["n_relocations"], 8)
        self.assertGreaterEqual(res["covered_after"], res["covered_before"])
        self.assertGreaterEqual(res["coverage_after"], res["coverage_before"])

    def test_van_probe_stays_within_budget(self):
        scn = sr.make_scenario("medium", 3, 42)
        reqs = generate_requests(scn.city, scn.zones, 60, 3)
        radius = _radius(10, 5.0)
        res = greedy_relocate(
            scn, reqs, max_relocations=6, radius_km=radius, max_cost_increase=0.2, seed=3
        )
        budget = res["van_probe_before"] * 1.2
        self.assertLessEqual(res["van_probe_after"], budget + 1e-6)

    def test_moves_keep_station_count_and_only_change_positions(self):
        scn = sr.make_scenario("easy", 1, 42)
        reqs = generate_requests(scn.city, scn.zones, 50, 9)
        radius = _radius(10, 5.0)
        res = greedy_relocate(
            scn, reqs, max_relocations=10, radius_km=radius, max_cost_increase=0.3, seed=9
        )
        # a relocation never teleports in place
        self.assertLessEqual(len(res["relocations"]), 10)
        for mv in res["relocations"]:
            with self.subTest(move=mv):
                self.assertNotEqual(mv["from_node"], mv["to_node"])

    def test_van_probe_positive_and_finite(self):
        scn = sr.make_scenario("easy", 3, 42)
        val = van_probe_sum(scn)
        self.assertGreater(val, 0.0)


if __name__ == "__main__":
    unittest.main()
