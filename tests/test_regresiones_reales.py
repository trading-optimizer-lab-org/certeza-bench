"""Fallos reales reportados el 2026-12-08: estado con nube apagada, .mem/ trackeado en git,
falsos avisos de lint (palabras relativas y rutas en worktrees) y candado de evaluar.py."""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import certeza
from conftest import RAIZ, buscar_bash, crear_proyecto, nota

con_git = pytest.mark.skipif(shutil.which("git") is None, reason="requiere git")


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True).stdout


def _repo(repo: Path) -> Path:
    repo.mkdir(parents=True, exist_ok=True)
    for args in (["init", "-q", "-b", "main"], ["config", "user.email", "t@t"], ["config", "user.name", "t"],
                 ["config", "core.autocrlf", "false"]):
        _git(repo, *args)
    return repo


def _cfg(root: Path, **extra) -> None:
    p = root / "memoria" / ".mem-config.json"
    cfg = json.loads(p.read_text(encoding="utf-8"))
    cfg.update(extra)
    p.write_text(json.dumps(cfg), encoding="utf-8")


def _mem(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(root / "memoria" / "mem.py"), *args], cwd=root, capture_output=True,
                          text=True, encoding="utf-8", errors="replace", timeout=120)


# ---------------------------------------------------------------------
# 1. estado con "nube": false
# ---------------------------------------------------------------------
def test_estado_con_nube_false_oculta_la_linea_de_pendientes(proyecto, motor):
    motor.cloud_pending_path(proyecto).parent.mkdir(parents=True, exist_ok=True)
    motor.cloud_pending_path(proyecto).write_text("x", encoding="utf-8")
    r = _mem(proyecto, "estado")
    assert "pendiente de subir: si" in r.stdout, "con la nube encendida la linea sigue"
    _cfg(proyecto, nube=False)
    r = _mem(proyecto, "estado")
    assert r.returncode == 0 and "Nube: DESACTIVADA" in r.stdout
    assert "pendiente de subir" not in r.stdout and "ultimo ok" not in r.stdout
    nube = json.loads(_mem(proyecto, "estado", "--json").stdout)["nube"]
    assert nube["desactivada"] is True and nube["pendiente_subir"] is False


