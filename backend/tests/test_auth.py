"""Login, sesiones, roles y límite de intentos (HU-01)."""

from datetime import timedelta

import pytest
from sqlalchemy import func, select, text

from app.auth import service
from app.models import UserSession
from app.models.base import utc_now
from tests.conftest import bearer, client_from_ip, login

GENERIC_401 = {
    "error": {"code": "credenciales_invalidas", "message": "Correo o contraseña incorrectos."}
}
SENSITIVE_KEYS = ("password_hash", "token_hash", "secret_hash", "password")


# ------------------------------------------------------------------------ login


def test_login_correcto_devuelve_token_usuario_y_organizacion(client, data):
    response = login(client, data.admin.email, data.admin.password)

    assert response.status_code == 200
    body = response.json()
    assert body["token_type"] == "bearer"
    assert len(body["token"]) >= 40
    assert body["expires_at"].endswith("Z")
    assert body["user"] == {
        "id": data.admin.id,
        "email": data.admin.email,
        "full_name": "Admin",
        "role": "ADMIN",
        "organization": {"id": data.org_a, "name": "Org A"},
    }
    for key in SENSITIVE_KEYS:
        assert key not in response.text


def test_login_normaliza_el_correo(client, data):
    response = login(client, "  ADMIN@A.Test ", data.admin.password)
    assert response.status_code == 200


def test_sesion_guarda_solo_el_hash_y_dura_8_horas(client, data, db):
    token = login(client, data.agent.email, data.agent.password).json()["token"]

    stored = db.scalars(select(UserSession)).one()
    assert stored.token_hash != token
    assert len(stored.token_hash) == 64
    assert token not in str(db.execute(text("SELECT * FROM sessions")).all())
    assert stored.expires_at - stored.created_at == timedelta(hours=8)


def test_contrasena_incorrecta_responde_401_generico(client, data):
    response = login(client, data.admin.email, "no-es-la-contraseña")

    assert response.status_code == 401
    assert response.json() == GENERIC_401
    assert response.headers["WWW-Authenticate"] == "Bearer"


def test_usuario_inactivo_responde_el_mismo_401(client, data):
    response = login(client, data.inactive.email, data.inactive.password)

    assert response.status_code == 401
    assert response.json() == GENERIC_401


def test_correo_inexistente_mismo_codigo_mensaje_y_verifica_argon2(client, data, monkeypatch):
    calls = []
    original = service.verify_password

    def spy(password_hash: str, password: str) -> bool:
        calls.append(password_hash)
        return original(password_hash, password)

    monkeypatch.setattr(service, "verify_password", spy)

    missing = login(client, "nadie@a.test", "cualquiera")
    wrong = login(client, data.admin.email, "cualquiera")

    assert missing.status_code == wrong.status_code == 401
    assert missing.json() == wrong.json() == GENERIC_401
    # También con un correo inexistente se ejecuta Argon2 (contra el hash ficticio).
    assert len(calls) == 2
    assert calls[0] == service.DUMMY_PASSWORD_HASH


@pytest.mark.parametrize(
    "payload",
    [
        {"email": "admin@a.test", "password": "x" * 257},  # contraseña demasiado larga
        {"email": "a" * 250 + "@a.test", "password": "Clave-Reconocible-42"},  # correo largo
        {"email": "sin-arroba", "password": "Clave-Reconocible-42"},
        {"email": "admin@a.test", "password": ""},
        {"email": "admin@a.test"},
        {"email": "admin@a.test", "password": 12345},  # estricto: no convierte números
        {"email": "admin@a.test", "password": "Clave-Reconocible-42", "rol": "ADMIN"},  # extra
    ],
)
def test_entradas_invalidas_responden_422_sin_repetir_el_valor(client, data, payload, monkeypatch):
    calls = []
    monkeypatch.setattr(service, "verify_password", lambda *a: calls.append(1) or False)

    response = client.post("/auth/login", json=payload)

    assert response.status_code == 422
    body = response.json()
    assert body["error"]["code"] == "datos_invalidos"
    assert body["error"]["details"]
    for detail in body["error"]["details"]:
        assert set(detail) == {"campo", "mensaje"}  # sin la clave "input" de FastAPI
    password = payload.get("password")
    if isinstance(password, str) and password:
        assert password not in response.text
    assert calls == []  # nunca llega a Argon2


