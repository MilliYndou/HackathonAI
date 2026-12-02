"""Station placement: relocating scooter stations to better satisfy user demand.

The base rebalancing pipeline (scooter_rebalancing.py) treats station positions as
fixed. This module adds an upper layer: given synthetic point-to-point user requests,
measure how well the current station layout covers them, then greedily relocate
stations to raise request coverage while keeping the impact on the rebalancing vans
modest.

Design decisions (configurable via CLI):
  * A request is "covered" when BOTH its origin and destination points are within
    walking reach of a station. Walking reach is the graph distance in kilometres
    from the request node to the nearest station node, capped by
    ``walking_minutes * walk_speed_kmh / 60``.
  * Relocating a station moves its graph node to another free node. The number of
    stations is preserved (only positions change).
  * The van impact is estimated with a fast proxy: the sum of shortest-path distances
    of all supply->demand pairs implied by the station layout. A relocation is
    accepted only if it strictly raises coverage and the proxy stays within
    ``baseline * (1 + max_cost_increase)``.
  * Optionally (--full-metric) the real optimizer runs before/after to report
    makespan and total distance for the presentation.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import math
import random
from dataclasses import dataclass

from scooter_rebalancing import (
    Router,
    Scenario,
    make_scenario,
    run_scenario,
)

WALK_SPEED_KMH = 5.0  # default pedestrian speed (km/h)
WALK_MINUTES_DEFAULT = 6.0  # default walking reach threshold (minutes)


@dataclass
class ODRequest:
    """A synthetic user trip: want to go from point ``origin`` to point ``dest``."""

    rid: int
    origin: int
    dest: int


@dataclass
class Coverage:
    n_requests: int
    covered: int
    uncovered: list[int]

    @property
    def rate(self) -> float:
        return self.covered / self.n_requests if self.n_requests else 0.0


def _pick_nodes(city, zones, rng, count) -> list[int]:
    """Pick ``count`` graph nodes, biased toward zone nodes (generator realism)."""
    zone_nodes = [z.node for z in zones]
    chosen: list[int] = []
    seen: set[int] = set()
    attempts = 0
    while len(chosen) < count and attempts < 20_000:
        attempts += 1
        if rng.random() < 0.7 and zone_nodes:
            n = rng.choice(zone_nodes)
        else:
            n = rng.randrange(city.n)
        if n not in seen:
            seen.add(n)
            chosen.append(n)
    # fall back to filling from all nodes if the biased phase comes up short
    for n in list(range(city.n)):
        if len(chosen) >= count:
            break
        if n not in seen:
            seen.add(n)
            chosen.append(n)
    return chosen


def generate_requests(city, zones, n_requests: int, seed: int) -> list[ODRequest]:
    """Create synthetic point-to-point requests from graph nodes."""
    rng = random.Random(f"od:{seed}")
    origins = _pick_nodes(city, zones, rng, min(n_requests, city.n))
    dests = _pick_nodes(city, zones, rng, min(n_requests, city.n))
    requests: list[ODRequest] = []
    for rid in range(n_requests):
        o = origins[rid % len(origins)]
        d = dests[rid % len(dests)]
        while d == o:
            d = dests[(dests.index(d) + 1) % len(dests)]
        requests.append(ODRequest(rid, o, d))
    return requests


def _zone_nodes(scn) -> list[int]:
    return [z.node for z in scn.zones]


def covered_mask(scn, requests, radius_km, router=None) -> list[bool]:
    """Return per-request boolean: both endpoints within walking radius of a station."""
    if router is None:
        router = Router(scn.city, scn.work_slot)
    stations = _zone_nodes(scn)

    def ok(node) -> bool:
        for s in stations:
            tt, dist, _ = router.query(node, s)
            if math.isfinite(dist) and dist <= radius_km:
                return True
        return False

    return [ok(r.origin) and ok(r.dest) for r in requests]


def coverage(scn, requests, radius_km, router=None) -> Coverage:
    mask = covered_mask(scn, requests, radius_km, router)
    uncovered = [r.rid for r, cov in zip(requests, mask, strict=False) if not cov]
    return Coverage(len(requests), sum(mask), uncovered)


def van_probe_sum(scn, router=None) -> float:
    """Fast van-impact proxy: sum of shortest distances over all supply->demand pairs."""
    if router is None:
        router = Router(scn.city, scn.work_slot)
    delta = [c - t for c, t in zip(scn.current, scn.target, strict=False)]
    sup = {z: d for z, d in enumerate(delta) if d > 0}
    dem = {z: -d for z, d in enumerate(delta) if d < 0}
    total = 0.0
    for s in sup:
        for d in dem:
            _, dist, _ = router.query(scn.zones[s].node, scn.zones[d].node)
            if math.isfinite(dist):
                total += dist
    return total


def _with_node(scn, zid, node) -> Scenario:
    """Return a copy of the scenario with one station moved to ``node``."""
    zones = [dataclasses.replace(z, node=node if z.zid == zid else z.node) for z in scn.zones]
    return dataclasses.replace(scn, zones=zones)


def full_van_metrics(scn) -> dict:
    """Run the real optimizer and report makespan/total distance/work volume."""
    res = run_scenario(scn, [], seed=0, verbose=False)
    return {
        "makespan_min": round(res["makespan"], 2),
        "total_distance_km": round(res["total_distance"], 2),
        "tasks": len(res["tasks"]),
        "n_vans": len(scn.vans),
    }


def greedy_relocate(
    scn,
    requests,
    max_relocations: int,
    radius_km: float,
    max_cost_increase: float,
    seed: int,
    full_metric: bool = False,
) -> dict:
    """Greedily relocate at most ``max_relocations`` stations.

    Each step picks the relocation that most increases coverage without exceeding the
    van-cost budget (baseline * (1 + max_cost_increase)). Returns a result dict.
    """
    current = scn
    before_cov = coverage(scn, requests, radius_km)
    budget = van_probe_sum(scn) * (1 + max_cost_increase)
    all_nodes = set(range(scn.city.n))
    moves: list[dict] = []

    for _ in range(max_relocations):
        cur_cov = coverage(current, requests, radius_km).covered
        best_key = None
        best_move = None
        occupied = {z.node for z in current.zones}
        for zid in range(len(current.zones)):
            cur_node = current.zones[zid].node
            for cand in all_nodes - occupied:
                if cand == cur_node:
                    continue
                trial = _with_node(current, zid, cand)
                cov = coverage(trial, requests, radius_km).covered
                if cov <= cur_cov:
                    continue
                cost = van_probe_sum(trial)
                if cost > budget:
                    continue
                # prefer higher coverage, tie-break by lower van cost
                key = (-cov, cost)
                if best_key is None or key < best_key:
                    best_key = key
                    best_move = (zid, cur_node, cand, cov, cost)
        if best_move is None:
            break
        zid, from_node, to_node, new_cov, new_cost = best_move
        moves.append({"station_id": zid, "from_node": from_node, "to_node": to_node})
        current = _with_node(current, zid, to_node)

    after_cov = coverage(current, requests, radius_km)
    after_cost = van_probe_sum(current)

    res = {
        "requests": len(requests),
        "walking_radius_km": round(radius_km, 3),
        "max_cost_increase": max_cost_increase,
        "coverage_before": round(before_cov.rate, 4),
        "coverage_after": round(after_cov.rate, 4),
        "covered_before": before_cov.covered,
        "covered_after": after_cov.covered,
        "van_probe_before": round(van_probe_sum(scn), 3),
        "van_probe_after": round(after_cost, 3),
        "relocations": moves,
        "n_relocations": len(moves),
    }
    if full_metric:
        res["full_before"] = full_van_metrics(scn)
        res["full_after"] = full_van_metrics(current)
    return res


def _radius(walking_minutes: float, walk_speed_kmh: float) -> float:
    return walking_minutes / 60.0 * walk_speed_kmh


def main() -> None:
    ap = argparse.ArgumentParser(
        description="Relocate scooter stations to raise user-demand coverage"
    )
    ap.add_argument("--level", default="easy", choices=["easy", "medium", "hard"])
    ap.add_argument("--transition", type=int, default=3, choices=range(4))
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--day-type", default="weekday", choices=["weekday", "weekend"])
    ap.add_argument("--requests", type=int, default=200)
    ap.add_argument("--walking-minutes", type=float, default=WALK_MINUTES_DEFAULT)
    ap.add_argument("--walk-speed", type=float, default=WALK_SPEED_KMH)
    ap.add_argument("--max-relocations", type=int, default=5)
    ap.add_argument("--max-cost-increase", type=float, default=0.15)
    ap.add_argument("--full-metric", action="store_true")
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    scn = make_scenario(args.level, args.transition, args.seed, args.day_type)
    requests = generate_requests(scn.city, scn.zones, args.requests, args.seed)
    res = greedy_relocate(
        scn,
        requests,
        args.max_relocations,
        _radius(args.walking_minutes, args.walk_speed),
        args.max_cost_increase,
        args.seed,
        full_metric=args.full_metric,
    )
    print(json.dumps(res, indent=2, ensure_ascii=False))
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump(res, f, indent=2, ensure_ascii=False)


if __name__ == "__main__":
    main()
