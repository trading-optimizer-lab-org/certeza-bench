"""Validacion opcional de JWT de un proveedor OAuth externo y grupo de procesos real."""
from __future__ import annotations

import time

import pytest
from conftest import auth, nota


def test_jwt_bearer_externo_y_metadatos_del_recurso(datos, tmp_path):
    jwt = pytest.importorskip("jwt")
    from starlette.testclient import TestClient

    from certeza_server.acceso import ConfigJWT
    from certeza_server.app import Config, crear_app

    secreto = tmp_path / "hs256.key"
    secreto.write_bytes(b"secreto-de-prueba-con-longitud-suficiente-para-hs256")
    cfg = Config(datos=datos, procesos=0, url_publica="https://certeza.ejemplo.test",
                 jwt=ConfigJWT(emisor="https://idp.ejemplo.test", audiencia="https://certeza.ejemplo.test/mcp",
                               algoritmos=["HS256"], clave_archivo=str(secreto)))
    app = crear_app(cfg)
    esp = app.state.control.crear_espacio("A")

    def token(**cambios):
        datos_t = {"iss": "https://idp.ejemplo.test", "aud": "https://certeza.ejemplo.test/mcp", "sub": "ana",
                   "exp": int(time.time()) + 300, "scope": "certeza:lectura", "certeza_espacio": esp, **cambios}
        return jwt.encode(datos_t, secreto.read_bytes(), algorithm="HS256")

    with TestClient(app) as cli:
        assert cli.post("/v1/ask", json={"q": "x"}, headers=auth(token())).status_code == 200
        r = cli.put("/v1/notas/notas/x.md", content=nota("x", "texto suficiente"), headers=auth(token()))
        assert r.status_code == 403, "scope de lectura no escribe"
        r = cli.put("/v1/notas/notas/x.md", content=nota("x", "texto suficiente"),
                    headers=auth(token(scope="certeza:lectura certeza:escritura")))
        assert r.status_code == 200
        for malo in (token(aud="https://otro.test/mcp"), token(iss="https://otro-idp.test"),
                     token(exp=int(time.time()) - 10)):
            r = cli.post("/v1/ask", json={"q": "x"}, headers=auth(malo))
            assert r.status_code == 401
            assert "resource_metadata=" in r.headers["www-authenticate"]
        assert cli.post("/v1/ask", json={"q": "x"}, headers=auth(token(certeza_espacio=""))).status_code == 403
        meta = cli.get("/.well-known/oauth-protected-resource/mcp").json()
        assert meta["resource"] == "https://certeza.ejemplo.test/mcp"
        assert meta["authorization_servers"] == ["https://idp.ejemplo.test"]
        assert "certeza:escritura" in meta["scopes_supported"]


def test_sin_jwt_no_hay_metadatos_ni_tokens_ajenos(servidor):
    cli, *_ = servidor
    assert cli.get("/.well-known/oauth-protected-resource").status_code == 404
    assert cli.post("/v1/ask", json={"q": "x"}, headers=auth("eyJ.no.valido")).status_code == 401


def test_grupo_de_procesos_real(datos):
    """Un proceso de verdad (spawn en Windows): mismo resultado y el espacio siempre va al mismo proceso."""
    from starlette.testclient import TestClient

    from certeza_server.app import Config, Grupo, crear_app

    app = crear_app(Config(datos=datos, procesos=2))
    control = app.state.control
    a = control.crear_espacio("A")
    clave = control.crear_clave(a, "escritura")
    g = Grupo(3, datos)
    assert len({g.indice(a) for _ in range(5)}) == 1
    g.cerrar()
    with TestClient(app) as cli:
        h = auth(clave)
        r = cli.put("/v1/notas/notas/n.md", content=nota("n", "El servidor usa procesos y no hilos compartidos."),
                    headers=h)
        assert r.status_code == 200, r.text
        r = cli.post("/v1/ask", json={"q": "procesos o hilos"}, headers=h)
        assert r.status_code == 200 and "procesos" in r.json()["texto"]


def test_jwt_rechaza_mezclar_hs_con_clave_publica(tmp_path):
    pytest.importorskip("jwt")
    from certeza_server.acceso import ConfigJWT, ValidadorJWT

    pem = tmp_path / "pub.pem"
    pem.write_bytes(b"-----BEGIN PUBLIC KEY-----\nMFkw\n-----END PUBLIC KEY-----\n")
    with pytest.raises(ValueError):
        ValidadorJWT(ConfigJWT(emisor="e", audiencia="a", algoritmos=["RS256", "HS256"], clave_archivo=str(pem)))


def test_proceso_caido_se_sustituye(datos):
    import asyncio
    import os

    from certeza_server.acceso import Principal
    from certeza_server.app import Grupo

    g = Grupo(1, datos)
    p = Principal(espacio="00000000-0000-4000-8000-000000000000", permiso="lectura", origen="clave")
    viejo = g.ejecutores[0]
    viejo.submit(os._exit, 3)  # el proceso muere como si lo matara el sistema
    for _ in range(50):
        res = asyncio.run(g.llamar(p, "exportar", {}, 30.0))
        if g.ejecutores[0] is not viejo:
            break
    assert res == {"ok": False, "code": "BUSY"} and g.ejecutores[0] is not viejo
    res = asyncio.run(g.llamar(p, "exportar", {}, 30.0))
    assert res["ok"] is False and res["code"] == "PROJECT_UNKNOWN", "el proceso nuevo atiende"
    g.cerrar()
