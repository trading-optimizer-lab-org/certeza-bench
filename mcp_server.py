"""Servidor MCP por stdio de certeza: transporte JSON-RPC 2.0 con solo la biblioteca estandar.

Lo arranca `python -I -S -B certeza.py mcp ...`. Este proceso solo interpreta mensajes; las operaciones de datos
van a un hijo privado (mcp_tools.main_hijo) con stdout a DEVNULL, IPC propio y plazo, que se puede terminar si se
bloquea sin que el transporte deje de atender cancelaciones. `initialize`, `server/discover` y `tools/list`
nunca arrancan el hijo ni el motor.

Perfiles: clasico (2024-11-05, 2025-03-26 con lotes, 2025-06-18, 2025-11-25) con saludo `initialize`, y moderno
(2026-07-28) con version y capacidades del cliente en el `_meta` de cada peticion y `server/discover`.
"""
from __future__ import annotations

import argparse
import json
import os
import queue
import subprocess
import sys
import threading
import time
import urllib.parse
from pathlib import Path

RAIZ = Path(__file__).resolve().parent
if str(RAIZ) not in sys.path:
    sys.path.insert(0, str(RAIZ))

import mcp_accesos  # noqa: E402
import mcp_tools  # noqa: E402  (biblioteca estandar pura en su parte de catalogo)
import mcp_workspace  # noqa: E402

VERSION_MODERNA = "2026-07-28"
VERSIONES_CLASICAS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
SOPORTADAS = [VERSION_MODERNA, *VERSIONES_CLASICAS]
CLASICA_POR_DEFECTO = "2025-11-25"
META_VERSION = "io.modelcontextprotocol/protocolVersion"
META_CAPS = "io.modelcontextprotocol/clientCapabilities"
META_SERVER = "io.modelcontextprotocol/serverInfo"
META_CLIENTE = "io.modelcontextprotocol/clientInfo"
SERVER_INFO = {"name": "certeza", "version": mcp_tools.VERSION}
CAPACIDADES = {"tools": {}, "resources": {}}
MAX_TRAMA = 64 * 1024
MAX_PROFUNDIDAD = 16
MAX_LOTE = 16
MAX_COLA = 8
MAX_ENTRADA = 64  # tramas leidas y aun no procesadas: si el cliente no lee, el lector espera
MAX_IPC = 1024 * 1024
GRACIA_S = 1.0
PLAZOS = {"ask": 15.0, "expand": 2.0, "decide": 5.0, "pulso": 5.0, "ask_todos": 20.0}
PLAZO_RECURSOS = 2.0
CACHEABLES = {"server/discover", "tools/list", "resources/list", "resources/read", "resources/templates/list"}
RECURSOS = ("certeza://project/estado", "certeza://project/lecciones")


def log(codigo: str) -> None:
    """Diagnostico por stderr: solo codigos, nunca texto de consultas ni de archivos."""
    try:
        sys.stderr.write(f"certeza-mcp: {codigo}\n")
        sys.stderr.flush()
    except (OSError, ValueError, AttributeError):
        pass


# ---------------------------------------------------------------------
# Blindaje de stdout
# ---------------------------------------------------------------------
def blindar_stdout() -> int:
    """Reserva el stdout original en un descriptor privado no heredable para el protocolo y manda el fd 1 (y el
    handle estandar de Windows) al dispositivo nulo: prints, warnings y escrituras nativas no llegan al cliente."""
    try:
        if sys.stdout is not None:
            sys.stdout.flush()
    except (OSError, ValueError):
        pass
    proto = os.dup(1)
    os.set_inheritable(proto, False)
    nulo = os.open(os.devnull, os.O_WRONLY)
    os.dup2(nulo, 1)
    os.close(nulo)
    if os.name == "nt":
        import ctypes
        import msvcrt

        msvcrt.setmode(proto, os.O_BINARY)
        msvcrt.setmode(0, os.O_BINARY)
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.SetStdHandle.argtypes = [ctypes.c_uint32, ctypes.c_void_p]
        k32.SetStdHandle.restype = ctypes.c_int
        k32.SetStdHandle(ctypes.c_uint32(-11 & 0xFFFFFFFF).value, msvcrt.get_osfhandle(1))  # STD_OUTPUT_HANDLE
    return proto


# ---------------------------------------------------------------------
# JSON estricto
# ---------------------------------------------------------------------
class TramaInvalida(ValueError):
    pass


def _sin_duplicados(pares):
    d = {}
    for k, v in pares:
        if k in d:
            raise TramaInvalida("clave duplicada")
        d[k] = v
    return d


