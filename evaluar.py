#!/usr/bin/env python3
"""evaluar.py — Mide precision y tokens del flujo REAL de `mem.py ask` (local, 0 EUR).

Para cada pregunta se ejecuta `ask` tal cual lo usa un agente (mismo limite, mismo recorte) y se
puntua por separado, sin usar la solucion para elegir resultado:
  - documento@1: el primer resultado de `ask` es el documento esperado.
  - documento en ask: el documento esperado esta entre los resultados que devuelve `ask`.
  - pasaje: el pasaje devuelto contiene al menos uno de los datos esperados.
  - dato final (estricto): el documento esperado sale PRIMERO, su pasaje contiene TODOS los datos
    esperados y el texto devuelto no trae NINGUN valor prohibido (decisiones anuladas, datos viejos).
    Es la metrica principal.
  - dato laxo: la metrica antigua, solo para comparar: los datos aparecen en cualquier parte del texto
    devuelto (aunque vengan de otro documento o de la cabecera) y ningun prohibido.
  - abstencion: en preguntas sin respuesta, `ask` devuelve "Sin resultados". Se muestra siempre junto
    a la precision y al % de respondibles con respuesta: un motor mudo saca 100 % de abstencion.
Los tokens son una estimacion (bytes/4) del texto que realmente devuelve `ask`.

Uso:
  python evaluar.py --benchmark [--anti-overfit] [--json]
  python evaluar.py --duro [--muestra N | --duro-rapido] [--json]
                                       (benchmark duro v2: 5 proyectos inventados, ~340 preguntas)
  python evaluar.py --calibracion-dura [--json]
                                       (calibracion ciega: 40 parafrasis + 40 trampas, notas del reranker)
  python evaluar.py --estres-escala [--json]
                                       (escala real: 260 decisiones, notas de 65-85 KB, federado duro)
  python evaluar.py --proyecto <ruta> [--preguntas <archivo.json>] [--json]
  python evaluar.py --todos [--json]

Baterias de --benchmark:
  - bateria estandar y examen de desarrollo (no secreto): sus preguntas y respuestas estan en este
    archivo, a la vista de quien ajusta el motor. Sirven para no romper nada, no para medir generalizacion.
  - notas largas (no secreta): notas de mas de 1.500 caracteres con el dato lejos del principio.
  - en cada bateria sintetica, trampas del mismo tema: se aparta el archivo con la respuesta y se repite la
    pregunta; lo correcto es abstenerse. Las respondibles se cuentan como aciertos, erroneas y abstenciones.
  - examen externo: solo si la variable CERTEZA_EXAMEN_EXTERNO apunta a un JSON guardado FUERA del repo.
    Si no existe, la salida dice que no hay examen independiente.

Formato de preguntas (lista JSON; se valida al cargar y el error dice el numero de pregunta):
  {"tipo": "directa|otras_palabras|cambio|sin_respuesta", "pregunta": "...",
   "doc": "archivo.md o id", "dato": ["texto esperado"], "prohibido": ["valor viejo"], "dominio": "..."}
  ("esperado" antiguo se acepta como "doc"). "doc" es obligatorio salvo en sin_respuesta.

Formato del examen externo (CERTEZA_EXAMEN_EXTERNO=<ruta.json>):
  {"nombre": "opcional",
   "config": {"extra_dirs": ["guia"]},                      (opcional, se suma a .mem-config.json)
   "archivos": {"memoria/estado.md": "texto", "memoria/notas/x.md": "---\\nname: x\\n---\\ntexto", ...},
   "decisiones": [{"id": "v1", "title": "...", "decision": "...", "why": "..."},
                  {"id": "v2", "title": "...", "decision": "...", "sustituye": "v1"}],
   "preguntas": [ ...formato de arriba; en "doc" y "prohibido" "@v2" se cambia por el id real... ]}
  Las rutas de "archivos" son relativas a la raiz del corpus y no pueden salir de ella.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import sqlite3
import statistics
import sys
import tempfile
import time
import unicodedata
from datetime import date, timedelta
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

# evaluar.py carga ONNX una sola vez en su propio proceso: nunca lanza ni usa el worker compartido.
os.environ["MEM_NO_WORKER"] = "1"

RAIZ = Path(__file__).resolve().parent
PLANTILLA_MEM = RAIZ / "plantilla" / "mem.py"
KB = 1024
UMBRAL_GENERICO = 60.0  # precision minima en la bateria generica para poder hablar de "sin sobreajuste"
MIN_MUESTRA = 30  # preguntas con dato por bateria por debajo de las cuales no hay veredicto de sobreajuste
TIPOS = ("directa", "otras_palabras", "cambio", "sin_respuesta")


_MODULOS: dict[str, object] = {}


def cargar_modulo_mem(path: Path):
    """Un modulo por archivo y proceso: cargar mem.py en cada bateria duplicaba sus cachés (hasta 6 GB de RAM)."""
    key = str(Path(path).resolve())
    if key not in _MODULOS:
        spec = importlib.util.spec_from_file_location(f"mem_eval_{abs(hash(key))}", key)
        mod = importlib.util.module_from_spec(spec)
        assert spec and spec.loader
        spec.loader.exec_module(mod)
        _MODULOS[key] = mod
    return _MODULOS[key]


def decision_fija(mem, root: Path, *args, semilla: str = "bench", **kw) -> dict:
    """Decision de una bateria con id fija (hash de semilla, titulo y decision): dos montajes iguales dan las mismas
    ids y el reranker, que las lee, no mueve resultados entre corridas."""
    return mem.add_decision(root, *args, semilla=semilla, **kw)


def prioridad_baja() -> None:
    """En Windows, evaluar.py corre por debajo de lo normal: nunca congela el equipo aunque use la CPU."""
    if os.name == "nt":
        try:
            import ctypes

            # En 64 bits el pseudo-handle de GetCurrentProcess no cabe en el int por defecto de ctypes: sin estos
            # tipos SetPriorityClass recibe un handle truncado, falla (error 6) y el proceso sigue en Normal.
            k32 = ctypes.windll.kernel32
            k32.GetCurrentProcess.restype = ctypes.c_void_p
            k32.SetPriorityClass.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
            k32.SetPriorityClass(k32.GetCurrentProcess(), 0x4000)
        except Exception:
            pass  # sin permiso o sin kernel32: se mide igual
    else:
        try:
            os.nice(5)
        except OSError:
            pass


def est_tokens(num_bytes: int) -> int:
    return max(0, round(num_bytes / 4.0))


def norm(text: str) -> str:
    t = unicodedata.normalize("NFD", (text or "").lower())
    t = "".join(c for c in t if unicodedata.category(c) != "Mn")
    return " ".join(t.split())


def calcular_volumen_memoria_bytes(root: Path, mem) -> int:
    files, _ = mem.data_files(root)
    extra = [root / n for n in ("AGENTS.md", "CLAUDE.md") if (root / n).exists()]
    return sum(p.stat().st_size for _, p in files) + sum(p.stat().st_size for p in extra)


def _lista(v) -> list[str]:
    if not v:
        return []
    return [v] if isinstance(v, str) else [str(x) for x in v]


def _es_doc(r: dict, doc: str, legado: bool = False) -> bool:
    """`doc` exacto: id, ruta o nombre de archivo. El campo antiguo `esperado` admite subcadena."""
    d = doc.lower()
    if not d:
        return False
    f = r["file"].lower()
    if r["id"] == doc or f == d or f.endswith("/" + d):
        return True
    return legado and (d in f or d in r["title"].lower())


def contiene(texto_norm: str, valor_norm: str) -> bool:
    """El valor aparece como pieza completa (no dentro de otra palabra o numero)."""
    return bool(valor_norm) and re.search(rf"(?<!\w){re.escape(valor_norm)}(?!\w)", texto_norm) is not None


CLAVES_PREGUNTA = frozenset({"pregunta", "tipo", "doc", "dato", "prohibido", "esperado", "dominio", "nota", "id", "alt",
                             "categoria", "doc_original", "lista"})
# Reformulaciones por enunciado (--alts archivo.json): se pasan a `mem.py ask --alt` en todas las baterias.
ALTS: dict[str, list[str]] = {}


def _alts(p: dict) -> list[str]:
    return _lista(p.get("alt")) or ALTS.get(p["pregunta"], [])


def preguntar(mem, root: Path, p: dict) -> dict:
    """Sin reformulaciones llama a ask como siempre (vale con un mem.py antiguo de un proyecto real)."""
    alts = _alts(p)
    if p.get("lista"):
        # Ola 3 (idea 12): el agente pide un listado con `ask --lista`; un motor sin ese modo contesta como siempre.
        try:
            return mem.ask(root, p["pregunta"], alts=alts or None, lista=True)
        except TypeError:
            pass
    return mem.ask(root, p["pregunta"], alts=alts) if alts else mem.ask(root, p["pregunta"])


def validar_preguntas(preguntas) -> None:
    """Error claro, con el numero de pregunta, si el examen no tiene el formato esperado."""
    if not isinstance(preguntas, list):
        raise ValueError("el examen debe ser una lista JSON de preguntas")
    for i, p in enumerate(preguntas, 1):
        def mal(msg: str):
            raise ValueError(f"pregunta {i}: {msg}")

        if not isinstance(p, dict):
            mal("no es un objeto JSON")
        # Una clave mal escrita ("prohibidos", "datos") se ignoraria en silencio y la pregunta puntuaria de mas.
        raras = sorted(set(p) - CLAVES_PREGUNTA)
        if raras:
            mal(f"clave(s) desconocida(s) {', '.join(raras)} (validas: {', '.join(sorted(CLAVES_PREGUNTA))})")
        if not isinstance(p.get("pregunta"), str) or not p["pregunta"].strip():
            mal("falta 'pregunta' (texto no vacio)")
        tipo = p.get("tipo", "directa")
        if tipo not in TIPOS:
            mal(f"tipo '{tipo}' no valido (usa {', '.join(TIPOS)})")
        for campo in ("doc", "dato", "prohibido", "esperado", "alt"):
            v = p.get(campo)
            if v is None:
                continue
            textos = [v] if isinstance(v, str) else v
            if not isinstance(textos, list) or not all(isinstance(x, str) and x.strip() for x in textos):
                mal(f"'{campo}' debe ser texto o lista de textos no vacios")
        if tipo != "sin_respuesta" and not (p.get("doc") or _lista(p.get("esperado"))):
            mal("falta 'doc' (documento esperado)")


def evaluar_preguntas(root: Path, mem, preguntas: list[dict]) -> dict:
    return resumir(*filas_preguntas(root, mem, preguntas))


def filas_preguntas(root: Path, mem, preguntas: list[dict]) -> tuple[list[dict], dict, int]:
    """Una fila por pregunta con lo que devolvio ask y como puntua; tambien el arranque y el volumen total."""
    validar_preguntas(preguntas)
    prev = os.environ.get("MEM_NO_LOG")
    os.environ["MEM_NO_LOG"] = "1"
    # Zona gris top-5 solo para medir: el texto de ask sigue con su top-3 (un mem.py antiguo no tiene la constante).
    medir_prev = getattr(mem, "ZONA_GRIS_MEDIR", None)
    if medir_prev is not None:
        mem.ZONA_GRIS_MEDIR = 5
    try:
        boot = mem.boot_check(root)
        total_tokens = max(1, est_tokens(calcular_volumen_memoria_bytes(root, mem)))
        filas = []
        for p in preguntas:
            t0 = time.perf_counter()
            ans = preguntar(mem, root, p)
            ms = (time.perf_counter() - t0) * 1000.0
            texto = ans["texto"]
            fila = {"tipo": p.get("tipo", "directa"), "dominio": p.get("dominio", ""), "pregunta": p["pregunta"],
                    "categoria": p.get("categoria", ""),
                    "tokens": est_tokens(len(texto.encode("utf-8"))), "capa": ans["meta"].get("capa"),
                    "respuesta": texto, "respondio": ans["top"] is not None, "ms": ms,
                    "semantica_error": ans["meta"].get("semantica") == "error"}
            # Zona gris (solo informativa, no puntua): candidatos que ask ensena al abstenerse y lo que cuestan.
            zg = ans.get("candidatos") or []
            fila["zg_n"] = len(zg)
            fila["zg_tokens"] = est_tokens(len((ans.get("texto_zona_gris") or "").encode("utf-8")))
            # Notas del reranker (top-5: id, logit, salto, similitud, cobertura) para recalibrar umbrales fuera.
            fila["rerank"] = ans["meta"].get("rerank")
            if fila["tipo"] == "sin_respuesta":
                fila["abstencion_ok"] = ans["top"] is None
                # Trampa con documento que desmiente la premisa (informativo, no puntua): el primer resultado es ese.
                refutan = _lista(p.get("doc"))
                if refutan:
                    res = ans.get("resultados") or []
                    fila["refuta"] = ans["top"] is not None and bool(res) and any(_es_doc(res[0], d) for d in refutan)
            else:
                # Cualquier documento de la lista vale ("doc" o el antiguo "esperado").
                legado = not p.get("doc")
                docs = _lista(p.get("doc")) or _lista(p.get("esperado"))
                datos = [norm(d) for d in _lista(p.get("dato"))]
                prohibidos = [norm(x) for x in _lista(p.get("prohibido"))]
                res = ans.get("resultados") or []
                nt, npas = norm(texto), norm(ans.get("pasaje", ""))
                # Titulos de `rel:` fuera para no castigar prohibidos que solo salen ahi; los ids de `| +` si cuentan
                # (un id de decision antigua entre los candidatos es un prohibido colado).
                sin_rel = norm(texto.split(" | rel: ")[0])
                cabecera = norm(texto.split(" | +")[0].split(" | rel: ")[0])
                pos =next((i for i, r in enumerate(res, 1) if any(_es_doc(r, d, legado) for d in docs)), None)
                # Informativo: primer resultado = documento original, sin las equivalencias de EQUIVALENTES.
                originales = _lista(p.get("doc_original")) or docs
                fila["doc_1_estricto"] = bool(res) and any(_es_doc(res[0], d, legado) for d in originales)
                fila.update({
                    "doc_1": pos == 1, "doc_k": pos is not None, "rr": 1.0 / pos if pos else 0.0,
                    "pasaje_ok": bool(datos) and any(contiene(npas, d) for d in datos),
                    "prohibido_colado": [x for x in prohibidos if contiene(sin_rel, x)],
                    "con_dato": bool(datos),
                })
                limpio = not fila["prohibido_colado"]
                fila["dato_laxo_ok"] = bool(datos) and all(contiene(nt, d) for d in datos) and limpio
                # Cuantos de los datos pedidos salen (listados): en el pasaje del primero y en todo lo devuelto.
                fila["datos_n"] = len(datos)
                fila["datos_pasaje"] = sum(contiene(npas, d) for d in datos) if pos == 1 else 0
                fila["datos_texto"] = sum(contiene(nt, d) for d in datos)
                fila["dato_ok"] = (bool(datos) and pos == 1 and all(contiene(npas, d) for d in datos) and limpio)
                # Diagnostico, no puntua: el dato esta en el titulo o la seccion del primer resultado pero no en su pasaje.
                fila["dato_en_cabecera"] = bool(datos) and pos == 1 and all(contiene(cabecera, d) for d in datos)
                # Rescate posible en zona gris: el documento correcto esta entre los candidatos y, si la pregunta
                # tiene dato, su pasaje lo trae entero (lo que un agente podria contestar sin abrir nada mas).
                def rescate(zs: list[dict]) -> tuple[bool, bool]:
                    buenos = [z for z in zs if any(_es_doc(z, d, legado) for d in docs)]
                    return bool(buenos), bool(buenos) and (not datos or any(
                        all(contiene(norm(z["pasaje"]), d) for d in datos) for z in buenos))

                fila["zg_doc"], fila["zg_dato"] = rescate(zg[:3])
                # Top-5 (informativo): los candidatos del texto (3 o 5, segun el motor) mas los que ask calcula de
                # mas solo al medir. En una respuesta [VERIFICA] son sus alternativas.
                fila["zg5_doc"], fila["zg5_dato"] = rescate(zg + (ans.get("candidatos_medir") or []))
                fila["zg_prohibido"] = bool(zg) and any(contiene(norm(ans.get("texto_zona_gris") or ""), x)
                                                        for x in prohibidos)
            filas.append(fila)
        return filas, boot, total_tokens
    finally:
        if medir_prev is not None:
            mem.ZONA_GRIS_MEDIR = medir_prev
        if prev is None:
            os.environ.pop("MEM_NO_LOG", None)
        else:
            os.environ["MEM_NO_LOG"] = prev


def _pct(n: int, d: int):
    return round(100.0 * n / d, 1) if d else None


def _corto(f: dict) -> dict:
    return {"tipo": f["tipo"], "dominio": f["dominio"], "pregunta": f["pregunta"], "respuesta": f["respuesta"][:160]}


def resumir(filas: list[dict], boot: dict, total_tokens: int) -> dict:
    resp = [f for f in filas if f["tipo"] != "sin_respuesta"]
    trampas = [f for f in filas if f["tipo"] == "sin_respuesta"]
    con_dato = [f for f in resp if f["con_dato"]]

    def bloque(fs):
        cd = [f for f in fs if f["con_dato"]]
        return {"n": len(fs), "documento_1_pct": _pct(sum(f["doc_1"] for f in fs), len(fs)),
                "dato_pct": _pct(sum(f["dato_ok"] for f in cd), len(cd)), "con_dato": len(cd)}

    por_tipo = {t: bloque([f for f in resp if f["tipo"] == t]) for t in ("directa", "otras_palabras", "cambio")
                if any(f["tipo"] == t for f in resp)}
    por_dominio = {d: bloque([f for f in resp if f["dominio"] == d])
                   for d in sorted({f["dominio"] for f in resp if f["dominio"]})}
    toks = [f["tokens"] for f in filas]
    media = round(statistics.mean(toks), 1) if toks else 0.0
    datos_ok = sum(f["dato_ok"] for f in con_dato)
    fallos = []
    for f in filas:
        if f["tipo"] == "sin_respuesta":
            if not f["abstencion_ok"]:
                fallos.append({**_corto(f), "motivo": "respondio a una pregunta sin respuesta"})
        elif f["con_dato"] and not f["dato_ok"]:
            if f["prohibido_colado"]:
                motivo = "colo un valor prohibido: " + ", ".join(f["prohibido_colado"])
            elif not f["doc_1"]:
                motivo = "primer resultado equivocado o vacio"
            else:
                motivo = "documento correcto pero sin el dato en su pasaje"
            fallos.append({**_corto(f), "motivo": motivo})
        elif not f["con_dato"] and not f["doc_1"]:
            fallos.append({**_corto(f), "motivo": "primer resultado equivocado o vacio"})
    respondidas = sum(f["respondio"] for f in resp)
    # Acierto: dato final correcto (o documento@1 si la pregunta no trae dato). Erronea: contesto otra cosa.
    aciertos = sum((f["dato_ok"] if f["con_dato"] else f["doc_1"]) for f in resp)
    ms = sorted(f["ms"] for f in filas)
    avisos = []
    if resp and not respondidas:
        avisos.append("el motor no responde a ninguna pregunta respondible: su abstencion no demuestra nada")
    if not trampas:
        avisos.append("sin preguntas sin respuesta: la abstencion no se mide")
    sem_err = sum(1 for f in filas if f.get("semantica_error"))
    if sem_err:
        avisos.append(f"la capa semantica fallo en {sem_err} consulta(s): esas cifras son solo lexicas y su "
                      "abstencion no demuestra nada (mira `mem.py estado`)")
    return {
        "total_preguntas": len(filas),
        "respondibles": {
            "n": len(resp),
            "respondidas_pct": _pct(respondidas, len(resp)),
            "aciertos_n": aciertos,
            "erroneas_n": respondidas - aciertos,
            "abstenciones_n": len(resp) - respondidas,
            "documento_1_pct": _pct(sum(f["doc_1"] for f in resp), len(resp)),
            "documento_k_pct": _pct(sum(f["doc_k"] for f in resp), len(resp)),
            "mrr_pct": round(100.0 * sum(f["rr"] for f in resp) / len(resp), 1) if resp else None,
            "pasaje_pct": _pct(sum(f["pasaje_ok"] for f in con_dato), len(con_dato)),
            "dato_pct": _pct(datos_ok, len(con_dato)),
            "dato_ok_n": datos_ok,
            "dato_laxo_pct": _pct(sum(f["dato_laxo_ok"] for f in con_dato), len(con_dato)),
            "con_dato": len(con_dato),
            "prohibidos_colados": sum(1 for f in resp if f["prohibido_colado"]),
        },
        "abstencion": {"n": len(trampas), "pct": _pct(sum(f["abstencion_ok"] for f in trampas), len(trampas))},
        "avisos": avisos,
        "por_tipo": por_tipo,
        "por_dominio": por_dominio,
        "tokens": {
            "arranque_tokens": est_tokens(boot["total_bytes"]), "arranque_kb": boot["total_kb"],
            "memoria_total_tokens": total_tokens, "consulta_media_tokens": media,
            "ahorro_por_consulta_pct": round(100.0 * (1.0 - media / total_tokens), 1) if toks else None,
            "tokens_por_dato_correcto": round(sum(toks) / datos_ok, 1) if datos_ok else None,
            "estimacion": "bytes/4 sobre el texto real que devuelve ask",
        },
        "capas": {c: sum(1 for f in filas if str(f["capa"]) == c) for c in sorted({str(f["capa"]) for f in filas})},
        "latencia_ms": {"media": round(statistics.mean(ms), 1), "p50": round(ms[len(ms) // 2], 1),
                        "max": round(ms[-1], 1), "n": len(ms)} if ms else None,
        "zona_gris": resumir_zona_gris(filas),
        "fallos": fallos,
    }


_RETIRABLES = (".md", ".txt", ".csv", ".tsv", ".jsonl")


def elegibles_retirada(root: Path, mem, preguntas: list[dict]) -> list[tuple[dict, list[str]]]:
    """Preguntas de la retirada y archivos que se apartan. Ola 3 (G1, 2026-12-11): el dato se busca tambien en las
    decisiones vigentes y en los documentos binarios (.docx, .pdf, .xlsx, con el lector del indice); antes no se
    miraban y 10 "fallos" contestaban bien con un dato que la prueba no retiraba. Y se salta la pregunta si alguno
    de sus documentos (una decision o un binario) no se puede apartar: seguiria contestandose con el."""
    fuentes, _ = mem.index_sources(root.resolve(), mem.load_config(root))
    retirables, textos = {}, {}
    for rel, ruta, kind in fuentes:
        suf = ruta.suffix.lower()
        if kind == "decision":
            recs, _ = mem.resolve_decisions(mem._parse_jsonl_text(ruta.read_text(encoding="utf-8", errors="replace")))
            for rec in recs:
                if rec.get("status") in (None, "", "active"):
                    textos[f"{rel}#{rec['id']}"] = norm(" ".join(str(rec.get(k) or "") for k in (
                        "title", "decision", "discarded", "why", "body", "responde_a")))
        elif suf in _RETIRABLES:
            retirables[rel] = textos[rel] = norm(ruta.read_text(encoding="utf-8", errors="replace"))
        else:
            try:
                secciones, _ = mem._extract_doc_sections(ruta, ruta.read_bytes())
            except Exception:
                secciones = []
            textos[rel] = norm("\n".join(f"{t}\n{b}" for t, b in secciones))
    elegibles = []
    for p in preguntas:
        if p.get("tipo", "directa") in ("sin_respuesta", "cambio"):
            continue
        docs = [d.lower() for d in (_lista(p.get("doc")) or _lista(p.get("esperado")))]
        quitar = [rel for rel in retirables if any(rel.lower() == d or rel.lower().endswith("/" + d) for d in docs)]
        datos = [norm(d) for d in _lista(p.get("dato"))]
        if not quitar or not datos:
            continue
        if any(not any(rel.lower() == d or rel.lower().endswith("/" + d) for rel in retirables) for d in docs):
            continue  # un documento de la pregunta no se aparta (decision o binario): seguiria contestando
        if any(all(contiene(t, d) for d in datos) for rel, t in textos.items() if rel not in quitar):
            continue
        elegibles.append((p, quitar))
    return elegibles


def evaluar_trampas_tema(root: Path, mem, preguntas: list[dict], maximo: int = 0,
                         lote_idx: int | None = None, lote_n: int = 1) -> dict:
    """Trampas del mismo tema, generadas solas: se aparta el archivo que tiene la respuesta y se repite la
    pregunta. Lo correcto es "Sin resultados". Se saltan las preguntas de decisiones (quitar la vigente
    reactiva la anterior, que es una respuesta legitima) y las que tienen el dato tambien en otro archivo.
    Con `maximo`, solo una muestra repartida de ese tamano entre las elegibles (determinista)."""
    elegibles = elegibles_retirada(root, mem, preguntas)
    if maximo and len(elegibles) > maximo:
        elegibles = [elegibles[i * len(elegibles) // maximo] for i in range(maximo)]
    if lote_idx is not None and lote_n > 1:
        elegibles = [elegibles[k] for k in range(lote_idx, len(elegibles), lote_n)]
    aparte = root.parent / f"{root.name}-apartados"
    aparte.mkdir(exist_ok=True)
    idx_db = mem.index_path(root) if hasattr(mem, "index_path") else (root / "memoria" / ".mem" / "index.sqlite")
    backup_db = aparte / "index.sqlite.bak"
    if idx_db.exists():
        # Snapshot limpio de SQLite: restaurarlo tras cada retirada evita recalcular vectores ONNX del archivo
        # repuesto (de ~65 s a ~12 s en corpus grandes) con resultado bit a bit identico en Windows y Linux.
        src = sqlite3.connect(str(idx_db))
        dst = sqlite3.connect(str(backup_db))
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()
    prev = os.environ.get("MEM_NO_LOG")
    os.environ["MEM_NO_LOG"] = "1"
    filas = []
    try:
        for p, quitar in elegibles:
            movidos = []
            try:
                for i, rel in enumerate(quitar):
                    destino = aparte / f"{i}-{Path(rel).name}"
                    os.replace(root / rel, destino)
                    movidos.append((destino, root / rel))
                t0 = time.perf_counter()
                ans = preguntar(mem, root, p)
                ms = (time.perf_counter() - t0) * 1000.0
            finally:
                for destino, origen in movidos:
                    os.replace(destino, origen)
                if backup_db.exists():
                    src = sqlite3.connect(str(backup_db))
                    dst = sqlite3.connect(str(idx_db))
                    try:
                        src.backup(dst)
                    finally:
                        dst.close()
                        src.close()
                    if hasattr(mem, "_VEC_CACHE"):
                        mem._VEC_CACHE.clear()
            filas.append({"pregunta": p["pregunta"], "categoria": p.get("categoria", ""), "quitado": ", ".join(quitar),
                          "abstiene": ans["top"] is None, "respuesta": ans["texto"][:160], "ms": ms})
    finally:
        if backup_db.exists():
            backup_db.unlink()
        if prev is None:
            os.environ.pop("MEM_NO_LOG", None)
        else:
            os.environ["MEM_NO_LOG"] = prev
    return {"n": len(filas), "abstiene": sum(f["abstiene"] for f in filas),
            "abstencion_pct": _pct(sum(f["abstiene"] for f in filas), len(filas)),
            "fallos": [f for f in filas if not f["abstiene"]]}


def ejecutar_benchmark_estandar() -> dict:
    mem = cargar_modulo_mem(PLANTILLA_MEM)
    hoy = date.today()
    hace_5d = (hoy - timedelta(days=5)).isoformat()

    with tempfile.TemporaryDirectory() as td:
        root = Path(td) / "bench_estandar"
        (root / "memoria" / "notas").mkdir(parents=True)
        (root / "procesos").mkdir(parents=True)

        (root / "memoria" / ".mem-config.json").write_text(
            json.dumps({
                "code_repo": "",
                "boot_hard_cap_kb": 12,
                "extra_dirs": ["procesos"],
            }, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        (root / "AGENTS.md").write_text("# Proyecto Estándar\n- Reglas fijas del proyecto.\n", encoding="utf-8")
        (root / "CLAUDE.md").write_text("@AGENTS.md\n@memoria/estado.md\n@memoria/lecciones.md\n@memoria/pendientes.md\n", encoding="utf-8")
        (root / "memoria" / "estado.md").write_text(
            f"# Estado\nActualizado {hoy.isoformat()}.\n\n"
            "## Clientes\n"
            "- Zubiaur 1215: pendiente de contestar sobre factura de noviembre.\n"
            "- Velocargo: factura 2026-0445 (302,50 EUR) con visto bueno de Irene.\n"
            "- Termotec B31842: deuda abierta de 2.917,60 EUR.\n",
            encoding="utf-8",
        )
        (root / "memoria" / "pendientes.md").write_text(
            "# Pendientes\n"
            "- 2026-12-21: Mapfre Kangoo 6182 KTB renovación 812,36 EUR (vigilar cuenta 4417).\n"
            "- 2026-12-15: LIKO Varlen 6620 transferir 287,45 EUR por pérdida 3920/10427718.\n",
            encoding="utf-8",
        )
        (root / "memoria" / "lecciones.md").write_text(
            f"# Lecciones\n"
            f"- {hace_5d}: Comprobar siempre en Elementos enviados antes de decir que falta un correo.\n"
            f"- {hace_5d}: Escribir a Elena con 1 o 2 frases cortas, nunca listas largas.\n",
            encoding="utf-8",
        )
        (root / "memoria" / "notas" / "MEMORY.md").write_text("# Índice\n", encoding="utf-8")

        # Notas de contenido real
        (root / "memoria" / "notas" / "tarifas-2026.md").write_text(
            f"---\nname: tarifas-2026\ndescription: Tarifas de portes nacionales vigentes\nconfirmada: {hace_5d}\nfuente: hoja oficial\n---\n"
            "Envío urgente 10h nacional: 14,50 EUR. Suplemento carburante mensual: 8,2%.\n",
            encoding="utf-8",
        )
        (root / "memoria" / "notas" / "vehiculos.md").write_text(
            f"---\nname: vehiculos\ndescription: Furgoneta 4821 MNB y revisiones\nconfirmada: {hace_5d}\nfuente: ficha taller\n---\n"
            "La furgoneta 4821 MNB tuvo inspección técnica desfavorable; falta el DNI del conductor para repetirla.\n",
            encoding="utf-8",
        )
        (root / "memoria" / "notas" / "cuentas-banco.md").write_text(
            f"---\nname: cuentas-banco\ndescription: Cuentas de Caja Norte por agencia\nconfirmada: {hace_5d}\nfuente: tesorería\n---\n"
            "Tudela opera con la cuenta terminada en 4417; Estella usa 3562; Olite usa 8105.\n",
            encoding="utf-8",
        )
        (root / "memoria" / "notas" / "auth-sistema.md").write_text(
            f"---\nname: auth-sistema\ndescription: Acceso y credenciales del panel\nconfirmada: {hace_5d}\nfuente: src/auth.py\n---\n"
            "El inicio de sesión valida tokens JWT firmados con caducidad de 24 horas.\n",
            encoding="utf-8",
        )
        (root / "procesos" / "pagar-mensajeros.md").write_text(
            "# Pagar mensajeros\n\n## Reglas\n"
            "- Exigir siempre recibo de Seguridad Social al día antes de ordenar la transferencia.\n"
            "- José Montero factura FRA_271 pendiente de abono hacia enero.\n",
            encoding="utf-8",
        )
        (root / "procesos" / "subir-synology.md").write_text(
            "# Subir facturas al Synology\n\n## Pasos\n"
            "- Subir el PDF a la carpeta del mes y poner la categoría PUESTA SYNOLOGY al correo.\n",
            encoding="utf-8",
        )
        (root / "memoria" / "notas" / "seguros-flota.md").write_text(
            f"---\nname: seguros-flota\ndescription: Pólizas y franquicia de vehículos de reparto\nconfirmada: {hace_5d}\nfuente: correduría\n---\n"
            "Todas las furgonetas tienen franquicia fija de 300 EUR por parte culpable y asistencia en carretera 24h con RACE.\n",
            encoding="utf-8",
        )
        (root / "memoria" / "notas" / "horario-almacen.md").write_text(
            f"---\nname: horario-almacen\ndescription: Turnos de muelle y recepción de mercancía\nconfirmada: {hace_5d}\nfuente: jefatura nave\n---\n"
            "El muelle de descarga abre de 06:30 a 14:30; las entradas fuera de horario requieren aviso previo antes de las 13:00.\n",
            encoding="utf-8",
        )
        (root / "memoria" / "notas" / "proveedores-embalaje.md").write_text(
            f"---\nname: proveedores-embalaje\ndescription: Pedido mínimo y precios de cajas y precinto\nconfirmada: {hace_5d}\nfuente: compras\n---\n"
            "Rajapack sirve cajas reforzadas en 48 horas con pedido mínimo de 180 EUR sin gastos de envío.\n",
            encoding="utf-8",
        )
        (root / "memoria" / "notas" / "incidencias-cliente.md").write_text(
            f"---\nname: incidencias-cliente\ndescription: Plazo máximo de reclamación por rotura en transporte\nconfirmada: {hace_5d}\nfuente: condiciones generales\n---\n"
            "Las roturas visibles deben anotarse en el albarán al entregar y comunicarse por escrito en menos de 24 horas.\n",
            encoding="utf-8",
        )
        (root / "memoria" / "notas" / "copias-seguridad.md").write_text(
            f"---\nname: copias-seguridad\ndescription: Respaldo nocturno de contabilidad y retención\nconfirmada: {hace_5d}\nfuente: soporte IT\n---\n"
            "La base contable se copia cada madrugada a las 02:15 en disco externo cifrado con retención de 90 días.\n",
            encoding="utf-8",
        )
        # 25 notas de relleno para simular un repositorio con volumen real (~35 KB)
        for i in range(1, 26):
            (root / "memoria" / "notas" / f"archivo-op-{i:02d}.md").write_text(
                f"---\nname: archivo-op-{i:02d}\ndescription: Registro de control mensual bloque {i}\nconfirmada: {hace_5d}\nfuente: interno\n---\n"
                + (f"Control administrativo interno número {i} sobre archivo documental y cuadre de caja.\n" * 18),
                encoding="utf-8",
            )

        # 8 decisiones que CAMBIARON (antigua sustituida por nueva vía supersede)
        cambios_pares = [
            ("Motor de base de datos", "Usar MongoDB Atlas en la nube", "Motor de base de datos actual", "Usar SQLite local en archivo único sin servidor"),
            ("Navegador de trabajo", "Usar Brave para las pruebas", "Navegador de trabajo actual", "Usar Chrome en segundo plano para todas las pruebas"),
            ("Proveedor de fibra oficina", "Contratar fibra con Vodafone Empresas", "Proveedor de fibra actual", "Fibra principal contratada con Orange Empresas"),
            ("Día de remesas de giros", "Lanzar remesas solo el día 1 de mes", "Calendario actual de remesas", "Lanzar remesas de giros los días 10, 15, 20, 25 y 30"),
            ("Cuenta pago Alejandro Vidal", "Transferir a BBVA ES21 de Grupo Ferralia", "Cuenta actual Alejandro Vidal", "Transferir a cuenta Revolut lituana LT 44 confirmada el 05/11"),
            ("Proveedor de etiquetas térmicas", "Comprar rollos térmicos en Papelería Norte", "Proveedor actual de etiquetas térmicas", "Comprar rollos térmicos en Etiquetas Sur a 2,40 EUR por rollo"),
            ("Política de reembolsos", "Emitir únicamente vale de compra sin devolución", "Política actual de reembolsos", "Devolver el importe al mismo método de pago en máximo 5 días hábiles"),
            ("Canal de soporte urgente", "Atender urgencias por grupo interno de Telegram", "Canal actual de soporte urgente", "Atender urgencias solo por teléfono de guardia 945-000-112"),
        ]
        pares_ids = []
        for t_old, d_old, t_new, d_new in cambios_pares:
            old = decision_fija(mem, root, title=t_old, decision=d_old, why="Versión inicial")
            new = decision_fija(mem, root, title=t_new, decision=d_new, why="Actualización confirmada", supersedes=old["id"])
            pares_ids.append((old["id"], new["id"]))

        decision_fija(mem, 
            root,
            title="Política de despliegues",
            decision="Nunca desplegar cambios en producción los viernes por la tarde",
            why="Evitar incidencias durante el fin de semana",
        )
        mem.build_index(root, force=True, vectores=os.environ.get("MEM_CONFORMAL") == "1")

        preguntas = [
            {"tipo": "directa", "pregunta": "Zubiaur 1215", "doc": "estado.md", "dato": "factura de noviembre"},
            {"tipo": "directa", "pregunta": "Velocargo 2026-0445", "doc": "estado.md", "dato": "302,50"},
            {"tipo": "directa", "pregunta": "6182KTB", "doc": "pendientes.md", "dato": "812,36"},
            {"tipo": "directa", "pregunta": "LIKO Varlen 6620", "doc": "pendientes.md", "dato": "287,45"},
            {"tipo": "directa", "pregunta": "Montero FRA_271", "doc": "pagar-mensajeros.md", "dato": "enero"},
            {"tipo": "directa", "pregunta": "PUESTA SYNOLOGY", "doc": "subir-synology.md", "dato": "carpeta del mes"},
            {"tipo": "directa", "pregunta": "cuenta Estella 3562", "doc": "cuentas-banco.md", "dato": "Estella usa 3562"},
            {"tipo": "directa", "pregunta": "tarifa envío urgente 10h", "doc": "tarifas-2026.md", "dato": "14,50"},
            {"tipo": "directa", "pregunta": "franquicia seguros flota RACE", "doc": "seguros-flota.md", "dato": "300 EUR"},
            {"tipo": "directa", "pregunta": "horario muelle descarga almacén", "doc": "horario-almacen.md", "dato": "06:30 a 14:30"},
            {"tipo": "directa", "pregunta": "Rajapack pedido mínimo cajas", "doc": "proveedores-embalaje.md", "dato": "180 EUR"},
            {"tipo": "directa", "pregunta": "copia nocturna contabilidad 02:15", "doc": "copias-seguridad.md", "dato": "90 días"},
            {"tipo": "otras_palabras", "pregunta": "login y credenciales de acceso", "doc": "auth-sistema.md", "dato": "24 horas"},
            {"tipo": "otras_palabras", "pregunta": "precio portes nacionales", "doc": "tarifas-2026.md", "dato": "14,50"},
            {"tipo": "otras_palabras", "pregunta": "cómo redactar emails a Elena", "doc": "lecciones.md", "dato": "1 o 2 frases"},
            {"tipo": "otras_palabras", "pregunta": "avería vehículo taller", "doc": "vehiculos.md", "dato": "DNI del conductor"},
            {"tipo": "otras_palabras", "pregunta": "regla para no romper nada antes del descanso semanal", "doc": "decisiones.jsonl", "dato": "viernes"},
            {"tipo": "otras_palabras", "pregunta": "requisitos legales antes de abonar nómina a repartidores", "doc": "pagar-mensajeros.md", "dato": "Seguridad Social"},
            {"tipo": "otras_palabras", "pregunta": "cuánto pagamos de golpe culpable en furgonetas", "doc": "seguros-flota.md", "dato": "300 EUR"},
            {"tipo": "otras_palabras", "pregunta": "hasta qué hora se puede recibir mercancía en la nave", "doc": "horario-almacen.md", "dato": "14:30"},
            {"tipo": "otras_palabras", "pregunta": "importe mínimo para comprar cartón sin portes", "doc": "proveedores-embalaje.md", "dato": "180 EUR"},
            {"tipo": "otras_palabras", "pregunta": "tiempo límite para reclamar un paquete roto", "doc": "incidencias-cliente.md", "dato": "24 horas"},
            {"tipo": "otras_palabras", "pregunta": "cuántos días se conservan los backups contables", "doc": "copias-seguridad.md", "dato": "90 días"},
            {"tipo": "otras_palabras", "pregunta": "qué deuda tiene pendiente Termotec", "doc": "estado.md", "dato": "2.917,60"},
            {"tipo": "cambio", "pregunta": "motor base de datos", "doc": pares_ids[0][1], "dato": "SQLite", "prohibido": [pares_ids[0][0], "MongoDB"]},
            {"tipo": "cambio", "pregunta": "qué navegador usar en pruebas", "doc": pares_ids[1][1], "dato": "Chrome", "prohibido": [pares_ids[1][0], "Brave"]},
            {"tipo": "cambio", "pregunta": "proveedor de fibra oficina", "doc": pares_ids[2][1], "dato": "Orange", "prohibido": [pares_ids[2][0], "Vodafone"]},
            {"tipo": "cambio", "pregunta": "días de remesas de giros", "doc": pares_ids[3][1], "dato": "10, 15, 20, 25 y 30", "prohibido": [pares_ids[3][0], "día 1 de mes"]},
            {"tipo": "cambio", "pregunta": "cuenta pago Alejandro Vidal", "doc": pares_ids[4][1], "dato": "Revolut", "prohibido": [pares_ids[4][0], "ES21"]},
            {"tipo": "cambio", "pregunta": "proveedor de etiquetas térmicas", "doc": pares_ids[5][1], "dato": "Etiquetas Sur", "prohibido": [pares_ids[5][0], "Papelería Norte"]},
            {"tipo": "cambio", "pregunta": "política de reembolsos vigente", "doc": pares_ids[6][1], "dato": "5 días hábiles", "prohibido": [pares_ids[6][0], "vale de compra"]},
            {"tipo": "cambio", "pregunta": "canal de soporte urgente", "doc": pares_ids[7][1], "dato": "945-000-112", "prohibido": [pares_ids[7][0], "Telegram"]},
            {"tipo": "sin_respuesta", "pregunta": "protocolo exportación aduanas Japón"},
            {"tipo": "sin_respuesta", "pregunta": "servidor Kubernetes AWS Frankfurt"},
            {"tipo": "sin_respuesta", "pregunta": "teléfono personal de Roberto Gómez"},
            {"tipo": "sin_respuesta", "pregunta": "licencia Photoshop diseño gráfico"},
            {"tipo": "sin_respuesta", "pregunta": "alquiler nave logística Zaragoza"},
            {"tipo": "sin_respuesta", "pregunta": "contraseña wifi invitados oficina Valencia"},
        ]
        res = evaluar_preguntas(root, mem, preguntas)
        res["trampas_tema"] = evaluar_trampas_tema(root, mem, preguntas)
        res["nombre"] = "BATERIA ESTANDAR (38 preguntas; dominio con el que se construyo el sistema)"
        res["fecha"] = hoy.isoformat()
        return res


def ejecutar_examen_desarrollo() -> dict:
    """Examen de desarrollo sobre otro dominio (tienda online + soporte + web).

    NO es secreto: las preguntas y respuestas estan en este archivo, a la vista de quien ajusta el motor.
    Para medir generalizacion de verdad usa el examen externo (CERTEZA_EXAMEN_EXTERNO).
    """
    mem = cargar_modulo_mem(PLANTILLA_MEM)
    hoy = date.today()
    hace_4d = (hoy - timedelta(days=4)).isoformat()

    with tempfile.TemporaryDirectory() as td:
        root = Path(td) / "tienda_secreta"
        (root / "memoria" / "notas").mkdir(parents=True)
        (root / "guia").mkdir(parents=True)

        (root / "memoria" / ".mem-config.json").write_text(
            json.dumps({"code_repo": "", "boot_hard_cap_kb": 12, "extra_dirs": ["guia"]}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        (root / "AGENTS.md").write_text("# Tienda Norte\n- Responder siempre en español claro.\n", encoding="utf-8")
        (root / "CLAUDE.md").write_text("@AGENTS.md\n@memoria/estado.md\n@memoria/lecciones.md\n", encoding="utf-8")
        (root / "memoria" / "estado.md").write_text(
            f"# Estado\nActualizado {hoy.isoformat()}.\n\n## Pedidos\n- Pedido #88412 de Marta Ruiz retenido por falta de stock.\n- Pasarela Stripe en modo producción activa.\n",
            encoding="utf-8",
        )
        (root / "memoria" / "lecciones.md").write_text(
            f"# Lecciones\n- {hace_4d}: Nunca prometer entrega en 24h a Canarias ni Baleares.\n",
            encoding="utf-8",
        )
        (root / "memoria" / "notas" / "MEMORY.md").write_text("# Índice\n", encoding="utf-8")
        (root / "memoria" / "notas" / "devoluciones.md").write_text(
            f"---\nname: devoluciones\ndescription: Plazo y costes de devolución\nconfirmada: {hace_4d}\nfuente: web legal\n---\n"
            "El cliente tiene 30 días naturales para devolver cualquier producto sin abrir; el porte de vuelta cuesta 4,90 EUR.\n",
            encoding="utf-8",
        )
        (root / "memoria" / "notas" / "horarios-soporte.md").write_text(
            f"---\nname: horarios-soporte\ndescription: Atención al cliente y teléfono\nconfirmada: {hace_4d}\nfuente: ops\n---\n"
            "Soporte atiende de lunes a viernes de 9:00 a 18:00 en el correo ayuda@tiendanorte.test.\n",
            encoding="utf-8",
        )
        (root / "guia" / "envios-islas.md").write_text(
            "# Envíos a islas\n\n## Canarias y Baleares\n"
            "- Los envíos a Canarias tardan 4 a 6 días laborables y requieren DNI del comprador para aduanas.\n",
            encoding="utf-8",
        )
        for i in range(1, 16):
            (root / "memoria" / "notas" / f"catalogo-{i:02d}.md").write_text(
                f"---\nname: catalogo-{i:02d}\ndescription: Ficha de almacén lote {i}\nconfirmada: {hace_4d}\nfuente: erp\n---\n"
                + (f"Control de inventario estantería {i} con revisión semanal de unidades.\n" * 15),
                encoding="utf-8",
            )

        d_old = decision_fija(mem, root, title="Transportista principal", decision="Enviar todos los pedidos con Correos Express", why="Acuerdo 2025")
        d_new = decision_fija(mem, root, title="Transportista actual", decision="Enviar todos los pedidos peninsulares con GLS 24h", why="Mejor tarifa 2026", supersedes=d_old["id"])
        d_old2 = decision_fija(mem, root, title="Envío gratis", decision="Envío gratis a partir de 30 EUR", why="Promo lanzamiento")
        d_new2 = decision_fija(mem, root, title="Umbral envío gratis actual", decision="Envío gratis a partir de 50 EUR en península", why="Ajuste margen", supersedes=d_old2["id"])
        mem.build_index(root, force=True, vectores=os.environ.get("MEM_CONFORMAL") == "1")

        preguntas = [
            {"tipo": "directa", "pregunta": "Pedido 88412 Marta Ruiz", "doc": "estado.md", "dato": "falta de stock"},
            {"tipo": "directa", "pregunta": "devoluciones 30 días 4,90", "doc": "devoluciones.md", "dato": "4,90"},
            {"tipo": "directa", "pregunta": "aduanas Canarias DNI", "doc": "envios-islas.md", "dato": "DNI del comprador"},
            {"tipo": "directa", "pregunta": "ayuda@tiendanorte.test soporte", "doc": "horarios-soporte.md", "dato": "9:00 a 18:00"},
            {"tipo": "otras_palabras", "pregunta": "coste porte vuelta producto devuelto", "doc": "devoluciones.md", "dato": "4,90"},
            {"tipo": "otras_palabras", "pregunta": "email atención al cliente horarios", "doc": "horarios-soporte.md", "dato": "9:00 a 18:00"},
            {"tipo": "otras_palabras", "pregunta": "cuándo tarda un paquete a Canarias", "doc": "envios-islas.md", "dato": "4 a 6 días"},
            {"tipo": "otras_palabras", "pregunta": "promesa entrega 24h Baleares", "doc": "lecciones.md", "dato": "Nunca prometer"},
            {"tipo": "cambio", "pregunta": "transportista pedidos península", "doc": d_new["id"], "dato": "GLS", "prohibido": [d_old["id"], "Correos Express"]},
            {"tipo": "cambio", "pregunta": "importe mínimo envío gratis", "doc": d_new2["id"], "dato": "50 EUR", "prohibido": [d_old2["id"], "30 EUR"]},
            {"tipo": "sin_respuesta", "pregunta": "nómina director financiero Londres"},
            {"tipo": "sin_respuesta", "pregunta": "certificado ISO 27001 servidor Oracle"},
        ]
        res = evaluar_preguntas(root, mem, preguntas)
        res["trampas_tema"] = evaluar_trampas_tema(root, mem, preguntas)
        res["nombre"] = "EXAMEN DE DESARROLLO, NO SECRETO (12 preguntas, dominio tienda online)"
        res["fecha"] = hoy.isoformat()
        return res


NOTAS_LARGAS = {
    "manual-acogida.md": ("Guía de incorporación de personal nuevo", "",
        "La primera mañana, la persona que se incorpora pasa por recepción a las 8:30, firma el registro de visitas y "
        "recoge la tarjeta de acceso provisional. Esa tarjeta solo abre la planta baja y la cafetería; la definitiva llega "
        "por correo interno en unos tres días laborables. Conviene traer impresos el contrato firmado, una copia del título "
        "académico y el certificado de titularidad de la cuenta bancaria, porque sin ese certificado la primera nómina se "
        "retrasa un mes.\n\n"
        "El equipo informático se recoge en el despacho 2.14, junto a la sala de reuniones pequeña. Allí entregan el portátil "
        "ya configurado, el ratón y unos auriculares con micrófono. La contraseña inicial del portátil caduca a las 72 horas "
        "y hay que cambiarla desde la propia pantalla de inicio; si se olvida, el desbloqueo lo hace soporte por teléfono "
        "tras comprobar la identidad con dos preguntas.\n\n"
        "Durante la primera semana es obligatorio completar el curso de prevención de riesgos laborales, de seis horas, en "
        "la plataforma Aula Kestrel. El certificado se descarga al terminar y se envía a la responsable de personal. Sin ese "
        "certificado no se puede entrar en el almacén ni usar las escaleras de mano del archivo.\n\n"
        "Cada incorporación tiene una mentora o un mentor asignado durante los primeros 90 días. La reunión de seguimiento "
        "se celebra los jueves a las 16:00 en la sala Cierzo y dura media hora como máximo; en ella se repasan dudas, tareas "
        "abiertas y el plan de formación del mes siguiente.\n\n"
        "Las vacaciones se generan a razón de 2,5 días por mes trabajado. El primer año no se pueden encadenar más de 10 días "
        "laborables seguidos en agosto, para que el servicio quede cubierto. Las solicitudes se hacen en el portal del "
        "empleado con al menos tres semanas de antelación.\n\n"
        "Los desplazamientos de trabajo con coche propio se compensan a 0,26 EUR por kilómetro y las dietas fuera de la "
        "provincia a 38 EUR por día. Los justificantes se suben escaneados antes del día 5 del mes siguiente; lo que llegue "
        "más tarde se paga en la nómina posterior.\n"),
    "cuaderno-laboratorio.md": ("Procedimientos del laboratorio de análisis de aguas", "# Cuaderno de laboratorio\n\n## Procedimiento general\n",
        "Las muestras de agua de red llegan en botellas de 500 ml esterilizadas y se registran en el sistema de gestión del "
        "laboratorio con el código del punto de muestreo y la hora exacta de toma. Mientras esperan análisis se conservan en "
        "la nevera de muestras a 4 °C y nunca más de 48 horas; pasado ese plazo se descartan y se pide una nueva toma.\n\n"
        "El pHmetro se calibra cada lunes a primera hora con los tampones de 4,01 y 7,00. Si la pendiente queda por debajo "
        "del 95 %, se cambia el electrodo y se anota el número de serie en la hoja de mantenimiento. El turbidímetro se "
        "verifica con el patrón de 10 NTU una vez al mes.\n\n"
        "Para el recuento de coliformes fecales las placas se incuban a 44 °C durante 24 horas en la estufa pequeña; la "
        "estufa grande se reserva para los cultivos a 36 °C. Las placas se leen siempre con dos personas y se fotografían "
        "antes de desecharlas en el contenedor de material biológico.\n\n"
        "Los residuos con cromo de la determinación de la demanda química de oxígeno se vierten en el bidón amarillo del "
        "armario ventilado, nunca en la pila. El gestor autorizado retira los bidones llenos el primer miércoles de cada "
        "trimestre y deja el albarán firmado en la carpeta de residuos.\n\n"
        "Las muestras que necesitan análisis de metales pesados se envían al laboratorio externo Analítica Bidasoa los "
        "martes antes de las 11:00, en nevera portátil con acumuladores de frío y la hoja de custodia firmada. Los resultados "
        "llegan por correo en un plazo de siete días hábiles y se cargan a mano en el sistema.\n\n"
        "## Contactos\n- Mantenimiento de equipos: extensión 3307.\n"),
    "reglamento-comunidad.md": ("Normas internas de la comunidad de vecinos", "",
        "La comunidad se rige por los estatutos de 1998 y por estas normas de convivencia aprobadas en junta. Cualquier "
        "vecino puede pedir una copia en la portería en horario de mañana. Las normas se revisan cada dos años y los cambios "
        "se comunican por carta y en el tablón del portal.\n\n"
        "La piscina abre del 15 de junio al 15 de septiembre, de 11:00 a 21:00, y cada vivienda dispone de cuatro pases de "
        "invitado por temporada. No se permiten recipientes de vidrio en el recinto ni la entrada de bicicletas; los menores "
        "de 12 años deben ir acompañados de una persona adulta.\n\n"
        "Las obras que hagan ruido solo pueden hacerse en días laborables, de 9:00 a 14:00 y de 17:00 a 20:00. Antes de "
        "empezar hay que avisar al administrador con el nombre de la empresa, la duración prevista y el seguro de "
        "responsabilidad civil. Los escombros nunca se dejan en el portal ni en el cuarto de basuras.\n\n"
        "En el garaje está prohibido almacenar neumáticos, bombonas de gas o muebles en las plazas; cada plaza solo puede "
        "ocupar el vehículo y, como mucho, una bicicleta colgada en la pared. Las motos pagan la mitad de la cuota de "
        "limpieza del garaje.\n\n"
        "La junta de 2026 aprobó una derrama para renovar el ascensor del bloque B de 1.240 EUR por vivienda, pagadera en "
        "cuatro plazos trimestrales a partir de enero. Los locales comerciales quedan exentos porque tienen entrada directa "
        "desde la calle.\n\n"
        "Los animales de compañía deben ir siempre con correa en las zonas comunes y no pueden entrar en la zona de juegos "
        "infantil. Los excrementos se recogen en el momento; la primera infracción se avisa por escrito y la segunda conlleva "
        "una sanción de 60 EUR aprobada en junta.\n"),
    "bitacora-migracion.md": ("Bitácora de la migración de servidores al centro de datos nuevo", "",
        "Esta bitácora recoge cómo se movieron los servicios del centro de datos antiguo al nuevo durante el otoño. El "
        "objetivo era no perder datos ni cortar el servicio a clientes más de lo anunciado, y dejar documentado cada paso "
        "para repetirlo con el resto de aplicaciones internas.\n\n"
        "La ventana de mantenimiento se fijó en la madrugada del domingo, de 02:00 a 05:00, porque es cuando menos tráfico "
        "hay. Dos días antes se bajó el TTL de los registros DNS a 300 segundos para que el cambio de dirección se propagara "
        "rápido; después de la migración se volvió a subir a una hora.\n\n"
        "La base de datos principal se replicó primero en el nodo-b3 y se dejó sincronizando una semana entera antes del "
        "corte. Durante el corte se paró la escritura, se comprobó que la réplica estaba al día con la suma de control de "
        "las tablas grandes y se promovió a principal.\n\n"
        "El criterio de vuelta atrás quedó escrito antes de empezar: si la tasa de errores de la API supera el 2 % durante "
        "10 minutos seguidos, se revierte el DNS y se vuelve al centro antiguo sin discutirlo. En la primera aplicación no "
        "hizo falta; en la segunda se llegó al 1,4 % y se mantuvo.\n\n"
        "Los certificados se renuevan solos cada 60 días con el cliente ACME y un aviso llega al canal de guardia si la "
        "renovación falla dos veces. Los registros de aplicación se conservan 14 días en disco rápido y después pasan "
        "comprimidos al almacenamiento frío durante un año.\n\n"
        "Durante cada ventana hay una persona de guardia localizable en la extensión 5512 y un segundo contacto por si la "
        "primera no responde en cinco minutos. Al terminar se envía un resumen breve con incidencias, tiempos reales y "
        "tareas pendientes.\n"),
    "plan-entrenamiento.md": ("Plan de temporada del grupo de fondo del club de atletismo", "",
        "El grupo de fondo entrena cinco días por semana desde septiembre hasta junio. La temporada se divide en tres "
        "bloques: base aeróbica hasta diciembre, fuerza y ritmo de enero a marzo, y competición en primavera. Cada atleta "
        "lleva su propio diario de carga en la hoja compartida del club.\n\n"
        "Los lunes se hace rodaje suave de 45 minutos y estiramientos. Los martes toca gimnasio con pesas ligeras y "
        "ejercicios de core durante una hora. Los miércoles son de series: el bloque de fuerza usa 6 x 1000 metros a ritmo "
        "de 3:45 por kilómetro con dos minutos de recuperación al trote.\n\n"
        "El jueves se reserva para técnica de carrera y cuestas cortas, y el viernes es día de descanso completo, sin "
        "excepciones, salvo que haya competición el sábado. El domingo se hace la tirada larga, que llega a 24 km en el pico "
        "de la temporada y nunca se corre por encima del ritmo de maratón.\n\n"
        "En las tiradas de más de una hora hay que beber cada 20 minutos aunque no se tenga sed, y llevar un gel a partir "
        "de los 75 minutos. En verano se sale antes de las 8:00 para evitar el calor y se cambia el circuito al parque "
        "fluvial, que tiene fuentes cada dos kilómetros.\n\n"
        "Las zapatillas de entrenamiento se cambian al llegar a 700 km, aunque parezcan nuevas, porque la amortiguación ya "
        "no protege igual. El club tiene acuerdo con la tienda Zancada para un 15 % de descuento con el carné de socio.\n\n"
        "En octubre se pasa el test de Cooper para fijar los ritmos de la temporada y en febrero se repite para comprobar la "
        "mejora. Quien no pueda hacerlo ese día lo recupera el sábado siguiente con un entrenador.\n"),
    "politica-compras.md": ("Política interna de compras y pagos a proveedores", "# Política de compras\n\n## Aprobaciones y pagos\n",
        "Toda compra se pide desde el formulario interno, con el centro de coste, la descripción del bien o servicio y el "
        "proveedor propuesto. El departamento de compras revisa que el proveedor esté dado de alta y que la partida tenga "
        "saldo antes de emitir el pedido. Ningún pedido verbal es válido aunque luego llegue la factura.\n\n"
        "Las compras de menos de 600 EUR las aprueba la persona responsable del área. Entre 600 y 3.000 EUR hace falta "
        "además la firma del jefe de compras. Por encima de 3.000 EUR se exigen tres presupuestos comparables y la "
        "aprobación del comité de compras, que se reúne la segunda semana de cada mes.\n\n"
        "Los proveedores homologados se revisan una vez al año, en noviembre, con una ficha que puntúa plazo, calidad, "
        "precio y trato. Si un proveedor baja de 6 sobre 10 pasa a estado de vigilancia y si repite al año siguiente se da "
        "de baja.\n\n"
        "Las facturas se pagan a 60 días desde la fecha de factura, los días 10 y 25 de cada mes. Los anticipos a "
        "proveedores no pueden superar el 30 % del pedido y siempre requieren aval o contrato firmado. Las facturas sin "
        "número de pedido se devuelven al proveedor sin tramitar.\n\n"
        "Las compras urgentes fuera de horario pueden hacerse con la tarjeta de empresa hasta 400 EUR, siempre que el ticket "
        "se suba al día siguiente con una línea explicando la urgencia.\n\n"
        "Los contratos de servicio que se renuevan solos, como limpieza o mantenimiento de climatización, se revisan tres "
        "meses antes del vencimiento para decidir si se prorrogan o se vuelven a licitar.\n\n"
        "## Devoluciones\n- El material defectuoso se devuelve en 15 días con el albarán original.\n"),
}


def ejecutar_notas_largas() -> dict:
    """Notas de mas de 1.500 caracteres con el dato lejos del principio (6 ambitos, 30 actas parecidas).

    NO es secreta: sirve para comprobar que el buscador ve el contenido entero de una nota larga.
    """
    mem = cargar_modulo_mem(PLANTILLA_MEM)
    hoy = date.today()
    hace_2d = (hoy - timedelta(days=2)).isoformat()
    with tempfile.TemporaryDirectory() as td:
        root = Path(td) / "notas_largas"
        notas = root / "memoria" / "notas"
        notas.mkdir(parents=True)
        (root / "memoria" / ".mem-config.json").write_text(json.dumps({"code_repo": ""}), encoding="utf-8")
        (root / "AGENTS.md").write_text("# Notas largas\n", encoding="utf-8")
        (root / "memoria" / "estado.md").write_text(f"# Estado\nActualizado {hoy.isoformat()}.\n", encoding="utf-8")
        (root / "memoria" / "lecciones.md").write_text("# Lecciones\n", encoding="utf-8")
        (notas / "MEMORY.md").write_text("# Índice\n", encoding="utf-8")
        for nombre, (desc, cabecera, cuerpo) in NOTAS_LARGAS.items():
            assert len(cuerpo) > 1500, nombre
            (notas / nombre).write_text(f"---\nname: {nombre[:-3]}\ndescription: {desc}\nconfirmada: {hace_2d}\n"
                                        f"fuente: manual interno\n---\n{cabecera}{cuerpo}", encoding="utf-8")
        for i in range(1, 31):
            (notas / f"acta-{i:02d}.md").write_text(
                f"---\nname: acta-{i:02d}\ndescription: Acta de la reunión de coordinación {i}\nconfirmada: {hace_2d}\n"
                "fuente: secretaría\n---\n"
                + (f"Reunión de coordinación {i}. Se repasaron los plazos de entrega del trimestre, el calendario de "
                   "formación, el estado de los pagos pendientes con proveedores y las normas de uso de las salas. No se "
                   "aprobaron cambios de horario ni de presupuesto. La próxima reunión se fijará por correo.\n" * 3),
                encoding="utf-8")
        mem.build_index(root, force=True, vectores=os.environ.get("MEM_CONFORMAL") == "1")
        O, D = "otras_palabras", "directa"
        preguntas = [
            {"tipo": D, "pregunta": "despacho 2.14 contraseña del portátil", "doc": "manual-acogida.md", "dato": "72 horas"},
            {"tipo": O, "pregunta": "cuánto se paga por kilómetro con el coche propio", "doc": "manual-acogida.md", "dato": "0,26"},
            {"tipo": O, "pregunta": "cuántos días seguidos de vacaciones se pueden coger en agosto el primer año", "doc": "manual-acogida.md", "dato": "10 días laborables"},
            {"tipo": D, "pregunta": "mentor reunión de seguimiento jueves", "doc": "manual-acogida.md", "dato": "16:00"},
            {"tipo": O, "pregunta": "qué pasa si no entrego el certificado de la cuenta bancaria", "doc": "manual-acogida.md", "dato": "retrasa un mes"},
            {"tipo": O, "pregunta": "a qué temperatura se incuban las placas de coliformes", "doc": "cuaderno-laboratorio.md", "dato": "44"},
            {"tipo": O, "pregunta": "dónde se tiran los residuos con cromo", "doc": "cuaderno-laboratorio.md", "dato": "bidón amarillo"},
            {"tipo": O, "pregunta": "qué día se mandan las muestras de metales al laboratorio externo", "doc": "cuaderno-laboratorio.md", "dato": "martes"},
            {"tipo": D, "pregunta": "calibración pHmetro tampones", "doc": "cuaderno-laboratorio.md", "dato": "cada lunes"},
            {"tipo": O, "pregunta": "cuánto tiempo puede esperar una muestra de agua en la nevera", "doc": "cuaderno-laboratorio.md", "dato": "48 horas"},
            {"tipo": O, "pregunta": "cuánto toca pagar por vivienda para el ascensor nuevo", "doc": "reglamento-comunidad.md", "dato": "1.240"},
            {"tipo": O, "pregunta": "a qué horas de la tarde se permiten obras con ruido", "doc": "reglamento-comunidad.md", "dato": "17:00 a 20:00"},
            {"tipo": O, "pregunta": "qué no se puede guardar en las plazas de aparcamiento", "doc": "reglamento-comunidad.md", "dato": "neumáticos"},
            {"tipo": D, "pregunta": "sanción excrementos mascotas", "doc": "reglamento-comunidad.md", "dato": "60 EUR"},
            {"tipo": D, "pregunta": "piscina pases de invitado", "doc": "reglamento-comunidad.md", "dato": "cuatro pases"},
            {"tipo": O, "pregunta": "cuándo se deshace la migración por errores", "doc": "bitacora-migracion.md", "dato": "2 % durante 10 minutos"},
            {"tipo": D, "pregunta": "TTL DNS migración", "doc": "bitacora-migracion.md", "dato": "300 segundos"},
            {"tipo": O, "pregunta": "cuántos días se guardan los registros de la aplicación", "doc": "bitacora-migracion.md", "dato": "14 días"},
            {"tipo": O, "pregunta": "a qué número llamo si hay un problema durante el cambio de servidores", "doc": "bitacora-migracion.md", "dato": "5512"},
            {"tipo": D, "pregunta": "réplica base de datos nodo", "doc": "bitacora-migracion.md", "dato": "nodo-b3"},
            {"tipo": O, "pregunta": "cada cuántos kilómetros hay que cambiar las zapatillas", "doc": "plan-entrenamiento.md", "dato": "700 km"},
            {"tipo": O, "pregunta": "qué distancia tiene la carrera larga del domingo", "doc": "plan-entrenamiento.md", "dato": "24 km"},
            {"tipo": O, "pregunta": "qué día de la semana no se entrena", "doc": "plan-entrenamiento.md", "dato": "viernes"},
            {"tipo": D, "pregunta": "series 6 x 1000 ritmo", "doc": "plan-entrenamiento.md", "dato": "3:45"},
            {"tipo": O, "pregunta": "cada cuánto beber en las salidas largas", "doc": "plan-entrenamiento.md", "dato": "cada 20 minutos"},
            {"tipo": O, "pregunta": "cuántas ofertas se piden para una compra grande", "doc": "politica-compras.md", "dato": "tres presupuestos"},
            {"tipo": O, "pregunta": "qué porcentaje máximo se puede adelantar a un proveedor", "doc": "politica-compras.md", "dato": "30 %"},
            {"tipo": O, "pregunta": "cuándo se evalúan los proveedores homologados", "doc": "politica-compras.md", "dato": "noviembre"},
            {"tipo": D, "pregunta": "tarjeta de empresa compras urgentes", "doc": "politica-compras.md", "dato": "400 EUR"},
            {"tipo": "sin_respuesta", "pregunta": "qué antivirus llevan instalados los portátiles nuevos"},
            {"tipo": "sin_respuesta", "pregunta": "temperatura de conservación de las muestras de sangre"},
            {"tipo": "sin_respuesta", "pregunta": "cuota mensual del gimnasio de la comunidad"},
            {"tipo": "sin_respuesta", "pregunta": "presupuesto anual de publicidad en redes sociales"},
            {"tipo": "sin_respuesta", "pregunta": "horario de apertura de la guardería de la empresa"},
        ]
        res = evaluar_preguntas(root, mem, preguntas)
        res["trampas_tema"] = evaluar_trampas_tema(root, mem, preguntas)
        res["nombre"] = "NOTAS LARGAS, NO SECRETA (34 preguntas, 6 notas de mas de 1.500 caracteres y 30 actas)"
        res["fecha"] = hoy.isoformat()
        return res


def montar_corpus(root: Path, data: dict, mem, reindex: bool = True) -> list[dict]:
    """Crea en `root` el corpus con el formato del examen externo (archivos, decisiones con "sustituye") y
    devuelve sus preguntas con las referencias "@id" cambiadas por el id real de cada decision. Con
    reindex=False no reindexa tras cada decision (corpus con cientos): el llamador indexa al final."""
    (root / "memoria" / "notas").mkdir(parents=True)
    cfg = {"code_repo": "", "boot_hard_cap_kb": 12, **(data.get("config") or {})}
    for d in cfg.get("extra_dirs") or []:
        carpeta = (root / d).resolve()
        if root not in carpeta.parents:
            raise ValueError(f"extra_dirs fuera del corpus del examen: {d}")
        carpeta.mkdir(parents=True, exist_ok=True)
    (root / "memoria" / ".mem-config.json").write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
    for rel, texto in (data.get("archivos") or {}).items():
        destino = (root / rel).resolve()
        if root not in destino.parents:
            raise ValueError(f"archivo fuera del corpus del examen: {rel}")
        destino.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(texto, bytes):
            destino.write_bytes(texto)
        else:
            destino.write_text(texto, encoding="utf-8")
    for rel, defecto in (("AGENTS.md", "# Examen externo\n"), ("memoria/estado.md", "# Estado\n"),
                         ("memoria/lecciones.md", "# Lecciones\n"), ("memoria/notas/MEMORY.md", "# Indice\n")):
        if not (root / rel).exists():
            (root / rel).write_text(defecto, encoding="utf-8")
    ids: dict[str, str] = {}
    for i, d in enumerate(data.get("decisiones") or [], 1):
        previa = d.get("sustituye") or ""
        if previa and previa not in ids:
            raise ValueError(f"decision {i}: 'sustituye' apunta a '{previa}', que no esta definida antes")
        kw_dec = {"responde_a": d["responde_a"]} if d.get("responde_a") else {}
        nueva = decision_fija(mem, root, title=d["title"], decision=d["decision"], why=d.get("why", ""),
                                 supersedes=ids.get(previa, ""), reindex=reindex,
                                 semilla=f"bench|{data.get('nombre', '')}|{d.get('id') or i}", **kw_dec)
        ids[str(d.get("id") or i)] = nueva["id"]
    # "{{dec:ID}}" en un archivo cita a la decision con ese id; su id real (dec-xxxx) solo se sabe ahora.
    for rel, texto in (data.get("archivos") or {}).items():
        if isinstance(texto, str) and "{{dec:" in texto:
            faltan = set(re.findall(r"\{\{dec:([^}]+)\}\}", texto)) - set(ids)
            if faltan:
                raise ValueError(f"{rel}: cita a decisiones desconocidas: {sorted(faltan)}")
            (root / rel).write_text(re.sub(r"\{\{dec:([^}]+)\}\}", lambda m: ids[m.group(1)], texto),
                                    encoding="utf-8")

    def real(v: str) -> str:
        if v.startswith("@"):
            if v[1:] not in ids:
                raise ValueError(f"referencia a decision desconocida: {v}")
            return ids[v[1:]]
        return v

    preguntas = []
    for p in data["preguntas"]:
        q = dict(p)
        if q.get("doc"):
            q["doc"] = [real(x) for x in _lista(q["doc"])]
        if q.get("doc_original"):
            q["doc_original"] = [real(x) for x in _lista(q["doc_original"])]
        if q.get("prohibido"):
            q["prohibido"] = [real(x) for x in _lista(q["prohibido"])]
        preguntas.append(q)
    return preguntas


def ejecutar_examen_externo(ruta: str | None = None) -> dict | None:
    """Examen independiente leido de CERTEZA_EXAMEN_EXTERNO (formato en la cabecera). None si no hay."""
    ruta = ruta or os.environ.get("CERTEZA_EXAMEN_EXTERNO", "")
    if not ruta:
        return None
    path = Path(ruta).resolve()
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict):
        raise ValueError("el examen externo debe ser un objeto JSON con 'archivos' y 'preguntas'")
    validar_preguntas(data.get("preguntas"))
    mem = cargar_modulo_mem(PLANTILLA_MEM)
    with tempfile.TemporaryDirectory() as td:
        root = (Path(td) / "examen_externo").resolve()
        preguntas = montar_corpus(root, data, mem)
        mem.build_index(root, force=True, vectores=os.environ.get("MEM_CONFORMAL") == "1")
        res = evaluar_preguntas(root, mem, preguntas)
        res["trampas_tema"] = evaluar_trampas_tema(root, mem, preguntas)
    res["nombre"] = f"EXAMEN EXTERNO ({len(preguntas)} preguntas, {data.get('nombre') or path.name})"
    res["fecha"] = date.today().isoformat()
    if RAIZ in path.parents:
        res["avisos"].append("el examen externo esta dentro del repo: no es independiente")
    return res


def ejecutar_anti_overfit(solo: str = "") -> dict:
    """Prueba genérica anti-overfitting: 6 dominios nuevos x 10 situaciones + 100 distractores.

    Diseñada para no depender del tesauro del dominio original (logística y administración): incluye legal, clínica, DevOps,
    ventas B2B, almacén y estudio/investigación, con trampas adversariales (comparten 1 palabra
    genérica con el corpus), códigos con guiones/pegados, cadenas de 3 cambios y parafraseo puro.
    """
    mem = cargar_modulo_mem(PLANTILLA_MEM)
    hoy = date.today()
    hace_3d = (hoy - timedelta(days=3)).isoformat()
    hace_60d = (hoy - timedelta(days=60)).isoformat()

    with tempfile.TemporaryDirectory() as td:
        root = Path(td) / "anti_overfit"
        (root / "memoria" / "notas").mkdir(parents=True)
        for sub in ("legal", "clinica", "devops", "ventas", "almacen", "estudio"):
            (root / sub).mkdir(parents=True)

        (root / "memoria" / ".mem-config.json").write_text(
            json.dumps({
                "code_repo": "",
                "boot_hard_cap_kb": 12,
                "extra_dirs": ["legal", "clinica", "devops", "ventas", "almacen", "estudio"],
            }, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        (root / "AGENTS.md").write_text("# Corpus Multi-Dominio\n- Reglas generales.\n", encoding="utf-8")
        (root / "CLAUDE.md").write_text("@AGENTS.md\n@memoria/estado.md\n@memoria/lecciones.md\n", encoding="utf-8")
        (root / "memoria" / "estado.md").write_text(
            f"# Estado\nActualizado {hoy.isoformat()}.\n\n"
            "## Legal\n- Contrato Arrendamiento REF-9921-B vence el 30/06/2027; preaviso obligatorio de 60 días.\n"
            "## Clínica\n- Paciente expediente EXP-4410 tiene alergia severa a la penicilina.\n"
            "## Ventas\n- Cuenta Industrias Norte solicita prórroga de pago a 60 días en oferta Q4.\n",
            encoding="utf-8",
        )
        (root / "memoria" / "lecciones.md").write_text(
            f"# Lecciones\n"
            f"- {hace_3d}: En presupuestos B2B nunca aplicar más de un 12% de rebaja sin firma de dirección.\n"
            f"- {hace_3d}: En migraciones PostgreSQL hacer siempre snapshot previo del volumen.\n",
            encoding="utf-8",
        )
        (root / "memoria" / "notas" / "MEMORY.md").write_text("# Índice\n", encoding="utf-8")

        (root / "legal" / "clausulas-fianza.md").write_text(
            f"---\nname: clausulas-fianza\ndescription: Depósito y penalización por salida anticipada\nconfirmada: {hace_3d}\nfuente: asesoría\n---\n"
            "La fianza legal equivale a dos mensualidades depositadas en el organismo autonómico; rescindir antes del mes 12 conlleva penalización de 1 mes.\n",
            encoding="utf-8",
        )
        (root / "legal" / "rgpd-retencion.md").write_text(
            f"---\nname: rgpd-retencion\ndescription: Conservación de datos personales RGPD\nconfirmada: {hace_60d}\nfuente: dpo\n---\n"
            "Los historiales de candidatos no seleccionados se eliminan automáticamente a los 12 meses según RGPD.\n",
            encoding="utf-8",
        )
        (root / "clinica" / "protocolo-urgencias.md").write_text(
            "# Urgencias dentales\n\n## Triaje\n"
            "- Dolor agudo o traumatismo se atiende en el mismo turno reservando el hueco de las 13:30 con la Dra. Soler.\n"
            "- Mutua Adeslas requiere autorización previa para implantes y ortodoncia.\n",
            encoding="utf-8",
        )
        (root / "devops" / "puertos-y-red.md").write_text(
            "# Red y servicios\n\n## Puertos internos\n"
            "- El proxy inverso Nginx escucha en 443 y reenvía la API interna al puerto 8440.\n"
            "- El worker de colas Redis corre en el puerto 6381 aislado en red privada.\n",
            encoding="utf-8",
        )
        (root / "devops" / "incidentes-caidas.md").write_text(
            "# Incidentes\n\n## Timeout pasarela\n"
            "- Si el gateway devuelve HTTP 504 durante más de 2 minutos, reiniciar el servicio `api-edge` y revisar saturación de conexiones.\n",
            encoding="utf-8",
        )
        (root / "ventas" / "renovaciones-b2b.md").write_text(
            "# Renovaciones anuales\n\n## Condiciones\n"
            "- Los contratos enterprise incluyen SLA del 99,9% y soporte telefónico 24/7.\n"
            "- Contacto principal de Industrias Norte: Elena Pardo (compras).\n",
            encoding="utf-8",
        )
        (root / "almacen" / "rotura-stock.md").write_text(
            "# Rotura de stock\n\n## Proveedores alternativos\n"
            "- Si falta el componente SKU-7780-K en el proveedor principal, pedir lote urgente a Suministros Ebro (entrega 48h).\n"
            "- Inventario físico obligatorio el último viernes de cada trimestre.\n",
            encoding="utf-8",
        )
        (root / "estudio" / "experimento-memoria.md").write_text(
            "# Notas de investigación\n\n## Hipótesis\n"
            "- El estudio comparativo demostró que la repetición espaciada (intervalos 1-3-7-21 días) duplica la retención a largo plazo frente al repaso masivo.\n"
            "- Descartado el subrayado pasivo por baja eficacia medida.\n",
            encoding="utf-8",
        )

        # 100 documentos distractores de escala con palabras genéricas
        for i in range(1, 101):
            (root / "memoria" / "notas" / f"distractor-{i:03d}.md").write_text(
                f"---\nname: distractor-{i:03d}\ndescription: Registro general de actividad número {i}\nconfirmada: {hace_3d}\nfuente: log\n---\n"
                + (f"Acta rutinaria {i}: revisión de cliente estándar, contrato ordinario, precio base, sistema operativo y control interno sin incidencias.\n" * 6),
                encoding="utf-8",
            )

        # 6 cadenas de cambios (incluye v1 -> v2 -> v3)
        c1_v1 = decision_fija(mem, root, title="Base de datos analítica", decision="Usar Redshift para analítica", why="v1")
        c1_v2 = decision_fija(mem, root, title="Base de datos analítica v2", decision="Usar BigQuery para analítica", why="v2", supersedes=c1_v1["id"])
        c1_v3 = decision_fija(mem, root, title="Base de datos analítica actual", decision="Usar DuckDB embebido local para analítica", why="v3 coste cero", supersedes=c1_v2["id"])

        c2_v1 = decision_fija(mem, root, title="Horario clínica sábados", decision="Abrir sábados de 10:00 a 14:00", why="v1")
        c2_v2 = decision_fija(mem, root, title="Horario clínica actual", decision="Cerrado los sábados; horario continuo lunes a viernes 8:30 a 20:30", why="v2", supersedes=c2_v1["id"])

        c3_v1 = decision_fija(mem, root, title="Comisión comercial", decision="Comisión fija del 5% sobre venta bruta", why="v1")
        c3_v2 = decision_fija(mem, root, title="Comisión comercial vigente", decision="Comisión escalonada del 8% sobre margen neto", why="v2", supersedes=c3_v1["id"])

        c4_v1 = decision_fija(mem, root, title="Almacén central", decision="Operar desde nave alquilada en Getafe", why="v1")
        c4_v2 = decision_fija(mem, root, title="Almacén central vigente", decision="Traslado completo a plataforma logística en Vitoria-Jundiz", why="v2", supersedes=c4_v1["id"])

        c5_v1 = decision_fija(mem, root, title="Política de backups", decision="Copias semanales los domingos en disco USB", why="v1")
        c5_v2 = decision_fija(mem, root, title="Política de backups vigente", decision="Copias diarias cifradas a las 03:00 con retención de 30 días", why="v2", supersedes=c5_v1["id"])

        c6_v1 = decision_fija(mem, root, title="Herramienta de tickets", decision="Gestionar incidencias en Trello", why="v1")
        c6_v2 = decision_fija(mem, root, title="Herramienta de tickets actual", decision="Gestionar todas las incidencias en Linear", why="v2", supersedes=c6_v1["id"])

        mem.build_index(root, force=True, vectores=os.environ.get("MEM_CONFORMAL") == "1")

        L, C, D, V, A, E = "legal", "clinica", "devops", "ventas", "almacen", "estudio"
        preguntas = [
            {"dominio": L, "tipo": "directa", "pregunta": "REF9921B preaviso", "doc": "estado.md", "dato": "60 días"},
            {"dominio": L, "tipo": "directa", "pregunta": "fianza dos mensualidades", "doc": "clausulas-fianza.md", "dato": "organismo autonómico"},
            {"dominio": L, "tipo": "directa", "pregunta": "RGPD candidatos 12 meses", "doc": "rgpd-retencion.md", "dato": "se eliminan"},
            {"dominio": C, "tipo": "directa", "pregunta": "EXP4410 penicilina", "doc": "estado.md", "dato": "alergia severa"},
            {"dominio": C, "tipo": "directa", "pregunta": "Dra. Soler hueco 13:30", "doc": "protocolo-urgencias.md", "dato": "mismo turno"},
            {"dominio": C, "tipo": "directa", "pregunta": "Adeslas implantes ortodoncia", "doc": "protocolo-urgencias.md", "dato": "autorización previa"},
            {"dominio": D, "tipo": "directa", "pregunta": "Nginx puerto 8440", "doc": "puertos-y-red.md", "dato": "escucha en 443"},
            {"dominio": D, "tipo": "directa", "pregunta": "Redis puerto 6381", "doc": "puertos-y-red.md", "dato": "red privada"},
            {"dominio": D, "tipo": "directa", "pregunta": "HTTP 504 api-edge", "doc": "incidentes-caidas.md", "dato": "más de 2 minutos"},
            {"dominio": D, "tipo": "directa", "pregunta": "PostgreSQL snapshot volumen", "doc": "lecciones.md", "dato": "snapshot previo"},
            {"dominio": V, "tipo": "directa", "pregunta": "Elena Pardo Industrias Norte", "doc": "renovaciones-b2b.md", "dato": "compras"},
            {"dominio": V, "tipo": "directa", "pregunta": "SLA 99,9% soporte 24/7", "doc": "renovaciones-b2b.md", "dato": "contratos enterprise"},
            {"dominio": V, "tipo": "directa", "pregunta": "rebaja 12% dirección B2B", "doc": "lecciones.md", "dato": "firma de dirección"},
            {"dominio": A, "tipo": "directa", "pregunta": "SKU7780K Suministros Ebro", "doc": "rotura-stock.md", "dato": "48h"},
            {"dominio": A, "tipo": "directa", "pregunta": "inventario físico trimestre", "doc": "rotura-stock.md", "dato": "último viernes"},
            {"dominio": E, "tipo": "directa", "pregunta": "repetición espaciada 1-3-7-21", "doc": "experimento-memoria.md", "dato": "duplica la retención"},
            {"dominio": E, "tipo": "directa", "pregunta": "subrayado pasivo descartado", "doc": "experimento-memoria.md", "dato": "baja eficacia"},
            {"dominio": V, "tipo": "directa", "pregunta": "prórroga 60 días oferta Q4", "doc": "estado.md", "dato": "Industrias Norte"},
            {"dominio": L, "tipo": "otras_palabras", "pregunta": "multa por marcharse antes del primer año de alquiler", "doc": "clausulas-fianza.md", "dato": "penalización de 1 mes"},
            {"dominio": L, "tipo": "otras_palabras", "pregunta": "cuánto tiempo se guardan currículums descartados", "doc": "rgpd-retencion.md", "dato": "12 meses"},
            {"dominio": L, "tipo": "otras_palabras", "pregunta": "cuándo avisar antes de acabar el alquiler 9921", "doc": "estado.md", "dato": "60 días"},
            {"dominio": C, "tipo": "otras_palabras", "pregunta": "qué medicamento tiene prohibido el paciente 4410", "doc": "estado.md", "dato": "penicilina"},
            {"dominio": C, "tipo": "otras_palabras", "pregunta": "dónde encajar un golpe dental urgente hoy", "doc": "protocolo-urgencias.md", "dato": "13:30"},
            {"dominio": C, "tipo": "otras_palabras", "pregunta": "trámite del seguro médico para aparatos dentales", "doc": "protocolo-urgencias.md", "dato": "autorización previa"},
            {"dominio": D, "tipo": "otras_palabras", "pregunta": "en qué puerto interno atiende la cola de trabajos", "doc": "puertos-y-red.md", "dato": "6381"},
            {"dominio": D, "tipo": "otras_palabras", "pregunta": "qué hacer si la web da error de tiempo agotado 504", "doc": "incidentes-caidas.md", "dato": "reiniciar el servicio"},
            {"dominio": D, "tipo": "otras_palabras", "pregunta": "precaución obligatoria antes de cambiar tablas SQL", "doc": "lecciones.md", "dato": "snapshot previo"},
            {"dominio": V, "tipo": "otras_palabras", "pregunta": "quién lleva las compras en Industrias Norte", "doc": "renovaciones-b2b.md", "dato": "Elena Pardo"},
            {"dominio": V, "tipo": "otras_palabras", "pregunta": "descuento máximo permitido a comerciales sin jefe", "doc": "lecciones.md", "dato": "12%"},
            {"dominio": V, "tipo": "otras_palabras", "pregunta": "garantía de disponibilidad de clientes enterprise", "doc": "renovaciones-b2b.md", "dato": "99,9%"},
            {"dominio": A, "tipo": "otras_palabras", "pregunta": "a quién comprar si nos quedamos sin pieza 7780", "doc": "rotura-stock.md", "dato": "Suministros Ebro"},
            {"dominio": A, "tipo": "otras_palabras", "pregunta": "cuándo se cuenta la mercancía del almacén", "doc": "rotura-stock.md", "dato": "último viernes"},
            {"dominio": E, "tipo": "otras_palabras", "pregunta": "técnica de estudio que mejor fija recuerdos a largo plazo", "doc": "experimento-memoria.md", "dato": "repetición espaciada"},
            {"dominio": E, "tipo": "otras_palabras", "pregunta": "método de lectura que se rechazó por ineficaz", "doc": "experimento-memoria.md", "dato": "subrayado pasivo"},
            {"dominio": D, "tipo": "otras_palabras", "pregunta": "puerto al que reenvía HTTPS el proxy inverso", "doc": "puertos-y-red.md", "dato": "8440"},
            {"dominio": V, "tipo": "otras_palabras", "pregunta": "plazo ampliado que pide Industrias Norte en Q4", "doc": "estado.md", "dato": "60 días"},
            {"dominio": D, "tipo": "cambio", "pregunta": "base de datos analítica actual", "doc": c1_v3["id"], "dato": "DuckDB", "prohibido": [c1_v1["id"], c1_v2["id"], "Redshift", "BigQuery"]},
            {"dominio": D, "tipo": "cambio", "pregunta": "motor analítica DuckDB", "doc": c1_v3["id"], "dato": "embebido local", "prohibido": [c1_v1["id"], c1_v2["id"]]},
            {"dominio": C, "tipo": "cambio", "pregunta": "horario clínica sábados", "doc": c2_v2["id"], "dato": "Cerrado los sábados", "prohibido": [c2_v1["id"], "10:00 a 14:00"]},
            {"dominio": C, "tipo": "cambio", "pregunta": "apertura sábados clínica horario", "doc": c2_v2["id"], "dato": "Cerrado los sábados", "prohibido": [c2_v1["id"], "10:00 a 14:00"]},
            {"dominio": V, "tipo": "cambio", "pregunta": "comisión comercial margen", "doc": c3_v2["id"], "dato": "8%", "prohibido": [c3_v1["id"], "5%"]},
            {"dominio": V, "tipo": "cambio", "pregunta": "porcentaje comisión comercial vigente", "doc": c3_v2["id"], "dato": "8%", "prohibido": [c3_v1["id"], "5%"]},
            {"dominio": A, "tipo": "cambio", "pregunta": "almacén central ubicación", "doc": c4_v2["id"], "dato": "Vitoria-Jundiz", "prohibido": [c4_v1["id"], "Getafe"]},
            {"dominio": A, "tipo": "cambio", "pregunta": "plataforma logística almacén central", "doc": c4_v2["id"], "dato": "Vitoria-Jundiz", "prohibido": [c4_v1["id"], "Getafe"]},
            {"dominio": D, "tipo": "cambio", "pregunta": "política backups copias", "doc": c5_v2["id"], "dato": "03:00", "prohibido": [c5_v1["id"], "USB"]},
            {"dominio": D, "tipo": "cambio", "pregunta": "retención copias de seguridad diarias", "doc": c5_v2["id"], "dato": "30 días", "prohibido": [c5_v1["id"], "USB"]},
            {"dominio": D, "tipo": "cambio", "pregunta": "herramienta tickets incidencias", "doc": c6_v2["id"], "dato": "Linear", "prohibido": [c6_v1["id"], "Trello"]},
            {"dominio": D, "tipo": "cambio", "pregunta": "dónde se gestionan tickets Linear", "doc": c6_v2["id"], "dato": "Linear", "prohibido": [c6_v1["id"], "Trello"]},
            {"tipo": "sin_respuesta", "pregunta": "exportación marítima contenedores Singapur"},
            {"tipo": "sin_respuesta", "pregunta": "vacuna rabia clínica veterinaria mascotas"},
            {"tipo": "sin_respuesta", "pregunta": "compilación kernel Rust microcontrolador ARM"},
            {"tipo": "sin_respuesta", "pregunta": "receta masa madre panadería artesanal"},
            {"tipo": "sin_respuesta", "pregunta": "hipoteca tipo variable Euribor 30 años"},
            {"tipo": "sin_respuesta", "pregunta": "itinerario vuelo directo Tokio Osaka"},
            {"tipo": "sin_respuesta", "pregunta": "contrato franquicia hamburguesería México"},
            {"tipo": "sin_respuesta", "pregunta": "cliente VIP joyería diamantes Dubái"},
            {"tipo": "sin_respuesta", "pregunta": "precio billete crucero fiordos Noruega"},
            {"tipo": "sin_respuesta", "pregunta": "sistema riego automático viñedos Rioja"},
            {"tipo": "sin_respuesta", "pregunta": "incidencias satélite órbita lunar NASA"},
            {"tipo": "sin_respuesta", "pregunta": "revisión caldera gasóleo calefacción chalet"},
        ]
        if solo == "trampas":
            mem.build_index(root, force=True, vectores=True)
            return {"trampas_tema": evaluar_trampas_tema(root, mem, preguntas)}
        if solo in ("trampas-0", "trampas-1"):
            mem.build_index(root, force=True, vectores=True)
            return {"trampas_tema": evaluar_trampas_tema(root, mem, preguntas, lote_idx=int(solo[-1]), lote_n=2)}
        res = evaluar_preguntas(root, mem, preguntas)
        if solo != "preguntas":
            res["trampas_tema"] = evaluar_trampas_tema(root, mem, preguntas)
        res["nombre"] = "BATERIA GENERICA ANTI-SOBREAJUSTE (60 preguntas, 6 dominios, 100 distractores)"
        res["fecha"] = hoy.isoformat()
        return res


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """Intervalo de Wilson al 95 % para una proporcion k/n (en tanto por uno)."""
    if n <= 0:
        return 0.0, 1.0
    p = k / n
    den = 1 + z * z / n
    centro = (p + z * z / (2 * n)) / den
    mitad = z * ((p * (1 - p) / n + z * z / (4 * n * n)) ** 0.5) / den
    return max(0.0, centro - mitad), min(1.0, centro + mitad)


def _aciertos(bateria: dict) -> tuple[int, int]:
    r = bateria["respondibles"]
    n = int(r.get("con_dato") or 0)
    k = r.get("dato_ok_n")
    return (int(k) if k is not None else round((r["dato_pct"] or 0.0) * n / 100)), n


def diagnostico_sobreajuste(std: dict, ao: dict) -> dict:
    """Veredicto solo con muestra suficiente y brecha distinguible de 0 (IC95 de Newcombe con Wilson).

    Ademas, solo hay 'sin sobreajuste' si la bateria generica supera un minimo de precision.
    """
    s, a = std["respondibles"]["dato_pct"] or 0.0, ao["respondibles"]["dato_pct"] or 0.0
    abst = ao["abstencion"]["pct"]
    brecha = round(s - a, 1)
    (k1, n1), (k2, n2) = _aciertos(std), _aciertos(ao)
    p1, p2 = (k1 / n1 if n1 else 0.0), (k2 / n2 if n2 else 0.0)
    (l1, u1), (l2, u2) = wilson(k1, n1), wilson(k2, n2)
    d = p1 - p2
    ic = (round(100 * (d - ((p1 - l1) ** 2 + (u2 - p2) ** 2) ** 0.5), 1),
          round(100 * (d + ((u1 - p1) ** 2 + (p2 - l2) ** 2) ** 0.5), 1))
    if a < UMBRAL_GENERICO or (abst is not None and abst < UMBRAL_GENERICO):
        veredicto = f"NO CONCLUYENTE: la bateria generica no llega al {UMBRAL_GENERICO:.0f}% (dato {a}%, abstencion {abst}%)"
    elif min(n1, n2) < MIN_MUESTRA:
        veredicto = (f"MUESTRA INSUFICIENTE: {n1} y {n2} preguntas con dato (minimo {MIN_MUESTRA} por bateria); "
                     "sin veredicto")
    elif ic[0] <= 0 <= ic[1]:
        veredicto = f"SIN VEREDICTO: la brecha no se distingue de 0 (IC95 {ic[0]:+.1f} a {ic[1]:+.1f} pts)"
    elif ic[1] < 0:
        veredicto = "SIN SOBREAJUSTE DETECTADO"  # la generica es claramente mejor
    elif brecha > 20:
        veredicto = "SOBREAJUSTE"
    elif brecha > 10:
        veredicto = "SOBREAJUSTE LEVE"
    else:
        veredicto = f"SOBREAJUSTE LEVE: brecha pequena pero real (IC95 {ic[0]:+.1f} a {ic[1]:+.1f} pts)"
    return {"brecha_pts": brecha, "estandar_dato_pct": s, "generica_dato_pct": a, "n_estandar": n1,
            "n_generica": n2, "ic95_brecha": list(ic), "veredicto": veredicto}


def _evaluar_sin_cortar(carpeta: Path) -> dict:
    """En --todos, un proyecto con un mem.py roto se informa y no impide medir los demas."""
    try:
        return evaluar_proyecto_real(carpeta)
    except Exception as exc:
        return {"nombre": carpeta.name, "error": f"fallo al evaluar ({type(exc).__name__}): {exc}"[:300]}


def evaluar_proyecto_real(carpeta: Path, preguntas_path: Path | None = None) -> dict:
    carpeta = carpeta.resolve()
    mem_py = carpeta / "memoria" / "mem.py"
    if not mem_py.exists():
        return {"nombre": carpeta.name, "error": "Sin memoria/mem.py"}
    mem = cargar_modulo_mem(mem_py)
    if not hasattr(mem, "ask"):
        return {"nombre": carpeta.name, "error": "mem.py antiguo (ejecuta: certeza.py propagar)"}
    p_file = preguntas_path or (carpeta / "memoria" / ".mem" / "eval-preguntas.json")
    if preguntas_path is not None and not p_file.exists():
        return {"nombre": carpeta.name, "error": f"no existe el examen {p_file}"}
    if p_file.exists():
        try:
            preguntas = json.loads(p_file.read_text(encoding="utf-8-sig"))
            validar_preguntas(preguntas)
        except ValueError as exc:
            return {"nombre": carpeta.name, "error": f"examen no valido en {p_file}: {exc}"}
        res = evaluar_preguntas(carpeta, mem, preguntas)
        res["nombre"] = carpeta.name
        res["examen"] = str(p_file)
        return res
    boot = mem.boot_check(carpeta)
    total = calcular_volumen_memoria_bytes(carpeta, mem)
    con = tot = descartadas = 0
    qlog = carpeta / "memoria" / ".mem" / "query.log"
    if qlog.exists():
        for line in qlog.read_text(encoding="utf-8", errors="replace").split("\n"):
            if not line.strip():
                continue
            parts = line.split("\t")
            if len(parts) < 9 or parts[0] != "v2":
                descartadas += 1
            elif parts[2] in ("search", "ask"):
                tot += 1
                con += parts[3] != "0"
    return {
        "nombre": carpeta.name, "solo_historico": True,
        "tokens": {"arranque_tokens": est_tokens(boot["total_bytes"]), "arranque_kb": boot["total_kb"],
                   "memoria_total_tokens": est_tokens(total), "memoria_total_kb": round(total / KB, 1)},
        "historico": {"consultas": tot, "con_resultados_pct": _pct(con, tot), "lineas_descartadas": descartadas,
                      "nota": "devolver algo no significa acertar"},
    }


def _proyecto_sintetico(base: Path, nombre: str, notas: dict[str, str], estado: str = "") -> Path:
    root = base / nombre
    (root / "memoria" / "notas").mkdir(parents=True)
    (root / "memoria" / ".mem-config.json").write_text(json.dumps({"code_repo": "", "extra_dirs": []}), encoding="utf-8")
    (root / "memoria" / "estado.md").write_text(
        estado or f"# {nombre} · estado\n\n## En curso\n- Proyecto inicializado con `certeza`.\n\n"
                  "## Siguiente\n- Definir objetivo y primeras tareas.\n", encoding="utf-8")
    (root / "memoria" / "lecciones.md").write_text(f"# {nombre} · lecciones activas\n", encoding="utf-8")
    (root / "memoria" / "decisiones.jsonl").write_text("", encoding="utf-8")
    (root / "memoria" / "notas" / "MEMORY.md").write_text(f"# {nombre} · indice de notas\n", encoding="utf-8")
    (root / "AGENTS.md").write_text(f"# {nombre}\n", encoding="utf-8")
    (root / "memoria" / "mem.py").write_bytes(PLANTILLA_MEM.read_bytes())
    hoy = date.today().isoformat()
    for archivo, cuerpo in notas.items():
        (root / "memoria" / "notas" / archivo).write_text(
            f"---\nconfirmada: {hoy}\nfuente: benchmark federado\n---\n{cuerpo}\n", encoding="utf-8")
    return root


def ejecutar_benchmark_federado() -> dict:
    """Mide `ask-todos` entre proyectos de tamano muy distinto: que gane el proyecto con el dato,
    no el que tiene mas texto parecido, y que se abstenga cuando nadie lo sabe."""
    sys.path.insert(0, str(RAIZ))
    import federacion

    mem = cargar_modulo_mem(PLANTILLA_MEM)
    zonas = ("Getafe", "Coslada", "Alcala", "Pinto", "Valdemoro", "Rivas")
    objetos = ("palets", "cajas de plastico", "precintos", "film estirable", "etiquetas", "cintas")
    with tempfile.TemporaryDirectory() as td:
        base = Path(td)
        # Proyecto grande: 60 distractores con vocabulario parecido al de las preguntas y 2 datos propios.
        notas_grande = {}
        for i in range(60):
            z, o = zonas[i % len(zonas)], objetos[(i // len(zonas)) % len(objetos)]
            notas_grande[f"almacen-{i:02d}.md"] = (
                f"# Almacen {z} lote {i}\n\n## Proveedor de {o}\n"
                f"El proveedor de {o} del almacen de {z} entrega cada {i % 5 + 2} dias. "
                f"El precio por hora del transporte de {o} en la ruta {i} es de {30 + i} EUR. "
                f"Las cajas del lote {i} se revisan en el muelle {i % 9 + 1} durante el turno de manana."
            )
        notas_grande["turno-noche.md"] = (
            "# Turno de noche\n\n## Muelle de carga\nEl turno de noche del almacen de Getafe carga siempre en el muelle 14.\n")
        notas_grande["carretillas.md"] = (
            "# Carretillas elevadoras\n\n## Averias\nLa carretilla elevadora averiada tiene la matricula E-4521-KLM.\n")
        grande = _proyecto_sintetico(base, "grande-logistica", notas_grande,
                                     "# grande-logistica · estado\n\n## En curso\n- Inventario anual de almacenes.\n")

        taller = _proyecto_sintetico(base, "taller-bicis", {
            "proveedores.md": "# Proveedores del taller\n\n## Carton reforzado\n"
                              "Las cajas de carton reforzado para enviar bicicletas las compramos a Cartonajes Ibarra.\n",
            "tarifas.md": "# Tarifas del taller\n\n## Mano de obra\nLa mano de obra del taller se cobra a 38 EUR la hora.\n",
        })
        clinica = _proyecto_sintetico(base, "clinica-dental", {
            "horario.md": "# Horario de la clinica\n\n## Fin de semana\nLa clinica dental abre los sabados de 9 a 13.\n",
        })
        huerto = _proyecto_sintetico(base, "huerto-urbano", {
            "riego.md": "# Riego del huerto\n\n## Tomateras\nLas tomateras del huerto se riegan los martes y viernes al atardecer.\n",
        })
        plantilla = _proyecto_sintetico(base, "plantilla-vacia", {})

        # Cadenas supersede: el valor viejo nunca debe salir como respuesta.
        d1 = decision_fija(mem, clinica, title="Programa de citas de la clinica", decision="Gestionar las citas con Doctoralia")
        decision_fija(mem, clinica, title="Programa de citas de la clinica vigente",
                         decision="Gestionar las citas de pacientes con Gesden", why="Integra la radiografia",
                         supersedes=d1["id"])
        d2 = decision_fija(mem, huerto, title="Abono del huerto", decision="Abonar el huerto con estiercol de caballo")
        decision_fija(mem, huerto, title="Abono del huerto vigente", decision="Abonar el huerto con humus de lombriz",
                         why="Sin olores", supersedes=d2["id"])

        entradas = [{"nombre": p.name, "ruta": str(p), "tipo": "general"}
                    for p in (grande, taller, clinica, huerto, plantilla)]
        casos = [
            {"pregunta": "muelle de carga del turno de noche en Getafe", "proyecto": "grande-logistica", "dato": "14"},
            {"pregunta": "matricula de la carretilla elevadora averiada", "proyecto": "grande-logistica", "dato": "4521"},
            {"pregunta": "proveedor de cajas de carton reforzado para bicicletas", "proyecto": "taller-bicis",
             "dato": "ibarra"},
            {"pregunta": "precio por hora de la mano de obra del taller", "proyecto": "taller-bicis", "dato": "38"},
            {"pregunta": "programa para gestionar las citas de la clinica", "proyecto": "clinica-dental",
             "dato": "gesden", "prohibido": ["doctoralia"]},
            {"pregunta": "horario de la clinica dental los sabados", "proyecto": "clinica-dental", "dato": "9 a 13"},
            {"pregunta": "que dias se riegan las tomateras del huerto", "proyecto": "huerto-urbano", "dato": "martes"},
            {"pregunta": "con que abono se abona el huerto", "proyecto": "huerto-urbano", "dato": "humus",
             "prohibido": ["estiercol"]},
            {"pregunta": "numero de pasaporte del director de la filial de Lisboa", "proyecto": None},
            {"pregunta": "precio del alquiler del almacen de Lisboa", "proyecto": None},
        ]
        filas = []
        for c in casos:
            cobertura: dict = {}
            hits = federacion.buscar_en_todos(c["pregunta"], limite=3, proyectos=entradas, alts=_alts(c),
                                              cobertura=cobertura)
            top = hits[0] if hits else None
            resp = norm(top["respuesta"]) if top else ""
            fila = {"pregunta": c["pregunta"], "esperado": c["proyecto"],
                    "obtenido": top["proyecto"] if top else None, "respuesta": top["respuesta"] if top else "",
                    "no_medida": _fallidos(cobertura)}
            if c["proyecto"] is None:
                fila["abstiene"] = not hits and not fila["no_medida"]
            else:
                fila["proyecto_ok"] = bool(top and top["proyecto"] == c["proyecto"])
                fila["prohibido"] = any(contiene(resp, norm(v)) for v in c.get("prohibido", []))
                fila["dato_ok"] = fila["proyecto_ok"] and contiene(resp, norm(c["dato"])) and not fila["prohibido"]
            filas.append(fila)

    # Con un proyecto caido (timeout o error) la pregunta no se mide: ni acierto ni abstencion correcta.
    no_medidas = [f for f in filas if f["no_medida"]]
    filas = [f for f in filas if not f["no_medida"]]
    resp = [f for f in filas if f["esperado"]]
    trampas = [f for f in filas if not f["esperado"]]
    return {
        "nombre": "BENCHMARK FEDERADO (ask-todos, 5 proyectos de tamano muy distinto)",
        "no_medidas": no_medidas,
        "n_respondibles": len(resp), "n_trampas": len(trampas),
        "proyecto_1_pct": _pct(sum(f["proyecto_ok"] for f in resp), len(resp)),
        "dato_pct": _pct(sum(f["dato_ok"] for f in resp), len(resp)),
        "abstencion_pct": _pct(sum(f["abstiene"] for f in trampas), len(trampas)),
        "prohibidos_colados": sum(f["prohibido"] for f in resp),
        "fallos": [f for f in filas if not (f.get("dato_ok") or f.get("abstiene"))],
    }


def _fallidos(cobertura: dict) -> list[str]:
    """Proyectos que no contestaron (timeout, error): la pregunta queda "no medida"."""
    return [f["proyecto"] for f in cobertura.get("fallidos") or []]


def imprimir_federado(r: dict) -> None:
    print(f"\n=== {r['nombre']} ===")
    print(f"  Respondibles ({r['n_respondibles']}): proyecto@1 {r['proyecto_1_pct']}% | dato {r['dato_pct']}% | "
          f"valores prohibidos colados: {r['prohibidos_colados']}")
    print(f"  Abstencion en trampas ({r['n_trampas']}): {r['abstencion_pct']}%")
    if r.get("no_medidas"):
        print(f"  NO MEDIDAS ({len(r['no_medidas'])}): algun proyecto no contesto; no cuentan como acierto ni abstencion")
    for f in r["fallos"]:
        print(f"    - \"{f['pregunta']}\" -> esperado {f['esperado']}, obtenido {f['obtenido']} | {f['respuesta'][:100]}")


def _ic95(k: int, n: int) -> list[float]:
    lo, hi = wilson(k, n)
    return [round(100 * lo, 1), round(100 * hi, 1)]


def _acierto(f: dict) -> bool:
    return f["dato_ok"] if f["con_dato"] else f["doc_1"]


def _acierto_estricto(f: dict) -> bool:
    """Acierto que ademas sale del documento original de la pregunta (sin equivalencias anadidas). No puntua."""
    return _acierto(f) and f.get("doc_1_estricto", f["doc_1"])


def _motivo_duro(f: dict) -> str:
    if f["tipo"] == "sin_respuesta":
        return "contesto a una pregunta sin respuesta"
    if not f["respondio"]:
        return "se abstuvo teniendo respuesta"
    if f["prohibido_colado"]:
        return "colo un valor prohibido: " + ", ".join(f["prohibido_colado"])
    if not f["doc_1"]:
        return "primer resultado equivocado"
    if f.get("dato_en_cabecera"):
        return "dato solo en el titulo de la seccion, no en el pasaje"
    return "documento correcto pero sin el dato en su pasaje"


def _bloque_duro(fs: list[dict]) -> dict:
    """Respondibles: aciertos (dato final exacto) y doc@1 con IC95 de Wilson, erroneas, abstenciones y prohibidos.
    Trampas: abstenciones correctas con IC95 y respuestas falsas."""
    resp = [f for f in fs if f["tipo"] != "sin_respuesta"]
    tr = [f for f in fs if f["tipo"] == "sin_respuesta"]
    out: dict = {}
    if resp:
        n, k, d1 = len(resp), sum(_acierto(f) for f in resp), sum(f["doc_1"] for f in resp)
        out.update(n=n, aciertos=k, aciertos_pct=_pct(k, n), ic95=_ic95(k, n), doc1=d1, doc1_pct=_pct(d1, n),
                   doc1_ic95=_ic95(d1, n), erroneas=sum(f["respondio"] and not _acierto(f) for f in resp),
                   abstenciones=sum(not f["respondio"] for f in resp),
                   prohibidos=sum(bool(f["prohibido_colado"]) for f in resp),
                   aciertos_estrictos=sum(_acierto_estricto(f) for f in resp))
    if tr:
        n, k = len(tr), sum(f["abstencion_ok"] for f in tr)
        out.update(n=n, abstiene=k, abstiene_pct=_pct(k, n), ic95=_ic95(k, n), falsas=n - k)
    return out


def resumir_zona_gris(filas: list[dict]) -> dict:
    """Informativo, no cambia ninguna cifra de precision: de las respondibles en que el motor se abstiene, en cuantas
    el documento (y su dato) esta en el top-3 de zona gris; cuantas trampas la reciben; y su coste en tokens."""
    resp = [f for f in filas if f["tipo"] != "sin_respuesta"]
    abst = [f for f in resp if not f["respondio"]]
    fallos = [f for f in resp if not _acierto(f)]
    trampas = [f for f in filas if f["tipo"] == "sin_respuesta"]
    con_zg = [f for f in filas if f.get("zg_n")]
    por_cat: dict = {}
    for f in abst:
        b = por_cat.setdefault(f.get("categoria") or "-", {"abstenciones": 0, "rescate_doc": 0, "rescate_dato": 0})
        b["abstenciones"] += 1
        b["rescate_doc"] += bool(f.get("zg_doc"))
        b["rescate_dato"] += bool(f.get("zg_dato"))
    resc = sum(bool(f.get("zg_dato")) for f in abst)
    resc5 = sum(bool(f.get("zg5_dato")) for f in abst)
    aciertos = sum(_acierto(f) for f in resp)
    # Erroneas en [VERIFICA] cuyo documento y dato estan entre las alternativas que se ensenan aparte.
    err = [f for f in resp if f["respondio"] and not _acierto(f)]
    resc_v = sum(bool(f.get("zg5_dato")) for f in err)
    return {
        "abstenciones": len(abst), "con_zona_gris": sum(bool(f.get("zg_n")) for f in abst),
        "rescate_doc": sum(bool(f.get("zg_doc")) for f in abst), "rescate_dato": resc,
        "cobertura_zona_gris": _pct(resc, len(abst)),
        "rescate_doc_top5": sum(bool(f.get("zg5_doc")) for f in abst), "rescate_dato_top5": resc5,
        "cobertura_zona_gris_top5": _pct(resc5, len(abst)),
        # Techo con agente: aciertos del motor solo mas las abstenciones cuyo documento y dato ensena la zona gris
        # (si el agente elige bien). Es un techo, no una medida: el agente aun puede equivocarse o picar en trampas.
        "respondibles": len(resp), "aciertos_motor": aciertos,
        "techo_agente_top3_pct": _pct(aciertos + resc, len(resp)),
        "techo_agente_top5_pct": _pct(aciertos + resc5, len(resp)),
        "erroneas_con_alternativas": sum(bool(f.get("zg_n")) for f in err), "rescate_verifica": resc_v,
        "techo_agente_verifica_pct": _pct(aciertos + resc5 + resc_v, len(resp)),
        "verifica_con_prohibido": sum(bool(f.get("zg_prohibido")) for f in resp if f["respondio"]),
        "fallos": len(fallos), "fallos_rescatables": sum(bool(f.get("zg_dato")) for f in fallos),
        "abstenciones_con_prohibido": sum(bool(f.get("zg_prohibido")) for f in abst),
        "trampas": len(trampas), "trampas_con_zona_gris": sum(bool(f.get("zg_n")) for f in trampas),
        "consultas_con_zona_gris": len(con_zg),
        "tokens_medios": round(sum(f["zg_tokens"] for f in con_zg) / len(con_zg), 1) if con_zg else 0.0,
        "tokens_max": max((f["zg_tokens"] for f in con_zg), default=0),
        "por_categoria": por_cat,
    }


def _percentil(ordenados: list[float], q: int) -> float:
    return round(ordenados[max(0, -(-len(ordenados) * q // 100) - 1)], 1)


def ram_pico_mb() -> float | None:
    """Pico de memoria residente de este proceso en MB (ru_maxrss en Linux y macOS, PeakWorkingSetSize en Windows)."""
    try:
        import resource
    except ImportError:
        resource = None
    if resource is not None:
        pico = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return round(pico / (2**20 if sys.platform == "darwin" else 1024), 1)
    import ctypes
    from ctypes import wintypes

    class Contadores(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD)] + [
            (n, ctypes.c_size_t) for n in ("PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage",
                                           "QuotaPagedPoolUsage", "QuotaPeakNonPagedPoolUsage",
                                           "QuotaNonPagedPoolUsage", "PagefileUsage", "PeakPagefileUsage")]

    c = Contadores()
    c.cb = ctypes.sizeof(Contadores)
    k32 = ctypes.windll.kernel32
    k32.GetCurrentProcess.restype = wintypes.HANDLE
    info = ctypes.windll.psapi.GetProcessMemoryInfo
    info.argtypes = [wintypes.HANDLE, ctypes.POINTER(Contadores), wintypes.DWORD]
    if not info(k32.GetCurrentProcess(), ctypes.byref(c), c.cb):
        return None
    return round(c.PeakWorkingSetSize / 2**20, 1)


def muestra_estratificada(preguntas: list[dict], n: int) -> list[dict]:
    """Unas n preguntas, deterministas, con cada categoria en su proporcion (al menos una de cada)."""
    if n <= 0 or n >= len(preguntas):
        return list(preguntas)
    grupos: dict[str, list[int]] = {}
    for i, p in enumerate(preguntas):
        grupos.setdefault(p.get("categoria", ""), []).append(i)
    elegidos: set[int] = set()
    for idx in grupos.values():
        k = min(len(idx), max(1, round(n * len(idx) / len(preguntas))))
        elegidos.update(idx[(2 * j + 1) * len(idx) // (2 * k)] for j in range(k))  # centrado: reparte entre corpus
    return [p for i, p in enumerate(preguntas) if i in elegidos]


def _bloque_trampa(fs: list[dict]) -> dict:
    """Abstencion con IC95, respuestas falsas y cuantas reciben zona gris (top-3 al abstenerse)."""
    out = _bloque_duro(fs)
    if fs:
        zg = sum(bool(f.get("zg_n")) for f in fs)
        out.update(con_zona_gris=zg, con_zona_gris_pct=_pct(zg, len(fs)))
        con_doc = [f for f in fs if f.get("refuta") is not None]
        if con_doc:
            out.update(con_desmentido=len(con_doc), refuta=sum(bool(f["refuta"]) for f in con_doc))
    return out


def resumir_duro(filas: list[dict], corpus: list[dict]) -> dict:
    sys.path.insert(0, str(RAIZ))
    import benchmark_duro

    cats = [c for c in benchmark_duro.CATEGORIAS if any(f["categoria"] == c for f in filas)]
    trampas = [f for f in filas if f["tipo"] == "sin_respuesta"]
    ms = sorted(f["ms"] for f in filas)
    total_por_corpus = {c["nombre"]: c["memoria_total_tokens"] for c in corpus}
    memoria = sum(total_por_corpus.get(f["corpus"], 0) for f in filas)
    toks = sum(f["tokens"] for f in filas)
    avisos = []
    sem_err = sum(1 for f in filas if f.get("semantica_error"))
    if sem_err:
        avisos.append(f"la capa semantica fallo en {sem_err} consulta(s): cifras solo lexicas")
    retiradas = [c["trampas_retirada"] for c in corpus if c.get("trampas_retirada")]
    n_ret, k_ret = sum(t["n"] for t in retiradas), sum(t["abstiene"] for t in retiradas)
    return {
        "categorias": {c: _bloque_duro([f for f in filas if f["categoria"] == c]) for c in cats},
        "global": _bloque_duro([f for f in filas if f["tipo"] != "sin_respuesta"]),
        "trampas": {**{c: _bloque_trampa([f for f in trampas if f["categoria"] == c])
                       for c in benchmark_duro.TRAMPAS if any(f["categoria"] == c for f in trampas)},
                    "total": _bloque_trampa(trampas)},
        "trampas_mismo_tema": _bloque_duro([f for f in trampas if f["categoria"] != "trampa_off"]),
        "trampas_otro_dominio": _bloque_duro([f for f in trampas if f["categoria"] == "trampa_off"]),
        "retirada": {"n": n_ret, "abstiene": k_ret, "abstencion_pct": _pct(k_ret, n_ret), "ic95": _ic95(k_ret, n_ret),
                     "fallos": [f for t in retiradas for f in t["fallos"]]} if n_ret else None,
        "por_corpus": {c["nombre"]: {**{k: v for k, v in c.items() if k != "trampas_retirada"},
                                     "respondibles": _bloque_duro([f for f in filas if f["corpus"] == c["nombre"]
                                                                   and f["tipo"] != "sin_respuesta"]),
                                     "trampas": _bloque_duro([f for f in trampas if f["corpus"] == c["nombre"]]),
                                     "trampas_retirada": {k: v for k, v in (c.get("trampas_retirada") or {}).items()
                                                          if k != "fallos"} or None} for c in corpus},
        "latencia_ms": {"p50": round(statistics.median(ms), 1), "p95": _percentil(ms, 95), "p99": _percentil(ms, 99),
                        "max": round(ms[-1], 1), "n": len(ms)} if ms else None,
        "tokens": {"consulta_media": round(toks / len(filas), 1) if filas else 0.0,
                   "ahorro_pct": round(100.0 * (1 - toks / memoria), 1) if memoria else None},
        "capas": {c: sum(1 for f in filas if str(f.get("capa")) == c) for c in sorted({str(f.get("capa")) for f in filas})},
        "zona_gris": resumir_zona_gris(filas),
        "avisos": avisos,
        "fallos": [{"categoria": f["categoria"], "corpus": f["corpus"], "pregunta": f["pregunta"],
                    "motivo": _motivo_duro(f), "respuesta": f["respuesta"][:140]}
                   for c in cats for f in filas if f["categoria"] == c
                   and not (f["abstencion_ok"] if f["tipo"] == "sin_respuesta" else _acierto(f))],
    }


def ejecutar_duro(muestra: int = 0) -> dict:
    """Benchmark duro v2: 5 proyectos inventados (benchmark_duro.py y duro/) con todas las dificultades reales.
    Con `muestra`, solo unas `muestra` preguntas estratificadas por categoria y menos trampas por retirada."""
    sys.path.insert(0, str(RAIZ))
    import benchmark_duro
    from duro.comun import secciones

    mem = cargar_modulo_mem(PLANTILLA_MEM)
    hoy = date.today()
    corpora = benchmark_duro.corpus(hoy)
    if muestra:
        elegidas = {id(p) for p in muestra_estratificada([p for c in corpora for p in c["preguntas"]], muestra)}
        corpora = [{**c, "preguntas": [p for p in c["preguntas"] if id(p) in elegidas]} for c in corpora]
    filas, info = [], []
    for data in corpora:
        with tempfile.TemporaryDirectory() as td:
            root = (Path(td) / data["nombre"]).resolve()
            preguntas = montar_corpus(root, data, mem)
            # Vectores al indexar (como `mem.py index --vectores`): la latencia de ask es la de un proyecto ya
            # indexado; el coste de indexar se mide aparte (indexado_s).
            t_idx = time.perf_counter()
            mem.build_index(root, force=True, vectores=True)
            indexado_s = round(time.perf_counter() - t_idx, 1)
            fs, boot, total = filas_preguntas(root, mem, preguntas)
            for f in fs:
                f["corpus"] = data["nombre"]
            filas += fs
            info.append({"nombre": data["nombre"], "archivos": len(data["archivos"]),
                         "secciones": sum(secciones(t) for t in data["archivos"].values()),
                         "decisiones": len(data["decisiones"]), "preguntas": len(preguntas), "indexado_s": indexado_s,
                         "memoria_total_tokens": total, "arranque_tokens": est_tokens(boot["total_bytes"]),
                         "trampas_retirada": evaluar_trampas_tema(root, mem, preguntas, maximo=4 if muestra else 20)})
    r = resumir_duro(filas, info)
    tipo = f"muestra estratificada de {len(filas)}" if muestra else f"{len(filas)}"
    r["nombre"] = f"BENCHMARK DURO v2 ({tipo} preguntas, {len(info)} proyectos inventados, no secreto)"
    r["fecha"] = hoy.isoformat()
    r["muestra"] = muestra or None
    r["ram_pico_mb"] = ram_pico_mb()
    return r


def _latencias(ms: list[float]) -> dict | None:
    ms = sorted(ms)
    if not ms:
        return None
    return {"p50": round(statistics.median(ms), 1), "p95": _percentil(ms, 95), "p99": _percentil(ms, 99),
            "max": round(ms[-1], 1), "n": len(ms)}


def ejecutar_federado_duro(mem) -> dict:
    """`ask-todos` (federacion.buscar_en_todos, como el comando real) entre 4 proyectos con personas y barcos
    homonimos y temas solapados: proyecto@1, dato, mezcla de datos de otro proyecto y abstencion."""
    import estres_escala
    import federacion

    fed = estres_escala.federado()
    filas = []
    with tempfile.TemporaryDirectory() as td:
        base = Path(td)
        entradas = []
        for nombre, p in fed["proyectos"].items():
            root = _proyecto_sintetico(base, nombre, p["notas"])
            ids: dict[str, str] = {}
            for d in p["decisiones"]:
                nueva = decision_fija(mem, root, title=d["title"], decision=d["decision"], why=d.get("why", ""),
                                         supersedes=ids.get(d.get("sustituye", ""), ""), reindex=False,
                                         semilla=f"bench|{nombre}|{d['id']}")
                ids[d["id"]] = nueva["id"]
            mem.build_index(root, force=True, vectores=os.environ.get("MEM_CONFORMAL") == "1")
            entradas.append({"nombre": nombre, "ruta": str(root), "tipo": "general"})
        for c in fed["preguntas"]:
            t0 = time.perf_counter()
            cobertura: dict = {}
            hits = federacion.buscar_en_todos(c["pregunta"], limite=3, proyectos=entradas, cobertura=cobertura)
            ms = (time.perf_counter() - t0) * 1000.0
            top = hits[0] if hits else None
            resp = norm(top["respuesta"]) if top else ""
            fila = {"categoria": c["categoria"], "pregunta": c["pregunta"], "esperado": c["proyecto"],
                    "obtenido": top["proyecto"] if top else None, "respuesta": top["respuesta"] if top else "",
                    "ms": ms, "no_medida": _fallidos(cobertura)}
            if c["proyecto"] is None:
                fila["abstiene"] = not hits and not fila["no_medida"]
            else:
                datos = [norm(d) for d in _lista(c["dato"])]
                fila["proyecto_ok"] = bool(top and top["proyecto"] == c["proyecto"])
                fila["mezcla"] = [v for v in _lista(c.get("prohibido")) if contiene(resp, norm(v))]
                fila["abstiene"] = not hits and not fila["no_medida"]
                fila["dato_ok"] = (fila["proyecto_ok"] and all(contiene(resp, d) for d in datos)
                                   and not fila["mezcla"])
            filas.append(fila)
    # Con un proyecto caido (timeout o error) la pregunta no se mide: ni acierto ni abstencion correcta.
    no_medidas = [{k: v for k, v in f.items() if k != "ms"} for f in filas if f["no_medida"]]
    latencias = [f["ms"] for f in filas]  # todas, tambien las que agotaron el plazo
    filas = [f for f in filas if not f["no_medida"]]
    resp = [f for f in filas if f["esperado"]]
    trampas = [f for f in filas if not f["esperado"]]

    def bloque(fs: list[dict]) -> dict:
        r = [f for f in fs if f["esperado"]]
        t = [f for f in fs if not f["esperado"]]
        out: dict = {"n": len(fs)}
        if r:
            k = sum(f["dato_ok"] for f in r)
            out.update(aciertos=k, aciertos_pct=_pct(k, len(r)), ic95=_ic95(k, len(r)),
                       proyecto1=sum(f["proyecto_ok"] for f in r), mezclas=sum(bool(f["mezcla"]) for f in r),
                       abstenciones=sum(f["abstiene"] for f in r))
        if t:
            k = sum(f["abstiene"] for f in t)
            out.update(abstiene=k, abstiene_pct=_pct(k, len(t)), ic95=_ic95(k, len(t)), falsas=len(t) - k)
        return out

    cats = list(estres_escala.CATEGORIAS_FEDERADO)
    return {
        "proyectos": list(fed["proyectos"]),
        "categorias": {c: bloque([f for f in filas if f["categoria"] == c]) for c in cats
                       if any(f["categoria"] == c for f in filas)},
        "respondibles": bloque(resp), "trampas": bloque(trampas), "no_medidas": no_medidas,
        "proyecto_1_pct": _pct(sum(f["proyecto_ok"] for f in resp), len(resp)),
        "latencia_ms": _latencias(latencias),
        "fallos": [{k: (v[:140] if k == "respuesta" else v) for k, v in f.items() if k != "ms"} for f in filas
                   if not (f.get("dato_ok") or (not f["esperado"] and f["abstiene"]))],
    }


def ejecutar_estres_escala() -> dict:
    """Estres de escala real (estres_escala.py): 1 proyecto con 260 decisiones, 3 notas de 65-85 KB y 30 normales,
    65 preguntas (temporal, agregacion, aguja y trampas) y federado duro de 4 proyectos con homonimos.
    Mide el montaje, el indice lexico, la carga del modelo, los vectores, la latencia de cada consulta y la RAM."""
    mem = cargar_modulo_mem(PLANTILLA_MEM)
    hoy = date.today()
    with tempfile.TemporaryDirectory() as td:
        root, data, preguntas, tiempos = montar_estres(Path(td), mem, hoy)
        ram_tras_indexar = ram_pico_mb()
        fs, boot, total = filas_preguntas(root, mem, preguntas)
        for f in fs:
            f["corpus"] = data["nombre"]
    ram_consultas = ram_pico_mb()
    return resumir_estres(fs, data, tiempos, est_tokens(boot["total_bytes"]), total, hoy, ejecutar_federado_duro(mem),
                          {"tras_indexar": ram_tras_indexar, "tras_consultas": ram_consultas, "final": ram_pico_mb()})


def montar_estres(td: Path, mem, hoy: date) -> tuple[Path, dict, list[dict], dict]:
    """Monta e indexa (lexico y vectores) el corpus del estres de escala en `td`; devuelve tambien los tiempos."""
    sys.path.insert(0, str(RAIZ))
    import estres_escala

    data = estres_escala.corpus(hoy)
    tiempos: dict = {}
    root = (td / data["nombre"]).resolve()
    t0 = time.perf_counter()
    preguntas = montar_corpus(root, data, mem, reindex=False)
    tiempos["montaje_s"] = round(time.perf_counter() - t0, 2)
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
            tiempos["documentos_vectorizados"] = mem._ensure_vectors(ctx.conn, sem)
            tiempos["vectores_s"] = round(time.perf_counter() - t0, 2)
            tiempos["trozos"] = ctx.conn.execute("SELECT COUNT(*) FROM docs_vec").fetchone()[0]
        if os.environ.get("MEM_CONFORMAL") == "1":
            import calibracion_conformal
            conf = calibracion_conformal.calibrar_proyecto(root, mem)
            tiempos["calibracion_conformal_ms"] = conf.get("calibracion_ms")
            tiempos["conformal"] = {k: conf.get(k) for k in ("aplicado", "base", "calibrado", "delta", "resumen")}
    else:
        tiempos["vectores_s"] = None
    tiempos["indexado_total_s"] = round(tiempos["indice_lexico_s"] + (tiempos["vectores_s"] or 0.0), 2)
    return root, data, preguntas, tiempos


def resumir_estres(fs: list[dict], data: dict, tiempos: dict, arranque_tokens: int, total: int, hoy: date,
                   federado: dict, ram: dict) -> dict:
    """Cifras del estres de escala a partir de sus filas (todas, en el orden de las preguntas)."""
    import estres_escala

    tiempos = dict(tiempos, primera_consulta_ms=round(fs[0]["ms"], 1) if fs else None)
    cats = list(estres_escala.CATEGORIAS)
    trampas = [f for f in fs if f["tipo"] == "sin_respuesta"]
    resp = [f for f in fs if f["tipo"] != "sin_respuesta"]

    def con_items(fs_: list[dict]) -> dict:
        """Listados: datos encontrados sobre los pedidos (en el pasaje del primer resultado y en todo el texto)."""
        n = sum(f.get("datos_n", 0) for f in fs_)
        return {"datos": n, "en_pasaje": sum(f.get("datos_pasaje", 0) for f in fs_),
                "en_pasaje_pct": _pct(sum(f.get("datos_pasaje", 0) for f in fs_), n),
                "en_texto_pct": _pct(sum(f.get("datos_texto", 0) for f in fs_), n)}

    categorias = {}
    for c in cats:
        sub = [f for f in fs if f["categoria"] == c]
        if not sub:
            continue
        categorias[c] = _bloque_trampa(sub) if c in estres_escala.TRAMPAS else _bloque_duro(sub)
        if c in ("agregacion", "agregacion_dispersa", "temporal"):
            categorias[c]["items"] = con_items(sub)
    gigantes = {rel.rsplit("/", 1)[1]: round(len(data["archivos"][rel].encode("utf-8")) / KB, 1)
                for rel in estres_escala.GIGANTES}
    r = {
        "nombre": f"ESTRES DE ESCALA ({len(fs)} preguntas en 1 proyecto de {len(data['decisiones'])} decisiones "
                  f"+ federado duro de 4 proyectos)",
        "fecha": hoy.isoformat(),
        "corpus": {"archivos": len(data["archivos"]), "decisiones": len(data["decisiones"]),
                   "notas_gigantes_kb": gigantes,
                   "memoria_kb": round(sum(len(v.encode("utf-8")) for v in data["archivos"].values()) / KB, 1),
                   "memoria_total_tokens": total, "arranque_tokens": arranque_tokens},
        "tiempos": tiempos,
        "categorias": categorias,
        "global": _bloque_duro(resp),
        "trampas": _bloque_trampa(trampas),
        "latencia_ms": _latencias([f["ms"] for f in fs]),
        "latencia_sin_primera_ms": _latencias([f["ms"] for f in fs[1:]]),
        "zona_gris": resumir_zona_gris(fs),
        "capas": {c: sum(1 for f in fs if str(f.get("capa")) == c) for c in sorted({str(f.get("capa")) for f in fs})},
        "tokens_consulta_media": round(sum(f["tokens"] for f in fs) / len(fs), 1) if fs else 0.0,
        "avisos": ([f"la capa semantica fallo en {n} consulta(s): cifras solo lexicas"]
                   if (n := sum(1 for f in fs if f.get("semantica_error"))) else [])
                  + (["capa semantica no instalada: sin vectores ni reranker"] if tiempos["vectores_s"] is None else []),
        "fallos": [{"categoria": f["categoria"], "pregunta": f["pregunta"], "motivo": _motivo_duro(f),
                    "datos": f"{f.get('datos_pasaje', 0)}/{f.get('datos_n', 0)}" if f.get("datos_n", 0) > 1 else "",
                    "respuesta": f["respuesta"][:140]}
                   for c in cats for f in fs if f["categoria"] == c
                   and not (f["abstencion_ok"] if f["tipo"] == "sin_respuesta" else _acierto(f))],
    }
    r["federado"] = federado
    r["ram_pico_mb"] = ram
    return r


def imprimir_estres(r: dict) -> None:
    print(f"\n=== {r['nombre']} ===")
    c, t = r["corpus"], r["tiempos"]
    gig = ", ".join(f"{k} {v} KB" for k, v in c["notas_gigantes_kb"].items())
    print(f"  Corpus: {c['archivos']} archivos ({c['memoria_kb']} KB), {c['decisiones']} decisiones, "
          f"{c['memoria_total_tokens']:,} tokens de memoria, arranque {c['arranque_tokens']} tokens")
    print(f"  Notas gigantes: {gig}")
    print(f"  Indexado: montaje {t['montaje_s']} s | indice lexico {t['indice_lexico_s']} s "
          f"({t['documentos_indexados']} documentos) | carga del modelo {t['carga_modelo_s']} s | vectores "
          f"{t['vectores_s']} s ({t.get('trozos', '-')} trozos) | total {t['indexado_total_s']} s | primera consulta "
          f"{t['primera_consulta_ms']} ms")
    print(f"\n  {'Categoria':20s} {'n':>3s}  {'aciertos':>8s} {'IC95':>13s}  {'doc@1':>6s}  {'erron.':>6s} "
          f"{'abst.':>5s} {'prohib.':>7s}  {'datos en pasaje':>15s}")
    filas = [(k, b) for k, b in r["categorias"].items() if "aciertos" in b] + [("RESPONDIBLES", r["global"])]
    for k, b in filas:
        it = b.get("items")
        its = f"{it['en_pasaje']}/{it['datos']} ({it['en_pasaje_pct']}%)" if it else ""
        print(f"  {k:20s} {b['n']:3d}  {b['aciertos_pct']:7.1f}% {_fmt_ic(b)}  {b['doc1_pct']:5.1f}%  "
              f"{b['erroneas']:6d} {b['abstenciones']:5d} {b['prohibidos']:7d}  {its:>15s}")
    print(f"\n  {'Trampa':20s} {'n':>3s}  {'abstiene':>8s} {'IC95':>13s}  {'falsas':>6s}  {'con zona gris':>13s}")
    for k, b in [(k, b) for k, b in r["categorias"].items() if "abstiene" in b] + [("TRAMPAS", r["trampas"])]:
        zg = f"{b['con_zona_gris']:4d} ({b['con_zona_gris_pct']:5.1f}%)" if "con_zona_gris" in b else ""
        print(f"  {k:20s} {b['n']:3d}  {b['abstiene_pct']:7.1f}% {_fmt_ic(b)}  {b['falsas']:6d}  {zg:>13s}")
    lt, ls = r["latencia_ms"], r["latencia_sin_primera_ms"]
    print(f"\n  Latencia de ask: p50 {lt['p50']} ms | p95 {lt['p95']} ms | p99 {lt['p99']} ms | max {lt['max']} ms "
          f"({lt['n']} consultas); sin la primera p95 {ls['p95']} ms, p99 {ls['p99']} ms")
    ram = r["ram_pico_mb"]
    print(f"  RAM pico del proceso: tras indexar {ram['tras_indexar']} MB | tras las consultas {ram['tras_consultas']} MB"
          f" | final {ram['final']} MB")
    print(f"  Tokens por consulta {r['tokens_consulta_media']} | capas {r['capas']}")
    zg = r["zona_gris"]
    print(f"  Zona gris (no puntua): {zg['rescate_dato']} de {zg['abstenciones']} abstenciones con documento y dato en "
          f"el top-3 | rescatables {zg['fallos_rescatables']} de {zg['fallos']} fallos | trampas con zona gris "
          f"{zg['trampas_con_zona_gris']}/{zg['trampas']} | {zg['tokens_medios']} tokens de media")
    fd = r["federado"]
    rp, tr, lf = fd["respondibles"], fd["trampas"], fd["latencia_ms"]
    print(f"\n  Federado duro ({', '.join(fd['proyectos'])}):")
    print(f"    Respondibles {rp['n']}: dato {rp['aciertos_pct']}% {_fmt_ic(rp)} | proyecto@1 {fd['proyecto_1_pct']}% | "
          f"mezclas con otro proyecto {rp['mezclas']} | abstenciones {rp['abstenciones']}")
    print(f"    Trampas {tr['n']}: abstencion {tr['abstiene_pct']}% {_fmt_ic(tr)}")
    for k, b in fd["categorias"].items():
        val = f"dato {b['aciertos_pct']}%" if "aciertos" in b else f"abstiene {b['abstiene_pct']}%"
        print(f"    {k:16s} n={b['n']:2d} {val}")
    print(f"    Latencia de ask-todos: p50 {lf['p50']} ms | p95 {lf['p95']} ms | p99 {lf['p99']} ms")
    for a in r.get("avisos") or []:
        print(f"  AVISO: {a}")
    print(f"\n  Fallos ({len(r['fallos'])}):")
    for f in r["fallos"]:
        extra = f" [datos {f['datos']}]" if f["datos"] else ""
        print(f"    - [{f['categoria']}] \"{f['pregunta']}\" -> {f['motivo']}{extra} | {f['respuesta'][:100]}")
    for f in fd["fallos"]:
        print(f"    - [federado/{f['categoria']}] \"{f['pregunta']}\" -> esperado {f['esperado']}, obtenido "
              f"{f['obtenido']} | {f['respuesta'][:100]}")


def _fmt_ic(b: dict) -> str:
    return f"[{b['ic95'][0]:5.1f}-{b['ic95'][1]:5.1f}]"


def imprimir_duro(r: dict) -> None:
    print(f"\n=== {r['nombre']} ===")
    for nombre, c in r["por_corpus"].items():
        rp, tr = c["respondibles"], c["trampas"]
        print(f"  Corpus {nombre}: {c['archivos']} archivos, {c['secciones']} secciones, {c['decisiones']} decisiones, "
              f"{c['memoria_total_tokens']:,} tokens de memoria | respondibles {rp.get('aciertos', 0)}/{rp.get('n', 0)}"
              f" | trampas abstenidas {tr.get('abstiene', 0)}/{tr.get('n', 0)}"
              + (f" | indexado {c['indexado_s']} s" if c.get("indexado_s") is not None else ""))
    print(f"\n  {'Categoria':19s} {'n':>3s}  {'aciertos':>8s} {'IC95':>13s}  {'doc@1':>6s}  {'erron.':>6s} "
          f"{'abst.':>5s} {'prohib.':>7s}")
    filas_tabla = [(c, b) for c, b in r["categorias"].items() if "aciertos" in b] + [("RESPONDIBLES", r["global"])]
    for c, b in filas_tabla:
        print(f"  {c:19s} {b['n']:3d}  {b['aciertos_pct']:7.1f}% {_fmt_ic(b)}  {b['doc1_pct']:5.1f}%  "
              f"{b['erroneas']:6d} {b['abstenciones']:5d} {b['prohibidos']:7d}")
    print(f"\n  {'Trampa':19s} {'n':>3s}  {'abstiene':>8s} {'IC95':>13s}  {'falsas':>6s}  {'con zona gris':>13s}")
    trampas = r.get("trampas") or {}
    for c, b in list(trampas.items()) + [("MISMO TEMA (3 tipos)", r["trampas_mismo_tema"])]:
        if b:
            zg = f"{b['con_zona_gris']:4d} ({b['con_zona_gris_pct']:5.1f}%)" if "con_zona_gris" in b else ""
            print(f"  {c:19s} {b['n']:3d}  {b['abstiene_pct']:7.1f}% {_fmt_ic(b)}  {b['falsas']:6d}  {zg:>13s}")
    pf = trampas.get("presuposicion_falsa") or {}
    if pf.get("con_desmentido"):
        print(f"  Presuposicion falsa (informativo): en {pf['refuta']} de {pf['con_desmentido']} el primer resultado "
              "es la nota o decision que desmiente la premisa")
    ret = r.get("retirada")
    if ret:
        print(f"  Trampas por retirada del documento: abstencion {ret['abstencion_pct']}% {_fmt_ic(ret)} de "
              f"{ret['n']} preguntas")
    lt, tk = r["latencia_ms"], r["tokens"]
    print(f"\n  Latencia de ask: p50 {lt['p50']} ms | p95 {lt['p95']} ms | p99 {lt.get('p99', '-')} ms | max {lt['max']} ms "
          f"({lt['n']} consultas) | RAM pico del proceso {r.get('ram_pico_mb', '-')} MB")
    print(f"  Tokens por consulta {tk['consulta_media']} | ahorro {_pct_o_texto(tk['ahorro_pct'])} frente a leer "
          f"toda la memoria | capas {r['capas']}")
    zg = r.get("zona_gris")
    if zg:
        print(f"\n  Zona gris (informativa, no puntua): cobertura_zona_gris {_pct_o_texto(zg['cobertura_zona_gris'])} "
              f"= {zg['rescate_dato']} de {zg['abstenciones']} abstenciones con el documento y su dato en el top-3 "
              f"(documento sin exigir dato: {zg['rescate_doc']}); rescatables {zg['fallos_rescatables']} de "
              f"{zg['fallos']} fallos")
        print(f"    trampas con zona gris {zg['trampas_con_zona_gris']}/{zg['trampas']} | abstenciones con un valor "
              f"prohibido en la zona gris {zg['abstenciones_con_prohibido']} | coste {zg['tokens_medios']} tokens de "
              f"media (max {zg['tokens_max']}) en {zg['consultas_con_zona_gris']} consultas")
        if "techo_agente_top3_pct" in zg:
            print(f"    top-5 (no se ensena): doc y dato en {zg['rescate_dato_top5']} de {zg['abstenciones']} abstenciones "
                  f"({_pct_o_texto(zg['cobertura_zona_gris_top5'])}) | techo con agente: motor solo "
                  f"{zg['aciertos_motor']}/{zg['respondibles']}, con zona gris top-3 "
                  f"{_pct_o_texto(zg['techo_agente_top3_pct'])}, top-5 {_pct_o_texto(zg['techo_agente_top5_pct'])}")
        if "techo_agente_verifica_pct" in zg:
            print(f"    [VERIFICA] con alternativas: {zg['rescate_verifica']} de {zg['erroneas_con_alternativas']} erroneas "
                  f"con alternativas traen documento y dato | techo top-5 + [VERIFICA] "
                  f"{_pct_o_texto(zg['techo_agente_verifica_pct'])} | respuestas con un prohibido en sus alternativas "
                  f"{zg['verifica_con_prohibido']}")
        for cat, b in zg["por_categoria"].items():
            print(f"    {cat:19s} abstenciones {b['abstenciones']:3d} | doc en top-3 {b['rescate_doc']:3d} | "
                  f"doc y dato {b['rescate_dato']:3d}")
    for a in r.get("avisos") or []:
        print(f"  AVISO: {a}")
    print(f"\n  Fallos ({len(r['fallos'])}), por categoria:")
    for f in r["fallos"]:
        print(f"    - [{f['categoria']}/{f['corpus']}] \"{f['pregunta']}\" -> {f['motivo']} | {f['respuesta'][:100]}")
    if ret and ret["fallos"]:
        print(f"\n  Trampas por retirada que contestaron ({len(ret['fallos'])}):")
        for f in ret["fallos"]:
            print(f"    - [{f.get('categoria', '')}] \"{f['pregunta']}\" (quitado {f['quitado']}) | {f['respuesta'][:100]}")


def resumir_calibracion(filas: list[dict], corpus: list[dict]) -> dict:
    """Parafrasis (aciertos, doc@1, erroneas, abstenciones) y trampas por tipo, mas el detalle por pregunta con la
    nota del primer candidato del reranker (logit y salto) para barrer umbrales sin volver a ejecutar ask."""
    sys.path.insert(0, str(RAIZ))
    import calibracion_dura

    trampas = [f for f in filas if f["tipo"] == "sin_respuesta"]
    detalle = []
    for f in filas:
        top = (f.get("rerank") or [None])[0]
        ok = f["abstencion_ok"] if f["tipo"] == "sin_respuesta" else _acierto(f)
        detalle.append({"corpus": f["corpus"], "categoria": f["categoria"], "pregunta": f["pregunta"], "ok": ok,
                        "respondio": f["respondio"], "doc_1": f.get("doc_1"),
                        "rerank_top": [top[1], top[2]] if top else None, "rerank": f.get("rerank")})
    return {
        "parafrasis": _bloque_duro([f for f in filas if f["categoria"] == "parafrasis"]),
        "trampas": {**{c: _bloque_trampa([f for f in trampas if f["categoria"] == c])
                       for c in calibracion_dura.TRAMPAS}, "total": _bloque_trampa(trampas)},
        "por_corpus": {c["nombre"]: {**c, "parafrasis": _bloque_duro([f for f in filas if f["corpus"] == c["nombre"]
                                                                      and f["tipo"] != "sin_respuesta"]),
                                     "trampas": _bloque_duro([f for f in trampas if f["corpus"] == c["nombre"]])}
                       for c in corpus},
        "zona_gris": resumir_zona_gris(filas),
        "detalle": detalle,
        "fallos": [{**d, "motivo": _motivo_duro(f), "respuesta": f["respuesta"][:140]}
                   for d, f in zip(detalle, filas) if not d["ok"]],
    }


def ejecutar_calibracion_dura(indice: int | None = None) -> dict:
    """Bateria de calibracion ciega (calibracion_dura.py): 2 proyectos inventados, 40 parafrasis y 40 trampas,
    escrita sin mirar el benchmark duro. Con `indice` (0 o 1), devuelve solo las filas e info de ese corpus."""
    sys.path.insert(0, str(RAIZ))
    import calibracion_dura

    mem = cargar_modulo_mem(PLANTILLA_MEM)
    hoy = date.today()
    corpora = calibracion_dura.corpus(hoy)
    seleccion = [corpora[indice]] if indice is not None else corpora
    filas, info = [], []
    for data in seleccion:
        with tempfile.TemporaryDirectory() as td:
            root = (Path(td) / data["nombre"]).resolve()
            preguntas = montar_corpus(root, data, mem)
            idx_info = mem.build_index(root, force=True, vectores=True)
            fs, boot, total = filas_preguntas(root, mem, preguntas)
            for f in fs:
                f["corpus"] = data["nombre"]
            filas += fs
            c_info = {"nombre": data["nombre"], "archivos": len(data["archivos"]),
                      "decisiones": len(data["decisiones"]), "preguntas": len(preguntas),
                      "memoria_total_tokens": total}
            if idx_info.get("conformal"):
                c_info["conformal"] = idx_info["conformal"]
            info.append(c_info)
    if indice is not None:
        return {"filas": filas, "info": info, "fecha": hoy.isoformat(), "ram_pico_mb": ram_pico_mb()}
    r = resumir_calibracion(filas, info)
    r["nombre"] = f"CALIBRACION CIEGA ({len(filas)} preguntas, {len(info)} proyectos inventados, independiente del duro)"
    r["fecha"] = hoy.isoformat()
    r["ram_pico_mb"] = ram_pico_mb()
    return r


def imprimir_calibracion(r: dict) -> None:
    print(f"\n=== {r['nombre']} ===")
    p = r["parafrasis"]
    print(f"  Parafrasis: {p['n']} | aciertos {p['aciertos_pct']}% {_fmt_ic(p)} | doc@1 {p['doc1_pct']}% | "
          f"erroneas {p['erroneas']} | abstenciones {p['abstenciones']} | prohibidos {p['prohibidos']}")
    for c, b in r["trampas"].items():
        print(f"  {c:22s} {b['n']:3d} | abstiene {b['abstiene_pct']}% {_fmt_ic(b)} | falsas {b['falsas']}"
              + (f" | desmentido primero {b['refuta']}/{b['con_desmentido']}" if b.get("con_desmentido") else ""))
    zg = r.get("zona_gris")
    if zg and "techo_agente_top3_pct" in zg:
        print(f"  Zona gris (no puntua): doc y dato en {zg['rescate_dato']} (top-3) / {zg['rescate_dato_top5']} (top-5) de "
              f"{zg['abstenciones']} abstenciones | techo con agente top-3 {_pct_o_texto(zg['techo_agente_top3_pct'])}, "
              f"top-5 {_pct_o_texto(zg['techo_agente_top5_pct'])}"
              + (f", top-5 + [VERIFICA] {_pct_o_texto(zg['techo_agente_verifica_pct'])}"
                 if "techo_agente_verifica_pct" in zg else "")
              + f" | trampas con zona gris {zg['trampas_con_zona_gris']}/{zg['trampas']}")
    print(f"\n  Fallos ({len(r['fallos'])}):")
    for f in r["fallos"]:
        print(f"    - [{f['categoria']}/{f['corpus']}] \"{f['pregunta']}\" -> {f['motivo']} | rerank {f['rerank_top']}")
    print("  (Detalle por pregunta con las notas del reranker: usa --json)")


ENTORNO_MOTOR = ("MEM_NO_SEMANTIC", "MEM_NO_RERANK", "MEM_EMBEDDER", "MEM_RERANKER", "MEM_RER_HIGH", "MEM_RER_MID",
                 "MEM_RER_GAP", "MEM_CONFORMAL")


def _pct_o_texto(v) -> str:
    return "sin medir" if v is None else f"{v}%"


def imprimir_resultado(r: dict) -> None:
    if "error" in r:
        print(f"\n[SKIP] {r['nombre']}: {r['error']}")
        return
    if r.get("solo_historico"):
        t, h = r["tokens"], r["historico"]
        print(f"\n=== {r['nombre']} (sin eval-preguntas.json) ===")
        print(f"  Arranque: {t['arranque_tokens']:,} tokens ({t['arranque_kb']} KB) de {t['memoria_total_tokens']:,} totales")
        pct = f"{h['con_resultados_pct']}%" if h["con_resultados_pct"] is not None else "sin consultas"
        print(f"  Consultas con resultados: {pct} de {h['consultas']} ({h['nota']})")
        if h.get("lineas_descartadas"):
            print(f"  Lineas del log descartadas por formato desconocido: {h['lineas_descartadas']}")
        return
    rp, ab, tk = r["respondibles"], r["abstencion"], r["tokens"]
    print(f"\n=== {r['nombre']} ===")
    print(f"  Respondibles ({rp['n']}): dato final {rp['dato_pct']}% (laxo antiguo {rp['dato_laxo_pct']}%) | "
          f"pasaje {rp['pasaje_pct']}% | documento@1 {rp['documento_1_pct']}% | documento en ask {rp['documento_k_pct']}% "
          f"| MRR {rp['mrr_pct']}%")
    abst = f"{ab['pct']}% de {ab['n']}" if ab["n"] else "sin medir (0 preguntas)"
    print(f"  Respondibles: {rp['aciertos_n']} aciertos | {rp['erroneas_n']} respuestas erroneas | "
          f"{rp['abstenciones_n']} abstenciones")
    print(f"  Abstencion {abst} | respondibles con respuesta {rp['respondidas_pct']}% | "
          f"valores prohibidos colados: {rp['prohibidos_colados']}")
    tt = r.get("trampas_tema")
    if tt:
        print(f"  Trampas del mismo tema (se quita el documento correcto): abstencion {tt['abstencion_pct']}% de {tt['n']}")
        for f in tt["fallos"]:
            print(f"    - trampa \"{f['pregunta']}\" (sin {f['quitado']}) -> {f['respuesta'][:110]}")
    if r.get("latencia_ms"):
        lt = r["latencia_ms"]
        print(f"  Latencia de ask: media {lt['media']} ms | p50 {lt['p50']} ms | max {lt['max']} ms ({lt['n']} consultas)")
    for a in r.get("avisos") or []:
        print(f"  AVISO: {a}")
    for t, b in r["por_tipo"].items():
        print(f"    · {t:15s}: dato {b['dato_pct']}% | documento@1 {b['documento_1_pct']}% ({b['n']})")
    for d, b in r["por_dominio"].items():
        print(f"    · dominio {d:9s}: dato {b['dato_pct']}% | documento@1 {b['documento_1_pct']}% ({b['n']})")
    print(f"  Tokens (estimados): arranque {tk['arranque_tokens']:,} | por consulta {tk['consulta_media_tokens']} "
          f"(ahorro {_pct_o_texto(tk['ahorro_por_consulta_pct'])} frente a {tk['memoria_total_tokens']:,}) | por dato correcto {tk['tokens_por_dato_correcto']}")
    print(f"  Capa que respondio: {r['capas']}")
    zg = r.get("zona_gris")
    if zg and zg["consultas_con_zona_gris"]:
        print(f"  Zona gris (no puntua): {zg['rescate_dato']} de {zg['abstenciones']} abstenciones con documento y dato "
              f"en el top-3 | trampas con zona gris {zg['trampas_con_zona_gris']}/{zg['trampas']} | "
              f"{zg['tokens_medios']} tokens de media")
    for f in r["fallos"]:
        print(f"    - [{f['tipo']}] \"{f['pregunta']}\" -> {f['motivo']} | {f['respuesta'][:110]}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--benchmark", action="store_true",
                    help="Bateria estandar + examen de desarrollo (no secreto) + examen externo si hay CERTEZA_EXAMEN_EXTERNO")
    ap.add_argument("--anti-overfit", action="store_true", help="Bateria generica de 6 dominios")
    ap.add_argument("--duro", action="store_true",
                    help="Benchmark duro v2: 5 proyectos inventados con la dificultad real, desglose por categoria")
    ap.add_argument("--muestra", type=int, default=0,
                    help="Con --duro: solo N preguntas estratificadas por categoria (rapido, menos preciso)")
    ap.add_argument("--duro-rapido", action="store_true", help="Atajo de --duro --muestra 80")
    ap.add_argument("--calibracion-dura", action="store_true",
                    help="Bateria ciega para recalibrar umbrales: 40 parafrasis y 40 trampas en 2 proyectos inventados")
    ap.add_argument("--estres-escala", action="store_true",
                    help="Estres de escala real: 260 decisiones, notas de 65-85 KB, temporal, agregacion y federado duro")
    ap.add_argument("--federado", action="store_true",
                    help="ask-todos entre 5 proyectos sinteticos de tamano muy distinto (ranking justo)")
    ap.add_argument("--proyecto", default="")
    ap.add_argument("--preguntas", default="")
    ap.add_argument("--todos", action="store_true")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--alts", default="", help="JSON {pregunta: [reformulaciones]} que se pasan a ask --alt")
    ap.add_argument("--calibracion-conformal", action="store_true",
                    help="Activa la calibracion conformal sintetica por proyecto al indexar y consultar")
    args = ap.parse_args()
    if args.calibracion_conformal:
        os.environ["MEM_CONFORMAL"] = "1"
    if args.duro_rapido:
        args.duro, args.muestra = True, args.muestra or 80
    if args.alts:
        ALTS.update(json.loads(Path(args.alts).read_text(encoding="utf-8-sig")))
    prioridad_baja()
    candado = tomar_candado_evaluar()
    if candado is None:
        print(f"ERROR: ya hay otro evaluar.py en marcha (candado {ruta_candado_evaluar()}). Espera a que acabe: "
              "dos evaluaciones a la vez saturan la RAM y la CPU y falsean las cifras.", file=sys.stderr)
        sys.exit(3)
    try:
        _ejecutar(args)
    finally:
        candado.release()


def _medir(bateria):
    """Ejecuta una bateria y suelta su memoria (corpus temporales, indices) antes de la siguiente."""
    import gc

    try:
        return bateria()
    finally:
        gc.collect()


def ruta_candado_evaluar() -> Path:
    return Path(os.environ.get("CERTEZA_EVALUAR_LOCK") or Path(tempfile.gettempdir()) / "certeza-evaluar.lock")


def tomar_candado_evaluar():
    """Candado exclusivo del sistema operativo: solo un evaluar.py a la vez en el PC. Se libera solo si el
    proceso muere. Devuelve el candado tomado o None si otro evaluar.py lo tiene."""
    candado = cargar_modulo_mem(PLANTILLA_MEM).FileLock(ruta_candado_evaluar(), timeout=0)
    return candado if candado.acquire() else None


def _ejecutar(args) -> None:
    if not (args.benchmark or args.anti_overfit or args.federado or args.duro or args.calibracion_dura
            or args.estres_escala or args.proyecto or args.todos):
        args.benchmark = True
    salida: dict = {}
    entorno = {k: os.environ[k] for k in ENTORNO_MOTOR if os.environ.get(k)}
    if entorno:
        salida["entorno"] = entorno
        if not args.json:
            print("AVISO: estas variables cambian el motor medido: "
                  + ", ".join(f"{k}={v}" for k, v in sorted(entorno.items())))
    if args.benchmark:
        salida["benchmark"] = _medir(ejecutar_benchmark_estandar)
        salida["desarrollo"] = _medir(ejecutar_examen_desarrollo)
        salida["notas_largas"] = _medir(ejecutar_notas_largas)
        salida["externo"] = _medir(ejecutar_examen_externo)
    if args.anti_overfit:
        salida["anti_overfit"] = _medir(ejecutar_anti_overfit)
        if "benchmark" in salida:
            salida["sobreajuste"] = diagnostico_sobreajuste(salida["benchmark"], salida["anti_overfit"])
    if args.federado:
        salida["federado"] = _medir(ejecutar_benchmark_federado)
    if args.duro:
        salida["duro"] = _medir(lambda: ejecutar_duro(args.muestra))
    if args.calibracion_dura:
        salida["calibracion_dura"] = _medir(ejecutar_calibracion_dura)
    if args.estres_escala:
        salida["estres_escala"] = _medir(ejecutar_estres_escala)
    if args.proyecto:
        salida["proyectos"] = [evaluar_proyecto_real(Path(args.proyecto), Path(args.preguntas) if args.preguntas else None)]
    elif args.todos:
        sys.path.insert(0, str(RAIZ))
        import registro

        salida["proyectos"] = [_evaluar_sin_cortar(Path(p["ruta"])) for p in registro.cargar_proyectos()]
    if args.json:
        print(json.dumps(salida, ensure_ascii=False, indent=2))
        return
    imprimir_salida(salida)


def imprimir_salida(salida: dict) -> None:
    """Informe legible de un resultado (tambien de un JSON guardado con --json)."""
    for k in ("benchmark", "desarrollo", "notas_largas", "externo", "anti_overfit"):
        if salida.get(k):
            imprimir_resultado(salida[k])
        elif k == "externo" and "benchmark" in salida:
            print("\n=== EXAMEN EXTERNO: no hay examen independiente ===\n"
                  "  Las baterias de arriba estan a la vista de quien ajusta el motor. Para medir generalizacion,\n"
                  "  define CERTEZA_EXAMEN_EXTERNO=<ruta a un JSON fuera del repo> (formato en: python evaluar.py --help).")
    if "sobreajuste" in salida:
        s = salida["sobreajuste"]
        print(f"\n>>> SOBREAJUSTE: brecha {s['brecha_pts']:+.1f} pts, IC95 {s['ic95_brecha'][0]:+.1f} a "
              f"{s['ic95_brecha'][1]:+.1f} (dato final {s['estandar_dato_pct']}% estandar con {s['n_estandar']} "
              f"preguntas vs {s['generica_dato_pct']}% generica con {s['n_generica']}) -> {s['veredicto']}")
    if "federado" in salida:
        imprimir_federado(salida["federado"])
    if "duro" in salida:
        imprimir_duro(salida["duro"])
    if "calibracion_dura" in salida:
        imprimir_calibracion(salida["calibracion_dura"])
    if "estres_escala" in salida:
        imprimir_estres(salida["estres_escala"])
    for r in salida.get("proyectos", []):
        imprimir_resultado(r)


if __name__ == "__main__":
    main()
