"""Idempotencia con peticiones simultáneas (commits reales, sin rollback por transacción)."""

import threading
import time
from concurrent.futures import ThreadPoolExecutor

from sqlalchemy import func, select

from app.db import SessionLocal
from app.idempotency import payload_hash
from app.models import IdempotencyKey, Ticket, TicketEvent
from app.models.base import utc_now
from app.tickets import repository
from tests.conftest import integration_headers

URL = "/integracion/tickets"
PAYLOAD = {"title": "Concurrente", "description": "Dos a la vez.", "priority": "ALTA"}
KEY = "carrera-1"


def counts(db) -> tuple[int, int, int]:
    db.expire_all()
    return tuple(
        db.scalar(select(func.count()).select_from(model))
        for model in (Ticket, TicketEvent, IdempotencyKey)
    )


def _open_competing_transaction(data, payload: dict) -> tuple:
    """Otra "petición" que ya insertó ticket + evento + llave y AÚN no confirmó."""
    session = SessionLocal()
    now = utc_now()
    ticket_id = repository.insert_ticket(
        session, org_id=data.org_a, client_company_id=data.cred.company_id,
        title=payload["title"], description=payload["description"],
        priority=payload["priority"], external_reference=None, now=now,
        creator_credential_id=data.cred.id,
    )
    repository.insert_idempotency_key(
        session, org_id=data.org_a, credential_id=data.cred.id, request_key=KEY,
        payload_hash=payload_hash(title=payload["title"], description=payload["description"],
                                  priority=payload["priority"], external_reference=None),
        ticket_id=ticket_id, now=now,
    )
    return session, ticket_id


def _post_in_thread(client, data, payload: dict) -> tuple[threading.Thread, dict]:
    result: dict = {}

    def run() -> None:
        result["response"] = client.post(URL, json=payload,
                                         headers=integration_headers(data.cred, KEY))

    thread = threading.Thread(target=run)
    thread.start()
    return thread, result


def test_segunda_peticion_espera_y_devuelve_la_existente(client, data, db):
    session, ticket_id = _open_competing_transaction(data, PAYLOAD)
    try:
        thread, result = _post_in_thread(client, data, PAYLOAD)
        time.sleep(1.0)  # la petición queda esperando el bloqueo de la llave única
        waiting = thread.is_alive()
        session.commit()
    finally:
        session.close()  # siempre: un bloqueo abierto trabaría la prueba siguiente
    thread.join(timeout=10)

    assert waiting
    response = result["response"]
    assert response.status_code == 200
    assert response.headers["Idempotent-Replayed"] == "true"
    assert response.json()["id"] == ticket_id
    assert counts(db) == (1, 1, 1)  # el ticket de la segunda petición se deshizo entero


def test_segunda_peticion_con_otros_datos_recibe_409(client, data, db):
    session, _ = _open_competing_transaction(data, PAYLOAD)
    thread, result = _post_in_thread(client, data, {**PAYLOAD, "title": "Distinto"})
    time.sleep(1.0)

    session.commit()
    session.close()
    thread.join(timeout=10)

    assert result["response"].status_code == 409
    assert counts(db) == (1, 1, 1)


def test_si_la_primera_se_deshace_la_segunda_crea(client, data, db):
    session, _ = _open_competing_transaction(data, PAYLOAD)
    thread, result = _post_in_thread(client, data, PAYLOAD)
    time.sleep(1.0)

    session.rollback()
    session.close()
    thread.join(timeout=10)

    assert result["response"].status_code == 201
    assert counts(db) == (1, 1, 1)


def test_muchas_peticiones_simultaneas_crean_una_sola_solicitud(client, data, db):
    workers = 6
    barrier = threading.Barrier(workers)

    def post(_: int):
        barrier.wait()
        return client.post(URL, json=PAYLOAD, headers=integration_headers(data.cred, KEY))

    with ThreadPoolExecutor(max_workers=workers) as pool:
        responses = list(pool.map(post, range(workers)))

    statuses = sorted(r.status_code for r in responses)
    assert statuses == [200] * (workers - 1) + [201]
    assert len({r.json()["id"] for r in responses}) == 1
    assert counts(db) == (1, 1, 1)


def test_misma_clave_con_dos_credenciales_a_la_vez_crea_dos(client, data, db):
    """La deduplicación es por credencial: la misma clave en paralelo con dos credenciales
    distintas crea dos solicitudes, cada una visible solo para la suya (HU-03:54)."""
    barrier = threading.Barrier(2)

    def post(credential):
        barrier.wait()
        return client.post(URL, json=PAYLOAD, headers=integration_headers(credential, KEY))

    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = pool.map(post, [data.cred, data.cred_a2])

    assert (first.status_code, second.status_code) == (201, 201)
    assert first.json()["id"] != second.json()["id"]
    assert counts(db) == (2, 2, 2)
    own = client.get(f"{URL}/{second.json()['id']}", headers=integration_headers(data.cred))
    assert own.status_code == 404
