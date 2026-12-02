import unittest

from fastapi import HTTPException

import main


class ApiTests(unittest.TestCase):
    def test_levels(self):
        levels = main.levels()
        self.assertEqual([level["id"] for level in levels], ["easy", "medium", "hard"])
        hard = next(level for level in levels if level["id"] == "hard")
        self.assertEqual(hard["scooters"], 200)
        self.assertEqual(hard["vans"], 5)
        self.assertEqual(hard["zones"], 18)
        self.assertEqual((hard["cols"], hard["rows"]), (9, 7))

    def test_unknown_level_is_rejected(self):
        with self.assertRaises(HTTPException) as caught:
            main.solve_case(main.SolveRequest(level="unknown"))
        self.assertEqual(caught.exception.status_code, 422)

    def test_solve_returns_case_and_evaluation(self):
        response = main.solve_case(
            main.SolveRequest(level="easy", transition=0, seed=11, blocks=0)
        )

        self.assertEqual(response.case["id"], "easy_morning_s11")
        self.assertEqual(response.case["difficulty"], "easy")
        self.assertTrue(response.case["nodes"])
        self.assertTrue(response.case["stations"])
        self.assertEqual(
            len(response.evaluation["routes"]), len(response.case["trucks"])
        )
        self.assertTrue(response.evaluation["metrics"]["complete"])
        self.assertEqual(response.evaluation["metrics"]["unmet_target"], 0)
        self.assertIn("solve_ms", response.meta)


class StationPlaceApiTests(unittest.TestCase):
    def test_station_place_returns_metrics_and_relocations(self):
        response = main.station_place(
            main.StationPlaceRequest(
                level="easy",
                transition=0,
                seed=11,
                requests=60,
                walking_minutes=10,
                max_relocations=6,
            )
        )
        self.assertEqual(response.level, "easy")
        self.assertGreaterEqual(response.n_relocations, 0)
        self.assertGreaterEqual(response.coverage_after, response.coverage_before)
        self.assertLessEqual(response.n_relocations, 6)
        for relocation in response.relocations:
            self.assertIn("station_id", relocation)
            self.assertIn("from_node", relocation)
            self.assertIn("to_node", relocation)
        self.assertIn("makespan_min", response.full_before)
        self.assertIn("makespan_min", response.full_after)

    def test_station_place_unknown_level_is_rejected(self):
        with self.assertRaises(HTTPException) as caught:
            main.station_place(main.StationPlaceRequest(level="unknown"))
        self.assertEqual(caught.exception.status_code, 422)


if __name__ == "__main__":
    unittest.main()
