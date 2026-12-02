#!/usr/bin/env python3
"""Build the standalone Scooter City page and keep the demo data reproducible."""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

FRONTEND = Path(__file__).resolve().parent
REPO = FRONTEND.parent
INDEX = FRONTEND / "index.html"
STYLES = FRONTEND / "styles.css"
APP = FRONTEND / "app.js"
DEMO = FRONTEND / "data" / "demo-data.js"
STANDALONE = FRONTEND / "scooter-city.html"

DEMO_SPECS = (
    ("easy", "easy_morning_s11"),
    ("medium", "medium_morning_s11"),
    ("hard", "hard_morning_s45"),
)

DEMO_PREFIX = "window.SCOOTER_DEMOS="
EPS = 1e-6


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def replace_once(text: str, old: str, new: str) -> str:
    if text.count(old) != 1:
        raise SystemExit(f"frontend/build.py: expected exactly one {old!r} in index.html")
    return text.replace(old, new, 1)


def build_page() -> str:
    html = read(INDEX)
    html = replace_once(html, "<!doctype html>", "<!DOCTYPE html>")
    html = replace_once(
        html,
        '  <link rel="stylesheet" href="styles.css">',
        "  <style>" + read(STYLES) + "</style>",
    )
    html = replace_once(
        html,
        '  <script src="data/demo-data.js"></script>\n  <script src="app.js"></script>',
        "  <script>" + read(DEMO) + "</script>\n  <script>" + read(APP) + "</script>",
    )
    return html


def write_page() -> None:
    STANDALONE.write_text(build_page(), encoding="utf-8")


def load_demos() -> list[dict]:
    text = read(DEMO).strip()
    if not text.startswith(DEMO_PREFIX) or not text.endswith(";"):
        raise SystemExit("frontend/data/demo-data.js must assign window.SCOOTER_DEMOS=[...];")
    return json.loads(text[len(DEMO_PREFIX) : -1])


def _near(first: float, second: float) -> bool:
    return abs(first - second) <= EPS


def _check_demo(demo: dict) -> None:
    demo_id = demo.get("id", "?")
    case = demo.get("case")
    evaluation = demo.get("evaluation")
    if not isinstance(case, dict) or not isinstance(evaluation, dict):
        raise ValueError(f"{demo_id}: case and evaluation must be objects")

    nodes = {node["id"]: node for node in case.get("nodes", [])}
    edges = {edge["id"]: edge for edge in case.get("edges", [])}
    stations = {station["id"]: station for station in case.get("stations", [])}
    trucks = {truck["id"]: truck for truck in case.get("trucks", [])}
    if not nodes or not edges or not stations or not trucks:
        raise ValueError(f"{demo_id}: case has no nodes, edges, stations or trucks")

    metrics = evaluation.get("metrics", {})
    for field in (
        "makespan_minutes",
        "distance_km",
        "vehicle_minutes",
        "complete",
        "unmet_target",
        "target_coverage",
        "reroute_count",
    ):
        if field not in metrics:
            raise ValueError(f"{demo_id}: metrics.{field} is missing")

    stock = {station_id: station["available"] for station_id, station in stations.items()}
    total_distance = 0.0
    makespan = 0.0
    routes = evaluation.get("routes", [])
    route_trucks = [route.get("truck_id") for route in routes]
    if sorted(route_trucks) != sorted(trucks):
        raise ValueError(f"{demo_id}: routes do not cover every truck exactly once")

    for route in routes:
        truck_id = route["truck_id"]
        truck = trucks[truck_id]
        position = truck["start"]
        if position not in nodes:
            raise ValueError(f"{demo_id}: truck {truck_id} starts at unknown node {position}")

        timeline = [(0.0, position)]
        distance = 0.0
        previous_arrive = 0.0
        for traversal in route.get("traversals", []):
            edge = edges.get(traversal.get("edge"))
            if edge is None:
                raise ValueError(f"{demo_id}: {truck_id} uses unknown edge {traversal.get('edge')}")
            if edge["from"] != position:
                raise ValueError(
                    f"{demo_id}: {truck_id} traversal {edge['id']} starts at {edge['from']}, "
                    f"but the van is at {position}"
                )
            depart = float(traversal["depart"])
            arrive = float(traversal["arrive"])
            if depart + EPS < previous_arrive:
                raise ValueError(f"{demo_id}: {truck_id} departs {edge['id']} before arriving")
            if arrive + EPS < depart:
                raise ValueError(f"{demo_id}: {truck_id} arrives before departing on {edge['id']}")
            distance += float(edge["km"])
            position = edge["to"]
            previous_arrive = arrive
            timeline.append((arrive, position))

        if not _near(distance, float(route["distance_km"])):
            raise ValueError(f"{demo_id}: {truck_id} distance {route['distance_km']} != {distance}")
        if not _near(previous_arrive, float(route["minutes"])):
            raise ValueError(f"{demo_id}: {truck_id} minutes {route['minutes']} != {previous_arrive}")

        visits = route.get("visits", [])
        visit_times = [float(visit["at"]) for visit in visits]
        if visit_times != sorted(visit_times):
            raise ValueError(f"{demo_id}: {truck_id} visits are not sorted by time")

        load = int(truck.get("initial_load", 0))
        capacity = int(truck["capacity"])
        for visit in visits:
            station_id = visit.get("station")
            station = stations.get(station_id)
            if station is None:
                raise ValueError(f"{demo_id}: {truck_id} visits unknown station {station_id}")
            at = float(visit["at"])
            reached = any(_near(at, moment) and node == station["node"] for moment, node in timeline)
            if not reached:
                raise ValueError(f"{demo_id}: {truck_id} visits {station_id} at {at}, but the van is not there")
            load += int(visit.get("pickup", 0)) - int(visit.get("drop", 0))
            if load < 0 or load > capacity:
                raise ValueError(f"{demo_id}: {truck_id} load {load} is outside 0..{capacity}")
            stock[station_id] += int(visit.get("drop", 0)) - int(visit.get("pickup", 0))
            if stock[station_id] < 0:
                raise ValueError(f"{demo_id}: station {station_id} stock became negative")

        total_distance += distance
        makespan = max(makespan, previous_arrive)

    if not _near(total_distance, float(metrics["distance_km"])):
        raise ValueError(f"{demo_id}: metrics.distance_km != {total_distance}")
    if not _near(makespan, float(metrics["makespan_minutes"])):
        raise ValueError(f"{demo_id}: metrics.makespan_minutes != {makespan}")

    unmet = sum(max(0, station["target"] - stock[station_id]) for station_id, station in stations.items())
    if metrics["complete"] and unmet:
        raise ValueError(f"{demo_id}: plan is complete, but unmet target is {unmet}")
    if int(metrics["unmet_target"]) != unmet:
        raise ValueError(f"{demo_id}: metrics.unmet_target != {unmet}")


