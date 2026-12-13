import os
import hmac
import hashlib
import json
from http.server import BaseHTTPRequestHandler
import requests

IPN_SECRET = os.getenv("NOWPAYMENTS_IPN_SECRET")
SUPABASE_URL = os.getenv("SUPABASE_URL")
SUPABASE_KEY = os.getenv("SUPABASE_SERVICE_KEY")
DISCORD_WEBHOOK = os.getenv("DISCORD_WEBHOOK_URL")

def verify_hmac(data_bytes, signature):
    expected = hmac.new(
        IPN_SECRET.encode('utf-8'),
        data_bytes,
        hashlib.sha512
    ).hexdigest()
    return hmac.compare_digest(expected, signature)

class handler(BaseHTTPRequestHandler):
    def do_POST(self):
        length = int(self.headers.get('content-length', 0))
        body = self.rfile.read(length)
        sig = self.headers.get('x-nowpayments-sig', '')

        if not verify_hmac(body, sig):
            self.send_response(401)
            self.end_headers()
            self.wfile.write(b'{"error": "Invalid signature"}')
            return

        payload = json.loads(body.decode('utf-8'))
        payment_status = payload.get('payment_status')
        order_id = payload.get('order_id')
        actually_paid = float(payload.get('actually_paid', 0))
        pay_amount = float(payload.get('pay_amount', 0))
        txid = payload.get('payment_id', '')

        # Payment finished aur exact amount verify karna
        if payment_status == 'finished' and actually_paid >= pay_amount:
            # Supabase Order update to PAID
            headers = {
                "apikey": SUPABASE_KEY,
                "Authorization": f"Bearer {SUPABASE_KEY}",
                "Content-Type": "application/json"
            }
            update_data = {
                "payment_status": "PAID",
                "txid": txid,
                "delivery_status": "QUEUED"
            }
            requests.patch(
                f"{SUPABASE_URL}/rest/v1/client_orders?order_id=eq.{order_id}",
                headers=headers,
                json=update_data
            )

            # Discord Instant Boss Alert
            requests.post(DISCORD_WEBHOOK, json={
                "content": f"🔥 **BOSS CRYPTO RECEIVED!** 🔥\nOrder `{order_id}` paid `${actually_paid} USDT (BEP20)`!\nAuto-Fulfillment worker triggered!"
            })

        self.send_response(200)
        self.end_headers()
        self.wfile.write(b'{"status": "ok"}') 
