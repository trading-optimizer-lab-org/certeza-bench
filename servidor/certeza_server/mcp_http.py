"""MCP por HTTP: un unico `POST /mcp`, sin estado y sin sesiones.

- 2026-07-28: version y capacidades del cliente en el `_meta` de cada peticion, `server/discover`, y las cabeceras
  `MCP-Protocol-Version`, `Mcp-Method` y `Mcp-Name` (con su forma `=?base64?...?=`) que deben coincidir con el cuerpo.
  Si no coinciden: 400 con el error -32020 (HeaderMismatch). Version no soportada: 400 con -32022.
- 2025-11-25 (y anteriores con Streamable HTTP): `initialize` se contesta sin crear sesion (era opcional) y cada
  peticion se atiende sola. Nunca se emite ni se exige `Mcp-Session-Id`.
- Mismas herramientas, esquemas, formato y barrera de secretos que el MCP local (`mcp_tools`), via el proceso del
  espacio. `GET` y `DELETE` al endpoint: 405.
"""
from __future__ import annotations

import base64
import binascii
import json

from .motor_ref import mcp_accesos, mcp_server, mcp_tools

MODERNA = mcp_server.VERSION_MODERNA
CLASICAS = mcp_server.VERSIONES_CLASICAS
SOPORTADAS = mcp_server.SOPORTADAS
SERVER_INFO = {"name": "certeza-server", "version": mcp_server.SERVER_INFO["version"]}
CAPACIDADES = {"tools": {}}
MAX_CUERPO = 64 * 1024
HEADER_MISMATCH = -32020
UNSUPPORTED_VERSION = -32022


class Respuesta:
    def __init__(self, estado: int, cuerpo: dict | None):
        self.estado = estado
        self.cuerpo = cuerpo


def _error(rid, code: int, mensaje: str, data=None) -> dict:
    return mcp_server.error(rid, code, mensaje, data)


def decodificar_cabecera(valor: str | None) -> str | None:
    """`=?base64?...?=` -> texto UTF-8 (la forma segura de valores no ASCII en cabeceras de MCP)."""
    if valor is None:
        return None
    if valor.startswith("=?base64?") and valor.endswith("?="):
        try:
            return base64.b64decode(valor[9:-2], validate=True).decode("utf-8")
        except (binascii.Error, UnicodeDecodeError):
            return None
    return valor


def _nombre_cuerpo(metodo: str, params: dict) -> str | None:
    if metodo in ("tools/call", "prompts/get"):
        return params.get("name") if isinstance(params.get("name"), str) else ""
    if metodo == "resources/read":
        return params.get("uri") if isinstance(params.get("uri"), str) else ""
    return None


