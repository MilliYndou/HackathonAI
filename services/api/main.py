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
