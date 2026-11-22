"""
Persistent per-provider store of daily series.

Why this exists
---------------
A dataset is bound to one provider, and switching provider re-imports the
whole series so two providers' bars never share one series. Re-importing is
cheap on our side — a few thousand rows — but each one used to be a full pull
from the upstream: a metered quota on Tiingo or Alpha Vantage, a block risk
on the public endpoints. Switching back and forth would pay that every time.

This keeps, per (provider, source, symbol, adjustment), the last full series a
provider returned, on disk, so a re-import costs the upstream only the bars
after what is already held.

Why a top-up is validated rather than appended
----------------------------------------------
Forward-adjusted (qfq) prices are relative to the latest bar: every dividend
or split rewrites the whole history before it. Appending new bars to a cached
qfq series across an ex-date would splice two different adjustment bases into
one series, and nothing downstream would notice. So a top-up asks again for
the last couple of weeks it already holds and compares closes; if any
differ, the cached history is stale and the series is pulled again in full.
Raw and backward-adjusted series pass the same check trivially.

The last cached bar is excluded from the comparison: if it was fetched during
a session it was still forming, and its close moving is not a re-adjustment.

Scope
-----
Daily bars only. Weekly and monthly requests are passed straight through:
they are derived from daily bars upstream and are rarely asked for.
"""
from __future__ import annotations

import json
import logging
import sqlite3
import threading
import time
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger(__name__)

# How far back a top-up re-asks, in calendar days. Two weeks holds about ten
# sessions even across a holiday, which is plenty to see a re-adjustment.
OVERLAP_DAYS = 15

# Closes are compared at this relative tolerance. A provider re-serving the
# same bar returns the same number; a re-adjustment moves it by the dividend
# yield, which is orders of magnitude more.
_REL_TOL = 1e-4

FetchFn = Callable[[Optional[str], Optional[str]], Dict[str, Any]]


def _compact(d: str) -> str:
    """'2026-11-20' or '20261120' -> '20261120'."""
    return d.replace("-", "")


def _dashed(d: str) -> str:
    d = _compact(d)
    return f"{d[:4]}-{d[4:6]}-{d[6:8]}"


@dataclass
class StoredSeries:
    coverage_start: str  # '' means "from the first bar the provider has"
    records: List[Dict[str, Any]]
    meta: Dict[str, Any] = field(default_factory=dict)
    fetched_at: float = 0.0

    @property
    def last_date(self) -> Optional[str]:
        return self.records[-1]["date"] if self.records else None

    def covers(self, start: Optional[str]) -> bool:
        if self.coverage_start == "":
            return True
        return bool(start) and _compact(start) >= self.coverage_start


