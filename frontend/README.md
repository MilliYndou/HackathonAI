# Scooter City — frontend visualization

A standalone visualization for the Scooter rebalancing project. It renders a schematic city, scooter parking hubs, vans, routes, road closures and a replay timeline.

## Run

- `index.html` — source version: `styles.css`, `app.js` and `data/demo-data.js` sit next to it.
- `scooter-city.html` — the same page as one file with CSS, JavaScript and demo data embedded.

Both work locally through `file://`; no server or internet connection is required. The default demo is `hard_morning_s45` with the optimizer plan.

## Build

`index.html` is the source page. After editing `styles.css`, `app.js` or `data/demo-data.js`, regenerate the single-file version from the repository root:

```bash
python3 frontend/build.py            # rebuild scooter-city.html
python3 frontend/build.py --check    # verify sync and demo-data consistency
python3 frontend/build.py --demos    # regenerate demos with uv, then rebuild
```

`--demos` runs the optimizer (seed 42) and the benchmark evaluator for the three demo cases, rewrites `data/demo-data.js` in the compact form used by the page, validates every route and stock change, and rebuilds the standalone page. `--check` performs the same validation without running either service and fails if `scooter-city.html` is out of date. CI runs `--check` on every pull request.

## What it shows

- A full-bleed city map with a street hierarchy (`LINE` / `DRIVE` labels), blocks, houses, fir trees and offices.
- Parking hubs as dark signs with a colored type badge (`R` homes, `O` offices, `T` transit, `P` parks), a scooter icon and the current scooter count.
- A gold border and pulse mean deficit; a green border means the target is reached.
- Van routes: dashed line is the plan, solid line is the traveled path. Road closures are highlighted in gold.
- A timeline with play, scrubbing and speed control; station stock changes over time.
- Summary metrics, a legend with type filters, and a station list sorted by deficit.
- Wheel zoom, drag to pan, click a station to focus it.

## Data

The scenario comes from `services/benchmark/cases/` (or `generate.py`). The frontend uses:

- `nodes[].x_km`, `nodes[].y_km` — map coordinates;
- `edges[]` — directed roads; `travel_minutes[period]` is used for display;
- `stations[].kind` — `residential`, `business`, `transit`, `leisure`;
- `stations[].available`, `stations[].target`;
- `trucks[]`, `events[]`.

Routes and metrics come from the evaluator:

```bash
uv run --directory services/benchmark --locked python benchmark.py evaluate cases/hard_morning_s45.json solution.json --output evaluation.json
```

The evaluation must include `routes[].traversals` (edge IDs and arrival times) and `routes[].visits`. A `solve`-only JSON renders the city but cannot animate routes.

The header buttons load the two files: **Scenario .json** and **Evaluation .json**. You can also pass a combined `{ "case": ..., "evaluation": ... }` object as the scenario file.

## Demo scenarios

Three cities are embedded. Routes were produced by `services/optimizer` and checked by the benchmark evaluator (seed 42):

| Scenario | Nodes | Vans | Time | Distance |
|---|---:|---:|---:|---:|
| `easy_morning_s11` | 8 | 2 | 29.9 min | 18.6 km |
| `medium_morning_s11` | 24 | 3 | 42.0 min | 45.7 km |
| `hard_morning_s45` | 64 | 5 | 94.9 min | 164.3 km |

For comparison, the greedy baseline on `hard_morning_s45` takes 124.0 min and 204.0 km.

## Embedding

`app.js` exposes:

```js
ScooterCity.load(caseJson, evaluationJson); // draw a scenario and routes
ScooterCity.play();
ScooterCity.pause();
ScooterCity.seek(45);                       // simulation minutes
ScooterCity.state;                          // { scenario, time, maxTime }
```

Pass no evaluation to render the city without routes; the timeline will be disabled.

## Structure

- `app.js` normalizes the data, builds the SVG layers (blocks → roads → routes → stations → vans) and updates state over time.
- `data/demo-data.js` contains compact slices of three scenarios and their evaluations.
- `styles.css` uses the `#191A20` / `#24AE66` / `#E3B82A` palette and stacks the map, timeline and panels on narrow screens.
- `build.py` inlines the sources into `scooter-city.html`, validates the embedded routes and metrics, and can regenerate the demo data.

The page accepts the evaluator output as-is: metrics at the top level (`makespan_minutes`, `distance_km`, `complete`, …) and `routes[]` with `traversals[].edge_id` / `depart_minute` / `arrive_minute` and `visits[].station_id` / `at_minute`. The compact demo form (`edge` / `depart` / `arrive`, `station` / `at`) is also understood.
