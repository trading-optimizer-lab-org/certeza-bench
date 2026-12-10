"""Turbo CI del benchmark duro v2: reparto en trabajos paralelos, cache de indices, traza P0 y repeticion offline.

Subcomandos (ninguno carga ONNX salvo `preindex` y `shard`):
  plan        reparto de trabajos (matriz de GitHub Actions) y claves de cache por corpus.
  preindex    monta un corpus del duro, lo indexa con vectores y lo deja en --cache-indices.
  shard       ejecuta un trabajo: un lote de preguntas de un corpus, sus trampas de retirada o una bateria extra.
  merge       une los JSON y las trazas de todos los trabajos y saca la tabla de metricas clave.
  comparar    McNemar exacto pareado entre dos trazas (y diferencias por categoria y particion).
  base        compara el resultado unido con un `evaluar.py --duro --json` de referencia, pregunta a pregunta.
  --replay-traza T   repite el puntuado y las metricas desde la traza, sin modelos (objetivo < 3 s).

Metricas clave (sobre las preguntas del duro, trampas incluidas):
  Precision util     = aciertos / respondibles (dato exacto en el pasaje del primer resultado, sin prohibidos).
  Tasa de no-engano  = 1 - (erroneas + trampas contestadas) / preguntas. Abstenerse no engana.
  Tokens por acierto = tokens de todas las respuestas, zona gris incluida, / aciertos.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import subprocess
import sys
import tempfile
import time
from datetime import date
from pathlib import Path

RAIZ = Path(__file__).resolve().parent
sys.path.insert(0, str(RAIZ))

import evaluar  # noqa: E402  (no carga modelos al importar)

CORPUS = ("brezo", "ortzadar", "klinik", "solaris", "academia")
DEV = ("brezo", "ortzadar", "klinik")
TEST = ("solaris", "academia")
LOTES = 4
ESTRES_LOTES = 4  # el estres de escala indexa en cada trabajo (~55 s de vectores) y reparte sus 65 preguntas
RETIRADA_MAX = 20  # igual que ejecutar_duro sin muestra
EXTRAS = {
    "clasicas-estandar": ["--benchmark"],
    "clasicas-anti-overfit": ["--anti-overfit"],
    "clasicas-federado": ["--federado"],
    "calibracion": ["--calibracion-dura"],
}


def particion(corpus: str) -> str:
    return "dev" if corpus in DEV else "test" if corpus in TEST else ""


# ---------------------------------------------------------------------------------------------------------------
# Plan y claves de cache
# ---------------------------------------------------------------------------------------------------------------
def _hash_archivo(rel: str) -> str:
    return hashlib.sha256((RAIZ / rel).read_bytes()).hexdigest()


def clave_corpus(nombre: str, hoy: date) -> str:
    """Cambia si cambia el texto del corpus (depende de la fecha), el motor que indexa o los modelos fijados."""
    import benchmark_duro

    data = benchmark_duro.corpus_por_nombre(nombre, hoy)
    h = hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False,
                                  default=lambda b: b.hex() if isinstance(b, bytes) else str(b)).encode("utf-8"))
    for rel in ("plantilla/mem.py", "nube/modelos.py", "evaluar.py"):
        h.update(_hash_archivo(rel).encode())
    return f"turbo-idx-{nombre}-{hoy.isoformat()}-{h.hexdigest()[:16]}"


def shards() -> list[dict]:
    out = []
    for c in CORPUS:
        out += [{"nombre": f"{c}-q{i}", "tipo": "preguntas", "corpus": c, "lote": i} for i in range(LOTES)]
        out.append({"nombre": f"{c}-retirada", "tipo": "retirada", "corpus": c, "lote": -1})
    out += [{"nombre": f"estres-q{i}", "tipo": "estres", "corpus": "", "lote": i} for i in range(ESTRES_LOTES)]
    return out + [{"nombre": n, "tipo": "extra", "corpus": "", "lote": -1} for n in EXTRAS]


def plan(hoy: date) -> dict:
    return {"hoy": hoy.isoformat(), "shards": shards(), "claves": {c: clave_corpus(c, hoy) for c in CORPUS}}


def lote(n_preguntas: int, i: int, n: int = LOTES) -> list[int]:
    """Indices del lote i: intercalados (i, i+n, ...) para que cada lote tenga de todas las categorias."""
    return list(range(i, n_preguntas, n))


# ---------------------------------------------------------------------------------------------------------------
# Corpus indexado con cache
# ---------------------------------------------------------------------------------------------------------------
def preparar_corpus(nombre: str, hoy: date, mem, cache: Path | None) -> tuple[Path, list[dict], dict]:
    """Corpus montado e indexado con vectores. Con `cache`, lo restaura de `cache/<nombre>` si ya esta (las ids de
    las decisiones son aleatorias: las preguntas con sus ids reales se guardan junto al indice)."""
    import benchmark_duro
    from duro.comun import secciones

    base = (cache / nombre) if cache else Path(tempfile.mkdtemp(prefix=f"turbo-{nombre}-"))
    root = (base / nombre).resolve()
    listo = base / "listo.json"
    if cache and listo.exists():
        d = json.loads(listo.read_text(encoding="utf-8"))
        if d["clave"] == clave_corpus(nombre, hoy):
            return root, d["preguntas"], {**d["info"], "desde_cache": True}
    if base.exists() and cache:
        import shutil

        shutil.rmtree(base)
    base.mkdir(parents=True, exist_ok=True)
    data = benchmark_duro.corpus_por_nombre(nombre, hoy)
    preguntas = evaluar.montar_corpus(root, data, mem)
    t0 = time.perf_counter()
    mem.build_index(root, force=True, vectores=True)
    info = {"nombre": nombre, "archivos": len(data["archivos"]),
            "secciones": sum(secciones(t) for t in data["archivos"].values()),
            "decisiones": len(data["decisiones"]), "preguntas": len(preguntas),
            "indexado_s": round(time.perf_counter() - t0, 1)}
    listo.write_text(json.dumps({"clave": clave_corpus(nombre, hoy), "preguntas": preguntas, "info": info},
                                ensure_ascii=False), encoding="utf-8")
    return root, preguntas, {**info, "desde_cache": False}


# ---------------------------------------------------------------------------------------------------------------
# Traza P0
# ---------------------------------------------------------------------------------------------------------------
def _todos(texto: str, datos: list[str]) -> bool:
    t = evaluar.norm(texto)
    return bool(datos) and all(evaluar.contiene(t, d) for d in datos)


def _dentro(linea: str, rer_text: str) -> bool:
    """La linea elegida sale del trozo que puntuo el reranker (sin los puntos suspensivos de un corte)."""
    nucleo = evaluar.norm(linea).strip(" .…")[:80]
    return bool(nucleo) and nucleo in evaluar.norm(rer_text)


def fila_traza(qid: str, corpus: str, p: dict, fila: dict, ans: dict, mem) -> dict:
    tr = ans["meta"].get("traza") or {}
    datos = [evaluar.norm(d) for d in evaluar._lista(p.get("dato"))]
    pasaje = ans.get("pasaje") or ""
    resp = fila["tipo"] != "sin_respuesta"
    acierto = evaluar._acierto(fila) if resp else fila["abstencion_ok"]
    tipo = mem.tipo_pedido(p["pregunta"])
    zg = (ans.get("candidatos") or []) + (ans.get("candidatos_medir") or [])
    return {
        "id": qid, "corpus": corpus, "particion": particion(corpus), "categoria": fila["categoria"],
        "tipo": fila["tipo"], "tipo_trampa": "" if resp else fila["categoria"], "pregunta": p["pregunta"],
        "doc": evaluar._lista(p.get("doc")) or evaluar._lista(p.get("esperado")), "legado": not p.get("doc"),
        "dato": evaluar._lista(p.get("dato")), "prohibido": evaluar._lista(p.get("prohibido")),
        "ruta": tr.get("ruta", ""), "motivo": tr.get("motivo", ""), "firme": tr.get("firme"),
        "rer_text": tr.get("rer_text", ""), "linea_elegida": tr.get("linea_elegida", ""),
        "dentro_rer_text": _dentro(tr.get("linea_elegida", ""), tr.get("rer_text", "")),
        "dato_en_seccion": _todos(tr.get("top_texto", ""), datos), "dato_en_rer_text": _todos(tr.get("rer_text", ""), datos),
        "dato_en_pasaje": _todos(pasaje, datos), "tipo_pedido": tipo,
        "cumple_tipo": bool(pasaje) and bool(mem.cumple_tipo(pasaje, tipo)),
        "acierto": bool(acierto), "erronea": bool(fila["respondio"] and not acierto),
        "abstencion": not fila["respondio"], "prohibido_colado": fila.get("prohibido_colado") or [],
        "tokens_respuesta": fila["tokens"], "tokens_zona_gris": fila["zg_tokens"],
        "respuesta": ans["texto"], "pasaje": pasaje, "top_id": tr.get("top_id"), "banda": ans.get("banda", ""),
        "resultados": [{"id": r["id"], "file": r["file"], "title": r["title"]} for r in ans.get("resultados") or []],
        "zona_gris": [{"id": z["id"], "file": z["file"], "title": z["title"], "pasaje": z["pasaje"]} for z in zg],
        "umbrales": tr.get("umbrales"), "candidatos": tr.get("candidatos") or [], "fila": fila,
    }


# ---------------------------------------------------------------------------------------------------------------
# Trabajos
# ---------------------------------------------------------------------------------------------------------------
def cpu() -> str:
    """Modelo de procesador y si tiene VNNI: los modelos int8 de ONNX dan notas algo distintas segun la CPU."""
    try:
        txt = Path("/proc/cpuinfo").read_text(encoding="utf-8", errors="replace")
    except OSError:
        import platform

        return platform.processor() or platform.machine()
    modelo = next((x.split(":", 1)[1].strip() for x in txt.splitlines() if x.startswith("model name")), "?")
    flags = next((x for x in txt.splitlines() if x.startswith("flags")), "")
    extra = [f for f in ("avx512_vnni", "avx_vnni", "avx512f", "avx2") if f" {f}" in flags]
    return f"{modelo} [{' '.join(extra)}]"


def _sin_log(fn):
    prev = os.environ.get("MEM_NO_LOG")
    os.environ["MEM_NO_LOG"] = "1"
    try:
        return fn()
    finally:
        if prev is None:
            os.environ.pop("MEM_NO_LOG", None)
        else:
            os.environ["MEM_NO_LOG"] = prev


def ejecutar_shard(spec: dict, hoy: date, cache: Path | None) -> tuple[dict, list[dict]]:
    t0 = time.perf_counter()
    out: dict = {"shard": spec, "hoy": hoy.isoformat(), "cpu": cpu()}
    filas_traza: list[dict] = []
    if spec["tipo"] == "extra":
        r = subprocess.run([sys.executable, str(RAIZ / "evaluar.py"), *EXTRAS[spec["nombre"]], "--json"],
                           capture_output=True, text=True, encoding="utf-8", cwd=RAIZ)
        if r.returncode:
            raise SystemExit(f"evaluar.py fallo en {spec['nombre']}:\n{r.stderr[-3000:]}")
        out["evaluar"] = json.loads(r.stdout)
    elif spec["tipo"] == "estres":
        out["estres"] = _shard_estres(spec["lote"], hoy)
    else:
        mem = evaluar.cargar_modulo_mem(evaluar.PLANTILLA_MEM)
        mem.TRAZA = True
        root, preguntas, info = preparar_corpus(spec["corpus"], hoy, mem, cache)
        out["info"] = info
        t1 = time.perf_counter()
        _sin_log(lambda: mem.ask(root, "calentamiento del motor"))  # carga los modelos fuera de la medida
        out["frio_ms"] = round((time.perf_counter() - t1) * 1000.0, 1)
        if spec["tipo"] == "retirada":
            out["trampas_retirada"] = evaluar.evaluar_trampas_tema(root, mem, preguntas, maximo=RETIRADA_MAX)
        else:
            idx = lote(len(preguntas), spec["lote"])
            sel = [preguntas[k] for k in idx]
            capturas: list[dict] = []
            original = evaluar.preguntar

            def captura(m, r, p):
                ans = original(m, r, p)
                capturas.append(ans)
                return ans

            evaluar.preguntar = captura
            try:
                filas, boot, total = evaluar.filas_preguntas(root, mem, sel)
            finally:
                evaluar.preguntar = original
            out["info"].update(memoria_total_tokens=total, arranque_tokens=evaluar.est_tokens(boot["total_bytes"]))
            for k, p, fila, ans in zip(idx, sel, filas, capturas):
                qid = f"{spec['corpus']}-{k:03d}"
                fila.update(corpus=spec["corpus"], qid=qid, orden=k)
                filas_traza.append({**fila_traza(qid, spec["corpus"], p, fila, ans, mem), "cpu": out["cpu"]})
            out["filas"] = filas
    out["ram_pico_mb"] = evaluar.ram_pico_mb()
    out["segundos"] = round(time.perf_counter() - t0, 1)
    return out, filas_traza


def _shard_estres(i: int, hoy: date) -> dict:
    """Un lote del estres de escala: monta e indexa el corpus entero y contesta solo sus preguntas. Solo el lote 0
    mide la primera consulta en frio (como evaluar.py) y ejecuta el federado duro."""
    mem = evaluar.cargar_modulo_mem(evaluar.PLANTILLA_MEM)
    with tempfile.TemporaryDirectory() as td:
        root, data, preguntas, tiempos = evaluar.montar_estres(Path(td), mem, hoy)
        ram_idx = evaluar.ram_pico_mb()
        if i:
            _sin_log(lambda: mem.ask(root, "calentamiento del motor"))
        idx = lote(len(preguntas), i, ESTRES_LOTES)
        fs, boot, total = evaluar.filas_preguntas(root, mem, [preguntas[k] for k in idx])
    for k, f in zip(idx, fs):
        f.update(corpus=data["nombre"], orden=k)
    return {"filas": fs, "tiempos": tiempos, "arranque_tokens": evaluar.est_tokens(boot["total_bytes"]),
            "memoria_total_tokens": total, "ram_tras_indexar": ram_idx, "ram_tras_consultas": evaluar.ram_pico_mb(),
            "federado": evaluar.ejecutar_federado_duro(mem) if i == 0 else None}


def unir_estres(partes: list[dict], hoy: date) -> dict:
    import estres_escala

    est = sorted((p for p in partes if p["shard"]["tipo"] == "estres"), key=lambda p: p["shard"]["lote"])
    e0 = est[0]["estres"]
    fs = sorted((f for p in est for f in p["estres"]["filas"]), key=lambda f: f["orden"])
    ram = {"tras_indexar": max(p["estres"]["ram_tras_indexar"] or 0 for p in est),
           "tras_consultas": max(p["estres"]["ram_tras_consultas"] or 0 for p in est),
           "final": max(p.get("ram_pico_mb") or 0 for p in est)}
    return evaluar.resumir_estres(fs, estres_escala.corpus(hoy), e0["tiempos"], e0["arranque_tokens"],
                                  e0["memoria_total_tokens"], hoy, e0["federado"] or {}, ram)


# ---------------------------------------------------------------------------------------------------------------
# Metricas, diagnostico y McNemar
# ---------------------------------------------------------------------------------------------------------------
def _pct(n: int, d: int):
    return round(100.0 * n / d, 1) if d else None


def metricas_clave(rows: list[dict]) -> dict:
    q = [r for r in rows if "fila" in r]
    resp = [r for r in q if r["tipo"] != "sin_respuesta"]
    trampas = [r for r in q if r["tipo"] == "sin_respuesta"]
    aciertos = sum(r["acierto"] for r in resp)
    erroneas = sum(r["erronea"] for r in resp)
    falsas = sum(r["erronea"] for r in trampas)
    tokens = sum(r["tokens_respuesta"] + r["tokens_zona_gris"] for r in q)
    return {"preguntas": len(q), "respondibles": len(resp), "aciertos": aciertos,
            "precision_util_pct": _pct(aciertos, len(resp)), "erroneas": erroneas, "trampas": len(trampas),
            "trampas_contestadas": falsas, "no_engano_pct": _pct(len(q) - erroneas - falsas, len(q)),
            "tokens_totales": tokens, "tokens_por_acierto": round(tokens / aciertos, 1) if aciertos else None}


def diagnostico(rows: list[dict]) -> dict:
    """Erroneas (respondibles contestadas mal): cuantas ya tenian el documento correcto el primero y donde estaba
    el dato (en el trozo del reranker, en la seccion entera o en ninguno de los dos)."""
    err = [r for r in rows if "fila" in r and r["tipo"] != "sin_respuesta" and r["erronea"]]
    d1 = [r for r in err if r["fila"].get("doc_1")]
    con_dato = [r for r in d1 if r["dato"]]
    por_ruta: dict[str, int] = {}
    for r in err:
        por_ruta[r["ruta"] or "-"] = por_ruta.get(r["ruta"] or "-", 0) + 1
    return {"erroneas": len(err), "doc1_correcto": len(d1), "doc1_con_dato": len(con_dato),
            "dato_en_rer_text": sum(r["dato_en_rer_text"] for r in con_dato),
            "dato_en_seccion": sum(r["dato_en_seccion"] for r in con_dato),
            "dato_en_seccion_no_en_rer_text": sum(r["dato_en_seccion"] and not r["dato_en_rer_text"] for r in con_dato),
            "dato_en_ninguno": sum(not r["dato_en_seccion"] and not r["dato_en_rer_text"] for r in con_dato),
            "con_prohibido": sum(bool(r["prohibido_colado"]) for r in d1),
            "linea_fuera_de_rer_text": sum(not r["dentro_rer_text"] for r in con_dato),
            "por_ruta": dict(sorted(por_ruta.items()))}


def mcnemar_exacto(b: int, c: int) -> float:
    """p bilateral exacto de McNemar (binomial con p = 0,5 sobre los pares discordantes)."""
    n = b + c
    if n == 0:
        return 1.0
    k = min(b, c)
    return min(1.0, 2.0 * sum(math.comb(n, i) for i in range(k + 1)) / 2 ** n)


def leer_traza(traza) -> list[dict]:
    if isinstance(traza, list):
        return traza
    with open(traza, encoding="utf-8") as f:
        return [json.loads(x) for x in f if x.strip()]


def comparar_mcnemar(traza_a, traza_b) -> dict:
    """Aciertos pareados por id de pregunta (trampas: abstenerse es acierto). b: A acierta y B falla; c: al reves."""
    a = {r["id"]: r for r in leer_traza(traza_a) if "fila" in r}
    b = {r["id"]: r for r in leer_traza(traza_b) if "fila" in r}
    comunes = sorted(set(a) & set(b))

    def bloque(ids: list[str]) -> dict:
        nb = sum(a[i]["acierto"] and not b[i]["acierto"] for i in ids)
        nc = sum(b[i]["acierto"] and not a[i]["acierto"] for i in ids)
        ka, kb = sum(a[i]["acierto"] for i in ids), sum(b[i]["acierto"] for i in ids)
        return {"n": len(ids), "aciertos_a": ka, "aciertos_b": kb, "diferencia": kb - ka,
                "solo_a": nb, "solo_b": nc, "p": round(mcnemar_exacto(nb, nc), 5)}

    grupos: dict[str, dict[str, list[str]]] = {"categoria": {}, "particion": {}}
    for i in comunes:
        grupos["categoria"].setdefault(a[i]["categoria"] or "-", []).append(i)
        grupos["particion"].setdefault(a[i]["particion"] or "-", []).append(i)
    return {"global": bloque(comunes), "solo_en_a": len(set(a) - set(b)), "solo_en_b": len(set(b) - set(a)),
            **{g: {k: bloque(v) for k, v in sorted(d.items())} for g, d in grupos.items()},
            "cambios": [{"id": i, "categoria": a[i]["categoria"], "pregunta": a[i]["pregunta"],
                         "a": a[i]["acierto"], "b": b[i]["acierto"]} for i in comunes if a[i]["acierto"] != b[i]["acierto"]]}


# ---------------------------------------------------------------------------------------------------------------
# Union de trabajos
# ---------------------------------------------------------------------------------------------------------------
def unir(partes: list[dict], trazas: list[dict]) -> dict:
    filas, info, extras = [], {}, {}
    tiempos = {}
    for pt in partes:
        spec = pt["shard"]
        tiempos[spec["nombre"]] = pt.get("segundos")
        if spec["tipo"] == "extra":
            extras.update(pt["evaluar"])
            continue
        if spec["tipo"] == "estres":
            continue
        c = spec["corpus"]
        dst = info.setdefault(c, {"nombre": c})
        for k in ("archivos", "secciones", "decisiones", "preguntas", "indexado_s", "memoria_total_tokens",
                  "arranque_tokens"):
            if k in pt["info"]:
                dst.setdefault(k, pt["info"][k])
        if spec["tipo"] == "retirada":
            dst["trampas_retirada"] = pt["trampas_retirada"]
        filas += pt.get("filas") or []
    esperados = {s["nombre"] for s in shards()}
    faltan = sorted(esperados - set(tiempos))
    orden = {c: i for i, c in enumerate(CORPUS)}
    filas.sort(key=lambda f: (orden[f["corpus"]], f["orden"]))
    corpus = [info[c] for c in CORPUS if c in info]
    salida = dict(extras)
    if any(p["shard"]["tipo"] == "estres" for p in partes):
        salida["estres_escala"] = unir_estres(partes, date.fromisoformat(partes[0]["hoy"]))
    if "benchmark" in salida and "anti_overfit" in salida:
        salida["sobreajuste"] = evaluar.diagnostico_sobreajuste(salida["benchmark"], salida["anti_overfit"])
    if filas:
        r = evaluar.resumir_duro(filas, corpus)
        r["nombre"] = f"BENCHMARK DURO v2 ({len(filas)} preguntas, {len(corpus)} proyectos inventados, no secreto)"
        r["fecha"] = partes[0]["hoy"]
        r["muestra"] = None
        r["ram_pico_mb"] = max((p.get("ram_pico_mb") or 0 for p in partes
                               if p["shard"]["tipo"] not in ("extra", "estres")), default=None)
        salida["duro"] = r
    filas_t = sorted(trazas, key=lambda t: (orden[t["corpus"]], t["fila"]["orden"]))
    salida["turbo"] = {
        "trabajos": len(tiempos), "faltan": faltan, "segundos_por_trabajo": tiempos,
        "cpu_por_trabajo": {p["shard"]["nombre"]: p.get("cpu") for p in partes},
        "frio_ms_max": max((p.get("frio_ms") or 0 for p in partes), default=0),
        "indices_desde_cache": sum(bool(p.get("info", {}).get("desde_cache")) for p in partes),
        "metricas": metricas_clave(filas_t),
        "particiones": {k: metricas_clave([t for t in filas_t if t["particion"] == k]) for k in ("dev", "test")},
        "diagnostico": diagnostico(filas_t),
    }
    return salida


def cabeceras_traza(salida: dict) -> list[dict]:
    """Una linea por corpus en la traza: lo que necesita la repeticion offline ademas de las preguntas."""
    duro = salida.get("duro") or {}
    return [{"_tipo": "corpus", **{k: v for k, v in c.items() if k not in ("respondibles", "trampas")},
             "trampas_retirada": c.get("trampas_retirada")} for c in (duro.get("por_corpus") or {}).values()]


def tabla(salida: dict) -> str:
    t = salida.get("turbo") or {}
    d = salida.get("duro") or {}
    lin = ["| Metrica | Global | dev | test |", "|---|---|---|---|"]
    m, pa = t.get("metricas") or {}, t.get("particiones") or {}

    def fila(nombre, clave, suf=""):
        vals = [m.get(clave)] + [(pa.get(k) or {}).get(clave) for k in ("dev", "test")]
        lin.append(f"| {nombre} | " + " | ".join("-" if v is None else f"{v}{suf}" for v in vals) + " |")

    fila("Precision util", "precision_util_pct", " %")
    fila("Tasa de no-engano", "no_engano_pct", " %")
    fila("Tokens por acierto", "tokens_por_acierto")
    fila("Aciertos", "aciertos")
    fila("Erroneas", "erroneas")
    fila("Trampas contestadas", "trampas_contestadas")
    lat = d.get("latencia_ms") or {}
    lin += ["", f"Latencia p50 {lat.get('p50')} ms, p95 {lat.get('p95')} ms, p99 {lat.get('p99')} ms "
                f"(arranque en frio aparte: max {t.get('frio_ms_max')} ms). RAM pico {d.get('ram_pico_mb')} MB."]
    g = d.get("global") or {}
    lin.append(f"Duro v2: aciertos {g.get('aciertos')}/{g.get('n')} ({g.get('aciertos_pct')} %), doc@1 "
               f"{g.get('doc1_pct')} %, erroneas {g.get('erroneas')}, abstenciones {g.get('abstenciones')}, "
               f"prohibidos {g.get('prohibidos')}.")
    dg = t.get("diagnostico") or {}
    if dg:
        lin.append(f"Diagnostico: {dg['erroneas']} erroneas; {dg['doc1_correcto']} con doc@1 correcto "
                   f"({dg['doc1_con_dato']} con dato): dato en rer_text {dg['dato_en_rer_text']}, en la seccion "
                   f"{dg['dato_en_seccion']} (solo en la seccion {dg['dato_en_seccion_no_en_rer_text']}), en ninguno "
                   f"{dg['dato_en_ninguno']}; con prohibido {dg['con_prohibido']}. Por ruta: {dg['por_ruta']}.")
    if t.get("faltan"):
        lin.append(f"FALTAN TRABAJOS: {', '.join(t['faltan'])}")
    return "\n".join(lin)


# ---------------------------------------------------------------------------------------------------------------
# Repeticion offline
# ---------------------------------------------------------------------------------------------------------------
PUNTUADO = ("doc_1", "doc_k", "rr", "pasaje_ok", "prohibido_colado", "dato_laxo_ok", "datos_pasaje", "datos_texto",
            "dato_ok", "dato_en_cabecera", "zg_doc", "zg_dato", "zg5_doc", "zg5_dato", "zg_prohibido",
            "abstencion_ok", "refuta")


def repuntuar(r: dict) -> dict:
    """Puntua otra vez una pregunta solo con lo guardado (respuesta, pasaje, resultados, zona gris), con las mismas
    reglas que evaluar.filas_preguntas."""
    norm, contiene, es_doc = evaluar.norm, evaluar.contiene, evaluar._es_doc
    f = dict(r["fila"])
    res, texto = r["resultados"], r["respuesta"]
    if r["tipo"] == "sin_respuesta":
        f["abstencion_ok"] = not res
        if r["doc"]:
            f["refuta"] = bool(res) and any(es_doc(res[0], d) for d in r["doc"])
        return f
    datos = [norm(d) for d in r["dato"]]
    prohibidos = [norm(x) for x in r["prohibido"]]
    nt, npas = norm(texto), norm(r["pasaje"])
    pos = next((i for i, x in enumerate(res, 1) if any(es_doc(x, d, r["legado"]) for d in r["doc"])), None)
    f.update(doc_1=pos == 1, doc_k=pos is not None, rr=1.0 / pos if pos else 0.0,
             pasaje_ok=bool(datos) and any(contiene(npas, d) for d in datos),
             prohibido_colado=[x for x in prohibidos if contiene(nt, x)])
    limpio = not f["prohibido_colado"]
    f["dato_laxo_ok"] = bool(datos) and all(contiene(nt, d) for d in datos) and limpio
    f["datos_pasaje"] = sum(contiene(npas, d) for d in datos) if pos == 1 else 0
    f["datos_texto"] = sum(contiene(nt, d) for d in datos)
    f["dato_ok"] = bool(datos) and pos == 1 and all(contiene(npas, d) for d in datos) and limpio
    cab = norm(texto.split(" | +")[0].split(" | rel: ")[0])
    f["dato_en_cabecera"] = bool(datos) and pos == 1 and all(contiene(cab, d) for d in datos)

    def rescate(zs):
        buenos = [z for z in zs if any(es_doc(z, d, r["legado"]) for d in r["doc"])]
        return bool(buenos), bool(buenos) and (not datos or any(
            all(contiene(norm(z["pasaje"]), d) for d in datos) for z in buenos))

    zg = r["zona_gris"][:f.get("zg_n", 0)]
    f["zg_doc"], f["zg_dato"] = rescate(zg)
    f["zg5_doc"], f["zg5_dato"] = rescate(r["zona_gris"])
    return f


def simular_umbrales(rows: list[dict], alto: float, medio: float, salto: float) -> dict:
    """Estimacion con otros umbrales del reranker, solo con los top-15 guardados. Las preguntas que no salieron por
    el reranker (codigo, vigente, exacto, enlace) no cambian. Si cambia el aceptado, el nuevo primero se puntua con
    su trozo del reranker como pasaje (aproximacion: no repite la extraccion ni los filtros de entidad)."""
    q = [r for r in rows if "fila" in r]
    aciertos = erroneas = falsas = cambian = 0
    for r in q:
        resp = r["tipo"] != "sin_respuesta"
        ok, err = r["acierto"], r["erronea"]
        u, cands = r.get("umbrales"), r.get("candidatos") or []
        if u and cands and r["ruta"] in ("reranker", "abstencion", "reserva"):
            def pasa(c, hi, mid, gap):
                return c["logit"] >= hi or (c["logit"] >= mid and c["salto"] >= gap)

            nuevos = [c for c in cands if pasa(c, alto, medio, salto) or c["vigente"]
                      or (c["aceptado"] and not pasa(c, u["high"], u["mid"], u["gap"]))]
            antes = [c["id"] for c in cands if c["aceptado"]]
            if [c["id"] for c in nuevos] != antes:
                cambian += 1
                if not nuevos:
                    ok, err = (not resp), False
                else:
                    c = nuevos[0]
                    if resp:
                        datos = [evaluar.norm(d) for d in r["dato"]]
                        prohib = [evaluar.norm(x) for x in r["prohibido"]]
                        doc_ok = any(evaluar._es_doc(c, d, r["legado"]) for d in r["doc"])
                        t = evaluar.norm(c["rer_text"])
                        ok = doc_ok and (all(evaluar.contiene(t, d) for d in datos) if datos else True) and not any(
                            evaluar.contiene(t, x) for x in prohib)
                        err = not ok
                    else:
                        ok, err = False, True
        if resp:
            aciertos += ok
            erroneas += err
        else:
            falsas += err
    resp_n = sum(r["tipo"] != "sin_respuesta" for r in q)
    return {"umbrales": [alto, medio, salto], "cambian": cambian, "aciertos": aciertos,
            "precision_util_pct": _pct(aciertos, resp_n), "erroneas": erroneas, "trampas_contestadas": falsas,
            "no_engano_pct": _pct(len(q) - erroneas - falsas, len(q)), "estimado": True}


def replay(traza: Path, resumen: Path | None = None, umbrales: str = "") -> dict:
    t0 = time.perf_counter()
    rows = leer_traza(traza)
    corpus = [r for r in rows if r.get("_tipo") == "corpus"]
    preguntas = [r for r in rows if "fila" in r]
    distintas = []
    for r in preguntas:
        nueva = repuntuar(r)
        dif = [k for k in PUNTUADO if k in r["fila"] and nueva.get(k) != r["fila"][k]]
        if dif:
            distintas.append({"id": r["id"], "campos": dif})
        r["fila"] = nueva
        resp = r["tipo"] != "sin_respuesta"
        r["acierto"] = bool(evaluar._acierto(nueva) if resp else nueva["abstencion_ok"])
        r["erronea"] = bool(nueva["respondio"] and not r["acierto"])
    info = [{k: v for k, v in c.items() if k != "_tipo"} for c in corpus]
    for c in info:
        if c.get("trampas_retirada") and "fallos" not in c["trampas_retirada"]:
            c["trampas_retirada"]["fallos"] = []
    duro = evaluar.resumir_duro([r["fila"] for r in preguntas], info) if preguntas else {}
    out = {"preguntas": len(preguntas), "puntuado_distinto": distintas, "metricas": metricas_clave(preguntas),
           "particiones": {k: metricas_clave([r for r in preguntas if r["particion"] == k]) for k in ("dev", "test")},
           "diagnostico": diagnostico(preguntas), "global": duro.get("global"),
           "trampas_total": (duro.get("trampas") or {}).get("total"), "latencia_ms": duro.get("latencia_ms")}
    if umbrales:
        alto, medio, *resto = (float(x) for x in umbrales.split(","))
        u0 = next((r["umbrales"] for r in preguntas if r.get("umbrales")), {"gap": 0.6})
        out["simulacion"] = simular_umbrales(preguntas, alto, medio, resto[0] if resto else u0["gap"])
    if resumen:
        ref = json.loads(Path(resumen).read_text(encoding="utf-8"))
        ref_d, ref_t = ref.get("duro") or {}, ref.get("turbo") or {}
        claves = {"global": (duro.get("global"), ref_d.get("global")),
                  "trampas": ((duro.get("trampas") or {}).get("total"), (ref_d.get("trampas") or {}).get("total")),
                  "metricas": (out["metricas"], ref_t.get("metricas")),
                  "diagnostico": (out["diagnostico"], ref_t.get("diagnostico"))}
        out["reproduce"] = {k: a == b for k, (a, b) in claves.items()}
    out["segundos"] = round(time.perf_counter() - t0, 3)
    return out


# ---------------------------------------------------------------------------------------------------------------
# Comparacion con un --duro de referencia
# ---------------------------------------------------------------------------------------------------------------
def comparar_base(base: dict, turbo: dict) -> dict:
    """Mismas cifras y mismas preguntas falladas que un `evaluar.py --duro --json` (latencias y RAM aparte)."""
    a, b = base.get("duro") or base, turbo.get("duro") or turbo
    dif = []
    for k in ("global", "trampas_mismo_tema", "trampas_otro_dominio"):
        if a.get(k) != b.get(k):
            dif.append({"bloque": k, "base": a.get(k), "turbo": b.get(k)})
    for bloque in ("categorias", "trampas"):
        for c in sorted(set(a.get(bloque) or {}) | set(b.get(bloque) or {})):
            if (a.get(bloque) or {}).get(c) != (b.get(bloque) or {}).get(c):
                dif.append({"bloque": f"{bloque}.{c}", "base": a[bloque].get(c), "turbo": b[bloque].get(c)})
    ra, rb = a.get("retirada") or {}, b.get("retirada") or {}
    if (ra.get("n"), ra.get("abstiene")) != (rb.get("n"), rb.get("abstiene")):
        dif.append({"bloque": "retirada", "base": [ra.get("n"), ra.get("abstiene")],
                    "turbo": [rb.get("n"), rb.get("abstiene")]})
    fa = {(f["corpus"], f["pregunta"]) for f in a.get("fallos") or []}
    fb = {(f["corpus"], f["pregunta"]) for f in b.get("fallos") or []}
    return {"identico": not dif and fa == fb, "diferencias": dif, "fallos_base": len(fa), "fallos_turbo": len(fb),
            "solo_fallan_en_base": sorted(fa - fb), "solo_fallan_en_turbo": sorted(fb - fa)}


# ---------------------------------------------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------------------------------------------
def _escribir_jsonl(ruta: Path, filas: list[dict]) -> None:
    with open(ruta, "w", encoding="utf-8") as f:
        for x in filas:
            f.write(json.dumps(x, ensure_ascii=False) + "\n")


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--replay-traza", default="", help="Traza JSONL que repetir sin modelos")
    ap.add_argument("--resumen", default="", help="Con --replay-traza: JSON de merge con el que comprobar")
    ap.add_argument("--umbrales", default="", help="Con --replay-traza: simula 'alto,medio[,salto]'")
    ap.add_argument("--max-segundos", type=float, default=0, help="Con --replay-traza: falla si tarda mas")
    sub = ap.add_subparsers(dest="cmd")
    p = sub.add_parser("plan")
    p.add_argument("--hoy", default="")
    for nombre in ("preindex", "shard"):
        p = sub.add_parser(nombre)
        p.add_argument("--hoy", default="")
        p.add_argument("--cache-indices", default="")
        p.add_argument("--corpus", default="")
        p.add_argument("--nombre", default="")
        p.add_argument("--json", default="")
        p.add_argument("--guardar-traza", default="")
    p = sub.add_parser("merge")
    p.add_argument("partes")
    p.add_argument("--json", default="")
    p.add_argument("--guardar-traza", default="")
    p.add_argument("--markdown", action="store_true")
    p = sub.add_parser("comparar")
    p.add_argument("traza_a")
    p.add_argument("traza_b")
    p = sub.add_parser("base")
    p.add_argument("base_json")
    p.add_argument("turbo_json")
    a = ap.parse_args(argv)

    if a.replay_traza:
        r = replay(Path(a.replay_traza), Path(a.resumen) if a.resumen else None, a.umbrales)
        print(json.dumps(r, ensure_ascii=False, indent=2))
        malo = bool(r["puntuado_distinto"]) or not all((r.get("reproduce") or {"_": True}).values())
        if a.max_segundos and r["segundos"] > a.max_segundos:
            print(f"ERROR: la repeticion tardo {r['segundos']} s (> {a.max_segundos} s)", file=sys.stderr)
            malo = True
        return 1 if malo else 0
    hoy = date.fromisoformat(a.hoy) if getattr(a, "hoy", "") else date.today()
    if a.cmd == "plan":
        pl = plan(hoy)
        print("matrix=" + json.dumps({"include": pl["shards"]}))
        print("claves=" + json.dumps(pl["claves"]))
        print("corpus=" + json.dumps(list(CORPUS)))
        print("hoy=" + pl["hoy"])
        return 0
    if a.cmd == "preindex":
        os.environ["MEM_NO_WORKER"] = "1"
        mem = evaluar.cargar_modulo_mem(evaluar.PLANTILLA_MEM)
        _, preguntas, info = preparar_corpus(a.corpus, hoy, mem, Path(a.cache_indices))
        print(json.dumps(info, ensure_ascii=False))
        return 0
    if a.cmd == "shard":
        spec = next((s for s in shards() if s["nombre"] == a.nombre), None)
        if spec is None:
            print(f"trabajo desconocido: {a.nombre}", file=sys.stderr)
            return 2
        out, filas = ejecutar_shard(spec, hoy, Path(a.cache_indices) if a.cache_indices else None)
        Path(a.json or "parte.json").write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
        if a.guardar_traza:
            _escribir_jsonl(Path(a.guardar_traza), filas)
        print(f"{a.nombre}: {out['segundos']} s, {len(filas)} preguntas, RAM {out['ram_pico_mb']} MB")
        return 0
    if a.cmd == "merge":
        t0 = time.perf_counter()
        base = Path(a.partes)
        partes = [json.loads(x.read_text(encoding="utf-8")) for x in sorted(base.rglob("parte*.json"))]
        trazas = [t for x in sorted(base.rglob("traza*.jsonl")) for t in leer_traza(x)]
        salida = unir(partes, trazas)
        if a.json:
            Path(a.json).write_text(json.dumps(salida, ensure_ascii=False, indent=2), encoding="utf-8")
        if a.guardar_traza:
            orden = {c: i for i, c in enumerate(CORPUS)}
            _escribir_jsonl(Path(a.guardar_traza), cabeceras_traza(salida) + sorted(
                trazas, key=lambda t: (orden[t["corpus"]], t["fila"]["orden"])))
        print(tabla(salida))
        print(f"\nUnion de {len(partes)} trabajos y {len(trazas)} filas de traza en "
              f"{time.perf_counter() - t0:.2f} s")
        return 1 if salida["turbo"]["faltan"] else 0
    if a.cmd == "comparar":
        print(json.dumps(comparar_mcnemar(a.traza_a, a.traza_b), ensure_ascii=False, indent=2))
        return 0
    if a.cmd == "base":
        r = comparar_base(json.loads(Path(a.base_json).read_text(encoding="utf-8")),
                          json.loads(Path(a.turbo_json).read_text(encoding="utf-8")))
        print(json.dumps(r, ensure_ascii=False, indent=2))
        return 0 if r["identico"] else 1
    ap.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
