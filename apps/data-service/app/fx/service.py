"""
Refresh and summarise a monitored pair.

`refresh` pulls whatever fixings are missing (a full backfill the first time,
one page a day after that), records the current Bank of China board, and
evaluates the alert rules on the newest fixing. `summary` is read-only and
serves the web page.

Both are synchronous; the API runs them in a thread pool and the daily job
calls them directly, so neither needs the HTTP service to be up.
"""
from __future__ import annotations

import logging
from bisect import bisect_right
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, Iterator, List, Optional, Tuple

from . import drivers, events, indicators, signals, sources, store
from .pairs import PairSpec, get_pair
from .sources import BEIJING

logger = logging.getLogger(__name__)

FIXING_SOURCE = "cfets"
# CFETS carries AUD/CNY from 2013; starting at 2014 gives full calendar years.
BACKFILL_START = date(2014, 1, 1)


@contextmanager
def _db() -> Iterator[Any]:
    import psycopg

    conn = store.connect()
    try:
        yield conn
        conn.commit()
    except psycopg.errors.UndefinedTable as exc:
        conn.rollback()
        raise store.DatabaseUnavailable(
            "FX tables are missing — run `npm run db:migrate:deploy` at the repository root"
        ) from exc
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _today_beijing() -> date:
    return datetime.now(BEIJING).date()


def refresh(pair: str = "AUD/CNY", *, wait_for_quota: bool = False) -> Dict[str, Any]:
    """
    Fetch what is missing and evaluate alerts.

    `wait_for_quota` is for the scheduled job: a first-run backfill needs
    more requests than one budget window allows, and the job can afford to
    wait the window out. The HTTP endpoint leaves it off; a backfill it cuts
    short resumes on the next refresh from the last year stored.
    """
    spec: PairSpec = get_pair(pair)
    errors: List[str] = []
    inserted = 0
    quote_dict = None

    with _db() as conn:
        last = store.latest_fixing_date(conn, spec.pair, FIXING_SOURCE)
        start = last + timedelta(days=1) if last else BACKFILL_START
        today = _today_beijing()
        if start <= today:
            try:
                for rows in sources.iter_cfets_fixings(
                    spec.cfets_code, start, today, wait_for_quota=wait_for_quota,
                ):
                    inserted += store.insert_fixings(conn, spec.pair, FIXING_SOURCE, rows)
                    # Each year is kept as it lands, whatever fails after it.
                    conn.commit()
            except Exception as exc:
                logger.warning("CFETS refresh failed for %s: %s", spec.pair, exc)
                errors.append(f"中间价更新失败：{exc}")

        try:
            quote = sources.fetch_boc_quote(spec.boc_name, spec.base)
            store.insert_bank_quote(conn, quote)
            quote_dict = quote.as_dict()
        except Exception as exc:
            logger.warning("BOC board fetch failed for %s: %s", spec.pair, exc)
            errors.append(f"中行牌价更新失败：{exc}")

        dates, rates = store.load_fixings(conn, spec.pair, FIXING_SOURCE)
        fired = signals.detect_alerts(dates, rates, base_name=spec.base_name)
        new_alerts = store.insert_alerts(conn, spec.pair, fired)
        conn.commit()

        # Context sources. Each is independent, so one failing upstream costs
        # its own series and nothing else.
        driver_counts = _refresh_drivers(conn, errors, wait_for_quota)
        event_count, headline_count = _refresh_calendar(conn, errors)

    return {
        "pair": spec.pair,
        "first_run": last is None,
        "inserted": inserted,
        "last_date": dates[-1] if dates else None,
        "last_rate": rates[-1] if rates else None,
        "bank_quote": quote_dict,
        "new_alerts": new_alerts,
        "drivers": driver_counts,
        "events": event_count,
        "headlines": headline_count,
        "errors": errors,
    }


def _refresh_drivers(conn, errors: List[str], wait: bool) -> Dict[str, int]:
    today = _today_beijing()
    counts: Dict[str, int] = {}
    for spec in drivers.DRIVERS.values():
        try:
            since = drivers.next_start(store.latest_driver_date(conn, spec.series), today)
            rows = drivers.fetch_since(spec, since, today, wait)
            counts[spec.series] = store.upsert_driver(conn, spec.series, spec.source, rows)
            conn.commit()
        except Exception as exc:
            conn.rollback()
            logger.warning("Driver %s refresh failed: %s", spec.series, exc)
            errors.append(f"{spec.name}更新失败：{exc}")
    return counts


