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
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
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
from sqlalchemy import event  # noqa: E402

from app.auth.dependencies import CurrentIntegration, require_role  # noqa: E402
from app.auth.rate_limit import (  # noqa: E402
    LoginRateLimiter,
    RequestRateLimiter,
    get_integration_limiter,
    get_login_limiter,
)
from app.db import SessionLocal, engine  # noqa: E402
from app.main import create_app  # noqa: E402
from app.models import (  # noqa: E402
    ClientCompany,
    IntegrationCredential,
    Organization,
    TelegramDestination,
    TelegramLink,
    Ticket,
    TicketEvent,
    User,
)
from app.models.ticket import PRIORITY_RANK  # noqa: E402
from app.models.auth import ROLE_ADMIN, ROLE_AGENT  # noqa: E402
from app.models.base import utc_now  # noqa: E402
from app.security import generate_credential, generate_password, hash_password  # noqa: E402
from app.telegram.clients import TelegramClients, get_telegram_clients  # noqa: E402
from app.telegram.dependencies import get_sync_scheduler  # noqa: E402
from tests.fake_telegram import FakeTelegramClient  # noqa: E402

import app.security as security_module  # noqa: E402
from argon2 import PasswordHasher  # noqa: E402

# Solo en pruebas: Argon2 real pero con costo bajo, para no gastar ~100 ms por hash.
# Producción usa los parámetros por defecto de argon2-cffi (app/security.py).
security_module._password_hasher = PasswordHasher(time_cost=1, memory_cost=8 * 1024, parallelism=1)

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


@contextmanager
def foreign_key_checks_disabled():
    """SOLO en pruebas, SOLO durante `alembic upgrade`: las conexiones nuevas del engine
    arrancan con foreign_key_checks = 0.

    La migración 0001 agrega 16 llaves foráneas con ALTER TABLE. Con las comprobaciones
    activas, MariaDB copia la tabla en cada una (~2,5 s por recreación); desactivadas,
    puede agregarlas en el sitio. Las tablas están recién creadas y vacías, así que no
    hay datos que validar, y las FK resultantes son idénticas (lo verifica alembic check
    en test_migrations.py). Las migraciones no se tocan.

    Al salir se quita el listener y se descartan las conexiones del pool: las pruebas
    corren con conexiones nuevas, con foreign_key_checks = 1 (por defecto).
    """

    def disable(dbapi_connection, _record) -> None:
        with dbapi_connection.cursor() as cursor:
            cursor.execute("SET SESSION foreign_key_checks = 0")

    engine.dispose()
    event.listen(engine, "connect", disable)
    try:
        yield
    finally:
        event.remove(engine, "connect", disable)
        engine.dispose()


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
    with foreign_key_checks_disabled():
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
def integration_limiter(clock: FakeClock) -> RequestRateLimiter:
    """Limitador de integración nuevo en cada prueba (el real es global al proceso)."""
    return RequestRateLimiter(
        max_requests=settings.integration_rate_limit_requests,
        window_seconds=settings.integration_rate_limit_window_seconds,
        max_entries=settings.login_limiter_max_entries,
        clock=clock,
    )


@pytest.fixture
def telegram() -> TelegramClients:
    """Clientes de Telegram falsos en modo "conectado": el "real" graba llamadas y simula
    fallos; el simulado es el que usan los destinos is_simulated (Vertex). Sin red."""
    return TelegramClients(
        mode="conectado",
        real=FakeTelegramClient(),
        simulated=FakeTelegramClient(simulated=True),
    )


@pytest.fixture
def app(
    limiter: LoginRateLimiter, integration_limiter: RequestRateLimiter, telegram: TelegramClients
) -> FastAPI:
    application = create_app()
    application.dependency_overrides[get_login_limiter] = lambda: limiter
    application.dependency_overrides[get_integration_limiter] = lambda: integration_limiter
    application.dependency_overrides[get_telegram_clients] = lambda: telegram

    # Rutas solo de prueba para las dependencias de auth (bloque 2).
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
    full_name: str = ""


@dataclass
class Credential:
    id: int
    token: str
    company_id: int


