"""Semilla de datos ficticios (docs/modelo-datos.md §7).

Uso (dentro del contenedor de la API, desde backend/):

    python -m scripts.seed              # carga los datos y muestra los secretos UNA vez
    python -m scripts.seed --verificar  # carga todo en una transacción, la deshace y
                                        # solo imprime conteos (sin secretos)

Seguridad:
- Cada usuario recibe una contraseña aleatoria (secrets.token_urlsafe); en la base
  solo queda su hash Argon2.
- Cada credencial de integración se genera aquí; en la base solo queda el SHA-256
  de su secreto.
- Las contraseñas y credenciales se imprimen una sola vez en la terminal y no se
  escriben en archivos ni en logs. Si se pierden, hay que recrear la base:
  docker compose down -v, up -d, alembic upgrade head y volver a correr la semilla.
"""

import argparse
import sys
from dataclasses import dataclass, field
from datetime import datetime

from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.config import ROOT_ENV_FILE
from app.db import engine
from app.idempotency import payload_hash
from app.models import (
    Base,
    ClientCompany,
    IdempotencyKey,
    IntegrationCredential,
    Organization,
    TelegramDestination,
    TelegramLink,
    Ticket,
    TicketEvent,
    User,
)
from app.models.auth import ROLE_ADMIN, ROLE_AGENT
from app.models.ticket import (
    EVENT_CREATED,
    EVENT_NOTE,
    EVENT_RESOLVED,
    EVENT_TAKEN,
    ORIGIN_INTEGRATION,
    ORIGIN_USER,
    PRIORITY_RANK,
    STATUS_IN_PROGRESS,
    STATUS_PENDING,
    STATUS_RESOLVED,
    TG_PENDING,
)
from app.security import generate_credential, generate_password, hash_password

# Destino y vínculo simulados de Vertex Support (§7.3). Nunca se envían a Telegram real.
VERTEX_CHAT_ID = -1009000000002
VERTEX_AGENT_TG_USER_ID = 999000002

# Solo para --verificar cuando faltan las variables reales de Telegram.
PLACEHOLDER_CHAT_ID = -1009000000001
PLACEHOLDER_AGENT_TG_USER_ID = 999000001

# Conteos esperados tras la semilla (§7).
EXPECTED_COUNTS = {
    "organizations": 2,
    "client_companies": 3,
    "users": 7,
    "sessions": 0,
    "integration_credentials": 3,
    "telegram_destinations": 2,
    "telegram_links": 2,
    "tickets": 10,
    "ticket_events": 19,
    "idempotency_keys": 2,
}
EXPECTED_NEXO_QUEUE = ["N1", "N2", "N3", "N4"]


class SeedError(Exception):
    """Error esperado: se muestra sin traza ni datos sensibles."""


class SeedSettings(BaseSettings):
    """Variables de Telegram que usa la semilla (fuera de Docker se leen del .env)."""

    model_config = SettingsConfigDict(
        env_file=ROOT_ENV_FILE, env_file_encoding="utf-8", extra="ignore"
    )

    telegram_chat_id: str = ""
    telegram_agent_user_id: str = ""


@dataclass
class SeedOutput:
    """Lo que se muestra al final. Los secretos solo viven en memoria."""

    users: list[tuple[str, str, str, str]] = field(default_factory=list)
    credentials: list[tuple[str, str, str, str]] = field(default_factory=list)
    ticket_labels: dict[int, str] = field(default_factory=dict)
    nexo_org_id: int = 0


def utc(day: int, hour: int, minute: int = 0) -> datetime:
    """Fecha fija de noviembre de 2026 en UTC (sin tzinfo, como se guarda)."""
    return datetime(2026, 11, day, hour, minute)


