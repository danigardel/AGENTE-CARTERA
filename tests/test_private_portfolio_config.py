import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from fernet_encryption import (
    contains_secret_scanner_pattern,
    encrypt_fernet_without_secret_prefixes,
)
from scripts.export_private_portfolio_config import export_private_config
from scripts.protect_private_cache import protect_cache
from scripts.validate_public_portfolio import validate
from cryptography.fernet import Fernet


class PrivatePortfolioConfigTests(unittest.TestCase):
    def test_fernet_encryption_retries_scanner_prefix_collisions(self):
        fernet = Mock()
        fernet.encrypt.side_effect = [
            b"token-AKLT1234567890ABCDEF-collision",
            b"token-clean",
        ]

        encrypted = encrypt_fernet_without_secret_prefixes(fernet, b"private")

        self.assertEqual(encrypted, b"token-clean")
        self.assertEqual(fernet.encrypt.call_count, 2)
        fernet.encrypt.assert_called_with(b"private")

    def test_public_validator_rejects_scanner_pattern_in_private_token(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            html_path = root / "index.html"
            data_path = root / "market_data.json"
            html_path.write_text(
                '<section id="portfolio"></section>'
                '<section id="watchlist"></section>',
                encoding="utf-8",
            )
            data_path.write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "private_portfolio_encrypted": (
                            "token-AKLT1234567890ABCDEF-collision"
                        ),
                        "portfolio": {},
                        "charts": {"portfolio": []},
                    }
                ),
                encoding="utf-8",
            )

            with self.assertRaisesRegex(ValueError, "detector de secretos"):
                validate(html_path, data_path)

    def test_secret_scanner_patterns_require_key_shaped_tokens(self):
        key_shaped_tokens = (
            f"AKLT{'A' * 16}",
            f"AKIA{'A' * 16}",
            f"AIza{'a' * 35}",
            f"ghp_{'a' * 36}",
            f"gho_{'a' * 36}",
            f"ghu_{'a' * 36}",
            f"ghs_{'a' * 36}",
            f"github_pat_{'a' * 20}",
            f"sk-{'a' * 20}",
            f"sk-proj-{'a' * 20}",
            f"xoxb-{'a' * 10}",
        )
        for token in key_shaped_tokens:
            with self.subTest(token=token[:12]):
                self.assertTrue(contains_secret_scanner_pattern(token))

        for token in ("AKLT", "AKIA", "AIza", "ghp_", "github_pat_", "sk-abc", "xox"):
            with self.subTest(token=token):
                self.assertFalse(contains_secret_scanner_pattern(token))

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