@dataclass
class SeedData:
    org_a: int
    org_b: int
    company_a: int  # Org A
    company_a2: int  # Org A, segunda empresa
    company_b: int  # Org B
    admin: Account
    agent: Account
    agent2: Account
    inactive: Account
    admin_b: Account
    agent_b: Account
    cred: Credential  # Org A, empresa A
    cred_a2: Credential  # Org A, MISMA empresa A, otra credencial
    cred_b: Credential  # Org B, empresa B
    credential_token: str  # alias de cred.token (pruebas del bloque 2)
    credential_id: int
    inactive_credential_token: str


@pytest.fixture
def data(db) -> SeedData:
    """Dos organizaciones con empresas, usuarios (contraseñas aleatorias) y credenciales."""
    now = utc_now()
    org_a = Organization(name="Org A", created_at=now)
    org_b = Organization(name="Org B", created_at=now)
    db.add_all([org_a, org_b])
    db.flush()
    company_a = ClientCompany(org_id=org_a.id, name="Cliente A", created_at=now)
    company_a2 = ClientCompany(org_id=org_a.id, name="Cliente A2", created_at=now)
    company_b = ClientCompany(org_id=org_b.id, name="Cliente B", created_at=now)
    db.add_all([company_a, company_a2, company_b])
    db.flush()

    def account(org: Organization, email: str, role: str, *, active: bool = True) -> Account:
        password = generate_password()
        full_name = email.split("@")[0].title()
        user = User(
            org_id=org.id, email=email, full_name=full_name, role=role,
            password_hash=hash_password(password), is_active=active, created_at=now,
        )
        db.add(user)
        db.flush()
        return Account(user.id, email, password, role, full_name)

    def credential(org: Organization, company: ClientCompany, name: str,
                   *, active: bool = True) -> Credential:
        generated = generate_credential()
        cred = IntegrationCredential(
            org_id=org.id, client_company_id=company.id, name=name,
            key_prefix=generated.key_prefix, secret_hash=generated.secret_hash,
            is_active=active, created_at=now,
        )
        db.add(cred)
        db.flush()
        return Credential(cred.id, generated.full_value, company.id)

    cred = credential(org_a, company_a, "Activa")
    seed = SeedData(
        org_a=org_a.id,
        org_b=org_b.id,
        company_a=company_a.id,
        company_a2=company_a2.id,
        company_b=company_b.id,
        admin=account(org_a, "admin@a.test", ROLE_ADMIN),
        agent=account(org_a, "agente@a.test", ROLE_AGENT),
        agent2=account(org_a, "agente2@a.test", ROLE_AGENT),
        inactive=account(org_a, "inactivo@a.test", ROLE_AGENT, active=False),
        admin_b=account(org_b, "admin@b.test", ROLE_ADMIN),
        agent_b=account(org_b, "agente@b.test", ROLE_AGENT),
        cred=cred,
        cred_a2=credential(org_a, company_a, "Activa 2"),
        cred_b=credential(org_b, company_b, "Org B"),
        credential_token=cred.token,
        credential_id=cred.id,
        inactive_credential_token=credential(org_a, company_a, "Inactiva", active=False).token,
    )
    db.commit()
    return seed


def make_ticket(
    db,
    *,
    org: int,
    company: int,
    priority: str = "NORMAL",
    title: str = "Solicitud de prueba",
    creator_user: int | None = None,
    creator_cred: int | None = None,
    assignee: int | None = None,
    resolved: bool = False,
    created_at: datetime | None = None,
    notes: tuple[str, ...] = (),
) -> int:
    """Inserta un ticket coherente con su estado (y sus eventos) directamente en la base,
    para controlar fechas y estados sin pasar por endpoints de bloques posteriores."""
    # Por defecto, una hora atrás: así taken_at y resolved_at (+5 y +30 min) no quedan en el
    # futuro y una toma o resolución real posterior respeta los CHECK de orden de fechas.
    created = created_at or (utc_now() - timedelta(hours=1))
    taken = created + timedelta(minutes=5) if assignee else None
    resolved_at = created + timedelta(minutes=30) if resolved else None
    status = "RESUELTA" if resolved else "EN_ATENCION" if assignee else "PENDIENTE"
    ticket = Ticket(
        org_id=org, client_company_id=company, title=title, description="Descripción",
        priority=priority, priority_rank=PRIORITY_RANK[priority], status=status,
        origin="INTEGRACION" if creator_cred else "USUARIO",
        created_by_user_id=creator_user, created_by_credential_id=creator_cred,
        assignee_id=assignee, taken_at=taken,
        resolution_comment="Resuelto." if resolved else None, resolved_at=resolved_at,
        created_at=created, updated_at=resolved_at or taken or created,
        state_version=3 if resolved else 2 if assignee else 1, tg_sync_status="PENDIENTE",
    )
    db.add(ticket)
    db.flush()
    events = [TicketEvent(org_id=org, ticket_id=ticket.id, event_type="CREACION",
                          actor_user_id=creator_user, actor_credential_id=creator_cred,
                          created_at=created)]
    if assignee:
        events.append(TicketEvent(org_id=org, ticket_id=ticket.id, event_type="TOMA",
                                  actor_user_id=assignee, created_at=taken))
        for i, body in enumerate(notes, start=1):
            events.append(TicketEvent(org_id=org, ticket_id=ticket.id, event_type="NOTA",
                                      actor_user_id=assignee, body=body,
                                      created_at=taken + timedelta(minutes=i)))
    if resolved:
        events.append(TicketEvent(org_id=org, ticket_id=ticket.id, event_type="RESOLUCION",
                                  actor_user_id=assignee, created_at=resolved_at))
    db.add_all(events)
    db.commit()
    return ticket.id


