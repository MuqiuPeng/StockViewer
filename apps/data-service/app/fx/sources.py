"""
Upstreams for exchange rates.

CFETS central parity (中间价)
-----------------------------
The official onshore fixing, published once a day at 09:15 Beijing time by
the China Foreign Exchange Trade System. It is what onshore banks price their
boards around, which is why it is the series signals are computed on rather
than an offshore or ECB reference rate taken at a different hour.

Observed against the live endpoint on 2026-11-12:
  - AUD/CNY history reaches back to 2013.
  - pageSize above 50 is answered with an HTML 403 page, not JSON. Paging at
    50 is therefore the only shape that works, and a year is about five pages.
  - Records come newest first.

Bank of China board (外汇牌价)
-----------------------------
What a person actually pays or receives at BOC. Prices are per 100 units of
foreign currency and the board is re-published many times a day. The page is
HTML; each currency is one `<tr data-currency='…'>` row whose cells follow the
table header: 现汇买入价, 现钞买入价, 现汇卖出价, 现钞卖出价, 中行折算价, 发布日期.

Both are undocumented public endpoints with no published quota, so the
budgets in config/providers.toml are a courtesy, as with EastMoney.
"""
from __future__ import annotations

import html
import logging
import re
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, Iterator, List, Optional, Tuple

import httpx

from ..gateway_config import load_config
from ..limits import QuotaExhausted, get_limiter
from ..resilience import BreakerConfig, CircuitOpen, get_breaker

logger = logging.getLogger(__name__)

CFETS_HISTORY_URL = "https://www.chinamoney.com.cn/ags/ms/cm-u-bk-ccpr/CcprHisNew"
BOC_BOARD_URL = "https://www.boc.cn/sourcedb/whpj/"

CFETS_PAGE_SIZE = 50  # the largest the endpoint answers with JSON
BEIJING = timezone(timedelta(hours=8))

_HEADERS = {
    # Both hosts answer a bare client, but a browser UA is what they are
    # built for and costs nothing.
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)",
    "Accept": "application/json, text/html;q=0.9, */*;q=0.8",
}
_TIMEOUT = 20.0


class SourceError(RuntimeError):
    """The upstream answered with something other than the data."""


# ----------------------------------------------------------------------
# Gateway plumbing shared by both sources
# ----------------------------------------------------------------------

def _guarded_get(provider: str, url: str, params: Optional[Dict[str, Any]] = None) -> httpx.Response:
    """
    GET through the provider's limiter and breaker.

    Refuses outright when the provider is disabled or not licensed for the
    gateway's usage context, the same hard filter routing applies.
    """
    config = load_config()
    cfg = config.providers.get(provider)
    if cfg is not None and provider not in config.usable_providers():
        raise SourceError(f"{provider} is disabled or not licensed for {config.gateway.usage_context}")

    limits = cfg.limits if cfg else None
    limiter = get_limiter(
        provider,
        max_concurrency=limits.concurrency if limits else 1,
        min_interval=limits.min_interval_seconds if limits else 1.0,
        windows=limits.windows() if limits else {},
    )
    breaker_cfg = None
    if cfg is not None:
        breaker_cfg = BreakerConfig(
            window=cfg.circuit_breaker.window,
            failure_ratio=cfg.circuit_breaker.failure_ratio,
            open_seconds=cfg.circuit_breaker.open_seconds,
        )
    breaker = get_breaker(provider, "fx", breaker_cfg)
    if not breaker.allow():
        raise CircuitOpen(f"{provider}/fx", breaker.retry_in())

    with limiter.acquire():
        try:
            resp = httpx.get(url, params=params, headers=_HEADERS, timeout=_TIMEOUT, follow_redirects=True)
        except httpx.HTTPError as exc:
            breaker.record_failure()
            raise SourceError(f"{provider}: {exc}") from exc

    if resp.status_code != 200:
        breaker.record_failure()
        raise SourceError(f"{provider}: HTTP {resp.status_code}")
    breaker.record_success()
    return resp


# ----------------------------------------------------------------------
# CFETS central parity
# ----------------------------------------------------------------------

def parse_cfets_page(payload: Dict[str, Any], cfets_code: str) -> Tuple[List[Tuple[date, Decimal]], int]:
    """
    Rows and page count from one CFETS history page.

    `values` is positional against `data.searchlist`, so the pair's column is
    looked up there rather than assumed to be the first.
    """
    head = payload.get("head") or {}
    if str(head.get("rep_code", "")) != "200":
        raise SourceError(f"cfets: rep_code={head.get('rep_code')} {head.get('rep_message', '')}".strip())

    data = payload.get("data") or {}
    searchlist = data.get("searchlist") or [cfets_code]
    try:
        column = searchlist.index(cfets_code)
    except ValueError:
        raise SourceError(f"cfets: {cfets_code} not in response columns {searchlist}")

    rows: List[Tuple[date, Decimal]] = []
    for record in payload.get("records") or []:
        values = record.get("values") or []
        if column >= len(values):
            continue
        raw = (values[column] or "").strip()
        if not raw or raw == "---":
            continue  # a holiday or a pair not yet fixed that day
        try:
            rows.append((date.fromisoformat(record["date"]), Decimal(raw)))
        except (KeyError, ValueError, InvalidOperation):
            logger.warning("cfets: skipping malformed record %r", record)
    return rows, int(data.get("pageTotal") or 0)


