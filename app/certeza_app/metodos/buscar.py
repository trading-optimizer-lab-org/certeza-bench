"""Metodos `buscar.*`: ask con abstencion (recibo, a_fecha y capas como `mem.py ask`), search y expand.

Mismo orden que la CLI del motor: `a_fecha` responde con lo que decia la memoria ese dia; `recibo` anade la linea
[RECIBO] de la cita principal leida ahora del disco; sin ninguna de las dos, si el proyecto tiene capas
(memoria/.mem-config.json `capas`) se pregunta en todas. Todo pasa por la barrera de secretos antes de salir.
"""
from __future__ import annotations

from certeza_app import motor_ref
from certeza_app.metodos import (
    Contexto,
    ErrorMetodo,
    booleano,
    entero,
    fecha,
    lista_textos,
    permitir,
    serializable,
    texto,
)

ESTADOS = ("respuesta", "zona_gris", "sin_resultados", "premisa_desmentida", "no_consta")
BANDAS = ("FIRME", "VERIFICA", "NO CONSTA", "")


def _respuesta(out: dict) -> dict:
    estado = out.get("estado")
    banda = out.get("banda") or ""
    res = {"estado": estado if estado in ESTADOS else "sin_resultados", "banda": banda if banda in BANDAS else "",
           "ids": [str(i) for i in out.get("ids") or []], "texto": str(out.get("texto") or "")}
    for clave in ("pasaje", "seccion", "texto_zona_gris"):
        if isinstance(out.get(clave), str):
            res[clave] = out[clave]
    if "top" in out and (out["top"] is None or isinstance(out["top"], dict)):
        res["top"] = out["top"]
    if isinstance(out.get("candidatos"), list):
        res["candidatos"] = [c for c in out["candidatos"] if isinstance(c, dict)]
    abstencion = (out.get("meta") or {}).get("abstencion")
    if isinstance(abstencion, str) and abstencion:
        res["abstencion"] = abstencion
    return res


def ask(ctx: Contexto, params: dict) -> dict:
    permitir(params, ("q",), ("alt", "recibo", "a_fecha"))
    q = texto(params, "q", 500)
    alts = lista_textos(params, "alt", 5, 500)
    con_recibo = booleano(params, "recibo")
    a_fecha = fecha(params, "a_fecha")
    m = motor_ref.para(ctx)
    root = ctx.raiz
    with motor_ref.traducir(m):
        if a_fecha is not None:
            out = m.temporal_ask(root, q, a_fecha, alts=alts)
            res = _respuesta(out)
            res["a_fecha"] = out.get("a_fecha", a_fecha)
            res["motivos"] = [str(x) for x in out.get("motivos") or []]
        else:
            conf = {} if con_recibo else m.capa_config(root)
            if conf:
                out = m.capa_ask(root, q, alts=alts, conf=conf)
                res = _respuesta(out)
                res["capa"] = str(out.get("capa") or "")
                res["capas"] = [{"capa": c.get("capa"), "estado": c.get("estado"), "banda": c.get("banda") or "",
                                 "ids": list(c.get("ids") or []), "texto": c.get("texto") or ""}
                                for c in out.get("capas") or []]
            else:
                out = m.ask(root, q, alts=alts)
                res = _respuesta(out)
                if con_recibo:
                    res["recibo"] = m.recibo_de_ask(root, out)
    res = serializable(res)
    motor_ref.barrera(m, res)
    return res


def search(ctx: Contexto, params: dict) -> dict:
    permitir(params, ("q",), ("limite", "incluir_sustituidas"))
    q = texto(params, "q", 500)
    limite = entero(params, "limite", 1, 50, 5)
    sustituidas = booleano(params, "incluir_sustituidas")
    m = motor_ref.para(ctx)
    with motor_ref.traducir(m):
        resultados = m.search_docs(ctx.raiz, q, limit=limite, include_overturned=sustituidas)
        priv = m.capa_config(ctx.raiz).get("privada")
        if resultados and priv:
            resultados = [dict(r, capa="proyecto") for r in resultados]
        if priv and not priv.get("error"):  # capa privada: su propio indice; el id lleva el prefijo para expand
            resultados += [dict(r, id=f"privada:{r['id']}", capa="privada")
                           for r in m.search_docs(priv["carpeta"], q, limit=limite, include_overturned=sustituidas)]
    res = serializable({"resultados": [r for r in resultados if isinstance(r, dict)]})
    motor_ref.barrera(m, res)
    return res


def expand(ctx: Contexto, params: dict) -> dict:
    permitir(params, ("id",), ("q",))
    ident = texto(params, "id", 64)
    q = texto(params, "q", 500, defecto="")
    m = motor_ref.para(ctx)
    with motor_ref.traducir(m):
        capa, sin_capa = m.capa_separar_id(ident)
        if capa:
            conf = m.capa_config(ctx.raiz).get(capa)
            if not conf or conf.get("error"):
                raise ErrorMetodo("NO_EXISTE")
            if capa == "privada":
                cuerpo = _expandir(m, conf["carpeta"], sin_capa, q)
            else:
                try:
                    cuerpo = m.capa_equipo_expand(ctx.raiz, conf, sin_capa, q)
                except m.capa_NoDisponible as exc:
                    cuerpo = f"No disponible ({exc.motivo})."
            res = {"texto": m.capa_etiquetar(capa, cuerpo)}
        else:
            res = {"texto": _expandir(m, ctx.raiz, ident, q)}
    motor_ref.barrera(m, res)
    return res


def _expandir(m, root, ident: str, q: str) -> str:
    with m.Ctx(root) as c:
        doc, _ = m.get_doc(c, ident)
        if doc is None:
            raise ErrorMetodo("NO_EXISTE")
        return m.expand_ctx(c, ident, q)
