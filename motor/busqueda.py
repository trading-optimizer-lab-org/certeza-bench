# =====================================================================
# BUSQUEDA
# =====================================================================
class Ctx:
    """Contexto de una consulta: configuracion, sinonimos y conexion se cargan una vez."""

    def __init__(self, root: Path, index: bool = True, conn: sqlite3.Connection | None = None,
                 cfg: dict | None = None, db_key: str = "", indexar_vectores: bool = True,
                 solo_lectura: bool = False, sin_semantico: bool = False):
        """Con `conn` (perfil MCP) no lee config ni indexa ni llama a Git: usa la conexion y la config dadas,
        y `db_key` distingue su cache de vectores de la de otros proyectos. Con `indexar_vectores=False` (servidor)
        la consulta no calcula vectores pendientes: los calcula el paso de escritura. Con `solo_lectura=True`
        abre index.sqlite en modo ro sin WAL ni escritura (thread-safe para ask-todos en proceso)."""
        self.root = root.resolve()
        self.indexar_vectores = indexar_vectores
        self.sin_semantico = sin_semantico
        self.git_cache: dict = {}
        self._own_conn = conn is None
        if conn is not None:
            self.cfg = dict(cfg or {})
            self.code_repo = None
            self.db_path = db_key or f"mcp:{self.root}"
            self.index_info = {}
            self.conn = conn
            ensure_schema(self.conn)
        elif solo_lectura:
            self.cfg = load_config(self.root)
            if sin_semantico:
                self.cfg = dict(self.cfg, _sin_semantico=True)
            self.code_repo = get_code_repo(self.root, self.cfg)
            self.db_path = index_path(self.root)
            self.index_info = {}
            self.conn = connect_ro(self.db_path)
        else:
            self.cfg = load_config(self.root)
            self.code_repo = get_code_repo(self.root, self.cfg)
            self.db_path = index_path(self.root)
            self.index_info = {}
            self.conn = None
            try:
                if index and self.db_path.is_file():
                    # Camino rapido sin candado ni doble apertura SQLite cuando el indice ya esta al dia.
                    conn_fast = connect(self.db_path)
                    try:
                        fast_info = _index_al_dia_en_conn(conn_fast, self.root, self.cfg)
                    except sqlite3.DatabaseError:
                        conn_fast.close()
                        raise
                    if fast_info is not None:
                        self.index_info = fast_info
                        self.conn = conn_fast
                    else:
                        conn_fast.close()
                if self.conn is None:
                    self.index_info = build_index(self.root) if index else {}
                    self.conn = connect(self.db_path)
                    ensure_schema(self.conn)
            except sqlite3.DatabaseError:
                if self.conn is not None:
                    self.conn.close()
                    self.conn = None
                with lock_for(self.root, "index", timeout=30):
                    _reset_corrupt_index(self.db_path)
                self.index_info = build_index(self.root, force=True)
                self.conn = connect(self.db_path)
                ensure_schema(self.conn)
        self.syn = get_synonym_map(self.cfg)
        self.cuarentena = ids_en_cuarentena(self)  # F43; search_ctx lo relee en cada consulta

    def close(self) -> None:
        if self._own_conn:
            self.conn.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def get_synonym_map(cfg: dict) -> dict[str, set[str]]:
    syn: dict[str, set[str]] = {}

    def add_group(k: str, vals: list[str]) -> None:
        group = {fold(k)} | {fold(v) for v in vals}
        group = {g.strip() for g in group if WORD_RE.search(g)}
        for w in group:
            syn.setdefault(w, set()).update(group - {w})

    for k, vals in DEFAULT_SYNONYMS.items():
        add_group(k, vals)
    user = cfg.get("synonyms") or {}
    if isinstance(user, dict):
        for k, vals in user.items():
            if isinstance(vals, list):
                add_group(str(k), [str(v) for v in vals])
    return syn


_DECENAS = ("treinta", "cuarenta", "cincuenta", "sesenta", "setenta", "ochenta", "noventa")
_UNIDADES_ES = ("uno", "una", "dos", "tres", "cuatro", "cinco", "seis", "siete", "ocho", "nueve")
_COMPUESTO_RE = _lre(rf"\b({'|'.join(_DECENAS)})\s+y\s+({'|'.join(_UNIDADES_ES)})\b")


def numeros_compuestos(texto_fold: str) -> str:
    """"treinta y cinco" -> "35" (texto ya plegado). Las decenas y unidades sueltas las cubre word_variants."""
    return _COMPUESTO_RE.sub(lambda m: str(int(NUM_PALABRAS[m.group(1)]) + int(NUM_PALABRAS.get(m.group(2), "1"))),
                             texto_fold)


def tokenize_query(query: str) -> list[str]:
    q = (query or "")[:MAX_QUERY_CHARS].lower()
    if " y " in q:
        qf = fold(q)
        if _COMPUESTO_RE.search(qf):
            q = numeros_compuestos(qf)
    seen: set[str] = set()
    raw = []
    # Versiones y numeros con puntos ("v2.6", "2.4.0", "1.200") son una sola pieza, sin la "v".
    if "." in q and any(ch.isdigit() for ch in q):
        puntos = [m.group(0).lstrip("v") for m in re.finditer(r"(?<![\w.])v?\d{1,3}(?:\.\d{1,3})+(?![\w.]*\w)", q)]
        q = re.sub(r"(?<![\w.])v?\d{1,3}(?:\.\d{1,3})+(?![\w.]*\w)", " ", q)
    else:
        puntos = []
    for t in puntos + QUERY_TOKEN_RE.findall(q):
        if t not in seen:
            seen.add(t)
            raw.append(t)
    toks = [t for t in raw if fold(t) not in QUERY_STOPWORDS]
    return (toks or raw)[:MAX_QUERY_TOKENS]


def fts_phrase(term: str, prefix: bool = False) -> str:
    """Frase FTS5 segura: comillas dobladas; operadores quedan como texto literal."""
    t = (term or "").strip()
    if not WORD_RE.search(t):
        return ""
    return '"' + t.replace('"', '""') + '"' + ("*" if prefix else "")


def fechas_mes(tok: str, anos: list[str]) -> list[str]:
    """Un mes de la consulta escrito como en las fechas numericas de esos anos: "abril" -> "2026 04" (2026-04-15) y
    "04 2026" (15/04/2026). El indice parte las fechas por sus guiones y barras."""
    n = MES_NUM.get(fold(tok))
    if not n:
        return []
    return [f for a in anos for f in (f"{a} {n:02d}", f"{n:02d} {a}")]


def anos_busqueda(ctx: "Ctx", tokens: list[str]) -> list[str]:
    """Anos con los que se expande un mes: los de la consulta o, si no trae ninguno, los que salen en la memoria
    (como mucho los 12 mas frecuentes). Vacio si la consulta no nombra ningun mes."""
    if not any(fold(t) in MES_NUM for t in tokens):
        return []
    propios = [fold(t) for t in tokens if re.fullmatch(r"(?:19|20)\d\d", fold(t))]
    if propios:
        return propios
    if getattr(ctx, "_anos", None) is None:
        ctx._anos = []
        if _vocab(ctx):
            ctx._anos = [r[0] for r in ctx.conn.execute(
                "SELECT term FROM temp.docs_vocab WHERE term GLOB '[12][09][0-9][0-9]' AND term BETWEEN '1990' AND "
                "'2099' ORDER BY doc DESC LIMIT 12")]
    return ctx._anos


def build_fts_query(tokens: list[str], op: str = "AND", prefix: bool = False, anos: list[str] | None = None) -> str:
    if prefix:
        parts = [fts_phrase(t, len(t) >= 4) for t in tokens]
    else:
        parts = []
        for t in tokens:
            alts = [p for p in (fts_phrase(v) for v in word_variants(t) + fechas_mes(t, anos or [])) if p]
            parts.append("(" + " OR ".join(alts) + ")" if len(alts) > 1 else (alts[0] if alts else ""))
    return f" {op} ".join(p for p in parts if p)


def build_synonym_fts_query(tokens: list[str], syn_map: dict[str, set[str]]) -> str:
    groups = []
    expanded = False
    for t in tokens:
        alts = sorted(syn_map.get(fold(t), set()))[:6]
        terms = [p for p in [fts_phrase(t)] + [fts_phrase(a) for a in alts] if p]
        if alts:
            expanded = True
        if terms:
            groups.append("(" + " OR ".join(terms) + ")" if len(terms) > 1 else terms[0])
    return " OR ".join(groups) if expanded else ""


def _row_to_cand(row) -> dict:
    c = dict(zip(DOC_COLS, row[:12]))
    if len(row) > 12:
        c["bm25"] = float(row[12])
    return c


def _is_strong_code(tok: str) -> bool:
    # Numero con puntos: cuenta como antes de juntarlo en una pieza, por grupos ("1.240" si, "2.14" no).
    if "." in tok:
        return any(_is_strong_code(p) for p in tok.split("."))
    if len(tok) < 3 or not any(ch.isdigit() for ch in tok):
        return False
    return not (tok.isdigit() and 2020 <= int(tok) <= 2035)


_ID_MEMORIA_RE = _lre(r"\b(?:dec|not|lec|est|pen|doc|reg)-[0-9a-f]{6,16}\b", re.I)
_VERSION_RE = _lre(r"\bv\d+(?:\.\d+)+\b|\b\d+\.\d+\.\d+\b", re.I)


def _tiene_codigo(query: str, tokens: list[str]) -> bool:
    """La consulta trae un identificador exacto: id de memoria, version o codigo con cifras (no un ano)."""
    q = query or ""
    return bool(_ID_MEMORIA_RE.search(q) or _VERSION_RE.search(q)) or any(_is_strong_code(fold(t)) for t in tokens)


# Numero pegado a su unidad ("150km", "8GB"): es una medida, no un codigo.
_UNIDADES = frozenset({"km", "kg", "g", "gr", "mg", "t", "m", "cm", "mm", "m2", "m3", "l", "ml", "h", "min", "s", "ms",
                       "seg", "kb", "mb", "gb", "tb", "eur", "usd", "px", "pt", "x", "k", "hz", "mhz", "ghz", "w",
                       "kw", "kwh", "v", "mah", "fps", "dpi", "rpm", "kmh", "a", "am", "pm", "hrs"})
_ID_TOKEN_RE = _lre(r"[^\s,;:()\[\]{}¿?¡!\"'«»]+")
_VERSION_CONTEXTO = _lre(r"(?:\bversion|\brama|\brelease|\bv)\s*$")


