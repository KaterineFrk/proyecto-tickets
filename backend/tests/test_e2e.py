"""Extremo a extremo por HTTP, sin red (Telegram falso): la demostración de
entrega-y-evaluacion.md:53-62, el reinicio de la API (HU-08:136, HU-05:86) y el aislamiento
entre organizaciones en todas las rutas (HU-08:135).

"Reiniciar la API" = cerrar todas las conexiones del pool y crear una aplicación nueva con
create_app(): no queda nada en memoria del proceso anterior; solo lo guardado en MariaDB.
"""

from contextlib import contextmanager

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select, update

from app.db import engine
from app.main import create_app
from app.models import Ticket, TicketEvent
from app.telegram.client import TelegramError
from app.telegram.poller import poll_once
from tests.conftest import callback_update, integration_headers, make_ticket, session_headers

NOT_FOUND = {"error": {"code": "no_encontrado", "message": "Recurso no encontrado."}}
MISSING = 999_999


@contextmanager
def restarted_api(app: FastAPI):
    """Una API "recién arrancada": pool de conexiones vacío y aplicación nueva."""
    engine.dispose()
    fresh = create_app()
    fresh.dependency_overrides.update(app.dependency_overrides)  # mismos dobles (Telegram falso)
    with TestClient(fresh) as client:
        yield client


def create_panel(client, headers, company: int, title: str, priority: str = "ALTA") -> dict:
    response = client.post("/tickets", headers=headers, json={
        "client_company_id": company, "title": title, "description": "DESCRIPCION-PRIVADA",
        "priority": priority})
    assert response.status_code == 201, response.text
    return response.json()


def events_of(detail: dict) -> list[str]:
    return [e["type"] for e in detail["history"]]


def count(db, model, *where) -> int:
    db.rollback()  # foto nueva (REPEATABLE READ)
    return db.scalar(select(func.count()).select_from(model).where(*where))


# ------------------------------------------------------------------------- demo