def read_telegram_id(name: str, raw: str, placeholder: int, verificar: bool) -> tuple[int, bool]:
    """Devuelve (valor, es_ficticio). Nunca imprime el valor recibido."""
    raw = raw.strip()
    if not raw:
        if verificar:
            return placeholder, True
        raise SeedError(
            f"Falta {name}. Agrégalo a tu .env y recrea el contenedor "
            "(docker compose up -d) antes de ejecutar la semilla."
        )
    try:
        return int(raw), False
    except ValueError:
        raise SeedError(f"{name} debe ser un número entero.") from None


# --------------------------------------------------------------------------- carga


def add_user(
    s: Session, out: SeedOutput, org: Organization, email: str, name: str, role: str,
    *, active: bool = True,
) -> User:
    password = generate_password()
    user = User(
        org_id=org.id,
        email=email.lower(),
        full_name=name,
        role=role,
        password_hash=hash_password(password),
        is_active=active,
        created_at=utc(1, 8),
    )
    s.add(user)
    s.flush()
    out.users.append((org.name, email.lower(), role, password))
    return user


def add_credential(
    s: Session, out: SeedOutput, org: Organization, company: ClientCompany, name: str
) -> IntegrationCredential:
    generated = generate_credential()
    credential = IntegrationCredential(
        org_id=org.id,
        client_company_id=company.id,
        name=name,
        key_prefix=generated.key_prefix,
        secret_hash=generated.secret_hash,
        is_active=True,
        created_at=utc(1, 8),
    )
    s.add(credential)
    s.flush()
    out.credentials.append((org.name, company.name, name, generated.full_value))
    return credential


def add_ticket(
    s: Session,
    out: SeedOutput,
    label: str,
    *,
    org: Organization,
    company: ClientCompany,
    title: str,
    description: str,
    priority: str,
    created_at: datetime,
    creator_user: User | None = None,
    creator_credential: IntegrationCredential | None = None,
    external_reference: str | None = None,
    request_key: str | None = None,
    assignee: User | None = None,
    taken_at: datetime | None = None,
    notes: tuple[tuple[datetime, str], ...] = (),
    resolution: tuple[datetime, str] | None = None,
) -> Ticket:
    """Crea un ticket con eventos coherentes con su estado (y su llave de idempotencia)."""
    if resolution:
        status, version = STATUS_RESOLVED, 3
    elif assignee:
        status, version = STATUS_IN_PROGRESS, 2
    else:
        status, version = STATUS_PENDING, 1

    timeline = [created_at, taken_at, *(at for at, _ in notes), resolution and resolution[0]]
    updated_at = max(t for t in timeline if t)

    ticket = Ticket(
        org_id=org.id,
        client_company_id=company.id,
        title=title,
        description=description,
        priority=priority,
        priority_rank=PRIORITY_RANK[priority],
        status=status,
        external_reference=external_reference,
        origin=ORIGIN_INTEGRATION if creator_credential else ORIGIN_USER,
        created_by_user_id=creator_user.id if creator_user else None,
        created_by_credential_id=creator_credential.id if creator_credential else None,
        assignee_id=assignee.id if assignee else None,
        taken_at=taken_at,
        resolution_comment=resolution[1] if resolution else None,
        resolved_at=resolution[0] if resolution else None,
        created_at=created_at,
        updated_at=updated_at,
        state_version=version,
        tg_sync_status=TG_PENDING,  # nunca se envió a Telegram (§7.5)
    )
    s.add(ticket)
    s.flush()
    out.ticket_labels[ticket.id] = label

    def event(event_type: str, at: datetime, *, user: User | None = None,
              credential: IntegrationCredential | None = None, body: str | None = None) -> None:
        s.add(TicketEvent(
            org_id=org.id, ticket_id=ticket.id, event_type=event_type,
            actor_user_id=user.id if user else None,
            actor_credential_id=credential.id if credential else None,
            body=body, created_at=at,
        ))

    event(EVENT_CREATED, created_at, user=creator_user, credential=creator_credential)
    if assignee and taken_at:
        event(EVENT_TAKEN, taken_at, user=assignee)
    for at, body in notes:
        event(EVENT_NOTE, at, user=assignee, body=body)
    if resolution:
        event(EVENT_RESOLVED, resolution[0], user=assignee)

    if request_key:
        if creator_credential is None:
            raise SeedError(f"{label}: request_key requiere una credencial creadora.")
        s.add(IdempotencyKey(
            org_id=org.id,
            credential_id=creator_credential.id,
            request_key=request_key,
            payload_hash=payload_hash(
                title=title, description=description, priority=priority,
                external_reference=external_reference,
            ),
            ticket_id=ticket.id,
            created_at=created_at,
        ))
    s.flush()
    return ticket


