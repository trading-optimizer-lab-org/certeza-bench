"""Servidor MCP de certeza: transporte real por pipes, perfiles de protocolo, contrato, seguridad, frescura,
escritura idempotente, cancelacion, EOF y configuracion de clientes. Sin red, sin ONNX y sin esperas fijas."""
from __future__ import annotations

import hashlib
import json
import os
import queue
import subprocess
import sys
import threading
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ))

import mcp_config  # noqa: E402
import mcp_server  # noqa: E402
import mcp_tools  # noqa: E402
import mcp_workspace as ws  # noqa: E402

MODERNO = {"io.modelcontextprotocol/protocolVersion": "2026-07-28",
           "io.modelcontextprotocol/clientCapabilities": {}}
SECRETO = "sk-ant-" + "a1B2" * 8


# ---------------------------------------------------------------------
# Datos ficticios
# ---------------------------------------------------------------------
def _escribir(p: Path, texto: str) -> Path:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(texto.encode("utf-8"))
    return p


def proyecto_principal(base: Path) -> Path:
    root = base / "Proyecto Ñandú"
    m = root / "memoria"
    _escribir(m / "estado.md", "# Estado\n\n## En curso\n- Migrar la facturación a SEPA antes del 2026-12-20.\n")
    _escribir(m / "lecciones.md", "# Lecciones\n- 2026-12-01: probar antes de subir.\n")
    _escribir(m / "decisiones.jsonl", "")
    _escribir(m / "notas" / "MEMORY.md", "# Indice\n- [proveedores](proveedores.md) — quién nos lleva el transporte\n")
    _escribir(m / "notas" / "proveedores.md", "---\nconfirmada: 2026-12-05\nfuente: prueba\n---\n## Transporte\n"
              "El proveedor de transporte es Logística Ébano 🚚 desde 2026-11.\n")
    _escribir(m / "notas" / "premisas.md", "---\nconfirmada: 2026-12-05\nfuente: prueba\n---\n## Oficina\n"
              "- Premisa falsa: ¿Cuándo se mudó la oficina a Bilbao?\n"
              "- Corrección: La oficina nunca se mudó a Bilbao; sigue en Zaragoza.\n")
    _escribir(m / "notas" / "claves.md", f"---\nconfirmada: 2026-12-05\n---\nSeñuelo del almacén: {SECRETO}\n")
    _escribir(m / ".mem-config.json", json.dumps({"extra_dirs": ["externo"], "code_repo": ""}))
    _escribir(root / "externo" / "dato.md", "La fruta del externo es kumquat.\n")
    _escribir(root / "AGENTS.md", "# Reglas\nLa palabra secreta de reglas es zorrocotroco.\n")
    return root


def proyecto_ajeno(base: Path) -> Path:
    root = base / "otro"
    m = root / "memoria"
    _escribir(m / "estado.md", "# Estado\nResumen: Proyecto de pruebas federadas\n\n## Siguiente\n- Revisar el logo.\n")
    _escribir(m / "decisiones.jsonl", "")
    _escribir(m / "notas" / "marca.md", "---\nconfirmada: 2026-12-05\nfuente: prueba\n---\n## Color\n"
              "El color corporativo es azul cobalto.\n")
    return root


def foto(root: Path) -> dict:
    return {p.relative_to(root).as_posix(): (p.read_bytes(), p.stat().st_mtime_ns)
            for p in sorted(root.rglob("*")) if p.is_file()}


# ---------------------------------------------------------------------
# Cliente MCP real por pipes binarios
# ---------------------------------------------------------------------
class Cliente:
    def __init__(self, cmd: list[str], env: dict):
        self.p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
        self.bruto: list[bytes] = []
        self.cola: queue.Queue = queue.Queue()
        self.err = bytearray()
        threading.Thread(target=self._leer, daemon=True).start()
        threading.Thread(target=lambda: self.err.extend(self.p.stderr.read()), daemon=True).start()

    def _leer(self) -> None:
        for linea in iter(self.p.stdout.readline, b""):
            self.bruto.append(linea)
            self.cola.put(linea)
        self.cola.put(None)

    def escribir(self, data: bytes) -> None:
        self.p.stdin.write(data)
        self.p.stdin.flush()

    def enviar(self, obj) -> None:
        self.escribir(json.dumps(obj, ensure_ascii=False).encode("utf-8") + b"\n")

    def recibir(self, timeout: float = 20.0):
        linea = self.cola.get(timeout=timeout)
        assert linea is not None, "el servidor cerro stdout"
        return json.loads(linea)

    def pedir(self, rid, metodo: str, params: dict | None = None):
        msg = {"jsonrpc": "2.0", "id": rid, "method": metodo}
        if params is not None:
            msg["params"] = params
        self.enviar(msg)
        resp = self.recibir()
        assert resp["id"] == rid and type(resp["id"]) is type(rid), resp
        return resp

    def tool(self, rid, nombre: str, args: dict, meta: dict | None = None):
        params = {"name": nombre, "arguments": args}
        if meta:
            params["_meta"] = meta
        r = self.pedir(rid, "tools/call", params)["result"]
        return r["content"][0]["text"], bool(r.get("isError"))

    def cerrar(self, timeout: float = 15.0) -> int:
        self.p.stdin.close()
        return self.p.wait(timeout)


def env_pruebas(ruido: bool = True) -> dict:
    env = dict(os.environ)
    env.update(CERTEZA_MCP_PRUEBA_BARRERA="1")
    if ruido:
        env["CERTEZA_MCP_PRUEBA_RUIDO"] = "1"
    return env


def lanzar(*args: str, ruido: bool = False) -> Cliente:
    return Cliente([sys.executable, "-I", "-S", "-B", str(RAIZ / "certeza.py"), "mcp", *args], env_pruebas(ruido))


def saludo(c: Cliente, version: str, caps: dict | None = None) -> dict:
    r = c.pedir(1, "initialize", {"protocolVersion": version, "capabilities": caps or {},
                                  "clientInfo": {"name": "pruebas", "version": "1"}})
    c.enviar({"jsonrpc": "2.0", "method": "notifications/initialized"})
    return r["result"]


