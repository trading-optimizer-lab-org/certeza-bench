"""Vista global federada de solo lectura sobre todos los proyectos registrados en certeza.

Sirve de base para el Meta-Harness (Hermes, Claude, Codex, Antigravity):
- `generar_pulso`: resume en < 4 KB el estado vivo de todos los proyectos desde sus `estado.md`
  y estado de sincronizacion en la nube, sin duplicar informacion.
- `buscar_en_todos`: lanza `ask` en paralelo sobre los proyectos registrados manteniendo su
  aislamiento individual y devolviendo solo resultados utiles (sin abstenciones).
"""
from __future__ import annotations

import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

import registro

RAIZ = Path(__file__).resolve().parent
# ask-todos ejecuta siempre el motor del maestro contra cada proyecto (--root), nunca el memoria/mem.py del
# proyecto: esa copia no esta verificada y lanzarla seria ejecutar codigo arbitrario de una carpeta registrada.
MOTOR_MAESTRO = RAIZ / "plantilla" / "mem.py"
_MOTOR_MAESTRO_ORIG = MOTOR_MAESTRO
_SUBPROCESS_RUN_ORIG = None


def _get_subprocess():
    """Carga diferida de subprocess: `pulso` nunca lo usa (~15 ms menos de arranque en Windows),
    pero sigue siendo 100 % compatible con monkeypatch sobre `federacion.subprocess`."""
    global _SUBPROCESS_RUN_ORIG
    mod = globals().get("subprocess")
    if mod is None:
        import subprocess as _sp

        globals()["subprocess"] = _sp
        _SUBPROCESS_RUN_ORIG = _sp.run
        return _sp
    if _SUBPROCESS_RUN_ORIG is None:
        _SUBPROCESS_RUN_ORIG = mod.run
    return mod


def __getattr__(name: str):
    if name == "subprocess":
        return _get_subprocess()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
FECHA_RE = re.compile(r"\b(20\d{2}-\d{2}-\d{2})\b")
SECCION_RESUMEN = (
    "en curso", "estado actual", "objetivo", "en que punto esta", "en qué punto está", "resumen", "estado",
)
SECCION_SIGUIENTE = ("siguiente", "lo siguiente", "pendiente", "pendiente del usuario", "proximos pasos")
PLACEHOLDERS = ("nada en curso", "sin cambios", "ninguno", "pendiente de definir", "por definir")
# Frases de la plantilla de `certeza montar` (ya plegadas: sin tildes y en minusculas).
ESTADO_PLANTILLA = (
    "inicializado con", "aun no hay estado de trabajo", "definir objetivo y primeras tareas",
)
ESTADO_META = ("maximo ", "se reescribe", "ultima revision", "actualizado", "tope ")
RESUMEN_RE = re.compile(r"^(?:[-*]\s*)?(?:\*\*)?resumen(?:\*\*)?\s*:\s*(?:\*\*)?\s*(.*)$", re.IGNORECASE)
PRIORIDAD_USO = {"vivo": 2, "solo-notas": 1, "sin-uso": 0}
TIER_CAPA = {"hibrida": 3, "lexica": 2, "semantica": 1}
STOPWORDS_ES = frozenset(
    "a al algo algun alguna algunas alguno algunos ante antes aqui asi aun bajo bien cada como con contra cual "
    "cuales cuando cuanto cuanta cuantas cuantos de del desde donde dos e el ella ellas ello ellos en entre era "
    "es esa esas ese eso esos esta estan estas este esto estos fue ha han hay hasta la las le les lo los mas me "
    "mi mis muy nada ni no nos o otra otras otro otros para pero poco por porque que quien quienes se segun ser "
    "si sido sin sobre son su sus tambien te tiene tienen todo todos tu tus un una unas uno unos "
    "y ya yo".split()
)


