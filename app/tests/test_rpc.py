"""Pruebas del lote A00: proceso JSON-RPC por stdin/stdout, validador de rutas y contrato unico."""
from __future__ import annotations

import ast
import io
import json
import os
import platform
import re
import subprocess
import sys
from pathlib import Path

import pytest

from certeza_app import __version__, rpc, rutas
from certeza_app.metodos import METODOS, METODOS_PERMITIDOS, Contexto, sistema

APP = Path(__file__).resolve().parents[1]
RAIZ = APP.parent
CONTRATO = APP / "contrato"
ESQUEMA = json.loads((CONTRATO / "app-rpc.schema.json").read_text(encoding="utf-8"))
sys.path.insert(0, str(CONTRATO))
import generar_tipos  # noqa: E402

SECRETO = "sk-ant-" + "a1B2" * 8  # parece una clave de API (se monta en tiempo de ejecucion)


def _linea(obj) -> bytes:
    return json.dumps(obj, ensure_ascii=False).encode("utf-8") + b"\n"


def _peticion(metodo="sistema.ping", rid=1, **extra) -> bytes:
    return _linea({"jsonrpc": "2.0", "id": rid, "method": metodo, **extra})


def _hablar(ctx: Contexto, *lineas: bytes) -> list[dict]:
    salida: list[bytes] = []
    datos = b"".join(x if x.endswith(b"\n") else x + b"\n" for x in lineas)
    assert rpc.bucle(io.BytesIO(datos), salida.append, ctx) == 0
    for s in salida:
        assert s.endswith(b"\n") and s.count(b"\n") == 1  # una linea por mensaje
    return [json.loads(s) for s in salida]


def _error(resp: dict) -> tuple:
    assert "result" not in resp
    return resp["error"]["code"], resp["error"]["data"]["codigo"]


def _anidado(total: int) -> dict:
    """Peticion valida cuya profundidad total es `total` (la anidacion va en params)."""
    x: dict = {}
    for _ in range(total - 2):
        x = {"a": x}
    return {"jsonrpc": "2.0", "id": 1, "method": "sistema.ping", "params": x}


@pytest.fixture
def ctx(proyecto) -> Contexto:
    return Contexto(proyecto.resolve())


# ---------------------------------------------------------------------
# Proceso en memoria
# ---------------------------------------------------------------------
def test_sistema_info_anuncia_version_privacidad_proyecto_y_metodos(ctx):
    [r] = _hablar(ctx, _peticion("sistema.info", rid="i"))
    assert r["jsonrpc"] == "2.0" and r["id"] == "i"
    res = r["result"]
    assert set(res) == {"version", "python_version", "privacidad", "proyecto", "metodos_disponibles"}
    assert res["version"] == __version__
    assert res["python_version"] == platform.python_version()
    assert res["privacidad"] == {"modo": "privado", "origen": "por defecto"}
    assert res["proyecto"] == {"nombre": ctx.raiz.name, "carpeta": str(ctx.raiz)}
    assert res["metodos_disponibles"] == sorted(METODOS_PERMITIDOS) == sorted(ESQUEMA["x-metodos"])


def test_sistema_ping(ctx):
    assert _hablar(ctx, _peticion("sistema.ping", params={})) == [{"jsonrpc": "2.0", "id": 1, "result": {"ok": True}}]


@pytest.mark.parametrize("rid", ["abc", "", 0, -5, 2 ** 53])
def test_el_id_vuelve_igual(ctx, rid):
    [r] = _hablar(ctx, _peticion(rid=rid))
    assert r["id"] == rid and type(r["id"]) is type(rid)


@pytest.mark.parametrize("linea", [
    b'{"jsonrpc":"2.0","id":1,"id":2,"method":"sistema.ping"}',
    b'{"jsonrpc":"2.0","id":1,"method":"sistema.ping","params":{"a":1,"a":2}}',
    b'{"jsonrpc":"2.0","id":1,"method":"sistema.ping","params":{"x":[{"b":1,"b":1}]}}',
])
def test_rechaza_claves_duplicadas(ctx, linea):
    [r] = _hablar(ctx, linea)
    assert _error(r) == (-32700, "CLAVE_DUPLICADA") and r["id"] is None


def test_profundidad_20_pasa_y_21_no(ctx):
    assert rpc.profundidad(_anidado(20)) == 20 and rpc.profundidad(_anidado(21)) == 21
    ok, mal = _hablar(ctx, _linea(_anidado(20)), _linea(_anidado(21)))
    assert _error(ok) == (-32602, "PARAMETRO_DESCONOCIDO")  # paso el analizador: lo rechaza el metodo
    assert _error(mal) == (-32600, "DEMASIADO_PROFUNDO")


