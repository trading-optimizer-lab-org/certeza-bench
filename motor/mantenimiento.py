# =====================================================================
# CONFIRMAR NOTAS, BUZON, ARRANQUE Y LINT
# =====================================================================
def confirm_note(root: Path, note_ref: str, autor: str = "") -> str:
    """Renueva `confirmada:` solo en notas de memoria/notas o de extra_dirs. Si la nota estaba en cuarentena, la saca
    (`confianza: verificada`) y anota quien la confirma en `confirmada_por:` (`autor` o, si falta, user.name de Git).
    Con `autor` explicito lo anota siempre. Una nota sin cuarentena ni `autor` queda como siempre."""
    partes_ref = [x for x in str(note_ref).replace("\\", "/").split("/") if x not in ("", ".")]
    if any(_es_nombre_reservado_win(x) for x in partes_ref):
        raise PermissionError(f"Nombre de archivo reservado en Windows no permitido: {note_ref}")
    root_r = root.resolve()
    cfg = load_config(root_r)
    allowed = [root_r / "memoria" / "notas"] + [p for _, p in resolve_extra_dirs(root_r, cfg)[0]]
    p = Path(note_ref)
    cands = [p] if p.is_absolute() else [root_r / "memoria" / "notas" / note_ref, root_r / note_ref]
    target = next((c.resolve() for c in cands if c.exists()), None)
    if target is None:
        raise FileNotFoundError(f"No existe la nota: {note_ref}")
    if target.suffix.lower() != ".md" or not any(is_within(target, a) for a in allowed):
        raise PermissionError(f"Solo se confirman notas .md de memoria/notas o de extra_dirs: {note_ref}")
    hoy = time.strftime("%Y-%m-%d")
    _code_repo = get_code_repo(root_r, cfg)
    _sha = _git_head_sha(_code_repo)
    head = _sha[:7] if _sha else git_cmd(_code_repo, "rev-parse", "--short", "HEAD")
    with lock_for(root_r, "datos"):
        raw, bom = read_text_strict(target)
        fm = re.match(r"\A---[ \t]*\r?\n(.*?)^---[ \t]*\r?$", raw, re.S | re.M)
        if fm and re.search(r"(?m)^fuente_sha:", fm.group(1)):
            # Confirmar a mano es revisar contra la fuente: su huella pasa a la actual y deja de salir [REVISAR].
            raw = raw[:fm.start(1)] + _refrescar_fuente_sha(root_r, fm.group(1)) + raw[fm.end(1):]
            fm = re.match(r"\A---[ \t]*\r?\n(.*?)^---[ \t]*\r?$", raw, re.S | re.M)
        m_conf = re.search(r"(?m)^confianza:[ \t]*([^\r\n]*?)[ \t]*\r?$", fm.group(1)) if fm else None
        en_cuarentena = bool(m_conf) and procedencia_confianza(m_conf.group(1)) == "cuarentena"
        quien = re.sub(r"\s+", " ", autor or "").strip()
        if en_cuarentena and not quien:
            quien = procedencia_confirmador(root_r, cfg)
        if en_cuarentena or quien:
            nl = "\r\n" if "\r\n" in raw else "\n"
            cab = fm.group(1) if fm else ""
            if en_cuarentena:
                cab = re.sub(r"(?m)^confianza:[^\r\n]*", "confianza: verificada", cab, count=1)
            if quien:
                linea = f"confirmada_por: {quien}"
                if re.search(r"(?m)^confirmada_por:", cab):
                    cab = re.sub(r"(?m)^confirmada_por:[^\r\n]*", lambda _m: linea, cab, count=1)
                else:
                    cab = cab + ("" if not cab or cab.endswith("\n") else nl) + linea + nl
            raw = (raw[:fm.start(1)] + cab + raw[fm.end(1):]) if fm else f"---{nl}{cab}---{nl}{nl}" + raw
        if re.search(r"(?m)^confirmada:\s*.*$", raw):
            raw = re.sub(r"(?m)^confirmada:\s*.*$", f"confirmada: {hoy}", raw, count=1)
        elif raw.startswith("---"):
            raw = re.sub(r"(?m)^---\s*$", f"---\nconfirmada: {hoy}", raw, count=1)
        else:
            raw = f"---\nconfirmada: {hoy}\n---\n\n" + raw
        if head and re.search(r"(?m)^verified_commit:\s*.*$", raw):
            raw = re.sub(r"(?m)^verified_commit:\s*.*$", f"verified_commit: {head}", raw, count=1)
        write_atomic(target, (b"\xef\xbb\xbf" if bom else b"") + raw.encode("utf-8"))
    build_index(root_r)
    return (f"Confirmada {target.name} ({hoy}" + (f", commit {head}" if head else "") + (f", por {quien}" if quien else "")
            + ")" + (": sale de la cuarentena." if en_cuarentena else "."))


