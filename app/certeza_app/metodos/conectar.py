"""Metodos `conectar.*`: `certeza conectar` (comandos/conectar.py) para los clientes de IA del usuario.

detectar no escribe nada; aplicar guarda antes una copia en ~/.certeza/respaldos/conectar/<id> y escribe de forma
atomica solo si el archivo no cambio desde que se planifico; restaurar vuelve a esa copia si nadie lo toco despues.
"""
from __future__ import annotations

import re

from certeza_app import motor_ref
from certeza_app.metodos import (
    Contexto,
    ErrorMetodo,
    ErrorParametros,
    opcion,
    permitir,
    serializable,
    texto,
)

ALCANCES = ("usuario", "proyecto")


def _servidor(ctx: Contexto):
    return motor_ref.modulo("mcp_config").servidor(str(ctx.raiz), escritura=False)


def detectar(ctx: Contexto, params: dict) -> dict:
    permitir(params, (), ("alcance",))
    alcance = opcion(params, "alcance", ALCANCES)
    con = motor_ref.modulo("comandos.conectar")
    srv = _servidor(ctx)
    return serializable({"clientes": [con.planificar(c, ctx.raiz, srv, alcance).como_dict() for c in con.CLIENTES]})


def aplicar(ctx: Contexto, params: dict) -> dict:
    permitir(params, ("clientes",), ("alcance",))
    alcance = opcion(params, "alcance", ALCANCES)
    con = motor_ref.modulo("comandos.conectar")
    clientes = params["clientes"]
    if (not isinstance(clientes, list) or not clientes or len(set(map(str, clientes))) != len(clientes)
            or any(not isinstance(c, str) or c not in con.CLIENTES for c in clientes)):
        raise ErrorParametros("PARAMETRO_INVALIDO")
    m = motor_ref.para(ctx)
    srv = _servidor(ctx)
    planes, respaldos = [], []
    with motor_ref.traducir(m):
        for cliente in clientes:
            plan = con.planificar(cliente, ctx.raiz, srv, alcance)
            info = plan.como_dict()
            if plan.accion in ("crear", "actualizar"):
                try:
                    info["respaldo"] = con.aplicar(plan)
                    respaldos.append(info["respaldo"])
                except (con.ErrorConectar, OSError) as exc:
                    info["accion"], info["motivo"] = "rechazado", str(exc)
            planes.append(info)
    res = {"aplicado": True, "clientes": planes}
    if len(respaldos) == 1:
        res["respaldo"] = respaldos[0]
    return serializable(res)


def restaurar(ctx: Contexto, params: dict) -> dict:
    permitir(params, ("respaldo",))
    ref = texto(params, "respaldo", 128)
    con = motor_ref.modulo("comandos.conectar")
    if not re.fullmatch(r"[\w.-]+", ref) or set(ref) == {"."}:
        raise ErrorParametros("PARAMETRO_INVALIDO")
    if not (con.dir_respaldos() / ref / "manifiesto.json").is_file():
        raise ErrorMetodo("NO_EXISTE")
    m = motor_ref.para(ctx)
    with motor_ref.traducir(m):
        try:
            ruta = con.restaurar(ref)
        except con.ErrorConectar:
            raise ErrorMetodo("CONFLICTO") from None  # el archivo cambio despues de conectar: no se pisa
    return {"ok": True, "ruta": str(ruta)}
