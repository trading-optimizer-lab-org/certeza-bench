"""Entorno aislado para todas las pruebas.

Ninguna prueba puede tocar el HOME real (~/.certeza/nube.json con la clave real), el registro real
(proyectos.json), la boveda real ni la red: HOME, registro y token de gh se redirigen a temporales.
"""
from __future__ import annotations

import functools
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]
if str(RAIZ) not in sys.path:
    sys.path.insert(0, str(RAIZ))
sys.path.insert(0, str(Path(__file__).resolve().parent))

ENV_A_BORRAR = (
    "GITHUB_TOKEN", "GH_TOKEN", "CERTEZA_GH_REPO", "CERTEZA_R2_ENDPOINT", "CERTEZA_R2_BUCKET", "CERTEZA_R2_ACCESS_KEY",
    "CERTEZA_R2_SECRET_KEY", "CERTEZA_R2_REGION", "CERTEZA_KEY", "CERTEZA_CLOUD_BACKEND", "AWS_SESSION_TOKEN",
    "CERTEZA_HOME", "MEM_EMBEDDER", "MEM_RERANKER", "MEM_NO_RERANK", "CERTEZA_EXAMEN_EXTERNO",
    "MEM_WORKER_STATE", "MEM_WORKER_IDLE_S", "MEM_WORKER_DIR", "MEM_WORKER_LOCAL", "MEM_VEC_LOCK_TIMEOUT",
    "MEM_NO_LOCAL_ONNX", "MEM_ALLOW_LOCAL_ONNX", "MEM_ONNX_THREADS",
)


@pytest.fixture(autouse=True)
def entorno_aislado(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    monkeypatch.setenv("CERTEZA_PROYECTOS", str(tmp_path / "proyectos.json"))
    monkeypatch.setenv("MEM_NO_AUTO_SYNC", "1")
    monkeypatch.setenv("MEM_NO_SEMANTIC", "1")
    monkeypatch.setenv("MEM_NO_WORKER", "1")
    monkeypatch.setenv("MEM_NO_LOG", "1")
    for v in ENV_A_BORRAR:
        monkeypatch.delenv(v, raising=False)
    import nube.config

    monkeypatch.setattr(nube.config, "gh_cli_token", lambda: "")
    yield home


@pytest.fixture(scope="session")
def _gh_falso_dir(tmp_path_factory) -> Path:
    """Carpeta con un `gh` que siempre falla, para que ningun subproceso use el gh real (ni su token)."""
    d = tmp_path_factory.mktemp("gh_falso")
    if os.name == "nt":
        # CreateProcess solo busca .exe: una copia de whoami.exe sale con 1, sin leer stdin ni escribir stdout.
        shutil.copy2(Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "whoami.exe", d / "gh.exe")
    else:
        p = d / "gh"
        p.write_text("#!/bin/sh\necho 'gh falso de las pruebas' >&2\nexit 1\n", encoding="utf-8")
        p.chmod(0o755)
    return d


def _es_local(address) -> bool:
    if not isinstance(address, tuple):
        return True  # sockets AF_UNIX y similares: no salen de la maquina
    return str(address[0]).lower() in ("127.0.0.1", "::1", "localhost")


@pytest.fixture(autouse=True)
def sin_red(monkeypatch, _gh_falso_dir):
    """Bloquea conexiones salientes en este proceso y pone un gh falso delante en el PATH de los subprocesos."""
    import socket

    real_connect, real_connect_ex = socket.socket.connect, socket.socket.connect_ex

    def connect(self, address):
        if not _es_local(address):
            raise OSError(f"Red bloqueada en las pruebas: {address!r}")
        return real_connect(self, address)

    def connect_ex(self, address):
        if not _es_local(address):
            raise OSError(f"Red bloqueada en las pruebas: {address!r}")
        return real_connect_ex(self, address)

    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket.socket, "connect_ex", connect_ex)
    monkeypatch.setenv("PATH", str(_gh_falso_dir) + os.pathsep + os.environ.get("PATH", ""))
    # Los subprocesos de Python (urllib) salen por un proxy local cerrado: fallan en vez de llegar a la red.
    for var in ("HTTPS_PROXY", "HTTP_PROXY", "https_proxy", "http_proxy"):
        monkeypatch.setenv(var, "http://127.0.0.1:9")
    monkeypatch.setenv("NO_PROXY", "localhost,127.0.0.1")
    monkeypatch.setenv("no_proxy", "localhost,127.0.0.1")
    yield


@pytest.fixture
def motor():
    import registro

    return registro.cargar_motor()


def crear_proyecto(base: Path, nombre: str = "proyecto", extra_dirs: list[str] | None = None) -> Path:
    root = base / nombre
    mem = root / "memoria"
    (mem / "notas").mkdir(parents=True)
    (mem / "estado.md").write_text("# Estado\n\n## En curso\n- Nada en curso.\n", encoding="utf-8")
    (mem / "lecciones.md").write_text("# Lecciones\n", encoding="utf-8")
    (mem / "decisiones.jsonl").write_text("", encoding="utf-8")
    (mem / "notas" / "MEMORY.md").write_text("# Indice (usa el buscador)\n", encoding="utf-8")
    cfg = {"code_repo": "", "extra_dirs": extra_dirs or []}
    (mem / ".mem-config.json").write_text(json.dumps(cfg), encoding="utf-8")
    for d in extra_dirs or []:
        (root / d).mkdir(parents=True, exist_ok=True)
    (root / "AGENTS.md").write_text("# Proyecto\n", encoding="utf-8")
    (root / "CLAUDE.md").write_text("@AGENTS.md\n@memoria/estado.md\n@memoria/lecciones.md\n", encoding="utf-8")
    shutil.copy2(RAIZ / "plantilla" / "mem.py", mem / "mem.py")
    return root


@pytest.fixture
def proyecto(tmp_path):
    return crear_proyecto(tmp_path)


def nota(root: Path, nombre: str, cuerpo: str, **meta) -> Path:
    meta.setdefault("confirmada", "2026-12-01")
    meta.setdefault("fuente", "prueba")
    fm = "".join(f"{k}: {v}\n" for k, v in meta.items())
    p = root / "memoria" / "notas" / nombre
    p.write_text(f"---\n{fm}---\n{cuerpo}\n", encoding="utf-8")
    return p


@functools.lru_cache(maxsize=1)
def buscar_bash() -> str | None:
    """Devuelve un ejecutable `bash` funcional (evitando stubs WSL rotos en Windows)."""
    cands: list[str] = []
    if os.name == "nt":
        git = shutil.which("git")
        if git:
            groot = Path(git).resolve().parent.parent
            for rel in ("bin/bash.exe", "usr/bin/bash.exe"):
                p = groot / rel
                if p.is_file():
                    cands.append(str(p))
        for p in (Path("C:/Program Files/Git/bin/bash.exe"), Path("C:/Program Files/Git/usr/bin/bash.exe")):
            if p.is_file() and str(p) not in cands:
                cands.append(str(p))
    w = shutil.which("bash")
    if w and w not in cands:
        cands.append(w)
    for cand in cands:
        try:
            r = subprocess.run([cand, "-c", "true"], capture_output=True, timeout=5)
            if r.returncode == 0:
                return cand
        except (OSError, subprocess.SubprocessError):
            continue
    return None
