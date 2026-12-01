"""Aviso y sincronización con Telegram (HU-05, HU-06 :104, HU-07 :125). Sin red."""

import logging
import threading
from datetime import timedelta

from sqlalchemy import func, select, update

from app.db import SessionLocal
from app.models import Ticket, TicketEvent
from app.models.base import utc_now
from app.telegram.client import TelegramError
from app.telegram.clients import TelegramClients
from app.telegram.sync import sync_ticket
from app.tickets import actions
from app.tickets.domain import Actor
from tests.conftest import integration_headers, make_ticket, session_headers
from tests.fake_telegram import FAKE_TOKEN, FakeTelegramClient

PANEL = {"title": "No imprime etiquetas", "description": "DESCRIPCION-PRIVADA",
         "priority": "ALTA", "external_reference": "REF-1"}


def row(db, ticket_id: int) -> Ticket:
    db.rollback()  # foto nueva (REPEATABLE READ)
    return db.execute(select(Ticket).where(Ticket.id == ticket_id)).scalar_one()


def create_panel(client, data, company=None) -> int:
    response = client.post("/tickets", json={**PANEL, "client_company_id": company or data.company_a},
                           headers=session_headers(client, data.admin))
    assert response.status_code == 201, response.text
    return response.json()["id"]


# ----------------------------------------------------------------- aviso al crear


def test_crear_desde_el_panel_avisa_despues_del_commit(client, data, db, tg, telegram):
    seen_in_db = {}

    def check_committed():  # durante el envío, otra conexión ya ve el ticket confirmado
        with SessionLocal() as other:
            seen_in_db["count"] = other.scalar(select(func.count()).select_from(Ticket))

    telegram.real.during_send = check_committed
    ticket_id = create_panel(client, data)

    [sent] = telegram.real.sent("sendMessage")
    assert seen_in_db["count"] == 1
    assert sent["chat_id"] == tg.chat_a
    assert sent["text"] == (f"Solicitud #{ticket_id} · Cliente A\nNo imprime etiquetas\n"
                            "Prioridad: Alta\nEstado: Pendiente")
    assert "DESCRIPCION-PRIVADA" not in sent["text"]
    assert sent["buttons"] == ["Tomar"]
    t = row(db, ticket_id)
    assert (t.tg_sync_status, t.tg_synced_version) == ("SINCRONIZADO", 1)
    assert (t.tg_chat_id, t.tg_message_id) == (tg.chat_a, sent["message_id"])


def test_crear_por_integracion_avisa_y_la_repeticion_no(client, data, db, tg, telegram):
    payload = {"title": "Pedido", "description": "D", "priority": "NORMAL"}
    first = client.post("/integracion/tickets", json=payload,
                        headers=integration_headers(data.cred, "k-1"))
    again = client.post("/integracion/tickets", json=payload,
                        headers=integration_headers(data.cred, "k-1"))

    assert first.status_code == 201 and again.status_code == 200
    assert len(telegram.real.sent("sendMessage")) == 1  # sin otro aviso (alcance.md:77)
    assert row(db, first.json()["id"]).tg_sync_status == "SINCRONIZADO"


def test_destino_simulado_de_otra_organizacion_nunca_usa_la_red(client, data, db, tg, telegram):
    response = client.post("/tickets", json={**PANEL, "client_company_id": data.company_b},
                           headers=session_headers(client, data.admin_b))
    ticket_id = response.json()["id"]

    assert telegram.real.calls == []  # ni el chat real de A ni ningún otro (alcance.md:93)
    [simulated] = telegram.simulated.sent("sendMessage")
    assert simulated["chat_id"] == tg.chat_b
    assert row(db, ticket_id).tg_sync_status == "SINCRONIZADO"
    detail = client.get(f"/tickets/{ticket_id}", headers=session_headers(client, data.admin_b))
    assert detail.json()["telegram"]["simulated"] is True