def inbox_add(root: Path, agent: str, section: str, text: str) -> Path:
    import secrets

    inbox_dir = mem_dir(root) / "inbox"
    safe_agent = re.sub(r"[^a-zA-Z0-9_-]", "", agent) or "agente"
    safe_section = re.sub(r"[\r\n]+", " ", section).strip() or "General"
    fname = f"{time.strftime('%Y%m%d-%H%M%S')}-{safe_agent}-{os.getpid()}-{secrets.token_hex(3)}.md"
    content = f"---\nagent: {safe_agent}\nsection: {safe_section}\ndate: {time.strftime('%Y-%m-%d')}\n---\n{text.strip()}\n"
    p = inbox_dir / fname
    write_atomic(p, content)  # el temporal no acaba en .md, asi que flush nunca lee medio archivo
    return p


def inbox_flush(root: Path) -> int:
    """Integra los avisos en estado.md. Idempotente: si se corta a medias, no duplica."""
    inbox_dir = mem_dir(root) / "inbox"
    if not inbox_dir.exists():
        return 0
    with lock_for(root, "datos"):
        files = sorted(inbox_dir.glob("*.md"))
        if not files:
            return 0
        estado_path = root / "memoria" / "estado.md"
        # Lectura estricta: si estado.md o un aviso no estan en UTF-8 se aborta sin tocar nada.
        estado = read_text_strict(estado_path)[0] if estado_path.exists() else "# Estado\n"
        present = {l.strip() for l in estado.splitlines()}
        nuevas = []
        for f in files:
            meta, body = parse_frontmatter(read_text_strict(f)[0])
            line = f"- [{meta.get('date', time.strftime('%Y-%m-%d'))} · {meta.get('agent', 'agente')} · {meta.get('section', 'General')}] {' '.join(body.split())}"
            if line.strip() not in present and line not in nuevas:
                nuevas.append(line)
        if nuevas:
            marker = "## Avisos de chats paralelos"
            sep = "\n" if marker in estado else f"\n\n{marker}\n"
            write_atomic(estado_path, estado.rstrip() + sep + "\n".join(nuevas) + "\n")
        for f in files:
            f.unlink(missing_ok=True)
    return len(files)


def boot_check(root: Path) -> dict:
    """Peso exacto de lo que se carga al arrancar (sigue los @imports de CLAUDE.md)."""
    seen: set[Path] = set()
    files: dict[str, int] = {}
    claude_md = root / "CLAUDE.md"
    if claude_md.exists():
        pending = [claude_md]
    else:
        pending = [p for p in [root / "AGENTS.md", *sorted((root / "memoria").glob("estado*.md")),
                               root / "memoria" / "lecciones.md"] if p.exists()]
    if (root / "memoria" / "pendientes.md").exists():
        pending.append(root / "memoria" / "pendientes.md")
    while pending:
        f = pending.pop()
        if f in seen or not f.exists():
            continue
        seen.add(f)
        txt = read_text(f)
        try:
            rel_key = f.resolve().relative_to(root.resolve()).as_posix()
        except ValueError:
            rel_key = str(f)
        files[rel_key] = len(txt.encode("utf-8"))
        for imp in re.findall(r"^@(\S+)", txt, re.M):
            pending.append(Path(os.path.expanduser(imp)) if imp.startswith("~") else (f.parent / imp))
    cfg = load_config(root)
    hard_cap = int(cfg.get("boot_hard_cap_kb", BOOT_TARGET_KB)) * KB
    target = int(cfg.get("boot_target_kb", BOOT_TARGET_KB)) * KB
    total = sum(files.values())
    return {
        "total_bytes": total, "total_kb": round(total / KB, 2), "target_ok": total <= target,
        "hard_cap_ok": total <= hard_cap, "hard_cap_kb": hard_cap // KB, "files": files,
        "code_drift": check_code_drift(root),
    }


