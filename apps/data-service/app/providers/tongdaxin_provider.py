"""
TongdaXin provider — A-share, index and fund daily bars from the StockViewer
TongdaXin Data Service.

That service runs on a Windows machine next to a 通达信 install and reads its
local vipdoc files, so it answers from disk instead of from a public endpoint
that can block this machine. It is published through a Cloudflare Tunnel at
``TONGDAXIN_BASE_URL`` and sits behind a Cloudflare Access application whose
only policy admits one service token. Every request therefore carries
``CF-Access-Client-Id`` / ``CF-Access-Client-Secret``; without them Access
answers 401 before the request reaches the tunnel.

What this adapter does beyond forwarding
----------------------------------------
* **Names.** The upstream still speaks the AKShare-era source ids
  (``stock_zh_a_hist`` and so on); this service routes on canonical ones
  (``cn.stock``). ``UPSTREAM_SOURCES`` is the whole translation.
* **Venue.** Symbols go up with an explicit ``sh``/``sz``/``bj`` prefix taken
  from the canonical instrument, so ``000001`` is 平安银行 under ``cn.stock``
  and 上证指数 under ``cn.index`` without relying on the upstream guessing.
* **Volume units.** Checked on 2026-11-22 against Tencent for the same day:
  prices agree everywhere, and volume agrees for most stocks, indices and
  funds, but some funds come back in shares (510300, 512880, 501018: 100×)
  and some in hundreds of lots (159915: 1/100×). Every other provider here
  reports lots (手), so a bar whose volume is two orders of magnitude away
  from what its turnover implies is rescaled. Indices are left alone: their
  price is points, not yuan, so turnover says nothing about their volume.
* **Errors.** Upstream codes are mapped onto the ones routing understands, so
  a symbol the local files lack (a new listing, a 北交所 code) or an
  adjustment it cannot compute falls through to the next provider in the
  chain instead of ending the request.

Listing endpoints are not served: they use DATA_PROVIDER, which stays on a
provider that covers every market.
"""
from __future__ import annotations

import logging
import re
from typing import Any, Dict, List, Optional

import httpx

from ..config import get_settings
from ..gateway_config import load_config
from ..instruments import instrument_for
from ..instruments.identity import MIC_BEIJING, MIC_SHANGHAI, MIC_SHENZHEN
from ..limits import get_limiter
from .base import BaseDataProvider

logger = logging.getLogger(__name__)

# Canonical source -> the upstream's source id.
UPSTREAM_SOURCES: Dict[str, str] = {
    "cn.stock": "stock_zh_a_hist",
    "cn.index": "index_zh_a_hist",
    "cn.etf": "fund_etf_hist_em",
    "cn.lof": "fund_lof_hist_em",
}

_VENUE_PREFIX = {MIC_SHANGHAI: "sh", MIC_SHENZHEN: "sz", MIC_BEIJING: "bj"}

# Upstream error codes that mean "not here, ask the next provider".
_NOT_HERE = {"NO_DATA", "INVALID_SYMBOL", "NOT_FOUND"}
_CANNOT_SERVE = {"ADJUSTMENT_UNAVAILABLE", "UNSUPPORTED_SOURCE"}

_PRICE_FIELDS = ("open", "high", "low", "close", "change_amount")
_RATIO_FIELDS = ("change_pct", "amplitude", "turnover_rate")


