import logging

from fastapi import FastAPI

from app.config import get_settings
from app.errors import install_error_handlers
from app.middleware import install_middleware
from app.routers import auth, health, integration_tickets, tickets

API_DESCRIPTION = """
API de la mesa de atención: solicitudes de soporte desde el panel y desde integraciones.

**Autenticación**
- Panel: `Authorization: Bearer <token>` devuelto por `POST /auth/login` (8 horas).
- Integraciones: `Authorization: Bearer <prefijo>_<secreto>` (credencial precargada).
  Cada ruta acepta un solo tipo: `/tickets` (sesión) o `/integracion/tickets` (credencial).

**Errores**: siempre `{"error": {"code", "message", "details"?}}`. Orden de validación:
401 → 404 → 403 → 409. Un recurso fuera de tu organización o credencial responde 404.

**Códigos que el reto no regula**
- `413`: cuerpo mayor de 64 KiB.
- `429`: demasiados intentos de login o demasiadas peticiones de una credencial
  (con `Retry-After`).
- `503`: base de datos no disponible o espera de bloqueo vencida (mensaje genérico).

**Excepciones conocidas al orden de validación**: el cuerpo se lee antes de autenticar,
así que un JSON mal formado responde `422` y un cuerpo demasiado grande `413` antes que
`401`. Ninguno de los dos revela datos.
"""


def configure_logging() -> None:
    """Los logs de la app (incluidos los eventos de seguridad) salen por stderr."""
    logger = logging.getLogger("app")
    if not logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s [%(name)s] %(message)s"))
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging()
    app = FastAPI(
        title="Mesa de atención con Telegram", version="0.1.0", description=API_DESCRIPTION
    )
    install_error_handlers(app)
    install_middleware(
        app, frontend_origin=settings.frontend_origin, max_body_bytes=settings.max_body_bytes
    )
    app.include_router(health.router)
    app.include_router(auth.router)
    app.include_router(tickets.router)
    app.include_router(integration_tickets.router)
    return app


app = create_app()
