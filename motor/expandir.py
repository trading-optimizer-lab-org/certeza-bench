# ---------------------------------------------------------------------
# expand y for-file
# ---------------------------------------------------------------------
def get_doc(ctx: Ctx, doc_id: str) -> tuple[dict | None, str]:
    row = ctx.conn.execute(f"SELECT {DOC_SELECT} FROM docs d WHERE d.id = ?", (doc_id,)).fetchone()
    if row:
        return _row_to_cand(row), ""
    if len(doc_id) >= 8 and re.fullmatch(r"[a-z]{3}-[0-9a-f]+", doc_id):
        rows = ctx.conn.execute(f"SELECT {DOC_SELECT} FROM docs d WHERE d.id LIKE ? LIMIT 3", (doc_id + "%",)).fetchall()
        if len(rows) == 1:
            return _row_to_cand(rows[0]), ""
        if len(rows) > 1:
            return None, f"El id {doc_id} es ambiguo; usa el id completo"
    return None, f"No existe el id {doc_id}"


def _has_links(conn: sqlite3.Connection) -> bool:
    return conn.execute("SELECT 1 FROM doc_links LIMIT 1").fetchone() is not None


def _related_ctx(ctx: Ctx, doc_id: str, hops: int = 1, limit: int = 8, include_overturned: bool = False) -> list[dict]:
    start, _ = get_doc(ctx, doc_id)
    if start is None or not _has_links(ctx.conn):
        return []
    info: dict[str, dict] = {}
    first_of_file: dict[str, tuple[int, str]] = {}
    by_key: dict[str, list[str]] = {}
    for did, kind, file, ord_, title, section, status in ctx.conn.execute(
            "SELECT id, kind, file, ord, title, section, status FROM docs ORDER BY file, ord"):
        info[did] = {"kind": kind, "file": file, "title": title, "section": section, "status": status}
        if kind == "decision":
            by_key.setdefault(_link_key(title, path=False), []).append(did)
        elif file not in first_of_file:
            first_of_file[file] = (ord_, did)
    for file, (_, did) in first_of_file.items():
        for key in {_link_key(file), _link_key(info[did]["title"], path=False)} - {""}:
            by_key.setdefault(key, []).append(did)

    def active(did: str) -> bool:
        return include_overturned or info[did]["status"] not in OVERTURNED_STATUSES

    def same_unit(a: str, b: str) -> bool:
        if a == b:
            return True
        da, db = info[a], info[b]
        return da["file"] == db["file"] and not (da["kind"] == "decision" and db["kind"] == "decision")

    def resolve(target: str, kind: str) -> list[str]:
        if kind == "id":
            return [target] if target in info else sorted(i for i in info if i.startswith(target))
        return by_key.get(target, [])

    def neighbors(did: str) -> list[tuple[str, str]]:
        out = []
        for target, kind in ctx.conn.execute("SELECT dst_target, kind FROM doc_links WHERE src_id = ?", (did,)):
            out.extend((nid, "->") for nid in resolve(target, kind))
        d = info[did]
        id_keys = {did[:n] for n in range(10, len(did) + 1)}
        name_keys = {_link_key(d["title"], path=False)}
        if d["kind"] != "decision":
            name_keys.add(_link_key(d["file"]))
        keys = sorted(id_keys | (name_keys - {""}))
        rows = ctx.conn.execute(
            f"SELECT src_id, dst_target, kind FROM doc_links WHERE dst_target IN ({','.join('?' * len(keys))})", keys)
        for src, target, kind in rows:
            if (kind == "id" and target in id_keys) or (kind != "id" and target in name_keys):
                out.append((src, "<-"))
        return out

    start_id = start["id"]
    seen = {start_id}
    res: list[dict] = []

    def push(nid: str, direction: str, salto: int, via: str) -> bool:
        if nid in seen or nid not in info or same_unit(nid, start_id) or not active(nid):
            return False
        seen.add(nid)
        d = info[nid]
        res.append({"id": nid, "titulo": d["title"], "seccion": d["section"], "tipo": d["kind"],
                    "archivo": d["file"], "estado": d["status"], "dir": direction, "salto": salto, "via": via})
        return True

    hop1 = [nid for nid, direction in neighbors(start_id) if push(nid, direction, 1, "")]
    if hops >= 2:
        for mid in hop1:
            for nid, direction in neighbors(mid):
                if nid in info and not same_unit(nid, mid):
                    push(nid, direction, 2, mid)
    return res[:max(limit, 0)]


