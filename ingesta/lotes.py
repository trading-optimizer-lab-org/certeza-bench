"""Lotes acotados para el consolidador (el agente) y lotes de mantenimiento para `consolidar`.

Un lote vive en memoria/.mem/ingesta/lotes/<lote>/:
  entrada.json      mensajes limpios a extraer + contexto de solo lectura + esquema de salida
  resultado.json    lo escribe el agente (hechos en JSON cerrado)
  manifiesto.json   lo escribe `aplicar` (archivos tocados, decisiones creadas); con snapshot/ permite deshacer
"""
from __future__ import annotations

import re
from datetime import date, datetime
from pathlib import Path

from . import IngestaError, dir_ingesta, escribir_json, leer_json, slug
from .formatos import Mensaje

MAX_MSGS = 150
MAX_CHARS = 24000
PAUSA_HORAS = 6
CONTEXTO = 8
TIPOS = ("dato", "decision", "tarea", "preferencia")

INSTRUCCIONES = (
    "Lee 'mensajes' (el contexto es solo para entender: no extraigas de ahi salvo para citar). Devuelve un JSON en "
    "'resultado.json' de esta carpeta con {\"lote\": \"<id>\", \"hechos\": [...]}. Cada hecho: tema (nota, corto), "
    "entidad y atributo (que cosa y que dato), valor (literal, con sus cifras tal cual), texto (una frase completa "
    "y autonoma, sin 'hoy', 'ayer' ni 'manana': usa fechas AAAA-MM-DD), desde (AAAA-MM-DD en que empieza a valer), "
    "msgs (ids que lo dicen), tipo (dato|decision|tarea|preferencia), retirada (true si el mensaje anula ese valor, "
    "p. ej. 'al final no'), preguntas (como mucho 2 formas cortas de preguntarlo). No inventes cifras ni fechas: "
    "cada numero del valor tiene que estar en los mensajes citados. Los marcadores [CLAVE], [PIN], [TEL-1]... se "
    "copian tal cual; nunca intentes reconstruir el dato. Usa el mismo tema/entidad/atributo para el mismo dato "
    "aunque cambie de valor: certeza decide la vigencia por fecha.")

ESQUEMA = {
    "lote": "str",
    "hechos": [{"tema": "str", "entidad": "str", "atributo": "str", "valor": "str", "texto": "str",
                "desde": "AAAA-MM-DD", "msgs": ["m-..."], "tipo": "|".join(TIPOS), "retirada": False,
                "preguntas": ["str"]}],
    "confirmar": ["nota.md (solo consolidar)"],
    "fusionar": [{"conservar": "nota.md", "sustituye": ["otra.md"]}],
}


def dir_lotes(root: Path) -> Path:
    return dir_ingesta(root) / "lotes"


def es_pregunta(texto: str) -> bool:
    t = (texto or "").strip()
    return t.endswith("?") or t.startswith("¿")


def _dt(fecha: str) -> datetime:
    return datetime.strptime(fecha[:16], "%Y-%m-%d %H:%M")


def conversaciones(mensajes: list[Mensaje], pausa_horas: float = PAUSA_HORAS) -> list[list[Mensaje]]:
    """Por hilo si lo hay (correo, sesiones); si no, cortes por pausas largas (chats)."""
    if mensajes and all(m.hilo for m in mensajes):
        grupos: dict[str, list[Mensaje]] = {}
        for m in mensajes:
            grupos.setdefault(m.hilo, []).append(m)
        return sorted(grupos.values(), key=lambda g: g[0].fecha)
    out: list[list[Mensaje]] = []
    for m in mensajes:
        if out and (_dt(m.fecha) - _dt(out[-1][-1].fecha)).total_seconds() <= pausa_horas * 3600:
            out[-1].append(m)
        else:
            out.append([m])
    return out


