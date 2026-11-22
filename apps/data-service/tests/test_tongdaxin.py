"""
Tests for the TongdaXin provider.

The provider forwards to our own StockViewer TongdaXin Data Service behind
Cloudflare Access. What is worth pinning here is everything it does besides
forwarding, because each of these fails quietly if it regresses:

* the venue prefix, without which 000001 is ambiguous between 平安银行 and
  上证指数;
* volume rescaling, without which some funds are 100× off every other provider;
* error mapping, without which a symbol missing from the local files ends the
  request instead of falling through to Tencent;
* not following Access's redirect, which would turn a login page into "data".

No network: HTTP goes through httpx.MockTransport.

    python -m unittest discover -s tests -v
"""
import contextlib
import sys
import unittest
from pathlib import Path
from unittest import mock

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.providers import tongdaxin_provider as tp  # noqa: E402


class _NoLimit:
    def acquire(self):
        return contextlib.nullcontext()

    def describe_usage(self):
        return "no limit"


def make_provider(configured: bool = True) -> tp.TongdaxinProvider:
    p = tp.TongdaxinProvider.__new__(tp.TongdaxinProvider)
    p._base_url = "https://tdx.example.test" if configured else ""
    p._client_id = "id.access" if configured else ""
    p._client_secret = "secret" if configured else ""
    p._timeout = 5
    p._limiter = _NoLimit()
    return p


