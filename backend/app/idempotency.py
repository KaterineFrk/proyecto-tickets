"""Hash del payload normalizado para la creación idempotente (docs/modelo-datos.md §2.10)."""

import hashlib
import json


def payload_hash(
    *, title: str, description: str, priority: str, external_reference: str | None
) -> str:
    """SHA-256 del JSON canónico de los datos que identifican una petición repetida.

    Normaliza igual que la API: recorta espacios extremos y trata la referencia vacía
    como ausente. La empresa cliente no entra, porque la determina la credencial.
    """
    reference = (external_reference or "").strip() or None
    canonical = json.dumps(
        {
            "description": description.strip(),
            "external_reference": reference,
            "priority": priority,
            "title": title.strip(),
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