def identificadores(query: str) -> list[dict]:
    """Codigos y versiones exactos de la consulta ("RC-77199", "7788KZT", "v2.6", "2.4.0") y referencias de numero
    y siglas ("5190 LHP"). Cada uno lleva un patron sobre texto plegado que admite otra separacion ("7788 KZT",
    "BRZ1477" = "BRZ-1477", "v2.6" = "2.6.0") y sus frases FTS. Los estrictos (codigos y versiones) que no salen en
    ningun documento activo indican que la consulta pregunta por algo que la memoria no tiene."""
    q = (query or "")[:MAX_QUERY_CHARS]
    out: list[dict] = []
    vistos: set[str] = set()

    def anade(texto: str, rx: str, frases: list[str], estricto: bool) -> None:
        if rx not in vistos:
            vistos.add(rx)
            out.append({"texto": texto, "rx": re.compile(rx), "fts": [f for f in frases if f], "estricto": estricto})

    for m in _ID_TOKEN_RE.finditer(q):
        raw = m.group(0).strip(".-_/")
        low = fold(raw)
        mv = re.fullmatch(r"v?(\d{1,3}(?:\.\d{1,3}){1,3})", low)
        if mv:
            partes = mv.group(1).split(".")
            # "1.200" es un millar; "2.7" solo es version con "v" delante o detras de "version"/"rama".
            if not (low.startswith("v") or len(partes) >= 3
                    or (len(partes[-1]) <= 2 and _VERSION_CONTEXTO.search(fold(q[:m.start()]).rstrip()))):
                continue
            while len(partes) > 2 and partes[-1] == "0":
                partes.pop()
            base = r"\.".join(partes)
            anade(raw, rf"(?<![\w.])v?{base}(?:\.0)*(?!\w|\.\d)",
                  [fts_phrase(" ".join(partes)), fts_phrase("v" + " ".join(partes))], True)
            continue
        if not (any(ch.isdigit() for ch in low) and any(ch.isalpha() for ch in low)):
            continue
        compacto = re.sub(r"[\W_]+", "", low)
        mu = re.fullmatch(r"\d+(?:[.,]\d+)?([^\W\d_]+)", low)
        if len(compacto) < 4 or (mu and mu.group(1) in _UNIDADES) or re.fullmatch(r"\d{1,2}h\d{2}", low):
            continue
        piezas = re.findall(r"\d+|[^\W\d_]+", low)
        rx = r"(?<![^\W_])" + r"[\W_]*".join(re.escape(p) for p in piezas) + r"(?![^\W_])"
        anade(raw, rx, [fts_phrase(" ".join(re.findall(r"[^\W_]+", low))), fts_phrase(compacto),
                        fts_phrase(" ".join(piezas)) if len(piezas) <= 3 else ""], True)
    # Numero de 3+ cifras junto a unas siglas ("5190 LHP", "ISO 9001"): referencia blanda (no se exige que exista).
    for m in re.finditer(r"(?<![\w-])(?:(\d{3,})\s+([A-Z]{2,4})|([A-Z]{2,4})\s+(\d{3,}))(?![\w-])", q):
        num, sig = (m.group(1), m.group(2)) if m.group(1) else (m.group(4), m.group(3))
        if fold(sig) in _UNIDADES or (len(num) == 4 and 2000 <= int(num) <= 2099):
            continue
        a, b = (num, fold(sig)) if m.group(1) else (fold(sig), num)
        anade(m.group(0), rf"(?<![^\W_]){a}[\W_]*{b}(?![^\W_])", [fts_phrase(f"{a} {b}"), fts_phrase(f"{a}{b}")], False)
    if IDENT_ESPACIO_ON:
        # Codigos alfanumericos con espacios y/o minusculas ("exp 1062", "albu 551028 3", "inc 26 006").
        # Se comprueba contra el corpus en search_ctx si el prefijo actua como serie de codigo antes de exigir existencia.
        for m in re.finditer(r"(?<![\w-])([A-Za-z]{2,5})\s+(\d{2,})(?:\s+(\d{1,4}))?(?![\w-])", q):
            pref = fold(m.group(1))
            n1, n2 = m.group(2), m.group(3)
            if (pref in QUERY_STOPWORDS or pref in _UNIDADES or pref in MES_NUM or pref in DIA_NUM
                    or pref in NUM_PALABRAS or pref in NUM_INGLES or pref in _FUNC_ES or pref in _FUNC_EN):
                continue
            if len(n1) == 4 and 1900 <= int(n1) <= 2099:
                continue
            if n2 is None and len(n1) < 4:
                continue
            if n2 is not None and len(n1) + len(n2) < 4:
                continue
            rx = (rf"(?<![^\W_]){re.escape(pref)}[\W_]*{re.escape(n1)}"
                  + (rf"[\W_]*{re.escape(n2)}" if n2 else "") + r"(?![^\W_])")
            frases = [fts_phrase(f"{pref} {n1} {n2}" if n2 else f"{pref} {n1}"),
                      fts_phrase(f"{pref}{n1}{n2 or ''}")]
            if rx not in vistos:
                vistos.add(rx)
                out.append({"texto": m.group(0), "rx": re.compile(rx), "fts": [f for f in frases if f],
                            "estricto": False, "prefijo_espacio": pref})
    return out


def _prefijo_es_codigo_corpus(ctx: "Ctx", pref: str, include_overturned: bool) -> bool:
    """Comprueba si un prefijo corto aparece en el corpus seguido de guion/espacio y cifras (serie de codigos)."""
    q = fts_phrase(pref)
    if not q:
        return False
    rx = re.compile(rf"(?<![^\W_]){re.escape(pref)}(?:-|_|\s+)\d{{2,}}")
    try:
        cur = _fts_cursor(ctx, q, 25, include_overturned)
        for r in map(_row_to_cand, cur.fetchall()):
            if rx.search(fold(f"{r['title']} {r['description']} {r['section']} {r['body']}")):
                return True
    except sqlite3.OperationalError:
        return False
    return False


def _docs_con_id(ctx: "Ctx", ident: dict, include_overturned: bool, n: int = 200) -> list[dict]:
    """Secciones que contienen el identificador de verdad (la frase FTS se confirma con su patron). Se recorren
    todas las que casan con la frase hasta reunir `n` confirmadas: con un corte previo por BM25, una frase corriente
    ("2 6" de "v2.6") deja fuera la seccion que si lo contiene y el codigo pareceria no existir."""
    out: list[dict] = []
    try:
        cur = _fts_cursor(ctx, " OR ".join(ident["fts"]), -1, include_overturned)
        while len(out) < n:
            filas = cur.fetchmany(256)
            if not filas:
                break
            for r in map(_row_to_cand, filas):
                if ident["rx"].search(fold(f"{r['title']} {r['description']} {r['section']} {r['body']}")):
                    out.append(r)
    except sqlite3.OperationalError:
        return out
    return out[:n]


def _cand_words(c: dict) -> set[str]:
    if "_words" not in c:
        c["_words"] = word_set(f"{c['title']} {c['description']} {c['section']} {c['body']}")
    return c["_words"]


def _token_hits(c: dict, tokens: list[str], syn: dict[str, set[str]], allow_prefix: bool) -> tuple[int, int]:
    """Devuelve (puntos, terminos cubiertos). Codigos fuertes valen doble en puntos."""
    hay = _cand_words(c)
    points = covered = 0
    for t in tokens:
        tn = fold(t)
        hit = False
        for cand in {fold(v) for v in word_variants(t)} | syn.get(tn, set()):
            parts = WORD_RE.findall(cand)
            if parts and all(p in hay for p in parts):
                hit = True
                break
        if not hit and allow_prefix and len(tn) >= 5:
            stem = tn[:-1] if len(tn) >= 6 and tn.endswith(("s", "es")) else tn
            hit = any(w.startswith(stem) for w in hay)
        if not hit and tn in MES_NUM:
            # "abril" cubre una fecha numerica de abril (2026-04-15, 15/04/2026).
            if "_fold" not in c:
                c["_fold"] = fold(f"{c['title']} {c['description']} {c['section']} {c['body']}")
            hit = _cubre_mes(c["_fold"], MES_NUM[tn])
        if hit:
            covered += 1
            points += 2 if _is_strong_code(tn) else 1
    return points, covered


LEX_MAX_TOKENS = 8  # consulta larga: la capa lexica usa solo sus palabras mas raras; los modelos, la consulta entera
LEX_CLAVE_TOKENS = 6


def _vocab(ctx: "Ctx") -> bool:
    """Tabla temporal con el vocabulario del indice FTS5 (fts5vocab): no cambia el esquema guardado."""
    if getattr(ctx, "_vocab_ok", None) is None:
        try:
            ctx.conn.execute("CREATE VIRTUAL TABLE IF NOT EXISTS temp.docs_vocab USING fts5vocab(main, docs_fts, row)")
            ctx._vocab_ok = True
        except sqlite3.OperationalError:
            ctx._vocab_ok = False
    return ctx._vocab_ok


def _distancia(a: str, b: str, tope: int) -> int:
    """Distancia de edicion con trasposicion de letras vecinas (OSA). Devuelve tope + 1 si se pasa."""
    if abs(len(a) - len(b)) > tope:
        return tope + 1
    prev2: list[int] | None = None
    prev = list(range(len(b) + 1))
    for i in range(1, len(a) + 1):
        cur = [i] + [0] * len(b)
        for j in range(1, len(b) + 1):
            v = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (a[i - 1] != b[j - 1]))
            if prev2 is not None and j > 1 and a[i - 1] == b[j - 2] and a[i - 2] == b[j - 1]:
                v = min(v, prev2[j - 2] + 1)
            cur[j] = v
        if min(cur) > tope:
            return tope + 1
        prev2, prev = prev, cur
    return prev[-1]


def _sin_aciertos(ctx: "Ctx", tok: str) -> bool:
    """La palabra no sale en la memoria ni con sus variantes, sinonimos o como prefijo de otra."""
    f = fold(tok)
    alts = [fts_phrase(v) for v in word_variants(tok)] + [fts_phrase(s) for s in sorted(ctx.syn.get(f, set()))]
    alts.append(fts_phrase(f[:-1] if len(f) >= 6 else f, True))
    try:
        return ctx.conn.execute("SELECT 1 FROM docs_fts WHERE docs_fts MATCH ? LIMIT 1",
                                (" OR ".join(a for a in alts if a),)).fetchone() is None
    except sqlite3.OperationalError:
        return False


def corregir_erratas(ctx: "Ctx", query: str) -> dict[str, str]:
    """Erratas de la consulta: palabra de 5+ letras en minuscula que no sale nunca en la memoria y tiene en el
    vocabulario del indice una palabra a distancia 1 (5-7 letras) o 2 (8+), con la misma inicial. Gana la mas
    cercana y, a igualdad, la mas frecuente. Los nombres con mayuscula no se corrigen: un nombre parecido a otro
    del corpus es otra entidad, no una errata."""
    mayus = _mayusculas(query)
    out: dict[str, str] = {}
    for mt in re.finditer(r"[^\W\d_]{5,}", (query or "")[:MAX_QUERY_CHARS]):
        w = mt.group(0)
        f = fold(w)
        if (w[0].isupper() or f in mayus or f in QUERY_STOPWORDS or f in out or f in MES_NUM or f in DIA_NUM
                or not _sin_aciertos(ctx, f)):  # un mes o un dia no es una errata aunque solo haya fechas numericas
            continue
        if not _vocab(ctx):
            break
        tope = 1 if len(f) <= 7 else 2
        rows = ctx.conn.execute("SELECT term, doc FROM temp.docs_vocab WHERE term >= ? AND term < ? "
                                "AND length(term) BETWEEN ? AND ?",
                                (f[0], chr(ord(f[0]) + 1), len(f) - tope, len(f) + tope)).fetchall()
        best = None
        for term, df in rows:
            if not term.isalpha():
                continue
            d = _distancia(f, term, tope)
            if d <= tope and (best is None or (d, -df, term) < best):
                best = (d, -df, term)
        if best:
            out[f] = best[2]
    return out


