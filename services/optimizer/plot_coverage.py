"""Generate a standalone HTML visualisation of station coverage before/after relocation.

Reuses the scenario generator and a fast Dijkstra router. Draws the city graph, station
positions, and request origin/destination points coloured by coverage, for both the
original and the (greedily) relocated layout. Output is a single self-contained .html
file (inline CSS + SVG), no external libraries.
"""

from __future__ import annotations

import argparse
import dataclasses
import math

from scooter_rebalancing import make_scenario
from station_placement import (
    _radius,
    generate_requests,
    greedy_relocate,
)


def _router_dist(city, slot):
    """BFS-style shortest path in km on the weighted graph (Dijkstra on base_time)."""

    # We reuse Router from scooter_rebalancing for consistent path costs.
    from scooter_rebalancing import Router

    return Router(city, slot)


def _layout(city):
    """Project graph coordinates to an SVG viewport box."""
    xs = [p[0] for p in city.coords.values()]
    ys = [p[1] for p in city.coords.values()]
    minx, maxx = min(xs), max(xs)
    miny, maxy = min(ys), max(ys)
    pad = (maxx - minx) * 0.08 + 0.1
    w, h = 900, 700
    sx = (w - 2 * 40) / (maxx - minx + 2 * pad)
    sy = (h - 2 * 40) / (maxy - miny + 2 * pad)
    s = min(sx, sy)

    def proj(x, y):
        px = 40 + (x - minx + pad) * s
        py = 40 + (y - miny + pad) * s
        # flip y so north is up
        py = 40 + (maxy - miny + 2 * pad) * s - (y - miny + pad) * s
        return px, py

    return proj, w, h


def coverage_points(city, requests, stations, radius_km, router):
    """Return list of dicts describing one OD request for the plot."""
    ok_cache: dict[int, bool] = {}

    def ok(node):
        if node not in ok_cache:
            ok_cache[node] = any(
                math.isfinite(dist) and dist <= radius_km
                for _, dist in _point_dists(router, node, stations)
            )
        return ok_cache[node]

    return [
        {"rid": r.rid, "o": r.origin, "d": r.dest, "ok": ok(r.origin) and ok(r.dest)}
        for r in requests
    ]


def _point_dists(router, node, stations):
    out = []
    for s in stations:
        _, dist, _ = router.query(node, s)
        out.append((s, dist))
    return out