def test_json_profundisimo_no_tumba_el_proceso(ctx):
    profundo = b"[" * 200_000 + b"]" * 200_000
    r, ping = _hablar(ctx, profundo, _peticion())
    assert _error(r) == (-32600, "DEMASIADO_PROFUNDO")
    assert ping["result"] == {"ok": True}


@pytest.mark.parametrize("metodo", ["notas.borrar", "cliente.listar", "sistema.Info", "sistema.info ", "sistema",
                                    "__import__", "", "rpc.discover", "initialize", "tools/call"])
def test_metodo_fuera_de_lista(ctx, metodo):
    [r] = _hablar(ctx, _peticion(metodo, rid=7))
    assert _error(r) == (-32601, "METODO_NO_PERMITIDO") and r["id"] == 7


@pytest.mark.parametrize("linea, esperado", [
    (b"{", (-32700, "JSON_INVALIDO")),
    (b"\xff\xfe{}", (-32700, "JSON_INVALIDO")),
    (b'\xef\xbb\xbf{"jsonrpc":"2.0","id":1,"method":"sistema.ping"}', (-32700, "JSON_INVALIDO")),
    (b'{"jsonrpc":"2.0","id":1,"method":"sistema.ping","params":{"x":NaN}}', (-32700, "JSON_INVALIDO")),
    (b'{"jsonrpc":"2.0","id":1,"method":"sistema.ping","params":{"x":Infinity}}', (-32700, "JSON_INVALIDO")),
    (b'{"jsonrpc":"2.0","id":"\\ud800","method":"sistema.ping"}', (-32700, "JSON_INVALIDO")),
    (b"null", (-32600, "PETICION_INVALIDA")),
    (b"42", (-32600, "PETICION_INVALIDA")),
    (b'"sistema.ping"', (-32600, "PETICION_INVALIDA")),
    (b"[]", (-32600, "LOTE_NO_ADMITIDO")),
    (b'[{"jsonrpc":"2.0","id":1,"method":"sistema.ping"}]', (-32600, "LOTE_NO_ADMITIDO")),
    (b'{"jsonrpc":"1.0","id":1,"method":"sistema.ping"}', (-32600, "PETICION_INVALIDA")),
    (b'{"id":1,"method":"sistema.ping"}', (-32600, "PETICION_INVALIDA")),
    (b'{"jsonrpc":"2.0","id":1,"method":5}', (-32600, "PETICION_INVALIDA")),
    (b'{"jsonrpc":"2.0","id":1}', (-32600, "PETICION_INVALIDA")),
    (b'{"jsonrpc":"2.0","id":1,"method":"sistema.ping","extra":1}', (-32600, "PETICION_INVALIDA")),
    (b'{"jsonrpc":"2.0","id":null,"method":"sistema.ping"}', (-32600, "ID_INVALIDO")),
    (b'{"jsonrpc":"2.0","id":true,"method":"sistema.ping"}', (-32600, "ID_INVALIDO")),
    (b'{"jsonrpc":"2.0","id":1.5,"method":"sistema.ping"}', (-32600, "ID_INVALIDO")),
    (b'{"jsonrpc":"2.0","id":{},"method":"sistema.ping"}', (-32600, "ID_INVALIDO")),
    (b'{"jsonrpc":"2.0","id":1,"method":"sistema.ping","params":[]}', (-32602, "PARAMS_NO_OBJETO")),
    (b'{"jsonrpc":"2.0","id":1,"method":"sistema.ping","params":"x"}', (-32602, "PARAMS_NO_OBJETO")),
    (b'{"jsonrpc":"2.0","id":1,"method":"sistema.info","params":{"x":1}}', (-32602, "PARAMETRO_DESCONOCIDO")),
])
def test_mensajes_malformados(ctx, linea, esperado):
    r, ping = _hablar(ctx, linea, _peticion(rid="siguiente"))
    assert _error(r) == esperado
    assert ping == {"jsonrpc": "2.0", "id": "siguiente", "result": {"ok": True}}  # el proceso sigue atendiendo


def test_notificacion_sin_respuesta_y_lineas_vacias(ctx, capsys):
    notif = _linea({"jsonrpc": "2.0", "method": "sistema.ping"})
    otra = _linea({"jsonrpc": "2.0", "method": SECRETO, "params": {"x": SECRETO}})
    respuestas = _hablar(ctx, b"", b"   ", notif, otra, _peticion(rid=3).rstrip(b"\n") + b"\r\n")
    assert respuestas == [{"jsonrpc": "2.0", "id": 3, "result": {"ok": True}}]
    assert SECRETO not in capsys.readouterr().err


