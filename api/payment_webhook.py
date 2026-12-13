"""Deprecated legacy webhook route. All payment IPNs must use /api/crypto_checkout.

This endpoint intentionally refuses requests so the former raw-body HMAC handler
cannot bypass canonical signature validation, provider API verification, or the
client_orders state machine.
"""
from http.server import BaseHTTPRequestHandler


class handler(BaseHTTPRequestHandler):
    def do_POST(self):
        self.send_response(410)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(b'{"ok":false,"error":"Webhook endpoint retired; configure /api/crypto_checkout."}')

    def log_message(self, format, *args):
        return
