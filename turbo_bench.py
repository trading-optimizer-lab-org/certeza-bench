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
  Techo con agente   = (aciertos + fallos cuyo documento y dato ensena la zona gris) / respondibles: top-3 y top-5
                       sobre abstenciones; "verifica" suma las erroneas [VERIFICA] rescatables por sus alternativas.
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
import mcp_tools  # noqa: E402  (el de la candidata: con --motor, la carpeta base entra antes en sys.path)

CORPUS = ("brezo", "ortzadar", "klinik", "solaris", "academia")
DEV = ("brezo", "ortzadar", "klinik")
TEST = ("solaris", "academia")
# Ola 4: dev2, preguntas de diseno escritas a ciegas (sin ver test) sobre los corpus de dev y del estres.
DEV2 = ("brezo2", "ortzadar2", "klinik2", "estres2")
LOTES = 4
ESTRES_LOTES = 4  # el estres de escala indexa en cada trabajo (~55 s de vectores) y reparte sus 65 preguntas
RETIRADA_MAX = 20  # igual que ejecutar_duro sin muestra
EXTRAS = (
    "clasicas-estandar",
    "clasicas-desarrollo",
    "clasicas-notas-largas",
    "clasicas-anti-overfit",
    "clasicas-anti-overfit-trampas-0",
    "clasicas-anti-overfit-trampas-1",
    "clasicas-federado",
    "calibracion-0",
    "calibracion-1",
)


def particion(corpus: str) -> str:
    return "dev" if corpus in DEV else "test" if corpus in TEST else "dev2" if corpus in DEV2 else ""


# ---------------------------------------------------------------------------------------------------------------
# Plan y claves de cache
# ---------------------------------------------------------------------------------------------------------------
def _hash_archivo(rel: str) -> str:
    return hashlib.sha256((RAIZ / rel).read_bytes()).hexdigest()


def huella_indexador_vectores(motor_path: Path | None = None) -> str:
    """Huella de lo unico que cambia los vectores guardados en docs_vec: modelo ONNX y parametros de troceo/esquema.
    Desacoplada del resto de `plantilla/mem.py` y `evaluar.py` para que los commits del motor no invaliden la cache."""
    mem = evaluar.cargar_modulo_mem(motor_path or evaluar.PLANTILLA_MEM)
    spec = {
        "schema": getattr(mem, "SCHEMA_VERSION", None),
        "chunk_v": getattr(mem, "SEM_CHUNK_VERSION", None),
        "chunk_chars": getattr(mem, "SEM_CHUNK_CHARS", None),
        "chunk_overlap": getattr(mem, "SEM_CHUNK_OVERLAP", None),
        "prefix_chars": getattr(mem, "SEM_PREFIX_CHARS", None),
        "min_content": getattr(mem, "SEM_MIN_CONTENT_CHARS", None),
        "responde_a_chars": getattr(mem, "RESPONDE_A_CHARS", None),
        "sem_models": getattr(mem, "SEM_MODELS", None),
        "modelos_py": _hash_archivo("nube/modelos.py"),
    }
    raw = json.dumps(spec, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:12]


def _hash_contenido_corpus(data: dict) -> str:
    """Hash solo del contenido indexable (archivos, decisiones y config), nunca de `preguntas`."""
    payload = {
        "archivos": data.get("archivos") or {},
        "decisiones": data.get("decisiones") or [],
        "config": data.get("config") or {},
    }
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False,
                     default=lambda b: b.hex() if isinstance(b, bytes) else str(b)).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:16]


def _corpus_duro(nombre: str, hoy: date, *, responde_a_ciego: bool = False) -> dict:
    import benchmark_duro

    data = benchmark_duro.corpus_por_nombre(nombre, hoy)
    if responde_a_ciego:
        from duro.responde_a_ciego import anotar_corpus

        data = anotar_corpus(data)
    return data


def clave_corpus(nombre: str, hoy: date, *, responde_a_ciego: bool = False, motor_path: Path | None = None) -> str:
    """Cambia SOLO si cambia el contenido del corpus, el modo Responde a:, el modelo ONNX o los parametros de troceo."""
    data = _corpus_duro(nombre, hoy, responde_a_ciego=responde_a_ciego)
    h = hashlib.sha256(f"{_hash_contenido_corpus(data)}:{huella_indexador_vectores(motor_path)}".encode("utf-8"))
    suf = "ra" if responde_a_ciego else "std"
    return f"turbo-vec-{nombre}-{suf}-{hoy.isoformat()}-{h.hexdigest()[:16]}"


def clave_estres(hoy: date, *, motor_path: Path | None = None) -> str:
    """Clave de cache de vectores de estres-escala: depende SOLO del generador del corpus + modelo ONNX/indexador."""
    import estres_escala

    data = estres_escala.corpus(hoy)
    h = hashlib.sha256(f"{_hash_contenido_corpus(data)}:{huella_indexador_vectores(motor_path)}".encode("utf-8"))
    return f"turbo-vec-estres-{hoy.isoformat()}-{h.hexdigest()[:16]}"


def shards(solo_dev: bool = False, sin_test: bool = False, dev2: bool = False) -> list[dict]:
    """`solo_dev`: dev + calibracion. `sin_test` (Ola 3): todo menos los corpus de test sellado (dev, retirada de dev,
    estres, clasicas y calibracion), para disenar y hacer ablaciones sin mirar `test`."""
    out = []
    corpus_lista = (DEV if (solo_dev or sin_test) else CORPUS) + (DEV2 if dev2 else ())
    for c in corpus_lista:
        out += [{"nombre": f"{c}-q{i}", "tipo": "preguntas", "corpus": c, "lote": i} for i in range(LOTES)]
        out.append({"nombre": f"{c}-retirada", "tipo": "retirada", "corpus": c, "lote": -1})
    if solo_dev:
        return out + [{"nombre": n, "tipo": "extra", "corpus": "", "lote": -1} for n in ("calibracion-0", "calibracion-1")]
    out += [{"nombre": f"estres-q{i}", "tipo": "estres", "corpus": "", "lote": i} for i in range(ESTRES_LOTES)]
    out.append({"nombre": "estres-federado", "tipo": "estres_federado", "corpus": "", "lote": -1})
    return out + [{"nombre": n, "tipo": "extra", "corpus": "", "lote": -1} for n in EXTRAS]