def test_limite_de_10_mb(ctx):
    base = {"jsonrpc": "2.0", "id": 1, "method": "sistema.ping", "params": {"p": ""}}
    relleno = rpc.MAX_MENSAJE - len(json.dumps(base, separators=(",", ":")))
    justo = json.dumps({**base, "params": {"p": "x" * relleno}}, separators=(",", ":")).encode()
    assert len(justo) == rpc.MAX_MENSAJE
    grande = justo[:-3] + b'x"}}'
    assert len(grande) == rpc.MAX_MENSAJE + 1
    enorme = b"x" * (3 * rpc.MAX_MENSAJE)
    r_justo, r_crlf, r_grande, r_enorme, ping = _hablar(ctx, justo, justo + b"\r\n", grande, enorme,
                                                        _peticion(rid="fin"))
    assert _error(r_justo) == (-32602, "PARAMETRO_DESCONOCIDO")
    assert _error(r_crlf) == (-32602, "PARAMETRO_DESCONOCIDO")
    assert _error(r_grande) == (-32600, "DEMASIADO_GRANDE")
    assert _error(r_enorme) == (-32600, "DEMASIADO_GRANDE")
    assert ping["id"] == "fin" and ping["result"] == {"ok": True}
    with pytest.raises(rpc.TramaInvalida) as e:
        rpc.cargar_json(b" " * (rpc.MAX_MENSAJE + 1))
    assert e.value.codigo == "DEMASIADO_GRANDE"


def test_un_fallo_interno_no_tumba_el_proceso_ni_filtra_detalles(ctx, monkeypatch, capsys):
    def explota(_ctx, _params):
        raise RuntimeError(SECRETO)

    monkeypatch.setitem(METODOS, "sistema.ping", explota)
    r, info = _hablar(ctx, _peticion(), _peticion("sistema.info", rid=2))
    assert _error(r) == (-32603, "ERROR_INTERNO")
    assert SECRETO not in json.dumps(r) and SECRETO not in capsys.readouterr().err
    assert info["result"]["version"] == __version__


def test_lista_cerrada_coincide_con_el_esquema():
    assert rpc.METODOS_PERMITIDOS is METODOS_PERMITIDOS
    # Fase 1+2: el proceso atiende los 29 metodos del contrato (el `estado` del esquema lo actualiza su dueno).
    assert METODOS_PERMITIDOS == frozenset(METODOS) == frozenset(ESQUEMA["x-metodos"])
    assert len(METODOS_PERMITIDOS) == 29


def test_el_paquete_no_abre_red():
    prohibidos = {"socket", "ssl", "http", "urllib", "asyncio", "socketserver", "xmlrpc", "ftplib", "smtplib",
                  "telnetlib", "requests", "httpx"}
    for ruta in (APP / "certeza_app").rglob("*.py"):
        for nodo in ast.walk(ast.parse(ruta.read_text(encoding="utf-8"))):
            nombres = []
            if isinstance(nodo, ast.Import):
                nombres = [a.name for a in nodo.names]
            elif isinstance(nodo, ast.ImportFrom) and nodo.module and nodo.level == 0:
                nombres = [nodo.module]
            assert not {n.split(".")[0] for n in nombres} & prohibidos, f"{ruta.name} importa red: {nombres}"


# ---------------------------------------------------------------------
# Privacidad (misma regla que motor/politica.py)
# ---------------------------------------------------------------------
CONFIGS = [
    (None, None, ("privado", "por defecto")),
    ('{"privacidad": "air-gapped"}', None, ("air-gapped", "proyecto")),
    ('{"privacidad": " Equipo "}', None, ("equipo", "proyecto")),
    ('{"privacidad": ""}', None, ("privado", "por defecto")),
    ('{"nube": true}', None, ("privado", "por defecto")),
    ('{"privacidad": "rara"}', None, ("air-gapped", "valor desconocido")),
    ('{"privacidad": 5}', None, ("air-gapped", "valor desconocido")),
    ("{", None, ("air-gapped", "config danado")),
    ("[]", None, ("air-gapped", "config danado")),
    ('\ufeff{"privacidad": "equipo"}', None, ("equipo", "proyecto")),
    ('{"privacidad": "equipo"}', "air-gapped", ("air-gapped", "CERTEZA_PRIVACIDAD")),
    ('{"privacidad": "air-gapped"}', "equipo", ("air-gapped", "proyecto")),
    (None, "inventado", ("air-gapped", "CERTEZA_PRIVACIDAD")),
]


def _preparar(proyecto: Path, monkeypatch, cfg, env) -> None:
    if cfg is not None:
        (proyecto / "memoria" / ".mem-config.json").write_text(cfg, encoding="utf-8")
    if env is not None:
        monkeypatch.setenv("CERTEZA_PRIVACIDAD", env)