# ---------------------------------------------------------------------
# Recorrido real completo (un proceso)
# ---------------------------------------------------------------------
def test_recorrido_real_transporte_perfiles_herramientas_cancelacion_y_eof(tmp_path):
    principal, ajeno = proyecto_principal(tmp_path), proyecto_ajeno(tmp_path)
    antes_ajeno = foto(ajeno)
    cfg = mcp_config.generar("cursor", str(principal), escritura=True, lectura=[("otro", str(ajeno))])
    srv = cfg["mcpServers"]["certeza"]
    c = Cliente([srv["command"], *srv["args"]], env_pruebas())

    # Trama repartida en varias escrituras y version clasica negociada.
    init = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}}).encode()
    c.escribir(init[:20])
    c.escribir(init[20:] + b"\n")
    assert c.recibir()["result"]["protocolVersion"] == "2025-06-18"
    # Dos tramas en una escritura: la notificacion no tiene respuesta y el ping devuelve {}.
    c.escribir(b'{"jsonrpc":"2.0","method":"notifications/initialized"}\n{"jsonrpc":"2.0","id":2,"method":"ping"}\n')
    assert c.recibir() == {"jsonrpc": "2.0", "id": 2, "result": {}}
    # Entrada CRLF y catalogo canonico completo.
    c.escribir(b'{"jsonrpc":"2.0","id":3,"method":"tools/list"}\r\n')
    tools = c.recibir()["result"]["tools"]
    assert tools == mcp_tools.catalogo(True, True)
    # JSON ilegible y despues una peticion valida.
    c.escribir(b"{esto no es json\n")
    assert c.recibir()["error"]["code"] == -32700
    assert c.pedir("4", "ping")["result"] == {}  # id de texto distinto de 4

    # Acierto con tildes y emoji, citado.
    texto, err = c.tool(5, "ask", {"q": "¿Quién es el proveedor de transporte?"})
    # Sin modelos la respuesta lexica no es FIRME: sale con [VERIFICA], igual que en la CLI.
    texto = texto.removeprefix("[VERIFICA] ")
    assert not err and texto.startswith("[not-") and "Logística Ébano 🚚" in texto
    cita = texto[1:texto.index("]")]
    # Abstenciones: reglas, extra_dirs y una nota con clave no entran en la proyeccion.
    for q in ("zorrocotroco", "kumquat", "Señuelo del almacén"):
        assert c.tool(6, "ask", {"q": q}) == ("Sin resultados.", False)
    # Premisa desmentida exacta, y la variante con negacion no lo es.
    texto, _ = c.tool(7, "ask", {"q": "¿Cuándo se mudó la oficina a Bilbao?"})
    assert texto.startswith("[PREMISA DESMENTIDA] [not-") and "Zaragoza" in texto
    texto, _ = c.tool(8, "ask", {"q": "¿Cuándo no se mudó la oficina a Bilbao?"})
    assert not texto.startswith("[PREMISA DESMENTIDA]")
    # expand con y sin consulta, id ajeno.
    texto, err = c.tool(9, "expand", {"id": cita})
    assert not err and texto.startswith(f"[{cita}]") and "Ébano" in texto
    texto, err = c.tool(10, "expand", {"id": cita, "q": "transporte"})
    assert not err and "Ébano" in texto
    texto, err = c.tool(11, "expand", {"id": "not-000000000000"})
    assert err and texto.startswith("NOT_FOUND")
    assert c.tool(12, "expand", {"id": cita, "proyecto": "nadie"})[0].startswith("PROJECT_UNKNOWN")

    # Escritura idempotente: reintento con la misma clave, conflicto con otro contenido.
    args = {"titulo": "Banco", "decision": "Usar el banco Pinar", "motivo": "menos comisiones", "clave": "op-1"}
    t1, _ = c.tool(13, "decide", args)
    t2, _ = c.tool(14, "decide", args)
    assert t1 == t2 and t1.startswith("Guardada [dec-")
    texto, err = c.tool(15, "decide", dict(args, decision="Usar el banco Roble"))
    assert err and texto.startswith("KEY_CONFLICT")
    assert len((principal / "memoria" / "decisiones.jsonl").read_text(encoding="utf-8").splitlines()) == 1
    assert "banco Pinar" in c.tool(16, "ask", {"q": "¿Qué banco usamos?"})[0]

    # Frescura sin reiniciar: cambio de estado y nota borrada.
    _escribir(principal / "memoria" / "estado.md", "# Estado\n\n## En curso\n- Migrar la nómina a SEPA en enero.\n")
    assert "nómina" in c.tool(17, "ask", {"q": "¿Qué migramos a SEPA?"})[0]
    (principal / "memoria" / "notas" / "proveedores.md").unlink()
    assert c.tool(18, "ask", {"q": "¿Quién es el proveedor de transporte?"})[0] == "Sin resultados."

    # Recursos.
    recursos = c.pedir(19, "resources/list")["result"]["resources"]
    assert [r["uri"] for r in recursos] == ["certeza://project/estado", "certeza://project/lecciones"]
    leido = c.pedir(20, "resources/read", {"uri": "certeza://project/estado"})["result"]["contents"][0]
    assert leido["mimeType"] == "text/markdown" and "nómina" in leido["text"]
    assert c.pedir(21, "resources/read", {"uri": "certeza://project/otro"})["error"]["code"] == -32002
    assert c.pedir(22, "resources/templates/list")["result"] == {"resourceTemplates": []}
    assert c.pedir(23, "prompts/list")["error"]["code"] == -32601

    # Federacion de solo lectura.
    texto, _ = c.tool(24, "ask_todos", {"q": "color corporativo"})
    assert texto.startswith("[otro/not-") and "azul cobalto" in texto
    texto, _ = c.tool(25, "pulso", {})
    assert "otro: Proyecto de pruebas federadas | Siguiente: Revisar el logo." in texto
    assert str(tmp_path) not in texto and "local" in texto

    # Contrato: errores de argumentos accionables y herramienta desconocida.
    assert c.tool(26, "ask", {"q": "x", "otra": 1})[0].startswith("INVALID_ARGUMENT")
    assert c.tool(27, "ask_todos", {"q": "x", "limit": True})[1]
    assert c.tool(28, "ask", {"q": "x" * 501})[1]
    assert c.tool(29, "ask", {})[1]
    assert c.pedir(30, "tools/call", {"name": "borrar", "arguments": {}})["error"]["code"] == -32602
    assert c.pedir(31, "tools/call", {"name": "ask", "arguments": {"q": "x"}, "x": 1})["result"]
    c.enviar({"jsonrpc": "2.0", "id": True, "method": "ping"})
    assert c.recibir()["error"]["code"] == -32600
    c.enviar({"jsonrpc": "2.0", "id": 1.5, "method": "ping"})
    assert c.recibir()["error"]["code"] == -32600
    c.escribir(b'{"jsonrpc":"2.0","id":32,"id":33,"method":"ping"}\n')
    assert c.recibir()["error"]["code"] == -32700

    # Perfil moderno en el mismo proceso (dual-era): peticion directa sin saludo.
    r = c.pedir(40, "server/discover", {"_meta": MODERNO})["result"]
    assert r["supportedVersions"][0] == "2026-07-28" and r["resultType"] == "complete"
    assert r["ttlMs"] == 0 and r["cacheScope"] == "private"
    assert r["_meta"]["io.modelcontextprotocol/serverInfo"] == {"name": "certeza", "version": mcp_tools.VERSION}
    lista = c.pedir(41, "tools/list", {"_meta": MODERNO})["result"]
    assert lista["tools"] == mcp_tools.catalogo(True, True) and lista["cacheScope"] == "private"
    res = c.pedir(42, "tools/call", {"name": "ask", "arguments": {"q": "¿Qué banco usamos?"}, "_meta": MODERNO})["result"]
    assert res["resultType"] == "complete" and "ttlMs" not in res and "Pinar" in res["content"][0]["text"]
    e = c.pedir(43, "tools/list", {"_meta": dict(MODERNO, **{"io.modelcontextprotocol/protocolVersion": "1900-01-01"})})
    assert e["error"]["code"] == -32022 and e["error"]["data"]["requested"] == "1900-01-01"
    assert "2026-07-28" in e["error"]["data"]["supported"]
    sin_caps = {"io.modelcontextprotocol/protocolVersion": "2026-07-28"}
    assert c.pedir(44, "tools/list", {"_meta": sin_caps})["error"]["code"] == -32602
    assert c.pedir(45, "ping", {"_meta": MODERNO})["error"]["code"] == -32601
    assert c.pedir(46, "resources/read", {"uri": "certeza://x", "_meta": MODERNO})["error"]["code"] == -32602

    # Cancelacion: la operacion detenida no responde y el transporte sigue atendiendo.
    c.enviar({"jsonrpc": "2.0", "id": 50, "method": "tools/call", "params": {"name": "ask", "arguments": {"q": "__barrera__"}}})
    assert c.pedir(51, "ping")["result"] == {}
    c.enviar({"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": 50}})
    c.enviar({"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": 999}})  # desconocida
    assert "Pinar" in c.tool(52, "ask", {"q": "¿Qué banco usamos?"})[0]

    # EOF con una trama sin terminar: nunca se ejecuta y el proceso sale con 0.
    c.escribir(b'{"jsonrpc":"2.0","id":99,"method":"ping"}')
    assert c.cerrar() == 0
    while c.cola.get(timeout=5) is not None:
        pass
    # Todo stdout es protocolo: tramas LF, UTF-8 estricto, JSON valido, sin ruido ni respuestas suprimidas.
    ids = []
    for linea in c.bruto:
        assert linea.endswith(b"\n") and not linea.endswith(b"\r\n")
        obj = json.loads(linea.decode("utf-8"))
        assert obj["jsonrpc"] == "2.0"
        ids.append(obj.get("id"))
    assert b"ruido" not in b"".join(c.bruto)
    assert 50 not in ids and 99 not in ids
    assert b"proveedor" not in bytes(c.err) and b"banco" not in bytes(c.err)
    # El proyecto ajeno sigue identico byte a byte y sin .mem; el principal solo gano decisiones.
    assert foto(ajeno) == antes_ajeno
    assert not (principal / "memoria" / ".mem" / "index.sqlite").exists()