def plan(hoy: date, *, responde_a_ciego: bool = False, solo_dev: bool = False, sin_test: bool = False,
         dev2: bool = False) -> dict:
    corpus_lista = (DEV if (solo_dev or sin_test) else CORPUS) + (DEV2 if dev2 else ())
    claves = {c: clave_corpus(c, hoy, responde_a_ciego=responde_a_ciego) for c in corpus_lista}
    claves_std = {c: clave_corpus(c, hoy, responde_a_ciego=False) for c in corpus_lista} if responde_a_ciego else dict(claves)
    cl_est = clave_estres(hoy)
    return {
        "hoy": hoy.isoformat(),
        "shards": shards(solo_dev=solo_dev, sin_test=sin_test, dev2=dev2),
        "claves": claves,
        "claves_std": claves_std,
        "clave_estres": cl_est,
        "claves_todas": {**claves, **({} if solo_dev else {"estres": cl_est})},
        "corpus": list(corpus_lista) + ([] if solo_dev else ["estres"]),
    }


def lote(n_preguntas: int, i: int, n: int = LOTES) -> list[int]:
    """Indices del lote i: intercalados (i, i+n, ...) para que cada lote tenga de todas las categorias."""
    return list(range(i, n_preguntas, n))


# ---------------------------------------------------------------------------------------------------------------
# Corpus indexado con cache
# ---------------------------------------------------------------------------------------------------------------
def preparar_corpus(nombre: str, hoy: date, mem, cache: Path | None, *, responde_a_ciego: bool = False,
                    motor_path: Path | None = None) -> tuple[Path, list[dict], dict]:
    """Corpus montado e indexado con vectores. Con `cache`, restaura los vectores ya calculados y reconstruye solo
    el indice lexico con el motor actual (0 vectores recalculados si coinciden los trozos y el modelo)."""
    from duro.comun import secciones

    sub = f"{nombre}-ra" if responde_a_ciego else nombre
    base = (cache / sub) if cache else Path(tempfile.mkdtemp(prefix=f"turbo-{sub}-"))
    root = (base / nombre).resolve()
    listo = base / "listo.json"
    clave = clave_corpus(nombre, hoy, responde_a_ciego=responde_a_ciego, motor_path=motor_path)
    if cache and listo.exists():
        d = json.loads(listo.read_text(encoding="utf-8"))
        if d.get("clave") == clave and root.exists():
            t0 = time.perf_counter()
            idx = mem.build_index(root, force=True, vectores=True)
            vec_calc = (idx.get("vectores") or {}).get("calculados", 0)
            return root, d["preguntas"], {
                **d["info"],
                "desde_cache": vec_calc == 0,
                "vectores_recalculados": vec_calc,
                "refresco_lexico_s": round(time.perf_counter() - t0, 2),
                **({"conformal": idx["conformal"]} if idx.get("conformal") else {}),
            }
    if base.exists() and cache:
        import shutil

        shutil.rmtree(base)
    base.mkdir(parents=True, exist_ok=True)
    data = _corpus_duro(nombre, hoy, responde_a_ciego=responde_a_ciego)
    preguntas = evaluar.montar_corpus(root, data, mem, reindex=not nombre.startswith("estres"))
    t0 = time.perf_counter()
    idx_info = mem.build_index(root, force=True, vectores=True)
    info = {"nombre": nombre, "archivos": len(data["archivos"]),
            "secciones": sum(secciones(t) for t in data["archivos"].values()),
            "decisiones": len(data["decisiones"]), "preguntas": len(preguntas),
            "indexado_s": round(time.perf_counter() - t0, 1),
            "responde_a_ciego": bool(responde_a_ciego)}
    if idx_info.get("conformal"):
        info["conformal"] = idx_info["conformal"]
    listo.write_text(json.dumps({"clave": clave, "preguntas": preguntas, "info": info},
                                ensure_ascii=False), encoding="utf-8")
    return root, preguntas, {**info, "desde_cache": False}


def preparar_estres(hoy: date, mem, cache: Path | None, *, motor_path: Path | None = None) -> tuple[Path, dict, list[dict], dict]:
    """Monta o restaura desde cache el corpus de estres-escala con vectores precalculados.
    Al restaurar desde cache reconstruye el indice lexico con `mem` (~0,8 s) conservando `docs_vec` (0 s de ONNX)."""
    import estres_escala

    if not cache:
        td = Path(tempfile.mkdtemp(prefix="turbo-estres-"))
        root, data, preguntas, tiempos = evaluar.montar_estres(td, mem, hoy)
        return root, data, preguntas, {**tiempos, "desde_cache": False, "_tmp": str(td)}
    base = cache / "estres"
    listo = base / "listo.json"
    clave = clave_estres(hoy, motor_path=motor_path)
    if listo.exists():
        d = json.loads(listo.read_text(encoding="utf-8"))
        root = (base / estres_escala.NOMBRE).resolve()
        if d.get("clave") == clave and root.exists():
            data = estres_escala.corpus(hoy)
            tiempos = dict(d.get("tiempos") or {})
            t0 = time.perf_counter()
            idx = mem.build_index(root, force=True)
            tiempos["indice_lexico_s"] = round(time.perf_counter() - t0, 2)
            tiempos["documentos_indexados"] = idx.get("total_docs")
            t0 = time.perf_counter()
            sem = mem.get_semantic_ctx(mem.load_config(root))
            tiempos["carga_modelo_s"] = round(time.perf_counter() - t0, 2)
            if sem is not None:
                with mem.Ctx(root, index=False) as ctx:
                    t0 = time.perf_counter()
                    n_vec = mem._ensure_vectors(ctx.conn, sem)
                    tiempos["vectores_s"] = round(time.perf_counter() - t0, 2)
                    tiempos["vectores_recalculados"] = n_vec
                    tiempos["trozos"] = ctx.conn.execute("SELECT COUNT(*) FROM docs_vec").fetchone()[0]
                tiempos["desde_cache"] = (n_vec == 0)
                if os.environ.get("MEM_CONFORMAL") == "1":
                    import calibracion_conformal

                    conf = calibracion_conformal.calibrar_proyecto(root, mem)
                    tiempos["calibracion_conformal_ms"] = conf.get("calibracion_ms")
                    tiempos["conformal"] = {k: conf.get(k) for k in ("aplicado", "base", "calibrado", "delta", "resumen")}
            else:
                tiempos["vectores_s"] = None
                tiempos["desde_cache"] = False
            tiempos["indexado_total_s"] = round(tiempos["indice_lexico_s"] + (tiempos["vectores_s"] or 0.0), 2)
            return root, data, d["preguntas"], tiempos
    if base.exists():
        import shutil

        shutil.rmtree(base)
    base.mkdir(parents=True, exist_ok=True)
    root, data, preguntas, tiempos = evaluar.montar_estres(base, mem, hoy)
    listo.write_text(json.dumps({"clave": clave, "preguntas": preguntas, "tiempos": tiempos},
                                ensure_ascii=False), encoding="utf-8")
    return root, data, preguntas, {**tiempos, "desde_cache": False}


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