def _check_code_drift_fast(root: Path, code_repo: Path, max_commits: int) -> tuple[bool, list[str], int, str]:
    """Comprueba drift sin lanzar git si reflog o la cache (head_sha, since_ts, max_commits) ya deciden.
    Devuelve (resuelto, commits, since_ts, head_sha)."""
    if not (code_repo / ".git").exists():
        return True, [], 0, ""
    mem_p = root / "memoria"
    since_ts = -1
    try:
        with os.scandir(mem_p) as it:
            for e in it:
                if e.name.startswith("estado") and e.name.endswith(".md") and e.is_file():
                    ts = int(e.stat().st_mtime)
                    if ts > since_ts:
                        since_ts = ts
    except OSError:
        return True, [], 0, ""
    if since_ts < 0:
        return True, [], 0, ""
    since_ts += 120
    head_sha = _git_head_sha(code_repo)
    if head_sha:
        reflog = _git_reflog_head_ts(code_repo)
        if reflog is not None and reflog[0] == head_sha and reflog[1] < since_ts:
            return True, [], since_ts, head_sha
        cache_p = root / "memoria" / ".mem" / "git-arranque.json"
        try:
            cached = json.loads(cache_p.read_text(encoding="utf-8"))
            if (isinstance(cached, dict) and cached.get("head") == head_sha
                    and cached.get("since") == since_ts and cached.get("n") == max_commits
                    and isinstance(cached.get("out"), list)):
                return True, list(cached["out"]), since_ts, head_sha
        except (OSError, ValueError):
            pass
    return False, [], since_ts, head_sha


def _trunc_commit_line(line: str, limit: int = 76) -> str:
    return line if len(line) <= limit else (line[:limit - 1].rstrip() + "…")


def _check_code_drift_git(root: Path, code_repo: Path, since_ts: int, max_commits: int, head_sha: str) -> list[str]:
    out = git_cmd(code_repo, "log", f"--since=@{since_ts}", f"-n{max_commits}", "--pretty=format:%h %ad %s",
                  "--date=short", "--", ".", ":(exclude)memoria")
    commits = [_trunc_commit_line(line.strip()) for line in out.splitlines() if line.strip()] if out else []
    if head_sha and os.environ.get("MEM_SOLO_LECTURA") != "1":
        cache_p = root / "memoria" / ".mem" / "git-arranque.json"
        try:
            cache_p.parent.mkdir(parents=True, exist_ok=True)
            cache_p.write_text(
                json.dumps({"head": head_sha, "since": since_ts, "n": max_commits, "out": commits}, ensure_ascii=False),
                encoding="utf-8",
            )
        except OSError:
            pass
    return commits


def check_code_drift(root: Path, max_commits: int = 5, _cfg: dict | None = None) -> list[str]:
    cfg = load_config(root) if _cfg is None else _cfg
    code_repo = get_code_repo(root, cfg)
    resuelto, commits, since_ts, head_sha = _check_code_drift_fast(root, code_repo, max_commits)
    if resuelto:
        return commits
    return _check_code_drift_git(root, code_repo, since_ts, max_commits, head_sha)


def _porcelain_paths(line: str) -> list[str]:
    """Rutas de una linea de `git status --porcelain` (git_cmd quita el espacio inicial de la primera)."""
    m = re.match(r"^\s*\S{1,2}\s+(.+)$", line)
    if not m:
        return []
    return [p.strip().strip('"') for p in m.group(1).split(" -> ") if p.strip()]


def check_uncommitted_changes(root: Path, max_files: int = 5, _cfg: dict | None = None) -> dict:
    cfg = load_config(root) if _cfg is None else _cfg
    code_repo = get_code_repo(root, cfg)
    if not (code_repo / ".git").exists():
        return {"total": 0, "archivos": []}
    archivos = []
    # --no-renames y :(exclude)memoria evitan detectar renombres y escanear memoria/ (~20 ms menos en Windows).
    for line in git_cmd(code_repo, "-c", "core.fscache=true", "status", "--porcelain", "--no-renames",
                        "--", ".", ":(exclude)memoria").splitlines():
        paths = [p[2:] if p.startswith("./") else p for p in _porcelain_paths(line)]
        if paths and not all(p.startswith("memoria/") for p in paths):
            archivos.append(paths[-1])
    return {"total": len(archivos), "archivos": archivos[:max_files]}


