"""
Persistence for FX series, in the app's Postgres.

The tables are owned by Prisma (packages/db/prisma/schema.prisma: FxFixing,
FxBankQuote, FxAlert); this module only reads and writes rows, the same
arrangement the credential store uses. Every table has a natural composite
key, so writes are idempotent inserts and a re-run on the same day changes
nothing.

Identifiers are quoted because Prisma creates them with the model's casing.
"""
from __future__ import annotations

import logging
from datetime import date
from decimal import Decimal
from typing import Any, Dict, Iterable, List, Optional, Tuple

from ..config import get_settings
from .sources import BankQuote

logger = logging.getLogger(__name__)


class DatabaseUnavailable(RuntimeError):
    """Postgres could not be reached, or the FX tables do not exist yet."""


def connect():
    import psycopg

    url = getattr(get_settings(), "database_url", "") or ""
    if not url:
        raise DatabaseUnavailable("DATABASE_URL is not set")
    try:
        return psycopg.connect(url, connect_timeout=5)
    except psycopg.OperationalError as exc:
        raise DatabaseUnavailable(f"cannot reach Postgres: {exc}") from exc


def latest_fixing_date(conn, pair: str, source: str) -> Optional[date]:
    with conn.cursor() as cur:
        cur.execute(
            'SELECT max("date") FROM "FxFixing" WHERE "pair" = %s AND "source" = %s',
            (pair, source),
        )
        row = cur.fetchone()
    return row[0] if row else None


def insert_fixings(conn, pair: str, source: str, rows: Iterable[Tuple[date, Decimal]]) -> int:
    rows = list(rows)
    if not rows:
        return 0
    with conn.cursor() as cur:
        cur.executemany(
            'INSERT INTO "FxFixing" ("pair", "source", "date", "rate") VALUES (%s, %s, %s, %s) '
            'ON CONFLICT DO NOTHING',
            [(pair, source, d, r) for d, r in rows],
        )
        # executemany's rowcount is the total across statements in psycopg 3.
        return max(cur.rowcount, 0)


def load_fixings(conn, pair: str, source: str) -> Tuple[List[str], List[float]]:
    with conn.cursor() as cur:
        cur.execute(
            'SELECT "date", "rate" FROM "FxFixing" WHERE "pair" = %s AND "source" = %s ORDER BY "date"',
            (pair, source),
        )
        rows = cur.fetchall()
    return [d.isoformat() for d, _ in rows], [float(r) for _, r in rows]


def insert_bank_quote(conn, quote: BankQuote) -> bool:
    with conn.cursor() as cur:
        cur.execute(
            'INSERT INTO "FxBankQuote" ("bank", "currency", "quotedAt", "spotBuy", "cashBuy", '
            '"spotSell", "cashSell", "middle") VALUES (%s, %s, %s, %s, %s, %s, %s, %s) '
            'ON CONFLICT DO NOTHING',
            (quote.bank, quote.currency, quote.quoted_at, quote.spot_buy, quote.cash_buy,
             quote.spot_sell, quote.cash_sell, quote.middle),
        )
        return cur.rowcount == 1


def latest_bank_quote(conn, bank: str, currency: str) -> Optional[Dict[str, Any]]:
    with conn.cursor() as cur:
        cur.execute(
            'SELECT "quotedAt", "spotBuy", "cashBuy", "spotSell", "cashSell", "middle", "fetchedAt" '
            'FROM "FxBankQuote" WHERE "bank" = %s AND "currency" = %s ORDER BY "quotedAt" DESC LIMIT 1',
            (bank, currency),
        )
        row = cur.fetchone()
    if row is None:
        return None

    def f(v: Optional[Decimal]) -> Optional[float]:
        return float(v) if v is not None else None

    return {
        "bank": bank,
        "currency": currency,
        "quoted_at": row[0].isoformat(),
        "spot_buy": f(row[1]),
        "cash_buy": f(row[2]),
        "spot_sell": f(row[3]),
        "cash_sell": f(row[4]),
        "middle": f(row[5]),
        "fetched_at": row[6].isoformat(),
    }