def load_seed(s: Session, nexo_chat_id: int, nexo_agent_tg_id: int) -> SeedOutput:
    out = SeedOutput()

    # Organizaciones y empresas cliente (§7.1)
    nexo = Organization(name="Nexo", created_at=utc(1, 8))
    vertex = Organization(name="Vertex Support", created_at=utc(1, 8))
    s.add_all([nexo, vertex])
    s.flush()
    out.nexo_org_id = nexo.id

    taller = ClientCompany(org_id=nexo.id, name="Taller Horizonte", created_at=utc(1, 8))
    aurora = ClientCompany(org_id=nexo.id, name="Comercial Aurora", created_at=utc(1, 8))
    boreal = ClientCompany(org_id=vertex.id, name="Distribuidora Boreal", created_at=utc(1, 8))
    s.add_all([taller, aurora, boreal])
    s.flush()

    # Usuarios (§7.2)
    carla = add_user(s, out, nexo, "carla@nexo.test", "Carla Méndez", ROLE_ADMIN)
    ana = add_user(s, out, nexo, "ana@nexo.test", "Ana Torres", ROLE_AGENT)
    luis = add_user(s, out, nexo, "luis@nexo.test", "Luis Ramírez", ROLE_AGENT)
    add_user(s, out, nexo, "pedro@nexo.test", "Pedro Salas", ROLE_AGENT, active=False)
    marta = add_user(s, out, vertex, "marta@vertex.test", "Marta Ríos", ROLE_ADMIN)
    diego = add_user(s, out, vertex, "diego@vertex.test", "Diego Paz", ROLE_AGENT)
    sofia = add_user(s, out, vertex, "sofia@vertex.test", "Sofía Lara", ROLE_AGENT)

    # Destinos y vínculos Telegram (§7.2-7.3)
    s.add_all([
        TelegramDestination(org_id=nexo.id, chat_id=nexo_chat_id, is_simulated=False,
                            created_at=utc(1, 8)),
        TelegramDestination(org_id=vertex.id, chat_id=VERTEX_CHAT_ID, is_simulated=True,
                            created_at=utc(1, 8)),
        TelegramLink(org_id=nexo.id, user_id=ana.id, tg_user_id=nexo_agent_tg_id,
                     created_at=utc(1, 8)),
        TelegramLink(org_id=vertex.id, user_id=diego.id, tg_user_id=VERTEX_AGENT_TG_USER_ID,
                     created_at=utc(1, 8)),
    ])
    s.flush()

    # Credenciales de integración (§7.4)
    taller_a = add_credential(s, out, nexo, taller, "Integración Taller A")
    add_credential(s, out, nexo, taller, "Integración Taller B")
    boreal_cred = add_credential(s, out, vertex, boreal, "Integración Boreal")

    # Solicitudes de Nexo (§7.5). El orden de inserción fija los ids: N2 antes que N3.
    add_ticket(
        s, out, "N1", org=nexo, company=aurora, creator_user=carla, priority="ALTA",
        title="Lector de códigos de barras no responde",
        description="El lector de la caja 2 dejó de leer códigos desde esta mañana.",
        created_at=utc(16, 9),
    )
    add_ticket(
        s, out, "N2", org=nexo, company=taller, creator_user=carla, priority="NORMAL",
        title="Revisar configuración del correo",
        description="Los correos de recepción llegan con varias horas de retraso.",
        created_at=utc(16, 10),
    )
    add_ticket(
        s, out, "N3", org=nexo, company=aurora, creator_user=carla, priority="NORMAL",
        title="Actualizar lista de precios en el punto de venta",
        description="La lista de precios de noviembre no aparece en el punto de venta.",
        created_at=utc(16, 10),  # mismo created_at que N2: desempate por id
    )
    add_ticket(
        s, out, "N4", org=nexo, company=taller, creator_credential=taller_a, priority="BAJA",
        title="Acceso al sistema para nuevo mecánico",
        description="Crear acceso al sistema de órdenes para el mecánico que ingresa el lunes.",
        external_reference="OT-1042", request_key="seed-th-0001",
        created_at=utc(16, 11),
    )
    add_ticket(
        s, out, "N5", org=nexo, company=taller, creator_user=carla, priority="ALTA",
        title="Servidor de archivos sin espacio",
        description="El disco compartido del taller está lleno y no permite guardar órdenes.",
        created_at=utc(15, 8), assignee=luis, taken_at=utc(15, 8, 20),
        notes=((utc(15, 9), "Se identificaron respaldos antiguos para mover a otro disco."),),
    )
    add_ticket(
        s, out, "N6", org=nexo, company=aurora, creator_user=carla, priority="NORMAL",
        title="Configurar impresora en bodega",
        description="La impresora nueva de bodega no aparece en los equipos de despacho.",
        created_at=utc(15, 11), assignee=ana, taken_at=utc(15, 11, 30),
    )
    add_ticket(
        s, out, "N7", org=nexo, company=aurora, creator_user=carla, priority="NORMAL",
        title="Impresora de tickets sin conexión",
        description="La impresora de tickets de la caja 1 aparece desconectada.",
        created_at=utc(14, 9), assignee=luis, taken_at=utc(14, 9, 10),
        notes=((utc(14, 9, 40), "El cable de red estaba dañado; se solicitó reemplazo."),),
        resolution=(utc(14, 10, 15),
                    "Se reemplazó el cable de red y se verificó una impresión de prueba."),
    )

    # Solicitudes de Vertex Support (§7.5)
    add_ticket(
        s, out, "V1", org=vertex, company=boreal, creator_user=marta, priority="NORMAL",
        title="Alta de usuario en el sistema de inventario",
        description="Crear usuario de consulta para la nueva encargada de compras.",
        created_at=utc(16, 9, 30),
    )
    add_ticket(
        s, out, "V2", org=vertex, company=boreal, creator_user=marta, priority="ALTA",
        title="Terminal de despacho no sincroniza",
        description="La terminal de despacho no envía los pedidos al servidor central.",
        created_at=utc(15, 10), assignee=diego, taken_at=utc(15, 10, 5),
    )
    add_ticket(
        s, out, "V3", org=vertex, company=boreal, creator_credential=boreal_cred, priority="BAJA",
        title="Reporte semanal con columnas vacías",
        description="El reporte semanal de pedidos sale con la columna de bodega vacía.",
        external_reference="PED-2201", request_key="seed-boreal-0001",
        created_at=utc(14, 14), assignee=sofia, taken_at=utc(14, 14, 30),
        resolution=(utc(14, 15), "Se corrigió el filtro de bodega en la consulta del reporte."),
    )
    return out