def salida_mcp(ans: dict, p: dict) -> tuple[bool, int]:
    """Lo que recibe un agente por MCP (mcp_tools.formatear_ask sobre la misma salida del motor): si una linea de
    candidato (alternativa de [VERIFICA] o zona gris) trae el pasaje entero del documento correcto con su dato, con
    el mismo criterio que la zona gris de evaluar.py, y los tokens de ese texto."""
    if "estado" not in ans:  # motor antiguo sin estado: no hay formato MCP que medir
        return False, evaluar.est_tokens(len(ans.get("texto", "").encode("utf-8")))
    _, texto = mcp_tools.formatear_ask(ans)
    tokens = evaluar.est_tokens(len(texto.encode("utf-8")))
    docs, legado = evaluar._lista(p.get("doc")) or evaluar._lista(p.get("esperado")), not p.get("doc")
    datos = [evaluar.norm(d) for d in evaluar._lista(p.get("dato"))]
    lineas = texto.splitlines()
    for z in ans.get("candidatos") or []:
        if not any(evaluar._es_doc(z, d, legado) for d in docs):
            continue
        pas = mcp_tools.una_linea(z["pasaje"])
        if any(ln.lstrip().startswith(f"[{z['id']}]") and ln.endswith(pas) for ln in lineas) and all(
                evaluar.contiene(evaluar.norm(z["pasaje"]), d) for d in datos):
            return True, tokens
    return False, tokens


def fila_traza(qid: str, corpus: str, p: dict, fila: dict, ans: dict, mem) -> dict:
    tr = ans["meta"].get("traza") or {}
    mcp_rescate, mcp_tokens = salida_mcp(ans, p)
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
        "respuesta": ans["texto"], "pasaje": pasaje, "top_id": tr.get("top_id"), "banda": ans.get("banda", ""), "nota_pasaje": tr.get("nota_pasaje"),
        "resultados": [{"id": r["id"], "file": r["file"], "title": r["title"]} for r in ans.get("resultados") or []],
        "zona_gris": [{"id": z["id"], "file": z["file"], "title": z["title"], "pasaje": z["pasaje"]} for z in zg],
        "umbrales": tr.get("umbrales"), "candidatos": tr.get("candidatos") or [], "fila": fila,
        "perfil": tr.get("perfil") or {}, "mcp_rescate": mcp_rescate, "mcp_tokens": mcp_tokens,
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


def _cargar_motor(motor_path: Path | None = None):
    ruta = (motor_path or evaluar.PLANTILLA_MEM).resolve()
    if ruta != evaluar.PLANTILLA_MEM.resolve():
        for extra in (str(ruta.parent), str(ruta.parent.parent)):
            if extra not in sys.path:
                sys.path.insert(0, extra)
    mem = evaluar.cargar_modulo_mem(ruta)
    if os.environ.get("TURBO_EXIGIR_SEMANTICA") == "1":
        if not (mem.get_semantic_ctx({}) and mem.get_reranker_ctx({})):
            errs = getattr(mem, "_LOAD_ERRORS", {})
            raise SystemExit(f"capa semantica sin cargar (TURBO_EXIGIR_SEMANTICA=1): {errs}")
    return mem


def _ejecutar_extra(nombre: str, motor_path: Path | None = None) -> dict:
    """Ejecuta una bateria clasica o de calibracion dividida en trabajos paralelos (<= 30 s cada uno). Con
    `motor_path` (base del A/B pareado), las baterias cargan ese motor en vez de plantilla/mem.py."""
    _cargar_motor(motor_path)
    if motor_path is not None:
        evaluar.PLANTILLA_MEM = Path(motor_path).resolve()
    if nombre == "clasicas-estandar":
        return {"benchmark": evaluar.ejecutar_benchmark_estandar(), "externo": evaluar.ejecutar_examen_externo()}
    if nombre == "clasicas-desarrollo":
        return {"desarrollo": evaluar.ejecutar_examen_desarrollo()}
    if nombre == "clasicas-notas-largas":
        return {"notas_largas": evaluar.ejecutar_notas_largas()}
    if nombre == "clasicas-anti-overfit":
        return {"anti_overfit": evaluar.ejecutar_anti_overfit(solo="preguntas")}
    if nombre in ("clasicas-anti-overfit-trampas-0", "clasicas-anti-overfit-trampas-1"):
        idx = int(nombre.rsplit("-", 1)[1])
        return {f"_ao_tr_{idx}": evaluar.ejecutar_anti_overfit(solo=f"trampas-{idx}")}
    if nombre == "clasicas-federado":
        return {"federado": evaluar.ejecutar_benchmark_federado()}
    if nombre in ("calibracion-0", "calibracion-1"):
        idx = int(nombre.rsplit("-", 1)[1])
        return {f"_cal_{idx}": evaluar.ejecutar_calibracion_dura(indice=idx)}
    raise SystemExit(f"extra desconocido: {nombre}")


