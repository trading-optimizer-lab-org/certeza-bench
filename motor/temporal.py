# =====================================================================
# CONSULTA A FECHA (F18 + F42: --a-fecha y a_fecha del MCP)
# =====================================================================
"""Consulta a una fecha: que decia la memoria el dia AAAA-MM-DD.

- Decisiones: se reconstruye la cadena de sustituciones tal como se escribio (primera aparicion de cada id en
  decisiones.jsonl). En la fecha manda el ultimo eslabon creado ese dia o antes; una decision sustituida despues
  si estaba vigente, y una creada despues aun no existia. Una anulada o superada sin fecha da "no consta".
- Notas y documentos: la version del ultimo commit de Git con fecha (de commit) igual o anterior. Sin Git o sin
  commits de esa fecha o anteriores, "no consta": nunca se ensena el texto de hoy como si fuera el de entonces.
- Sin `a_fecha` nada cambia: el manejador de la CLI devuelve False y `ask` sigue su flujo de siempre.

Prefijo reservado: todo nombre de nivel superior de este modulo empieza por `temporal_`, `_temporal_` o
`TEMPORAL_`. Todo motor/ se ensambla en un solo archivo y ensamblar_mem.py rechaza los nombres repetidos
entre modulos. Los subcomandos y opciones nuevos se registran en _EXTENSIONES_CLI y los avisos de arranque
en _AL_ARRANCAR (motor/_cabecera.py), sin tocar motor/cli.py.
"""
TEMPORAL_FECHA_RE = _lre(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
TEMPORAL_COMMIT_RE = _lre(r"[0-9a-f]{40}|[0-9a-f]{64}")
TEMPORAL_TEXTO = frozenset({".md", ".txt", ".csv", ".tsv"})
TEMPORAL_MAX_BYTES = 5 * 1024 * 1024
TEMPORAL_CANDIDATOS = 5
TEMPORAL_GIT_PLAZO = 5
TEMPORAL_CORTES_RE = _lre(r"\s*(?:\[…\]|…|\.\.\.)\s*")
TEMPORAL_SIN_VERSION = {
    "sin_git": "el proyecto no tiene historial de Git",
    "sin_historial": "Git no guarda ninguna versión de esa fecha o anterior",
    "binario": "Git no guarda su texto legible",
    "grande": "la versión de Git es demasiado grande",
}


def temporal_validar_fecha(valor) -> str:
    """AAAA-MM-DD de calendario real o ValueError. Es lo unico que llega a los argumentos de git."""
    if not isinstance(valor, str) or not TEMPORAL_FECHA_RE.fullmatch(valor):
        raise ValueError("la fecha debe tener el formato AAAA-MM-DD")
    try:
        time.strptime(valor, "%Y-%m-%d")
    except ValueError:
        raise ValueError(f"la fecha {valor} no existe") from None
    return valor


def _temporal_fecha_de(rec: dict) -> str:
    m = TEMPORAL_FECHA_RE.match(str(rec.get("date") or ""))
    return m.group(0) if m else ""


# ---------------------------------------------------------------------
# Decisiones
# ---------------------------------------------------------------------
def temporal_cadenas(raw: list[dict]) -> dict:
    """Historia de decisiones.jsonl: primera y ultima aparicion de cada id, el predecesor con que nacio cada una y
    sus sucesoras en orden de archivo. La ultima aparicion solo cuenta para saber si se anulo."""
    primero: dict[str, dict] = {}
    ultimo: dict[str, dict] = {}
    for rec in raw:
        primero.setdefault(rec["id"], rec)
        ultimo[rec["id"]] = rec
    pred = {rid: str(rec.get("supersedes") or "") for rid, rec in primero.items()}
    suc: dict[str, list[str]] = {}
    for rid, old in pred.items():
        if old:
            suc.setdefault(old, []).append(rid)
    estado = {r["id"]: r["status"] for r in resolve_decisions(raw)[0]}
    return {"primero": primero, "ultimo": ultimo, "pred": pred, "suc": suc, "estado": estado}


def _temporal_anulada(cad: dict, rid: str) -> bool:
    return str(cad["ultimo"][rid].get("status", "")).lower() == "anulada"


def temporal_decision_a_fecha(cad: dict, did: str, fecha: str) -> dict:
    """Que decision de la cadena de `did` estaba vigente en `fecha`. Devuelve {"estado": ...} con estado:
    vigente (id, rec, despues), no_existia (id, fecha), no_consta (id, motivo) o desconocida."""
    if did not in cad["primero"]:
        return {"estado": "desconocida", "id": did}
    vistos: set[str] = set()
    cur = did
    while True:  # hacia atras: la primera de la cadena que ya existia en la fecha
        f = _temporal_fecha_de(cad["primero"][cur])
        if not f:
            return {"estado": "no_consta", "id": cur, "motivo": "no consta la fecha de la decisión"}
        if f <= fecha:
            break
        vistos.add(cur)
        ant = cad["pred"].get(cur, "")
        if not ant or ant not in cad["primero"] or ant in vistos:
            return {"estado": "no_existia", "id": cur, "fecha": f}  # la mas antigua de la cadena
        cur = ant
    vistos = set()  # atras solo pasa por las posteriores a la fecha y delante solo por las anteriores
    while True:  # hacia delante: la ultima sustituta creada ese dia o antes
        vistos.add(cur)
        sig = [s for s in cad["suc"].get(cur, []) if s not in vistos
               and _temporal_fecha_de(cad["primero"][s]) and _temporal_fecha_de(cad["primero"][s]) <= fecha]
        if not sig:
            break
        cur = sig[-1]
    if _temporal_anulada(cad, cur):
        return {"estado": "no_consta", "id": cur,
                "motivo": "se anuló después y no consta si seguía vigente en esa fecha"}
    luego = sorted((_temporal_fecha_de(cad["primero"][s]), s) for s in cad["suc"].get(cur, [])
                   if _temporal_fecha_de(cad["primero"][s]) > fecha and not _temporal_anulada(cad, s))
    if not luego and cad["estado"].get(cur) == "overturned":
        return {"estado": "no_consta", "id": cur,
                "motivo": "se marcó como superada sin fecha y no consta si seguía vigente en esa fecha"}
    despues = f"sustituida el {luego[0][0]} por {luego[0][1]}" if luego else "sigue vigente"
    return {"estado": "vigente", "id": cur, "rec": cad["primero"][cur], "despues": despues}


# ---------------------------------------------------------------------
# Notas con historial de Git
# ---------------------------------------------------------------------
def _temporal_git(root: Path, *args: str) -> bytes | None:
    """git sin shell, sin firmas (gpg.program de un repo ajeno no se ejecuta), sin prompts y con rutas literales."""
    git = exe_sin_cwd("git")  # motor/util.py: en Windows, nunca un git.exe de la carpeta actual
    if git is None:
        return None
    cmd = [git, "--literal-pathspecs", "-c", "log.showSignature=false", "-c", "core.quotepath=off",
           "-C", str(root), *args]
    import subprocess

    try:
        r = subprocess.run(cmd, capture_output=True, stdin=subprocess.DEVNULL, timeout=TEMPORAL_GIT_PLAZO,
                           env=dict(os.environ, GIT_TERMINAL_PROMPT="0", GIT_OPTIONAL_LOCKS="0"))
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout if r.returncode == 0 else None


def temporal_version_git(root: Path, rel: str, fecha: str) -> dict:
    """Texto de `rel` (relativa a `root`) en el ultimo commit con fecha <= `fecha`. {"estado": "ok", "commit",
    "fecha", "texto"} o {"estado": sin_git | sin_historial | binario | grande}."""
    fecha = temporal_validar_fecha(fecha)
    rel = str(rel or "").replace("\\", "/")
    partes = rel.split("/")
    if (not rel or rel.startswith(("-", "/", ":")) or ".." in partes or any(ord(c) < 32 for c in rel)
            or re.match(r"^[A-Za-z]:", rel)):
        return {"estado": "sin_historial"}
    if Path(rel).suffix.lower() not in TEMPORAL_TEXTO:
        return {"estado": "binario"}
    dentro = _temporal_git(root, "rev-parse", "--is-inside-work-tree")
    if dentro is None or dentro.strip() != b"true":
        return {"estado": "sin_git"}
    log = _temporal_git(root, "log", "--format=%H %cs", "--", rel)
    commit, fcommit = "", ""
    for linea in (log or b"").decode("ascii", "replace").splitlines():
        h, _, f = linea.strip().partition(" ")
        if TEMPORAL_COMMIT_RE.fullmatch(h) and TEMPORAL_FECHA_RE.fullmatch(f) and f <= fecha:
            commit, fcommit = h, f
            break
    if not commit:
        return {"estado": "sin_historial"}
    obj = f"{commit}:./{rel}"
    tam = _temporal_git(root, "cat-file", "-s", obj)
    if tam is None or not tam.strip().isdigit():
        return {"estado": "sin_historial"}
    if int(tam.strip()) > TEMPORAL_MAX_BYTES:
        return {"estado": "grande"}
    data = _temporal_git(root, "cat-file", "blob", obj)
    if data is None:
        return {"estado": "sin_historial"}
    return {"estado": "ok", "commit": commit, "fecha": fcommit, "texto": decode_text(data)}


def _temporal_normal(texto: str) -> str:
    return " ".join((texto or "").split())


def _temporal_mismo_pasaje(pasaje: str, texto: str) -> bool:
    """El pasaje que dio `ask` hoy esta tal cual en la version antigua (cada trozo, quitando la seccion delante)."""
    hist = _temporal_normal(texto)
    trozos = [t for t in (_temporal_normal(x) for x in TEMPORAL_CORTES_RE.split(pasaje or "")) if len(t) >= 8]
    if not trozos:
        return False
    return all(t in hist or (": " in t and len(t.split(": ", 1)[1]) >= 8 and t.split(": ", 1)[1] in hist)
               for t in trozos)


# ---------------------------------------------------------------------
# ask a fecha
# ---------------------------------------------------------------------
def _temporal_candidatos(ctx: Ctx, base: dict, query: str) -> list[tuple[str, str, str]]:
    """(id, banda, pasaje de hoy) en el orden de `ask`. Si `ask` no ve nada, las decisiones ya sustituidas que
    encaja la busqueda (ask no las mira, y en la fecha pedida pudieron estar vigentes)."""
    if base["estado"] == "respuesta":
        return [(i, base["banda"] if k == 0 else "VERIFICA", base["pasaje"] if k == 0 else "")
                for k, i in enumerate(base["ids"])]
    if base["estado"] == "premisa_desmentida":
        return [(base["desmiente"]["id"], "VERIFICA", base["desmiente"]["pasaje"])]
    if base.get("candidatos"):
        return [(c["id"], "VERIFICA", c.get("pasaje") or "") for c in base["candidatos"]]
    res = search_ctx(ctx, query, limit=TEMPORAL_CANDIDATOS, include_overturned=True)
    return [(r["id"], "VERIFICA", "") for r in res["results"]
            if r["kind"] == "decision" and r["status"] == "overturned"]


def temporal_ask_ctx(ctx: Ctx, query: str, a_fecha: str, limit: int = 3, max_chars: int = ASK_MAX_CHARS,
                     alts: list[str] | None = None, decisiones: list[dict] | None = None,
                     permitidos: set | None = None, cache: bool = False) -> dict:
    """`ask` a la fecha `a_fecha`. `decisiones` (registros crudos) y `permitidos` (rutas que se pueden leer de Git)
    los pasa el MCP desde su proyeccion verificada; la CLI lee decisiones.jsonl."""
    fecha = temporal_validar_fecha(a_fecha)
    base = ask_ctx(ctx, query, limit, max_chars, alts, cache=cache)
    cad = temporal_cadenas(read_decisions_raw(ctx.root)[0] if decisiones is None else decisiones)
    terms = _query_terms(tokenize_query(query), ctx.syn)
    motivos: list[str] = []
    citados: list[str] = []
    out = {"a_fecha": fecha, "estado": "no_consta", "banda": "NO CONSTA", "top": None, "ids": [], "pasaje": "",
           "motivos": motivos, "estado_hoy": base["estado"], "meta": base["meta"]}
    for did, banda, pasaje_hoy in _temporal_candidatos(ctx, base, query)[:TEMPORAL_CANDIDATOS]:
        row = ctx.conn.execute("SELECT kind, file, title FROM docs WHERE id = ?", (did,)).fetchone()
        if row is None:
            continue
        kind, rel, titulo = row
        if kind == "decision":
            r = temporal_decision_a_fecha(cad, did, fecha)
            if r["estado"] == "desconocida":
                continue
            fila = ctx.conn.execute("SELECT title FROM docs WHERE id = ?", (r["id"],)).fetchone()
            tit = fila[0] if fila else str(cad["primero"][r["id"]].get("title", ""))
            citados.append(r["id"])
            if r["estado"] == "no_existia":
                motivos.append(f"[{r['id']}] {tit} aún no existía (es del {r['fecha']})")
                continue
            if r["estado"] == "no_consta":
                motivos.append(f"[{r['id']}] {tit} {r['motivo']}")
                break
            rec = r["rec"]
            detalle = f"decisión del {_temporal_fecha_de(rec)}, vigente en esa fecha; {r['despues']}"
            out.update(estado="respuesta", banda=banda, pasaje=str(rec.get("decision") or ""), origen="decision",
                       top={"id": r["id"], "kind": kind, "file": rel, "title": tit, "detalle": detalle})
            break
        if permitidos is not None and rel not in permitidos:
            continue
        v = temporal_version_git(ctx.root, rel, fecha)
        citados.append(did)
        if v["estado"] != "ok":
            motivos.append(f"no consta qué decía [{did}] {titulo} ({rel}) en esa fecha: "
                           f"{TEMPORAL_SIN_VERSION[v['estado']]}")
            break
        _, cuerpo = parse_frontmatter(v["texto"])
        if pasaje_hoy and _temporal_mismo_pasaje(pasaje_hoy, cuerpo):
            pasaje = pasaje_hoy
        else:
            banda = "VERIFICA"
            pasaje = extract_passage(cuerpo, "", terms, max_chars, head=titulo) or ""
            if not pasaje.strip() or not _unit_hits(pasaje, terms):
                motivos.append(f"[{did}] {titulo}: la versión del {v['fecha']} no habla de esto")
                continue
        detalle = f"versión del commit {v['commit'][:10]} del {v['fecha']}"
        out.update(estado="respuesta", banda=banda, pasaje=pasaje, origen="git", commit=v["commit"],
                   top={"id": did, "kind": kind, "file": rel, "title": titulo, "detalle": detalle})
        break
    if out["top"] is not None:
        t = out["top"]
        citados = [t["id"]]
        out["texto"] = (f"[A FECHA {fecha}] " + ("[VERIFICA] " if out["banda"] != "FIRME" else "")
                        + f"[{t['id']}] {t['title']} ({t['detalle']}): {out['pasaje']}")
    else:
        out["texto"] = f"[A FECHA {fecha}] No consta: " + ("; ".join(motivos) if motivos else "sin resultados") + "."
    out["ids"] = list(dict.fromkeys(citados))
    return out


def temporal_ask(root: Path, query: str, a_fecha: str, limit: int = 3, max_chars: int = ASK_MAX_CHARS,
                 alts: list[str] | None = None) -> dict:
    fecha = temporal_validar_fecha(a_fecha)
    return _ejecutar_con_indice_sano(root, lambda ctx: temporal_ask_ctx(ctx, query, fecha, limit, max_chars, alts))


def _temporal_tipo_fecha(valor: str) -> str:
    import argparse

    try:
        return temporal_validar_fecha(valor)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from None


def _temporal_registrar_cli(sub, parsers):
    parsers["ask"].add_argument("--a-fecha", dest="a_fecha", type=_temporal_tipo_fecha, default=None,
                                metavar="AAAA-MM-DD",
                                help="Responde con lo que decia la memoria ese dia (decisiones y versiones de Git)")
    return {"ask": _temporal_manejar_ask}


def _temporal_manejar_ask(root: Path, args) -> bool:
    """`ask --a-fecha`: la respuesta de esa fecha. Sin la opcion no hace nada y `ask` sale como siempre."""
    if getattr(args, "a_fecha", None) is None:
        return False
    out = temporal_ask(root, args.query, args.a_fecha, limit=args.limit, max_chars=args.max_chars, alts=args.alt)
    print(json.dumps(out, ensure_ascii=False, indent=2) if args.json else out["texto"])
    return True


_EXTENSIONES_CLI.append(_temporal_registrar_cli)