def interpretar(cuerpo: bytes, cabeceras: dict) -> tuple[Respuesta | None, dict]:
    """Valida el cuerpo y las cabeceras. Devuelve (respuesta inmediata o None, peticion normalizada)."""
    if len(cuerpo) > MAX_CUERPO:
        return Respuesta(413, _error(None, -32600, "Mensaje demasiado grande")), {}
    try:
        obj = json.loads(cuerpo.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        return Respuesta(400, _error(None, -32700, "Parse error")), {}
    if not isinstance(obj, dict) or obj.get("jsonrpc") != "2.0":
        return Respuesta(400, _error(None, -32600, "Invalid Request")), {}
    if "method" not in obj:
        if "id" in obj and ("result" in obj or "error" in obj):
            return Respuesta(202, None), {}  # respuesta de un cliente antiguo: se acepta y se ignora
        return Respuesta(400, _error(None, -32600, "Invalid Request")), {}
    metodo, rid = obj["method"], obj.get("id")
    es_notif = "id" not in obj
    if not isinstance(metodo, str) or (not es_notif and not mcp_server.id_valido(rid)):
        return Respuesta(400, _error(None, -32600, "Invalid Request")), {}
    params = obj.get("params", {})
    if not isinstance(params, dict):
        return Respuesta(400, _error(None if es_notif else rid, -32602, "params debe ser un objeto")), {}
    meta = params.get("_meta") if isinstance(params.get("_meta"), dict) else {}
    cab_version = cabeceras.get("mcp-protocol-version")
    moderna = mcp_server.META_VERSION in meta or metodo == "server/discover"
    if moderna:
        v = meta.get(mcp_server.META_VERSION)
        if not isinstance(v, str):
            return Respuesta(400, _error(rid, -32602, f"Falta _meta['{mcp_server.META_VERSION}']")), {}
        if cab_version is None:
            return Respuesta(400, _error(rid, HEADER_MISMATCH, "Header mismatch: falta MCP-Protocol-Version")), {}
        if cab_version != v:
            return Respuesta(400, _error(rid, HEADER_MISMATCH, "Header mismatch: MCP-Protocol-Version")), {}
        if v != MODERNA:
            return Respuesta(400, _error(rid, UNSUPPORTED_VERSION, "Unsupported protocol version",
                                         {"supported": SOPORTADAS, "requested": v})), {}
        if cabeceras.get("mcp-method") is None:
            return Respuesta(400, _error(rid, HEADER_MISMATCH, "Header mismatch: falta Mcp-Method")), {}
        if cabeceras.get("mcp-method") != metodo:
            return Respuesta(400, _error(rid, HEADER_MISMATCH, "Header mismatch: Mcp-Method")), {}
        esperado = _nombre_cuerpo(metodo, params)
        if esperado is not None:
            nombre = decodificar_cabecera(cabeceras.get("mcp-name"))
            if nombre is None:
                return Respuesta(400, _error(rid, HEADER_MISMATCH, "Header mismatch: falta o es invalida Mcp-Name")), {}
            if nombre != esperado:
                return Respuesta(400, _error(rid, HEADER_MISMATCH, "Header mismatch: Mcp-Name")), {}
        if not es_notif and not isinstance(meta.get(mcp_server.META_CAPS), dict):
            return Respuesta(400, _error(rid, -32602, f"Falta _meta['{mcp_server.META_CAPS}']")), {}
        version = v
    else:
        # Clasica: sin cabecera se trata como 2025-03-26 (la especificacion lo permite); una version desconocida no.
        version = cab_version or "2025-03-26"
        if metodo != "initialize" and version not in CLASICAS:
            return Respuesta(400, _error(None if es_notif else rid, -32600, "Unsupported MCP-Protocol-Version")), {}
    if es_notif:
        return Respuesta(202, None), {}
    # clientInfo de la 2026-07-28 (en `_meta` de cada peticion): autodeclarado, saneado y nunca fiable.
    cliente = mcp_accesos.sanear_cliente(meta.get(mcp_server.META_CLIENTE)) if moderna else ""
    return None, {"id": rid, "metodo": metodo, "params": params, "moderna": moderna, "version": version,
                  "cliente": cliente}


def resultado(pet: dict, res: dict) -> dict:
    if pet["moderna"]:
        res = dict(res, resultType="complete")
        res["_meta"] = {mcp_server.META_SERVER: SERVER_INFO}
        if pet["metodo"] in mcp_server.CACHEABLES:
            res.update(ttlMs=0, cacheScope="private")
    return mcp_server.resultado(pet["id"], res)


def texto_herramienta(pet: dict, texto: str, es_error: bool) -> dict:
    res = {"content": [{"type": "text", "text": texto}]}
    if es_error:
        res["isError"] = True
    return resultado(pet, res)


def despachar_sin_motor(pet: dict, escritura: bool) -> Respuesta | None:
    """Todo lo que no toca el espacio. None si es un `tools/call` valido que debe ir al proceso del espacio."""
    metodo, params, rid = pet["metodo"], pet["params"], pet["id"]
    if metodo == "initialize" and not pet["moderna"]:
        pv = params.get("protocolVersion")
        if not isinstance(pv, str):
            return Respuesta(200, _error(rid, -32602, "Falta protocolVersion"))
        version = pv if pv in CLASICAS else mcp_server.CLASICA_POR_DEFECTO
        return Respuesta(200, mcp_server.resultado(rid, {"protocolVersion": version, "capabilities": CAPACIDADES,
                                                         "serverInfo": SERVER_INFO}))
    if metodo == "ping":
        return Respuesta(200, resultado(pet, {}))
    if metodo == "server/discover" and pet["moderna"]:
        return Respuesta(200, resultado(pet, {"supportedVersions": SOPORTADAS, "capabilities": CAPACIDADES}))
    anotaciones = pet["version"] != "2024-11-05"
    if metodo == "tools/list":
        return Respuesta(200, resultado(pet, {"tools": mcp_tools.catalogo(escritura, False, anotaciones)}))
    if metodo == "resources/list":
        return Respuesta(200, resultado(pet, {"resources": []}))
    if metodo == "resources/templates/list":
        return Respuesta(200, resultado(pet, {"resourceTemplates": []}))
    if metodo == "tools/call":
        nombre = params.get("name")
        if not isinstance(nombre, str) or nombre not in mcp_tools.nombres_activos(escritura, False):
            return Respuesta(200, _error(rid, -32602, "Herramienta desconocida"))
        err = mcp_tools.validar(mcp_tools.HERRAMIENTAS[nombre][1], params.get("arguments", {}))
        if err:
            return Respuesta(200, texto_herramienta(pet, f"INVALID_ARGUMENT: {err}.", True))
        return None
    # Metodo no implementado: 404 con -32601 en 2026-07-28 (asi el cliente lo distingue de un servidor antiguo).
    return Respuesta(404 if pet["moderna"] else 200, _error(rid, -32601, "Method not found"))