def test_perfiles_clasicos_lotes_2024_y_sin_carpeta(tmp_path):
    marzo, viejo, otro = lanzar("--read-only", ruido=True), lanzar(), lanzar()
    try:
        assert saludo(marzo, "2025-03-26")["protocolVersion"] == "2025-03-26"
        assert saludo(viejo, "2024-11-05")["protocolVersion"] == "2024-11-05"
        # Antes del saludo: ping si, operaciones no.
        assert otro.pedir(5, "ping")["result"] == {}
        assert otro.pedir(6, "tools/list")["error"]["code"] == -32600
        assert saludo(otro, "1999-01-01")["protocolVersion"] == "2025-11-25"

        # Lote mixto: responde las peticiones, omite la notificacion.
        marzo.enviar([{"jsonrpc": "2.0", "id": 10, "method": "ping"},
                      {"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": 3}},
                      {"jsonrpc": "2.0", "id": 11, "method": "tools/list"}])
        lote = marzo.recibir()
        assert isinstance(lote, list) and sorted(x["id"] for x in lote) == [10, 11]
        assert "annotations" in next(x for x in lote if x["id"] == 11)["result"]["tools"][0]
        # Lote de solo notificaciones: cero bytes; lo siguiente que llega es el ping.
        marzo.enviar([{"jsonrpc": "2.0", "method": "notifications/initialized"}])
        assert marzo.pedir(12, "ping")["result"] == {}
        marzo.enviar([{"jsonrpc": "2.0", "id": 13, "method": "initialize", "params": {}}])
        assert marzo.recibir()[0]["error"]["code"] == -32600
        marzo.enviar([])
        assert marzo.recibir()["error"]["code"] == -32600

        tools = viejo.pedir(7, "tools/list")["result"]["tools"]
        assert tools == mcp_tools.catalogo(False, False, anotaciones=False)
        viejo.enviar([{"jsonrpc": "2.0", "id": 8, "method": "ping"}])
        assert viejo.recibir()["error"]["code"] == -32600  # lotes solo en 2025-03-26

        texto, err = otro.tool(9, "ask", {"q": "hola"})
        assert err and texto.startswith("ROOT_REQUIRED")
        assert otro.pedir(10, "resources/list")["result"] == {"resources": []}
    finally:
        rcs = [c.cerrar() for c in (marzo, viejo, otro)]
    assert rcs == [0, 0, 0]
    for c in (marzo, viejo, otro):
        assert b"ruido" not in b"".join(c.bruto)


