"""UI estática de equipo y aislamiento respecto a la API autenticada."""
from __future__ import annotations

import sys

import pytest
from starlette.testclient import TestClient

from certeza_server.app import Config, crear_app

ORIGEN = "https://equipo.example"
CSP = ("default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
       "script-src 'self'; connect-src 'self'; frame-ancestors 'none'")
INDICE = '<link rel="stylesheet" href="/assets/app.css"><script type="module" src="/assets/app.js"></script>'


@pytest.fixture
def bundle(tmp_path):
    ui = tmp_path / "dist"
    assets = ui / "assets"
    assets.mkdir(parents=True)
    (ui / "index.html").write_text(INDICE, encoding="utf-8")
    (assets / "app.js").write_text("export {};", encoding="utf-8")
    (assets / "app.css").write_text("body {}", encoding="utf-8")
    (ui / ".oculta").mkdir()
    (ui / ".oculta" / "app.js").write_text("oculto", encoding="utf-8")
    return ui


def comprobar_cabeceras(res):
    assert res.headers["content-security-policy"] == CSP
    assert res.headers["x-content-type-options"] == "nosniff"
    assert res.headers["x-frame-options"] == "DENY"  # sin clickjacking (H16)
    assert res.headers["referrer-policy"] == "no-referrer"
    assert "set-cookie" not in res.headers


def test_bundle_y_fallback_spa(datos, bundle, monkeypatch):
    monkeypatch.setenv("CERTEZA_SERVER_UI_DIR", str(bundle))
    with TestClient(crear_app(Config(datos, procesos=0))) as cliente:
        for ruta in ("/app", "/app/", "/app/index.html", "/app/notas/fibra/"):
            res = cliente.get(ruta, follow_redirects=False)
            assert res.status_code == 200 and res.headers["content-type"].startswith("text/html")
            assert res.text == INDICE.replace('="/assets/', '="/app/assets/')
            comprobar_cabeceras(res)
        for nombre, contenido, tipo in (("app.js", "export {};", "javascript"), ("app.css", "body {}", "text/css")):
            res = cliente.get(f"/app/assets/{nombre}")
            assert res.status_code == 200 and res.text == contenido
            assert tipo in res.headers["content-type"]
            comprobar_cabeceras(res)
        for ruta in ("/app/assets/no-existe", "/app/notas/no-existe.js"):
            res = cliente.get(ruta)
            assert res.status_code == 404 and res.json()["error"] == "NOT_FOUND"
            comprobar_cabeceras(res)
        res = cliente.post("/app/notas")
        assert res.status_code == 405
        comprobar_cabeceras(res)


@pytest.mark.parametrize("ruta", ("/app/%2e%2e/fuera.js", "/app/notas/%2e%2e/index.html",
                                  "/app/%252e%252e/fuera.js", "/app/.oculta/app.js",
                                  "/app/notas%5c..%5cindex.html"))
def test_ruta_rechazada(datos, bundle, ruta):
    with TestClient(crear_app(Config(datos, procesos=0), ui_dir=bundle)) as cliente:
        res = cliente.get(ruta)
        assert res.status_code == 404 and res.json()["error"] == "NOT_FOUND"
        comprobar_cabeceras(res)


def test_ruta_con_punto_punto_literal(datos, bundle):
    app = crear_app(Config(datos, procesos=0), ui_dir=bundle)

    async def entregar_ruta_sin_normalizar(scope, receive, send):
        # httpx normaliza los segmentos literales antes de entregarlos a ASGI.
        if scope["type"] == "http":
            scope = {**scope, "path": "/app/notas/../index.html", "raw_path": b"/app/notas/../index.html"}
        await app(scope, receive, send)

    with TestClient(entregar_ruta_sin_normalizar) as cliente:
        res = cliente.get("/app/")
        assert res.status_code == 404 and res.json()["error"] == "NOT_FOUND"
        comprobar_cabeceras(res)


def test_enlaces_fuera_de_la_ui(datos, tmp_path, bundle):
    fuera = tmp_path / "fuera"
    fuera.mkdir()
    (fuera / "privado.js").write_text("externo", encoding="utf-8")
    enlace = bundle / "enlace"
    try:
        enlace.symlink_to(fuera, target_is_directory=True)
    except OSError as exc:
        if sys.platform != "win32" or exc.winerror != 1314:
            raise
        # Windows sin el privilegio de crear symlinks permite junctions de directorio.
        from _winapi import CreateJunction

        CreateJunction(str(fuera), str(enlace))
    with TestClient(crear_app(Config(datos, procesos=0), ui_dir=bundle)) as cliente:
        for ruta in ("/app/enlace/privado.js", "/app/enlace/ruta-spa"):
            res = cliente.get(ruta)
            assert res.status_code == 404 and res.json()["error"] == "NOT_FOUND"
            comprobar_cabeceras(res)


@pytest.mark.parametrize("configurada", [False, True])
def test_sin_bundle(datos, tmp_path, monkeypatch, configurada):
    monkeypatch.delenv("CERTEZA_SERVER_UI_DIR", raising=False)
    ui_dir = tmp_path / "no-existe" if configurada else None
    with TestClient(crear_app(Config(datos, procesos=0), ui_dir=ui_dir)) as cliente:
        for ruta in ("/app", "/app/"):
            res = cliente.get(ruta, follow_redirects=False)
            assert res.status_code == 404 and res.json()["error"] == "NOT_FOUND"
            comprobar_cabeceras(res)
        assert cliente.get("/salud").status_code == 200
        assert cliente.get("/v1/notas").status_code == 401


def test_ui_no_autentica_la_api(datos, bundle):
    app = crear_app(Config(datos, procesos=0, origenes=[ORIGEN]), ui_dir=bundle)
    control = app.state.control
    clave = control.crear_clave(control.crear_espacio("Equipo"), "lectura")
    with TestClient(app, base_url=ORIGEN) as cliente:
        comprobar_cabeceras(cliente.get("/app"))
        rechazada = cliente.get("/app/assets/app.js", headers={"Origin": "https://otro.example"})
        assert rechazada.status_code == 403
        comprobar_cabeceras(rechazada)
        for cabeceras in ({"Origin": ORIGEN}, {"Origin": ORIGEN, "Cookie": f"token={clave}"}):
            res = cliente.get("/v1/notas", headers=cabeceras)
            assert res.status_code == 401 and res.headers["www-authenticate"] == "Bearer"
            assert "set-cookie" not in res.headers
        auth = {"Authorization": f"Bearer {clave}"}
        assert cliente.get("/v1/notas", headers={**auth, "Origin": "https://otro.example"}).status_code == 403
        res = cliente.get("/v1/notas", headers={**auth, "Origin": ORIGEN})
        assert res.status_code == 200 and res.json() == {"notas": []}
        assert "set-cookie" not in res.headers
