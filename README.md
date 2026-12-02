# Scooter rebalancing

A prototype for planning the redistribution of scooters between parking hubs, plus a
separate set of benchmarks for checking routes on synthetic scenarios.

## Layout

```text
services/
  optimizer/   scenario generation, optimisation and route simulation
  benchmark/   dev-only scenarios, evaluator and tests
  api/         HTTP wrapper over the optimizer and evaluator for the frontend
frontend/      web map of the city with routes and a timeline
```

The optimizer matches surplus with deficit, finds paths with A*, distributes tasks
between vans with a genetic algorithm and refines the result with simulated annealing.
When roads close, it simulates re-planning.

The optimizer accepts both its own synthetic scenarios and benchmark input. In
benchmark mode it builds a stop plan on a directed graph and accounts for instant
loading. Routes between stops and closures are handled by the benchmark evaluator:
this mode does not yet validate the optimizer's own router and dynamic re-planning.
The format and metrics are described in the [benchmark documentation](services/benchmark/README.md).

## Visualisation

`frontend/` holds the web map: streets, parking hubs, vans, routes, closures and a
timeline. Run from the repository root:

```bash
docker compose up --build frontend
```

Open <http://localhost:8080>. A different port is set with `FRONTEND_PORT=8081`. The
header lets you choose the level, transition, day type and seed; changing any control
immediately sends a request to `services/api`, which generates a scenario with the
native optimizer and returns `case` and `evaluation`. There is no separate run button.
There are no demo fixtures or JSON uploads from the benchmark — the benchmark remains
dev-only. Details are in the [frontend README](frontend/README.md) and the
[API README](services/api/README.md).

## Run with uv

You need Python 3.15+ and [uv](https://docs.astral.sh/uv/). Each service has its own
virtual environment and lock file. Commands run from the repository root:

```bash
uv run --directory services/optimizer --locked python scooter_rebalancing.py --level easy --seed 42 --blocks 0 --out /tmp/optimizer-result.json
uv run --directory services/optimizer --locked python scooter_rebalancing.py --level easy --day-type weekend --day --out /tmp/day.json
uv run --directory services/benchmark --locked python benchmark.py solve cases/easy_morning_s11.json --output /tmp/benchmark-solution.json
uv run --directory services/benchmark --locked python benchmark.py evaluate cases/easy_morning_s11.json /tmp/benchmark-solution.json
# Compare the optimizer with the baselines on the whole set:
uv run --directory services/benchmark --locked python benchmark.py run --optimizer ../optimizer/scooter_rebalancing.py --output /tmp/comparison.csv
```

On the first run `uv` creates the environment of the corresponding service. All
parameters are available via `--help` on every script. By default the optimizer runs
all levels and writes `results.json` into the current service directory. The
`--day-type weekend` flag enables the weekend profile, `--day` runs the four
transitions carrying stock over, and benchmark mode accounts for night charging. The
benchmark scenarios and evaluator results are described in its README.

## Checks

Each service uses its own Ruff settings. From the repository root:

```bash
uv run --directory services/optimizer --locked ruff format --check .
uv run --directory services/optimizer --locked ruff check .
uv run --directory services/benchmark --locked ruff format --check .
uv run --directory services/benchmark --locked ruff check .
uv run --directory services/benchmark --locked python -m unittest discover -s . -p 'test_*.py' -v
uv run --directory services/optimizer --locked python -m unittest discover -s . -p 'test_*.py' -v
uv run --directory services/api --locked ruff format --check .
uv run --directory services/api --locked ruff check .
uv run --directory services/api --locked python -m unittest discover -s . -p 'test_*.py' -v
```

CI runs these checks, a JavaScript syntax check and the Docker build on push to
`main` and on pull requests to `main`.

## Docker Compose

From the repository root start the frontend, API and optimizer:

```bash
mkdir -p results
export APP_UID=$(id -u) APP_GID=$(id -g)
docker compose up --build
```

The frontend opens at <http://localhost:8080> and keeps running; the optimizer exits
after computing. Stop the containers with `docker compose down`; the frontend port is
changed with `FRONTEND_PORT`.

To additionally run the benchmark with its own baseline algorithms:

```bash
docker compose --profile benchmark up --build
```

All containers run without root. The `APP_UID` and `APP_GID` variables set the owner
of the output files to the current user (default 1000:1000). The optimizer and
benchmark exit after running; the API and frontend stay up. The API is reachable only
inside the Compose network; nginx proxies `/api/` to `api:8000`. The optimizer saves a
summary to `results/optimizer.json`, the benchmark to `results/baseline.csv`. To
change the results directory set `RESULTS_DIR`, e.g.
`RESULTS_DIR=/tmp/scooter-results docker compose up`.

To run a single command with your own parameters:

```bash
docker compose run --rm optimizer --level easy --seed 42 --blocks 0 --out /output/easy.json
docker compose run --rm benchmark solve cases/easy_morning_s11.json --output /output/solution.json
```

## Docker directly

Build the images from the repository root:

```bash
docker build -t scooter-frontend frontend
docker build -f services/api/Dockerfile -t scooter-api services
docker build -t scooter-optimizer services/optimizer
docker build -t scooter-benchmark services/benchmark
```

Examples running with results saved into a local directory:

```bash
mkdir -p results
docker run --rm --user "$(id -u):$(id -g)" -v "$PWD/results:/output" scooter-optimizer --level easy --seed 42 --blocks 0 --quiet --out /output/optimizer.json
docker run --rm --user "$(id -u):$(id -g)" -v "$PWD/results:/output" scooter-benchmark solve cases/easy_morning_s11.json --output /output/solution.json
docker run --rm --user "$(id -u):$(id -g)" -v "$PWD/results:/output" scooter-benchmark evaluate cases/easy_morning_s11.json /output/solution.json
```

The optimizer and benchmark are CLI programs: the containers run a command and exit.
The API and frontend keep running; the frontend image proxies `/api/` to the `api`
service, so run them together through Compose.

The Docker images and CI are pinned by digest: `optimizer`, `benchmark` and `api` use
Python 3.15.2, `frontend` uses nginx-unprivileged. When upgrading the base images,
update the digest in the corresponding Dockerfiles and CI, then re-run the checks.