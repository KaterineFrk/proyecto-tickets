"""Crear solicitudes desde el panel (HU-02)."""

import pytest
from sqlalchemy import func, select

from app.models import Ticket, TicketEvent
from tests.conftest import session_headers

VALID = {
    "title": "  Impresora sin conexión  ",
    "description": "No imprime desde esta mañana.",
    "priority": "ALTA",
    "external_reference": "  OT-77 ",
}


def count(db, model) -> int:
    db.expire_all()
    return db.scalar(select(func.count()).select_from(model))


def test_admin_crea_solicitud_pendiente_sin_responsable(client, data, db):
    headers = session_headers(client, data.admin)

    response = client.post("/tickets", json={**VALID, "client_company_id": data.company_a},
                           headers=headers)

    assert response.status_code == 201
    body = response.json()
    assert response.headers["Location"] == f"/tickets/{body['id']}"
    assert body["status"] == "PENDIENTE"
    assert body["assignee"] is None
    assert body["title"] == "Impresora sin conexión"  # espacios extremos recortados
    assert body["external_reference"] == "OT-77"
    assert body["client_company"] == {"id": data.company_a, "name": "Cliente A"}
    assert body["origin"] == {
        "type": "USUARIO",
        "creator": {"kind": "USUARIO", "id": data.admin.id, "name": data.admin.full_name},
    }
    assert body["telegram"] == {"status": "PENDIENTE", "synced": False, "last_error": None,
                                "simulated": False}
    assert [e["type"] for e in body["history"]] == ["CREACION"]
    assert body["created_at"].endswith("Z")
    assert count(db, Ticket) == 1 and count(db, TicketEvent) == 1


def test_admin_puede_crear_para_las_dos_empresas_de_su_organizacion(client, data):
    headers = session_headers(client, data.admin)
    for company in (data.company_a, data.company_a2):
        response = client.post("/tickets", json={**VALID, "client_company_id": company},
                               headers=headers)
        assert response.status_code == 201


def test_agente_no_puede_crear(client, data, db):
    response = client.post("/tickets", json={**VALID, "client_company_id": data.company_a},
                           headers=session_headers(client, data.agent))
    assert response.status_code == 403
    assert count(db, Ticket) == 0


def test_sin_sesion_401_y_credencial_de_integracion_tampoco_sirve(client, data):
    payload = {**VALID, "client_company_id": data.company_a}
    assert client.post("/tickets", json=payload).status_code == 401
    assert client.post("/tickets", json=payload,
                       headers={"Authorization": f"Bearer {data.cred.token}"}).status_code == 401


def test_empresa_de_otra_organizacion_e_inexistente_mismo_404(client, data, db):
    headers = session_headers(client, data.admin)

    other_org = client.post("/tickets", json={**VALID, "client_company_id": data.company_b},
                            headers=headers)
    missing = client.post("/tickets", json={**VALID, "client_company_id": 999999},
                          headers=headers)

    assert other_org.status_code == missing.status_code == 404
    assert other_org.json() == missing.json()
    assert count(db, Ticket) == 0


@pytest.mark.parametrize(
    ("change", "field"),
    [
        ({"client_company_id": None}, "client_company_id"),  # omitida (se elimina abajo)
        ({"title": "   "}, "title"),
        ({"title": "x" * 121}, "title"),
        ({"description": ""}, "description"),
        ({"description": "x" * 4001}, "description"),
        ({"external_reference": "x" * 201}, "external_reference"),
        ({"priority": "Alta"}, "priority"),
        ({"priority": "URGENTE"}, "priority"),
        ({"client_company_id": "1"}, "client_company_id"),  # estricto: sin conversión
        ({"client_company_id": 0}, "client_company_id"),
        ({"title": "con\x00nul"}, "title"),
        ({"estado": "RESUELTA"}, "estado"),  # campo extra: no se elige estado
        ({"assignee_id": 1}, "assignee_id"),  # campo extra: no se elige responsable
    ],
)
def test_datos_invalidos_422_sin_registros_parciales(client, data, db, change, field):
    payload = {**VALID, "client_company_id": data.company_a, **change}
    if change.get("client_company_id", 1) is None:
        del payload["client_company_id"]

    response = client.post("/tickets", json=payload, headers=session_headers(client, data.admin))

    assert response.status_code == 422
    assert field in [d["campo"] for d in response.json()["error"]["details"]]
    assert count(db, Ticket) == 0 and count(db, TicketEvent) == 0


def test_limites_exactos_se_aceptan_y_referencia_vacia_es_ausente(client, data):
    payload = {
        "client_company_id": data.company_a,
        "title": "t" * 120,
        "description": "🙂" * 4000,  # 4000 caracteres de 4 bytes
        "priority": "BAJA",
        "external_reference": "   ",
    }

    response = client.post("/tickets", json=payload, headers=session_headers(client, data.admin))

    assert response.status_code == 201
    assert response.json()["external_reference"] is None
    assert len(response.json()["description"]) == 4000


def test_textos_se_devuelven_como_texto_plano(client, data):
    payload = {**VALID, "client_company_id": data.company_a,
               "title": "<script>alert(1)</script>"}

    response = client.post("/tickets", json=payload, headers=session_headers(client, data.admin))

    assert response.json()["title"] == "<script>alert(1)</script>"
    assert response.headers["content-type"].startswith("application/json")
