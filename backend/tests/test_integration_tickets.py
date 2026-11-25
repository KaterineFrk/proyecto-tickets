"""Crear y consultar solicitudes con credencial de integración (HU-03)."""

import pytest
from sqlalchemy import func, select

from app.models import IdempotencyKey, Ticket, TicketEvent
from tests.conftest import integration_headers, make_ticket, session_headers

URL = "/integracion/tickets"
PAYLOAD = {
    "title": "Pedido sin sincronizar",
    "description": "El pedido 55 no llegó a bodega.",
    "priority": "NORMAL",
    "external_reference": "PED-55",
}


def counts(db) -> tuple[int, int, int]:
    db.expire_all()
    return tuple(
        db.scalar(select(func.count()).select_from(model))
        for model in (Ticket, TicketEvent, IdempotencyKey)
    )


def test_crea_con_la_empresa_de_la_credencial_y_origen_integracion(client, data, db):
    response = client.post(URL, json=PAYLOAD, headers=integration_headers(data.cred, "k-1"))

    assert response.status_code == 201
    body = response.json()
    assert response.headers["Location"] == f"{URL}/{body['id']}"
    assert "Idempotent-Replayed" not in response.headers
    assert body["client_company"]["id"] == data.cred.company_id
    assert body["origin"] == {
        "type": "INTEGRACION",
        "creator": {"kind": "CREDENCIAL", "id": data.cred.id, "name": "Activa"},
    }
    assert body["status"] == "PENDIENTE" and body["assignee"] is None
    assert body["external_reference"] == "PED-55"
    assert "telegram" not in body  # las integraciones no ven Telegram
    assert counts(db) == (1, 1, 1)


def test_no_puede_elegir_empresa(client, data, db):
    response = client.post(URL, json={**PAYLOAD, "client_company_id": data.company_a2},
                           headers=integration_headers(data.cred, "k-1"))

    assert response.status_code == 422
    assert counts(db) == (0, 0, 0)


@pytest.mark.parametrize("key", [None, "", "con espacio", "x" * 101, "a/b", "k;1"])
def test_idempotency_key_ausente_o_invalida_422(client, data, db, key):
    headers = integration_headers(data.cred)
    if key is not None:
        headers["Idempotency-Key"] = key

    response = client.post(URL, json=PAYLOAD, headers=headers)

    assert response.status_code == 422
    assert "Idempotency-Key" in [d["campo"] for d in response.json()["error"]["details"]]
    assert counts(db) == (0, 0, 0)


def test_sesion_de_usuario_no_sirve_en_rutas_de_integracion(client, data):
    headers = {**session_headers(client, data.admin), "Idempotency-Key": "k-1"}
    assert client.post(URL, json=PAYLOAD, headers=headers).status_code == 401
    assert client.get(URL, headers=headers).status_code == 401


def test_credencial_invalida_401_antes_que_422(client, data):
    response = client.post(URL, json=PAYLOAD,
                           headers={"Authorization": "Bearer 0123456789ab_inventado-xxxxxxxxxxxxxxxx"})
    assert response.status_code == 401


# ------------------------------------------------------------------ idempotencia


def test_misma_clave_y_mismos_datos_devuelve_la_existente(client, data, db):
    first = client.post(URL, json=PAYLOAD, headers=integration_headers(data.cred, "k-1"))
    # Mismos datos tras normalizar: espacios extremos y referencia con espacios.
    again = client.post(
        URL,
        json={**PAYLOAD, "title": f"  {PAYLOAD['title']} ", "external_reference": " PED-55 "},
        headers=integration_headers(data.cred, "k-1"),
    )

    assert first.status_code == 201
    assert again.status_code == 200
    assert again.headers["Idempotent-Replayed"] == "true"
    assert again.json()["id"] == first.json()["id"]
    assert counts(db) == (1, 1, 1)  # sin otro ticket, evento ni llave


def test_repeticion_devuelve_el_estado_actual(client, data, db):
    ticket_id = client.post(URL, json=PAYLOAD, headers=integration_headers(data.cred, "k-1")).json()["id"]
    db.execute(Ticket.__table__.update().where(Ticket.id == ticket_id).values(
        status="EN_ATENCION", assignee_id=data.agent.id,
        taken_at=Ticket.created_at, state_version=2,
    ))
    db.commit()

    again = client.post(URL, json=PAYLOAD, headers=integration_headers(data.cred, "k-1"))

    assert again.status_code == 200
    assert again.json()["status"] == "EN_ATENCION"
    assert again.json()["assignee"]["id"] == data.agent.id


@pytest.mark.parametrize(
    "change",
    [{"title": "Otro título"}, {"priority": "ALTA"}, {"description": "Otra"},
     {"external_reference": "PED-56"}, {"external_reference": None}],
)
def test_misma_clave_con_otros_datos_409(client, data, db, change):
    client.post(URL, json=PAYLOAD, headers=integration_headers(data.cred, "k-1"))

    response = client.post(URL, json={**PAYLOAD, **change},
                           headers=integration_headers(data.cred, "k-1"))

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "clave_reutilizada"
    assert counts(db) == (1, 1, 1)


