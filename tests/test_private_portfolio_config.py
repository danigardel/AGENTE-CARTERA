import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.export_private_portfolio_config import export_private_config
from scripts.protect_private_cache import protect_cache
from cryptography.fernet import Fernet


class PrivatePortfolioConfigTests(unittest.TestCase):
    def test_exports_portfolio_data_locally_without_external_calls(self):
        activity = [
            {
                "date": "2025-01-02",
                "action": "BUY",
                "ticker": "NVD.SG",
                "name": "Test Company",
                "asset_class": "STOCK",
                "currency": "EUR",
                "shares": 2,
                "price_eur": 10,
                "amount_eur": 20,
                "fee_eur": 0,
                "tax_eur": 0,
            }
        ]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            activity_path = root / "activity.json"
            output_path = root / "private.json"
            activity_path.write_text(json.dumps(activity), encoding="utf-8")

            count = export_private_config(activity_path, output_path)

            payload = json.loads(output_path.read_text(encoding="utf-8"))
        self.assertEqual(count, 1)
        self.assertEqual(payload["portfolio"][0]["ticker"], "NVD.SG")
        self.assertEqual(payload["activity"], activity)

    def test_rejects_empty_activity_without_creating_output(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            activity_path = root / "activity.json"
            output_path = root / "private.json"
            activity_path.write_text("[]", encoding="utf-8")

            with self.assertRaisesRegex(ValueError, "no contiene operaciones"):
                export_private_config(activity_path, output_path)

            self.assertFalse(output_path.exists())

    def test_analysis_cache_round_trips_only_as_ciphertext_in_storage(self):
        key = Fernet.generate_key()
        content = b'{"assessment":"synthetic private analysis"}'
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "cache.json"
            encrypted = root / "cache.json.enc"
            restored = root / "restored.json"
            source.write_bytes(content)
            with patch.dict(
                os.environ,
                {"PORTFOLIO_ENCRYPTION_KEY": key.decode("ascii")},
            ):
                protect_cache("encrypt", source, encrypted)
                encrypted_content = encrypted.read_bytes()
                protect_cache("decrypt", encrypted, restored)
                restored_content = restored.read_bytes()

        self.assertNotIn(b"synthetic private analysis", encrypted_content)
        self.assertEqual(restored_content, content)


if __name__ == "__main__":
    unittest.main()
