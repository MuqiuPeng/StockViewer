"""
Reference indicators for judging AUD/CNY's oscillation.

Four questions, each answered by indicators that work on a close-only series
(a fixing has no high or low, so ADX, KDJ and ATR are out):

1. Regime — is it oscillating or moving one way?
   Kaufman efficiency ratio over 60 fixings (net move ÷ total path), placed
   against its own history; 1-year variance ratio at 20 days; Bollinger
   bandwidth for volatility squeeze.
2. Position — how stretched is it?
   RSI(14), Bollinger %B(20, 2σ), z-score against the 60-day mean, position
   in the one-year range.
3. Break risk — are the conditions that broke past ranges present?
   Every 3-month fall beyond 8% since 2014 came with iron ore down 11–23% or
   VIX jumping (14→58 in 2020). Watched: VIX level and one-month jump, iron
   ore over three months, the AU–US two-year spread over three months.
4. The PBOC's hand — the USD/CNY fixing against the market rate. Positive
   means the fixing is set weaker for the yuan than the market: leaning
   against yuan strength, which props AUD/CNY up. Validated against known
   episodes: strongly negative in 2015 and 2023–24 when the PBOC defended the
   yuan, positive in 2026 when it slowed a rally.

Measured reliability (CFETS fixings 2014–2026, independent episodes) is
carried in RELIABILITY so the page and the brief state it next to the
readings: none of the position signals calls a turn reliably, and the
oversold side is the weaker one.
"""
from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .signals import percentile_rank

RELIABILITY = {
    "position": "超卖信号之后的反弹命中率只有 50%–64%（每类 6–37 次独立样本），超买信号之后回落的命中率稍高（68%–72%）；单独用来判断见底并不可靠",
    "regime": "效率比处于历史前 10% 的单边下跌之后，1 个月内继续下跌的概率约 52%，3 个月后仍更低的只有 31%（13 次样本）",
    "break_risk": "2014 年以来三次 3 个月跌超 8% 的行情，都伴随铁矿石 3 个月下跌 11%–23% 或 VIX 急升",
    "pboc": "中间价相对市场价的偏离：2015、2023–24 年为明显负值（托人民币），2026 年转为正值（压升值）",
}

# Position thresholds
RSI_LOW, RSI_HIGH = 30.0, 70.0
Z_LIMIT = 2.0
RANGE_LOW, RANGE_HIGH = 10.0, 90.0
# Break-risk thresholds
VIX_LEVEL, VIX_JUMP_PCT = 25.0, 50.0
IRON_3M_PCT = -10.0
SPREAD_3M_PP = -0.5
# PBOC bias threshold on the 20-day average, in percent (about half its 12-year σ)
PBOC_THRESHOLD = 0.3


# ----------------------------------------------------------------------
# Building blocks
# ----------------------------------------------------------------------

def rsi(rates: Sequence[float], period: int = 14) -> Optional[float]:
    """Wilder's RSI on the latest close."""
    if len(rates) <= period:
        return None
    gains = [max(rates[i] - rates[i - 1], 0.0) for i in range(1, len(rates))]
    losses = [max(rates[i - 1] - rates[i], 0.0) for i in range(1, len(rates))]
    ag = sum(gains[:period]) / period
    al = sum(losses[:period]) / period
    for g, l in zip(gains[period:], losses[period:]):
        ag = (ag * (period - 1) + g) / period
        al = (al * (period - 1) + l) / period
    if al == 0:
        return 100.0
    return 100.0 - 100.0 / (1.0 + ag / al)


def _mean_sd(window: Sequence[float]) -> Tuple[float, float]:
    m = sum(window) / len(window)
    return m, math.sqrt(sum((x - m) ** 2 for x in window) / len(window))


def bollinger(rates: Sequence[float], n: int = 20, k: float = 2.0, end: Optional[int] = None) -> Optional[Dict[str, float]]:
    end = len(rates) if end is None else end
    if end < n:
        return None
    m, sd = _mean_sd(rates[end - n:end])
    upper, lower = m + k * sd, m - k * sd
    last = rates[end - 1]
    return {
        "mid": m,
        "upper": upper,
        "lower": lower,
        "pct_b": (last - lower) / (upper - lower) if upper > lower else 0.5,
        "bandwidth": (upper - lower) / m * 100,
    }


def zscore(rates: Sequence[float], n: int = 60) -> Optional[float]:
    if len(rates) < n:
        return None
    m, sd = _mean_sd(rates[-n:])
    return (rates[-1] - m) / sd if sd > 0 else 0.0