# ------------------------------------------------------------------------ salida


def print_table(headers: tuple[str, ...], rows: list[tuple[str, ...]]) -> None:
    widths = [max(len(h), *(len(r[i]) for r in rows)) for i, h in enumerate(headers)]
    line = "+".join("-" * (w + 2) for w in widths)
    print(" | ".join(h.ljust(w) for h, w in zip(headers, widths)))
    print(line)
    for row in rows:
        print(" | ".join(c.ljust(w) for c, w in zip(row, widths)))


def verify(s: Session, out: SeedOutput) -> bool:
    """Imprime conteos y el orden de Pendientes de Nexo. No imprime secretos."""
    ok = True
    rows = []
    for table in Base.metadata.sorted_tables:
        count = s.scalar(select(func.count()).select_from(table)) or 0
        expected = EXPECTED_COUNTS[table.name]
        mark = "OK" if count == expected else "ERROR"
        ok &= count == expected
        rows.append((table.name, str(count), str(expected), mark))
    print_table(("Tabla", "Filas", "Esperadas", ""), rows)

    queue_ids = s.scalars(
        select(Ticket.id)
        .where(Ticket.org_id == out.nexo_org_id, Ticket.status == STATUS_PENDING)
        .order_by(Ticket.priority_rank, Ticket.created_at, Ticket.id)
    ).all()
    queue = [out.ticket_labels[i] for i in queue_ids]
    queue_ok = queue == EXPECTED_NEXO_QUEUE
    ok &= queue_ok
    print(f"\nOrden de Pendientes en Nexo: {' → '.join(queue)}  "
          f"({'OK' if queue_ok else 'ERROR: se esperaba ' + ' → '.join(EXPECTED_NEXO_QUEUE)})")
    return ok