def tokens_clave(ctx: "Ctx", tokens: list[str]) -> list[str]:
    """Consulta larga con paja: para la capa lexica, solo las LEX_CLAVE_TOKENS palabras mas raras que si salen en
    la memoria (y siempre los codigos), en su orden. Las que no salen nunca no ayudan a un AND."""
    if len(tokens) <= LEX_MAX_TOKENS:
        return tokens
    n = ctx.conn.execute("SELECT COUNT(*) FROM docs").fetchone()[0] or 1
    df: dict[str, int] = {}
    for t in tokens:
        q = " OR ".join(p for p in (fts_phrase(v) for v in word_variants(t)) if p)
        try:
            df[t] = ctx.conn.execute("SELECT COUNT(*) FROM (SELECT 1 FROM docs_fts WHERE docs_fts MATCH ? LIMIT ?)",
                                     (q, n)).fetchone()[0] if q else 0
        except sqlite3.OperationalError:
            df[t] = 0
    codigos = [t for t in tokens if _is_strong_code(fold(t))]
    raras = sorted((t for t in tokens if df[t] > 0 and t not in codigos), key=lambda t: (df[t], tokens.index(t)))
    elegidas = set(codigos + raras[:max(0, LEX_CLAVE_TOKENS - len(codigos))])
    out = [t for t in tokens if t in elegidas]
    return out if len(out) >= 2 else tokens


def _min_hits(n_tokens: int, has_and: bool) -> int:
    if n_tokens <= 1:
        return 1
    if n_tokens == 2:
        return 2 if has_and else 1
    return 2


def _fts_cursor(ctx: Ctx, match: str, n: int, include_overturned: bool, kinds: tuple = ()) -> sqlite3.Cursor:
    """Cursor FTS5 por BM25; n = -1 no pone tope (SQLite: LIMIT -1)."""
    status = "" if include_overturned else "AND d.status != 'overturned'"
    w = ", ".join(str(x) for x in BM25_WEIGHTS)
    kf = f"AND d.kind IN ({', '.join('?' * len(kinds))})" if kinds else ""
    sql = (
        f"SELECT {DOC_SELECT}, bm25(docs_fts, {w}) AS score FROM docs_fts "
        f"JOIN docs d ON d.id = docs_fts.id WHERE docs_fts MATCH ? {status} {kf} ORDER BY score ASC LIMIT ?"
    )
    return ctx.conn.execute(sql, (match, *kinds, n))


def _run_fts(ctx: Ctx, match: str, n: int, include_overturned: bool, meta: dict, kinds: tuple = ()) -> list[dict]:
    if not match:
        return []
    try:
        return [_row_to_cand(r) for r in _fts_cursor(ctx, match, n, include_overturned, kinds).fetchall()]
    except sqlite3.OperationalError as exc:
        meta.setdefault("errores", []).append(f"FTS5: {exc}")
        return []


