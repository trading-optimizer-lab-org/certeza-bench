# =====================================================================
# INDICE SQLITE FTS5
# =====================================================================
DOC_COLS = (
    "id", "kind", "file", "title", "description", "section", "body", "status",
    "superseded_by", "verified_commit", "referenced_paths", "confirmada",
)
DOC_SELECT = ", ".join(f"d.{c}" for c in DOC_COLS)


def index_path(root: Path) -> Path:
    return mem_dir(root) / "index.sqlite"


def _reset_corrupt_index(db_path: Path) -> None:
    """Elimina index.sqlite y sus ficheros WAL/SHM corruptos para reconstruirlo desde cero."""
    for suffix in ("", "-wal", "-shm"):
        p = db_path if not suffix else db_path.with_name(db_path.name + suffix)
        for intento in range(10):
            try:
                p.unlink(missing_ok=True)
                break
            except PermissionError:
                if intento == 9:
                    raise
                time.sleep(0.05)
    vc = globals().get("_VEC_CACHE")
    if isinstance(vc, dict):
        for k in [k for k in list(vc) if k[0] == str(db_path)]:
            vc.pop(k, None)


def connect(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=15, isolation_level=None)
    try:
        conn.execute("PRAGMA busy_timeout=15000")
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA cache_size=-512")
    except BaseException:
        conn.close()
        raise
    return conn


def _sqlite_ro_uri(db_path: Path, immutable: bool = False) -> str:
    """Construye URI file:/// para SQLite sin importar urllib.parse ni hacer resolve() salvo caracteres especiales."""
    s = str(db_path)
    if "%" in s or "?" in s or "#" in s or not os.path.isabs(s):
        base = db_path.resolve().as_uri()
    else:
        s_fwd = s.replace("\\", "/")
        base = f"file:///{s_fwd}" if not s_fwd.startswith("/") else f"file://{s_fwd}"
    return base + ("?mode=ro&immutable=1" if immutable else "?mode=ro")


def connect_ro(db_path: Path) -> sqlite3.Connection:
    """Abre index.sqlite en modo estrictamente solo lectura (sin WAL ni escrituras ni candados).
    Si no existe -wal con datos pendientes, usa immutable=1 (evita crear/limpiar -shm en disco)."""
    wal_p = Path(str(db_path) + "-wal")
    use_imm = False
    try:
        use_imm = not wal_p.exists() or wal_p.stat().st_size == 0
    except OSError:
        use_imm = False
    uri = _sqlite_ro_uri(db_path, immutable=use_imm)
    conn = sqlite3.connect(uri, uri=True, timeout=15, isolation_level=None)
    try:
        if not use_imm:
            conn.execute("PRAGMA busy_timeout=15000")
            conn.execute("PRAGMA query_only=ON")
        conn.execute("PRAGMA cache_size=-512")
    except BaseException:
        conn.close()
        raise
    return conn


_SCHEMA = [
    "CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)",
    "CREATE TABLE files (path TEXT PRIMARY KEY, mtime_ns INTEGER NOT NULL, size INTEGER NOT NULL, sha256 TEXT NOT NULL)",
    """CREATE TABLE docs (
        id TEXT PRIMARY KEY, kind TEXT NOT NULL, file TEXT NOT NULL, ord INTEGER NOT NULL,
        title TEXT NOT NULL, description TEXT NOT NULL, section TEXT NOT NULL, body TEXT NOT NULL,
        status TEXT NOT NULL, superseded_by TEXT NOT NULL, verified_commit TEXT NOT NULL,
        referenced_paths TEXT NOT NULL, confirmada TEXT NOT NULL, fuente TEXT NOT NULL,
        sem_hash TEXT NOT NULL, sem_ok INTEGER NOT NULL,
        confianza TEXT NOT NULL DEFAULT 'verificada', canal TEXT NOT NULL DEFAULT '',
        capa TEXT NOT NULL DEFAULT '')""",
    "CREATE INDEX docs_file ON docs(file)",
    "CREATE VIRTUAL TABLE docs_fts USING fts5(id UNINDEXED, title, description, section, body, tokenize='unicode61')",
    "CREATE TABLE doc_paths (path TEXT NOT NULL, id TEXT NOT NULL)",
    "CREATE INDEX doc_paths_path ON doc_paths(path)",
]
# Un vector por trozo (ord 0, 1, ...) de cada seccion (WITHOUT ROWID elimina indice secundario duplicado).
_VEC_SCHEMA = [
    "CREATE TABLE docs_vec (id TEXT NOT NULL, ord INTEGER NOT NULL, text_hash TEXT NOT NULL, vec BLOB NOT NULL, "
    "PRIMARY KEY (id, ord)) WITHOUT ROWID",
]
_SCHEMA += _VEC_SCHEMA
_LINKS_SCHEMA = [
    "CREATE TABLE doc_links (src_id TEXT NOT NULL, dst_target TEXT NOT NULL, kind TEXT NOT NULL)",
    "CREATE INDEX doc_links_src ON doc_links(src_id)",
    "CREATE INDEX doc_links_dst ON doc_links(dst_target)",
]
_SCHEMA += _LINKS_SCHEMA
_OLD_TABLES = ("meta", "files", "file_hashes", "docs", "docs_fts", "doc_paths", "docs_vec", "doc_links")
# v6 (docs/esquema-registros.md): procedencia fuera del texto indexado, en columnas propias de docs.
_V6_COLUMNAS = {
    "confianza": "ALTER TABLE docs ADD COLUMN confianza TEXT NOT NULL DEFAULT 'verificada'",
    "canal": "ALTER TABLE docs ADD COLUMN canal TEXT NOT NULL DEFAULT ''",
    "capa": "ALTER TABLE docs ADD COLUMN capa TEXT NOT NULL DEFAULT ''",
}


def _migrar_indice_v6(conn: sqlite3.Connection) -> None:
    """5 -> 6 dentro de la transaccion de ensure_schema: anade las columnas que falten (idempotente) y marca todo
    para releer, asi se rellenan con lo que dicen los archivos."""
    tiene = {fila[1] for fila in conn.execute("PRAGMA table_info(docs)")}
    for col, stmt in _V6_COLUMNAS.items():
        if col not in tiene:
            conn.execute(stmt)
    conn.execute("UPDATE files SET mtime_ns = -1, size = -1, sha256 = ''")


def _ruta_base(conn: sqlite3.Connection) -> str:
    """Archivo de la base principal de `conn` ('' si es :memory: o temporal)."""
    for fila in conn.execute("PRAGMA database_list").fetchall():
        if fila[1] == "main":
            return fila[2] or ""
    return ""


def _copia_previa_migracion(conn: sqlite3.Connection) -> Path | None:
    """Copia el indice antes de migrarlo (API de copia de SQLite: incluye lo que aun esta en el WAL)."""
    ruta = _ruta_base(conn)
    if not ruta:
        return None
    copia = Path(f"{ruta}.v{conn.execute('PRAGMA user_version').fetchone()[0]}-{os.getpid()}.bak")
    destino = sqlite3.connect(str(copia))
    try:
        conn.backup(destino)
    finally:
        destino.close()
    return copia


def _restaurar_copia(conn: sqlite3.Connection, copia: Path) -> None:
    origen = sqlite3.connect(str(copia))
    try:
        origen.backup(conn)
    finally:
        origen.close()


def ensure_schema(conn: sqlite3.Connection) -> None:
    if conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION:
        return
    previa = conn.execute("PRAGMA user_version").fetchone()[0]
    # Antes de migrar en caliente se copia el indice; si la migracion falla a mitad, se restaura tal cual estaba.
    copia = _copia_previa_migracion(conn) if previa in (3, 4, 5) else None
    conn.execute("BEGIN IMMEDIATE")
    try:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if version in (3, 4, 5):
            # En caliente: 3 -> 4 anade doc_links; 4 -> 5 pasa a un vector por trozo; 5 -> 6 anade confianza, canal
            # y capa. Se conservan las filas de files con huella invalida: el siguiente indexado relee todo (enlaces,
            # huellas y columnas nuevas), sigue detectando los archivos borrados y los vectores se recalculan por
            # trozos al buscar.
            if version == 3:
                conn.execute("DROP TABLE IF EXISTS doc_links")
                for stmt in _LINKS_SCHEMA:
                    conn.execute(stmt)
            if version in (3, 4):
                conn.execute("DROP TABLE IF EXISTS docs_vec")
                for stmt in _VEC_SCHEMA:
                    conn.execute(stmt)
            _migrar_indice_v6(conn)
            conn.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
        elif version != SCHEMA_VERSION:
            import secrets

            for t in _OLD_TABLES:
                conn.execute(f"DROP TABLE IF EXISTS {t}")
            for stmt in _SCHEMA:
                conn.execute(stmt)
            conn.execute("INSERT INTO meta VALUES ('generation', '0')")
            conn.execute("INSERT INTO meta VALUES ('db_id', ?)", (secrets.token_hex(16),))
            conn.execute("INSERT INTO meta VALUES ('fts_rowid_sync', '1')")
            conn.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
        conn.execute("COMMIT")
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        if copia is not None:
            _restaurar_copia(conn, copia)
            copia.unlink(missing_ok=True)
        raise
    if copia is not None:
        copia.unlink(missing_ok=True)


