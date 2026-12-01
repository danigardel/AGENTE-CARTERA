from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
if str(REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(REPOSITORY_ROOT))

from fernet_encryption import contains_secret_scanner_pattern


PRIVATE_KEY_PARTS = (
    "amount",
    "cost",
    "investment",
    "lot",
    "profit",
    "pnl",
    "quantity",
    "share",
    "transaction",
)
PRIVATE_EXACT_KEYS = {"shares", "quantity", "portfolio_activity", "price", "value"}


def _assert_public_tree(value: Any) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            normalized = str(key).casefold()
            if (
                normalized in PRIVATE_EXACT_KEYS
                or normalized.endswith("_eur")
                or normalized.endswith("_value")
                or normalized.endswith("_price")
                or any(part in normalized for part in PRIVATE_KEY_PARTS)
            ):
                raise ValueError("El JSON público contiene un campo privado.")
            _assert_public_tree(item)
    elif isinstance(value, list):
        for item in value:
            _assert_public_tree(item)


def validate(html_path: Path, data_path: Path) -> None:
    document = html_path.read_text(encoding="utf-8")
    section_start = document.find('<section id="portfolio"')
    if section_start < 0:
        raise ValueError("No se encontró la sección pública de cartera.")
    section_end = document.find('<section id="watchlist"', section_start)
    if section_end < 0:
        raise ValueError("No se encontró el final de la sección pública de cartera.")
    public_section = document[section_start:section_end]
    if "€" in public_section or re.search(
        r"\b\d+(?:[.,]\d+)?\s*(?:EUR|euros?)\b",
        public_section,
        re.IGNORECASE,
    ):
        raise ValueError("La sección pública de cartera contiene importes.")

    data = json.loads(data_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("schema_version") != 1:
        raise ValueError("El JSON público no tiene un esquema compatible.")
    if "portfolio_activity" in data:
        raise ValueError("El JSON público contiene el historial de movimientos.")
    encrypted_snapshot = data.get("private_portfolio_encrypted")
    if not isinstance(encrypted_snapshot, str):
        raise ValueError("Falta la instantánea privada cifrada.")
    if contains_secret_scanner_pattern(encrypted_snapshot):
        raise ValueError(
            "La instantánea privada cifrada contiene un patrón de detector "
            "de secretos."
        )
    _assert_public_tree(data.get("portfolio"))
    _assert_public_tree(data.get("charts", {}).get("portfolio", []))


if __name__ == "__main__":
    try:
        validate(Path(sys.argv[1]), Path(sys.argv[2]))
    except (IndexError, OSError, json.JSONDecodeError, ValueError) as error:
        print(f"Validación de privacidad fallida: {error}", file=sys.stderr)
        raise SystemExit(1)
