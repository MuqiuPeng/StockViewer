"""
Tests for the persistent per-provider series store.

What must hold, because each failure is silent:

* a series held and fresh costs the upstream nothing;
* a stale series is topped up from a short overlap, not pulled again;
* a series re-adjusted upstream (a dividend rewrote qfq history) is pulled
  again in full rather than spliced onto the old basis;
* the bar that was still forming when stored may move without that counting
  as a re-adjustment;
* an upstream failure during a top-up is reported, not papered over with
  stale bars.

No network: the upstream is a function over an in-memory price table.

    python -m unittest discover -s tests -v
"""
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.cache.series_store import SeriesStore  # noqa: E402


def sessions(start: str, end: str):
    out, cur, last = [], date.fromisoformat(start), date.fromisoformat(end)
    while cur <= last:
        if cur.weekday() < 5:
            out.append(cur.isoformat())
        cur += timedelta(days=1)
    return out


class FakeUpstream:
    def __init__(self, first: str, last: str):
        self.closes = {d: 10.0 + i * 0.01 for i, d in enumerate(sessions(first, last))}
        self.calls = []
        self.fail_with = None

    def extend_to(self, last: str):
        for d in sessions(max(self.closes), last):
            if d not in self.closes:
                self.closes[d] = max(self.closes.values()) + 0.01

    def readjust(self, factor: float):
        """A dividend: every earlier qfq close moves."""
        self.closes = {d: round(c * factor, 4) for d, c in self.closes.items()}

    def __call__(self, start, end):
        self.calls.append((start, end))
        if self.fail_with:
            return {"success": False, "error": "down", "error_code": self.fail_with}
        lo = start or "0000-00-00"
        hi = end or "9999-99-99"
        recs = [{"date": d, "close": c, "volume": 1} for d, c in sorted(self.closes.items()) if lo <= d <= hi]
        if not recs:
            return {"success": False, "error": "none", "error_code": "NO_DATA"}
        return {"success": True, "data": {"symbol": "600104", "name": "上汽集团", "records": recs}}


class SeriesStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "s.sqlite3"
        self.store = SeriesStore(self.path, fresh_seconds=900)
        self.up = FakeUpstream("2026-01-05", "2026-11-13")
        self.t = 1_000_000.0

    def get(self, start=None, end=None, now=None):
        return self.store.get_history("tongdaxin", "cn.stock", "600104", start, end, "qfq",
                                      self.up, now=self.t if now is None else now)

    def test_a_fresh_series_costs_nothing_upstream(self):
        first = self.get()
        self.assertTrue(first["success"])
        self.assertEqual(len(self.up.calls), 1)
        again = self.get(now=self.t + 60)
        self.assertEqual(again["data"]["row_count"], first["data"]["row_count"])
        self.assertEqual(len(self.up.calls), 1)

    def test_a_stale_series_is_topped_up_from_a_short_overlap(self):
        self.get()
        self.up.extend_to("2026-11-20")
        r = self.get(now=self.t + 3600)
        self.assertEqual(r["data"]["last_date"], "2026-11-20")
        self.assertEqual(r["data"]["first_date"], "2026-01-05")
        self.assertEqual(len(self.up.calls), 2)
        start, _ = self.up.calls[1]
        self.assertEqual(start, "2026-10-29")  # 15 days before the last held bar

    def test_a_readjusted_series_is_pulled_again_in_full(self):
        self.get()
        self.up.extend_to("2026-11-20")
        self.up.readjust(0.98)
        r = self.get(now=self.t + 3600)
        self.assertEqual(len(self.up.calls), 3)  # first pull, top-up, full pull
        self.assertIsNone(self.up.calls[2][0])
        first_close = r["data"]["records"][0]["close"]
        self.assertAlmostEqual(first_close, round(10.0 * 0.98, 4))

    def test_the_bar_still_forming_may_move(self):
        self.get()
        last = max(self.up.closes)
        self.up.closes[last] += 0.5  # the session closed higher than when stored
        r = self.get(now=self.t + 3600)
        self.assertEqual(len(self.up.calls), 2)  # topped up, not pulled again
        self.assertEqual(r["data"]["records"][-1]["close"], self.up.closes[last])

    def test_a_request_older_than_what_is_held_pulls_again(self):
        self.get(start="20261101")
        self.assertEqual(self.up.calls[0][0], "2026-11-01")
        r = self.get(now=self.t + 10)
        self.assertEqual(r["data"]["first_date"], "2026-01-05")
        self.assertEqual(self.up.calls[1][0], None)

    def test_an_incremental_request_is_served_from_the_held_series(self):
        self.get()
        r = self.get(start="20261110", now=self.t + 10)
        self.assertEqual(r["data"]["first_date"], "2026-11-10")
        nothing_new = self.get(start="20261114", now=self.t + 20)
        self.assertEqual(nothing_new["error_code"], "NO_DATA")
        self.assertEqual(len(self.up.calls), 1)

    def test_an_upstream_failure_during_top_up_is_reported(self):
        self.get()
        self.up.fail_with = "FETCH_ERROR"
        r = self.get(now=self.t + 3600)
        self.assertEqual(r["error_code"], "FETCH_ERROR")

    def test_the_store_survives_a_restart(self):
        self.get()
        reopened = SeriesStore(self.path, fresh_seconds=900)
        r = reopened.get_history("tongdaxin", "cn.stock", "600104", None, None, "qfq",
                                 self.up, now=self.t + 60)
        self.assertTrue(r["success"])
        self.assertEqual(len(self.up.calls), 1)

    def test_older_history_appearing_upstream_is_taken(self):
        self.get()
        # The Windows machine downloaded more history.
        for i, d in enumerate(sessions("2025-06-02", "2026-01-02")):
            self.up.closes[d] = 9.0 + i * 0.001
        held_too_recently = self.get(now=self.t + 3600)  # head checked at most daily
        self.assertEqual(held_too_recently["data"]["first_date"], "2026-01-05")
        r = self.get(now=self.t + 2 * 86400)
        self.assertEqual(r["data"]["first_date"], "2025-06-02")
        self.assertEqual(r["data"]["available_from"], "2025-06-02")

    def test_unchanged_history_is_only_probed(self):
        self.get()
        r = self.get(now=self.t + 2 * 86400)
        self.assertEqual(r["data"]["first_date"], "2026-01-05")
        # first pull, head probe, top-up — no second full pull
        self.assertEqual([c[0] for c in self.up.calls], [None, None, "2026-10-29"])
        self.assertEqual(self.up.calls[1][1], "2026-01-05")

    def test_available_from_is_only_claimed_for_a_full_series(self):
        partial = self.get(start="20261101")
        self.assertNotIn("available_from", partial["data"])
        full = self.get(now=self.t + 10)
        self.assertEqual(full["data"]["available_from"], "2026-01-05")

    def test_providers_are_held_apart(self):
        self.get()
        other = FakeUpstream("2026-06-01", "2026-11-13")
        r = self.store.get_history("tencent", "cn.stock", "600104", None, None, "qfq",
                                   other, now=self.t + 10)
        self.assertEqual(r["data"]["first_date"], "2026-06-01")
        self.assertEqual(len(other.calls), 1)


if __name__ == "__main__":
    unittest.main()