def validate_demos() -> None:
    demos = load_demos()
    by_id = {demo.get("id"): demo for demo in demos}
    if len(by_id) != len(demos):
        raise SystemExit("frontend/data/demo-data.js contains duplicate ids")
    for level, scenario in DEMO_SPECS:
        if scenario not in by_id:
            raise SystemExit(f"frontend/data/demo-data.js is missing {scenario}")
        demo = by_id[scenario]
        if demo.get("level") != level or demo.get("method") != "optimizer":
            raise SystemExit(f"{scenario}: level/method do not match the {level} optimizer demo")
        try:
            _check_demo(demo)
        except ValueError as error:
            raise SystemExit(f"frontend/data/demo-data.js: {error}") from error
    print(f"demo data: {len(demos)} scenarios are consistent")


def _compact_case(case: dict) -> dict:
    period = case.get("period", "morning")
    stations = []
    for station in case["stations"]:
        item = {
            "id": station["id"],
            "node": station["node_id"],
            "kind": station["kind"],
            "available": station["available"],
            "target": station["target"],
        }
        for extra in ("charge_needed", "charger_slots"):
            if extra in station:
                item[extra] = station[extra]
        stations.append(item)

    return {
        "id": case["id"],
        "difficulty": case.get("difficulty", ""),
        "period": period,
        "day_type": case.get("day_type", "weekday"),
        "deadline_minutes": case["deadline_minutes"],
        "nodes": [
            {
                "id": node["id"],
                "x": round(float(node.get("x_km", node.get("x", 0))), 6),
                "y": round(float(node.get("y_km", node.get("y", 0))), 6),
            }
            for node in case["nodes"]
        ],
        "edges": [
            {
                "id": edge["id"],
                "from": edge["from"],
                "to": edge["to"],
                "km": edge["distance_km"],
                "min": edge["travel_minutes"][period],
            }
            for edge in case["edges"]
        ],
        "stations": stations,
        "trucks": [
            {
                "id": truck["id"],
                "start": truck["start_node_id"],
                "capacity": truck["capacity"],
                "initial_load": truck.get("initial_load", 0),
            }
            for truck in case["trucks"]
        ],
        "events": [
            {"at": event["at_minute"], "edges": list(event["edge_ids"])}
            for event in case.get("events", [])
        ],
    }


