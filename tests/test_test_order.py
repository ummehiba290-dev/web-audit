"""Isolated synthetic paid-order smoke test. Never contacts a payment, DB, or email provider."""
import unittest
from unittest.mock import patch
from fulfillment.worker import deliver_order


class SyntheticTestOrder(unittest.TestCase):
    @patch.dict("os.environ", {}, clear=True)
    def test_paid_order_audit_bundle_and_delivery_receipt_are_wired(self):
        order = {
            "id": "TEST-ORDER-0001",
            "client_email": "test-recipient@example.invalid",
            "target_url": "https://example.com/",
            "package_type": "CORE_AUDIT_FIX",
            "amount_usd": "199.00",
            "payment_status": "PAID_VERIFIED",
        }
        report = {
            "url": order["target_url"],
            "performance_score": 83,
            "seo_score": 91,
            "source": "synthetic test fixture",
        }
        bundle = {"zip_path": "/tmp/synthetic-test-order.zip", "assets_optimized": 1}
        with patch("fulfillment.worker.pagespeed_scan", return_value=report) as scan, \
             patch("fulfillment.worker.build_optimization_zip", return_value=bundle) as build, \
             patch("fulfillment.worker.send_delivery_email", return_value="<test-order@local>") as send:
            result = deliver_order(order, "/tmp")
        scan.assert_called_once_with(order["target_url"], None)
        build.assert_called_once_with(order["target_url"], report, "/tmp/TEST-ORDER-0001.zip", order["package_type"])
        send.assert_called_once_with(order["client_email"], order["target_url"], report, bundle["zip_path"])
        self.assertEqual(result["report"], report)
        self.assertEqual(result["bundle"], bundle)
        self.assertEqual(result["message_id"], "<test-order@local>")


if __name__ == "__main__":
    unittest.main()