def _sin_constantes(_c):
    raise TramaInvalida("constante no finita")


def _profundidad(obj) -> int:
    pila, maxima = [(obj, 1)], 0
    while pila:
        o, d = pila.pop()
        maxima = max(maxima, d)
        if maxima > MAX_PROFUNDIDAD:
            return maxima
        if isinstance(o, dict):
            pila.extend((v, d + 1) for v in o.values())
        elif isinstance(o, list):
            pila.extend((v, d + 1) for v in o)
    return maxima


def cargar_json(linea: bytes):
    """Decodificacion UTF-8 estricta y JSON sin claves duplicadas, NaN/Infinity, profundidad excesiva ni
    sustitutos sueltos (un escape de medio par es JSON valido pero no Unicode: no se podria reenviar)."""
    try:
        texto = linea.decode("utf-8")
        obj = json.loads(texto, object_pairs_hook=_sin_duplicados, parse_constant=_sin_constantes)
        json.dumps(obj, ensure_ascii=False).encode("utf-8")
    except (UnicodeDecodeError, UnicodeEncodeError, ValueError, RecursionError):
        raise TramaInvalida("json") from None
    return obj


def dumps(obj) -> bytes:
    return (json.dumps(obj, ensure_ascii=False, allow_nan=False, separators=(",", ":")) + "\n").encode("utf-8")


def id_valido(rid) -> bool:
    return isinstance(rid, str) or (isinstance(rid, int) and not isinstance(rid, bool))


def clave_id(rid) -> tuple:
    return (type(rid).__name__, rid)  # 1 y "1" son peticiones distintas


def error(rid, code: int, mensaje: str, data=None) -> dict:
    e = {"code": code, "message": mensaje}
    if data is not None:
        e["data"] = data
    return {"jsonrpc": "2.0", "id": rid, "error": e}


def resultado(rid, res: dict) -> dict:
    return {"jsonrpc": "2.0", "id": rid, "result": res}


def uri_a_ruta(uri: str) -> str | None:
    p = urllib.parse.urlparse(uri)
    if p.scheme != "file" or p.netloc not in ("", "localhost"):
        return None
    ruta = urllib.parse.unquote(p.path)
    if os.name == "nt" and len(ruta) >= 3 and ruta[0] == "/" and ruta[2] == ":":
        ruta = ruta[1:]
    return ruta


# ---------------------------------------------------------------------
# Hijo ejecutor
# ---------------------------------------------------------------------
class Hijo:
    """Proceso privado que ejecuta las operaciones. Peticiones por su stdin, respuestas por un pipe heredado."""

    def __init__(self, cfg: dict, env: dict):
        r, w = os.pipe()
        kw: dict = {}
        if os.name == "nt":
            import msvcrt

            h = msvcrt.get_osfhandle(w)
            os.set_handle_inheritable(h, True)
            si = subprocess.STARTUPINFO()
            si.lpAttributeList = {"handle_list": [h]}  # solo hereda este handle (y los tres estandar)
            kw.update(startupinfo=si, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            canal = str(h)
        else:
            kw["pass_fds"] = (w,)
            canal = str(w)
        cmd = [sys.executable, "-I", "-B", str(RAIZ / "mcp_tools.py"),
               "--config", json.dumps(cfg, ensure_ascii=False), "--canal", canal]
        try:
            self.p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                      stderr=subprocess.DEVNULL, close_fds=True, env=env, **kw)
        finally:
            os.close(w)
        self.cond = threading.Condition()
        self.respuestas: dict[int, dict] = {}
        self.muerto = False
        self._escritura = threading.Lock()
        self._lector = os.fdopen(r, "rb")
        threading.Thread(target=self._leer, daemon=True).start()

    def _leer(self) -> None:
        try:
            while True:
                linea = self._lector.readline(MAX_IPC + 1)
                if not linea:
                    break
                if len(linea) > MAX_IPC or not linea.endswith(b"\n"):
                    break
                try:
                    msg = json.loads(linea)
                except ValueError:
                    continue
                for d in msg.get("diag") or []:
                    log(str(d)[:80])
                with self.cond:
                    self.respuestas[msg.get("rid")] = msg
                    self.cond.notify_all()
        except (OSError, ValueError):
            pass
        with self.cond:
            self.muerto = True
            self.cond.notify_all()

    def enviar(self, msg: dict) -> bool:
        try:
            with self._escritura:
                self.p.stdin.write(dumps(msg))
                self.p.stdin.flush()
            return True
        except (OSError, ValueError):
            try:
                self.p.kill()  # nunca queda un hijo vivo y sin dueño
            except OSError:
                pass
            with self.cond:
                self.muerto = True
                self.cond.notify_all()
            return False

    def esperar(self, rid: int, limite) -> dict | None:
        with self.cond:
            while True:
                if rid in self.respuestas:
                    return self.respuestas.pop(rid)
                if self.muerto:
                    return None
                restante = limite() - time.monotonic()
                if restante <= 0:
                    return None
                self.cond.wait(restante)

    def despertar(self) -> None:
        with self.cond:
            self.cond.notify_all()

    def terminar(self, espera: float = 2.0) -> int | None:
        try:
            self.p.stdin.close()
        except (OSError, ValueError):
            pass
        try:
            return self.p.wait(espera)
        except subprocess.TimeoutExpired:
            self.p.kill()
            return self.p.wait(5)


