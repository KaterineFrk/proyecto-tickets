"""Rendimiento: índice usado por cada consulta (EXPLAIN real) y cero consultas N+1.

El optimizador puede preferir recorrer toda la tabla si tiene pocas filas, así que se
cargan ~300 solicitudes en dos organizaciones y se ejecuta ANALYZE TABLE antes de EXPLAIN.
Ejecutar con `pytest -s tests/test_query_plans.py` para ver los planes impresos.
"""

from datetime import datetime, timedelta

import pytest
from sqlalchemy import event, insert, text

from app.db import engine
from app.models import Ticket, TicketEvent
from app.models.ticket import PRIORITY_RANK
from app.tickets import repository
from app.tickets.pagination import IdCursor, QueueCursor
from app.tickets.scope import TicketScope
from tests.conftest import integration_headers, make_ticket, session_headers

BASE = datetime(2026, 11, 1, 8, 0, 0)


def _bulk_tickets(db, data, n_per_org: int = 150) -> None:
    rows, priorities = [], list(PRIORITY_RANK)
    orgs = [
        (data.org_a, data.company_a, data.admin.id, data.cred.id, [data.agent.id, data.agent2.id]),
        (data.org_b, data.company_b, data.admin_b.id, data.cred_b.id, [data.agent_b.id]),
    ]
    for org, company, admin, cred, agents in orgs:
        for i in range(n_per_org):
            priority = priorities[i % 3]
            created = BASE + timedelta(minutes=i)
            state = i % 3  # 0 pendiente, 1 en atención, 2 resuelta
            assignee = agents[i % len(agents)] if state else None
            by_cred = i % 4 == 0
            rows.append({
                "org_id": org, "client_company_id": company, "title": f"T{i}",
                "description": "D", "priority": priority, "priority_rank": PRIORITY_RANK[priority],
                "status": ["PENDIENTE", "EN_ATENCION", "RESUELTA"][state],
                "origin": "INTEGRACION" if by_cred else "USUARIO",
                "created_by_user_id": None if by_cred else admin,
                "created_by_credential_id": cred if by_cred else None,
                "assignee_id": assignee,
                "taken_at": created + timedelta(minutes=1) if state else None,
                "resolution_comment": "Ok" if state == 2 else None,
                "resolved_at": created + timedelta(minutes=2) if state == 2 else None,
                "created_at": created, "updated_at": created, "state_version": state + 1,
                "tg_sync_status": "PENDIENTE",
            })
    db.execute(insert(Ticket), rows)
    db.commit()
    # Historial realista: creación, toma, dos notas y resolución según el estado.
    events = []
    for r in db.execute(text(
        "SELECT id, org_id, status, assignee_id, created_by_user_id, created_by_credential_id,"
        " created_at, taken_at, resolved_at FROM tickets"
    )):
        events.append({"org_id": r.org_id, "ticket_id": r.id, "event_type": "CREACION",
                       "actor_user_id": r.created_by_user_id,
                       "actor_credential_id": r.created_by_credential_id,
                       "body": None, "created_at": r.created_at})
        if r.assignee_id:
            events.append({"org_id": r.org_id, "ticket_id": r.id, "event_type": "TOMA",
                           "actor_user_id": r.assignee_id, "actor_credential_id": None,
                           "body": None, "created_at": r.taken_at})
            for n in range(2):
                events.append({"org_id": r.org_id, "ticket_id": r.id, "event_type": "NOTA",
                               "actor_user_id": r.assignee_id, "actor_credential_id": None,
                               "body": f"Nota {n}", "created_at": r.taken_at})
        if r.resolved_at:
            events.append({"org_id": r.org_id, "ticket_id": r.id, "event_type": "RESOLUCION",
                           "actor_user_id": r.assignee_id, "actor_credential_id": None,
                           "body": None, "created_at": r.resolved_at})
    db.execute(insert(TicketEvent), events)
    db.commit()
    db.execute(text("ANALYZE TABLE tickets, ticket_events"))


def explain(stmt) -> list[dict]:
    compiled = stmt.compile(dialect=engine.dialect)
    with engine.connect() as conn:
        result = conn.exec_driver_sql("EXPLAIN " + str(compiled), compiled.params)
        return [dict(row._mapping) for row in result]


def plan_for(rows: list[dict], table: str) -> dict:
    return next(r for r in rows if r["table"] == table)


def show(title: str, rows: list[dict]) -> None:
    print(f"\n=== {title} ===")
    for r in rows:
        print(f"  table={r['table']} type={r['type']} key={r['key']} "
              f"ref={r['ref']} rows={r['rows']} Extra={r['Extra']}")