def _year_chunks(start: date, end: date) -> List[Tuple[date, date]]:
    chunks = []
    cur = start
    while cur <= end:
        chunk_end = min(date(cur.year, 12, 31), end)
        chunks.append((cur, chunk_end))
        cur = chunk_end + timedelta(days=1)
    return chunks


def iter_cfets_fixings(
    cfets_code: str, start: date, end: date, *, wait_for_quota: bool = False,
) -> Iterator[List[Tuple[date, Decimal]]]:
    """
    Fixings in [start, end], one calendar year per yield, oldest year first.

    Paged at 50 within each year: about five requests a year, so a ten-year
    backfill is roughly sixty and the daily increment is one. Yielding per
    year lets the caller store each year as it lands, so a backfill cut short
    by the budget resumes from the last stored date instead of starting over.

    The budget is spent faster than the backfill needs. With
    `wait_for_quota` the walk sleeps until the window resets — right for the
    scheduled job, which has nobody waiting on it; an HTTP caller leaves it
    off and gets the years that fitted.
    """
    for chunk_start, chunk_end in _year_chunks(start, end):
        out: Dict[date, Decimal] = {}
        page = 1
        while True:
            params = {
                "startDate": chunk_start.isoformat(),
                "endDate": chunk_end.isoformat(),
                "currency": cfets_code,
                "pageNum": page,
                "pageSize": CFETS_PAGE_SIZE,
            }
            try:
                resp = _guarded_get("cfets", CFETS_HISTORY_URL, params)
            except QuotaExhausted as exc:
                if not wait_for_quota:
                    raise
                logger.info("cfets budget spent; waiting %ss for the %s window", exc.resets_in_seconds, exc.window)
                time.sleep(exc.resets_in_seconds + 1)
                continue
            try:
                payload = resp.json()
            except ValueError:
                raise SourceError("cfets: answered with HTML instead of JSON (blocked or bad page size)")
            rows, page_total = parse_cfets_page(payload, cfets_code)
            for d, rate in rows:
                out[d] = rate
            if page >= page_total or not rows:
                break
            page += 1
        yield sorted(out.items())


# ----------------------------------------------------------------------
# Bank of China board
# ----------------------------------------------------------------------

@dataclass
class BankQuote:
    bank: str
    currency: str
    spot_buy: Optional[Decimal]    # 现汇买入价 — what the bank pays for your foreign currency
    cash_buy: Optional[Decimal]    # 现钞买入价
    spot_sell: Optional[Decimal]   # 现汇卖出价 — what you pay the bank for foreign currency
    cash_sell: Optional[Decimal]   # 现钞卖出价
    middle: Optional[Decimal]      # 中行折算价
    quoted_at: datetime            # tz-aware, Beijing time as published

    def as_dict(self) -> Dict[str, Any]:
        def f(v: Optional[Decimal]) -> Optional[float]:
            return float(v) if v is not None else None
        return {
            "bank": self.bank,
            "currency": self.currency,
            "spot_buy": f(self.spot_buy),
            "cash_buy": f(self.cash_buy),
            "spot_sell": f(self.spot_sell),
            "cash_sell": f(self.cash_sell),
            "middle": f(self.middle),
            "quoted_at": self.quoted_at.isoformat(),
        }


_ROW_RE = re.compile(r"<tr[^>]*>(.*?)</tr>", re.S | re.I)
_CELL_RE = re.compile(r"<td[^>]*>(.*?)</td>", re.S | re.I)
_TAG_RE = re.compile(r"<[^>]+>")


def _per_unit(raw: str) -> Optional[Decimal]:
    raw = raw.strip()
    if not raw:
        return None  # BOC leaves cash columns empty for currencies it has no notes for
    try:
        return Decimal(raw) / Decimal(100)
    except InvalidOperation:
        return None


def parse_boc_board(page: str, boc_name: str, currency: str) -> BankQuote:
    """The row for one currency, converted from per-100 to per-unit."""
    for row in _ROW_RE.findall(page):
        cells = [html.unescape(_TAG_RE.sub("", c)).strip() for c in _CELL_RE.findall(row)]
        if len(cells) < 7 or cells[0] != boc_name:
            continue
        try:
            quoted_at = datetime.strptime(cells[6], "%Y/%m/%d %H:%M:%S").replace(tzinfo=BEIJING)
        except ValueError:
            # Older layouts split date and time into two cells.
            quoted_at = datetime.strptime(f"{cells[6]} {cells[7]}", "%Y.%m.%d %H:%M:%S").replace(tzinfo=BEIJING)
        return BankQuote(
            bank="boc",
            currency=currency,
            spot_buy=_per_unit(cells[1]),
            cash_buy=_per_unit(cells[2]),
            spot_sell=_per_unit(cells[3]),
            cash_sell=_per_unit(cells[4]),
            middle=_per_unit(cells[5]),
            quoted_at=quoted_at,
        )
    raise SourceError(f"boc: no row for {boc_name} on the board")


def fetch_boc_quote(boc_name: str, currency: str) -> BankQuote:
    resp = _guarded_get("boc", BOC_BOARD_URL)
    resp.encoding = "utf-8"
    return parse_boc_board(resp.text, boc_name, currency)
