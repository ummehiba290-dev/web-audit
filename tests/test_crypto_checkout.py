import hashlib
import hmac
import unittest
from decimal import Decimal
from unittest.mock import patch

from api.crypto_checkout import _build_invoice_payload, _cors_headers, _is_usdtbsc_wallet_configuration_error, _verify_turnstile, _process_ipn

from crypto_checkout import (
    PAYMENT_CURRENCY,
    canonical_ipn_body,
    normalize_email,
    normalize_target_url,
    package_price,
    validate_finished_payment,
    verify_ipn_signature,
)


class TestCryptoCheckout(unittest.TestCase):
    def test_currency_is_exact_usdt_on_bep20(self):
        self.assertEqual(PAYMENT_CURRENCY, "usdtbsc")

    def test_hosted_invoice_payload_locks_usdtbsc_for_both_fixed_packages(self):
        for amount in ("199.00", "499.00"):
            payload = _build_invoice_payload(
                amount, "order-123", "https://merchant.example/ipn", "Test order"
            )
            self.assertEqual(payload["price_amount"], int(float(amount)))
            self.assertEqual(payload["price_currency"], "usd")
            self.assertEqual(payload["pay_currency"], "usdtbsc")
            self.assertIs(payload["is_fee_paid_by_user"], True)
            self.assertEqual(payload["ipn_callback_url"], "https://merchant.example/ipn")

    def test_usdtbsc_wallet_configuration_error_is_recognized(self):
        self.assertTrue(_is_usdtbsc_wallet_configuration_error(
            "USDTBSC payout wallet is not configured for this merchant"
        ))
        self.assertFalse(_is_usdtbsc_wallet_configuration_error(
            "Invalid email address"
        ))

    def test_signature_verification_uses_recursive_sorted_json_and_sha512(self):
        payload = {"z": 2, "nested": {"b": True, "a": "x"}, "a": 1}
        secret = "test-only-secret"
        signature = hmac.new(secret.encode(), canonical_ipn_body(payload), hashlib.sha512).hexdigest()
        self.assertTrue(verify_ipn_signature(payload, signature, secret))
        self.assertFalse(verify_ipn_signature(payload, signature, "wrong-secret"))
        self.assertFalse(verify_ipn_signature(payload, "00", secret))

    def test_public_target_url_validation(self):
        self.assertEqual(normalize_target_url("example.com"), "https://example.com")
        self.assertEqual(normalize_target_url("https://www.example.com/path"), "https://www.example.com/path")
        for value in ("http://localhost", "http://127.0.0.1", "http://[::1]", "file:///etc/passwd", "https://user:pass@example.com"):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    normalize_target_url(value)

    def test_email_and_fixed_package_allowlist(self):
        self.assertEqual(normalize_email(" Client@Example.com "), "client@example.com")
        self.assertEqual(package_price("CORE_AUDIT_FIX"), Decimal("199.00"))
        self.assertEqual(package_price("GROWTH_SUITE"), Decimal("499.00"))
        self.assertEqual(package_price("CUSTOM_ENTERPRISE", "1250.00"), Decimal("1250.00"))
        self.assertEqual(package_price("CUSTOM_ENTERPRISE", "7500.00"), Decimal("7500.00"))
        for amount in ("999.99", "100000000.00", "nan", "1000.001"):
            with self.subTest(custom_amount=amount):
                with self.assertRaises(ValueError):
                    package_price("CUSTOM_ENTERPRISE", amount)
        for bad in ("", "custom", "$1200", "bad@@example.com"):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    package_price(bad) if bad != "bad@@example.com" else normalize_email(bad)

    def test_only_finished_matching_usdtbsc_payment_is_accepted(self):
        order = {"id": "123e4567-e89b-12d3-a456-426614174000", "amount_usd": "199.00"}
        payment = {
            "payment_id": "12345",
            "payment_status": "finished",
            "order_id": order["id"],
            "pay_currency": "usdtbsc",
            "price_currency": "usd",
            "price_amount": "199.00",
            "pay_amount": "199.25",
            "actually_paid": "199.25",
        }
        self.assertEqual(validate_finished_payment(order, payment), (True, "verified_finished_payment"))
        payment["pay_currency"] = "usdttrc20"
        self.assertEqual(validate_finished_payment(order, payment)[1], "wrong_asset_or_network")

    def test_underpaid_or_unconfirmed_payment_never_passes(self):
        order = {"id": "123e4567-e89b-12d3-a456-426614174000", "amount_usd": "499.00"}
        payment = {
            "payment_id": "12345", "payment_status": "confirming",
            "order_id": order["id"], "pay_currency": "usdtbsc",
            "price_currency": "usd", "price_amount": "499.00",
            "pay_amount": "499", "actually_paid": "499",
        }
        self.assertEqual(validate_finished_payment(order, payment)[1], "payment_not_finished")
        payment["payment_status"] = "finished"
        payment["actually_paid"] = "498.99"
        self.assertEqual(validate_finished_payment(order, payment)[1], "underpaid")

    def test_order_and_price_must_match(self):
        order = {"id": "123e4567-e89b-12d3-a456-426614174000", "amount_usd": "199.00"}
        payment = {
            "payment_id": "12345", "payment_status": "finished",
            "order_id": order["id"], "pay_currency": "usdtbsc",
            "price_currency": "usd", "price_amount": "499.00",
            "pay_amount": "499", "actually_paid": "499",
        }
        self.assertEqual(validate_finished_payment(order, payment)[1], "price_amount_mismatch")
        payment["price_amount"] = "199.00"
        payment["order_id"] = "different"
        self.assertEqual(validate_finished_payment(order, payment)[1], "order_id_mismatch")


    def test_finished_signed_ipn_marks_paid_through_canonical_rpc(self):
        order_id = "123e4567-e89b-12d3-a456-426614174000"
        verified = {
            "payment_id": "12345", "invoice_id": "987654321",
            "payment_status": "finished",
            "order_id": order_id,
            "pay_currency": "usdtbsc",
            "price_currency": "usd",
            "price_amount": "199.00",
            "pay_amount": "199.00",
            "actually_paid": "199.00",
            "payin_hash": "0x" + "a" * 64,
        }
        calls = []

        def fake_supabase(method, resource, payload=None, query=""):
            calls.append((method, resource, payload, query))
            if method == "GET":
                return [{
                    "order_id": order_id, "amount_usd": "199.00",
                    "package_type": "CORE_AUDIT_FIX", "pay_currency": "usdtbsc",
                    "payment_status": "WAITING", "provider_payment_id": None, "provider_invoice_id": "987654321",
                }]
            if resource == "rpc/mark_client_order_paid":
                return {"ok": True, "already_processed": False, "order_id": order_id}
            raise AssertionError("Unexpected Supabase request")

        with patch.dict("os.environ", {
            "NOWPAYMENTS_IPN_KEY": "test-ipn-key-alias",
            "NOWPAYMENTS_IPN_SECRET": "",
            "NOWPAYMENTS_API_KEY": "test-nowpayments-key",
        }), patch("api.crypto_checkout.verify_ipn_signature", return_value=True) as signature_check, \
             patch("api.crypto_checkout._request_json", return_value=verified), \
             patch("api.crypto_checkout._supabase", side_effect=fake_supabase), \
             patch("api.crypto_checkout._send_verified_payment_alert") as alert:
            result = _process_ipn({"payment_id": "12345"}, "valid-signature")

        self.assertEqual(result, {"ok": True, "status": "PAID_VERIFIED", "order_id": order_id})
        signature_check.assert_called_once_with({"payment_id": "12345"}, "valid-signature", "test-ipn-key-alias")
        rpc = [call for call in calls if call[1] == "rpc/mark_client_order_paid"]
        self.assertEqual(len(rpc), 1)
        self.assertEqual(rpc[0][2], {
            "p_order_id": order_id, "p_payment_id": "12345",
            "p_txid": "0x" + "a" * 64,
        })
        alert.assert_called_once()

    def test_signed_invoice_id_only_ipn_resolves_payment_before_paid_transition(self):
        order_id = "123e4567-e89b-12d3-a456-426614174000"
        invoice_id = "987654321"
        payment_id = "12345"
        invoice = {"id": invoice_id, "payment_id": payment_id, "order_id": order_id}
        verified = {
            "payment_id": payment_id, "invoice_id": invoice_id,
            "payment_status": "finished", "order_id": order_id,
            "pay_currency": "usdtbsc", "price_currency": "usd",
            "price_amount": "99.00", "pay_amount": "99.00",
            "actually_paid": "99.00", "payin_hash": "0x" + "d" * 64,
        }
        calls = []
        def fake_request(url, headers=None, **kwargs):
            calls.append(url)
            return invoice if "/invoice/" in url else verified
        def fake_supabase(method, resource, payload=None, query=""):
            if method == "GET":
                return [{
                    "order_id": order_id, "amount_usd": "99.00",
                    "package_type": "TURNKEY_SPEED_BUNDLE", "pay_currency": "usdtbsc",
                    "payment_status": "WAITING", "provider_payment_id": None,
                    "provider_invoice_id": invoice_id,
                }]
            if resource == "rpc/mark_client_order_paid":
                return {"ok": True, "already_processed": False, "order_id": order_id}
            raise AssertionError("Unexpected Supabase request")
        with patch.dict("os.environ", {
            "NOWPAYMENTS_IPN_SECRET": "invoice-test-secret",
            "NOWPAYMENTS_API_KEY": "test-nowpayments-key",
        }), patch("api.crypto_checkout.verify_ipn_signature", return_value=True), \
             patch("api.crypto_checkout._request_json", side_effect=fake_request), \
             patch("api.crypto_checkout._supabase", side_effect=fake_supabase), \
             patch("api.crypto_checkout._send_verified_payment_alert") as alert:
            result = _process_ipn({"invoice_id": invoice_id}, "valid-signature")
        self.assertEqual(result["status"], "PAID_VERIFIED")
        self.assertTrue(any("/v1/invoice/" + invoice_id in url for url in calls))
        self.assertTrue(any("/v1/payment/" + payment_id in url for url in calls))
        alert.assert_called_once()

    def test_invoice_and_payment_ids_must_match_provider_invoice_snapshot(self):
        invoice_id = "987654321"
        with patch.dict("os.environ", {
            "NOWPAYMENTS_IPN_SECRET": "invoice-test-secret",
            "NOWPAYMENTS_API_KEY": "test-nowpayments-key",
        }), patch("api.crypto_checkout.verify_ipn_signature", return_value=True), \
             patch("api.crypto_checkout._request_json", return_value={"id": invoice_id, "payment_id": "99999"}), \
             patch("api.crypto_checkout._supabase") as supabase, \
             patch("api.crypto_checkout._send_verified_payment_alert") as alert:
            with self.assertRaisesRegex(ValueError, "invoice/payment reference mismatch"):
                _process_ipn({"invoice_id": invoice_id, "payment_id": "12345"}, "valid-signature")
        supabase.assert_not_called()
        alert.assert_not_called()

    def test_payment_must_match_stored_provider_invoice_id(self):
        order_id = "123e4567-e89b-12d3-a456-426614174000"
        payment_id = "12345"
        invoice_id = "987654321"
        verified = {
            "payment_id": payment_id, "invoice_id": "111111111",
            "payment_status": "finished", "order_id": order_id,
            "pay_currency": "usdtbsc", "price_currency": "usd",
            "price_amount": "99.00", "pay_amount": "99.00",
            "actually_paid": "99.00", "payin_hash": "0x" + "d" * 64,
        }
        def fake_supabase(method, resource, payload=None, query=""):
            if method == "GET":
                return [{
                    "order_id": order_id, "amount_usd": "99.00",
                    "package_type": "TURNKEY_SPEED_BUNDLE", "pay_currency": "usdtbsc",
                    "payment_status": "WAITING", "provider_payment_id": None,
                    "provider_invoice_id": invoice_id,
                }]
            raise AssertionError("Paid transition must not run for invoice mismatch")
        with patch.dict("os.environ", {
            "NOWPAYMENTS_IPN_SECRET": "invoice-test-secret",
            "NOWPAYMENTS_API_KEY": "test-nowpayments-key",
        }), patch("api.crypto_checkout.verify_ipn_signature", return_value=True), \
             patch("api.crypto_checkout._request_json", return_value=verified), \
             patch("api.crypto_checkout._supabase", side_effect=fake_supabase), \
             patch("api.crypto_checkout._send_verified_payment_alert") as alert:
            with self.assertRaisesRegex(ValueError, "stored order invoice"):
                _process_ipn({"payment_id": payment_id}, "valid-signature")
        alert.assert_not_called()

    def test_invalid_paid_transition_rpc_response_never_sends_alert(self):
        order_id = "123e4567-e89b-12d3-a456-426614174000"
        invoice_id = "987654321"
        payment_id = "12345"
        invoice = {"id": invoice_id, "payment_id": payment_id, "order_id": order_id}
        verified = {
            "payment_id": payment_id, "invoice_id": invoice_id,
            "payment_status": "finished", "order_id": order_id,
            "pay_currency": "usdtbsc", "price_currency": "usd",
            "price_amount": "99.00", "pay_amount": "99.00",
            "actually_paid": "99.00", "payin_hash": "0x" + "e" * 64,
        }
        def fake_request(url, headers=None, **kwargs):
            return invoice if "/invoice/" in url else verified
        def fake_supabase(method, resource, payload=None, query=""):
            if method == "GET":
                return [{
                    "order_id": order_id, "amount_usd": "99.00",
                    "package_type": "TURNKEY_SPEED_BUNDLE", "pay_currency": "usdtbsc",
                    "payment_status": "WAITING", "provider_payment_id": None,
                    "provider_invoice_id": invoice_id,
                }]
            if resource == "rpc/mark_client_order_paid":
                return []
            raise AssertionError("Unexpected Supabase request")
        with patch.dict("os.environ", {
            "NOWPAYMENTS_IPN_SECRET": "invoice-test-secret",
            "NOWPAYMENTS_API_KEY": "test-nowpayments-key",
        }), patch("api.crypto_checkout.verify_ipn_signature", return_value=True), \
             patch("api.crypto_checkout._request_json", side_effect=fake_request), \
             patch("api.crypto_checkout._supabase", side_effect=fake_supabase), \
             patch("api.crypto_checkout._send_verified_payment_alert") as alert:
            with self.assertRaisesRegex(RuntimeError, "invalid database result"):
                _process_ipn({"invoice_id": invoice_id}, "valid-signature")
        alert.assert_not_called()

    def test_invoice_id_without_resolved_payment_stays_pending(self):
        invoice_id = "987654321"
        with patch.dict("os.environ", {
            "NOWPAYMENTS_IPN_SECRET": "invoice-test-secret",
            "NOWPAYMENTS_API_KEY": "test-nowpayments-key",
        }), patch("api.crypto_checkout.verify_ipn_signature", return_value=True), \
             patch("api.crypto_checkout._request_json", return_value={"id": invoice_id}), \
             patch("api.crypto_checkout._supabase") as supabase, \
             patch("api.crypto_checkout._send_verified_payment_alert") as alert:
            result = _process_ipn({"invoice_id": invoice_id}, "valid-signature")
        self.assertEqual(result, {"ok": True, "status": "PENDING", "invoice_id": invoice_id})
        supabase.assert_not_called()
        alert.assert_not_called()

    def test_provider_payment_id_must_match_signed_ipn_reference(self):
        order_id = "123e4567-e89b-12d3-a456-426614174000"
        verified = {
            "payment_id": "99999",
            "payment_status": "finished",
            "order_id": order_id,
            "pay_currency": "usdtbsc",
            "price_currency": "usd",
            "price_amount": "199.00",
            "pay_amount": "199.00",
            "actually_paid": "199.00",
            "payin_hash": "0x" + "c" * 64,
        }
        with patch.dict("os.environ", {
            "NOWPAYMENTS_IPN_SECRET": "test-ipn-secret",
            "NOWPAYMENTS_API_KEY": "test-nowpayments-key",
        }), patch("api.crypto_checkout.verify_ipn_signature", return_value=True), \
             patch("api.crypto_checkout._request_json", return_value=verified), \
             patch("api.crypto_checkout._supabase") as supabase, \
             patch("api.crypto_checkout._send_verified_payment_alert") as alert:
            with self.assertRaisesRegex(ValueError, "payment reference mismatch"):
                _process_ipn({"payment_id": "12345"}, "valid-signature")
        supabase.assert_not_called()
        alert.assert_not_called()


    def test_confirmed_ipn_is_not_marked_paid_until_provider_status_is_finished(self):
        order_id = "123e4567-e89b-12d3-a456-426614174000"
        verified = {
            "payment_id": "12345", "invoice_id": "987654321", "payment_status": "confirmed",
            "order_id": order_id, "pay_currency": "usdtbsc",
            "price_currency": "usd", "price_amount": "199.00",
            "pay_amount": "199.00", "actually_paid": "199.00",
            "payin_hash": "0x" + "b" * 64,
        }
        calls = []

        def fake_supabase(method, resource, payload=None, query=""):
            calls.append((method, resource, payload, query))
            if method == "GET":
                return [{
                    "order_id": order_id, "amount_usd": "199.00",
                    "package_type": "CORE_AUDIT_FIX", "pay_currency": "usdtbsc",
                    "payment_status": "WAITING", "provider_payment_id": None, "provider_invoice_id": "987654321",
                }]
            raise AssertionError("Confirmed payment must not invoke a paid RPC")

        with patch.dict("os.environ", {
            "NOWPAYMENTS_IPN_SECRET": "test-ipn-secret",
            "NOWPAYMENTS_API_KEY": "test-nowpayments-key",
        }), patch("api.crypto_checkout.verify_ipn_signature", return_value=True), \
             patch("api.crypto_checkout._request_json", return_value=verified), \
             patch("api.crypto_checkout._supabase", side_effect=fake_supabase), \
             patch("api.crypto_checkout._send_verified_payment_alert") as alert:
            result = _process_ipn({"payment_id": "12345"}, "valid-signature")

        self.assertEqual(result, {"ok": True, "status": "PENDING"})
        self.assertFalse(any(call[1] == "rpc/mark_client_order_paid" for call in calls))
        alert.assert_not_called()

    def test_turnstile_missing_secret_only_bypasses_explicit_nonproduction_test_mode(self):
        with patch.dict("os.environ", {
            "TURNSTILE_SECRET_KEY": "",
            "CHECKOUT_TEST_MODE": "true",
            "VERCEL_ENV": "preview",
            "ENABLE_LIVE_CHECKOUT": "false",
        }, clear=False):
            self.assertTrue(_verify_turnstile(""))
        with patch.dict("os.environ", {
            "TURNSTILE_SECRET_KEY": "",
            "CHECKOUT_TEST_MODE": "true",
            "VERCEL_ENV": "production",
            "ENABLE_LIVE_CHECKOUT": "false",
        }, clear=False):
            self.assertFalse(_verify_turnstile(""))
        with patch.dict("os.environ", {
            "TURNSTILE_SECRET_KEY": "",
            "CHECKOUT_TEST_MODE": "false",
            "VERCEL_ENV": "preview",
            "ENABLE_LIVE_CHECKOUT": "false",
        }, clear=False):
            self.assertFalse(_verify_turnstile(""))
        with patch.dict("os.environ", {
            "TURNSTILE_SECRET_KEY": "",
            "CHECKOUT_TEST_MODE": "true",
            "VERCEL_ENV": "preview",
            "ENABLE_LIVE_CHECKOUT": "true",
        }, clear=False):
            self.assertFalse(_verify_turnstile(""))

    def test_cors_headers_allow_configured_github_pages_origin(self):
        class FakeHandler:
            headers = {"Origin": "https://ummehiba290-dev.github.io"}
            def __init__(self):
                self.sent = {}
            def send_header(self, key, value):
                self.sent[key] = value
        handler = FakeHandler()
        with patch.dict("os.environ", {"CHECKOUT_ALLOWED_ORIGIN": "https://ummehiba290-dev.github.io"}, clear=False):
            _cors_headers(handler)
        self.assertEqual(handler.sent["Access-Control-Allow-Origin"], "https://ummehiba290-dev.github.io")
        self.assertEqual(handler.sent["Access-Control-Allow-Methods"], "GET, POST, OPTIONS, PUT, DELETE")
        self.assertIn("X-Turnstile-Token", handler.sent["Access-Control-Allow-Headers"])
        self.assertIn("Authorization", handler.sent["Access-Control-Allow-Headers"])

    def test_cors_headers_do_not_allow_untrusted_or_server_origins(self):
        class FakeHandler:
            headers = {"Origin": "https://untrusted.example"}
            def __init__(self):
                self.sent = {}
            def send_header(self, key, value):
                self.sent[key] = value
        handler = FakeHandler()
        with patch.dict("os.environ", {"CHECKOUT_ALLOWED_ORIGIN": "https://ummehiba290-dev.github.io"}, clear=False):
            _cors_headers(handler)
        self.assertNotIn("Access-Control-Allow-Origin", handler.sent)

    def test_configured_turnstile_secret_requires_a_token(self):
        with patch.dict("os.environ", {
            "TURNSTILE_SECRET_KEY": "configured-secret",
            "CHECKOUT_TEST_MODE": "true",
            "VERCEL_ENV": "preview",
            "ENABLE_LIVE_CHECKOUT": "false",
        }, clear=False):
            self.assertFalse(_verify_turnstile(""))



    def test_invalid_ipn_signature_uses_unauthorized_exception(self):
        from api.crypto_checkout import _process_ipn, InvalidIPNSignature
        with patch.dict("os.environ", {"NOWPAYMENTS_IPN_SECRET": "secret", "NOWPAYMENTS_IPN_KEY": ""}, clear=False):
            with self.assertRaises(InvalidIPNSignature):
                _process_ipn({"payment_id": "12345"}, "tampered-signature")

    def test_invalid_evm_txid_is_rejected_before_paid_transition(self):
        order_id = "123e4567-e89b-12d3-a456-426614174000"
        verified = {"payment_id":"12345","invoice_id":"987654321","payment_status":"finished","order_id":order_id,
                    "pay_currency":"usdtbsc","price_currency":"usd","price_amount":"199.00",
                    "pay_amount":"199.00","actually_paid":"199.00","payin_hash":"not-an-evm-hash"}
        def fake_supabase(method, resource, payload=None, query=""):
            if method == "GET":
                return [{"order_id":order_id,"amount_usd":"199.00","package_type":"CORE_AUDIT_FIX",
                         "pay_currency":"usdtbsc","payment_status":"WAITING","provider_payment_id":None,"provider_invoice_id":"987654321"}]
            raise AssertionError("Paid RPC must not run for an invalid TxID")
        with patch.dict("os.environ", {"NOWPAYMENTS_IPN_SECRET":"test-secret","NOWPAYMENTS_API_KEY":"test-api-key"}), \
             patch("api.crypto_checkout.verify_ipn_signature", return_value=True), \
             patch("api.crypto_checkout._request_json", return_value=verified), \
             patch("api.crypto_checkout._supabase", side_effect=fake_supabase), \
             patch("api.crypto_checkout._send_verified_payment_alert") as alert:
            with self.assertRaisesRegex(ValueError, "valid EVM transaction hash"):
                _process_ipn({"payment_id":"12345"}, "valid-signature")
        alert.assert_not_called()

    def test_duplicate_ipn_returns_already_processed_without_second_alert(self):
        order_id = "123e4567-e89b-12d3-a456-426614174000"
        verified = {"payment_id":"12345","invoice_id":"987654321","payment_status":"finished","order_id":order_id,
                    "pay_currency":"usdtbsc","price_currency":"usd","price_amount":"199.00",
                    "pay_amount":"199.00","actually_paid":"199.00","payin_hash":"0x"+"d"*64}
        def fake_supabase(method, resource, payload=None, query=""):
            if method == "GET":
                return [{"order_id":order_id,"amount_usd":"199.00","package_type":"CORE_AUDIT_FIX",
                         "pay_currency":"usdtbsc","payment_status":"PAID","provider_payment_id":"12345","provider_invoice_id":"987654321"}]
            if resource == "rpc/mark_client_order_paid":
                return {"ok":True,"already_processed":True,"order_id":order_id}
            raise AssertionError("Unexpected Supabase request")
        with patch.dict("os.environ", {"NOWPAYMENTS_IPN_SECRET":"test-secret","NOWPAYMENTS_API_KEY":"test-api-key"}), \
             patch("api.crypto_checkout.verify_ipn_signature", return_value=True), \
             patch("api.crypto_checkout._request_json", return_value=verified), \
             patch("api.crypto_checkout._supabase", side_effect=fake_supabase), \
             patch("api.crypto_checkout._send_verified_payment_alert") as alert:
            result = _process_ipn({"payment_id":"12345"}, "valid-signature")
        self.assertEqual(result["status"], "already_processed")
        alert.assert_not_called()


if __name__ == "__main__":
    unittest.main()
