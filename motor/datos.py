# =====================================================================
# MANIFIESTO DE DATOS (compartido por indice, lint y nube)
# =====================================================================
def resolve_extra_dirs(root: Path, cfg: dict) -> tuple[list[tuple[str, Path]], list[str]]:
    """Valida extra_dirs: deben existir, ser carpetas y estar dentro del proyecto."""
    root_r = root.resolve()
    out: list[tuple[str, Path]] = []
    problems: list[str] = []
    raw_list = cfg.get("extra_dirs") or []
    if not isinstance(raw_list, list):
        return [], ["extra_dirs debe ser una lista; se ignora"]
    for raw in raw_list:
        if not isinstance(raw, str) or not raw.strip():
            problems.append(f"extra_dirs contiene un valor no valido ({raw!r}); se omite")
            continue
        p = Path(raw.strip())
        try:
            pr = (p if p.is_absolute() else root_r / p).resolve()
        except OSError:
            problems.append(f"extra_dirs '{raw}' no se puede resolver; se omite")
            continue
        if not is_within(pr, root_r) or pr == root_r:
            problems.append(f"extra_dirs '{raw}' esta fuera del proyecto o es su raiz; se omite")
            continue
        if not pr.is_dir():
            problems.append(f"extra_dirs '{raw}' no existe o no es una carpeta; se omite")
            continue
        out.append((pr.relative_to(root_r).as_posix(), pr))
    return out, problems


def _es_nombre_reservado_win(parte: str) -> bool:
    """Detecta nombres reservados de dispositivo de Windows con una o varias extensiones (CON.txt.md, NUL.foo.md...)."""
    return parte.split(".", 1)[0].rstrip(" ").upper() in _WIN_RESERVED


def is_data_rel(rel: str, extra_rels: list[str]) -> bool:
    """Politica unica de rutas de datos (relativas, POSIX, sin ejecutables)."""
    if not rel or rel.startswith("/") or "\\" in rel or ":" in rel:
        return False
    parts = rel.split("/")
    if any(p in ("", ".", "..") for p in parts) or any(p in EXCLUDED_PARTS for p in parts):
        return False
    # Nada oculto (.claude, .git, .agents...): ahi viven configuraciones de herramientas y hooks.
    if any(p.startswith(".") for p in parts) and rel != "memoria/.mem-config.json":
        return False
    if any(_es_nombre_reservado_win(p) for p in parts):
        return False
    if PurePosixPath(rel).suffix.lower() not in DATA_SUFFIXES:
        return False
    if parts[0] == "memoria" and len(parts) >= 2:
        return True
    return any(rel.startswith(e + "/") for e in extra_rels)


def _es_enlace_dir(d: str) -> bool:
    """Enlace simbolico o union de carpeta de Windows (junction): islink no ve las uniones."""
    return os.path.islink(d) or getattr(os.path, "isjunction", lambda _: False)(d)


def data_files(root: Path, cfg: dict | None = None, grandes: list[str] | None = None,
               carpetas_ilegibles: list[str] | None = None) -> tuple[list[tuple[str, Path]], list[str]]:
    """Lista exacta de archivos de datos del proyecto (lo que se respalda y se escanea).
    En `grandes` (si se pasa) se anaden las rutas que existen pero quedan fuera por tamano, y en
    `carpetas_ilegibles` las carpetas que no se pudieron listar (su contenido es desconocido, no vacio)."""
    cfg = load_config(root) if cfg is None else cfg
    root_r = root.resolve()
    real_root = Path(os.path.realpath(root_r))
    extras, problems = resolve_extra_dirs(root_r, cfg)
    extra_rels = [rel for rel, _ in extras]
    found: dict[str, Path] = {}
    for base in [root_r / "memoria"] + [p for _, p in extras]:
        if not base.is_dir():
            continue
        def no_listada(exc: OSError) -> None:
            ruta = Path(getattr(exc, "filename", "") or base)
            rel = ruta.relative_to(root_r).as_posix() if is_within(ruta, root_r) else str(ruta)
            problems.append(f"{rel} no se pudo listar: {exc.strerror or exc}")
            if carpetas_ilegibles is not None:
                carpetas_ilegibles.append(rel)

        for dirpath, dirnames, filenames in os.walk(base, followlinks=False, onerror=no_listada):
            dirnames[:] = sorted(d for d in dirnames if d not in EXCLUDED_PARTS and not _es_enlace_dir(os.path.join(dirpath, d)))
            for name in sorted(filenames):
                p = Path(dirpath) / name
                if p.is_symlink() or not p.is_file():
                    continue
                if not is_within(Path(os.path.realpath(p)), real_root):  # union de carpeta o enlace por el camino
                    problems.append(f"{p.relative_to(root_r).as_posix()} apunta fuera del proyecto; no se indexa ni se respalda")
                    continue
                rel = p.relative_to(root_r).as_posix()
                if rel in found or not is_data_rel(rel, extra_rels):
                    continue
                if p.stat().st_size > MAX_DATA_FILE_BYTES:
                    problems.append(f"{rel} supera {MAX_DATA_FILE_BYTES // (1024 * 1024)} MB; no se indexa ni se respalda")
                    if grandes is not None:
                        grandes.append(rel)
                    continue
                found[rel] = p
    return sorted(found.items()), problems


def secret_lines(text: str) -> list[int]:
    hits = []
    for i, linea in enumerate(text.splitlines(), 1):
        # Todas las asignaciones de la linea: una primera inocua no tapa una clave posterior.
        if SECRETOS.search(linea) or any(parece_clave(m.group(2)) for m in ASIGNACION.finditer(linea)):
            hits.append(i)
    return hits


def parece_clave(valor: str) -> bool:
    return bool(
        re.search(r"[A-Za-z]", valor)
        and re.search(r"\d", valor)
        and not re.fullmatch(r"[A-Z0-9_]+", valor)
        and "(" not in valor
    )


def scan_secrets(files: list[tuple[str, Path | bytes]]) -> list[str]:
    """Acepta rutas o, para revisar exactamente lo que se va a subir, los bytes ya leidos."""
    avisos = []
    for rel, src in files:
        try:
            text = decode_text(src) if isinstance(src, bytes) else read_text(src)
        except OSError:
            continue
        # UTF-16 sin BOM llega con un nulo entre letras: sin ellos la clave se ve (igual que sincronizar.sh).
        text = text.replace("\x00", "")
        for n in secret_lines(text):
            avisos.append(f"{rel}:{n} parece una clave o contrasena")
    return avisos


def secret_scan_targets(root: Path, cfg: dict | None = None) -> list[tuple[str, Path]]:
    files, _ = data_files(root, cfg)
    extra = [(n, root / n) for n in ("AGENTS.md", "CLAUDE.md") if (root / n).is_file()]
    return extra + files