def related_docs(root_or_ctx, doc_id: str, hops: int = 1, limit: int = 8,
                 include_overturned: bool = False) -> list[dict]:
    """Vecinos de un documento por enlaces: salientes (->) y entrantes (<-), a 1 o 2 saltos."""
    if isinstance(root_or_ctx, Ctx):
        return _related_ctx(root_or_ctx, doc_id, hops, limit, include_overturned)
    with Ctx(Path(root_or_ctx)) as ctx:
        return _related_ctx(ctx, doc_id, hops, limit, include_overturned)


def _related_line(rel: list[dict]) -> str:
    outs = [f"[{r['id']}] {r['titulo']}" for r in rel if r["dir"] == "->"]
    ins = [f"[{r['id']}] {r['titulo']}" for r in rel if r["dir"] == "<-"]
    parts = (["-> " + ", ".join(outs)] if outs else []) + (["<- citado por: " + ", ".join(ins)] if ins else [])
    return "Relacionados: " + " | ".join(parts)


def expand_doc(root: Path, doc_id: str, query: str = "", max_chars: int = 0) -> str:
    with Ctx(root) as ctx:
        return expand_ctx(ctx, doc_id, query, max_chars)


_PREMISA_RE = re.compile(r"^\s*(?:[-*+]\s*)?\**\s*premisa falsa\s*\**\s*:")
_CORRECCION_RE = re.compile(r"^\s*(?:[-*+]\s*)?\**\s*correccion\s*\**\s*:")


def _norm_pregunta(texto: str) -> str:
    return " ".join(re.sub(r"[^\w\s]", " ", fold(texto)).split())


def _tras_dos_puntos(linea: str) -> str:
    return linea.split(":", 1)[1].strip().strip("*").strip()


def premisa_registrada(ctx: Ctx, query: str) -> dict | None:
    """Pregunta registrada como refutada en una seccion vigente (`Premisa falsa: <pregunta>` y `Corrección: <texto>`
    en la misma seccion). Exige coincidencia exacta de la pregunta normalizada (sin tildes, mayusculas ni
    signos; negaciones, fechas y nombres se conservan). Si dos secciones la corrigen distinto, no contesta."""
    q = _norm_pregunta(query)
    if not q:
        return None
    hallados: dict[str, dict] = {}
    for did, file, title, section, body in ctx.conn.execute(
            "SELECT id, file, title, section, body FROM docs WHERE status != 'overturned' AND body LIKE '%premisa falsa%'"):
        lineas = (body or "").splitlines()
        preguntas = [_norm_pregunta(_tras_dos_puntos(l)) for l in lineas if _PREMISA_RE.match(fold(l))]
        correcciones = [_tras_dos_puntos(l) for l in lineas if _CORRECCION_RE.match(fold(l))]
        if q in preguntas and len(correcciones) == 1 and correcciones[0]:
            hallados.setdefault(correcciones[0], {"id": did, "file": file, "title": title, "section": section,
                                                  "correccion": correcciones[0]})
    return next(iter(hallados.values())) if len(hallados) == 1 else None


def expand_ctx(ctx: Ctx, doc_id: str, query: str = "", max_chars: int = 0) -> str:
    c, err = get_doc(ctx, doc_id)
    if c is None:
        return err
    if query:
        terms = _query_terms(tokenize_query(query), ctx.syn)
        passage = extract_passage(c["body"], c["description"], terms, max_chars or ASK_MAX_CHARS,
                                  head=f"{c['title']} {c['section']}") or ""
        sec = c["section"] if c["section"] and c["section"] != c["title"] else ""
        return f"[{c['id']}] {c['title']}" + (f" › {sec}" if sec else "") + f"{_flags(c, ctx)}: {passage}"
    header = [f"# {c['title']} [{c['id']}] ({c['file']})"]
    if c["section"] and c["section"] != c["title"]:
        header.append(f"Sección: {c['section']}")
    if c["description"]:
        header.append(f"Resumen: {c['description']}")
    if c["status"] == "overturned":
        header.append(f"AVISO: decisión ANULADA, sustituida por {c['superseded_by']}")
    flags = _flags(c, ctx)
    if "REVISAR" in flags:
        header.append(f"Avisos:{flags}")
    text = "\n".join(header) + "\n\n" + c["body"]
    rel = _related_ctx(ctx, c["id"])
    return text.rstrip("\n") + "\n\n" + _related_line(rel) if rel else text


