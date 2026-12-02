"""Translate benchmark scenarios into optimizer tasks and routes."""

import heapq
import math
import random
from types import SimpleNamespace

from scooter_rebalancing import GA_PARAMS, Optimizer, VanState, Zone, build_tasks


class BenchmarkRouter:
    """Shortest directed paths using the supplied period's travel times."""

    def __init__(self, case):
        self.edges = {node["id"]: [] for node in case["nodes"]}
        for edge in case["edges"]:
            self.edges[edge["from"]].append(
                (edge["to"], edge["travel_minutes"][case["period"]], edge["distance_km"])
            )
        self.cache = {}

    def query(self, source, target):
        key = (source, target)
        if key in self.cache:
            return self.cache[key]
        queue = [(0.0, 0.0, source)]
        best = {source: (0.0, 0.0)}
        while queue:
            minutes, distance, node = heapq.heappop(queue)
            if (minutes, distance) != best[node]:
                continue
            if node == target:
                result = (minutes, distance, [])
                self.cache[key] = result
                return result
            for nxt, time_cost, distance_cost in self.edges[node]:
                cost = (minutes + time_cost, distance + distance_cost)
                if cost < best.get(nxt, (math.inf, math.inf)):
                    best[nxt] = cost
                    heapq.heappush(queue, (*cost, nxt))
        return math.inf, math.inf, []


def solve(case, seed=42):
    """Return stop plans; the benchmark evaluator routes legs and handles closures."""
    if any(truck["capacity"] != 10 or truck["initial_load"] != 0 for truck in case["trucks"]):
        raise ValueError("Expected empty trucks with capacity 10")
    stations = case["stations"]
    router = BenchmarkRouter(case)
    scenario = SimpleNamespace(
        current=[station["available"] for station in stations],
        target=[station["target"] for station in stations],
        zones=[Zone(i, station["node_id"], "", 1.0) for i, station in enumerate(stations)],
    )
    if sum(scenario.current) != sum(scenario.target):
        raise ValueError("Total stock must match total target")
    tasks = build_tasks(scenario, router)
    if any(
        not math.isfinite(router.query(task.src_node, task.dst_node)[0]) for task in tasks.values()
    ):
        raise ValueError("Unreachable delivery")
    states = [
        VanState(i, truck["start_node_id"], 0.0, None) for i, truck in enumerate(case["trucks"])
    ]
    optimizer = Optimizer(router, tasks, random.Random(seed), service_time=0)
    routes, _ = optimizer.optimize(list(tasks), states, None, GA_PARAMS)
    return {
        "routes": [
            {
                "truck_id": truck["id"],
                "stops": [
                    stop
                    for tid in route
                    for stop in (
                        {
                            "station_id": stations[tasks[tid].src_zone]["id"],
                            "pickup": tasks[tid].qty,
                        },
                        {"station_id": stations[tasks[tid].dst_zone]["id"], "drop": tasks[tid].qty},
                    )
                ],
            }
            for truck, route in zip(case["trucks"], routes, strict=True)
        ]
    }
