"""Pruebas de la puerta: git aislado de la configuracion del usuario (sin firmas, ganchos ni plantillas)."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

PUERTA = Path(__file__).resolve().parents[1]
RAIZ = PUERTA.parent
if str(PUERTA) not in sys.path:
    sys.path.insert(0, str(PUERTA))


@pytest.fixture(autouse=True)
def git_aislado(tmp_path, monkeypatch):
    vacio = tmp_path / "gitconfig-vacio"
    vacio.write_text("", encoding="utf-8")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(vacio))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    for var in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "CERTEZA_LANG", "GITHUB_OUTPUT"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("LANG", "es_ES.UTF-8")


def git(repo: Path, *args: str) -> str:
    r = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr
    return r.stdout
