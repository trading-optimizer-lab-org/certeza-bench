"""Entorno aislado para las pruebas de certeza-server: HOME temporal, sin modelos ONNX ni trabajador ni red."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[2]
for p in (RAIZ, RAIZ / "servidor"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

SECRETO = "sk-ant-" + "a1B2" * 8  # parece una clave de API (se monta en tiempo de ejecucion)


@pytest.fixture(autouse=True)
def entorno_aislado(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    monkeypatch.setenv("CERTEZA_PROYECTOS", str(tmp_path / "proyectos.json"))
    for var, valor in (("MEM_NO_AUTO_SYNC", "1"), ("MEM_NO_SEMANTIC", "1"), ("MEM_NO_WORKER", "1"),
                       ("MEM_NO_LOG", "1")):
        monkeypatch.setenv(var, valor)
    for var in ("MEM_WORKER_ADDR", "MEM_WORKER_TOKEN_FILE", "MEM_EMBEDDER", "MEM_RERANKER", "CERTEZA_SERVER_DATOS",
                "CERTEZA_SERVER_JWT_EMISOR", "CERTEZA_EXAMEN_EXTERNO"):
        monkeypatch.delenv(var, raising=False)
    yield


@pytest.fixture
def datos(tmp_path) -> Path:
    return tmp_path / "datos"


@pytest.fixture
def servidor(datos):
    """App en proceso (procesos=0: un hilo) con dos espacios y sus claves."""
    from starlette.testclient import TestClient

    from certeza_server.app import Config, crear_app

    app = crear_app(Config(datos=datos, procesos=0, origenes=["https://app.ejemplo.test"]))
    control = app.state.control
    a = control.crear_espacio("A")
    b = control.crear_espacio("B")
    claves = {
        "a_escritura": control.crear_clave(a, "escritura"),
        "a_lectura": control.crear_clave(a, "lectura"),
        "b_escritura": control.crear_clave(b, "escritura"),
        # Permisos de persona: confirmar saca de la cuarentena lo de otros; admin importa archivos de control.
        "a_confirmar": control.crear_clave(a, "confirmar"),
        "b_admin": control.crear_clave(b, "admin"),
    }
    with TestClient(app) as cliente:
        yield cliente, control, {"a": a, "b": b}, claves


def auth(clave: str) -> dict:
    return {"Authorization": f"Bearer {clave}"}


def nota(nombre: str, cuerpo: str, desc: str = "") -> bytes:
    cab = f"---\nname: {nombre}\ndescription: {desc or nombre}\nconfirmada: 2026-12-10\nfuente: prueba\n---\n"
    return (cab + cuerpo + "\n").encode("utf-8")