def lexical_stage(ctx: Ctx, tokens: list[str], limit: int, include_overturned: bool, meta: dict) -> list[dict]:
    n = max(limit * 4, 12)
    anos = anos_busqueda(ctx, tokens)  # un mes de la consulta casa tambien con fechas numericas (2026-04-15)
    rows = _run_fts(ctx, build_fts_query(tokens, "AND", anos=anos), n, include_overturned, meta)
    # El estado y los pendientes son pocas secciones y lo mas actual: si casan con todas las palabras
    # entran aunque muchas decisiones antiguas sobre el mismo tema las dejen fuera del corte.
    ids = {r["id"] for r in rows}
    rows += [r for r in _run_fts(ctx, build_fts_query(tokens, "AND", anos=anos), 2, include_overturned, meta,
                                 kinds=("estado", "pendiente")) if r["id"] not in ids]
    for r in rows:
        r["origen"] = "and"
    had_and = bool(rows)
    seen = {r["id"] for r in rows}

    def add(new: list[dict], origin: str, allow_prefix: bool = False, strict: bool = True) -> None:
        req = _min_hits(len(tokens), had_and)
        for r in new:
            if r["id"] in seen:
                continue
            if strict and _token_hits(r, tokens, ctx.syn, allow_prefix)[0] < req:
                continue
            r["origen"] = origin
            seen.add(r["id"])
            rows.append(r)

    if len(rows) < limit and len(tokens) > 1:
        add(_run_fts(ctx, build_fts_query(tokens, "OR", anos=anos), n, include_overturned, meta), "or")
    if not rows or (len(rows) < limit and len(tokens) >= 2):
        add(_run_fts(ctx, build_synonym_fts_query(tokens, ctx.syn), n, include_overturned, meta), "sinonimos")
    if not rows:
        long_toks = [t for t in tokens if len(t) >= 5]
        stems = [t[:-1] if len(t) >= 6 and t.endswith(("s", "es")) else t for t in long_toks]
        add(_run_fts(ctx, build_fts_query(stems, "OR", prefix=True), n, include_overturned, meta), "prefijo", True)
    if not rows:
        split: list[str] = []
        changed = False
        for t in tokens:
            parts = re.findall(r"[^\W\d_]+|\d+", t)
            if len(parts) > 1:
                changed = True
                split.extend(p for p in parts if len(p) >= 2)
            else:
                split.append(t)
        if changed and split:
            found = _run_fts(ctx, build_fts_query(split, "AND"), n, include_overturned, meta)
            for r in found:
                r["and_split"] = True
            add(found, "codigos", strict=False)
            if not rows:
                add(_run_fts(ctx, build_fts_query(split, "OR"), n, include_overturned, meta), "codigos", strict=False)
    for r in rows:
        pts, cov = _token_hits(r, tokens, ctx.syn, allow_prefix=True)
        r["lex_hits"] = pts
        r["lex_codigo"] = pts > cov  # algun acierto es un codigo fuerte (vale doble en puntos)
        r["valido"] = r.get("origen") == "and" or r.get("and_split", False) or cov == len(tokens)
        if r["kind"] in ("estado", "pendiente"):
            # La seccion del estado trata del tema solo si su titulo cubre la consulta ("Fichero de armas
            # 0102"); una mencion de paso en "Otros" no cuenta.
            r["seccion_tema"] = _unit_hits(r["section"] or "", {fold(t) for t in tokens}) >= max(2, (len(tokens) + 1) // 2)
    return rows


def _lexical_rank(c: dict) -> float:
    rel = -c.get("bm25", 0.0)
    if c["kind"] == "nota":
        return rel * 1.20
    if c["kind"] == "decision":
        age = days_since_date(c["confirmada"]) if c["confirmada"] else 365
        return rel * (1.0 + max(0.0, (30 - min(age, 30)) / 30.0) * 0.18)
    if c.get("seccion_tema"):
        return rel * ESTADO_TEMA_BOOST
    return rel


def _atajo_lexico(c: dict) -> bool:
    """3 puntos lexicos bastan solo si entre los aciertos hay un codigo; con palabras normales, no."""
    return c.get("lex_hits", 0) >= 3 and bool(c.get("lex_codigo"))


def _dense_docs(cands: list[dict], sims) -> tuple[list[dict], dict[str, float], dict[str, int]]:
    """Agrupa los trozos por seccion: similitud del mejor trozo y su numero (ord). Orden: mejor primero."""
    best_sim: dict[str, float] = {}
    best_ord: dict[str, int] = {}
    docs: dict[str, dict] = {}
    seen: dict[str, int] = {}
    for c, s in zip(cands, sims):
        k = seen.get(c["id"], 0)
        seen[c["id"]] = k + 1
        s = float(s)
        if c["id"] not in best_sim or s > best_sim[c["id"]]:
            best_sim[c["id"]], best_ord[c["id"]] = s, k
            docs[c["id"]] = c
    order = sorted(docs.values(), key=lambda c: -best_sim[c["id"]])
    return order, best_sim, best_ord


_TABLA_SEP = _lre(r"^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?\s*$")


def _cabecera_tabla(lines: list[str], i: int) -> str:
    """Cabecera de la tabla Markdown a la que pertenece la fila de datos `i` ("" si no es fila de datos)."""
    if not lines[i].lstrip().startswith("|") or _TABLA_SEP.match(lines[i]):
        return ""
    j = i
    while j > 0 and lines[j - 1].lstrip().startswith("|"):
        j -= 1
    if j < i and j + 1 < len(lines) and _TABLA_SEP.match(lines[j + 1]) and j + 1 != i:
        return lines[j].strip()
    return ""


def _sin_markdown(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[#*`|]+", " ", text or "")).strip()


def _texto_con_id(c: dict, rxs: list) -> str | None:
    """Texto para el reranker alrededor del codigo o version de la consulta: la fila de tabla con su cabecera,
    o el trozo que lo contiene. None si solo esta en el titulo (vale el trozo de siempre) o no esta."""
    lines = (c["body"] or "").splitlines()
    hits = [i for i, ln in enumerate(lines) if any(rx.search(fold(ln)) for rx in rxs)]
    if not hits:
        return None
    i = max(hits, key=lambda k: sum(bool(rx.search(fold(lines[k]))) for rx in rxs))
    desc = "" if RERANK_SIN_DESC_ON else c["description"]
    pre = _prefijo(c["title"], desc, c["section"], responde_a(c["body"] or "")[0])
    cab = _cabecera_tabla(lines, i)
    if cab:
        fila = _sin_markdown(f"{cab} {lines[i]}")
        return f"{pre}. {fila}" if pre else fila
    for t in chunk_texts(c["title"], desc, c["section"], c["body"]):
        if any(rx.search(fold(t)) for rx in rxs):
            return t
    return None


def _rerank_passage(c: dict, best_ord: dict[str, int], terms: set[str], rxs: list | None = None) -> str:
    """Solo el mejor trozo de la seccion va al reranker: el que contiene el codigo o la version de la consulta, el de
    mayor similitud o, sin vector, el de mas terminos."""
    if rxs:
        t = _texto_con_id(c, rxs)
        if t:
            return t
    desc = "" if RERANK_SIN_DESC_ON else c["description"]  # idea 16 (los vectores no cambian)
    texts = chunk_texts(c["title"], desc, c["section"], c["body"])
    if not texts:
        return clean_passage(c["title"], desc, c["section"], "")
    k = best_ord.get(c["id"])
    if k is None or k >= len(texts):
        k = max(range(len(texts)), key=lambda i: _unit_hits(texts[i], terms))
    return texts[k]



def _hybrid_pool(lex: list[dict], dense: list[dict], size: int) -> list[dict]:
    """Un solo pool: lexicos y densos intercalados por su propio orden, sin repetir seccion."""
    out, seen = [], set()
    for i in range(max(len(lex), len(dense))):
        for src in (lex, dense):
            if i < len(src) and src[i]["id"] not in seen:
                seen.add(src[i]["id"])
                out.append(src[i])
    return out[:size]


def rerank_accepts(rer: dict, logit: float, gap: float) -> bool:
    """Misma vara para cualquier candidato (lexico o semantico): nota alta, o nota media que destaque del pool."""
    if logit >= rer["high"]:
        return True
    if logit < rer["mid"] or gap < rer["gap"]:
        return False
    s_min = rer.get("conformal_score_min", GATE_FIJO.get(rer.get("name")))
    if s_min is not None and (logit + rer.get("conformal_beta", GATE_BETA) * gap) < s_min:
        return False
    return True


_MARCAS_VIGENTE = frozenset({"ahora", "actual", "actuales", "actualmente", "vigente", "vigentes", "hoy", "now",
                             "current", "currently"})


def pide_vigente(query: str) -> bool:
    """La consulta pregunta por lo de ahora ("quien lleva X ahora", "version actual", "en curso")."""
    f = fold(query)
    return bool(set(WORD_RE.findall(f)) & _MARCAS_VIGENTE) or "en curso" in f or "este momento" in f


def consulta_modelo(query: str) -> str:
    """La consulta tal como la ven los modelos: meses abreviados escritos enteros ("oct" -> "octubre") y la "v" de
    version como palabra ("v2.6" -> "version 2.6"): el reranker no entiende las abreviaturas igual de bien."""
    q = re.sub(r"(?<![\w.])[vV](\d+(?:\.\d+)+)\b", r"version \1", query or "")
    return re.sub(r"[^\W\d_]+", lambda m: _ABREV_MES.get(fold(m.group(0)), m.group(0)), q)


_ABREV_MES = {"ene": "enero", "feb": "febrero", "abr": "abril", "jun": "junio", "jul": "julio", "ago": "agosto",
              "sep": "septiembre", "sept": "septiembre", "oct": "octubre", "nov": "noviembre", "dic": "diciembre",
              "jan": "january", "apr": "april", "aug": "august"}


def _lineas_vigentes(ctx: Ctx, rer: dict, query: str, pool: list[dict], terms: set[str], med: float) -> None:
    """Si la consulta pide lo vigente, las secciones de estado y pendientes del pool se puntuan tambien por sus
    mejores lineas: una lista larga diluye la linea que contesta. Una linea con nota >= media marca la seccion."""
    # "actual" o "ahora" dicen que se pide lo vigente, no de que tema: no eligen linea ("Actualizado el...").
    terms = {t for t in terms if t not in _MARCAS_VIGENTE and t not in ("curso", "momento")}
    for c in pool:
        if c["kind"] not in ("estado", "pendiente"):
            continue
        lines = [ln.strip(" -*+\t") for ln in (c["body"] or "").splitlines() if WORD_RE.search(ln)]
        best = sorted((ln for ln in lines if _unit_hits(ln, terms)), key=lambda ln: -_unit_hits(ln, terms))[:3]
        if not best:
            continue
        # "En curso: <linea>": el nombre de la seccion del estado dice que es lo vigente; el titulo no aporta.
        textos = [f"{c['section']}: {_sin_markdown(ln)}" for ln in best]
        notas = rerank_pairs(rer, [(query, t) for t in textos])
        k = max(range(len(best)), key=lambda i: notas[i])
        if notas[k] >= rer["mid"] and notas[k] > c["score_sem"]:
            c.update(score_sem=notas[k], rer_gap=notas[k] - med, vigente=True, rer_text=textos[k],
                     vigente_linea=best[k])


SALTO_TOP = 3  # puentes: los mejores del pool tras el reranker
SALTO_MAX = 5  # destinos de enlace que entran al pool como mucho


def _destinos_enlazados(ctx: Ctx, pool: list[dict], query: str, include_overturned: bool) -> list[dict]:
    """Destinos (1 salto, sin repetir ni volver al pool) de los enlaces salientes ([[nota]], [texto](nota.md),
    dec-xxxx) de los SALTO_TOP mejores del pool, solo si al puente le faltan palabras de la consulta y el destino
    tiene alguna de ellas."""
    if not pool or not _has_links(ctx.conn):
        return []
    toks = {fold(t) for t in tokenize_query(query)} - _FUNC_ES - _FUNC_EN
    toks = {t for t in toks if len(t) >= 3 and t not in _MARCAS_VIGENTE}
    en_pool = {c["id"]: c for c in pool}
    vistos: set[str] = set()
    out: list[dict] = []
    orden = sorted(pool, key=lambda c: -c["score_sem"])
    if len(orden) >= 2 and orden[0]["score_sem"] >= -0.05 and orden[0]["score_sem"] - orden[1]["score_sem"] >= 0.45:
        p0 = orden[0]
        texto_0 = f"{p0['title']} {p0['description']} {p0['section']} {p0['body']}"
        mayus_q = _mayusculas(query)
        faltan_ent = [t for t in toks if t in mayus_q and not _unit_hits(texto_0, {t})]
        tipo_q, sub_q, uni_q = tipo_pedido(query), subtipo_pedido(query), unidad_pedida(ctx, query)
        t_clean = _IDLINK_RE.sub(" ", texto_0)
        ok_dato = cumple_tipo(t_clean, tipo_q) and cumple_subtipo(t_clean, sub_q) and cumple_unidad(t_clean, uni_q, query)
        es_puente_nota = (p0["kind"] != "decision"
                          and bool(_IDLINK_RE.search(p0["body"] or "") or _WIKI_RE.search(p0["body"] or "")))
        if not faltan_ent and ok_dato and not es_puente_nota:
            return []
    for puente in orden[:SALTO_TOP]:
        if ctx.conn.execute("SELECT 1 FROM doc_links WHERE src_id = ? LIMIT 1", (puente["id"],)).fetchone() is None:
            continue
        texto_p = f"{puente['title']} {puente['description']} {puente['section']} {puente['body']}"
        faltan = {t for t in toks if not _unit_hits(texto_p, {t})}
        if not faltan:
            continue  # el puente ya tiene todo lo que se pregunta: no hace falta saltar
        cab = puente["title"] + (f" › {puente['section']}" if puente["section"] and puente["section"] != puente["title"] else "")
        for r in _related_ctx(ctx, puente["id"], hops=1, limit=20, include_overturned=include_overturned):
            if r["dir"] != "->" or r["id"] in vistos or r["id"] == puente["id"]:
                continue
            # Un destino que ya esta en el pool se puntua otra vez, ahora con su puente delante.
            d = dict(en_pool[r["id"]]) if r["id"] in en_pool else get_doc(ctx, r["id"])[0]
            if d is None or not _unit_hits(f"{d['title']} {d['description']} {d['section']} {d['body']}", faltan):
                continue
            vistos.add(d["id"])
            d.update(via=puente["id"], via_cabecera=cab, via_texto=texto_p, _puente_score=puente["score_sem"],
                     _en_pool=en_pool.get(d["id"]))
            out.append(d)
            if len(out) >= SALTO_MAX:
                return out
    return out


def _mediana(vals: list[float]) -> float:
    s = sorted(vals)
    m = len(s)
    if not m:
        return 0.0
    mid = m // 2
    return float(s[mid]) if m & 1 else 0.5 * (s[mid - 1] + s[mid])


def semantic_stage(ctx: Ctx, query: str, lex: list[dict], limit: int, include_overturned: bool, meta: dict,
                   ids: list[dict] | None = None) -> list[dict]:
    """Capa 2: un solo pool hibrido (lexicos + densos por su mejor trozo) ordenado por el reranker."""
    if getattr(ctx, "sin_semantico", False):
        meta["semantica"] = "desactivada"
        return lex
    sem = get_semantic_ctx(ctx.cfg)
    if sem is None:
        errs = dict(_LOAD_ERRORS)
        if errs:
            meta["semantica"] = "error"
            meta["semantica_error"] = "; ".join(f"{k}: {v}" for k, v in errs.items())
        else:
            meta["semantica"] = "no instalada"
        return lex
    query = consulta_modelo(query)
    rer_box: dict = {}
    preload_rer: tuple[str, str] | None = None
    if sem.get("remote"):
        rer_fast = get_reranker_ctx(ctx.cfg)
        rer_box["ctx"] = rer_fast
        if rer_fast is not None:
            preload_rer = (rer_fast["name"], rer_fast["rel"])
        rer_thread = None
    else:
        import threading

        rer_thread = threading.Thread(target=lambda: rer_box.setdefault("ctx", get_reranker_ctx(ctx.cfg)), daemon=True)
        rer_thread.start()
    lex_by_id = {c["id"]: c for c in lex}
    lex_ids = set(lex_by_id)
    usado_remoto_search = False
    try:
        t_vec = time.perf_counter()
        if sem.get("remote") and isinstance(ctx.db_path, Path) and ctx.db_path.is_file():
            key = _vec_key(sem)
            dbid, gen = _db_ident(ctx.conn)
            if getattr(ctx, "indexar_vectores", True):
                meta_v = dict(ctx.conn.execute(
                    "SELECT key, value FROM meta WHERE key IN ('vec_key', 'vec_gen', 'vec_fmt')"
                ).fetchall())
                al_dia_vec = (meta_v.get("vec_key") == key and meta_v.get("vec_gen") == str(gen)
                              and (not SEM_VEC_Q8_ON or meta_v.get("vec_fmt") == "q8"))
                if not al_dia_vec:
                    _ensure_vectors(ctx.conn, sem)
            req_es: dict = {
                "op": "embed_search", "model": sem["name"], "rel": sem["rel"], "pooling": sem["pooling"],
                "text": sem["q_prefix"] + query, "db_path": str(ctx.db_path), "db_id": dbid,
                "gen": gen, "vec_key": key, "include_overturned": include_overturned,
                "top_k": RERANK_BUDGET, "cand_sim": sem["cand_sim"], "lex_ids": list(lex_ids),
            }
            if preload_rer is not None:
                req_es["preload"] = list(preload_rer)
            st_w = sem.get("worker") or _ensure_worker()
            resp_es = _worker_send(st_w, req_es) if st_w else None
            if resp_es is None or (not resp_es.get("ok") and resp_es.get("error") == "shutdown"):
                _worker_conn_close()
                sem["worker"] = None
                st_w = _ensure_worker()
                if st_w:
                    sem["worker"] = st_w
                    resp_es = _worker_send(st_w, req_es)
            if resp_es and resp_es.get("ok"):
                if resp_es.get("empty"):
                    meta["semantica"] = "sin vectores"
                    return lex
                usado_remoto_search = True
                if TRAZA:
                    _PERFIL["vec_ms"] = round((time.perf_counter() - t_vec) * 1000.0, 1)
                _QV_CACHE.clear()
                if "qv" in resp_es:
                    _QV_CACHE[(sem["key"], query)] = resp_es["qv"]
                top_ids = list(resp_es["top_ids"])
                sim_by_id = {k: float(v) for k, v in resp_es["sim_by_id"].items()}
                best_ord = {k: int(v) for k, v in resp_es["best_ord"].items()}
                chunk_sims = {k: [float(x) for x in vs] for k, vs in resp_es["chunk_sims"].items()}
                n = int(resp_es["n"])
                mean = float(resp_es["mean"])
                std = float(resp_es["std"])
                med = float(resp_es["med"])
                faltan_ids = [cid for cid in top_ids if cid not in lex_by_id]
                fetched: dict[str, dict] = {}
                if faltan_ids:
                    marks = ",".join("?" * len(faltan_ids))
                    for row in ctx.conn.execute(f"SELECT {DOC_SELECT} FROM docs d WHERE d.id IN ({marks})", faltan_ids):
                        fetched[row[0]] = _row_to_cand(row)
                order = [lex_by_id.get(cid) or fetched[cid] for cid in top_ids if cid in lex_by_id or cid in fetched]
        if not usado_remoto_search:
            cands, mat = _vector_matrix(ctx, sem, include_overturned)
            if TRAZA:
                _PERFIL["vec_ms"] = round((time.perf_counter() - t_vec) * 1000.0, 1)
            if mat is None or not cands:
                meta["semantica"] = "sin vectores"
                return lex
            if preload_rer is not None:
                qv = embed_texts(sem, [sem["q_prefix"] + query], preload=preload_rer)[0]
            else:
                qv = embed_texts(sem, [sem["q_prefix"] + query])[0]
            _QV_CACHE.clear()
            _QV_CACHE[(sem["key"], query)] = qv
            sims = mat @ qv
            order, sim_by_id, best_ord = _dense_docs(cands, sims)
            chunk_sims = {}  # similitud de cada trozo, por seccion (para el foco del pasaje)
            for c, s in zip(cands, sims):
                chunk_sims.setdefault(c["id"], []).append(float(s))
            doc_sims = [sim_by_id[c["id"]] for c in order]
            n = len(order)
            mean = sum(doc_sims) / n
            std = math.sqrt(sum((x - mean) ** 2 for x in doc_sims) / n) + 1e-6
            med = _mediana(doc_sims)
    except Exception as exc:  # un fallo del modelo no tumba la busqueda: queda la lexica
        meta["semantica"] = "error"
        meta["semantica_error"] = f"{type(exc).__name__}: {exc}"[:300]
        return lex
    # Con n documentos el z-score maximo posible es sqrt(n-1): el umbral se adapta al corpus.
    z_cap = 0.85 * math.sqrt(n - 1) if n > 1 else 0.0
    # Copias: los dicts de la matriz viven en la cache entre consultas y no se tocan.
    dense = [lex_by_id.get(c["id"]) or dict(c, origen="semantica")
             for c in order[:RERANK_BUDGET] if sim_by_id[c["id"]] >= sem["cand_sim"]]
    if rer_thread is not None:
        rer_thread.join()
    rer = rer_box.get("ctx")
    if rer is not None:
        rer = _aplicar_umbrales_conformal(ctx, rer)
    meta["semantica"] = sem["name"] + (f" + {rer['name']}" if rer else "")
    if rer is None:
        if _LOAD_ERRORS:
            meta["semantica_error"] = "; ".join(f"{k}: {v}" for k, v in _LOAD_ERRORS.items())
        # Sin reranker: los lexicos validos se conservan y los parciales o densos solo si muchas palabras de
        # la consulta coinciden o su similitud destaca del resto del corpus.
        valid = [c for c in lex if c["valido"]]
        partial = [c for c in lex if not c["valido"]]
        z_need = min(sem["solo_z"], z_cap)

        def dense_ok(cid: str) -> bool:
            if cid not in sim_by_id:
                return False
            s = sim_by_id[cid]
            z = (s - mean) / std
            return s >= sem["solo_sim"] and (s - med) >= sem["solo_margin"] and (n <= 1 or z >= z_need)

        kept = [c for c in partial if _atajo_lexico(c) or dense_ok(c["id"])]
        picked = []
        for c in dense:
            if c["id"] not in lex_ids and dense_ok(c["id"]):
                c["score_sem"] = sim_by_id[c["id"]]
                picked.append(c)
        if not valid and not kept and not picked and (partial or dense):
            meta["abstencion"] = "candidatos por debajo del umbral (sin reranker)"
        return valid + kept + picked[:limit]
    pool = _hybrid_pool(lex, dense, RERANK_BUDGET)
    vigente = pide_vigente(query)
    if vigente:
        # Lo vigente vive en estado y pendientes: sus secciones del tema entran al pool aunque no lo encabecen.
        en_pool = {c["id"] for c in pool}
        pool += [r for r in _run_fts(ctx, build_fts_query(tokenize_query(query), "OR"), 3, include_overturned, meta,
                                     kinds=("estado", "pendiente")) if r["id"] not in en_pool]
    estrictos_pre = [i["rx"] for i in ids or [] if i["estricto"]]
    exact_idx_pre: list[int] = []
    if ID_ESTRICTO_POOL_ON and estrictos_pre and not vigente and pool:
        exact_idx_pre = [i for i, c in enumerate(pool)
                         if all(rx.search(fold(f"{c['title']} {c['section']} {c['body']}")) for rx in estrictos_pre)]
        if not (3 <= len(exact_idx_pre) < len(pool)):
            exact_idx_pre = []
    if not pool:
        meta["abstencion"] = "sin candidatos"
        return []
    terms = _query_terms(tokenize_query(query), ctx.syn)
    pares = pares_numero(query)
    # El reranker lee el trozo donde estan el codigo, la version o el par palabra + numero de la consulta.
    rxs = [i["rx"] for i in ids or []] + regex_pares(pares)
    # Salto seguro del cross-encoder: cuando el candidato #1 es a la vez valido lexico (cubre todas las palabras),
    # #1 denso con similitud muy alta (>= 0.48) y margen muy amplio sobre el #2 (>= 0.14) y z >= 2.5.
    if (RERANK_SALTO_ON and not vigente and not rxs and len(order) >= 2
            and len(tokenize_query(query)) >= 2):
        d0 = order[0]
        s0_d = sim_by_id.get(d0["id"], 0.0)
        s1_d = sim_by_id.get(order[1]["id"], 0.0)
        l0 = lex_by_id.get(d0["id"])
        l1 = lex_by_id.get(order[1]["id"])
        sep_ok = (s0_d - s1_d) >= 0.14 or ((s0_d - s1_d) >= 0.07 and not (l1 and l1.get("valido")))
        if (l0 is not None and l0.get("valido") and s0_d >= 0.48 and sep_ok
                and (s0_d - mean) / std >= 2.5 and not _nota_caducada(l0)):
            l0["score_sem"] = float(rer["high"])
            l0["rer_gap"] = 1.0
            l0["rer_text"] = _rerank_passage(l0, best_ord, terms, rxs)
            l0["chunk_sims"] = chunk_sims.get(l0["id"], [])
            l0["firme"] = True
            meta["rerank_salto"] = True
            meta["rerank"] = [(l0["id"], round(l0["score_sem"], 3), 1.0, round(s0_d, 3), 1.0)]
            return [l0]
    med_override: float | None = None
    try:
        texts = [_rerank_passage(c, best_ord, terms, rxs) for c in pool]
        if exact_idx_pre:
            # Poda en 2 fases para codigos estrictos (>= 3 secciones exactas): puntua primero solo las secciones
            # que contienen el codigo; si la mejor ya destaca sobre sus hermanas, evita puntuar otros codigos
            # similares. Si no destaca (p. ej. todas las hermanas son relevantes), evalua fase 2 sobre el pool completo.
            l_ex = [float(x) for x in rerank_pairs(rer, [(query, texts[i]) for i in exact_idx_pre])]
            med_ex = _mediana(l_ex)
            best_pos = max(range(len(l_ex)), key=l_ex.__getitem__)
            best_sc = l_ex[best_pos]
            best_c = pool[exact_idx_pre[best_pos]]
            toks_no_q_pre = [t for t in tokenize_query(query) if fold(t) not in _INTERROGATIVOS]
            ex_ok = rerank_accepts(rer, best_sc, best_sc - med_ex) or (
                len(toks_no_q_pre) >= 2 and best_sc >= rer["mid"] + 0.35 and (best_sc - med_ex) >= 0.35
                and _token_hits(best_c, toks_no_q_pre, ctx.syn, allow_prefix=True)[1] == len(toks_no_q_pre)
            )
            if ex_ok:
                pool = [pool[i] for i in exact_idx_pre]
                texts = [texts[i] for i in exact_idx_pre]
                logits = l_ex
                med_override = med_ex
                meta["rerank_tandas"] = 1
            else:
                ex_set = set(exact_idx_pre)
                rest_idx = [i for i in range(len(pool)) if i not in ex_set]
                l_rest = [float(x) for x in rerank_pairs(rer, [(query, texts[i]) for i in rest_idx])]
                logits_full = [0.0] * len(pool)
                for idx_i, sc in zip(exact_idx_pre, l_ex):
                    logits_full[idx_i] = sc
                for idx_i, sc in zip(rest_idx, l_rest):
                    logits_full[idx_i] = sc
                logits = logits_full
        elif RERANK_PODA_ON and not rxs and not vigente and len(pool) > RERANK_PODA_TOP + 1:
            # Fase 1: candidatos prioritarios + 1 ancla en el percentil 50 del pool para estimar la mediana real.
            k_top = RERANK_PODA_TOP
            m_pool = len(pool)
            a1 = max(k_top, m_pool // 2)
            s1_idx = list(range(k_top)) + [a1]
            s1_set = set(s1_idx)
            s2_idx = [i for i in range(m_pool) if i not in s1_set]
            l1 = [float(x) for x in rerank_pairs(rer, [(query, texts[i]) for i in s1_idx])]
            top_l1 = l1[:k_top]
            anc_l1 = l1[k_top:]
            med_est = _mediana(top_l1 + [anc_l1[0]] * (m_pool - k_top))
            o1 = sorted(top_l1, reverse=True)
            top_sims = [sim_by_id.get(pool[i]["id"], 0.0) for i in range(k_top)]
            max_top_sim = max(top_sims) if top_sims else 0.0
            tail_cands = [pool[i] for i in s2_idx]
            tail_strong = any(c.get("valido") or c.get("con_id")
                              or sim_by_id.get(c["id"], 0.0) >= max(sem["strong_sim"], max_top_sim)
                              for c in tail_cands)
            tail_lex2 = any(c.get("lex_hits", 0) >= 2 for c in tail_cands)
            suelo_poda = rer["mid"] - (rer["high"] - rer["mid"])
            win_clear = (not tail_strong and rerank_accepts(rer, o1[0], o1[0] - med_est)
                         and (o1[0] >= rer["high"] or (len(o1) > 1 and o1[0] - o1[1] >= 0.35)))
            abs_clear = (not tail_strong and not tail_lex2 and o1[0] < suelo_poda
                         and max_top_sim < sem["strong_sim"])
            if win_clear or abs_clear:
                pool = [pool[i] for i in s1_idx]
                texts = [texts[i] for i in s1_idx]
                logits = l1
                med_override = med_est
                meta["rerank_tandas"] = 1
            else:
                l2 = [float(x) for x in rerank_pairs(rer, [(query, texts[i]) for i in s2_idx])]
                logits_full = [0.0] * m_pool
                for idx_i, sc in zip(s1_idx, l1):
                    logits_full[idx_i] = sc
                for idx_i, sc in zip(s2_idx, l2):
                    logits_full[idx_i] = sc
                logits = logits_full
        elif RERANK_DOS_TANDAS_ON and not rxs and not vigente and len(pool) > RERANK_TANDA1:
            # Idea 15: si en la primera tanda la mejor es alta y le saca margen a la segunda, no sigue.
            l1 = [float(x) for x in rerank_pairs(rer, [(query, t) for t in texts[:RERANK_TANDA1]])]
            o = sorted(l1, reverse=True)
            if o[0] >= rer["high"] and o[0] - o[1] >= RERANK_PARADA_MARGEN:
                pool, texts, logits = pool[:RERANK_TANDA1], texts[:RERANK_TANDA1], l1
                meta["rerank_tandas"] = 1
            else:
                logits = l1 + [float(x) for x in rerank_pairs(rer, [(query, t) for t in texts[RERANK_TANDA1:]])]
        else:
            logits = rerank_pairs(rer, [(query, t) for t in texts])
    except Exception as exc:
        meta["semantica"] = "error"
        meta["semantica_error"] = f"{type(exc).__name__}: {exc}"[:300]
        return lex
    # Proyecto pequeno (cabe entero en el pool: nada se filtro por similitud) con pool < 5: ni su mediana ni
    # medio - 1,0 dicen que es "destacar", y con medio - 1,0 pasaba cualquier candidato con nota media. La
    # referencia es la nota media fija del reranker (o la mediana real si es mayor): nota media + salto sobre
    # ella, o nota alta. En un proyecto grande un pool corto ya es evidencia (los demas no pasaron el filtro).
    n_docs = ctx.conn.execute("SELECT COUNT(*) FROM docs").fetchone()[0]
    if med_override is not None:
        med_logit = med_override
    elif len(logits) < 5 and n_docs <= RERANK_BUDGET:
        med_logit = max(rer["mid"], _mediana(logits) if len(logits) >= 3 else rer["mid"])
    else:
        med_logit = _mediana(logits) if len(logits) >= 3 else rer["mid"] - 1.0
    for logit, c, t in zip(logits, pool, texts):
        c.setdefault("origen", "vigente")
        c["score_sem"] = logit
        c["rer_gap"] = logit - med_logit
        c["rer_text"] = t
        c["chunk_sims"] = chunk_sims.get(c["id"], [])
        c.pop("vigente", None)
        c.pop("vigente_linea", None)
    # Multi-salto (1 enlace): si a uno de los 3 mejores le faltan palabras de la consulta y enlaza a otra nota
    # que las tiene, esa nota entra al pool puntuada con el nombre del puente delante. Solo se queda si gana al
    # puente: el dato vive en el destino.
    try:
        extra = _destinos_enlazados(ctx, pool, query, include_overturned)
        if extra:
            ex_texts = [f"{d['via_cabecera']}. {_rerank_passage(d, best_ord, terms, rxs)}" for d in extra]
            for logit, d, t in zip(rerank_pairs(rer, [(query, t) for t in ex_texts]), extra, ex_texts):
                d.update(origen="enlace", score_sem=logit, rer_gap=logit - med_logit, rer_text=t,
                         chunk_sims=chunk_sims.get(d["id"], []))
            for d in extra:
                previo = d.pop("_en_pool")
                if d["score_sem"] <= d["_puente_score"] or (previo is not None and d["score_sem"] <= previo["score_sem"]):
                    continue
                if previo is not None:
                    pool.remove(previo)
                pool.append(d)
    except Exception as exc:
        meta["semantica_error"] = f"{type(exc).__name__}: {exc}"[:300]
    if vigente:
        try:
            _lineas_vigentes(ctx, rer, query, pool, terms, med_logit)
        except Exception as exc:
            meta["semantica_error"] = f"{type(exc).__name__}: {exc}"[:300]
    # Evidencia exacta: la seccion contiene el codigo o la version de la consulta, o su par palabra + numero
    # ("paso 4"). Ordena a los aceptados y, con par, basta la nota media del reranker.
    estrictos = [i["rx"] for i in ids or [] if i["estricto"]]
    for c in pool:
        tf = fold(f"{c['title']} {c['section']} {c['body']}") if (estrictos or pares) else ""
        c["exacto"] = bool(tf) and all(rx.search(tf) for rx in estrictos) and (not pares or _tiene_par(tf, pares))
        # Ficha: la seccion cuyo titulo es el codigo o la version ("### 2.6.0 · 4 de agosto").
        c["ficha"] = c["exacto"] and bool(estrictos) and all(rx.search(fold(c["section"] or "")) for rx in estrictos)
        c["cubre"] = _token_hits(c, tokenize_query(query), ctx.syn, allow_prefix=True)[1] if c["exacto"] else 0
    # Para `ask --alt`: notas de todo el pool, para promediar un candidato entre formulaciones.
    meta["_rer"] = {"med": med_logit, "mid": rer["mid"],
                    "notas": {c["id"]: (c["score_sem"], c["rer_gap"]) for c in pool}}
    ranked = sorted(pool, key=lambda c: -c["score_sem"])
    toks = tokenize_query(query)
    for c in ranked[:5]:
        c["rer_cov"] = _token_hits(c, toks, ctx.syn, allow_prefix=True)[1] / max(1, len(toks))
    meta["rerank"] = [(c["id"], round(c["score_sem"], 3), round(c["rer_gap"], 3),
                       round(sim_by_id.get(c["id"], 0.0), 3), round(c["rer_cov"], 3)) for c in ranked[:5]]
    # El par palabra + numero ("paso 4") basta con la nota media. Un codigo o version, no: sin la nota que
    # contesta, otra que solo nombra la version ("2.6.0 publicada el...") tambien la contiene.
    toks_no_q = [t for t in toks if fold(t) not in _INTERROGATIVOS] if ID_ESTRICTO_POOL_ON and estrictos else []

    def _exacto_confirmado(c: dict) -> bool:
        if not (ID_ESTRICTO_POOL_ON and c["exacto"] and len(toks_no_q) >= 2):
            return False
        if c["score_sem"] < rer["mid"] + 0.35 or c["rer_gap"] < 0.35:
            return False
        return _token_hits(c, toks_no_q, ctx.syn, allow_prefix=True)[1] == len(toks_no_q)

    accepted = [c for c in ranked if rerank_accepts(rer, c["score_sem"], c["rer_gap"]) or c.get("vigente")
                or (c["exacto"] and pares and c["score_sem"] >= rer["mid"]) or _exacto_confirmado(c)]
    # Ola 5: en parafrasis/bilingue sin solape lexico (rer_cov <= 0,15), el cross-encoder penaliza el logit
    # ~0,5-0,7 puntos. Si bi-encoder y cross-encoder coinciden en el mismo #1 con margen claro sobre #2 y la
    # mediana real del pool (>= 3 candidatos), se acepta solo en banda VERIFICA (sujeto a validacion de tipo/premisa).
    if CONSENSO_PARAFRASIS_ON and not accepted and len(ranked) >= 3 and len(order) >= 2:
        c0 = ranked[0]
        if c0["id"] == order[0]["id"] and c0.get("rer_cov", 1.0) <= 0.15:
            s0_d = sim_by_id.get(c0["id"], 0.0)
            s1_d = sim_by_id.get(order[1]["id"], 0.0)
            z0 = (s0_d - mean) / std if n > 1 else 2.0
            if (s0_d >= 0.33 and (s0_d - s1_d) >= 0.08 and z0 >= 1.5
                    and c0["score_sem"] >= rer["mid"] - 0.75 and c0["rer_gap"] >= 0.50):
                c0["consenso_parafrasis"] = True
                accepted = [c0]
    # Con "ahora"/"actual" manda la linea vigente del estado; despues, lo que contiene el codigo o el par exacto.
    # Entre los exactos, el que cubre mas palabras de la consulta; a igualdad, la ficha del codigo.
    fuente = fuente_pedida(query) if FUENTE_ON else []
    accepted.sort(key=lambda c: (not (fuente and es_fuente(c, fuente)), not c.get("vigente"), not c["exacto"],
                                 -c["cubre"], not c["ficha"]))
    _seccion_sujeto(accepted, ranked, terms, rer["mid"])
    # Firme: nota alta, linea vigente o evidencia exacta. Lo aceptado solo por nota media + salto es zona gris:
    # `ask` le exige el tipo de dato que pide la consulta (version, cifra, fecha).
    for c in accepted:
        c["firme"] = c["score_sem"] >= rer["high"] or bool(c.get("vigente")) or c["exacto"]
        if FIRME_DOBLE_ON and c["firme"] and c["score_sem"] < rer["high"]:
            # Idea 6: el atajo sigue valiendo para elegir y validar el pasaje; la banda la decide `ask` con el tipo.
            c["atajo_firme"], c["atajo_mid"] = True, rer["mid"]
    # Rechazados con nota por encima del suelo (medio menos la distancia entre alto y medio, igual en cualquier
    # reranker): candidatos que `ask` puede ensenar como zona gris si se abstiene. Fijado antes de medir.
    suelo = rer["mid"] - (rer["high"] - rer["mid"])
    dentro = {id(c) for c in accepted}
    meta["_gris"] = [c for c in ranked if id(c) not in dentro and c["score_sem"] >= suelo]
    if TRAZA:
        tr_u = {k: rer[k] for k in ("high", "mid", "gap")}
        if "conformal_score_min" in rer:
            tr_u["conformal_score_min"] = rer["conformal_score_min"]
            tr_u["conformal_beta"] = rer.get("conformal_beta", 0.5)
        elif rer.get("name") in GATE_FIJO:
            tr_u["gate_fijo"] = GATE_FIJO[rer["name"]]
        meta["traza_umbrales"] = tr_u
        meta["traza_candidatos"] = [
            {"id": c["id"], "file": c["file"], "titulo": c["title"], "seccion": c["section"],
             "texto": (c["body"] or "")[:TRAZA_TEXTO], "rer_text": c.get("rer_text", ""),
             "logit": round(c["score_sem"], 4), "salto": round(c["rer_gap"], 4), "vigente": bool(c.get("vigente")),
             "exacto": bool(c["exacto"]), "aceptado": id(c) in dentro} for c in ranked[:TRAZA_CANDIDATOS]]
    if not accepted:
        meta["abstencion"] = "candidatos por debajo del umbral del reranker"
    return accepted


def _cabecera_en_consulta(c: dict, terms: set[str]) -> bool:
    """Todas las palabras del titulo de la seccion estan en la consulta ("Sede Centro", "Mutua Arrano")."""
    ws = {w for w in word_set(c["section"] or "") if w not in QUERY_STOPWORDS}
    raices = {_stem(t) for t in terms}
    return bool(ws) and all(w in terms or _stem(w) in raices for w in ws)


def _seccion_sujeto(accepted: list[dict], ranked: list[dict], terms: set[str], medio: float) -> None:
    """Desempate entre secciones de la misma nota: si la que la representa no tiene en su titulo lo que pide la
    consulta y una sola hermana con nota media del reranker si ("A que hora cierra la Sede Centro": seccion "Sede
    Centro" frente a "Horario de verano"), la hermana pasa delante. La seccion inicial (titulo = el de la nota) no
    cuenta: su titulo es el tema de toda la nota, no un sujeto. No toca los umbrales: la hermana sigue en zona
    gris si su nota no da para firme."""
    hechas: set[str] = set()
    for c in list(accepted):
        if c["kind"] != "nota" or c["file"] in hechas:
            continue
        hechas.add(c["file"])
        if c.get("vigente") or c["exacto"] or _cabecera_en_consulta(c, terms):
            continue
        h = [s for s in ranked if s["file"] == c["file"] and s is not c and s["score_sem"] >= medio
             and (s["section"] or "") != (s["title"] or "") and _cabecera_en_consulta(s, terms)]
        if len(h) == 1:
            if h[0] in accepted:
                accepted.remove(h[0])
            accepted.insert(accepted.index(c), h[0])


def ids_en_cuarentena(ctx: Ctx) -> frozenset:
    """F43: ids con `confianza = cuarentena` (columna del indice v6). Vacio si no hay ninguno, o si el indice es
    anterior a v6 (lectura sin reindexar): entonces la busqueda y `ask` salen igual que siempre. Recorrer `docs` cuesta
    ~5 ms con 5.000 secciones: se guarda en el contexto mientras no cambien la base (`db_id`) ni su `generation`."""
    try:
        clave = tuple(ctx.conn.execute(
            "SELECT key, value FROM meta WHERE key IN ('db_id', 'generation') ORDER BY key").fetchall())
        guardada = getattr(ctx, "_cuarentena_cache", None)
        if guardada is not None and guardada[0] == clave:
            return guardada[1]
        ids = frozenset(r[0] for r in ctx.conn.execute("SELECT id FROM docs WHERE confianza = 'cuarentena'"))
    except sqlite3.Error:
        return frozenset()
    if len(clave) == 2:  # sin generation no hay como saber si cambio: no se guarda
        ctx._cuarentena_cache = (clave, ids)
    return ids


def motivo_cuarentena(c: dict) -> str:
    """Marca de un documento en cuarentena: por que no es firme y como sacarlo de ella."""
    ref = c["id"] if c.get("kind") == "decision" else (c.get("file") or c["id"])
    return f"[CUARENTENA: en cuarentena, procedencia sin confirmar; confirma con `mem.py confirm {ref}`]"


def _cuarentena_sin_suplantar(ctx: Ctx, rows: list[dict]) -> list[dict]:
    """F43: un documento en cuarentena no suplanta a uno verificado que ya es firme. Los que van delante del primer
    verificado firme pasan justo detras de el; sin verificado firme, el orden no cambia (`ask` lo da como VERIFICA)."""
    j = next((k for k, c in enumerate(rows) if c.get("firme") and c["id"] not in ctx.cuarentena), 0)
    delante = [c for c in rows[:j] if c["id"] in ctx.cuarentena]
    if not delante:
        return rows
    return [c for c in rows[:j] if c["id"] not in ctx.cuarentena] + [rows[j]] + delante + rows[j + 1:]


def _overturned_successors(ctx: Ctx) -> dict[str, str]:
    rows = ctx.conn.execute("SELECT id, status, superseded_by FROM docs WHERE kind = 'decision'").fetchall()
    by_id = {r[0]: {"status": r[1], "superseded_by": r[2]} for r in rows}
    return {rid: _final_successor(by_id, rid) for rid, d in by_id.items() if d["status"] == "overturned"}


def cites_overturned(c: dict, over: dict[str, str]) -> bool:
    if c["kind"] == "decision" or not over:
        return False
    refs = set(DEC_REF_RE.findall(f"{c['title']} {c['description']} {c['section']} {c['body']}"))
    for r in refs:
        if r in over:
            succ = over[r]
            if succ and succ != r and succ in refs:
                continue
            return True
    return False


_FECHA_ISO_RE = _lre(r"(\d{4})-(\d{2})-(\d{2})")
_HEX_COMMIT_RE = _lre(r"^[0-9a-f]{7,40}$")


def _ymd_to_days(y: int, m: int, d: int) -> int:
    if not (1 <= m <= 12 and 1 <= d <= 31):
        raise ValueError("fecha invalida")
    md = (0, 31, 29 if (y % 4 == 0 and (y % 100 != 0 or y % 400 == 0)) else 28,
          31, 30, 31, 30, 31, 31, 30, 31, 30, 31)[m]
    if d > md:
        raise ValueError("fecha invalida")
    y -= m <= 2
    era = (y if y >= 0 else y - 399) // 400
    yoe = y - era * 400
    doy = (153 * (m + (9 if m <= 2 else -3)) + 2) // 5 + d - 1
    doe = yoe * 365 + yoe // 4 - yoe // 100 + doy
    return era * 146097 + doe - 719468


def days_since_date(date_str: str) -> int:
    m = _FECHA_ISO_RE.search(date_str or "")
    if not m:
        return 0
    try:
        d_doc = _ymd_to_days(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return 0
    now = time.localtime()
    return max(0, _ymd_to_days(now.tm_year, now.tm_mon, now.tm_mday) - d_doc)


def is_stale_in_git(code_repo: Path | None, verified_commit: str, ref_paths: list[str], cache: dict) -> bool:
    if code_repo is None or not verified_commit or not ref_paths:
        return False
    key = (verified_commit, tuple(ref_paths))
    if key in cache:
        return cache[key]
    vc_low = verified_commit.lower()
    head = cache.get("_head_sha")
    if head is None:
        head = _git_head_sha(code_repo)
        cache["_head_sha"] = head
    if head and _HEX_COMMIT_RE.match(vc_low) and head.startswith(vc_low):
        cache[key] = False
        return False
    disk_p: Path | None = None
    disk_entries: dict | None = None
    ekey = f"{vc_low}|" + "\x00".join(ref_paths)
    if head and _HEX_COMMIT_RE.match(vc_low) and (code_repo / "memoria" / ".mem").is_dir():
        disk_p = code_repo / "memoria" / ".mem" / "git-stale.json"
        if "_disk" not in cache:
            data = {}
            try:
                if disk_p.is_file():
                    raw = json.loads(disk_p.read_text(encoding="utf-8"))
                    if isinstance(raw, dict) and raw.get("head") == head and isinstance(raw.get("entries"), dict):
                        data = raw["entries"]
            except (OSError, ValueError):
                data = {}
            cache["_disk"] = data
        disk_entries = cache["_disk"]
        if ekey in disk_entries:
            val = bool(disk_entries[ekey])
            cache[key] = val
            return val
    out = git_cmd(code_repo, "rev-list", "--count", f"{verified_commit}..HEAD", "--", *ref_paths)
    val = bool(out.isdigit() and int(out) > 0)
    cache[key] = val
    if disk_p is not None and disk_entries is not None and out.isdigit():
        disk_entries[ekey] = val
        try:
            payload = json.dumps({"head": head, "entries": disk_entries}, ensure_ascii=False)
            tmp = disk_p.with_name(f".{disk_p.name}.{os.getpid()}.tmp")
            tmp.write_text(payload, encoding="utf-8")
            os.replace(tmp, disk_p)
        except OSError:
            pass
    return val


def _result_from(ctx: Ctx, c: dict, query_terms: list[str], score: float) -> dict:
    raw_refs = c["referenced_paths"]
    refs = json.loads(raw_refs) if raw_refs and raw_refs != "[]" else []
    stale_git = is_stale_in_git(ctx.code_repo, c["verified_commit"], refs, ctx.git_cache)
    age = days_since_date(c["confirmada"]) if (c["kind"] == "nota" and "historico" not in c["file"].lower()) else 0
    stale_age = age > DIAS_CADUCA
    src = c["description"]
    if not src and c["body"]:
        for bline in c["body"].splitlines():
            if _RESPONDE_A_RE.match(bline):
                continue
            bw = word_set(bline)
            if any(t in bw for t in query_terms):
                src = bline.strip()
                break
    src = (src or c["body"]).replace("\n", " ").strip()
    snippet = src[:SNIPPET_CHARS].rstrip() + ("..." if len(src) > SNIPPET_CHARS else "")
    en_cuarentena = c["id"] in ctx.cuarentena
    if en_cuarentena:
        snippet = f"{motivo_cuarentena(c)} {snippet}"  # visible en `search` (consola y MCP) sin tocar su formato
    out = {
        "id": c["id"], "kind": c["kind"], "file": c["file"], "title": c["title"], "section": c["section"],
        "snippet": snippet, "status": c["status"], "superseded_by": c["superseded_by"],
        "stale": stale_git or stale_age, "stale_git": stale_git, "stale_days": age if stale_age else 0,
        "cita_anulada": bool(c.get("cita_anulada")),
        "score": round(score, 3), "origen": c.get("origen", ""),
    }
    if en_cuarentena:
        out["cuarentena"] = True
    return out


def search_ctx(ctx: Ctx, query: str, limit: int = 5, include_overturned: bool = False,
               erratas: dict[str, str] | None = None) -> dict:
    """Busqueda completa. Devuelve {"results": [...], "meta": {...}, "cands": [...]}. `erratas` (palabra -> palabra
    del vocabulario) solo cambia la capa lexica: los modelos leen la consulta tal cual."""
    meta: dict = {"capa": "ninguna", "abstencion": None}
    ctx.cuarentena = ids_en_cuarentena(ctx)
    tokens = tokenize_query(query)
    meta["tokens"] = len(tokens)
    if len(query or "") > MAX_QUERY_CHARS:
        meta["aviso"] = f"consulta recortada a {MAX_QUERY_CHARS} caracteres"
    if not tokens:
        meta["abstencion"] = "consulta vacia"
        return {"results": [], "meta": meta, "cands": [], "ids": []}
    # Codigo o version exactos que no salen en ningun documento activo: la memoria no tiene ese dato, aunque
    # haya filas de otros codigos o versiones del mismo tema. Se abstiene sin cargar modelos.
    id_docs, faltan = [], []
    for ident in identificadores(query):
        docs = _docs_con_id(ctx, ident, include_overturned)
        if docs:
            if ident.get("prefijo_espacio"):
                ident = dict(ident, estricto=True)
            id_docs.append((ident, docs))
        elif ident["estricto"]:
            faltan.append(ident["texto"])
        elif IDENT_ESPACIO_ON and ident.get("prefijo_espacio") and _prefijo_es_codigo_corpus(
                ctx, ident["prefijo_espacio"], include_overturned):
            faltan.append(ident["texto"])
    if faltan:
        meta["abstencion"] = f"la memoria no menciona nunca '{', '.join(faltan)}'"
        return {"results": [], "meta": meta, "cands": [], "ids": []}
    ids = [i for i, _ in id_docs]
    lex_tokens = tokens_clave(ctx, list(dict.fromkeys(erratas.get(fold(t), t) for t in tokens)) if erratas else tokens)
    if lex_tokens != tokens:
        meta["tokens_lexicos"] = len(lex_tokens)
    lex = lexical_stage(ctx, lex_tokens, limit, include_overturned, meta)
    if id_docs:
        lex = _con_identificadores(ctx, lex, id_docs, lex_tokens)
    for c in lex:
        c["_rank"] = _lexical_rank(c)
    valid = sorted((c for c in lex if c["valido"]), key=lambda c: -c["_rank"])
    # Los parciales que contienen el codigo o la version de la consulta van delante: asi entran al pool.
    partial = sorted((c for c in lex if not c["valido"]),
                     key=lambda c: (not c.get("con_id"), c.get("id_prio", 9), -c["_rank"]))
    lex = valid + partial
    if valid and _tiene_codigo(query, tokens):
        # Camino rapido solo para identificadores exactos (id, codigo, matricula, version) que casan con
        # todas las palabras: no hace falta cargar modelos para saber que es ese documento. Solo los validos:
        # un parcial no casa con todas las palabras y no tiene esa evidencia.
        rows = valid
        for c in rows:
            c["firme"] = True
        meta["ruta"] = "codigo"
        if FIRME_DOBLE_ON and len(valid) > 1 and not _es_ficha(valid[0], ids):
            # Idea 6: varias secciones con el codigo y ninguna es su ficha: el reranker puntua las 4 primeras (el
            # orden no cambia); la banda FIRME necesita nota alta, o nota media y el tipo de dato pedido.
            _puntuar_codigo(ctx, query, valid[:4], ids, meta)
    else:
        rows = semantic_stage(ctx, query, lex, limit, include_overturned, meta, ids)
    for c in rows:
        # Sin reranker no hay nota que diga "firme": solo la evidencia exacta del codigo o la version de la
        # consulta (o, en `ask`, la entidad nombrada en el pasaje). Lo demas sale como VERIFICA.
        c.setdefault("firme", bool(c.get("con_id")) and bool(ids))
    if rows and not include_overturned:
        # Una nota caducada ([REVISAR] por antiguedad) no gana a ningun candidato aceptado mas reciente del mismo
        # tema (estado, pendientes, decisiones o una nota confirmada despues), aunque este solo en zona VERIFICA:
        # el valor viejo no se cuela delante del actual.
        viejas = [c for c in rows if _nota_caducada(c)]
        if VIGENTE_CADUCA_ON and viejas and rows[0] is viejas[0] and meta.get("_rer"):
            # Idea 5: un estado o pendientes del tema con nota >= media (aunque no aceptado) va delante de la
            # nota caducada que encabeza: el valor viejo no se cuela delante del vigente.
            medio = meta["_rer"].get("mid", float("inf"))
            vig = [g for g in meta.get("_gris") or [] if g["kind"] in ("estado", "pendiente")
                   and g.get("score_sem", float("-inf")) >= medio]
            if vig:
                meta["_gris"] = [g for g in meta["_gris"] if g is not vig[0]]
                vig[0]["firme"] = False
                rows = [vig[0]] + rows
        if viejas and rows[0] is viejas[0]:
            f_vieja = _fecha_confirmada(viejas[0])
            if any(c["kind"] in ("estado", "pendiente", "decision")
                   or (c["kind"] == "nota" and _fecha_confirmada(c) > f_vieja)
                   for c in rows if c not in viejas):
                rows = [c for c in rows if c not in viejas] + viejas
    if not include_overturned and rows:
        # Una nota que cita una decision anulada puede seguir vigente en lo demas: no se oculta,
        # se marca [REVISAR] y pasa detras de las que no citan ninguna anulada.
        over = _overturned_successors(ctx)
        for c in rows:
            c["cita_anulada"] = cites_overturned(c, over)
        rows = [c for c in rows if not c["cita_anulada"]] + [c for c in rows if c["cita_anulada"]]
    if ctx.cuarentena and rows:
        rows = _cuarentena_sin_suplantar(ctx, rows)
    deduped, overflow, seen_files = [], [], {}
    has_notes = any(c["kind"] == "nota" for c in rows)
    dec_count = 0
    for c in rows:
        if c["kind"] == "nota":
            if c["file"] in seen_files:
                # Otra seccion de una nota que ya esta en la lista: no sale como resultado, pero queda de reserva
                # (en su orden) por si la primera no pasa la validacion del pasaje de `ask`.
                reservas = seen_files[c["file"]].setdefault("reservas", [])
                if len(reservas) < SECCION_RESERVAS:
                    reservas.append(c)
                continue
            seen_files[c["file"]] = c
            c["reservas"] = []
            deduped.append(c)
        elif c["kind"] == "decision" and has_notes and dec_count >= 2:
            overflow.append(c)
        else:
            dec_count += c["kind"] == "decision"
            deduped.append(c)
    if HERMANAS_EVIDENCIA_ON and meta.get("_rer") and meta.get("_gris"):
        # Idea 13: otras secciones de la misma nota con nota >= medio, aunque el reranker no las aceptara, se
        # prueban como reservas (`ask` les exige el tipo de dato: no son firmes).
        medio = meta["_rer"]["mid"]
        for c in deduped:
            if c["kind"] != "nota":
                continue
            res_c = c.setdefault("reservas", [])
            ya = {c["id"]} | {r["id"] for r in res_c}
            for g in meta["_gris"]:
                if len(res_c) >= SECCION_RESERVAS:
                    break
                if g["file"] == c["file"] and g["id"] not in ya and g.get("score_sem", float("-inf")) >= medio:
                    res_c.append(g)
                    ya.add(g["id"])
    final = (deduped + overflow)[:limit]
    origins = {c.get("origen") for c in final}
    if not final:
        meta["capa"] = "ninguna"
        if not meta["abstencion"]:
            meta["abstencion"] = "sin coincidencias" + ("" if "semantica" in meta else " lexicas")
    elif "rerank" in meta or ("semantica" in origins and any(c.get("origen") != "semantica" for c in final)):
        meta["capa"] = "hibrida"  # el reranker ordeno el pool hibrido
    elif "semantica" in origins:
        meta["capa"] = "semantica"
    elif any(c.get("valido") for c in final):
        meta["capa"] = "lexica"
    else:
        meta["capa"] = "lexica-parcial"
    terms = [fold(t) for t in tokens]
    results = [_result_from(ctx, c, terms, c.get("score_sem", c.get("_rank", 0.0))) for c in final]
    return {"results": results, "meta": meta, "cands": final, "ids": ids}


_FUENTE_RE = _lre(r"\b(?:segun|de acuerdo con|conforme a|according to)\s+(.+)$")
_FUENTE_VACIAS = frozenset({"el", "la", "los", "las", "lo", "del", "de", "la", "nuestra", "nuestro", "su", "sus", "the",
                            "a", "an", "our", "of"})


def fuente_pedida(query: str) -> list[str]:
    """Idea 4: palabras de la fuente que nombra la consulta ("segun la agenda de tarifas" -> agenda, tarifas)."""
    m = _FUENTE_RE.search(fold(query))
    if not m:
        return []
    ws = [w for w in WORD_RE.findall(re.split(r"[,;?]", m.group(1))[0]) if w not in _FUENTE_VACIAS]
    return ws[:3]


def es_fuente(c: dict, fuente: list[str]) -> bool:
    """El archivo o el titulo del candidato es la fuente pedida (todas sus palabras, con plural)."""
    ws = word_set(f"{c.get('file', '')} {c.get('title', '')} {c.get('fuente', '')}".replace("-", " ").replace("_", " "))
    raices = {_stem(w) for w in ws}
    return all(w in ws or _stem(w) in raices for w in fuente)


def _es_ficha(c: dict, ids: list[dict]) -> bool:
    return bool(ids) and all(i["rx"].search(fold(f"{c['title']} {c['section']}")) for i in ids)


def _puntuar_codigo(ctx: Ctx, query: str, cs: list[dict], ids: list[dict], meta: dict) -> None:
    """Idea 6: nota del reranker para las secciones del camino de codigo, sin cambiar su orden."""
    rer = get_reranker_ctx(ctx.cfg)
    if rer is None:
        return
    try:
        rer = _aplicar_umbrales_conformal(ctx, rer)
        q = consulta_modelo(query)
        terms = _query_terms(tokenize_query(q), ctx.syn)
        texts = [_rerank_passage(c, {}, terms, [i["rx"] for i in ids]) for c in cs]
        logits = rerank_pairs(rer, [(q, t) for t in texts])
    except Exception as exc:
        meta["semantica_error"] = f"{type(exc).__name__}: {exc}"[:300]
        return
    for c, t, logit in zip(cs, texts, logits):
        c.update(score_sem=logit, rer_text=t, rer_gap=0.0)
        if logit < rer["high"]:
            c["atajo_firme"], c["atajo_mid"] = True, rer["mid"]


def _fecha_confirmada(c: dict) -> str:
    m = re.search(r"\d{4}-\d{2}-\d{2}", c.get("confirmada") or "")
    return m.group(0) if m else ""


def _nota_caducada(c: dict) -> bool:
    return (c["kind"] == "nota" and "historico" not in c["file"].lower()
            and days_since_date(c["confirmada"]) > DIAS_CADUCA if c["confirmada"] else False)


def _con_identificadores(ctx: Ctx, lex: list[dict], id_docs: list[tuple[dict, list[dict]]], tokens: list[str]) -> list[dict]:
    """Anade al lexico las secciones que contienen el codigo o la version de la consulta (primero las que lo
    llevan en el titulo, despues por BM25) y marca `con_id` las que los contienen todos."""
    by_id = {c["id"]: c for c in lex}
    for ident, docs in id_docs:
        # Primero la ficha del codigo (en el titulo), luego su fila de tabla, luego el resto por BM25.
        docs = sorted(docs, key=lambda r: (not ident["rx"].search(fold(f"{r['title']} {r['section']}")),
                                           not any(ln.lstrip().startswith("|") and ident["rx"].search(fold(ln))
                                                   for ln in (r["body"] or "").splitlines()), r["bm25"]))
        for k, r in enumerate(docs[:8 if ID_ESTRICTO_POOL_ON else 4]):
            if r["id"] in by_id:
                by_id[r["id"]]["id_prio"] = min(k, by_id[r["id"]].get("id_prio", k))
                continue
            by_id[r["id"]] = r
            r["id_prio"] = k
            pts, cov = _token_hits(r, tokens, ctx.syn, allow_prefix=True)
            r.update(origen="identificador", lex_hits=pts, lex_codigo=pts > cov, valido=cov == len(tokens))
            if r["kind"] in ("estado", "pendiente"):
                r["seccion_tema"] = False
            lex.append(r)
    for c in lex:
        texto = fold(f"{c['title']} {c['description']} {c['section']} {c['body']}")
        c["con_id"] = all(i["rx"].search(texto) for i, _ in id_docs)
    return lex


def _ejecutar_con_indice_sano(root: Path, fn):
    """Ejecuta `fn(ctx)` y si salta sqlite3.DatabaseError por corrupcion interior (p.ej. FTS5),
    reconstruye index.sqlite desde cero y reintenta una sola vez."""
    try:
        with Ctx(root) as ctx:
            return fn(ctx)
    except sqlite3.DatabaseError:
        root_r = root.resolve()
        with lock_for(root_r, "index", timeout=30):
            _reset_corrupt_index(index_path(root_r))
        with Ctx(root_r) as ctx:
            return fn(ctx)


def search_docs(root: Path, query: str, limit: int = 5, include_overturned: bool = False, meta_out: dict | None = None) -> list[dict]:
    t0 = time.perf_counter()

    def _run(ctx: Ctx) -> dict:
        erratas = corregir_erratas(ctx, query)
        res = search_ctx(ctx, query, limit, include_overturned, erratas)
        if erratas:
            res["meta"]["erratas"] = erratas
        return res

    res = _ejecutar_con_indice_sano(root, _run)
    res["meta"].pop("_rer", None)
    res["meta"].pop("_gris", None)
    if meta_out is not None:
        meta_out.update(res["meta"])
    log_query(root, "search", query, len(res["results"]), (time.perf_counter() - t0) * 1000.0, res["meta"]["capa"])
    return res["results"]


