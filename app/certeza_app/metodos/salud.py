"""`salud.resumen` (`certeza salud --json`: cada numero con su formula) y `examen.ejecutar` (`certeza examen
--json`: siempre sobre una copia temporal de memoria/; la memoria real no cambia ni un byte)."""
from __future__ import annotations

import tempfile
from pathlib import Path

from certeza_app import motor_ref
from certeza_app.metodos import Contexto, serializable, sin_parametros


def resumen(ctx: Contexto, params: dict) -> dict:
    sin_parametros(params)
    m = motor_ref.para(ctx)
    salud = motor_ref.modulo("comandos.salud")
    with motor_ref.traducir(m):
        return serializable(salud.calcular(ctx.raiz))


def examen(ctx: Contexto, params: dict) -> dict:
    sin_parametros(params)
    m = motor_ref.para(ctx)
    ex = motor_ref.modulo("comandos.examen")
    with motor_ref.traducir(m), tempfile.TemporaryDirectory(prefix="certeza-examen-",
                                                             ignore_cleanup_errors=True) as tmp:
        res = serializable(ex.examinar(ctx.raiz, Path(tmp)))
    motor_ref.barrera(m, res)
    return res