def efficiency_ratio(rates: Sequence[float], n: int = 60, end: Optional[int] = None) -> Optional[float]:
    """|net log move| ÷ sum of |daily log moves| over n fixings: 1 = straight line, ~0 = chop."""
    end = len(rates) if end is None else end
    if end < n:
        return None
    seg = rates[end - n:end]
    path = sum(abs(math.log(seg[i] / seg[i - 1])) for i in range(1, n))
    return abs(math.log(seg[-1] / seg[0])) / path if path > 0 else 0.0


def range_position(rates: Sequence[float], n: int = 252) -> Optional[float]:
    if len(rates) < 2:
        return None
    seg = rates[-n:]
    lo, hi = min(seg), max(seg)
    return (rates[-1] - lo) / (hi - lo) * 100 if hi > lo else 50.0


def variance_ratio(rates: Sequence[float], window: int = 252, q: int = 20) -> Optional[float]:
    """Var of q-day returns ÷ q × var of daily returns, over the last `window`: <1 mean-reverting, >1 trending."""
    if len(rates) < window + 1:
        return None
    seg = rates[-(window + 1):]
    rets = [math.log(seg[i] / seg[i - 1]) for i in range(1, len(seg))]
    sums = [sum(rets[i:i + q]) for i in range(len(rets) - q + 1)]

    def var(xs: Sequence[float]) -> float:
        m = sum(xs) / len(xs)
        return sum((x - m) ** 2 for x in xs) / len(xs)

    d = var(rets)
    return var(sums) / (q * d) if d > 0 else None


def _history(fn, rates: Sequence[float], start: int, step: int = 5) -> List[float]:
    """fn(rates, end=t) every `step` fixings — enough to rank today's reading."""
    out = []
    for t in range(start, len(rates) + 1, step):
        v = fn(rates, end=t)
        if v is not None:
            out.append(v)
    return out


# ----------------------------------------------------------------------
# The four judgements
# ----------------------------------------------------------------------

def regime(rates: Sequence[float]) -> Dict[str, Any]:
    er = efficiency_ratio(rates)
    if er is None:
        return {"label": "unknown"}
    er_hist = _history(lambda r, end: efficiency_ratio(r, 60, end), rates, 60)
    er_rank = percentile_rank(er_hist, er)
    bb = bollinger(rates)
    bw_hist = [b["bandwidth"] for b in (bollinger(rates, end=t) for t in range(20, len(rates) + 1, 5)) if b]
    direction = 1 if rates[-1] >= rates[-60] else -1
    if er_rank >= 80:
        label = "trend_up" if direction > 0 else "trend_down"
    elif er_rank <= 50:
        label = "range"
    else:
        label = "transition"
    return {
        "label": label,
        "er60": er,
        "er60_rank": er_rank,
        "vr_1y": variance_ratio(rates),
        "bandwidth": bb["bandwidth"] if bb else None,
        "bandwidth_rank": percentile_rank(bw_hist, bb["bandwidth"]) if bb and bw_hist else None,
    }


def position(rates: Sequence[float]) -> Dict[str, Any]:
    r14 = rsi(rates)
    bb = bollinger(rates)
    z = zscore(rates)
    pos = range_position(rates)
    low_votes = sum([
        r14 is not None and r14 < RSI_LOW,
        bb is not None and bb["pct_b"] < 0,
        z is not None and z < -Z_LIMIT,
        pos is not None and pos < RANGE_LOW,
    ])
    high_votes = sum([
        r14 is not None and r14 > RSI_HIGH,
        bb is not None and bb["pct_b"] > 1,
        z is not None and z > Z_LIMIT,
        pos is not None and pos > RANGE_HIGH,
    ])
    label = "oversold" if low_votes >= 2 else "overbought" if high_votes >= 2 else "neutral"
    return {
        "label": label,
        "votes": low_votes if label == "oversold" else high_votes if label == "overbought" else max(low_votes, high_votes),
        "rsi14": r14,
        "pct_b": bb["pct_b"] if bb else None,
        "bb_lower": bb["lower"] if bb else None,
        "bb_upper": bb["upper"] if bb else None,
        "z60": z,
        "range_pos_1y": pos,
    }


