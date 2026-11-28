"""
Tests for the FX module: upstream parsing, signal arithmetic, alert rules
and the notification text.

No network and no database. Fixtures are trimmed copies of what the live
endpoints returned on 2026-11-12.

    python -m unittest discover -s tests -v
"""
import math
import sys
import unittest
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.fx import daily, signals, sources  # noqa: E402
from app.fx.pairs import UnknownPair, get_pair  # noqa: E402

CFETS_PAGE = {
    "head": {"version": "2.0", "rep_code": "200", "rep_message": ""},
    "data": {
        "searchlist": ["AUD/CNY"],
        "total": 3, "pageTotal": 1, "pageSize": 50, "pageNum": 1,
    },
    "records": [
        {"date": "2026-11-12", "values": ["4.5837"]},
        {"date": "2026-11-11", "values": ["4.6054"]},
        {"date": "2026-11-10", "values": ["---"]},
    ],
}

BOC_PAGE = """
<table><thead><tr><th>货币名称</th><th>现汇买入价</th><th>现钞买入价</th>
<th>现汇卖出价</th><th>现钞卖出价</th><th>中行折算价</th><th>发布日期</th><th>发布时间</th></tr></thead>
<tr data-currency='阿联酋迪拉姆'>
  <td>阿联酋迪拉姆</td><td></td><td>186.84</td><td></td><td>200.98</td><td>193.80</td>
  <td class="pjrq">2026/11/12 12:10:08</td><td>12:10:08</td>
</tr>
<tr data-currency='澳大利亚元'>

  <td>澳大利亚元</td>
  <td>455.02</td>
  <td>455.02</td>
  <td>458.63</td>
  <td>458.63</td>
  <td>458.37</td>
  <td class="pjrq">2026/11/12 12:10:08</td>
  <td>12:10:08</td>
</tr>
</table>
"""


def series(rates, start="2020-01-01"):
    d0 = date.fromisoformat(start)
    return [(d0 + timedelta(days=i)).isoformat() for i in range(len(rates))], list(rates)


class CfetsParsingTest(unittest.TestCase):
    def test_reads_rows_and_skips_unfixed_days(self):
        rows, pages = sources.parse_cfets_page(CFETS_PAGE, "AUD/CNY")
        self.assertEqual(pages, 1)
        self.assertEqual(rows, [
            (date(2026, 11, 12), Decimal("4.5837")),
            (date(2026, 11, 11), Decimal("4.6054")),
        ])

    def test_finds_the_pairs_column_by_name(self):
        payload = {**CFETS_PAGE, "data": {**CFETS_PAGE["data"], "searchlist": ["USD/CNY", "AUD/CNY"]},
                   "records": [{"date": "2026-11-12", "values": ["6.6707", "4.5837"]}]}
        rows, _ = sources.parse_cfets_page(payload, "AUD/CNY")
        self.assertEqual(rows, [(date(2026, 11, 12), Decimal("4.5837"))])

    def test_an_error_head_raises(self):
        with self.assertRaises(sources.SourceError):
            sources.parse_cfets_page({"head": {"rep_code": "500", "rep_message": "busy"}}, "AUD/CNY")

    def test_year_chunks_cover_the_range_without_gaps(self):
        chunks = sources._year_chunks(date(2024, 6, 1), date(2026, 3, 2))
        self.assertEqual(chunks, [
            (date(2024, 6, 1), date(2024, 12, 31)),
            (date(2025, 1, 1), date(2025, 12, 31)),
            (date(2026, 1, 1), date(2026, 3, 2)),
        ])


class BocParsingTest(unittest.TestCase):
    def test_reads_the_row_per_unit_in_beijing_time(self):
        q = sources.parse_boc_board(BOC_PAGE, "澳大利亚元", "AUD")
        self.assertEqual(q.spot_buy, Decimal("4.5502"))
        self.assertEqual(q.spot_sell, Decimal("4.5863"))
        self.assertEqual(q.middle, Decimal("4.5837"))
        self.assertEqual(q.quoted_at, datetime(2026, 11, 12, 12, 10, 8, tzinfo=timezone(timedelta(hours=8))))

    def test_empty_cells_are_none_not_zero(self):
        q = sources.parse_boc_board(BOC_PAGE, "阿联酋迪拉姆", "AED")
        self.assertIsNone(q.spot_buy)
        self.assertEqual(q.cash_buy, Decimal("1.8684"))

    def test_missing_currency_raises(self):
        with self.assertRaises(sources.SourceError):
            sources.parse_boc_board(BOC_PAGE, "英镑", "GBP")


