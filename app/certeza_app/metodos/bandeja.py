"""Metodos `bandeja.*`: revisar lo que entro sin confirmar (cuarentena) y las notas que piden [REVISAR].

- listar: decisiones vigentes en cuarentena y notas en cuarentena o [REVISAR] (mas de DIAS_CADUCA dias sin
  confirmar o fuente cambiada), con procedencia, fecha, fuente y avisos de datos personales (solo tipo y linea,
  nunca el valor).
- aprobar: `confirm` real del motor (procedencia_confirmar_decision / confirm_note): anota quien y cuando.
- rechazar: nada se borra de golpe. Una nota se mueve a memoria/.mem/papelera-bandeja/; una decision se anula con
  `anular_decisiones` (anade una linea, nunca edita las anteriores) y su ultimo registro se copia a la papelera.
  Cada rechazo deja una linea en la papelera (registro.jsonl) y lo que lleva mas de 30 dias se purga.
"""
from __future__ import annotations

import datetime
import hashlib
import json
import os
import re
import secrets
import stat
from pathlib import Path

from certeza_app import motor_ref
from certeza_app.metodos import (
    Contexto,
    ErrorMetodo,
    ErrorParametros,
    serializable,
    sin_parametros,
    texto,
)
from certeza_app.metodos.decisiones import resueltas
from certeza_app.metodos.notas import a_texto, arbol, etag_de, leer_bytes
from certeza_app.rutas import RutaInvalida, _es_enlace, resolver

PAPELERA = "papelera-bandeja"
REGISTRO = "registro.jsonl"
RETENCION_DIAS = 30
_SELLO = re.compile(r"^(\d{8}T\d{6})")
# Un id de decision llega de decisiones.jsonl (Git, nube, paquetes): nunca puede llevar separadores, unidades,
# "..", caracteres de control ni los que Windows prohibe en un nombre (A1).
_ID_PROHIBIDO = re.compile(r'[/\\:<>"|?*\x00-\x1f\x7f]|\.\.')


def nombre_papelera(sello: str, id_dec: str) -> str:
    """Nombre del archivo de una decision rechazada: solo el sello y un hash del id, nunca el id en bruto."""
    return f"{sello}-{hashlib.sha256(id_dec.encode('utf-8')).hexdigest()[:16]}.json"


def _uno(params: dict) -> str:
    """Exactamente uno de `id` (decision) o `ruta` (nota), y como mucho `motivo`."""
    claves = set(params) - {"motivo"}
    if claves - {"id", "ruta"}:
        raise ErrorParametros("PARAMETRO_DESCONOCIDO")
    if len(claves) != 1:
        raise ErrorParametros("PARAMETRO_INVALIDO")
    return claves.pop()


def _avisos_pii(m, texto_: str) -> list[dict]:
    return [{"linea": n, "tipo": t} for n, t in m.privacidad_hallazgos(texto_)]


def pendientes(ctx: Contexto, m) -> dict:
    decisiones = []
    for d in resueltas(m, ctx.raiz):
        if d["estado"] != "cuarentena":
            continue
        proc = d["procedencia"] or {}
        cuerpo = "\n".join((d["titulo"], d["decision"], d["motivo"], d["descartado"]))
        decisiones.append(dict(d, autor=str(proc.get("autor") or ""), agente=str(proc.get("agente") or ""),
                               modelo=str(proc.get("modelo") or ""), canal=str(proc.get("canal") or ""),
                               avisos_pii=_avisos_pii(m, cuerpo)))
    notas = []
    for n in arbol(ctx, m):
        if n["tipo"] != "nota" or "confianza" not in n:
            continue
        motivos = (["cuarentena"] if n["confianza"] == "cuarentena" else []) + (["revisar"] if n["revisar"] else [])
        if not motivos:
            continue
        try:
            pii = _avisos_pii(m, a_texto(leer_bytes(resolver(ctx.memoria, n["ruta"]), None)))
        except (ErrorMetodo, RutaInvalida, OSError):
            continue
        notas.append({
            "ruta": n["ruta"], "etag": n["etag"], "actualizado": n["actualizado"], "motivos": motivos,
            "confianza": n["confianza"], "fecha": n["confirmada"], "fuente": n["fuente"],
            "procedencia": {"autor": n["autor"], "agente": n["agente"], "modelo": n["modelo"]},
            "autor": n["autor"], "agente": n["agente"], "modelo": n["modelo"], "avisos_pii": pii,
        })
    return {"decisiones": decisiones, "notas": notas}


def listar(ctx: Contexto, params: dict) -> dict:
    sin_parametros(params)
    m = motor_ref.para(ctx)
    with motor_ref.traducir(m):
        res = serializable(pendientes(ctx, m))
    motor_ref.barrera(m, res)
    return res


def _decision(m, ctx: Contexto, rid) -> dict:
    if not isinstance(rid, str) or not 1 <= len(rid) <= 64 or _ID_PROHIBIDO.search(rid):
        raise ErrorParametros("PARAMETRO_INVALIDO")
    d = next((x for x in resueltas(m, ctx.raiz) if x["id"] == rid), None)
    if d is None:
        raise ErrorMetodo("NO_EXISTE")
    return d


def _nota(ctx: Contexto, ruta) -> Path:
    destino = resolver(ctx.memoria, ruta)
    if not ruta.startswith("notas/") or not ruta.lower().endswith(".md"):
        raise ErrorParametros("PARAMETRO_INVALIDO")  # confirm solo trabaja con notas .md de memoria/notas
    leer_bytes(destino, None)  # NO_EXISTE si falta; nunca sigue un enlace
    return destino