def trocear(todos: list[Mensaje], nuevas: set[str], max_msgs: int = MAX_MSGS,
            max_chars: int = MAX_CHARS) -> list[tuple[list[Mensaje], list[Mensaje]]]:
    """Lotes (mensajes nuevos, contexto) sin partir conversaciones salvo las que no caben solas."""
    tramos: list[tuple[list[Mensaje], list[Mensaje]]] = []
    for conv in conversaciones(todos):
        idx = [i for i, m in enumerate(conv) if m.clave in nuevas]
        if not idx:
            continue
        actual: list[Mensaje] = []
        chars, primero = 0, idx[0]
        for i in idx:
            m = conv[i]
            if actual and (len(actual) >= max_msgs or chars + len(m.texto) > max_chars):
                tramos.append((actual, conv[max(0, primero - CONTEXTO):primero]))
                actual, chars = [], 0
            if not actual:
                primero = i
            actual.append(m)
            chars += len(m.texto)
        if actual:
            tramos.append((actual, conv[max(0, primero - CONTEXTO):primero]))
    lotes: list[tuple[list[Mensaje], list[Mensaje]]] = []
    for msgs, ctx in tramos:
        tam = sum(len(m.texto) for m in msgs)
        if lotes:
            prev_msgs, prev_ctx = lotes[-1]
            if (len(prev_msgs) + len(msgs) <= max_msgs
                    and sum(len(m.texto) for m in prev_msgs) + tam <= max_chars):
                vistos = {m.clave for m in prev_msgs} | {m.clave for m in prev_ctx}
                lotes[-1] = (prev_msgs + msgs, prev_ctx + [c for c in ctx if c.clave not in vistos])
                continue
        lotes.append((list(msgs), list(ctx)))
    return lotes


def msg_json(m: Mensaje, texto: str, autor: str, asunto: str = "") -> dict:
    """Mensaje del lote con texto, autor y asunto ya limpios (el agente nunca ve los originales)."""
    d = {"id": m.clave, "fecha": m.fecha, "autor": autor, "texto": texto, "pregunta": es_pregunta(texto)}
    if m.hilo:
        d["hilo"] = m.hilo
    if asunto:
        d["asunto"] = asunto
    return d


def siguiente_id(root: Path, prefijo: str, n: int = 1) -> list[str]:
    base = dir_lotes(root)
    usados = {p.name for p in base.iterdir()} if base.is_dir() else set()
    out, i = [], 1
    while len(out) < n:
        cand = f"{prefijo}-{i:04d}"
        if cand not in usados:
            out.append(cand)
        i += 1
    return out


def guardar_entrada(root: Path, lote: dict) -> Path:
    d = dir_lotes(root) / lote["lote"]
    escribir_json(d / "entrada.json", lote)
    return d


def cargar_entrada(root: Path, lote_id: str) -> dict:
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,80}", lote_id or ""):
        raise IngestaError(f"Id de lote no valido: {lote_id!r}")
    datos = leer_json(dir_lotes(root) / lote_id / "entrada.json")
    if not datos:
        raise IngestaError(f"No existe el lote {lote_id} (mira 'certeza ingerir estado')")
    return datos


def estado_lote(root: Path, lote_id: str) -> str:
    d = dir_lotes(root) / lote_id
    if (d / "manifiesto.json").is_file():
        return "aplicado"
    if (d / "resultado.json").is_file():
        return "con-resultado"
    return "pendiente"


def listar(root: Path) -> list[dict]:
    base = dir_lotes(root)
    if not base.is_dir():
        return []
    out = []
    for d in sorted(p for p in base.iterdir() if (p / "entrada.json").is_file()):
        e = leer_json(d / "entrada.json", {}) or {}
        out.append({"lote": d.name, "estado": estado_lote(root, d.name), "fuente": e.get("fuente", ""),
                    "mensajes": len(e.get("mensajes", [])), "desde": e.get("desde", ""), "hasta": e.get("hasta", "")})
    return out


def nuevo_lote(lote_id: str, fuente: str, formato: str, mensajes: list[dict], contexto: list[dict],
               politica: dict, tipo: str = "ingerir", extra: dict | None = None) -> dict:
    fechas = [m["fecha"] for m in mensajes]
    lote = {
        "lote": lote_id, "tipo": tipo, "fuente": fuente, "formato": formato,
        "desde": min(fechas)[:10] if fechas else "", "hasta": max(fechas)[:10] if fechas else "",
        "politica": politica, "mensajes": mensajes, "contexto": contexto,
        "tokens_estimados": (sum(len(m["texto"]) for m in mensajes + contexto) + len(INSTRUCCIONES)) // 4,
        "instrucciones": INSTRUCCIONES, "esquema": ESQUEMA,
    }
    if extra:
        lote.update(extra)
    return lote


