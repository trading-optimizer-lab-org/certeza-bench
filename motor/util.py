# =====================================================================
# UTILIDADES BASICAS
# =====================================================================
def strip_accents(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", text) if unicodedata.category(c) != "Mn")


def fold(text: str) -> str:
    return strip_accents((text or "").lower())


def word_set(text: str) -> set[str]:
    return {w for w in WORD_RE.findall(fold(text)) if len(w) >= 2 or w.isdigit()}


def decode_text(data: bytes) -> str:
    """Decodificacion tolerante: UTF-8 con o sin BOM y UTF-16 con BOM (lo que escribe por defecto la
    redireccion `>` de Windows PowerShell 5). Sin esto, una nota en UTF-16 no se encuentra al buscar
    y el detector de claves no ve lo que lleva dentro."""
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", errors="replace")
    return data.decode("utf-8-sig", errors="replace")


def read_text(path: Path) -> str:
    """Lectura unica de texto: UTF-8 con o sin BOM o UTF-16 con BOM, sin romper ante bytes raros. Saltos de
    linea universales como `open()` en modo texto: "\r\n" y "\r" pasan a "\n"."""
    return decode_text(path.read_bytes()).replace("\r\n", "\n").replace("\r", "\n")


class CodificacionError(ValueError):
    pass


def read_text_strict(path: Path) -> tuple[str, bool]:
    """Lectura para reescribir: devuelve (texto, tenia_bom_utf8). Acepta UTF-8 (con o sin BOM) y
    UTF-16 con BOM (se reescribira en UTF-8). Si no, error claro y el archivo no se toca."""
    data = path.read_bytes()
    try:
        if data.startswith((b"\xff\xfe", b"\xfe\xff")):
            text = data.decode("utf-16")
            if "\x00" in text:
                raise UnicodeDecodeError("utf-16", data, 0, len(data), "contiene caracteres nulos")
            return text, False
        text = data.decode("utf-8-sig")
        if "\x00" in text:  # UTF-16 sin BOM tambien es UTF-8 "valido": no se reescribe mezclando codificaciones
            raise UnicodeDecodeError("utf-8", data, 0, len(data), "contiene caracteres nulos (UTF-16 sin BOM?)")
        return text, data.startswith(b"\xef\xbb\xbf")
    except UnicodeDecodeError as exc:
        raise CodificacionError(
            f"{path} no esta en UTF-8 ({exc.reason}); no se ha tocado. Guardalo como UTF-8 y repite."
        ) from None


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _replace_retry(src: str | Path, dst: str | Path, tries: int = 40) -> None:
    for i in range(tries):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if i == tries - 1:
                raise
            time.sleep(0.05)


def write_atomic(path: Path, data: str | bytes) -> None:
    """Escribe en un temporal de la misma carpeta y lo sustituye de golpe."""
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = data.encode("utf-8") if isinstance(data, str) else data
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
        _replace_retry(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def is_within(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


class FileLock:
    """Bloqueo exclusivo del sistema operativo sobre un archivo.

    Windows usa msvcrt.locking y POSIX fcntl.flock. El sistema lo libera solo si el
    proceso muere, asi que no hace falta adivinar si un candado esta "huerfano".
    El archivo de candado no se borra nunca (borrarlo abre carreras).
    """

    def __init__(self, path: Path, timeout: float = 10.0, poll: float = 0.05):
        self.path = Path(path)
        self.timeout = timeout
        self.poll = poll
        self._fh = None

    def acquire(self, timeout: float | None = None) -> bool:
        wait = self.timeout if timeout is None else timeout
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fh = open(self.path, "a+b")
        deadline = time.monotonic() + max(0.0, wait)
        while True:
            try:
                self._os_lock(fh)
                self._fh = fh
                return True
            except OSError:
                if time.monotonic() >= deadline:
                    fh.close()
                    return False
                time.sleep(self.poll)

    def release(self) -> None:
        if self._fh is None:
            return
        try:
            self._os_unlock(self._fh)
        except OSError:
            pass
        self._fh.close()
        self._fh = None

    @staticmethod
    def _os_lock(fh) -> None:
        if os.name == "nt":
            import msvcrt

            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)

    @staticmethod
    def _os_unlock(fh) -> None:
        if os.name == "nt":
            import msvcrt

            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)

    def __enter__(self):
        if not self.acquire():
            raise TimeoutError(f"No se pudo adquirir el candado {self.path}")
        return self

    def __exit__(self, exc_type, exc, tb):
        self.release()


def mem_dir(root: Path) -> Path:
    return root / "memoria" / ".mem"


def lock_for(root: Path, name: str, timeout: float = 10.0) -> FileLock:
    return FileLock(mem_dir(root) / f"{name}.lock", timeout=timeout)


def find_project_root(start: Path | None = None) -> Path:
    p = (start or Path(__file__).resolve().parent).resolve()
    if p.name == "memoria":
        return p.parent
    for cand in [p, *p.parents]:
        if (cand / "memoria").is_dir():
            return cand
    return p


def load_config(root: Path) -> dict:
    cfg_path = root / "memoria" / ".mem-config.json"
    if not cfg_path.exists():
        return {}
    try:
        data = json.loads(read_text(cfg_path))
    except (OSError, json.JSONDecodeError):
        # Fail-closed: un config roto nunca sube a la nube un proyecto que quiza tenia "nube": false.
        return {"nube": False, "_error": "memoria/.mem-config.json no es JSON valido; nube desactivada hasta arreglarlo"}
    if not isinstance(data, dict):
        return {"nube": False, "_error": "memoria/.mem-config.json debe ser un objeto JSON; nube desactivada hasta arreglarlo"}
    return data


def get_code_repo(root: Path, cfg: dict) -> Path:
    cr = cfg.get("code_repo")
    if cr:
        p = Path(cr)
        return p if p.is_absolute() else (root / p).resolve()
    return root


_EXE_SIN_CWD_CACHE: dict = {}


def exe_sin_cwd(nombre: str) -> str | None:
    """Ruta absoluta de un ejecutable sin mirar la carpeta actual (M5). En Windows, CreateProcess y shutil.which de
    Python < 3.12 buscan primero en la carpeta actual: un git.exe dentro de un repositorio ajeno se ejecutaria. Se
    busca, en el orden de CreateProcess, en System32, en Windows y en las carpetas absolutas del PATH (nunca en la
    actual), y solo .exe o .com. None si no esta (la llamada falla como si no hubiera la herramienta). Fuera de
    Windows, el nombre tal cual."""
    if os.name != "nt":
        return nombre
    cwd = os.path.normcase(os.path.abspath(os.getcwd()))
    clave = (nombre, cwd, os.environ.get("PATH", ""))
    if clave in _EXE_SIN_CWD_CACHE:
        return _EXE_SIN_CWD_CACHE[clave]
    raiz_win = os.environ.get("SystemRoot") or "C:\\Windows"
    carpetas = [os.path.join(raiz_win, "System32"), raiz_win, *(d.strip().strip('"') for d in clave[2].split(os.pathsep))]
    hallado = None
    for d in carpetas:
        if not d or not os.path.isabs(d) or os.path.normcase(os.path.abspath(d)) == cwd:
            continue
        for ext in (".exe", ".com"):
            ruta = os.path.join(d, nombre + ext)
            if os.path.isfile(ruta):
                hallado = ruta
                break
        if hallado:
            break
    _EXE_SIN_CWD_CACHE[clave] = hallado
    return hallado


def git_cmd(repo: Path, *args: str) -> str:
    if not (repo / ".git").exists():
        return ""
    git = exe_sin_cwd("git")
    if git is None:
        return ""
    try:
        r = subprocess.run([git, "-C", str(repo), *args], capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=5)
        return r.stdout.strip() if r.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def make_id(prefix: str, seed: str, length: int = ID_HEX) -> str:
    return f"{prefix}-{hashlib.sha256(seed.encode('utf-8')).hexdigest()[:length]}"


