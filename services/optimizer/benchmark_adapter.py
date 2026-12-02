"""Translate benchmark scenarios into optimizer tasks and routes."""

import heapq
import math
import random

from scooter_rebalancing import CAPACITY, GA_PARAMS, Optimizer, Task, VanState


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


def balance_tasks(stock, target, stations, router):
    """Pair remaining surplus with deficit, nearest pairs first."""
    supply = {i: s - t for i, (s, t) in enumerate(zip(stock, target, strict=False)) if s > t}
    demand = {i: t - s for i, (s, t) in enumerate(zip(stock, target, strict=False)) if t > s}
    pairs = sorted(
        (router.query(stations[src]["node_id"], stations[dst]["node_id"])[0], src, dst)
        for src in supply
        for dst in demand
    )
    moves = []
    for _, src, dst in pairs:
        qty = min(supply[src], demand[dst])
        supply[src] -= qty
        demand[dst] -= qty
        while qty > 0:
            chunk = min(CAPACITY, qty)
            moves.append((src, dst, chunk))
            qty -= chunk
    if any(supply.values()) or any(demand.values()):
        raise ValueError("Unbalanced supply and demand")
    return moves


def charge_tasks(charge, slots, target, stations, router):
    """Move low-battery scooters to free charger slots without exceeding targets."""
    keep = [min(count, slots[i], target[i]) for i, count in enumerate(charge)]
    surplus = [count - keep[i] for i, count in enumerate(charge)]
    free = [min(slots[i], target[i]) - keep[i] for i in range(len(charge))]
    moves = []
    for src, need in enumerate(surplus):
        while need > 0:
            options = []
            for dst in range(len(free)):
                if free[dst] > 0:
                    minutes = router.query(stations[src]["node_id"], stations[dst]["node_id"])[0]
                    if math.isfinite(minutes):
                        options.append((minutes, dst))
            if not options:
                return moves
            _, dst = min(options)
            chunk = min(need, free[dst], CAPACITY)
            moves.append((src, dst, chunk, chunk))
            free[dst] -= chunk
            need -= chunk
    return moves


def stops_for(task, stations):
    pickup = {"station_id": stations[task.src_zone]["id"], "pickup": task.qty}
    drop = {"station_id": stations[task.dst_zone]["id"], "drop": task.qty}
    if task.charge:
        pickup["pickup_charge"] = task.charge
        drop["drop_charge"] = task.charge
    return [pickup, drop]


def solve(case, seed=42):
    """Return stop plans; the benchmark evaluator routes legs and handles closures."""
    if any(truck["capacity"] != 10 or truck["initial_load"] != 0 for truck in case["trucks"]):
        raise ValueError("Expected empty trucks with capacity 10")
    stations = case["stations"]
    router = BenchmarkRouter(case)
    stock = [station["available"] for station in stations]
    target = [station["target"] for station in stations]
    charge = [station.get("charge_needed", 0) for station in stations]
    slots = [station.get("charger_slots", 0) for station in stations]
    if sum(stock) != sum(target):
        raise ValueError("Total stock must match total target")
    if any(count > station["available"] for station, count in zip(stations, charge, strict=False)):
        raise ValueError("charge_needed exceeds available stock")
    charge_moves = charge_tasks(charge, slots, target, stations, router)
    for src, dst, qty, _ in charge_moves:
        stock[src] -= qty
        stock[dst] += qty
        charge[src] -= qty
        charge[dst] += qty
    if any(count > limit for count, limit in zip(charge, target, strict=False)):
        raise ValueError("No charger capacity for low-battery scooters")
    moves = [(src, dst, qty, qty) for src, dst, qty, _ in charge_moves]
    ready = [count - low for count, low in zip(stock, charge, strict=False)]
    ready_target = [count - low for count, low in zip(target, charge, strict=False)]
    moves.extend(
        (src, dst, qty, 0) for src, dst, qty in balance_tasks(ready, ready_target, stations, router)
    )
    tasks = {}
    for tid, (src, dst, qty, charge_qty) in enumerate(moves):
        tasks[tid] = Task(
            tid,
            src,
            dst,
            stations[src]["node_id"],
            stations[dst]["node_id"],
            qty,
            charge_qty,
        )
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
                "stops": [stop for tid in route for stop in stops_for(tasks[tid], stations)],
            }
            for truck, route in zip(case["trucks"], routes, strict=True)
        ]
    }
