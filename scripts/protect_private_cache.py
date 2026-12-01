from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
if str(REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(REPOSITORY_ROOT))

from fernet_encryption import encrypt_fernet_without_secret_prefixes


def _cipher() -> Fernet:
    key = os.getenv("PORTFOLIO_ENCRYPTION_KEY", "").strip()
    if not key:
        raise ValueError("PORTFOLIO_ENCRYPTION_KEY no está configurada.")
    try:
        return Fernet(key.encode("ascii"))
    except (UnicodeEncodeError, ValueError) as error:
        raise ValueError("PORTFOLIO_ENCRYPTION_KEY no es válida.") from error


def protect_cache(action: str, source: Path, destination: Path) -> None:
    content = source.read_bytes()
    cipher = _cipher()
    if action == "encrypt":
        json.loads(content)
        destination.write_bytes(
            encrypt_fernet_without_secret_prefixes(cipher, content)
        )
        return
    try:
        plaintext = cipher.decrypt(content)
    except InvalidToken as error:
        raise ValueError("No se pudo descifrar la caché privada.") from error
    json.loads(plaintext)
    destination.write_bytes(plaintext)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Cifra o descifra la caché privada del análisis."
    )
    parser.add_argument("action", choices=("encrypt", "decrypt"))
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    try:
        protect_cache(args.action, args.source, args.destination)
    except (OSError, ValueError, json.JSONDecodeError) as error:
        print(f"No se pudo proteger la caché privada: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
