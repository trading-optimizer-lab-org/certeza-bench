"""Operaciones que corren dentro de un proceso del grupo (nunca en el bucle de eventos de la API).

Cada espacio va siempre al mismo proceso (reparto por hash): su cache de vectores sigue caliente y sus escrituras se
hacen en orden. Un proceso atiende una peticion cada vez, asi `_QV_CACHE`, `_PERFIL` y `os.environ` del motor nunca
se comparten entre hilos. Las respuestas reutilizan el formato y la barrera de secretos de `mcp_tools`.
"""
from __future__ import annotations

import json
import os
import sqlite3
from collections import OrderedDict
from pathlib import Path

from .almacen import Espacio, ErrorAlmacen, es_control
from .motor_ref import mcp_tools, motor, ws

ABIERTOS_MAX = 64  # espacios con conexion abierta por proceso (los menos usados se cierran)
_ESPACIOS: "OrderedDict[tuple[str, str], Espacio]" = OrderedDict()


def iniciar_proceso() -> None:
    """Inicializador de cada proceso del grupo: nunca carga ONNX en proceso (siempre el servicio de modelos)."""
    os.environ["MEM_NO_LOCAL_ONNX"] = "1"
    os.environ.setdefault("MEM_NO_LOG", "1")


def _espacio(raiz: str, espacio_id: str) -> Espacio:
    clave = (raiz, espacio_id)
    esp = _ESPACIOS.pop(clave, None)
    if esp is None:
        esp = Espacio(Path(raiz), espacio_id)
    _ESPACIOS[clave] = esp
    while len(_ESPACIOS) > ABIERTOS_MAX:
        _ESPACIOS.popitem(last=False)[1].cerrar()
    return esp


def _sin_claves(texto: str) -> str:
    """Un dato de procedencia que parezca una clave se omite (como el clientInfo en el MCP local)."""
    return "" if texto and motor.secret_lines(texto) else texto


def procedencia(canal: str, quien: str, agente: str = "") -> dict:
    """Procedencia de una escritura por HTTP: `autor` es la identidad autenticada (fiable) y `agente` lo que
    declara el cliente (no fiable) o, si no declara nada, la misma identidad."""
    quien = _sin_claves(quien)
    return {"canal": canal, "autor": quien, "agente": _sin_claves(agente) or quien}


class EjecutorEspacio(mcp_tools.Ejecutor):
    """El Ejecutor del MCP local sobre un espacio del servidor: mismo `ask`, `expand`, formato y barrera final."""

    def __init__(self, esp: Espacio, escritura: bool, quien: str = ""):
        super().__init__({"carpeta": None, "escritura": escritura})
        self.espacio = esp
        self.quien = quien
        self._motor = motor

    def proyeccion(self, alias: str):
        if alias != "local":
            raise ws.Denegado("PROJECT_UNKNOWN")
        return self.espacio

    def decide(self, args: dict, plazo: float, cliente: str = "") -> str:
        if not self.escritura:
            raise ws.Denegado("FORBIDDEN")
        try:
            rec = self.espacio.decidir(args["titulo"], args["decision"], args.get("motivo", ""), args.get("clave", ""),
                                       procedencia=procedencia("mcp", self.quien, cliente), confianza="cuarentena")
        except ErrorAlmacen as exc:
            raise ws.Denegado(exc.code, exc.detalle) from None
        cuarentena = " en cuarentena" if rec.get("confianza") == "cuarentena" else ""
        return f"Guardada [{rec['id']}]{cuarentena}."


