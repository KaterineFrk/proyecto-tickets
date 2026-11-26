"""Detalle del panel con historial, aislamiento y visibilidad de tg_last_error (HU-04, HU-08)."""

import pytest
from sqlalchemy import update

from app.models import Ticket
from tests.conftest import integration_headers, make_ticket, session_headers

NOT_FOUND = {"error": {"code": "no_encontrado", "message": "Recurso no encontrado."}}
TELEGRAM_ERROR = "Error 502 en https://api.telegram.org/bot123456:SECRETO/sendMessage"


def test_detalle_completo_con_historial_en_orden(client, data, db):
    ticket_id = make_ticket(db, org=data.org_a, company=data.company_a, creator_user=data.admin.id,
                            assignee=data.agent.id, resolved=True,
                            notes=("Primera nota.", "Segunda nota."))

    body = client.get(f"/tickets/{ticket_id}", headers=session_headers(client, data.agent2)).json()

    assert body["status"] == "RESUELTA"
    assert body["description"] == "Descripción"
    assert body["assignee"] == {"id": data.agent.id, "full_name": data.agent.full_name}
    assert body["taken_at"].endswith("Z") and body["resolved_at"].endswith("Z")
    assert body["resolution_comment"] == "Resuelto."
    assert [(e["type"], e["body"]) for e in body["history"]] == [
        ("CREACION", None), ("TOMA", None), ("NOTA", "Primera nota."),
        ("NOTA", "Segunda nota."), ("RESOLUCION", None),
    ]
    assert body["history"][0]["actor"] == {"kind": "USUARIO", "id": data.admin.id,
                                           "name": data.admin.full_name}
    times = [e["created_at"] for e in body["history"]]
    assert times == sorted(times)


def test_detalle_de_ticket_creado_por_integracion_desde_el_panel(client, data, db):
    ticket_id = make_ticket(db, org=data.org_a, company=data.company_a, creator_cred=data.cred.id)

    body = client.get(f"/tickets/{ticket_id}", headers=session_headers(client, data.admin)).json()

    assert body["origin"] == {"type": "INTEGRACION",
                              "creator": {"kind": "CREDENCIAL", "id": data.cred.id, "name": "Activa"}}


def test_otra_organizacion_e_inexistente_mismo_404(client, data, db):
    foreign = make_ticket(db, org=data.org_b, company=data.company_b, creator_user=data.admin_b.id)

    for account in (data.admin, data.agent):
        headers = session_headers(client, account)
        other = client.get(f"/tickets/{foreign}", headers=headers)
        missing = client.get("/tickets/999999", headers=headers)
        assert other.status_code == missing.status_code == 404
        assert other.json() == missing.json() == NOT_FOUND


@pytest.mark.parametrize("path", ["/tickets/abc", "/tickets/0", "/tickets/-1",
                                  f"/tickets/{2**63}"])
def test_id_invalido_422(client, data, path):
    assert client.get(path, headers=session_headers(client, data.agent)).status_code == 422


def test_sin_sesion_401_antes_que_404_o_422(client, data):
    assert client.get("/tickets/999999").status_code == 401
    assert client.get("/tickets/abc").status_code == 401


def test_tg_last_error_solo_para_admin(client, data, db):
    ticket_id = make_ticket(db, org=data.org_a, company=data.company_a, creator_user=data.admin.id)
    db.execute(update(Ticket).where(Ticket.id == ticket_id).values(
        tg_sync_status="FALLIDO", tg_last_error=TELEGRAM_ERROR))
    db.commit()

    admin = client.get(f"/tickets/{ticket_id}", headers=session_headers(client, data.admin))
    agent = client.get(f"/tickets/{ticket_id}", headers=session_headers(client, data.agent))
    listed = client.get("/tickets", headers=session_headers(client, data.admin))

    assert admin.json()["telegram"] == {"status": "FALLIDO", "synced": False,
                                        "last_error": TELEGRAM_ERROR, "simulated": False}
    assert agent.json()["telegram"] == {"status": "FALLIDO", "synced": False, "last_error": None,
                                        "simulated": False}
    assert "SECRETO" not in agent.text
    assert "SECRETO" not in listed.text  # la lista nunca incluye el error


def test_integracion_nunca_ve_tg_last_error(client, data, db):
    ticket_id = make_ticket(db, org=data.org_a, company=data.company_a, creator_cred=data.cred.id)
    db.execute(update(Ticket).where(Ticket.id == ticket_id).values(
        tg_sync_status="FALLIDO", tg_last_error=TELEGRAM_ERROR))
    db.commit()

    detail = client.get(f"/integracion/tickets/{ticket_id}", headers=integration_headers(data.cred))
    listed = client.get("/integracion/tickets", headers=integration_headers(data.cred))

    assert detail.status_code == 200
    assert "telegram" not in detail.json()
    assert "SECRETO" not in detail.text and "SECRETO" not in listed.text
