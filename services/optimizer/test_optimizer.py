"""Smoke test the optimizer's command-line output."""

import csv
import heapq
import json
import math
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from scooter_rebalancing import CAPACITY, Router, make_scenario, run_scenario


class OptimizerCliTests(unittest.TestCase):
    def test_seeded_scenario_writes_summary(self):
        script = Path(__file__).with_name("scooter_rebalancing.py")
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / "result.json"
            subprocess.run(
                [
                    sys.executable,
                    str(script),
                    "--level",
                    "easy",
                    "--seed",
                    "42",
                    "--blocks",
                    "0",
                    "--quiet",
                    "--out",
                    str(output),
                ],
                check=True,
                capture_output=True,
                text=True,
            )
            summary = json.loads(output.read_text())
        self.assertEqual(len(summary), 1)
        self.assertEqual(summary[0]["level"], "easy")
        self.assertEqual(summary[0]["vans"], 2)
        self.assertGreater(summary[0]["tasks"], 0)
        self.assertGreater(summary[0]["makespan_min"], 0)
        self.assertGreater(summary[0]["total_distance_km"], 0)


class IntegrationTests(unittest.TestCase):
    def test_benchmark_control_cases(self):
        root = Path(__file__).resolve().parents[2]
        script = root / "services/optimizer/scooter_rebalancing.py"
        evaluator = root / "services/benchmark/benchmark.py"
        cases = root / "services/benchmark/cases"
        for name in (
            "edge_balanced",
            "edge_single_transfer",
            "edge_capacity_multiple_trips",
            "edge_closure_detour",
            "edge_closure_at_junction",
            "edge_closure_during_traversal",
            "edge_parallel_vans",
            "edge_submitted_detour",
            "edge_traffic_changes_path",
            "easy_morning_s11",
            "medium_morning_s11",
            "hard_morning_s11",
        ):
            with self.subTest(case=name), tempfile.TemporaryDirectory() as folder:
                solution = Path(folder) / "solution.json"
                subprocess.run(
                    [
                        sys.executable,
                        str(script),
                        "--case",
                        str(cases / f"{name}.json"),
                        "--out",
                        str(solution),
                    ],
                    check=True,
                    capture_output=True,
                    text=True,
                )
                check = subprocess.run(
                    [
                        sys.executable,
                        str(evaluator),
                        "evaluate",
                        str(cases / f"{name}.json"),
                        str(solution),
                    ],
                    check=True,
                    capture_output=True,
                    text=True,
                )
                self.assertTrue(json.loads(check.stdout)["complete"])

    def test_suite_compares_optimizer_with_baselines(self):
        root = Path(__file__).resolve().parents[2]
        case = root / "services/benchmark/cases/edge_single_transfer.json"
        optimizer = root / "services/optimizer/scooter_rebalancing.py"
        benchmark = root / "services/benchmark/benchmark.py"
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            (folder / case.name).write_bytes(case.read_bytes())
            output = folder / "results.csv"
            subprocess.run(
                [
                    sys.executable,
                    str(benchmark),
                    "run",
                    "--cases",
                    str(folder),
                    "--output",
                    str(output),
                    "--optimizer",
                    str(optimizer),
                ],
                check=True,
                capture_output=True,
                text=True,
            )
            with output.open() as stream:
                rows = list(csv.DictReader(stream))
        self.assertEqual({row["method"] for row in rows}, {"no_op", "greedy", "optimizer"})
        result = next(row for row in rows if row["method"] == "optimizer")
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["complete"], "True")

    def test_rejects_negative_blocks(self):
        script = Path(__file__).with_name("scooter_rebalancing.py")
        result = subprocess.run(
            [sys.executable, str(script), "--blocks", "-1"], capture_output=True, text=True
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("--blocks", result.stderr)


class AlgorithmTests(unittest.TestCase):
    def test_astar_matches_dijkstra(self):
        scenario = make_scenario("easy", 3, 42)
        city = scenario.city
        router = Router(city, scenario.work_slot)
        for start, goal in ((0, 10), (4, 33), (17, 0)):
            with self.subTest(start=start, goal=goal):
                queue = [(0.0, start)]
                best = {start: 0.0}
                while queue:
                    cost, node = heapq.heappop(queue)
                    if cost != best[node]:
                        continue
                    for nxt, minutes, _ in city.neighbors(node, scenario.work_slot):
                        new_cost = cost + minutes
                        if new_cost < best.get(nxt, math.inf):
                            best[nxt] = new_cost
                            heapq.heappush(queue, (new_cost, nxt))
                actual, _, path = router.query(start, goal)
                self.assertAlmostEqual(actual, best[goal])
                self.assertEqual((path[0], path[-1]), (start, goal))

    def test_replanning_preserves_stock_and_capacity(self):
        scenario = make_scenario("easy", 3, 42)
        result = run_scenario(scenario, [0.4], 42)
        self.assertTrue(result["replans"])
        self.assertEqual(result["final_counts"], scenario.target)
        self.assertEqual(sum(result["final_counts"]), sum(scenario.current))
        for steps in result["logs"].values():
            load = 0
            for step in steps:
                if step.action:
                    task = result["tasks"][step.tid]
                    load += task.qty if step.action == "pickup" else -task.qty
                    self.assertGreaterEqual(load, 0)
                    self.assertLessEqual(load, CAPACITY)
            self.assertEqual(load, 0)


if __name__ == "__main__":
    unittest.main()