@pytest.mark.parametrize("cfg, env, esperado", CONFIGS)
def test_privacidad(proyecto, monkeypatch, cfg, env, esperado):
    _preparar(proyecto, monkeypatch, cfg, env)
    [r] = _hablar(Contexto(proyecto), _peticion("sistema.info"))
    assert r["result"]["privacidad"] == {"modo": esperado[0], "origen": esperado[1]}


def test_config_enorme_o_que_no_es_archivo_falla_cerrado(proyecto):
    cfg = proyecto / "memoria" / ".mem-config.json"
    cfg.write_text('{"privacidad": "equipo", "x": "' + "x" * sistema.MAX_CONFIG + '"}', encoding="utf-8")
    assert sistema.privacidad(Contexto(proyecto)) == {"modo": "air-gapped", "origen": "config danado"}
    cfg.unlink()
    cfg.mkdir()
    assert sistema.privacidad(Contexto(proyecto)) == {"modo": "air-gapped", "origen": "config danado"}


@pytest.mark.parametrize("cfg, env, esperado", CONFIGS)
def test_privacidad_coincide_con_el_motor(proyecto, monkeypatch, cfg, env, esperado):
    import registro

    motor = registro.cargar_motor()
    _preparar(proyecto, monkeypatch, cfg, env)
    modo_p, origen = motor.politica_modo_proyecto(proyecto)
    modo = motor.politica_mas_estricto(modo_p, os.environ.get("CERTEZA_PRIVACIDAD"))
    assert (modo_p, origen) == sistema.modo_proyecto(Contexto(proyecto))
    assert modo == sistema.privacidad(Contexto(proyecto))["modo"]


def test_cargar_json_acepta_y_rechaza_lo_mismo_que_el_mcp():
    import mcp_server

    lineas = [b'{"a":1}', b'{"a":1,"a":2}', b"[1,2]", b"NaN", b'{"x":-Infinity}', b'"\\ud800"', b'"\\ud83d\\ude00"',
              b"\xff", b"{", b"null", b'{"a":{"b":[1,{"c":null}]}}', "{\"ñ\":\"€\"}".encode(), b"1e400"]
    for linea in lineas:
        try:
            mcp_server.cargar_json(linea)
            acepta_mcp = True
        except ValueError:
            acepta_mcp = False
        try:
            rpc.cargar_json(linea)
            acepta_app = True
        except rpc.TramaInvalida:
            acepta_app = False
        assert acepta_app == acepta_mcp, linea


# ---------------------------------------------------------------------
# Subproceso real: python -I -m certeza_app.rpc
# ---------------------------------------------------------------------
def _lanzar(python_app: str, args: list[str], entrada: bytes, cwd: Path) -> subprocess.CompletedProcess:
    return subprocess.run([python_app, "-I", "-m", "certeza_app.rpc", *args], input=entrada, capture_output=True,
                          cwd=str(cwd), timeout=60)


def test_subproceso_real(python_app, proyecto, tmp_path):
    cwd = tmp_path / "cwd"
    cwd.mkdir()
    (cwd / "json.py").write_text("raise SystemExit(99)\n", encoding="utf-8")  # -I no carga codigo de la carpeta
    entrada = b"".join([
        _peticion("sistema.info", rid=1),
        _peticion("sistema.ping", rid="b"),
        b'{"jsonrpc":"2.0","id":3,"id":4,"method":"sistema.ping"}\n',
        _linea(_anidado(21)),
        _peticion("notas.borrar", rid=5, params={"ruta": "notas/uno.md"}),
        b"esto no es json\n",
        _linea({"jsonrpc": "2.0", "method": "sistema.ping"}),
        _peticion("sistema.ping", rid=6, params={"clave": SECRETO}),
        _peticion("sistema.ping", rid=7),
    ])
    r = _lanzar(python_app, ["--carpeta", str(proyecto)], entrada, cwd)
    assert r.returncode == 0, r.stderr
    lineas = r.stdout.split(b"\n")
    assert lineas[-1] == b"" and len(lineas) == 9
    resp = [json.loads(x) for x in lineas[:-1]]
    info = resp[0]["result"]
    assert info["version"] == __version__ and info["metodos_disponibles"] == sorted(ESQUEMA["x-metodos"])
    assert info["proyecto"]["carpeta"] == str(proyecto.resolve())
    assert resp[1] == {"jsonrpc": "2.0", "id": "b", "result": {"ok": True}}
    assert _error(resp[2]) == (-32700, "CLAVE_DUPLICADA")
    assert _error(resp[3]) == (-32600, "DEMASIADO_PROFUNDO")
    assert _error(resp[4]) == (-32601, "METODO_NO_PERMITIDO") and resp[4]["id"] == 5
    assert _error(resp[5]) == (-32700, "JSON_INVALIDO")
    assert _error(resp[6]) == (-32602, "PARAMETRO_DESCONOCIDO") and resp[6]["id"] == 6
    assert resp[7] == {"jsonrpc": "2.0", "id": 7, "result": {"ok": True}}
    assert b"Traceback" not in r.stderr and SECRETO.encode() not in r.stderr


