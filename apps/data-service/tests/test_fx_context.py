"""
Tests for the FX context sources: driver parsers, the calendar and feed
parsers, the driver snapshot, and the brief's week arithmetic.

Fixtures are trimmed copies of what each source returned on 2026-11-12.
No network, no database.

    python -m unittest discover -s tests -v
"""
import sys
import unittest
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.fx import brief, daily, drivers, events, service  # noqa: E402
from app.fx.sources import SourceError  # noqa: E402

RBA_F2 = "﻿F2 CAPITAL MARKET YIELDS – GOVERNMENT BONDS – DAILY\r\n" \
    "Title,Australian Government 2 year bond,Australian Government 3 year bond\r\n" \
    "Series ID,FCMYGBAG2D,FCMYGBAG3D\r\n" \
    "03-Nov-2026,4.828,4.760\r\n" \
    "04-Nov-2026,4.826,\r\n" \
    "05-Nov-2026,,4.7\r\n"

TREASURY = 'Date,"1 Mo","2 Yr","10 Yr"\n11/10/2026,4.05,4.73,4.98\n11/07/2026,4.04,4.70,4.95\n'

CBOE = "DATE,OPEN,HIGH,LOW,CLOSE\n11/10/2026,19.76,21.61,19.29,19.46\n11/11/2026,18.81,18.96,17.33,17.49\n"

SINA = ("/*<script>location.href='//sina.com';</script>*/\nvar _I0=(["
        '{"d":"2026-11-10","o":"684.000","h":"692.000","l":"680.000","c":"684.000"},'
        '{"d":"2026-11-11","o":"684.000","h":"685.500","l":"677.500","c":"683.500"}]);')

FF_WEEK = [
    {"title": "Employment Change", "country": "AUD", "date": "2026-11-12T19:30:00-05:00",
     "impact": "High", "forecast": "25.3K", "previous": "14.9K"},
    {"title": "RBA Assist Gov Hunter Speaks", "country": "AUD", "date": "2026-11-08T17:30:00-05:00",
     "impact": "Low", "forecast": "", "previous": ""},
    {"title": "CPI y/y", "country": "CNY", "date": "2026-11-08T20:30:00-05:00",
     "impact": "Low", "forecast": "0.8%", "previous": "0.9%"},
    {"title": "German Trade Balance", "country": "EUR", "date": "2026-11-09T02:00:00-05:00",
     "impact": "Low", "forecast": "19.2B", "previous": "19.5B"},
    {"title": "Core CPI m/m", "country": "USD", "date": "2026-11-12T08:30:00-05:00",
     "impact": "High", "forecast": "0.3%", "previous": "0.2%"},
    {"title": "Unemployment Claims", "country": "USD", "date": "2026-11-12T08:30:00-05:00",
     "impact": "Medium", "forecast": "", "previous": ""},
]

RBA_SCHEDULE = """
<table class="table-linear"><caption class="no-wrap">
  Board meeting schedules 2026
</caption><thead><tr><th>Month</th><th>Monetary Policy Board</th><th>Payments System Board</th></tr></thead>
<tbody>
<tr><th colspan="3">January</th></tr>
<tr><th scope="row">February</th><td>2&ndash;3 February</td><td></td></tr>
<tr><th scope="row">March</th><td>16&ndash;17 March</td><td>5 March</td></tr>
<tr><th scope="row">December</th><td>7&ndash;8 December</td><td></td></tr>
</tbody></table>
<table class="table-linear"><caption>Board meeting schedules 2027</caption>
<tbody><tr><th scope="row">February</th><td>8&ndash;9 February</td><td></td></tr></tbody></table>
"""

RSS_RDF = """<?xml version="1.0" encoding="UTF-8"?>
<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#" xmlns="http://purl.org/rss/1.0/"
  xmlns:dc="http://purl.org/dc/elements/1.1/">
  <channel rdf:about="x"><title>Reserve Bank of Australia | Media Releases</title></channel>
  <item rdf:about="https://www.rba.gov.au/media-releases/2026/mr-26-30.html">
    <title>Statement by the Monetary Policy Board: Monetary Policy Decision</title>
    <link>https://www.rba.gov.au/media-releases/2026/mr-26-30.html</link>
    <description>Media release number 2026-30: At its meeting today, the Board decided to raise the cash rate.</description>
    <dc:date>2026-11-03T14:30+11:00</dc:date>
  </item>
</rdf:RDF>"""

RSS_2 = """<?xml version="1.0" encoding="utf-8"?>
<rss version="2.0"><channel><title>FRB: Press Release - Monetary Policy</title>
<item>
  <title>Federal Reserve issues FOMC statement</title>
  <link><![CDATA[https://www.federalreserve.gov/newsevents/pressreleases/monetary20261028a.htm]]></link>
  <description><![CDATA[Federal Reserve issues FOMC statement]]></description>
  <pubDate><![CDATA[Wed, 28 Oct 2026 18:00:00 GMT]]></pubDate>
</item></channel></rss>"""


