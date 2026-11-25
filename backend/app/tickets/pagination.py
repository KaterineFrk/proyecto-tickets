"""Cursores opacos para paginación por teclado (keyset), no por offset.

- Con offset, si entra una solicitud nueva mientras alguien pagina, las páginas se
  corren (duplicados o saltos) y OFFSET n recorre y descarta n filas.
- Con cursor, cada página continúa justo después de la última fila vista, usando el
  índice: O(limit) y estable. El desempate por id hace el orden determinista.

Formato: base64url de JSON. Incluye el tipo de lista ("k") para que un cursor de una
lista no se use en otra. No va firmado: manipularlo solo cambia la posición dentro de los
datos propios, porque las consultas siempre filtran por organización o credencial.
"""

import base64
import binascii
import json
from dataclasses import dataclass
from datetime import datetime

from app.errors import invalid_field

CURSOR_VERSION = 1
MAX_CURSOR_LENGTH = 512


@dataclass(frozen=True)
class QueueCursor:
    """Posición en listas ordenadas por (priority_rank, created_at, id)."""

    priority_rank: int
    created_at: datetime  # UTC sin tzinfo, como en la base
    id: int


@dataclass(frozen=True)
class IdCursor:
    """Posición en la lista de integración (id descendente)."""

    id: int


def _encode(payload: dict[str, object]) -> str:
    raw = json.dumps(payload, separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _decode(token: str, kind: str) -> dict[str, object]:
    if len(token) > MAX_CURSOR_LENGTH:
        raise _invalid()
    try:
        padded = token + "=" * (-len(token) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded.encode()))
    except (binascii.Error, ValueError, UnicodeDecodeError):
        raise _invalid() from None
    if (
        not isinstance(payload, dict)
        or payload.get("v") != CURSOR_VERSION
        or payload.get("k") != kind
    ):
        raise _invalid()
    return payload


def _invalid():
    return invalid_field("cursor", "cursor inválido o de otra lista")


def _positive_int(value: object) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or not 0 < value < 2**63:
        raise _invalid()
    return value


def encode_queue_cursor(kind: str, cursor: QueueCursor) -> str:
    return _encode({
        "v": CURSOR_VERSION,
        "k": kind,
        "r": cursor.priority_rank,
        "c": cursor.created_at.isoformat(timespec="microseconds"),
        "i": cursor.id,
    })


def decode_queue_cursor(kind: str, token: str) -> QueueCursor:
    payload = _decode(token, kind)
    rank = payload.get("r")
    if rank not in (1, 2, 3) or isinstance(rank, bool):
        raise _invalid()
    created = payload.get("c")
    if not isinstance(created, str):
        raise _invalid()
    try:
        created_at = datetime.fromisoformat(created)
    except ValueError:
        raise _invalid() from None
    if created_at.tzinfo is not None:
        raise _invalid()
    return QueueCursor(priority_rank=rank, created_at=created_at, id=_positive_int(payload.get("i")))


def encode_id_cursor(kind: str, cursor: IdCursor) -> str:
    return _encode({"v": CURSOR_VERSION, "k": kind, "i": cursor.id})


def decode_id_cursor(kind: str, token: str) -> IdCursor:
    return IdCursor(id=_positive_int(_decode(token, kind).get("i")))
