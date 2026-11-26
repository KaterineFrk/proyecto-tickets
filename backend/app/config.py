from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

# .env de la raíz del repo (para correr el backend fuera de Docker).
# Dentro de Docker no existe y las variables llegan por el entorno del contenedor.
ROOT_ENV_FILE = Path(__file__).resolve().parents[2] / ".env"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=ROOT_ENV_FILE,
        env_file_encoding="utf-8",
        extra="ignore",  # el .env también trae variables de Telegram y de root
    )

    db_host: str
    db_port: int
    db_name: str
    db_user: str
    db_password: SecretStr  # no se imprime en logs ni en repr()

    # Sesiones: expiración absoluta, sin límite de inactividad.
    session_ttl_hours: int = Field(default=8, gt=0, le=24 * 30)

    # CORS: único origen permitido (frontend de Vite en desarrollo).
    frontend_origin: str = "http://localhost:5173"

    # Límite de intentos fallidos de login (en memoria, ventana deslizante).
    login_max_failures_per_email_ip: int = Field(default=5, gt=0)
    login_max_failures_per_ip: int = Field(default=20, gt=0)
    login_window_seconds: int = Field(default=900, gt=0)
    login_limiter_max_entries: int = Field(default=10_000, gt=0)

    # Límite de peticiones por credencial de integración (en memoria, ventana deslizante).
    integration_rate_limit_requests: int = Field(default=60, gt=0)
    integration_rate_limit_window_seconds: int = Field(default=60, gt=0)

    # Tamaño máximo del cuerpo en las rutas de solicitudes (413 si se supera).
    max_body_bytes: int = Field(default=64 * 1024, gt=0)

    # Espera máxima por un bloqueo de fila en MariaDB (por sesión). Al vencer: 503.
    db_lock_wait_timeout_seconds: int = Field(default=5, gt=0, le=60)

    # Telegram. TELEGRAM_MODE es obligatorio al arrancar la API y el poller ("conectado" o
    # "simulado"); se valida en app/telegram/settings.py con un mensaje claro. Aquí es
    # opcional para que Alembic y la semilla no dependan de Telegram.
    telegram_mode: str | None = None
    telegram_bot_token: SecretStr | None = None  # nunca se imprime ni se registra
    telegram_connect_timeout_seconds: float = Field(default=5, gt=0)
    telegram_read_timeout_seconds: float = Field(default=10, gt=0)
    telegram_claim_seconds: int = Field(default=60, gt=0)  # > timeouts de red totales
    telegram_poll_timeout_seconds: int = Field(default=25, gt=0, le=50)


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
