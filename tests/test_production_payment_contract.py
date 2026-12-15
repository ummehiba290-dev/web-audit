"""Regression checks for the production checkout -> paid queue -> worker contract.

These checks do not contact Supabase, NOWPayments, Gmail, or Discord. They make
sure the checked-in application code and migrations continue to agree.
"""
from pathlib import Path
import re
import unittest


ROOT = Path(__file__).resolve().parents[1]


class ProductionPaymentContractTests(unittest.TestCase):
    def test_checkout_and_worker_use_the_canonical_client_orders_table(self):
        checkout = (ROOT / "api" / "crypto_checkout.py").read_text(encoding="utf-8")
        worker = (ROOT / "fulfillment" / "worker.py").read_text(encoding="utf-8")
        schema = (ROOT / "supabase" / "migrations" / "20261213_canonical_client_orders.sql").read_text(encoding="utf-8")

        self.assertIn('"client_orders"', checkout)
        # The worker intentionally accesses the table only through privileged,
        # atomic RPCs; it must not issue direct table writes or bypass row leases.
        self.assertIn('"claim_next_client_order"', worker)
        self.assertIn('"mark_client_order_delivered"', worker)
        self.assertIn("public.client_orders", schema)
        self.assertRegex(schema, r"create table if not exists public\.client_orders")
        self.assertIn("provider_invoice_id", schema)
        self.assertIn("target_url", schema)
        self.assertIn("delivery_message_id", schema)

    def test_ipn_rpc_contract_matches_canonical_sql_signature(self):
        checkout = (ROOT / "api" / "crypto_checkout.py").read_text(encoding="utf-8")
        schema = (ROOT / "supabase" / "migrations" / "20261213_canonical_client_orders.sql").read_text(encoding="utf-8")

        self.assertIn('"rpc/mark_client_order_paid"', checkout)
        self.assertIn('"p_order_id": order_id', checkout)
        self.assertIn('"p_payment_id": payment_id', checkout)
        self.assertIn('"p_txid": tx_id[:200]', checkout)
        self.assertRegex(
            schema,
            r"function public\.mark_client_order_paid\(\s*p_order_id text,\s*p_payment_id text,\s*p_txid text",
        )

    def test_production_claim_rpc_excludes_sandbox_orders_in_latest_repair(self):
        repair = (ROOT / "supabase" / "migrations" / "20261214100000_repair_fulfillment_rpc.sql").read_text(encoding="utf-8")
        worker = (ROOT / "fulfillment" / "worker.py").read_text(encoding="utf-8")

        self.assertRegex(repair, r"order_id\s+not\s+like\s+'SANDBOX-%'")
        self.assertIn("sandbox_order_blocked_by_production_worker", worker)

    def test_live_worker_runs_on_schedule_after_tests_and_secret_checks(self):
        workflow = (ROOT / ".github" / "workflows" / "fulfillment-worker.yml").read_text(encoding="utf-8")
        self.assertIn("process-paid-orders", workflow)
        self.assertIn("github.event_name == 'schedule'", workflow)
        self.assertIn("Run fulfillment unit tests", workflow)
        self.assertIn("Verify required secrets before polling queue", workflow)


if __name__ == "__main__":
    unittest.main()
