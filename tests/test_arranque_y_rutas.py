"""Arranque comun (`mem.py arranque` y hook session-start), cambios sin commit fuera de memoria/,
interruptor `"nube": false` y auditoria de rutas borradas en el lint completo."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from conftest import crear_proyecto, nota


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)


def _repo(repo: Path) -> Path:
    repo.mkdir(parents=True, exist_ok=True)
    for args in (["init", "-q"], ["config", "user.email", "t@t"], ["config", "user.name", "t"],
                 ["config", "core.autocrlf", "false"]):
        _git(repo, *args)
    return repo


def _commit_todo(repo: Path) -> None:
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "base")


def _mem(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(root / "memoria" / "mem.py"), *args], cwd=root, capture_output=True,
                          text=True, encoding="utf-8", errors="replace", timeout=120)


def _cfg(root: Path, **extra) -> None:
    p = root / "memoria" / ".mem-config.json"
    cfg = json.loads(p.read_text(encoding="utf-8"))
    cfg.update(extra)
    p.write_text(json.dumps(cfg), encoding="utf-8")


def _avisos_rutas(avisos: list[str]) -> list[str]:
    return [a for a in avisos if "ya no existen" in a]


# ---------------------------------------------------------------------
# Cambios sin commit
# ---------------------------------------------------------------------
def test_cambios_sin_commit_ignora_memoria(tmp_path, motor):
    p = _repo(crear_proyecto(tmp_path))
    (p / "memoria" / "vieja.md").write_text("x\n", encoding="utf-8")
    _commit_todo(p)
    (p / "memoria" / "estado.md").write_text("# Estado\nCambiado\n", encoding="utf-8")
    (p / "memoria" / "notas" / "café con espacio.md").write_text("x\n", encoding="utf-8")  # git la entrecomilla
    _git(p, "mv", "memoria/vieja.md", "memoria/nueva.md")  # renombrado dentro de memoria/
    assert motor.check_uncommitted_changes(p) == {"total": 0, "archivos": []}

    (p / "AGENTS.md").write_text("# Proyecto cambiado\n", encoding="utf-8")
    (p / "app.py").write_text("print(1)\n", encoding="utf-8")
    res = motor.check_uncommitted_changes(p)
    assert res["total"] == 2 and sorted(res["archivos"]) == ["AGENTS.md", "app.py"]


def test_cambios_sin_commit_respeta_el_tope(tmp_path, motor):
    p = _repo(crear_proyecto(tmp_path))
    _commit_todo(p)
    for i in range(7):
        (p / f"f{i}.py").write_text("x\n", encoding="utf-8")
    res = motor.check_uncommitted_changes(p, max_files=5)
    assert res["total"] == 7 and len(res["archivos"]) == 5


def test_proyecto_no_tecnico_sin_git(proyecto, motor):
    (proyecto / "documento.txt").write_text("x\n", encoding="utf-8")
    assert motor.check_uncommitted_changes(proyecto) == {"total": 0, "archivos": []}
    r = _mem(proyecto, "arranque", "--solo-avisos")
    assert r.returncode == 0 and r.stdout.strip() == "OK: memoria al dia."


def test_cambios_sin_commit_en_code_repo_externo(tmp_path, motor):
    p = crear_proyecto(tmp_path)
    ext = _repo(tmp_path / "codigo")
    (ext / "a.py").write_text("x\n", encoding="utf-8")
    _commit_todo(ext)
    (ext / "a.py").write_text("y\n", encoding="utf-8")
    _cfg(p, code_repo=str(ext))
    assert motor.check_uncommitted_changes(p) == {"total": 1, "archivos": ["a.py"]}


# ---------------------------------------------------------------------
# Subcomando arranque y hook session-start
# ---------------------------------------------------------------------
def _inbox(p: Path, texto: str) -> None:
    d = p / "memoria" / ".mem" / "inbox"
    d.mkdir(parents=True, exist_ok=True)
    (d / "x.md").write_text(f"---\nagent: a\nsection: S\ndate: 2026-12-08\n---\n{texto}\n", encoding="utf-8")


def test_arranque_json_integra_inbox_antes_de_leer_estado(tmp_path):
    p = _repo(crear_proyecto(tmp_path))
    _commit_todo(p)
    (p / "app.py").write_text("x\n", encoding="utf-8")
    (p / "memoria" / "lecciones.md").write_text("# Lecciones\n- 2026-12-08: leccion de prueba\n", encoding="utf-8")
    _inbox(p, "Aviso del chat paralelo")
    r = _mem(p, "arranque", "--json")
    assert r.returncode == 0, r.stderr
    data = json.loads(r.stdout)
    assert set(data) == {"avisos", "drift_commits", "uncommitted", "conflictos", "estado", "lecciones"}
    assert "Aviso del chat paralelo" in data["estado"]
    assert "leccion de prueba" in data["lecciones"]
    assert data["uncommitted"] == {"total": 1, "archivos": ["app.py"]}
    assert "Cambios sin commit fuera de memoria/: 1 archivo(s) (app.py)" in data["avisos"]
    assert any("Integrados 1 avisos" in a for a in data["avisos"])
    assert data["conflictos"] == [] and data["drift_commits"] == []


def test_arranque_por_defecto_y_solo_avisos(tmp_path):
    p = crear_proyecto(tmp_path)
    r = _mem(p, "arranque")
    assert r.returncode == 0
    assert r.stdout.startswith("OK: memoria al dia (sin conflictos ni avisos).")
    assert "Nada en curso." in r.stdout and "# Lecciones" in r.stdout

    conf = p / "memoria" / ".mem" / "conflictos"
    conf.mkdir(parents=True)
    (conf / "estado.md").write_text("remoto\n", encoding="utf-8")
    r = _mem(p, "arranque", "--solo-avisos")
    assert r.stdout.startswith("AVISO MEMORIA:\n1 archivo(s) en conflicto con la nube")
    assert "Nada en curso." not in r.stdout


def test_session_start_comparte_arranque_y_calla_sin_avisos(tmp_path):
    p = _repo(crear_proyecto(tmp_path))
    _commit_todo(p)
    r = _mem(p, "session-start")
    assert r.returncode == 0 and r.stdout == ""
    (p / "app.py").write_text("x\n", encoding="utf-8")
    r = _mem(p, "session-start")
    assert r.stdout.startswith("AVISO MEMORIA:\nCambios sin commit fuera de memoria/: 1 archivo(s) (app.py)")


# ---------------------------------------------------------------------
# Interruptor "nube": false
# ---------------------------------------------------------------------
def _nube_falsa(tmp_path, monkeypatch, home) -> Path:
    monkeypatch.delenv("MEM_NO_AUTO_SYNC", raising=False)
    (home / ".certeza").mkdir(exist_ok=True)
    (home / ".certeza" / "nube.json").write_text("{}", encoding="utf-8")
    falso = tmp_path / "certeza_falso"
    falso.mkdir()
    marca = tmp_path / "llamado.txt"
    (falso / "certeza.py").write_text(
        f"import sys\nopen({str(marca)!r}, 'a').write(' '.join(sys.argv[1:]) + '\\n')\nprint('PULL-HECHO')\n",
        encoding="utf-8")
    monkeypatch.setenv("CERTEZA_HOME", str(falso))
    return marca


def test_nube_false_no_sube_ni_baja(tmp_path, monkeypatch, entorno_aislado, motor):
    marca = _nube_falsa(tmp_path, monkeypatch, entorno_aislado)
    p = crear_proyecto(tmp_path)
    assert motor.trigger_cloud_sync(p, "pull") == "PULL-HECHO"  # control: sin interruptor si sincroniza
    marca.unlink()

    _cfg(p, nube=False)
    assert motor.trigger_cloud_sync(p, "pull") == ""
    assert motor.trigger_cloud_sync(p, "push") == ""
    assert not marca.exists()
    assert not motor.cloud_pending_path(p).exists()


def test_nube_false_se_ve_en_estado(proyecto, motor):
    assert motor.status_report(proyecto)["nube"]["desactivada"] is False
    _cfg(proyecto, nube=False)
    assert motor.status_report(proyecto)["nube"]["desactivada"] is True
    r = _mem(proyecto, "estado")
    assert r.returncode == 0 and "Nube: DESACTIVADA" in r.stdout


# ---------------------------------------------------------------------
# Rutas borradas en el lint completo
# ---------------------------------------------------------------------
def test_lint_completo_avisa_de_rutas_borradas_y_el_rapido_no(proyecto, motor):
    (proyecto / "src").mkdir()
    (proyecto / "src" / "vivo.py").write_text("x\n", encoding="utf-8")
    rec = motor.add_decision(proyecto, "Motor", "Usar vivo.py", paths=[
        "src/vivo.py", "src/borrado.py", "src", "", "https://example.com/a", "src/*.py", "otro[1].py"])
    nota(proyecto, "datos.md", "Cuerpo", code_paths="memoria/estado.md, falta/uno.md; falta/dos.md")
    completo = _avisos_rutas(motor.lint_project(proyecto, fast=False))
    assert completo == [
        f"[REVISAR] {rec['id']} cita ruta(s) que ya no existen en disco: src/borrado.py",
        "[REVISAR] la nota datos.md cita ruta(s) que ya no existen en disco: falta/uno.md (+1 mas)",
    ]
    assert _avisos_rutas(motor.lint_project(proyecto, fast=True)) == []
    r = _mem(proyecto, "lint", "--fast")
    assert "ya no existen" not in r.stdout


def test_decision_sustituida_y_nota_historica_se_ignoran(proyecto, motor):
    old = motor.add_decision(proyecto, "Viejo", "Usar viejo.py", paths=["viejo.py"])
    (proyecto / "nuevo.py").write_text("x\n", encoding="utf-8")
    motor.add_decision(proyecto, "Nuevo", "Usar nuevo.py", paths=["nuevo.py"], supersedes=old["id"])
    nota(proyecto, "lecciones-historico.md", "Antiguo", referenced_paths="borrado.py")
    assert _avisos_rutas(motor.lint_project(proyecto)) == []


def test_rutas_en_code_repo_externo_extra_dirs_y_absolutas(tmp_path, motor):
    p = crear_proyecto(tmp_path, extra_dirs=["docs"])
    ext = tmp_path / "codigo"
    (ext / "lib").mkdir(parents=True)
    (ext / "lib" / "x.py").write_text("x\n", encoding="utf-8")
    (p / "docs" / "guia.md").write_text("x\n", encoding="utf-8")
    absoluta = tmp_path / "fuera.txt"
    absoluta.write_text("x\n", encoding="utf-8")
    _cfg(p, code_repo=str(ext))
    rec = motor.add_decision(p, "Rutas", "Varias", paths=[
        "lib/x.py", "lib", "guia.md", str(absoluta), "lib/y.py", str(tmp_path / "no-esta.txt")])
    assert _avisos_rutas(motor.lint_project(p)) == [
        f"[REVISAR] {rec['id']} cita ruta(s) que ya no existen en disco: lib/y.py (+1 mas)"]


def test_tope_de_quince_avisos_de_rutas(proyecto, motor):
    for i in range(17):
        nota(proyecto, f"n{i:02d}.md", "Cuerpo", referenced_paths=f"borrada{i}.py")
    avisos = _avisos_rutas(motor.lint_project(proyecto))
    assert len(avisos) == 16
    assert avisos[-1] == "[REVISAR] y 2 documento(s) mas citan rutas que ya no existen"
