"""
What moves AUD/CNY, as daily series.

Measured on 2014–2026 data: practically all of AUD/CNY's monthly variance
comes from the AUD/USD leg — USD/CNY moves against it (correlation −0.5) and
nets out. So the drivers worth watching are the Australian dollar's: the
AU–US two-year rate gap, the RBA cash rate, iron ore (Australia's largest
export, priced off Chinese demand) and global risk appetite (VIX). USD/CNY is
kept to see the PBOC's hand.

Every series is close-only and stored in FxDriver, never in StockPrice: none
of these has an open/high/low/volume worth trusting, and some (yields, the
cash rate) are not prices at all.

Sources, all public and keyless, each verified 2026-11-12:
  ecb         Frankfurter (ECB reference rates) — AUD/USD, full range in one request
  cfets       CFETS central parity — USD/CNY, paged like AUD/CNY
  rba         RBA statistical tables F1 (cash rate) and F2 (2-year bond), one CSV each
  ustreasury  US Treasury daily par yield curve — one CSV per year
  cboe        CBOE VIX history — one CSV, full history
  sina        Sina futures — DCE iron ore main continuous (I0), one JSONP, full history

FRED would have covered the US side in one place but refuses this machine's
connections after the TLS handshake, so the primary sources are used instead.
"""
from __future__ import annotations

import csv
import io
import json
import logging
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Callable, Dict, List, Optional, Tuple

from . import sources
from .sources import SourceError, _guarded_get

logger = logging.getLogger(__name__)

Rows = List[Tuple[date, Decimal]]

FRANKFURTER_URL = "https://api.frankfurter.app/{start}..{end}"
RBA_TABLE_URL = "https://www.rba.gov.au/statistics/tables/csv/{table}-data.csv"
UST_URL = (
    "https://home.treasury.gov/resource-center/data-chart-center/interest-rates/"
    "daily-treasury-rates.csv/{year}/all?type=daily_treasury_yield_curve"
    "&field_tdr_date_value={year}&page&_format=csv"
)
CBOE_VIX_URL = "https://cdn.cboe.com/api/global/us_indices/daily_prices/VIX_History.csv"
SINA_FUTURES_URL = (
    "https://stock2.finance.sina.com.cn/futures/api/jsonp.php/var%20_{symbol}=/"
    "InnerFuturesNewService.getDailyKLine?symbol={symbol}"
)


def _dec(raw: str) -> Optional[Decimal]:
    raw = (raw or "").strip()
    if not raw:
        return None
    try:
        return Decimal(raw)
    except InvalidOperation:
        return None


# ----------------------------------------------------------------------
# Parsers (pure, tested)
# ----------------------------------------------------------------------

def parse_frankfurter(payload: Dict, quote: str) -> Rows:
    rows = []
    for d, rates in (payload.get("rates") or {}).items():
        v = rates.get(quote)
        if v is not None:
            rows.append((date.fromisoformat(d), Decimal(str(v))))
    return sorted(rows)


def parse_rba_table(text: str, series_id: str) -> Rows:
    """
    An RBA statistical table CSV: a block of metadata rows, one of which is
    'Series ID', then dated rows as dd-Mon-yyyy. The column is found by its
    series ID because the tables gain columns over time.
    """
    reader = csv.reader(io.StringIO(text.lstrip("﻿")))
    column = None
    rows: Rows = []
    for rec in reader:
        if not rec:
            continue
        if column is None:
            if rec[0].strip() == "Series ID":
                try:
                    column = [c.strip() for c in rec].index(series_id)
                except ValueError:
                    raise SourceError(f"rba: series {series_id} not in table")
            continue
        try:
            d = datetime.strptime(rec[0].strip(), "%d-%b-%Y").date()
        except ValueError:
            continue
        v = _dec(rec[column]) if column < len(rec) else None
        if v is not None:
            rows.append((d, v))
    if column is None:
        raise SourceError("rba: no 'Series ID' row; the table layout changed")
    return rows


def parse_treasury_csv(text: str, column: str = "2 Yr") -> Rows:
    reader = csv.DictReader(io.StringIO(text.lstrip("﻿")))
    rows: Rows = []
    for rec in reader:
        v = _dec(rec.get(column, ""))
        if v is None:
            continue
        rows.append((datetime.strptime(rec["Date"], "%m/%d/%Y").date(), v))
    return sorted(rows)


def parse_cboe_csv(text: str) -> Rows:
    reader = csv.DictReader(io.StringIO(text.lstrip("﻿")))
    rows: Rows = []
    for rec in reader:
        rec = {k.strip().upper(): v for k, v in rec.items() if k}
        v = _dec(rec.get("CLOSE", ""))
        if v is None:
            continue
        rows.append((datetime.strptime(rec["DATE"], "%m/%d/%Y").date(), v))
    return sorted(rows)


def parse_sina_kline(text: str) -> Rows:
    """`var _I0=([{"d": "...", "c": "..."}, ...]);` behind a JS comment."""
    start, end = text.find("(["), text.rfind("])")
    if start < 0 or end < 0:
        raise SourceError("sina: no kline array in the response")
    rows: Rows = []
    for rec in json.loads(text[start + 1:end + 1]):
        v = _dec(rec.get("c", ""))
        if v is not None and v > 0:
            rows.append((date.fromisoformat(rec["d"]), v))
    return sorted(rows)


