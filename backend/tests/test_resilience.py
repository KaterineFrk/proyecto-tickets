"""Tamaño del cuerpo (413), fallos de base de datos (503/500), deadlock y orden de validación."""

import json

import pymysql
import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import OperationalError

from app.models import Ticket, TicketEvent
from app.tickets import repository
from tests.conftest import integration_headers, session_headers

PAYLOAD = {"title": "T", "description": "D", "priority": "NORMAL"}


def counts(db) -> tuple[int, int]:
    db.expire_all()
    return tuple(db.scalar(select(func.count()).select_from(m)) for m in (Ticket, TicketEvent))


def db_error(code: int, message: str) -> OperationalError:
    return OperationalError("INSERT ...", {}, pymysql.err.OperationalError(code, message))


# ---------------------------------------------------------------------------- 413


def test_cuerpo_mayor_de_64_kib_413(client, data, db):
    big = {**PAYLOAD, "client_company_id": data.company_a, "description": "x" * 70_000}

    response = client.post("/tickets", json=big, headers=session_headers(client, data.admin))

    assert response.status_code == 413
    assert response.json()["error"]["code"] == "cuerpo_demasiado_grande"
    assert counts(db) == (0, 0)


def test_cuerpo_en_trozos_sin_content_length_tambien_413(client, data):
    raw = json.dumps({**PAYLOAD, "description": "x" * 70_000}).encode()

    def chunks():
        for i in range(0, len(raw), 8192):
            yield raw[i:i + 8192]

    headers = {**integration_headers(data.cred, "k-1"), "Content-Type": "application/json"}
    response = client.post("/integracion/tickets", content=chunks(), headers=headers)

    assert response.status_code == 413


def test_cuerpo_grande_pero_valido_se_acepta(client, data):
    payload = {**PAYLOAD, "client_company_id": data.company_a, "description": "🙂" * 4000}
    response = client.post("/tickets", json=payload, headers=session_headers(client, data.admin))
    assert response.status_code == 201


# -------------------------------------------------------------- fallos de la base


@pytest.mark.parametrize(
    ("code", "message"),
    [(1205, "Lock wait timeout exceeded; try restarting transaction"),
     (2013, "Lost connection to MySQL server during query")],
)
def test_bloqueo_vencido_o_conexion_perdida_503_generico(client, data, db, monkeypatch, code, message):
    def fail(*args, **kwargs):
        raise db_error(code, message)

    monkeypatch.setattr(repository, "insert_ticket", fail)
    payload = {**PAYLOAD, "client_company_id": data.company_a}

    response = client.post("/tickets", json=payload, headers=session_headers(client, data.admin))

    assert response.status_code == 503
    assert response.json() == {"error": {
        "code": "base_no_disponible", "message": "El servicio no está disponible. Intenta de nuevo."
    }}
    assert message not in response.text and "INSERT" not in response.text
    assert counts(db) == (0, 0)


def test_otro_error_de_la_base_500_generico(client, data, monkeypatch):
    monkeypatch.setattr(repository, "insert_ticket",
                        lambda *a, **k: (_ for _ in ()).throw(db_error(4025, "CONSTRAINT x failed")))

    response = client.post("/tickets", json={**PAYLOAD, "client_company_id": data.company_a},
                           headers=session_headers(client, data.admin))

    assert response.status_code == 500
    assert "CONSTRAINT" not in response.text


def test_deadlock_se_reintenta_una_vez(client, data, db, monkeypatch):
    original = repository.insert_ticket
    calls = []

    def flaky(*args, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            raise db_error(1213, "Deadlock found when trying to get lock")
        return original(*args, **kwargs)

    monkeypatch.setattr(repository, "insert_ticket", flaky)

    response = client.post("/tickets", json={**PAYLOAD, "client_company_id": data.company_a},
                           headers=session_headers(client, data.admin))

    assert response.status_code == 201
    assert len(calls) == 2
    assert counts(db) == (1, 1)


def test_deadlock_repetido_503(client, data, db, monkeypatch):
    monkeypatch.setattr(repository, "insert_ticket",
                        lambda *a, **k: (_ for _ in ()).throw(db_error(1213, "Deadlock found")))

    response = client.post("/integracion/tickets", json=PAYLOAD,
                           headers=integration_headers(data.cred, "k-1"))

    assert response.status_code == 503
    assert "Deadlock" not in response.text
    assert counts(db) == (0, 0)


def test_fallo_a_mitad_no_deja_ticket_sin_llave(client, data, db, monkeypatch):
    """Si falla el INSERT de la llave, el ticket y su evento también se deshacen."""
    monkeypatch.setattr(repository, "insert_idempotency_key",
                        lambda *a, **k: (_ for _ in ()).throw(db_error(2013, "Lost connection")))

    response = client.post("/integracion/tickets", json=PAYLOAD,
                           headers=integration_headers(data.cred, "k-1"))

    assert response.status_code == 503
    assert counts(db) == (0, 0)


# ------------------------------------------------------------ orden de validación


def test_json_mal_formado_responde_422_antes_que_401_documentado(client):
    """Excepción documentada: FastAPI lee el JSON antes de resolver la autenticación."""
    response = client.post("/tickets", content=b"{no es json",
                           headers={"Content-Type": "application/json"})
    assert response.status_code == 422


def test_json_valido_con_datos_invalidos_401_y_luego_403_antes_que_422(client, data):
    assert client.post("/tickets", json={"title": ""}).status_code == 401
    response = client.post("/tickets", json={"title": ""},
                           headers=session_headers(client, data.agent))
    assert response.status_code == 403
