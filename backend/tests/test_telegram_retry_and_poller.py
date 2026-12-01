"""Reintento manual del Administrador (alcance.md:46, :101) y servicio de polling. Sin red."""

import threading
from datetime import timedelta

import pytest
from sqlalchemy import func, select, update

from app.models import Ticket, TicketEvent
from app.models.base import utc_now
from app.telegram.client import TelegramError
from app.telegram.clients import TelegramClients
from app.telegram.poller import poll_once, run
from tests.conftest import callback_update, integration_headers, make_ticket, session_headers
from tests.fake_telegram import FakeTelegramClient

NOT_FOUND = {"error": {"code": "no_encontrado", "message": "Recurso no encontrado."}}


def url(ticket_id: int) -> str:
    return f"/tickets/{ticket_id}/telegram/reintentar"


def failed_ticket(db, data, org=None, company=None, **kw) -> int:
    ticket_id = make_ticket(db, org=org or data.org_a, company=company or data.company_a,
                            creator_user=kw.pop("creator_user", data.admin.id), **kw)
    db.execute(update(Ticket).where(Ticket.id == ticket_id).values(
        tg_sync_status="FALLIDO", tg_last_error="Error de red al contactar a Telegram."))
    db.commit()
    return ticket_id


# --------------------------------------------------------------- reintento manual


def test_admin_reintenta_y_ve_el_error_si_vuelve_a_fallar(client, data, db, tg, telegram):
    ticket_id = failed_ticket(db, data)
    telegram.real.fail_next("sendMessage", TelegramError("api", "Forbidden: bot was blocked", status=403))

    response = client.post(url(ticket_id), headers=session_headers(client, data.admin))

    assert response.status_code == 200  # la petición se cumplió aunque Telegram falló
    body = response.json()["telegram"]
    assert body["status"] == "FALLIDO" and body["synced"] is False
    assert "403" in body["last_error"]


def test_reintento_refleja_el_estado_actual(client, data, db, tg, telegram):
    ticket_id = failed_ticket(db, data, assignee=data.agent.id)  # ya está En atención
    client.post(url(ticket_id), headers=session_headers(client, data.admin))
    [sent] = telegram.real.sent("sendMessage")
    assert sent["text"].endswith(f"Tomado por {data.agent.full_name}") and sent["buttons"] == []


def test_ya_sincronizado_responde_200_sin_enviar(client, data, db, tg, telegram):
    ticket_id = failed_ticket(db, data)
    admin = session_headers(client, data.admin)
    client.post(url(ticket_id), headers=admin)
    sends = len(telegram.real.calls)

    again = client.post(url(ticket_id), headers=admin)

    assert again.status_code == 200 and again.json()["telegram"]["synced"] is True
    assert len(telegram.real.calls) == sends


def test_envio_en_curso_409(client, data, db, tg, telegram):
    ticket_id = failed_ticket(db, data)
    db.execute(update(Ticket).where(Ticket.id == ticket_id).values(
        tg_sync_status="ENVIANDO", tg_claim_token="c" * 32,
        tg_claim_expires_at=utc_now() + timedelta(seconds=60)))
    db.commit()

    response = client.post(url(ticket_id), headers=session_headers(client, data.admin))

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "sincronizacion_en_curso"
    assert telegram.real.calls == []


def test_dos_administradores_a_la_vez_un_solo_envio(client, data, db, tg, telegram):
    ticket_id = failed_ticket(db, data)
    telegram.real.send_delay = 0.5
    headers = session_headers(client, data.admin)
    barrier = threading.Barrier(2)
    statuses = []

    def retry():
        barrier.wait()
        statuses.append(client.post(url(ticket_id), headers=headers).status_code)

    threads = [threading.Thread(target=retry) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=15)

    assert len(telegram.real.sent("sendMessage")) == 1
    assert sorted(statuses) in ([200, 200], [200, 409])


def test_permisos_y_orden_del_reintento(client, data, db, tg):
    own = failed_ticket(db, data)
    foreign = failed_ticket(db, data, org=data.org_b, company=data.company_b,
                            creator_user=data.admin_b.id)
    by_cred = failed_ticket(db, data, creator_user=None, creator_cred=data.cred.id)

    assert client.post(url(own)).status_code == 401
    assert client.post(url(own), headers=session_headers(client, data.agent)).status_code == 403
    other = client.post(url(foreign), headers=session_headers(client, data.admin))
    assert other.status_code == 404 and other.json() == NOT_FOUND
    # Credencial de integración válida: 403 en su solicitud, 404 fuera de su ámbito.
    assert client.post(url(by_cred), headers=integration_headers(data.cred)).status_code == 403
    assert client.post(url(own), headers=integration_headers(data.cred)).status_code == 404


