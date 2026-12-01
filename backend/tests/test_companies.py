"""Catálogo de empresas clientes (alcance.md:34, HU-02:31)."""

from tests.conftest import bearer, integration_headers, session_headers


def test_admin_ve_solo_las_empresas_de_su_organizacion(client, data):
    response = client.get("/empresas", headers=session_headers(client, data.admin))
    assert response.status_code == 200
    assert response.json() == [
        {"id": data.company_a, "name": "Cliente A"},
        {"id": data.company_a2, "name": "Cliente A2"},
    ]


def test_agente_tambien_consulta_el_catalogo(client, data):
    response = client.get("/empresas", headers=session_headers(client, data.agent))
    assert [c["id"] for c in response.json()] == [data.company_a, data.company_a2]


def test_otra_organizacion_ve_solo_lo_suyo(client, data):
    response = client.get("/empresas", headers=session_headers(client, data.admin_b))
    assert response.json() == [{"id": data.company_b, "name": "Cliente B"}]


def test_sin_sesion_o_con_credencial_de_integracion_401(client, data):
    assert client.get("/empresas").status_code == 401
    assert client.get("/empresas", headers=bearer("no-es-un-token")).status_code == 401
    assert client.get("/empresas", headers=integration_headers(data.cred)).status_code == 401
