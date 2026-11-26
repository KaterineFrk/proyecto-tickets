"""Unidades de Telegram: texto del aviso, callback_data, limpieza del token y configuración."""

import logging

import pytest

from app.config import Settings
from app.telegram.client import TelegramError
from app.telegram.messages import TicketView, parse_callback_data, render
from app.telegram.redact import RedactTokenFilter, register_token, safe_error
from app.telegram.settings import TelegramConfigError, telegram_mode
from app.telegram.sync import describe_error
from tests.fake_telegram import FAKE_TOKEN


def view(status: str, assignee: str | None = None) -> TicketView:
    return TicketView(id=42, company_name="Comercial Aurora", title="No imprime etiquetas",
                      priority="ALTA", status=status, assignee_name=assignee)


def test_aviso_pendiente_muestra_lo_exigido_y_el_boton_tomar():
    text, buttons = render(view("PENDIENTE"))
    assert text == ("Solicitud #42 · Comercial Aurora\nNo imprime etiquetas\n"
                    "Prioridad: Alta\nEstado: Pendiente")
    assert [(b.text, b.callback_data) for b in buttons] == [("Tomar", "tomar:42")]


def test_aviso_tomado_y_resuelto_retiran_el_boton():
    taken, taken_buttons = render(view("EN_ATENCION", "Ana Torres"))
    resolved, resolved_buttons = render(view("RESUELTA", "Ana Torres"))
    assert taken.endswith("Estado: Tomado por Ana Torres") and taken_buttons == []
    assert resolved.endswith("Estado: Resuelta") and resolved_buttons == []


def test_el_aviso_no_tiene_campos_para_descripcion_notas_ni_resolucion():
    # TicketView solo admite los datos permitidos (alcance.md:95).
    assert set(TicketView.__dataclass_fields__) == {
        "id", "company_name", "title", "priority", "status", "assignee_name"
    }


@pytest.mark.parametrize(("data", "expected"), [
    ("tomar:42", 42), ("tomar:0", None), ("tomar:-1", None), ("tomar:abc", None),
    ("tomar:42 ", None), ("TOMAR:42", None), ("resolver:42", None), ("", None),
    ("tomar:" + "9" * 20, None),
])
def test_callback_data_estricto(data, expected):
    assert parse_callback_data(data) == expected


def test_safe_error_borra_el_token_y_recorta():
    register_token(FAKE_TOKEN)
    text = f"fallo en https://api.telegram.org/bot{FAKE_TOKEN}/sendMessage " + "x" * 600
    cleaned = safe_error(text)
    assert FAKE_TOKEN not in cleaned and "bot<oculto>" in cleaned
    assert len(cleaned) == 500


def test_safe_error_borra_tambien_tokens_desconocidos_con_forma_de_token():
    other = "987654321:ZZotroTokenConFormaValida_1234567890"
    assert other not in safe_error(f"url .../bot{other}/getMe")


def test_filtro_de_logs_borra_el_token():
    register_token(FAKE_TOKEN)
    record = logging.LogRecord("x", logging.ERROR, __file__, 1, "token=%s", (FAKE_TOKEN,), None)
    RedactTokenFilter().filter(record)
    assert FAKE_TOKEN not in record.getMessage()


@pytest.mark.parametrize(("error", "expected"), [
    (TelegramError("red", "x"), "no se envió"),
    (TelegramError("timeout", "x"), "no se sabe si recibió"),
    (TelegramError("api", "Too Many Requests", status=429, retry_after=30), "reintenta en 30 s"),
    (TelegramError("api", "Forbidden: bot was blocked by the user", status=403), "403"),
])
def test_descripcion_de_errores(error, expected):
    assert expected in describe_error(error)


def _settings(**values) -> Settings:
    base = {"db_host": "h", "db_port": 1, "db_name": "n_test", "db_user": "u", "db_password": "p"}
    return Settings(_env_file=None, **base, **values)  # type: ignore[call-arg]


def test_sin_telegram_mode_no_arranca_con_mensaje_claro():
    with pytest.raises(TelegramConfigError, match="Falta TELEGRAM_MODE"):
        telegram_mode(_settings(telegram_mode=""))


def test_modo_invalido_no_arranca():
    with pytest.raises(TelegramConfigError, match="conectado' o 'simulado"):
        telegram_mode(_settings(telegram_mode="real"))


def test_conectado_sin_token_no_arranca_y_no_muestra_secretos():
    with pytest.raises(TelegramConfigError, match="requiere TELEGRAM_BOT_TOKEN"):
        telegram_mode(_settings(telegram_mode="conectado", telegram_bot_token="  "))


def test_modos_validos():
    assert telegram_mode(_settings(telegram_mode="Simulado")) == "simulado"
    assert telegram_mode(_settings(telegram_mode="conectado", telegram_bot_token=FAKE_TOKEN)) == "conectado"


def test_health_informa_el_modo(client):
    assert client.get("/health").json()["telegram"] == "simulado"