# ---------------------------------------------------------------------
# Codec y contrato en proceso
# ---------------------------------------------------------------------
def test_json_estricto_ids_y_uris():
    for malo in (b'{"a":1,"a":2}', b'{"a":NaN}', b'{"a":Infinity}', b"\xff{}", b"\xef\xbb\xbf{}", b"[" * 20000):
        with pytest.raises(mcp_server.TramaInvalida):
            mcp_server.cargar_json(malo)
    assert mcp_server._profundidad(json.loads("[" * 17 + "]" * 17)) > mcp_server.MAX_PROFUNDIDAD
    assert mcp_server.cargar_json('{"t":"línea\\nsegunda 🚀"}'.encode())["t"] == "línea\nsegunda 🚀"
    assert [mcp_server.id_valido(x) for x in (1, "1", True, None, 1.0)] == [True, True, False, False, False]
    assert mcp_server.clave_id(1) != mcp_server.clave_id("1")
    assert mcp_server.dumps({"t": "á\n"}) == '{"t":"á\\n"}\n'.encode("utf-8")
    if os.name == "nt":
        assert mcp_server.uri_a_ruta("file:///C:/Mis%20Datos/x") == "C:/Mis Datos/x"
    assert mcp_server.uri_a_ruta("https://x/y") is None and mcp_server.uri_a_ruta("file://otro/x") is None


def test_catalogo_canonico_y_presupuesto_congelado():
    completo = mcp_tools.json_canonico(mcp_tools.catalogo(True, True)).encode("utf-8")
    defecto = mcp_tools.json_canonico(mcp_tools.catalogo(False, False)).encode("utf-8")
    viejo = mcp_tools.json_canonico(mcp_tools.catalogo(True, True, anotaciones=False)).encode("utf-8")
    # Bytes medidos (L31: +28 por `recibo` en ask, antes 2228/978/1707; Ola 3: +199 por [VERIFICA]/[ZONA GRIS];
    # L50: +44 por `a_fecha` en ask, antes 2256/1006/1735).
    assert (len(completo), len(defecto), len(viejo)) == (2300, 1050, 1779)
    assert hashlib.sha256(completo).hexdigest()[:16] == HUELLA_CATALOGO
    assert [t["name"] for t in mcp_tools.catalogo(True, False)] == ["ask", "expand", "decide"]
    assert [t["name"] for t in mcp_tools.catalogo(False, True)] == ["ask", "expand", "ask_todos", "pulso"]
    decide = mcp_tools.catalogo(True, False)[2]
    assert list(decide) == ["name", "description", "inputSchema", "annotations"]
    assert list(decide["annotations"].values()) == [False, False, True, False]
    v = mcp_tools.validar
    s = mcp_tools.HERRAMIENTAS
    assert v(s["ask"][1], {"q": "hola", "alt": ["a", "b"]}) is None
    assert v(s["ask"][1], {"q": "hola", "alt": ["a", "b", "c"]})
    assert v(s["ask"][1], {"q": "   "}) and v(s["ask"][1], {"q": 3}) and v(s["ask"][1], [])
    assert v(s["pulso"][1], {"limit": 9}) and v(s["pulso"][1], {"limit": 1.0}) and v(s["pulso"][1], {}) is None
    assert mcp_tools.recortar("é" * 9000).encode("utf-8").__len__() <= mcp_tools.SALIDA_MAX


HUELLA_CATALOGO = "ac95f61a5a5913cc"  # sha256 del JSON canonico completo: cambia si cambia el contrato


def test_formatos_de_resultado_acierto_abstencion_zona_gris_y_solo_lexico(tmp_path, motor):
    ej = mcp_tools.Ejecutor({"carpeta": str(proyecto_principal(tmp_path))})
    out = {"estado": "zona_gris", "meta": {}, "candidatos": [
        {"id": "not-1", "pasaje": "a"}, {"id": "not-2", "pasaje": "b"}, {"id": "not-3", "pasaje": "c"},
        {"id": "not-4", "pasaje": "d"}]}
    ids, texto = ej._formatear_ask(out)
    assert ids == ["not-1", "not-2", "not-3", "not-4"]
    assert texto.splitlines() == ["[ZONA GRIS] Verifica si algún pasaje responde. Si ninguno lo hace, indica que no consta.",
                                  "[not-1]: a", "[not-2]: b", "[not-3]: c", "[not-4]: d"]
    assert ej._formatear_ask({"estado": "sin_resultados", "meta": {}}) == ([], "Sin resultados.")
    _, texto = ej._formatear_ask({"estado": "sin_resultados", "meta": {"semantica": "error"}})
    assert texto.startswith("Sin resultados.\n[SOLO LÉXICO]")


# ---------------------------------------------------------------------
# Aislamiento y seguridad (en proceso)
# ---------------------------------------------------------------------
def _enlazar_dir(destino: Path, enlace: Path) -> None:
    if os.name == "nt":
        import _winapi

        _winapi.CreateJunction(str(destino), str(enlace))
    else:
        os.symlink(destino, enlace, target_is_directory=True)


def test_indice_cli_previo_no_cuela_fuentes_y_las_lecturas_no_escriben(tmp_path, motor):
    root = proyecto_principal(tmp_path)
    motor.build_index(root)  # indice CLI con AGENTS.md y extra_dirs dentro
    antes = foto(root)
    ej = mcp_tools.Ejecutor({"carpeta": str(root)})
    assert ej.herramienta("ask", {"q": "zorrocotroco"}, 15) == ("Sin resultados.", False)
    assert ej.herramienta("ask", {"q": "kumquat"}, 15) == ("Sin resultados.", False)
    texto, _ = ej.herramienta("ask", {"q": "proveedor de transporte"}, 15)
    assert "Ébano" in texto
    assert ej.herramienta("expand", {"id": "not-x", "proyecto": "ajeno"}, 2)[0].startswith("PROJECT_UNKNOWN")
    assert foto(root) == antes
    assert ej.diag == []


