"""Catálogo e índice híbrido (BM25 + semántico) de skills bajo demanda para certeza.

Mantiene las skills especializadas fuera del prompt inicial de los agentes (en ~/.agents/skills-catalogo)
y las indexa en una base SQLite aislada (~/.certeza/skills_indice.db) sin mezclarse con `pulso` ni `ask-todos`.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import sqlite3
import struct
import sys
import time
import unicodedata
from pathlib import Path

RAIZ = Path(__file__).resolve().parent

# Pequeño glosario ES <-> EN para que el modo léxico puro encuentre skills redactadas en inglés.
_SINONIMOS_ES_EN: dict[str, tuple[str, ...]] = {
    "seguridad": ("security", "audit", "vulnerability", "hardening", "owasp", "mantis"),
    "vulnerabilidad": ("vulnerability", "security", "audit", "exploit", "mantis"),
    "vulnerabilidades": ("vulnerability", "security", "audit", "exploit", "mantis"),
    "auditar": ("audit", "review", "security", "mantis"),
    "auditoria": ("audit", "review", "security", "mantis"),
    "conversion": ("conversion", "cro", "landing", "signup", "funnel"),
    "landing": ("landing", "cro", "copywriting", "conversion"),
    "anuncios": ("ads", "ad-creative", "paid", "meta", "google"),
    "publicidad": ("ads", "ad-creative", "marketing"),
    "precio": ("pricing", "tiers", "offers", "monetization"),
    "precios": ("pricing", "tiers", "offers"),
    "oferta": ("offers", "pricing", "copywriting"),
    "ofertas": ("offers", "pricing", "copywriting"),
    "textos": ("copywriting", "writing", "prose"),
    "redaccion": ("copywriting", "writing", "prose"),
    "diseno": ("design", "ui", "layout", "interface", "colors", "typography"),
    "interfaz": ("interface", "ui", "layout", "better-ui", "better-interface"),
    "colores": ("colors", "palette", "contrast", "better-colors"),
    "tipografia": ("typography", "font", "better-typography"),
    "animacion": ("motion", "animation", "better-motion"),
    "animaciones": ("motion", "animation", "better-motion"),
    "accesibilidad": ("accessibility", "wcag", "aria", "keyboard"),
    "pruebas": ("testing", "test", "e2e", "playwright", "vitest", "tdd", "qa", "dogfood"),
    "tests": ("testing", "test", "e2e", "playwright", "vitest", "tdd"),
    "navegador": ("browser", "chrome", "playwright", "playwriter", "devtools"),
    "extension": ("chrome-extensions", "extension", "manifest"),
    "extensiones": ("chrome-extensions", "extension", "manifest"),
    "rendimiento": ("performance", "optimization", "speed", "profiling"),
    "velocidad": ("performance", "optimization", "fast"),
    "notas": ("obsidian", "markdown", "vault", "canvas", "bases"),
    "investigacion": ("research", "deep-research", "market-research", "exa"),
    "mercado": ("market-research", "competitor", "positioning"),
    "revision": ("review", "code-review", "quality"),
    "revisar": ("review", "code-review", "quality"),
    "codigo": ("code", "coding", "review", "architecture"),
    "arquitectura": ("architecture", "backend", "frontend", "onboarding"),
    "lanzamiento": ("launch", "oss-launch", "release"),
    "gobernanza": ("governance", "oss-governance", "maintainer"),
    "bucle": ("loop", "autonomous", "continuous"),
    "memoria": ("memoria", "memory", "certeza"),
}

_STOPWORDS = frozenset({
    "de", "la", "el", "en", "y", "a", "los", "las", "un", "una", "unos", "unas", "para", "por",
    "con", "sin", "sobre", "entre", "del", "al", "que", "como", "cuando", "donde", "que", "es",
    "son", "hacer", "usar", "quiero", "necesito", "paso", "the", "and", "for", "with", "from",
    "that", "this", "to", "of", "in", "on", "at", "by", "an", "or", "as", "is", "are", "be",
})


def dir_catalogo(catalogo: Path | str | None = None) -> Path:
    if catalogo:
        return Path(catalogo).expanduser().resolve()
    env = os.environ.get("CERTEZA_SKILLS_DIR", "").strip()
    if env:
        return Path(env).expanduser().resolve()
    return (Path.home() / ".agents" / "skills-catalogo").resolve()


def ruta_indice(db_path: Path | str | None = None) -> Path:
    if db_path:
        return Path(db_path).expanduser().resolve()
    env = os.environ.get("CERTEZA_SKILLS_DB", "").strip()
    if env:
        return Path(env).expanduser().resolve()
    return (Path.home() / ".certeza" / "skills_indice.db").resolve()


def _quitar_acentos(texto: str) -> str:
    nfkd = unicodedata.normalize("NFKD", texto)
    return "".join(ch for ch in nfkd if not unicodedata.combining(ch))


def _parsear_frontmatter(raw: str) -> tuple[dict[str, str], str]:
    """Extrae campos básicos (name, description) del frontmatter YAML y devuelve (meta, cuerpo)."""
    m = re.match(r"^---\s*\r?\n(.*?)\r?\n---\s*\r?\n?(.*)$", raw, re.DOTALL)
    if not m:
        return {}, raw
    fm, cuerpo = m.group(1), m.group(2)
    meta: dict[str, str] = {}
    lines = fm.splitlines()
    i = 0
    while i < len(lines):
        ln = lines[i]
        kv = re.match(r"^([A-Za-z0-9_-]+)\s*:\s*(.*)$", ln)
        if kv:
            k = kv.group(1).strip().lower()
            v = kv.group(2).strip()
            if v in ("|", ">", "|-", ">-", "|+", ">+"):
                bloque: list[str] = []
                i += 1
                while i < len(lines) and (lines[i].startswith((" ", "\t")) or not lines[i].strip()):
                    bloque.append(lines[i].strip())
                    i += 1
                meta[k] = " ".join(x for x in bloque if x).strip()
                continue
            if len(v) >= 2 and v[0] == v[-1] and v[0] in ('"', "'"):
                v = v[1:-1]
            meta[k] = v
        i += 1
    return meta, cuerpo


def _categoria_skill(nombre: str) -> str:
    n = nombre.lower()
    if n.startswith("mantis-") or "security" in n:
        return "seguridad"
    if n.startswith("better-"):
        return "ui-diseno"
    if n.startswith("paseo"):
        return "paseo"
    if n.startswith("obsidian-") or n in ("json-canvas", "qmd"):
        return "obsidian"
    if n.startswith("orca-") or n == "orchestration":
        return "orca"
    if n in ("ads", "ad-creative", "copywriting", "cro", "offers", "onboarding", "pricing", "product-marketing"):
        return "marketing-cro"
    if n.startswith("oss-"):
        return "open-source"
    if any(k in n for k in ("test", "vitest", "dogfood", "browser", "playwriter", "eval", "verification", "tdd")):
        return "testing-navegador"
    if any(k in n for k in ("review", "coding", "backend", "frontend", "nextjs", "bun", "typescript", "api", "git", "mcp", "chrome", "performance", "codebase")):
        return "desarrollo"
    if any(k in n for k in ("research", "exa", "defuddle", "scraper")):
        return "investigacion"
    if any(k in n for k in ("loop", "automejora", "learning", "memoria", "metaharness", "compact", "tokf", "dmux")):
        return "agentes-flujo"
    return "otros"


def escanear_catalogo(catalogo: Path | str | None = None) -> tuple[str, list[dict]]:
    """Escanea el directorio de catálogo y devuelve (huella_sha256, lista_de_skills)."""
    raiz = dir_catalogo(catalogo)
    if not raiz.exists():
        return "vacio", []
    items: list[dict] = []
    h = hashlib.sha256()
    for d in sorted(raiz.iterdir(), key=lambda p: p.name.lower()):
        if not d.is_dir() or d.name.startswith("."):
            continue
        skill_md = d / "SKILL.md"
        if not skill_md.is_file():
            continue
        st = skill_md.stat()
        h.update(f"{d.name}|{st.st_size}|{st.st_mtime_ns}\n".encode("utf-8"))
        try:
            raw = skill_md.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        meta, cuerpo = _parsear_frontmatter(raw)
        nombre = (meta.get("name") or d.name).strip()
        desc = (meta.get("description") or "").strip()
        if not desc:
            # Primera línea no vacía y no encabezado como descripción de respaldo
            for ln in cuerpo.splitlines():
                s = ln.strip()
                if s and not s.startswith("#"):
                    desc = s[:260]
                    break
        encabezados = " | ".join(
            re.sub(r"^#+\s*", "", ln).strip()
            for ln in cuerpo.splitlines()
            if ln.lstrip().startswith("#")
        )[:600]
        resumen_cuerpo = re.sub(r"\s+", " ", cuerpo).strip()[:1200]
        items.append({
            "nombre": nombre,
            "carpeta": d.name,
            "descripcion": desc,
            "ruta": str(skill_md.resolve()),
            "encabezados": encabezados,
            "cuerpo": resumen_cuerpo,
            "categoria": _categoria_skill(d.name),
        })
    return h.hexdigest()[:24], items


def _abrir_db(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT)")
    conn.execute(
        """CREATE TABLE IF NOT EXISTS skills (
            nombre TEXT PRIMARY KEY,
            carpeta TEXT,
            descripcion TEXT,
            ruta TEXT,
            encabezados TEXT,
            cuerpo TEXT,
            categoria TEXT,
            vec BLOB
        )"""
    )
    conn.execute(
        """CREATE VIRTUAL TABLE IF NOT EXISTS skills_fts USING fts5(
            nombre, descripcion, encabezados, cuerpo,
            tokenize='unicode61 remove_diacritics 2'
        )"""
    )
    return conn


def _pack_vec(vec) -> bytes:
    vals = [float(x) for x in vec]
    return struct.pack(f"<{len(vals)}f", *vals)


def _unpack_vec(blob: bytes) -> tuple[float, ...]:
    n = len(blob) // 4
    return struct.unpack(f"<{n}f", blob)


def _dot(a: tuple[float, ...], b: tuple[float, ...]) -> float:
    return sum(x * y for x, y in zip(a, b))


def _cargar_semantica():
    """Carga el contexto semántico de certeza si está disponible y no desactivado."""
    if os.environ.get("MEM_NO_SEMANTIC") == "1":
        return None, None
    try:
        if str(RAIZ) not in sys.path:
            sys.path.insert(0, str(RAIZ))
        import registro

        m = registro.cargar_motor()
        ctx = m.get_semantic_ctx()
        if not ctx:
            return None, None
        return m, ctx
    except Exception:
        return None, None


def indexar_catalogo(
    catalogo: Path | str | None = None,
    db_path: Path | str | None = None,
    con_semantico: bool = True,
    forzar: bool = False,
) -> dict:
    """Indexa el catálogo en SQLite (FTS5 + vectores opcionales)."""
    t0 = time.perf_counter()
    huella, items = escanear_catalogo(catalogo)
    db = ruta_indice(db_path)
    conn = _abrir_db(db)
    try:
        prev_huella = (conn.execute("SELECT v FROM meta WHERE k='huella'").fetchone() or (None,))[0]
        prev_vecs = conn.execute("SELECT COUNT(*) FROM skills WHERE vec IS NOT NULL").fetchone()[0]
        if not forzar and prev_huella == huella and (not con_semantico or prev_vecs == len(items)):
            return {
                "total": len(items),
                "reindexado": False,
                "semantico": prev_vecs > 0,
                "ms": round((time.perf_counter() - t0) * 1000),
                "db": str(db),
            }

        # Reutilizar vectores existentes si solo cambió alguna skill
        viejos: dict[str, tuple[str, bytes | None]] = {}
        if not forzar:
            for n, desc, vec in conn.execute("SELECT nombre, descripcion, vec FROM skills"):
                viejos[n] = (desc, vec)

        vectores: dict[str, bytes | None] = {}
        pendientes: list[tuple[str, str]] = []
        for it in items:
            viejo = viejos.get(it["nombre"])
            if viejo and viejo[0] == it["descripcion"] and viejo[1] is not None:
                vectores[it["nombre"]] = viejo[1]
            else:
                vectores[it["nombre"]] = None
                pendientes.append((it["nombre"], f"{it['nombre']} ({it['categoria']}): {it['descripcion']}. {it['encabezados']}"))

        modelo_sem = ""
        if con_semantico and pendientes:
            m, ctx = _cargar_semantica()
            if m and ctx:
                try:
                    p_pref = str(ctx.get("p_prefix") or "")
                    lote_sz = 16
                    for i in range(0, len(pendientes), lote_sz):
                        lote = pendientes[i:i + lote_sz]
                        textos = [f"{p_pref}{t}" for _, t in lote]
                        embs = m.embed_texts(ctx, textos)
                        for (nom, _), emb in zip(lote, embs):
                            vectores[nom] = _pack_vec(emb)
                    modelo_sem = str(ctx.get("key") or ctx.get("name") or "certeza-semantic")
                except Exception:
                    modelo_sem = ""

        with conn:
            conn.execute("DELETE FROM skills")
            conn.execute("DELETE FROM skills_fts")
            for it in items:
                conn.execute(
                    "INSERT INTO skills(nombre, carpeta, descripcion, ruta, encabezados, cuerpo, categoria, vec) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        it["nombre"], it["carpeta"], it["descripcion"], it["ruta"],
                        it["encabezados"], it["cuerpo"], it["categoria"], vectores.get(it["nombre"]),
                    ),
                )
                conn.execute(
                    "INSERT INTO skills_fts(nombre, descripcion, encabezados, cuerpo) VALUES (?, ?, ?, ?)",
                    (it["nombre"], it["descripcion"], it["encabezados"], it["cuerpo"]),
                )
            conn.execute("INSERT OR REPLACE INTO meta(k, v) VALUES ('huella', ?)", (huella,))
            if modelo_sem:
                conn.execute("INSERT OR REPLACE INTO meta(k, v) VALUES ('modelo_sem', ?)", (modelo_sem,))
            conn.execute("INSERT OR REPLACE INTO meta(k, v) VALUES ('actualizado', ?)", (time.strftime("%Y-%m-%dT%H:%M:%S"),))

        con_vec = sum(1 for v in vectores.values() if v is not None)
        return {
            "total": len(items),
            "reindexado": True,
            "semantico": con_vec > 0,
            "con_vectores": con_vec,
            "ms": round((time.perf_counter() - t0) * 1000),
            "db": str(db),
        }
    finally:
        conn.close()


def _tokens_consulta(consulta: str) -> list[str]:
    limpio = _quitar_acentos(consulta.lower())
    brutos = re.findall(r"[a-z0-9][a-z0-9_-]{1,}", limpio)
    tokens: list[str] = []
    vistos: set[str] = set()
    for t in brutos:
        if t in _STOPWORDS:
            continue
        if t not in vistos:
            vistos.add(t)
            tokens.append(t)
        for syn in _SINONIMOS_ES_EN.get(t, ()):
            if syn not in vistos:
                vistos.add(syn)
                tokens.append(syn)
    return tokens


def buscar_skills(
    consulta: str,
    limit: int = 5,
    catalogo: Path | str | None = None,
    db_path: Path | str | None = None,
    con_semantico: bool = True,
) -> dict:
    """Busca skills por significado y palabras clave (híbrido BM25 + semántico RRF)."""
    t0 = time.perf_counter()
    limit = max(1, min(20, int(limit)))
    info_idx = indexar_catalogo(catalogo=catalogo, db_path=db_path, con_semantico=con_semantico, forzar=False)
    db = ruta_indice(db_path)
    conn = _abrir_db(db)
    try:
        filas = {
            r[0]: {
                "nombre": r[0], "carpeta": r[1], "descripcion": r[2],
                "ruta": r[3], "categoria": r[4], "vec": r[5],
            }
            for r in conn.execute("SELECT nombre, carpeta, descripcion, ruta, categoria, vec FROM skills")
        }
        if not filas:
            return {"consulta": consulta, "resultados": [], "modo": "vacio", "ms": round((time.perf_counter() - t0) * 1000)}

        # 1. Ranking léxico (FTS5 BM25 + boost por nombre exacto/prefijo)
        tokens = _tokens_consulta(consulta)
        rank_lex: list[str] = []
        lex_scores: dict[str, float] = {}
        if tokens:
            fts_q = " OR ".join(f'"{t.replace(chr(34), "")}"*' for t in tokens[:18])
            try:
                rows = conn.execute(
                    "SELECT nombre, bm25(skills_fts, 4.0, 3.0, 1.5, 1.0) AS score "
                    "FROM skills_fts WHERE skills_fts MATCH ? ORDER BY score LIMIT 40",
                    (fts_q,),
                ).fetchall()
                for nom, bm in rows:
                    # bm25 en SQLite FTS5 es negativo (más negativo = mejor)
                    lex_scores[nom] = -float(bm)
            except sqlite3.OperationalError:
                pass
            q_norm = _quitar_acentos(consulta.lower()).strip()
            for nom in filas:
                n_low = nom.lower()
                if n_low == q_norm:
                    lex_scores[nom] = lex_scores.get(nom, 0.0) + 50.0
                elif any(t == n_low or (len(t) >= 4 and t in n_low) for t in tokens):
                    lex_scores[nom] = lex_scores.get(nom, 0.0) + 8.0
            rank_lex = [n for n, _ in sorted(lex_scores.items(), key=lambda kv: kv[1], reverse=True)]

        # 2. Ranking semántico (si hay vectores y embedder disponible)
        rank_sem: list[str] = []
        sem_scores: dict[str, float] = {}
        modo = "lexico"
        if con_semantico and info_idx.get("semantico"):
            m, ctx = _cargar_semantica()
            if m and ctx:
                try:
                    q_pref = str(ctx.get("q_prefix") or "")
                    q_emb = m.embed_texts(ctx, [f"{q_pref}{consulta}"])[0]
                    qv = tuple(float(x) for x in q_emb)
                    qnorm = math.sqrt(sum(x * x for x in qv)) or 1.0
                    for nom, info in filas.items():
                        blob = info["vec"]
                        if not blob:
                            continue
                        dv = _unpack_vec(blob)
                        dnorm = math.sqrt(sum(x * x for x in dv)) or 1.0
                        sem_scores[nom] = _dot(qv, dv) / (qnorm * dnorm)
                    rank_sem = [n for n, _ in sorted(sem_scores.items(), key=lambda kv: kv[1], reverse=True)]
                    modo = "hibrido" if rank_lex else "semantico"
                except Exception:
                    modo = "lexico"

        # 3. Fusión RRF (k=25)
        rrf: dict[str, float] = {}
        k_rrf = 25.0
        for pos, nom in enumerate(rank_lex, start=1):
            rrf[nom] = rrf.get(nom, 0.0) + (1.0 / (k_rrf + pos))
        for pos, nom in enumerate(rank_sem[:30], start=1):
            # Peso ligeramente mayor al semántico cuando está activo para búsquedas ES -> EN
            rrf[nom] = rrf.get(nom, 0.0) + (1.25 / (k_rrf + pos))

        orden = sorted(
            rrf.keys(),
            key=lambda n: (rrf[n], sem_scores.get(n, 0.0), lex_scores.get(n, 0.0)),
            reverse=True,
        )

        resultados = []
        for nom in orden[:limit]:
            f = filas[nom]
            resultados.append({
                "nombre": f["nombre"],
                "categoria": f["categoria"],
                "descripcion": f["descripcion"],
                "ruta": f["ruta"],
                "score": round(rrf[nom], 4),
            })
        return {
            "consulta": consulta,
            "modo": modo,
            "total_catalogo": len(filas),
            "resultados": resultados,
            "ms": round((time.perf_counter() - t0) * 1000),
        }
    finally:
        conn.close()


def leer_skill(nombre: str, catalogo: Path | str | None = None) -> tuple[str | None, str]:
    """Devuelve (ruta, contenido) de la skill indicada, o (None, mensaje_error)."""
    raiz = dir_catalogo(catalogo)
    objetivo = nombre.strip().lower()
    if not raiz.exists():
        return None, f"No existe el catálogo: {raiz}"
    # Búsqueda exacta por carpeta o por nombre de frontmatter
    candidato = raiz / nombre.strip() / "SKILL.md"
    if candidato.is_file():
        return str(candidato.resolve()), candidato.read_text(encoding="utf-8", errors="replace")
    for d in raiz.iterdir():
        if d.is_dir() and d.name.lower() == objetivo and (d / "SKILL.md").is_file():
            p = d / "SKILL.md"
            return str(p.resolve()), p.read_text(encoding="utf-8", errors="replace")
    return None, f"Skill no encontrada en catálogo: {nombre}"


def listar_catalogo(catalogo: Path | str | None = None) -> dict[str, list[dict]]:
    _, items = escanear_catalogo(catalogo)
    grupos: dict[str, list[dict]] = {}
    for it in items:
        grupos.setdefault(it["categoria"], []).append({
            "nombre": it["nombre"],
            "descripcion": it["descripcion"][:140],
            "ruta": it["ruta"],
        })
    return dict(sorted(grupos.items()))


def formatear_busqueda(res: dict) -> str:
    items = res.get("resultados") or []
    if not items:
        return f"Sin skills encontradas para '{res.get('consulta', '')}' (catálogo: {res.get('total_catalogo', 0)})."
    lineas = [f"Skills ({res.get('modo', 'lexico')}, {res.get('ms', 0)} ms, catálogo={res.get('total_catalogo', 0)}):"]
    for idx, it in enumerate(items, start=1):
        desc = (it.get("descripcion") or "").strip()
        if len(desc) > 220:
            desc = desc[:217].rstrip() + "..."
        lineas.append(f"[{idx}] {it['nombre']} ({it['categoria']}) — {desc}")
        lineas.append(f"    SKILL.md: {it['ruta']}")
    return "\n".join(lineas)


def cli_main(argv: list[str]) -> int:
    """Entrada rápida para `certeza.py skills ...`."""
    import argparse

    ap = argparse.ArgumentParser(prog="certeza skills", description="Catálogo e índice de skills bajo demanda.")
    sub = ap.add_subparsers(dest="accion", required=True)

    p_b = sub.add_parser("buscar", aliases=["search", "ask"], help="Busca skills por tarea o concepto.")
    p_b.add_argument("consulta", nargs="+", help="Descripción de la tarea.")
    p_b.add_argument("--limit", type=int, default=5)
    p_b.add_argument("--sin-semantico", action="store_true")
    p_b.add_argument("--json", action="store_true")

    p_l = sub.add_parser("leer", aliases=["read", "show"], help="Muestra el SKILL.md completo de una skill.")
    p_l.add_argument("nombre")

    p_ls = sub.add_parser("listar", aliases=["list"], help="Lista todas las skills del catálogo por categoría.")
    p_ls.add_argument("--json", action="store_true")

    p_ix = sub.add_parser("indexar", aliases=["index"], help="Reindexa el catálogo de skills.")
    p_ix.add_argument("--sin-semantico", action="store_true")
    p_ix.add_argument("--forzar", action="store_true")
    p_ix.add_argument("--json", action="store_true")

    args = ap.parse_args(argv)
    if args.accion in ("buscar", "search", "ask"):
        q = " ".join(args.consulta).strip()
        res = buscar_skills(q, limit=args.limit, con_semantico=not args.sin_semantico)
        if args.json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            print(formatear_busqueda(res))
        return 0
    if args.accion in ("leer", "read", "show"):
        ruta, txt = leer_skill(args.nombre)
        if ruta is None:
            print(txt, file=sys.stderr)
            return 1
        print(txt)
        return 0
    if args.accion in ("listar", "list"):
        grupos = listar_catalogo()
        if args.json:
            print(json.dumps(grupos, ensure_ascii=False, indent=2))
        else:
            total = sum(len(v) for v in grupos.values())
            print(f"Catálogo de skills ({total} en {dir_catalogo()}):")
            for cat, arr in grupos.items():
                nombres = ", ".join(x["nombre"] for x in arr)
                print(f"  - {cat} ({len(arr)}): {nombres}")
        return 0
    if args.accion in ("indexar", "index"):
        res = indexar_catalogo(con_semantico=not args.sin_semantico, forzar=args.forzar)
        if args.json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            print(f"Indexadas {res['total']} skills (semantico={res['semantico']}, {res['ms']} ms) -> {res['db']}")
        return 0
    return 1