# ----------------------------------------------------------------------
# Fetchers
# ----------------------------------------------------------------------

def _ecb_audusd(since: date, today: date, wait: bool) -> Rows:
    resp = _guarded_get("ecb", FRANKFURTER_URL.format(start=since.isoformat(), end=today.isoformat()),
                        {"from": "AUD", "to": "USD"})
    return parse_frankfurter(resp.json(), "USD")


def _ecb_usdcny(since: date, today: date, wait: bool) -> Rows:
    resp = _guarded_get("ecb", FRANKFURTER_URL.format(start=since.isoformat(), end=today.isoformat()),
                        {"from": "USD", "to": "CNY"})
    return parse_frankfurter(resp.json(), "CNY")


def _cfets_usdcny(since: date, today: date, wait: bool) -> Rows:
    out: Rows = []
    for chunk in sources.iter_cfets_fixings("USD/CNY", since, today, wait_for_quota=wait):
        out.extend(chunk)
    return out


def _rba(table: str, series_id: str) -> Callable[[date, date, bool], Rows]:
    def fetch(since: date, today: date, wait: bool) -> Rows:
        resp = _guarded_get("rba", RBA_TABLE_URL.format(table=table))
        resp.encoding = "utf-8"
        return [r for r in parse_rba_table(resp.text, series_id) if r[0] >= since]
    return fetch


def _ust_2y(since: date, today: date, wait: bool) -> Rows:
    out: Rows = []
    for year in range(since.year, today.year + 1):
        resp = _guarded_get("ustreasury", UST_URL.format(year=year))
        out.extend(r for r in parse_treasury_csv(resp.text) if r[0] >= since)
    return out


def _cboe_vix(since: date, today: date, wait: bool) -> Rows:
    resp = _guarded_get("cboe", CBOE_VIX_URL)
    return [r for r in parse_cboe_csv(resp.text) if r[0] >= since]


def _sina_iron_ore(since: date, today: date, wait: bool) -> Rows:
    resp = _guarded_get("sina", SINA_FUTURES_URL.format(symbol="I0"))
    return [r for r in parse_sina_kline(resp.text) if r[0] >= since]


@dataclass(frozen=True)
class DriverSpec:
    series: str
    name: str          # Chinese label for the page and the brief
    unit: str          # "" for an exchange rate, "%" for a rate, "元/吨", "点"
    source: str        # provider name in providers.toml
    fetch: Callable[[date, date, bool], Rows]
    # How the AUD reacts when this goes up, for the brief's reading of it.
    aud_effect: str
    # False for series that only feed a derived indicator.
    panel: bool = True


DRIVERS: Dict[str, DriverSpec] = {
    "AUD/USD": DriverSpec("AUD/USD", "澳元/美元", "", "ecb", _ecb_audusd,
                          "AUD/CNY 波动的主要来源"),
    "USD/CNY": DriverSpec("USD/CNY", "美元/人民币中间价", "", "cfets", _cfets_usdcny,
                          "上升=人民币走弱；与澳元/美元反向，部分抵消"),
    "AU_CASH": DriverSpec("AU_CASH", "澳联储现金利率", "%", "rba", _rba("f1", "FIRMMCRTD"),
                          "加息通常支撑澳元"),
    "AU_2Y": DriverSpec("AU_2Y", "澳洲 2 年期国债", "%", "rba", _rba("f2", "FCMYGBAG2D"),
                        "反映市场对澳联储的预期"),
    "US_2Y": DriverSpec("US_2Y", "美国 2 年期国债", "%", "ustreasury", _ust_2y,
                        "上升通常压制澳元"),
    "IRON_ORE": DriverSpec("IRON_ORE", "铁矿石（大商所主连）", "元/吨", "sina", _sina_iron_ore,
                           "上涨通常利好澳元"),
    "VIX": DriverSpec("VIX", "VIX 恐慌指数", "点", "cboe", _cboe_vix,
                      "上升=避险情绪，通常利空澳元"),
    # The market rate the fixing is compared with; see indicators.pboc_bias.
    # ECB's 14:15 CET reference is hours after the 09:15 Beijing fixing, so a
    # single day's gap is noisy; the 20-day average is what is read.
    "USD/CNY_MKT": DriverSpec("USD/CNY_MKT", "美元/人民币市场价（ECB）", "", "ecb", _ecb_usdcny,
                              "", panel=False),
}

# Derived series, computed when read rather than stored.
SPREAD_SERIES = ("AU_2Y", "US_2Y")


def fetch_since(spec: DriverSpec, since: date, today: date, wait: bool) -> Rows:
    rows = spec.fetch(since, today, wait)
    # Some sources return the whole history whatever was asked; keep the window.
    return [r for r in rows if since <= r[0] <= today]


def default_start(today: date) -> date:
    return date(2014, 1, 1)


def next_start(last: Optional[date], today: date) -> date:
    """Re-fetch a short overlap: several sources revise their last few rows."""
    if last is None:
        return default_start(today)
    return max(last - timedelta(days=7), default_start(today))