def test_enlaces_enlaces_duros_y_boveda_quedan_fuera(tmp_path, motor):
    fuera = tmp_path / "fuera"
    _escribir(fuera / "notas" / "pomelo.md", "El pomelo del exterior.\n")
    _escribir(fuera / "duro.md", "La mandarina enlazada.\n")
    # memoria/ enlazada entera: el proyecto se rechaza.
    enlazado = tmp_path / "enlazado"
    enlazado.mkdir()
    _enlazar_dir(fuera, enlazado / "memoria")
    with pytest.raises(ws.Denegado) as exc:
        ws.validar_raiz(str(enlazado))
    assert exc.value.code == "UNSAFE_PATH"
    # notas/ enlazada (componente intermedio) y un enlace duro: no se listan ni se leen.
    root = proyecto_ajeno(tmp_path)
    (root / "memoria" / "notas").rename(root / "memoria" / "notas-real")
    _enlazar_dir(fuera / "notas", root / "memoria" / "notas")
    (root / "memoria" / "documentos").mkdir()
    os.link(fuera / "duro.md", root / "memoria" / "documentos" / "duro.md")
    assert not any("pomelo" in r or "duro" in r for r in ws.listar_fuentes(root))
    with pytest.raises(ws.Denegado):
        ws.leer_seguro(root, "memoria/documentos/duro.md", ws.MAX_TEXTO)
    with pytest.raises(ws.Denegado):
        ws.leer_seguro(root, "memoria/notas/pomelo.md", ws.MAX_TEXTO)
    for malo in ("memoria/../fuera/duro.md", "memoria/.mem/index.sqlite", "AGENTS.md", "memoria/x.md:ads",
                 "memoria/CON.md", "memoria/notas/ok.md."):
        with pytest.raises(ws.Denegado):
            ws.leer_seguro(root, malo, ws.MAX_TEXTO)
    ej = mcp_tools.Ejecutor({"carpeta": str(root)})
    assert ej.herramienta("ask", {"q": "pomelo"}, 15)[0] == "Sin resultados."
    assert ej.herramienta("ask", {"q": "mandarina"}, 15)[0] == "Sin resultados."
    # La boveda de credenciales nunca es un proyecto.
    boveda = Path.home() / ".certeza"
    _escribir(boveda / "nube.json", '{"clave": "x"}')
    (boveda / "memoria").mkdir()
    for ruta in (str(boveda), str(boveda / "memoria"), "relativa", "\\\\servidor\\recurso"):
        with pytest.raises(ws.Denegado):
            ws.validar_raiz(ruta)


def test_barrera_de_secretos_en_fuentes_salida_y_escritura(tmp_path, motor):
    for linea in ('"api_key": "abcd1234efgh5678"', "Authorization: Bearer abcdefghijklmnopqrstuvwx12",
                  "client_secret=Zx81bQ0pL3mN7"):
        assert motor.secret_lines(linea), linea
    assert not motor.secret_lines("La clave del éxito es probar: 2026-12-09.")
    root = proyecto_principal(tmp_path)
    ej = mcp_tools.Ejecutor({"carpeta": str(root), "escritura": True})
    texto, err = ej.herramienta("decide", {"titulo": "Acceso", "decision": f"usar {SECRETO}", "motivo": "x",
                                           "clave": "s1"}, 5)
    assert err and texto.startswith("SECRET_BLOCKED") and SECRETO not in texto
    assert (root / "memoria" / "decisiones.jsonl").read_text(encoding="utf-8") == ""
    texto, _ = ej.herramienta("pulso", {}, 5)
    assert SECRETO not in texto
    _escribir(root / "memoria" / "lecciones.md", f"# Lecciones\n- token: {SECRETO}\n")
    with pytest.raises(ws.Denegado):
        ws.leer_recurso(root, "certeza://project/lecciones", motor)
    assert [r["name"] for r in ws.recursos_legibles(root, motor)] == ["estado"]


@pytest.mark.skipif(os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0),
                    reason="los permisos POSIX de carpeta no aplican en Windows ni a root")
def test_lectura_con_arbol_sin_permiso_de_escritura(tmp_path, motor):
    root = proyecto_ajeno(tmp_path)
    dirs = [root, *[p for p in root.rglob("*") if p.is_dir()]]
    for d in dirs:
        d.chmod(0o555)
    try:
        ej = mcp_tools.Ejecutor({"carpeta": str(root)})
        assert "azul cobalto" in ej.herramienta("ask", {"q": "color corporativo"}, 15)[0]
    finally:
        for d in dirs:
            d.chmod(0o755)


# ---------------------------------------------------------------------
# Frescura con reloj inyectado
# ---------------------------------------------------------------------
def test_frescura_altas_bajas_memory_md_cli_y_edicion_que_conserva_fecha(tmp_path, motor):
    root = proyecto_principal(tmp_path)
    reloj = [1000.0]
    p = ws.Proyeccion(root, "local", motor, reloj=lambda: reloj[0])

    def ask(q: str) -> dict:
        p.refrescar()
        return motor.ask_ctx(p.contexto(), q)

    gen0 = motor._generation(p.conn)
    assert ask("proveedor de transporte")["estado"] == "respuesta"
    _escribir(root / "memoria" / "notas" / "almacen.md", "---\nconfirmada: 2026-12-05\n---\nEl almacén está en Teruel.\n")
    assert "Teruel" in ask("¿Dónde está el almacén?")["pasaje"]
    assert motor._generation(p.conn) > gen0  # la cache de vectores cambia de clave
    (root / "memoria" / "notas" / "almacen.md").unlink()
    assert ask("¿Dónde está el almacén?")["estado"] != "respuesta"
    # MEMORY.md cambia la descripcion de una nota sin tocar la nota.
    _escribir(root / "memoria" / "notas" / "MEMORY.md", "- [proveedores](proveedores.md) — transportista oficial pelícano\n")
    p.refrescar()
    assert p.conn.execute("SELECT COUNT(*) FROM docs WHERE description LIKE '%pelícano%'").fetchone()[0] >= 1
    # Una decision sustituida por la CLI deja de servirse.
    vieja = motor.add_decision(root, "Horario", "Abrimos a las 8", reindex=False)
    assert "8" in ask("¿A qué hora abrimos?")["pasaje"]
    motor.add_decision(root, "Horario", "Abrimos a las 9", supersedes=vieja["id"], reindex=False)
    out = ask("¿A qué hora abrimos?")
    assert out["top"]["id"] != vieja["id"] and "9" in out["pasaje"]
    # Edicion que conserva tamano y mtime: se ve en la revision completa (30 s), no antes.
    nota = root / "memoria" / "notas" / "proveedores.md"
    st = nota.stat()
    nota.write_bytes(nota.read_bytes().replace("Ébano".encode(), "Ópalo".encode()))
    os.utime(nota, ns=(st.st_atime_ns, st.st_mtime_ns))
    assert "Ébano" in ask("proveedor de transporte")["pasaje"]
    assert not p.citas_vigentes([ask("proveedor de transporte")["top"]["id"]])  # la cita ya no casa con los bytes
    reloj[0] += ws.REVISION_COMPLETA_S
    assert "Ópalo" in ask("proveedor de transporte")["pasaje"]


