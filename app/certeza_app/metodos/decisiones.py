"""Metodos `decisiones.*`: linea temporal de decisiones con su cadena de sustituciones, procedencia y confianza.

Escribir va siempre por `add_decision` del motor (lo mismo que `mem.py decide` y `supersede`): nunca se edita
decisiones.jsonl como texto. Lo que escribe la persona desde la app entra con su autor (user.name de Git o el
usuario del sistema) y canal `consola`, la interfaz humana local que admite el esquema de procedencia.
"""
from __future__ import annotations

from certeza_app import motor_ref
from certeza_app.metodos import (
    Contexto,
    ErrorMetodo,
    permitir,
    serializable,
    sin_parametros,
    texto,
)

def _cadena(por_id: dict, rid: str) -> list[str]:
    """Ids de la cadena de sustituciones de `rid`, de la mas antigua a la vigente."""
    atras, vistos, cur = [], {rid}, rid
    while (ant := str(por_id[cur].get("supersedes") or "")) and ant in por_id and ant not in vistos:
        atras.append(ant)
        vistos.add(ant)
        cur = ant
    delante, cur = [], rid
    while (sig := str(por_id[cur].get("superseded_by") or "")) and sig in por_id and sig not in vistos:
        delante.append(sig)
        vistos.add(sig)
        cur = sig
    return [*reversed(atras), rid, *delante]


def resueltas(m, root) -> list[dict]:
    """Decisiones resueltas (la ultima linea de cada id gana) con el formato de GET /v1/decisiones y, ademas,
    `anulada`, `cadena`, `responde_a` y `referencias`."""
    raw, _ = m.read_decisions_raw(root)
    registros = m.resolve_decisions(raw)[0]
    por_id = {r["id"]: r for r in registros}
    out = []
    for rec in registros:
        confianza = m.procedencia_confianza(rec.get("confianza"))
        sustituida = rec.get("status") == "overturned"
        anulada = sustituida and not rec.get("superseded_by") and bool(rec.get("anulada"))
        if sustituida:
            estado = "sustituida"
        else:
            estado = "cuarentena" if confianza == "cuarentena" else "vigente"
        proc = rec.get("procedencia")
        conf = rec.get("confirmacion")
        out.append({
            "id": rec["id"], "fecha": str(rec.get("date") or ""), "titulo": str(rec.get("title") or ""),
            "decision": str(rec.get("decision") or ""), "motivo": str(rec.get("why") or ""),
            "descartado": str(rec.get("discarded") or ""), "estado": estado, "confianza": confianza,
            "sustituye": str(rec.get("supersedes") or ""), "sustituida_por": str(rec.get("superseded_by") or ""),
            "procedencia": proc if isinstance(proc, dict) else None,
            "confirmacion": conf if isinstance(conf, dict) else None,
            "anulada": anulada, "cadena": _cadena(por_id, rec["id"]),
            "responde_a": str(rec.get("responde_a") or ""),
            "referencias": [str(p) for p in rec.get("referenced_paths") or []],
        })
    return out


def listar(ctx: Contexto, params: dict) -> dict:
    sin_parametros(params)
    m = motor_ref.para(ctx)
    with motor_ref.traducir(m):
        res = serializable({"decisiones": resueltas(m, ctx.raiz)})
    motor_ref.barrera(m, res)
    return res


def _guardar(ctx: Contexto, params: dict, sustituye: str = "") -> dict:
    datos = {"titulo": texto(params, "titulo", 120), "decision": texto(params, "decision", 800),
             "motivo": texto(params, "motivo", 400, defecto=""), "descartado": texto(params, "descartado", 400, defecto=""),
             "responde_a": texto(params, "responde_a", 400, defecto=""), "clave": texto(params, "clave", 64, defecto="")}
    m = motor_ref.para(ctx)
    if m.secret_lines("\n".join(datos.values())):
        raise ErrorMetodo("SECRETO_BLOQUEADO")
    with motor_ref.traducir(m):
        if sustituye:
            previa = next((d for d in resueltas(m, ctx.raiz) if d["id"] == sustituye), None)
            if previa is None:
                raise ErrorMetodo("NO_EXISTE")
            if previa["estado"] == "sustituida":
                raise ErrorMetodo("CONFLICTO", vigente=previa["cadena"][-1])
        autor = m.procedencia_confirmador(ctx.raiz)
        rec = m.add_decision(ctx.raiz, datos["titulo"], datos["decision"], discarded=datos["descartado"],
                             why=datos["motivo"], supersedes=sustituye, responde_a=datos["responde_a"],
                             clave=datos["clave"], procedencia={"autor": autor, "canal": "consola"})
    return {"id": rec["id"], "reutilizada": bool(rec.get("reutilizada")),
            "confianza": m.procedencia_confianza(rec.get("confianza"))}


def decidir(ctx: Contexto, params: dict) -> dict:
    permitir(params, ("titulo", "decision"), ("motivo", "descartado", "responde_a", "clave"))
    return _guardar(ctx, params)


def sustituir(ctx: Contexto, params: dict) -> dict:
    permitir(params, ("sustituye", "titulo", "decision"), ("motivo", "descartado", "responde_a"))
    return _guardar(ctx, params, texto(params, "sustituye", 64))
