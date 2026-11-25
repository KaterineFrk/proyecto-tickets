"""Listas del panel: orden de Pendientes, Mis solicitudes, paginación y aislamiento (HU-04)."""

from datetime import datetime, timedelta

import pytest

from app.tickets.pagination import QueueCursor, encode_queue_cursor
from tests.conftest import make_ticket, session_headers

BASE = datetime(2026, 11, 20, 9, 0, 0)


def all_pages(client, url, headers, params=None, limit=2) -> list[int]:
    seen, cursor = [], None
    while True:
        query = {**(params or {}), "limit": limit, **({"cursor": cursor} if cursor else {})}
        response = client.get(url, params=query, headers=headers)
        assert response.status_code == 200, response.text
        page = response.json()
        seen += [t["id"] for t in page["items"]]
        cursor = page["next_cursor"]
        if cursor is None:
            return seen


def test_pendientes_en_orden_prioridad_creacion_id(client, data, db):
    t = lambda p, minutes: make_ticket(  # noqa: E731
        db, org=data.org_a, company=data.company_a, creator_user=data.admin.id,
        priority=p, created_at=BASE + timedelta(minutes=minutes),
    )
    baja_vieja = t("BAJA", 0)
    normal_nueva = t("NORMAL", 30)
    alta_nueva = t("ALTA", 20)
    normal_vieja = t("NORMAL", 10)
    alta_vieja = t("ALTA", 5)

    response = client.get("/tickets", headers=session_headers(client, data.agent))

    assert [i["id"] for i in response.json()["items"]] == [
        alta_vieja, alta_nueva, normal_vieja, normal_nueva, baja_vieja
    ]


def test_fila_del_listado_muestra_los_campos_de_hu04(client, data, db):
    ticket_id = make_ticket(db, org=data.org_a, company=data.company_a2,
                            creator_user=data.admin.id, assignee=data.agent.id)

    item = client.get("/tickets", params={"estado": "EN_ATENCION"},
                      headers=session_headers(client, data.admin)).json()["items"][0]

    assert item["id"] == ticket_id
    assert item["client_company"] == {"id": data.company_a2, "name": "Cliente A2"}
    assert item["assignee"] == {"id": data.agent.id, "full_name": data.agent.full_name}
    assert set(item) == {"id", "client_company", "title", "priority", "status",
                         "assignee", "created_at", "telegram"}
    assert item["telegram"] == {"status": "PENDIENTE", "synced": False}


def test_filtro_por_estado_y_estado_por_defecto(client, data, db):
    kw = {"org": data.org_a, "company": data.company_a, "creator_user": data.admin.id}
    pending = make_ticket(db, **kw)
    in_progress = make_ticket(db, **kw, assignee=data.agent.id)
    resolved = make_ticket(db, **kw, assignee=data.agent.id, resolved=True)
    headers = session_headers(client, data.admin)

    def ids(estado=None):
        params = {"estado": estado} if estado else {}
        return [i["id"] for i in client.get("/tickets", params=params, headers=headers).json()["items"]]

    assert ids() == [pending]
    assert ids("PENDIENTE") == [pending]
    assert ids("EN_ATENCION") == [in_progress]
    assert ids("RESUELTA") == [resolved]


def test_lista_vacia(client, data):
    body = client.get("/tickets", headers=session_headers(client, data.agent)).json()
    assert body == {"items": [], "next_cursor": None}


@pytest.mark.parametrize(
    "params",
    [{"estado": "TODAS"}, {"limit": 0}, {"limit": 51}, {"limit": "x"},
     {"cursor": "no-es-un-cursor"}, {"cursor": "x" * 600}],
)
def test_parametros_invalidos_422(client, data, params):
    response = client.get("/tickets", params=params, headers=session_headers(client, data.agent))
    assert response.status_code == 422


def test_cursor_de_otra_lista_422(client, data):
    cursor = encode_queue_cursor("estado:RESUELTA", QueueCursor(1, BASE, 1))
    response = client.get("/tickets", params={"estado": "PENDIENTE", "cursor": cursor},
                          headers=session_headers(client, data.agent))
    assert response.status_code == 422
    assert response.json()["error"]["details"] == [
        {"campo": "cursor", "mensaje": "cursor inválido o de otra lista"}
    ]


def test_limite_por_defecto_20(client, data, db):
    for _ in range(21):
        make_ticket(db, org=data.org_a, company=data.company_a, creator_user=data.admin.id)
    body = client.get("/tickets", headers=session_headers(client, data.agent)).json()
    assert len(body["items"]) == 20 and body["next_cursor"] is not None


# --------------------------------------------------------- paginación estable