def test_subproceso_un_print_no_corrompe_el_protocolo(python_app, tmp_path):
    codigo = ("import os; from certeza_app import rpc; fd = rpc.blindar_stdout(); print('ruido'); "
              "os.write(1, b'mas ruido'); os.write(fd, b'protocolo\\n')")
    r = subprocess.run([python_app, "-I", "-c", codigo], capture_output=True, cwd=str(tmp_path), timeout=60)
    assert r.returncode == 0, r.stderr
    assert r.stdout == b"protocolo\n"


@pytest.mark.parametrize("carpeta, codigo", [
    ("relativa", "CARPETA_RELATIVA"),
    ("NO_EXISTE", "CARPETA_NO_EXISTE"),
    ("SIN_MEMORIA", "SIN_MEMORIA"),
])
def test_subproceso_carpeta_invalida_sale_con_2(python_app, tmp_path, carpeta, codigo):
    if carpeta == "NO_EXISTE":
        carpeta = str(tmp_path / "no-existe")
    elif carpeta == "SIN_MEMORIA":
        (tmp_path / "vacia").mkdir()
        carpeta = str(tmp_path / "vacia")
    r = _lanzar(python_app, ["--carpeta", carpeta], _peticion(), tmp_path)
    assert r.returncode == 2 and r.stdout == b""
    assert r.stderr.decode().strip() == f"certeza-app: {codigo}"


# ---------------------------------------------------------------------
# Rutas
# ---------------------------------------------------------------------
@pytest.mark.parametrize("rel", ["estado.md", "notas/uno.md", "notas/sub/año 2026.md", "documentos/informe.v2.txt",
                                 "notas/CONSOLA.md", "notas/con-tilde.md", "notas/COM10.md", "notas/nulo.md",
                                 "notas/a..b.md"])
def test_rutas_validas(rel):
    assert rutas.normalizar(rel) == rel


@pytest.mark.parametrize("rel, codigo", [
    ("../secreto.md", "RUTA_SUBE"),
    ("notas/../../fuera.md", "RUTA_SUBE"),
    ("notas/..", "RUTA_SUBE"),
    ("/etc/passwd", "RUTA_ABSOLUTA"),
    ("\\Windows\\win.ini", "RUTA_ABSOLUTA"),
    ("C:/Windows/win.ini", "RUTA_UNIDAD"),
    ("c:\\x.md", "RUTA_UNIDAD"),
    ("C:x.md", "RUTA_UNIDAD"),
    ("\\\\servidor\\recurso\\x.md", "RUTA_UNC"),
    ("//servidor/recurso/x.md", "RUTA_UNC"),
    ("\\\\?\\C:\\x.md", "RUTA_DISPOSITIVO"),
    ("\\\\?\\UNC\\servidor\\recurso", "RUTA_DISPOSITIVO"),
    ("//?/C:/x.md", "RUTA_DISPOSITIVO"),
    ("\\\\.\\COM1", "RUTA_DISPOSITIVO"),
    ("\\??\\C:\\x.md", "RUTA_DISPOSITIVO"),
    ("notas\\x.md", "RUTA_SEPARADOR"),
    ("notas/x\x00.md", "RUTA_NULO"),
    ("", "RUTA_VACIA"),
    ("a" * (rutas.MAX_RUTA + 1), "RUTA_LARGA"),
    ("notas//x.md", "RUTA_COMPONENTE"),
    ("./notas/x.md", "RUTA_COMPONENTE"),
    ("notas/", "RUTA_COMPONENTE"),
    ("CON", "RUTA_RESERVADA"),
    ("notas/con.md", "RUTA_RESERVADA"),
    ("NUL.txt", "RUTA_RESERVADA"),
    ("notas/aux.tar.gz", "RUTA_RESERVADA"),
    ("notas/Lpt9.md", "RUTA_RESERVADA"),
    ("notas/com1 .md", "RUTA_RESERVADA"),
    ("notas/COM\u00b9.md", "RUTA_RESERVADA"),
    ("conin$", "RUTA_RESERVADA"),
    (".mem/accesos.jsonl", "RUTA_NOMBRE"),
    (".mem-config.json", "RUTA_NOMBRE"),
    ("notas/~$borrador.md", "RUTA_NOMBRE"),
    ("notas/x.md:flujo", "RUTA_NOMBRE"),
    ("notas/x.md.", "RUTA_NOMBRE"),
    ("notas/x.md ", "RUTA_NOMBRE"),
    ("notas/a|b.md", "RUTA_NOMBRE"),
    ("notas/a?.md", "RUTA_NOMBRE"),
    ("notas/a\x1f.md", "RUTA_NOMBRE"),
])
def test_rutas_rechazadas(rel, codigo):
    with pytest.raises(rutas.RutaInvalida) as e:
        rutas.normalizar(rel)
    assert e.value.codigo == codigo