def render(scn, requests, radius_km, relocations, out_path):
    router = _router_dist(scn.city, scn.work_slot)
    proj, w, h = _layout(scn.city)

    def node_xy(n):
        x, y = scn.city.coords[n]
        return proj(x, y)

    # original layout
    orig_stations = [z.node for z in scn.zones]

    # relocated layout (apply moves on a copy)
    moved = scn
    new_zones = [dataclasses.replace(z) for z in moved.zones]
    for mv in relocations:
        new_zones = [
            dataclasses.replace(z, node=mv["to_node"] if z.zid == mv["station_id"] else z.node)
            for z in new_zones
        ]
    new_stations = [z.node for z in new_zones]

    # Build edges + nodes SVG
    def edges_svg(stations):
        parts = []
        drawn = set()
        for u, nb in scn.city.adj.items():
            for v in nb:
                e = (u, v) if u < v else (v, u)
                if e in drawn:
                    continue
                drawn.add(e)
                x1, y1 = node_xy(u)
                x2, y2 = node_xy(v)
                parts.append(
                    f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" class="edge"/>'
                )
        return "\n".join(parts)

    def nodes_svg(exclude=()):
        parts = []
        for n in range(scn.city.n):
            x, y = node_xy(n)
            cl = "node" if n not in exclude else "node ghost"
            parts.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="3" class="{cl}"/>')
        return "\n".join(parts)

    def requests_svg(points, stations):
        parts = []
        for p in points:
            ox, oy = node_xy(p["o"])
            dx, dy = node_xy(p["d"])
            cls = "req covered" if p["ok"] else "req"
            parts.append(
                f'<line x1="{ox:.1f}" y1="{oy:.1f}" x2="{dx:.1f}" y2="{dy:.1f}" class="{cls}"/>'
            )
            parts.append(f'<circle cx="{ox:.1f}" cy="{oy:.1f}" r="4" class="od {cls}"/>')
            parts.append(f'<circle cx="{dx:.1f}" cy="{dy:.1f}" r="4" class="od {cls}"/>')
        return "\n".join(parts)

    def stations_svg(stations, label):
        parts = []
        for n in stations:
            x, y = node_xy(n)
            parts.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="8" class="station"/>')
            parts.append(
                f'<text x="{x:.1f}" y="{(y - 10):.1f}" class="sid" '
                f'text-anchor="middle">{label}:{n}</text>'
            )
        return "\n".join(parts)

    html = f"""<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="utf-8">
<title>Coverage before/after station relocation</title>
<style>
  body {{ font-family: 'Segoe UI', Arial, sans-serif; background: #f5f7fb;
         color: #222; margin: 0; padding: 24px; }}
  h1 {{ font-size: 20px; margin: 0 0 4px; }}
.sub {{ color: #666; font-size: 13px; margin-bottom: 16px; }}
  .dot {{ display:inline-block; width:10px; height:10px; border-radius:50%;
          margin-right:4px; vertical-align:middle; }}
  .legend span {{ display: inline-block; margin-right: 14px; }}
  svg {{ display:block; }}
  .edge {{ stroke:#c7cddd; stroke-width:1; }}
  .node {{ fill:#ffffff; stroke:#8a93a8; stroke-width:1; }}
  .node.ghost {{ fill:none; stroke:#b9c0cf; stroke-dasharray:2 2; }}
  .req {{ stroke:#e8a0a0; stroke-width:1.2; opacity:.5; }}
  .req.covered {{ stroke:#7fbe7f; opacity:.55; }}
  .od {{ stroke:#444; stroke-width:1.6; opacity:.85; }}
  .od.covered {{ fill:#2f9e44; stroke:#14532d; }}
  .od:not(.covered) {{ fill:#d9480f; }}
  .station {{ fill:#1d4ed8; stroke:#0b2f8a; stroke-width:1.4; }}
  .sid {{ font-size:11px; fill:#1d4ed8; font-weight:600; }}
</style>
</head>
<body>
  <h1>Покрытие запросов: до и после перестановки станций</h1>
  <div class="sub">Радиус пешей доступности: {radius_km:.2f} км &middot;
    {len(requests)} запросов &middot; {len(relocations)} перемещений</div>

  <div class="panel">
    <h2>До</h2>
    <div class="legend">
      <span><span class="dot" style="background:#2f9e44"></span>покрытый запрос</span>
      <span><span class="dot" style="background:#d9480f"></span>непокрытый запрос</span>
      <span><span class="dot" style="background:#1d4ed8;border-radius:2px"></span>станция</span>
    </div>
    <svg width="{w}" height="{h}">
      {edges_svg(orig_stations)}
      {
        requests_svg(
            coverage_points(scn.city, requests, orig_stations, radius_km, router),
            orig_stations,
        )
    }
      {nodes_svg()}
      {stations_svg(orig_stations, "S")}
    </svg>
  </div>

  <div class="panel">
    <h2>После</h2>
    <div class="legend">
      <span><span class="dot" style="background:#2f9e44"></span>покрытый запрос</span>
      <span><span class="dot" style="background:#d9480f"></span>непокрытый запрос</span>
      <span><span class="dot" style="background:#1d4ed8;border-radius:2px"></span>станция</span>
    </div>
    <svg width="{w}" height="{h}">
      {edges_svg(new_stations)}
      {
        requests_svg(
            coverage_points(scn.city, requests, new_stations, radius_km, router),
            new_stations,
        )
    }
      {nodes_svg()}
      {stations_svg(new_stations, "S")}
    </svg>
  </div>
</body>
</html>
"""
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(html)
    return out_path


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--level", default="easy", choices=["easy", "medium", "hard"])
    ap.add_argument("--transition", type=int, default=3, choices=range(4))
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--day-type", default="weekday", choices=["weekday", "weekend"])
    ap.add_argument("--requests", type=int, default=150)
    ap.add_argument("--walking-minutes", type=float, default=10)
    ap.add_argument("--walk-speed", type=float, default=5.0)
    ap.add_argument("--max-relocations", type=int, default=10)
    ap.add_argument("--max-cost-increase", type=float, default=0.2)
    ap.add_argument("--out", default="coverage.html")
    args = ap.parse_args()

    scn = make_scenario(args.level, args.transition, args.seed, args.day_type)
    requests = generate_requests(scn.city, scn.zones, args.requests, args.seed)
    radius = _radius(args.walking_minutes, args.walk_speed)
    res = greedy_relocate(
        scn, requests, args.max_relocations, radius, args.max_cost_increase, args.seed
    )
    print(
        f"coverage {res['coverage_before']} -> {res['coverage_after']} "
        f"({res['n_relocations']} moves, probe {res['van_probe_before']} -> "
        f"{res['van_probe_after']})"
    )
    render(scn, requests, radius, res["relocations"], args.out)
    print(f"wrote {args.out}")
