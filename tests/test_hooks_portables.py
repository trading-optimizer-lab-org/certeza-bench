"""Hooks portables: funcionan desde cualquier subcarpeta y nunca bloquean (salen con 0) fuera de un proyecto.

Fallo real que motivo estas pruebas: `/compact` bloqueado en ASISTENTE_PLUS_PROYECTO porque el hook relativo
`python memoria/mem.py pre-compact` se lanzo desde una subcarpeta y Python salio con codigo 2.
"""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from conftest import RAIZ, buscar_bash, crear_proyecto

spec = importlib.util.spec_from_file_location("certeza_cli_hooks", RAIZ / "certeza.py")
certeza = importlib.util.module_from_spec(spec)
spec.loader.exec_module(certeza)

SUBS = ("session-start", "pre-compact", "hook-check")
ES_WINDOWS = os.name == "nt"


def _cmd(sub: str) -> str:
    return certeza.hook_command(sub)


def _shells() -> list[str]:
    out = []
    if buscar_bash():
        out.append("bash")
    if ES_WINDOWS:
        out += ["cmd", "powershell"]
    return out


def _lanzar(shell: str, comando: str, cwd: Path, entrada: str = "", env: dict | None = None):
    env = dict(os.environ if env is None else env)
    if shell == "bash":
        args, kw = [buscar_bash() or "bash", "-c", comando], {}
    elif shell == "cmd":
        args, kw = comando, {"shell": True}  # cmd.exe /c con las comillas tal cual las usa Windows
    else:
        args, kw = ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", comando], {}
    return subprocess.run(args, cwd=cwd, input=entrada, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", env=env, timeout=120, **kw)


def test_plantillas_usan_el_lanzador_portable():
    claude = json.loads((RAIZ / "plantilla" / "hooks-claude.json").read_text(encoding="utf-8"))["hooks"]
    assert claude["SessionStart"][0]["hooks"][0]["command"] == _cmd("session-start")
    assert claude["PreCompact"][0]["hooks"][0]["command"] == _cmd("pre-compact")
    assert claude["PostToolUse"][0]["hooks"][0]["command"] == _cmd("hook-check")
    anti = json.loads((RAIZ / "plantilla" / "hooks-antigravity.json").read_text(encoding="utf-8"))
    assert anti["certeza-check"]["PostToolUse"][0]["hooks"][0]["command"] == _cmd("hook-check")
    for ch in ('"', "$", "%", "`", "\\"):
        assert ch not in certeza.HOOK_LANZADOR, f"el lanzador no puede llevar {ch!r} (rompe bash, cmd o PowerShell)"


@pytest.mark.parametrize("shell", _shells())
def test_pre_compact_desde_subcarpeta_profunda(tmp_path, shell):
    p = crear_proyecto(tmp_path, "proy")
    hondo = p / "01_CODIGO" / "worktree" / "a" / "b" / "c"
    hondo.mkdir(parents=True)
    r = _lanzar(shell, _cmd("pre-compact"), hondo)
    assert r.returncode == 0, r.stderr
    assert "AVISO MEMORIA" in r.stdout


@pytest.mark.parametrize("shell", _shells())
def test_fuera_de_un_proyecto_sale_con_cero_y_en_silencio(tmp_path, shell):
    fuera = tmp_path / "sin" / "memoria" / "aqui"
    fuera.mkdir(parents=True)
    for sub in SUBS:
        r = _lanzar(shell, _cmd(sub), fuera, entrada="{}")
        assert r.returncode == 0, (sub, r.stderr)
        assert r.stdout.strip() == ""


@pytest.mark.parametrize("shell", _shells())
def test_hook_check_desde_subcarpeta_con_ruta_relativa(tmp_path, shell):
    p = crear_proyecto(tmp_path, "proy")
    (p / "memoria" / "estado.md").write_text("# Estado\n- token: Abc123456789xyz\n", encoding="utf-8")
    hondo = p / "a" / "b" / "c"
    hondo.mkdir(parents=True)
    payload = json.dumps({"tool_input": {"file_path": "memoria/estado.md"}})
    r = _lanzar(shell, _cmd("hook-check"), hondo, entrada=payload)
    assert r.returncode == 0, r.stderr
    assert "parece una clave" in _contexto_post_tool(r.stdout)


def _contexto_post_tool(stdout: str) -> str:
    """PostToolUse: Claude solo recibe additionalContext de un unico objeto JSON en stdout."""
    data = json.loads(stdout)
    assert data["hookSpecificOutput"]["hookEventName"] == "PostToolUse"
    return data["hookSpecificOutput"]["additionalContext"]


@pytest.mark.parametrize("shell", _shells())
def test_hooks_en_ruta_con_espacios_y_enie(tmp_path, shell):
    p = crear_proyecto(tmp_path / "Mis Proyectos", "Año Diseño ñandú")
    (p / "memoria" / "estado.md").write_text("# Estado\n- token: Abc123456789xyz\n", encoding="utf-8")
    inbox = p / "memoria" / ".mem" / "inbox"
    inbox.mkdir(parents=True)
    (inbox / "x.md").write_text("---\nagent: a\nsection: S\ndate: 2026-12-08\n---\nAviso con eñe\n", encoding="utf-8")
    hondo = p / "sub carpeta"
    hondo.mkdir()
    payload = json.dumps({"tool_input": {"file_path": str(p / "memoria" / "estado.md")}}, ensure_ascii=False)
    r = _lanzar(shell, _cmd("hook-check"), hondo, entrada=payload)
    assert r.returncode == 0, r.stderr
    assert "estado.md:2 parece una clave" in _contexto_post_tool(r.stdout)
    r = _lanzar(shell, _cmd("session-start"), hondo)
    assert r.returncode == 0 and "Integrados 1 avisos" in r.stdout, (r.stdout, r.stderr)
    assert "Aviso con eñe" in (p / "memoria" / "estado.md").read_text(encoding="utf-8")


def test_claude_project_dir_manda_sobre_la_carpeta_actual(tmp_path):
    shell = _shells()[0]
    p = crear_proyecto(tmp_path, "proy")
    otra = tmp_path / "otra" / "carpeta"
    otra.mkdir(parents=True)
    env = dict(os.environ, CLAUDE_PROJECT_DIR=str(p))
    r = _lanzar(shell, _cmd("pre-compact"), otra, env=env)
    assert r.returncode == 0 and "AVISO MEMORIA" in r.stdout


def test_session_start_desde_subcarpeta(tmp_path):
    shell = _shells()[0]
    p = crear_proyecto(tmp_path, "proy")
    p.joinpath("memoria", ".mem", "inbox").mkdir(parents=True)
    (p / "memoria" / ".mem" / "inbox" / "x.md").write_text("---\nagent: a\nsection: S\ndate: 2026-12-08\n---\nAviso\n",
                                                           encoding="utf-8")
    hondo = p / "x" / "y"
    hondo.mkdir(parents=True)
    r = _lanzar(shell, _cmd("session-start"), hondo)
    assert r.returncode == 0 and "Integrados 1 avisos" in r.stdout
    assert "Aviso" in (p / "memoria" / "estado.md").read_text(encoding="utf-8")


def test_propagar_sustituye_hooks_antiguos_relativos(tmp_path):
    p = crear_proyecto(tmp_path, "ASISTENTE")
    viejo = {"hooks": {
        "SessionStart": [{"hooks": [{"type": "command", "command": 'python "$CLAUDE_PROJECT_DIR/memoria/mem.py" session-start'}]},
                         {"hooks": [{"type": "command", "command": "python memoria/mem.py session-start"}]}],
        "PreCompact": [{"hooks": [{"type": "command", "command": "python memoria/mem.py pre-compact"}]}],
        "PostToolUse": [{"matcher": "Edit|Write", "hooks": [{"type": "command", "command": "python memoria/mem.py hook-check"}]}],
        "Stop": [{"hooks": [{"type": "command", "command": "bash memoria/sincronizar.sh"}]}],
    }}
    (p / ".claude").mkdir()
    (p / ".claude" / "settings.json").write_text(json.dumps(viejo), encoding="utf-8")
    certeza.propagar_proyecto(p, dry_run=False)
    hooks = json.loads((p / ".claude" / "settings.json").read_text(encoding="utf-8"))["hooks"]
    for evento, sub in (("SessionStart", "session-start"), ("PreCompact", "pre-compact"), ("PostToolUse", "hook-check")):
        cmds = [h["command"] for b in hooks[evento] for h in b["hooks"]]
        assert cmds == [_cmd(sub)], evento
    assert hooks["Stop"][0]["hooks"][0]["command"] == "bash memoria/sincronizar.sh", "los hooks ajenos se conservan"
    assert certeza.diagnosticar_proyecto(p)["avisos"] == [] or all("Hook" not in a for a in certeza.diagnosticar_proyecto(p)["avisos"])