def test_demo_completa_de_principio_a_fin(app, client, data, db, tg, telegram):
    # 1. Acceso con ambos roles: nombre, rol y organización (HU-01:15).
    admin = session_headers(client, data.admin)
    ana = session_headers(client, data.agent)  # vinculada a Telegram (tg.tg_agent)
    luis = session_headers(client, data.agent2)  # opera desde el panel
    me = client.get("/auth/me", headers=admin).json()
    assert (me["role"], me["organization"]["id"]) == ("ADMIN", data.org_a)
    assert client.get("/auth/me", headers=ana).json()["role"] == "AGENTE"

    # 2. Creación para las dos empresas, desde el panel y desde un consumidor HTTP.
    catalog = client.get("/empresas", headers=admin).json()
    assert {c["id"] for c in catalog} == {data.company_a, data.company_a2}
    t1 = create_panel(client, admin, data.company_a, "Etiquetas")["id"]
    t2 = create_panel(client, admin, data.company_a2, "Red caída")["id"]
    t3 = create_panel(client, admin, data.company_a2, "Impresora", priority="NORMAL")["id"]
    payload = {"title": "Desde el ERP", "description": "D", "priority": "BAJA",
               "external_reference": "ERP-77"}
    by_api = client.post("/integracion/tickets", json=payload,
                         headers=integration_headers(data.cred, "demo-1"))
    assert by_api.status_code == 201
    t4 = by_api.json()
    assert t4["origin"]["type"] == "INTEGRACION" and t4["external_reference"] == "ERP-77"
    assert t4["client_company"]["id"] == data.company_a  # la decide la credencial

    # 3. Aviso real (falso aquí) con Tomar y sin descripción, solo al destino de Nexo.
    sent = telegram.real.sent("sendMessage")
    assert len(sent) == 4 and {s["chat_id"] for s in sent} == {tg.chat_a}
    assert all(s["buttons"] == ["Tomar"] and "DESCRIPCION-PRIVADA" not in s["text"] for s in sent)
    message_t1 = next(s["message_id"] for s in sent if s["text"].startswith(f"Solicitud #{t1} "))

    #    Toma desde el bot (Ana) y toma de otra solicitud desde el panel (Luis).
    telegram.real.updates = [[callback_update(1, from_id=tg.tg_agent, chat_id=tg.chat_a,
                                              message_id=message_t1, data=f"tomar:{t1}")]]
    assert poll_once(telegram.real, telegram, None, timeout=0) == 2
    assert telegram.real.sent("answerCallbackQuery")[-1]["text"] == f"Tomaste la solicitud #{t1}."
    edit = telegram.real.sent("editMessageText")[-1]
    assert edit["text"].endswith(f"Tomado por {data.agent.full_name}") and edit["buttons"] == []
    assert client.post(f"/tickets/{t2}/tomar", headers=luis).status_code == 200

    # 4. Un solo responsable y una respuesta comprensible para quien no ganó.
    lost = client.post(f"/tickets/{t2}/tomar", headers=ana)
    assert lost.status_code == 409
    assert lost.json()["error"]["code"] == "ya_tomada"
    assert lost.json()["error"]["data"]["assignee"]["full_name"] == data.agent2.full_name

    # 5. Ana atiende tickets de las dos empresas: nota, resolución e historial.
    assert client.post(f"/tickets/{t3}/tomar", headers=ana).status_code == 200
    mine = client.get("/tickets/mias", headers=ana).json()["items"]
    assert {t["id"] for t in mine} == {t1, t3}
    assert {t["client_company"]["id"] for t in mine} == {data.company_a, data.company_a2}
    for ticket_id in (t1, t3):
        note = client.post(f"/tickets/{ticket_id}/notas", headers=ana, json={"body": "Avance."})
        assert note.status_code == 201
        done = client.post(f"/tickets/{ticket_id}/resolver", headers=ana,
                           json={"comment": "Resuelto en sitio."})
        assert done.status_code == 200
        assert events_of(done.json()) == ["CREACION", "TOMA", "NOTA", "RESOLUCION"]
    assert client.get("/tickets/mias", headers=ana).json()["items"] == []
    resolved = client.get("/tickets", params={"estado": "RESUELTA"}, headers=admin).json()["items"]
    assert {t["id"] for t in resolved} == {t1, t3}
    assert telegram.real.sent("editMessageText")[-1]["text"].endswith("Estado: Resuelta")

    # 6. Rechazos: otra organización, otra credencial y nota de quien no es responsable.
    vertex = session_headers(client, data.agent_b)
    assert client.get(f"/tickets/{t1}", headers=vertex).json() == NOT_FOUND
    other_cred = client.get(f"/integracion/tickets/{t4['id']}", headers=integration_headers(data.cred_a2))
    assert other_cred.status_code == 404
    assert client.post(f"/tickets/{t2}/notas", headers=ana, json={"body": "x"}).status_code == 403

    # 7. Repetir creación y toma no duplica efectos de negocio.
    tickets_before = count(db, Ticket)
    sends_before = len(telegram.real.sent("sendMessage"))
    again = client.post("/integracion/tickets", json=payload,
                        headers=integration_headers(data.cred, "demo-1"))
    assert again.status_code == 200 and again.json()["id"] == t4["id"]
    assert again.headers["Idempotent-Replayed"] == "true"
    retake = client.post(f"/tickets/{t2}/tomar", headers=luis)
    assert retake.status_code == 200 and retake.headers["Idempotent-Replayed"] == "true"
    telegram.real.updates = [[callback_update(2, from_id=tg.tg_agent, chat_id=tg.chat_a,
                                              message_id=message_t1, data=f"tomar:{t1}")]]
    poll_once(telegram.real, telegram, None, timeout=0)  # botón antiguo de una ya resuelta
    assert telegram.real.sent("answerCallbackQuery")[-1]["text"] == "La solicitud ya está resuelta."
    assert count(db, Ticket) == tickets_before
    assert len(telegram.real.sent("sendMessage")) == sends_before
    for ticket_id in (t1, t2):
        assert count(db, TicketEvent, TicketEvent.ticket_id == ticket_id,
                     TicketEvent.event_type == "TOMA") == 1

    # 8. Fallo de Telegram, reinicio sin pérdida y reintento manual.
    telegram.real.fail_next("sendMessage", TelegramError("red", "sin conexión"))
    t5 = create_panel(client, admin, data.company_a, "Durante la caída")
    assert t5["status"] == "PENDIENTE"  # 201: la creación no depende de Telegram
    with restarted_api(app) as after:
        detail = after.get(f"/tickets/{t5['id']}", headers=admin).json()  # la sesión sigue
        assert detail["telegram"]["synced"] is False
        assert "no se envió" in detail["telegram"]["last_error"]
        retried = after.post(f"/tickets/{t5['id']}/telegram/reintentar", headers=admin)
        assert retried.status_code == 200
        assert retried.json()["telegram"]["status"] == "SINCRONIZADO"
    assert telegram.real.sent("sendMessage")[-1]["text"].startswith(f"Solicitud #{t5['id']} ")