# ----------------------------------------------------------------- sesión y /me


def test_me_devuelve_usuario_rol_y_organizacion(client, data):
    token = login(client, data.agent.email, data.agent.password).json()["token"]

    response = client.get("/auth/me", headers=bearer(token))

    assert response.status_code == 200
    assert response.json()["role"] == "AGENTE"
    assert response.json()["organization"] == {"id": data.org_a, "name": "Org A"}


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Authorization": "Bearer"},
        {"Authorization": "Basic abc"},
        {"Authorization": "Bearer token-inventado"},
        {"Authorization": "Bearer " + "x" * 600},
    ],
)
def test_sin_token_valido_responde_401(client, data, headers):
    response = client.get("/auth/me", headers=headers)

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "no_autenticado"
    assert response.headers["WWW-Authenticate"] == "Bearer"


def test_token_en_la_url_no_se_acepta(client, data):
    token = login(client, data.agent.email, data.agent.password).json()["token"]
    assert client.get(f"/auth/me?token={token}").status_code == 401


def test_token_vencido_responde_401(client, data, db):
    token = login(client, data.agent.email, data.agent.password).json()["token"]
    now = utc_now()
    db.execute(
        text("UPDATE sessions SET created_at = :c, expires_at = :e"),
        {"c": now - timedelta(hours=10), "e": now - timedelta(seconds=1)},
    )
    db.commit()

    assert client.get("/auth/me", headers=bearer(token)).status_code == 401


def test_logout_revoca_la_sesion_y_reutilizar_el_token_da_401(client, data, db):
    token = login(client, data.agent.email, data.agent.password).json()["token"]

    response = client.post("/auth/logout", headers=bearer(token))

    assert response.status_code == 204
    assert db.scalar(select(UserSession.revoked_at)) is not None
    assert client.get("/auth/me", headers=bearer(token)).status_code == 401
    assert client.post("/auth/logout", headers=bearer(token)).status_code == 401


def test_logout_solo_revoca_la_sesion_actual(client, data):
    first = login(client, data.agent.email, data.agent.password).json()["token"]
    second = login(client, data.agent.email, data.agent.password).json()["token"]

    client.post("/auth/logout", headers=bearer(first))

    assert client.get("/auth/me", headers=bearer(first)).status_code == 401
    assert client.get("/auth/me", headers=bearer(second)).status_code == 200


def test_usuario_desactivado_con_sesion_viva_responde_401(client, data, db):
    token = login(client, data.agent.email, data.agent.password).json()["token"]
    assert client.get("/auth/me", headers=bearer(token)).status_code == 200

    db.execute(text("UPDATE users SET is_active = 0 WHERE id = :id"), {"id": data.agent.id})
    db.commit()

    assert client.get("/auth/me", headers=bearer(token)).status_code == 401


def test_revoke_all_sessions_cierra_todas_las_sesiones(client, data, db):
    tokens = [login(client, data.agent.email, data.agent.password).json()["token"] for _ in range(2)]

    assert service.revoke_all_sessions(db, data.agent.id) == 2

    for token in tokens:
        assert client.get("/auth/me", headers=bearer(token)).status_code == 401


def test_login_borra_sesiones_viejas_del_mismo_usuario(client, data, db):
    login(client, data.agent.email, data.agent.password)
    login(client, data.admin.email, data.admin.password)
    old = utc_now() - timedelta(days=3)
    db.execute(
        text("UPDATE sessions SET created_at = :c, expires_at = :e"),
        {"c": old, "e": old + timedelta(hours=8)},
    )
    db.commit()

    login(client, data.agent.email, data.agent.password)

    counts = dict(db.execute(
        select(UserSession.user_id, func.count()).group_by(UserSession.user_id)
    ).all())
    assert counts == {data.agent.id: 1, data.admin.id: 1}  # la vieja del admin sigue


# ---------------------------------------------------------------- roles y tokens


