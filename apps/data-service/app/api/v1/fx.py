"""
Exchange-rate endpoints.

    GET  /api/v1/fx/summary?pair=AUD/CNY   series, statistics, bank board, alerts
    GET  /api/v1/fx/context?pair=AUD/CNY   drivers, calendar, official releases, briefs
    POST /api/v1/fx/refresh?pair=AUD/CNY   fetch what is missing, evaluate alerts

Both read and write the app's Postgres directly (see app/fx/store.py), so they
answer 503 when it is down rather than serving a stale in-memory copy.
"""
from __future__ import annotations

import time
from typing import Any, Dict

from fastapi import APIRouter, Query
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from ...fx import service
from ...fx.pairs import UnknownPair
from ...fx.store import DatabaseUnavailable
from ...models.responses import ApiResponse, ErrorDetail, Meta
from ...services.log_forwarder import forward_log

router = APIRouter()


def _error(status: int, code: str, message: str, started: float) -> JSONResponse:
    body = ApiResponse[Dict[str, Any]](
        success=False,
        error=ErrorDetail(code=code, message=message),
        meta=Meta(duration_ms=int((time.time() - started) * 1000)),
    )
    return JSONResponse(status_code=status, content=body.model_dump(mode="json"))


async def _run(fn, pair: str, event: str):
    started = time.time()
    try:
        data = await run_in_threadpool(fn, pair)
    except UnknownPair as exc:
        return _error(400, "INVALID_PAIR", str(exc), started)
    except DatabaseUnavailable as exc:
        forward_log("ERROR", event, f"FX {pair}: {exc}", {"pair": pair})
        return _error(503, "DB_UNAVAILABLE", str(exc), started)
    except Exception as exc:  # noqa: BLE001 — reported, not swallowed
        forward_log("ERROR", event, f"FX {pair} failed: {exc}", {"pair": pair})
        return _error(500, "FETCH_ERROR", str(exc), started)

    return ApiResponse[Dict[str, Any]](
        success=True,
        data=data,
        meta=Meta(duration_ms=int((time.time() - started) * 1000)),
    )


@router.get("/summary", response_model=ApiResponse[Dict[str, Any]])
async def fx_summary(pair: str = Query("AUD/CNY", description="e.g. AUD/CNY")):
    return await _run(service.summary, pair, "fx_summary")


@router.get("/context", response_model=ApiResponse[Dict[str, Any]])
async def fx_context(pair: str = Query("AUD/CNY", description="e.g. AUD/CNY")):
    """Drivers, calendar, official releases and briefs — read-only."""
    return await _run(service.context, pair, "fx_context")


@router.post("/refresh", response_model=ApiResponse[Dict[str, Any]])
async def fx_refresh(pair: str = Query("AUD/CNY", description="e.g. AUD/CNY")):
    result = await _run(service.refresh, pair, "fx_refresh")
    if isinstance(result, ApiResponse):
        data = result.data or {}
        forward_log(
            "INFO", "fx_refresh",
            f"FX {pair}: +{data.get('inserted', 0)} fixings, {len(data.get('new_alerts', []))} new alert(s)",
            {"pair": pair, "inserted": data.get("inserted"), "errors": data.get("errors")},
        )
    return result