def _compact_evaluation(evaluation: dict) -> dict:
    return {
        "metrics": {
            "makespan_minutes": evaluation["makespan_minutes"],
            "distance_km": evaluation["distance_km"],
            "vehicle_minutes": evaluation["vehicle_minutes"],
            "complete": evaluation["complete"],
            "unmet_target": evaluation["unmet_target"],
            "target_coverage": evaluation["target_coverage"],
            "reroute_count": evaluation["reroute_count"],
        },
        "routes": [
            {
                "truck_id": route["truck_id"],
                "minutes": route["minutes"],
                "distance_km": route["distance_km"],
                "traversals": [
                    {
                        "edge": traversal["edge_id"],
                        "depart": traversal["depart_minute"],
                        "arrive": traversal["arrive_minute"],
                    }
                    for traversal in route["traversals"]
                ],
                "visits": [
                    {
                        "station": visit["station_id"],
                        "at": visit["at_minute"],
                        "pickup": visit["pickup"],
                        "drop": visit["drop"],
                        "pickup_charge": visit["pickup_charge"],
                        "drop_charge": visit["drop_charge"],
                    }
                    for visit in route["visits"]
                ],
                "reroutes": route.get("reroutes", []),
            }
            for route in evaluation["routes"]
        ],
    }


def _run(command: list[str], cwd: Path) -> None:
    print("+ " + " ".join(command))
    subprocess.run(command, cwd=cwd, check=True, stdout=subprocess.DEVNULL)


def regenerate_demos() -> None:
    if shutil.which("uv") is None:
        raise SystemExit("uv is required to regenerate demo data")
    uv = shutil.which("uv")
    demos = []
    with tempfile.TemporaryDirectory(prefix="scooter-demos-") as directory:
        work = Path(directory)
        for level, scenario in DEMO_SPECS:
            case_path = REPO / "services" / "benchmark" / "cases" / f"{scenario}.json"
            if not case_path.exists():
                raise SystemExit(f"missing benchmark case {case_path}")
            solution_path = work / f"{scenario}-solution.json"
            evaluation_path = work / f"{scenario}-evaluation.json"

            _run(
                [
                    uv,
                    "run",
                    "--directory",
                    str(REPO / "services" / "optimizer"),
                    "--locked",
                    "python",
                    "scooter_rebalancing.py",
                    "--case",
                    str(case_path),
                    "--seed",
                    "42",
                    "--quiet",
                    "--out",
                    str(solution_path),
                ],
                cwd=FRONTEND,
            )
            _run(
                [
                    uv,
                    "run",
                    "--directory",
                    str(REPO / "services" / "benchmark"),
                    "--locked",
                    "python",
                    "benchmark.py",
                    "evaluate",
                    str(case_path),
                    str(solution_path),
                    "--output",
                    str(evaluation_path),
                ],
                cwd=FRONTEND,
            )

            case = json.loads(case_path.read_text(encoding="utf-8"))
            evaluation = json.loads(evaluation_path.read_text(encoding="utf-8"))
            compact_case = _compact_case(case)
            demos.append(
                {
                    "id": scenario,
                    "level": level,
                    "label": f"{level.capitalize()} · {len(compact_case['nodes'])} intersections",
                    "method": "optimizer",
                    "case": compact_case,
                    "evaluation": _compact_evaluation(evaluation),
                }
            )

    payload = json.dumps(demos, ensure_ascii=False, separators=(",", ":"))
    DEMO.write_text(DEMO_PREFIX + payload + ";\n", encoding="utf-8")
    validate_demos()
    write_page()
    print(f"wrote {DEMO.relative_to(REPO)} and {STANDALONE.relative_to(REPO)}")


def check() -> None:
    validate_demos()
    generated = build_page()
    current = read(STANDALONE)
    if generated != current:
        raise SystemExit(
            "frontend/scooter-city.html is out of date; run `python3 frontend/build.py`"
        )
    if "src=\"styles.css\"" in current or "src=\"app.js\"" in current:
        raise SystemExit("frontend/scooter-city.html still references separate source files")
    print("single-file page: scooter-city.html is in sync")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="verify demo data and the single-file page")
    parser.add_argument("--demos", action="store_true", help="regenerate demo data with uv, then rebuild the page")
    args = parser.parse_args()

    if args.check and args.demos:
        parser.error("choose either --check or --demos")
    if args.check:
        check()
    elif args.demos:
        regenerate_demos()
    else:
        write_page()
        print(f"wrote {STANDALONE.relative_to(REPO)}")


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as error:
        raise SystemExit(f"command failed with exit code {error.returncode}") from error
    except KeyboardInterrupt:
        sys.exit(130)