class Trabajo:
    def __init__(self, rid, op: dict, plazo: float, responder, formatear):
        self.rid = rid
        self.clave = clave_id(rid)
        self.op = op
        self.plazo = plazo
        self.responder = responder
        self.formatear = formatear
        self.cancelado = False
        self.t_cancel = 0.0
        self.inicio = 0.0
        self.ipc = None


class Lote:
    """Recoge las respuestas de un lote (2025-03-26) y las envia juntas; sin respuestas, cero bytes."""

    def __init__(self, servidor: "Servidor", n: int):
        self.servidor = servidor
        self.faltan = n
        self.salida: list = []
        self.lock = threading.Lock()

    def responder(self, resp) -> None:
        with self.lock:
            if resp is not None:
                self.salida.append(resp)
            self.faltan -= 1
            listo = self.faltan == 0
        if listo and self.salida:
            self.servidor.enviar(self.salida)


# ---------------------------------------------------------------------
# Servidor
# ---------------------------------------------------------------------
class Servidor:
    def __init__(self, args, proto_fd: int):
        ws = self.ws = mcp_workspace
        self.proto = proto_fd
        self.escritura = bool(args.write)
        self.idle = args.idle_models
        self.lectura: dict[str, str] = {}
        self.lectura_invalidas: list[str] = []
        for alias, ruta in args.lectura:
            try:
                self.lectura[alias] = str(ws.validar_raiz(ruta))
            except ws.Denegado as exc:
                log(f"lectura {alias}: {exc.code}")
                self.lectura_invalidas.append(alias)
        self.federada = bool(args.lectura)
        self.carpeta, self.carpeta_error = None, "ROOT_REQUIRED"
        if args.carpeta:
            self._fijar_carpeta(args.carpeta)
        self.permitidas = []
        for ruta in args.permitir_raiz:
            try:
                self.permitidas.append(ws.validar_raiz(ruta))
            except ws.Denegado as exc:
                log(f"permitir-raiz: {exc.code}")
        self.estado = "nuevo"
        self.version: str | None = None
        self.caps_cliente: dict = {}
        self.cliente = ""  # clientInfo del saludo clasico, saneado: lo declara el cliente y no es fiable
        self._escribir = threading.Lock()
        self._lock = threading.Lock()
        self.cola: queue.Queue = queue.Queue()
        self.en_cola = 0
        self.trabajos: dict[tuple, Trabajo] = {}
        self.actual: Trabajo | None = None
        self.hijo: Hijo | None = None
        self.n_ipc = 0
        self.n_roots = 0
        self.roots_pendiente: str | None = None

    def _fijar_carpeta(self, ruta: str | None) -> None:
        if ruta is None:
            self.carpeta, self.carpeta_error = None, "ROOT_REQUIRED"
            return
        try:
            self.carpeta, self.carpeta_error = str(self.ws.validar_raiz(ruta)), ""
        except self.ws.Denegado as exc:
            log(f"carpeta: {exc.code}")
            self.carpeta, self.carpeta_error = None, exc.code

    # -- salida -----------------------------------------------------------
    def enviar(self, obj) -> None:
        data = dumps(obj)
        try:
            with self._escribir:
                vista = memoryview(data)
                while vista:
                    n = os.write(self.proto, vista)  # un unico escritor completa cada trama
                    vista = vista[n:]
        except OSError:
            self._salir_ya()

    def _salir_ya(self) -> None:
        h = self.hijo
        if h is not None:
            try:
                h.p.kill()
            except OSError:
                pass
        os._exit(0)

    # -- entrada ----------------------------------------------------------
    def leer_stdin(self, entrada: queue.Queue) -> None:
        buf = bytearray()
        descartando = False
        while True:
            try:
                b = os.read(0, 65536)
            except OSError:
                b = b""
            if not b:
                entrada.put(None)  # EOF: una trama parcial sin salto de linea nunca se ejecuta
                return
            buf += b
            while True:
                i = buf.find(b"\n")
                if i < 0:
                    if len(buf) > MAX_TRAMA:
                        buf.clear()
                        if not descartando:
                            descartando = True
                            entrada.put(b"")
                    break
                linea = bytes(buf[:i])
                del buf[:i + 1]
                if descartando:
                    descartando = False
                    continue
                if linea.endswith(b"\r"):
                    linea = linea[:-1]
                entrada.put(b"" if len(linea) > MAX_TRAMA else linea)

    def procesar(self, linea: bytes) -> None:
        if linea == b"":
            self.enviar(error(None, -32600, "Mensaje demasiado grande"))
            return
        if not linea.strip():
            return
        try:
            obj = cargar_json(linea)
        except TramaInvalida:
            self.enviar(error(None, -32700, "Parse error"))
            return
        if _profundidad(obj) > MAX_PROFUNDIDAD:
            self.enviar(error(None, -32600, "Mensaje demasiado anidado"))
            return
        if isinstance(obj, list):
            self.procesar_lote(obj)
            return
        self.manejar(obj, self.enviar_o_nada)

    def enviar_o_nada(self, resp) -> None:
        if resp is not None:
            self.enviar(resp)

    def procesar_lote(self, elementos: list) -> None:
        if self.version != "2025-03-26" or self.estado == "nuevo":
            self.enviar(error(None, -32600, "Lotes no admitidos en esta version del protocolo"))
            return
        if not elementos or len(elementos) > MAX_LOTE:
            self.enviar(error(None, -32600, "Lote vacio o demasiado grande"))
            return
        lote = Lote(self, len(elementos))
        for el in elementos:
            if isinstance(el, dict) and el.get("method") == "initialize":
                rid = el.get("id")
                lote.responder(error(rid if id_valido(rid) else None, -32600, "initialize debe llegar solo")
                               if "id" in el else None)
                continue
            self.manejar(el, lote.responder)

    def manejar(self, obj, responder) -> None:
        if not isinstance(obj, dict) or obj.get("jsonrpc") != "2.0":
            responder(error(None, -32600, "Invalid Request"))
            return
        if "method" not in obj:
            if "id" in obj and ("result" in obj or "error" in obj):
                self.respuesta_del_cliente(obj)
                responder(None)
            else:
                responder(error(None, -32600, "Invalid Request"))
            return
        metodo = obj["method"]
        es_notif = "id" not in obj
        rid = obj.get("id")
        if not es_notif and not id_valido(rid):
            responder(error(None, -32600, "id invalido"))
            return
        if not isinstance(metodo, str):
            responder(None if es_notif else error(rid, -32600, "Invalid Request"))
            return
        params = obj.get("params", {})
        if not isinstance(params, dict):
            responder(None if es_notif else error(rid, -32602, "params debe ser un objeto"))
            return
        if es_notif:
            self.notificacion(metodo, params)
            responder(None)
            return
        meta = params.get("_meta")
        if (isinstance(meta, dict) and META_VERSION in meta) or metodo == "server/discover":
            self.peticion_moderna(rid, metodo, params, meta if isinstance(meta, dict) else {}, responder)
        else:
            self.peticion_clasica(rid, metodo, params, responder)

    # -- notificaciones ---------------------------------------------------
    def notificacion(self, metodo: str, params: dict) -> None:
        if metodo == "notifications/initialized":
            if self.estado == "iniciando":
                self.estado = "listo"
                self._pedir_roots()
        elif metodo == "notifications/cancelled":
            rid = params.get("requestId")
            if id_valido(rid):
                self.cancelar(clave_id(rid))
        elif metodo == "notifications/roots/list_changed":
            if self.permitidas and self.version:
                self._cambiar_carpeta(None)  # se suspende hasta revalidar
                self._pedir_roots()

    def cancelar(self, clave: tuple) -> None:
        with self._lock:
            t = self.trabajos.get(clave)
            if t is None or t.cancelado:
                return  # desconocida o ya terminada: se ignora
            t.cancelado = True
            t.t_cancel = time.monotonic()
            hijo, ipc = self.hijo, t.ipc
        if hijo is not None and ipc is not None:
            hijo.enviar({"op": "cancel", "rid": ipc})
            hijo.despertar()

    # -- roots (clasico, opcional) ----------------------------------------
    def _pedir_roots(self) -> None:
        if not self.permitidas or self.carpeta or not isinstance(self.caps_cliente.get("roots"), dict):
            return
        self.n_roots += 1
        self.roots_pendiente = f"certeza-roots-{self.n_roots}"
        self.enviar({"jsonrpc": "2.0", "id": self.roots_pendiente, "method": "roots/list"})

    def respuesta_del_cliente(self, obj: dict) -> None:
        if obj.get("id") != self.roots_pendiente or self.roots_pendiente is None:
            return
        self.roots_pendiente = None
        roots = (obj.get("result") or {}).get("roots") if isinstance(obj.get("result"), dict) else None
        elegidas = set()
        for r in roots if isinstance(roots, list) else []:
            ruta = uri_a_ruta(r.get("uri", "")) if isinstance(r, dict) and isinstance(r.get("uri"), str) else None
            if ruta:
                for p in self.permitidas:
                    if os.path.normcase(os.path.abspath(ruta)) == os.path.normcase(str(p)):
                        elegidas.add(str(p))
        self._cambiar_carpeta(next(iter(elegidas)) if len(elegidas) == 1 else None)
        if len(elegidas) > 1:
            log("roots: varias coincidencias; se exige una sola")

    def _cambiar_carpeta(self, ruta: str | None) -> None:
        self._fijar_carpeta(ruta)
        with self._lock:
            hijo, self.hijo = self.hijo, None
        if hijo is not None:
            hijo.terminar(0.5)

    # -- peticiones -------------------------------------------------------
    def peticion_clasica(self, rid, metodo: str, params: dict, responder) -> None:
        if metodo == "initialize":
            if self.estado != "nuevo":
                responder(error(rid, -32600, "Ya inicializado"))
                return
            pv = params.get("protocolVersion")
            if not isinstance(pv, str):
                responder(error(rid, -32602, "Falta protocolVersion"))
                return
            self.version = pv if pv in VERSIONES_CLASICAS else CLASICA_POR_DEFECTO
            caps = params.get("capabilities")
            self.caps_cliente = caps if isinstance(caps, dict) else {}
            self.cliente = mcp_accesos.sanear_cliente(params.get("clientInfo"))
            self.estado = "iniciando"
            responder(resultado(rid, {"protocolVersion": self.version, "capabilities": CAPACIDADES,
                                      "serverInfo": SERVER_INFO}))
            return
        if metodo == "ping":
            responder(resultado(rid, {}))
            return
        if self.estado != "listo":
            responder(error(rid, -32600, "Servidor no inicializado: envia initialize y notifications/initialized"))
            return
        anotaciones = self.version != "2024-11-05"
        self.operacion(rid, metodo, params, responder, moderna=False, anotaciones=anotaciones, cliente=self.cliente)

    def peticion_moderna(self, rid, metodo: str, params: dict, meta: dict, responder) -> None:
        v = meta.get(META_VERSION)
        if not isinstance(v, str):
            responder(error(rid, -32602, f"Falta _meta['{META_VERSION}']"))
            return
        if v != VERSION_MODERNA:
            responder(error(rid, -32022, "Unsupported protocol version", {"supported": SOPORTADAS, "requested": v}))
            return
        if not isinstance(meta.get(META_CAPS), dict):
            responder(error(rid, -32602, f"Falta _meta['{META_CAPS}']"))
            return
        if metodo == "server/discover":
            responder(self._moderno(rid, metodo, {"supportedVersions": SOPORTADAS, "capabilities": CAPACIDADES}))
            return
        self.operacion(rid, metodo, params, responder, moderna=True, anotaciones=True,
                       cliente=mcp_accesos.sanear_cliente(meta.get(META_CLIENTE)))

    def _moderno(self, rid, metodo: str, res: dict) -> dict:
        res = dict(res, resultType="complete")
        res["_meta"] = {META_SERVER: SERVER_INFO}
        if metodo in CACHEABLES:
            res.update(ttlMs=0, cacheScope="private")
        return resultado(rid, res)

    def _con_registro(self, herramienta: str, args, cliente: str, responder):
        """Envuelve `responder` para anotar la llamada en memoria/.mem/accesos.jsonl del proyecto principal (F31):
        herramienta, cliente autodeclarado, resultado y huella de los argumentos; nunca su texto ni la respuesta."""
        carpeta, inicio = self.carpeta, time.monotonic()
        if not carpeta:
            return responder

        def con_registro(resp) -> None:
            responder(resp)
            if resp is None:
                codigo = "CANCELLED"
            elif "error" in resp:
                codigo = f"RPC{resp['error'].get('code')}"
            else:
                res = resp.get("result") or {}
                contenido = res.get("content") or [{}]
                codigo = mcp_accesos.codigo_resultado(contenido[0].get("text", ""), bool(res.get("isError")))
            ms = (time.monotonic() - inicio) * 1000.0
            if not mcp_accesos.registrar(carpeta, mcp_accesos.entrada(herramienta, cliente, codigo, args, ms)):
                log("accesos: no se pudo anotar")

        return con_registro

    def operacion(self, rid, metodo: str, params: dict, responder, moderna: bool, anotaciones: bool,
                  cliente: str = "") -> None:
        def ok(res: dict) -> dict:
            return self._moderno(rid, metodo, res) if moderna else resultado(rid, res)

        no_encontrado = -32602 if moderna else -32002
        if metodo == "tools/list":
            responder(ok({"tools": mcp_tools.catalogo(self.escritura, self.federada, anotaciones)}))
        elif metodo == "tools/call":
            nombre = params.get("name")
            conocida = isinstance(nombre, str) and nombre in mcp_tools.HERRAMIENTAS
            responder = self._con_registro(nombre if conocida else "desconocida", params.get("arguments", {}),
                                           cliente, responder)
            activos = mcp_tools.nombres_activos(self.escritura, self.federada)
            if not isinstance(nombre, str) or nombre not in activos:
                responder(error(rid, -32602, "Herramienta desconocida"))
                return
            args = params.get("arguments", {})

            def texto(t: str, es_error: bool) -> dict:
                res = {"content": [{"type": "text", "text": t}]}
                if es_error:
                    res["isError"] = True
                return ok(res)

            err = mcp_tools.validar(mcp_tools.HERRAMIENTAS[nombre][1], args)
            if err:
                responder(texto(f"INVALID_ARGUMENT: {err}.", True))
                return
            if nombre in ("ask", "expand", "decide") and not self.carpeta and not (nombre == "expand" and args.get("proyecto")):
                responder(texto(mcp_tools.texto_error(self.carpeta_error or "ROOT_REQUIRED"), True))
                return

            def formatear(resp: dict) -> dict:
                if resp.get("ok"):
                    return texto(resp["text"], bool(resp.get("isError")))
                return texto(mcp_tools.texto_error(resp.get("code", "INTERNAL")), True)

            op = {"op": "tool", "name": nombre, "args": args, "cliente": cliente}
            self.encolar(Trabajo(rid, op, PLAZOS[nombre], responder, formatear), responder,
                         lambda c: texto(mcp_tools.texto_error(c), True))
        elif metodo == "resources/list":
            responder = self._con_registro(metodo, {}, cliente, responder)
            if not self.carpeta:
                responder(ok({"resources": []}))
                return

            def formatear_lista(resp: dict) -> dict:
                return ok({"resources": resp.get("resources", [])}) if resp.get("ok") else \
                    error(rid, -32603, resp.get("code", "INTERNAL"))

            self.encolar(Trabajo(rid, {"op": "resources_list"}, PLAZO_RECURSOS, responder, formatear_lista),
                         responder, lambda c: error(rid, -32603, c))
        elif metodo == "resources/read":
            uri = params.get("uri")
            responder = self._con_registro(metodo, {"uri": uri}, cliente, responder)
            if not isinstance(uri, str):
                responder(error(rid, -32602, "Falta uri"))
                return
            if uri not in RECURSOS or not self.carpeta:
                responder(error(rid, no_encontrado, "Resource not found", {"uri": uri}))
                return

            def formatear_recurso(resp: dict) -> dict:
                if resp.get("ok"):
                    return ok({"contents": [{"uri": uri, "mimeType": "text/markdown", "text": resp["text"]}]})
                if resp.get("code") in ("TIMEOUT", "BUSY", "INTERNAL"):
                    return error(rid, -32603, resp["code"])
                return error(rid, no_encontrado, "Resource not found", {"uri": uri})

            self.encolar(Trabajo(rid, {"op": "resources_read", "uri": uri}, PLAZO_RECURSOS, responder,
                                 formatear_recurso), responder, lambda c: error(rid, -32603, c))
        elif metodo == "resources/templates/list":
            responder(ok({"resourceTemplates": []}))
        else:
            responder(error(rid, -32601, "Method not found"))

    # -- cola y ejecucion -------------------------------------------------
    def encolar(self, t: Trabajo, responder, ocupado) -> None:
        with self._lock:
            if t.clave in self.trabajos:
                responder(error(None, -32600, "id repetido mientras la peticion anterior sigue en curso"))
                return
            if self.en_cola >= MAX_COLA:
                responder(ocupado("BUSY"))
                return
            self.en_cola += 1
            self.trabajos[t.clave] = t
        self.cola.put(t)

    def _env_hijo(self) -> dict:
        activar_politica(self.carpeta, *self.lectura.values())  # la raiz pudo llegar despues por roots/list
        env = dict(os.environ)
        env.update(MEM_NO_AUTO_SYNC="1", MEM_NO_LOG="1", MEM_NO_LOCAL_ONNX="1", OMP_NUM_THREADS="1",
                   OPENBLAS_NUM_THREADS="1", MKL_NUM_THREADS="1", TOKENIZERS_PARALLELISM="false",
                   HF_HUB_OFFLINE="1", PYTHONIOENCODING="utf-8")
        if self.idle:
            env["MEM_WORKER_IDLE_S"] = str(self.idle)
        return env

    def _hijo(self) -> Hijo:
        with self._lock:
            if self.hijo is not None and not self.hijo.muerto:
                return self.hijo
            viejo = self.hijo
        if viejo is not None:
            try:
                viejo.p.kill()
            except OSError:
                pass
        cfg = {"carpeta": self.carpeta, "escritura": self.escritura, "lectura": self.lectura,
               "lectura_invalidas": self.lectura_invalidas}
        h = Hijo(cfg, self._env_hijo())
        with self._lock:
            self.hijo = h
        return h

    def ejecutar(self, t: Trabajo) -> dict:
        try:
            hijo = self._hijo()
        except OSError:
            log("hijo: no arranca")
            return {"ok": False, "code": "INTERNAL"}
        with self._lock:
            self.n_ipc += 1
            t.ipc = self.n_ipc
            t.inicio = time.monotonic()
            cancelado = t.cancelado
        if cancelado:
            return {"ok": False, "code": "CANCELLED"}
        if not hijo.enviar({"rid": t.ipc, **t.op, "plazo": t.plazo}):
            return {"ok": False, "code": "INTERNAL"}

        def limite() -> float:
            return t.t_cancel + GRACIA_S if t.cancelado else t.inicio + t.plazo

        resp = hijo.esperar(t.ipc, limite)
        if resp is None and not hijo.muerto and not t.cancelado:
            hijo.enviar({"op": "cancel", "rid": t.ipc})  # plazo vencido: se pide parar y se da un margen
            fin = time.monotonic() + GRACIA_S
            resp = hijo.esperar(t.ipc, lambda: fin)
            if resp is not None:
                resp = {"ok": False, "code": "TIMEOUT"}
        if resp is None:
            # Bloqueado (p. ej. en codigo nativo) o muerto: se termina el hijo propio; el siguiente arranca limpio.
            with self._lock:
                if self.hijo is hijo:
                    self.hijo = None
            try:
                hijo.p.kill()
            except OSError:
                pass
            if t.cancelado:
                return {"ok": False, "code": "CANCELLED"}
            if hijo.muerto:
                log("hijo: termino sin responder")
                return {"ok": False, "code": "INTERNAL"}
            return {"ok": False, "code": "TIMEOUT"}
        return resp

    def trabajador(self) -> None:
        while True:
            t = self.cola.get()
            if t is None:
                return
            with self._lock:
                self.en_cola -= 1
                self.actual = t
            resp = self.ejecutar(t) if not t.cancelado else None
            with self._lock:
                self.actual = None
                self.trabajos.pop(t.clave, None)
            if t.cancelado:
                t.responder(None)  # respuesta de una operacion cancelada: se suprime
                continue
            try:
                t.responder(t.formatear(resp))
            except Exception:
                t.responder(error(t.rid, -32603, "Internal error"))

    def cerrar(self) -> int:
        with self._lock:
            hijo, self.hijo = self.hijo, None
        if hijo is not None:
            hijo.terminar()
        return 0