def client_from_ip(app: FastAPI, ip: str) -> TestClient:
    """TestClient cuya IP de origen es `ip` (la IP sale de request.client, no de cabeceras)."""
    return TestClient(app, client=(ip, 50000))


def login(client: TestClient, email: str, password: str):
    return client.post("/auth/login", json={"email": email, "password": password})


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def session_headers(client: TestClient, account: Account) -> dict[str, str]:
    response = login(client, account.email, account.password)
    assert response.status_code == 200, response.text
    return bearer(response.json()["token"])


def integration_headers(credential: Credential, key: str | None = None) -> dict[str, str]:
    headers = bearer(credential.token)
    if key is not None:
        headers["Idempotency-Key"] = key
    return headers


# --------------------------------------------------------------------------- Telegram

CHAT_A = -1001000000001  # destino "real" de Org A (cliente falso, sin red)
CHAT_B = -1001000000002  # destino SIMULADO de Org B


@dataclass
class TelegramSetup:
    chat_a: int
    chat_b: int
    tg_agent: int  # vínculo de data.agent (Org A)
    tg_agent2: int
    tg_inactive: int
    tg_admin: int
    tg_agent_b: int  # vínculo de data.agent_b (Org B)


@pytest.fixture
def tg(db, data) -> TelegramSetup:
    """Destinos (A real, B simulado) y vínculos Telegram de los usuarios de prueba."""
    now = utc_now()
    db.add_all([
        TelegramDestination(org_id=data.org_a, chat_id=CHAT_A, is_simulated=False, created_at=now),
        TelegramDestination(org_id=data.org_b, chat_id=CHAT_B, is_simulated=True, created_at=now),
    ])
    links = {"tg_agent": (data.agent, 5001), "tg_agent2": (data.agent2, 5002),
             "tg_inactive": (data.inactive, 5003), "tg_admin": (data.admin, 5004),
             "tg_agent_b": (data.agent_b, 6001)}
    org_of = {data.agent.id: data.org_a, data.agent2.id: data.org_a, data.inactive.id: data.org_a,
              data.admin.id: data.org_a, data.agent_b.id: data.org_b}
    for account, tg_id in links.values():
        db.add(TelegramLink(org_id=org_of[account.id], user_id=account.id, tg_user_id=tg_id,
                            created_at=now))
    db.commit()
    return TelegramSetup(chat_a=CHAT_A, chat_b=CHAT_B,
                         **{name: tg_id for name, (_, tg_id) in links.items()})


@pytest.fixture
def no_sync(app: FastAPI) -> None:
    """Desactiva la sincronización tras crear/tomar/resolver (pruebas que miran tg_* antes)."""
    app.dependency_overrides[get_sync_scheduler] = lambda: (lambda tasks, ticket_id: None)


def callback_update(update_id: int, *, from_id: int, chat_id: int, message_id: int,
                    data: str, callback_id: str = "cb-1") -> dict:
    return {
        "update_id": update_id,
        "callback_query": {
            "id": callback_id,
            "from": {"id": from_id, "is_bot": False, "first_name": "Prueba"},
            "message": {"message_id": message_id, "chat": {"id": chat_id, "type": "private"}},
            "data": data,
        },
    }