class TongdaxinProvider(BaseDataProvider):
    """Forwards canonical A-share history requests to the TongdaXin service."""

    VERSION = "1.0.0"

    DATA_SOURCES: Dict[str, Dict] = {
        "cn.stock": {
            "name": "A股历史数据（通达信）",
            "category": "A股",
            "symbol_format": "6位数字",
            "example": "600104",
            "params": ["symbol", "start_date", "end_date", "adjust", "period"],
        },
        "cn.index": {
            "name": "中国指数历史数据（通达信）",
            "category": "指数",
            "symbol_format": "6位数字",
            "example": "000001",
            "params": ["symbol", "start_date", "end_date", "period"],
        },
        "cn.etf": {
            "name": "场内ETF历史数据（通达信）",
            "category": "ETF",
            "symbol_format": "6位数字",
            "example": "510300",
            "params": ["symbol", "start_date", "end_date", "adjust", "period"],
        },
        "cn.lof": {
            "name": "LOF基金历史数据（通达信）",
            "category": "LOF",
            "symbol_format": "6位数字",
            "example": "161725",
            "params": ["symbol", "start_date", "end_date", "adjust", "period"],
        },
    }

    def __init__(self) -> None:
        settings = get_settings()
        self._base_url = settings.tongdaxin_base_url.rstrip("/")
        self._client_id = settings.tongdaxin_access_client_id
        self._client_secret = settings.tongdaxin_access_client_secret
        self._timeout = settings.tongdaxin_timeout

        provider_cfg = load_config().providers.get("tongdaxin")
        limits = provider_cfg.limits if provider_cfg else None
        self._limiter = get_limiter(
            "tongdaxin",
            max_concurrency=limits.concurrency if limits else 4,
            min_interval=limits.min_interval_seconds if limits else 0.0,
            windows=limits.windows() if limits else {},
        )

    # ------------------------------------------------------------------
    # Provider metadata
    # ------------------------------------------------------------------

    @property
    def provider_name(self) -> str:
        return "TongdaXin"

    @property
    def provider_version(self) -> str:
        return self.VERSION

    @property
    def configured(self) -> bool:
        return bool(self._base_url and self._client_id and self._client_secret)

    def _missing_settings(self) -> List[str]:
        return [
            name
            for name, value in (
                ("TONGDAXIN_BASE_URL", self._base_url),
                ("TONGDAXIN_ACCESS_CLIENT_ID", self._client_id),
                ("TONGDAXIN_ACCESS_CLIENT_SECRET", self._client_secret),
            )
            if not value
        ]

    def supports(self, data_source: str) -> bool:
        # An unconfigured checkout must route straight past this provider
        # rather than fail every A-share request on a missing URL.
        return self.configured and data_source in UPSTREAM_SOURCES

    def health_check(self) -> Dict[str, Any]:
        if not self.configured:
            return {
                "status": "unhealthy",
                "version": self.VERSION,
                "message": f"not configured: {', '.join(self._missing_settings())} unset",
            }
        try:
            resp = self._request("/api/v1/health", {}, timeout=5)
        except _UpstreamError as exc:
            return {"status": "unhealthy", "version": self.VERSION, "message": str(exc)}
        data = resp.get("data") or {}
        status = data.get("status", "unknown")
        return {
            "status": "healthy" if status == "healthy" else "unhealthy",
            "version": self.VERSION,
            "message": f"upstream {status}, v{data.get('version', '?')}; {self._limiter.describe_usage()}",
        }

    # ------------------------------------------------------------------
    # Historical OHLCV
    # ------------------------------------------------------------------

    def get_history(
        self,
        data_source: str,
        symbol: str,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        adjust: Optional[str] = None,
        period: Optional[str] = None,
    ) -> Dict[str, Any]:
        upstream_source = UPSTREAM_SOURCES.get(data_source)
        if upstream_source is None:
            return {
                "success": False,
                "error": f"The TongdaXin provider does not serve {data_source}.",
                "error_code": "UNSUPPORTED_SOURCE",
            }
        if not self.configured:
            return {
                "success": False,
                "error": f"TongdaXin provider not configured: {', '.join(self._missing_settings())} unset.",
                "error_code": "UNSUPPORTED_SOURCE",
            }

        code = self.upstream_symbol(data_source, symbol)
        if code is None:
            return {
                "success": False,
                "error": f"Not a mainland six-digit code: {symbol!r}",
                "error_code": "NO_DATA",
            }

        params: Dict[str, str] = {"symbol": code}
        if start_date:
            params["start_date"] = start_date
        if end_date:
            params["end_date"] = end_date
        if period:
            params["period"] = period
        # The upstream treats an empty adjust as raw bars; "none" is this
        # service's spelling of the same thing.
        params["adjust"] = "" if adjust in (None, "", "none") else adjust

        try:
            with self._limiter.acquire():
                body = self._request(f"/api/v1/history/{upstream_source}", params)
        except _UpstreamError as exc:
            if exc.code is not None:
                return self._mapped_error(exc.code, str(exc))
            logger.warning("TongdaXin fetch failed for %s/%s: %s", data_source, code, exc)
            return {"success": False, "error": str(exc), "error_code": "FETCH_ERROR"}

        data = body.get("data") or {}
        records = [
            self.normalise_record(r, is_index=(data_source == "cn.index"))
            for r in data.get("records") or []
        ]
        if not records:
            return {
                "success": False,
                "error": f"No data in the requested range for {code}",
                "error_code": "NO_DATA",
            }

        out: Dict[str, Any] = {
            "symbol": code[2:],
            "name": data.get("name"),
            "data_source": data_source,
            "first_date": records[0]["date"],
            "last_date": records[-1]["date"],
            "row_count": len(records),
            "records": records,
        }
        for caveat in ("range_truncated", "adjust_ignored"):
            if data.get(caveat):
                out[caveat] = data[caveat]
        return {"success": True, "data": out}

    # ------------------------------------------------------------------
    # Pieces with no network, kept separate so they can be tested alone
    # ------------------------------------------------------------------

    @staticmethod
    def upstream_symbol(data_source: str, symbol: str) -> Optional[str]:
        """``600104`` -> ``sh600104``; an explicit venue prefix is kept."""
        raw = symbol.strip().lower()
        match = re.fullmatch(r"(sh|sz|bj)?\.?(\d{6})(\.(sh|sz|bj|ss))?", raw)
        if not match:
            return None
        digits = match.group(2)
        prefix = match.group(1) or {"ss": "sh"}.get(match.group(4), match.group(4))
        if not prefix:
            prefix = _VENUE_PREFIX.get(instrument_for(data_source, digits).mic, "sh")
        return f"{prefix}{digits}"

    @staticmethod
    def normalise_record(rec: Dict[str, Any], *, is_index: bool) -> Dict[str, Any]:
        out = dict(rec)
        # The upstream's floats carry binary noise (12.200000000000001).
        for field in _PRICE_FIELDS:
            if isinstance(out.get(field), float):
                out[field] = round(out[field], 4)
        for field in _RATIO_FIELDS:
            if isinstance(out.get(field), float):
                out[field] = round(out[field], 4)

        volume = out.get("volume")
        if volume is not None:
            volume = int(volume)
            if not is_index:
                volume = _rescale_to_lots(volume, out)
            out["volume"] = volume
        return out

    @staticmethod
    def _mapped_error(code: str, message: str) -> Dict[str, Any]:
        if code in _NOT_HERE:
            mapped = "NO_DATA"
        elif code in _CANNOT_SERVE:
            mapped = "UNSUPPORTED_SOURCE"
        else:
            mapped = code
        return {"success": False, "error": f"TongdaXin: {message}", "error_code": mapped}

    # ------------------------------------------------------------------
    # HTTP
    # ------------------------------------------------------------------

    def _request(
        self, path: str, params: Dict[str, str], timeout: Optional[float] = None
    ) -> Dict[str, Any]:
        headers = {
            "CF-Access-Client-Id": self._client_id,
            "CF-Access-Client-Secret": self._client_secret,
            "Accept": "application/json",
        }
        try:
            # Redirects are not followed: Access answering with one means it
            # wants a browser login, i.e. the service token was not accepted,
            # and following it would hand back an HTML page as "data".
            with httpx.Client(
                timeout=timeout or self._timeout,
                follow_redirects=False,
                headers=headers,
            ) as client:
                r = client.get(f"{self._base_url}{path}", params=params)
        except httpx.TimeoutException as exc:
            raise _UpstreamError(f"TongdaXin service timed out after {timeout or self._timeout}s") from exc
        except httpx.HTTPError as exc:
            raise _UpstreamError(f"TongdaXin service unreachable: {exc}") from exc

        if r.status_code in (401, 403) or 300 <= r.status_code < 400:
            raise _UpstreamError(
                f"Cloudflare Access refused the service token (HTTP {r.status_code}); "
                "check TONGDAXIN_ACCESS_CLIENT_ID / TONGDAXIN_ACCESS_CLIENT_SECRET"
            )
        if r.status_code in (502, 530):
            raise _UpstreamError(
                f"TongdaXin tunnel is not reaching the service (HTTP {r.status_code}); "
                "the Windows machine, its cloudflared or the service may be down"
            )

        try:
            body = r.json()
        except ValueError as exc:
            raise _UpstreamError(f"TongdaXin returned non-JSON (HTTP {r.status_code})") from exc

        if r.status_code >= 500:
            raise _UpstreamError(f"TongdaXin service error (HTTP {r.status_code})")
        if not body.get("success"):
            err = body.get("error") or {}
            raise _UpstreamError(
                err.get("message") or f"HTTP {r.status_code}",
                code=err.get("code") or "FETCH_ERROR",
            )
        return body

    # ------------------------------------------------------------------
    # Listing endpoints: served by DATA_PROVIDER, not here
    # ------------------------------------------------------------------

    def _no_lists(self) -> Dict[str, Any]:
        return {
            "success": False,
            "error": "The TongdaXin provider serves history only; listings come from DATA_PROVIDER.",
            "error_code": "UNSUPPORTED_SOURCE",
        }

    def get_stock_list(self, market: str = "a_share", include_delisted: bool = False) -> Dict[str, Any]:
        return self._no_lists()

    def get_index_list(self, market: str = "zh") -> Dict[str, Any]:
        return self._no_lists()

    def get_fund_list(self, fund_type: str = "etf") -> Dict[str, Any]:
        return self._no_lists()

    def get_futures_list(self) -> Dict[str, Any]:
        return self._no_lists()

    def get_data_sources(self) -> Dict[str, Any]:
        return {
            "success": True,
            "data": {
                "sources": [
                    {
                        "id": sid,
                        "name": cfg["name"],
                        "category": cfg["category"],
                        "symbol_format": cfg.get("symbol_format"),
                        "example_symbol": cfg.get("example"),
                        "parameters": cfg.get("params", []),
                    }
                    for sid, cfg in self.DATA_SOURCES.items()
                ]
            },
        }


class _UpstreamError(Exception):
    """A failed call; ``code`` is set when the upstream itself named the error."""

    def __init__(self, message: str, code: Optional[str] = None) -> None:
        super().__init__(message)
        self.code = code


def _rescale_to_lots(volume: int, rec: Dict[str, Any]) -> int:
    """
    Bring a fund or stock bar's volume to lots (手) when it is plainly off by 100.

    turnover / (price × 100) is the volume in lots that the bar's own money
    figure implies. The mean of OHLC stands in for the average price, which
    is close enough: the units being corrected differ by a factor of 100, the
    thresholds sit at 10, and no bar's average price is 10× from its OHLC mean.
    """
    turnover = rec.get("turnover")
    prices = [rec.get(k) for k in ("open", "high", "low", "close")]
    prices = [p for p in prices if isinstance(p, (int, float)) and p > 0]
    if not turnover or not prices or volume <= 0:
        return volume
    implied_lots = turnover / (sum(prices) / len(prices) * 100)
    if implied_lots <= 0:
        return volume
    ratio = volume / implied_lots
    if ratio > 10:
        return int(round(volume / 100))
    if ratio < 0.1:
        return int(round(volume * 100))
    return volume
