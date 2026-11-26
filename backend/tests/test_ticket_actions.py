"""Tomar, notas y resolver (HU-06, HU-07): reglas, permisos, orden de validación e historial."""

import pymysql
import pytest
from sqlalchemy import func, select, text, update
from sqlalchemy.exc import OperationalError

from app.models import Ticket, TicketEvent
from app.tickets import actions, repository
from app.tickets.domain import Actor, TicketConflict
from tests.conftest import integration_headers, make_ticket, session_headers

NOT_FOUND = {"error": {"code": "no_encontrado", "message": "Recurso no encontrado."}}


def ticket_row(db, ticket_id: int):
    # rollback (no solo expire_all): con REPEATABLE READ la transacción abierta de la
    # prueba seguiría viendo la foto anterior a la acción.
    db.rollback()
    return db.execute(select(Ticket).where(Ticket.id == ticket_id)).scalar_one()


def events(db, ticket_id: int) -> list[str]:
    db.rollback()
    return list(db.scalars(select(TicketEvent.event_type).where(TicketEvent.ticket_id == ticket_id)
                           .order_by(TicketEvent.created_at, TicketEvent.id)))


@pytest.fixture
def pending(db, data) -> int:
    return make_ticket(db, org=data.org_a, company=data.company_a, creator_user=data.admin.id)


@pytest.fixture
def in_progress(db, data) -> int:
    return make_ticket(db, org=data.org_a, company=data.company_a, creator_user=data.admin.id,
                       assignee=data.agent.id)


# ------------------------------------------------------------------------- tomar


def test_agente_toma_una_pendiente(client, data, db, pending):
    response = client.post(f"/tickets/{pending}/tomar", headers=session_headers(client, data.agent))

    assert response.status_code == 200
    assert "Idempotent-Replayed" not in response.headers
    body = response.json()
    assert body["status"] == "EN_ATENCION"
    assert body["assignee"] == {"id": data.agent.id, "full_name": data.agent.full_name}
    assert [e["type"] for e in body["history"]] == ["CREACION", "TOMA"]
    assert body["history"][1]["created_at"] == body["taken_at"]
    row = ticket_row(db, pending)
    assert row.state_version == 2 and row.assignee_id == data.agent.id


def test_toma_repetida_devuelve_la_asignacion_sin_evento(client, data, db, pending):
    headers = session_headers(client, data.agent)
    client.post(f"/tickets/{pending}/tomar", headers=headers)

    again = client.post(f"/tickets/{pending}/tomar", headers=headers)

    assert again.status_code == 200
    assert again.headers["Idempotent-Replayed"] == "true"
    assert events(db, pending) == ["CREACION", "TOMA"]
    assert ticket_row(db, pending).state_version == 2


def test_otro_agente_recibe_409_con_el_responsable(client, data, db, in_progress):
    response = client.post(f"/tickets/{in_progress}/tomar",
                           headers=session_headers(client, data.agent2))

    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == "ya_tomada"
    assert data.agent.full_name in error["message"]
    assert error["data"] == {"assignee": {"id": data.agent.id, "full_name": data.agent.full_name}}
    assert ticket_row(db, in_progress).assignee_id == data.agent.id


def test_tomar_una_resuelta_409_sin_cambios(client, data, db):
    resolved = make_ticket(db, org=data.org_a, company=data.company_a, creator_user=data.admin.id,
                           assignee=data.agent.id, resolved=True)

    for account in (data.agent, data.agent2):  # ni el responsable ni otro agente
        response = client.post(f"/tickets/{resolved}/tomar",
                               headers=session_headers(client, account))
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "ya_resuelta"
    assert ticket_row(db, resolved).status == "RESUELTA"
    assert events(db, resolved) == ["CREACION", "TOMA", "RESOLUCION"]


def test_administrador_no_puede_tomar(client, data, db, pending):
    response = client.post(f"/tickets/{pending}/tomar", headers=session_headers(client, data.admin))
    assert response.status_code == 403
    assert ticket_row(db, pending).status == "PENDIENTE"