def for_file_docs(root: Path, target_path: str, limit: int = 5, include_overturned: bool = False) -> list[dict]:
    """Decisiones, notas y avisos sobre una ruta, usando el indice de rutas y FTS (sin leer todo)."""
    t0 = time.perf_counter()
    norm = _norm_path(target_path)
    p_obj = PurePosixPath(norm)
    fname, stem = p_obj.name, p_obj.stem
    parent = p_obj.parent.name if p_obj.parent.name not in ("", ".") else ""
    with Ctx(root) as ctx:
        ids: set[str] = set()
        q = "SELECT id FROM doc_paths WHERE path = ? OR path = ? OR path LIKE ? ESCAPE '\\'"
        like = "%/" + fname.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        ids.update(r[0] for r in ctx.conn.execute(q, (norm, fname, like)))
        meta: dict = {}
        for term in {fname, stem, parent} - {""}:
            if len(term) >= 4:
                for c in _run_fts(ctx, fts_phrase(term), 200, include_overturned, meta):
                    ids.add(c["id"])
        rows = []
        status = "" if include_overturned else "AND d.status != 'overturned'"
        for i in range(0, len(ids), 500):
            chunk = list(ids)[i:i + 500]
            rows.extend(_row_to_cand(r) for r in ctx.conn.execute(
                f"SELECT {DOC_SELECT} FROM docs d WHERE d.id IN ({','.join('?' * len(chunk))}) {status}", chunk))
        scored = []
        for c in rows:
            refs = json.loads(c["referenced_paths"]) if c["referenced_paths"] else []
            score = 0.0
            for rp in refs:
                rp_norm = _norm_path(rp)
                if rp_norm == norm or norm.endswith("/" + rp_norm) or rp_norm.endswith("/" + norm):
                    score += 100.0
                elif fname and (rp_norm.endswith("/" + fname) or rp_norm == fname):
                    score += 60.0
            hay = f"{c['title']}\n{c['description']}\n{c['section']}\n{c['body']}".lower()
            if norm and norm in hay:
                score += 40.0
            if fname and len(fname) >= 4 and fname in hay:
                score += 25.0
            if stem and len(stem) >= 4 and re.search(rf"\b{re.escape(stem)}\b", hay):
                score += 10.0
            if parent and len(parent) >= 4 and re.search(rf"\b{re.escape(parent)}\b", hay):
                score += 4.0
            if score > 0:
                scored.append((score * (1.15 if c["kind"] == "nota" else 1.0), c))
        scored.sort(key=lambda x: (-x[0], x[1]["id"]))
        out, seen_notes = [], set()
        for sc, c in scored:
            if c["kind"] == "nota":
                if c["file"] in seen_notes:
                    continue
                seen_notes.add(c["file"])
            c["origen"] = "ruta"
            out.append(_result_from(ctx, c, [fold(stem)], sc))
            if len(out) >= limit:
                break
    log_query(root, "for-file", target_path, len(out), (time.perf_counter() - t0) * 1000.0, "rutas")
    return out


def format_search_output(results: list[dict]) -> str:
    if not results:
        return "Sin resultados."
    lines = []
    for r in results:
        flags = []
        if r.get("stale_git"):
            flags.append("[REVISAR: código modificado]")
        if r.get("stale_days", 0) > DIAS_CADUCA:
            flags.append(f"[REVISAR: {r['stale_days']}d sin confirmar]")
        if not flags and r.get("stale"):
            flags.append("[REVISAR]")
        if r.get("cita_anulada"):
            flags.append("[REVISAR: cita una decisión anulada]")
        if r["status"] == "overturned":
            flags.append(f"[ANULADA->{r['superseded_by']}]")
        flag_str = (" " + " ".join(flags)) if flags else ""
        sec_str = f" ({r['section']})" if r["section"] and r["section"] != r["title"] else ""
        lines.append(f"{r['id']} | {r['kind']} | {r['title']}{sec_str}{flag_str}: {r['snippet']}")
    return "\n".join(lines)