@pytest.mark.parametrize("rel", [None, 5, b"notas/x.md", ["notas"]])
def test_rutas_que_no_son_texto(rel):
    with pytest.raises(rutas.RutaInvalida) as e:
        rutas.normalizar(rel)
    assert e.value.codigo == "RUTA_VACIA"


def test_todos_los_nombres_reservados_con_y_sin_extension():
    for nombre in rutas.RESERVADOS:
        for forma in (nombre, nombre.lower(), f"{nombre}.md", f"{nombre.lower()}.txt", f"notas/{nombre}.md"):
            with pytest.raises(rutas.RutaInvalida):
                rutas.normalizar(forma)


def test_rutas_rechaza_todo_lo_que_rechaza_el_mcp():
    import mcp_workspace

    assert mcp_workspace._RESERVADOS <= rutas.RESERVADOS
    nombres = ["CON", "con.md", "x.md", ".oculto", "~$x", "a:b", "a<b", "a\x01", "x ", "x.", "..", ".", "",
               "COM9.txt", "LPT1", "año.md", "a b.md", "CONIN$", "nul.tar", "a\x7f"]
    for nombre in nombres:
        if not mcp_workspace.nombre_valido(nombre):
            assert not rutas.nombre_valido(nombre), nombre


def test_resolver_dentro_de_memoria(proyecto):
    mem = proyecto / "memoria"
    assert rutas.resolver(mem, "notas/uno.md") == mem / "notas" / "uno.md"
    assert rutas.resolver(mem, "notas/nueva.md") == mem / "notas" / "nueva.md"
    assert rutas.resolver(mem, "notas/sub/nueva.md") == mem / "notas" / "sub" / "nueva.md"
    with pytest.raises(rutas.RutaInvalida) as e:
        rutas.resolver(proyecto / "no-hay", "notas/uno.md")
    assert e.value.codigo == "SIN_MEMORIA"


def _fuera(tmp_path: Path) -> Path:
    fuera = tmp_path / "fuera"
    fuera.mkdir(exist_ok=True)
    (fuera / "secreto.md").write_text("secreto\n", encoding="utf-8")
    return fuera


def _codigo_resolver(mem: Path, rel: str) -> str:
    with pytest.raises(rutas.RutaInvalida) as e:
        rutas.resolver(mem, rel)
    return e.value.codigo


def test_resolver_rechaza_symlinks(proyecto, tmp_path):
    fuera, mem = _fuera(tmp_path), proyecto / "memoria"
    try:
        os.symlink(fuera, mem / "notas" / "atajo", target_is_directory=True)
        os.symlink(fuera / "secreto.md", mem / "notas" / "enlace.md")
        os.symlink(mem / "notas" / "uno.md", mem / "notas" / "interno.md")
    except (OSError, NotImplementedError):
        pytest.skip("este sistema no deja crear enlaces simbolicos sin permisos")
    assert _codigo_resolver(mem, "notas/atajo/secreto.md") == "RUTA_ENLACE"
    assert _codigo_resolver(mem, "notas/atajo/nueva.md") == "RUTA_ENLACE"
    assert _codigo_resolver(mem, "notas/enlace.md") == "RUTA_ENLACE"
    assert _codigo_resolver(mem, "notas/interno.md") == "RUTA_ENLACE"


@pytest.mark.skipif(os.name != "nt", reason="las uniones (junctions) son de Windows")
def test_resolver_rechaza_junctions(proyecto, tmp_path):
    import _winapi

    fuera, mem = _fuera(tmp_path), proyecto / "memoria"
    _winapi.CreateJunction(str(fuera), str(mem / "notas" / "union"))
    assert _codigo_resolver(mem, "notas/union/secreto.md") == "RUTA_ENLACE"
    otro = tmp_path / "otro"
    otro.mkdir()
    _winapi.CreateJunction(str(mem), str(otro / "memoria"))
    assert _codigo_resolver(otro / "memoria", "notas/uno.md") == "RUTA_ENLACE"
    with pytest.raises(rutas.RutaInvalida) as e:
        rutas.validar_carpeta(str(otro))
    assert e.value.codigo == "SIN_MEMORIA"