def test_planes_de_las_consultas_principales(db, data):
    _bulk_tickets(db, data)
    panel = TicketScope(org_id=data.org_a)
    integration = TicketScope(org_id=data.org_a, credential_id=data.cred.id,
                              client_company_id=data.company_a)
    cursor = QueueCursor(priority_rank=2, created_at=BASE + timedelta(minutes=40), id=40)
    ticket_id = db.execute(text("SELECT MIN(id) FROM tickets WHERE org_id = :o"),
                           {"o": data.org_a}).scalar()

    cases = {
        "Pendientes (primera página)":
            repository.queue_statement(panel, status="PENDIENTE", limit=20),
        "Pendientes (con cursor)":
            repository.queue_statement(panel, status="PENDIENTE", limit=20, cursor=cursor),
        "Mis solicitudes":
            repository.queue_statement(panel, status="EN_ATENCION", limit=20,
                                       assignee_id=data.agent.id),
        "Lista de integración":
            repository.integration_list_statement(integration, limit=20),
        "Lista de integración (con cursor)":
            repository.integration_list_statement(integration, limit=20, cursor=IdCursor(200)),
        "Detalle": repository.detail_statement(panel, ticket_id),
        "Historial": repository.history_statement(panel, ticket_id),
    }
    plans = {title: explain(stmt) for title, stmt in cases.items()}
    for title, rows in plans.items():
        show(title, rows)

    def no_filesort(row: dict) -> bool:
        return "filesort" not in (row["Extra"] or "")

    for title in ("Pendientes (primera página)", "Pendientes (con cursor)"):
        t = plan_for(plans[title], "tickets")
        assert t["key"] == "ix_tickets_queue" and no_filesort(t), title
    t = plan_for(plans["Mis solicitudes"], "tickets")
    assert t["key"] == "ix_tickets_assignee" and no_filesort(t)
    for title in ("Lista de integración", "Lista de integración (con cursor)"):
        t = plan_for(plans[title], "tickets")
        assert t["key"] == "ix_tickets_credential" and no_filesort(t), title
    t = plan_for(plans["Detalle"], "tickets")
    assert t["type"] == "const" and t["key"] in ("PRIMARY", "uq_tickets_org_id")
    e = plan_for(plans["Historial"], "ticket_events")
    assert e["key"] == "ix_ticket_events_history" and no_filesort(e)
    # Las uniones van por clave primaria (eq_ref) o se resuelven como constante (const:
    # empresa fija en la lista de integración, responsable nulo en el detalle). Nunca un
    # recorrido completo (ALL) ni de índice completo (index).
    for title, rows in plans.items():
        for row in rows:
            if row["table"] not in ("tickets", "ticket_events"):
                assert row["type"] in ("eq_ref", "const"), (title, row)
                # El destino de Telegram se une por su clave única org_id.
                assert row["key"] in ("PRIMARY", "uq_telegram_destinations_org", None), (title, row)


@pytest.fixture
def sql_counter():
    statements: list[str] = []

    def before(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", before)
    yield statements
    event.remove(engine, "before_cursor_execute", before)


def test_sin_consultas_n_mas_1(client, data, db, sql_counter):
    for i in range(10):
        make_ticket(db, org=data.org_a, company=data.company_a if i % 2 else data.company_a2,
                    creator_user=data.admin.id, assignee=data.agent.id, notes=("n1", "n2"))
    for _ in range(5):
        make_ticket(db, org=data.org_a, company=data.company_a, creator_cred=data.cred.id)
    headers = session_headers(client, data.agent)
    ticket_id = db.execute(text("SELECT MAX(id) FROM tickets WHERE created_by_user_id IS NOT NULL")).scalar()

    def count(fn) -> int:
        sql_counter.clear()
        response = fn()
        assert response.status_code == 200, response.text
        return len([s for s in sql_counter if not s.lstrip().upper().startswith(("ROLLBACK", "COMMIT"))])

    # 1 consulta de autenticación + 1 (lista) o + 2 (detalle e historial), sin importar
    # cuántas filas, empresas, responsables o eventos haya.
    assert count(lambda: client.get("/tickets", params={"estado": "EN_ATENCION"}, headers=headers)) == 2
    assert count(lambda: client.get("/tickets/mias", headers=headers)) == 2
    assert count(lambda: client.get(f"/tickets/{ticket_id}", headers=headers)) == 3
    assert count(lambda: client.get("/integracion/tickets", headers=integration_headers(data.cred))) == 2


def test_planes_de_las_acciones(db, data):
    """Ámbito, bloqueo y UPDATE de toma y resolución: todos por clave primaria (una fila)."""
    _bulk_tickets(db, data)
    pending_id = db.execute(text(
        "SELECT MIN(id) FROM tickets WHERE org_id = :o AND status = 'PENDIENTE'"),
        {"o": data.org_a}).scalar()
    in_progress_id = db.execute(text(
        "SELECT MIN(id) FROM tickets WHERE org_id = :o AND status = 'EN_ATENCION'"),
        {"o": data.org_a}).scalar()
    panel = TicketScope(org_id=data.org_a)
    now = BASE + timedelta(days=1)

    cases = {
        "Ámbito (sin bloqueo)": repository.scope_statement(panel, pending_id),
        "Bloqueo FOR UPDATE": repository.lock_statement(data.org_a, pending_id),
        "UPDATE de toma": repository.take_statement(
            org_id=data.org_a, ticket_id=pending_id, assignee_id=data.agent.id, now=now),
        "UPDATE de resolución": repository.resolve_statement(
            org_id=data.org_a, ticket_id=in_progress_id, assignee_id=data.agent.id,
            comment="Ok", now=now),
    }
    for title, stmt in cases.items():
        rows = explain(stmt)
        show(title, rows)
        t = plan_for(rows, "tickets")
        assert t["key"] == "PRIMARY", title
        assert t["type"] in ("const", "range"), title
        assert int(t["rows"]) == 1, title