def aprobar(ctx: Contexto, params: dict) -> dict:
    clave = _uno(params)
    if "motivo" in params:
        raise ErrorParametros("PARAMETRO_DESCONOCIDO")
    m = motor_ref.para(ctx)
    with motor_ref.traducir(m):
        if clave == "id":
            d = _decision(m, ctx, params["id"])
            m.procedencia_confirmar_decision(ctx.raiz, d["id"])
            return {"id": d["id"], "confirmada": True}
        destino = _nota(ctx, params["ruta"])
        try:
            m.confirm_note(ctx.raiz, str(destino))
        except PermissionError:
            raise ErrorParametros("PARAMETRO_INVALIDO") from None
        return {"ruta": params["ruta"], "confirmada": True, "etag": etag_de(leer_bytes(destino, None))}


# ---------------------------------------------------------------------
# Papelera de la bandeja
# ---------------------------------------------------------------------
def _carpeta_segura(p: Path) -> None:
    try:
        st = os.lstat(p)
    except FileNotFoundError:
        os.mkdir(p)
        st = os.lstat(p)
    if _es_enlace(st) or not stat.S_ISDIR(st.st_mode):
        raise RutaInvalida("RUTA_ENLACE")


def papelera(ctx: Contexto) -> Path:
    _carpeta_segura(ctx.memoria / ".mem")
    p = ctx.memoria / ".mem" / PAPELERA
    _carpeta_segura(p)
    return p


def purgar(carpeta: Path, ahora: datetime.datetime) -> int:
    """Borra lo que lleva mas de RETENCION_DIAS en la papelera (por el sello del nombre). El registro se queda."""
    limite = ahora - datetime.timedelta(days=RETENCION_DIAS)
    n = 0
    for e in os.scandir(carpeta):
        m = _SELLO.match(e.name)
        if not m or not e.is_file(follow_symlinks=False):
            continue
        try:
            sello = datetime.datetime.strptime(m.group(1), "%Y%m%dT%H%M%S").replace(tzinfo=datetime.timezone.utc)
        except ValueError:
            continue
        if sello < limite:
            os.unlink(e.path)
            n += 1
    return n


def _apuntar(carpeta: Path, linea: dict) -> None:
    datos = (json.dumps(linea, ensure_ascii=False, sort_keys=True) + "\n").encode("utf-8")
    ruta = carpeta / REGISTRO
    if os.path.lexists(ruta):
        st = os.lstat(ruta)
        if _es_enlace(st) or not stat.S_ISREG(st.st_mode):
            raise RutaInvalida("RUTA_ENLACE")
    fd = os.open(ruta, os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, "O_BINARY", 0), 0o600)
    try:
        os.write(fd, datos)
    finally:
        os.close(fd)


def rechazar(ctx: Contexto, params: dict) -> dict:
    clave = _uno(params)
    motivo = texto(params, "motivo", 400, minimo=0, defecto="")
    m = motor_ref.para(ctx)
    if m.secret_lines(motivo):
        raise ErrorMetodo("SECRETO_BLOQUEADO")
    ahora = datetime.datetime.now(datetime.timezone.utc)
    sello = ahora.strftime("%Y%m%dT%H%M%S") + f"-{ahora.microsecond:06d}-{secrets.token_hex(2)}"
    with motor_ref.traducir(m):
        if clave == "id":
            d = _decision(m, ctx, params["id"])
            if d["estado"] != "cuarentena":
                raise ErrorMetodo("CONFLICTO")  # la bandeja solo rechaza lo que esta en cuarentena
            carpeta = papelera(ctx)
            purgar(carpeta, ahora)
            raw, _ = m.read_decisions_raw(ctx.raiz)
            ultimo = next(r for r in reversed(raw) if r["id"] == d["id"])
            archivo = nombre_papelera(sello, d["id"])
            destino = carpeta / archivo
            if destino.resolve().parent != carpeta.resolve():
                raise RutaInvalida("RUTA_FUERA")
            destino.write_bytes((json.dumps(ultimo, ensure_ascii=False, indent=1) + "\n").encode("utf-8"))
            m.anular_decisiones(ctx.raiz, [d["id"]], "rechazada en la bandeja" + (f": {motivo}" if motivo else ""))
            _apuntar(carpeta, {"fecha": ahora.strftime("%Y-%m-%dT%H:%M:%SZ"), "tipo": "decision", "id": d["id"],
                               "archivo": archivo, "motivo": motivo, "retencion_dias": RETENCION_DIAS})
            return {"rechazada": True, "id": d["id"]}
        ruta = params["ruta"]
        destino = _nota(ctx, ruta)
        if not any(n["ruta"] == ruta for n in pendientes(ctx, m)["notas"]):
            raise ErrorMetodo("CONFLICTO")  # ni en cuarentena ni [REVISAR]: no esta en la bandeja
        carpeta = papelera(ctx)
        purgar(carpeta, ahora)
        with m.lock_for(ctx.raiz, "datos", timeout=10.0):
            sha = etag_de(leer_bytes(destino, None))[7:]
            archivo = f"{sello}-{sha[:8]}-{destino.name}"
            os.replace(destino, carpeta / archivo)
        _apuntar(carpeta, {"fecha": ahora.strftime("%Y-%m-%dT%H:%M:%SZ"), "tipo": "nota", "ruta": ruta,
                           "archivo": archivo, "sha256": sha, "motivo": motivo, "retencion_dias": RETENCION_DIAS})
        m.build_index(ctx.raiz)
        return {"rechazada": True, "ruta": ruta}
