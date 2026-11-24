"""Ninguna respuesta (salvo el token del login, una sola vez) ni ningún log contiene
contraseñas, tokens o secretos de credenciales."""

import logging

from tests.conftest import bearer, login


def test_ni_respuestas_ni_logs_contienen_secretos(client, data, caplog):
    caplog.set_level(logging.DEBUG)  # todo: app, SQLAlchemy, uvicorn...
    responses = []

    ok = login(client, data.agent.email, data.agent.password)
    token = ok.json()["token"]
    responses += [
        login(client, data.agent.email, "contraseña-equivocada-123"),
        login(client, data.inactive.email, data.inactive.password),
        login(client, "nadie@a.test", data.admin.password),
        client.post("/auth/login", json={"email": data.admin.email, "password": "y" * 300}),
        client.get("/auth/me", headers=bearer(token)),
        client.get("/_prueba/integracion", headers=bearer(data.credential_token)),
        client.get("/_prueba/integracion", headers=bearer(data.credential_token + "x")),
        client.post("/auth/logout", headers=bearer(token)),
        client.get("/auth/me", headers=bearer(token)),
    ]
    for _ in range(6):
        responses.append(login(client, data.admin.email, "otra-contraseña-mala"))

    secrets = [
        data.agent.password,
        data.inactive.password,
        data.admin.password,
        "contraseña-equivocada-123",
        "otra-contraseña-mala",
        "y" * 300,
        token,
        data.credential_token,
        data.credential_token.partition("_")[2],  # el secreto sin prefijo
    ]

    logs = "\n".join(record.getMessage() for record in caplog.records)
    assert "evento=login_ok" in logs
    assert "evento=login_fallido" in logs
    assert "evento=login_bloqueado" in logs
    assert "evento=logout" in logs
    assert "evento=credencial_rechazada" in logs
    for secret in secrets:
        assert secret not in logs
        for response in responses:
            assert secret not in response.text

    # El token aparece solo en la respuesta del login que lo creó.
    assert token in ok.text
    for key in ("password_hash", "token_hash", "secret_hash"):
        assert key not in ok.text
