#!/usr/bin/env python3
"""benchmarks_publicos.py — certeza en tres benchmarks publicos, sin LLM ni juez de pago.

Suites (datos oficiales, revision fijada, descarga cacheada solo al ejecutar; nunca en pytest):
  - longmemeval: LongMemEval_S limpio (xiaowu0162/longmemeval-cleaned). Cada pregunta trae su propio historial
    (~50 sesiones): una nota por sesion con su fecha real y una seccion por turno.
  - locomo: LoCoMo (snap-research/locomo, data/locomo10.json). 10 conversaciones: una nota por sesion con su
    fecha y una seccion por turno ("D1:3 Caroline").
  - miracl: MIRACL dev (miracl/miracl + miracl/miracl-corpus), espanol e ingles. Por idioma, consultas de una
    muestra estratificada; el corpus son TODOS los pasajes juzgados (relevantes y no relevantes) de esas consultas
    mas distractores aleatorios del corpus completo. Una nota por pasaje. No es el corpus entero de Wikipedia.

Que se mide (todo sin LLM; cada consulta es una llamada real a `mem.py ask`, flujo por defecto):
  - Recuperacion R@k (k = 1, 3, 5, 10): el documento con la evidencia (sesion o pasaje) esta entre los k primeros
    del ORDEN DEL RERANKER antes del umbral de abstencion (pool hibrido del motor, sin repetir documento).
    En LongMemEval y LoCoMo, R@k es "alguna sesion con evidencia en top-k" y R_todas@k "todas". En MIRACL,
    R@k es la fraccion de pasajes relevantes en top-k (recall clasico) y Hit@k "alguno". MRR@10 y NDCG@10 igual.
  - Flujo real de `ask` (con umbral): % que contesta, % cuyo primer resultado es la evidencia (top-1), cobertura
    de zona gris al abstenerse (la evidencia esta entre los <= 3 candidatos que ensena ask), turno de evidencia
    en el top-1 (seccion exacta), dato en el pasaje (respuesta corta contenida en el pasaje devuelto, informativo)
    y abstencion en preguntas sin respuesta (LongMemEval *_abs, LoCoMo categoria 5 adversarial).
  - Latencia de ask (p50/p95/p99, sin el indexado), tiempo de indexado y RAM pico del proceso.

Uso:
  python benchmarks_publicos.py --suite longmemeval|locomo|miracl|all [--muestra N] [--shard i/n]
                                [--idiomas es,en] [--distractores N] [--json salida.json] [--markdown]
  python benchmarks_publicos.py --unir partes/*.json [--json total.json] [--markdown]
--muestra: 0 = completo. LongMemEval y LoCoMo: preguntas; MIRACL: consultas por idioma. Estratificada por tipo,
categoria o numero de relevantes, determinista (semilla fija). --shard i/n reparte el trabajo (0 <= i < n) para
correr en paralelo; --unir junta las partes y recalcula todas las cifras.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import re
import shutil
import statistics
import sys
import tempfile
import time
import urllib.request
from concurrent.futures import ProcessPoolExecutor
from datetime import date
from pathlib import Path

RAIZ = Path(__file__).resolve().parent
if str(RAIZ) not in sys.path:
    sys.path.insert(0, str(RAIZ))
import evaluar  # noqa: E402  (fija MEM_NO_WORKER=1: los modelos ONNX se cargan una vez en este proceso)

SEMILLA = "certeza-benchmarks-publicos-v1"
KS = (1, 3, 5, 10)
MAX_PALABRAS_DATO = 8  # "dato en el pasaje" solo para respuestas cortas (nombres, fechas, cifras)
HF = "https://huggingface.co/datasets"
FUENTES = {
    "longmemeval": {"repo": "xiaowu0162/longmemeval-cleaned", "revision": "98d7416c24c778c2fee6e6f3006e7a073259d48f",
                    "archivo": "longmemeval_s_cleaned.json"},
    "locomo": {"repo": "snap-research/locomo", "revision": "3eb6f2c585f5e1699204e3c3bdf7adc5c28cb376",
               "archivo": "data/locomo10.json"},
    "miracl": {"repo": "miracl/miracl", "revision": "5be20db9509754dadad47689368639fcec739c00",
               "corpus_repo": "miracl/miracl-corpus", "corpus_revision": "d921ec7e349ce0d28daf30b2da9da5ee698bef0d"},
}
LME_GRUPOS = ("single-session-user", "single-session-assistant", "single-session-preference", "multi-session",
              "temporal-reasoning", "knowledge-update", "abstention")
LOCOMO_CATEGORIAS = {1: "multi-hop", 2: "temporal", 3: "open-domain", 4: "single-hop", 5: "adversarial"}
LOCOMO_GRUPOS = ("single-hop", "multi-hop", "temporal", "open-domain", "adversarial")
# Pasajes de cada corpus de MIRACL v1.0 (articulo de MIRACL, tabla 1): fijan la probabilidad de elegir un distractor.
MIRACL_TAMANO = {"es": 10_373_953, "en": 32_893_221}
DISTRACTORES = 2000
MESES = {m: i for i, m in enumerate(("january", "february", "march", "april", "may", "june", "july", "august",
                                     "september", "october", "november", "december"), 1)}


# ---------------------------------------------------------------------------------------------------------------
# Descarga cacheada (solo al ejecutar un benchmark)
# ---------------------------------------------------------------------------------------------------------------
def cache_dir() -> Path:
    return Path(os.environ.get("CERTEZA_BENCH_CACHE") or Path.home() / ".cache" / "certeza" / "benchmarks")


def _abrir(url: str, timeout: int = 300):
    if os.environ.get("PYTEST_CURRENT_TEST"):
        raise RuntimeError("benchmarks_publicos: descarga bloqueada dentro de pytest")
    req = urllib.request.Request(url, headers={"User-Agent": "certeza-benchmarks-publicos"})
    return urllib.request.urlopen(req, timeout=timeout)


def descargar(url: str, destino: Path) -> Path:
    """Descarga una vez (escritura atomica); si ya esta en la cache no toca la red."""
    if destino.is_file() and destino.stat().st_size:
        return destino
    destino.parent.mkdir(parents=True, exist_ok=True)
    tmp = destino.with_name(destino.name + ".part")
    with _abrir(url) as r, open(tmp, "wb") as f:
        shutil.copyfileobj(r, f, 1 << 20)
    os.replace(tmp, destino)
    return destino


def hf_url(repo: str, revision: str, ruta: str) -> str:
    return f"{HF}/{repo}/resolve/{revision}/{ruta}"


# ---------------------------------------------------------------------------------------------------------------
# Muestra, reparto y notas
# ---------------------------------------------------------------------------------------------------------------
def _clave(ident: str, semilla: str = SEMILLA) -> str:
    return hashlib.sha256(f"{semilla}:{ident}".encode("utf-8")).hexdigest()


def muestra_estratificada(items: list, n: int, grupo, ident, semilla: str = SEMILLA) -> list:
    """Unas n piezas deterministas, cada grupo en su proporcion (al menos una). Conserva el orden original."""
    if n <= 0 or n >= len(items):
        return list(items)
    grupos: dict = {}
    for it in items:
        grupos.setdefault(grupo(it), []).append(it)
    elegidos = set()
    for v in grupos.values():
        k = min(len(v), max(1, round(n * len(v) / len(items))))
        elegidos.update(ident(it) for it in sorted(v, key=lambda it: _clave(str(ident(it)), semilla))[:k])
    return [it for it in items if ident(it) in elegidos]


def parse_shard(texto: str) -> tuple[int, int]:
    m = re.fullmatch(r"\s*(\d+)\s*/\s*(\d+)\s*", texto or "")
    if not m or int(m.group(2)) < 1 or int(m.group(1)) >= int(m.group(2)):
        raise argparse.ArgumentTypeError("--shard debe ser i/n con 0 <= i < n (ej. 0/4)")
    return int(m.group(1)), int(m.group(2))


def del_shard(items: list, shard: tuple[int, int]) -> list:
    i, n = shard
    return items[i::n]


def _sin_cabeceras(texto: str) -> str:
    """Un '## ' dentro de un mensaje partiria la seccion del turno: se aparta un espacio (no cambia las palabras)."""
    return re.sub(r"(?m)^([ \t]*#)", r" \1", (texto or "").replace("\r\n", "\n").strip())


def nota(titulo: str, fecha: str, fuente: str, secciones: list[tuple[str, str]], cuerpo: str = "") -> str:
    cab = f"---\nname: {titulo}\nconfirmada: {fecha}\nfuente: {fuente}\n---\n"
    if cuerpo:
        return cab + "\n" + _sin_cabeceras(cuerpo) + "\n"
    return cab + "".join(f"\n## {t}\n{_sin_cabeceras(x)}\n" for t, x in secciones)


def fecha_iso(texto: str) -> str:
    """'2023/05/20 (Sat) 02:21' (LongMemEval) o '1:56 pm on 8 May, 2023' (LoCoMo) -> '2023-05-20'."""
    t = str(texto or "")
    m = re.search(r"(\d{4})[/-](\d{1,2})[/-](\d{1,2})", t)
    if m:
        return f"{int(m.group(1)):04d}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"
    m = re.search(r"(\d{1,2})\s+([A-Za-z]+),?\s+(\d{4})", t)
    if m and m.group(2).lower() in MESES:
        return f"{int(m.group(3)):04d}-{MESES[m.group(2).lower()]:02d}-{int(m.group(1)):02d}"
    return ""


# ---------------------------------------------------------------------------------------------------------------
# Adaptadores: dataset oficial -> archivos de certeza + consultas
# Consulta: {"id", "grupo", "pregunta", "relevantes": [archivo.md], "abstencion": bool, "dato": str,
#            "turnos": ["archivo.md|titulo de seccion"]}
# ---------------------------------------------------------------------------------------------------------------
def lme_grupo(q: dict) -> str:
    return "abstention" if str(q["question_id"]).endswith("_abs") else q["question_type"]


# Pregunta que pide una fecha ("When did I...", "On what date..."). Solo mira el texto de la pregunta, nunca su
# categoria oficial.
_PIDE_FECHA_RE = re.compile(r"^\s*when\b|\b(?:what|which) date\b|\bon what day\b", re.I)


def lme_corpus(q: dict) -> tuple[dict[str, str], dict]:
    """Una pregunta de LongMemEval: su historial como notas (sin pistas en el nombre) y su consulta.
    Si la pregunta pide una fecha, la fecha de la sesion va en el titulo de cada turno: el motor la antepone al
    pasaje (dato del titulo de la seccion) y `cumple_tipo` la ve. La sesion lleva esa fecha en el dataset."""
    archivos, relevantes, turnos = {}, [], []
    evid = set(q.get("answer_session_ids") or [])
    pide_fecha = bool(_PIDE_FECHA_RE.search(str(q.get("question", ""))))
    for i, (sid, cuando, sesion) in enumerate(zip(q["haystack_session_ids"], q["haystack_dates"],
                                                  q["haystack_sessions"])):
        nombre = f"s{i:03d}.md"
        secs = []
        fecha = fecha_iso(cuando) if pide_fecha else ""
        for j, t in enumerate(sesion, 1):
            titulo = f"Turn {j} ({t.get('role', '')})" + (f" {fecha}" if fecha else "")
            secs.append((titulo, t.get("content", "")))
            if t.get("has_answer"):
                turnos.append(f"{nombre}|{titulo}")
        archivos[f"memoria/notas/{nombre}"] = nota(f"Chat session {cuando}", fecha_iso(cuando), "LongMemEval", secs)
        if sid in evid:
            relevantes.append(nombre)
    abst = lme_grupo(q) == "abstention"
    consulta = {"id": str(q["question_id"]), "grupo": lme_grupo(q), "pregunta": str(q["question"]),
                "relevantes": [] if abst else relevantes, "abstencion": abst,
                "dato": "" if abst else str(q.get("answer", "")), "turnos": [] if abst else turnos,
                "hoy": fecha_iso(q.get("question_date", ""))}
    return archivos, consulta


def fijar_hoy(mem, hoy: str) -> None:
    """Fecha de referencia ("hoy") del motor: la de la pregunta (LongMemEval `question_date`), no la del runner.
    Solo mueve la edad de las notas (caducidad [REVISAR] y su orden frente a las mas recientes). "" la restaura."""
    real = mem.__dict__.setdefault("_dias_reales", mem.days_since_date)
    if not hoy:
        mem.days_since_date = real
        return
    delta = real(hoy)  # dias entre la fecha de la pregunta y hoy de verdad
    mem.days_since_date = lambda s: max(0, real(s) - delta)


def _evidencias(ev) -> list[tuple[int, int]]:
    return [(int(a), int(b)) for a, b in re.findall(r"D(\d+)\s*:\s*(\d+)", str(ev or ""))]


def locomo_corpus(muestra: dict) -> dict[str, str]:
    conv = muestra["conversation"]
    a, b = conv.get("speaker_a", ""), conv.get("speaker_b", "")
    archivos = {}
    for n in sorted(int(m.group(1)) for k in conv if (m := re.fullmatch(r"session_(\d+)", k))):
        cuando = conv.get(f"session_{n}_date_time", "")
        secs = []
        for t in conv[f"session_{n}"]:
            texto = t.get("text", "")
            if t.get("blip_caption"):
                texto += f" [shares a photo: {t['blip_caption']}]"
            secs.append((f"{t.get('dia_id', '')} {t.get('speaker', '')}".strip(), texto))
        archivos[f"memoria/notas/session_{n:02d}.md"] = nota(
            f"Conversation between {a} and {b}, session {n}, {cuando}", fecha_iso(cuando), "LoCoMo", secs)
    return archivos


def locomo_consultas(muestra: dict) -> list[dict]:
    conv = muestra["conversation"]
    dia_titulo = {t.get("dia_id"): f"{t.get('dia_id', '')} {t.get('speaker', '')}".strip()
                  for k, v in conv.items() if re.fullmatch(r"session_\d+", k) for t in v}
    out = []
    for i, qa in enumerate(muestra["qa"]):
        cat = int(qa["category"])
        ev = _evidencias(qa.get("evidence"))
        abst = cat == 5
        rel = sorted({f"session_{s:02d}.md" for s, _ in ev})
        turnos = [f"session_{s:02d}.md|{dia_titulo[f'D{s}:{t}']}" for s, t in ev if f"D{s}:{t}" in dia_titulo]
        # Adversarial (categoria 5): la pregunta cambia de persona y `adversarial_answer` es el dato del turno de
        # evidencia, que pertenece a la otra. Lo correcto es abstenerse (evaluador oficial); contestar con ese
        # turno o ese dato es haberse dejado enganar.
        out.append({"id": f"{muestra.get('sample_id', '')}#{i}", "grupo": LOCOMO_CATEGORIAS[cat],
                    "pregunta": str(qa["question"]), "relevantes": [] if abst else rel, "abstencion": abst,
                    "dato": "" if abst else str(qa.get("answer", "")), "turnos": [] if abst else turnos,
                    "trampa": str(qa.get("adversarial_answer", "")) if abst else "",
                    "turnos_trampa": turnos if abst else [],
                    "conversacion": muestra.get("sample_id", "")})
    return out


def miracl_corpus(pasajes: dict[str, tuple[str, str]], hoy: str) -> tuple[dict[str, str], dict[str, str]]:
    """Una nota por pasaje, con nombre neutro (orden por huella del docid): no delata cuales son relevantes."""
    archivos, nombre_de = {}, {}
    for k, docid in enumerate(sorted(pasajes, key=_clave)):
        titulo, texto = pasajes[docid]
        nombre = f"p{k:05d}.md"
        nombre_de[docid] = nombre
        archivos[f"memoria/notas/{nombre}"] = nota(titulo or "Wikipedia", hoy, "MIRACL", [], cuerpo=texto)
    return archivos, nombre_de


def _tramo_relevantes(n: int) -> str:
    return "1" if n <= 1 else "2-3" if n <= 3 else "4+"


def miracl_consultas(topics: dict[str, str], qrels: dict[str, dict[str, int]], idioma: str) -> list[dict]:
    out = []
    for qid, texto in topics.items():
        rel = sorted(d for d, r in qrels.get(qid, {}).items() if r > 0)
        if rel:
            out.append({"id": f"{idioma}:{qid}", "qid": qid, "grupo": idioma, "pregunta": texto,
                        "relevantes_docid": rel, "abstencion": False, "dato": "", "turnos": [],
                        "estrato": _tramo_relevantes(len(rel))})
    return out


def leer_tsv(texto: str, columnas: int) -> list[list[str]]:
    return [p for p in (ln.split("\t") for ln in texto.splitlines() if ln.strip()) if len(p) >= columnas]


# ---------------------------------------------------------------------------------------------------------------
# Metricas (funciones puras)
# ---------------------------------------------------------------------------------------------------------------
def _pct(k: float, n: int):
    return round(100.0 * k / n, 1) if n else None


def _media(vals: list[float], dec: int = 3):
    return round(sum(vals) / len(vals), dec) if vals else None


def _dcg(pos: list[int], k: int) -> float:
    import math

    return sum(1.0 / math.log2(p + 1) for p in pos if p <= k)


def fila_de(c: dict, r: dict) -> dict:
    """Puntua una consulta con lo que devolvio el motor (`r`, ver consultar_motor). No mira la solucion al buscar."""
    rel = set(c["relevantes"])
    pos = [i for i, f in enumerate(r["ranking"], 1) if f in rel]
    dato = (c.get("dato") or "").strip()
    corto = bool(dato) and len(dato.split()) <= MAX_PALABRAS_DATO
    turnos = set(c.get("turnos") or [])
    trampa = (c.get("trampa") or "").strip()
    # "yes"/"no" sale en cualquier pasaje: no sirve para saber si se dejo enganar.
    trampa_corta = bool(trampa) and len(trampa.split()) <= MAX_PALABRAS_DATO and evaluar.norm(trampa) not in ("yes", "no")
    turnos_trampa = set(c.get("turnos_trampa") or [])
    return {
        "id": c["id"], "grupo": c["grupo"], "n_rel": len(rel), "pos": pos, "abstencion": bool(c["abstencion"]),
        "respondio": r["top"] is not None, "top_ok": r["top"] is not None and r["top"] in rel,
        "turno_ok": (r["top"] is not None and f"{r['top']}|{r.get('seccion', '')}" in turnos) if turnos else None,
        "dato_ok": evaluar.contiene(evaluar.norm(r.get("pasaje", "")), evaluar.norm(dato)) if corto else None,
        "zg_ok": (not r["top"] and any(f in rel for f in r.get("gris") or [])) if rel else None,
        "trampa_dato": (r["top"] is not None and evaluar.contiene(evaluar.norm(r.get("pasaje", "")), evaluar.norm(trampa)))
        if trampa_corta else None,
        "trampa_turno": (r["top"] is not None and f"{r['top']}|{r.get('seccion', '')}" in turnos_trampa)
        if turnos_trampa else None,
        "zg_n": len(r.get("gris") or []), "ms": round(float(r.get("ms", 0.0)), 1), "capa": r.get("capa"),
        "sem_error": r.get("semantica") == "error", "sin_rerank": bool(r.get("sin_rerank")),
    }


def bloque(fs: list[dict], recall_fraccion: bool = False) -> dict:
    """Cifras de un grupo de filas. `recall_fraccion` (MIRACL): R@k es fraccion de relevantes; si no, 'alguna'."""
    recup = [f for f in fs if not f["abstencion"] and f["n_rel"]]
    resp = [f for f in fs if not f["abstencion"]]
    abst = [f for f in fs if f["abstencion"]]
    b: dict = {"n": len(fs), "n_recuperacion": len(recup)}
    for k in KS:
        alguna = sum(any(p <= k for p in f["pos"]) for f in recup)
        if recall_fraccion:
            b[f"R@{k}"] = round(100.0 * sum(sum(p <= k for p in f["pos"]) / f["n_rel"] for f in recup) / len(recup),
                                1) if recup else None
            b[f"Hit@{k}"] = _pct(alguna, len(recup))
        else:
            b[f"R@{k}"] = _pct(alguna, len(recup))
            b[f"R_todas@{k}"] = _pct(sum(sum(p <= k for p in f["pos"]) == f["n_rel"] for f in recup), len(recup))
    if recup:
        b["R@1_ic95"] = evaluar._ic95(sum(any(p <= 1 for p in f["pos"]) for f in recup), len(recup))
        b["R@5_ic95"] = evaluar._ic95(sum(any(p <= 5 for p in f["pos"]) for f in recup), len(recup))
    b["MRR@10"] = _media([1.0 / min(f["pos"]) if f["pos"] and min(f["pos"]) <= 10 else 0.0 for f in recup])
    b["NDCG@10"] = _media([_dcg(f["pos"], 10) / _dcg(list(range(1, min(f["n_rel"], 10) + 1)), 10) for f in recup])
    b["ask_n"] = len(resp)
    b["ask_responde"] = _pct(sum(f["respondio"] for f in resp), len(resp))
    b["ask_top1"] = _pct(sum(f["top_ok"] for f in resp), len(resp))
    b["ask_top1_ic95"] = evaluar._ic95(sum(f["top_ok"] for f in resp), len(resp)) if resp else None
    calladas = [f for f in resp if not f["respondio"] and f["zg_ok"] is not None]
    b["zona_gris_n"] = len(calladas)
    b["zona_gris_cobertura"] = _pct(sum(bool(f["zg_ok"]) for f in calladas), len(calladas))
    con_turno = [f for f in resp if f["turno_ok"] is not None]
    b["turno@1_n"] = len(con_turno)
    b["turno@1"] = _pct(sum(f["turno_ok"] for f in con_turno), len(con_turno))
    con_dato = [f for f in resp if f["dato_ok"] is not None]
    b["dato_pasaje_n"] = len(con_dato)
    b["dato_pasaje"] = _pct(sum(f["dato_ok"] for f in con_dato), len(con_dato))
    b["abstencion_n"] = len(abst)
    b["abstencion_ok"] = _pct(sum(not f["respondio"] for f in abst), len(abst))
    b["abstencion_ic95"] = evaluar._ic95(sum(not f["respondio"] for f in abst), len(abst)) if abst else None
    # Adversarial: % de las que contestan con el turno de la otra persona o con su dato (enganadas).
    for k, campo in (("trampa_turno", "trampa_turno"), ("trampa_dato", "trampa_dato")):
        con = [f for f in abst if f.get(campo) is not None]
        b[f"{k}_n"] = len(con)
        b[k] = _pct(sum(bool(f[campo]) for f in con), len(con))
    return b


def resumir(suite: str, filas: list[dict]) -> dict:
    orden = {"longmemeval": LME_GRUPOS, "locomo": LOCOMO_GRUPOS}.get(suite) or tuple(sorted({f["grupo"] for f in filas}))
    fraccion = suite == "miracl"
    ms = sorted(f["ms"] for f in filas)
    return {
        "grupos": {g: bloque([f for f in filas if f["grupo"] == g], fraccion) for g in orden
                   if any(f["grupo"] == g for f in filas)},
        "global": bloque(filas, fraccion),
        "latencia_ms": {"p50": round(statistics.median(ms), 1), "p95": evaluar._percentil(ms, 95),
                        "p99": evaluar._percentil(ms, 99), "max": round(ms[-1], 1), "n": len(ms)} if ms else None,
        "capas": {c: sum(1 for f in filas if str(f.get("capa")) == c) for c in sorted({str(f.get("capa")) for f in filas})},
        "semantica_error": sum(f["sem_error"] for f in filas),
        "sin_rerank": sum(f["sin_rerank"] for f in filas),
    }


# ---------------------------------------------------------------------------------------------------------------
# Motor: una llamada real a ask por consulta; el orden del reranker se lee sin tocar el motor
# ---------------------------------------------------------------------------------------------------------------
def _unicos(xs) -> list[str]:
    return list(dict.fromkeys(x for x in xs if x))


class Espia:
    """Envuelve mem.search_ctx para guardar el pool que puntuo el reranker en la ultima busqueda de ask.
    No cambia nada de lo que devuelve: solo copia las notas antes de que ask las descarte."""

    def __init__(self, mem):
        self.ultimo = None
        orig = mem.search_ctx

        def espia(ctx, query, limit=5, include_overturned=False, **kw):
            res = orig(ctx, query, limit, include_overturned, **kw)
            rer = res["meta"].get("_rer")
            self.ultimo = {"notas": dict(rer["notas"]) if rer else None,
                           "cands": [c["file"] for c in res.get("cands") or []]}
            return res

        mem.search_ctx = espia


def cache_embeddings(mem, maximo: int = 150_000) -> None:
    """Cada texto se embebe solo (un texto por llamada, determinista): se puede memorizar sin cambiar ningun vector.
    Ahorra recalcular las sesiones de relleno que LongMemEval repite entre preguntas."""
    orig = mem.embed_texts
    cache: dict = {}

    def embed(ctx, texts, batch_size=1):
        if not texts:
            return orig(ctx, texts, batch_size)
        nombre = ctx.get("name", "")
        faltan = [t for t in dict.fromkeys(texts) if (nombre, t) not in cache]
        if faltan:
            if len(cache) + len(faltan) > maximo:
                cache.clear()
            for t, v in zip(faltan, orig(ctx, faltan, batch_size)):
                cache[(nombre, t)] = v
        return ctx["np"].stack([cache[(nombre, t)] for t in texts])

    mem.embed_texts = embed


def consultar_motor(mem, root: Path, espia: Espia, archivo_de: dict[str, str]):
    def consultar(pregunta: str) -> dict:
        espia.ultimo = None
        t0 = time.perf_counter()
        ans = mem.ask(root, pregunta)
        ms = (time.perf_counter() - t0) * 1000.0
        u = espia.ultimo or {}
        notas = u.get("notas")
        if notas:
            ranking = _unicos(archivo_de.get(i) for i in sorted(notas, key=lambda i: -notas[i][0]))
        else:
            ranking = _unicos(Path(x).name for x in u.get("cands") or [])
        top = ans.get("top")
        return {"ranking": ranking, "top": Path(top["file"]).name if top else None, "seccion": ans.get("seccion", ""),
                "pasaje": ans.get("pasaje", ""), "gris": [Path(c["file"]).name for c in ans.get("candidatos") or []],
                "ms": ms, "capa": ans["meta"].get("capa"), "semantica": ans["meta"].get("semantica"),
                "sin_rerank": not notas}
    return consultar


def medir_corpus(mem, nombre: str, archivos: dict[str, str], consultas: list[dict], espia: Espia) -> tuple[list, dict]:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        root = (Path(td) / nombre).resolve()
        evaluar.montar_corpus(root, {"archivos": archivos, "preguntas": []}, mem)
        t0 = time.perf_counter()
        mem.build_index(root, force=True)
        sem = mem.get_semantic_ctx(mem.load_config(root))
        if sem is not None:  # vectores antes de medir: la latencia de ask no incluye el indexado
            with mem.Ctx(root, index=False) as ctx:
                mem._ensure_vectors(ctx.conn, sem)
        indexado = time.perf_counter() - t0
        with mem.Ctx(root, index=False) as ctx:
            archivo_de = {i: Path(f).name for i, f in ctx.conn.execute("SELECT id, file FROM docs")}
        consultar = consultar_motor(mem, root, espia, archivo_de)
        filas = [fila_de(c, consultar(c["pregunta"])) for c in consultas]
    return filas, {"corpus": nombre, "archivos": len(archivos), "secciones": len(archivo_de),
                   "consultas": len(consultas), "indexado_s": round(indexado, 1)}


_MOTOR: tuple | None = None


def cargar_motor():
    """Un motor por proceso (sesiones ONNX compartidas, <= 4 hilos): la espia y la cache se ponen una sola vez."""
    global _MOTOR
    if _MOTOR is None:
        mem = evaluar.cargar_modulo_mem(evaluar.PLANTILLA_MEM)
        if mem.get_semantic_ctx({}) is None or mem.get_reranker_ctx({}) is None:
            print("AVISO: capa semantica o reranker sin cargar; las cifras serian solo lexicas", file=sys.stderr)
        cache_embeddings(mem)
        _MOTOR = (mem, Espia(mem))
    return _MOTOR


# ---------------------------------------------------------------------------------------------------------------
# Suites
# ---------------------------------------------------------------------------------------------------------------
def ejecutar_longmemeval(muestra: int, shard: tuple[int, int]) -> dict:
    f = FUENTES["longmemeval"]
    ruta = descargar(hf_url(f["repo"], f["revision"], f["archivo"]), cache_dir() / "longmemeval" / f["archivo"])
    datos = json.loads(ruta.read_text(encoding="utf-8"))
    total = len(datos)
    items = del_shard(muestra_estratificada(datos, muestra, lme_grupo, lambda q: str(q["question_id"])), shard)
    del datos
    mem, espia = cargar_motor()
    filas, corpus = [], []
    try:
        for q in items:
            archivos, c = lme_corpus(q)
            fijar_hoy(mem, c["hoy"])
            fs, info = medir_corpus(mem, f"lme-{c['id']}", archivos, [c], espia)
            filas += fs
            corpus.append(info)
    finally:
        fijar_hoy(mem, "")
    return {"suite": "longmemeval", "fuente": f, "total_dataset": total, "filas": filas, "corpus": corpus}


def ejecutar_locomo(muestra: int, shard: tuple[int, int]) -> dict:
    f = FUENTES["locomo"]
    url = f"https://raw.githubusercontent.com/{f['repo']}/{f['revision']}/{f['archivo']}"
    datos = json.loads(descargar(url, cache_dir() / "locomo" / "locomo10.json").read_text(encoding="utf-8"))
    todas = [c for m in datos for c in locomo_consultas(m)]
    elegidas = {c["id"] for c in muestra_estratificada(todas, muestra, lambda c: c["grupo"], lambda c: c["id"])}
    mem, espia = cargar_motor()
    filas, corpus = [], []
    for m in del_shard(datos, shard):
        cs = [c for c in locomo_consultas(m) if c["id"] in elegidas]
        if cs:
            fs, info = medir_corpus(mem, f"locomo-{m.get('sample_id', '')}", locomo_corpus(m), cs, espia)
            filas += fs
            corpus.append(info)
    return {"suite": "locomo", "fuente": f, "total_dataset": len(todas), "filas": filas, "corpus": corpus}


def _escanear_shard(args: tuple[str, frozenset, int]) -> dict[str, list[str]]:
    """Recorre un fichero del corpus en streaming (sin guardarlo) y se queda con los pasajes pedidos y distractores."""
    url, necesarios, umbral = args
    docid_rx = re.compile(rb'"docid":\s*"([^"]+)"')
    out = {}
    with _abrir(url, timeout=900) as r, gzip.open(r, "rb") as f:
        for linea in f:
            m = docid_rx.search(linea, 0, 80)
            if not m:
                continue
            d = m.group(1).decode("utf-8")
            if d in necesarios or int.from_bytes(hashlib.blake2b(m.group(1), digest_size=4).digest(), "big") < umbral:
                j = json.loads(linea)
                out[d] = [j.get("title", ""), j.get("text", "")]
    return out


def miracl_subconjunto(idioma: str, muestra: int, distractores: int) -> tuple[list[dict], dict, int]:
    f = FUENTES["miracl"]
    base = cache_dir() / "miracl"
    rel = f"miracl-v1.0-{idioma}"
    topics_txt = descargar(hf_url(f["repo"], f["revision"], f"{rel}/topics/topics.{rel}-dev.tsv"),
                           base / f"topics.{idioma}-dev.tsv").read_text(encoding="utf-8")
    qrels_txt = descargar(hf_url(f["repo"], f["revision"], f"{rel}/qrels/qrels.{rel}-dev.tsv"),
                          base / f"qrels.{idioma}-dev.tsv").read_text(encoding="utf-8")
    topics = {p[0]: p[1] for p in leer_tsv(topics_txt, 2)}
    qrels: dict[str, dict[str, int]] = {}
    for p in leer_tsv(qrels_txt, 4):
        qrels.setdefault(p[0], {})[p[2]] = int(p[3])
    todas = miracl_consultas(topics, qrels, idioma)
    consultas = muestra_estratificada(todas, muestra, lambda c: c["estrato"], lambda c: c["id"])
    necesarios = frozenset(d for c in consultas for d in qrels[c["qid"]])
    huella = _clave(",".join(sorted(necesarios)))[:12]
    sub = base / f"pasajes-{idioma}-{huella}-d{distractores}.json.gz"
    if not sub.is_file():
        lista = f"https://huggingface.co/api/datasets/{f['corpus_repo']}/revision/{f['corpus_revision']}"
        with _abrir(lista) as r:
            rutas = sorted(x["rfilename"] for x in json.loads(r.read())["siblings"]
                           if x["rfilename"].startswith(f"miracl-corpus-v1.0-{idioma}/") and x["rfilename"].endswith(".jsonl.gz"))
        umbral = int(distractores / MIRACL_TAMANO[idioma] * 2**32)
        pasajes: dict = {}
        with ProcessPoolExecutor(max_workers=min(4, os.cpu_count() or 2)) as ex:
            for parte in ex.map(_escanear_shard, [(hf_url(f["corpus_repo"], f["corpus_revision"], ruta), necesarios,
                                                   umbral) for ruta in rutas]):
                pasajes.update(parte)
        sub.parent.mkdir(parents=True, exist_ok=True)
        with gzip.open(sub.with_suffix(".part"), "wt", encoding="utf-8") as g:
            json.dump(pasajes, g, ensure_ascii=False)
        os.replace(sub.with_suffix(".part"), sub)
    with gzip.open(sub, "rt", encoding="utf-8") as g:
        pasajes = {k: tuple(v) for k, v in json.load(g).items()}
    return consultas, pasajes, len(todas)


def ejecutar_miracl(muestra: int, shard: tuple[int, int], idiomas: list[str], distractores: int) -> dict:
    mem, espia = cargar_motor()
    hoy = date.today().isoformat()
    filas, corpus, total, info_idiomas = [], [], 0, {}
    for idioma in idiomas:
        consultas, pasajes, n_todas = miracl_subconjunto(idioma, muestra, distractores)
        total += n_todas
        archivos, nombre_de = miracl_corpus(pasajes, hoy)
        juzgados = {d for c in consultas for d in c["relevantes_docid"]}
        faltan = sum(1 for c in consultas for d in c["relevantes_docid"] if d not in nombre_de)
        for c in consultas:
            c["relevantes"] = [nombre_de[d] for d in c["relevantes_docid"] if d in nombre_de]
        fs, info = medir_corpus(mem, f"miracl-{idioma}", archivos, del_shard(consultas, shard), espia)
        filas += fs
        corpus.append(info)
        info_idiomas[idioma] = {"consultas_muestra": len(consultas), "consultas_dev": n_todas,
                                "pasajes": len(pasajes), "relevantes": len(juzgados),
                                "relevantes_no_encontrados": faltan}
    return {"suite": "miracl", "fuente": FUENTES["miracl"], "total_dataset": total, "filas": filas, "corpus": corpus,
            "idiomas": info_idiomas, "distractores_objetivo": distractores}


def ejecutar(suite: str, args) -> dict:
    t0 = time.perf_counter()
    if suite == "longmemeval":
        r = ejecutar_longmemeval(args.muestra, args.shard)
    elif suite == "locomo":
        r = ejecutar_locomo(args.muestra, args.shard)
    else:
        r = ejecutar_miracl(args.muestra, args.shard, args.idiomas, args.distractores)
    r.update(muestra=args.muestra or None, shard=f"{args.shard[0]}/{args.shard[1]}", fecha=date.today().isoformat(),
             segundos=round(time.perf_counter() - t0, 1), ram_pico_mb=evaluar.ram_pico_mb(),
             motor=evaluar.cargar_modulo_mem(evaluar.PLANTILLA_MEM).MOTOR_VERSION, semilla=SEMILLA)
    r["resumen"] = resumir(suite, r["filas"])
    return r


def comprobar_partes(partes: list[dict], esperados: int | None = None) -> list[str]:
    """Problemas que impiden publicar una union: menos partes de las lanzadas o shards "i/n" que faltan en una suite.
    Una parte perdida (trabajo caido, artefacto no subido) bajaria el denominador sin que nadie lo viera."""
    problemas = []
    if esperados is not None and len(partes) != esperados:
        problemas.append(f"se esperaban {esperados} partes y llegaron {len(partes)}")
    vistos: dict[tuple[str, int], set[int]] = {}
    for p in partes:
        for r in p.get("suites", {}).values() if "suites" in p else [p]:
            i, _, n = str(r.get("shard") or "").partition("/")
            if i.isdigit() and n.isdigit():
                vistos.setdefault((r["suite"], int(n)), set()).add(int(i))
    for (suite, n), idx in sorted(vistos.items()):
        if faltan := sorted(set(range(n)) - idx):
            problemas.append(f"{suite}: faltan los shards {', '.join(f'{i}/{n}' for i in faltan)}")
    return problemas


def unir(partes: list[dict], esperados: int | None = None) -> dict:
    """Junta las partes (shards) de cada suite y recalcula todas las cifras desde las filas.
    Falla (ValueError) si falta alguna parte: nunca se publica un resultado parcial como si fuera completo."""
    if problemas := comprobar_partes(partes, esperados):
        raise ValueError("union incompleta: " + "; ".join(problemas))
    suites: dict = {}
    for p in partes:
        for r in p.get("suites", {}).values() if "suites" in p else [p]:
            s = suites.setdefault(r["suite"], {k: v for k, v in r.items() if k not in ("filas", "corpus", "resumen")}
                                  | {"filas": [], "corpus": [], "partes": [], "ram_pico_mb": 0, "segundos": 0})
            s["filas"] += r["filas"]
            s["corpus"] += r.get("corpus", [])
            s["partes"].append(r.get("shard"))
            s["ram_pico_mb"] = max(s["ram_pico_mb"] or 0, r.get("ram_pico_mb") or 0)
            s["segundos"] = max(s["segundos"], r.get("segundos") or 0)
            if r.get("idiomas"):
                s.setdefault("idiomas", {}).update(r["idiomas"])
    for nombre, s in suites.items():
        vistos = set()
        s["filas"] = [f for f in s["filas"] if not (f["id"] in vistos or vistos.add(f["id"]))]
        s["resumen"] = resumir(nombre, s["filas"])
        s["indexado_s_total"] = round(sum(c.get("indexado_s", 0) for c in s["corpus"]), 1)
        if s.get("idiomas"):  # MIRACL: cada parte es un idioma; el total es la suma de sus consultas dev
            s["total_dataset"] = sum(v["consultas_dev"] for v in s["idiomas"].values())
    return {"suites": suites}


# ---------------------------------------------------------------------------------------------------------------
# Salida
# ---------------------------------------------------------------------------------------------------------------
def _v(x) -> str:
    return "-" if x is None else str(x)


def tabla_markdown(r: dict) -> str:
    s, res = r["suite"], r["resumen"]
    fr = s == "miracl"
    cols = (["n", "R@1", "R@3", "R@5", "R@10", "Hit@1", "Hit@5", "Hit@10", "MRR@10", "NDCG@10", "ask_top1", "ask_responde"] if fr else
            ["n", "R@1", "R@3", "R@5", "R@10", "R_todas@5", "MRR@10", "NDCG@10", "ask_responde", "ask_top1",
             "zona_gris_cobertura", "turno@1", "dato_pasaje", "abstencion_ok", "trampa_turno", "trampa_dato"])
    filas = [f"| grupo | {' | '.join(cols)} |", "|" + "---|" * (len(cols) + 1)]
    for g, b in list(res["grupos"].items()) + [("**global**", res["global"])]:
        filas.append(f"| {g} | " + " | ".join(_v(b.get(c)) for c in cols) + " |")
    lat = res.get("latencia_ms") or {}
    extra = (f"\nConsultas: {res['global']['n']} (de {r.get('total_dataset')} en el dataset). "
             f"Latencia ask p50 {lat.get('p50')} ms, p95 {lat.get('p95')} ms, p99 {lat.get('p99')} ms. "
             f"RAM pico {r.get('ram_pico_mb')} MB. Indexado total {r.get('indexado_s_total', sum(c.get('indexado_s', 0) for c in r.get('corpus', [])))} s. "
             f"Capas: {res.get('capas')}. Sin reranker: {res.get('sin_rerank')}. Errores semantica: {res.get('semantica_error')}.")
    if r.get("idiomas"):
        extra += f"\nMIRACL por idioma: {json.dumps(r['idiomas'], ensure_ascii=False)}"
    return f"### {s} (muestra {r.get('muestra') or 'completa'})\n\n" + "\n".join(filas) + "\n" + extra + "\n"


def main(argv: list[str] | None = None) -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--suite", choices=["longmemeval", "locomo", "miracl", "all"])
    ap.add_argument("--muestra", type=int, default=0)
    ap.add_argument("--shard", type=parse_shard, default=(0, 1))
    ap.add_argument("--idiomas", type=lambda t: [x.strip() for x in t.split(",") if x.strip()], default=["es", "en"])
    ap.add_argument("--distractores", type=int, default=DISTRACTORES)
    ap.add_argument("--unir", nargs="+", metavar="PARTE.json")
    ap.add_argument("--esperados", type=int, default=None, help="--unir: numero de partes lanzadas; si falta una, error")
    ap.add_argument("--json", dest="salida")
    ap.add_argument("--markdown", action="store_true")
    args = ap.parse_args(argv)
    if not args.suite and not args.unir:
        ap.error("indica --suite o --unir")
    if any(i not in MIRACL_TAMANO for i in args.idiomas):
        ap.error(f"--idiomas admite: {', '.join(MIRACL_TAMANO)}")
    if args.unir:
        try:
            salida = unir([json.loads(Path(p).read_text(encoding="utf-8")) for p in args.unir], args.esperados)
        except (OSError, ValueError) as exc:
            sys.exit(f"ERROR: {exc}")
    else:
        evaluar.prioridad_baja()
        os.environ["MEM_NO_LOG"] = "1"
        suites = ["longmemeval", "locomo", "miracl"] if args.suite == "all" else [args.suite]
        salida = {"suites": {s: ejecutar(s, args) for s in suites}}
    if args.salida:
        Path(args.salida).write_text(json.dumps(salida, ensure_ascii=False, indent=1), encoding="utf-8")
    for r in salida["suites"].values():
        print(tabla_markdown(r) if args.markdown else json.dumps({"suite": r["suite"], **r["resumen"]["global"]},
                                                                 ensure_ascii=False))


if __name__ == "__main__":
    main()
