"""Lista cerrada de metodos del proceso de la app: lo que no esta en METODOS no existe para la interfaz.

Cada metodo recibe (ctx, params) con params ya comprobado como objeto JSON y devuelve un dict serializable.
`sistema.info` anuncia METODOS_PERMITIDOS para que la interfaz nunca vaya por delante del motor.
"""
from __future__ import annotations

import datetime
import json
import re
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Contexto:
    raiz: Path

    @property
    def memoria(self) -> Path:
        return self.raiz / "memoria"


class ErrorParametros(ValueError):
    """Parametros que no cumplen el contrato: se responde -32602 con `codigo` en data."""

    def __init__(self, codigo: str):
        super().__init__(codigo)
        self.codigo = codigo


class ErrorMetodo(Exception):
    """Fallo de la operacion pedida (conflicto, no existe, bloqueado por privacidad...): -32000 con `codigo`.
    `datos` va junto al codigo en `error.data` (p. ej. la huella actual en un CONFLICTO); nunca texto de notas."""

    def __init__(self, codigo: str, **datos):
        super().__init__(codigo)
        self.codigo = codigo
        self.datos = datos


# ---------------------------------------------------------------------
# Comprobacion de parametros (las mismas reglas que app-rpc.schema.json)
# ---------------------------------------------------------------------
_FECHA = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
_ETAG = re.compile(r"^sha256:[0-9a-f]{64}$")


def sin_parametros(params: dict) -> None:
    if params:
        raise ErrorParametros("PARAMETRO_DESCONOCIDO")


def permitir(params: dict, obligatorias=(), opcionales=()) -> None:
    if set(params) - set(obligatorias) - set(opcionales):
        raise ErrorParametros("PARAMETRO_DESCONOCIDO")
    if any(k not in params for k in obligatorias):
        raise ErrorParametros("PARAMETRO_INVALIDO")


def texto(params: dict, clave: str, maximo: int, minimo: int = 1, defecto=None):
    if clave not in params:
        return defecto
    v = params[clave]
    if not isinstance(v, str) or not minimo <= len(v) <= maximo:
        raise ErrorParametros("PARAMETRO_INVALIDO")
    return v


def booleano(params: dict, clave: str, defecto: bool = False) -> bool:
    v = params.get(clave, defecto)
    if not isinstance(v, bool):
        raise ErrorParametros("PARAMETRO_INVALIDO")
    return v


def entero(params: dict, clave: str, minimo: int, maximo: int, defecto: int) -> int:
    v = params.get(clave, defecto)
    if isinstance(v, bool) or not isinstance(v, int) or not minimo <= v <= maximo:
        raise ErrorParametros("PARAMETRO_INVALIDO")
    return v


def opcion(params: dict, clave: str, valores, defecto=None):
    if clave not in params:
        return defecto
    v = params[clave]
    if not isinstance(v, str) or v not in valores:
        raise ErrorParametros("PARAMETRO_INVALIDO")
    return v


def fecha(params: dict, clave: str):
    v = params.get(clave)
    if v is None and clave not in params:
        return None
    if not isinstance(v, str) or not _FECHA.match(v):
        raise ErrorParametros("PARAMETRO_INVALIDO")
    try:
        datetime.date.fromisoformat(v)
    except ValueError:
        raise ErrorParametros("PARAMETRO_INVALIDO") from None
    return v


def etag(params: dict, clave: str) -> str:
    v = params.get(clave)
    if not isinstance(v, str) or not _ETAG.match(v):
        raise ErrorParametros("PARAMETRO_INVALIDO")
    return v


def lista_textos(params: dict, clave: str, max_items: int, maximo: int) -> list[str]:
    v = params.get(clave, [])
    if not isinstance(v, list) or len(v) > max_items:
        raise ErrorParametros("PARAMETRO_INVALIDO")
    if any(not isinstance(x, str) or not 1 <= len(x) <= maximo for x in v):
        raise ErrorParametros("PARAMETRO_INVALIDO")
    return list(v)


def serializable(obj):
    """Copia JSON pura de lo que devuelve el motor (Path, fechas... pasan a texto)."""
    return json.loads(json.dumps(obj, ensure_ascii=False, default=str))


from certeza_app.metodos import (  # noqa: E402  (usan las clases de arriba)
    bandeja,
    buscar,
    cliente,
    conectar,
    decisiones,
    ingesta,
    notas,
    privacidad,
    salud,
    sistema,
)

METODOS = {
    "sistema.info": sistema.info,
    "sistema.ping": sistema.ping,
    "notas.listar": notas.listar,
    "notas.leer": notas.leer,
    "notas.escribir": notas.escribir,
    "notas.crear": notas.crear,
    "buscar.ask": buscar.ask,
    "buscar.search": buscar.search,
    "buscar.expand": buscar.expand,
    "decisiones.listar": decisiones.listar,
    "decisiones.decidir": decisiones.decidir,
    "decisiones.sustituir": decisiones.sustituir,
    "bandeja.listar": bandeja.listar,
    "bandeja.aprobar": bandeja.aprobar,
    "bandeja.rechazar": bandeja.rechazar,
    "ingesta.analizar": ingesta.analizar,
    "ingesta.preparar": ingesta.preparar,
    "ingesta.aplicar": ingesta.aplicar,
    "ingesta.deshacer": ingesta.deshacer,
    "privacidad.estado": privacidad.estado,
    "privacidad.fijar": privacidad.fijar,
    "accesos.listar": privacidad.accesos,
    "informe.aepd": privacidad.informe_aepd,
    "conectar.detectar": conectar.detectar,
    "conectar.aplicar": conectar.aplicar,
    "conectar.restaurar": conectar.restaurar,
    "salud.resumen": salud.resumen,
    "examen.ejecutar": salud.examen,
    "cliente.borrar": cliente.borrar,
}
METODOS_PERMITIDOS = frozenset(METODOS)