def test_resolver_rechaza_enlaces_duros(proyecto, tmp_path):
    fuera, mem = _fuera(tmp_path), proyecto / "memoria"
    try:
        os.link(fuera / "secreto.md", mem / "notas" / "duro.md")
    except (OSError, NotImplementedError):
        pytest.skip("este sistema de archivos no admite enlaces duros")
    assert _codigo_resolver(mem, "notas/duro.md") == "RUTA_ENLACE_DURO"


def test_validar_carpeta(proyecto, tmp_path):
    assert rutas.validar_carpeta(str(proyecto)) == proyecto.resolve()
    (tmp_path / "archivo").write_text("x", encoding="utf-8")
    (tmp_path / "con-archivo" / "memoria").parent.mkdir()
    (tmp_path / "con-archivo" / "memoria").write_text("x", encoding="utf-8")
    boveda = Path.home() / ".certeza" / "proyecto"
    (boveda / "memoria").mkdir(parents=True)
    casos = [
        ("proyecto", "CARPETA_RELATIVA"),
        ("\\\\servidor\\recurso", "CARPETA_UNC"),
        ("//servidor/recurso", "CARPETA_UNC"),
        (str(tmp_path / "no-existe"), "CARPETA_NO_EXISTE"),
        (str(tmp_path / "archivo"), "CARPETA_NO_EXISTE"),
        (str(tmp_path), "SIN_MEMORIA"),
        (str(tmp_path / "con-archivo"), "SIN_MEMORIA"),
        (str(boveda), "CARPETA_BOVEDA"),
        (str(proyecto) + "\x00", "CARPETA_INVALIDA"),
        ("", "CARPETA_INVALIDA"),
    ]
    for ruta, codigo in casos:
        with pytest.raises(rutas.RutaInvalida) as e:
            rutas.validar_carpeta(ruta)
        assert e.value.codigo == codigo, ruta


# ---------------------------------------------------------------------
# Contrato
# ---------------------------------------------------------------------
PREVISTOS = {
    "sistema.info", "notas.listar", "notas.leer", "notas.escribir", "notas.crear", "buscar.ask", "buscar.search",
    "buscar.expand", "decisiones.listar", "decisiones.decidir", "decisiones.sustituir", "bandeja.listar",
    "bandeja.aprobar", "bandeja.rechazar", "ingesta.analizar", "ingesta.aplicar", "ingesta.deshacer",
    "privacidad.estado", "privacidad.fijar", "accesos.listar", "informe.aepd", "conectar.detectar",
    "conectar.aplicar", "conectar.restaurar", "salud.resumen", "examen.ejecutar", "cliente.borrar",
}


def test_esquema_declara_todos_los_metodos_previstos():
    metodos = ESQUEMA["x-metodos"]
    assert PREVISTOS <= set(metodos)
    assert set(metodos) - PREVISTOS == {"sistema.ping", "ingesta.preparar"}
    for nombre, m in metodos.items():
        assert m["fase"] in (0, 1, 2) and m["estado"] in ("implementado", "previsto"), nombre
        assert {"descripcion", "servidor", "params", "result"} <= set(m), nombre
    proto = ESQUEMA["x-protocolo"]
    assert proto["max_bytes_mensaje"] == rpc.MAX_MENSAJE and proto["max_profundidad"] == rpc.MAX_PROFUNDIDAD
    assert ESQUEMA["x-version"] == __version__


def _codigos_del_codigo() -> set[tuple[int, str]]:
    """(code, codigo) de cada error que puede salir por el protocolo, leidos del codigo fuente."""
    constantes = {k: v for k, v in vars(rpc).items() if k.isupper() and isinstance(v, int)}
    por_clase = {"RutaInvalida": -32602, "ErrorParametros": -32602, "ErrorMetodo": -32000}
    out = set()
    for ruta in (APP / "certeza_app").rglob("*.py"):
        for nodo in ast.walk(ast.parse(ruta.read_text(encoding="utf-8"))):
            if not isinstance(nodo, ast.Call) or not isinstance(nodo.func, ast.Name):
                continue
            textos = [a.value for a in nodo.args if isinstance(a, ast.Constant) and isinstance(a.value, str)]
            if nodo.func.id in por_clase and textos:
                if not textos[0].startswith("CARPETA_"):  # solo al arrancar, por stderr
                    out.add((por_clase[nodo.func.id], textos[0]))
            elif nodo.func.id in ("error", "TramaInvalida") and textos:
                code = next(constantes[a.id] for a in nodo.args if isinstance(a, ast.Name) and a.id in constantes)
                out.add((code, textos[0]))
    return out