def _run_startup(root: Path) -> dict:
    """Arranque comun (hook session-start y `mem.py arranque`): nube, inbox, drift, cambios y conflictos."""
    avisos: list[str] = []
    sync_msg = trigger_cloud_sync(root, "pull")
    if sync_msg:
        avisos.append(sync_msg)
    flushed = inbox_flush(root)
    if flushed:
        trigger_cloud_sync(root, "push")  # estado.md cambio aqui: que suba como cualquier otra edicion
        avisos.append(f"Integrados {flushed} avisos pendientes de chats paralelos en memoria/estado.md.")
    cfg = load_config(root)
    code_repo = get_code_repo(root, cfg)
    if (code_repo / ".git").exists():
        resuelto, drift, since_ts, head_sha = _check_code_drift_fast(root, code_repo, 4)
        if resuelto:
            unc = check_uncommitted_changes(root, 5, cfg)
        else:
            # Solo crea un hilo ligero si drift realmente necesita lanzar git log.
            import threading

            drift_box: list[list[str]] = [[]]
            th = threading.Thread(
                target=lambda: drift_box.__setitem__(0, _check_code_drift_git(root, code_repo, since_ts, 4, head_sha)),
                daemon=True,
            )
            th.start()
            unc = check_uncommitted_changes(root, 5, cfg)
            th.join()
            drift = drift_box[0]
    else:
        drift = []
        unc = {"total": 0, "archivos": []}
    if drift:
        avisos.append("Commits de codigo posteriores a memoria/estado.md (revisar si el estado se quedo atras):\n"
                      + "\n".join(f"  - {_trunc_commit_line(c)}" for c in drift))
    if unc["total"]:
        resto = unc["total"] - len(unc["archivos"])
        lista = ", ".join(unc["archivos"]) + (f" +{resto} mas" if resto else "")
        avisos.append(f"Cambios sin commit fuera de memoria/: {unc['total']} archivo(s) ({lista})")
    conf = conflict_files(root)
    if conf:
        avisos.append(f"{len(conf)} archivo(s) en conflicto con la nube en memoria/.mem/conflictos "
                      "(resuelve con: certeza.py nube resolver)")
    return {"avisos": avisos, "sync": sync_msg, "inbox": flushed, "drift_commits": drift,
            "uncommitted": unc, "conflictos": conf}


def _lesson_tokens(line: str) -> set[str]:
    clean = re.sub(r"\d{4}-\d{2}-\d{2}", " ", fold(line))
    clean = re.sub(r"[^\w\s]", " ", clean)
    stop = {
        "para", "como", "pero", "este", "esta", "esto", "todo", "cada", "solo",
        "antes", "nunca", "siempre", "motivo", "usuario", "cuando", "sobre",
        "hacer", "usar", "debe", "deben", "puede", "pueden", "entre", "desde", "hasta",
    }
    return {w for w in clean.split() if len(w) >= 4 and w not in stop}


def find_duplicate_lessons(root: Path) -> list[str]:
    agents, lecc = root / "AGENTS.md", root / "memoria" / "lecciones.md"
    if not agents.exists() or not lecc.exists():
        return []
    ag_sets = [_lesson_tokens(l) for l in read_text(agents).splitlines() if len(l.strip()) > 25]
    dups = []
    for l in read_text(lecc).splitlines():
        ls = l.strip()
        if not ls.startswith("- "):
            continue
        toks = _lesson_tokens(ls)
        if len(toks) < 5:
            continue
        for s_ag in ag_sets:
            inter = len(toks & s_ag)
            if s_ag and inter >= 5 and inter / min(len(toks), len(s_ag)) >= 0.65:
                dups.append(ls[:95])
                break
    return dups


def find_repeated_lessons(root: Path) -> list[dict]:
    lecc = root / "memoria" / "lecciones.md"
    if not lecc.exists():
        return []
    items = [(l.strip(), _lesson_tokens(l)) for l in read_text(lecc).splitlines()
             if l.strip().startswith("- ") and len(l.strip()) > 15]
    used: set[int] = set()
    groups: list[dict] = []
    for i, (line_i, toks_i) in enumerate(items):
        if i in used:
            continue
        explicit = bool(re.search(r"(\[\d+x\]|\(\d+x\)|\brepetid[ao]\b)", line_i, re.I))
        cluster = [line_i]
        used.add(i)
        if len(toks_i) >= 4:
            for j in range(i + 1, len(items)):
                line_j, toks_j = items[j]
                if j in used or len(toks_j) < 4:
                    continue
                inter = len(toks_i & toks_j)
                if inter >= 3 and inter / min(len(toks_i), len(toks_j)) >= 0.45:
                    cluster.append(line_j)
                    used.add(j)
        if len(cluster) >= 2 or explicit:
            groups.append({"count": max(2, len(cluster)), "lines": cluster})
    return groups


