"""Metodos de privacidad comprobable: `privacidad.estado|fijar`, `accesos.listar` e `informe.aepd`.

- estado y fijar son `certeza politica ver|fijar` (motor/politica.py y comandos/politica.py). Bajar de nivel pide
  `confirmar_bajada`; subir es inmediato y este proceso pasa ya al modo nuevo (nunca se relaja mientras viva).
- accesos lee memoria/.mem/accesos.jsonl sin seguir enlaces: solo las claves del contrato (huella de los
  argumentos, nunca su texto). Un cliente autodeclarado que parezca una clave se vacia.
- informe.aepd rellena plantilla/informe-aepd.md con `comandos.informe.hechos`, como `certeza informe aepd`.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import stat

from certeza_app import motor_ref
from certeza_app.metodos import (
    Contexto,
    ErrorMetodo,
    booleano,
    entero,
    opcion,
    permitir,
    serializable,
    sin_parametros,
)
from certeza_app.rutas import _es_enlace

MODOS = ("air-gapped", "privado", "equipo")
_RIGOR = {"equipo": 0, "privado": 1, "air-gapped": 2}
MAX_LEIDO_ACCESOS = 8 * 1024 * 1024
CLAVES_ACCESO = ("ts", "herramienta", "cliente", "cliente_fiable", "resultado", "huella", "ms")


def estado(ctx: Contexto, params: dict) -> dict:
    sin_parametros(params)
    m = motor_ref.para(ctx)
    inf = m.politica_informe(ctx.raiz)
    claves = ("modo", "modo_proyecto", "origen", "variable", "backends_permitidos", "guarda_activa",
              "guarda_necesaria")
    return serializable({k: inf.get(k) for k in claves})


def fijar(ctx: Contexto, params: dict) -> dict:
    permitir(params, ("modo",), ("confirmar_bajada",))
    modo = opcion(params, "modo", MODOS)
    confirmar = booleano(params, "confirmar_bajada")
    m = motor_ref.para(ctx)
    actual, _ = m.politica_modo_proyecto(ctx.raiz)
    if _RIGOR[modo] < _RIGOR.get(actual, 2) and not confirmar:
        raise ErrorMetodo("CONFIRMACION_NECESARIA", modo_actual=actual)
    politica = motor_ref.modulo("comandos.politica")
    salida = io.StringIO()
    with motor_ref.traducir(m), contextlib.redirect_stdout(salida):
        codigo = politica._fijar(m, ctx.raiz, modo, True)
    if codigo != 0:
        raise RuntimeError("POLITICA_NO_FIJADA")  # config danado: no se pisa (sale como ERROR_INTERNO)
    res = json.loads(salida.getvalue().strip().splitlines()[-1])
    m.politica_activar(ctx.raiz)  # si el modo sube, este proceso lo aplica ya
    return {"privacidad": res["privacidad"], "modo_efectivo": res["modo_efectivo"]}


def _leer_accesos(ruta) -> bytes:
    try:
        st = os.lstat(ruta)
    except FileNotFoundError:
        return b""
    if _es_enlace(st) or not stat.S_ISREG(st.st_mode) or st.st_nlink > 1:
        return b""
    with open(ruta, "rb") as f:
        if st.st_size > MAX_LEIDO_ACCESOS:
            f.seek(st.st_size - MAX_LEIDO_ACCESOS)
            f.readline()  # la primera linea puede salir cortada
        return f.read(MAX_LEIDO_ACCESOS)


def _acceso(linea: bytes):
    try:
        reg = json.loads(linea.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None
    if not isinstance(reg, dict) or any(k not in reg for k in CLAVES_ACCESO):
        return None
    tipos = {"ts": str, "herramienta": str, "cliente": str, "resultado": str, "huella": str}
    if any(not isinstance(reg[k], t) for k, t in tipos.items()) or not isinstance(reg["cliente_fiable"], bool):
        return None
    if isinstance(reg["ms"], bool) or not isinstance(reg["ms"], (int, float)):
        return None
    out = {k: reg[k] for k in CLAVES_ACCESO}
    out["herramienta"], out["cliente"] = out["herramienta"][:64], out["cliente"][:64]
    return out


def accesos(ctx: Contexto, params: dict) -> dict:
    permitir(params, (), ("limite",))
    limite = entero(params, "limite", 1, 1000, 100)
    m = motor_ref.para(ctx)
    lista = []
    for linea in reversed(_leer_accesos(ctx.memoria / ".mem" / "accesos.jsonl").splitlines()):
        reg = _acceso(linea) if linea.strip() else None
        if reg is None:
            continue
        if m.secret_lines(reg["cliente"]):
            reg["cliente"] = ""
        lista.append(reg)
        if len(lista) >= limite:
            break
    return {"accesos": lista}


def informe_aepd(ctx: Contexto, params: dict) -> dict:
    sin_parametros(params)
    m = motor_ref.para(ctx)
    informe = motor_ref.modulo("comandos.informe")
    registro = motor_ref.modulo("registro")
    with motor_ref.traducir(m):
        plantilla = (registro.PLANTILLA / "informe-aepd.md").read_text(encoding="utf-8")
        datos = informe.hechos(ctx.raiz)
    fuentes = informe.RE_FUENTE.findall(plantilla)
    texto_ = informe.RE_CAMPO.sub(lambda x: str(datos.get(x.group(1), x.group(0))), plantilla)
    res = serializable({"tipo": "aepd", "hechos": datos, "fuentes": fuentes, "texto": texto_})
    motor_ref.barrera(m, res)
    return res