def test_los_codigos_de_error_del_codigo_estan_en_el_esquema():
    declarados = {(int(code), c) for code, e in ESQUEMA["x-errores"].items() for c in e["codigos"]}
    usados = _codigos_del_codigo()
    assert len(usados) > 20
    assert usados <= declarados, sorted(usados - declarados)
    for code, e in ESQUEMA["x-errores"].items():
        assert rpc.MENSAJES[int(code)] == e["message"]


def test_equivalencias_coinciden_con_el_esquema():
    texto = (CONTRATO / "equivalencias-servidor.md").read_text(encoding="utf-8")
    filas = re.findall(r"(?m)^\| `([a-z]+\.[a-z]+)` \| (\d) \| ([^|]+) \|", texto)
    tabla = {m: (int(f), ruta.strip()) for m, f, ruta in filas}
    assert len(tabla) == len(filas) == len(ESQUEMA["x-metodos"])
    for nombre, m in ESQUEMA["x-metodos"].items():
        esperado = m["servidor"] if m["servidor"] is not None else "Solo escritorio"
        assert tabla[nombre] == (m["fase"], esperado), nombre


# ---------------------------------------------------------------------
# Tipos TypeScript
# ---------------------------------------------------------------------
def test_generar_tipos_es_determinista(tmp_path):
    a, b = tmp_path / "a.ts", tmp_path / "b.ts"
    script = str(CONTRATO / "generar_tipos.py")
    for salida in (a, b):
        r = subprocess.run([sys.executable, "-I", script, "--salida", str(salida)], capture_output=True, timeout=60)
        assert r.returncode == 0, r.stderr
    datos = a.read_bytes()
    assert datos == b.read_bytes() == generar_tipos.generar(ESQUEMA).encode("utf-8")
    assert b"\r" not in datos
    texto = datos.decode("utf-8")
    assert "export interface MetodosRpc {" in texto
    for nombre in ESQUEMA["x-metodos"]:
        base = generar_tipos.nombre_tipo(nombre)
        assert f'"{nombre}": {{ params: {base}Params; result: {base}Result }};' in texto
    assert subprocess.run([sys.executable, "-I", script, "--salida", str(a), "--comprobar"]).returncode == 0
    a.write_bytes(datos + b"\n")
    assert subprocess.run([sys.executable, "-I", script, "--salida", str(a), "--comprobar"],
                          capture_output=True).returncode == 1


def _node_con_typescript() -> str | None:
    import shutil

    node = shutil.which("node")
    if not node:
        return None
    r = subprocess.run([node, "-e", "process.stdout.write(String(process.features.typescript || ''))"],
                       capture_output=True, text=True, timeout=60)
    return node if r.returncode == 0 and r.stdout in ("strip", "transform") else None


def test_generar_tipos_es_typescript_valido(tmp_path):
    texto = generar_tipos.generar(ESQUEMA)
    assert texto.count("{") == texto.count("}") and texto.count("<") == texto.count(">")
    node = _node_con_typescript()
    if node is None:
        pytest.skip("sin Node con TypeScript integrado (22.18 o superior)")
    bien, mal = tmp_path / "contrato.gen.ts", tmp_path / "roto.ts"
    bien.write_text(texto, encoding="utf-8")
    mal.write_text("export interface X {\n  a: string;\n} | {\n  b: string;\n}\n", encoding="utf-8")
    r = subprocess.run([node, str(bien)], capture_output=True, text=True, cwd=str(tmp_path), timeout=60)
    assert r.returncode == 0, r.stderr
    assert subprocess.run([node, str(mal)], capture_output=True, cwd=str(tmp_path), timeout=60).returncode != 0


@pytest.mark.parametrize("malo", [
    {"type": "object", "allOf": [{"type": "object"}]},
    {"$ref": "#/$defs/NoExiste"},
    {"type": "object", "required": ["x"], "properties": {}},
    {"type": "tupla"},
])
def test_generar_tipos_no_inventa_lo_que_no_sabe_traducir(malo):
    esquema = {"$defs": {}, "x-metodos": {"a.b": {"params": malo, "result": {"type": "object"}}}}
    with pytest.raises(generar_tipos.ErrorEsquema):
        generar_tipos.generar(esquema)


def test_version_del_paquete_coincide_con_pyproject():
    texto = (APP / "pyproject.toml").read_text(encoding="utf-8")
    assert re.search(r'(?m)^version = "([^"]+)"', texto).group(1) == __version__
    assert re.search(r'(?m)^name = "([^"]+)"', texto).group(1) == "certeza-app-motor"