def test_rol_incorrecto_responde_403(client, data):
    agent_token = login(client, data.agent.email, data.agent.password).json()["token"]
    admin_token = login(client, data.admin.email, data.admin.password).json()["token"]

    denied = client.get("/_prueba/solo-admin", headers=bearer(agent_token))
    allowed = client.get("/_prueba/solo-admin", headers=bearer(admin_token))

    assert denied.status_code == 403
    assert denied.json()["error"]["code"] == "sin_permiso"
    assert allowed.status_code == 200


def test_sin_sesion_la_ruta_con_rol_responde_401_no_403(client, data):
    assert client.get("/_prueba/solo-admin").status_code == 401


def test_credencial_de_integracion_no_sirve_como_sesion(client, data):
    assert client.get("/auth/me", headers=bearer(data.credential_token)).status_code == 401
    assert client.post("/auth/logout", headers=bearer(data.credential_token)).status_code == 401


# --------------------------------------------------------- cabeceras de seguridad


def test_cabeceras_de_seguridad_y_no_store_en_auth(client, data):
    response = login(client, data.admin.email, data.admin.password)
    failed = login(client, data.admin.email, "mala")

    for r in (response, failed):
        assert r.headers["Cache-Control"] == "no-store"
        assert r.headers["X-Content-Type-Options"] == "nosniff"
        assert r.headers["X-Frame-Options"] == "DENY"
        assert r.headers["Content-Security-Policy"].startswith("default-src 'none'")


def test_cors_solo_permite_el_origen_del_frontend(client):
    allowed = client.options(
        "/auth/login",
        headers={"Origin": "http://localhost:5173", "Access-Control-Request-Method": "POST"},
    )
    denied = client.options(
        "/auth/login",
        headers={"Origin": "http://evil.test", "Access-Control-Request-Method": "POST"},
    )

    assert allowed.headers.get("access-control-allow-origin") == "http://localhost:5173"
    assert "access-control-allow-origin" not in denied.headers


# --------------------------------------------------------------- límite de intentos


def test_bloqueo_tras_5_fallos_por_correo_e_ip_y_desbloqueo_tras_la_ventana(
    client, data, clock, monkeypatch
):
    for _ in range(5):
        assert login(client, data.agent.email, "mala").status_code == 401

    calls = []
    original = service.verify_password
    monkeypatch.setattr(service, "verify_password", lambda *a: calls.append(1) or original(*a))

    blocked = login(client, data.agent.email, data.agent.password)  # incluso la correcta

    assert blocked.status_code == 429
    assert blocked.json()["error"]["code"] == "demasiados_intentos"
    assert 1 <= int(blocked.headers["Retry-After"]) <= 900
    assert calls == []  # el bloqueo se comprueba ANTES de Argon2

    clock.advance(901)
    assert login(client, data.agent.email, data.agent.password).status_code == 200


def test_bloqueo_no_revela_si_el_correo_existe(client, data):
    for email in (data.agent.email, "nadie@a.test"):
        for _ in range(5):
            login(client, email, "mala")

    existing = login(client, data.agent.email, "mala")
    missing = login(client, "nadie@a.test", "mala")

    assert existing.status_code == missing.status_code == 429
    assert existing.json() == missing.json()


def test_bloqueo_por_correo_e_ip_no_afecta_a_otra_ip(app, client, data):
    for _ in range(5):
        login(client, data.agent.email, "mala")
    assert login(client, data.agent.email, data.agent.password).status_code == 429

    with client_from_ip(app, "203.0.113.7") as other:
        assert login(other, data.agent.email, data.agent.password).status_code == 200


def test_bloqueo_por_ip_tras_20_fallos_con_correos_distintos(app, data, clock):
    with client_from_ip(app, "198.51.100.1") as attacker:
        for i in range(20):
            assert login(attacker, f"victima{i}@a.test", "mala").status_code == 401
        assert login(attacker, data.admin.email, data.admin.password).status_code == 429

        clock.advance(901)
        assert login(attacker, data.admin.email, data.admin.password).status_code == 200


def test_login_correcto_reinicia_el_contador_de_esa_combinacion(client, data):
    for _ in range(4):
        login(client, data.agent.email, "mala")
    assert login(client, data.agent.email, data.agent.password).status_code == 200
    for _ in range(4):
        assert login(client, data.agent.email, "mala").status_code == 401
    assert login(client, data.agent.email, data.agent.password).status_code == 200
