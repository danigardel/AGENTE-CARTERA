from __future__ import annotations

from cryptography.fernet import Fernet


FERNET_SECRET_SCANNER_PREFIXES = (
    "AKLT",
    "AKIA",
    "AIza",
    "ghp_",
    "gho_",
    "ghu_",
    "ghs_",
    "github_pat_",
    "sk-",
    "xox",
)


def contains_secret_scanner_prefix(token: bytes | str) -> bool:
    if isinstance(token, bytes):
        return any(
            prefix.encode("ascii") in token
            for prefix in FERNET_SECRET_SCANNER_PREFIXES
        )
    return any(prefix in token for prefix in FERNET_SECRET_SCANNER_PREFIXES)


def encrypt_fernet_without_secret_prefixes(
    fernet: Fernet,
    data: bytes,
    max_attempts: int = 32,
) -> bytes:
    if (
        not isinstance(max_attempts, int)
        or isinstance(max_attempts, bool)
        or max_attempts < 1
    ):
        raise ValueError("max_attempts debe ser un entero positivo.")

    for _ in range(max_attempts):
        token = fernet.encrypt(data)
        if not contains_secret_scanner_prefix(token):
            return token
    raise RuntimeError(
        "No se pudo generar un token Fernet sin patrones de escaneo "
        f"tras {max_attempts} intentos."
    )
