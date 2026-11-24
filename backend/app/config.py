from functools import lru_cache
from pathlib import Path

from pydantic import SecretStr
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


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
