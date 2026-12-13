import os
import tempfile
import unittest

from cryptography.fernet import Fernet
from crypto_guard import CryptoGuard


class TestCRMEncryptionResilience(unittest.TestCase):
    def test_plain_text_secret_derives_a_valid_fernet_key(self):
        guard = CryptoGuard(key="ummehiba_secret_encryption_key32")
        Fernet(guard.key)
        payload = {"leads": [{"email": "test@example.com"}]}
        self.assertEqual(guard.decrypt_crm_data(guard.encrypt_crm_data(payload)), payload)

    def test_rotated_key_quarantines_ciphertext_and_returns_clean_state(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "agency_memory.enc")
            old_guard = CryptoGuard(key="old-encryption-secret")
            old_guard.save_crm_state({"leads": [{"email": "preserve@example.com"}]}, path)

            new_guard = CryptoGuard(key="new-encryption-secret")
            state = new_guard.load_crm_state(path)

            self.assertEqual(state["leads"], [])
            self.assertEqual(state["metrics"]["total_leads_analyzed"], 0)

            backups = [
                name for name in os.listdir(directory)
                if name.startswith("agency_memory.enc.undecryptable-") and name.endswith(".bak")
            ]
            self.assertGreaterEqual(len(backups), 1)
            backup_path = os.path.join(directory, backups[0])
            self.assertTrue(os.path.isfile(backup_path))
            with open(backup_path, "rb") as handle:
                self.assertGreater(len(handle.read()), 0)

            # The recovered clean state must support normal persistence.
            new_guard.save_crm_state(state, path)
            self.assertTrue(os.path.isfile(path))
            self.assertEqual(new_guard.load_crm_state(path), state)


if __name__ == "__main__":
    unittest.main()
