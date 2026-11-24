"""Autenticación con credencial de integración (Authorization: Bearer <prefijo>_<secreto>)."""

import pytest

from tests.conftest import bearer, login

ROUTE = "/_prueba/integracion"


def test_credencial_valida_identifica_organizacion_y_empresa(client, data):
    response = client.get(ROUTE, headers=bearer(data.credential_token))

    assert response.status_code == 200
    assert response.json() == {
        "credential_id": data.credential_id,
        "org_id": data.org_a,
        "client_company_id": data.company_a,
    }


def _tampered_secret(token: str) -> str:
    prefix, _, secret = token.partition("_")
    return f"{prefix}_{'A' if secret[0] != 'A' else 'B'}{secret[1:]}"


@pytest.mark.parametrize(
    "make_token",
    [
        pytest.param(_tampered_secret, id="secreto_incorrecto"),
        pytest.param(lambda t: "0123456789ab_" + t.partition("_")[2], id="prefijo_inexistente"),
        pytest.param(lambda t: t.partition("_")[2], id="sin_prefijo"),
        pytest.param(lambda t: t.partition("_")[0] + "_", id="sin_secreto"),
        pytest.param(lambda t: t.upper(), id="prefijo_en_mayusculas"),
    ],
)
def test_credencial_invalida_responde_401(client, data, make_token):
    response = client.get(ROUTE, headers=bearer(make_token(data.credential_token)))

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "no_autenticado"


def test_credencial_inactiva_responde_401(client, data):
    assert client.get(ROUTE, headers=bearer(data.inactive_credential_token)).status_code == 401


def test_sin_cabecera_responde_401(client, data):
    assert client.get(ROUTE).status_code == 401


def test_token_de_sesion_no_sirve_como_credencial(client, data):
    token = login(client, data.admin.email, data.admin.password).json()["token"]

    assert client.get(ROUTE, headers=bearer(token)).status_code == 401
