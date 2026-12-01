"""Concurrencia real de tomar, anotar y resolver (commits reales, varios hilos)."""

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager

from sqlalchemy import func, select, text

from app.db import SessionLocal
from app.models import TicketEvent, User
from app.models.auth import ROLE_AGENT
from app.models.base import utc_now
from app.models.ticket import EVENT_RESOLVED, EVENT_TAKEN
from app.security import generate_password, hash_password
from app.tickets import repository
from tests.conftest import Account, make_ticket, session_headers


def extra_agents(db, data, n: int) -> list[Account]:
    accounts = []
    for i in range(n):
        password = generate_password()
        user = User(org_id=data.org_a, email=f"extra{i}@a.test", full_name=f"Extra {i}",
                    role=ROLE_AGENT, password_hash=hash_password(password), is_active=True,
                    created_at=utc_now())
        db.add(user)
        db.flush()
        accounts.append(Account(user.id, user.email, password, ROLE_AGENT, user.full_name))
    db.commit()
    return accounts


@contextmanager
def held_row_lock(ticket_id: int):
    """Otra transacción que mantiene bloqueada la fila del ticket. Se cierra SIEMPRE (si
    una aserción falla, un bloqueo abierto trabaría el DROP DATABASE de la prueba siguiente)."""
    holder = SessionLocal()
    try:
        holder.execute(text("SELECT id FROM tickets WHERE id = :id FOR UPDATE"), {"id": ticket_id})
        yield holder
    finally:
        holder.rollback()
        holder.close()


def count_events(db, ticket_id: int, event_type: str) -> int:
    db.rollback()  # foto nueva (REPEATABLE READ)
    return db.scalar(select(func.count()).select_from(TicketEvent).where(
        TicketEvent.ticket_id == ticket_id, TicketEvent.event_type == event_type))


def in_parallel(calls):
    barrier = threading.Barrier(len(calls))

    def run(call):
        barrier.wait()
        return call()

    with ThreadPoolExecutor(max_workers=len(calls)) as pool:
        return list(pool.map(run, calls))


def test_n_agentes_toman_a_la_vez_exactamente_uno_gana(client, data, db):
    ticket_id = make_ticket(db, org=data.org_a, company=data.company_a, creator_user=data.admin.id)
    agents = extra_agents(db, data, 8)
    headers = {a.id: session_headers(client, a) for a in agents}

    responses = in_parallel([
        (lambda h=headers[a.id]: client.post(f"/tickets/{ticket_id}/tomar", headers=h))
        for a in agents
    ])

    winners = [r for r in responses if r.status_code == 200]
    losers = [r for r in responses if r.status_code == 409]
    assert len(winners) == 1 and len(losers) == 7
    winner = winners[0].json()["assignee"]
    for loser in losers:
        assert loser.json()["error"]["code"] == "ya_tomada"
        assert loser.json()["error"]["data"]["assignee"] == winner
    assert count_events(db, ticket_id, EVENT_TAKEN) == 1


def test_el_mismo_agente_toma_cinco_veces_a_la_vez(client, data, db):
    ticket_id = make_ticket(db, org=data.org_a, company=data.company_a, creator_user=data.admin.id)
    headers = session_headers(client, data.agent)

    responses = in_parallel([
        (lambda: client.post(f"/tickets/{ticket_id}/tomar", headers=headers)) for _ in range(5)
    ])

    assert [r.status_code for r in responses] == [200] * 5
    assert sum("Idempotent-Replayed" in r.headers for r in responses) == 4
    assert count_events(db, ticket_id, EVENT_TAKEN) == 1


def test_toma_contra_toma_entre_organizaciones(client, data, db):
    ticket_id = make_ticket(db, org=data.org_a, company=data.company_a, creator_user=data.admin.id)
    a, b = session_headers(client, data.agent), session_headers(client, data.agent_b)

    responses = in_parallel([
        lambda: client.post(f"/tickets/{ticket_id}/tomar", headers=a),
        lambda: client.post(f"/tickets/{ticket_id}/tomar", headers=b),
    ])

    assert [r.status_code for r in responses] == [200, 404]
    assert responses[0].json()["assignee"]["id"] == data.agent.id


def test_otra_organizacion_no_espera_el_bloqueo_de_un_ticket_ajeno(client, data, db):
    """Mientras alguien de A tiene bloqueada la fila, B recibe 404 de inmediato: la
    comprobación de ámbito no bloquea, así que el tiempo de espera no delata el ticket."""
    ticket_id = make_ticket(db, org=data.org_a, company=data.company_a, creator_user=data.admin.id)
    b = session_headers(client, data.agent_b)
    with held_row_lock(ticket_id):
        start = time.monotonic()
        response = client.post(f"/tickets/{ticket_id}/tomar", headers=b)
        elapsed = time.monotonic() - start

    assert response.status_code == 404
    assert elapsed < 1.0