def test_misma_clave_con_otra_credencial_no_interfiere(client, data, db):
    a = client.post(URL, json=PAYLOAD, headers=integration_headers(data.cred, "k-1"))
    b = client.post(URL, json=PAYLOAD, headers=integration_headers(data.cred_a2, "k-1"))

    assert a.status_code == b.status_code == 201
    assert a.json()["id"] != b.json()["id"]
    assert counts(db) == (2, 2, 2)


def test_la_clave_distingue_mayusculas(client, data, db):
    assert client.post(URL, json=PAYLOAD, headers=integration_headers(data.cred, "ABC")).status_code == 201
    assert client.post(URL, json=PAYLOAD, headers=integration_headers(data.cred, "abc")).status_code == 201
    assert counts(db) == (2, 2, 2)


def test_la_deduplicacion_sobrevive_a_reiniciar(app, client, data, db):
    from fastapi.testclient import TestClient

    from app.db import engine

    first = client.post(URL, json=PAYLOAD, headers=integration_headers(data.cred, "k-1"))
    engine.dispose()  # simula un reinicio: conexiones nuevas, nada en memoria del pool
    with TestClient(app) as restarted:
        again = restarted.post(URL, json=PAYLOAD, headers=integration_headers(data.cred, "k-1"))

    assert again.status_code == 200
    assert again.json()["id"] == first.json()["id"]


# --------------------------------------------------------------- listar y detalle


def test_lista_y_detalle_solo_de_su_credencial(client, data, db):
    mine = [
        client.post(URL, json={**PAYLOAD, "title": f"Mía {i}"},
                    headers=integration_headers(data.cred, f"k-{i}")).json()["id"]
        for i in range(3)
    ]
    other_cred = client.post(URL, json=PAYLOAD, headers=integration_headers(data.cred_a2, "k-x")).json()["id"]
    from_panel = make_ticket(db, org=data.org_a, company=data.company_a, creator_user=data.admin.id)
    other_org = make_ticket(db, org=data.org_b, company=data.company_b, creator_user=data.admin_b.id)

    listed = client.get(URL, headers=integration_headers(data.cred)).json()

    assert [t["id"] for t in listed["items"]] == sorted(mine, reverse=True)  # más nuevas primero
    assert listed["next_cursor"] is None
    for foreign in (other_cred, from_panel, other_org, 999999):
        response = client.get(f"{URL}/{foreign}", headers=integration_headers(data.cred))
        assert response.status_code == 404
        assert response.json() == {"error": {"code": "no_encontrado", "message": "Recurso no encontrado."}}


def test_detalle_de_integracion_con_historial_y_notas(client, data, db):
    ticket_id = make_ticket(db, org=data.org_a, company=data.company_a, creator_cred=data.cred.id,
                            assignee=data.agent.id, resolved=True, notes=("Revisando.",))

    body = client.get(f"{URL}/{ticket_id}", headers=integration_headers(data.cred)).json()

    assert [e["type"] for e in body["history"]] == ["CREACION", "TOMA", "NOTA", "RESOLUCION"]
    assert body["history"][2]["body"] == "Revisando."
    assert body["history"][2]["actor"] == {"kind": "USUARIO", "id": data.agent.id,
                                           "name": data.agent.full_name}
    assert body["resolution_comment"] == "Resuelto."
    assert "telegram" not in body


def test_paginacion_de_integracion_por_id(client, data, db):
    ids = [make_ticket(db, org=data.org_a, company=data.company_a, creator_cred=data.cred.id)
           for _ in range(5)]

    seen, cursor = [], None
    while True:
        params = {"limit": 2, **({"cursor": cursor} if cursor else {})}
        page = client.get(URL, params=params, headers=integration_headers(data.cred)).json()
        seen += [t["id"] for t in page["items"]]
        cursor = page["next_cursor"]
        if cursor is None:
            break

    assert seen == sorted(ids, reverse=True)


# --------------------------------------------------------------- límite por credencial


def test_limite_de_peticiones_por_credencial(client, data, integration_limiter, clock):
    integration_limiter.max_requests = 3
    headers = integration_headers(data.cred)

    for _ in range(3):
        assert client.get(URL, headers=headers).status_code == 200
    limited = client.get(URL, headers=headers)

    assert limited.status_code == 429
    assert limited.json()["error"]["code"] == "demasiadas_peticiones"
    assert 1 <= int(limited.headers["Retry-After"]) <= 60
    # Otra credencial no se ve afectada.
    assert client.get(URL, headers=integration_headers(data.cred_a2)).status_code == 200

    clock.advance(61)
    assert client.get(URL, headers=headers).status_code == 200


def test_limite_por_defecto_es_60_por_minuto(integration_limiter):
    assert integration_limiter.max_requests == 60
    assert integration_limiter.window_seconds == 60