# ---------------------------------------------------------------------- reinicio


def test_reiniciar_la_api_conserva_todo(app, client, data, db, tg, telegram):
    admin = session_headers(client, data.admin)
    ana = session_headers(client, data.agent)
    done = create_panel(client, admin, data.company_a, "Se resolverá")["id"]
    client.post(f"/tickets/{done}/tomar", headers=ana)
    client.post(f"/tickets/{done}/notas", headers=ana, json={"body": "Primera nota."})
    client.post(f"/tickets/{done}/resolver", headers=ana, json={"comment": "Hecho."})
    working = create_panel(client, admin, data.company_a2, "Sigue en atención")["id"]
    client.post(f"/tickets/{working}/tomar", headers=ana)
    telegram.real.fail_next("sendMessage", TelegramError("red", "x"))
    unsynced = create_panel(client, admin, data.company_a, "Sin aviso")["id"]

    before = {t: client.get(f"/tickets/{t}", headers=admin).json() for t in (done, working, unsynced)}
    queue_before = client.get("/tickets/mias", headers=ana).json()

    with restarted_api(app) as after:
        # Las sesiones viven en la base: los mismos tokens siguen funcionando.
        after_details = {t: after.get(f"/tickets/{t}", headers=admin).json() for t in before}
        assert after_details == before
        assert after.get("/tickets/mias", headers=ana).json() == queue_before

    resolved = before[done]
    assert resolved["status"] == "RESUELTA" and resolved["assignee"]["id"] == data.agent.id
    assert resolved["resolution_comment"] == "Hecho." and resolved["resolved_at"]
    assert events_of(resolved) == ["CREACION", "TOMA", "NOTA", "RESOLUCION"]
    assert resolved["history"][2]["body"] == "Primera nota."
    assert before[working]["status"] == "EN_ATENCION"
    assert before[unsynced]["telegram"]["synced"] is False  # sigue marcado para reintentar


def test_reintento_despues_del_reinicio_sincroniza_el_estado_actual(app, client, data, db, tg, telegram):
    admin = session_headers(client, data.admin)
    telegram.real.fail_next("sendMessage", TelegramError("red", "x"), times=2)
    ticket_id = create_panel(client, admin, data.company_a, "Caída larga")["id"]
    taken = client.post(f"/tickets/{ticket_id}/tomar", headers=session_headers(client, data.agent))
    assert taken.status_code == 200  # la toma vale aunque Telegram siga caído
    assert telegram.real.sent("sendMessage") == []

    with restarted_api(app) as after:
        retried = after.post(f"/tickets/{ticket_id}/telegram/reintentar", headers=admin)

    assert retried.json()["telegram"]["status"] == "SINCRONIZADO"
    [sent] = telegram.real.sent("sendMessage")  # el aviso refleja el estado ACTUAL, no el viejo
    assert sent["text"].endswith(f"Estado: Tomado por {data.agent.full_name}")
    assert sent["buttons"] == []


# --------------------------------------------------------------------- aislamiento


def _snapshot(db) -> tuple:
    db.rollback()
    tickets = db.execute(select(
        Ticket.id, Ticket.status, Ticket.assignee_id, Ticket.resolution_comment,
        Ticket.state_version, Ticket.tg_sync_status, Ticket.tg_last_error,
    ).order_by(Ticket.id)).all()
    return tickets, count(db, TicketEvent)


