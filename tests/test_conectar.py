"""`certeza conectar`: 11 clientes MCP, vista previa por defecto, respaldo y restauracion byte a byte,
idempotencia, JSONC, Codex con y sin tomllib, solo lectura, archivos rotos y carrera lectura-escritura.

Todas las pruebas usan HOME, USERPROFILE, APPDATA y LOCALAPPDATA temporales: nunca las del equipo.
"""
from __future__ import annotations

import argparse
import ast
import json
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]
if str(RAIZ) not in sys.path:
    sys.path.insert(0, str(RAIZ))

import mcp_config  # noqa: E402
from comandos import conectar as cx  # noqa: E402

SERVIDOR = {"command": "/opt/py/bin/python3", "args": ["-I", "-S", "-B", "/opt/certeza/certeza.py", "mcp",
                                                       "--carpeta", "/proy/Ñandú \"x\"", "--read-only"]}
SERVIDOR_2 = {"command": "/opt/py/bin/python3", "args": ["-I", "mcp", "--carpeta", "/otro"]}


@pytest.fixture
def entorno(tmp_path, monkeypatch):
    home = tmp_path / "home"  # conftest ya la crea y la pone como HOME
    env = {"HOME": str(home), "USERPROFILE": str(home), "APPDATA": str(home / "AppData" / "Roaming"),
           "LOCALAPPDATA": str(home / "AppData" / "Local")}
    home.mkdir(exist_ok=True)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    for k in ("XDG_CONFIG_HOME", "CODEX_HOME", "COPILOT_HOME", "CLINE_MCP_SETTINGS_PATH", "CLINE_DATA_DIR"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("CERTEZA_LANG", "es")
    return env


@pytest.fixture
def proyecto(tmp_path):
    p = tmp_path / "proyecto"
    (p / "memoria").mkdir(parents=True)
    return p


def ns(**kw):
    base = {"cliente": "", "todos": False, "carpeta": "", "alcance": "", "aplicar": False, "restaurar": "",
            "write": False, "json": False}
    base.update(kw)
    return argparse.Namespace(**base)


def leer_cfg(cliente: str, ruta: Path) -> dict:
    texto = ruta.read_text(encoding="utf-8-sig")
    if cliente == "codex":
        tomllib = pytest.importorskip("tomllib")
        return tomllib.loads(texto)["mcp_servers"]
    return json.loads(texto)[cx.CLIENTES[cliente]["clave"]]


def preparar_ancla(cliente, proyecto, entorno, alcance=None):
    alcance = alcance or cx.CLIENTES[cliente]["alcance"]
    cands = cx.candidatos(cliente, alcance, proyecto, entorno)
    ruta, ancla = cands[-1]
    ancla.mkdir(parents=True, exist_ok=True)
    return ruta


# ---------------------------------------------------------------------------
# Los 11 clientes
# ---------------------------------------------------------------------------
def test_son_once_clientes_y_mcp_config_sigue_igual():
    assert len(cx.CLIENTES) == 11
    assert mcp_config.CLIENTES == ("claude-desktop", "cursor", "windsurf", "claude-code", "zed")
    cfg = mcp_config.generar("cursor", "/p", interprete="/py")
    assert cfg == {"mcpServers": {"certeza": {"type": "stdio", **mcp_config.servidor("/p", interprete="/py")}}}


@pytest.mark.parametrize("cliente", list(cx.CLIENTES))
def test_cada_cliente_crea_es_idempotente_y_se_restaura(cliente, proyecto, entorno):
    ruta = preparar_ancla(cliente, proyecto, entorno)
    plan = cx.planificar(cliente, proyecto, SERVIDOR, entorno=entorno)
    assert plan.ruta == ruta and plan.accion == "crear" and not ruta.exists()
    rid = cx.aplicar(plan, entorno)
    assert rid and ruta.is_file()
    assert leer_cfg(cliente, ruta)["certeza"] == cx.entrada(cliente, SERVIDOR)
    escrito = ruta.read_bytes()
    otra = cx.planificar(cliente, proyecto, SERVIDOR, entorno=entorno)
    assert otra.accion == "igual" and cx.aplicar(otra, entorno) is None and ruta.read_bytes() == escrito
    cx.restaurar(rid, entorno)
    assert not ruta.exists()


@pytest.mark.parametrize("cliente", ["claude-code", "roo"])
def test_sin_ruta_de_usuario_oficial_solo_imprime(cliente, proyecto, entorno):
    plan = cx.planificar(cliente, proyecto, SERVIDOR, alcance="usuario", entorno=entorno)
    assert plan.accion == "imprimir" and plan.ruta is None and '"certeza"' in plan.fragmento


def test_cliente_no_instalado_solo_imprime(proyecto, entorno):
    plan = cx.planificar("cursor", proyecto, SERVIDOR, entorno=entorno)
    assert plan.accion == "imprimir" and "certeza" in plan.fragmento


def test_rutas_por_sistema(proyecto, tmp_path):
    env = {"HOME": "/h", "USERPROFILE": "C:/h", "APPDATA": "C:/h/AppData/Roaming", "LOCALAPPDATA": str(tmp_path / "nada")}
    def ruta(cliente, sistema):
        return cx.candidatos(cliente, "usuario", proyecto, env, sistema)[0][0].as_posix()
    assert ruta("claude-desktop", "macos") == "/h/Library/Application Support/Claude/claude_desktop_config.json"
    assert ruta("claude-desktop", "linux") == "/h/.config/Claude/claude_desktop_config.json"
    assert ruta("claude-desktop", "windows") == "C:/h/AppData/Roaming/Claude/claude_desktop_config.json"
    assert ruta("zed", "windows") == "C:/h/AppData/Roaming/Zed/settings.json"
    assert ruta("zed", "macos") == "/h/.config/zed/settings.json"
    assert ruta("zed", "linux") == "/h/.config/zed/settings.json"
    assert ruta("codex", "linux") == "/h/.codex/config.toml"
    assert ruta("cursor", "windows") == "C:/h/.cursor/mcp.json"
    assert ruta("windsurf", "linux") == "/h/.config/devin/mcp_config.json"
    assert cx.candidatos("windsurf", "usuario", proyecto, env, "linux")[1][0].as_posix() == "/h/.codeium/windsurf/mcp_config.json"
    assert ruta("vscode", "macos") == "/h/.copilot/mcp-config.json"
    assert ruta("cline", "linux") == "/h/.cline/data/settings/cline_mcp_settings.json"
    assert ruta("continue", "linux") == "/h/.continue/mcpServers/certeza.json"
    assert ruta("antigravity", "windows") == "C:/h/.gemini/config/mcp_config.json"
    env2 = {**env, "XDG_CONFIG_HOME": "/x", "CODEX_HOME": "/c", "COPILOT_HOME": "/cp", "CLINE_MCP_SETTINGS_PATH": "/cl/m.json"}
    assert cx.candidatos("zed", "usuario", proyecto, env2, "linux")[0][0].as_posix() == "/x/zed/settings.json"
    assert cx.candidatos("codex", "usuario", proyecto, env2, "linux")[0][0].as_posix() == "/c/config.toml"
    assert cx.candidatos("vscode", "usuario", proyecto, env2, "linux")[0][0].as_posix() == "/cp/mcp-config.json"
    assert cx.candidatos("cline", "usuario", proyecto, env2, "linux")[0][0].as_posix() == "/cl/m.json"
    assert cx.candidatos("codex", "proyecto", proyecto, env2, "linux")[0][0] == proyecto / ".codex" / "config.toml"


# ---------------------------------------------------------------------------
# Claude Desktop: clasico y MSIX (Microsoft Store)
# ---------------------------------------------------------------------------
def _desktop(entorno):
    clasico = Path(entorno["APPDATA"]) / "Claude" / "claude_desktop_config.json"
    msix = (Path(entorno["LOCALAPPDATA"]) / "Packages" / "Claude_pzs8sxrjxfjjc" / "LocalCache" / "Roaming"
            / "Claude" / "claude_desktop_config.json")
    return clasico, msix


def test_desktop_msix_se_prefiere_si_el_clasico_no_existe(proyecto, entorno):
    clasico, msix = _desktop(entorno)
    msix.parent.mkdir(parents=True)
    msix.write_text('{"preferences": {"x": 1}}', encoding="utf-8")
    plan = cx.planificar("claude-desktop", proyecto, SERVIDOR, entorno=entorno, sistema="windows")
    assert plan.ruta == msix and plan.accion == "actualizar" and not plan.avisos
    cx.aplicar(plan, entorno)
    datos = json.loads(msix.read_text(encoding="utf-8"))
    assert datos["preferences"] == {"x": 1} and datos["mcpServers"]["certeza"] == SERVIDOR
    assert not clasico.exists()


def test_desktop_msix_sin_archivo_pero_instalado(proyecto, entorno):
    _, msix = _desktop(entorno)
    msix.parent.mkdir(parents=True)
    plan = cx.planificar("claude-desktop", proyecto, SERVIDOR, entorno=entorno, sistema="windows")
    assert plan.ruta == msix and plan.accion == "crear"


def test_desktop_con_los_dos_avisa_y_usa_msix(proyecto, entorno):
    clasico, msix = _desktop(entorno)
    for r in (clasico, msix):
        r.parent.mkdir(parents=True)
        r.write_text("{}", encoding="utf-8")
    plan = cx.planificar("claude-desktop", proyecto, SERVIDOR, entorno=entorno, sistema="windows")
    assert plan.ruta == msix and len(plan.avisos) == 1 and str(clasico) in plan.avisos[0]


def test_desktop_solo_clasico(proyecto, entorno):
    clasico, _ = _desktop(entorno)
    clasico.parent.mkdir(parents=True)
    clasico.write_text("{}", encoding="utf-8")
    plan = cx.planificar("claude-desktop", proyecto, SERVIDOR, entorno=entorno, sistema="windows")
    assert plan.ruta == clasico and not plan.avisos


def test_desktop_sin_instalar_solo_imprime(proyecto, entorno):
    plan = cx.planificar("claude-desktop", proyecto, SERVIDOR, entorno=entorno, sistema="windows")
    assert plan.accion == "imprimir" and "mcpServers" in plan.fragmento


# ---------------------------------------------------------------------------
# Vista previa, --aplicar, respaldo, restauracion e idempotencia (CLI)
# ---------------------------------------------------------------------------
def test_vista_previa_por_defecto_no_escribe(proyecto, entorno, capsys):
    ruta = preparar_ancla("cursor", proyecto, entorno)
    assert cx.conectar(ns(cliente="cursor", carpeta=str(proyecto)), entorno) == 0
    out = capsys.readouterr().out
    assert not ruta.exists() and "+++" in out and '"certeza"' in out and "--aplicar" in out
    assert not cx.dir_respaldos(entorno).exists()


def test_aplicar_respalda_restaura_byte_a_byte_e_idempotente(proyecto, entorno, capsys):
    ruta = preparar_ancla("cursor", proyecto, entorno)
    original = ("\ufeff{\r\n    \"mcpServers\": {\r\n        \"otro\": {\"command\": \"x\", \"args\": [\"ñ\"]}\r\n"
                "    },\r\n    \"zeta\": 1\r\n}").encode("utf-8")
    ruta.write_bytes(original)
    assert cx.conectar(ns(cliente="cursor", carpeta=str(proyecto), aplicar=True, json=True), entorno) == 0
    res = json.loads(capsys.readouterr().out)["clientes"][0]
    rid = res["respaldo"]
    escrito = ruta.read_bytes()
    assert escrito.startswith(b"\xef\xbb\xbf") and b"\r\n" in escrito and b"\n" not in escrito.replace(b"\r\n", b"")
    datos = json.loads(escrito.decode("utf-8-sig"))
    assert datos["mcpServers"]["otro"] == {"command": "x", "args": ["ñ"]} and datos["zeta"] == 1
    assert datos["mcpServers"]["certeza"]["args"][-1] == "--read-only"
    assert (cx.dir_respaldos(entorno) / rid / "original").read_bytes() == original
    # Repetir --aplicar no cambia ningun byte ni crea otro respaldo.
    assert cx.conectar(ns(cliente="cursor", carpeta=str(proyecto), aplicar=True), entorno) == 0
    assert ruta.read_bytes() == escrito and len(list(cx.dir_respaldos(entorno).iterdir())) == 1
    capsys.readouterr()
    assert cx.conectar(ns(restaurar=rid), entorno) == 0
    assert ruta.read_bytes() == original
    assert not [p for p in ruta.parent.iterdir() if p.name.endswith(".certeza-tmp")]


def test_restaurar_no_pisa_cambios_posteriores(proyecto, entorno):
    ruta = preparar_ancla("cursor", proyecto, entorno)
    ruta.write_text("{}", encoding="utf-8")
    rid = cx.aplicar(cx.planificar("cursor", proyecto, SERVIDOR, entorno=entorno), entorno)
    ruta.write_text('{"a": 2}', encoding="utf-8")
    with pytest.raises(cx.ErrorConectar):
        cx.restaurar(rid, entorno)
    assert ruta.read_text(encoding="utf-8") == '{"a": 2}'
    with pytest.raises(cx.ErrorConectar):
        cx.restaurar("no-existe", entorno)


def test_entrada_distinta_se_actualiza(proyecto, entorno):
    ruta = preparar_ancla("windsurf", proyecto, entorno)
    cx.aplicar(cx.planificar("windsurf", proyecto, SERVIDOR, entorno=entorno), entorno)
    plan = cx.planificar("windsurf", proyecto, SERVIDOR_2, entorno=entorno)
    assert plan.accion == "actualizar" and "/otro" in plan.diff()
    cx.aplicar(plan, entorno)
    assert json.loads(ruta.read_text(encoding="utf-8"))["mcpServers"]["certeza"] == SERVIDOR_2


def test_todos_y_alias(proyecto, entorno, capsys):
    preparar_ancla("antigravity", proyecto, entorno)
    assert cx.conectar(ns(todos=True, carpeta=str(proyecto), json=True), entorno) == 0
    res = {c["cliente"]: c["accion"] for c in json.loads(capsys.readouterr().out)["clientes"]}
    assert len(res) == 11 and res["antigravity"] == "crear" and res["claude-code"] == "crear"
    assert res["cursor"] == "imprimir"
    assert cx.planificar("gemini", proyecto, SERVIDOR, entorno=entorno).cliente == "antigravity"


def test_sin_cliente_o_sin_memoria_sale_con_2(proyecto, entorno, tmp_path):
    assert cx.conectar(ns(carpeta=str(proyecto)), entorno) == 2
    assert cx.conectar(ns(cliente="cursor", carpeta=str(tmp_path)), entorno) == 2


# ---------------------------------------------------------------------------
# Archivos que no se tocan
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("texto", ['{\n  // mio\n  "mcpServers": {}\n}\n', '{"a": 1 /* nota */}'])
def test_json_con_comentarios_se_rechaza_sin_tocarlo(texto, proyecto, entorno):
    ruta = preparar_ancla("zed", proyecto, entorno)
    ruta.write_text(texto, encoding="utf-8")
    antes = ruta.read_bytes()
    assert cx.conectar(ns(cliente="zed", carpeta=str(proyecto), aplicar=True), entorno) == 1
    assert ruta.read_bytes() == antes and not cx.dir_respaldos(entorno).exists()


def test_barras_dentro_de_cadenas_no_son_comentarios():
    assert not cx.tiene_comentarios('{"u": "https://x/*y*/", "e": "a\\"//b"}')
    assert cx.tiene_comentarios('{"u": "x"} // fin')


@pytest.mark.parametrize("texto", ['{"mcpServers": {', '[1, 2]', '{"mcpServers": []}', '{"a": 1,}'])
def test_json_corrupto_o_raro_se_rechaza(texto, proyecto, entorno):
    ruta = preparar_ancla("cline", proyecto, entorno)
    ruta.parent.mkdir(parents=True, exist_ok=True)
    ruta.write_text(texto, encoding="utf-8")
    plan = cx.planificar("cline", proyecto, SERVIDOR, entorno=entorno)
    assert plan.accion == "rechazado" and plan.motivo
    assert cx.aplicar(plan, entorno) is None and ruta.read_text(encoding="utf-8") == texto


def test_archivo_de_solo_lectura_se_rechaza(proyecto, entorno):
    ruta = preparar_ancla("cursor", proyecto, entorno)
    ruta.write_text("{}", encoding="utf-8")
    os.chmod(ruta, stat.S_IREAD)
    try:
        if os.access(ruta, os.W_OK):
            pytest.skip("el usuario puede escribir aunque el archivo sea de solo lectura (root)")
        assert cx.conectar(ns(cliente="cursor", carpeta=str(proyecto), aplicar=True), entorno) == 1
        assert ruta.read_text(encoding="utf-8") == "{}"
    finally:
        os.chmod(ruta, stat.S_IREAD | stat.S_IWRITE)


def test_carrera_entre_lectura_y_escritura(proyecto, entorno):
    ruta = preparar_ancla("cursor", proyecto, entorno)
    ruta.write_text("{}", encoding="utf-8")
    plan = cx.planificar("cursor", proyecto, SERVIDOR, entorno=entorno)
    ruta.write_text('{"ajeno": true}', encoding="utf-8")
    with pytest.raises(cx.ErrorConectar):
        cx.aplicar(plan, entorno)
    assert ruta.read_text(encoding="utf-8") == '{"ajeno": true}'


def test_carrera_justo_antes_de_reemplazar(proyecto, entorno, monkeypatch):
    ruta = preparar_ancla("cursor", proyecto, entorno)
    ruta.write_text("{}", encoding="utf-8")
    plan = cx.planificar("cursor", proyecto, SERVIDOR, entorno=entorno)
    fsync = os.fsync

    def fsync_y_otro_escritor(fd):
        fsync(fd)
        ruta.write_text('{"otro": 1}', encoding="utf-8")

    monkeypatch.setattr(cx.os, "fsync", fsync_y_otro_escritor)
    with pytest.raises(cx.ErrorConectar):
        cx.aplicar(plan, entorno)
    assert ruta.read_text(encoding="utf-8") == '{"otro": 1}'
    assert not [p for p in ruta.parent.iterdir() if p.name.endswith(".certeza-tmp")]


# ---------------------------------------------------------------------------
# Codex (config.toml) con y sin tomllib
# ---------------------------------------------------------------------------
CODEX_ORIGINAL = 'model = "gpt"\n\n[mcp_servers.otro]\ncommand = "npx"\nargs = ["-y", "x"]\n'


@pytest.fixture(params=["sin-tomllib", "con-tomllib"])
def modo_toml(request, monkeypatch):
    if request.param == "sin-tomllib":
        monkeypatch.setitem(sys.modules, "tomllib", None)
        assert cx._tomllib() is None
    else:
        pytest.importorskip("tomllib")
        assert cx._tomllib() is not None
    return request.param


def test_codex_inserta_actualiza_y_restaura(modo_toml, proyecto, entorno):
    ruta = preparar_ancla("codex", proyecto, entorno)
    ruta.write_text(CODEX_ORIGINAL, encoding="utf-8")
    original = ruta.read_bytes()
    rid = cx.aplicar(cx.planificar("codex", proyecto, SERVIDOR, entorno=entorno), entorno)
    texto = ruta.read_text(encoding="utf-8")
    assert texto.startswith(CODEX_ORIGINAL) and texto.count(cx.INICIO_TOML) == 1 and texto.endswith(cx.FIN_TOML + "\n")
    escrito = ruta.read_bytes()
    assert cx.planificar("codex", proyecto, SERVIDOR, entorno=entorno).accion == "igual"
    assert ruta.read_bytes() == escrito
    cx.aplicar(cx.planificar("codex", proyecto, SERVIDOR_2, entorno=entorno), entorno)
    texto2 = ruta.read_text(encoding="utf-8")
    assert texto2.count(cx.INICIO_TOML) == 1 and '"/otro"' in texto2 and "Ñandú" not in texto2
    if modo_toml == "con-tomllib":
        import tomllib

        datos = tomllib.loads(texto)["mcp_servers"]
        assert datos["certeza"] == SERVIDOR and datos["otro"]["command"] == "npx"
    ruta.write_bytes(escrito)  # vuelve al estado que dejo el primer --aplicar
    cx.restaurar(rid, entorno)
    assert ruta.read_bytes() == original


def test_codex_crlf_y_sin_salto_final(modo_toml, proyecto, entorno):
    ruta = preparar_ancla("codex", proyecto, entorno)
    ruta.write_bytes(b'model = "gpt"\r\n[x]\r\na = 1')
    cx.aplicar(cx.planificar("codex", proyecto, SERVIDOR, entorno=entorno), entorno)
    datos = ruta.read_bytes()
    assert datos.startswith(b'model = "gpt"\r\n[x]\r\na = 1\r\n\r\n# certeza:mcp-inicio\r\n')
    assert b"\n" not in datos.replace(b"\r\n", b"")


@pytest.mark.parametrize("texto", [
    f"{cx.INICIO_TOML}\n[mcp_servers.certeza]\n",
    f"{cx.FIN_TOML}\n{cx.INICIO_TOML}\n",
    f"{cx.INICIO_TOML}\n{cx.FIN_TOML}\n{cx.INICIO_TOML}\n{cx.FIN_TOML}\n",
    '[mcp_servers.certeza]\ncommand = "a"\n',
    '[mcp_servers."certeza".env]\nA = "1"\n',
])
def test_codex_marcas_rotas_o_tabla_ajena_se_rechazan(modo_toml, texto, proyecto, entorno):
    ruta = preparar_ancla("codex", proyecto, entorno)
    ruta.write_text(texto, encoding="utf-8")
    plan = cx.planificar("codex", proyecto, SERVIDOR, entorno=entorno)
    assert plan.accion == "rechazado"
    assert ruta.read_text(encoding="utf-8") == texto


def test_codex_toml_corrupto_con_tomllib(proyecto, entorno):
    pytest.importorskip("tomllib")
    ruta = preparar_ancla("codex", proyecto, entorno)
    ruta.write_text('model = "sin cerrar\n', encoding="utf-8")
    plan = cx.planificar("codex", proyecto, SERVIDOR, entorno=entorno)
    assert plan.accion == "rechazado" and "TOML" in plan.motivo


def test_bloque_toml_es_toml_valido_con_caracteres_raros():
    tomllib = pytest.importorskip("tomllib")
    srv = {"command": "C:\\Py\\python.exe", "args": ['a"b', "tab\tx", "del\x7f", "ñ", "\\\\srv\\c"]}
    assert tomllib.loads(cx.bloque_toml(srv))["mcp_servers"]["certeza"] == srv


# ---------------------------------------------------------------------------
# Compatibilidad con Python 3.10 y CLI real
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("rel", ["comandos/conectar.py", "mcp_config.py", "tests/test_conectar.py"])
def test_sintaxis_compatible_con_python_3_10(rel):
    fuente = (RAIZ / rel).read_text(encoding="utf-8")
    arbol = ast.parse(fuente, feature_version=(3, 10))
    for nodo in arbol.body:
        if isinstance(nodo, ast.Import):
            assert "tomllib" not in [a.name for a in nodo.names], f"{rel}: import tomllib incondicional"
        if isinstance(nodo, ast.ImportFrom):
            assert nodo.module != "tomllib", f"{rel}: import tomllib incondicional"


def test_cli_real_vista_previa(proyecto, entorno):
    preparar_ancla("cursor", proyecto, entorno)
    env = {**os.environ, **entorno, "CERTEZA_LANG": "es", "PYTHONIOENCODING": "utf-8"}
    r = subprocess.run([sys.executable, str(RAIZ / "certeza.py"), "conectar", "--cliente", "cursor",
                        "--carpeta", str(proyecto), "--json"], capture_output=True, env=env, timeout=60)
    assert r.returncode == 0, r.stderr.decode("utf-8", "replace")
    res = json.loads(r.stdout.decode("utf-8"))["clientes"][0]
    assert res["accion"] == "crear" and res["ruta"].endswith("mcp.json")
    assert not Path(res["ruta"]).exists()


# ---------------------------------------------------------------------------
# Puerta P1: certeza ya declarado de otra forma, enlaces simbolicos y glob escapado
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("texto", [
    '[mcp_servers]\ncerteza = { command = "a" }\n',
    '[mcp_servers]\n"certeza".command = "a"\n',
    'mcp_servers.certeza.command = "a"\n',
    '[ mcp_servers ]\ncerteza = { command = "a" }\n[otra]\nx = 1\n',
])
def test_p1_codex_certeza_declarado_en_otra_forma_se_rechaza(modo_toml, texto, proyecto, entorno):
    """Sin tomllib (Python 3.10) anadir el bloque dejaria una clave duplicada y Codex no podria leer su config."""
    ruta = preparar_ancla("codex", proyecto, entorno)
    ruta.write_text(texto, encoding="utf-8")
    plan = cx.planificar("codex", proyecto, SERVIDOR, entorno=entorno)
    assert plan.accion == "rechazado", plan.motivo
    assert ruta.read_text(encoding="utf-8") == texto


@pytest.mark.parametrize("texto", [
    '[mcp_servers]\ncerteza_otro = { command = "a" }\n',
    '[otra]\ncerteza = 1\n',
])
def test_p1_codex_claves_parecidas_no_bloquean(modo_toml, texto, proyecto, entorno):
    ruta = preparar_ancla("codex", proyecto, entorno)
    ruta.write_text(texto, encoding="utf-8")
    assert cx.planificar("codex", proyecto, SERVIDOR, entorno=entorno).accion == "actualizar"


def test_p1_enlace_simbolico_se_conserva_y_se_escribe_su_destino(proyecto, entorno, tmp_path):
    ruta = preparar_ancla("cursor", proyecto, entorno)
    real = tmp_path / "dotfiles" / "mcp.json"
    real.parent.mkdir()
    real.write_text('{"mcpServers": {}}\n', encoding="utf-8")
    try:
        os.symlink(real, ruta)
    except (OSError, NotImplementedError):
        pytest.skip("este sistema no deja crear enlaces simbolicos")
    rid = cx.aplicar(cx.planificar("cursor", proyecto, SERVIDOR, entorno=entorno), entorno)
    assert ruta.is_symlink(), "el enlace de dotfiles no se sustituye por un archivo suelto"
    assert json.loads(real.read_text(encoding="utf-8"))["mcpServers"]["certeza"]["command"] == SERVIDOR["command"]
    cx.restaurar(rid, entorno)
    assert ruta.is_symlink() and real.read_text(encoding="utf-8") == '{"mcpServers": {}}\n'


def test_p1_corchetes_en_localappdata_no_rompen_la_busqueda_msix(tmp_path):
    local = tmp_path / "Usuario [trabajo]" / "AppData" / "Local"
    msix = local / "Packages" / "Claude_abc" / "LocalCache" / "Roaming" / "Claude"
    msix.mkdir(parents=True)
    entorno = {"USERPROFILE": str(tmp_path / "Usuario [trabajo]"), "LOCALAPPDATA": str(local),
               "APPDATA": str(tmp_path / "Usuario [trabajo]" / "AppData" / "Roaming")}
    cands = cx.candidatos("claude-desktop", "usuario", tmp_path, entorno, "windows")
    assert cands[0] == (msix / cx.CFG_DESKTOP, msix)


def test_p1_codex_comillas_simples_tambien_cuentan(modo_toml, proyecto, entorno):
    ruta = preparar_ancla("codex", proyecto, entorno)
    texto = "[mcp_servers.'certeza']\ncommand = \"a\"\n"
    ruta.write_text(texto, encoding="utf-8")
    assert cx.planificar("codex", proyecto, SERVIDOR, entorno=entorno).accion == "rechazado"
    assert ruta.read_text(encoding="utf-8") == texto


def test_p1_json_con_claves_repetidas_no_se_toca(proyecto, entorno):
    ruta = preparar_ancla("cursor", proyecto, entorno)
    texto = '{"mcpServers": {"otro": {"command": "x"}}, "mcpServers": {}}\n'
    ruta.write_text(texto, encoding="utf-8")
    plan = cx.planificar("cursor", proyecto, SERVIDOR, entorno=entorno)
    assert plan.accion == "rechazado" and "repetida" in plan.motivo


def test_p1_archivo_ilegible_o_caracter_suelto_no_cortan_todos(proyecto, entorno, capsys):
    preparar_ancla("cursor", proyecto, entorno).mkdir()  # una carpeta donde va el archivo
    ruta = preparar_ancla("windsurf", proyecto, entorno)
    ruta.write_text('{"x": "\\ud800"}', encoding="utf-8")
    for cliente in ("cursor", "windsurf"):
        assert cx.planificar(cliente, proyecto, SERVIDOR, entorno=entorno).accion == "rechazado"
    assert cx.conectar(ns(todos=True, carpeta=str(proyecto), aplicar=True, json=True), entorno) == 1
    planes = {p["cliente"]: p for p in json.loads(capsys.readouterr().out)["clientes"]}
    assert len(planes) == len(cx.CLIENTES), "--todos llega al final y saca el resumen"


@pytest.mark.parametrize("ref", ["..", "../conectar", "C:/otra/carpeta", "/tmp/x"])
def test_p1_restaurar_solo_acepta_ids_de_respaldo(ref, entorno):
    with pytest.raises(cx.ErrorConectar):
        cx.restaurar(ref, entorno)


def test_p1_restaurar_con_manifiesto_incompleto_da_error_y_no_traceback(entorno):
    d = cx.dir_respaldos(entorno) / "roto"
    d.mkdir(parents=True)
    (d / "manifiesto.json").write_text('{"cliente": "cursor"}', encoding="utf-8")
    with pytest.raises(cx.ErrorConectar):
        cx.restaurar("roto", entorno)


@pytest.mark.skipif(os.name == "nt", reason="permisos POSIX")
def test_p1_respaldo_en_carpeta_privada(proyecto, entorno):
    ruta = preparar_ancla("cursor", proyecto, entorno)
    ruta.write_text('{"mcpServers": {}}', encoding="utf-8")
    rid = cx.aplicar(cx.planificar("cursor", proyecto, SERVIDOR, entorno=entorno), entorno)
    assert (cx.dir_respaldos(entorno) / rid).stat().st_mode & 0o077 == 0


@pytest.mark.parametrize("valor", ["=RUTA", "local=RUTA", "Mayus=RUTA"])
def test_p1_mcp_config_rechaza_alias_que_el_servidor_no_acepta(valor, proyecto, monkeypatch, tmp_path):
    otro = tmp_path / "otro"
    (otro / "memoria").mkdir(parents=True)
    assert mcp_config.main(["--client", "cursor", "--carpeta", str(proyecto),
                            "--lectura", valor.replace("RUTA", str(otro))]) == 2