def test_modo_simulado_global_no_usa_la_red(app, client, data, db, tg):
    real, simulated = FakeTelegramClient(), FakeTelegramClient(simulated=True)
    from app.telegram.clients import get_telegram_clients

    app.dependency_overrides[get_telegram_clients] = lambda: TelegramClients(
        mode="simulado", real=real, simulated=simulated)
    ticket_id = create_panel(client, data)

    assert real.calls == [] and len(simulated.sent("sendMessage")) == 1
    detail = client.get(f"/tickets/{ticket_id}", headers=session_headers(client, data.admin))
    assert detail.json()["telegram"]["simulated"] is True


def test_sin_destino_queda_fallido_con_mensaje_claro(client, data, db, telegram):
    ticket_id = create_panel(client, data)  # sin fixture tg: Org A no tiene destino

    t = row(db, ticket_id)
    assert t.tg_sync_status == "FALLIDO"
    assert "no tiene un destino" in t.tg_last_error
    assert telegram.real.calls == []


# --------------------------------------------------------- fallos y reintento manual


def test_telegram_caido_la_solicitud_se_crea_igual_y_el_reintento_sincroniza(client, data, db, tg, telegram):
    telegram.real.fail_next("sendMessage", TelegramError("red", "x"))
    ticket_id = create_panel(client, data)

    t = row(db, ticket_id)
    assert t.tg_sync_status == "FALLIDO" and t.tg_message_id is None
    assert "no se envió" in t.tg_last_error
    admin = session_headers(client, data.admin)
    detail = client.get(f"/tickets/{ticket_id}", headers=admin).json()
    assert detail["telegram"]["synced"] is False  # el panel indica que falta sincronizar

    retried = client.post(f"/tickets/{ticket_id}/telegram/reintentar", headers=admin)

    assert retried.status_code == 200
    assert retried.json()["telegram"] == {"status": "SINCRONIZADO", "synced": True,
                                          "last_error": None, "simulated": False}
    assert len(telegram.real.sent("sendMessage")) == 1  # el primer intento no llegó a enviarse


def test_timeout_incierto_puede_duplicar_en_el_chat_nunca_en_la_base(client, data, db, tg, telegram):
    telegram.real.timeout_after_delivery("sendMessage")
    ticket_id = create_panel(client, data)

    t = row(db, ticket_id)
    assert t.tg_sync_status == "FALLIDO" and t.tg_message_id is None
    assert "no se sabe si recibió" in t.tg_last_error

    client.post(f"/tickets/{ticket_id}/telegram/reintentar", headers=session_headers(client, data.admin))

    assert len(telegram.real.sent("sendMessage")) == 2  # posible duplicado en el chat
    db.rollback()
    assert db.scalar(select(func.count()).select_from(Ticket)) == 1
    assert db.scalar(select(func.count()).select_from(TicketEvent)) == 1
    assert row(db, ticket_id).tg_sync_status == "SINCRONIZADO"


def test_limite_de_telegram_429_queda_fallido_con_el_tiempo_de_espera(client, data, db, tg, telegram):
    telegram.real.fail_next("sendMessage", TelegramError("api", "Too Many Requests: retry after 30",
                                                         status=429, retry_after=30))
    ticket_id = create_panel(client, data)
    assert "reintenta en 30 s" in row(db, ticket_id).tg_last_error


def test_el_token_nunca_llega_a_la_base_logs_ni_respuestas(client, data, db, tg, telegram, caplog):
    caplog.set_level(logging.DEBUG)
    telegram.real.fail_next("sendMessage", TelegramError(
        "api", f"Bad Request en https://api.telegram.org/bot{FAKE_TOKEN}/sendMessage", status=400))
    ticket_id = create_panel(client, data)
    admin = session_headers(client, data.admin)
    detail = client.get(f"/tickets/{ticket_id}", headers=admin)
    telegram.real.timeout_after_delivery("sendMessage")  # su descripción también lleva el token
    retried = client.post(f"/tickets/{ticket_id}/telegram/reintentar", headers=admin)

    assert FAKE_TOKEN not in (row(db, ticket_id).tg_last_error or "")
    assert FAKE_TOKEN not in detail.text and FAKE_TOKEN not in retried.text
    assert FAKE_TOKEN not in "\n".join(r.getMessage() for r in caplog.records)


# -------------------------------------------------------------- toma y resolución


