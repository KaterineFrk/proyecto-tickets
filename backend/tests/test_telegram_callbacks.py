"""Botón Tomar desde Telegram (HU-06; alcance.md:91, :97). Sin red."""

import threading

import pytest
from sqlalchemy import func, select, text

from app.models import Ticket, TicketEvent
from app.telegram.callbacks import NOT_AUTHORIZED, handle_callback
from tests.conftest import callback_update, make_ticket, session_headers


def take_events(db, ticket_id: int) -> int:
    db.rollback()
    return db.scalar(select(func.count()).select_from(TicketEvent).where(
        TicketEvent.ticket_id == ticket_id, TicketEvent.event_type == "TOMA"))


def ticket(db, ticket_id: int) -> Ticket:
    db.rollback()
    return db.execute(select(Ticket).where(Ticket.id == ticket_id)).scalar_one()


@pytest.fixture
def published(client, data, db, tg, telegram) -> tuple[int, int]:
    """Solicitud de Org A creada por el panel y ya avisada en el chat de A."""
    response = client.post("/tickets", headers=session_headers(client, data.admin), json={
        "client_company_id": data.company_a, "title": "Etiquetas", "description": "D",
        "priority": "ALTA"})
    ticket_id = response.json()["id"]
    return ticket_id, ticket(db, ticket_id).tg_message_id


def press(telegram, *, from_id, chat_id, message_id, data, update_id=1, callback_id="cb-1"):
    return handle_callback(
        callback_update(update_id, from_id=from_id, chat_id=chat_id, message_id=message_id,
                        data=data, callback_id=callback_id),
        reply_client=telegram.real, clients=telegram,
    )


def answers(telegram) -> list[str]:
    return [c["text"] for c in telegram.real.sent("answerCallbackQuery")]


def test_tomar_desde_telegram(data, db, tg, telegram, published):
    ticket_id, message_id = published

    outcome = press(telegram, from_id=tg.tg_agent, chat_id=tg.chat_a, message_id=message_id,
                    data=f"tomar:{ticket_id}")

    assert outcome.took
    assert answers(telegram) == [f"Tomaste la solicitud #{ticket_id}."]
    t = ticket(db, ticket_id)
    assert (t.status, t.assignee_id) == ("EN_ATENCION", data.agent.id)
    assert take_events(db, ticket_id) == 1
    [edit] = telegram.real.sent("editMessageText")
    assert edit["message_id"] == message_id
    assert edit["text"].endswith(f"Tomado por {data.agent.full_name}") and edit["buttons"] == []
    assert t.tg_sync_status == "SINCRONIZADO"


def test_callback_repetido_no_cambia_nada(data, db, tg, telegram, published):
    ticket_id, message_id = published
    for update_id in (1, 2):
        press(telegram, from_id=tg.tg_agent, chat_id=tg.chat_a, message_id=message_id,
              data=f"tomar:{ticket_id}", update_id=update_id)

    assert answers(telegram)[-1] == "Ya la tenías asignada."
    assert take_events(db, ticket_id) == 1


def test_otro_agente_recibe_el_nombre_del_responsable(client, data, db, tg, telegram, published):
    ticket_id, message_id = published
    client.post(f"/tickets/{ticket_id}/tomar", headers=session_headers(client, data.agent))

    press(telegram, from_id=tg.tg_agent2, chat_id=tg.chat_a, message_id=message_id,
          data=f"tomar:{ticket_id}")

    assert answers(telegram) == [f"Ya la tomó {data.agent.full_name}."]
    assert ticket(db, ticket_id).assignee_id == data.agent.id


def test_resuelta_responde_que_ya_esta_resuelta(data, db, tg, telegram):
    ticket_id = make_ticket(db, org=data.org_a, company=data.company_a, creator_user=data.admin.id,
                            assignee=data.agent.id, resolved=True)
    press(telegram, from_id=tg.tg_agent2, chat_id=tg.chat_a, message_id=1, data=f"tomar:{ticket_id}")
    assert answers(telegram) == ["La solicitud ya está resuelta."]