def _leer_texto_seguro(path: Path) -> str:
    try:
        raw = path.read_bytes()
    except OSError:
        return ""
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16", errors="replace")
    for enc in ("utf-8-sig", "cp1252", "utf-16"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _limpiar_linea(texto: str, max_chars: int = 130) -> str:
    t = re.sub(r"\s+", " ", texto).strip()
    t = re.sub(r"^(?:[-*•]|\d+[.)])\s+", "", t).strip()  # vinetas y listas, nunca versiones como 0.16.615
    t = re.sub(r"\*\*(.+?)\*\*", r"\1", t)
    if len(t) <= max_chars:
        return t
    corte = t[:max_chars].rsplit(" ", 1)[0]
    return (corte if len(corte) >= max_chars // 2 else t[:max_chars]).rstrip(".,;:") + "..."


def _extraer_secciones_estado(texto: str) -> tuple[str, str, str]:
    """Devuelve (fecha_texto, resumen_1_linea, siguiente_1_linea) desde estado.md."""
    fecha = ""
    explicito = ""
    secciones: dict[str, list[str]] = {}
    actual = ""
    for linea in texto.splitlines():
        s = linea.strip()
        if not s:
            continue
        if not explicito:
            m_res = RESUMEN_RE.match(s)
            if m_res and m_res.group(1).strip(" *"):
                explicito = _limpiar_linea(m_res.group(1), 200)
        if not fecha:
            m = FECHA_RE.search(s)
            if m and ("revisión" in s.lower() or "revision" in s.lower() or "actualizado" in s.lower() or s.startswith("##")):
                fecha = m.group(1)
        if s.startswith("## "):
            actual = s[3:].strip().lower()
            actual = re.sub(r"\s*\([^)]*\)\s*", "", actual).strip()
            secciones.setdefault(actual, [])
            continue
        if s.startswith("# "):
            continue
        if actual and not s.lower().startswith("máximo ") and not s.lower().startswith("maximo "):
            secciones.setdefault(actual, []).append(s)

    def _primera_de(lineas: list[str]) -> str:
        for i, ln in enumerate(lineas):
            limpia = _limpiar_linea(ln)
            if not limpia or any(p in limpia.lower() for p in PLACEHOLDERS):
                continue
            if limpia.endswith(":"):
                # Encabezado de lista ("Tres repositorios, todos privados:"): se une con su primer punto real.
                hijo = next((_limpiar_linea(x, 10_000) for x in lineas[i + 1:] if _limpiar_linea(x)), "")
                if not hijo:
                    continue
                return _limpiar_linea(f"{_limpiar_linea(ln, 10_000)} {hijo}")
            return limpia
        return ""

    def _primera_util(claves: tuple[str, ...]) -> str:
        for clave in claves:
            for sec_nombre, lineas in secciones.items():
                if sec_nombre == clave or sec_nombre.startswith(clave):
                    limpia = _primera_de(lineas)
                    if limpia:
                        return limpia
        return ""

    # Prioridad 1: linea explicita `Resumen:` o seccion `## Resumen` (el proyecto decide que se muestra).
    resumen = explicito or _primera_util(("resumen",)) or _primera_util(SECCION_RESUMEN)
    siguiente = _primera_util(SECCION_SIGUIENTE)
    if not resumen:
        for lineas in secciones.values():
            resumen = _primera_de(lineas)
            if resumen:
                break
    return fecha, resumen, siguiente


def _tiene_resumen_explicito(texto: str) -> bool:
    return any((m := RESUMEN_RE.match(ln.strip())) and m.group(1).strip(" *") for ln in texto.splitlines())


def _leer_cfg(root: Path) -> dict:
    ruta = root / "memoria" / ".mem-config.json"
    if not ruta.is_file():
        return {}
    raw = _leer_texto_seguro(ruta)
    if not raw.strip():
        return {}
    try:
        cfg = json.loads(raw)
    except json.JSONDecodeError:
        return {"_corrupto": True}
    return cfg if isinstance(cfg, dict) else {"_corrupto": True}


def _estado_nube_local(root: Path, _cfg: dict | None = None) -> str:
    cfg = _leer_cfg(root) if _cfg is None else _cfg
    if cfg.get("nube") is False:  # el proyecto ha apagado la nube a proposito
        return "local"
    st_path = root / "memoria" / ".mem" / "nube-sync.json"
    if not st_path.is_file():
        return "sin_sync"
    try:
        st = json.loads(st_path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return "danado"
    if st.get("conflicto") or (root / "memoria" / ".mem" / "conflictos").exists():
        conf = root / "memoria" / ".mem" / "conflictos"
        if conf.is_dir() and any(conf.iterdir()):
            return "conflicto"
    ult = st.get("ultimo_error") or {}
    if ult.get("accion") in ("retenido_secretos", "boveda_no_privada", "archivo_bloqueado", "carpeta_ilegible", "archivo_grande"):
        return f"retenido:{ult.get('accion')}"
    # Mismo marcador que escribe mem.py (mark_cloud_pending): un archivo, no un campo de nube-sync.json.
    # ".tomado" es una subida en curso que aun no ha terminado: sigue pendiente.
    mem = root / "memoria" / ".mem"
    if (mem / "nube-pendiente").exists() or (mem / "nube-pendiente.tomado").exists():
        return "pendiente"
    return "al_dia"


_PLEGAR_TABLA = str.maketrans(
    "áàäâãåéèëêíìïîóòöôõúùüûñçÁÀÄÂÃÅÉÈËÊÍÌÏÎÓÒÖÔÕÚÙÜÛÑÇ",
    "aaaaaaeeeeiiiiooooouuuuncaaaaaaeeeeiiiiooooouuuunc",
)


def _plegar(texto: str) -> str:
    if not texto:
        return ""
    if texto.isascii():
        return texto.lower()
    t = texto.translate(_PLEGAR_TABLA).lower()
    if t.isascii():
        return t
    import unicodedata

    nfd = unicodedata.normalize("NFD", t)
    return "".join(c for c in nfd if unicodedata.category(c) != "Mn")


def _estado_tiene_contenido(texto: str) -> bool:
    """True si un estado*.md dice algo propio (no solo la plantilla de `certeza montar` ni placeholders)."""
    for linea in texto.splitlines():
        s = linea.strip()
        if not s or s.startswith("#"):
            continue
        limpia = _plegar(_limpiar_linea(s, 10_000)).strip(" .,:;-*`")
        if not limpia or limpia.startswith(ESTADO_META):
            continue
        if any(p in limpia for p in ESTADO_PLANTILLA) or any(p in limpia for p in PLACEHOLDERS):
            continue
        return True
    return False


def _extra_dirs(root: Path, _cfg: dict | None = None) -> list[Path]:
    if _cfg is not None:
        cfg = _cfg if not _cfg.get("_corrupto") else {}
    else:
        try:
            cfg = json.loads(_leer_texto_seguro(root / "memoria" / ".mem-config.json") or "{}")
        except json.JSONDecodeError:
            return []
    raw = cfg.get("extra_dirs") if isinstance(cfg, dict) else None
    if not isinstance(raw, list) or not raw:
        return []
    root_r = root.resolve()
    dirs = []
    for d in raw:
        if not isinstance(d, str) or not d.strip():
            continue
        p = (root_r / d).resolve()
        if p != root_r and root_r in p.parents and p.is_dir():
            dirs.append(p)
    return dirs


def _mtime(p: Path) -> float:
    try:
        return p.stat().st_mtime
    except OSError:
        return 0.0


def _scandir_md(carpeta: Path, excluir_ocultos: bool = False, excluir_nombre: str = "") -> tuple[int, float]:
    """Recorre `carpeta` con os.scandir (0 stat() extra en Windows) y devuelve (n_md, max_mtime)."""
    n = 0
    max_mt = 0.0
    pila = [str(carpeta)]
    while pila:
        actual = pila.pop()
        try:
            with os.scandir(actual) as it:
                for e in it:
                    nom = e.name
                    if excluir_ocultos and nom.startswith("."):
                        continue
                    try:
                        if e.is_dir(follow_symlinks=False):
                            pila.append(e.path)
                        elif nom.endswith(".md") and nom != excluir_nombre and e.is_file(follow_symlinks=False):
                            n += 1
                            mt = e.stat(follow_symlinks=False).st_mtime
                            if mt > max_mt:
                                max_mt = mt
                    except OSError:
                        pass
        except OSError:
            pass
    return n, max_mt


def actividad_proyecto(carpeta: Path, _cfg: dict | None = None, _cache_estados: dict | None = None) -> dict:
    """Uso real de la memoria de un proyecto. La comparten `pulso` y `doctor` para que coincidan.

    Devuelve decisiones, lecciones, notas, estado_real, uso (vivo / solo-notas / sin-uso),
    mtime_real (0.0 si no hay uso) y estados_reales (estado*.md con contenido propio).
    """
    root = Path(carpeta)
    mem = root / "memoria"
    act = {"decisiones": 0, "notas": 0, "lecciones": 0, "estado_real": False, "uso": "sin-uso",
           "mtime_real": 0.0, "estados_reales": []}
    if not mem.is_dir():
        return act
    dec_p, lec_p = mem / "decisiones.jsonl", mem / "lecciones.md"
    try:
        dec_raw = dec_p.read_bytes()
        act["decisiones"] = sum(1 for l in dec_raw.splitlines() if l.strip()) if dec_raw else 0
    except OSError:
        act["decisiones"] = 0
    try:
        lec_raw = lec_p.read_bytes()
        if lec_raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
            act["lecciones"] = sum(1 for l in lec_raw.decode("utf-16", errors="replace").splitlines()
                                   if l.lstrip().startswith("- "))
        else:
            act["lecciones"] = sum(1 for l in lec_raw.splitlines() if l.lstrip().startswith(b"- ")) if lec_raw else 0
    except OSError:
        act["lecciones"] = 0
    notas_dir = mem / "notas"
    n_notas, max_mt_notas = _scandir_md(notas_dir, excluir_nombre="MEMORY.md") if notas_dir.is_dir() else (0, 0.0)
    for d in _extra_dirs(root, _cfg=_cfg):
        nn, mt = _scandir_md(d, excluir_ocultos=True)
        n_notas += nn
        if mt > max_mt_notas:
            max_mt_notas = mt
    act["notas"] = n_notas
    estados_ent: list[tuple[str, Path, float]] = []
    try:
        with os.scandir(mem) as it:
            for e in it:
                if e.name.startswith("estado") and e.name.endswith(".md") and e.is_file():
                    try:
                        mt = e.stat().st_mtime
                    except OSError:
                        mt = 0.0
                    estados_ent.append((e.name, Path(e.path), mt))
    except OSError:
        pass
    estados_ent.sort(key=lambda t: (t[0] != "estado.md", t[0]))
    reales_mt = 0.0
    reales_nom: list[str] = []
    for nom, p, mt in estados_ent:
        txt = _leer_texto_seguro(p)
        if _cache_estados is not None:
            _cache_estados[nom] = (txt, mt)
        if _estado_tiene_contenido(txt):
            reales_nom.append(nom)
            if mt > reales_mt:
                reales_mt = mt
    act["estados_reales"] = reales_nom
    act["estado_real"] = bool(reales_nom)
    if act["estado_real"] or act["decisiones"] > 0 or act["lecciones"] > 0:
        act["uso"] = "vivo"
    elif act["notas"] > 0:
        act["uso"] = "solo-notas"
    if act["uso"] != "sin-uso":
        mt_real = max(reales_mt, max_mt_notas)
        if act["decisiones"]:
            mt_real = max(mt_real, _mtime(dec_p))
        if act["lecciones"]:
            mt_real = max(mt_real, _mtime(lec_p))
        act["mtime_real"] = mt_real
    return act


def resumen_actividad(act: dict) -> dict:
    return {k: act[k] for k in ("decisiones", "notas", "lecciones", "estado_real")}


def extraer_pulso_proyecto(entry: dict) -> dict:
    ruta_s = entry.get("ruta", "")
    root = Path(ruta_s)
    existe = bool(ruta_s) and os.path.isdir(ruta_s)
    nombre = entry.get("nombre") or root.name or "(sin nombre)"
    item = {
        "nombre": nombre,
        "ruta": str(root),
        "tipo": entry.get("tipo", "general"),
        "remote_id": entry.get("remote_id", ""),
        "existe": existe,
        "actualizado": "",
        "mtime": 0.0,
        "mtime_real": 0.0,
        "uso": "sin-uso",
        "actividad": {"decisiones": 0, "notas": 0, "lecciones": 0, "estado_real": False},
        "resumen": "",
        "siguiente": "",
        "nube": "sin_sync",
    }
    if not existe:
        item["resumen"] = "carpeta no encontrada"
        return item

    cfg = _leer_cfg(root)
    cache_estados: dict[str, tuple[str, float]] = {}
    act = actividad_proyecto(root, _cfg=cfg, _cache_estados=cache_estados)
    item["uso"] = act["uso"]
    item["actividad"] = resumen_actividad(act)
    item["mtime_real"] = act["mtime_real"]
    # Si estado.md sigue siendo la plantilla pero hay otro estado*.md con contenido (p. ej. estado-pc.md), se usa ese.
    nombre_estado = "estado.md" if "estado.md" in act["estados_reales"] or not act["estados_reales"] else act["estados_reales"][0]
    if nombre_estado in cache_estados:
        texto, mtime = cache_estados[nombre_estado]
        item["mtime"] = mtime
        # Privacidad fail-closed: si .mem-config.json esta corrupto, no filtramos el estado en el pulso.
        privado = cfg.get("pulso_privado") is True or bool(cfg.get("_corrupto"))
        fecha_md, resumen, siguiente = resumen_estado(texto, privado, item["actividad"])
        item["actualizado"] = fecha_md or (
            datetime.fromtimestamp(mtime, tz=timezone.utc).strftime("%Y-%m-%d") if mtime else ""
        )
        item["resumen"] = resumen
        item["siguiente"] = siguiente
    item["nube"] = _estado_nube_local(root, _cfg=cfg)
    return item


def resumen_estado(texto: str, privado: bool, actividad: dict) -> tuple[str, str, str]:
    """(fecha, resumen, siguiente) de un estado.md respetando `pulso_privado`. Pura: la usa tambien el MCP."""
    fecha_md, resumen, siguiente = _extraer_secciones_estado(texto)
    if privado:
        # `## Siguiente` es texto crudo (clientes, importes): en un proyecto privado nunca sale al pulso.
        siguiente = ""
    if privado and not _tiene_resumen_explicito(texto):
        # Proyecto privado sin `Resumen:`: nunca se copia texto de estado.md al pulso (va por WhatsApp).
        resumen = (f"Proyecto privado ({actividad.get('decisiones', 0)} dec, {actividad.get('notas', 0)} notas; "
                   "añade 'Resumen:' en estado.md para mostrar estado)")
    return fecha_md, resumen, siguiente


def _map_hilos(fn, items: list, max_workers: int = 4) -> list:
    """Ejecuta fn(x) en un pool ligero de threading (sin coste de import concurrent.futures)."""
    n = len(items)
    if n <= 1 or max_workers <= 1:
        return [fn(x) for x in items]
    import threading

    nw = min(max_workers, n)
    out = [None] * n
    errores: list[tuple[int, BaseException]] = []
    idx = [0]
    lock = threading.Lock()

    def worker():
        while True:
            with lock:
                i = idx[0]
                if i >= n:
                    return
                idx[0] = i + 1
            try:
                out[i] = fn(items[i])
            except BaseException as exc:
                errores.append((i, exc))

    hilos = [threading.Thread(target=worker, daemon=True) for _ in range(nw)]
    for h in hilos:
        h.start()
    for h in hilos:
        h.join()
    if errores:
        raise errores[0][1]
    return out


def generar_pulso(solo_activos_dias: int = 0, limite: int = 0, proyectos: list[dict] | None = None) -> list[dict]:
    lista = registro.cargar_proyectos() if proyectos is None else list(proyectos)
    items = _map_hilos(extraer_pulso_proyecto, lista, max_workers=6) if len(lista) >= 6 else [
        extraer_pulso_proyecto(e) for e in lista
    ]
    if solo_activos_dias > 0:
        ahora = datetime.now(timezone.utc).timestamp()
        corte = ahora - (solo_activos_dias * 86400)
        items = [x for x in items if x["existe"] and x["uso"] != "sin-uso" and x["mtime_real"] >= corte]
    items.sort(
        key=lambda x: (
            x["existe"],
            PRIORIDAD_USO.get(x["uso"], 0),
            x["mtime_real"] or x["mtime"],
            x["nombre"].lower(),
        ),
        reverse=True,
    )
    if limite > 0:
        items = items[:limite]
    return items


def formatear_pulso(items: list[dict], max_bytes: int = 4000) -> str:
    hoy = datetime.now().strftime("%Y-%m-%d %H:%M")
    lineas = [f"# Pulso global de proyectos ({len(items)}) — {hoy}", ""]
    if not items:
        lineas.append("- Sin proyectos registrados en certeza.")
        return "\n".join(lineas) + "\n"

    # Los proyectos con carpeta pero sin uso real se colapsan en una linea; si no hay otros, se detallan todos.
    detalle = [it for it in items if not it.get("existe", True) or it.get("uso", "vivo") != "sin-uso"]
    sin_uso = [it for it in items if it.get("existe", True) and it.get("uso") == "sin-uso"]
    if not detalle:
        detalle, sin_uso = list(items), []
    cola = [f"- *Sin uso aun ({len(sin_uso)})*: {', '.join(x['nombre'] for x in sin_uso)}."] if sin_uso else []

    for i, it in enumerate(detalle):
        nube_tag = "" if it["nube"] == "al_dia" else f" [{it['nube']}]"
        fecha_tag = f" ({it['actualizado']})" if it["actualizado"] else ""
        res = it["resumen"] or "sin resumen en estado.md"
        sig = f" | Siguiente: {it['siguiente']}" if it["siguiente"] else ""
        linea = f"- **{it['nombre']}**{fecha_tag}{nube_tag}: {res}{sig}"
        candidato = "\n".join(lineas + [linea] + cola) + "\n"
        if len(candidato.encode("utf-8")) > max_bytes and len(lineas) > 2:
            lineas.append(f"- ... y {len(detalle) - i} proyecto(s) mas (usa `certeza pulso --json` para ver todos).")
            break
        lineas.append(linea)
    return "\n".join(lineas + cola) + "\n"


def _preguntar_un_proyecto(entry: dict, query: str, semantico: bool = False, timeout_s: float = 15.0,
                           alts: list[str] | None = None) -> dict | None:
    return _consultar_proyecto(entry, query, semantico, timeout_s, alts)[0]


def _consultar_proyecto(entry: dict, query: str, semantico: bool = False, timeout_s: float = 15.0,
                        alts: list[str] | None = None) -> tuple[dict | None, str | None]:
    """(resultado, fallo). Abstencion real: (None, None). Si el proyecto no se pudo consultar, `fallo`
    dice por que, para no confundir "no lo sabe" con "no contesto"."""
    root = Path(entry.get("ruta", ""))
    if not root.is_dir():
        return None, "carpeta no encontrada"
    if not (root / "memoria").is_dir():
        return None, "falta memoria/"
    m = registro.cargar_motor()
    sp_mod = globals().get("subprocess")
    sin_parche = (sp_mod is None or sp_mod.run is _SUBPROCESS_RUN_ORIG) and MOTOR_MAESTRO == _MOTOR_MAESTRO_ORIG
    es_air_gapped = m.politica_modo_proyecto(root)[0] == "air-gapped"
    # Camino rapido en proceso: solo proyectos NO air-gapped en modo lexico con index.sqlite existente.
    # Los proyectos air-gapped corren siempre en subproceso aislado con CERTEZA_PRIVACIDAD=air-gapped.
    if sin_parche and not semantico and not es_air_gapped and (root / "memoria" / ".mem" / "index.sqlite").is_file():
        try:
            data = m.ask_solo_lectura_en_proceso(root, query, alts=alts)
            hit = hit_desde_ask(data, query)
            if hit:
                hit.update(proyecto=entry.get("nombre") or root.name, ruta=str(root))
            return hit, None
        except Exception:
            pass  # Si el indice necesita migracion o reconstruccion, cae al subproceso seguro.
    sp = _get_subprocess()
    # Privacidad (motor/politica.py): un proyecto air-gapped consulta con la guarda de red puesta en su proceso.
    env = m.politica_entorno_hijo(dict(os.environ), root)
    env["MEM_NO_AUTO_SYNC"] = "1"
    env["MEM_SOLO_LECTURA"] = "1"
    env["MEM_NO_LOG"] = "1"
    if not semantico:
        env["MEM_NO_SEMANTIC"] = "1"
    else:
        env.pop("MEM_NO_SEMANTIC", None)
    if sin_parche:
        # Carga plantilla/mem.py via import para aprovechar plantilla/__pycache__/mem.*.pyc (~200 ms menos).
        cmd = [
            sys.executable, "-c",
            f"import sys; sys.path.insert(0, {str(MOTOR_MAESTRO.parent)!r}); import mem; mem.main()",
            "--root", str(root), "ask", query, "--json",
        ]
    else:
        cmd = [sys.executable, str(MOTOR_MAESTRO), "--root", str(root), "ask", query, "--json"]
    try:
        r = sp.run(
            cmd + [x for a in alts or [] for x in ("--alt", a)],
            cwd=str(root), capture_output=True, text=True, encoding="utf-8", errors="replace",
            env=env, timeout=timeout_s,
        )
    except sp.TimeoutExpired:
        return None, f"sin respuesta en {timeout_s:g} s"
    except (OSError, sp.SubprocessError) as exc:
        return None, f"no se pudo lanzar mem.py ({type(exc).__name__})"
    if r.returncode != 0:
        # Solo el codigo: el stderr puede llevar texto privado del proyecto (pulso_privado) y acabaria en el informe.
        return None, f"mem.py fallo con codigo {r.returncode}"
    if not r.stdout.strip():
        return None, "respuesta vacia"
    try:
        data = json.loads(r.stdout)
    except json.JSONDecodeError:
        return None, "respuesta JSON ilegible"
    if not isinstance(data, dict):
        return None, "respuesta JSON ilegible"
    hit = hit_desde_ask(data, query)
    if hit:
        hit.update(proyecto=entry.get("nombre") or root.name, ruta=str(root))
    return hit, None


def hit_desde_ask(data: dict, query: str) -> dict | None:
    """Convierte la salida de `ask` de un proyecto en un acierto federado, o None si no sirve (abstencion o
    coincidencia parcial que suele ser ruido entre proyectos). Pura: la usa tambien el MCP."""
    meta = data.get("meta") or {}
    if meta.get("abstencion"):
        return None
    top = data.get("top") or ((data.get("resultados") or [None])[0])
    respuesta = (data.get("pasaje") or data.get("texto") or "").strip()
    if not isinstance(top, dict) or not respuesta:
        return None
    titulo, seccion = top.get("title", ""), top.get("section", "") or data.get("seccion", "")
    if meta.get("capa") == "lexica-parcial":
        # Entre proyectos una coincidencia parcial suele ser ruido: solo se rescata si le falta
        # como mucho una palabra de contenido de la consulta (y entonces queda en el ultimo tier).
        q = tokens_contenido(query)
        faltan = q - tokens_contenido(" ".join((titulo, seccion, respuesta)))
        if len(q) < 3 or len(faltan) > 1:
            return None
    return {
        "id": top.get("id", ""),
        "titulo": top.get("title", ""),
        "seccion": top.get("section", "") or data.get("seccion", ""),
        "archivo": top.get("file", ""),
        "respuesta": respuesta,
        "capa": meta.get("capa", ""),
        "score": float(top.get("score", 0.0) or 0.0),
        "origen": top.get("origen", ""),
        "stale": bool(top.get("stale")),
        "cita_anulada": bool(top.get("cita_anulada")),
    }


def _raiz(token: str) -> str:
    # Quita -s y luego -e: singular y plural acaban igual (proveedor/proveedores, clase/clases).
    if len(token) > 3 and token.endswith("s"):
        token = token[:-1]
    if len(token) > 3 and token.endswith("e"):
        token = token[:-1]
    return token


def tokens_contenido(texto: str) -> set[str]:
    """Tokens de contenido sin tildes, sin stopwords y con un plural simple recortado."""
    return {_raiz(t) for t in re.findall(r"[a-z0-9]+", _plegar(texto))
            if t not in STOPWORDS_ES and (len(t) > 1 or t.isdigit())}


def _clave_ranking_federado(hit: dict, query_tokens: set[str]) -> tuple:
    """Clave comparable entre proyectos de tamano muy distinto (mayor es mejor).

    1) limpieza (sin cita anulada), 2) tier de capa, 3) relevancia: el score del cross-encoder si es
    comparable; si no (BM25 depende del tamano del corpus) manda la cobertura de la consulta.
    """
    capa = hit.get("capa", "")
    limpio = 0 if hit.get("cita_anulada") else 1
    tier = TIER_CAPA.get(capa, 0)
    cuerpo = tokens_contenido(" ".join((hit.get("titulo", ""), hit.get("seccion", ""), hit.get("respuesta", ""))))
    cabecera = tokens_contenido(" ".join((hit.get("titulo", ""), hit.get("seccion", ""))))
    n = len(query_tokens)
    cobertura = len(query_tokens & cuerpo) / n if n else 0.0
    cobertura_cab = len(query_tokens & cabecera) / n if n else 0.0
    hit["cobertura"] = round(cobertura, 3)
    no_stale = 0 if hit.get("stale") else 1
    score = float(hit.get("score", 0.0) or 0.0)
    if capa in ("hibrida", "semantica") and hit.get("origen") == "semantica":
        # El segundo campo separa los dos criterios para no comparar scores de escalas distintas.
        return (limpio, tier, 1, no_stale, score, cobertura, cobertura_cab)
    return (limpio, tier, 0, cobertura, cobertura_cab, no_stale, score, len(hit.get("respuesta", "")))


def buscar_en_todos(
    query: str,
    limite: int = 8,
    proyecto_filtro: str = "",
    semantico: bool = False,
    timeout_s: float = 15.0,
    proyectos: list[dict] | None = None,
    alts: list[str] | None = None,
    cobertura: dict | None = None,
) -> list[dict]:
    """Si se pasa `cobertura` (dict), se rellena con {"consultados", "fallidos": [{proyecto, ruta, motivo}]}
    para avisar de que la busqueda no llego a todos los proyectos."""
    lista = registro.cargar_proyectos() if proyectos is None else list(proyectos)
    if proyecto_filtro:
        f = proyecto_filtro.lower()
        lista = [
            e for e in lista
            if f in (e.get("nombre") or "").lower() or f in (e.get("remote_id") or "").lower()
        ]
    fallidos: list[dict] = []
    if cobertura is not None:
        cobertura.update({"consultados": 0, "fallidos": fallidos})
    if not lista or not query.strip():
        return []
    # Precargar el motor maestro una sola vez antes del pool de hilos (evita carrera en importlib).
    registro.cargar_motor()
    hits: list[dict] = []
    # En proceso con SQLite ro (GIL): 4 hilos minimizan contencion; con subprocesos/semantico, hasta 8.
    sp_mod = globals().get("subprocess")
    sin_parche = (sp_mod is None or sp_mod.run is _SUBPROCESS_RUN_ORIG) and MOTOR_MAESTRO == _MOTOR_MAESTRO_ORIG
    workers = min(4 if (sin_parche and not semantico) else 8, max(1, len(lista)))

    def _safe_run(e: dict):
        try:
            return _consultar_proyecto(e, query, semantico, timeout_s, alts)
        except Exception as exc:  # un proyecto roto no tumba la busqueda, pero se avisa
            return None, f"error inesperado ({type(exc).__name__})"

    resultados = _map_hilos(_safe_run, lista, max_workers=workers)
    for e, (res, fallo) in zip(lista, resultados):
        if fallo:
            fallidos.append({"proyecto": e.get("nombre") or Path(e.get("ruta", "")).name,
                             "ruta": e.get("ruta", ""), "motivo": fallo})
        elif res:
            hits.append(res)
    fallidos.sort(key=lambda f: f["proyecto"].lower())
    if cobertura is not None:
        cobertura["consultados"] = len(lista) - len(fallidos)
    q_tokens = tokens_contenido(query)
    hits.sort(key=lambda h: _clave_ranking_federado(h, q_tokens), reverse=True)
    return hits[:limite] if limite > 0 else hits