def test_aislamiento_en_todas_las_rutas(client, data, db):
    """Vertex (Admin, Agente y credencial) contra cada ruta con ids de Nexo: siempre el mismo
    404 que un id inexistente, ninguna lista incluye datos de Nexo y la base no cambia."""
    nexo = {"org": data.org_a, "company": data.company_a}
    pending = make_ticket(db, **nexo, creator_user=data.admin.id)
    working = make_ticket(db, **nexo, creator_user=data.admin.id, assignee=data.agent.id, notes=("n",))
    resolved = make_ticket(db, **nexo, creator_user=data.admin.id, assignee=data.agent.id, resolved=True)
    by_cred = make_ticket(db, **nexo, creator_cred=data.cred.id)
    db.execute(update(Ticket).where(Ticket.id == pending).values(
        tg_sync_status="FALLIDO", tg_last_error="Error de red."))
    db.commit()
    nexo_ids = {pending, working, resolved, by_cred}
    before = _snapshot(db)

    actors = {
        "admin_b": session_headers(client, data.admin_b),
        "agent_b": session_headers(client, data.agent_b),
        "cred_b": integration_headers(data.cred_b),
    }
    routes = [  # (método, plantilla, cuerpo, ids de Nexo a probar)
        ("GET", "/tickets/{}", None, nexo_ids),
        ("POST", "/tickets/{}/tomar", None, {pending}),
        ("POST", "/tickets/{}/notas", {"body": "intruso"}, {working}),
        ("POST", "/tickets/{}/resolver", {"comment": "intruso"}, {working}),
        ("POST", "/tickets/{}/telegram/reintentar", None, {pending}),
        ("GET", "/integracion/tickets/{}", None, nexo_ids),
    ]
    session_only = {"/tickets/{}"}  # rutas de sesión: la credencial recibe 401, no aplica
    integration_only = {"/integracion/tickets/{}"}  # y al revés
    checked = 0

    for actor, headers in actors.items():
        for method, template, body, ids in routes:
            if actor == "cred_b" and template in session_only:
                continue
            if actor != "cred_b" and template in integration_only:
                continue
            kwargs = {"headers": headers, **({"json": body} if body else {})}
            missing = client.request(method, template.format(MISSING), **kwargs)
            assert (missing.status_code, missing.json()) == (404, NOT_FOUND), (actor, template)
            for ticket_id in ids:
                response = client.request(method, template.format(ticket_id), **kwargs)
                assert (response.status_code, response.json()) == (404, NOT_FOUND), (actor, template, ticket_id)
                checked += 1

    # Crear para una empresa de Nexo: el mismo 404 que una empresa inexistente.
    for company in (data.company_a, MISSING):
        response = client.post("/tickets", headers=actors["admin_b"], json={
            "client_company_id": company, "title": "x", "description": "x", "priority": "ALTA"})
        assert (response.status_code, response.json()) == (404, NOT_FOUND)

    # Listas y catálogo: nada de Nexo.
    for actor in ("admin_b", "agent_b"):
        for estado in ("PENDIENTE", "EN_ATENCION", "RESUELTA"):
            items = client.get("/tickets", params={"estado": estado}, headers=actors[actor]).json()["items"]
            assert not nexo_ids & {t["id"] for t in items}
        companies = client.get("/empresas", headers=actors[actor]).json()
        assert companies == [{"id": data.company_b, "name": "Cliente B"}]
    assert client.get("/tickets/mias", headers=actors["agent_b"]).json()["items"] == []
    assert client.get("/integracion/tickets", headers=actors["cred_b"]).json()["items"] == []

    # Admin y Agente de Vertex: detalle (4 ids) + tomar, nota, resolver y reintentar (1 c/u);
    # la credencial de Vertex: esas 4 acciones + el detalle de integración (4 ids).
    assert checked == 2 * 8 + 8
    assert _snapshot(db) == before  # ningún intento cambió estado, eventos ni Telegram
