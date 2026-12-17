import os
import unittest
from decimal import Decimal
from unittest.mock import patch

from boardroom import _sales_engine_run_row, _hold_reason_counts


class TestSalesEngineRunTelemetry(unittest.TestCase):
    def test_run_row_contains_only_aggregate_fields(self):
        details = {
            "hunted_total": 12,
            "prospects_ready_for_dispatch": 2,
            "prospects_reviewed_this_cycle": 9,
            "mx_verified_count": 4,
            "mx_failed_count": 8,
            "emails_sent_count": 1,
            "bounces_count": 0,
            "hold_reason_counts": {"country_unverified": 3, "no_official_email": 2},
            "recent_outreach": [{"email": "private@example.com", "domain": "private.example"}],
        }
        with patch.dict(os.environ, {"GITHUB_RUN_ID": "12345", "GITHUB_RUN_ATTEMPT": "2"}):
            row = _sales_engine_run_row({}, details)
        self.assertEqual(row["run_id"], "12345-2")
        self.assertEqual(row["discovered_count"], 12)
        self.assertEqual(row["verified_ready_count"], 2)
        self.assertEqual(row["held_count"], 7)
        self.assertEqual(row["emails_sent_count"], 1)
        self.assertEqual(row["hold_reason_counts"]["country_unverified"], 3)
        serialized = repr(row)
        self.assertNotIn("private@example.com", serialized)
        self.assertNotIn("private.example", serialized)
        self.assertEqual(set(row), {
            "run_id", "discovered_count", "verified_ready_count", "held_count",
            "mx_verified_count", "mx_failed_count", "emails_sent_count",
            "bounces_count", "hold_reason_counts",
        })

    def test_hold_reason_aggregator_ignores_non_numeric_values_and_sanitizes_keys(self):
        result = _hold_reason_counts({
            "country unverified": 2,
            "no_official_email": "3",
            "private@example.com": "not-a-count",
        })
        self.assertEqual(result, {"country_unverified": 2, "no_official_email": 3})
        self.assertNotIn("private@example.com", repr(result))


    def test_exact_newly_discovered_count_overrides_lifetime_and_legacy_totals(self):
        row = _sales_engine_run_row(
            {"total_leads_analyzed": 49},
            {"hunted_total": 3, "discovered_this_run": 1, "prospects_ready_for_dispatch": 0},
        )
        self.assertEqual(row["discovered_count"], 1)


    def test_supabase_order_count_normalizes_repeated_rest_v1_suffix(self):
        from boardroom import _supabase_count

        class Response:
            headers = {"Content-Range": "0-0/7"}
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False

        with patch.dict(os.environ, {
            "SUPABASE_URL": "https://example.supabase.co/rest/v1/rest/v1///",
            "SUPABASE_SERVICE_ROLE_KEY": "test-service-role-key",
        }):
            with patch("urllib.request.urlopen", return_value=Response()) as mocked:
                self.assertEqual(_supabase_count("client_orders", {}), 7)
        request = mocked.call_args.args[0]
        self.assertEqual(
            request.full_url,
            "https://example.supabase.co/rest/v1/client_orders?select=order_id",
        )

    def test_supabase_order_count_network_or_permission_error_returns_unknown(self):
        from boardroom import _supabase_count
        from urllib.error import HTTPError
        with patch.dict(os.environ, {
            "SUPABASE_URL": "https://example.supabase.co",
            "SUPABASE_SERVICE_ROLE_KEY": "test-service-role-key",
        }):
            with patch("urllib.request.urlopen", side_effect=TimeoutError("network timeout")):
                self.assertIsNone(_supabase_count("client_orders", {}))
            with patch("urllib.request.urlopen", side_effect=HTTPError(
                "https://example.supabase.co/rest/v1/client_orders", 403,
                "Forbidden", {}, None
            )):
                self.assertIsNone(_supabase_count("client_orders", {}))




    def test_supabase_order_totals_sums_exact_rows_and_uses_bounded_range(self):
        import json
        from boardroom import _supabase_order_totals

        class Response:
            headers = {"Content-Range": "0-1/2"}
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False
            def read(self, limit):
                return json.dumps([
                    {"order_id": "live-1", "amount_usd": "199.00"},
                    {"order_id": "live-2", "amount_usd": "499.00"},
                ]).encode()

        with patch.dict(os.environ, {
            "SUPABASE_URL": "https://project.supabase.co",
            "SUPABASE_SERVICE_ROLE_KEY": "test-service-role-key",
        }):
            with patch("urllib.request.urlopen", return_value=Response()) as mocked:
                result = _supabase_order_totals({
                    "payment_status": "eq.PAID",
                    "order_id": "not.like.SANDBOX-%",
                })
        self.assertEqual(result, {"count": 2, "amount_usd": Decimal("698.00")})
        request = mocked.call_args.args[0]
        from urllib.parse import parse_qs, urlparse
        self.assertEqual(parse_qs(urlparse(request.full_url).query)["order_id"], ["not.like.SANDBOX-%"])
        self.assertEqual(request.get_header("Range"), "0-999")

    def test_order_totals_fails_closed_when_supabase_result_is_truncated(self):
        import json
        from boardroom import _supabase_order_totals

        class Response:
            headers = {"Content-Range": "0-999/1001"}
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False
            def read(self, limit):
                return json.dumps([{"order_id": "live", "amount_usd": "199.00"}]).encode()

        with patch.dict(os.environ, {
            "SUPABASE_URL": "https://project.supabase.co",
            "SUPABASE_SERVICE_ROLE_KEY": "test-service-role-key",
        }):
            with patch("urllib.request.urlopen", return_value=Response()):
                self.assertIsNone(_supabase_order_totals({}))

    def test_audit_metrics_separate_verified_production_sandbox_and_waiting(self):
        from boardroom import _audit_os_supabase_metrics

        def totals(filters):
            if filters.get("order_id") == "like.SANDBOX-%":
                return {"count": 4, "amount_usd": Decimal("796.00")}
            if filters.get("payment_status") == "eq.WAITING":
                return {"count": 4, "amount_usd": Decimal("1696.00")}
            self.assertEqual(filters.get("payment_status"), "eq.PAID")
            self.assertEqual(filters.get("payment_verified_at"), "not.is.null")
            self.assertEqual(filters.get("provider_payment_id"), "not.is.null")
            self.assertEqual(filters.get("txid"), "not.is.null")
            self.assertEqual(filters.get("order_id"), "not.like.SANDBOX-%")
            return {"count": 0, "amount_usd": Decimal("0.00")}

        with patch("boardroom._supabase_order_totals", side_effect=totals), \
             patch("boardroom._supabase_count", return_value=0):
            result = _audit_os_supabase_metrics()
        self.assertTrue(result["connected"])
        self.assertEqual(result["production_paid_count"], 0)
        self.assertEqual(result["production_paid_amount"], "0.00")
        self.assertEqual(result["sandbox_order_count"], 4)
        self.assertEqual(result["sandbox_order_amount"], "796.00")
        self.assertEqual(result["waiting_order_count"], 4)
        self.assertEqual(result["waiting_order_amount"], "1696.00")


if __name__ == "__main__":
    unittest.main()