@pytest.mark.parametrize("tg", ["SINCRONIZADO", "PENDIENTE", "FALLIDO"])
def test_toma_aplica_el_case_de_telegram(client, data, db, pending, tg, no_sync):
    values = {"tg_sync_status": tg}
    if tg == "SINCRONIZADO":
        values |= {"tg_synced_version": 1, "tg_chat_id": -100, "tg_message_id": 7}
    db.execute(update(Ticket).where(Ticket.id == pending).values(**values))
    db.commit()

    client.post(f"/tickets/{pending}/tomar", headers=session_headers(client, data.agent))

    expected = "PENDIENTE" if tg == "SINCRONIZADO" else tg
    assert ticket_row(db, pending).tg_sync_status == expected


# ------------------------------------------------------------------------- notas


def test_responsable_agrega_nota(client, data, db, in_progress):
    row = ticket_row(db, in_progress)  # se copian los valores: el objeto ORM se refresca luego
    before_version, before_tg, before_updated = row.state_version, row.tg_sync_status, row.updated_at
    response = client.post(f"/tickets/{in_progress}/notas", json={"body": "  Revisando cable.  "},
                           headers=session_headers(client, data.agent))

    assert response.status_code == 201
    note = response.json()["history"][-1]
    assert note["type"] == "NOTA" and note["body"] == "Revisando cable."
    assert note["actor"]["id"] == data.agent.id
    after = ticket_row(db, in_progress)
    assert after.status == "EN_ATENCION"
    assert after.state_version == before_version  # la nota no cambia la versión
    assert after.tg_sync_status == before_tg
    assert after.updated_at > before_updated


def test_dos_notas_iguales_son_dos_entradas(client, data, db, in_progress):
    headers = session_headers(client, data.agent)
    for _ in range(2):
        client.post(f"/tickets/{in_progress}/notas", json={"body": "Igual"}, headers=headers)
    assert events(db, in_progress).count("NOTA") == 2


@pytest.mark.parametrize("account_name", ["agent2", "admin"])
def test_nota_de_quien_no_es_responsable_403(client, data, db, in_progress, account_name):
    response = client.post(f"/tickets/{in_progress}/notas", json={"body": "x"},
                           headers=session_headers(client, getattr(data, account_name)))
    assert response.status_code == 403
    assert "NOTA" not in events(db, in_progress)


def test_nota_en_pendiente_403(client, data, pending):
    response = client.post(f"/tickets/{pending}/notas", json={"body": "x"},
                           headers=session_headers(client, data.agent))
    assert response.status_code == 403


def test_nota_en_resuelta_409(client, data, db):
    resolved = make_ticket(db, org=data.org_a, company=data.company_a, creator_user=data.admin.id,
                           assignee=data.agent.id, resolved=True)
    response = client.post(f"/tickets/{resolved}/notas", json={"body": "Tarde"},
                           headers=session_headers(client, data.agent))
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "no_admite_notas"


@pytest.mark.parametrize("payload", [{"body": ""}, {"body": "   "}, {"body": "x" * 4001},
                                     {"body": "a\x00b"}, {}, {"body": 5}, {"body": "x", "extra": 1}])
def test_nota_invalida_422(client, data, db, in_progress, payload):
    response = client.post(f"/tickets/{in_progress}/notas", json=payload,
                           headers=session_headers(client, data.agent))
    assert response.status_code == 422
    assert "NOTA" not in events(db, in_progress)


def test_nota_de_4000_caracteres_se_acepta(client, data, in_progress):
    response = client.post(f"/tickets/{in_progress}/notas", json={"body": "ñ" * 4000},
                           headers=session_headers(client, data.agent))
    assert response.status_code == 201


# ---------------------------------------------------------------------- resolver