def insert_alerts(conn, pair: str, alerts: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Store alerts; return only those not already stored (the new ones)."""
    fresh: List[Dict[str, Any]] = []
    with conn.cursor() as cur:
        for a in alerts:
            cur.execute(
                'INSERT INTO "FxAlert" ("pair", "date", "kind", "message", "value") '
                'VALUES (%s, %s, %s, %s, %s) ON CONFLICT DO NOTHING',
                (pair, date.fromisoformat(a["date"]), a["kind"], a["message"], a.get("value")),
            )
            if cur.rowcount == 1:
                fresh.append(a)
    return fresh


def recent_alerts(conn, pair: str, limit: int = 30) -> List[Dict[str, Any]]:
    with conn.cursor() as cur:
        cur.execute(
            'SELECT "date", "kind", "message", "value", "createdAt" FROM "FxAlert" '
            'WHERE "pair" = %s ORDER BY "date" DESC, "createdAt" DESC LIMIT %s',
            (pair, limit),
        )
        rows = cur.fetchall()
    return [
        {
            "date": d.isoformat(),
            "kind": kind,
            "message": message,
            "value": float(value) if value is not None else None,
            "created_at": created.isoformat(),
        }
        for d, kind, message, value, created in rows
    ]


# ----------------------------------------------------------------------
# Drivers, events, headlines, reports
# ----------------------------------------------------------------------

def latest_driver_date(conn, series: str) -> Optional[date]:
    with conn.cursor() as cur:
        cur.execute('SELECT max("date") FROM "FxDriver" WHERE "series" = %s', (series,))
        row = cur.fetchone()
    return row[0] if row else None


def upsert_driver(conn, series: str, source: str, rows: Iterable[Tuple[date, Decimal]]) -> int:
    """Insert or revise. Returns rows that are new or whose value changed."""
    rows = list(rows)
    if not rows:
        return 0
    changed = 0
    with conn.cursor() as cur:
        for d, v in rows:
            cur.execute(
                'INSERT INTO "FxDriver" ("series", "date", "value", "source") VALUES (%s, %s, %s, %s) '
                'ON CONFLICT ("series", "date") DO UPDATE SET "value" = EXCLUDED."value", "source" = EXCLUDED."source" '
                'WHERE "FxDriver"."value" IS DISTINCT FROM EXCLUDED."value"',
                (series, d, v, source),
            )
            changed += max(cur.rowcount, 0)
    return changed


def load_driver(conn, series: str, since: Optional[date] = None) -> Tuple[List[str], List[float]]:
    with conn.cursor() as cur:
        cur.execute(
            'SELECT "date", "value" FROM "FxDriver" WHERE "series" = %s AND (%s::date IS NULL OR "date" >= %s) '
            'ORDER BY "date"',
            (series, since, since),
        )
        rows = cur.fetchall()
    return [d.isoformat() for d, _ in rows], [float(v) for _, v in rows]


def upsert_events(conn, events) -> int:
    n = 0
    with conn.cursor() as cur:
        for e in events:
            cur.execute(
                'INSERT INTO "FxEvent" ("source", "country", "title", "at", "impact", "forecast", "previous") '
                'VALUES (%s, %s, %s, %s, %s, %s, %s) '
                'ON CONFLICT ("source", "country", "title", "at") DO UPDATE SET '
                '"impact" = EXCLUDED."impact", "forecast" = EXCLUDED."forecast", "previous" = EXCLUDED."previous", '
                '"fetchedAt" = now()',
                (e.source, e.country, e.title, e.at, e.impact, e.forecast, e.previous),
            )
            n += 1
    return n


def events_between(conn, start, end) -> List[Dict[str, Any]]:
    with conn.cursor() as cur:
        cur.execute(
            'SELECT "source", "country", "title", "at", "impact", "forecast", "previous" FROM "FxEvent" '
            'WHERE "at" >= %s AND "at" < %s ORDER BY "at"',
            (start, end),
        )
        rows = cur.fetchall()
    return [
        {"source": s, "country": c, "title": t, "at": at.isoformat(), "impact": i, "forecast": f, "previous": p}
        for s, c, t, at, i, f, p in rows
    ]


def insert_headlines(conn, headlines) -> int:
    n = 0
    with conn.cursor() as cur:
        for h in headlines:
            cur.execute(
                'INSERT INTO "FxHeadline" ("url", "source", "title", "publishedAt", "summary") '
                'VALUES (%s, %s, %s, %s, %s) ON CONFLICT ("url") DO NOTHING',
                (h.url, h.source, h.title, h.published_at, h.summary),
            )
            n += max(cur.rowcount, 0)
    return n


def recent_headlines(conn, since, limit: int = 30) -> List[Dict[str, Any]]:
    with conn.cursor() as cur:
        cur.execute(
            'SELECT "source", "url", "title", "publishedAt", "summary" FROM "FxHeadline" '
            'WHERE "publishedAt" >= %s ORDER BY "publishedAt" DESC LIMIT %s',
            (since, limit),
        )
        rows = cur.fetchall()
    return [
        {"source": s, "url": u, "title": t, "published_at": p.isoformat(), "summary": sm}
        for s, u, t, p, sm in rows
    ]


def save_report(conn, pair: str, week_start: date, title: str, body: str, author: str) -> None:
    with conn.cursor() as cur:
        cur.execute(
            'INSERT INTO "FxReport" ("pair", "weekStart", "title", "body", "author") VALUES (%s, %s, %s, %s, %s) '
            'ON CONFLICT ("pair", "weekStart") DO UPDATE SET "title" = EXCLUDED."title", '
            '"body" = EXCLUDED."body", "author" = EXCLUDED."author", "updatedAt" = now()',
            (pair, week_start, title, body, author),
        )


def recent_reports(conn, pair: str, limit: int = 8, with_body: int = 1) -> List[Dict[str, Any]]:
    """Newest first; only the first `with_body` carry their text."""
    with conn.cursor() as cur:
        cur.execute(
            'SELECT "weekStart", "title", "body", "author", "createdAt", "updatedAt" FROM "FxReport" '
            'WHERE "pair" = %s ORDER BY "weekStart" DESC LIMIT %s',
            (pair, limit),
        )
        rows = cur.fetchall()
    return [
        {
            "week_start": w.isoformat(), "title": t, "body": b if i < with_body else None,
            "author": a, "created_at": c.isoformat(), "updated_at": u.isoformat(),
        }
        for i, (w, t, b, a, c, u) in enumerate(rows)
    ]


def next_event(conn, source: str, after) -> Optional[Dict[str, Any]]:
    """The next event from one source, however far ahead (e.g. the next RBA decision)."""
    with conn.cursor() as cur:
        cur.execute(
            'SELECT "country", "title", "at", "impact" FROM "FxEvent" WHERE "source" = %s AND "at" >= %s '
            'ORDER BY "at" LIMIT 1',
            (source, after),
        )
        row = cur.fetchone()
    if row is None:
        return None
    country, title, at, impact = row
    return {"source": source, "country": country, "title": title, "at": at.isoformat(), "impact": impact}