def _par_lectura(valor: str) -> tuple[str, str]:
    alias, sep, ruta = valor.partition("=")
    if not sep or not mcp_workspace.ALIAS_RE.match(alias) or alias == "local":
        raise argparse.ArgumentTypeError("usa alias=RUTA_ABSOLUTA con alias en minusculas (a-z, 0-9, - y _)")
    return alias, ruta


def _segundos(valor: str) -> int:
    try:
        n = int(valor)
    except ValueError:
        raise argparse.ArgumentTypeError("debe ser un entero") from None
    if not 5 <= n <= 3600:
        raise argparse.ArgumentTypeError("entre 5 y 3600 segundos")
    return n


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="certeza mcp", description=f"Servidor MCP por stdio de certeza {mcp_tools.VERSION}")
    p.add_argument("--version", action="version", version=f"certeza-mcp {mcp_tools.VERSION}")
    p.add_argument("--carpeta", help="Ruta absoluta del proyecto principal (con memoria/)")
    modo = p.add_mutually_exclusive_group()
    modo.add_argument("--read-only", action="store_true", help="Solo lectura (por defecto)")
    modo.add_argument("--write", action="store_true", help="Anade la herramienta decide en el proyecto principal")
    p.add_argument("--lectura", action="append", default=[], type=_par_lectura, metavar="ALIAS=RUTA",
                   help="Proyecto de solo lectura para ask_todos y pulso (repetible, hasta 8)")
    p.add_argument("--permitir-raiz", action="append", default=[], metavar="RUTA",
                   help="Proyecto elegible mediante roots del cliente (perfil clasico)")
    p.add_argument("--idle-models", type=_segundos, default=None, metavar="SEGUNDOS",
                   help="TTL del trabajador semantico al arrancarlo (5-3600, por defecto 300)")
    return p


