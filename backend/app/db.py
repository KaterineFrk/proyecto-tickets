from collections.abc import Iterator

from sqlalchemy import URL, create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.config import get_settings

settings = get_settings()

# URL.create escapa caracteres especiales de la contraseña (@, :, /, ...).
DATABASE_URL = URL.create(
    drivername="mysql+pymysql",
    username=settings.db_user,
    password=settings.db_password.get_secret_value(),
    host=settings.db_host,
    port=settings.db_port,
    database=settings.db_name, 
    query={"charset": "utf8mb4"},
) 

engine = create_engine(
    DATABASE_URL,
    pool_pre_ping=True,  # descarta conexiones muertas antes de usarlas
    pool_recycle=3600,  # renueva conexiones antes del wait_timeout de MariaDB
    # Cada conexión trabaja en UTC (docs/modelo-datos.md §1, decisión 5).
    connect_args={"init_command": "SET time_zone = '+00:00'"},
)

SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def get_db() -> Iterator[Session]:
    """Dependencia de FastAPI: una sesión por request, cerrada al terminar."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
