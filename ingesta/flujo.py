"""Orquestacion de `certeza ingerir` y `certeza consolidar` (sin modelos; el agente solo rellena resultado.json)."""
from __future__ import annotations

import json
import re
import time
from datetime import date
from pathlib import Path

from . import IngestaError, config_ingesta, dir_ingesta, escribir_bytes, slug
from . import escribir as _escribir
from .formatos import leer
from .limpieza import Limpiador, es_ruido
from .lotes import (cargar_entrada, conversaciones, guardar_entrada, listar, lote_consolidar, msg_json, nuevo_lote,
                    siguiente_id, trocear)
from .registro_msgs import Registro, asignar_claves, delta, nombre_fuente
from .verificacion import huella_archivo, revisar as revisar_fuentes


def _politica(anonimizar_pii: bool, conservar_pii: bool) -> dict:
    if anonimizar_pii and conservar_pii:
        raise IngestaError("--anonimizar-pii y --conservar-pii son contrarios: elige uno")
    return {"anonimizar_pii": bool(anonimizar_pii), "conservar_pii": bool(conservar_pii)}


def _leer_fuente(root: Path, ruta: Path, fuente: str = "", fecha: str = "") -> dict:
    lec = leer(ruta, fecha)
    nombre = slug(fuente, 40) if fuente else nombre_fuente(ruta, lec.formato, lec.meta)
    reg = Registro(root, nombre)
    cfg = reg.config()
    if lec.formato == "whatsapp" and cfg.get("orden_fecha") and cfg["orden_fecha"] != lec.meta.get("orden_fecha"):
        lec = leer(ruta, fecha, cfg["orden_fecha"])
    if cfg.get("formato") and cfg["formato"] != lec.formato:
        raise IngestaError(f"La fuente '{nombre}' se ingirio como {cfg['formato']} y esto es {lec.formato}: "
                           "usa --fuente con otro nombre")
    total = len(lec.mensajes)
    msgs = [m for m in lec.mensajes if not es_ruido(m.texto)]
    asignar_claves(msgs, nombre)
    nuevos, vistos = delta(reg, msgs)
    return {"lectura": lec, "fuente": nombre, "registro": reg, "mensajes": msgs, "nuevos": nuevos,
            "vistos": vistos, "ruido": total - len(msgs)}


def analizar(root: Path, ruta: Path, fuente: str = "", fecha: str = "", anonimizar_pii: bool = False,
             conservar_pii: bool = False) -> dict:
    """Solo lee: formato, mensajes, fechas, datos sensibles por tipo, delta, lotes y tokens estimados."""
    pol = _politica(anonimizar_pii, conservar_pii)
    ctx = _leer_fuente(root, Path(ruta), fuente, fecha)
    lim = Limpiador(seudonimos={}, **pol)
    for m in ctx["nuevos"]:
        lim.limpiar(m.texto)
    trozos = trocear(ctx["mensajes"], {m.clave for m in ctx["nuevos"]})
    fechas = [m.fecha for m in ctx["mensajes"]]
    chars = sum(len(m.texto) for msgs, ctxs in trozos for m in msgs + ctxs)
    lec = ctx["lectura"]
    return {
        "formato": lec.formato, "fuente": ctx["fuente"], "mensajes": len(ctx["mensajes"]), "ruido": ctx["ruido"],
        "desde": min(fechas)[:10] if fechas else "", "hasta": max(fechas)[:10] if fechas else "",
        "orden_fecha": lec.meta.get("orden_fecha", ""), "orden_ambiguo": bool(lec.meta.get("orden_ambiguo")),
        "nuevos": len(ctx["nuevos"]), "ya_vistos": ctx["vistos"], "lotes": len(trozos),
        "tokens_estimados": chars // 4, "sensibles": lim.informe(), "politica": pol,
        "conversaciones": len(conversaciones(ctx["mensajes"])),
    }


def _neutraliza(texto: str) -> str:
    return " / ".join(re.sub(r"^\s*#+", "", l).strip() for l in texto.split("\n") if l.strip())