def ejecutar_shard(spec: dict, hoy: date, cache: Path | None, *, motor_path: Path | None = None,
                   responde_a_ciego: bool = False) -> tuple[dict, list[dict]]:
    t0 = time.perf_counter()
    out: dict = {"shard": spec, "hoy": hoy.isoformat(), "cpu": cpu()}
    alts = os.environ.get("TURBO_ALTS", "").strip()
    if alts:
        # Reformulaciones ciegas ({pregunta: [alt, ...]}) que se pasan a `ask --alt` en candidata y base.
        evaluar.ALTS.clear()
        evaluar.ALTS.update(json.loads(Path(alts).read_text(encoding="utf-8")))
        out["alts"] = alts
    if responde_a_ciego:
        out["responde_a_ciego"] = True
    filas_traza: list[dict] = []
    if spec["tipo"] == "extra":
        out["evaluar"] = _ejecutar_extra(spec["nombre"], motor_path=motor_path)
    elif spec["tipo"] == "estres_federado":
        mem = _cargar_motor(motor_path)
        out["estres_federado"] = evaluar.ejecutar_federado_duro(mem)
    elif spec["tipo"] == "estres":
        out["estres"] = _shard_estres(spec["lote"], hoy, cache, motor_path=motor_path)
    else:
        mem = _cargar_motor(motor_path)
        mem.TRAZA = True
        root, preguntas, info = preparar_corpus(
            spec["corpus"], hoy, mem, cache, responde_a_ciego=responde_a_ciego, motor_path=motor_path
        )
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


def _shard_estres(i: int, hoy: date, cache: Path | None = None, *, motor_path: Path | None = None) -> dict:
    """Un lote del estres de escala: restaura o indexa el corpus entero y contesta solo sus preguntas. Solo el lote 0
    mide la primera consulta en frio (como evaluar.py) y ejecuta el federado duro."""
    import shutil

    mem = _cargar_motor(motor_path)
    mem.TRAZA = True  # solo informativo: por que via salio cada respuesta y con que candidatos
    root, data, preguntas, tiempos = preparar_estres(hoy, mem, cache, motor_path=motor_path)
    tmp_dir = tiempos.pop("_tmp", None)
    capturas: list[dict] = []
    original = evaluar.preguntar

    def captura(m, r, p):
        ans = original(m, r, p)
        capturas.append(ans)
        return ans

    try:
        ram_idx = evaluar.ram_pico_mb()
        if i:
            _sin_log(lambda: mem.ask(root, "calentamiento del motor"))
        idx = lote(len(preguntas), i, ESTRES_LOTES)
        evaluar.preguntar = captura
        fs, boot, total = evaluar.filas_preguntas(root, mem, [preguntas[k] for k in idx])
    finally:
        evaluar.preguntar = original
        if tmp_dir:
            shutil.rmtree(tmp_dir, ignore_errors=True)
    for k, f, ans in zip(idx, fs, capturas):
        f.update(corpus=data["nombre"], orden=k)
        tr = ans["meta"].get("traza") or {}
        f["traza"] = {"ruta": tr.get("ruta", ""), "motivo": tr.get("motivo", ""), "pasaje": ans.get("pasaje", ""),
                      "candidatos": [{x: c.get(x) for x in ("id", "titulo", "seccion", "logit", "salto", "aceptado")}
                                     | {"rer_text": (c.get("rer_text") or "")[:200]}
                                     for c in (tr.get("candidatos") or [])[:6]]}
    return {"filas": fs, "tiempos": tiempos, "arranque_tokens": evaluar.est_tokens(boot["total_bytes"]),
            "memoria_total_tokens": total, "ram_tras_indexar": ram_idx, "ram_tras_consultas": evaluar.ram_pico_mb(),
            "federado": None}


def unir_estres(partes: list[dict], hoy: date) -> dict:
    import estres_escala

    est = sorted((p for p in partes if p["shard"]["tipo"] == "estres"), key=lambda p: p["shard"]["lote"])
    fed_part = next((p.get("estres_federado") for p in partes if p["shard"]["tipo"] == "estres_federado"), None)
    e0 = est[0]["estres"]
    fs = sorted((f for p in est for f in p["estres"]["filas"]), key=lambda f: f["orden"])
    ram = {"tras_indexar": max(p["estres"]["ram_tras_indexar"] or 0 for p in est),
           "tras_consultas": max(p["estres"]["ram_tras_consultas"] or 0 for p in est),
           "final": max(p.get("ram_pico_mb") or 0 for p in est)}
    return evaluar.resumir_estres(fs, estres_escala.corpus(hoy), e0["tiempos"], e0["arranque_tokens"],
                                  e0["memoria_total_tokens"], hoy, fed_part or e0.get("federado") or {}, ram)


# ---------------------------------------------------------------------------------------------------------------
# Metricas, diagnostico y McNemar
# ---------------------------------------------------------------------------------------------------------------
def _pct(n: int, d: int):
    return round(100.0 * n / d, 1) if d else None


def techo(r: dict, clave: str = "zg5_dato", con_verifica: bool = True) -> bool:
    """Acierto con agente (cota): el motor acierta, o el documento y su dato salen en la zona gris de una abstencion
    (o, con `con_verifica`, entre las alternativas de una erronea [VERIFICA]). Trampas: abstenerse."""
    if r["tipo"] == "sin_respuesta":
        return bool(r["acierto"])
    if r["acierto"]:
        return True
    return bool(r["fila"].get(clave)) and (r["abstencion"] or con_verifica)


def techo_mcp(r: dict) -> bool:
    """El mismo techo medido sobre el texto que entrega el servidor MCP (sin `mcp_rescate`, traza antigua: None)."""
    if r["tipo"] == "sin_respuesta" or r["acierto"]:
        return bool(r["acierto"])
    return bool(r.get("mcp_rescate"))


