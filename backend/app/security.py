"""Hash de contraseñas, tokens y credenciales de integración.

- Contraseñas: Argon2 (argon2-cffi).
- Tokens de sesión y secretos de integración: SHA-256. Son valores aleatorios de alta
  entropía, así que no necesitan un hash lento.
"""

import hashlib
import re
import secrets
from dataclasses import dataclass

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

_password_hasher = PasswordHasher()

# Forma de una credencial de integración: 12 hex + "_" + secreto token_urlsafe(32).
CREDENTIAL_TOKEN_RE = re.compile(r"^[0-9a-f]{12}_[A-Za-z0-9_-]{20,}$")


def hash_password(password: str) -> str:
    return _password_hasher.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    """Verifica con Argon2. Nunca lanza excepción: un hash inválido cuenta como fallo."""
    try:
        return _password_hasher.verify(password_hash, password)
    except (VerificationError, InvalidHashError):
        return False


def password_needs_rehash(password_hash: str) -> bool:
    return _password_hasher.check_needs_rehash(password_hash)


def sha256_hex(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def generate_password() -> str:
    return secrets.token_urlsafe(16)


def generate_session_token() -> str:
    """Token de sesión opaco. Se regenera en el caso (≈1 en mil millones) de que
    tenga forma de credencial de integración, para que los dos tipos nunca se confundan."""
    while True:
        token = secrets.token_urlsafe(32)
        if not CREDENTIAL_TOKEN_RE.match(token):
            return token


# Hashes ficticios: se verifican cuando el usuario o la credencial no existen, para que
# el tiempo de respuesta sea parecido exista o no (sin enumeración).
DUMMY_PASSWORD_HASH = hash_password(secrets.token_urlsafe(16))
DUMMY_SECRET_HASH = sha256_hex(secrets.token_urlsafe(32))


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