# --------------------------------------------------------------------------- consolidar (mantenimiento)
_CONFIRMADA = re.compile(r"(?m)^confirmada:\s*(\d{4}-\d{2}-\d{2})")
_PALABRA = re.compile(r"[^\W\d_]{4,}")


def _cuerpo(texto: str) -> str:
    if texto.startswith("---"):
        fin = texto.find("\n---", 3)
        if fin != -1:
            return texto[fin + 4:].strip()
    return texto.strip()


def notas_para_revisar(root: Path, hoy: date, dias: int = 30) -> list[dict]:
    out = []
    notas = root / "memoria" / "notas"
    if not notas.is_dir():
        return out
    for p in sorted(notas.glob("*.md")):
        if p.name == "MEMORY.md" or "historico" in p.name.lower():
            continue
        t = p.read_text(encoding="utf-8-sig", errors="replace")
        m = _CONFIRMADA.search(t)
        if not m:
            continue
        try:
            edad = (hoy - date.fromisoformat(m.group(1))).days
        except ValueError:
            continue
        if edad > dias:
            out.append({"nota": p.name, "confirmada": m.group(1), "dias": edad, "texto": _cuerpo(t)})
    return out


def candidatos_duplicados(root: Path, umbral: float = 0.6, limite: int = 20) -> list[dict]:
    notas = root / "memoria" / "notas"
    if not notas.is_dir():
        return []
    bolsas = []
    for p in sorted(notas.glob("*.md")):
        if p.name == "MEMORY.md" or "historico" in p.name.lower():
            continue
        t = _cuerpo(p.read_text(encoding="utf-8-sig", errors="replace")).lower()
        palabras = set(_PALABRA.findall(t))
        if len(palabras) >= 5:
            bolsas.append((p.name, palabras, t))
    out = []
    for i in range(len(bolsas)):
        for j in range(i + 1, len(bolsas)):
            a, b = bolsas[i][1], bolsas[j][1]
            sim = len(a & b) / len(a | b)
            if sim >= umbral:
                out.append({"a": bolsas[i][0], "b": bolsas[j][0], "similitud": round(sim, 3)})
    out.sort(key=lambda d: (-d["similitud"], d["a"], d["b"]))
    return out[:limite]


def lote_consolidar(root: Path, lote_id: str, hoy: date, limpiar, dias: int = 30) -> dict | None:
    """Lote de mantenimiento: notas [REVISAR] y candidatos a duplicado como pseudo-mensajes `nota:<archivo>`, para
    que el agente confirme, rehaga hechos citandolas o proponga fusiones."""
    revisar = notas_para_revisar(root, hoy, dias)
    dups = candidatos_duplicados(root)
    if not revisar and not dups:
        return None
    citadas: dict[str, dict] = {}
    for r in revisar:
        citadas[r["nota"]] = r
    notas = root / "memoria" / "notas"
    for d in dups:
        for n in (d["a"], d["b"]):
            if n not in citadas:
                t = (notas / n).read_text(encoding="utf-8-sig", errors="replace")
                m = _CONFIRMADA.search(t)
                citadas[n] = {"nota": n, "confirmada": m.group(1) if m else "", "texto": _cuerpo(t)}
    mensajes = []
    for n in sorted(citadas):
        r = citadas[n]
        fecha = (r.get("confirmada") or hoy.isoformat()) + " 00:00"
        mensajes.append({"id": f"nota:{n}", "fecha": fecha, "autor": "nota", "texto": limpiar(r["texto"][:6000]),
                         "pregunta": False})
    return nuevo_lote(lote_id, "consolidar", "notas", mensajes, [], {}, tipo="consolidar",
                      extra={"revisar": [{k: v for k, v in r.items() if k != "texto"} for r in revisar],
                             "duplicados": dups})


__all__ = ["conversaciones", "trocear", "listar", "cargar_entrada", "guardar_entrada", "siguiente_id", "slug",
           "lote_consolidar", "notas_para_revisar", "candidatos_duplicados", "nuevo_lote", "msg_json"]