def metricas_clave(rows: list[dict]) -> dict:
    q = [r for r in rows if "fila" in r]
    resp = [r for r in q if r["tipo"] != "sin_respuesta"]
    trampas = [r for r in q if r["tipo"] == "sin_respuesta"]
    aciertos = sum(r["acierto"] for r in resp)
    erroneas = sum(r["erronea"] for r in resp)
    falsas = sum(r["erronea"] for r in trampas)
    tokens = sum(r["tokens_respuesta"] + r["tokens_zona_gris"] for r in q)
    tokens_motor = sum(r["tokens_respuesta"] for r in q)
    t3 = sum(techo(r, "zg_dato", False) for r in resp)
    t5 = sum(techo(r, "zg5_dato", False) for r in resp)
    tv = sum(techo(r) for r in resp)
    con_mcp = all("mcp_rescate" in r for r in q)
    tm = sum(techo_mcp(r) for r in resp) if con_mcp else None
    tokens_mcp = sum(r["mcp_tokens"] for r in q) if con_mcp else None
    return {"preguntas": len(q), "respondibles": len(resp), "aciertos": aciertos,
            "precision_util_pct": _pct(aciertos, len(resp)), "erroneas": erroneas, "trampas": len(trampas),
            "trampas_contestadas": falsas, "no_engano_pct": _pct(len(q) - erroneas - falsas, len(q)),
            "tokens_totales": tokens, "tokens_por_acierto": round(tokens / aciertos, 1) if aciertos else None,
            "tokens_por_acierto_motor": round(tokens_motor / aciertos, 1) if aciertos else None,
            "techo_top3_pct": _pct(t3, len(resp)), "techo_top5_pct": _pct(t5, len(resp)),
            "techo_verifica_pct": _pct(tv, len(resp)), "techo_verifica": tv,
            "tokens_por_acierto_techo": round(tokens / tv, 1) if tv else None,
            "consultas_con_zona_gris": sum(bool(r["tokens_zona_gris"]) for r in q),
            "zona_gris_con_prohibido": sum(bool(r["fila"].get("zg_prohibido")) for r in resp),
            "techo_mcp_pct": _pct(tm, len(resp)) if con_mcp else None,
            "techo_mcp_difiere_cli": sum(techo(r) != techo_mcp(r) for r in resp) if con_mcp else None,
            "tokens_por_acierto_techo_mcp": round(tokens_mcp / tm, 1) if con_mcp and tm else None}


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