def test_limite_de_indice_devuelve_error_accionable(tmp_path, motor, monkeypatch):
    monkeypatch.setattr(ws, "MAX_ARCHIVOS", 2)
    ej = mcp_tools.Ejecutor({"carpeta": str(proyecto_principal(tmp_path))})
    texto, err = ej.herramienta("ask", {"q": "transporte"}, 15)
    assert err and texto.startswith("INDEX_LIMIT")


# ---------------------------------------------------------------------
# Escritura y carreras
# ---------------------------------------------------------------------
def test_dos_clientes_misma_clave_un_solo_registro_y_errores(tmp_path, motor, monkeypatch):
    root = proyecto_principal(tmp_path)
    resultados = []

    def cliente():
        resultados.append(ws.decidir(root, motor, "Turno", "Turno de tarde", "demanda", "op-x", 5.0)["id"])

    hilos = [threading.Thread(target=cliente) for _ in range(2)]
    for h in hilos:
        h.start()
    for h in hilos:
        h.join()
    assert len(set(resultados)) == 1
    lineas = (root / "memoria" / "decisiones.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lineas) == 1 and json.loads(lineas[0])["op_key"] == "op-x"
    with pytest.raises(ws.Denegado) as exc:
        ws.decidir(root, motor, "Turno", "Turno de mañana", "demanda", "op-x", 5.0)
    assert exc.value.code == "KEY_CONFLICT"
    # La CLI tiene el candado: el plazo de la herramienta manda.
    with motor.lock_for(root, "datos"):
        with pytest.raises(ws.Denegado) as exc:
            ws.decidir(root, motor, "Otra", "Otra cosa", "x", "op-y", 0.05)
    assert exc.value.code == "BUSY"
    # Falla el indice derivado despues del commit: se devuelve el id y el reintento no duplica.
    monkeypatch.setattr(motor, "write_decisions_index", lambda *a, **k: (_ for _ in ()).throw(OSError("disco")))
    rec = ws.decidir(root, motor, "Sede", "Sede en Huesca", "x", "op-z", 5.0)
    assert rec["indice_pendiente"]
    assert ws.decidir(root, motor, "Sede", "Sede en Huesca", "x", "op-z", 5.0)["id"] == rec["id"]
    assert len((root / "memoria" / "decisiones.jsonl").read_text(encoding="utf-8").splitlines()) == 2
    # Un registro corrupto bloquea la escritura idempotente.
    with open(root / "memoria" / "decisiones.jsonl", "a", encoding="utf-8") as fh:
        fh.write("{roto\n")
    with pytest.raises(ws.Denegado) as exc:
        ws.decidir(root, motor, "Nueva", "Algo", "x", "op-w", 5.0)
    assert exc.value.code == "DATA_INVALID"


def test_premisa_registrada_exige_pregunta_exacta_y_sin_conflicto(tmp_path, motor):
    root = proyecto_principal(tmp_path)
    p = ws.Proyeccion(root, "local", motor)
    p.refrescar()
    ctx = p.contexto()
    assert motor.premisa_registrada(ctx, "cuando se mudo la oficina a bilbao")["correccion"].endswith("Zaragoza.")
    for q in ("¿Cuándo se mudó la oficina a Bilbao en 2024?", "¿Cuándo no se mudó la oficina a Bilbao?", "Bilbao"):
        assert motor.premisa_registrada(ctx, q) is None
    _escribir(root / "memoria" / "notas" / "otra.md", "## Oficina\n- Premisa falsa: ¿Cuándo se mudó la oficina a Bilbao?\n"
              "- Corrección: Se mudó a Vitoria.\n")
    p.refrescar()
    assert motor.premisa_registrada(p.contexto(), "¿Cuándo se mudó la oficina a Bilbao?") is None


# ---------------------------------------------------------------------
# Configuracion de clientes
# ---------------------------------------------------------------------
@pytest.mark.parametrize("cliente", mcp_config.CLIENTES)
def test_mcp_config_cinco_clientes_solo_json(cliente, tmp_path, capsysbinary):
    root = proyecto_principal(tmp_path)
    assert mcp_config.main(["--client", cliente, "--carpeta", str(root)]) == 0
    out, err = capsysbinary.readouterr()
    cfg = json.loads(out.decode("utf-8"))
    srv = cfg["context_servers" if cliente == "zed" else "mcpServers"]["certeza"]
    assert isinstance(srv["command"], str) and os.path.isabs(srv["command"]) and os.path.isfile(srv["command"])
    assert srv["args"][:3] == ["-I", "-S", "-B"] and srv["args"][3] == str(RAIZ / "certeza.py")
    assert srv["args"][4:] == ["mcp", "--carpeta", str(root), "--read-only"]
    assert ("type" in srv) == (cliente in ("cursor", "claude-code"))
    assert err.strip()


def test_mcp_config_real_rutas_unicode_y_errores(tmp_path, capsysbinary):
    root = proyecto_principal(tmp_path)
    r = subprocess.run([sys.executable, "-I", "-S", str(RAIZ / "certeza.py"), "mcp-config", "--client", "zed", "--carpeta", str(root),
                        "--write", "--lectura", f"otro={proyecto_ajeno(tmp_path)}", "--idle-models", "60"],
                       capture_output=True, timeout=30)
    assert r.returncode == 0
    srv = json.loads(r.stdout.decode("utf-8"))["context_servers"]["certeza"]
    assert "--write" in srv["args"] and srv["args"][-2:] == ["--idle-models", "60"] and "Ñandú" in srv["args"][6]
    vacio = tmp_path / "vacio"
    vacio.mkdir()
    capsysbinary.readouterr()
    assert mcp_config.main(["--client", "cursor", "--carpeta", str(vacio)]) == 2
    assert capsysbinary.readouterr().out == b""


@pytest.mark.skipif(os.name == "nt", reason="enlace de interprete de venv: Unix")
def test_mcp_config_conserva_el_enlace_del_interprete(tmp_path):
    enlace = tmp_path / "bin" / "python"
    enlace.parent.mkdir()
    os.symlink(sys.executable, enlace)
    root = proyecto_principal(tmp_path)
    r = subprocess.run([str(enlace), str(RAIZ / "certeza.py"), "mcp-config", "--client", "claude-desktop",
                        "--carpeta", str(root)], capture_output=True, timeout=30)
    assert json.loads(r.stdout)["mcpServers"]["certeza"]["command"] == str(enlace)


def test_hijo_libera_proyecciones_ociosas_y_avisa_del_ttl_efectivo(tmp_path, motor, monkeypatch):
    ej = mcp_tools.Ejecutor({"carpeta": str(proyecto_principal(tmp_path))})
    assert "Ébano" in ej.herramienta("ask", {"q": "proveedor de transporte"}, 15)[0]
    ej.liberar()
    assert ej.proyecciones == {} and not motor._VEC_CACHE
    assert "Ébano" in ej.herramienta("ask", {"q": "proveedor de transporte"}, 15)[0]
    ej.ttl_pedido = "60"
    monkeypatch.setitem(motor._SEM_CACHE, ("sem", "prueba"), {"remote": True, "worker": {"idle_s": 300.0}})
    ej._avisar_ttl()
    ej._avisar_ttl()
    assert ej.diag == ["trabajador semantico ya activo: TTL efectivo 300 s"]


def test_regresiones_de_la_revision_de_seguridad(tmp_path, motor, monkeypatch):
    # Sustituto suelto: JSON valido pero no Unicode; se rechaza como trama ilegible en vez de tumbar el proceso.
    with pytest.raises(mcp_server.TramaInvalida):
        mcp_server.cargar_json(b'{"jsonrpc":"2.0","id":"\\ud800","method":"ping"}')
    assert mcp_server.cargar_json(b'{"t":"\\ud83d\\ude80"}')["t"] == "🚀"  # par completo: valido
    # .mem-config.json de corchetes: sin RecursionError; se marca corrupto (pulso lo trata como privado).
    root = proyecto_ajeno(tmp_path)
    _escribir(root / "memoria" / ".mem-config.json", "[" * 60000)
    assert ws.leer_config(root) == {"_corrupto": True}
    # Arbol de carpetas sin fin bajo documentos/: limite accionable.
    monkeypatch.setattr(ws, "MAX_CARPETAS", 2)
    for i in range(3):
        (root / "memoria" / "documentos" / f"c{i}").mkdir(parents=True)
    with pytest.raises(ws.Denegado) as exc:
        ws.listar_fuentes(root)
    assert exc.value.code == "INDEX_LIMIT"
    # .docx: cuenta lo que de verdad se descomprime, no lo que dice la cabecera.
    import io
    import zipfile

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("word/document.xml", "<w:document>" + "a" * 5000 + "</w:document>")
    monkeypatch.setattr(motor, "DOCX_MAX_XML", 1000)
    secciones, aviso = motor._extract_doc_sections(Path("x.docx"), buf.getvalue())
    assert secciones == [] and aviso.startswith("DOCX omitido")
    # Estado de trabajador huerfano (pid muerto): no se manda el token a ese puerto.
    muerto = subprocess.Popen([sys.executable, "-I", "-S", "-c", "pass"])
    muerto.wait()
    estado = tmp_path / "w.json"
    estado.write_text(json.dumps({"host": "127.0.0.1", "port": 9, "token": "t", "pid": muerto.pid,
                                  "models_dir": str(motor.MODELS_DIR.resolve(strict=False)),
                                  "protocolo": motor.WORKER_PROTOCOLO}), encoding="utf-8")
    monkeypatch.setenv("MEM_WORKER_STATE", str(estado))
    assert motor._worker_read_state() is None
    estado.write_text(estado.read_text(encoding="utf-8").replace(str(muerto.pid), str(os.getpid())), encoding="utf-8")
    assert motor._worker_read_state()["pid"] == os.getpid()


def test_hijo_que_no_acepta_peticiones_se_mata_y_no_queda_huerfano():
    muertes = []

    class Tuberia:
        def write(self, _):
            raise OSError("tuberia rota")

    class Proceso:
        stdin = Tuberia()

        def kill(self):
            muertes.append(True)

    hijo = mcp_server.Hijo.__new__(mcp_server.Hijo)
    hijo.p, hijo._escritura, hijo.cond, hijo.muerto = Proceso(), threading.Lock(), threading.Condition(), False
    assert hijo.enviar({"rid": 1}) is False
    assert muertes == [True] and hijo.muerto is True


@pytest.mark.skipif(os.name != "nt", reason="la ruta final por handle es la defensa de Windows")
def test_union_cambiada_y_restaurada_durante_la_lectura_se_rechaza(tmp_path, monkeypatch):
    root = proyecto_ajeno(tmp_path)
    _escribir(root / "memoria" / "notas" / "x.md", "dato")
    assert ws.leer_seguro(root, "memoria/notas/x.md", 4096)[0] == b"dato"  # ruta final real: dentro
    # Simula la carrera: el handle abierto apunta fuera aunque antes y despues todo parezca igual.
    monkeypatch.setattr(ws, "_ruta_final", lambda fd: str(tmp_path / "fuera" / "x.md"))
    with pytest.raises(ws.Denegado) as exc:
        ws.leer_seguro(root, "memoria/notas/x.md", 4096)
    assert exc.value.code == "UNSAFE_PATH"


def test_escrituras_mcp_entran_en_cuarentena_con_procedencia_y_cliente_saneado(tmp_path, motor):
    """F24 (parte MCP): lo que escribe un agente por MCP lleva canal `mcp`, el clientInfo saneado como agente y entra
    en cuarentena; ni la procedencia ni la confianza cambian la idempotencia de la clave."""
    root = proyecto_principal(tmp_path)
    ej = mcp_tools.Ejecutor({"carpeta": str(root), "escritura": True})
    sucio = "Agente\x07 \u202emalo\n\tde\x00 prueba" + "x" * 300
    args = {"titulo": "Banco", "decision": "Usar el banco Pinar", "motivo": "menos comisiones", "clave": "op-1"}
    texto, err = ej.herramienta("decide", args, 5.0, sucio)
    assert not err and texto.startswith("Guardada [dec-") and texto.endswith("en cuarentena.")
    rec = json.loads((root / "memoria" / "decisiones.jsonl").read_text(encoding="utf-8").splitlines()[0])
    assert rec["confianza"] == "cuarentena"
    agente = rec["procedencia"]["agente"]
    assert rec["procedencia"]["canal"] == "mcp" and agente.startswith("Agente malo de prueba")
    assert len(agente) <= 64 and not any(ord(c) < 32 or c == "\u202e" for c in agente)
    # Otro cliente reintenta con la misma clave: el mismo registro, sin duplicar.
    assert ej.herramienta("decide", args, 5.0, "otro/2")[0].startswith(texto.split("]")[0])
    assert len((root / "memoria" / "decisiones.jsonl").read_text(encoding="utf-8").splitlines()) == 1
    # Un clientInfo con pinta de clave se omite; la decision se guarda igual.
    rec = ws.decidir(root, motor, "Sede", "Sede en Huesca", "x", "op-2", 5.0, agente=SECRETO)
    assert rec["confianza"] == "cuarentena" and rec["procedencia"] == {"autor": "", "agente": "", "modelo": "",
                                                                         "canal": "mcp"}
    assert SECRETO not in (root / "memoria" / "decisiones.jsonl").read_text(encoding="utf-8")


# ---------------------------------------------------------------------
# F18 + F42: ask con a_fecha
# ---------------------------------------------------------------------
def _git(root: Path, *args: str, fecha: str = "2026-01-01") -> None:
    env = dict(os.environ, GIT_AUTHOR_NAME="prueba", GIT_AUTHOR_EMAIL="prueba@example.invalid",
               GIT_COMMITTER_NAME="prueba", GIT_COMMITTER_EMAIL="prueba@example.invalid",
               GIT_AUTHOR_DATE=f"{fecha}T12:00:00+00:00", GIT_COMMITTER_DATE=f"{fecha}T12:00:00+00:00")
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True, env=env, timeout=30)