def test_determinista_quien_espera_el_bloqueo_ve_al_ganador(client, data, db):
    ticket_id = make_ticket(db, org=data.org_a, company=data.company_a, creator_user=data.admin.id)
    headers = session_headers(client, data.agent)
    result: dict = {}
    thread = threading.Thread(target=lambda: result.update(
        response=client.post(f"/tickets/{ticket_id}/tomar", headers=headers)))
    with held_row_lock(ticket_id) as holder:
        thread.start()
        time.sleep(1.0)
        waiting = thread.is_alive()  # debe estar esperando el bloqueo de la fila
        now = utc_now()  # la otra "petición" toma el ticket como agent2 y confirma
        repository.execute_update(holder, repository.take_statement(
            org_id=data.org_a, ticket_id=ticket_id, assignee_id=data.agent2.id, now=now))
        repository.insert_event(holder, org_id=data.org_a, ticket_id=ticket_id,
                                event_type=EVENT_TAKEN, actor_user_id=data.agent2.id,
                                created_at=now)
        holder.commit()
    thread.join(timeout=10)

    assert waiting
    response = result["response"]
    assert response.status_code == 409
    assert response.json()["error"]["data"]["assignee"]["id"] == data.agent2.id
    assert count_events(db, ticket_id, EVENT_TAKEN) == 1


def test_determinista_nota_en_espera_contra_resolucion(client, data, db):
    ticket_id = make_ticket(db, org=data.org_a, company=data.company_a, creator_user=data.admin.id,
                            assignee=data.agent.id)
    headers = session_headers(client, data.agent)
    result: dict = {}
    thread = threading.Thread(target=lambda: result.update(response=client.post(
        f"/tickets/{ticket_id}/notas", json={"body": "Tarde"}, headers=headers)))
    with held_row_lock(ticket_id) as holder:
        thread.start()
        time.sleep(1.0)
        waiting = thread.is_alive()
        now = utc_now()  # la resolución confirma primero
        repository.execute_update(holder, repository.resolve_statement(
            org_id=data.org_a, ticket_id=ticket_id, assignee_id=data.agent.id, comment="Ok",
            now=now))
        repository.insert_event(holder, org_id=data.org_a, ticket_id=ticket_id,
                                event_type=EVENT_RESOLVED, actor_user_id=data.agent.id,
                                created_at=now)
        holder.commit()
    thread.join(timeout=10)

    assert waiting
    assert result["response"].status_code == 409
    assert count_events(db, ticket_id, "NOTA") == 0


def test_nota_y_resolucion_simultaneas_nunca_dejan_nota_despues_de_resolver(client, data, db):
    headers = session_headers(client, data.agent)
    for i in range(15):
        ticket_id = make_ticket(db, org=data.org_a, company=data.company_a,
                                creator_user=data.admin.id, assignee=data.agent.id)
        note, resolve = in_parallel([
            lambda: client.post(f"/tickets/{ticket_id}/notas", json={"body": f"n{i}"},
                                headers=headers),
            lambda: client.post(f"/tickets/{ticket_id}/resolver", json={"comment": "Ok"},
                                headers=headers),
        ])
        assert resolve.status_code == 200
        assert note.status_code in (201, 409)
        db.rollback()
        history = list(db.scalars(select(TicketEvent.event_type).where(
            TicketEvent.ticket_id == ticket_id).order_by(TicketEvent.created_at, TicketEvent.id)))
        assert history[-1] == "RESOLUCION"
        assert history.count("NOTA") == (1 if note.status_code == 201 else 0)


def test_resolver_a_la_vez_con_el_mismo_comentario(client, data, db):
    """HU-07:123 con peticiones simultáneas: una sola resolución, las demás la repiten."""
    ticket_id = make_ticket(db, org=data.org_a, company=data.company_a,
                            creator_user=data.admin.id, assignee=data.agent.id)
    headers = session_headers(client, data.agent)

    responses = in_parallel([
        (lambda: client.post(f"/tickets/{ticket_id}/resolver", headers=headers,
                             json={"comment": "  Cambié el cable.  "}))
        for _ in range(5)
    ])

    assert [r.status_code for r in responses] == [200] * 5
    assert sum(r.headers.get("Idempotent-Replayed") == "true" for r in responses) == 4
    assert {r.json()["resolution_comment"] for r in responses} == {"Cambié el cable."}
    assert count_events(db, ticket_id, EVENT_RESOLVED) == 1


def test_resolver_a_la_vez_con_comentarios_distintos(client, data, db):
    """Una gana; las demás reciben 409 resolucion_distinta y se conserva la ganadora."""
    ticket_id = make_ticket(db, org=data.org_a, company=data.company_a,
                            creator_user=data.admin.id, assignee=data.agent.id)
    headers = session_headers(client, data.agent)

    responses = in_parallel([
        (lambda i=i: client.post(f"/tickets/{ticket_id}/resolver", headers=headers,
                                 json={"comment": f"Versión {i}"}))
        for i in range(5)
    ])

    winners = [r for r in responses if r.status_code == 200]
    losers = [r for r in responses if r.status_code == 409]
    assert len(winners) == 1 and len(losers) == 4
    assert {r.json()["error"]["code"] for r in losers} == {"resolucion_distinta"}
    kept = winners[0].json()["resolution_comment"]
    db.rollback()
    stored = db.scalar(text("SELECT resolution_comment FROM tickets WHERE id = :id"), {"id": ticket_id})
    assert stored == kept
    assert count_events(db, ticket_id, EVENT_RESOLVED) == 1
