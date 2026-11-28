"""
Tests for the oscillation reference indicators (app/fx/indicators.py).

Synthetic series with known answers: a straight line is perfectly efficient,
a strict zig-zag is pure chop, a constant has zero bandwidth.

    python -m unittest discover -s tests -v
"""
import math
import sys
import unittest
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.fx import indicators as ind  # noqa: E402


def zigzag(n, level=4.7, amp=0.02):
    return [level + (amp if i % 2 else -amp) for i in range(n)]


def line(n, start=4.7, step=0.002):
    return [start + i * step for i in range(n)]


def wobble(n, level=4.7, amp=0.02):
    """Choppy but not perfectly periodic, so ranks have something to rank against."""
    return [level + amp * math.sin(i * 0.7) + amp * 0.5 * math.sin(i * 0.13) for i in range(n)]


class BuildingBlocksTest(unittest.TestCase):
    def test_rsi_extremes(self):
        self.assertEqual(ind.rsi(line(40)), 100.0)
        self.assertAlmostEqual(ind.rsi(line(40, step=-0.002)), 0.0)
        self.assertAlmostEqual(ind.rsi(zigzag(41)), 50.0, delta=5)
        self.assertIsNone(ind.rsi([1.0] * 10))

    def test_bollinger(self):
        flat = ind.bollinger([4.7] * 25)
        self.assertEqual(flat["bandwidth"], 0.0)
        self.assertEqual(flat["pct_b"], 0.5)
        spike = ind.bollinger([4.7] * 19 + [4.9])
        self.assertGreater(spike["pct_b"], 1.0 - 1e-9)
        self.assertLess(ind.bollinger([4.7] * 19 + [4.5])["pct_b"], 1e-9)

    def test_efficiency_ratio(self):
        self.assertAlmostEqual(ind.efficiency_ratio(line(60)), 1.0)
        self.assertLess(ind.efficiency_ratio(zigzag(60)), 0.05)
        self.assertIsNone(ind.efficiency_ratio(line(30)))

    def test_range_position(self):
        self.assertEqual(ind.range_position([1, 3, 2, 3.0]), 100.0)
        self.assertEqual(ind.range_position([1, 3, 2, 1.0]), 0.0)

    def test_variance_ratio(self):
        self.assertLess(ind.variance_ratio(zigzag(300)), 0.2)   # perfectly mean-reverting
        self.assertIsNone(ind.variance_ratio(line(100)))         # too short

    def test_zscore(self):
        self.assertLess(ind.zscore([4.7] * 59 + [4.5]), -2)


class JudgementTest(unittest.TestCase):
    def test_regime_trend_down_after_a_steady_fall(self):
        rates = wobble(400) + line(60, start=4.7, step=-0.003)
        r = ind.regime(rates)
        self.assertEqual(r["label"], "trend_down")
        self.assertGreater(r["er60_rank"], 80)

    def test_regime_range_in_chop(self):
        self.assertEqual(ind.regime(wobble(460))["label"], "range")

    def test_position_votes(self):
        p = ind.position(wobble(300) + [4.55])
        self.assertEqual(p["label"], "oversold")
        self.assertGreaterEqual(p["votes"], 2)
        self.assertEqual(ind.position(wobble(300) + [4.7])["label"], "neutral")

    def test_break_risk(self):
        calm = {
            "VIX": {"empty": False, "value": 17.5, "change_1m": 15.0},
            "IRON_ORE": {"empty": False, "value": 683.5, "change_3m": -3.1},
            "AU_US_2Y": {"empty": False, "value": 0.25, "change_3m": -0.06},
        }
        r = ind.break_risk(calm)
        self.assertEqual(r["label"], "low")
        self.assertEqual(len(r["checks"]), 3)
        stressed = dict(calm, VIX={"empty": False, "value": 32.0, "change_1m": 80.0})
        self.assertEqual(ind.break_risk(stressed)["label"], "elevated")
        iron_crash = dict(calm, IRON_ORE={"empty": False, "value": 600, "change_3m": -15.0})
        self.assertEqual(ind.break_risk(iron_crash)["triggered"], 1)
        self.assertEqual(ind.break_risk({})["checks"], [])

    def test_pboc_bias_aligns_dates_and_labels(self):
        d0 = date(2026, 1, 1)
        days = [(d0 + timedelta(days=i)).isoformat() for i in range(40)]
        market = [6.70] * 40
        fixing = [6.70 * 1.007] * 40                        # fixing 0.7% weaker for the yuan
        b = ind.pboc_bias(days, fixing, days[5:], market[5:])
        self.assertEqual(b["label"], "resisting_strength")
        self.assertAlmostEqual(b["bias_20d"], 0.7, places=6)
        self.assertEqual(b["since"], days[5])
        self.assertEqual(ind.pboc_bias(days, [6.70 * 0.995] * 40, days, market)["label"], "resisting_weakness")
        self.assertEqual(ind.pboc_bias(days[:10], fixing[:10], days[:10], market[:10])["label"], "unknown")

    def test_oscillation_reading(self):
        rates = wobble(400) + line(60, start=4.7, step=-0.003)
        snaps = {"VIX": {"empty": False, "value": 17.5, "change_1m": 15.0}}
        pboc = {"label": "resisting_strength"}
        o = ind.oscillation(rates, snaps, pboc, (min(rates), max(rates)))
        self.assertIn("单边下跌", o["reading"])
        self.assertIn("超卖", o["reading"])
        self.assertIn("尚未出现", o["reading"])
        self.assertIn("压制人民币升值", o["reading"])
        self.assertEqual(o["range"]["position"], 0.0)
        self.assertIn("position", o["reliability"])


if __name__ == "__main__":
    unittest.main()