def test_mcp_ask_a_fecha_decisiones_y_nota_sin_git(tmp_path, motor):
    root = proyecto_principal(tmp_path)
    a = motor.add_decision(root, "Banco", "Usar el banco Pinar", fecha="2026-01-10", reindex=False)
    b = motor.add_decision(root, "Banco", "Usar el banco Roble", supersedes=a["id"], fecha="2026-05-01", reindex=False)
    ej = mcp_tools.Ejecutor({"carpeta": str(root)})
    hoy, err = ej.herramienta("ask", {"q": "que banco usamos"}, 15)
    assert not err and "Roble" in hoy and "[A FECHA" not in hoy
    # Sin a_fecha, el texto de siempre: el de formatear_ask sobre ask_ctx.
    ctx = ej.proyeccion("local").contexto()
    assert hoy == mcp_tools.formatear_ask(motor.ask_ctx(ctx, "que banco usamos"))[1]
    antes, err = ej.herramienta("ask", {"q": "que banco usamos", "a_fecha": "2026-02-01"}, 15)
    assert not err and antes.startswith("[A FECHA 2026-02-01] ") and f"[{a['id']}]" in antes
    assert "Usar el banco Pinar" in antes and f"sustituida el 2026-05-01 por {b['id']}" in antes
    assert "Roble" in ej.herramienta("ask", {"q": "que banco usamos", "a_fecha": "2026-05-01"}, 15)[0]
    nada = ej.herramienta("ask", {"q": "que banco usamos", "a_fecha": "2025-12-31"}, 15)[0]
    assert nada.startswith("[A FECHA 2025-12-31] No consta:") and "aún no existía" in nada
    # Nota sin Git: no consta, y nunca el texto de hoy.
    nota, err = ej.herramienta("ask", {"q": "proveedor de transporte", "a_fecha": "2026-02-01"}, 15)
    assert not err and "No consta" in nota and "Ébano" not in nota and "historial de Git" in nota
    assert hoy == ej.herramienta("ask", {"q": "que banco usamos"}, 15)[0]


