"""Proceso Python de certeza-app: JSON-RPC 2.0 por stdin/stdout, una linea JSON UTF-8 por mensaje. Sin puertos.

Uso: `python -I -m certeza_app.rpc --carpeta <ruta_del_proyecto>`.
- Entrada estricta: UTF-8 valido, JSON sin claves duplicadas ni NaN/Infinity, profundidad <= 20 y <= 10 MB por
  linea. Sin lotes: un mensaje por linea.
- Lista cerrada de metodos (METODOS_PERMITIDOS): el resto responde -32601.
- stdout queda reservado al protocolo: el descriptor 1 apunta al dispositivo nulo, asi que un print o una escritura
  nativa no pueden corromper la salida. stderr solo recibe codigos, nunca texto de notas, consultas ni secretos.
- Las notificaciones (mensajes sin id) no tienen respuesta: hoy no hay ninguna y se ignoran.
"""
from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import sys

from certeza_app.metodos import METODOS, METODOS_PERMITIDOS, Contexto, ErrorMetodo, ErrorParametros
from certeza_app.rutas import RutaInvalida, validar_carpeta

MAX_MENSAJE = 10 * 1024 * 1024
MAX_PROFUNDIDAD = 20
PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603
APP_ERROR = -32000
MENSAJES = {
    PARSE_ERROR: "Parse error",
    INVALID_REQUEST: "Invalid Request",
    METHOD_NOT_FOUND: "Method not found",
    INVALID_PARAMS: "Invalid params",
    INTERNAL_ERROR: "Internal error",
    APP_ERROR: "Application error",
}
CLAVES_PETICION = frozenset({"jsonrpc", "id", "method", "params"})

__all__ = ["METODOS_PERMITIDOS", "bucle", "cargar_json", "main", "manejar"]


def log(codigo: str) -> None:
    """Diagnostico por stderr: solo codigos."""
    try:
        sys.stderr.write(f"certeza-app: {codigo}\n")
        sys.stderr.flush()
    except (OSError, ValueError, AttributeError):
        pass


# ---------------------------------------------------------------------
# JSON estricto
# ---------------------------------------------------------------------
class TramaInvalida(ValueError):
    def __init__(self, code: int, codigo: str):
        super().__init__(codigo)
        self.code = code
        self.codigo = codigo


class _ClaveDuplicada(ValueError):
    pass


def _sin_duplicados(pares):
    d = {}
    for k, v in pares:
        if k in d:
            raise _ClaveDuplicada(k)
        d[k] = v
    return d


def _sin_constantes(_c):
    raise ValueError("constante no finita")


def profundidad(obj, limite: int = MAX_PROFUNDIDAD) -> int:
    """Niveles de anidamiento (un escalar suelto es 1). Para en cuanto pasa del limite."""
    pila, maxima = [(obj, 1)], 0
    while pila:
        o, d = pila.pop()
        maxima = max(maxima, d)
        if maxima > limite:
            return maxima
        if isinstance(o, dict):
            pila.extend((v, d + 1) for v in o.values())
        elif isinstance(o, list):
            pila.extend((v, d + 1) for v in o)
    return maxima


def cargar_json(linea: bytes):
    if len(linea) > MAX_MENSAJE:
        raise TramaInvalida(INVALID_REQUEST, "DEMASIADO_GRANDE")
    try:
        obj = json.loads(linea.decode("utf-8"), object_pairs_hook=_sin_duplicados, parse_constant=_sin_constantes)
        json.dumps(obj, ensure_ascii=False).encode("utf-8")  # sustitutos sueltos: JSON valido pero no Unicode
    except _ClaveDuplicada:
        raise TramaInvalida(PARSE_ERROR, "CLAVE_DUPLICADA") from None
    except RecursionError:
        raise TramaInvalida(INVALID_REQUEST, "DEMASIADO_PROFUNDO") from None
    except (UnicodeError, ValueError):
        raise TramaInvalida(PARSE_ERROR, "JSON_INVALIDO") from None
    if profundidad(obj) > MAX_PROFUNDIDAD:
        raise TramaInvalida(INVALID_REQUEST, "DEMASIADO_PROFUNDO")
    return obj


def dumps(obj) -> bytes:
    return (json.dumps(obj, ensure_ascii=False, allow_nan=False, separators=(",", ":")) + "\n").encode("utf-8")


# ---------------------------------------------------------------------
# Mensajes
# ---------------------------------------------------------------------
def id_valido(rid) -> bool:
    return isinstance(rid, str) or (isinstance(rid, int) and not isinstance(rid, bool))


def error(rid, code: int, codigo: str, datos: dict | None = None) -> dict:
    data = {**(datos or {}), "codigo": codigo}
    return {"jsonrpc": "2.0", "id": rid, "error": {"code": code, "message": MENSAJES[code], "data": data}}