def conflict_files(root: Path) -> list[str]:
    d = mem_dir(root) / "conflictos"
    if not d.is_dir():
        return []
    return sorted(p.relative_to(d).as_posix() for p in d.rglob("*") if p.is_file())


def code_repo_bases(root_r: Path, cfg: dict) -> list[Path]:
    """code_repo, la raiz, extra_code_repos de config.json y los worktrees git activos de todos ellos.
    Una ruta que solo existe en la rama de otro worktree (copia hermana) no es una ruta borrada."""
    repos = [get_code_repo(root_r, cfg), root_r]
    extra = cfg.get("extra_code_repos") or []
    for raw in [extra] if isinstance(extra, str) else extra if isinstance(extra, list) else []:
        if isinstance(raw, str) and raw.strip():
            p = Path(raw.strip())
            repos.append(p if p.is_absolute() else (root_r / p).resolve())
    bases: list[Path] = []
    for repo in repos:
        bases.append(repo)
        for line in git_cmd(repo, "worktree", "list", "--porcelain").splitlines():
            if line.startswith("worktree "):
                bases.append(Path(line[len("worktree "):].strip()))
    unicas: dict[str, Path] = {}
    for b in bases:
        unicas.setdefault(os.path.normcase(str(b)), b)
    return list(unicas.values())


def find_missing_referenced_paths(root: Path, cfg: dict) -> list[str]:
    """Decisiones vigentes y notas (no historico) que citan rutas que ya no existen en disco."""
    root_r = root.resolve()
    bases = code_repo_bases(root_r, cfg) + [p for _, p in resolve_extra_dirs(root_r, cfg)[0]]

    def existe(rp: str) -> bool:
        try:
            p = Path(rp)
            if p.is_absolute():
                return p.exists()
            return any((b / p).exists() for b in bases)
        except (OSError, ValueError):
            return False

    docs: list[tuple[str, list[str]]] = []
    recs, _ = resolve_decisions(read_decisions_raw(root)[0])
    for rec in recs:
        if rec["status"] == "active":
            docs.append((rec["id"], [str(p) for p in rec.get("referenced_paths") or []]))
    notas = root / "memoria" / "notas"
    if notas.is_dir():
        for n in sorted(notas.glob("*.md")):
            if n.name == "MEMORY.md" or "historico" in n.name.lower():
                continue
            meta, _ = parse_frontmatter(read_text(n))
            ref_raw = meta.get("referenced_paths") or meta.get("code_paths") or ""
            docs.append((f"la nota {n.name}", re.split(r"[,;]", ref_raw)))
    avisos = []
    for label, paths in docs:
        faltan = []
        for rp in (p.strip() for p in paths):
            if not rp or rp.lower().startswith(("http://", "https://")) or any(c in rp for c in "*?["):
                continue
            if rp not in faltan and not existe(rp):
                faltan.append(rp)
        if faltan:
            mas = f" (+{len(faltan) - 1} mas)" if len(faltan) > 1 else ""
            avisos.append(f"[REVISAR] {label} cita ruta(s) que ya no existen en disco: {faltan[0]}{mas}")
    if len(avisos) > 15:
        avisos = avisos[:15] + [f"[REVISAR] y {len(avisos) - 15} documento(s) mas citan rutas que ya no existen"]
    return avisos


# Consolidacion verificada (F45): la cabecera `fuente_sha:` de una nota generada guarda, por fuente,
# "<fuente>:<bytes>:<sha256>" del archivo del que salio. Si el archivo ya no empieza por esos mismos bytes (se edito
# o se borro algo), la nota sale [REVISAR]; nunca se reescribe. Que solo crezca por el final (chat o sesion con
# mensajes nuevos) no cuenta como cambio.
_FUENTE_SHA_ITEM_RE = _lre(r"""^[ \t]*-[ \t]*["']?([a-z0-9][a-z0-9-]*):(\d+):([0-9a-f]{64})["']?[ \t]*\r?$""")


