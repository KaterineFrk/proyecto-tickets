"""Hash de contraseñas, tokens y credenciales de integración.

- Contraseñas: Argon2 (argon2-cffi).
- Tokens de sesión y secretos de integración: SHA-256. Son valores aleatorios de alta
  entropía, así que no necesitan un hash lento.
"""

import hashlib
import secrets
from dataclasses import dataclass

from argon2 import PasswordHasher

_password_hasher = PasswordHasher()


def hash_password(password: str) -> str:
    return _password_hasher.hash(password)


def sha256_hex(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def generate_password() -> str:
    return secrets.token_urlsafe(16)


@dataclass(frozen=True)
class GeneratedCredential:
    key_prefix: str  # no secreto; se guarda tal cual
    secret_hash: str  # SHA-256 del secreto; se guarda
    full_value: str  # "<prefijo>_<secreto>"; se muestra una sola vez y no se guarda


def generate_credential() -> GeneratedCredential:
    # El prefijo es hexadecimal (sin "_"), así "<prefijo>_<secreto>" se separa
    # sin ambigüedad en el primer "_" aunque el secreto contenga "_".
    key_prefix = secrets.token_hex(6)
    secret = secrets.token_urlsafe(32)
    return GeneratedCredential(
        key_prefix=key_prefix,
        secret_hash=sha256_hex(secret),
        full_value=f"{key_prefix}_{secret}",
    )