def test_tomar_y_resolver_desde_el_panel_editan_el_mensaje(client, data, db, tg, telegram):
    ticket_id = create_panel(client, data)
    message_id = row(db, ticket_id).tg_message_id
    agent = session_headers(client, data.agent)

    client.post(f"/tickets/{ticket_id}/tomar", headers=agent)
    client.post(f"/tickets/{ticket_id}/resolver", json={"comment": "Hecho"}, headers=agent)

    edits = telegram.real.sent("editMessageText")
    assert [e["message_id"] for e in edits] == [message_id, message_id]
    assert edits[0]["text"].endswith(f"Estado: Tomado por {data.agent.full_name}")
    assert edits[1]["text"].endswith("Estado: Resuelta")
    assert edits[0]["buttons"] == [] and edits[1]["buttons"] == []
    assert "Hecho" not in edits[1]["text"]  # nunca el comentario de resolución
    t = row(db, ticket_id)
    assert (t.tg_sync_status, t.tg_synced_version, t.state_version) == ("SINCRONIZADO", 3, 3)


def test_nota_no_toca_telegram(client, data, db, tg, telegram):
    ticket_id = create_panel(client, data)
    agent = session_headers(client, data.agent)
    client.post(f"/tickets/{ticket_id}/tomar", headers=agent)
    calls_before = len(telegram.real.calls)

    client.post(f"/tickets/{ticket_id}/notas", json={"body": "NOTA-PRIVADA"}, headers=agent)

    assert len(telegram.real.calls) == calls_before


def test_estado_que_cambia_durante_el_envio_termina_reflejando_el_actual(client, data, db, tg, telegram):
    ticket_id = make_ticket(db, org=data.org_a, company=data.company_a, creator_user=data.admin.id)
    ana = Actor(data.agent.id, data.org_a, "AGENTE", data.agent.full_name)

    def take_meanwhile():
        with SessionLocal() as other:
            actions.take_ticket(other, ana, ticket_id)

    telegram.real.during_send = take_meanwhile
    result = sync_ticket(ticket_id, telegram)

    assert result.status == "SINCRONIZADO"
    [sent] = telegram.real.sent("sendMessage")
    [edit] = telegram.real.sent("editMessageText")
    assert sent["text"].endswith("Pendiente") and edit["text"].endswith(f"Tomado por {data.agent.full_name}")
    t = row(db, ticket_id)
    assert (t.tg_synced_version, t.state_version) == (2, 2)


def test_mensaje_no_modificado_es_exito_y_mensaje_borrado_se_reenvia(client, data, db, tg, telegram):
    ticket_id = create_panel(client, data)
    db.execute(update(Ticket).where(Ticket.id == ticket_id).values(tg_sync_status="PENDIENTE"))
    db.commit()
    telegram.real.fail_next("editMessageText", TelegramError("api", "Bad Request: message is not modified", status=400))
    assert sync_ticket(ticket_id, telegram).status == "SINCRONIZADO"

    old_id = row(db, ticket_id).tg_message_id
    db.execute(update(Ticket).where(Ticket.id == ticket_id).values(tg_sync_status="PENDIENTE"))
    db.commit()
    telegram.real.fail_next("editMessageText", TelegramError("api", "Bad Request: message to edit not found", status=400))
    assert sync_ticket(ticket_id, telegram).status == "SINCRONIZADO"

    new_id = row(db, ticket_id).tg_message_id
    assert new_id != old_id and len(telegram.real.sent("sendMessage")) == 2


# ------------------------------------------------------------------------ reclamo


def test_dos_sincronizaciones_simultaneas_envian_un_solo_mensaje(data, db, tg, telegram):
    ticket_id = make_ticket(db, org=data.org_a, company=data.company_a, creator_user=data.admin.id)
    telegram.real.send_delay = 0.5
    barrier = threading.Barrier(2)
    results = []

    def run():
        barrier.wait()
        results.append(sync_ticket(ticket_id, telegram))

    threads = [threading.Thread(target=run) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)

    assert len(telegram.real.sent("sendMessage")) == 1
    assert sorted(r.claimed for r in results) == [False, True]