def parse_frontmatter(text: str) -> tuple[dict, str]:
    """Encabezado YAML sencillo: `clave: valor` por linea. Propiedades de Obsidian (F11): una lista en bloque
    (`tags:` y debajo `  - a`) queda como "a, b" y un texto en bloque (`description: >` o `|`) como una linea; sus
    lineas hijas nunca se leen como claves sueltas. Lo que no tenga esa forma se lee como siempre."""
    meta: dict = {}
    body = text.lstrip("\ufeff")
    if body.startswith("---"):
        parts = re.split(r"^---\s*$", body, maxsplit=2, flags=re.M)
        if len(parts) == 3:
            fm, body = parts[1], parts[2].lstrip("\r\n")
            bloque: tuple[str, str, list[str]] | None = None  # (clave, "lista" | "texto", lineas hijas)

            def cerrar() -> None:
                clave, modo, hijas = bloque
                if modo == "texto":
                    if hijas:
                        meta[clave] = " ".join(hijas)
                    return
                items = [h[1:].strip().strip("\"'") for h in hijas if h.startswith("-")]
                items = [i for i in items if i]
                if items:
                    meta[clave] = ", ".join(items)

            for line in fm.splitlines():
                if bloque is not None:
                    s = line.strip()
                    if not s or line[:1] in " \t" or (bloque[1] == "lista" and s.startswith("-")):
                        if s:
                            bloque[2].append(s)
                        continue
                    cerrar()
                    bloque = None
                m = re.match(r"^\s*([A-Za-z0-9_-]+)\s*:\s*(.*?)\s*$", line)
                if not m:
                    continue
                if not m.group(2):
                    bloque = (m.group(1).strip(), "lista", [])
                elif re.fullmatch(r"[|>][+-]?", m.group(2)):
                    bloque = (m.group(1).strip(), "texto", [])
                else:
                    meta[m.group(1).strip()] = m.group(2).strip().strip("\"'")
            if bloque is not None:
                cerrar()
    return meta, body


# Sintaxis de Obsidian (F11) en el texto legible de vectores y reranker: [[nota|Alias]] -> Alias,
# [[nota#Seccion]] -> nota > Seccion y "> [!note] Titulo" -> "> Titulo". El indice lexico guarda el texto tal cual
# (destino y alias se buscan los dos) y una nota sin esta sintaxis sale identica.
_OBS_ALIAS_RE = _lre(r"\[\[([^\[\]\n|]*?)\\?\|([^\[\]\n]+?)\]\]")
_OBS_SECCION_RE = _lre(r"\[\[([^\[\]\n|#]*)#\^?([^\[\]\n|#]+)\]\]")
_OBS_CALLOUT_RE = _lre(r"(?m)^([ \t]*(?:>[ \t]*)+)\[!([A-Za-z][\w-]*)\][+-]?[ \t]*(.*)$")


def obsidian_legible(text: str) -> str:
    if not text or ("[[" not in text and "[!" not in text):
        return text
    text = _OBS_ALIAS_RE.sub(lambda m: m.group(2).strip(), text)
    text = _OBS_SECCION_RE.sub(lambda m: f"{m.group(1).strip()} > {m.group(2).strip()}" if m.group(1).strip()
                               else m.group(2).strip(), text)
    return _OBS_CALLOUT_RE.sub(lambda m: m.group(1) + (m.group(3).strip() or m.group(2).lower()), text)


def _obsidian_fts_extra(meta: dict) -> str:
    """Alias y etiquetas de las propiedades de Obsidian: entran en la columna de titulo del indice lexico (no en el
    cuerpo ni en el titulo que se muestra). Vacio si la nota no las tiene."""
    partes = []
    for clave in ("aliases", "alias", "tags", "tag"):
        v = (meta.get(clave) or "").strip()
        if v.startswith("[") and v.endswith("]"):
            v = v[1:-1]
        partes += [x.strip().strip("\"'").lstrip("#") for x in v.split(",") if x.strip()]
    return " ".join(p for p in partes if p)


def split_markdown_sections(body: str, default_title: str) -> list[tuple[str, str]]:
    sections: list[tuple[str, str]] = []
    cur_title, cur_lines = default_title, []
    for line in body.splitlines():
        m = re.match(r"^(#{2,3})\s+(.+?)\s*$", line)
        if m:
            if any(l.strip() for l in cur_lines):
                sections.append((cur_title, "\n".join(cur_lines).strip()))
            cur_title, cur_lines = m.group(2).strip(), []
        else:
            cur_lines.append(line)
    if any(l.strip() for l in cur_lines):
        sections.append((cur_title, "\n".join(cur_lines).strip()))
    return sections or [(default_title, body.strip())]


def clean_passage(title: str, desc: str, sec: str, body: str, max_body: int = 600) -> str:
    """Texto limpio de una seccion (sin sintaxis markdown) para embeddings y reranker."""
    t_clean = re.sub(r"[-_]+", " ", title or "").strip()
    s_clean = re.sub(r"[-_]+", " ", sec or "").strip()
    parts = [p for p in (t_clean, (desc or "").strip()) if p]
    if s_clean and s_clean.lower() != t_clean.lower():
        parts.append(s_clean)
    b_clean = re.sub(r"\s+", " ", re.sub(r"[#*`|]+", " ", obsidian_legible((body or "")[:max_body]))).strip()
    if b_clean:
        parts.append(b_clean)
    return ". ".join(parts)


SEM_MIN_CONTENT_CHARS = 24  # regla explicita: secciones con menos contenido no entran en la capa semantica
# Troceo para la capa semantica: cada trozo cabe en los 160 tokens del modelo junto a su contexto
# (titulo, descripcion y seccion). El solape evita partir en dos la frase que contiene el dato.
SEM_CHUNK_CHARS = 450
SEM_CHUNK_OVERLAP = 90
SEM_PREFIX_CHARS = 140
SEM_CHUNK_VERSION = "t1"  # junto con los tamanos de troceo forma la huella de los vectores (_vec_key)


def _sem_prefix(title: str, desc: str, sec: str) -> str:
    pre = clean_passage(title, desc, sec, "")
    if len(pre) <= SEM_PREFIX_CHARS:
        return pre
    return pre[:SEM_PREFIX_CHARS].rsplit(" ", 1)[0]