def operar(raiz: str, espacio_id: str, op: str, args: dict, permiso: str, quien: str = "") -> dict:
    """Punto de entrada en el proceso hijo. Devuelve siempre un dict serializable; nunca filtra excepciones.
    `permiso` es el de la credencial (`lectura`, `escritura`, `confirmar` o `admin`). `quien` es la identidad
    autenticada (`clave:<id>` o `jwt:<sub>`): firma la procedencia de las escrituras."""
    escritura = permiso in ("escritura", "confirmar", "admin")
    try:
        esp = _espacio(raiz, espacio_id)
        if op == "herramienta":
            texto, es_error = EjecutorEspacio(esp, escritura, quien).herramienta(
                args["nombre"], args["args"], 15.0, args.get("cliente", ""))
            return {"ok": True, "texto": texto, "isError": es_error}
        if op == "ask":
            out = motor.ask_ctx(esp.contexto(), args["q"], alts=list(args.get("alt") or []))
            ids, texto = mcp_tools.formatear_ask(out)
            if motor.secret_lines(texto):
                return {"ok": False, "code": "SECRET_BLOCKED"}
            return {"ok": True, "estado": out["estado"], "banda": out.get("banda") or "", "ids": ids,
                    "texto": mcp_tools.recortar(texto)}
        if op == "leer":
            datos, etag = esp.leer(args["ruta"])
            return {"ok": True, "datos": datos, "etag": etag}
        if op == "listar":
            return {"ok": True, "notas": esp.listar()}
        if op in ("decisiones", "cuarentena"):
            out = {"decisiones": esp.decisiones()} if op == "decisiones" else esp.cuarentena()
            if motor.secret_lines(json.dumps(out, ensure_ascii=False)):
                return {"ok": False, "code": "SECRET_BLOCKED"}  # ultima barrera, como en ask y expand
            return {"ok": True, **out}
        if op not in ("guardar", "decidir", "confirmar", "exportar", "importar"):
            return {"ok": False, "code": "INTERNAL"}
        if op != "exportar" and not escritura:
            return {"ok": False, "code": "FORBIDDEN"}
        if op == "guardar":
            if any(es_control(rel) for rel in args["cambios"]):
                return {"ok": False, "code": "FORBIDDEN", "detalle": "decisiones.jsonl, firmas.jsonl y .mem-config.json "
                        "no se escriben sueltos: las decisiones entran por /v1/decide y /v1/confirmar."}
            cambios = esp.en_cuarentena(args["cambios"]) if permiso == "escritura" else args["cambios"]
            return {"ok": True, **esp.guardar(cambios, args.get("condiciones"))}
        if op == "decidir":
            rec = esp.decidir(args["titulo"], args["decision"], args.get("motivo", ""), args.get("clave", ""),
                              args.get("descartado", ""), args.get("sustituye", ""), args.get("responde_a", ""),
                              procedencia=procedencia("servidor", quien, args.get("agente", "")),
                              confianza="cuarentena")
            return {"ok": True, "id": rec["id"], "reutilizada": bool(rec.get("reutilizada")),
                    "confianza": motor.procedencia_confianza(rec.get("confianza"))}
        if op == "confirmar":
            # Confirmar es de una persona con permiso `confirmar` (o `admin`), nunca de la clave que escribe.
            if permiso not in ("confirmar", "admin"):
                return {"ok": False, "code": "FORBIDDEN"}
            por = _sin_claves(quien)
            if args.get("id"):
                return {"ok": True, **esp.confirmar_decision(args["id"], por, por if permiso != "admin" else "")}
            return {"ok": True, **esp.confirmar_nota(args["ruta"], por)}
        if op == "exportar":
            return {"ok": True, "datos": esp.exportar(), "etag": esp.etag()}
        return {"ok": True, **esp.importar(args["datos"], args.get("condicion"), admin=permiso == "admin",
                                           cuarentena=permiso == "escritura")}
        return {"ok": False, "code": "INTERNAL"}
    except ErrorAlmacen as exc:
        return {"ok": False, "code": exc.code, "detalle": exc.detalle}
    except ws.Denegado as exc:
        return {"ok": False, "code": exc.code}
    except motor.SemanticUnavailable:
        return {"ok": False, "code": "MODELS_UNAVAILABLE"}
    except sqlite3.OperationalError as exc:
        return {"ok": False, "code": "BUSY" if "locked" in str(exc).lower() else "INTERNAL"}
    except Exception:  # nunca se devuelve el mensaje: podria llevar texto de la consulta o de una nota
        return {"ok": False, "code": "INTERNAL"}


def cerrar_todo() -> None:
    while _ESPACIOS:
        _ESPACIOS.popitem()[1].cerrar()
