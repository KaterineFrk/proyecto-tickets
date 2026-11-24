"""Infraestructura de pruebas.

- Corre contra una base MariaDB real cuyo nombre DEBE terminar en _test. Si no, pytest
  aborta antes de tocar nada: así nunca puede borrar la base de la semilla.
- Root se usa solo una vez por sesión, para CREATE DATABASE + GRANT sobre la base _test.
- Cada prueba recrea el esquema: DROP DATABASE + CREATE DATABASE + alembic upgrade head.
  Nunca DELETE sobre ticket_events (regla de docs/modelo-datos.md §6), y sin rollback por
  transacción: las pruebas de concurrencia necesitan commits reales.
"""

import os
import re
from dataclasses import dataclass
from pathlib import Path

import pytest

from app.config import get_settings

settings = get_settings()
TEST_DB = settings.db_name

if not re.fullmatch(r"[A-Za-z0-9_]+_test", TEST_DB):
    pytest.exit(
        f"ABORTADO: DB_NAME={TEST_DB!r} no termina en _test. Las pruebas borran y recrean "
        "la base; nunca deben correr sobre la base de la aplicación.",
        returncode=2,
    )

# A partir de aquí es seguro importar lo que se conecta a la base.
import pymysql  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from fastapi import Depends, FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.auth.dependencies import CurrentIntegration, require_role  # noqa: E402
from app.auth.rate_limit import LoginRateLimiter, get_login_limiter  # noqa: E402
from app.db import SessionLocal, engine  # noqa: E402
from app.main import create_app  # noqa: E402
from app.models import ClientCompany, IntegrationCredential, Organization, User  # noqa: E402
from app.models.auth import ROLE_ADMIN, ROLE_AGENT  # noqa: E402
from app.models.base import utc_now  # noqa: E402
from app.security import generate_credential, generate_password, hash_password  # noqa: E402

BACKEND_DIR = Path(__file__).resolve().parents[1]
DB_OPTIONS = "CHARACTER SET utf8mb4 COLLATE utf8mb4_uca1400_ai_ci"


def _server_connection(user: str, password: str) -> pymysql.Connection:
    return pymysql.connect(
        host=settings.db_host,
        port=settings.db_port,
        user=user,
        password=password,
        charset="utf8mb4",
        autocommit=True,
    )


@pytest.fixture(scope="session")
def test_database() -> str:
    """Una vez por sesión, con root: crea la base _test y da permisos al usuario de la app."""
    root_password = os.environ.get("DB_ROOT_PASSWORD")
    if not root_password:
        pytest.exit("Falta DB_ROOT_PASSWORD (solo para crear la base _test).", returncode=2)
    conn = _server_connection("root", root_password)
    try:
        with conn.cursor() as cur:
            cur.execute(f"CREATE DATABASE IF NOT EXISTS `{TEST_DB}` {DB_OPTIONS}")
            # En GRANT, "_" es comodín: se escapa para dar permisos solo a esta base.
            escaped = TEST_DB.replace("_", r"\_")
            cur.execute(f"GRANT ALL PRIVILEGES ON `{escaped}`.* TO %s@'%%'", (settings.db_user,))
    finally:
        conn.close()
    return TEST_DB