def test_el_agente_nunca_ve_last_error(client, data, db, tg):
    ticket_id = failed_ticket(db, data)
    detail = client.get(f"/tickets/{ticket_id}", headers=session_headers(client, data.agent))
    assert detail.json()["telegram"]["last_error"] is None


# ------------------------------------------------------------------------- poller


def test_poller_procesa_y_avanza_el_offset_despues(data, db, tg, telegram):
    ticket_id = make_ticket(db, org=data.org_a, company=data.company_a, creator_user=data.admin.id)
    telegram.real.updates = [[
        {"update_id": 10, "message": {"text": "hola"}},  # no es callback: se ignora
        callback_update(11, from_id=tg.tg_agent, chat_id=tg.chat_a, message_id=1,
                        data=f"tomar:{ticket_id}"),
    ]]

    offset = poll_once(telegram.real, telegram, None, timeout=0)

    assert offset == 12
    db.rollback()
    assert db.scalar(select(Ticket.status).where(Ticket.id == ticket_id)) == "EN_ATENCION"


def test_callback_reentregado_tras_un_reinicio_es_inofensivo(data, db, tg, telegram):
    ticket_id = make_ticket(db, org=data.org_a, company=data.company_a, creator_user=data.admin.id)
    update_ = callback_update(20, from_id=tg.tg_agent, chat_id=tg.chat_a, message_id=1,
                              data=f"tomar:{ticket_id}")
    telegram.real.updates = [[update_], [update_]]  # el reinicio vuelve a entregarlo

    poll_once(telegram.real, telegram, None, timeout=0)
    poll_once(telegram.real, telegram, None, timeout=0)  # offset perdido: None otra vez

    db.rollback()
    assert db.scalar(select(func.count()).select_from(TicketEvent).where(
        TicketEvent.ticket_id == ticket_id, TicketEvent.event_type == "TOMA")) == 1


def test_un_update_que_falla_no_detiene_al_poller(data, db, tg, telegram, monkeypatch):
    import app.telegram.poller as poller

    def boom(*a, **k):
        raise RuntimeError("fallo interno")

    monkeypatch.setattr(poller, "process_update", boom)
    telegram.real.updates = [[{"update_id": 30, "callback_query": {}}, {"update_id": 31}]]
    assert poll_once(telegram.real, telegram, None, timeout=0) == 32


def test_modo_simulado_el_poller_no_se_conecta():
    real = FakeTelegramClient()
    stop = threading.Event()
    stop.set()
    run(TelegramClients(mode="simulado", real=real, simulated=FakeTelegramClient(simulated=True)), stop)
    assert real.calls == [] and real.offsets == []


def test_poller_conectado_borra_el_webhook_antes_de_consultar(data, db, tg):
    real = FakeTelegramClient()
    clients = TelegramClients(mode="conectado", real=real, simulated=FakeTelegramClient(simulated=True))
    stop = threading.Event()
    real.updates = [[]]
    original = real.get_updates

    def once(offset, timeout):  # detener después de la primera consulta
        stop.set()
        return original(offset, timeout)

    real.get_updates = once
    run(clients, stop)
    assert real.sent("deleteWebhook") and real.offsets == [None]


def test_orden_del_reintento_incluye_409(client, data, db, tg, telegram):
    """alcance.md:115 con el 409 propio del reintento: 401 → 404 → 403 → 409."""
    ticket_id = failed_ticket(db, data)
    db.execute(update(Ticket).where(Ticket.id == ticket_id).values(
        tg_sync_status="ENVIANDO", tg_claim_token="c" * 32,
        tg_claim_expires_at=utc_now() + timedelta(seconds=60)))
    db.commit()

    assert client.post(url(ticket_id)).status_code == 401
    other_org = client.post(url(ticket_id), headers=session_headers(client, data.admin_b))
    assert (other_org.status_code, other_org.json()) == (404, NOT_FOUND)  # 404 antes que 409
    agent = client.post(url(ticket_id), headers=session_headers(client, data.agent))
    assert agent.status_code == 403  # 403 antes que 409
    admin = client.post(url(ticket_id), headers=session_headers(client, data.admin))
    assert admin.status_code == 409
    assert admin.json()["error"]["code"] == "sincronizacion_en_curso"
    assert telegram.real.calls == []