def test_responsable_resuelve(client, data, db, in_progress):
    response = client.post(f"/tickets/{in_progress}/resolver",
                           json={"comment": "  Se cambió el cable.  "},
                           headers=session_headers(client, data.agent))

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "RESUELTA"
    assert body["resolution_comment"] == "Se cambió el cable."
    assert body["history"][-1]["type"] == "RESOLUCION"
    assert body["history"][-1]["created_at"] == body["resolved_at"]
    assert ticket_row(db, in_progress).state_version == 3


def test_resolucion_repetida_igual_devuelve_la_existente(client, data, db, in_progress):
    headers = session_headers(client, data.agent)
    client.post(f"/tickets/{in_progress}/resolver", json={"comment": "Listo"}, headers=headers)

    again = client.post(f"/tickets/{in_progress}/resolver", json={"comment": "  Listo "},
                        headers=headers)

    assert again.status_code == 200
    assert again.headers["Idempotent-Replayed"] == "true"
    assert events(db, in_progress).count("RESOLUCION") == 1


@pytest.mark.parametrize("other", ["Otro comentario", "listo", "Listo."])
def test_resolucion_con_otro_comentario_409_y_conserva_el_original(client, data, db, in_progress, other):
    headers = session_headers(client, data.agent)
    client.post(f"/tickets/{in_progress}/resolver", json={"comment": "Listo"}, headers=headers)

    response = client.post(f"/tickets/{in_progress}/resolver", json={"comment": other},
                           headers=headers)

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "resolucion_distinta"
    assert ticket_row(db, in_progress).resolution_comment == "Listo"
    assert events(db, in_progress).count("RESOLUCION") == 1


@pytest.mark.parametrize("account_name", ["agent2", "admin"])
def test_resolver_quien_no_es_responsable_403(client, data, db, in_progress, account_name):
    response = client.post(f"/tickets/{in_progress}/resolver", json={"comment": "x"},
                           headers=session_headers(client, getattr(data, account_name)))
    assert response.status_code == 403
    assert ticket_row(db, in_progress).status == "EN_ATENCION"


def test_resolver_sin_comentario_422(client, data, in_progress):
    for payload in ({}, {"comment": "  "}, {"comment": "x" * 4001}):
        response = client.post(f"/tickets/{in_progress}/resolver", json=payload,
                               headers=session_headers(client, data.agent))
        assert response.status_code == 422


def test_resolucion_aplica_el_case_de_telegram(client, data, db, in_progress, no_sync):
    db.execute(update(Ticket).where(Ticket.id == in_progress).values(
        tg_sync_status="SINCRONIZADO", tg_synced_version=2, tg_chat_id=-100, tg_message_id=7))
    db.commit()

    client.post(f"/tickets/{in_progress}/resolver", json={"comment": "Ok"},
                headers=session_headers(client, data.agent))

    row = ticket_row(db, in_progress)
    assert row.tg_sync_status == "PENDIENTE" and row.state_version == 3


def test_resuelta_sale_de_mis_solicitudes_y_aparece_en_resueltas(client, data, in_progress):
    headers = session_headers(client, data.agent)
    client.post(f"/tickets/{in_progress}/resolver", json={"comment": "Ok"}, headers=headers)

    mine = client.get("/tickets/mias", headers=headers).json()["items"]
    resolved = client.get("/tickets", params={"estado": "RESUELTA"}, headers=headers).json()["items"]
    assert mine == [] and [t["id"] for t in resolved] == [in_progress]


# ------------------------------------------------------- flujo completo e historial