def _ruido_de_prueba() -> None:
    """Solo con CERTEZA_MCP_PRUEBA_RUIDO=1 (pruebas): escribe por todas las vias posibles hacia stdout."""
    import ctypes
    import warnings

    print("ruido: print")
    warnings.warn("ruido: warning")
    os.write(1, b"ruido: fd 1\n")
    if os.name == "nt":
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.GetStdHandle.argtypes = [ctypes.c_uint32]
        k32.GetStdHandle.restype = ctypes.c_void_p
        k32.WriteFile.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint32,
                                  ctypes.POINTER(ctypes.c_uint32), ctypes.c_void_p]
        k32.WriteFile.restype = ctypes.c_int
        escrito = ctypes.c_uint32(0)
        k32.WriteFile(k32.GetStdHandle(ctypes.c_uint32(-11 & 0xFFFFFFFF).value), b"ruido: handle\n", 14,
                      ctypes.byref(escrito), None)
    else:
        libc = ctypes.CDLL(None)
        libc.write.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_size_t]
        libc.write(1, b"ruido: nativo\n", 14)
    subprocess.run([sys.executable, "-I", "-S", "-c", "print('ruido: nieto')"], check=False)


def activar_politica(*rutas) -> str:
    """Privacidad de los proyectos servidos (motor/politica.py): en air-gapped instala la guarda de red en este
    proceso y exporta CERTEZA_PRIVACIDAD, que el hijo hereda al cargar el motor."""
    import registro

    return registro.cargar_motor().politica_activar(*[r for r in rutas if r])