class _Sumidero(io.StringIO):
    """Destino de los print del motor. Admite reconfigure() porque certeza.py lo llama al importarse."""

    def reconfigure(self, **_opciones) -> None:
        pass


def llamar(metodo: str, ctx: Contexto, params: dict) -> dict:
    """Atiende un metodo con stdout y stderr de Python apartados: un print o un aviso del motor (que podria llevar
    texto de una nota o una ruta) nunca llega al protocolo ni a los registros."""
    with contextlib.redirect_stdout(_Sumidero()), contextlib.redirect_stderr(_Sumidero()):
        return METODOS[metodo](ctx, params)


def resultado(rid, res: dict) -> dict:
    return {"jsonrpc": "2.0", "id": rid, "result": res}


def manejar(obj, ctx: Contexto) -> dict | None:
    """Respuesta a un mensaje ya decodificado, o None si es una notificacion."""
    if isinstance(obj, list):
        return error(None, INVALID_REQUEST, "LOTE_NO_ADMITIDO")
    if not isinstance(obj, dict):
        return error(None, INVALID_REQUEST, "PETICION_INVALIDA")
    tiene_id = "id" in obj
    rid = obj.get("id")
    if tiene_id and not id_valido(rid):
        return error(None, INVALID_REQUEST, "ID_INVALIDO")
    if obj.get("jsonrpc") != "2.0" or not isinstance(obj.get("method"), str) or not set(obj) <= CLAVES_PETICION:
        return error(rid, INVALID_REQUEST, "PETICION_INVALIDA")
    if not tiene_id:
        log("NOTIFICACION_IGNORADA")
        return None
    metodo = obj["method"]
    if metodo not in METODOS_PERMITIDOS:
        return error(rid, METHOD_NOT_FOUND, "METODO_NO_PERMITIDO")
    params = obj.get("params", {})
    if not isinstance(params, dict):
        return error(rid, INVALID_PARAMS, "PARAMS_NO_OBJETO")
    try:
        return resultado(rid, llamar(metodo, ctx, params))
    except ErrorParametros as e:
        return error(rid, INVALID_PARAMS, e.codigo)
    except RutaInvalida as e:
        return error(rid, INVALID_PARAMS, e.codigo)
    except ErrorMetodo as e:
        return error(rid, APP_ERROR, e.codigo, e.datos)
    except Exception as e:  # noqa: BLE001  (el proceso sigue vivo; el detalle no sale de aqui)
        log(f"ERROR_INTERNO {metodo} {type(e).__name__}")
        return error(rid, INTERNAL_ERROR, "ERROR_INTERNO")


def _descartar_resto(entrada) -> None:
    while True:
        trozo = entrada.readline(1 << 20)
        if not trozo or trozo.endswith(b"\n"):
            return


def bucle(entrada, escribir, ctx: Contexto) -> int:
    """Lee lineas de `entrada` (binaria) hasta EOF y pasa cada respuesta, ya en bytes, a `escribir`."""
    while True:
        linea = entrada.readline(MAX_MENSAJE + 2)
        if not linea:
            return 0
        if not linea.endswith(b"\n") and len(linea) >= MAX_MENSAJE + 2:
            _descartar_resto(entrada)
            escribir(dumps(error(None, INVALID_REQUEST, "DEMASIADO_GRANDE")))
            continue
        linea = linea.rstrip(b"\r\n")
        if not linea.strip():
            continue
        try:
            obj = cargar_json(linea)
        except TramaInvalida as e:
            escribir(dumps(error(None, e.code, e.codigo)))
            continue
        resp = manejar(obj, ctx)
        if resp is not None:
            escribir(dumps(resp))


# ---------------------------------------------------------------------
# Proceso
# ---------------------------------------------------------------------
def blindar_stdout() -> int:
    """Reserva el stdout original en un descriptor privado no heredable para el protocolo y manda el fd 1 (y el
    handle estandar de Windows) al dispositivo nulo. Mismo blindaje que el MCP local (mcp_server.py)."""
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


def _escritor(fd: int):
    def escribir(datos: bytes) -> None:
        vista = memoryview(datos)
        while vista:
            vista = vista[os.write(fd, vista):]
    return escribir


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="python -I -m certeza_app.rpc",
                                description="Proceso de certeza-app: JSON-RPC 2.0 por stdin/stdout, sin puertos.")
    p.add_argument("--carpeta", required=True, help="carpeta absoluta del proyecto (la que contiene memoria/)")
    args = p.parse_args(argv)
    try:
        raiz = validar_carpeta(args.carpeta)
    except RutaInvalida as e:
        log(e.codigo)
        return 2
    ctx = Contexto(raiz)
    escribir = _escritor(blindar_stdout())
    try:
        return bucle(sys.stdin.buffer, escribir, ctx)
    except (BrokenPipeError, KeyboardInterrupt):
        return 0


if __name__ == "__main__":
    sys.exit(main())