def test_paginacion_estable_con_empates_de_prioridad_y_fecha(client, data, db):
    """Mismo priority_rank y mismo created_at: el desempate por id evita duplicados y saltos."""
    ids = [make_ticket(db, org=data.org_a, company=data.company_a, creator_user=data.admin.id,
                       priority="NORMAL", created_at=BASE) for _ in range(7)]
    ids += [make_ticket(db, org=data.org_a, company=data.company_a, creator_user=data.admin.id,
                        priority="ALTA", created_at=BASE) for _ in range(3)]
    expected = ids[7:] + ids[:7]  # ALTA primero; dentro de cada grupo, por id

    seen = all_pages(client, "/tickets", session_headers(client, data.agent))

    assert seen == expected
    assert len(seen) == len(set(seen))


def test_insertar_entre_paginas_no_duplica_ni_salta(client, data, db):
    ids = [make_ticket(db, org=data.org_a, company=data.company_a, creator_user=data.admin.id,
                       priority="NORMAL", created_at=BASE + timedelta(minutes=i)) for i in range(6)]
    headers = session_headers(client, data.agent)

    first = client.get("/tickets", params={"limit": 3}, headers=headers).json()
    # Llega una Alta nueva (quedaría antes del cursor) y una Normal más nueva (después).
    make_ticket(db, org=data.org_a, company=data.company_a, creator_user=data.admin.id,
                priority="ALTA", created_at=BASE + timedelta(hours=1))
    late = make_ticket(db, org=data.org_a, company=data.company_a, creator_user=data.admin.id,
                       priority="NORMAL", created_at=BASE + timedelta(hours=1))
    second =client.get("/tickets", params={"limit": 50, "cursor": first["next_cursor"]},
                        headers=headers).json()

    first_ids = [i["id"] for i in first["items"]]
    second_ids = [i["id"] for i in second["items"]]
    assert first_ids == ids[:3]
    assert second_ids == ids[3:] + [late]  # ninguno repetido ni perdido
    assert not set(first_ids) & set(second_ids)


# ------------------------------------------------------------- Mis solicitudes


def test_mis_solicitudes_solo_en_atencion_propias_de_ambas_empresas(client, data, db):
    kw = {"org": data.org_a, "creator_user": data.admin.id}
    mine_a = make_ticket(db, **kw, company=data.company_a, assignee=data.agent.id,
                         priority="NORMAL", created_at=BASE)
    mine_a2 = make_ticket(db, **kw, company=data.company_a2, assignee=data.agent.id,
                          priority="ALTA", created_at=BASE + timedelta(minutes=1))
    make_ticket(db, **kw, company=data.company_a, assignee=data.agent.id, resolved=True)
    make_ticket(db, **kw, company=data.company_a, assignee=data.agent2.id)  # de otro agente
    make_ticket(db, **kw, company=data.company_a)  # pendiente

    response = client.get("/tickets/mias", headers=session_headers(client, data.agent))

    assert [i["id"] for i in response.json()["items"]] == [mine_a2, mine_a]
    assert {i["client_company"]["id"] for i in response.json()["items"]} == {
        data.company_a, data.company_a2
    }


def test_mis_solicitudes_paginadas(client, data, db):
    ids = [make_ticket(db, org=data.org_a, company=data.company_a, creator_user=data.admin.id,
                       assignee=data.agent.id, created_at=BASE) for _ in range(5)]
    assert all_pages(client, "/tickets/mias", session_headers(client, data.agent)) == ids


def test_administrador_no_tiene_mis_solicitudes(client, data):
    response = client.get("/tickets/mias", headers=session_headers(client, data.admin))
    assert response.status_code == 403


# --------------------------------------------------------------------- aislamiento


@pytest.mark.parametrize("estado", ["PENDIENTE", "EN_ATENCION", "RESUELTA"])
def test_ninguna_lista_incluye_otra_organizacion(client, data, db, estado):
    kw_a = {"org": data.org_a, "company": data.company_a, "creator_user": data.admin.id}
    make_ticket(db, **kw_a)
    make_ticket(db, **kw_a, assignee=data.agent.id)
    make_ticket(db, **kw_a, assignee=data.agent.id, resolved=True)

    for account in (data.admin_b, data.agent_b):
        headers = session_headers(client, account)
        body = client.get("/tickets", params={"estado": estado}, headers=headers).json()
        assert body == {"items": [], "next_cursor": None}
    mine = client.get("/tickets/mias", headers=session_headers(client, data.agent_b)).json()
    assert mine["items"] == []


def test_cursor_de_otra_organizacion_no_revela_nada(client, data, db):
    for _ in range(3):
        make_ticket(db, org=data.org_a, company=data.company_a, creator_user=data.admin.id)
    cursor = client.get("/tickets", params={"limit": 1},
                        headers=session_headers(client, data.agent)).json()["next_cursor"]

    body = client.get("/tickets", params={"cursor": cursor},
                      headers=session_headers(client, data.agent_b)).json()

    assert body == {"items": [], "next_cursor": None}