def _refresh_calendar(conn, errors: List[str]) -> Tuple[int, int]:
    n_events = n_headlines = 0
    for label, fetch in (("RBA 议息日程", events.fetch_rba_schedule), ("经济日历", events.fetch_ff_week)):
        try:
            n_events += store.upsert_events(conn, fetch())
            conn.commit()
        except Exception as exc:
            conn.rollback()
            logger.warning("%s refresh failed: %s", label, exc)
            errors.append(f"{label}更新失败：{exc}")
    for name in events.FEEDS:
        try:
            n_headlines += store.insert_headlines(conn, events.fetch_feed(name))
            conn.commit()
        except Exception as exc:
            conn.rollback()
            logger.warning("Feed %s failed: %s", name, exc)
            errors.append(f"{name} 动态更新失败：{exc}")
    return n_events, n_headlines


# ----------------------------------------------------------------------
# Context: what the page's drivers panel and the weekly brief read
# ----------------------------------------------------------------------

# Backtested on CFETS AUD/CNY fixings 2014-01 to 2026-11 (see docs/FX.md).
# Passed to the brief so it states what the data supports and nothing more.
FINDINGS = {
    "direction": "仅凭汇率自身历史预测 1–3 个月方向，样本外命中率 42%–59%，误差范围 ±10–17 个百分点，与随机无显著差异",
    "mean_reversion": "所有价格信号与未来走势均为负相关（涨多易回落），但只在 2014–2026 的区间震荡格局下成立",
    "staged_conversion": "按 1 年分位加减码的分批换汇，比每月等额平均多换 0.2%–0.4%，在 69%–81% 的起点上跑赢；追趋势反而落后 0.2%",
    "lump_sum": "一次性换汇平均与分批持平，但结果分布约 ±3%（P10/P90）",
    "legs": "澳元/人民币月度波动约 100% 来自澳元/美元；美元/人民币与其相关系数 −0.51，基本抵消",
    "ranges": "EWMA 波动率给出的 3 个月 80% 区间实际覆盖 88%，偏宽；波动率本身有持续性（相关 0.39）",
}


def _value_on_or_before(dates: List[str], values: List[float], target: str) -> Optional[float]:
    i = bisect_right(dates, target) - 1
    return values[i] if i >= 0 else None


def _snapshot(series: str, name: str, unit: str, dates: List[str], values: List[float],
              aud_effect: str) -> Dict[str, Any]:
    if not dates:
        return {"series": series, "name": name, "unit": unit, "empty": True}
    last_d = date.fromisoformat(dates[-1])
    is_rate = unit == "%"

    def change(days: int) -> Optional[float]:
        prev = _value_on_or_before(dates, values, (last_d - timedelta(days=days)).isoformat())
        if prev is None or prev == 0:
            return None
        # Rates move in percentage points; prices in percent.
        return values[-1] - prev if is_rate else (values[-1] / prev - 1) * 100

    year = [v for d, v in zip(dates, values) if d >= (last_d - timedelta(days=365)).isoformat()]
    return {
        "series": series,
        "name": name,
        "unit": unit,
        "empty": False,
        "date": dates[-1],
        "value": values[-1],
        "change_kind": "pp" if is_rate else "pct",
        "change_1w": change(7),
        "change_1m": change(30),
        "change_3m": change(91),
        "pct_1y": signals.percentile_rank(year, values[-1]) if year else None,
        "aud_effect": aud_effect,
        # Last 90 days for a sparkline.
        "recent": [[d, v] for d, v in zip(dates, values) if d >= (last_d - timedelta(days=90)).isoformat()],
    }


