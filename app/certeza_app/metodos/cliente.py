"""`cliente.borrar`: borrado por cliente (`certeza cliente borrar`, comandos/cliente.py).

Primero `simular` (inventario de lo que se borraria y lo que quedaria). El borrado real exige `confirmar` igual al
id del cliente y deja un certificado con su huella SHA-256 en memoria/.mem/certificados-borrado/.
"""
from __future__ import annotations

from certeza_app import motor_ref
from certeza_app.metodos import (
    Contexto,
    ErrorMetodo,
    booleano,
    permitir,
    serializable,
    texto,
)


def borrar(ctx: Contexto, params: dict) -> dict:
    permitir(params, ("cliente", "simular"), ("confirmar", "purgar_historico"))
    cliente = texto(params, "cliente", 64)
    simular = booleano(params, "simular")
    confirmar = texto(params, "confirmar", 64, defecto="")
    purgar = booleano(params, "purgar_historico")
    if not simular and confirmar != cliente:
        raise ErrorMetodo("CONFIRMACION_NECESARIA")
    m = motor_ref.para(ctx)
    cmd = motor_ref.modulo("comandos.cliente")
    with motor_ref.traducir(m):
        res = cmd.borrar(ctx.raiz, cliente, simular=simular, purgar_historico=purgar, confirmar=confirmar)
    if res.get("accion") == "ocupado":
        raise ErrorMetodo("OCUPADO")
    return serializable(res)