def fuente_sha_items(raw: str) -> list[tuple[str, int, str]]:
    """(fuente, bytes, sha256) de la lista `fuente_sha:` del encabezado; [] si no la hay."""
    fm = re.match(r"\A﻿?---[ \t]*\r?\n(.*?)^---[ \t]*\r?$", raw, re.S | re.M)
    if not fm:
        return []
    out, dentro = [], False
    for linea in fm.group(1).splitlines():
        if re.match(r"^fuente_sha:[ \t]*$", linea):
            dentro = True
            continue
        if dentro:
            m = _FUENTE_SHA_ITEM_RE.match(linea)
            if not m:
                break
            out.append((m.group(1), int(m.group(2)), m.group(3)))
    return out


def huella_prefijo(ruta: Path, n: int | None = None) -> str:
    """sha256 de los `n` primeros bytes del archivo (o de todo si n es None), leyendo por bloques."""
    import hashlib

    h, falta = hashlib.sha256(), n
    with open(ruta, "rb") as fh:
        while falta is None or falta > 0:
            bloque = fh.read(1 << 20 if falta is None else min(1 << 20, falta))
            if not bloque:
                break
            h.update(bloque)
            if falta is not None:
                falta -= len(bloque)
    return h.hexdigest()


def ruta_fuente_ingesta(root: Path, fuente: str) -> Path | None:
    """Archivo de origen de una fuente de `certeza ingerir` (estado local, no se sube); None si no se sabe."""
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", fuente or ""):
        return None
    p = mem_dir(root) / "ingesta" / "fuentes" / fuente / "fuente.json"
    try:
        ruta = json.loads(p.read_text(encoding="utf-8")).get("ruta") if p.is_file() else ""
    except (OSError, ValueError, AttributeError):
        return None
    return Path(ruta) if ruta else None


def estado_fuente(ruta: Path | None, tam: int, sha: str) -> str:
    """igual | crecio | cambiada | desconocida (sin ruta conocida o el archivo ya no esta: no se puede comprobar)."""
    try:
        if ruta is None or not ruta.is_file():
            return "desconocida"
        actual = ruta.stat().st_size
        if actual < tam:
            return "cambiada"
        if huella_prefijo(ruta, tam) != sha:
            return "cambiada"
        return "igual" if actual == tam else "crecio"
    except OSError:
        return "desconocida"


def notas_fuente_cambiada(root: Path) -> list[dict]:
    """Notas de memoria/notas cuya fuente cambio desde que se consolidaron. Solo lee: no toca ninguna nota."""
    notas = root / "memoria" / "notas"
    if not notas.is_dir():
        return []
    out, cache = [], {}
    for n in sorted(notas.glob("*.md")):
        try:
            items = fuente_sha_items(read_text(n))
        except OSError:
            continue
        for fuente, tam, sha in items:
            clave = (fuente, tam, sha)
            if clave not in cache:
                cache[clave] = estado_fuente(ruta_fuente_ingesta(root, fuente), tam, sha)
            if cache[clave] == "cambiada":
                out.append({"nota": n.name, "fuente": fuente,
                            "aviso": f"[REVISAR] la nota {n.name} sale de la fuente '{fuente}', que ha cambiado desde "
                                     "que se consolido: revisala contra la fuente y confirmala (mem.py confirm)"})
                break
    return out


def _refrescar_fuente_sha(root: Path, cab: str) -> str:
    """Al confirmar una nota a mano: la huella de cada fuente pasa a la de su archivo actual (si se puede leer)."""
    def nueva(m: re.Match) -> str:
        ruta = ruta_fuente_ingesta(root, m.group(2))
        try:
            if ruta is None or not ruta.is_file():
                return m.group(0)
            return f'{m.group(1)}"{m.group(2)}:{ruta.stat().st_size}:{huella_prefijo(ruta)}"'
        except OSError:
            return m.group(0)
    return re.sub(r"""(?m)^([ \t]*-[ \t]*)["']?([a-z0-9][a-z0-9-]*):\d+:[0-9a-f]{64}["']?[ \t]*(?=\r?$)""", nueva, cab)


