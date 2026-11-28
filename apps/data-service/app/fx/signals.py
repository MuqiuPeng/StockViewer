"""
What a fixing series says about where the rate stands.

Pure functions over a list of daily rates, oldest first. Nothing here
forecasts: exchange rates are close to a random walk at the horizons a person
converting money cares about. What this does is place today's rate against
its own history — percentile, moving averages, typical volatility — so a
conversion plan can lean in when the rate is historically favourable and
hold back when it is not.

Windows are counted in fixings, not calendar days: 252 is about a year of
CFETS publication days.
"""
from __future__ import annotations

import math
import statistics
from typing import Any, Dict, List, Optional, Sequence

WINDOWS = {"1y": 252, "3y": 756, "5y": 1260}
MA_LENGTHS = (20, 60, 250)
CHANGE_HORIZONS = (1, 5, 21, 63, 126, 252)
TRADING_DAYS = 252

# Default zone thresholds on the one-year percentile. A plan can override them.
LOW_PCT = 20.0
HIGH_PCT = 80.0
# A daily move this many standard deviations out is worth a message.
BIG_MOVE_SIGMA = 2.0


def percentile_rank(values: Sequence[float], x: float) -> float:
    """Share of `values` at or below `x`, as 0–100."""
    if not values:
        return float("nan")
    return 100.0 * sum(1 for v in values if v <= x) / len(values)


def quantile(values: Sequence[float], q: float) -> float:
    """Linear-interpolated quantile, q in [0, 1]."""
    s = sorted(values)
    if not s:
        return float("nan")
    pos = q * (len(s) - 1)
    lo = math.floor(pos)
    hi = math.ceil(pos)
    return s[lo] + (s[hi] - s[lo]) * (pos - lo)


def moving_average(rates: Sequence[float], n: int, end: Optional[int] = None) -> Optional[float]:
    """Mean of the n rates ending at index `end` (exclusive), or None if too short."""
    end = len(rates) if end is None else end
    if end < n:
        return None
    return sum(rates[end - n:end]) / n


def log_returns(rates: Sequence[float]) -> List[float]:
    return [math.log(rates[i] / rates[i - 1]) for i in range(1, len(rates))]


def annualised_vol(rates: Sequence[float], window: int) -> Optional[float]:
    rets = log_returns(rates[-(window + 1):])
    if len(rets) < 2:
        return None
    return statistics.pstdev(rets) * math.sqrt(TRADING_DAYS) * 100


def _trend(last: float, mas: Dict[int, Optional[float]]) -> str:
    m20, m60, m250 = (mas.get(n) for n in MA_LENGTHS)
    if None in (m20, m60, m250):
        return "unknown"
    if last > m20 > m60 > m250:
        return "up"
    if last < m20 < m60 < m250:
        return "down"
    return "mixed"


def summarise(dates: Sequence[str], rates: Sequence[float]) -> Dict[str, Any]:
    """Where the latest fixing stands. `dates` are ISO strings, oldest first."""
    if len(dates) != len(rates):
        raise ValueError("dates and rates differ in length")
    if not rates:
        return {"empty": True}

    n = len(rates)
    last = rates[-1]

    changes = {
        f"{h}d": (last / rates[-1 - h] - 1) * 100
        for h in CHANGE_HORIZONS if n > h
    }

    windows: Dict[str, Dict[str, Any]] = {}
    for label, w in list(WINDOWS.items()) + [("all", n)]:
        seg = rates[-w:]
        seg_dates = dates[-w:]
        lo_i = min(range(len(seg)), key=seg.__getitem__)
        hi_i = max(range(len(seg)), key=seg.__getitem__)
        windows[label] = {
            "days": len(seg),
            # Shorter than asked for: the history does not reach back that far.
            "partial": len(seg) < w,
            "percentile": percentile_rank(seg, last),
            "min": seg[lo_i],
            "min_date": seg_dates[lo_i],
            "max": seg[hi_i],
            "max_date": seg_dates[hi_i],
            "mean": sum(seg) / len(seg),
            "p20": quantile(seg, 0.2),
            "p80": quantile(seg, 0.8),
        }

    mas = {m: moving_average(rates, m) for m in MA_LENGTHS}

    # How far the rate typically travels in three months, from the whole
    # record: the honest size of what timing a conversion can win or lose.
    horizon = 63
    moves = [(rates[i + horizon] / rates[i] - 1) * 100 for i in range(n - horizon)]
    horizon_stats = None
    if len(moves) >= 20:
        horizon_stats = {
            "days": horizon,
            "p10": quantile(moves, 0.1),
            "p50": quantile(moves, 0.5),
            "p90": quantile(moves, 0.9),
        }

    return {
        "empty": False,
        "first_date": dates[0],
        "last_date": dates[-1],
        "count": n,
        "last": last,
        "changes": changes,
        "windows": windows,
        "ma": {str(k): v for k, v in mas.items()},
        "trend": _trend(last, mas),
        "vol": {
            "60d": annualised_vol(rates, 60),
            "1y": annualised_vol(rates, TRADING_DAYS),
        },
        "horizon": horizon_stats,
    }