def test_mcp_ask_a_fecha_nota_con_historial_git(tmp_path, motor):
    root = proyecto_principal(tmp_path)
    nota = root / "memoria" / "notas" / "proveedores.md"
    _git(root, "init", "-q")
    for fecha, nombre in (("2026-02-01", "Logística Ámbar"), ("2026-09-01", "Logística Ébano 🚚")):
        _escribir(nota, f"---\nconfirmada: {fecha}\nfuente: prueba\n---\n## Transporte\n"
                        f"El proveedor de transporte es {nombre} desde {fecha[:7]}.\n")
        _git(root, "add", "-A", fecha=fecha)
        _git(root, "commit", "-q", "-m", "proveedores", fecha=fecha)
    ej = mcp_tools.Ejecutor({"carpeta": str(root)})
    viejo, err = ej.herramienta("ask", {"q": "proveedor de transporte", "a_fecha": "2026-03-01"}, 15)
    assert not err and "Ámbar" in viejo and "Ébano" not in viejo and "del 2026-02-01" in viejo
    nuevo, err = ej.herramienta("ask", {"q": "proveedor de transporte", "a_fecha": "2026-10-01"}, 15)
    assert not err and "Ébano" in nuevo and nuevo.startswith("[A FECHA 2026-10-01] ")
    nada = ej.herramienta("ask", {"q": "proveedor de transporte", "a_fecha": "2026-01-31"}, 15)[0]
    assert "No consta" in nada and "Ámbar" not in nada and "Ébano" not in nada


@pytest.mark.parametrize("malo", ["2026-02-30", "2026-1-1", "--output=x", "2026-01-01 --all", "２０２６-01-01",
                                  "HEAD~1", "", 20260101, None])
def test_mcp_a_fecha_invalida_se_rechaza_antes_de_git(tmp_path, motor, monkeypatch, malo):
    esquema = mcp_tools.HERRAMIENTAS["ask"][1]
    assert mcp_tools.validar(esquema, {"q": "x", "a_fecha": "2026-02-01"}) is None
    assert mcp_tools.validar(esquema, {"q": "x", "a_fecha": malo})
    if not isinstance(malo, str) or not malo:
        return
    ej = mcp_tools.Ejecutor({"carpeta": str(proyecto_principal(tmp_path))})
    llamadas = []
    monkeypatch.setattr(ej.motor, "_temporal_git", lambda *a: llamadas.append(a))
    assert ej.herramienta("ask", {"q": "proveedor de transporte", "a_fecha": malo}, 15) == (
        mcp_tools.texto_error("INVALID_ARGUMENT"), True)
    assert llamadas == []
