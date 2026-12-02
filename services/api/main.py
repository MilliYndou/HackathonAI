"""HTTP adapter between the web map and the native optimizer."""

from __future__ import annotations

import logging
import sys
import threading
import time
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

HERE = Path(__file__).resolve().parent
for optimizer_dir in (HERE / "optimizer", HERE.parent / "optimizer"):
    if optimizer_dir.is_dir():
        sys.path.insert(0, str(optimizer_dir))

from scooter_rebalancing import LEVELS, make_scenario, run_scenario  # noqa: E402

from station_placement import _radius, generate_requests, greedy_relocate  # noqa: E402

from native_adapter import build_payload  # noqa: E402

logger = logging.getLogger("scooter.api")

SOLVE_SLOTS = threading.BoundedSemaphore(2)


class SolveRequest(BaseModel):
    level: str = "hard"
    transition: int = Field(default=0, ge=0, le=3)
    seed: int = Field(default=42, ge=0, le=2**32 - 1)
    day_type: str = "weekday"
    blocks: int = Field(default=1, ge=0, le=3)


class SolveResponse(BaseModel):
    case: dict[str, Any]
    evaluation: dict[str, Any]
    meta: dict[str, Any]


class StationPlaceRequest(BaseModel):
    level: str = "medium"
    transition: int = Field(default=0, ge=0, le=3)
    seed: int = Field(default=42, ge=0, le=2**32 - 1)
    day_type: str = "weekday"
    requests: int = Field(default=150, ge=10, le=500)
    walking_minutes: float = Field(default=10.0, ge=1.0, le=60.0)
    max_relocations: int = Field(default=8, ge=1, le=30)


class StationPlaceResponse(BaseModel):
    level: str
    transition: int
    seed: int
    day_type: str
    requests: int
    walking_radius_km: float
    coverage_before: float
    coverage_after: float
    covered_before: int
    covered_after: int
    van_probe_before: float
    van_probe_after: float
    relocations: list[dict[str, Any]]
    n_relocations: int
    full_before: dict[str, Any]
    full_after: dict[str, Any]


app = FastAPI(title="Scooter City optimizer", version="0.2.0")


@app.get("/healthz")
def healthz() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/levels")
def levels() -> list[dict[str, Any]]:
    return [
        {
            "id": name,
            "label": name.capitalize(),
            "scooters": config["n_scooters"],
            "vans": config["n_vans"],
            "zones": config["n_zones"],
            "cols": config["cols"],
            "rows": config["rows"],
            "imbalance": config["imbalance"],
        }
        for name, config in LEVELS.items()
    ]


@app.post("/station-place", response_model=StationPlaceResponse)
def station_place(request: StationPlaceRequest) -> StationPlaceResponse:
    """Analyse demand coverage of the current station layout and propose relocations."""
    if request.level not in LEVELS:
        raise HTTPException(status_code=422, detail=f"Unknown level: {request.level}")
    if not SOLVE_SLOTS.acquire(blocking=False):
        raise HTTPException(status_code=429, detail="Optimizer is busy, retry shortly")

    try:
        scenario = make_scenario(
            request.level,
            request.transition,
            request.seed,
            request.day_type,
        )
        radius_km = _radius(request.walking_minutes, 5.0)
        requests = generate_requests(
            scenario.city, scenario.zones, request.requests, request.seed
        )
        result = greedy_relocate(
            scenario,
            requests,
            request.max_relocations,
            radius_km,
            0.2,
            request.seed,
            full_metric=True,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("Station placement failed")
        raise HTTPException(status_code=500, detail="Station placement failed") from exc
    finally:
        SOLVE_SLOTS.release()

    return StationPlaceResponse(
        level=request.level,
        transition=request.transition,
        seed=request.seed,
        day_type=request.day_type,
        requests=request.requests,
        walking_radius_km=result["walking_radius_km"],
        coverage_before=result["coverage_before"],
        coverage_after=result["coverage_after"],
        covered_before=result["covered_before"],
        covered_after=result["covered_after"],
        van_probe_before=result["van_probe_before"],
        van_probe_after=result["van_probe_after"],
        relocations=result["relocations"],
        n_relocations=result["n_relocations"],
        full_before=result["full_before"],
        full_after=result["full_after"],
    )


@app.post("/solve", response_model=SolveResponse)
def solve_case(request: SolveRequest) -> SolveResponse:
    if request.level not in LEVELS:
        raise HTTPException(status_code=422, detail=f"Unknown level: {request.level}")
    if not SOLVE_SLOTS.acquire(blocking=False):
        raise HTTPException(status_code=429, detail="Optimizer is busy, retry shortly")

    try:
        started = time.perf_counter()
        try:
            scenario = make_scenario(
                request.level,
                request.transition,
                request.seed,
                request.day_type,
            )
            block_fracs = [
                (index + 1) / (request.blocks + 1) * 0.8
                for index in range(request.blocks)
            ]
            result = run_scenario(scenario, block_fracs, request.seed, verbose=False)
            case, evaluation = build_payload(
                scenario, result, request.seed, request.day_type
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except Exception as exc:
            logger.exception("Optimization failed")
            raise HTTPException(status_code=500, detail="Optimization failed") from exc

        return SolveResponse(
            case=case,
            evaluation=evaluation,
            meta={
                "level": request.level,
                "transition": request.transition,
                "seed": request.seed,
                "day_type": request.day_type,
                "blocks": request.blocks,
                "solve_ms": round((time.perf_counter() - started) * 1000),
            },
        )
    finally:
        SOLVE_SLOTS.release()