def break_risk(snapshots: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    """Reads the driver snapshots (service.drivers_snapshot) for the conditions past breaks came with."""
    checks = []

    vix = snapshots.get("VIX") or {}
    if not vix.get("empty", True):
        jump = vix.get("change_1m")
        checks.append({
            "name": "VIX",
            "rule": f"VIX ≥ {VIX_LEVEL:.0f} 或一个月上涨 ≥ {VIX_JUMP_PCT:.0f}%",
            "value": f"{vix['value']:.1f}（月 {jump:+.0f}%）" if jump is not None else f"{vix['value']:.1f}",
            "triggered": vix["value"] >= VIX_LEVEL or (jump is not None and jump >= VIX_JUMP_PCT),
        })
    iron = snapshots.get("IRON_ORE") or {}
    if not iron.get("empty", True) and iron.get("change_3m") is not None:
        checks.append({
            "name": "铁矿石",
            "rule": f"3 个月跌幅 ≥ {abs(IRON_3M_PCT):.0f}%",
            "value": f"3 个月 {iron['change_3m']:+.1f}%",
            "triggered": iron["change_3m"] <= IRON_3M_PCT,
        })
    spread = snapshots.get("AU_US_2Y") or {}
    if not spread.get("empty", True) and spread.get("change_3m") is not None:
        checks.append({
            "name": "澳美 2 年利差",
            "rule": f"3 个月收窄 ≥ {abs(SPREAD_3M_PP):.1f}pp",
            "value": f"3 个月 {spread['change_3m']:+.2f}pp",
            "triggered": spread["change_3m"] <= SPREAD_3M_PP,
        })
    n = sum(c["triggered"] for c in checks)
    return {"label": "elevated" if n >= 1 else "low", "triggered": n, "checks": checks}


def pboc_bias(fix_dates: Sequence[str], fix: Sequence[float],
              mkt_dates: Sequence[str], mkt: Sequence[float], window: int = 20) -> Dict[str, Any]:
    """USD/CNY fixing ÷ market − 1, in percent, averaged over `window` common dates."""
    mkt_map = dict(zip(mkt_dates, mkt))
    common = [(d, f / mkt_map[d] - 1) for d, f in zip(fix_dates, fix) if d in mkt_map and mkt_map[d]]
    if len(common) < window:
        return {"label": "unknown"}
    daily = [b * 100 for _, b in common]
    avg = [sum(daily[i - window + 1:i + 1]) / window for i in range(window - 1, len(daily))]
    now = avg[-1]
    label = ("resisting_strength" if now >= PBOC_THRESHOLD
             else "resisting_weakness" if now <= -PBOC_THRESHOLD else "neutral")
    return {
        "label": label,
        "date": common[-1][0],
        "bias_20d": now,
        "bias_1d": daily[-1],
        "rank": percentile_rank(avg, now),
        "since": common[0][0],
    }


def oscillation(rates: Sequence[float], snapshots: Dict[str, Dict[str, Any]],
                pboc: Dict[str, Any], range_bounds: Optional[Tuple[float, float]] = None) -> Dict[str, Any]:
    """All four, plus a one-line reading that says what the combination means and how far to trust it."""
    reg = regime(rates)
    pos = position(rates)
    risk = break_risk(snapshots)
    parts = []
    parts.append({
        "trend_down": "近 60 个交易日是单边下跌，不是来回震荡",
        "trend_up": "近 60 个交易日是单边上涨，不是来回震荡",
        "range": "近 60 个交易日以来回震荡为主",
        "transition": "震荡与趋势之间，方向性一般",
        "unknown": "历史不足，无法判断状态",
    }[reg["label"]])
    if pos["label"] == "oversold":
        parts.append(f"多项指标处于超卖（{pos['votes']}/4），但超卖本身不是可靠的见底信号")
    elif pos["label"] == "overbought":
        parts.append(f"多项指标处于超买（{pos['votes']}/4）")
    parts.append("破位风险条件已出现" if risk["label"] == "elevated" else "历史上导致跌破区间的条件（铁矿石大跌、VIX 急升）尚未出现")
    if pboc.get("label") == "resisting_strength":
        parts.append("人民银行在压制人民币升值，对澳元/人民币形成支撑")
    elif pboc.get("label") == "resisting_weakness":
        parts.append("人民银行在托住人民币，对澳元/人民币形成压制")
    out = {
        "regime": reg,
        "position": pos,
        "break_risk": risk,
        "pboc": pboc,
        "reading": "；".join(parts) + "。",
        "reliability": RELIABILITY,
    }
    if range_bounds:
        lo, hi = range_bounds
        out["range"] = {"low": lo, "high": hi, "position": (rates[-1] - lo) / (hi - lo) * 100 if hi > lo else None}
    return out