def _con_confianza_doc(texto: str, confianza: str) -> str:
    """Encabezado `confianza:` de una transcripcion: se crea si falta y se respeta si ya lo tiene (M3)."""
    if not texto.startswith("---\n"):
        return f"---\nconfianza: {confianza}\n---\n" + texto
    fin = texto.find("\n---", 3)
    cab = texto[4:fin] if fin > 0 else ""
    if fin < 0 or re.search(r"(?m)^confianza[ \t]*:", cab):
        return texto
    return f"---\nconfianza: {confianza}\n" + texto[4:]


def _transcripcion(root: Path, fuente: str, msgs: list, limpios: dict[str, tuple[str, str, str]],
                   confianza: str = "") -> dict[str, bytes]:
    """Transcripcion limpia por mes en memoria/documentos/ingesta/. Es contenido externo: en cuarentena salvo
    `confianza="verificada"` pedido expresamente."""
    confianza = _escribir.confianza_ingesta(confianza)
    plan: dict[str, bytes] = {}
    por_mes: dict[str, list] = {}
    for m in msgs:
        por_mes.setdefault(m.fecha[:7], []).append(m)
    for mes, lista in sorted(por_mes.items()):
        rel = f"memoria/documentos/ingesta/{fuente}/{mes}.md"
        p = root / rel
        previo = p.read_text(encoding="utf-8") if p.is_file() else f"# Transcripcion de {fuente} ({mes})\n"
        if confianza == "cuarentena":
            previo = _con_confianza_doc(previo, confianza)
        bloques = []
        for conv in conversaciones(lista):
            cab = f"## {conv[0].fecha[:10]} conversacion de las {conv[0].fecha[11:16]}"
            if limpios[conv[0].clave][2]:
                cab += f": {_neutraliza(limpios[conv[0].clave][2])}"
            lineas = [cab] + [f"- {m.fecha[11:16]} {_neutraliza(limpios[m.clave][1])}: "
                              f"{_neutraliza(limpios[m.clave][0])}" for m in conv]
            bloques.append("\n".join(lineas))
        plan[rel] = (previo.rstrip("\n") + "\n\n" + "\n\n".join(bloques) + "\n").encode("utf-8")
    return plan


def preparar(root: Path, ruta: Path, modo: str = "agente", guardar_transcripcion: bool = False,
             conservar_pii: bool = False, anonimizar_pii: bool = False, dry_run: bool = False, fuente: str = "",
             fecha: str = "", confianza: str = "") -> dict:
    """Limpia y trocea solo los mensajes nuevos. Modo agente: lotes para el consolidador. Modo sin-llm: solo la
    transcripcion limpia (implica --guardar-transcripcion), en cuarentena salvo `confianza="verificada"`."""
    if modo not in ("agente", "sin-llm"):
        raise IngestaError(f"--modo no valido: {modo} (agente o sin-llm)")
    root = Path(root).resolve()
    if not (root / "memoria").is_dir():
        raise IngestaError(f"{root} no tiene memoria/ (monta la memoria antes)")
    with _escribir._motor().lock_for(root, "ingesta", timeout=120.0):
        return _preparar(root, Path(ruta), modo, guardar_transcripcion, conservar_pii, anonimizar_pii, dry_run,
                         fuente, fecha, confianza)