def test_flujo_completo_deja_un_historial_coherente(client, data):
    admin, agent = session_headers(client, data.admin), session_headers(client, data.agent)
    ticket_id = client.post("/tickets", headers=admin, json={
        "client_company_id": data.company_a2, "title": "Etiquetas", "description": "No imprime",
        "priority": "ALTA"}).json()["id"]

    client.post(f"/tickets/{ticket_id}/tomar", headers=agent)
    client.post(f"/tickets/{ticket_id}/notas", json={"body": "Primera"}, headers=agent)
    client.post(f"/tickets/{ticket_id}/notas", json={"body": "Segunda"}, headers=agent)
    client.post(f"/tickets/{ticket_id}/resolver", json={"comment": "Hecho"}, headers=agent)
    body = client.get(f"/tickets/{ticket_id}", headers=admin).json()

    assert [(e["type"], e["body"]) for e in body["history"]] == [
        ("CREACION", None), ("TOMA", None), ("NOTA", "Primera"), ("NOTA", "Segunda"),
        ("RESOLUCION", None),
    ]
    times = [e["created_at"] for e in body["history"]]
    assert times == sorted(times)
    assert times[0] == body["created_at"]
    assert times[1] == body["taken_at"]
    assert times[-1] == body["resolved_at"]


# ------------------------------------------------- orden de validación y aislamiento


@pytest.mark.parametrize("action,payload", [("tomar", None), ("notas", {"body": "x"}),
                                            ("resolver", {"comment": "x"})])
def test_orden_401_404_403_409(client, data, db, action, payload):
    own = make_ticket(db, org=data.org_a, company=data.company_a, creator_user=data.admin.id,
                      assignee=data.agent.id, resolved=True)
    foreign = make_ticket(db, org=data.org_b, company=data.company_b, creator_user=data.admin_b.id,
                          assignee=data.agent_b.id)
    kwargs = {"json": payload} if payload else {}

    # 401: sin autenticación, aunque el ticket no exista.
    assert client.post(f"/tickets/999999/{action}", **kwargs).status_code == 401
    # 404 antes que 403: el Admin (sin permiso) sobre un ticket de otra organización.
    admin = session_headers(client, data.admin)
    other = client.post(f"/tickets/{foreign}/{action}", headers=admin, **kwargs)
    missing = client.post(f"/tickets/999999/{action}", headers=admin, **kwargs)
    assert other.status_code == missing.status_code == 404
    assert other.json() == missing.json() == NOT_FOUND
    # 403 antes que 409: el Admin sobre un ticket propio Resuelto.
    assert client.post(f"/tickets/{own}/{action}", headers=admin, **kwargs).status_code == 403
    # 409: el responsable sobre su ticket Resuelto (tomar o anotar; resolver con otro texto).
    agent = session_headers(client, data.agent)
    assert client.post(f"/tickets/{own}/{action}", headers=agent, **kwargs).status_code == 409


def test_otra_organizacion_no_puede_actuar(client, data, db, pending):
    headers = session_headers(client, data.agent_b)
    for action, payload in (("tomar", None), ("notas", {"body": "x"}),
                            ("resolver", {"comment": "x"})):
        response = client.post(f"/tickets/{pending}/{action}", headers=headers,
                               **({"json": payload} if payload else {}))
        assert response.status_code == 404
    assert ticket_row(db, pending).status == "PENDIENTE"


# ------------------------------------------------------------------- integraciones


@pytest.mark.parametrize("action,payload", [("tomar", None), ("notas", {"body": "x"}),
                                            ("resolver", {"comment": "x"})])
def test_integracion_valida_403_en_su_solicitud_y_404_fuera_de_su_ambito(
    client, data, db, action, payload
):
    own = make_ticket(db, org=data.org_a, company=data.company_a, creator_cred=data.cred.id)
    other_cred = make_ticket(db, org=data.org_a, company=data.company_a, creator_cred=data.cred_a2.id)
    from_panel = make_ticket(db, org=data.org_a, company=data.company_a, creator_user=data.admin.id)
    other_org = make_ticket(db, org=data.org_b, company=data.company_b, creator_cred=data.cred_b.id)
    kwargs = {"json": payload} if payload else {}
    headers = integration_headers(data.cred)

    assert client.post(f"/tickets/{own}/{action}", headers=headers, **kwargs).status_code == 403
    for foreign in (other_cred, from_panel, other_org, 999999):
        response = client.post(f"/tickets/{foreign}/{action}", headers=headers, **kwargs)
        assert response.status_code == 404
        assert response.json() == NOT_FOUND
    assert ticket_row(db, own).status == "PENDIENTE"


