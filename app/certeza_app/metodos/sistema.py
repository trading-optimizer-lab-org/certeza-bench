"""Metodos `sistema.*`: que version corre, con que privacidad y que metodos hay. No cargan el motor."""
from __future__ import annotations

import json
import os
import platform
import stat

from certeza_app import __version__
from certeza_app.metodos import Contexto, sin_parametros

# Misma regla que motor/politica.py (app/tests comprueba que no se separan): clave `privacidad` de
# memoria/.mem-config.json; si falta, `privado`; un valor desconocido o un config danado valen `air-gapped`
# (falla cerrado); CERTEZA_PRIVACIDAD solo puede endurecer el modo.
MODOS = ("air-gapped", "privado", "equipo")
POR_DEFECTO = "privado"
VARIABLE = "CERTEZA_PRIVACIDAD"
_RIGOR = {"equipo": 0, "privado": 1, "air-gapped": 2}
MAX_CONFIG = 64 * 1024


def mas_estricto(*modos) -> str:
    vistos = [str(m).strip().lower() for m in modos if m is not None and str(m).strip()]
    if not vistos:
        return POR_DEFECTO
    if any(m not in _RIGOR for m in vistos):
        return "air-gapped"
    return max(vistos, key=_RIGOR.__getitem__)


def modo_proyecto(ctx: Contexto) -> tuple[str, str]:
    ruta = ctx.memoria / ".mem-config.json"
    try:
        st = os.lstat(ruta)
    except FileNotFoundError:
        return POR_DEFECTO, "por defecto"
    except OSError:
        return "air-gapped", "config danado"
    if not stat.S_ISREG(st.st_mode) or st.st_size > MAX_CONFIG:
        return "air-gapped", "config danado"
    try:
        cfg = json.loads(ruta.read_bytes().decode("utf-8-sig"))
    except (OSError, ValueError):
        return "air-gapped", "config danado"
    if not isinstance(cfg, dict):
        return "air-gapped", "config danado"
    valor = cfg.get("privacidad")
    if valor is None or (isinstance(valor, str) and not valor.strip()):
        return POR_DEFECTO, "por defecto"
    if isinstance(valor, str) and valor.strip().lower() in MODOS:
        return valor.strip().lower(), "proyecto"
    return "air-gapped", "valor desconocido"


def privacidad(ctx: Contexto) -> dict:
    modo_p, origen = modo_proyecto(ctx)
    modo = mas_estricto(modo_p, os.environ.get(VARIABLE))
    return {"modo": modo, "origen": origen if modo == modo_p else VARIABLE}


def info(ctx: Contexto, params: dict) -> dict:
    from certeza_app.metodos import METODOS_PERMITIDOS

    sin_parametros(params)
    return {
        "version": __version__,
        "python_version": platform.python_version(),
        "privacidad": privacidad(ctx),
        "proyecto": {"nombre": ctx.raiz.name, "carpeta": str(ctx.raiz)},
        "metodos_disponibles": sorted(METODOS_PERMITIDOS),
    }


def ping(ctx: Contexto, params: dict) -> dict:
    sin_parametros(params)
    return {"ok": True}
