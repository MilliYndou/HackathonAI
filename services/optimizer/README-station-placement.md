# Station placement

Extra functionality on top of the base rebalancing pipeline
(`scooter_rebalancing.py`): relocating stations so that they cover user demand
better, **without hurting the vans**.

The base optimizer treats station positions as fixed and only balances the scooter
stock between them. This module adds an "upper level": given a set of point-to-point
requests (where a user wants to travel), it evaluates how well the current station
layout covers those requests, then greedily relocates a bounded number of stations to
grow coverage while keeping the impact on the vans modest.

Three files in `services/optimizer/`:

- `station_placement.py` — core: request generator, coverage metric, van-impact
  proxy, greedy relocation, CLI.
- `plot_coverage.py` — generates a standalone HTML with two "before/after" maps.
- `test_station_placement.py` — unit tests.

## Problem statement and assumptions

- **User request** — a synthetic OD pair `(origin, dest)` drawn from the city graph
  nodes. Points are generated with a bias toward zone nodes (more realistic demand).
- **Request "coverage"** — `origin` AND `dest` are within walking reach of some
  station. Walking reach is the graph distance in kilometres from the point to the
  nearest station, bounded by a threshold:

  ```
  radius_km = walking_minutes * walk_speed_kmh / 60
  ```

  By default `walking_minutes=6`, `walk_speed=5.0 km/h` ⇒ ~0.5 km. **Important:** with
  a graph grid step of ~0.9 km, a radius smaller than one cell gives almost no gain;
  for a convincing demo use `--walking-minutes 10–12` (~0.83–1.0 km).
- **Station relocation** — only the graph node of a zone changes; the number of
  stations is preserved. A zone may be relocated more than once during the greedy
  search.
- **Van impact** — a fast proxy: the sum of shortest distances over all
  "surplus → deficit" pairs implied by the current layout. A move is accepted only if
  it strictly raises coverage and the proxy stays within
  `baseline * (1 + max_cost_increase)`.
- **Optionally** (`--full-metric`) the real optimizer runs before/after
  (`run_scenario`) so the report includes makespan and total van distance for
  presentations/benchmarking.

## How to run

Commands run from the repository root (need Python 3.15+ and `uv`):

```bash
# layout and metrics for an easy scenario (seed 42, transition 3 = NIGHT->MORNING)
uv run --directory services/optimizer --locked python \
  services/optimizer/station_placement.py \
  --level easy --seed 42 --requests 150 --walking-minutes 10 \
  --max-relocations 8 --max-cost-increase 0.2 --out result.json

# with a full optimizer run before/after (makespan, distance)
uv run --directory services/optimizer --locked python \
  services/optimizer/station_placement.py --level medium --full-metric \
  --out result.json

# standalone "before/after" HTML map (graph, stations, covered/uncovered requests)
uv run --directory services/optimizer --locked python \
  services/optimizer/plot_coverage.py --level medium --out coverage.html

# unit tests for the module
uv run --directory services/optimizer --locked \
  python -m unittest test_station_placement -v
```

## CLI options (station_placement.py)

| Flag | Default | Description |
|---|---|---|
| `--level` | `easy` | `easy` / `medium` / `hard` |
| `--transition` | `3` | transition index: 0 MORNING->DAY, 1 DAY->EVENING, 2 EVENING->NIGHT, 3 NIGHT->MORNING |
| `--seed` | `42` | seed for the scenario and request generator |
| `--day-type` | `weekday` | `weekday` / `weekend` |
| `--requests` | `200` | number of synthetic OD requests |
| `--walking-minutes` | `6.0` | walking reach in minutes (coverage threshold) |
| `--walk-speed` | `5.0` | pedestrian speed, km/h |
| `--max-relocations` | `5` | maximum number of station relocations |
| `--max-cost-increase` | `0.15` | allowed growth of the van proxy (fraction of baseline) |
| `--full-metric` | `false` | run the real optimizer before/after |
| `--out` | — | path for the JSON result |

## Result format

`station_placement.py` prints (and writes to `--out`) JSON like:

```json
{
  "requests": 150,
  "walking_radius_km": 0.833,
  "max_cost_increase": 0.2,
  "coverage_before": 0.24,
  "coverage_after": 0.3733,
  "covered_before": 36,
  "covered_after": 56,
  "van_probe_before": 269.935,
  "van_probe_after": 266.379,
  "relocations": [
    {"station_id": 13, "from_node": 40, "to_node": 27}
  ],
  "n_relocations": 5
}
```

With `--full-metric` these blocks are added:

```json
"full_before": {"makespan_min": 100.19, "total_distance_km": 115.1, "tasks": 12, "n_vans": 3},
"full_after":  {"makespan_min": 74.1,   "total_distance_km": 85.04, "tasks": 12, "n_vans": 3}
```

Fields:

- `*_before` / `*_after` — metrics before and after relocation.
- `coverage_*` — share of covered requests (`covered_*` is the absolute count).
- `van_probe_*` — proxy of total "van work" (sum of S→D distances).
- `relocations` — list of moves `{station_id, from_node, to_node}`.
- `full_*` — real optimizer metrics: `makespan_min`, `total_distance_km`, number of
  `tasks`, number of `n_vans`.

## Observed results (demo, `--requests 150 --walking-minutes 10`)

| level | coverage before → after | relocations | makespan before → after, min | distance before → after, km |
|---|---|---|---|---|
| easy | 0.287 → 0.320 | 1 | 97.3 → 97.6 | 78.0 → 79.1 |
| medium | 0.240 → 0.373 | 5 | 100.2 → 74.1 | 115.1 → 85.0 |
| hard | 0.333 → 0.433 | 3 | 60.1 → 59.8 | 110.0 → 102.2 |

Key effect: on `medium`/`hard` coverage grows noticeably (+9…+13 p.p.), while the full
van metrics **improve rather than worsen** (makespan and distance drop) — stations
settle closer to demand clusters.

## Known limitations

- **Speed.** The greedy scan over all nodes on `hard` takes ~2–4 min
  (`O(max_relocations × stations × nodes × requests)`). Fine for a demo; if needed,
  candidates can be restricted to the neighbourhood of each zone.
- **Radius below the grid step** (e.g. 6 min ≈ 0.5 km at a step of ~0.9 km) gives
  almost no gain — see the walking-reach section.
- The van proxy (`van_probe_sum`) does not exactly reproduce the optimizer; use
  `--full-metric` for precise numbers.