class DriverParsersTest(unittest.TestCase):
    def test_frankfurter(self):
        rows = drivers.parse_frankfurter(
            {"rates": {"2026-11-11": {"USD": 0.68592}, "2026-11-10": {"USD": 0.69035}}}, "USD")
        self.assertEqual(rows, [(date(2026, 11, 10), Decimal("0.69035")), (date(2026, 11, 11), Decimal("0.68592"))])

    def test_rba_table_finds_the_column_and_skips_blanks(self):
        rows = drivers.parse_rba_table(RBA_F2, "FCMYGBAG2D")
        self.assertEqual(rows, [(date(2026, 11, 3), Decimal("4.828")), (date(2026, 11, 4), Decimal("4.826"))])
        with self.assertRaises(SourceError):
            drivers.parse_rba_table(RBA_F2, "NOPE")

    def test_treasury_2y(self):
        rows = drivers.parse_treasury_csv(TREASURY)
        self.assertEqual(rows, [(date(2026, 11, 7), Decimal("4.70")), (date(2026, 11, 10), Decimal("4.73"))])

    def test_cboe_close(self):
        self.assertEqual(drivers.parse_cboe_csv(CBOE)[-1], (date(2026, 11, 11), Decimal("17.49")))

    def test_sina_jsonp(self):
        self.assertEqual(drivers.parse_sina_kline(SINA)[-1], (date(2026, 11, 11), Decimal("683.500")))
        with self.assertRaises(SourceError):
            drivers.parse_sina_kline("var _I0=null;")


class CalendarTest(unittest.TestCase):
    def test_ff_filters_by_country_and_impact(self):
        kept = {(e.country, e.title) for e in events.parse_ff_week(FF_WEEK)}
        self.assertEqual(kept, {
            ("AUD", "Employment Change"),   # AUD high
            ("CNY", "CPI y/y"),             # CNY keeps low
            ("USD", "Core CPI m/m"),        # USD high only
        })

    def test_ff_keeps_the_offset(self):
        e = [e for e in events.parse_ff_week(FF_WEEK) if e.title == "Employment Change"][0]
        self.assertEqual(e.at.astimezone(timezone.utc), datetime(2026, 11, 13, 0, 30, tzinfo=timezone.utc))
        self.assertEqual(e.forecast, "25.3K")

    def test_rba_schedule_uses_the_decision_day_at_1430_sydney(self):
        got = events.parse_rba_schedule(RBA_SCHEDULE)
        days = [e.at.date() for e in got]
        self.assertEqual(days, [date(2026, 2, 3), date(2026, 3, 17), date(2026, 12, 8), date(2027, 2, 9)])
        # 14:30 AEDT on 8 Dec 2026 is 03:30 UTC.
        self.assertEqual(got[2].at.astimezone(timezone.utc), datetime(2026, 12, 8, 3, 30, tzinfo=timezone.utc))
        with self.assertRaises(SourceError):
            events.parse_rba_schedule("<html>moved</html>")

    def test_rss_1_rdf(self):
        [h] = events.parse_feed(RSS_RDF, "rba-media")
        self.assertIn("Monetary Policy Decision", h.title)
        self.assertEqual(h.published_at, datetime(2026, 11, 3, 3, 30, tzinfo=timezone.utc))
        self.assertTrue(h.summary.startswith("Media release number"))

    def test_rss_2_with_cdata(self):
        [h] = events.parse_feed(RSS_2, "fed-monetary")
        self.assertEqual(h.url, "https://www.federalreserve.gov/newsevents/pressreleases/monetary20261028a.htm")
        self.assertEqual(h.published_at, datetime(2026, 10, 28, 18, 0, tzinfo=timezone.utc))
        self.assertIsNone(h.summary)  # identical to the title, so dropped


class SnapshotTest(unittest.TestCase):
    def series(self, start, values):
        d0 = date.fromisoformat(start)
        return [(d0 + timedelta(days=i)).isoformat() for i in range(len(values))], values

    def test_prices_change_in_percent(self):
        dates, values = self.series("2026-01-01", [100.0] * 300 + [110.0])
        s = service._snapshot("IRON_ORE", "铁矿石", "元/吨", dates, values, "")
        self.assertEqual(s["change_kind"], "pct")
        self.assertAlmostEqual(s["change_1w"], 10.0)
        self.assertAlmostEqual(s["pct_1y"], 100.0)

    def test_rates_change_in_points(self):
        dates, values = self.series("2026-01-01", [4.6] * 40 + [4.85])
        s = service._snapshot("AU_CASH", "现金利率", "%", dates, values, "")
        self.assertEqual(s["change_kind"], "pp")
        self.assertAlmostEqual(s["change_1m"], 0.25)

    def test_gaps_use_the_last_value_on_or_before(self):
        # Weekly observations: a week back lands exactly on the previous one.
        dates = ["2026-10-01", "2026-10-08", "2026-10-15"]
        s = service._snapshot("X", "x", "", dates, [1.0, 2.0, 4.0], "")
        self.assertAlmostEqual(s["change_1w"], 100.0)
        self.assertIsNone(s["change_3m"])

    def test_empty(self):
        self.assertTrue(service._snapshot("X", "x", "", [], [], "")["empty"])


class BriefAndNotificationTest(unittest.TestCase):
    def test_week_start(self):
        self.assertEqual(brief.default_week_start(date(2026, 11, 12)), date(2026, 11, 9))   # Thu → this Monday
        self.assertEqual(brief.default_week_start(date(2026, 11, 14)), date(2026, 11, 16))  # Sat → next Monday
        self.assertEqual(brief.default_week_start(date(2026, 11, 15)), date(2026, 11, 16))  # Sun → next Monday
        self.assertEqual(brief.default_week_start(date(2026, 11, 16)), date(2026, 11, 16))

    def test_describe_events(self):
        ev = [{"at": "2026-11-13T00:30:00+00:00", "country": "AUD", "title": "Employment Change"}]
        line = daily.describe_events(ev)
        self.assertTrue(line.startswith("即将公布：周"))
        self.assertIn("澳 Employment Change", line)
        self.assertIsNone(daily.describe_events([]))


if __name__ == "__main__":
    unittest.main()