# ---------------------------------------------------------------------
# 2. .mem/ trackeado en git
# ---------------------------------------------------------------------
def _proyecto_con_mem_trackeado(tmp_path: Path, memoria_propia: bool) -> tuple[Path, Path]:
    p = crear_proyecto(tmp_path, "p")
    repo = _repo(p / "memoria") if memoria_propia else _repo(p)
    dot = p / "memoria" / ".mem"
    dot.mkdir(exist_ok=True)
    for n in ("query.log", "nube-sync.json", "eval-preguntas.json"):
        (dot / n).write_text("{}\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "antes del gitignore")
    (p / "memoria" / ".gitignore").write_text("\n".join(certeza.GITIGNORE_REQUERIDO) + "\n", encoding="utf-8")
    return p, repo


@con_git
@pytest.mark.parametrize("memoria_propia", [False, True])
def test_propagar_saca_de_git_lo_ignorado_de_mem_sin_commit(tmp_path, memoria_propia):
    p, repo = _proyecto_con_mem_trackeado(tmp_path, memoria_propia)
    pre = "" if memoria_propia else "memoria/"
    head = _git(repo, "rev-parse", "HEAD")
    simulado = certeza.propagar_proyecto(p, dry_run=True, con_hooks=False)
    assert any("Se sacaran de git 2 archivo(s)" in c for c in simulado)
    assert f"{pre}.mem/query.log" in _git(repo, "ls-files"), "la simulacion no toca nada"

    cambios = certeza.propagar_proyecto(p, dry_run=False, con_hooks=False)
    assert any(c.startswith("Sacados de git 2 archivo(s)") for c in cambios), cambios
    seguidos = _git(repo, "ls-files").split()
    assert f"{pre}.mem/query.log" not in seguidos and f"{pre}.mem/nube-sync.json" not in seguidos
    assert f"{pre}.mem/eval-preguntas.json" in seguidos, "la excepcion del .gitignore se respeta"
    assert (p / "memoria" / ".mem" / "query.log").is_file(), "no se borra del disco"
    assert _git(repo, "rev-parse", "HEAD") == head, "sin commit en el proyecto ajeno"
    assert not any(".mem/" in c for c in certeza.propagar_proyecto(p, dry_run=False, con_hooks=False))


@con_git
def test_propagar_sin_git_no_dice_nada(tmp_path):
    p = crear_proyecto(tmp_path, "p")
    (p / "memoria" / ".mem").mkdir(exist_ok=True)
    assert certeza.destrackear_mem(p / "memoria", dry_run=False) == []


@pytest.mark.skipif(buscar_bash() is None or shutil.which("git") is None, reason="requiere bash y git")
@pytest.mark.parametrize("memoria_propia", [False, True])
def test_sincronizar_no_vuelve_a_meter_lo_ignorado(tmp_path, memoria_propia):
    p, repo = _proyecto_con_mem_trackeado(tmp_path, memoria_propia)
    pre = "" if memoria_propia else "memoria/"
    shutil.copy2(RAIZ / "plantilla" / "sincronizar.sh", p / "memoria" / "sincronizar.sh")
    certeza.propagar_proyecto(p, dry_run=False, con_hooks=False)
    (p / "memoria" / ".mem" / "query.log").write_text("consulta nueva\n", encoding="utf-8")
    subprocess.run([buscar_bash() or "bash", "memoria/sincronizar.sh"], cwd=p, check=True)
    assert "memoria:" in _git(repo, "log", "-1", "--format=%s")
    en_head = _git(repo, "ls-tree", "-r", "--name-only", "HEAD").split()
    assert f"{pre}.mem/query.log" not in en_head and f"{pre}.mem/eval-preguntas.json" in en_head
    assert _git(repo, "status", "--porcelain") == "", "ya no queda nada marcado como modificado"
    (p / "memoria" / ".mem" / "query.log").write_text("otra consulta\n", encoding="utf-8")
    assert _git(repo, "status", "--porcelain") == ""


@pytest.mark.skipif(buscar_bash() is None or shutil.which("git") is None, reason="requiere bash y git")
def test_sincronizar_con_otras_cosas_preparadas_no_las_mete(tmp_path):
    p, repo = _proyecto_con_mem_trackeado(tmp_path, memoria_propia=False)
    shutil.copy2(RAIZ / "plantilla" / "sincronizar.sh", p / "memoria" / "sincronizar.sh")
    (p / "README.md").write_text("trabajo del usuario\n", encoding="utf-8")
    _git(repo, "add", "README.md")
    (p / "memoria" / "estado.md").write_text("# Estado\n- cambio\n", encoding="utf-8")
    subprocess.run([buscar_bash() or "bash", "memoria/sincronizar.sh"], cwd=p, check=True)
    en_commit = _git(repo, "show", "--name-only", "--format=", "HEAD").split()
    assert "memoria/estado.md" in en_commit and "README.md" not in en_commit
    assert "memoria/.mem/query.log" not in en_commit
    assert "A  README.md" in _git(repo, "status", "--porcelain")


# ---------------------------------------------------------------------
# 3a. Palabras relativas
# ---------------------------------------------------------------------
@pytest.mark.parametrize("texto", [
    "Sonia pone la fecha de hoy de Sonia en el informe.",
    "El dia de hoy se calcula al abrir la ficha.",
    "A día de hoy la extensión funciona así.",
    "Lo que hace la agencia cada mañana.",
    "Lo que llegó a la mañana siguiente con el camión.",
    "Se revisa por la mañana y a las 9 de la mañana.",
    "Estuvo caído toda la mañana del 16/11.",
    "El correo de la mañana lo hizo Sonia+.",
    "Horarios partidos (mañana/tarde) y calendario propio.",
    "Horario de mañana de 08:00 a 13:00 y de tarde de 16:00 a 19:00.",
    "Turno de mañana: de 7 a 15.",
    "Abre de mañana y tarde.",
    "Asunto del correo («Recogida tramitada», «Gestionamos para mañana»).",
    "Siguiente paso para mañana (2026-12-09, fuera de pico).",
    "Se cerró hoy, 2026-12-08, con todo en verde.",
])
def test_palabras_relativas_no_marca_usos_validos(motor, texto):
    assert motor.relative_time_hits(texto) == []


@pytest.mark.parametrize("texto,palabra", [
    ("Hoy se hizo la migración.", "Hoy"),
    ("Lo arreglé ayer por la tarde.", "ayer"),
    ("Mañana toca revisar el informe.", "Mañana"),
    ("Esta mañana falló el envío.", "mañana"),
    ("La reunión de mañana se mueve.", "mañana"),
    ("Pasado mañana se publica.", "Pasado mañana"),
    ("Anteayer cayó el servidor.", "Anteayer"),
    ("Queda pendiente esta semana.", "esta semana"),
])
def test_palabras_relativas_detecta_fechas_sueltas(motor, texto, palabra):
    assert motor.relative_time_hits(texto) == [palabra]


def test_lint_de_estado_solo_cuenta_las_relativas_de_verdad(proyecto, motor):
    (proyecto / "memoria" / "estado.md").write_text(
        "# Estado\n- La agencia lo revisa cada mañana con la fecha de hoy.\n- Mañana toca subirlo.\n", encoding="utf-8")
    avisos = [a for a in motor.lint_project(proyecto, fast=True) if "palabras relativas" in a]
    assert avisos == ["memoria/estado.md usa 1 veces palabras relativas ('hoy'/'ayer'/'mañana')"]


# ---------------------------------------------------------------------
# 3b. Rutas en worktrees y extra_code_repos
# ---------------------------------------------------------------------
def _avisos_rutas(avisos: list[str]) -> list[str]:
    return [a for a in avisos if "ya no existen" in a]


@con_git
def test_rutas_que_existen_en_otro_worktree_no_se_marcan(tmp_path, motor):
    p = crear_proyecto(tmp_path)
    codigo = _repo(tmp_path / "codigo" / "Base")
    (codigo / "base.txt").write_text("x\n", encoding="utf-8")
    _git(codigo, "add", "-A")
    _git(codigo, "commit", "-q", "-m", "base")
    rama = tmp_path / "codigo" / "Base-rama"
    _git(codigo, "worktree", "add", "-q", "-b", "rama", str(rama))
    (rama / "solo-en-rama.py").write_text("x\n", encoding="utf-8")
    _cfg(p, code_repo=str(codigo))
    rec = motor.add_decision(p, "Rama", "Usar solo-en-rama.py", paths=["solo-en-rama.py", "no-esta.py"])
    assert _avisos_rutas(motor.lint_project(p)) == [
        f"[REVISAR] {rec['id']} cita ruta(s) que ya no existen en disco: no-esta.py"]


def test_extra_code_repos_cuenta_como_base(tmp_path, motor):
    p = crear_proyecto(tmp_path)
    copia = tmp_path / "copia-de-otra-rama"
    (copia / "src").mkdir(parents=True)
    (copia / "src" / "app.js").write_text("x\n", encoding="utf-8")
    nota(p, "app.md", "Cuerpo", referenced_paths="src/app.js")
    assert len(_avisos_rutas(motor.lint_project(p))) == 1, "control: sin la clave se marca"
    _cfg(p, extra_code_repos=[str(copia), 7, ""])
    assert _avisos_rutas(motor.lint_project(p)) == []
    _cfg(p, extra_code_repos="../copia-de-otra-rama")
    assert _avisos_rutas(motor.lint_project(p)) == []


# ---------------------------------------------------------------------
# 4. Candado de evaluar.py
# ---------------------------------------------------------------------
def _evaluar_mod():
    spec = importlib.util.spec_from_file_location("evaluar_candado", RAIZ / "evaluar.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_evaluar_se_niega_si_ya_hay_otro_en_marcha(tmp_path, monkeypatch):
    monkeypatch.setenv("CERTEZA_EVALUAR_LOCK", str(tmp_path / "evaluar.lock"))
    ev = _evaluar_mod()
    candado = ev.tomar_candado_evaluar()
    assert candado is not None
    try:
        r = subprocess.run([sys.executable, str(RAIZ / "evaluar.py"), "--benchmark"], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=60, env=dict(os.environ))
        assert r.returncode == 3 and "ya hay otro evaluar.py en marcha" in r.stderr, r.stderr
        assert r.stdout.strip() == "", "no llega a medir nada"
    finally:
        candado.release()
    otro = ev.tomar_candado_evaluar()
    assert otro is not None, "al acabar se libera"
    otro.release()


@pytest.mark.skipif(buscar_bash() is None or shutil.which("git") is None, reason="requiere bash y git")
@pytest.mark.parametrize("memoria_propia", [False, True])
def test_sincronizar_no_sube_si_lint_falla(tmp_path, monkeypatch, memoria_propia):
    p = crear_proyecto(tmp_path, "p")
    repo = _repo(p / "memoria") if memoria_propia else _repo(p)
    (p / "memoria" / ".gitignore").write_text("\n".join(certeza.GITIGNORE_REQUERIDO) + "\n", encoding="utf-8")
    shutil.copy2(RAIZ / "plantilla" / "sincronizar.sh", p / "memoria" / "sincronizar.sh")
    assert _mem(p, "lint", "--fast").returncode == 0
    remoto = tmp_path / "remoto.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(remoto)], check=True)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "inicio")
    _git(repo, "remote", "add", "origin", str(remoto))
    _git(repo, "push", "-q", "origin", "main")
    monkeypatch.setenv("CERTEZA_GIT_PUSH_SIN_VERIFICAR", "1")

    def sincronizar() -> subprocess.CompletedProcess:
        return subprocess.run([buscar_bash() or "bash", "memoria/sincronizar.sh"], cwd=p, capture_output=True,
                              text=True, encoding="utf-8", errors="replace", timeout=120)

    estado = p / "memoria" / "estado.md"
    estado.write_text("# Estado\n\n## En curso\n- " + "palabra " * 60 + "\n", encoding="utf-8")
    r = sincronizar()
    assert r.returncode == 1 and "lint --fast" in r.stderr, r.stderr
    assert "memoria:" in _git(repo, "log", "-1", "--format=%s"), "el commit se guarda en local"
    assert _git(repo, "rev-parse", "HEAD") != _git(remoto, "rev-parse", "main"), "pero no se sube"

    estado.write_text("# Estado\n\n## En curso\n- Arreglado.\n", encoding="utf-8")
    r = sincronizar()
    assert r.returncode == 0, r.stderr
    assert _git(repo, "rev-parse", "HEAD") == _git(remoto, "rev-parse", "main")