def drivers_snapshot(conn) -> List[Dict[str, Any]]:
    since = _today_beijing() - timedelta(days=400)
    out = []
    loaded: Dict[str, Tuple[List[str], List[float]]] = {}
    for spec in drivers.DRIVERS.values():
        if not spec.panel:
            continue
        loaded[spec.series] = store.load_driver(conn, spec.series, since)
        out.append(_snapshot(spec.series, spec.name, spec.unit, *loaded[spec.series], spec.aud_effect))

    # AU–US two-year spread, on the dates both markets published.
    au, us = (dict(zip(*loaded[s])) for s in drivers.SPREAD_SERIES)
    common = sorted(set(au) & set(us))
    out.insert(1, _snapshot("AU_US_2Y", "澳美 2 年期利差", "%", common,
                            [au[d] - us[d] for d in common], "利差扩大通常利好澳元"))
    return out


def upcoming_important(hours: int = 36) -> List[Dict[str, Any]]:
    """High-impact events in the next `hours`, for the daily notification."""
    now = datetime.now(timezone.utc)
    with _db() as conn:
        rows = store.events_between(conn, now, now + timedelta(hours=hours))
    return [e for e in rows if e["impact"] == "High"]


def context(pair: str = "AUD/CNY") -> Dict[str, Any]:
    """Everything the page's context panels and the weekly brief need, in one read."""
    spec: PairSpec = get_pair(pair)
    now = datetime.now(timezone.utc)
    base = summary(pair, include_series=False)
    with _db() as conn:
        snap = drivers_snapshot(conn)
        past = store.events_between(conn, now - timedelta(days=7), now)
        upcoming = store.events_between(conn, now, now + timedelta(days=21))
        headlines = store.recent_headlines(conn, now - timedelta(days=21))
        reports = store.recent_reports(conn, spec.pair)
        # Meetings are six weeks apart, so the next one is often outside the window.
        next_rba = store.next_event(conn, "rba", now)
        _, rates = store.load_fixings(conn, spec.pair, FIXING_SOURCE)
        pboc = indicators.pboc_bias(*store.load_driver(conn, "USD/CNY"), *store.load_driver(conn, "USD/CNY_MKT"))
    # The multi-year range the oscillation is judged against: three years of fixings.
    three_years = rates[-756:]
    oscillation = indicators.oscillation(
        rates, {s["series"]: s for s in snap}, pboc,
        (min(three_years), max(three_years)) if three_years else None,
    ) if len(rates) >= 60 else None
    return {
        "pair": spec.pair,
        "generated_at": now.isoformat(),
        "summary": base,
        "oscillation": oscillation,
        "drivers": snap,
        "events": {"past_7d": past, "next_21d": upcoming, "next_rba": next_rba},
        "headlines": headlines,
        "reports": reports,
        "findings": FINDINGS,
    }


def summary(pair: str = "AUD/CNY", include_series: bool = True) -> Dict[str, Any]:
    spec: PairSpec = get_pair(pair)
    with _db() as conn:
        dates, rates = store.load_fixings(conn, spec.pair, FIXING_SOURCE)
        quote = store.latest_bank_quote(conn, "boc", spec.base)
        alerts = store.recent_alerts(conn, spec.pair)

    stats = signals.summarise(dates, rates)

    bank = None
    if quote is not None:
        fixing = rates[-1] if rates else None
        spread = None
        if quote["spot_buy"] and quote["spot_sell"] and quote["middle"]:
            spread = (quote["spot_sell"] - quote["spot_buy"]) / quote["middle"] * 100
        bank = {
            **quote,
            "spread_pct": spread,
            # How much more than the official fixing the board charges to sell
            # you the foreign currency, and how much less it pays to buy it.
            "sell_vs_fixing_pct": (quote["spot_sell"] / fixing - 1) * 100 if fixing and quote["spot_sell"] else None,
            "buy_vs_fixing_pct": (quote["spot_buy"] / fixing - 1) * 100 if fixing and quote["spot_buy"] else None,
        }

    out: Dict[str, Any] = {
        "pair": spec.pair,
        "base": spec.base,
        "quote": spec.quote,
        "base_name": spec.base_name,
        "source": FIXING_SOURCE,
        "stats": stats,
        "bank": bank,
        "alerts": alerts,
        "thresholds": {"low_pct": signals.LOW_PCT, "high_pct": signals.HIGH_PCT},
    }
    if include_series:
        out["series"] = {"dates": dates, "rates": rates}
    return out
