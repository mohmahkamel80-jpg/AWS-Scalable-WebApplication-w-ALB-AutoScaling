"""Tests for the pure parts of the scripts (no AWS, no network)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))

import load_test  # noqa: E402
import verify_deployment as verify  # noqa: E402


class LoadTestTests(unittest.TestCase):
    def test_percentile(self):
        values = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]
        self.assertEqual(load_test.percentile(values, 50), 5.0)
        self.assertEqual(load_test.percentile(values, 95), 10.0)
        self.assertEqual(load_test.percentile(values, 100), 10.0)
        self.assertEqual(load_test.percentile([], 50), 0.0)
        self.assertEqual(load_test.percentile([7], 95), 7.0)

    def test_summarize(self):
        results = [(200, 1.0), (200, 2.0), (503, 3.0), (None, 4.0)]
        summary = load_test.summarize(results, 2.0)
        self.assertEqual(summary["requests"], 4)
        self.assertEqual(summary["ok"], 2)
        self.assertEqual(summary["failed"], 2)
        self.assertEqual(summary["requests_per_second"], 2.0)
        self.assertEqual(summary["max_seconds"], 4.0)

    def test_summarize_empty(self):
        self.assertEqual(load_test.summarize([], 0)["requests"], 0)


class VerifyTests(unittest.TestCase):
    def test_az_spread_counts_only_in_service(self):
        instances = [
            {"AvailabilityZone": "us-east-1a", "LifecycleState": "InService"},
            {"AvailabilityZone": "us-east-1a", "LifecycleState": "Pending"},
            {"AvailabilityZone": "us-east-1b", "LifecycleState": "InService"},
        ]
        self.assertEqual(verify.az_spread(instances), {"us-east-1a": 1, "us-east-1b": 1})

    def test_http_checks_pass_for_a_healthy_site(self):
        answers = {
            "/health": (200, "ok"), "/status": (200, "ok"), "/admin": (403, "Forbidden"),
            "/admin/settings": (403, "Forbidden"), "/": (200, "<h1>Scalable web application</h1>"),
            "/db": (200, "database: ok"), "/does-not-exist": (404, "not found"),
        }
        results = verify.run_http_checks(lambda path: answers[path])
        self.assertEqual(len(results), len(verify.HTTP_CHECKS))
        self.assertTrue(all(passed for _d, passed, _x in results))

    def test_http_checks_fail_when_admin_is_not_blocked_or_db_is_down(self):
        answers = {
            "/health": (200, "ok"), "/status": (200, "ok"), "/admin": (404, "not found"),
            "/admin/settings": (403, "Forbidden"), "/": (200, "Scalable web application"),
            "/db": (200, "database: unavailable"), "/does-not-exist": (404, ""),
        }
        failed = [d for d, passed, _x in verify.run_http_checks(lambda p: answers[p]) if not passed]
        self.assertEqual(len(failed), 2)
        self.assertTrue(any("/admin:" in d for d in failed))
        self.assertTrue(any("/db" in d for d in failed))

    def test_network_errors_are_reported_not_raised(self):
        def broken(path):
            raise OSError("down")
        results = verify.run_http_checks(broken)
        self.assertTrue(all(not passed for _d, passed, _x in results))

    def test_checks_cover_the_listener_rules_in_the_template(self):
        paths = {c[0] for c in verify.HTTP_CHECKS}
        self.assertTrue({"/admin", "/status", "/health"} <= paths)


if __name__ == "__main__":
    unittest.main()
