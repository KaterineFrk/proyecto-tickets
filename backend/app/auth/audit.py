"""Registro de eventos de seguridad en logs.

Nunca recibe contraseñas ni tokens. Los textos se escriben con json.dumps para que un
valor con saltos de línea no pueda inyectar líneas falsas en el log.
"""

import json
import logging

logger = logging.getLogger("app.security")


def log_security_event(event: str, *, level: int = logging.INFO, **fields: object) -> None:
    parts = [f"evento={event}"]
    for name, value in fields.items():
        if value is None:
            continue
        rendered = json.dumps(value, ensure_ascii=False) if isinstance(value, str) else value
        parts.append(f"{name}={rendered}")
    logger.log(level, " ".join(parts))