@pytest.mark.parametrize("token", ["0123456789ab_inventado-inventado-inventado", "basura", ""])
def test_token_invalido_o_ausente_401(client, data, pending, token):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    assert client.post(f"/tickets/{pending}/tomar", headers=headers).status_code == 401


def test_credencial_inactiva_401(client, data, db):
    own = make_ticket(db, org=data.org_a, company=data.company_a, creator_cred=data.cred.id)
    response = client.post(f"/tickets/{own}/tomar",
                           headers={"Authorization": f"Bearer {data.inactive_credential_token}"})
    assert response.status_code == 401


def test_usuario_desactivado_con_sesion_viva_401(client, data, db, pending):
    headers = session_headers(client, data.agent)
    db.execute(text("UPDATE users SET is_active = 0 WHERE id = :id"), {"id": data.agent.id})
    db.commit()
    assert client.post(f"/tickets/{pending}/tomar", headers=headers).status_code == 401


# --------------------------------------------------------------------- fallos


def _db_error(code: int) -> OperationalError:
    return OperationalError("UPDATE ...", {}, pymysql.err.OperationalError(code, "detalle interno"))


def test_bloqueo_vencido_503_sin_cambios(client, data, db, pending, monkeypatch):
    def fail(*a, **k):
        raise _db_error(1205)

    monkeypatch.setattr(repository, "lock_ticket", fail)
    response = client.post(f"/tickets/{pending}/tomar", headers=session_headers(client, data.agent))
    assert response.status_code == 503
    assert "detalle interno" not in response.text
    assert ticket_row(db, pending).status == "PENDIENTE"


def test_deadlock_en_la_toma_se_reintenta(client, data, db, pending, monkeypatch):
    original, calls = repository.lock_ticket, []

    def flaky(*a, **k):
        calls.append(1)
        if len(calls) == 1:
            raise _db_error(1213)
        return original(*a, **k)

    monkeypatch.setattr(repository, "lock_ticket", flaky)
    response = client.post(f"/tickets/{pending}/tomar", headers=session_headers(client, data.agent))
    assert response.status_code == 200 and len(calls) == 2
    assert events(db, pending) == ["CREACION", "TOMA"]


def test_fallo_al_insertar_el_evento_deshace_la_toma(client, data, db, pending, monkeypatch):
    def fail(*a, **k):
        raise _db_error(2013)

    monkeypatch.setattr(repository, "insert_event", fail)
    response = client.post(f"/tickets/{pending}/tomar", headers=session_headers(client, data.agent))

    assert response.status_code == 503
    row = ticket_row(db, pending)
    assert row.status == "PENDIENTE" and row.assignee_id is None and row.state_version == 1
    assert events(db, pending) == ["CREACION"]


# ---------------------------------------------------- servicio sin HTTP (bloque 5)


def test_take_ticket_sin_http_como_lo_usara_telegram(db, data, pending):
    ana = Actor(user_id=data.agent.id, org_id=data.org_a, role="AGENTE",
                full_name=data.agent.full_name)
    luis = Actor(user_id=data.agent2.id, org_id=data.org_a, role="AGENTE",
                 full_name=data.agent2.full_name)

    first = actions.take_ticket(db, ana, pending)
    repeat = actions.take_ticket(db, ana, pending)
    with pytest.raises(TicketConflict) as lost:
        actions.take_ticket(db, luis, pending)

    assert (first.outcome, first.state_version) == ("TOMADA", 2)
    assert (repeat.outcome, repeat.state_version) == ("YA_ERA_TUYA", 2)
    assert lost.value.code == "ya_tomada"
    assert lost.value.assignee == (data.agent.id, data.agent.full_name)
    assert db.scalar(select(func.count()).select_from(TicketEvent)
                     .where(TicketEvent.event_type == "TOMA")) == 1