def test_boton_antiguo_edita_tambien_ese_mensaje(data, db, tg, telegram, published):
    ticket_id, stored_message = published
    old_message = stored_message + 500  # p. ej. un duplicado por timeout

    press(telegram, from_id=tg.tg_agent, chat_id=tg.chat_a, message_id=old_message,
          data=f"tomar:{ticket_id}")

    edited = {e["message_id"] for e in telegram.real.sent("editMessageText")}
    assert edited == {stored_message, old_message}


@pytest.mark.parametrize("case", [
    "sin_vinculo", "usuario_inactivo", "administrador", "chat_no_registrado",
    "destino_de_otra_organizacion", "data_mal_formado", "callback_inline", "ticket_inexistente",
])
def test_rechazos_responden_lo_mismo_sin_cambiar_nada(data, db, tg, telegram, published, case):
    ticket_id, message_id = published
    kwargs = {"from_id": tg.tg_agent, "chat_id": tg.chat_a, "message_id": message_id,
              "data": f"tomar:{ticket_id}"}
    update_dict = None
    if case == "sin_vinculo":
        kwargs["from_id"] = 777
    elif case == "usuario_inactivo":
        kwargs["from_id"] = tg.tg_inactive
    elif case == "administrador":
        kwargs["from_id"] = tg.tg_admin
    elif case == "chat_no_registrado":
        kwargs["chat_id"] = -100999
    elif case == "destino_de_otra_organizacion":  # agente de B desde el chat de B, ticket de A
        kwargs.update(from_id=tg.tg_agent_b, chat_id=tg.chat_b)
    elif case == "data_mal_formado":
        kwargs["data"] = "tomar:abc"
    elif case == "ticket_inexistente":
        kwargs["data"] = "tomar:999999"
    elif case == "callback_inline":
        update_dict = {"update_id": 1, "callback_query": {
            "id": "cb-1", "from": {"id": tg.tg_agent}, "inline_message_id": "x",
            "data": f"tomar:{ticket_id}"}}
    calls_before = len(telegram.real.sent("editMessageText"))

    if update_dict is not None:
        outcome = handle_callback(update_dict, reply_client=telegram.real, clients=telegram)
    else:
        outcome = press(telegram, **kwargs)

    assert outcome.answer == NOT_AUTHORIZED
    assert answers(telegram) == [NOT_AUTHORIZED]
    assert ticket(db, ticket_id).status == "PENDIENTE"
    assert take_events(db, ticket_id) == 0
    assert len(telegram.real.sent("editMessageText")) == calls_before


def test_toma_desde_panel_y_desde_telegram_a_la_vez_un_solo_ganador(client, data, db, tg, telegram, published):
    """entrega-y-evaluacion.md:64: la prueba de concurrencia cubre también el camino de Telegram."""
    ticket_id, message_id = published
    panel = session_headers(client, data.agent2)
    barrier = threading.Barrier(2)
    results = {}

    def from_panel():
        barrier.wait()
        results["panel"] = client.post(f"/tickets/{ticket_id}/tomar", headers=panel)

    def from_telegram():
        barrier.wait()
        results["telegram"] = press(telegram, from_id=tg.tg_agent, chat_id=tg.chat_a,
                                    message_id=message_id, data=f"tomar:{ticket_id}")

    threads = [threading.Thread(target=from_panel), threading.Thread(target=from_telegram)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=15)

    panel_won = results["panel"].status_code == 200
    telegram_won = results["telegram"].took
    assert panel_won != telegram_won  # exactamente uno
    assert take_events(db, ticket_id) == 1
    winner = data.agent2.id if panel_won else data.agent.id
    assert ticket(db, ticket_id).assignee_id == winner


def test_tomar_desde_telegram_con_usuario_desactivado_despues(data, db, tg, telegram, published):
    ticket_id, message_id = published
    db.execute(text("UPDATE users SET is_active = 0 WHERE id = :id"), {"id": data.agent.id})
    db.commit()

    outcome = press(telegram, from_id=tg.tg_agent, chat_id=tg.chat_a, message_id=message_id,
                    data=f"tomar:{ticket_id}")

    assert outcome.answer == NOT_AUTHORIZED  # alcance.md:50: tampoco desde Telegram