def chunk_body(text: str, size: int = SEM_CHUNK_CHARS, overlap: int = SEM_CHUNK_OVERLAP) -> list[str]:
    """Trozos de ~size caracteres que cubren todo el texto, con solape y cortados en frase o palabra."""
    text = text.strip()
    if len(text) <= size:
        return [text] if text else []
    out, start, n = [], 0, len(text)
    while start < n:
        end = min(n, start + size)
        if end < n:
            cut = max(text.rfind(". ", start + size * 2 // 3, end), text.rfind("; ", start + size * 2 // 3, end))
            if cut > start:
                end = cut + 1
            else:
                sp = text.rfind(" ", start + size // 2, end)
                end = sp if sp > start else end
        out.append(text[start:end].strip())
        if end >= n:
            break
        # El siguiente trozo empieza en frase completa si la hay dentro del solape; si no, en palabra completa.
        cands = [i for i in (text.find(". ", end - overlap, end), text.find("; ", end - overlap, end)) if i >= 0]
        fs = min(cands) if cands else -1
        sp = text.find(" ", end - overlap, end)
        start = fs + 2 if fs >= 0 else (sp + 1 if sp >= 0 else end - overlap)
    return [c for c in out if c]


# Doc2Query en escritura: "Responde a: <preguntas o alias>" (linea del cuerpo, campo responde_a de la cabecera de una
# nota o --responde-a de decide). Entra en el indice lexico y delante de cada trozo vectorial; nunca sale como pasaje.
# Blancos sin salto de linea (`[^\S\n]`: espacio, tabulador, \r de CRLF, NBSP...): la expresion nunca cruza lineas,
# no tiene dos cuantificadores que se disputen los mismos caracteres y el valor (desde el primer caracter visible hasta
# el ultimo de la linea) se lee sin retroceso: tiempo lineal. Con `\s` y re.M era cubica: 3.000 saltos de linea, 139 s
# (H7). En una sola linea acepta y captura lo mismo que aquella version salvo un valor vacio (solo blancos o
# asteriscos tras los dos puntos), que ahora captura "" en vez de su ultimo blanco.
_RESPONDE_A_RE = _lre(r"^[^\S\n]*(?:[-*+][^\S\n]*)?(?:\*+[^\S\n]*)?(?:responde a|answers to)[^\S\n]*"
                            r"(?:\*+[^\S\n]*)?:(?=[^\n])[^\S\n]*(?:\*+[^\S\n]*)?(\S(?:[^\S\n]*\S)*)?[^\S\n]*$",
                            re.I | re.M)
RESPONDE_A_CHARS = 200


def responde_a(body: str) -> tuple[str, str]:
    """(preguntas de las lineas "Responde a:" unidas, cuerpo sin esas lineas)."""
    found = _RESPONDE_A_RE.findall(body or "")
    if not found:
        return "", body or ""
    return " | ".join(f.strip("* ") for f in found), _RESPONDE_A_RE.sub("", body).strip()


def _prefijo(title: str, desc: str, sec: str, ra: str) -> str:
    pre = _sem_prefix(title, desc, sec)
    if not ra:
        return pre
    ra = f"Responde a: {_cut_words(ra, RESPONDE_A_CHARS)}"
    return f"{pre}. {ra}" if pre else ra


def chunk_texts(title: str, desc: str, sec: str, body: str) -> list[str]:
    """Textos que se vectorizan de una seccion: cada trozo del cuerpo con su contexto (y su "Responde a:") delante."""
    ra, body = responde_a(body)
    pre = _prefijo(title, desc, sec, ra)
    b_clean = re.sub(r"\s+", " ", re.sub(r"[#*`|]+", " ", obsidian_legible(body or ""))).strip()
    chunks = chunk_body(b_clean)
    if not chunks:
        return [pre] if pre else []
    return [f"{pre}. {c}" if pre else c for c in chunks]


def _sem_fields(kind: str, title: str, desc: str, sec: str, body: str) -> tuple[str, int]:
    import hashlib

    material = "\x1f".join((SEM_CHUNK_VERSION, title or "", desc or "", sec or "", body or ""))
    if obsidian_legible(body or "") != (body or ""):
        material += "\x1fobsidian"  # su texto vectorial cambio con F11: vectores nuevos (el resto, la misma huella)
    content = re.sub(r"[#*`|\-\s]+", " ", f"{desc} {body}").strip()
    ok = 1 if (kind == "decision" or len(content) >= SEM_MIN_CONTENT_CHARS) else 0
    return hashlib.sha256(material.encode("utf-8")).hexdigest()[:16], ok


OBSIDIAN_IGNORADAS = frozenset({".obsidian", ".trash"})


def _index_sources_con_stats(root: Path, cfg: dict) -> tuple[list[tuple[str, Path, str, int, int]], list[str]]:
    """Archivos que entran en el indice con (rel, path, kind, mtime_ns, size) en 1 solo recorrido os.scandir."""
    mem = root / "memoria"
    out: list[tuple[str, Path, str, int, int]] = []
    seen: set[str] = set()

    def add_stat(rel: str, p: Path, kind: str, mtime_ns: int, size: int) -> None:
        if rel not in seen:
            seen.add(rel)
            out.append((rel, p, kind, mtime_ns, size))

    def add_file(p: Path, rel: str, kind: str) -> None:
        if rel in seen:
            return
        try:
            st = p.stat()
        except OSError:
            return
        if not os.path.isfile(p):
            return
        add_stat(rel, p, kind, st.st_mtime_ns, st.st_size)

    notas = mem / "notas"
    try:
        with os.scandir(notas) as it:
            entradas = [e for e in it if e.name.endswith(".md") and e.name != "MEMORY.md" and e.is_file()]
        entradas.sort(key=lambda e: e.name)
        for e in entradas:
            try:
                st = e.stat()
                add_stat(f"memoria/notas/{e.name}", Path(e.path), "nota", st.st_mtime_ns, st.st_size)
            except OSError:
                pass
    except OSError:
        pass

    # Un solo scandir sobre memoria/ para decisiones.jsonl, lecciones.md, pendientes.md y estado*.md.
    mem_estados: list[tuple[str, Path, int, int]] = []
    mem_fijos: dict[str, tuple[Path, int, int]] = {}
    has_docs_dir = False
    try:
        with os.scandir(mem) as it:
            for e in it:
                nom = e.name
                try:
                    if nom == "documentos" and e.is_dir():
                        has_docs_dir = True
                    elif nom in ("decisiones.jsonl", "lecciones.md", "pendientes.md") and e.is_file():
                        st = e.stat()
                        mem_fijos[nom] = (Path(e.path), st.st_mtime_ns, st.st_size)
                    elif nom.startswith("estado") and nom.endswith(".md") and e.is_file():
                        st = e.stat()
                        mem_estados.append((nom, Path(e.path), st.st_mtime_ns, st.st_size))
                except OSError:
                    pass
    except OSError:
        pass

    for nom, kind in (("decisiones.jsonl", "decision"), ("lecciones.md", "leccion"), ("pendientes.md", "pendiente")):
        if nom in mem_fijos:
            p, mt, sz = mem_fijos[nom]
            add_stat(f"memoria/{nom}", p, kind, mt, sz)
    mem_estados.sort(key=lambda t: t[0])
    for nom, p, mt, sz in mem_estados:
        add_stat(f"memoria/{nom}", p, "estado", mt, sz)
    add_file(root / "AGENTS.md", "AGENTS.md", "regla")  # reglas propias del proyecto (sin el bloque gestionado)

    extras, problems = resolve_extra_dirs(root, cfg)
    doc_dirs = [("memoria/documentos", mem / "documentos")] if has_docs_dir else []
    valid_sufs = DOC_TEXT_SUFFIXES | DOC_BIN_SUFFIXES
    for rel_dir, d in doc_dirs + extras:
        pila = [("", str(d))]
        while pila:
            sub_rel, cur = pila.pop()
            try:
                with os.scandir(cur) as it:
                    ents = list(it)
            except OSError:
                continue
            dirs_next: list[tuple[str, str]] = []
            files_here: list[tuple[str, Path, str, int, int]] = []
            for e in ents:
                nom = e.name
                try:
                    if e.is_dir(follow_symlinks=False):
                        if nom not in EXCLUDED_PARTS and nom not in OBSIDIAN_IGNORADAS:
                            dirs_next.append((f"{sub_rel}/{nom}" if sub_rel else nom, e.path))
                    elif e.is_file(follow_symlinks=False):
                        if nom.startswith("~$"):
                            continue
                        dot = nom.rfind(".")
                        suf = nom[dot:].lower() if dot > 0 else ""
                        if suf not in valid_sufs:
                            continue
                        st = e.stat(follow_symlinks=False)
                        rel = f"{rel_dir}/{sub_rel}/{nom}" if sub_rel else f"{rel_dir}/{nom}"
                        if suf in DOC_BIN_SUFFIXES and st.st_size > MAX_DOC_BIN_BYTES:
                            problems.append(f"{rel} supera {MAX_DOC_BIN_BYTES // (1024 * 1024)} MB; no se indexa")
                            continue
                        files_here.append((rel, Path(e.path), "doc", st.st_mtime_ns, st.st_size))
                except OSError:
                    pass
            files_here.sort(key=lambda t: t[0])
            for rel, p, kind, mt, sz in files_here:
                add_stat(rel, p, kind, mt, sz)
            dirs_next.sort(key=lambda t: t[0], reverse=True)
            pila.extend(dirs_next)
    return out, problems


def index_sources(root: Path, cfg: dict) -> tuple[list[tuple[str, Path, str]], list[str]]:
    """Archivos que entran en el indice: (ruta relativa, ruta, tipo)."""
    rows, problems = _index_sources_con_stats(root, cfg)
    return [(rel, p, kind) for rel, p, kind, _, _ in rows], problems


def _chunk_text(text: str, size: int = DOC_CHUNK_CHARS) -> list[str]:
    """Trozos de ~size caracteres sin partir parrafos (salvo los que por si solos ya son mas largos)."""
    chunks: list[str] = []
    cur = ""
    for para in re.split(r"\n\s*\n", text):
        para = para.strip()
        while len(para) > size:
            if cur:
                chunks.append(cur)
                cur = ""
            cut = para.rfind("\n", 0, size)
            if cut <= 0:
                cut = para.rfind(" ", 0, size)
            if cut <= 0:
                cut = size
            chunks.append(para[:cut].strip())
            para = para[cut:].strip()
        if not para:
            continue
        if cur and len(cur) + 2 + len(para) > size:
            chunks.append(cur)
            cur = para
        else:
            cur = f"{cur}\n\n{para}" if cur else para
    if cur:
        chunks.append(cur)
    return chunks


def _text_sections(text: str, title: str) -> list[tuple[str, str]]:
    chunks = _chunk_text(text)
    if len(chunks) == 1:
        return [(title, chunks[0])]
    return [(f"Parte {i}", c) for i, c in enumerate(chunks, 1)]


def _table_sections(rows: list[list[str]], label) -> list[tuple[str, str]]:
    """Filas -> bloques de DOC_TABLE_ROWS con la cabecera repetida en cada uno. `label(a, b, unico)` titula."""
    rows = [[c.strip() for c in r] for r in rows]
    rows = [r for r in rows if any(r)]
    if not rows:
        return []
    header, data = rows[0], rows[1:]
    if not data:
        return [(label(1, 1, True), "Cabecera: " + " | ".join(header))]
    out = []
    for start in range(0, len(data), DOC_TABLE_ROWS):
        block = data[start:start + DOC_TABLE_ROWS]
        lines = ["Cabecera: " + " | ".join(header)]
        for r in block:
            cells = []
            # Cada celda va con el nombre de su columna. Una celda vacia de una columna con nombre sale como "-":
            # asi la fila no aparenta tener solo los datos que si estan y `ask` sabe que ese dato falta.
            for i in range(max(len(r), len(header))):
                v = r[i] if i < len(r) else ""
                col = header[i] if i < len(header) else ""
                if v or col:
                    cells.append(f"{col or f'col{i + 1}'}: {v or '-'}")
            lines.append("; ".join(cells))
        out.append((label(start + 1, start + len(block), len(data) <= DOC_TABLE_ROWS), "\n".join(lines)))
    return out


def _csv_delimiter(text: str, suffix: str) -> str:
    if suffix == ".tsv":
        return "\t"
    header = next((l for l in text.split("\n") if l.strip()), "")
    counts = {d: header.count(d) for d in (";", ",", "\t")}
    best = max(counts, key=counts.get)
    if counts[best]:
        return best  # la cabecera manda: los CSV de Excel en Espana usan ";" y "," para decimales
    import csv

    try:
        return csv.Sniffer().sniff(text[:4096], delimiters=";,\t").delimiter
    except csv.Error:
        return ","


def _extract_doc_sections(p: Path, data: bytes) -> tuple[list[tuple[str, str]], str | None]:
    """Secciones (titulo, texto) de un documento .txt/.csv/.tsv/.pdf/.docx/.xlsx y un aviso opcional.
    Las librerias de PDF, Word y Excel son opcionales: si faltan, se avisa y se omite el archivo."""
    import io

    suffix = p.suffix.lower()
    name = p.name
    if suffix == ".txt":
        text = decode_text(data).replace("\r\n", "\n").replace("\r", "\n")
        return _text_sections(text, p.stem), None
    if suffix in (".csv", ".tsv"):
        import csv

        text = decode_text(data).replace("\r\n", "\n").replace("\r", "\n")
        rows = list(csv.reader(io.StringIO(text), delimiter=_csv_delimiter(text, suffix)))
        return _table_sections(rows, lambda a, b, unico: f"Filas {a}-{b}"), None
    if suffix == ".pdf":
        pages: list[str] = []
        try:
            import pypdf

            reader = pypdf.PdfReader(io.BytesIO(data))
            for page in reader.pages:
                try:
                    pages.append(page.extract_text() or "")
                except Exception:
                    pages.append("")
        except ImportError:
            try:
                try:
                    import pymupdf as fitz
                except ImportError:
                    import fitz
            except ImportError:
                return [], f"PDF omitido (instala pypdf para indexar PDFs): {name}"
            with fitz.open(stream=data, filetype="pdf") as doc:
                pages = [page.get_text() or "" for page in doc]
        if pages and not any(t.strip() for t in pages):
            return [], f"PDF sin capa de texto (posible escaneo): {name}"
        out = []
        for i, t in enumerate(pages, 1):
            chunks = _chunk_text(t.replace("\r\n", "\n").replace("\r", "\n"))
            for j, c in enumerate(chunks, 1):
                out.append((f"Pagina {i}" + (f" ({j})" if len(chunks) > 1 else ""), c))
        return out, None
    if suffix == ".docx":
        import zipfile
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            z.getinfo("word/document.xml")
            # Se cuenta lo que de verdad sale al descomprimir (la cabecera ZIP puede mentir) y se para en el tope.
            xml_size = 0
            for info in z.infolist():
                with z.open(info) as fh:
                    while xml_size <= DOCX_MAX_XML:
                        trozo = fh.read(1 << 20)
                        if not trozo:
                            break
                        xml_size += len(trozo)
                if xml_size > DOCX_MAX_XML:
                    break
        if xml_size > DOCX_MAX_XML:
            return [], f"DOCX omitido (su texto descomprimido pasa de {DOCX_MAX_XML // 2**20} MB): {name}"
        paras, tables = _docx_parts(data)
        groups: list[tuple[str, list[str]]] = [(p.stem, [])]
        for style_name, raw in paras:
            text = raw.strip()
            if not text:
                continue
            style = fold(style_name)
            if style.startswith(("heading", "titulo", "title")):
                groups.append((text, []))
            else:
                groups[-1][1].append(text)
        out = []
        for title, paras in groups:
            chunks = _chunk_text("\n\n".join(paras))
            for j, c in enumerate(chunks, 1):
                out.append((title + (f" ({j})" if len(chunks) > 1 else ""), c))
        for k, rows in enumerate(tables, 1):
            out += _table_sections(rows, lambda a, b, unico, k=k: f"Tabla {k}" + ("" if unico else f" (filas {a}-{b})"))
        return out, None
    if suffix == ".xlsx":
        try:
            import openpyxl
        except ImportError:
            return [], f"XLSX omitido (instala openpyxl para indexar Excel): {name}"
        wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        out = []
        try:
            for ws in wb.worksheets:
                rows = [["" if v is None else str(v) for v in row] for row in ws.iter_rows(values_only=True)]
                sheet = ws.title
                out += _table_sections(
                    rows, lambda a, b, unico, s=sheet: f"Hoja: {s}" if unico else f"{s} (filas {a}-{b})")
        finally:
            wb.close()
        return out, None
    return [], None


def _docx_parts(data: bytes) -> tuple[list[tuple[str, str]], list[list[list[str]]]]:
    """Parrafos (nombre de estilo, texto) y tablas de un .docx: python-docx si esta, si no la libreria estandar."""
    import io

    try:
        import docx
    except ImportError:
        return _docx_parts_stdlib(data)
    document = docx.Document(io.BytesIO(data))
    paras = [(para.style.name if para.style is not None else "", para.text) for para in document.paragraphs]
    tables = [[[cell.text for cell in row.cells] for row in table.rows] for table in document.tables]
    return paras, tables


DOCX_MAX_XML = 50 * 1024 * 1024  # tope de word/document.xml descomprimido (zip bomb)
_W_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def _docx_parts_stdlib(data: bytes) -> tuple[list[tuple[str, str]], list[list[list[str]]]]:
    """Lector de Word sin dependencias: zipfile + ElementTree sobre word/document.xml (y styles.xml)."""
    import io
    import xml.etree.ElementTree as ET
    import zipfile

    w = _W_NS
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        body = ET.fromstring(z.read("word/document.xml")).find(f"{w}body")
        # El id del estilo cambia con el idioma de Word ("Ttulo1" en espanol); el nombre ("heading 1") no.
        names: dict[str, str] = {}
        if "word/styles.xml" in z.namelist():
            for s in ET.fromstring(z.read("word/styles.xml")).iter(f"{w}style"):
                n = s.find(f"{w}name")
                names[s.get(f"{w}styleId", "")] = n.get(f"{w}val", "") if n is not None else ""

    def text_of(el) -> str:
        parts = []
        for node in el.iter():
            if node.tag == f"{w}t":
                parts.append(node.text or "")
            elif node.tag == f"{w}tab":
                parts.append("\t")
            elif node.tag in (f"{w}br", f"{w}cr"):
                parts.append("\n")
        return "".join(parts)

    def span(el, tag: str) -> int:
        n = el.find(tag)
        try:
            return max(0, int(n.get(f"{w}val", "1"))) if n is not None else 0
        except ValueError:
            return 0

    def celdas_fila(tr) -> list[str]:
        """Celdas de una fila alineadas con la rejilla de la tabla, como python-docx: las columnas que la fila se
        salta al principio (gridBefore) van vacias y una celda combinada (gridSpan) se repite en cada columna."""
        fila = [""] * span(tr, f"{w}trPr/{w}gridBefore")
        for tc in tr.findall(f"{w}tc"):
            texto = "\n".join(text_of(p) for p in tc.iter(f"{w}p"))
            fila += [texto] * max(1, span(tc, f"{w}tcPr/{w}gridSpan"))
        return fila

    def blocks(parent):
        for el in parent:
            if el.tag == f"{w}sdt":  # controles de contenido: su texto va dentro de sdtContent
                content = el.find(f"{w}sdtContent")
                if content is not None:
                    yield from blocks(content)
            else:
                yield el

    paras: list[tuple[str, str]] = []
    tables: list[list[list[str]]] = []
    for el in blocks(body if body is not None else []):
        if el.tag == f"{w}p":
            st = el.find(f"{w}pPr/{w}pStyle")
            sid = st.get(f"{w}val", "") if st is not None else ""
            paras.append((names.get(sid) or sid, text_of(el)))
        elif el.tag == f"{w}tbl":
            tables.append([celdas_fila(tr) for tr in el.findall(f"{w}tr")])
    return paras, tables


def _doc_libs_signature() -> str:
    """Que librerias opcionales de documentos hay instaladas: si cambia, se reintentan los omitidos."""
    import importlib.util

    return ",".join(m for m in _DOC_LIBS if importlib.util.find_spec(m) is not None)


def _docs_for_sections(rel: str, sections: list[tuple[str, str]]) -> list[dict]:
    title = Path(rel).stem
    return [{
        "id": None, "seed": f"{rel}|{idx}|{sec_title}", "title": title, "description": "",
        "section": sec_title, "body": sec_body, "fts_section": sec_title, "status": "active",
        "superseded_by": "", "verified_commit": "", "referenced_paths": [], "confirmada": "", "fuente": rel,
        "confianza": "verificada", "canal": "", "capa": "",
    } for idx, (sec_title, sec_body) in enumerate(sections) if sec_body.strip()]


_KIND_PREFIX = {"nota": "not", "leccion": "lec", "pendiente": "pen", "estado": "est", "doc": "doc", "regla": "reg"}
# Bloque que certeza.py inyecta igual en el AGENTS.md de todos los proyectos: no se indexa (ruido repetido).
_MANAGED_BLOCK_RE = _lre(r"<!-- certeza:seccion-memoria -->.*?<!-- /certeza:seccion-memoria -->\n?", re.S)


def _docs_for_file(root: Path, rel: str, kind: str, raw: str, memory_desc: dict[str, str] | None = None) -> list[dict]:
    """Convierte un archivo fuente en filas de docs (sin ids definitivos de colision). `memory_desc` evita leer
    notas/MEMORY.md del disco (el MCP pasa las descripciones de unos bytes ya verificados)."""
    docs = []
    if kind == "decision":
        records, _ = resolve_decisions(_parse_jsonl_text(raw))
        for rec in records:
            desc = str(rec.get("decision", ""))
            body = rec.get("body") or f"Decisión: {desc}\nDescartado: {rec.get('discarded', '')}\nPor qué: {rec.get('why', '')}"
            ra = str(rec.get("responde_a") or "").strip()
            if ra and not _RESPONDE_A_RE.search(str(body)):
                body = f"{body}\n- Responde a: {ra}"
            docs.append({
                "id": rec["id"], "seed": None, "title": str(rec.get("title", "")), "description": desc,
                "section": str(rec.get("date", "")), "body": str(body), "fts_section": str(rec.get("discarded", "")),
                "status": rec["status"], "superseded_by": rec.get("superseded_by", ""),
                "verified_commit": str(rec.get("verified_commit", "")),
                "referenced_paths": [str(p) for p in rec.get("referenced_paths") or []],
                "confirmada": str(rec.get("date", "")), "fuente": "decisiones.jsonl",
                "confianza": procedencia_confianza(rec.get("confianza")), "canal": procedencia_de(rec)["canal"],
                "capa": "",
            })
        return docs
    stem = Path(rel).stem
    if kind in ("nota", "doc"):
        meta, body = parse_frontmatter(raw)
        title = meta.get("name") or stem
        descs = (memory_desc if memory_desc is not None else _memory_md_desc(root)) if kind == "nota" else {}
        desc = meta.get("description") or descs.get(Path(rel).name.lower(), "")
        confirmada = meta.get("confirmada") or meta.get("modified") or ""
        fuente = meta.get("fuente") or ("" if kind == "nota" else rel)
        vcommit = meta.get("verified_commit") or "" if kind == "nota" else ""
        ref_raw = (meta.get("referenced_paths") or meta.get("code_paths") or "") if kind == "nota" else ""
        refs = [p.strip() for p in re.split(r"[,;]", ref_raw) if p.strip()]
        ra = (meta.get("responde_a") or meta.get("responde-a") or "").strip()
        sust = meta.get("sustituye") or meta.get("supersedes") or ""
        sustituye = [_link_key(m.split("|", 1)[0]) for m in _WIKI_RE.findall(sust)] or [
            _link_key(x) for x in re.split(r"[,;]", sust) if x.strip()]
        fts_extra = _obsidian_fts_extra(meta)
    else:
        title, desc, confirmada, vcommit, refs, body = stem, "", "", "", [], raw
        ra, sustituye, meta, fts_extra = "", [], {}, ""
        fuente = rel
        if kind in ("leccion", "pendiente"):
            title = {"leccion": "lecciones", "pendiente": "pendientes"}[kind]
        elif kind == "regla":
            body = _MANAGED_BLOCK_RE.sub("", raw)
    for idx, (sec_title, sec_body) in enumerate(split_markdown_sections(body, title)):
        if ra:
            sec_body = f"{sec_body}\nResponde a: {ra}"  # la cabecera de la nota vale para todas sus secciones
        docs.append({
            "id": None, "seed": f"{rel}|{idx}|{sec_title}", "title": title, "description": desc,
            "section": sec_title, "body": sec_body, "fts_section": sec_title, "status": "active",
            "superseded_by": "", "verified_commit": vcommit, "referenced_paths": refs,
            "confirmada": confirmada, "fuente": fuente, "sustituye": sustituye if idx == 0 else [],
            "confianza": procedencia_confianza(meta.get("confianza")), "canal": "", "capa": meta.get("capa") or "",
            "fts_extra": fts_extra,
        })
    if CONVERSACION_CONTEXTO_ON and kind == "nota" and len(docs) >= CONVERSACION_MIN_TURNOS and sum(
            len(d["body"]) <= CONVERSACION_TURNO_CHARS for d in docs) >= 0.8 * len(docs):
        # Idea 18: conversacion (casi todo turnos cortos): cada turno contesta al anterior. Va como linea
        # "Responde a:", que entra en los vectores y el reranker y no sale en los pasajes.
        previos = [re.sub(r"\s+", " ", _RESPONDE_A_RE.sub("", d["body"])).strip() for d in docs]
        for i in range(len(docs) - 1, 0, -1):
            antes = previos[i - 1][:CONVERSACION_CONTEXTO_CHARS].rsplit(" ", 1)[0] if len(
                previos[i - 1]) > CONVERSACION_CONTEXTO_CHARS else previos[i - 1]
            if antes:
                docs[i]["body"] = f"{docs[i]['body']}\nResponde a: {docs[i - 1]['section']}: {antes}"
    return docs


_MEMORY_DESC_CACHE: dict = {}
_MEMORY_LINE_RE = _lre(r"^\s*[-*]\s*(?:\[[^\]\n]*\]\(\s*<?([^)\s>]+?\.md)>?\s*\)|`([^`\n]+?\.md)`)\s*[—–:-]+\s*(.+?)\s*$")


def _memory_md_desc(root: Path) -> dict[str, str]:
    """Descripcion de cada nota segun su linea en notas/MEMORY.md (respaldo si la nota no trae description)."""
    out: dict[str, str] = {}
    p = mem_dir(root).parent / "notas" / "MEMORY.md"
    if p.is_file():
        st = p.stat()
        key = (str(p), st.st_mtime_ns, st.st_size)
        if key in _MEMORY_DESC_CACHE:
            return _MEMORY_DESC_CACHE[key]
        _MEMORY_DESC_CACHE.clear()
        _MEMORY_DESC_CACHE[key] = out
        out.update(parse_memory_md(read_text(p)))
    return out


def parse_memory_md(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for line in text.splitlines():
        m = _MEMORY_LINE_RE.match(line)
        if m:
            name = (m.group(1) or m.group(2)).replace("\\", "/").rsplit("/", 1)[-1].lower()
            out.setdefault(name, m.group(3)[:200])
    return out


def _parse_jsonl_text(raw: str) -> list[dict]:
    out = []
    for line in raw.split("\n"):  # no splitlines: U+2028 dentro de un texto no separa registros
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(rec, dict) and isinstance(rec.get("id"), str) and rec["id"]:
            out.append(rec)
    return out


def _norm_path(p: str) -> str:
    return p.replace("\\", "/").strip().lstrip("./").lower()


def _fts_rowid_sync_ok(conn: sqlite3.Connection) -> bool:
    row = conn.execute("SELECT value FROM meta WHERE key = 'fts_rowid_sync'").fetchone()
    return bool(row and row[0] == "1")


def _delete_file_docs(conn: sqlite3.Connection, rel: str, *, fts_by_rowid: bool | None = None) -> list[str]:
    rows = conn.execute("SELECT rowid, id FROM docs WHERE file = ?", (rel,)).fetchall()
    if not rows:
        return []
    use_rowid = _fts_rowid_sync_ok(conn) if fts_by_rowid is None else fts_by_rowid
    rids = [r[0] for r in rows]
    ids = [r[1] for r in rows]
    for i in range(0, len(rows), 500):
        rchunk = rids[i:i + 500]
        ichunk = ids[i:i + 500]
        marks = ",".join("?" * len(ichunk))
        if use_rowid:
            conn.execute(f"DELETE FROM docs_fts WHERE rowid IN ({marks})", rchunk)
        else:
            conn.execute(f"DELETE FROM docs_fts WHERE id IN ({marks})", ichunk)
        conn.execute(f"DELETE FROM doc_paths WHERE id IN ({marks})", ichunk)
        conn.execute(f"DELETE FROM doc_links WHERE src_id IN ({marks})", ichunk)
    conn.execute("DELETE FROM docs WHERE file = ?", (rel,))
    return ids


# ---------------------------------------------------------------------
# Red ligera de enlaces: [[wikilinks]], [texto](nota.md) y citas dec-/not-
# ---------------------------------------------------------------------
_WIKI_RE = _lre(r"\[\[([^\[\]\n]+?)\]\]")
_MDLINK_RE = _lre(r"\[[^\]\n]*\]\(\s*<?([^)\s>]+)>?(?:\s+\"[^\"]*\")?\s*\)")
_IDLINK_RE = _lre(r"\b(?:dec|not)-[0-9a-f]{6,12}\b", re.I)


def _link_key(text: str, path: bool = True) -> str:
    """Clave comparable de un destino: basename sin .md, sin tildes, minusculas y espacios como guiones."""
    s = (text or "").strip()
    if path:
        s = s.replace("\\", "/").rsplit("/", 1)[-1]
        if s.lower().endswith(".md"):
            s = s[:-3]
    return re.sub(r"[\s_]+", "-", fold(s).strip()).strip("-")


def extract_doc_links(body: str, description: str = "") -> list[tuple[str, str]]:
    """Pares unicos (destino_normalizado, tipo) con tipo wiki, md o id."""
    text = f"{description}\n{body}" if description else (body or "")
    if "[[" not in text and "](" not in text and "dec-" not in text.lower() and "not-" not in text.lower():
        return []
    out: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()

    def add(target: str, kind: str) -> None:
        if target and (target, kind) not in seen:
            seen.add((target, kind))
            out.append((target, kind))

    for m in _WIKI_RE.finditer(text):
        # [[nota|Alias]], [[nota#Seccion]] y, dentro de tablas de Obsidian, [[nota\|Alias]]: el destino es "nota".
        add(_link_key(m.group(1).split("|", 1)[0].rstrip("\\").split("#", 1)[0]), "wiki")
    for m in _MDLINK_RE.finditer(text):
        import urllib.parse

        dst = urllib.parse.unquote(m.group(1))
        if dst.startswith("#") or re.match(r"^[a-z][a-z0-9+.-]+:", dst, re.I):
            continue  # ancla pura o URL (http, https, mailto...)
        dst = dst.split("#", 1)[0].split("?", 1)[0]
        if dst.lower().endswith(".md"):
            add(_link_key(dst), "md")
    for m in _IDLINK_RE.finditer(text):
        add(m.group(0).lower(), "id")
    return out


def _insert_docs(conn: sqlite3.Connection, rel: str, kind: str, docs: list[dict], *,
                 known_ids: set[str] | None = None, fts_by_rowid: bool = False,
                 out_ids: set[str] | None = None) -> int:
    prefix = _KIND_PREFIX.get(kind, "doc")
    n = 0
    fts_rows: list[tuple] = []
    path_rows: list[tuple[str, str]] = []
    link_rows: list[tuple[str, str, str]] = []
    cur = conn.cursor()
    for ord_, d in enumerate(docs):
        doc_id = d["id"] or make_id(prefix, d["seed"])
        if known_ids is not None:
            clash = doc_id in known_ids
        else:
            clash = cur.execute("SELECT 1 FROM docs WHERE id = ?", (doc_id,)).fetchone() is not None
        if clash:
            if kind == "decision":
                continue  # id repetido en el jsonl: gana la primera aparicion resuelta
            base_seed = d["seed"] or doc_id
            doc_id = make_id(prefix, base_seed, 16)
            k = 2
            while (doc_id in known_ids) if known_ids is not None else (
                    cur.execute("SELECT 1 FROM docs WHERE id = ?", (doc_id,)).fetchone() is not None):
                doc_id = make_id(prefix, f"{base_seed}|{k}", 16)
                k += 1
        if known_ids is not None:
            known_ids.add(doc_id)
        if out_ids is not None:
            out_ids.add(doc_id)
        sem_hash, sem_ok = _sem_fields(kind, d["title"], d["description"], d["section"], d["body"])
        refs = d["referenced_paths"]
        cur.execute(
            "INSERT INTO docs VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (doc_id, kind, rel, ord_, d["title"], d["description"], d["section"], d["body"], d["status"],
             d["superseded_by"] or "", d["verified_commit"], json.dumps(refs, ensure_ascii=False) if refs else "[]",
             d["confirmada"], d["fuente"], sem_hash, sem_ok, d.get("confianza") or "verificada",
             d.get("canal") or "", d.get("capa") or ""),
        )
        fts_title = d["title"].replace("-", " ") + (" " + d["fts_extra"] if d.get("fts_extra") else "")
        if fts_by_rowid:
            fts_rows.append((cur.lastrowid, doc_id, fts_title, d["description"], d["fts_section"], d["body"]))
        else:
            fts_rows.append((doc_id, fts_title, d["description"], d["fts_section"], d["body"]))
        for rp in refs:
            np_ = _norm_path(rp)
            if np_:
                path_rows.append((np_, doc_id))
                base = np_.rsplit("/", 1)[-1]
                if base != np_:
                    path_rows.append((base, doc_id))
        links = [(doc_id, t, k) for t, k in extract_doc_links(d["body"], d["description"])
                 if not (k == "id" and doc_id.startswith(t))]
        if d.get("sustituye"):
            links += [(doc_id, t, "sustituye") for t in d["sustituye"] if t]
        if links:
            link_rows.extend(links)
        n += 1
    if fts_rows:
        if fts_by_rowid:
            cur.executemany(
                "INSERT INTO docs_fts (rowid, id, title, description, section, body) VALUES (?,?,?,?,?,?)",
                fts_rows,
            )
        else:
            cur.executemany(
                "INSERT INTO docs_fts (id, title, description, section, body) VALUES (?,?,?,?,?)",
                fts_rows,
            )
    if path_rows:
        cur.executemany("INSERT INTO doc_paths VALUES (?,?)", path_rows)
    if link_rows:
        cur.executemany("INSERT INTO doc_links VALUES (?,?,?)", link_rows)
    cur.close()
    return n


def _aplicar_sustituye(conn: sqlite3.Connection) -> None:
    """Vigencia explicita entre notas: la cabecera `sustituye: [[nota-vieja]]` anula la nota vieja en el indice (como
    `supersedes` en decisiones): sale de la busqueda normal y, con anuladas, lleva [ANULADA->id de la nueva]. Se
    recalcula entera tras cada indexado, asi que reindexar solo la vieja no la resucita."""
    conn.execute("UPDATE docs SET status = 'active', superseded_by = '' WHERE kind != 'decision' AND status = 'overturned'")
    pares = conn.execute("SELECT l.src_id, l.dst_target, d.file FROM doc_links l JOIN docs d ON d.id = l.src_id "
                         "WHERE l.kind = 'sustituye'").fetchall()
    if not pares:
        return
    por_clave: dict[str, set[str]] = {}
    for f, t in conn.execute("SELECT DISTINCT file, title FROM docs WHERE kind != 'decision'"):
        for k in {_link_key(f), _link_key(t, path=False)} - {""}:
            por_clave.setdefault(k, set()).add(f)
    anuladas = {f for _, t, src_f in pares for f in por_clave.get(t, ()) if f != src_f}
    for src, t, src_f in pares:
        if src_f in anuladas:
            continue  # una nota ya sustituida no anula a otras (evita ciclos)
        for f in por_clave.get(t, ()):
            if f != src_f:
                conn.execute("UPDATE docs SET status = 'overturned', superseded_by = ? WHERE file = ? AND kind != 'decision'",
                             (src, f))


def _generation(conn: sqlite3.Connection) -> int:
    row = conn.execute("SELECT value FROM meta WHERE key = 'generation'").fetchone()
    return int(row[0]) if row else 0


def _db_ident(conn: sqlite3.Connection) -> tuple[str, int]:
    """(id propio de la base, generacion). El id aleatorio vive en `meta` (se crea la primera vez): dos bases con la
    misma db_key y la misma generacion, como dos espacios de un servidor, nunca comparten la cache de vectores."""
    vals = dict(conn.execute("SELECT key, value FROM meta WHERE key IN ('db_id', 'generation')").fetchall())
    dbid = vals.get("db_id")
    if not dbid:
        import secrets

        try:
            conn.execute("INSERT OR IGNORE INTO meta VALUES ('db_id', ?)", (secrets.token_hex(16),))
            dbid = conn.execute("SELECT value FROM meta WHERE key = 'db_id'").fetchone()[0]
        except sqlite3.DatabaseError:
            dbid = "efimero-" + secrets.token_hex(16)  # base de solo lectura: sin id estable, la cache no se reutiliza
    return dbid, int(vals.get("generation") or 0)


def _modelos_cargados() -> bool:
    return any(v is not None for k, v in _SEM_CACHE.items() if k[0] == "sem")


def _leer_todo_paralelo(todo: list[tuple]) -> list[tuple[bytes, str]]:
    """Lee bytes y sha256 de archivos en paralelo (open/read sueltan el GIL en Windows)."""
    n = len(todo)
    if n < 16:
        out = []
        for _, p, _, _, _ in todo:
            data = p.read_bytes()
            out.append((data, sha256_bytes(data)))
        return out
    import threading

    out: list[tuple[bytes, str] | None] = [None] * n
    err: list[BaseException] = []
    idx = [0]
    lk = threading.Lock()
    nw = min(8, n)

    def _run():
        while True:
            with lk:
                i = idx[0]
                if i >= n:
                    return
                idx[0] = i + 1
            try:
                data = todo[i][1].read_bytes()
                out[i] = (data, sha256_bytes(data))
            except BaseException as exc:
                err.append(exc)
                return

    hilos = [threading.Thread(target=_run, daemon=True) for _ in range(nw)]
    for h in hilos:
        h.start()
    for h in hilos:
        h.join()
    if err:
        raise err[0]
    return out  # type: ignore[return-value]


def _preparar_lote_docs(rel: str, kind: str, docs: list[dict], known_ids: set[str],
                        next_rowid: list[int], doc_rows: list[tuple], fts_rows: list[tuple],
                        path_rows: list[tuple], link_rows: list[tuple]) -> int:
    """Acumula filas de un archivo en las listas de insercion masiva (camino rapido force=True)."""
    prefix = _KIND_PREFIX.get(kind, "doc")
    n = 0
    for ord_, d in enumerate(docs):
        doc_id = d["id"] or make_id(prefix, d["seed"])
        if doc_id in known_ids:
            if kind == "decision":
                continue
            base_seed = d["seed"] or doc_id
            doc_id = make_id(prefix, base_seed, 16)
            k = 2
            while doc_id in known_ids:
                doc_id = make_id(prefix, f"{base_seed}|{k}", 16)
                k += 1
        known_ids.add(doc_id)
        rid = next_rowid[0]
        next_rowid[0] = rid + 1
        sem_hash, sem_ok = _sem_fields(kind, d["title"], d["description"], d["section"], d["body"])
        refs = d["referenced_paths"]
        doc_rows.append((
            rid, doc_id, kind, rel, ord_, d["title"], d["description"], d["section"], d["body"], d["status"],
            d["superseded_by"] or "", d["verified_commit"], json.dumps(refs, ensure_ascii=False) if refs else "[]",
            d["confirmada"], d["fuente"], sem_hash, sem_ok, d.get("confianza") or "verificada",
            d.get("canal") or "", d.get("capa") or "",
        ))
        fts_title = d["title"].replace("-", " ") + (" " + d["fts_extra"] if d.get("fts_extra") else "")
        fts_rows.append((rid, doc_id, fts_title, d["description"], d["fts_section"], d["body"]))
        for rp in refs:
            np_ = _norm_path(rp)
            if np_:
                path_rows.append((np_, doc_id))
                base = np_.rsplit("/", 1)[-1]
                if base != np_:
                    path_rows.append((base, doc_id))
        for t, k in extract_doc_links(d["body"], d["description"]):
            if not (k == "id" and doc_id.startswith(t)):
                link_rows.append((doc_id, t, k))
        if d.get("sustituye"):
            for t in d["sustituye"]:
                if t:
                    link_rows.append((doc_id, t, "sustituye"))
        n += 1
    return n


def precalcular_vectores(root: Path, _candidate_ids: list[str] | None = None,
                         _conn: sqlite3.Connection | None = None, _cfg: dict | None = None) -> dict:
    """Vectores pendientes de la capa semantica (0 dependencias: si no hay modelos, no hace nada)."""
    sem = get_semantic_ctx(load_config(root) if _cfg is None else _cfg)
    if sem is None:
        return {"calculados": 0, "modelo": None}
    t0 = time.perf_counter()
    own_conn = _conn is None
    conn = connect(index_path(root)) if own_conn else _conn
    try:
        n = _ensure_vectors(conn, sem, candidate_ids=_candidate_ids)
    except Exception as exc:  # un fallo del modelo no rompe el indexado: la consulta los calculara
        return {"calculados": 0, "modelo": sem["name"], "error": f"{type(exc).__name__}: {exc}"[:200]}
    finally:
        if own_conn:
            conn.close()
    return {"calculados": n, "modelo": sem["name"], "segundos": round(time.perf_counter() - t0, 1)}


_CONFORMAL_CACHE: dict[str, tuple[int, int, dict | None]] = {}


def _cargar_modulo_conformal():
    """Carga opcional de `calibracion_conformal.py` (nunca falla si no existe en el proyecto)."""
    import importlib
    import importlib.util

    try:
        return importlib.import_module("calibracion_conformal")
    except ImportError:
        pass
    for cand in (Path(__file__).resolve().parent / "calibracion_conformal.py",
                 Path(__file__).resolve().parent.parent / "calibracion_conformal.py"):
        if cand.is_file():
            spec = importlib.util.spec_from_file_location("calibracion_conformal", cand)
            if spec and spec.loader:
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
                return mod
    return None


def _aplicar_umbrales_conformal(ctx: Ctx, rer: dict) -> dict:
    """Aplica umbrales calibrados desde memoria/.mem/conformal.json si esta activo (coste ~0 ms con cache)."""
    env = os.environ.get("MEM_CONFORMAL", "").strip()
    if env == "0" or (env != "1" and not ctx.cfg.get("calibracion_conformal")):
        return rer
    ruta = mem_dir(ctx.root) / "conformal.json"
    try:
        st = ruta.stat()
    except OSError:
        return rer
    key = str(ruta)
    prev = _CONFORMAL_CACHE.get(key)
    if prev is not None and prev[0] == st.st_mtime_ns and prev[1] == st.st_size:
        data = prev[2]
    else:
        try:
            data = json.loads(ruta.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            data = None
        _CONFORMAL_CACHE[key] = (st.st_mtime_ns, st.st_size, data)
    if not data or not data.get("aplicado") or data.get("modelo") != rer.get("name"):
        return rer
    cal = data.get("calibrado") or {}
    if not all(k in cal for k in ("high", "mid", "gap")):
        return rer
    out = {**rer, "high": float(cal["high"]), "mid": float(cal["mid"]), "gap": float(cal["gap"])}
    if "score_min" in cal and cal["score_min"] is not None:
        out["conformal_score_min"] = float(cal["score_min"])
        out["conformal_beta"] = float(cal.get("score_beta", 0.5))
    return out


def build_index(root: Path, force: bool = False, vectores: bool = False,
                calibrar_conformal: bool | None = None) -> dict:
    """Indexa de forma incremental. `force` reconstruye todo dentro de una transaccion. Los vectores pendientes se
    calculan aqui (fuera del candado del indice) si se piden o si los modelos ya estan cargados en este proceso y
    algo cambio: asi la primera consulta no paga el arranque en frio."""
    root_r = root.resolve()
    conn_box: list = []
    cfg_box: list = []
    want_vec_pre = bool(vectores or _modelos_cargados())
    info = _build_index(root_r, force, _keep_conn=conn_box if want_vec_pre else None, _cfg_out=cfg_box)
    cand_ids = info.pop("_inserted_ids", None)
    con_vectores = bool(vectores or (info["updated_files"] and _modelos_cargados()))
    kept_conn = conn_box[0] if conn_box else None
    try:
        if con_vectores or calibrar_conformal is True:
            info["vectores"] = precalcular_vectores(
                root_r,
                _candidate_ids=cand_ids if not force else None,
                _conn=kept_conn,
                _cfg=cfg_box[0] if cfg_box else None,
            )
    finally:
        if kept_conn is not None:
            kept_conn.close()
    activar_conf = calibrar_conformal if calibrar_conformal is not None else (
        os.environ.get("MEM_CONFORMAL") == "1" and bool(vectores)
    )
    if activar_conf:
        mod = _cargar_modulo_conformal()
        if mod is not None:
            import types
            mem_ref = sys.modules.get(__name__) or types.SimpleNamespace(
                Ctx=Ctx, get_reranker_ctx=get_reranker_ctx, search_ctx=search_ctx, mem_dir=mem_dir,
            )
            info["conformal"] = mod.calibrar_proyecto(root.resolve(), mem_ref)
    return info


def _index_al_dia_en_conn(conn: sqlite3.Connection, root: Path, cfg: dict) -> dict | None:
    """Comprueba en una conexion ya abierta si el indice esta al dia (sin candado ni segunda apertura).
    Devuelve el dict de info si 0 archivos cambiaron; None si hace falta reindexar o migrar."""
    if conn.execute("PRAGMA user_version").fetchone()[0] != SCHEMA_VERSION:
        return None
    sources, problems = _index_sources_con_stats(root, cfg)
    known = {r[0]: (r[1], r[2]) for r in conn.execute("SELECT path, mtime_ns, size FROM files")}
    if len(known) != len(sources):
        return None
    idx_md = root / "memoria" / "notas" / "MEMORY.md"
    try:
        md_st = idx_md.stat()
        md_hash = f"{md_st.st_mtime_ns}:{md_st.st_size}"
    except OSError:
        md_hash = ""
    row_md = conn.execute("SELECT value FROM meta WHERE key = 'memory_md'").fetchone()
    if (row_md[0] if row_md else "") != md_hash:
        return None
    row_av = conn.execute("SELECT value FROM meta WHERE key = 'doc_avisos'").fetchone()
    stored = json.loads(row_av[0]) if row_av else {}
    avisos: dict = dict(stored.get("avisos") or {})
    if avisos and _doc_libs_signature() != stored.get("libs", ""):
        return None
    for rel, _, _, mtime_ns, size in sources:
        prev = known.get(rel)
        if prev is None or prev[0] != mtime_ns or prev[1] != size:
            return None
    total = conn.execute("SELECT COUNT(*) FROM docs").fetchone()[0]
    current = {rel for rel, _, _, _, _ in sources}
    return {"updated_files": 0, "total_docs": total,
            "problemas": problems + [avisos[r] for r in sorted(avisos) if r in current]}


def _build_index(root: Path, force: bool = False, _keep_conn: list | None = None,
                 _cfg_out: list | None = None) -> dict:
    root = root.resolve()
    cfg = load_config(root)
    if _cfg_out is not None:
        _cfg_out.append(cfg)
    db_p = index_path(root)
    with lock_for(root, "index", timeout=30):
        try:
            return _build_index_once(root, cfg, db_p, force, _keep_conn=_keep_conn)
        except sqlite3.DatabaseError:
            _reset_corrupt_index(db_p)
            info = _build_index_once(root, cfg, db_p, force=True, _keep_conn=_keep_conn)
            info["reconstruido"] = True
            return info


def _build_index_once(root: Path, cfg: dict, db_p: Path, force: bool = False,
                      _keep_conn: list | None = None) -> dict:
    conn = connect(db_p)
    keep = False
    try:
        ensure_schema(conn)
        sources, problems = _index_sources_con_stats(root, cfg)
        known = {r[0]: (r[1], r[2], r[3]) for r in conn.execute("SELECT path, mtime_ns, size, sha256 FROM files")}
        current = {rel for rel, _, _, _, _ in sources}
        # Avisos de documentos (PDF escaneado, libreria ausente...) guardados para que se sigan viendo
        # aunque el archivo no se vuelva a leer. Si cambian las librerias instaladas, se reintentan.
        row = conn.execute("SELECT value FROM meta WHERE key = 'doc_avisos'").fetchone()
        stored = json.loads(row[0]) if row else {}
        avisos: dict = dict(stored.get("avisos") or {})
        libs = _doc_libs_signature() if avisos else stored.get("libs", "")
        retry = set(avisos) if avisos and libs != stored.get("libs") else set()
        # Si cambia notas/MEMORY.md se releen las notas: su linea es la descripcion de las que no traen una.
        idx_md = root / "memoria" / "notas" / "MEMORY.md"
        try:
            md_st = idx_md.stat()
            md_hash = f"{md_st.st_mtime_ns}:{md_st.st_size}"
        except OSError:
            md_hash = ""  # sin leerlo en cada consulta
        row = conn.execute("SELECT value FROM meta WHERE key = 'memory_md'").fetchone()
        if (row[0] if row else "") != md_hash:
            retry |= {rel for rel, _, kind, _, _ in sources if kind == "nota"}
        todo = []
        for rel, p, kind, mtime_ns, size in sources:
            prev = known.get(rel)
            if force or rel in retry or prev is None or prev[0] != mtime_ns or prev[1] != size:
                todo.append((rel, p, kind, mtime_ns, size))
        removed = [rel for rel in known if rel not in current]

        def with_avisos(probs: list[str]) -> list[str]:
            return probs + [avisos[r] for r in sorted(avisos) if r in current]

        if not todo and not removed and not force:
            total = conn.execute("SELECT COUNT(*) FROM docs").fetchone()[0]
            if _keep_conn is not None:
                _keep_conn.append(conn)
                keep = True
            return {"updated_files": 0, "total_docs": total, "problemas": with_avisos(problems)}
        updated = 0
        if force or len(todo) >= 32:
            conn.execute("PRAGMA cache_size=-8192")
        memory_desc = _memory_md_desc(root) if any(k == "nota" for _, _, k, _, _ in todo) else {}
        fts_sync = True if force else _fts_rowid_sync_ok(conn)
        removed_ids: set[str] = set()
        inserted_ids: set[str] = set()
        # Leer bytes + sha256 en paralelo fuera del candado de transaccion SQLite (suelta el GIL en Windows).
        leidos = _leer_todo_paralelo(todo) if todo else []
        conn.execute("BEGIN IMMEDIATE")
        try:
            if force:
                for t in ("docs", "docs_fts", "doc_paths", "doc_links", "files"):
                    conn.execute(f"DELETE FROM {t}")
                conn.execute("INSERT OR REPLACE INTO meta VALUES ('fts_rowid_sync', '1')")
                known = {}
                avisos = {}
                known_ids: set[str] = set()
                next_rowid = [1]
                bulk_docs: list[tuple] = []
                bulk_fts: list[tuple] = []
                bulk_paths: list[tuple] = []
                bulk_links: list[tuple] = []
                bulk_files: list[tuple] = []
                for (rel, p, kind, mtime_ns, size), (data, digest) in zip(todo, leidos):
                    if kind == "doc" and p.suffix.lower() != ".md":
                        try:
                            sections, aviso = _extract_doc_sections(p, data)
                        except Exception as exc:
                            sections, aviso = [], f"No se pudo leer {p.name}: {type(exc).__name__}: {exc}"[:300]
                        if aviso:
                            avisos[rel] = aviso
                        docs = _docs_for_sections(rel, sections)
                    else:
                        docs = _docs_for_file(root, rel, kind, decode_text(data), memory_desc=memory_desc)
                    _preparar_lote_docs(rel, kind, docs, known_ids, next_rowid,
                                        bulk_docs, bulk_fts, bulk_paths, bulk_links)
                    bulk_files.append((rel, mtime_ns, size, digest))
                    updated += 1
                if bulk_docs:
                    conn.executemany(
                        "INSERT INTO docs (rowid, id, kind, file, ord, title, description, section, body, status, "
                        "superseded_by, verified_commit, referenced_paths, confirmada, fuente, sem_hash, sem_ok, "
                        "confianza, canal, capa) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        bulk_docs,
                    )
                if bulk_fts:
                    conn.executemany(
                        "INSERT INTO docs_fts (rowid, id, title, description, section, body) VALUES (?,?,?,?,?,?)",
                        bulk_fts,
                    )
                if bulk_paths:
                    conn.executemany("INSERT INTO doc_paths VALUES (?,?)", bulk_paths)
                if bulk_links:
                    conn.executemany("INSERT INTO doc_links VALUES (?,?,?)", bulk_links)
                if bulk_files:
                    conn.executemany("INSERT OR REPLACE INTO files VALUES (?,?,?,?)", bulk_files)
            else:
                for (rel, p, kind, mtime_ns, size), (data, digest) in zip(todo, leidos):
                    prev = known.get(rel)
                    if prev is not None and prev[2] == digest and rel not in retry:
                        conn.execute("UPDATE files SET mtime_ns = ?, size = ? WHERE path = ?", (mtime_ns, size, rel))
                        continue
                    avisos.pop(rel, None)
                    if kind == "doc" and p.suffix.lower() != ".md":
                        try:
                            sections, aviso = _extract_doc_sections(p, data)
                        except Exception as exc:  # documento corrupto o cifrado: se avisa, nunca rompe el indice
                            sections, aviso = [], f"No se pudo leer {p.name}: {type(exc).__name__}: {exc}"[:300]
                        if aviso:
                            avisos[rel] = aviso
                        docs = _docs_for_sections(rel, sections)
                    else:
                        docs = _docs_for_file(root, rel, kind, decode_text(data), memory_desc=memory_desc)
                    if prev is not None:
                        removed_ids.update(_delete_file_docs(conn, rel, fts_by_rowid=fts_sync))
                    _insert_docs(conn, rel, kind, docs, fts_by_rowid=fts_sync, out_ids=inserted_ids)
                    conn.execute("INSERT OR REPLACE INTO files VALUES (?,?,?,?)", (rel, mtime_ns, size, digest))
                    updated += 1
            for rel in removed:
                removed_ids.update(_delete_file_docs(conn, rel, fts_by_rowid=fts_sync))
                conn.execute("DELETE FROM files WHERE path = ?", (rel,))
                avisos.pop(rel, None)
                updated += 1
            conn.execute("INSERT OR REPLACE INTO meta VALUES ('memory_md', ?)", (md_hash,))
            if avisos != stored.get("avisos", {}) or (avisos and libs != stored.get("libs")):
                libs = _doc_libs_signature() if avisos else ""
                conn.execute("INSERT OR REPLACE INTO meta VALUES ('doc_avisos', ?)",
                             (json.dumps({"libs": libs, "avisos": avisos}, ensure_ascii=False),))
            if updated or force:
                _aplicar_sustituye(conn)
                if force:
                    conn.execute("DELETE FROM docs_vec WHERE id NOT IN (SELECT id FROM docs)")
                else:
                    orphans = list(removed_ids - inserted_ids)
                    for i in range(0, len(orphans), 500):
                        chunk = orphans[i:i + 500]
                        marks = ",".join("?" * len(chunk))
                        conn.execute(f"DELETE FROM docs_vec WHERE id IN ({marks})", chunk)
                conn.execute(
                    "UPDATE meta SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT) WHERE key = 'generation'"
                )
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise
        total = conn.execute("SELECT COUNT(*) FROM docs").fetchone()[0]
        res_info: dict = {"updated_files": updated, "total_docs": total, "problemas": with_avisos(problems)}
        if not force and updated and 0 < len(inserted_ids) <= 200:
            res_info["_inserted_ids"] = sorted(inserted_ids)
        if _keep_conn is not None:
            _keep_conn.append(conn)
            keep = True
        return res_info
    finally:
        if not keep:
            conn.close()


def index_verified(conn: sqlite3.Connection, root: Path, changed: list[tuple], removed: list[str],
                   memory_desc: dict[str, str] | None = None) -> int:
    """Indexa en `conn` fuentes que quien llama ya ha leido y verificado: (rel, tipo, bytes, sha256, mtime_ns,
    tamano). No abre archivos, no toma candados ni llama a Git: lo usa el MCP sobre una base `:memory:` privada.
    Si quien llama ya tiene una transaccion abierta (el servidor guarda las fuentes en la misma), va dentro de ella
    con un SAVEPOINT y el COMMIT final es suyo."""
    if not conn.in_transaction:
        ensure_schema(conn)
    if not changed and not removed:
        return 0
    anidada = conn.in_transaction
    conn.execute("SAVEPOINT index_verified" if anidada else "BEGIN IMMEDIATE")
    try:
        for rel, kind, data, digest, mtime_ns, size in changed:
            if kind == "doc" and Path(rel).suffix.lower() != ".md":
                try:
                    sections, _ = _extract_doc_sections(Path(rel), data)
                except Exception:  # documento corrupto: se omite, nunca rompe el indice
                    sections = []
                docs = _docs_for_sections(rel, sections)
            else:
                docs = _docs_for_file(root, rel, kind, decode_text(data), memory_desc=memory_desc)
            _delete_file_docs(conn, rel)
            _insert_docs(conn, rel, kind, docs)
            conn.execute("INSERT OR REPLACE INTO files VALUES (?,?,?,?)", (rel, mtime_ns, size, digest))
        for rel in removed:
            _delete_file_docs(conn, rel)
            conn.execute("DELETE FROM files WHERE path = ?", (rel,))
        _aplicar_sustituye(conn)
        conn.execute("DELETE FROM docs_vec WHERE id NOT IN (SELECT id FROM docs)")
        conn.execute("UPDATE meta SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT) WHERE key = 'generation'")
        conn.execute("RELEASE index_verified" if anidada else "COMMIT")
    except BaseException:
        if anidada:
            conn.execute("ROLLBACK TO index_verified")
            conn.execute("RELEASE index_verified")
        else:
            conn.execute("ROLLBACK")
        raise
    return len(changed) + len(removed)