def comparar_mcnemar(traza_a, traza_b, ok=lambda r: r["acierto"]) -> dict:
    """Aciertos pareados por id de pregunta (trampas: abstenerse es acierto). b: A acierta y B falla; c: al reves.
    `ok` decide que es acierto (por defecto el del motor solo; `techo` para el techo con agente)."""
    a = {r["id"]: r for r in leer_traza(traza_a) if "fila" in r}
    b = {r["id"]: r for r in leer_traza(traza_b) if "fila" in r}
    comunes = sorted(set(a) & set(b))
    oa, ob = {i: bool(ok(a[i])) for i in comunes}, {i: bool(ok(b[i])) for i in comunes}

    def bloque(ids: list[str]) -> dict:
        nb = sum(oa[i] and not ob[i] for i in ids)
        nc = sum(ob[i] and not oa[i] for i in ids)
        ka, kb = sum(oa[i] for i in ids), sum(ob[i] for i in ids)
        return {"n": len(ids), "aciertos_a": ka, "aciertos_b": kb, "diferencia": kb - ka,
                "solo_a": nb, "solo_b": nc, "p": round(mcnemar_exacto(nb, nc), 5)}

    grupos: dict[str, dict[str, list[str]]] = {"categoria": {}, "particion": {}}
    for i in comunes:
        grupos["categoria"].setdefault(a[i]["categoria"] or "-", []).append(i)
        grupos["particion"].setdefault(a[i]["particion"] or "-", []).append(i)
    return {"global": bloque(comunes), "solo_en_a": len(set(a) - set(b)), "solo_en_b": len(set(b) - set(a)),
            **{g: {k: bloque(v) for k, v in sorted(d.items())} for g, d in grupos.items()},
            "cambios": [{"id": i, "categoria": a[i]["categoria"], "pregunta": a[i]["pregunta"],
                         "a": oa[i], "b": ob[i]} for i in comunes if oa[i] != ob[i]]}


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
        if spec["tipo"] in ("estres", "estres_federado"):
            continue
        c = spec["corpus"]
        dst = info.setdefault(c, {"nombre": c})
        for k in ("archivos", "secciones", "decisiones", "preguntas", "indexado_s", "memoria_total_tokens",
                  "arranque_tokens", "conformal"):
            if k in pt["info"]:
                dst.setdefault(k, pt["info"][k])
        if spec["tipo"] == "retirada":
            dst["trampas_retirada"] = pt["trampas_retirada"]
        filas += pt.get("filas") or []
    esperados = {s["nombre"] for s in shards(solo_dev=all(
        (p["shard"]["corpus"] in DEV if p["shard"]["corpus"]
         else p["shard"]["nombre"] in ("calibracion", "calibracion-0", "calibracion-1"))
        for p in partes
    ) and bool(partes), sin_test=bool(partes) and not any(p["shard"]["corpus"] in TEST for p in partes),
        dev2=any(p["shard"]["corpus"] in DEV2 for p in partes))}
    faltan = sorted(esperados - set(tiempos))
    orden = {c: i for i, c in enumerate(CORPUS + DEV2)}
    filas.sort(key=lambda f: (orden[f["corpus"]], f["orden"]))
    corpus = [info[c] for c in CORPUS + DEV2 if c in info]
    salida = dict(extras)
    ao_tr_partes = [salida.pop(k) for k in ("_ao_tr_0", "_ao_tr_1") if k in salida]
    if ao_tr_partes and "anti_overfit" in salida:
        trs = [p.get("trampas_tema") or {} for p in ao_tr_partes]
        n_t = sum(t.get("n", 0) for t in trs)
        ab_t = sum(t.get("abstiene", 0) for t in trs)
        salida["anti_overfit"]["trampas_tema"] = {
            "n": n_t, "abstiene": ab_t, "abstencion_pct": _pct(ab_t, n_t),
            "fallos": [f for t in trs for f in t.get("fallos") or []],
        }
    cal_partes = [salida.pop(k) for k in ("_cal_0", "_cal_1") if k in salida]
    if cal_partes:
        c_filas = [f for cp in cal_partes for f in cp.get("filas") or []]
        c_info = [i for cp in cal_partes for i in cp.get("info") or []]
        cal = evaluar.resumir_calibracion(c_filas, c_info)
        cal["nombre"] = f"CALIBRACION CIEGA ({len(c_filas)} preguntas, {len(c_info)} proyectos inventados, independiente del duro)"
        cal["fecha"] = cal_partes[0].get("fecha") or (partes[0]["hoy"] if partes else "")
        cal["ram_pico_mb"] = max((cp.get("ram_pico_mb") or 0 for cp in cal_partes), default=None)
        salida["calibracion_dura"] = cal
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
                               if p["shard"]["tipo"] not in ("extra", "estres", "estres_federado")), default=None)
        salida["duro"] = r
    filas_t = sorted(trazas, key=lambda t: (orden[t["corpus"]], t["fila"]["orden"]))
    # Resumen de tiempos y umbrales de calibracion conformal (si se activo)
    conf_ms: list[float] = []
    conf_por_corpus: dict[str, dict] = {}
    for pt in partes:
        if pt["shard"]["tipo"] == "preguntas" and pt.get("info", {}).get("conformal"):
            c_name = pt["shard"]["corpus"]
            cf = pt["info"]["conformal"]
            if cf.get("calibracion_ms") is not None:
                conf_ms.append(float(cf["calibracion_ms"]))
            conf_por_corpus.setdefault(c_name, {
                k: cf.get(k) for k in ("aplicado", "base", "calibrado", "delta", "resumen", "calibracion_ms", "muestras")
                if k in cf
            })
        elif pt["shard"]["tipo"] == "estres" and (pt.get("estres") or {}).get("tiempos", {}).get("calibracion_conformal_ms") is not None:
            t_est = pt["estres"]["tiempos"]
            conf_ms.append(float(t_est["calibracion_conformal_ms"]))
            conf_por_corpus.setdefault("estres_escala", {
                **(t_est.get("conformal") or {}), "calibracion_ms": t_est["calibracion_conformal_ms"],
            })
    if "calibracion_dura" in salida:
        for cn, cdata in (salida["calibracion_dura"].get("por_corpus") or {}).items():
            if cdata.get("conformal"):
                cf = cdata["conformal"]
                if cf.get("calibracion_ms") is not None:
                    conf_ms.append(float(cf["calibracion_ms"]))
                conf_por_corpus.setdefault(cn, {
                    k: cf.get(k) for k in ("aplicado", "base", "calibrado", "delta", "resumen", "calibracion_ms", "muestras")
                    if k in cf
                })
    conf_resumen = None
    if conf_ms:
        s_ms = sorted(conf_ms)
        p50 = s_ms[len(s_ms) // 2]
        p95 = s_ms[min(len(s_ms) - 1, math.ceil(0.95 * len(s_ms)) - 1)]
        conf_resumen = {"n_medidas": len(s_ms), "p50_ms": round(p50, 1), "p95_ms": round(p95, 1),
                        "min_ms": round(s_ms[0], 1), "max_ms": round(s_ms[-1], 1), "por_corpus": conf_por_corpus}
    salida["turbo"] = {
        "trabajos": len(tiempos), "faltan": faltan, "segundos_por_trabajo": tiempos,
        "cpu_por_trabajo": {p["shard"]["nombre"]: p.get("cpu") for p in partes},
        "frio_ms_max": max((p.get("frio_ms") or 0 for p in partes), default=0),
        "indices_desde_cache": sum(bool(p.get("info", {}).get("desde_cache")) for p in partes),
        "estres_desde_cache": sum(bool((p.get("estres") or {}).get("tiempos", {}).get("desde_cache")) for p in partes),
        "metricas": metricas_clave(filas_t),
        "particiones": {k: metricas_clave([t for t in filas_t if t["particion"] == k]) for k in ("dev", "test", "dev2")},
        "diagnostico": diagnostico(filas_t),
        **({"conformal": conf_resumen} if conf_resumen else {}),
    }
    return salida


def _delta_metricas(mb: dict, mc: dict) -> dict:
    claves = ("precision_util_pct", "no_engano_pct", "tokens_por_acierto", "aciertos", "erroneas", "trampas_contestadas",
              "tokens_por_acierto_motor", "techo_top3_pct", "techo_top5_pct", "techo_verifica_pct",
              "tokens_por_acierto_techo", "consultas_con_zona_gris", "zona_gris_con_prohibido", "techo_mcp_pct",
              "techo_mcp_difiere_cli", "tokens_por_acierto_techo_mcp")
    out = {}
    for k in claves:
        vb, vc = mb.get(k), mc.get(k)
        delta = round(vc - vb, 2) if (vb is not None and vc is not None) else None
        out[k] = {"base": vb, "candidata": vc, "delta": delta}
    return out


def resumir_ab_pareado(trazas_base: list[dict], trazas_cand: list[dict],
                       salida_base: dict | None = None, salida_cand: dict | None = None) -> dict:
    """Comparacion A/B pareada en el mismo runner: verifica CPU por pregunta, McNemar exacto y deltas de metricas."""
    qb = [r for r in trazas_base if "fila" in r]
    qc = [r for r in trazas_cand if "fila" in r]
    by_b = {r["id"]: r for r in qb}
    by_c = {r["id"]: r for r in qc}
    comunes = sorted(set(by_b) & set(by_c))
    iguales = sum(bool(by_b[i].get("cpu")) and by_b[i].get("cpu") == by_c[i].get("cpu") for i in comunes)
    distintos = sum(bool(by_b[i].get("cpu")) and bool(by_c[i].get("cpu")) and by_b[i].get("cpu") != by_c[i].get("cpu")
                    for i in comunes)

    vistas = {
        "global": (qb, qc),
        "dev": ([r for r in qb if r.get("particion") == "dev"], [r for r in qc if r.get("particion") == "dev"]),
        "test": ([r for r in qb if r.get("particion") == "test"], [r for r in qc if r.get("particion") == "test"]),
        "dev2": ([r for r in qb if r.get("particion") == "dev2"], [r for r in qc if r.get("particion") == "dev2"]),
        "parafrasis": ([r for r in qb if r.get("categoria") == "parafrasis"],
                       [r for r in qc if r.get("categoria") == "parafrasis"]),
    }
    deltas = {k: _delta_metricas(metricas_clave(vb), metricas_clave(vc)) for k, (vb, vc) in vistas.items()}
    ret_b = ((salida_base or {}).get("duro") or {}).get("retirada")
    ret_c = ((salida_cand or {}).get("duro") or {}).get("retirada")
    retirada = None
    if ret_b and ret_c:
        retirada = {
            "base": {"n": ret_b.get("n"), "abstiene": ret_b.get("abstiene"), "pct": ret_b.get("abstencion_pct")},
            "candidata": {"n": ret_c.get("n"), "abstiene": ret_c.get("abstiene"), "pct": ret_c.get("abstencion_pct")},
            "delta_pct": round((ret_c.get("abstencion_pct") or 0) - (ret_b.get("abstencion_pct") or 0), 2),
        }
    return {
        "pares": len(comunes),
        "misma_cpu": {"iguales": iguales, "distintos": distintos, "pct": _pct(iguales, len(comunes))},
        "mcnemar": comparar_mcnemar(qb, qc),
        "mcnemar_techo": comparar_mcnemar(qb, qc, techo),
        "deltas": deltas,
        "retirada": retirada,
    }


def cabeceras_traza(salida: dict) -> list[dict]:
    """Una linea por corpus en la traza: lo que necesita la repeticion offline ademas de las preguntas."""
    duro = salida.get("duro") or {}
    return [{"_tipo": "corpus", **{k: v for k, v in c.items() if k not in ("respondibles", "trampas")},
             "trampas_retirada": c.get("trampas_retirada")} for c in (duro.get("por_corpus") or {}).values()]


def tabla(salida: dict) -> str:
    t = salida.get("turbo") or {}
    d = salida.get("duro") or {}
    lin = ["| Metrica | Global | dev | test | dev2 |", "|---|---|---|---|---|"]
    m, pa = t.get("metricas") or {}, t.get("particiones") or {}

    def fila(nombre, clave, suf=""):
        vals = [m.get(clave)] + [(pa.get(k) or {}).get(clave) for k in ("dev", "test", "dev2")]
        lin.append(f"| {nombre} | " + " | ".join("-" if v is None else f"{v}{suf}" for v in vals) + " |")

    fila("Precision util", "precision_util_pct", " %")
    fila("Tasa de no-engano", "no_engano_pct", " %")
    fila("Tokens por acierto", "tokens_por_acierto")
    fila("Tokens por acierto (motor solo)", "tokens_por_acierto_motor")
    fila("Techo agente top-3", "techo_top3_pct", " %")
    fila("Techo agente top-5", "techo_top5_pct", " %")
    fila("Techo top-5 + [VERIFICA]", "techo_verifica_pct", " %")
    fila("Tokens por acierto del techo", "tokens_por_acierto_techo")
    fila("Techo entregado por MCP", "techo_mcp_pct", " %")
    fila("Techo MCP distinto del CLI (preguntas)", "techo_mcp_difiere_cli")
    fila("Tokens por acierto del techo MCP", "tokens_por_acierto_techo_mcp")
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
    if t.get("conformal"):
        cf = t["conformal"]
        lin.append(f"Calibracion conformal al indexar ({cf['n_medidas']} medidas): "
                   f"p50 {cf['p50_ms']} ms, p95 {cf['p95_ms']} ms (rango {cf['min_ms']}-{cf['max_ms']} ms).")
    if t.get("faltan"):
        lin.append(f"FALTAN TRABAJOS: {', '.join(t['faltan'])}")
    ab = salida.get("ab_pareado")
    if ab:
        mc = ab.get("mcnemar") or {}
        cpu_ab = ab.get("misma_cpu") or {}
        lin += ["", "### A/B pareado (mismo runner)",
                f"Verificacion CPU: {cpu_ab.get('iguales')}/{ab.get('pares')} pares en la misma CPU "
                f"({cpu_ab.get('pct')} %, distintos: {cpu_ab.get('distintos')}).",
                "", "| Metrica (base -> candidata, delta) | Global | dev | test | dev2 | parafrasis |",
                "|---|---|---|---|---|---|"]
        dl = ab.get("deltas") or {}

        def _fmt_d(v: dict | None, suf: str = "") -> str:
            if not v or v.get("base") is None or v.get("candidata") is None:
                return "-"
            dval = v.get("delta")
            sig = "+" if (dval is not None and dval > 0) else ""
            return f"{v['base']}{suf} -> {v['candidata']}{suf} ({sig}{dval}{suf})"

        for etiq, cl, suf in (
            ("Precision util", "precision_util_pct", " %"),
            ("Tasa de no-engano", "no_engano_pct", " %"),
            ("Tokens por acierto", "tokens_por_acierto", ""),
            ("Aciertos", "aciertos", ""),
            ("Erroneas", "erroneas", ""),
            ("Trampas contestadas", "trampas_contestadas", ""),
            ("Tokens por acierto (motor solo)", "tokens_por_acierto_motor", ""),
            ("Techo agente top-3", "techo_top3_pct", " %"),
            ("Techo agente top-5", "techo_top5_pct", " %"),
            ("Techo top-5 + [VERIFICA]", "techo_verifica_pct", " %"),
            ("Tokens por acierto del techo", "tokens_por_acierto_techo", ""),
            ("Consultas con zona gris", "consultas_con_zona_gris", ""),
            ("Zona gris con prohibido", "zona_gris_con_prohibido", ""),
            ("Techo entregado por MCP", "techo_mcp_pct", " %"),
            ("Techo MCP distinto del CLI", "techo_mcp_difiere_cli", ""),
        ):
            celdas = [_fmt_d((dl.get(v) or {}).get(cl), suf) for v in ("global", "dev", "test", "dev2", "parafrasis")]
            lin.append(f"| {etiq} | " + " | ".join(celdas) + " |")

        lin += ["", "| McNemar pareado | n | base | cand | wins (+) | losses (-) | neto | p exacto |",
                "|---|---|---|---|---|---|---|---|"]
        filas_mc: list[tuple[str, dict]] = [("Global", mc.get("global") or {})]
        for p_k in ("dev", "test", "dev2"):
            if p_k in (mc.get("particion") or {}):
                filas_mc.append((p_k, mc["particion"][p_k]))
        cats_mc = mc.get("categoria") or {}
        if "parafrasis" in cats_mc:
            filas_mc.append(("cat: parafrasis", cats_mc["parafrasis"]))
        for ck, cv in sorted(cats_mc.items()):
            if ck != "parafrasis" and (cv.get("solo_a") or cv.get("solo_b")):
                filas_mc.append((f"cat: {ck}", cv))
        for etiq, b in filas_mc:
            if not b:
                continue
            neto = b.get("diferencia", 0)
            sig = "+" if neto > 0 else ""
            lin.append(f"| {etiq} | {b.get('n')} | {b.get('aciertos_a')} | {b.get('aciertos_b')} | "
                       f"{b.get('solo_b')} | {b.get('solo_a')} | {sig}{neto} | {b.get('p')} |")
        mt = ab.get("mcnemar_techo") or {}
        if mt:
            lin += ["", "| McNemar pareado del techo con agente (top-5 + [VERIFICA]) | n | base | cand | wins (+) | "
                        "losses (-) | neto | p exacto |", "|---|---|---|---|---|---|---|---|"]
            for etiq, b in [("Global", mt.get("global") or {})] + [
                    (k, (mt.get("particion") or {})[k]) for k in ("dev", "test", "dev2")
                    if k in (mt.get("particion") or {})]:
                neto = b.get("diferencia", 0)
                lin.append(f"| {etiq} | {b.get('n')} | {b.get('aciertos_a')} | {b.get('aciertos_b')} | "
                           f"{b.get('solo_b')} | {b.get('solo_a')} | {'+' if neto > 0 else ''}{neto} | {b.get('p')} |")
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

    zg = r["zona_gris"][:min(3, f.get("zg_n", 0))]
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
           "particiones": {k: metricas_clave([r for r in preguntas if r["particion"] == k])
                           for k in ("dev", "test", "dev2")},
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
    p.add_argument("--responde-a-ciego", action="store_true")
    p.add_argument("--solo-dev", action="store_true")
    p.add_argument("--sin-test", action="store_true")
    p.add_argument("--dev2", action="store_true")
    for nombre in ("preindex", "shard"):
        p = sub.add_parser(nombre)
        p.add_argument("--hoy", default="")
        p.add_argument("--cache-indices", default="")
        p.add_argument("--corpus", default="")
        p.add_argument("--nombre", default="")
        p.add_argument("--motor", default="")
        p.add_argument("--responde-a-ciego", action="store_true")
        p.add_argument("--json", default="")
        p.add_argument("--guardar-traza", default="")
        p.add_argument("--calibracion-conformal", action="store_true")
    p = sub.add_parser("merge")
    p.add_argument("partes")
    p.add_argument("--json", default="")
    p.add_argument("--guardar-traza", default="")
    p.add_argument("--guardar-base", default="")
    p.add_argument("--guardar-traza-base", default="")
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
        pl = plan(hoy, responde_a_ciego=bool(a.responde_a_ciego), solo_dev=bool(a.solo_dev),
                  sin_test=bool(getattr(a, "sin_test", False)), dev2=bool(getattr(a, "dev2", False)))
        print("matrix=" + json.dumps({"include": pl["shards"]}))
        print("claves=" + json.dumps(pl["claves"]))
        print("claves_std=" + json.dumps(pl["claves_std"]))
        print("clave_estres=" + pl["clave_estres"])
        print("claves_todas=" + json.dumps(pl["claves_todas"]))
        print("corpus=" + json.dumps(pl["corpus"]))
        print("hoy=" + pl["hoy"])
        return 0
    if a.cmd == "preindex":
        os.environ["MEM_NO_WORKER"] = "1"
        if a.calibracion_conformal:
            os.environ["MEM_CONFORMAL"] = "1"
        motor_path = Path(a.motor) if a.motor else None
        mem = _cargar_motor(motor_path)
        if a.corpus == "estres":
            _, _, _, info = preparar_estres(hoy, mem, Path(a.cache_indices), motor_path=motor_path)
        else:
            _, _, info = preparar_corpus(
                a.corpus, hoy, mem, Path(a.cache_indices),
                responde_a_ciego=bool(a.responde_a_ciego), motor_path=motor_path
            )
        print(json.dumps(info, ensure_ascii=False))
        return 0
    if a.cmd == "shard":
        if a.calibracion_conformal:
            os.environ["MEM_CONFORMAL"] = "1"
        spec = next((s for s in shards(dev2=True) if s["nombre"] == a.nombre), None)
        if spec is None:
            print(f"trabajo desconocido: {a.nombre}", file=sys.stderr)
            return 2
        motor_path = Path(a.motor) if a.motor else None
        out, filas = ejecutar_shard(
            spec, hoy, Path(a.cache_indices) if a.cache_indices else None,
            motor_path=motor_path, responde_a_ciego=bool(a.responde_a_ciego)
        )
        Path(a.json or "parte.json").write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
        if a.guardar_traza:
            _escribir_jsonl(Path(a.guardar_traza), filas)
        print(f"{a.nombre}: {out['segundos']} s, {len(filas)} preguntas, RAM {out['ram_pico_mb']} MB")
        return 0
    if a.cmd == "merge":
        t0 = time.perf_counter()
        base = Path(a.partes)
        partes_cand = [json.loads(x.read_text(encoding="utf-8"))
                       for x in sorted(base.rglob("parte*.json")) if not x.name.startswith("parte-base")]
        trazas_cand = [t for x in sorted(base.rglob("traza*.jsonl"))
                       if not x.name.startswith("traza-base") for t in leer_traza(x)]
        partes_base = [json.loads(x.read_text(encoding="utf-8")) for x in sorted(base.rglob("parte-base*.json"))]
        trazas_base = [t for x in sorted(base.rglob("traza-base*.jsonl")) for t in leer_traza(x)]
        salida = unir(partes_cand, trazas_cand)
        if partes_base or trazas_base:
            salida_base = unir(partes_base, trazas_base) if partes_base else {}
            salida["ab_pareado"] = resumir_ab_pareado(trazas_base, trazas_cand, salida_base, salida)
            if a.guardar_base and salida_base:
                Path(a.guardar_base).write_text(json.dumps(salida_base, ensure_ascii=False, indent=2), encoding="utf-8")
            if a.guardar_traza_base and trazas_base:
                orden = {c: i for i, c in enumerate(CORPUS + DEV2)}
                _escribir_jsonl(Path(a.guardar_traza_base), cabeceras_traza(salida_base) + sorted(
                    trazas_base, key=lambda t: (orden[t["corpus"]], t["fila"]["orden"])))
        if a.json:
            Path(a.json).write_text(json.dumps(salida, ensure_ascii=False, indent=2), encoding="utf-8")
        if a.guardar_traza:
            orden = {c: i for i, c in enumerate(CORPUS + DEV2)}
            _escribir_jsonl(Path(a.guardar_traza), cabeceras_traza(salida) + sorted(
                trazas_cand, key=lambda t: (orden[t["corpus"]], t["fila"]["orden"])))
        print(tabla(salida))
        print(f"\nUnion de {len(partes_cand)} trabajos y {len(trazas_cand)} filas de traza en "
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
