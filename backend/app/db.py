from collections.abc import Callable, Iterator

from sqlalchemy import URL, create_engine
from sqlalchemy.exc import OperationalError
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
    # Los errores de SQLAlchemy no incluyen los valores de los parámetros: así ni el
    # texto de los usuarios ni los hashes terminan en logs o trazas.
    hide_parameters=True,
    connect_args={
        # Cada conexión trabaja en UTC (docs/modelo-datos.md §1, decisión 5) y no espera
        # más de N segundos por un bloqueo de fila (al vencer: error 1205 → 503).
        "init_command": (
            "SET time_zone = '+00:00', "
            f"innodb_lock_wait_timeout = {int(settings.db_lock_wait_timeout_seconds)}"
        ),
    },
)

# Códigos de error de MariaDB que la aplicación trata de forma especial.
ER_LOCK_DEADLOCK = 1213
ER_LOCK_WAIT_TIMEOUT = 1205
ER_DUP_ENTRY = 1062


def mysql_error_code(exc: BaseException) -> int | None:
    """Código numérico de MariaDB de una excepción de SQLAlchemy (o None)."""
    orig = getattr(exc, "orig", None)
    args = getattr(orig, "args", None)
    if args and isinstance(args[0], int):
        return args[0]
    return None


def run_write[T](db: Session, work: Callable[[], T]) -> T:
    """Ejecuta `work` y confirma en una transacción corta.

    - Un deadlock (1213) se reintenta UNA vez desde cero: `work` debe poder repetirse.
    - Cualquier otro error deshace la transacción completa y se propaga
      (los manejadores de app/errors.py lo convierten en 503 o 500).
    """
    for attempt in (1, 2):
        try:
            result = work()
            db.commit()
            return result
        except OperationalError as exc:
            db.rollback()
            if mysql_error_code(exc) == ER_LOCK_DEADLOCK and attempt == 1:
                continue
            raise
        except Exception:
            db.rollback()
            raise
    raise AssertionError("inalcanzable")

SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def get_db() -> Iterator[Session]:
    """Dependencia de FastAPI: una sesión por request, cerrada al terminar."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
