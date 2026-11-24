import logging

from fastapi import FastAPI

from app.config import get_settings
from app.errors import install_error_handlers
from app.middleware import install_middleware
from app.routers import auth, health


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
    app = FastAPI(title="Mesa de atención con Telegram", version="0.1.0")
    install_error_handlers(app)
    install_middleware(app, frontend_origin=settings.frontend_origin)
    app.include_router(health.router)
    app.include_router(auth.router)
    return app


app = create_app()