def test_reclamo_vencido_se_retoma_y_cierre_con_token_viejo_se_ignora(data, db, tg, telegram):
    ticket_id = make_ticket(db, org=data.org_a, company=data.company_a, creator_user=data.admin.id)
    past = utc_now() - timedelta(minutes=5)
    db.execute(update(Ticket).where(Ticket.id == ticket_id).values(
        tg_sync_status="ENVIANDO", tg_claim_token="a" * 32, tg_claim_expires_at=past))
    db.commit()

    def steal_claim():  # otro proceso retoma el reclamo mientras este envía
        with SessionLocal() as other:
            other.execute(update(Ticket).where(Ticket.id == ticket_id).values(
                tg_claim_token="b" * 32, tg_claim_expires_at=utc_now() + timedelta(minutes=1)))
            other.commit()

    telegram.real.during_send = steal_claim
    sync_ticket(ticket_id, telegram)

    t = row(db, ticket_id)
    assert t.tg_sync_status == "ENVIANDO" and t.tg_claim_token == "b" * 32  # no se pisó


# ----------------------------------------------- Telegram caído nunca rompe la operación


def test_integracion_con_telegram_caido_crea_igual(client, data, db, tg, telegram):
    telegram.real.fail_next("sendMessage", TelegramError("red", "x"))
    body = {"title": "ERP", "description": "D", "priority": "ALTA"}

    created = client.post("/integracion/tickets", json=body, headers=integration_headers(data.cred, "k-caida"))

    assert created.status_code == 201
    assert row(db, created.json()["id"]).tg_sync_status == "FALLIDO"
    calls = len(telegram.real.calls)
    again = client.post("/integracion/tickets", json=body, headers=integration_headers(data.cred, "k-caida"))
    assert again.status_code == 200 and again.json()["id"] == created.json()["id"]
    assert len(telegram.real.calls) == calls  # la repetición no genera otro aviso


def test_tomar_y_resolver_con_telegram_caido_quedan_guardados(client, data, db, tg, telegram):
    """HU-06:104 y HU-07:125: si la edición falla, la acción vale y queda para el reintento."""
    ticket_id = create_panel(client, data)
    agent = session_headers(client, data.agent)

    telegram.real.fail_next("editMessageText", TelegramError("red", "x"))
    taken = client.post(f"/tickets/{ticket_id}/tomar", headers=agent)
    assert taken.status_code == 200 and taken.json()["status"] == "EN_ATENCION"
    assert row(db, ticket_id).tg_sync_status == "FALLIDO"

    telegram.real.fail_next("editMessageText", TelegramError("timeout", "x"))
    done = client.post(f"/tickets/{ticket_id}/resolver", headers=agent, json={"comment": "Listo."})
    assert done.status_code == 200 and done.json()["status"] == "RESUELTA"
    t = row(db, ticket_id)
    assert (t.status, t.tg_sync_status) == ("RESUELTA", "FALLIDO")

    retried = client.post(f"/tickets/{ticket_id}/telegram/reintentar",
                          headers=session_headers(client, data.admin))
    assert retried.json()["telegram"]["status"] == "SINCRONIZADO"
    last = telegram.real.sent("editMessageText")[-1]
    assert last["text"].endswith("Estado: Resuelta") and last["buttons"] == []


def test_error_inesperado_en_el_envio_no_afecta_la_respuesta(client, data, db, tg, telegram, monkeypatch):
    """Un error propio (no de Telegram) durante el envío: la creación responde 201 y el ticket
    queda FALLIDO para el reintento, sin quedarse colgado en ENVIANDO."""
    def boom(*args, **kwargs):
        raise RuntimeError("fallo interno con datos que no deben salir")

    monkeypatch.setattr(telegram.real, "send_message", boom)
    response = client.post("/tickets", json={**PANEL, "client_company_id": data.company_a},
                           headers=session_headers(client, data.admin))

    assert response.status_code == 201
    t = row(db, response.json()["id"])
    assert t.tg_sync_status == "FALLIDO" and t.tg_claim_token is None
    assert t.tg_last_error == "Error inesperado al sincronizar con Telegram."
    monkeypatch.undo()
    retried = client.post(f"/tickets/{t.id}/telegram/reintentar", headers=session_headers(client, data.admin))
    assert retried.json()["telegram"]["status"] == "SINCRONIZADO"
