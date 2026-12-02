# Scooter rebalancing benchmarks — version 2

The suite has 1 000 synthetic weekday scenarios. All of them have **150–200
scooters**, **2–5 vans with capacity 10**, and the vans start empty. Each city is given
as a weighted road graph. You can only travel along edges. Every edge has a length in
kilometres and a separate travel time for morning, day, evening and night.

| Group | Scenarios | Map nodes | Vans | Closures |
|---|---:|---:|---:|---:|
| Easy | 331 | 8 | 2 | 1 |
| Medium | 330 | 24 | 3 | 1 |
| Hard | 330 | 64 | 5 | 2 |
| Control cases | 9 | 5 | 2 | 0–1 |

For ordinary scenarios `period` denotes the travel period, and the target stock is the
distribution for the next period. The deadline in minutes is counted from the start of
the run. The sum of target stocks equals the initial stock. Events close both
directions of the chosen road while still allowing travel through other roads. Loading
and unloading are instant, charging is automatic. Returning to base is not required by
default.

## Quick start

Commands run from the `services/benchmark` directory; on first run `uv` creates the
service environment:

```bash
uv run --locked python benchmark.py solve cases/easy_morning_s11.json --output /tmp/scooter-solution.json
uv run --locked python benchmark.py evaluate cases/easy_morning_s11.json /tmp/scooter-solution.json
uv run --locked python benchmark.py run --solutions results/solutions
uv run --locked python benchmark.py run --optimizer ../optimizer/scooter_rebalancing.py --output /tmp/comparison.csv
uv run --locked python -m unittest discover -s . -p 'test_*.py' -v
```

`benchmark.py run --optimizer ../optimizer/scooter_rebalancing.py` additionally runs
the optimizer for each scenario and writes its results alongside the baselines. The
optimizer time includes spawning the child process. The optimizer passes stops, and the
evaluator's router handles roads and closures.

`benchmark.py run` writes `results/baseline.csv` with two methods per scenario. `no_op`
transports nothing. `greedy` builds a feasible plan with a simple greedy method and
uses graph search. These are comparison baselines; the global optimum is not computed.
`generate.py` reproduces the suite. For your own suite use
`generate.py --count 250 --output /tmp/scooter-cases` or `--seeds 101 202 303`. The
`--day-types weekday weekend` and `--charging` flags add weekends and night charging
(extra functionality, not part of the required set). The `--ultimate` key builds the
full suite: all levels, periods, weekdays and weekends, charging in evening and night
scenarios; by default ten seeds give 330 scenarios. The `ultimate` level is an 11×9
grid, 320–400 scooters and 8–10 vans, closures spread across the whole window and
sometimes cascading; it is not part of the ordinary suite. The control case
`edge_charging_shortfall` checks reporting when discharged scooters run out of charger
slots. The manifest contains a SHA-256 of every input.

## Command input

| Field | Meaning |
|---|---|
| `nodes` | Graph nodes with IDs. Coordinates, when present, suit visualisation. |
| `edges` | Directed roads with `id`, `from`, `to`, `distance_km` and `travel_minutes` per period `morning`, `daytime`, `evening`, `night`. The two directions have separate IDs. |
| `stations` | Parking hubs with `id`, `node_id`, `available` and `target`. A junction may have no parking hub. |
| `stations[].charge_needed`, `charger_slots` | Optionally: how many scooters at the hub need charging and how many discharged ones it can accept. |
| `trucks` | `id`, `start_node_id`, `capacity`, `initial_load`. |
| `events` | Closures with the time `at_minute` from the start of the ride and the list of closed `edge_ids`. An event applies before new entries onto an edge in the same minute. |
| `period`, `day_type`, `deadline_minutes` | The graph weight key, the demand profile (`weekday` or `weekend`) and the time by which rides must finish. |

When adapting the prototype, the naming correspondences are: `stations → zones`,
`available → current`, `trucks → vans`, `daytime → day`. When renaming a period,
change the keys in `travel_minutes` too.

### How to submit a route to the evaluator

```json
{
  "routes": [
    {"truck_id": "v0", "stops": [
      {"station_id": "a", "pickup": 6},
      {"station_id": "d", "drop": 6, "edge_ids": ["A_X", "X_C", "C_D"]}
    ]}
  ]
}
```

Each van has one entry in `routes`, and its stops go in order. At a stop unloading
happens first, then loading. The `pickup_charge` and `drop_charge` fields move
discharged scooters: they count into `pickup`/`drop` and toward capacity. With
`edge_ids` given, the evaluator checks the actually declared path, connectivity, entry
time onto each road and absence of closure. If the field is omitted, the evaluator
finds the fastest path itself, re-searching from the next node on a closure. A van
that already entered a closing edge reaches the next node. To check the team's own
router, pass its actual paths with `edge_ids`. The automatic mode measures the stop
plan with the evaluator's router.

### How to read results

- `makespan_minutes` — the finish time of the last van. Rides are modelled in
  parallel.
- `distance_km` — the total length of all edges travelled by the vans.
  `vehicle_minutes` additionally shows the sum of van times.
- `complete` — all stops done, all zones reached their target, the vans are empty.
  `unmet_target` shows the remaining deficit. Compare kilometres and minutes after
  checking plan completeness.
- `unmet_charge` and `charge_coverage` — how many discharged scooters stayed outside
  charger slots and what share of them was placed. In scenarios without charging the
  deficit is zero.
- `routes` contains visits and scooter counts, the actual roads with entry and exit
  times, load, unserved stops and automatic reroutes.

In the control scenario `edge_closure_detour` two vans carry 6 scooters each. At
minute 1, X → D and its reverse direction close. The first van finishes in **8
minutes** via X → C → D, the second in **3 minutes**. The total distance is **4.9 km**,
deficit **0**. The control variant without a closure finishes in **4 minutes** with
**3.5 km**.