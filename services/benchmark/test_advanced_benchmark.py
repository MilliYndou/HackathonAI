"""Advanced contract: weekend demand profiles and night charging.

The hackathon brief treats weekday-only operation and automatic charging as
simplifications, so this suite covers the optional extra functionality.
"""

import tempfile
import unittest
from pathlib import Path

from benchmark import ROOT, evaluate, read_json, validate_case
from generate import generate, make_case, plan, reference_case, stop


def charging_case(name="charging", *, a=6, charge_at_a=2, slots_at_d=10):
    case = reference_case(name, a=a)
    case["stations"][0].update({"charge_needed": charge_at_a, "charger_slots": 0})
    case["stations"][2]["charger_slots"] = slots_at_d
    return case


class WeekendScenarioTests(unittest.TestCase):
    def test_weekend_case_differs_from_weekday(self):
        weekend = make_case("medium", "morning", 7, day_type="weekend")
        weekday = make_case("medium", "morning", 7)
        self.assertEqual(weekend["day_type"], "weekend")
        self.assertIn("weekend", weekend["id"])
        validate_case(weekend)
        self.assertNotEqual(
            [station["target"] for station in weekend["stations"]],
            [station["target"] for station in weekday["stations"]],
        )

    def test_weekend_morning_targets_prefer_leisure(self):
        case = make_case("hard", "morning", 11, day_type="weekend")
        totals = {}
        for station in case["stations"]:
            totals[station["kind"]] = totals.get(station["kind"], 0) + station["target"]
        self.assertGreater(totals["leisure"], totals["business"])
        self.assertGreater(totals["leisure"], totals["residential"])

    def test_generator_writes_weekend_cases(self):
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder)
            generate(output, seeds=[777], day_types=("weekend",))
            manifest = read_json(output / "manifest.json")
            normal = [entry for entry in manifest["cases"] if entry["difficulty"] != "edge"]
            self.assertEqual(len(normal), 12)
            for entry in normal:
                with self.subTest(case=entry["id"]):
                    self.assertIn("weekend", entry["id"])
                    case = read_json(output / entry["file"])
                    self.assertEqual(case["day_type"], "weekend")
                    validate_case(case)

    def test_published_corpus_stays_weekday(self):
        manifest = read_json(ROOT / "manifest.json")
        for entry in manifest["cases"]:
            if entry["difficulty"] == "edge":
                continue
            with self.subTest(case=entry["id"]):
                self.assertEqual(read_json(ROOT / entry["file"])["day_type"], "weekday")


class NightChargingTests(unittest.TestCase):
    def test_rejects_charge_above_stock(self):
        case = reference_case("charge_invalid")
        case["stations"][0]["charge_needed"] = case["stations"][0]["available"] + 1
        with self.assertRaisesRegex(ValueError, "charge"):
            validate_case(case)

    def test_rejects_negative_charger_slots(self):
        case = reference_case("charge_negative")
        case["stations"][2]["charger_slots"] = -1
        with self.assertRaisesRegex(ValueError, "charger"):
            validate_case(case)

    def test_relocating_charge_to_slots_is_complete(self):
        case = charging_case()
        solution = plan([stop("a", pickup=6, pickup_charge=2), stop("d", drop=6, drop_charge=2)])
        result = evaluate(case, solution)
        self.assertTrue(result["complete"])
        self.assertEqual(result["unmet_charge"], 0)
        self.assertEqual(result["final_charge"]["d"], 2)
        self.assertAlmostEqual(result["charge_coverage"], 1.0)

    def test_charge_left_without_slots_is_incomplete(self):
        case = reference_case("charge_misplaced", a=0)
        case["stations"][2].update({"charge_needed": 2, "charger_slots": 0})
        case["stations"][1]["charger_slots"] = 10
        result = evaluate(case, plan())
        self.assertEqual(result["unmet_target"], 0)
        self.assertEqual(result["unmet_charge"], 2)
        self.assertFalse(result["complete"])

    def test_charge_pool_cannot_be_overdrawn(self):
        case = charging_case()
        moves = plan([stop("a", pickup=6, pickup_charge=3), stop("d", drop=6, drop_charge=3)])
        with self.assertRaisesRegex(ValueError, "charge"):
            evaluate(case, moves)

    def test_capacity_counts_charging_scooters(self):
        case = charging_case("charge_capacity", a=20)
        with self.assertRaisesRegex(ValueError, "capacity"):
            evaluate(case, plan([stop("a", pickup=11, pickup_charge=2)]))

    def test_case_without_charging_is_unaffected(self):
        result = evaluate(reference_case("legacy"), plan())
        self.assertEqual(result["unmet_charge"], 0)
        self.assertAlmostEqual(result["charge_coverage"], 1.0)


if __name__ == "__main__":
    unittest.main()