def lint_project(root: Path, fast: bool = False) -> list[str]:
    avisos: list[str] = []
    mem = root / "memoria"
    cfg = load_config(root)
    if cfg.get("_error"):
        avisos.append(cfg["_error"])
    for patron, maximo in LIMITES.items():
        for f in root.glob(patron):
            n = f.stat().st_size
            if n > maximo:
                avisos.append(f"{f.relative_to(root).as_posix()} pesa {n / KB:.1f} KB; maximo {maximo // KB} KB")
    b = boot_check(root)
    if not b["hard_cap_ok"]:
        avisos.append(f"arranque pesa {b['total_kb']} KB; tope duro {b['hard_cap_kb']} KB")
    dups = find_duplicate_lessons(root)
    if dups:
        avisos.append(f"{len(dups)} leccion(es) duplicada(s) en AGENTS.md (ej: {dups[0][:65]}...)")
    agents_p = root / "AGENTS.md"
    if agents_p.exists() and (mem / "decisiones.jsonl").exists() and "decisiones.md" in read_text(agents_p):
        avisos.append("AGENTS.md aun menciona 'decisiones.md' (el proyecto usa decisiones.jsonl)")
    for f in mem.glob("estado*.md"):
        largas = [i for i, l in enumerate(read_text(f).splitlines(), 1) if len(l) > LINEA_LARGA]
        if largas:
            avisos.append(f"{f.relative_to(root).as_posix()} tiene linea larga ({largas[0]})")

    files, problems = data_files(root, cfg)
    avisos.extend(problems)
    targets = [(n, root / n) for n in ("AGENTS.md", "CLAUDE.md") if (root / n).is_file()] + files
    avisos.extend(scan_secrets(targets))
    avisos.extend(privacidad_avisos(targets, cfg))
    raw, bad = read_decisions_raw(root)
    if bad:
        avisos.append(f"decisiones.jsonl tiene {len(bad)} linea(s) corrupta(s) que se ignoran (lineas {', '.join(map(str, bad[:5]))})")
    _, info = resolve_decisions(raw)
    for old, news in info["forks"].items():
        avisos.append(f"la decision {old} esta sustituida por varias a la vez (bifurcacion): {', '.join(news)}")
    conf = conflict_files(root)
    if conf:
        avisos.append(f"{len(conf)} archivo(s) en conflicto con la nube en memoria/.mem/conflictos (resuelve con: certeza.py nube resolver)")

    notas_con_hoy = []
    for rel, f in files:
        if not rel.endswith(".md"):
            continue
        if rel == "memoria/lecciones.md" or re.fullmatch(r"memoria/estado[^/]*\.md", rel):
            n = len(relative_time_hits(read_text(f)))
            if n:
                avisos.append(f"{rel} usa {n} veces palabras relativas ('hoy'/'ayer'/'mañana')")
        elif rel.startswith("memoria/notas/") and relative_time_hits(read_text(f)):
            notas_con_hoy.append(f.name)
    if notas_con_hoy and not fast:
        avisos.append(f"{len(notas_con_hoy)} notas usan palabras relativas: {', '.join(notas_con_hoy[:4])}")

    indice = mem / "notas" / "MEMORY.md"
    texto_indice = read_text(indice) if indice.exists() else ""
    notas = [p for p in (mem / "notas").glob("*.md") if p.name != "MEMORY.md"] if (mem / "notas").exists() else []
    for n in notas:
        t = read_text(n)
        if indice.exists() and n.name not in texto_indice and "buscador" not in texto_indice.lower():
            avisos.append(f"la nota {n.name} no esta en MEMORY.md")
        m = re.search(r"confirmada:\s*(\d{4}-\d{2}-\d{2})", t) or re.search(r"modified:\s*(\d{4}-\d{2}-\d{2})", t)
        if m and m.group(1) > FECHA_PLANTILLA and not re.search(r"^\s*fuente:", t, re.M):
            avisos.append(f"la nota {n.name} no tiene 'fuente:'")
        if not fast and "historico" not in n.name.lower():
            fecha = time.mktime(time.strptime(m.group(1), "%Y-%m-%d")) if m else n.stat().st_mtime
            dias = int((time.time() - fecha) / 86400)
            if dias > DIAS_CADUCA:
                avisos.append(f"[REVISAR] la nota {n.name} lleva {dias} dias sin confirmarse (>{DIAS_CADUCA}d)")
    if not fast and find_repeated_lessons(root):
        avisos.append(
            f"{len(find_repeated_lessons(root))} grupo(s) de lecciones repetidas candidatas a candado automatico "
            "(ejecuta: python memoria/mem.py lecciones-repetidas)"
        )
    if not fast:
        avisos.extend(find_missing_referenced_paths(root, cfg))
        avisos.extend(r["aviso"] for r in notas_fuente_cambiada(root))
    return avisos


