"""Candados PreToolUse (F41): bloqueo determinista, anti-ReDoS, fallo abierto, interruptor, CLI y propagar.

Las pruebas de punta a punta lanzan el hook real en un subproceso, le pasan el JSON de Claude Code por stdin y
leen el JSON PreToolUse de stdout, igual que hace Claude Code.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

import certeza
from conftest import RAIZ, buscar_bash, crear_proyecto

ES_WINDOWS = os.name == "nt"
REGLA_RM = {"id": "no-rm-raiz", "herramienta": "Bash", "patron": r"\brm\s+-rf\s+/(?:\s|$)",
            "motivo": "borrado recursivo de la raiz."}


def _motor():
    return certeza.motor()


def _payload(herramienta: str, **entrada) -> dict:
    return {"session_id": "s", "hook_event_name": "PreToolUse", "tool_name": herramienta, "tool_input": entrada}


def _proyecto(tmp_path: Path, reglas=None, **extra) -> Path:
    """Proyecto con el despliegue real (memoria/mem.py lanzador + memoria/_mem_motor.py) y candados.json."""
    carpeta = crear_proyecto(tmp_path)
    (carpeta / "memoria" / "mem.py").unlink()
    certeza._desplegar_motor(carpeta / "memoria")
    if reglas is not None or extra:
        _escribir_candados(carpeta, {"herramientas": reglas or [], **extra})
    return carpeta


def _escribir_candados(carpeta: Path, datos) -> None:
    ruta = carpeta / ".automejora" / "candados.json"
    ruta.parent.mkdir(parents=True, exist_ok=True)
    ruta.write_text(datos if isinstance(datos, str) else json.dumps(datos, ensure_ascii=False), encoding="utf-8")


def _env(**extra) -> dict:
    env = {k: v for k, v in os.environ.items() if k not in ("CLAUDE_PROJECT_DIR", "CERTEZA_SIN_CANDADOS")}
    env.update(extra)
    return env


def _hook(cwd: Path, payload, env=None, comando=None):
    """Lanza el hook ligero de candados como lo lanza Claude Code (sin shell)."""
    args = comando or [sys.executable, "-S", "-c", certeza.HOOK_CANDADOS_LANZADOR, "pre-tool"]
    entrada = payload if isinstance(payload, (bytes, str)) else json.dumps(payload)
    entrada = entrada.encode("utf-8") if isinstance(entrada, str) else entrada
    return subprocess.run(args, input=entrada, capture_output=True, cwd=cwd, env=env or _env(), timeout=60)


def _decision(r) -> dict | None:
    salida = r.stdout.decode("utf-8").strip()
    return json.loads(salida) if salida else None


def _cli(monkeypatch, capsys, *argv):
    monkeypatch.setattr(sys, "argv", ["certeza", *argv])
    codigo = 0
    try:
        certeza.main()
    except SystemExit as exc:
        codigo = exc.code or 0
    out = capsys.readouterr()
    return codigo, out.out, out.err


# ---------------------------------------------------------------------
# Punta a punta por stdin/stdout
# ---------------------------------------------------------------------
def test_hook_real_deniega_lo_prohibido_y_deja_pasar_lo_demas(tmp_path):
    carpeta = _proyecto(tmp_path, [REGLA_RM])
    hondo = carpeta / "src" / "a" / "b"
    hondo.mkdir(parents=True)

    r = _hook(hondo, _payload("Bash", command="rm -rf /"))
    assert r.returncode == 0, r.stderr
    salida = _decision(r)["hookSpecificOutput"]
    assert salida["hookEventName"] == "PreToolUse"
    assert salida["permissionDecision"] == "deny"
    assert "no-rm-raiz" in salida["permissionDecisionReason"]
    assert "borrado recursivo de la raiz." in salida["permissionDecisionReason"]

    r = _hook(hondo, _payload("Bash", command="rm -rf ./build"))
    assert r.returncode == 0 and r.stdout == b"" and r.stderr == b""
    r = _hook(hondo, _payload("Edit", file_path="rm -rf /", old_string="a", new_string="b"))
    assert r.returncode == 0 and r.stdout == b"", "la regla es solo para Bash"


def test_hook_usa_claude_project_dir_y_acepta_bom(tmp_path):
    carpeta = _proyecto(tmp_path, [REGLA_RM])
    fuera = tmp_path / "otra"
    fuera.mkdir()
    datos = "\ufeff" + json.dumps(_payload("Bash", command="rm -rf /"))
    r = _hook(fuera, datos.encode("utf-8"), env=_env(CLAUDE_PROJECT_DIR=str(carpeta)))
    assert _decision(r)["hookSpecificOutput"]["permissionDecision"] == "deny"


def test_motor_entero_mem_pre_tool_da_la_misma_denegacion(tmp_path):
    carpeta = _proyecto(tmp_path, [REGLA_RM])
    payload = _payload("Bash", command="rm -rf /")
    lento = _hook(carpeta, payload, comando=[sys.executable, str(carpeta / "memoria" / "mem.py"), "pre-tool"])
    ligero = _hook(carpeta, payload)
    assert lento.returncode == 0, lento.stderr
    assert _decision(lento) == _decision(ligero) is not None


def test_montaje_antiguo_con_mem_py_entero_tambien_bloquea(tmp_path):
    carpeta = crear_proyecto(tmp_path)  # memoria/mem.py es el motor entero, sin _mem_motor.py
    _escribir_candados(carpeta, {"herramientas": [REGLA_RM]})
    assert _decision(_hook(carpeta, _payload("Bash", command="rm -rf /"))) is not None


def test_lanzador_portable_sin_caracteres_peligrosos():
    for ch in ('"', "$", "%", "`", "\\"):
        assert ch not in certeza.HOOK_CANDADOS_LANZADOR, ch
    cmd = certeza.hook_candados_command()
    assert cmd.endswith(" pre-tool") and certeza._es_hook_candados({"command": cmd})


@pytest.mark.parametrize("shell", (["bash"] if buscar_bash() else []) + (["cmd", "powershell"] if ES_WINDOWS else []))
def test_hook_por_las_consolas_reales(tmp_path, shell):
    carpeta = _proyecto(tmp_path, [REGLA_RM])
    cmd = certeza.hook_candados_command(Path(sys.executable).as_posix())
    entrada = json.dumps(_payload("Bash", command="rm -rf /"))
    if shell == "bash":
        args, kw = [buscar_bash(), "-c", cmd], {}
    elif shell == "cmd":
        args, kw = cmd, {"shell": True}
    else:
        args, kw = ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", cmd], {}
    r = subprocess.run(args, cwd=carpeta, input=entrada, capture_output=True, text=True, encoding="utf-8",
                       env=_env(), timeout=120, **kw)
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout)["hookSpecificOutput"]["permissionDecision"] == "deny"


# ---------------------------------------------------------------------
# Rendimiento (<= 150 ms)
# ---------------------------------------------------------------------
def _reglas_plantillas() -> list[dict]:
    reglas = []
    for f in sorted((RAIZ / "plantilla" / "candados").glob("*.json")):
        reglas += json.loads(f.read_text(encoding="utf-8"))["reglas"]
    return reglas


def test_evaluacion_en_proceso_cabe_en_150_ms():
    m = _motor()
    datos = {"herramientas": _reglas_plantillas()}
    largo = "echo " + "x" * 19000 + " && git status"
    peor = 0.0
    for payload in (_payload("Bash", command=largo), _payload("Bash", command="git push --force origin main"),
                    _payload("Write", file_path="C:\\p\\src\\a.py", content="y" * 50000)):
        t0 = time.perf_counter()
        m.candado_evaluar(payload, datos)
        peor = max(peor, time.perf_counter() - t0)
    assert peor <= 0.150, f"evaluacion de {peor * 1000:.1f} ms"


def test_comando_ligero_cabe_en_150_ms(tmp_path):
    carpeta = _proyecto(tmp_path, _reglas_plantillas())
    payload = _payload("Bash", command="git push --force origin main")
    _hook(carpeta, payload)  # calienta la cache de disco
    tiempos = []
    for _ in range(5):
        t0 = time.perf_counter()
        r = _hook(carpeta, payload)
        tiempos.append(time.perf_counter() - t0)
        assert _decision(r)["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert min(tiempos) <= 0.150, f"hook ligero: {[round(t * 1000) for t in tiempos]} ms"


# ---------------------------------------------------------------------
# Anti-ReDoS
# ---------------------------------------------------------------------
@pytest.mark.parametrize("patron", [r"(a+)+$", r"(\w+\s?)*$", r"(a|aa)+$", r"(.)\1", r"\w+\s*\w+\s*\w+=", "a" * 301])
def test_patrones_catastroficos_se_rechazan(patron):
    motivo, _ = _motor().candado_validar_patron(patron)
    assert motivo


def test_regex_catastrofica_en_el_archivo_se_ignora_sin_colgarse(tmp_path):
    carpeta = _proyecto(tmp_path, [{"id": "mala", "herramienta": "Bash", "patron": r"(a+)+$", "motivo": "x"}, REGLA_RM])
    t0 = time.perf_counter()
    r = _hook(carpeta, _payload("Bash", command="a" * 5000 + "!"))
    assert time.perf_counter() - t0 < 5 and r.returncode == 0 and r.stdout == b""
    assert _decision(_hook(carpeta, _payload("Bash", command="rm -rf /"))) is not None, "las reglas buenas siguen"
    _, errores = _motor().candado_reglas(json.loads((carpeta / ".automejora" / "candados.json").read_text("utf-8")))
    assert errores and errores[0].startswith("mala:")


def test_regex_polinomica_admitida_queda_acotada_por_ventanas_y_presupuesto():
    m = _motor()
    patron = r"[a-z]+[a-z]+[a-z]+!"  # sin acotar tardaria segundos sobre 500 letras
    assert m.candado_validar_patron(patron) == ("", 3)
    datos = {"herramientas": [{"id": "lenta", "herramienta": "Bash", "patron": patron, "motivo": "x"}]}
    t0 = time.perf_counter()
    m.candado_evaluar(_payload("Bash", command="a" * 20000), datos)
    assert time.perf_counter() - t0 < 0.5, "el presupuesto corta y deja pasar (fallo abierto)"
    assert m.candado_evaluar(_payload("Bash", command="echo hola abc!"), datos)
    assert m.candado_evaluar(_payload("Bash", command="X" * 300 + "; echo hola abc!"), datos), "ventanas solapadas"


# ---------------------------------------------------------------------
# Fallo abierto e interruptor
# ---------------------------------------------------------------------
@pytest.mark.parametrize("contenido", ["{roto", "[1, 2]", '{"herramientas": "no-es-lista"}',
                                       '{"herramientas": [42, {"id": "sin-patron"}]}'])
def test_candados_json_roto_deja_pasar(tmp_path, contenido):
    carpeta = _proyecto(tmp_path)
    _escribir_candados(carpeta, contenido)
    r = _hook(carpeta, _payload("Bash", command="rm -rf /"))
    assert r.returncode == 0 and r.stdout == b"" and r.stderr == b""


@pytest.mark.parametrize("entrada", [b"no es json", b"", b"[]", b'{"tool_name": 5, "tool_input": "x"}', b"\xff\xfe"])
def test_entrada_rota_deja_pasar(tmp_path, entrada):
    carpeta = _proyecto(tmp_path, [REGLA_RM])
    r = _hook(carpeta, entrada)
    assert r.returncode == 0 and r.stdout == b"" and r.stderr == b""


def test_error_interno_deja_pasar(monkeypatch):
    m = _motor()

    def explota(*_a, **_k):
        raise RuntimeError("bug")

    monkeypatch.setattr(m, "candado_evaluar", explota)
    assert m.candado_hook(json.dumps(_payload("Bash", command="rm -rf /")), "/no/existe") == ""


def test_sin_motor_o_sin_marcas_sale_con_cero_y_en_silencio(tmp_path):
    vacio = tmp_path / "sin" / "memoria" / "aqui"
    vacio.mkdir(parents=True)
    r = _hook(vacio, _payload("Bash", command="rm -rf /"))
    assert r.returncode == 0 and r.stdout == b"" and r.stderr == b""
    carpeta = _proyecto(tmp_path / "p", [REGLA_RM])
    (carpeta / "memoria" / "_mem_motor.py").write_text("print('motor sin marcas')\n", encoding="utf-8")
    r = _hook(carpeta, _payload("Bash", command="rm -rf /"))
    assert r.returncode == 0 and r.stdout == b""


def test_interruptor_de_entorno_deja_pasar(tmp_path):
    carpeta = _proyecto(tmp_path, [REGLA_RM])
    r = _hook(carpeta, _payload("Bash", command="rm -rf /"), env=_env(CERTEZA_SIN_CANDADOS="1"))
    assert r.returncode == 0 and r.stdout == b""
    r = _hook(carpeta, _payload("Bash", command="rm -rf /"), env=_env(CERTEZA_SIN_CANDADOS="0"))
    assert _decision(r) is not None


def test_desactivar_y_activar_por_cli(tmp_path, monkeypatch, capsys):
    carpeta = _proyecto(tmp_path, [REGLA_RM])
    deny = _payload("Bash", command="rm -rf /")
    assert _cli(monkeypatch, capsys, "candado", "desactivar", "--carpeta", str(carpeta))[0] == 0
    assert json.loads((carpeta / ".automejora" / "candados.json").read_text("utf-8"))["desactivado"] is True
    assert _hook(carpeta, deny).stdout == b""
    assert _cli(monkeypatch, capsys, "candado", "activar", "--carpeta", str(carpeta))[0] == 0
    assert _decision(_hook(carpeta, deny)) is not None
    assert _cli(monkeypatch, capsys, "candado", "desactivar", "no-rm-raiz", "--carpeta", str(carpeta))[0] == 0
    assert _hook(carpeta, deny).stdout == b""
    assert _cli(monkeypatch, capsys, "candado", "activar", "no-rm-raiz", "--carpeta", str(carpeta))[0] == 0
    assert _decision(_hook(carpeta, deny)) is not None
    codigo, _, err = _cli(monkeypatch, capsys, "candado", "activar", "no-existe", "--carpeta", str(carpeta))
    assert codigo == 2 and "no-existe" in err


# ---------------------------------------------------------------------
# CLI y plantillas
# ---------------------------------------------------------------------
def test_plantillas_validas_y_con_casos_reales():
    m = _motor()
    datos = {"herramientas": _reglas_plantillas()}
    assert all(m.candado_validar_patron(r["patron"])[0] == "" for r in datos["herramientas"])
    bloquea = [("Bash", {"command": "rm -rf ~"}), ("Bash", {"command": "git push --force origin main"}),
               ("Bash", {"command": "git push origin +master"}), ("Bash", {"command": "git clean -fdx"}),
               ("PowerShell", {"command": "Remove-Item -Recurse -Force C:\\"}), ("Edit", {"file_path": "C:\\p\\.env"}),
               ("Write", {"file_path": "/home/u/.ssh/id_rsa"}), ("Bash", {"command": "cat .env"})]
    deja = [("Bash", {"command": "rm -rf ./build"}), ("Bash", {"command": "git push origin main"}),
            ("Bash", {"command": "git push --force origin rama-propia"}), ("Write", {"file_path": "/p/.env.example"}),
            ("Edit", {"file_path": "/p/src/environment.ts"}), ("Read", {"file_path": "/p/.env"})]
    for herramienta, entrada in bloquea:
        assert m.candado_evaluar({"tool_name": herramienta, "tool_input": entrada}, datos), entrada
    for herramienta, entrada in deja:
        assert not m.candado_evaluar({"tool_name": herramienta, "tool_input": entrada}, datos), entrada


def test_cli_anadir_listar_probar(tmp_path, monkeypatch, capsys):
    carpeta = _proyecto(tmp_path)
    _escribir_candados(carpeta, {"prohibidas": ["jamas"], "max_palabras": 50})  # candados de texto de automejora
    codigo, out, _ = _cli(monkeypatch, capsys, "candado", "anadir", "--plantilla", "git-peligroso",
                          "--carpeta", str(carpeta))
    assert codigo == 0 and "push-forzado-main" in out and "instalar-hook" in out
    codigo, out, _ = _cli(monkeypatch, capsys, "candado", "anadir", "propia", "--herramienta", "Bash",
                          "--patron", r"\bterraform\s+destroy\b", "--motivo", "destruye la infraestructura.",
                          "--carpeta", str(carpeta), "--json")
    assert codigo == 0 and json.loads(out)["anadidas"] == ["propia"]
    datos = json.loads((carpeta / ".automejora" / "candados.json").read_text("utf-8"))
    assert datos["prohibidas"] == ["jamas"] and datos["max_palabras"] == 50, "los candados de texto se conservan"

    codigo, out, _ = _cli(monkeypatch, capsys, "candado", "listar", "--plantillas", "--json", "--carpeta", str(carpeta))
    info = json.loads(out)
    assert codigo == 0 and {r["id"] for r in info["reglas"]} >= {"push-forzado-main", "propia"}
    assert info["hook_instalado"] is False and "borrados-destructivos" in info["plantillas"]

    codigo, out, _ = _cli(monkeypatch, capsys, "candado", "probar", "--comando", "terraform destroy -auto-approve",
                          "--carpeta", str(carpeta), "--json")
    res = json.loads(out)
    assert res["decision"] == "deny" and "destruye la infraestructura." in res["motivo"] and res["ms"] <= 150
    codigo, out, _ = _cli(monkeypatch, capsys, "candado", "probar", "--comando", "terraform plan", "--carpeta", str(carpeta))
    assert codigo == 0 and ("PERMITIDO" in out or "ALLOWED" in out)


def test_cli_rechaza_regex_catastrofica_sin_tocar_el_archivo(tmp_path, monkeypatch, capsys):
    carpeta = _proyecto(tmp_path, [REGLA_RM])
    ruta = carpeta / ".automejora" / "candados.json"
    antes = ruta.read_bytes()
    codigo, _, err = _cli(monkeypatch, capsys, "candado", "anadir", "mala", "--herramienta", "Bash",
                          "--patron", "(a+)+$", "--motivo", "x", "--carpeta", str(carpeta))
    assert codigo == 2 and "mala" in err and ruta.read_bytes() == antes


def test_cli_no_pisa_un_candados_json_roto(tmp_path, monkeypatch, capsys):
    carpeta = _proyecto(tmp_path)
    _escribir_candados(carpeta, "{roto")
    codigo, _, _err = _cli(monkeypatch, capsys, "candado", "anadir", "--plantilla", "git-peligroso",
                           "--carpeta", str(carpeta))
    assert codigo == 2
    assert (carpeta / ".automejora" / "candados.json").read_text("utf-8") == "{roto"


# ---------------------------------------------------------------------
# Instalacion del hook y propagar
# ---------------------------------------------------------------------
def _pre_tool(carpeta: Path) -> list[dict]:
    return json.loads((carpeta / ".claude" / "settings.json").read_text("utf-8"))["hooks"].get("PreToolUse", [])


def test_instalar_hook_y_propagar_lo_conserva(tmp_path, monkeypatch, capsys):
    carpeta = _proyecto(tmp_path)
    ajeno = {"matcher": "Bash", "hooks": [{"type": "command", "command": "node ajeno.js"}]}
    (carpeta / ".claude").mkdir()
    (carpeta / ".claude" / "settings.json").write_text(json.dumps({"hooks": {"PreToolUse": [ajeno]}}), "utf-8")
    assert _cli(monkeypatch, capsys, "candado", "anadir", "--plantilla", "archivos-sensibles",
                "--carpeta", str(carpeta))[0] == 0
    codigo, out, _ = _cli(monkeypatch, capsys, "candado", "instalar-hook", "--carpeta", str(carpeta))
    assert codigo == 0 and "PreToolUse" in out
    bloques = _pre_tool(carpeta)
    assert bloques[0] == ajeno
    propios = [h for b in bloques for h in b["hooks"] if certeza._es_hook_candados(h)]
    assert len(propios) == 1 and propios[0]["command"] == certeza.hook_candados_command(certeza.interprete_hook())
    candados_antes = (carpeta / ".automejora" / "candados.json").read_bytes()

    certeza.propagar_proyecto(carpeta, dry_run=False)
    certeza.propagar_proyecto(carpeta, dry_run=False)
    assert _pre_tool(carpeta) == bloques, "propagar conserva el hook pre-tool y el ajeno, sin duplicar"
    assert (carpeta / ".automejora" / "candados.json").read_bytes() == candados_antes
    assert _cli(monkeypatch, capsys, "candado", "instalar-hook", "--carpeta", str(carpeta))[0] == 0
    assert _pre_tool(carpeta) == bloques, "instalar dos veces no duplica"
    hondo = carpeta / "x"
    hondo.mkdir()
    r = _hook(hondo, _payload("Write", file_path=str(carpeta / ".env"), content="A=1"))
    assert _decision(r)["hookSpecificOutput"]["permissionDecision"] == "deny"


def test_propagar_actualiza_un_hook_antiguo_y_no_instala_donde_no_estaba(tmp_path):
    con = _proyecto(tmp_path / "con")
    (con / ".claude").mkdir()
    viejo = {"matcher": "Bash", "hooks": [{"type": "command", "command": 'python "memoria/mem.py" pre-tool'}]}
    (con / ".claude" / "settings.json").write_text(json.dumps({"hooks": {"PreToolUse": [viejo]}}), "utf-8")
    certeza.propagar_proyecto(con, dry_run=False)
    cmds = [h["command"] for b in _pre_tool(con) for h in b["hooks"]]
    assert cmds == [certeza.hook_candados_command(certeza.interprete_hook())]

    sin = _proyecto(tmp_path / "sin")
    certeza.propagar_proyecto(sin, dry_run=False)
    assert _pre_tool(sin) == []


def test_montar_con_candados_pone_plantillas_y_hook(tmp_path, monkeypatch, capsys):
    carpeta = tmp_path / "nuevo"
    codigo, out, _ = _cli(monkeypatch, capsys, "montar", str(carpeta), "--tipo", "general",
                          "--con-candados", "git-peligroso")
    assert codigo == 0, out
    ids = {r["id"] for r in json.loads((carpeta / ".automejora" / "candados.json").read_text("utf-8"))["herramientas"]}
    assert "push-forzado-main" in ids and "rm-rf-raiz" not in ids
    assert any(certeza._es_hook_candados(h) for b in _pre_tool(carpeta) for h in b["hooks"])
    assert _decision(_hook(carpeta, _payload("Bash", command="git push -f origin main"))) is not None
    codigo, out, _ = _cli(monkeypatch, capsys, "montar", str(tmp_path / "otro"), "--con-candados", "no-existe")
    assert codigo == 1 and "no-existe" in out


def test_matcher_cubre_las_herramientas_de_las_reglas(tmp_path):
    carpeta = _proyecto(tmp_path, [dict(REGLA_RM, herramienta="Bash|WebFetch")])
    certeza.fusionar_hook_pre_tool(carpeta, instalar=True)
    assert "WebFetch" in _pre_tool(carpeta)[0]["matcher"].split("|")
    _escribir_candados(carpeta, {"herramientas": [dict(REGLA_RM, herramienta="mcp__*")]})
    certeza.fusionar_hook_pre_tool(carpeta)
    assert _pre_tool(carpeta)[0]["matcher"] == "*"


# ---------------------------------------------------------------------
# Automejora: un fallo repetido 2 veces pide candado
# ---------------------------------------------------------------------
def test_automejora_sugiere_candado_al_repetirse_y_lo_registra_desde_leccion(tmp_path, capsys):
    sys.path.insert(0, str(RAIZ / "automejora"))
    import automejora as am

    carpeta = _proyecto(tmp_path)
    am.cmd_iniciar(am.argparse.Namespace(carpeta=str(carpeta), tipo="general", nombre="", objetivo="", archivo="",
                                         bloqueo="", forzar=False))
    fallo = dict(carpeta=str(carpeta), mal="lanzo git push forzado contra la rama main compartida",
                 criterio=["no fuerza el push"], bien="", donde="auto")
    am.cmd_fallo(am.argparse.Namespace(entrada="sube los cambios del repositorio", **fallo))
    assert "[Candado]" not in capsys.readouterr().out
    am.cmd_fallo(am.argparse.Namespace(entrada="sube los cambios del repositorio ya", **fallo))
    assert "[Candado] Este fallo ya se ha repetido 2 veces" in capsys.readouterr().out

    base = dict(carpeta=str(carpeta), texto="No forzar el push a main", prohibir=[], obligar=[], patron_prohibido=[],
                patron_obligatorio=[], max_palabras=None, min_palabras=None, entrada="", mal="", criterio=[], bien="",
                donde="auto", candado_herramienta="Bash", candado_motivo="")
    ruta = carpeta / ".automejora" / "candados.json"
    antes = ruta.read_bytes()
    with pytest.raises(ValueError, match="rechazado"):
        am.cmd_desde_leccion(am.argparse.Namespace(candado_id="mala", candado_patron="(a+)+$", **base))
    assert ruta.read_bytes() == antes, "un patron malo no toca nada"
    am.cmd_desde_leccion(am.argparse.Namespace(candado_id="push-main", candado_patron=r"\bgit\s+push\s+--force\b",
                                               **base))
    regla = next(r for r in json.loads(ruta.read_text("utf-8"))["herramientas"] if r["id"] == "push-main")
    assert regla["motivo"] == "No forzar el push a main" and regla["herramienta"] == "Bash"
    assert _decision(_hook(carpeta, _payload("Bash", command="git push --force origin main"))) is not None