@contextlib.contextmanager
def upstream(handler):
    """Route the provider's httpx.Client through `handler`."""
    real_client = httpx.Client

    def client(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        return real_client(*args, **kwargs)

    with mock.patch.object(tp.httpx, "Client", side_effect=client):
        yield


class UpstreamSymbolTests(unittest.TestCase):
    def test_venue_comes_from_the_canonical_instrument(self):
        cases = {
            ("cn.stock", "600104"): "sh600104",
            ("cn.stock", "000001"): "sz000001",   # 平安银行
            ("cn.index", "000001"): "sh000001",   # 上证指数
            ("cn.index", "399006"): "sz399006",
            ("cn.etf", "159915"): "sz159915",
            ("cn.lof", "501018"): "sh501018",
            ("cn.stock", "830799"): "bj830799",
        }
        for (ds, sym), want in cases.items():
            with self.subTest(ds=ds, sym=sym):
                self.assertEqual(tp.TongdaxinProvider.upstream_symbol(ds, sym), want)

    def test_an_explicit_venue_is_kept(self):
        self.assertEqual(tp.TongdaxinProvider.upstream_symbol("cn.stock", "SZ159915"), "sz159915")
        self.assertEqual(tp.TongdaxinProvider.upstream_symbol("cn.stock", "600104.SS"), "sh600104")

    def test_non_mainland_symbols_are_refused(self):
        self.assertIsNone(tp.TongdaxinProvider.upstream_symbol("cn.stock", "AAPL"))
        self.assertIsNone(tp.TongdaxinProvider.upstream_symbol("cn.stock", "00700"))


class NormaliseRecordTests(unittest.TestCase):
    # Bars are the upstream's own values for 2026-11-18; the expected volumes
    # are Tencent's for the same day.
    def bar(self, price, volume, turnover):
        return {"date": "2026-11-18", "open": price, "high": price, "low": price,
                "close": price, "volume": volume, "turnover": turnover}

    def test_fund_volume_in_shares_is_brought_to_lots(self):
        rec = tp.TongdaxinProvider.normalise_record(
            self.bar(4.058, 1884361785, 7639193088.0), is_index=False)  # 510300
        self.assertEqual(rec["volume"], 18843618)

    def test_fund_volume_in_hundreds_of_lots_is_brought_to_lots(self):
        rec = tp.TongdaxinProvider.normalise_record(
            self.bar(2.328, 597016, 13835357184.0), is_index=False)  # 159915
        self.assertEqual(rec["volume"], 59701600)

    def test_volume_already_in_lots_is_untouched(self):
        rec = tp.TongdaxinProvider.normalise_record(
            self.bar(0.575, 372940, 21535912.0), is_index=False)  # 161725
        self.assertEqual(rec["volume"], 372940)

    def test_index_volume_is_never_rescaled(self):
        # Points are not yuan; turnover says nothing about an index's volume.
        rec = tp.TongdaxinProvider.normalise_record(
            self.bar(3587.83, 423934832, 650231676928.0), is_index=True)
        self.assertEqual(rec["volume"], 423934832)

    def test_float_noise_is_rounded_off_prices(self):
        rec = tp.TongdaxinProvider.normalise_record(
            self.bar(12.200000000000001, 1362498, 1.66e9), is_index=False)
        self.assertEqual(rec["close"], 12.2)


class GetHistoryTests(unittest.TestCase):
    def ok_body(self, records):
        return {"success": True, "data": {
            "symbol": "600104", "name": "上汽集团", "data_source": "stock_zh_a_hist",
            "records": records}}

    def test_success_is_reshaped_to_the_canonical_source(self):
        seen = {}

        def handler(request: httpx.Request):
            seen["path"] = request.url.path
            seen["params"] = dict(request.url.params)
            seen["headers"] = request.headers
            return httpx.Response(200, json=self.ok_body([
                {"date": "2026-11-18", "open": 10.4, "high": 10.44, "low": 10.3,
                 "close": 10.32, "volume": 442282, "turnover": 453089024.0},
            ]))

        with upstream(handler):
            r = make_provider().get_history("cn.stock", "600104", "20261118", "20261118", adjust="qfq")

        self.assertTrue(r["success"], r)
        self.assertEqual(seen["path"], "/api/v1/history/stock_zh_a_hist")
        self.assertEqual(seen["params"]["symbol"], "sh600104")
        self.assertEqual(seen["params"]["adjust"], "qfq")
        self.assertEqual(seen["headers"]["CF-Access-Client-Id"], "id.access")
        self.assertEqual(seen["headers"]["CF-Access-Client-Secret"], "secret")
        data = r["data"]
        self.assertEqual((data["symbol"], data["data_source"], data["name"]), ("600104", "cn.stock", "上汽集团"))
        self.assertEqual((data["first_date"], data["last_date"], data["row_count"]), ("2026-11-18", "2026-11-18", 1))

    def test_none_adjust_is_sent_as_raw(self):
        seen = {}

        def handler(request):
            seen["adjust"] = request.url.params.get("adjust")
            return httpx.Response(200, json=self.ok_body([{"date": "2026-11-18", "close": 1.0, "volume": 1}]))

        with upstream(handler):
            make_provider().get_history("cn.stock", "600104", adjust="none")
        self.assertEqual(seen["adjust"], "")

    def test_upstream_errors_map_onto_routing_codes(self):
        cases = {
            ("NO_DATA", 404): "NO_DATA",
            ("INVALID_SYMBOL", 400): "NO_DATA",                 # falls through
            ("ADJUSTMENT_UNAVAILABLE", 400): "UNSUPPORTED_SOURCE",  # falls through
            ("INVALID_DATE", 400): "INVALID_DATE",              # caller's mistake
        }
        for (code, status), want in cases.items():
            with self.subTest(code=code):
                body = {"success": False, "error": {"code": code, "message": "x"}}
                with upstream(lambda req, b=body, s=status: httpx.Response(s, json=b)):
                    r = make_provider().get_history("cn.stock", "600104")
                self.assertFalse(r["success"])
                self.assertEqual(r["error_code"], want)

    def test_transport_failures_are_fetch_errors(self):
        cases = {
            "access refused": lambda req: httpx.Response(401, text="<html>"),
            "access redirect": lambda req: httpx.Response(302, headers={"Location": "https://x.cloudflareaccess.com/"}),
            "no connector": lambda req: httpx.Response(530, text="error code: 1033"),
            "bad gateway": lambda req: httpx.Response(502, text="error code: 502"),
            "connect": self._raise(httpx.ConnectError("refused")),
            "timeout": self._raise(httpx.ReadTimeout("slow")),
        }
        for name, handler in cases.items():
            with self.subTest(name=name):
                with upstream(handler):
                    r = make_provider().get_history("cn.stock", "600104")
                self.assertEqual(r["error_code"], "FETCH_ERROR", r)

    def test_empty_records_are_no_data(self):
        with upstream(lambda req: httpx.Response(200, json=self.ok_body([]))):
            r = make_provider().get_history("cn.stock", "600104")
        self.assertEqual(r["error_code"], "NO_DATA")

    def test_sources_it_does_not_carry_are_unsupported(self):
        r = make_provider().get_history("hk.stock", "00700")
        self.assertEqual(r["error_code"], "UNSUPPORTED_SOURCE")

    @staticmethod
    def _raise(exc):
        def handler(request):
            raise exc
        return handler


class ConfigurationTests(unittest.TestCase):
    def test_unconfigured_provider_drops_out_of_routing(self):
        p = make_provider(configured=False)
        self.assertFalse(p.supports("cn.stock"))
        self.assertEqual(p.get_history("cn.stock", "600104")["error_code"], "UNSUPPORTED_SOURCE")
        self.assertEqual(p.health_check()["status"], "unhealthy")

    def test_configured_provider_carries_the_four_mainland_sources(self):
        p = make_provider()
        for ds in ("cn.stock", "cn.index", "cn.etf", "cn.lof"):
            self.assertTrue(p.supports(ds), ds)
        self.assertFalse(p.supports("us.stock"))


if __name__ == "__main__":
    unittest.main()