@pytest.fixture(autouse=True)
def fresh_schema(test_database: str):
    """Antes de cada prueba: DROP + CREATE DATABASE (usuario de la app) y migraciones."""
    conn = _server_connection(settings.db_user, settings.db_password.get_secret_value())
    try:
        with conn.cursor() as cur:
            cur.execute(f"DROP DATABASE IF EXISTS `{test_database}`")
            cur.execute(f"CREATE DATABASE `{test_database}` {DB_OPTIONS}")
    finally:
        conn.close()
    engine.dispose()  # las conexiones del pool apuntaban a la base borrada
    config = Config(str(BACKEND_DIR / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    config.attributes["configure_logger"] = False
    command.upgrade(config, "head")
    yield
    engine.dispose()


# ----------------------------------------------------------------------- reloj y app


class FakeClock:
    """Reloj controlable para el limitador (ventana de 15 minutos sin esperar)."""

    def __init__(self) -> None:
        self.now = 1_000.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def limiter(clock: FakeClock) -> LoginRateLimiter:
    return LoginRateLimiter(
        max_failures_per_email_ip=settings.login_max_failures_per_email_ip,
        max_failures_per_ip=settings.login_max_failures_per_ip,
        window_seconds=settings.login_window_seconds,
        max_entries=settings.login_limiter_max_entries,
        clock=clock,
    )


@pytest.fixture
def app(limiter: LoginRateLimiter) -> FastAPI:
    application = create_app()
    application.dependency_overrides[get_login_limiter] = lambda: limiter

    # Rutas solo de prueba: los endpoints reales que usan estas dependencias llegan en el bloque 3.
    @application.get("/_prueba/solo-admin", dependencies=[Depends(require_role(ROLE_ADMIN))])
    def solo_admin() -> dict[str, bool]:
        return {"ok": True}

    @application.get("/_prueba/integracion")
    def integracion(principal: CurrentIntegration) -> dict[str, int | str]:
        return {
            "credential_id": principal.credential_id,
            "org_id": principal.org_id,
            "client_company_id": principal.client_company_id,
        }

    return application


@pytest.fixture
def client(app: FastAPI):
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def db():
    with SessionLocal() as session:
        yield session


# ---------------------------------------------------------------------------- datos


@dataclass
class Account:
    id: int
    email: str
    password: str
    role: str


@dataclass
class SeedData:
    org_a: int
    org_b: int
    admin: Account
    agent: Account
    inactive: Account
    agent_b: Account
    credential_token: str
    credential_id: int
    inactive_credential_token: str
    company_a: int


@pytest.fixture
def data(db) -> SeedData:
    """Dos organizaciones, usuarios con contraseñas aleatorias y credenciales de integración."""
    now = utc_now()
    org_a = Organization(name="Org A", created_at=now)
    org_b = Organization(name="Org B", created_at=now)
    db.add_all([org_a, org_b])
    db.flush()
    company_a = ClientCompany(org_id=org_a.id, name="Cliente A", created_at=now)
    db.add(company_a)
    db.flush()

    def account(org: Organization, email: str, role: str, *, active: bool = True) -> Account:
        password = generate_password()
        user = User(
            org_id=org.id, email=email, full_name=email.split("@")[0].title(), role=role,
            password_hash=hash_password(password), is_active=active, created_at=now,
        )
        db.add(user)
        db.flush()
        return Account(user.id, email, password, role)

    def credential(name: str, *, active: bool = True) -> tuple[str, int]:
        generated = generate_credential()
        cred = IntegrationCredential(
            org_id=org_a.id, client_company_id=company_a.id, name=name,
            key_prefix=generated.key_prefix, secret_hash=generated.secret_hash,
            is_active=active, created_at=now,
        )
        db.add(cred)
        db.flush()
        return generated.full_value, cred.id

    seed = SeedData(
        org_a=org_a.id,
        org_b=org_b.id,
        admin=account(org_a, "admin@a.test", ROLE_ADMIN),
        agent=account(org_a, "agente@a.test", ROLE_AGENT),
        inactive=account(org_a, "inactivo@a.test", ROLE_AGENT, active=False),
        agent_b=account(org_b, "agente@b.test", ROLE_AGENT),
        credential_token="",
        credential_id=0,
        inactive_credential_token="",
        company_a=company_a.id,
    )
    seed.credential_token, seed.credential_id = credential("Activa")
    seed.inactive_credential_token, _ = credential("Inactiva", active=False)
    db.commit()
    return seed


def client_from_ip(app: FastAPI, ip: str) -> TestClient:
    """TestClient cuya IP de origen es `ip` (la IP sale de request.client, no de cabeceras)."""
    return TestClient(app, client=(ip, 50000))


def login(client: TestClient, email: str, password: str):
    return client.post("/auth/login", json={"email": email, "password": password})


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}