def main(argv: list[str]) -> int:
    args = parser().parse_args(argv)  # antes del blindaje: --help y --version salen por el stdout de verdad
    proto = blindar_stdout()
    activar_politica(args.carpeta, *(ruta for _, ruta in args.lectura))
    if os.environ.get("CERTEZA_MCP_PRUEBA_RUIDO") == "1":
        _ruido_de_prueba()
    if len({a for a, _ in args.lectura}) != len(args.lectura) or len(args.lectura) > 8:
        log("lectura: alias repetidos o mas de 8 proyectos")
        return 2
    srv = Servidor(args, proto)
    if os.name != "nt":
        import signal

        def _senal(_n, _f):
            raise SystemExit(0)

        signal.signal(signal.SIGTERM, _senal)
        signal.signal(signal.SIGINT, _senal)
    entrada: queue.Queue = queue.Queue(maxsize=MAX_ENTRADA)
    threading.Thread(target=srv.leer_stdin, args=(entrada,), daemon=True).start()
    hilo = threading.Thread(target=srv.trabajador, daemon=True)
    hilo.start()
    try:
        while True:
            linea = entrada.get()
            if linea is None:
                break
            srv.procesar(linea)
        srv.cola.put(None)  # EOF: se terminan las operaciones ya aceptadas y se cierra
        hilo.join()
    finally:
        srv.cerrar()
    return 0


def cli() -> None:
    """Entrada `certeza-mcp` instalada con pip (equivale a `certeza mcp`)."""
    sys.exit(main(sys.argv[1:]))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