class SeriesStore:
    """SQLite-backed series keyed by provider, source, symbol and adjustment."""

    def __init__(
        self, path: Path, fresh_seconds: float = 900.0, head_check_seconds: float = 86400.0
    ) -> None:
        self._path = Path(path)
        self._fresh = fresh_seconds
        self._head_check = head_check_seconds
        self._lock = threading.Lock()
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(str(self._path), check_same_thread=False)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute(
            """CREATE TABLE IF NOT EXISTS series (
                   provider TEXT NOT NULL,
                   data_source TEXT NOT NULL,
                   symbol TEXT NOT NULL,
                   adjust TEXT NOT NULL,
                   coverage_start TEXT NOT NULL,
                   fetched_at REAL NOT NULL,
                   meta TEXT NOT NULL,
                   records TEXT NOT NULL,
                   PRIMARY KEY (provider, data_source, symbol, adjust)
               )"""
        )
        self._db.commit()
        self.upstream_calls = 0
        self.served_from_store = 0

    # ------------------------------------------------------------------
    # Persistence
    # ------------------------------------------------------------------

    @staticmethod
    def _key(provider: str, data_source: str, symbol: str, adjust: Optional[str]):
        return (provider, data_source, symbol.strip().upper(), adjust or "none")

    def load(self, key) -> Optional[StoredSeries]:
        with self._lock:
            row = self._db.execute(
                "SELECT coverage_start, fetched_at, meta, records FROM series "
                "WHERE provider=? AND data_source=? AND symbol=? AND adjust=?",
                key,
            ).fetchone()
        if row is None:
            return None
        return StoredSeries(
            coverage_start=row[0], fetched_at=row[1],
            meta=json.loads(row[2]), records=json.loads(row[3]),
        )

    def save(self, key, series: StoredSeries) -> None:
        with self._lock:
            self._db.execute(
                "INSERT OR REPLACE INTO series VALUES (?,?,?,?,?,?,?,?)",
                (*key, series.coverage_start, series.fetched_at,
                 json.dumps(series.meta, ensure_ascii=False),
                 json.dumps(series.records, ensure_ascii=False)),
            )
            self._db.commit()

    # ------------------------------------------------------------------
    # The read path
    # ------------------------------------------------------------------

    def get_history(
        self,
        provider: str,
        data_source: str,
        symbol: str,
        start_date: Optional[str],
        end_date: Optional[str],
        adjust: Optional[str],
        fetch: FetchFn,
        now: Optional[float] = None,
    ) -> Dict[str, Any]:
        """
        Answer a daily-history request, going upstream only for what is missing.

        `fetch(start, end)` calls the provider; it is only ever asked for a
        range open at the end, so whatever it returns runs to the latest bar
        and can stand in for every later request.
        """
        now = time.time() if now is None else now
        key = self._key(provider, data_source, symbol, adjust)
        held = self.load(key)
        want = _compact(start_date) if start_date else ""

        if held is not None and held.covers(start_date):
            if now - held.fetched_at < self._fresh:
                self.served_from_store += 1
                return self._answer(held, start_date, end_date, data_source)

            if self._head_grew(held, fetch, now):
                # The provider now holds bars older than our first one — a
                # TongdaXin install that downloaded more history, say. What
                # it holds is all there is, so take the whole series again.
                logger.info("Series %s gained older history upstream; pulling it again", key)
                want = ""
                held = None

        if held is not None and held.covers(start_date):
            topped = self._top_up(held, fetch)
            if topped is not None:
                if not topped.get("success", True):
                    return topped  # upstream failure: let routing decide
                held.records = topped["records"]
                held.meta.update(topped["meta"])
                held.fetched_at = now
                self.save(key, held)
                return self._answer(held, start_date, end_date, data_source)

            # Re-adjusted since it was stored: pull again over everything the
            # store held. That reaches at least as far back as this request,
            # since covers() just said so.
            logger.info("Series %s re-adjusted upstream; pulling it again", key)
            want = held.coverage_start

        self.upstream_calls += 1
        result = fetch(_dashed(want) if want else None, None)
        if not result.get("success"):
            return result
        data = result["data"]
        series = StoredSeries(
            coverage_start=want,
            records=data.get("records") or [],
            meta={k: v for k, v in data.items() if k != "records"},
            fetched_at=now,
        )
        if series.records:
            self.save(key, series)
        return self._answer(series, start_date, end_date, data_source)

    def _head_grew(self, held: StoredSeries, fetch: FetchFn, now: float) -> bool:
        """
        Whether the provider now has bars before the first one held.

        Only asked of a series held from the provider's first bar, and at
        most once per head_check_seconds: it costs one small request (bars up
        to our first date), which is nothing on our own TongdaXin service but
        not nothing on a metered one. A failed probe changes nothing.
        """
        if held.coverage_start != "" or not held.records:
            return False
        checked = held.meta.get("_head_checked_at", held.fetched_at)
        if now - checked < self._head_check:
            return False
        held.meta["_head_checked_at"] = now
        first = held.records[0]["date"]
        self.upstream_calls += 1
        probe = fetch(None, first)
        if not probe.get("success"):
            return False
        earliest = (probe["data"].get("records") or [{}])[0].get("date")
        return bool(earliest) and earliest < first

    def _top_up(self, held: StoredSeries, fetch: FetchFn) -> Optional[Dict[str, Any]]:
        """
        Fetch from a little before the last held bar and splice if it agrees.

        Returns the merged records, an upstream failure to propagate, or None
        when the held history no longer matches (re-adjusted, or the provider
        has lost bars) and a full pull is needed.
        """
        last = held.last_date
        if last is None:
            return None
        since = (date.fromisoformat(last) - timedelta(days=OVERLAP_DAYS)).isoformat()
        self.upstream_calls += 1
        result = fetch(since, None)
        if not result.get("success"):
            if result.get("error_code") == "NO_DATA":
                return None
            return result
        fresh = result["data"].get("records") or []
        if not _agrees(held.records, fresh, since, last):
            return None
        kept = [r for r in held.records if r["date"] < since]
        return {
            "records": kept + fresh,
            "meta": {k: v for k, v in result["data"].items() if k != "records"},
        }

    @staticmethod
    def _answer(
        series: StoredSeries, start: Optional[str], end: Optional[str], data_source: str
    ) -> Dict[str, Any]:
        lo = _dashed(start) if start else ""
        hi = _dashed(end) if end else "9999-12-31"
        records = [r for r in series.records if lo <= r["date"] <= hi]
        if not records:
            return {
                "success": False,
                "error": "No data in the requested range",
                "error_code": "NO_DATA",
            }
        data = {k: v for k, v in series.meta.items() if not k.startswith("_")}
        data.update({
            "data_source": data_source,
            "first_date": records[0]["date"],
            "last_date": records[-1]["date"],
            "row_count": len(records),
            "records": records,
        })
        # The provider's first bar, known only when the series is held from it.
        # Lets a caller holding a shorter copy see that more history exists
        # even when it only asked for the last few weeks.
        if series.coverage_start == "" and series.records:
            data["available_from"] = series.records[0]["date"]
        return {"success": True, "data": data}


def _agrees(held: List[Dict[str, Any]], fresh: List[Dict[str, Any]], since: str, last: str) -> bool:
    """Do the held and fresh bars in [since, last) carry the same closes?"""
    old = {r["date"]: r.get("close") for r in held if since <= r["date"] < last}
    new = {r["date"]: r.get("close") for r in fresh}
    common = [d for d in old if d in new]
    if old and not common:
        return False  # the provider no longer serves bars we hold
    for d in common:
        a, b = old[d], new[d]
        if a is None or b is None:
            continue
        if abs(a - b) > max(1e-9, _REL_TOL * abs(b)):
            return False
    return True


_store: Optional[SeriesStore] = None
_store_lock = threading.Lock()


def get_series_store() -> SeriesStore:
    global _store
    with _store_lock:
        if _store is None:
            from ..config import get_settings
            settings = get_settings()
            _store = SeriesStore(
                Path(settings.series_store_path),
                fresh_seconds=settings.series_store_fresh_seconds,
                head_check_seconds=settings.series_store_head_check_seconds,
            )
        return _store
