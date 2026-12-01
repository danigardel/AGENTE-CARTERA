from __future__ import annotations

import re

from cryptography.fernet import Fernet


_SECRET_SCANNER_PATTERNS = tuple(
    re.compile(pattern)
    for pattern in (
        r"AKLT[A-Za-z0-9]{16,}",
        r"AKIA[0-9A-Z]{16}",
        r"AIza[0-9A-Za-z_-]{35}",
        r"gh[pous]_[A-Za-z0-9]{36}",
        r"github_pat_[A-Za-z0-9_]{20,}",
        r"sk-(?:proj-)?[A-Za-z0-9_-]{20,}",
        r"xox[baprs]-[A-Za-z0-9-]{10,}",
    )
)


def contains_secret_scanner_pattern(token: str) -> bool:
    return any(pattern.search(token) for pattern in _SECRET_SCANNER_PATTERNS)


def encrypt_fernet_without_secret_prefixes(
    fernet: Fernet,
    data: bytes,
    max_attempts: int = 256,
) -> bytes:
    if (
        not isinstance(max_attempts, int)
        or isinstance(max_attempts, bool)
        or max_attempts < 1
    ):
        raise ValueError("max_attempts debe ser un entero positivo.")

    for _ in range(max_attempts):
        token = fernet.encrypt(data)
        if not contains_secret_scanner_pattern(token.decode("ascii")):
            return token
    raise RuntimeError(
        "No se pudo generar un token Fernet sin patrones de escaneo "
        f"tras {max_attempts} intentos."
    )