def print_secrets(out: SeedOutput) -> None:
    print("\n" + "=" * 78)
    print("GUARDA ESTOS DATOS AHORA. No se volverán a mostrar ni se guardan en ningún archivo.")
    print("Si se pierden: docker compose down -v, up -d, alembic upgrade head y otra semilla.")
    print("=" * 78 + "\n")
    print("Usuarios")
    print_table(
        ("Organización", "Correo", "Rol", "Contraseña"),
        [(org, email, role, pw) for org, email, role, pw in out.users],
    )
    print("\n(pedro@nexo.test está inactivo: su contraseña no permite entrar.)\n")
    print("Credenciales de integración  (Authorization: Bearer <credencial>)")
    print_table(("Organización", "Empresa cliente", "Nombre", "Credencial"), out.credentials)
    print()


# -------------------------------------------------------------------------- main


def main() -> int:
    parser = argparse.ArgumentParser(description="Carga la semilla de datos ficticios.")
    parser.add_argument(
        "--verificar",
        action="store_true",
        help="carga todo en una transacción, la deshace y solo imprime conteos (sin secretos)",
    )
    args = parser.parse_args()

    settings = SeedSettings()
    chat_id, chat_fake = read_telegram_id(
        "TELEGRAM_CHAT_ID", settings.telegram_chat_id, PLACEHOLDER_CHAT_ID, args.verificar
    )
    agent_tg_id, agent_fake = read_telegram_id(
        "TELEGRAM_AGENT_USER_ID", settings.telegram_agent_user_id,
        PLACEHOLDER_AGENT_TG_USER_ID, args.verificar,
    )

    with Session(engine) as s:
        try:
            if s.scalar(select(func.count()).select_from(Organization)):
                raise SeedError(
                    "La base ya tiene datos. La semilla solo se ejecuta sobre una base recién "
                    "migrada: docker compose down -v, up -d y alembic upgrade head."
                )
            out = load_seed(s, chat_id, agent_tg_id)

            if args.verificar:
                print("Modo --verificar: todo se deshace al final; no se muestran secretos.")
                for name, fake in (("TELEGRAM_CHAT_ID", chat_fake),
                                   ("TELEGRAM_AGENT_USER_ID", agent_fake)):
                    if fake:
                        print(f"  Aviso: {name} no está definido; se usó un valor ficticio.")
                print()
                ok = verify(s, out)
                s.rollback()
                print("\nTransacción deshecha: la base quedó como estaba.")
                print("Resultado:", "OK" if ok else "ERROR")
                return 0 if ok else 1

            s.commit()
        except SQLAlchemyError as exc:
            s.rollback()
            # Solo el mensaje del motor: nunca los parámetros de la sentencia.
            detail = getattr(exc, "orig", None) or exc.__class__.__name__
            raise SeedError(f"Error de base de datos: {detail}") from None

    print_secrets(out)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SeedError as error:
        print(f"Error: {error}", file=sys.stderr)
        sys.exit(2)
