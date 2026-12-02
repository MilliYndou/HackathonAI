"""Serialize a native optimizer scenario and run into the web payload."""

from __future__ import annotations

from typing import Any

from scooter_rebalancing import CAPACITY, CONGESTION

PERIODS = {
    "MORNING": "morning",
    "DAY": "daytime",
    "EVENING": "evening",
    "NIGHT": "night",
}

KINDS = {
    "RES": "residential",
    "BIZ": "business",
    "HUB": "transit",
    "MALL": "business",
    "UNI": "transit",
    "NIGHT": "leisure",
    "PARK": "leisure",
}


def node_id(index: int) -> str:
    return f"n{index:03d}"


def edge_id(source: int, target: int) -> str:
    return f"{node_id(source)}_{node_id(target)}"


def build_payload(
    scn, result: dict, seed: int, day_type: str
) -> tuple[dict[str, Any], dict[str, Any]]:
    city = scn.city
    period = PERIODS[scn.work_slot]
    nodes = [
        {"id": node_id(index), "x_km": round(x, 4), "y_km": round(y, 4)}
        for index, (x, y) in city.coords.items()
    ]

    edges = []
    for source, neighbours in city.adj.items():
        for target, edge in neighbours.items():
            if source >= target:
                continue
            minutes = edge.base_time * (1 + CONGESTION[scn.work_slot] * edge.central)
            for start, end in ((source, target), (target, source)):
                edges.append(
                    {
                        "id": edge_id(start, end),
                        "from": node_id(start),
                        "to": node_id(end),
                        "distance_km": round(edge.length, 4),
                        "travel_minutes": {period: round(minutes, 4)},
                    }
                )

    stations = [
        {
            "id": f"s{zone.zid}",
            "node_id": node_id(zone.node),
            "kind": KINDS.get(zone.kind, "business"),
            "available": scn.current[zone.zid],
            "target": scn.target[zone.zid],
        }
        for zone in scn.zones
    ]
    trucks = [
        {
            "id": f"v{van.vid}",
            "start_node_id": node_id(van.start_node),
            "capacity": CAPACITY,
            "initial_load": 0,
        }
        for van in scn.vans
    ]
    events = []
    for record in result["replans"]:
        source, target = record["edge"]
        events.append(
            {
                "at_minute": record["time"],
                "edge_ids": [edge_id(source, target), edge_id(target, source)],
            }
        )

    routes = []
    for truck_id, log in result["logs"].items():
        traversals = []
        visits = []
        previous = None
        for step in log:
            if previous is not None and step.node != previous.node:
                traversals.append(
                    {
                        "edge": edge_id(previous.node, step.node),
                        "depart": round(previous.t, 4),
                        "arrive": round(step.t, 4),
                    }
                )
            if step.action in ("pickup", "drop"):
                task = result["tasks"][step.tid]
                zone = task.src_zone if step.action == "pickup" else task.dst_zone
                visits.append(
                    {
                        "station": f"s{zone}",
                        "at": round(step.t, 4),
                        "pickup": task.qty if step.action == "pickup" else 0,
                        "drop": task.qty if step.action == "drop" else 0,
                        "pickup_charge": 0,
                        "drop_charge": 0,
                    }
                )
            previous = step

        routes.append(
            {
                "truck_id": f"v{truck_id}",
                "minutes": round(result["finish"][truck_id], 4),
                "distance_km": round(result["dist"][truck_id], 4),
                "traversals": traversals,
                "visits": visits,
                "reroutes": [],
            }
        )

    complete = result["final_counts"] == scn.target
    total_target = sum(scn.target)
    achieved = sum(
        min(current, target)
        for current, target in zip(result["final_counts"], scn.target, strict=True)
    )
    unmet = sum(
        max(0, target - current)
        for current, target in zip(result["final_counts"], scn.target, strict=True)
    )
    metrics = {
        "makespan_minutes": round(result["makespan"], 4),
        "distance_km": round(result["total_distance"], 4),
        "vehicle_minutes": round(sum(result["finish"].values()), 4),
        "complete": complete,
        "unmet_target": unmet,
        "target_coverage": round(achieved / total_target, 4) if total_target else 1.0,
        "reroute_count": sum(
            1 for record in result["replans"] if record.get("affects_plan")
        ),
    }

    case = {
        "id": f"{scn.level}_{period}_s{seed}",
        "difficulty": scn.level,
        "period": period,
        "day_type": day_type,
        "deadline_minutes": scn.window,
        "nodes": nodes,
        "edges": edges,
        "stations": stations,
        "trucks": trucks,
        "events": events,
    }
    return case, {"metrics": metrics, "routes": routes}