class SummaryTest(unittest.TestCase):
    def test_percentile_and_extremes(self):
        dates, rates = series([5.0] * 300 + [4.0])
        s = signals.summarise(dates, rates)
        w = s["windows"]["1y"]
        self.assertEqual(w["days"], 252)
        self.assertAlmostEqual(w["percentile"], 100 / 252)
        self.assertEqual(w["min"], 4.0)
        self.assertEqual(w["min_date"], dates[-1])
        self.assertTrue(s["windows"]["5y"]["partial"])
        self.assertAlmostEqual(s["changes"]["1d"], -20.0)

    def test_trend_ordering(self):
        _, up = series([1 + i * 0.001 for i in range(300)])
        self.assertEqual(signals.summarise(*series(up))["trend"], "up")
        self.assertEqual(signals.summarise(*series(up[::-1]))["trend"], "down")

    def test_short_history_has_no_long_averages(self):
        s = signals.summarise(*series([4.5, 4.6, 4.7]))
        self.assertIsNone(s["ma"]["250"])
        self.assertEqual(s["trend"], "unknown")
        self.assertIsNone(s["horizon"])

    def test_quantile_interpolates(self):
        self.assertAlmostEqual(signals.quantile([1, 2, 3, 4, 5], 0.2), 1.8)


class AlertTest(unittest.TestCase):
    def wiggle(self, n, level=4.7, amp=0.005):
        return [level + amp * math.sin(i) for i in range(n)]

    def kinds(self, rates):
        return {a["kind"] for a in signals.detect_alerts(*series(rates))}

    def test_big_drop_to_a_new_low_fires_both(self):
        kinds = self.kinds(self.wiggle(300) + [4.55])
        self.assertIn("big_move", kinds)
        self.assertIn("new_low_1y", kinds)
        self.assertIn("zone_low", kinds)

    def test_quiet_day_fires_nothing(self):
        # Back to the middle of the range on an ordinary-sized step.
        self.assertEqual(self.kinds(self.wiggle(300) + [4.7]), set())

    def test_zone_fires_on_crossing_only(self):
        rates = self.wiggle(300) + [4.55, 4.55]
        # The second day at the low is still in the zone, not a new crossing.
        self.assertNotIn("zone_low", self.kinds(rates))

    def test_ma_cross(self):
        # MA20 falls through MA60 during the 4.6 stretch, then the jump to 4.9
        # lifts it back over on the sixth day (index 145): MA20 = 4.690 against
        # MA60 = (14·4.8 + 40·4.6 + 6·4.9) / 60 = 4.677.
        rates = [4.8] * 100 + [4.6] * 40 + [4.9] * 40
        fired = {}
        for end in range(61, len(rates) + 1):
            for kind in self.kinds(rates[:end]):
                fired.setdefault(kind, end - 1)
        self.assertEqual(fired.get("ma_cross_up"), 145)
        self.assertLess(fired.get("ma_cross_down"), 140)

    def test_alerts_carry_the_latest_date(self):
        dates, rates = series(self.wiggle(300) + [4.55])
        self.assertTrue(all(a["date"] == dates[-1] for a in signals.detect_alerts(dates, rates)))


class PairsAndNotificationTest(unittest.TestCase):
    def test_pair_lookup(self):
        self.assertEqual(get_pair("aud/cny").boc_name, "澳大利亚元")
        with self.assertRaises(UnknownPair):
            get_pair("XYZ/CNY")

    def test_applescript_escaping(self):
        self.assertEqual(daily._applescript_string('a "b" \\ c'), '"a \\"b\\" \\\\ c"')

    def test_compose(self):
        dates, rates = series([4.7] * 300 + [4.5837])
        summary = {
            "pair": "AUD/CNY",
            "stats": signals.summarise(dates, rates),
            "bank": {"spot_sell": 4.5863, "spot_buy": 4.5502},
        }
        alert = {"message": "澳元创近 1 年新低 4.5837"}
        title, subtitle, body = daily.compose(summary, [alert])
        self.assertEqual(title, "AUD/CNY 4.5837")
        self.assertIn("1年分位 0%", subtitle)
        self.assertTrue(body.startswith("澳元创近 1 年新低"))
        self.assertIn("中行现汇卖出 4.5863", body)


if __name__ == "__main__":
    unittest.main()