def _pct_1y_at(rates: Sequence[float], end: int) -> float:
    """One-year percentile of rates[end-1] within the year ending there."""
    seg = rates[max(0, end - WINDOWS["1y"]):end]
    return percentile_rank(seg, rates[end - 1])


def detect_alerts(
    dates: Sequence[str],
    rates: Sequence[float],
    *,
    base_name: str = "澳元",
    low_pct: float = LOW_PCT,
    high_pct: float = HIGH_PCT,
) -> List[Dict[str, Any]]:
    """
    Rules that fired on the latest fixing, judged against the one before it.

    Each alert is keyed by (date, kind), so re-running on the same day finds
    the same alerts and storage keeps one copy.
    """
    n = len(rates)
    if n < 3:
        return []
    d = dates[-1]
    last, prev = rates[-1], rates[-2]
    alerts: List[Dict[str, Any]] = []

    def add(kind: str, message: str, value: Optional[float] = None) -> None:
        alerts.append({"date": d, "kind": kind, "message": message, "value": value})

    # 1. An unusually large daily move, measured against the last 60 days.
    rets = log_returns(rates[-62:-1])
    if len(rets) >= 20:
        sigma = statistics.pstdev(rets)
        move = math.log(last / prev)
        if sigma > 0 and abs(move) >= BIG_MOVE_SIGMA * sigma:
            pct = (last / prev - 1) * 100
            word = "大涨" if pct > 0 else "大跌"
            add("big_move", f"{base_name}单日{word} {pct:+.2f}%（{abs(move) / sigma:.1f}σ）", pct)

    # 2. A new one-year extreme.
    if n > WINDOWS["1y"]:
        prior = rates[-WINDOWS["1y"]:-1]
        if last < min(prior):
            add("new_low_1y", f"{base_name}创近 1 年新低 {last:.4f}", last)
        elif last > max(prior):
            add("new_high_1y", f"{base_name}创近 1 年新高 {last:.4f}", last)

    # 3. Crossing into the low or high zone of the one-year range.
    if n > 20:
        now_pct = _pct_1y_at(rates, n)
        was_pct = _pct_1y_at(rates, n - 1)
        if now_pct <= low_pct < was_pct:
            add("zone_low", f"进入近 1 年低位区：分位 {now_pct:.0f}%（{base_name}偏便宜）", now_pct)
        elif now_pct >= high_pct > was_pct:
            add("zone_high", f"进入近 1 年高位区：分位 {now_pct:.0f}%（{base_name}偏贵）", now_pct)

    # 4. The 20-day average crossing the 60-day one.
    m20_now, m60_now = moving_average(rates, 20), moving_average(rates, 60)
    m20_was, m60_was = moving_average(rates, 20, n - 1), moving_average(rates, 60, n - 1)
    if None not in (m20_now, m60_now, m20_was, m60_was):
        if m20_was <= m60_was and m20_now > m60_now:
            add("ma_cross_up", "20 日均线上穿 60 日均线（短期转强）", m20_now)
        elif m20_was >= m60_was and m20_now < m60_now:
            add("ma_cross_down", "20 日均线下穿 60 日均线（短期转弱）", m20_now)

    return alerts
