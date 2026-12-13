
import os
import json
import base64
import hashlib
from datetime import datetime, timezone
from typing import Optional, Union, Dict, Any
from cryptography.fernet import Fernet


class CryptoGuard:
    def __init__(self, key: Optional[Union[str, bytes]] = None):
        if not key:
            key = os.getenv("CRM_ENCRYPTION_KEY")

        if not key:
            raise RuntimeError("CRM_ENCRYPTION_KEY is required; refusing to create an unrecoverable encryption key.")
        if isinstance(key, str):
            key_bytes = key.strip().encode("utf-8")
        elif isinstance(key, bytes):
            key_bytes = key
        else:
            raise TypeError("CRM_ENCRYPTION_KEY must be a Fernet key string or bytes.")
        # Preserve a supplied Fernet key exactly. Derive a valid key for plain text.
        try:
            Fernet(key_bytes)
            self.key = key_bytes
        except (TypeError, ValueError):
            raw_key = key_bytes.strip()
            if not raw_key:
                raise ValueError("CRM_ENCRYPTION_KEY must not be empty.")
            self.key = base64.urlsafe_b64encode(hashlib.sha256(raw_key).digest())
        self.fernet = Fernet(self.key)

    @staticmethod
    def _empty_crm_state() -> dict:
        return {
            "leads": [],
            "metrics": {
                "total_leads_analyzed": 0,
                "proposals_sent": 0,
                "deals_locked": 0,
                "active_pipeline_value": 0
            }
        }

    def encrypt_crm_data(self, data: dict) -> bytes:
        json_bytes = json.dumps(data, indent=2).encode('utf-8')
        return self.fernet.encrypt(json_bytes)

    def decrypt_crm_data(self, encrypted_bytes: bytes) -> dict:
        decrypted = self.fernet.decrypt(encrypted_bytes)
        return json.loads(decrypted.decode('utf-8'))

    def save_crm_state(self, data: dict, filepath: str = "agency_memory.enc") -> str:
        encrypted = self.encrypt_crm_data(data)
        with open(filepath, "wb") as f:
            f.write(encrypted)
        return filepath

    def load_crm_state(self, filepath: str = "agency_memory.enc") -> dict:
        if not os.path.exists(filepath):
            return self._empty_crm_state()
        try:
            with open(filepath, "rb") as f:
                encrypted = f.read()
            return self.decrypt_crm_data(encrypted)
        except Exception as e:
            # Keep the old ciphertext recoverable if the key was rotated.
            stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
            quarantine_path = f"{filepath}.undecryptable-{stamp}.bak"
            try:
                os.replace(filepath, quarantine_path)
                print(f"[CRM RECOVERY] Ciphertext preserved at {quarantine_path}; starting a clean CRM state.")
            except OSError as move_error:
                raise RuntimeError("CRM decryption failed and ciphertext could not be safely quarantined.") from move_error
            return self._empty_crm_state()

    def export_public_metrics(
        self,
        crm_data: Optional[dict] = None,
        output_path: str = "public_metrics.json"
    ) -> Dict[str, Any]:
        if crm_data is None:
            crm_data = self.load_crm_state()

        raw_metrics = crm_data.get("metrics", {})
        leads = crm_data.get("leads", [])

        total_analyzed = raw_metrics.get("total_leads_analyzed", len(leads))
        proposals_sent = raw_metrics.get("proposals_sent", len([l for l in leads if l.get("pitched_at")]))
        deals_locked = raw_metrics.get("deals_locked", len([l for l in leads if l.get("status") in ("DEAL_ACCEPTED_AWAITING_PAYMENT", "CLOSED_WON")]))
        pipeline_val = raw_metrics.get("active_pipeline_value", sum(float(l.get("quoted_amount", 0) or 0) for l in leads if l.get("status") in ("DEAL_ACCEPTED_AWAITING_PAYMENT", "CLOSED_WON")))

        public_metrics = {
            "total_leads_analyzed": total_analyzed,
            "proposals_sent": proposals_sent,
            "deals_locked": deals_locked,
            "active_pipeline_value": pipeline_val,
            "leads_discovered_this_cycle": raw_metrics.get("leads_discovered_this_cycle", 0),
            "pending_prospects_for_review": raw_metrics.get("pending_prospects_for_review", 0),
            "emails_sent_this_cycle": raw_metrics.get("emails_sent_this_cycle", 0),
            "total_mails_sent": raw_metrics.get("total_mails_sent", 0),
            "cold_emails_sent_this_cycle": raw_metrics.get("cold_emails_sent_this_cycle", 0),
            "reply_emails_sent_this_cycle": raw_metrics.get("reply_emails_sent_this_cycle", 0),
            "inbound_replies_this_cycle": raw_metrics.get("inbound_replies_this_cycle", 0),
            "payment_action_required": raw_metrics.get("payment_action_required", 0),
            "bounces_this_cycle": raw_metrics.get("bounces_this_cycle", 0),
            "platform_opportunities_discovered_this_cycle": raw_metrics.get("platform_opportunities_discovered_this_cycle", 0),
            "platform_opportunities_total": raw_metrics.get("platform_opportunities_total", 0),
            "serpapi_searches_this_month": raw_metrics.get("serpapi_searches_this_month", 0),
            "serpapi_monthly_search_cap": raw_metrics.get("serpapi_monthly_search_cap", 250),
            "serpapi_app_search_cap": raw_metrics.get("serpapi_app_search_cap", 240),
            "agency_status": "AUDIT_ONLY" if os.getenv("AUDIT_MODE", "true").strip().lower() not in ("false", "0", "no", "production", "prod") else "PRODUCTION",
            "last_cycle_timestamp": datetime.now(timezone.utc).isoformat()
        }

        try:
            with open(output_path, "w", encoding="utf-8") as f:
                json.dump(public_metrics, f, indent=2)
        except Exception as e:
            print(f"[METRICS EXPORT ERROR] Could not write {output_path}: {e}")

        return public_metrics