def _preparar(root: Path, ruta: Path, modo: str, guardar_transcripcion: bool, conservar_pii: bool,
              anonimizar_pii: bool, dry_run: bool, fuente: str, fecha: str, confianza: str = "") -> dict:
    pol = _politica(anonimizar_pii, conservar_pii)
    transcribir = guardar_transcripcion or modo == "sin-llm"
    ctx = _leer_fuente(root, Path(ruta), fuente, fecha)
    reg: Registro = ctx["registro"]
    nombre = ctx["fuente"]
    lec = ctx["lectura"]
    seud = reg.seudonimos()
    lim = Limpiador(seudonimos=seud, **pol)
    limpios: dict[str, tuple[str, str, str]] = {}  # clave -> (texto, autor, asunto) limpios

    def limpio(m) -> tuple[str, str, str]:
        if m.clave not in limpios:
            limpios[m.clave] = (lim.limpiar(m.texto), lim.limpiar(m.autor), lim.limpiar(m.asunto) if m.asunto else "")
        return limpios[m.clave]

    nuevas = {m.clave for m in ctx["nuevos"]}
    lotes = []
    if modo == "agente" and nuevas:
        trozos = trocear(ctx["mensajes"], nuevas)
        ids = siguiente_id(root, nombre, len(trozos))
        for lote_id, (msgs, contexto) in zip(ids, trozos):
            lotes.append(nuevo_lote(lote_id, nombre, lec.formato, [msg_json(m, *limpio(m)) for m in msgs],
                                    [msg_json(m, *limpio(m)) for m in contexto], pol))
    for m in ctx["nuevos"]:
        limpio(m)
    plan = _transcripcion(root, nombre, ctx["nuevos"], limpios, confianza) if transcribir and nuevas else {}
    informe = {
        "fuente": nombre, "formato": lec.formato, "modo": modo, "nuevos": len(nuevas), "ya_vistos": ctx["vistos"],
        "ruido": ctx["ruido"], "lotes": [l["lote"] for l in lotes],
        "tokens_estimados": sum(l["tokens_estimados"] for l in lotes), "transcripcion": sorted(plan),
        "sensibles": lim.informe(), "dry_run": dry_run, "politica": pol,
    }
    if dry_run or not nuevas:
        return informe
    # F45: ruta, bytes y sha256 de esta version de la fuente (local); las notas que salgan de ella los llevan en
    # `fuente_sha:` para avisar con [REVISAR] si la fuente cambia despues.
    reg.guardar_config({"formato": lec.formato, "orden_fecha": lec.meta.get("orden_fecha", ""),
                        "archivo": lec.meta.get("archivo", ""), "politica": pol, **huella_archivo(ruta)})
    reg.guardar_seudonimos(seud)
    por_clave = {m.clave: m for m in ctx["nuevos"]}
    for l in lotes:
        guardar_entrada(root, l)
        reg.marcar([por_clave[m["id"]] for m in l["mensajes"]], l["lote"])
    if not lotes:
        reg.marcar(ctx["nuevos"], "transcripcion")
    if plan:
        for rel, data in plan.items():
            escribir_bytes(root / rel, data)
        _escribir._motor().build_index(root)
    return informe


def estado(root: Path) -> dict:
    root = Path(root).resolve()
    cfg = config_ingesta(root)
    fuentes = []
    base = dir_ingesta(root) / "fuentes"
    if base.is_dir():
        for d in sorted(p for p in base.iterdir() if p.is_dir()):
            reg = Registro(root, d.name)
            a, b = reg.rango()
            fuentes.append({"fuente": d.name, "mensajes": reg.total(), "desde": a[:10], "hasta": b[:10],
                            "formato": reg.config().get("formato", "")})
    lotes = listar(root)
    por_estado: dict[str, int] = {}
    for l in lotes:
        por_estado[l["estado"]] = por_estado.get(l["estado"], 0) + 1
    rechazos = dir_ingesta(root) / "rechazos.jsonl"
    return {"modo": cfg["modo"], "fuentes": fuentes, "lotes": lotes, "lotes_por_estado": por_estado,
            "hechos": len(_escribir.cargar_registro(root)),
            "rechazos": sum(1 for l in rechazos.read_text(encoding="utf-8").split("\n") if l.strip())
            if rechazos.is_file() else 0}


# --------------------------------------------------------------------------- consolidar (auto-hidratacion)
def carpeta_claude(root: Path) -> Path:
    return Path.home() / ".claude" / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(root))


def _cwd_codex(p: Path) -> str:
    try:
        with open(p, encoding="utf-8", errors="replace") as fh:
            for _ in range(5):
                linea = fh.readline()
                if '"session_meta"' in linea:
                    payload = json.loads(linea).get("payload") or {}
                    return str(payload.get("cwd") or "")
    except (OSError, ValueError, AttributeError):
        return ""
    return ""


def _misma_ruta(a: str, b: Path) -> bool:
    try:
        return Path(a).resolve() == b.resolve()
    except (OSError, ValueError):
        return False


