"""Entorno aislado para las pruebas de certeza-app: HOME temporal, sin modelos, sin red y sin la boveda real."""
from __future__ import annotations

import os
import subprocess
import sys
import sysconfig
from pathlib import Path

import pytest

APP = Path(__file__).resolve().parents[1]
RAIZ = APP.parent
for p in (APP, RAIZ):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))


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
    monkeypatch.delenv("CERTEZA_PRIVACIDAD", raising=False)
    # `conectar` busca configuraciones de clientes tambien en estas carpetas: todas dentro del HOME temporal.
    monkeypatch.setenv("APPDATA", str(home / "AppData" / "Roaming"))
    monkeypatch.setenv("LOCALAPPDATA", str(home / "AppData" / "Local"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    for var in ("CODEX_HOME", "COPILOT_HOME", "CLINE_DATA_DIR", "CLINE_MCP_SETTINGS_PATH", "CERTEZA_GH_REPO",
                "CERTEZA_R2_ENDPOINT"):
        monkeypatch.delenv(var, raising=False)
    yield
    motor = sys.modules.get("certeza_motor")
    if motor is not None:  # la guarda de red de air-gapped no pasa de una prueba a otra
        motor.politica_desactivar()


@pytest.fixture
def proyecto(tmp_path) -> Path:
    raiz = tmp_path / "proyecto"
    (raiz / "memoria" / "notas").mkdir(parents=True)
    (raiz / "memoria" / "notas" / "uno.md").write_text("# Uno\n", encoding="utf-8")
    return raiz


@pytest.fixture(scope="session")
def python_app(tmp_path_factory) -> str:
    """Python de un entorno virtual con certeza_app instalado por un .pth, como en el paquete final: asi la prueba
    lanza de verdad `python -I -m certeza_app.rpc` (-I no mira la carpeta actual ni PYTHONPATH)."""
    venv = tmp_path_factory.mktemp("venv-app")
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(venv)], check=True, capture_output=True)
    exe = venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    purelib = subprocess.run([str(exe), "-I", "-c", "import sysconfig; print(sysconfig.get_path('purelib'))"],
                             check=True, capture_output=True, text=True).stdout.strip()
    assert purelib and purelib != sysconfig.get_path("purelib")
    Path(purelib, "certeza_app_pruebas.pth").write_text(str(APP) + "\n", encoding="utf-8")
    return str(exe)
