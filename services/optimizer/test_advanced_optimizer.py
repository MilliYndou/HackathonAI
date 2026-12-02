"""Advanced optimizer contract: weekend profiles, full-day cycle, charging adapter.

Weekend operation and night charging are optional extra functionality on top of
the weekday-only brief. The tests stay black-box: public functions and the CLI.
"""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import scooter_rebalancing as sr

ROOT = Path(__file__).resolve().parents[2]
BENCHMARK = ROOT / "services/benchmark/benchmark.py"
GENERATE = ROOT / "services/benchmark/generate.py"
OPTIMIZER = Path(__file__).with_name("scooter_rebalancing.py")
PERIODS = ("morning", "daytime", "evening", "night")


def leisure_share(scenario):
    total = sum(scenario.target)
    leisure = sum(
        count
        for zone, count in zip(scenario.zones, scenario.target, strict=False)
        if zone.kind in ("PARK", "MALL")
    )
    return leisure / total


def charging_case():
    edges = []

    def road(source, target, km, minutes):
        return {
            "id": f"{source}_{target}",
            "from": source,
            "to": target,
            "distance_km": km,
            "travel_minutes": dict.fromkeys(PERIODS, minutes),
        }

    for source, target, km, minutes in (("A", "X", 1, 2), ("X", "D", 1, 2), ("B", "D", 1.5, 3)):
        edges.extend((road(source, target, km, minutes), road(target, source, km, minutes)))
    return {
        "version": 2,
        "id": "edge_charging",
        "difficulty": "edge",
        "period": "night",
        "day_type": "weekday",
        "deadline_minutes": 540,
        "synthetic": False,
        "distance_model": "weighted_graph",
        "nodes": [{"id": node} for node in ("A", "B", "D", "X")],
        "edges": edges,
        "stations": [
            {
                "id": "a",
                "node_id": "A",
                "available": 6,
                "target": 0,
                "charge_needed": 2,
                "charger_slots": 0,
            },
            {
                "id": "b",
                "node_id": "B",
                "available": 0,
                "target": 0,
                "charge_needed": 0,
                "charger_slots": 0,
            },
            {
                "id": "d",
                "node_id": "D",
                "available": 144,
                "target": 150,
                "charge_needed": 0,
                "charger_slots": 10,
            },
        ],
        "trucks": [
            {"id": "v0", "start_node_id": "A", "capacity": 10, "initial_load": 0},
            {"id": "v1", "start_node_id": "B", "capacity": 10, "initial_load": 0},
        ],
        "events": [],
    }


def solve_case(case_path, folder):
    solution = folder / "solution.json"
    subprocess.run(
        [sys.executable, str(OPTIMIZER), "--case", str(case_path), "--out", str(solution)],
        check=True,
        capture_output=True,
        text=True,
    )
    check = subprocess.run(
        [sys.executable, str(BENCHMARK), "evaluate", str(case_path), str(solution)],
        check=True,
        capture_output=True,
        text=True,
    )
    return json.loads(check.stdout)


class WeekendProfileTests(unittest.TestCase):
    def test_weekend_targets_differ_and_conserve_stock(self):
        weekday = sr.make_scenario("medium", 3, 42)
        weekend = sr.make_scenario("medium", 3, 42, day_type="weekend")
        self.assertEqual(sum(weekend.target), sum(weekend.current))
        self.assertEqual(sum(weekend.target), sum(weekday.target))
        self.assertNotEqual(weekend.target, weekday.target)

    def test_weekend_morning_shifts_demand_to_leisure(self):
        weekday = sr.make_scenario("hard", 3, 42)
        weekend = sr.make_scenario("hard", 3, 42, day_type="weekend")
        self.assertGreater(leisure_share(weekend), leisure_share(weekday))

    def test_weekend_scenario_reaches_its_targets(self):
        scenario = sr.make_scenario("easy", 1, 7, day_type="weekend")
        result = sr.run_scenario(scenario, [], 7, verbose=False)
        self.assertEqual(result["final_counts"], scenario.target)


class DayCycleTests(unittest.TestCase):
    def test_day_cycle_carries_stock_through_four_transitions(self):
        day = sr.run_day("easy", 42, day_type="weekend")
        self.assertEqual(len(day), 4)
        self.assertEqual(len({sum(entry["final_counts"]) for entry in day}), 1)
        for entry in day:
            with self.subTest(transition=entry["transition"]):
                self.assertEqual(entry["final_counts"], entry["target"])


class ChargingAdapterTests(unittest.TestCase):
    def test_weekend_benchmark_case_is_solved_completely(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            subprocess.run(
                [
                    sys.executable,
                    str(GENERATE),
                    "--output",
                    str(folder / "set"),
                    "--seeds",
                    "51",
                    "--day-types",
                    "weekend",
                ],
                check=True,
                capture_output=True,
                text=True,
            )
            case_path = folder / "set" / "cases" / "easy_weekend_morning_s51.json"
            self.assertTrue(case_path.exists())
            result = solve_case(case_path, folder)
        self.assertTrue(result["complete"])

    def test_charging_case_is_solved_and_charged(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            case_path = folder / "case.json"
            case_path.write_text(json.dumps(charging_case()))
            result = solve_case(case_path, folder)
        self.assertTrue(result["complete"])
        self.assertEqual(result["unmet_charge"], 0)
        self.assertEqual(result["final_charge"]["d"], 2)


if __name__ == "__main__":
    unittest.main()
