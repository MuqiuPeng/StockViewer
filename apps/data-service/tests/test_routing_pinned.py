"""
Tests for pinning a request to one provider.

A dataset added with a chosen data service is topped up from that service
and nowhere else, so a pinned request must not fall back: mixing two
providers' bars in one series is the failure this exists to prevent.

    python -m unittest discover -s tests -v
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from app.routing.router import ProviderRouter  # noqa: E402
from test_routing import FakeProvider, RouterTestCase  # noqa: E402


class TestPinnedProvider(RouterTestCase):
    def setUp(self):
        self.a = FakeProvider("a", ["cn.stock"], behaviour="FETCH_ERROR")
        self.b = FakeProvider("b", ["cn.stock"])
        self.c = FakeProvider("c", ["us.stock"])
        self.install({"a": self.a, "b": self.b, "c": self.c})
        self.router = ProviderRouter({"cn.stock": ["a", "b", "c"]})

    def run_route(self, provider):
        return self.router.execute(lambda p: p.fetch(), data_source="cn.stock", provider=provider)

    def test_pinned_provider_answers_alone(self):
        r = self.run_route("b")
        self.assertEqual(r.provider, "b")
        self.assertEqual(self.a.calls, 0)

    def test_pinned_provider_failing_does_not_fall_back(self):
        r = self.run_route("a")
        self.assertFalse(r.result["success"])
        self.assertEqual(r.result["error_code"], "FETCH_ERROR")
        self.assertEqual(self.b.calls, 0)

    def test_provider_that_does_not_carry_the_source_is_refused(self):
        r = self.run_route("c")
        self.assertEqual(r.result["error_code"], "PROVIDER_UNAVAILABLE")
        self.assertIn("a, b", r.result["error"])
        self.assertEqual(self.c.calls, 0)

    def test_unknown_provider_is_refused(self):
        r = self.run_route("nope")
        self.assertEqual(r.result["error_code"], "PROVIDER_UNAVAILABLE")

    def test_no_pin_keeps_the_routing_order(self):
        r = self.run_route(None)
        self.assertEqual(r.provider, "b")
        self.assertEqual(self.a.calls, 1)


if __name__ == "__main__":
    unittest.main()
