"""Metodos `ingesta.*`: el paquete `ingesta/` de certeza tal cual (`certeza ingerir analizar|preparar|aplicar|deshacer`).

`archivo` es la ruta absoluta local que la persona ha soltado o elegido: nunca UNC ni de dispositivo, y tiene que
ser un archivo regular (no un enlace). Un lote solo se nombra por su id (`[a-z0-9][a-z0-9-]{0,80}`), nunca por ruta.
"""
from __future__ import annotations

import os
import re
import stat
from pathlib import Path

from certeza_app import motor_ref
from certeza_app.metodos import (
    Contexto,
    ErrorMetodo,
    ErrorParametros,
    booleano,
    fecha,
    opcion,
    permitir,
    serializable,
    texto,
)
from certeza_app.rutas import _es_enlace

_LOTE = re.compile(r"^[a-z0-9][a-z0-9-]{0,80}$")
_OPCIONES = ("fuente", "fecha", "anonimizar_pii", "conservar_pii")


def _archivo(params: dict) -> Path:
    ruta = texto(params, "archivo", 4096)
    if "\x00" in ruta or ruta.startswith(("\\\\", "//")) or not os.path.isabs(ruta):
        raise ErrorParametros("PARAMETRO_INVALIDO")
    try:
        st = os.lstat(ruta)
    except OSError:
        raise ErrorMetodo("NO_EXISTE") from None
    if _es_enlace(st) or not stat.S_ISREG(st.st_mode):
        raise ErrorParametros("PARAMETRO_INVALIDO")
    return Path(ruta)


def _lote(params: dict) -> str:
    lote = texto(params, "lote", 128)
    if not _LOTE.match(lote):
        raise ErrorParametros("PARAMETRO_INVALIDO")
    return lote


def _comunes(params: dict) -> dict:
    return {"fuente": texto(params, "fuente", 64, defecto=""), "fecha": fecha(params, "fecha") or "",
            "anonimizar_pii": booleano(params, "anonimizar_pii"), "conservar_pii": booleano(params, "conservar_pii")}


def _llamar(ctx: Contexto, fn):
    m = motor_ref.para(ctx)
    ingesta = motor_ref.modulo("ingesta")
    with motor_ref.traducir(m):
        try:
            return serializable(fn(ctx.raiz.resolve()))
        except (ingesta.IngestaError, ValueError):
            raise ErrorParametros("PARAMETRO_INVALIDO") from None


def analizar(ctx: Contexto, params: dict) -> dict:
    permitir(params, ("archivo",), _OPCIONES)
    archivo, op = _archivo(params), _comunes(params)
    flujo = motor_ref.modulo("ingesta.flujo")
    return _llamar(ctx, lambda root: flujo.analizar(root, archivo, op["fuente"], op["fecha"], op["anonimizar_pii"],
                                                    op["conservar_pii"]))


def preparar(ctx: Contexto, params: dict) -> dict:
    permitir(params, ("archivo", "modo"), (*_OPCIONES, "simular"))
    archivo, op = _archivo(params), _comunes(params)
    modo = opcion(params, "modo", ("sin-llm", "agente"))
    simular = booleano(params, "simular")
    flujo = motor_ref.modulo("ingesta.flujo")
    return _llamar(ctx, lambda root: flujo.preparar(root, archivo, modo, False, op["conservar_pii"],
                                                    op["anonimizar_pii"], simular, op["fuente"], op["fecha"]))


def aplicar(ctx: Contexto, params: dict) -> dict:
    permitir(params, ("lote",), ("simular",))
    lote, simular = _lote(params), booleano(params, "simular")
    escribir = motor_ref.modulo("ingesta.escribir")
    return _llamar(ctx, lambda root: escribir.aplicar(root, lote, dry_run=simular))


def deshacer(ctx: Contexto, params: dict) -> dict:
    permitir(params, ("lote",))
    lote = _lote(params)
    escribir = motor_ref.modulo("ingesta.escribir")
    return _llamar(ctx, lambda root: escribir.deshacer(root, lote))