def sesiones_recientes(root: Path, dias: int = 14, extra: list[str] | None = None, maximo: int = 20) -> list[Path]:
    """Sesiones de Claude Code, Codex y carpetas extra (`ingesta.sesiones`) de este proyecto tocadas en `dias`."""
    root = Path(root).resolve()
    limite = time.time() - dias * 86400
    cands: list[Path] = []
    cl = carpeta_claude(root)
    if cl.is_dir():
        cands += list(cl.glob("*.jsonl"))
    codex = Path.home() / ".codex" / "sessions"
    if codex.is_dir():
        for p in codex.rglob("rollout-*.jsonl"):
            if p.stat().st_mtime >= limite and _misma_ruta(_cwd_codex(p), root):
                cands.append(p)
    for d in extra or []:
        dd = Path(d) if Path(d).is_absolute() else root / d
        if dd.is_dir():
            cands += list(dd.glob("*.jsonl"))
    vistas = sorted({p for p in cands if p.is_file() and p.stat().st_mtime >= limite},
                    key=lambda p: (-p.stat().st_mtime, str(p)))
    return vistas[:maximo]


def consolidar(root: Path, preparar_lotes: bool = False, aplicar: str = "", dry_run: bool = False,
               disparo: str = "", hoy: date | None = None, confianza: str = "") -> dict:
    root = Path(root).resolve()
    if aplicar:
        return _escribir.aplicar(root, aplicar, dry_run=dry_run, confianza=confianza)
    cfg = config_ingesta(root)
    hoy = hoy or date.today()
    if disparo:
        if disparo != cfg["modo"]:
            return {"omitido": True, "motivo": f"ingesta.modo es '{cfg['modo']}', no '{disparo}'"}
        preparar_lotes = True
    sesiones = []
    for p in sesiones_recientes(root, int(cfg["dias"]), cfg.get("sesiones") or []):
        try:
            ctx = _leer_fuente(root, p)
        except IngestaError as exc:
            sesiones.append({"archivo": p.name, "error": str(exc)})
            continue
        sesiones.append({"archivo": p.name, "ruta": str(p), "fuente": ctx["fuente"], "nuevos": len(ctx["nuevos"])})
    con_nuevos = [s for s in sesiones if s.get("nuevos")]
    if disparo == "umbral" and len(con_nuevos) < int(cfg["umbral"]):
        return {"omitido": True, "motivo": f"{len(con_nuevos)} sesiones con mensajes nuevos; umbral {cfg['umbral']}"}
    lim = Limpiador()
    from .lotes import candidatos_duplicados, notas_para_revisar
    revisar = notas_para_revisar(root, hoy)
    # F45: notas cuya fuente cambio desde que se consolidaron. Solo se senalan [REVISAR]: nunca se reescriben.
    fuente_cambiada = revisar_fuentes(root)
    nombres = [r["nota"] for r in revisar]
    nombres += [r["nota"] for r in fuente_cambiada if r["nota"] not in nombres]
    informe = {"modo": cfg["modo"], "sesiones": sesiones, "revisar": nombres, "fuente_cambiada": fuente_cambiada,
               "duplicados": candidatos_duplicados(root),
               "pendientes": [l["lote"] for l in listar(root) if l["estado"] != "aplicado"],
               "lotes_creados": [], "dry_run": dry_run}
    if not preparar_lotes:
        return informe
    for s in con_nuevos:
        inf = preparar(root, Path(s["ruta"]), dry_run=dry_run)
        informe["lotes_creados"] += inf["lotes"]
    pendiente = [x for x in informe["pendientes"] if x.startswith("consolidar-")]
    lote_id = siguiente_id(root, "consolidar")[0]
    lote = None if pendiente else lote_consolidar(root, lote_id, hoy, lim.limpiar)
    if lote:
        if not dry_run:
            guardar_entrada(root, lote)
        informe["lotes_creados"].append(lote_id)
    return informe


__all__ = ["analizar", "preparar", "estado", "consolidar", "sesiones_recientes", "carpeta_claude", "cargar_entrada"]
