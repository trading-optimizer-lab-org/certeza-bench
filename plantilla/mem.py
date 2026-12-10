"""Motor de memoria de memori (local, sin dependencias obligatorias).

Se copia tal cual en cada proyecto (`memoria/mem.py`), por eso es un unico archivo.

Piezas:
- Indice SQLite FTS5 incremental (memoria/.mem/index.sqlite, fuera de git) con cache por
  mtime+tamano+hash y reconstruccion transaccional (nunca borra la base abierta en WAL).
- Decisiones en decisiones.jsonl: solo se anaden lineas, cadenas `supersedes` validadas,
  bifurcaciones y lineas corruptas detectadas.
- Concurrencia: bloqueo del sistema operativo (msvcrt / fcntl) que se libera solo si el
  proceso muere, escrituras atomicas y buzon idempotente para chats paralelos.
- Busqueda en capas: lexica (FTS5 + BM25) y, si hay modelos ONNX instalados, semantica
  (bi-encoder + reranker) con umbrales que se adaptan al tamano del corpus.
- `ask`: devuelve el pasaje completo (frase entera, con su seccion) del mejor resultado.
- Vigilante determinista (`lint`), presupuesto de arranque (`boot`) y estado (`estado`).
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import math
import os
import re
import secrets
import sqlite3
import subprocess
import sys
import tempfile
import time
import unicodedata
import urllib.parse
from pathlib import Path, PurePosixPath

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

MOTOR_VERSION = "3.0.0"
KB = 1024
BOOT_TARGET_KB = 12
LIMITES = {
    "memoria/estado*.md": 4 * KB,
    "memoria/lecciones.md": 3 * KB,
    "AGENTS.md": 6 * KB,
    "CLAUDE.md": 2 * KB,
}
LINEA_LARGA = 400
DIAS_CADUCA = 30
FECHA_PLANTILLA = "2026-11-23"

ID_HEX = 12  # 48 bits: probabilidad de colision ~4e-8 con 5.000 secciones
SCHEMA_VERSION = 5
MAX_QUERY_CHARS = 500
MAX_QUERY_TOKENS = 24
SNIPPET_CHARS = 110
ASK_MAX_CHARS = 280
ASK_MAX_ALTS = 5  # reformulaciones (--alt) que prueba ask como mucho
ASK_HARD_CAP = 600
# Listados: si la pregunta pide una lista, todos o cuantos y varias filas de una tabla casan igual de bien, `ask`
# devuelve la cabecera y hasta LISTADO_FILAS filas (dentro de LISTADO_MAX_CHARS) en vez de una sola.
LISTADO_FILAS = 5
LISTADO_MAX_CHARS = 600
# Reservas: otras secciones aceptadas de una nota que ya esta en la lista; `ask` las prueba si la primera no pasa
# la validacion del pasaje (entidad, calificadores, celda vacia) antes de pasar al siguiente documento.
SECCION_RESERVAS = 3
# Zona gris de `ask`: si se abstiene por el umbral del reranker, ensena hasta 3 pasajes cortos para que el agente
# decida si alguno contesta. No cuenta como respuesta (top sigue en None).
ZONA_GRIS_MAX = 3
ZONA_GRIS_CHARS = 120
# Solo para medir (evaluar.py): candidatos de zona gris que se calculan de mas, fuera del texto (top-5 frente a top-3).
ZONA_GRIS_MEDIR = 0
# Solo para medir (turbo_bench.py): meta["traza"] con la ruta, el trozo del reranker, la linea elegida y el top-15
# de candidatos. Apagado no cambia nada; encendido tampoco cambia la respuesta, solo anade datos a meta.
TRAZA = False
TRAZA_CANDIDATOS = 15
TRAZA_TEXTO = 1500
ZONA_GRIS_AVISO = "[ZONA GRIS — verifica si alguno responde exactamente; si no, responde que no consta]"

# Lo que es "dato de memoria": se indexa, se escanea en busca de secretos y se respalda en la nube.
DATA_SUFFIXES = frozenset({".md", ".jsonl", ".json", ".txt", ".csv"})
EXCLUDED_PARTS = frozenset({".mem", ".git", "__pycache__", "node_modules", ".venv", "venv"})
MAX_DATA_FILE_BYTES = 5 * 1024 * 1024
# Documentos que se buscan con `ask` (memoria/documentos y extra_dirs). Los binarios se indexan SOLO en el
# SQLite local: no estan en DATA_SUFFIXES, asi que nunca entran en data_files(), scan_secrets() ni la nube.
DOC_TEXT_SUFFIXES = frozenset({".md", ".txt", ".csv", ".tsv"})
DOC_BIN_SUFFIXES = frozenset({".pdf", ".docx", ".xlsx"})
MAX_DOC_BIN_BYTES = 20 * 1024 * 1024
DOC_CHUNK_CHARS = 1500
DOC_TABLE_ROWS = 25
_DOC_LIBS = ("pypdf", "pymupdf", "fitz", "docx", "openpyxl")
_WIN_RESERVED = frozenset({"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))})
OVERTURNED_STATUSES = frozenset({"overturned", "superseded", "anulada", "superada"})

SECRETOS = re.compile(
    r"((?<![A-Za-z0-9_-])sk-(?:ant-)?[A-Za-z0-9_-]{20,}|\bghp_[A-Za-z0-9]{30,}|\bgithub_pat_[A-Za-z0-9_]{30,}"
    r"|\bAKIA[0-9A-Z]{16}\b|\bxox[bp]-[A-Za-z0-9-]{20,}|\bAIza[0-9A-Za-z_-]{35}|-----BEGIN [A-Z ]*PRIVATE KEY"
    r"|\bBearer\s+[A-Za-z0-9._~+/-]{24,}|\bsk_live_[A-Za-z0-9]{16,}|\bglpat-[A-Za-z0-9_-]{20,}"
    r"|\beyJ[\w-]+\.eyJ[\w-]+\.)"
)
# Credencial etiquetada, tambien como campo JSON entrecomillado ("api_key": "...") y con prefijo de variable de
# entorno (OPENAI_API_KEY=, DB_PASSWORD=): basta con que no la preceda una letra; `\b` no veia tras "_".
ASIGNACION = re.compile(
    r"(?i)(?<![A-Za-z])(password|passwd|contrase(?:ña|na)|api[_ -]?key|access[_ -]?key|client[_ -]?secret|private[_ -]?key"
    r"|auth[_ -]?token|secret|token)['\"]?\s*[:=]\s*['\"]?([^\s'\"`,;)]{12,})"
)
TIEMPO_RELATIVO = re.compile(
    r"(?i)\b(hoy|anteayer|ayer|pasado mañana|mañana|esta semana|este mes|ahora mismo|today|yesterday|tomorrow)\b"
)
# Usos que no caducan: "la fecha de hoy", "a día de hoy", y "mañana" como parte del día
# ("cada mañana", "por la mañana", "la mañana siguiente", "turno de mañana", "mañana/tarde").
# "Esta mañana" sí es relativa. Tampoco cuenta si lleva la fecha al lado ("mañana (2026-12-09)")
# o si va dentro de una cita entre comillas latinas («Gestionamos para mañana»).
_REL_NOMINAL_ANTES = re.compile(r"(?i)\b(?:fecha|d[ií]a|jornada)\s+de\s+$")
_MANANA_NOMBRE_ANTES = re.compile(
    r"(?i)(?:\b(?:el|la|una|cada|toda|media|buena|otra|esa|aquella|misma|primera|cualquier)\s+"
    r"|\b(?:horario|turno)\s+de\s+|\btarde\s*(?:/|\b[yo]\b)\s*)$")
_MANANA_NOMBRE_DESPUES = re.compile(r"(?i)\s+(?:siguiente|anterior)\b|\s*(?:/|\b[yo]\b)\s*(?:de\s+)?tarde\b")
_FECHA_AL_LADO = re.compile(r"\W{0,3}(?:\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}\b)")


def relative_time_hits(text: str) -> list[str]:
    """Palabras de tiempo relativo que caducan ('hoy se hizo', 'ayer', 'mañana toca')."""
    hits = []
    for m in TIEMPO_RELATIVO.finditer(text):
        palabra = m.group(1).lower()
        antes = text[max(0, m.start() - 30):m.start()]
        linea = text[text.rfind("\n", 0, m.start()) + 1:m.start()]
        if linea.count("«") > linea.count("»") or _FECHA_AL_LADO.match(text, m.end()):
            continue
        if palabra in ("hoy", "ayer", "mañana") and _REL_NOMINAL_ANTES.search(antes):
            continue
        if palabra == "mañana" and (_MANANA_NOMBRE_ANTES.search(antes)
                                    or _MANANA_NOMBRE_DESPUES.match(text, m.end())):
            continue
        hits.append(m.group(0))
    return hits
DEC_REF_RE = re.compile(r"\bdec-[0-9a-f]{6,16}\b")
QUERY_TOKEN_RE = re.compile(r"\w{2,}|\b\d\b")
WORD_RE = re.compile(r"\w+")

# Pesos BM25 en el orden de columnas de docs_fts: id (UNINDEXED), title, description, section, body.
BM25_WEIGHTS = (0.0, 10.0, 5.0, 2.5, 1.0)
ESTADO_TEMA_BOOST = 1.30  # seccion de estado/pendientes cuyo titulo cubre la consulta: lo vigente gana a decisiones viejas
QUERY_STOPWORDS = {
    "de", "la", "el", "en", "y", "a", "los", "las", "del", "un", "una", "por", "para",
    "con", "se", "que", "es", "al", "lo", "como", "mas", "pero", "si", "su", "o", "mi",
    "cual", "donde", "cuando", "sobre", "hay", "esta", "este", "son",
}

# Tesauro generico de lengua (sin marcas ni sectores). Lo especifico de un negocio va en
# "synonyms" de memoria/.mem-config.json de ese proyecto.
DEFAULT_SYNONYMS: dict[str, list[str]] = {
    "login": ["auth", "autenticacion", "sesion", "credenciales", "acceso"],
    "auth": ["login", "autenticacion", "sesion", "token", "jwt"],
    "error": ["fallo", "bug", "excepcion", "crash", "incidencia"],
    "bug": ["error", "fallo", "defecto", "incidencia"],
    "bd": ["db", "sqlite", "postgres", "base", "datos", "sql"],
    "db": ["bd", "sqlite", "postgres", "base", "sql"],
    "deploy": ["despliegue", "produccion", "release", "publish"],
    "despliegue": ["deploy", "produccion", "release"],
    "backup": ["copia", "respaldo"],
    "test": ["prueba", "pruebas", "eval", "verificacion"],
    "hook": ["gancho", "settings", "posttooluse", "precompact"],
    "correo": ["email", "emails", "mail", "mensaje"],
    "escribir": ["redactar", "contestar", "responder"],
    "precio": ["coste", "importe", "tarifa"],
    "pagar": ["abonar", "pago", "transferencia"],
}
# Numeros basicos escritos con letra <-> cifra (en la consulta y en el texto valen igual).
NUM_PALABRAS = {"cero": "0", "uno": "1", "dos": "2", "tres": "3", "cuatro": "4", "cinco": "5", "seis": "6",
                "siete": "7", "ocho": "8", "nueve": "9", "diez": "10", "once": "11", "doce": "12", "trece": "13",
                "catorce": "14", "quince": "15", "dieciseis": "16", "diecisiete": "17", "dieciocho": "18",
                "diecinueve": "19", "veinte": "20", "veintiuno": "21", "veintidos": "22", "veintitres": "23",
                "veinticuatro": "24", "veinticinco": "25", "veintiseis": "26", "veintisiete": "27",
                "veintiocho": "28", "veintinueve": "29", "treinta": "30", "cuarenta": "40", "cincuenta": "50",
                "sesenta": "60", "setenta": "70", "ochenta": "80", "noventa": "90", "cien": "100",
                "doscientos": "200", "trescientos": "300", "cuatrocientos": "400", "quinientos": "500",
                "seiscientos": "600", "setecientos": "700", "ochocientos": "800", "novecientos": "900",
                "mil": "1000"}
_NUM_CIFRAS = {v: k for k, v in NUM_PALABRAS.items()}
# Numeros en ingles (solo palabra -> cifra: la cifra se sigue escribiendo en espanol).
NUM_INGLES = {"one": "1", "two": "2", "three": "3", "four": "4", "five": "5", "six": "6", "seven": "7", "eight": "8",
              "nine": "9", "ten": "10", "eleven": "11", "twelve": "12", "thirteen": "13", "fourteen": "14",
              "fifteen": "15", "sixteen": "16", "seventeen": "17", "eighteen": "18", "nineteen": "19",
              "twenty": "20", "thirty": "30", "forty": "40", "fifty": "50", "sixty": "60", "seventy": "70",
              "eighty": "80", "ninety": "90", "hundred": "100", "thousand": "1000"}
# Ordinales 1-10 en letra (masculino, femenino y apocope) <-> "1º", "1ª".
ORDINALES = {"primero": 1, "primera": 1, "primer": 1, "segundo": 2, "segunda": 2, "tercero": 3, "tercera": 3,
             "tercer": 3, "cuarto": 4, "cuarta": 4, "quinto": 5, "quinta": 5, "sexto": 6, "sexta": 6,
             "septimo": 7, "septima": 7, "octavo": 8, "octava": 8, "noveno": 9, "novena": 9, "decimo": 10,
             "decima": 10}
_ORDINAL_CIFRA_RE = re.compile(r"(\d{1,2})[ºª]")
_MILES_RE = re.compile(r"\d{1,3}(?:\.\d{3})+")
# Meses (espanol e ingles) con sus abreviaturas. Fuera quedan las ambiguas: "mar" y "set" son palabras
# corrientes, "may" y "march" tambien en ingles, y "dec" es el prefijo de los ids de decision.
MESES = (("enero", "ene", "january", "jan"), ("febrero", "feb", "february"), ("marzo",), ("abril", "abr", "april", "apr"),
         ("mayo",), ("junio", "jun", "june"), ("julio", "jul", "july"), ("agosto", "ago", "august", "aug"),
         ("septiembre", "setiembre", "sep", "sept", "september"), ("octubre", "oct", "october"),
         ("noviembre", "nov", "november"), ("diciembre", "dic", "december"))
MES_NUM = {forma: i for i, grupo in enumerate(MESES, 1) for forma in grupo}
DIAS_SEMANA = (("lunes", "monday"), ("martes", "tuesday"), ("miercoles", "wednesday"), ("jueves", "thursday"),
               ("viernes", "friday"), ("sabado", "saturday"), ("domingo", "sunday"))
DIA_NUM = {forma: i for i, grupo in enumerate(DIAS_SEMANA) for forma in grupo}
_VERSION_TOK_RE = re.compile(r"v?\d{1,3}(?:\.\d{1,3})+")


def word_variants(tok: str) -> list[str]:
    """Formas equivalentes de una palabra de la consulta: singular/plural ligero, numero en letra o cifra,
    mes completo o abreviado, version con o sin "v" y codigo pegado o separado ("7788kzt" = "7788 kzt").
    General para el espanol; no depende de ningun dominio ni proyecto."""
    t = tok.lower()
    f = fold(t)
    out = [t]
    partes = re.findall(r"\d+|[^\W\d_]+", f)
    if f in NUM_PALABRAS:
        out.append(NUM_PALABRAS[f])
    elif f in NUM_INGLES:
        out.append(NUM_INGLES[f])
    elif f in _NUM_CIFRAS:
        out.append(_NUM_CIFRAS[f])
        if len(f) >= 4:
            out.append(f"{int(f):,}".replace(",", "."))  # 1000 -> 1.000
    elif f.isdigit() and len(f) >= 4 and not (len(f) == 4 and 1900 <= int(f) <= 2099):
        out.append(f"{int(f):,}".replace(",", "."))  # 1500 -> 1.500 (miles con punto); los anos no
    elif f in ORDINALES:
        n = ORDINALES[f]
        out += [f"{n}º", f"{n}ª"]
    elif _ORDINAL_CIFRA_RE.fullmatch(f):
        n = int(_ORDINAL_CIFRA_RE.fullmatch(f).group(1))
        out += sorted({w for w, k in ORDINALES.items() if k == n})
    elif f in MES_NUM:
        out += [m for m in MESES[MES_NUM[f] - 1] if m != f]
    elif f in DIA_NUM:
        out += [d for d in DIAS_SEMANA[DIA_NUM[f]] if d != f]
    elif _MILES_RE.fullmatch(f) and not f.startswith("0"):
        out.append(f.replace(".", ""))  # 1.500 -> 1500
    elif _VERSION_TOK_RE.fullmatch(f):
        v = f.lstrip("v")
        out.append(v if f.startswith("v") else "v" + v)
        if v.endswith(".0") and v.count(".") >= 2:
            out.append(v[:-2])  # 2.6.0 = 2.6
    elif 2 <= len(partes) <= 3 and any(p.isdigit() for p in partes) and any(p.isalpha() for p in partes):
        out.append(" ".join(partes))  # codigo pegado: 7788kzt -> 7788 kzt, brz1477 -> brz 1477
    elif len(f) >= 4 and f.isalpha():
        if f.endswith("es") and len(f) >= 6:
            out += [t[:-2], t[:-1]]  # proveedores -> proveedor, clases -> clase
        elif f.endswith("s"):
            out.append(t[:-1])  # vehiculos -> vehiculo
        else:
            out.append(t + "s")
            if f[-1] not in "aeiou":
                out.append(t + "es")  # proveedor -> proveedores
    return list(dict.fromkeys(out))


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


def git_cmd(repo: Path, *args: str) -> str:
    if not (repo / ".git").exists():
        return ""
    try:
        r = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=5)
        return r.stdout.strip() if r.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def make_id(prefix: str, seed: str, length: int = ID_HEX) -> str:
    return f"{prefix}-{hashlib.sha256(seed.encode('utf-8')).hexdigest()[:length]}"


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
    if any(PurePosixPath(p).stem.upper() in _WIN_RESERVED for p in parts):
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


# =====================================================================
# DECISIONES (decisiones.jsonl, solo se anaden lineas)
# =====================================================================
class DecisionError(ValueError):
    pass


class ClaveEnConflicto(DecisionError):
    """La clave idempotente ya se uso con otro contenido."""


class DatosInvalidos(DecisionError):
    """decisiones.jsonl tiene lineas corruptas: una escritura idempotente no puede fiarse de el."""


def huella_decision(title: str, decision: str, why: str, discarded: str = "", supersedes: str = "") -> str:
    campos = [re.sub(r"\s+", " ", x or "").strip() for x in (title, decision, why, discarded, supersedes)]
    return hashlib.sha256(json.dumps(campos, ensure_ascii=False).encode("utf-8")).hexdigest()[:32]


def decisions_path(root: Path) -> Path:
    return root / "memoria" / "decisiones.jsonl"


def read_decisions_raw(root: Path) -> tuple[list[dict], list[int]]:
    """Devuelve (registros en orden, numeros de linea corruptos)."""
    path = decisions_path(root)
    if not path.exists():
        return [], []
    records: list[dict] = []
    bad: list[int] = []
    # Solo "\n" separa registros: splitlines tambien corta en U+2028/U+2029, que son texto valido.
    for i, line in enumerate(read_text(path).split("\n"), 1):
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            bad.append(i)
            continue
        if not isinstance(rec, dict) or not isinstance(rec.get("id"), str) or not rec["id"]:
            bad.append(i)
            continue
        records.append(rec)
    return records, bad


def resolve_decisions(raw: list[dict]) -> tuple[list[dict], dict]:
    """Aplica 'ultima aparicion gana' por id y resuelve cadenas supersedes."""
    by_id: dict[str, dict] = {}
    order: list[str] = []
    for rec in raw:
        rid = rec["id"]
        if rid not in by_id:
            order.append(rid)
        by_id[rid] = dict(rec)
    successors: dict[str, list[str]] = {}
    for rid in order:
        old = by_id[rid].get("supersedes")
        if isinstance(old, str) and old:
            lst = successors.setdefault(old, [])
            if rid not in lst:
                lst.append(rid)
    out = []
    for rid in order:
        rec = by_id[rid]
        if rid in successors:
            rec["status"] = "overturned"
            rec["superseded_by"] = successors[rid][-1]
        elif str(rec.get("status", "active")).lower() in OVERTURNED_STATUSES:
            rec["status"] = "overturned"
            rec.setdefault("superseded_by", "")
        else:
            rec["status"] = "active"
            rec["superseded_by"] = ""
        out.append(rec)
    info = {
        "forks": {old: news for old, news in successors.items() if len(news) > 1},
        "missing": sorted(old for old in successors if old not in by_id),
    }
    return out, info


def load_decisions(root: Path) -> list[dict]:
    return resolve_decisions(read_decisions_raw(root)[0])[0]


def _resolve_decision_ref(records: list[dict], ref: str) -> dict | None:
    exact = [r for r in records if r["id"] == ref]
    if exact:
        return exact[0]
    pref = [r for r in records if r["id"].startswith(ref)] if len(ref) >= 10 else []
    if len(pref) > 1:
        raise DecisionError(f"El id {ref} es ambiguo: {', '.join(r['id'] for r in pref)}")
    return pref[0] if pref else None


def _final_successor(by_id: dict[str, dict], rid: str) -> str:
    seen = set()
    cur = rid
    while cur in by_id and by_id[cur].get("status") == "overturned" and by_id[cur].get("superseded_by"):
        if cur in seen:
            break
        seen.add(cur)
        cur = by_id[cur]["superseded_by"]
    return cur


def jsonl_line(rec: dict) -> str:
    """Una linea JSON sin U+2028/U+2029 literales (otros lectores cortan lineas en ellos)."""
    return json.dumps(rec, ensure_ascii=False).replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")


def _append_jsonl_atomic(path: Path, lines: list[str]) -> None:
    old = path.read_bytes() if path.exists() else b""
    try:
        if old.startswith((b"\xff\xfe", b"\xfe\xff")) or b"\x00" in old:
            raise UnicodeDecodeError("utf-8", old, 0, 1, "parece UTF-16")
        old.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        # Anadir UTF-8 a un archivo en otra codificacion lo dejaria mezclado e ilegible.
        raise CodificacionError(f"{path} no esta en UTF-8 ({exc.reason}); no se ha tocado. "
                                "Guardalo como UTF-8 y repite.") from None
    if old and not old.endswith(b"\n"):
        old += b"\n"
    write_atomic(path, old + "".join(l + "\n" for l in lines).encode("utf-8"))


def add_decision(
    root: Path,
    title: str,
    decision: str,
    discarded: str = "",
    why: str = "",
    paths: list[str] | None = None,
    supersedes: str = "",
    reindex: bool = True,
    responde_a: str = "",
    clave: str = "",
    git: bool = True,
    lock_timeout: float = 10.0,
    semilla: str = "",
) -> dict:
    """Anade una decision. Con `semilla` la id sale de un hash fijo (semilla, titulo, decision): la usa el benchmark
    para que dos montajes del mismo corpus den las mismas ids. Con `clave` (idempotente, la usa el MCP): la clave y la huella del contenido viajan en
    el mismo registro; un reintento con la misma clave y contenido devuelve el registro original (`reutilizada`),
    y con otro contenido lanza ClaveEnConflicto. Si falla el indice Markdown derivado tras guardar, se devuelve
    el registro con `indice_pendiente` en vez de lanzar (lanzar haria que el cliente reintentara y duplicara)."""
    if not title.strip() or not decision.strip():
        raise DecisionError("El titulo y la decision no pueden estar vacios")
    head = git_cmd(get_code_repo(root, load_config(root)), "rev-parse", "--short", "HEAD") if git else ""
    date_iso = time.strftime("%Y-%m-%d")
    huella = huella_decision(title, decision, why, discarded, supersedes) if clave else ""
    with lock_for(root, "datos", timeout=lock_timeout):
        raw, bad = read_decisions_raw(root)
        if clave:
            if bad:
                raise DatosInvalidos(f"decisiones.jsonl tiene {len(bad)} linea(s) corrupta(s)")
            previa = next((r for r in raw if r.get("op_key") == clave), None)
            if previa is not None:
                if previa.get("op_hash") != huella:
                    raise ClaveEnConflicto("La clave ya se uso con otro contenido")
                return dict(previa, reutilizada=True)
        records, _ = resolve_decisions(raw)
        old_id = ""
        if supersedes:
            old = _resolve_decision_ref(records, supersedes.strip())
            if old is None:
                raise DecisionError(f"No existe la decision {supersedes}; no se puede sustituir")
            if old["status"] == "overturned":
                by_id = {r["id"]: r for r in records}
                succ = _final_successor(by_id, old["id"])
                hint = f"; la vigente es {succ}" if succ != old["id"] else ""
                raise DecisionError(f"La decision {old['id']} ya no esta vigente{hint}. Sustituye la vigente.")
            old_id = old["id"]
        taken = {r["id"] for r in records}
        if semilla:
            new_id = make_id("dec", f"{semilla}|{title.strip()}|{decision.strip()}")
        else:
            new_id = make_id("dec", f"{date_iso}|{title}|{time.time_ns()}|{secrets.token_hex(4)}")
        while new_id in taken:
            new_id = make_id("dec", f"{new_id}|{'x' if semilla else secrets.token_hex(4)}")
        rec = {
            "id": new_id,
            "date": date_iso,
            "title": title.strip(),
            "decision": decision.strip(),
            "discarded": discarded.strip(),
            "why": why.strip(),
            "body": f"- Decisión: {decision.strip()}\n- Descartado: {discarded.strip()}\n- Por qué: {why.strip()}",
            "status": "active",
            "supersedes": old_id,
            "verified_commit": head,
            "referenced_paths": list(paths or []),
        }
        if responde_a.strip():
            # Preguntas o alias con que se buscara la decision (doc2query): sin ellos el jsonl queda como siempre.
            rec["responde_a"] = re.sub(r"\s+", " ", responde_a).strip()
            rec["body"] += f"\n- Responde a: {rec['responde_a']}"
        if clave:
            rec["op_key"] = clave
            rec["op_hash"] = huella
        _append_jsonl_atomic(decisions_path(root), [jsonl_line(rec)])
        if clave:
            try:
                write_decisions_index(root)
            except OSError:
                rec = dict(rec, indice_pendiente=True)
        else:
            write_decisions_index(root)
    if reindex:
        build_index(root)
    return rec


def _iso_from_dmy(raw_date: str) -> str:
    dm = re.match(r"^(\d{1,2})/(\d{1,2})/(\d{4})$", raw_date)
    return f"{dm.group(3)}-{int(dm.group(2)):02d}-{int(dm.group(1)):02d}" if dm else raw_date


def parse_decisions_md(text: str) -> list[dict]:
    """Convierte decisiones.md antiguo en registros con id estable (misma semilla siempre).

    Ids de ID_HEX: la n-esima repeticion de la misma semilla lleva un contador, asi dos bloques con
    la misma fecha y titulo ya no chocan. La primera conserva como prefijo el id antiguo de 6 hex."""
    records: list[dict] = []
    counts: dict[str, int] = {}

    def stable_id(seed: str) -> str:
        counts[seed] = counts.get(seed, 0) + 1
        return make_id("dec", seed if counts[seed] == 1 else f"{seed}|{counts[seed]}")

    blocks = re.split(r"(?m)^##\s+", text)
    if len(blocks) <= 1:
        for line in text.splitlines():
            m = re.match(
                r"^\s*-\s*(\d{1,2}/\d{1,2}/\d{4}|\d{4}-\d{2}-\d{2})\s*(?:,\s*([^:]{2,80}))?\s*:\s*(.+)$", line
            )
            if not m:
                continue
            date_iso = _iso_from_dmy(m.group(1))
            topic, rest = (m.group(2) or "").strip(), m.group(3).strip()
            title = topic or rest[:75].rstrip("., ")
            superada = bool(re.search(r"\b(superada|cambia lo decidido)\b", rest, re.I))
            records.append({
                "id": stable_id(f"{date_iso}|{title}|{rest[:40]}"),
                "date": date_iso, "title": title, "decision": rest, "discarded": "", "why": "",
                "body": rest, "status": "overturned" if superada else "active",
                "verified_commit": "", "referenced_paths": [],
            })
        return records
    for block in blocks[1:]:
        lines = block.splitlines()
        if not lines:
            continue
        header, body_lines = lines[0].strip(), lines[1:]
        m = re.match(r"^(\d{1,2}/\d{1,2}/\d{4}|\d{4}-\d{2}-\d{2})\s*[·\-–:]\s*(.+)$", header)
        date_iso, title = (_iso_from_dmy(m.group(1).strip()), m.group(2).strip()) if m else ("", header)
        decision_parts, discarded_parts, why_parts, extra_parts = [], [], [], []
        for l in body_lines:
            ls = l.strip()
            if not ls:
                continue
            low = ls.lower()
            if low.startswith(("- decisión:", "- decision:")):
                decision_parts.append(ls.split(":", 1)[1].strip())
            elif low.startswith("- descartado"):
                discarded_parts.append(ls.split(":", 1)[1].strip() if ":" in ls else ls)
            elif low.startswith(("- por qué:", "- por que:")):
                why_parts.append(ls.split(":", 1)[1].strip())
            else:
                extra_parts.append(ls)
        full_body = "\n".join(body_lines).strip()
        superada = bool(re.search(r"\bsuperada\b", full_body, re.I))
        records.append({
            "id": stable_id(f"{date_iso}|{title}"),
            "date": date_iso, "title": title,
            "decision": " ".join(decision_parts) or " ".join(extra_parts[:2]),
            "discarded": " ".join(discarded_parts), "why": " ".join(why_parts), "body": full_body,
            "status": "overturned" if superada else "active",
            "verified_commit": "", "referenced_paths": [],
        })
    return records


def migrate_decisions_md(root: Path) -> dict:
    """Importacion idempotente: anade solo lo nuevo y nunca borra decisiones existentes."""
    md_path = root / "memoria" / "decisiones.md"
    if not md_path.exists():
        return {"nuevas": 0, "ya_existian": 0, "marcadas_superadas": 0, "descartadas": [], "total_md": 0}
    parsed = parse_decisions_md(read_text(md_path))
    for rec in parsed:
        if not rec.get("title") or not isinstance(rec.get("decision"), str):
            raise DecisionError(f"Decision sin titulo o texto en decisiones.md: {rec.get('id')}")
    with lock_for(root, "datos"):
        raw, _ = read_decisions_raw(root)
        current = {r["id"]: r for r in resolve_decisions(raw)[0]}
        new_lines: list[str] = []
        stats = {"nuevas": 0, "ya_existian": 0, "marcadas_superadas": 0, "descartadas": [], "total_md": len(parsed)}
        seen: set[str] = set()
        for rec in parsed:
            if rec["id"] in seen:
                stats["descartadas"].append(f"{rec['date']} {rec['title']}")
                continue
            seen.add(rec["id"])
            # Migraciones anteriores usaban ids de 6 hex: el id nuevo los lleva como prefijo.
            legacy = rec["id"][:len("dec-") + 6]
            cur = current.get(rec["id"])
            if cur is None and legacy in current and legacy not in seen:
                seen.add(legacy)
                cur = current[legacy]
            if cur is None:
                new_lines.append(jsonl_line(rec))
                stats["nuevas"] += 1
                if rec["status"] == "overturned":
                    stats["marcadas_superadas"] += 1
            else:
                stats["ya_existian"] += 1
                if rec["status"] == "overturned" and cur.get("status") != "overturned":
                    upd = {k: v for k, v in cur.items() if k != "superseded_by"}
                    upd["status"] = "overturned"
                    new_lines.append(jsonl_line(upd))
                    stats["marcadas_superadas"] += 1
        if new_lines:
            _append_jsonl_atomic(decisions_path(root), new_lines)
        write_decisions_index(root)
    build_index(root)
    return stats


def write_decisions_index(root: Path, records: list[dict] | None = None) -> None:
    recs = records if records is not None else load_decisions(root)
    lines = [
        "# Indice de decisiones activas",
        "",
        "Generado desde `decisiones.jsonl`. Para buscar detalle usa `python memoria/mem.py search \"<tema>\"`.",
        "",
    ]
    for r in recs:
        if r.get("status") == "overturned":
            continue
        dec_short = (r.get("decision") or "").replace("\n", " ").strip()[:100]
        lines.append(f"- `{r['id']}` | {r.get('date', '')} | {r.get('title', '')} — {dec_short}")
    write_atomic(root / "memoria" / "decisiones-indice.md", "\n".join(lines) + "\n")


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


def connect(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=15, isolation_level=None)
    conn.execute("PRAGMA busy_timeout=15000")
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    return conn


_SCHEMA = [
    "CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)",
    "CREATE TABLE files (path TEXT PRIMARY KEY, mtime_ns INTEGER NOT NULL, size INTEGER NOT NULL, sha256 TEXT NOT NULL)",
    """CREATE TABLE docs (
        id TEXT PRIMARY KEY, kind TEXT NOT NULL, file TEXT NOT NULL, ord INTEGER NOT NULL,
        title TEXT NOT NULL, description TEXT NOT NULL, section TEXT NOT NULL, body TEXT NOT NULL,
        status TEXT NOT NULL, superseded_by TEXT NOT NULL, verified_commit TEXT NOT NULL,
        referenced_paths TEXT NOT NULL, confirmada TEXT NOT NULL, fuente TEXT NOT NULL,
        sem_hash TEXT NOT NULL, sem_ok INTEGER NOT NULL)""",
    "CREATE INDEX docs_file ON docs(file)",
    "CREATE VIRTUAL TABLE docs_fts USING fts5(id UNINDEXED, title, description, section, body, tokenize='unicode61')",
    "CREATE TABLE doc_paths (path TEXT NOT NULL, id TEXT NOT NULL)",
    "CREATE INDEX doc_paths_path ON doc_paths(path)",
]
# Un vector por trozo (ord 0, 1, ...) de cada seccion, en float16: la mitad de espacio que float32.
_VEC_SCHEMA = [
    "CREATE TABLE docs_vec (id TEXT NOT NULL, ord INTEGER NOT NULL, text_hash TEXT NOT NULL, vec BLOB NOT NULL, "
    "PRIMARY KEY (id, ord))",
]
_SCHEMA += _VEC_SCHEMA
_LINKS_SCHEMA = [
    "CREATE TABLE doc_links (src_id TEXT NOT NULL, dst_target TEXT NOT NULL, kind TEXT NOT NULL)",
    "CREATE INDEX doc_links_src ON doc_links(src_id)",
    "CREATE INDEX doc_links_dst ON doc_links(dst_target)",
]
_SCHEMA += _LINKS_SCHEMA
_OLD_TABLES = ("meta", "files", "file_hashes", "docs", "docs_fts", "doc_paths", "docs_vec", "doc_links")


def ensure_schema(conn: sqlite3.Connection) -> None:
    if conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION:
        return
    conn.execute("BEGIN IMMEDIATE")
    try:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if version in (3, 4):
            # En caliente: 3 -> 4 anade doc_links; 4 -> 5 pasa a un vector por trozo. Se conservan las filas
            # de files con huella invalida: el siguiente indexado relee todo (enlaces y huellas nuevas), sigue
            # detectando los archivos borrados y los vectores se recalculan por trozos al buscar.
            if version == 3:
                conn.execute("DROP TABLE IF EXISTS doc_links")
                for stmt in _LINKS_SCHEMA:
                    conn.execute(stmt)
            conn.execute("DROP TABLE IF EXISTS docs_vec")
            for stmt in _VEC_SCHEMA:
                conn.execute(stmt)
            conn.execute("UPDATE files SET mtime_ns = -1, size = -1, sha256 = ''")
            conn.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
        elif version != SCHEMA_VERSION:
            for t in _OLD_TABLES:
                conn.execute(f"DROP TABLE IF EXISTS {t}")
            for stmt in _SCHEMA:
                conn.execute(stmt)
            conn.execute("INSERT INTO meta VALUES ('generation', '0')")
            conn.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise


def parse_frontmatter(text: str) -> tuple[dict, str]:
    meta: dict = {}
    body = text.lstrip("\ufeff")
    if body.startswith("---"):
        parts = re.split(r"^---\s*$", body, maxsplit=2, flags=re.M)
        if len(parts) == 3:
            fm, body = parts[1], parts[2].lstrip("\r\n")
            for line in fm.splitlines():
                m = re.match(r"^\s*([A-Za-z0-9_-]+)\s*:\s*(.+?)\s*$", line)
                if m:
                    meta[m.group(1).strip()] = m.group(2).strip().strip("\"'")
    return meta, body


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
    b_clean = re.sub(r"\s+", " ", re.sub(r"[#*`|]+", " ", (body or "")[:max_body])).strip()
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
_RESPONDE_A_RE = re.compile(r"^\s*(?:[-*+]\s*)?\**\s*(?:responde a|answers to)\s*\**\s*:\s*\**\s*(.+?)\s*$",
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
    b_clean = re.sub(r"\s+", " ", re.sub(r"[#*`|]+", " ", body or "")).strip()
    chunks = chunk_body(b_clean)
    if not chunks:
        return [pre] if pre else []
    return [f"{pre}. {c}" if pre else c for c in chunks]


def _sem_fields(kind: str, title: str, desc: str, sec: str, body: str) -> tuple[str, int]:
    material = "\x1f".join((SEM_CHUNK_VERSION, title or "", desc or "", sec or "", body or ""))
    content = re.sub(r"[#*`|\-\s]+", " ", f"{desc} {body}").strip()
    ok = 1 if (kind == "decision" or len(content) >= SEM_MIN_CONTENT_CHARS) else 0
    return hashlib.sha256(material.encode("utf-8")).hexdigest()[:16], ok


def index_sources(root: Path, cfg: dict) -> tuple[list[tuple[str, Path, str]], list[str]]:
    """Archivos que entran en el indice: (ruta relativa, ruta, tipo)."""
    mem = root / "memoria"
    out: list[tuple[str, Path, str]] = []
    seen: set[str] = set()

    def add(p: Path, kind: str) -> None:
        rel = p.relative_to(root).as_posix()
        if rel not in seen and p.is_file():
            seen.add(rel)
            out.append((rel, p, kind))

    notas = mem / "notas"
    if notas.is_dir():
        for p in sorted(notas.glob("*.md")):
            if p.name != "MEMORY.md":
                add(p, "nota")
    add(mem / "decisiones.jsonl", "decision")
    add(mem / "lecciones.md", "leccion")
    add(mem / "pendientes.md", "pendiente")
    for p in sorted(mem.glob("estado*.md")):
        add(p, "estado")
    add(root / "AGENTS.md", "regla")  # reglas propias del proyecto (sin el bloque gestionado por memori)
    extras, problems = resolve_extra_dirs(root, cfg)
    doc_dirs = [("memoria/documentos", mem / "documentos")] if (mem / "documentos").is_dir() else []
    for rel_dir, d in doc_dirs + extras:
        for dirpath, dirnames, filenames in os.walk(d):
            dirnames[:] = sorted(x for x in dirnames if x not in EXCLUDED_PARTS)
            for name in sorted(filenames):
                suffix = Path(name).suffix.lower()
                # "~$..." son los archivos de bloqueo que deja Office con el documento abierto.
                if suffix not in DOC_TEXT_SUFFIXES | DOC_BIN_SUFFIXES or name.startswith("~$"):
                    continue
                p = Path(dirpath) / name
                rel = f"{rel_dir}/{p.relative_to(d).as_posix()}"
                if rel in seen or not p.is_file():
                    continue
                if suffix in DOC_BIN_SUFFIXES and p.stat().st_size > MAX_DOC_BIN_BYTES:
                    problems.append(f"{rel} supera {MAX_DOC_BIN_BYTES // (1024 * 1024)} MB; no se indexa")
                    continue
                seen.add(rel)
                out.append((rel, p, "doc"))
    return out, problems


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
    try:
        return csv.Sniffer().sniff(text[:4096], delimiters=";,\t").delimiter
    except csv.Error:
        return ","


def _extract_doc_sections(p: Path, data: bytes) -> tuple[list[tuple[str, str]], str | None]:
    """Secciones (titulo, texto) de un documento .txt/.csv/.tsv/.pdf/.docx/.xlsx y un aviso opcional.
    Las librerias de PDF, Word y Excel son opcionales: si faltan, se avisa y se omite el archivo."""
    suffix = p.suffix.lower()
    name = p.name
    if suffix == ".txt":
        text = decode_text(data).replace("\r\n", "\n").replace("\r", "\n")
        return _text_sections(text, p.stem), None
    if suffix in (".csv", ".tsv"):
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
    } for idx, (sec_title, sec_body) in enumerate(sections) if sec_body.strip()]


_KIND_PREFIX = {"nota": "not", "leccion": "lec", "pendiente": "pen", "estado": "est", "doc": "doc", "regla": "reg"}
# Bloque que memori.py inyecta igual en el AGENTS.md de todos los proyectos: no se indexa (ruido repetido).
_MANAGED_BLOCK_RE = re.compile(r"<!-- memori:seccion-memoria -->.*?<!-- /memori:seccion-memoria -->\n?", re.S)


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
    else:
        title, desc, confirmada, vcommit, refs, body = stem, "", "", "", [], raw
        ra, sustituye = "", []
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
        })
    return docs


_MEMORY_DESC_CACHE: dict = {}
_MEMORY_LINE_RE = re.compile(r"^\s*[-*]\s*(?:\[[^\]\n]*\]\(\s*<?([^)\s>]+?\.md)>?\s*\)|`([^`\n]+?\.md)`)\s*[—–:-]+\s*(.+?)\s*$")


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


def _delete_file_docs(conn: sqlite3.Connection, rel: str) -> None:
    ids = [r[0] for r in conn.execute("SELECT id FROM docs WHERE file = ?", (rel,))]
    for i in range(0, len(ids), 500):
        chunk = ids[i:i + 500]
        marks = ",".join("?" * len(chunk))
        conn.execute(f"DELETE FROM docs_fts WHERE id IN ({marks})", chunk)
        conn.execute(f"DELETE FROM doc_paths WHERE id IN ({marks})", chunk)
        conn.execute(f"DELETE FROM doc_links WHERE src_id IN ({marks})", chunk)
    conn.execute("DELETE FROM docs WHERE file = ?", (rel,))


# ---------------------------------------------------------------------
# Red ligera de enlaces: [[wikilinks]], [texto](nota.md) y citas dec-/not-
# ---------------------------------------------------------------------
_WIKI_RE = re.compile(r"\[\[([^\[\]\n]+?)\]\]")
_MDLINK_RE = re.compile(r"\[[^\]\n]*\]\(\s*<?([^)\s>]+)>?(?:\s+\"[^\"]*\")?\s*\)")
_IDLINK_RE = re.compile(r"\b(?:dec|not)-[0-9a-f]{6,12}\b", re.I)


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
        add(_link_key(m.group(1).split("|", 1)[0].split("#", 1)[0]), "wiki")
    for m in _MDLINK_RE.finditer(text):
        dst = urllib.parse.unquote(m.group(1))
        if dst.startswith("#") or re.match(r"^[a-z][a-z0-9+.-]+:", dst, re.I):
            continue  # ancla pura o URL (http, https, mailto...)
        dst = dst.split("#", 1)[0].split("?", 1)[0]
        if dst.lower().endswith(".md"):
            add(_link_key(dst), "md")
    for m in _IDLINK_RE.finditer(text):
        add(m.group(0).lower(), "id")
    return out


def _insert_docs(conn: sqlite3.Connection, rel: str, kind: str, docs: list[dict]) -> int:
    prefix = _KIND_PREFIX.get(kind, "doc")
    n = 0
    for ord_, d in enumerate(docs):
        doc_id = d["id"] or make_id(prefix, d["seed"])
        clash = conn.execute("SELECT file FROM docs WHERE id = ?", (doc_id,)).fetchone()
        if clash is not None:
            if kind == "decision":
                continue  # id repetido en el jsonl: gana la primera aparicion resuelta
            base_seed = d["seed"] or doc_id
            doc_id = make_id(prefix, base_seed, 16)
            k = 2
            while conn.execute("SELECT 1 FROM docs WHERE id = ?", (doc_id,)).fetchone():
                doc_id = make_id(prefix, f"{base_seed}|{k}", 16)
                k += 1
        sem_hash, sem_ok = _sem_fields(kind, d["title"], d["description"], d["section"], d["body"])
        refs = d["referenced_paths"]
        conn.execute(
            "INSERT INTO docs VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (doc_id, kind, rel, ord_, d["title"], d["description"], d["section"], d["body"], d["status"],
             d["superseded_by"] or "", d["verified_commit"], json.dumps(refs, ensure_ascii=False),
             d["confirmada"], d["fuente"], sem_hash, sem_ok),
        )
        conn.execute("DELETE FROM docs_fts WHERE id = ?", (doc_id,))
        conn.execute(
            "INSERT INTO docs_fts (id, title, description, section, body) VALUES (?,?,?,?,?)",
            (doc_id, d["title"].replace("-", " "), d["description"], d["fts_section"], d["body"]),
        )
        for rp in refs:
            np_ = _norm_path(rp)
            if np_:
                conn.execute("INSERT INTO doc_paths VALUES (?,?)", (np_, doc_id))
                base = np_.rsplit("/", 1)[-1]
                if base != np_:
                    conn.execute("INSERT INTO doc_paths VALUES (?,?)", (base, doc_id))
        links = [(doc_id, t, k) for t, k in extract_doc_links(d["body"], d["description"])
                 if not (k == "id" and doc_id.startswith(t))]
        links += [(doc_id, t, "sustituye") for t in d.get("sustituye") or [] if t]
        if links:
            conn.executemany("INSERT INTO doc_links VALUES (?,?,?)", links)
        n += 1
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


def _modelos_cargados() -> bool:
    return any(v is not None for k, v in _SEM_CACHE.items() if k[0] == "sem")


def precalcular_vectores(root: Path) -> dict:
    """Vectores pendientes de la capa semantica (0 dependencias: si no hay modelos, no hace nada)."""
    sem = get_semantic_ctx(load_config(root))
    if sem is None:
        return {"calculados": 0, "modelo": None}
    t0 = time.perf_counter()
    conn = connect(index_path(root))
    try:
        n = _ensure_vectors(conn, sem)
    except Exception as exc:  # un fallo del modelo no rompe el indexado: la consulta los calculara
        return {"calculados": 0, "modelo": sem["name"], "error": f"{type(exc).__name__}: {exc}"[:200]}
    finally:
        conn.close()
    return {"calculados": n, "modelo": sem["name"], "segundos": round(time.perf_counter() - t0, 1)}


def build_index(root: Path, force: bool = False, vectores: bool = False) -> dict:
    """Indexa de forma incremental. `force` reconstruye todo dentro de una transaccion. Los vectores pendientes se
    calculan aqui (fuera del candado del indice) si se piden o si los modelos ya estan cargados en este proceso y
    algo cambio: asi la primera consulta no paga el arranque en frio."""
    info = _build_index(root, force)
    if vectores or (info["updated_files"] and _modelos_cargados()):
        info["vectores"] = precalcular_vectores(root.resolve())
    return info


def _build_index(root: Path, force: bool = False) -> dict:
    root = root.resolve()
    cfg = load_config(root)
    with lock_for(root, "index", timeout=30):
        conn = connect(index_path(root))
        try:
            ensure_schema(conn)
            sources, problems = index_sources(root, cfg)
            known = {r[0]: (r[1], r[2], r[3]) for r in conn.execute("SELECT path, mtime_ns, size, sha256 FROM files")}
            current = {rel for rel, _, _ in sources}
            # Avisos de documentos (PDF escaneado, libreria ausente...) guardados para que se sigan viendo
            # aunque el archivo no se vuelva a leer. Si cambian las librerias instaladas, se reintentan.
            row = conn.execute("SELECT value FROM meta WHERE key = 'doc_avisos'").fetchone()
            stored = json.loads(row[0]) if row else {}
            avisos: dict = dict(stored.get("avisos") or {})
            libs = _doc_libs_signature() if avisos else stored.get("libs", "")
            retry = set(avisos) if avisos and libs != stored.get("libs") else set()
            # Si cambia notas/MEMORY.md se releen las notas: su linea es la descripcion de las que no traen una.
            idx_md = root / "memoria" / "notas" / "MEMORY.md"
            md_st = idx_md.stat() if idx_md.is_file() else None
            md_hash = f"{md_st.st_mtime_ns}:{md_st.st_size}" if md_st else ""  # sin leerlo en cada consulta
            row = conn.execute("SELECT value FROM meta WHERE key = 'memory_md'").fetchone()
            if (row[0] if row else "") != md_hash:
                retry |= {rel for rel, _, kind in sources if kind == "nota"}
            stats_cache = {}
            todo = []
            for rel, p, kind in sources:
                st = p.stat()
                stats_cache[rel] = (st.st_mtime_ns, st.st_size)
                prev = known.get(rel)
                if force or rel in retry or prev is None or prev[0] != st.st_mtime_ns or prev[1] != st.st_size:
                    todo.append((rel, p, kind))
            removed = [rel for rel in known if rel not in current]

            def with_avisos(probs: list[str]) -> list[str]:
                return probs + [avisos[r] for r in sorted(avisos) if r in current]

            if not todo and not removed and not force:
                total = conn.execute("SELECT COUNT(*) FROM docs").fetchone()[0]
                return {"updated_files": 0, "total_docs": total, "problemas": with_avisos(problems)}
            updated = 0
            conn.execute("BEGIN IMMEDIATE")
            try:
                if force:
                    for t in ("docs", "docs_fts", "doc_paths", "doc_links", "files"):
                        conn.execute(f"DELETE FROM {t}")
                    known = {}
                    avisos = {}
                for rel, p, kind in todo:
                    data = p.read_bytes()
                    digest = sha256_bytes(data)
                    mtime_ns, size = stats_cache[rel]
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
                        docs = _docs_for_file(root, rel, kind, decode_text(data))
                    _delete_file_docs(conn, rel)
                    _insert_docs(conn, rel, kind, docs)
                    conn.execute("INSERT OR REPLACE INTO files VALUES (?,?,?,?)", (rel, mtime_ns, size, digest))
                    updated += 1
                for rel in removed:
                    _delete_file_docs(conn, rel)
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
                    conn.execute("DELETE FROM docs_vec WHERE id NOT IN (SELECT id FROM docs)")
                    conn.execute(
                        "UPDATE meta SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT) WHERE key = 'generation'"
                    )
                conn.execute("COMMIT")
            except BaseException:
                conn.execute("ROLLBACK")
                raise
            total = conn.execute("SELECT COUNT(*) FROM docs").fetchone()[0]
            return {"updated_files": updated, "total_docs": total, "problemas": with_avisos(problems)}
        finally:
            conn.close()


def index_verified(conn: sqlite3.Connection, root: Path, changed: list[tuple], removed: list[str],
                   memory_desc: dict[str, str] | None = None) -> int:
    """Indexa en `conn` fuentes que quien llama ya ha leido y verificado: (rel, tipo, bytes, sha256, mtime_ns,
    tamano). No abre archivos, no toma candados ni llama a Git: lo usa el MCP sobre una base `:memory:` privada."""
    ensure_schema(conn)
    if not changed and not removed:
        return 0
    conn.execute("BEGIN IMMEDIATE")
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
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    return len(changed) + len(removed)


# =====================================================================
# CAPA SEMANTICA OPCIONAL (ONNX CPU). Si no hay modelos, no hace nada.
# =====================================================================
MODELS_DIR = Path.home() / ".cache" / "memori" / "models"
# carpeta, onnx, etiqueta, pooling, prefijo consulta, prefijo pasaje,
# cand_sim, confirm_sim, strong_sim, solo_sim, solo_margin, solo_z, licencia
SEM_MODELS = (
    ("snowflake-arctic-embed-m-v2.0", "onnx/model_int8.onnx", "arctic2", "sent", "query: ", "",
     0.20, 0.28, 0.35, 0.38, 0.20, 2.5, "Apache-2.0"),
    ("multilingual-e5-small", "onnx/model_quantized.onnx", "e5s", "mean", "query: ", "passage: ",
     0.77, 0.815, 0.99, 0.852, 0.048, 2.6, "MIT"),
)
# carpeta, onnx, logit alto, logit medio, salto minimo sobre la mediana del pool, licencia, permitido por defecto.
# Misma vara para cualquier candidato, lexico o semantico: se acepta con logit >= alto, o con logit >= medio si
# ademas destaca de la mediana del pool hibrido. gte calibrado el 2026-12-09 SOLO con las baterias de desarrollo de
# evaluar.py (estandar, desarrollo y notas largas, con sus trampas del mismo tema; 104 consultas dependientes del
# umbral). Criterio fijado antes de mirar: maximo de aciertos, desempate por menos erroneas y solo puntos cuyos
# vecinos no caen mas de 1. Resultado: medio -0,25..-0,20 (centro -0,22) y salto 0,6. Cualquier alto >= +0,1 daba
# lo mismo: +1,0 queda lejos de la peor trampa (+0,08). Anti-sobreajuste, externo y proyectos reales: solo control.
# mmarco y jina conservan sus valores anteriores (sin recalibrar).
RERANK_MODELS = (
    ("gte-multilingual-reranker-base", "onnx/model_int8.onnx", 1.00, -0.22, 0.60, "Apache-2.0", True),
    ("mmarco-mMiniLMv2-L12-H384-v1", "onnx/model_quint8_avx2.onnx", -2.20, -3.20, 1.50, "Apache-2.0", True),
    ("jina-reranker-v2-base-multilingual", "onnx/model_int8.onnx", -1.20, -2.25, 0.95, "CC-BY-NC-4.0", False),
)
RERANK_BUDGET = 15  # pool hibrido: pares (consulta, mejor trozo) que puntua el reranker por busqueda
PASSAGE_TIE_BUDGET = 6  # lineas empatadas que se comparan por significado en `ask`
_SEM_CACHE: dict = {}
_VEC_CACHE: dict = {}
_LOAD_ERRORS: dict = {}  # modelo -> error al cargarlo (se muestra en estado, meta y autoprueba)
_WORKER_IDLE_DEFAULT = 300.0  # 5 min sin uso -> se cierra solo (0 RAM en reposo)


class SemanticUnavailable(RuntimeError):
    """El trabajador semantico no responde y este proceso no puede cargar ONNX (perfil MCP)."""


def _worker_enabled() -> bool:
    return (
        os.environ.get("MEM_NO_WORKER") != "1"
        and os.environ.get("MEM_IS_WORKER") != "1"
        and os.environ.get("MEM_NO_SEMANTIC") != "1"
    )


def _no_local_onnx() -> bool:
    """Perfil MCP: el proceso nunca carga ONNX; solo usa el trabajador compartido o se queda en lexico."""
    return os.environ.get("MEM_NO_LOCAL_ONNX") == "1"


def _worker_state_path() -> Path:
    env = os.environ.get("MEM_WORKER_STATE", "").strip()
    return Path(env) if env else (Path.home() / ".memori" / "semantic-worker.json")


def _pid_vivo(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name != "nt":
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            return False  # es de otro usuario: no es nuestro trabajador
        return True
    import ctypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
    k32.OpenProcess.restype = ctypes.c_void_p
    k32.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
    k32.GetExitCodeProcess.restype = ctypes.c_int
    k32.CloseHandle.argtypes = [ctypes.c_void_p]
    k32.CloseHandle.restype = ctypes.c_int
    h = k32.OpenProcess(0x1000, 0, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return False  # no existe o es de otro usuario: no es nuestro trabajador
    try:
        code = ctypes.c_uint32(0)
        return bool(k32.GetExitCodeProcess(h, ctypes.byref(code))) and code.value == 259  # STILL_ACTIVE
    finally:
        k32.CloseHandle(h)


def _worker_read_state() -> dict | None:
    p = _worker_state_path()
    if not p.is_file():
        return None
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return None
        if data.get("host") != "127.0.0.1" or not isinstance(data.get("port"), int) or not data.get("token"):
            return None
        if os.path.normcase(str(data.get("models_dir", ""))) != os.path.normcase(str(MODELS_DIR.resolve(strict=False))):
            return None
        # Estado huerfano (el trabajador murio sin borrarlo): no se manda el token a quien escuche ahora en ese puerto.
        if not isinstance(data.get("pid"), int) or not _pid_vivo(data["pid"]):
            return None
        return data
    except Exception:
        return None


def _worker_firma(token: str, lado: str, nonce_c: str, nonce_s: str) -> str:
    import hmac

    return hmac.new(token.encode("utf-8"), f"{lado}|{nonce_c}|{nonce_s}".encode("utf-8"), "sha256").hexdigest()


def _worker_send(state: dict, payload: dict, timeout: float = 30.0) -> dict | None:
    """Prueba mutua antes de hablar: el trabajador firma el reto del cliente con el token y solo entonces el
    cliente manda la consulta firmada. El token nunca viaja, y quien escuche en un puerto huerfano no recibe
    ni el token ni la consulta."""
    import hmac
    import secrets
    import socket

    token = str(state["token"])
    nonce_c = secrets.token_hex(16)
    try:
        with socket.create_connection(("127.0.0.1", int(state["port"])), timeout=timeout) as sock:
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            sock.settimeout(timeout)
            fh = sock.makefile("rb")
            sock.sendall((json.dumps({"hello": nonce_c}) + "\n").encode("utf-8"))
            hola = json.loads(fh.readline(4096).decode("utf-8"))
            nonce_s = str(hola.get("nonce", ""))
            if len(nonce_s) != 32 or not hmac.compare_digest(
                    str(hola.get("proof", "")), _worker_firma(token, "s", nonce_c, nonce_s)):
                return None
            req = {**payload, "auth": _worker_firma(token, "c", nonce_c, nonce_s)}
            sock.sendall((json.dumps(req, ensure_ascii=False) + "\n").encode("utf-8"))
            line = fh.readline().rstrip(b"\n")
        if not line:
            return None
        resp = json.loads(line.decode("utf-8"))
        return resp if isinstance(resp, dict) else None
    except Exception:
        return None


def _remote_call(ctx: dict, payload: dict) -> dict | None:
    """Envia una inferencia al trabajador. Si no responde (p. ej. cerro por TTL), su direccion ya no vale: se
    olvida y se reconecta una sola vez. Sin respuesta y en perfil MCP lanza SemanticUnavailable; si no, None
    (quien llama decide si carga el modelo en proceso)."""
    st = ctx.get("worker") or _ensure_worker()
    resp = _worker_send(st, payload) if st else None
    if not (resp and resp.get("ok")):
        ctx["worker"] = None
        st = _ensure_worker()
        if st:
            ctx["worker"] = st
            resp = _worker_send(st, payload)
    if resp and resp.get("ok"):
        return resp
    if _no_local_onnx():
        raise SemanticUnavailable("trabajador semantico no disponible")
    return None


def _probe_worker() -> dict | None:
    st = _worker_read_state()
    if st and (_worker_send(st, {"op": "ping"}, timeout=0.5) or {}).get("ok"):
        return st
    return None


def _ensure_worker(timeout_start: float = 3.0) -> dict | None:
    """Devuelve el estado de un worker semantico local vivo; si no existe, lo arranca bajo demanda.

    Candado de arranque con doble comprobacion: aunque muchos procesos lleguen a la vez en frio,
    solo uno lanza el hijo y los demas esperan y lo encuentran vivo.
    """
    if not _worker_enabled():
        return None
    st = _probe_worker()
    if st:
        return st
    boot = FileLock(_worker_state_path().with_name("semantic-worker-boot.lock"), timeout=12.0)
    if not boot.acquire():
        return _probe_worker()
    try:
        st = _probe_worker()
        if st:
            return st
        return _spawn_worker(timeout_start)
    finally:
        boot.release()


def _spawn_worker(timeout_start: float) -> dict | None:
    idle_s = float(os.environ.get("MEM_WORKER_IDLE_S", str(_WORKER_IDLE_DEFAULT)) or _WORKER_IDLE_DEFAULT)
    env = dict(os.environ)
    env["MEM_IS_WORKER"] = "1"
    env.pop("MEM_NO_LOCAL_ONNX", None)  # el trabajador es justo quien carga los modelos
    cmd = [sys.executable, str(Path(__file__).resolve()), "_semantic-worker", "--idle", str(idle_s)]
    kw: dict = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, "env": env}
    if os.name == "nt":
        kw["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "DETACHED_PROCESS", 0)
    else:
        kw["start_new_session"] = True
    try:
        subprocess.Popen(cmd, **kw)
    except Exception:
        return None
    deadline = time.monotonic() + timeout_start
    while time.monotonic() < deadline:
        time.sleep(0.05)
        st = _probe_worker()
        if st:
            return st
    return None


def _stop_semantic_worker() -> bool:
    st = _worker_read_state()
    if not st:
        return False
    resp = _worker_send(st, {"op": "shutdown"}, timeout=2.0)
    return bool(resp and resp.get("ok"))


def _worker_alive_lock() -> FileLock:
    return FileLock(_worker_state_path().with_name("semantic-worker-alive.lock"), timeout=0)


def _run_semantic_worker(idle_s: float = _WORKER_IDLE_DEFAULT) -> bool:
    """Un solo worker por maquina: candado exclusivo de vida antes de cargar nada.

    Si otro worker vivo ya lo tiene, sale al momento sin abrir puerto ni cargar ONNX. Devuelve si sirvio.
    """
    alive = _worker_alive_lock()
    if not alive.acquire():
        return False
    try:
        _serve_semantic_worker(idle_s)
        return True
    finally:
        alive.release()


def _serve_semantic_worker(idle_s: float, clock=time.monotonic, backend=None, poll: float = 0.5) -> None:
    """Worker semantico local bajo demanda: escucha solo en 127.0.0.1 y se cierra tras `idle_s` sin inferencia.

    El TTL cuenta desde la ultima inferencia terminada (embed o rerank): los ping, que hacen los clientes solo
    para saber si sigue vivo, no lo renuevan. `clock`, `backend(op, req)` y `poll` permiten probarlo sin modelos
    ni esperas largas."""
    import secrets
    import socket

    state_p = _worker_state_path()
    state_p.parent.mkdir(parents=True, exist_ok=True)
    lock_p = state_p.with_suffix(".lock")
    with FileLock(lock_p, timeout=5.0):
        existing = _worker_read_state()
        if existing and (_worker_send(existing, {"op": "ping"}, timeout=0.5) or {}).get("ok"):
            return
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind(("127.0.0.1", 0))
        srv.listen(16)
        srv.settimeout(poll)
        port = srv.getsockname()[1]
        token = secrets.token_hex(16)
        state = {
            "host": "127.0.0.1",
            "port": port,
            "token": token,
            "pid": os.getpid(),
            "models_dir": str(MODELS_DIR.resolve(strict=False)),
            "version": MOTOR_VERSION,
            "idle_s": idle_s,
        }
        tmp = state_p.with_name(f".{state_p.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
        if os.name != "nt":
            try:
                os.chmod(tmp, 0o600)
            except OSError:
                pass
        _replace_retry(tmp, state_p)

    local_models: dict[tuple[str, str], dict] = {}

    def _get_local(model_name: str, rel: str, pooling: str = "") -> dict:
        key = (model_name, rel)
        if key not in local_models:
            base = _load_onnx(MODELS_DIR / model_name, rel)
            if pooling:
                base["pooling"] = pooling
            local_models[key] = base
        elif pooling and "pooling" not in local_models[key]:
            local_models[key]["pooling"] = pooling
        return local_models[key]

    def _infer(op: str, req: dict) -> dict:
        if backend is not None:
            return backend(op, req)
        if op == "embed":
            m = _get_local(str(req["model"]), str(req["rel"]), str(req.get("pooling", "mean")))
            arr = embed_texts(m, list(req.get("texts") or []), batch_size=int(req.get("batch_size", 1)))
            return {"ok": True, "vectors": arr.tolist()}
        m = _get_local(str(req["model"]), str(req["rel"]))
        pairs = [(str(a), str(b)) for a, b in (req.get("pairs") or [])]
        return {"ok": True, "scores": rerank_pairs(m, pairs)}

    last_activity = clock()
    try:
        while True:
            if clock() - last_activity >= max(0.5, idle_s):
                break
            try:
                conn, _ = srv.accept()
            except socket.timeout:
                continue
            stop_now = False
            inferred = False
            try:
                conn.settimeout(30.0)
                conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                fh = conn.makefile("rb")
                line = fh.readline(16 * 1024 * 1024)
                req = json.loads(line.decode("utf-8")) if line.strip() else {}
                autorizado = False
                if isinstance(req, dict) and isinstance(req.get("hello"), str) and len(req["hello"]) == 32:
                    nonce_c, nonce_s = req["hello"], secrets.token_hex(16)
                    prueba = {"nonce": nonce_s, "proof": _worker_firma(token, "s", nonce_c, nonce_s)}
                    conn.sendall((json.dumps(prueba) + "\n").encode("utf-8"))
                    line = fh.readline(16 * 1024 * 1024)
                    req = json.loads(line.decode("utf-8")) if line.strip() else {}
                    autorizado = isinstance(req, dict) and secrets.compare_digest(
                        str(req.get("auth", "")), _worker_firma(token, "c", nonce_c, nonce_s))
                elif isinstance(req, dict):
                    # Clientes anteriores al reto (proyectos aun sin propagar): token directo.
                    autorizado = secrets.compare_digest(str(req.get("token", "")), token)
                if not autorizado:
                    resp: dict = {"ok": False, "error": "unauthorized"}
                else:
                    op = req.get("op")
                    if op == "ping":
                        resp = {"ok": True, "pid": os.getpid(), "models_dir": state["models_dir"], "idle_s": idle_s}
                    elif op == "shutdown":
                        resp = {"ok": True}
                        stop_now = True
                    elif op in ("embed", "rerank"):
                        inferred = True
                        resp = _infer(op, req)
                    else:
                        resp = {"ok": False, "error": f"op desconocida: {op}"}
                conn.sendall((json.dumps(resp, ensure_ascii=False) + "\n").encode("utf-8"))
            except Exception as exc:
                try:
                    conn.sendall((json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"[:300]}) + "\n").encode("utf-8"))
                except Exception:
                    pass
            finally:
                try:
                    conn.close()
                except Exception:
                    pass
            if inferred:
                last_activity = clock()
            if stop_now:
                break
    finally:
        try:
            srv.close()
        except Exception:
            pass
        try:
            cur = json.loads(state_p.read_text(encoding="utf-8")) if state_p.is_file() else {}
            if cur.get("token") == token:
                state_p.unlink(missing_ok=True)
        except Exception:
            pass


def _model_fingerprint(folder: Path, onnx_path: Path) -> str:
    manifest = folder / "memori-modelo.json"
    if manifest.exists():
        try:
            data = json.loads(read_text(manifest))
            rev = str(data.get("revision", ""))[:8]
            sha = str((data.get("sha256") or {}).get(onnx_path.relative_to(folder).as_posix(), ""))[:8]
            if rev or sha:
                return f"{rev}{sha}"
        except (OSError, json.JSONDecodeError, ValueError):
            pass
    st = onnx_path.stat()
    return f"{st.st_size:x}{st.st_mtime_ns % 0xFFFFFF:x}"


def onnx_hilos() -> int:
    """Hilos de ONNX: como mucho la mitad de los nucleos y nunca mas de 4, para no congelar el equipo."""
    return min(4, max(1, (os.cpu_count() or 4) // 2))


# Sesiones ONNX compartidas por todo el proceso, por ruta del modelo: aunque mem.py se cargue varias veces como
# modulo (evaluar.py, federacion, varios proyectos), cada modelo se carga una sola vez en memoria.
_ONNX_PROCESO: dict = sys.modules.setdefault("memori_onnx_compartido", type(sys)("memori_onnx_compartido")).__dict__ \
    .setdefault("sesiones", {})


def _load_onnx(folder: Path, onnx_rel: str):
    mod_p = folder / onnx_rel
    tok_p = folder / "tokenizer.json"
    if not (mod_p.exists() and tok_p.exists()):
        return None
    key = str(mod_p.resolve())
    if key in _ONNX_PROCESO:
        return dict(_ONNX_PROCESO[key])  # copia: quien la recibe le anade sus umbrales
    import numpy as np  # type: ignore
    import onnxruntime as ort  # type: ignore
    from tokenizers import Tokenizer  # type: ignore

    tok = Tokenizer.from_file(str(tok_p))
    tok.enable_truncation(max_length=160)
    pad_id = tok.token_to_id("<pad>")
    tok.enable_padding(pad_id=1 if pad_id is None else pad_id, pad_token="<pad>")
    so = ort.SessionOptions()
    so.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    so.intra_op_num_threads = onnx_hilos()
    so.inter_op_num_threads = 1
    so.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    # Sin arena: con textos de longitud variable la arena crece hasta el maximo visto y no devuelve memoria.
    so.enable_cpu_mem_arena = False
    so.log_severity_level = 3
    sess = ort.InferenceSession(str(mod_p), sess_options=so, providers=["CPUExecutionProvider"])
    inputs = {i.name for i in sess.get_inputs()}
    _ONNX_PROCESO[key] = {"np": np, "tok": tok, "sess": sess, "has_tti": "token_type_ids" in inputs, "path": mod_p}
    return dict(_ONNX_PROCESO[key])


def _pick(cfg: dict, env: str, key: str, table: tuple, allow_idx: int | None) -> tuple | None:
    wanted = os.environ.get(env) or str(cfg.get(key) or "")
    if wanted.lower() in ("ninguno", "none", "off"):
        return None
    for spec in table:
        if wanted and spec[0] != wanted:
            continue
        if not wanted and allow_idx is not None and not spec[allow_idx]:
            continue
        if (MODELS_DIR / spec[0] / spec[1]).exists() and (MODELS_DIR / spec[0] / "tokenizer.json").exists():
            return spec
    return None


def _carga_huella(spec: tuple) -> str | None:
    """Huella de lo que decide si un modelo carga: sus archivos y las versiones de Python y librerias."""
    try:
        import importlib.metadata as md

        partes = [sys.version.split()[0], md.version("onnxruntime"), md.version("tokenizers")]
        carpeta = MODELS_DIR / spec[0]
        for f in (carpeta / spec[1], carpeta / "tokenizer.json"):
            f.stat()  # sin el modelo o el tokenizador no hay huella
        # Todos los archivos de la carpeta (pesos externos .onnx_data, configuraciones...), no solo esos dos.
        for f in sorted(x for x in carpeta.rglob("*") if x.is_file()):
            st = f.stat()
            partes.append(f"{f.relative_to(carpeta).as_posix()}={st.st_size}:{st.st_mtime_ns}")
    except Exception:
        return None
    return "|".join(partes)


def _cargas_path() -> Path:
    return MODELS_DIR / "cargas-verificadas.json"


def _carga_verificada(spec: tuple) -> bool:
    """`estado` no carga de nuevo (~1 s por modelo) lo que ya cargo bien con esta misma huella."""
    huella = _carga_huella(spec)
    try:
        return bool(huella) and json.loads(read_text(_cargas_path())).get(spec[0]) == huella
    except (OSError, ValueError, AttributeError):
        return False


def _anotar_carga(spec: tuple, ok: bool) -> None:
    try:
        datos = json.loads(read_text(_cargas_path())) if _cargas_path().exists() else {}
        if not isinstance(datos, dict):
            datos = {}
    except (OSError, ValueError):
        datos = {}
    huella = _carga_huella(spec) if ok else None
    if datos.get(spec[0]) == huella:
        return
    if huella:
        datos[spec[0]] = huella
    else:
        datos.pop(spec[0], None)
    try:
        write_atomic(_cargas_path(), json.dumps(datos, indent=1) + "\n")
    except OSError:
        pass


def get_semantic_ctx(cfg: dict | None = None) -> dict | None:
    cfg = cfg or {}
    if os.environ.get("MEM_NO_SEMANTIC") == "1":
        return None
    spec = _pick(cfg, "MEM_EMBEDDER", "embedder", SEM_MODELS, None)
    if spec is None:
        return None
    key = ("sem", spec[0])
    if key in _SEM_CACHE:
        return _SEM_CACHE[key]
    (folder, rel, tag, pooling, qp, pp, cand, confirm, strong, solo, margin, solo_z, lic) = spec
    if _worker_enabled() and (MODELS_DIR / folder / rel).is_file() and (MODELS_DIR / folder / "tokenizer.json").is_file():
        st = _ensure_worker()
        if st is not None:
            try:
                import numpy as np  # type: ignore

                base = {
                    "remote": True, "worker": st, "np": np, "name": folder, "rel": rel, "license": lic,
                    "pooling": pooling, "q_prefix": qp, "p_prefix": pp, "cand_sim": cand, "confirm_sim": confirm,
                    "strong_sim": strong, "solo_sim": solo, "solo_margin": margin, "solo_z": solo_z,
                    "key": f"{tag}u@{_model_fingerprint(MODELS_DIR / folder, MODELS_DIR / folder / rel)}",
                }
                _SEM_CACHE[key] = base
                return base
            except Exception:
                pass
    if _no_local_onnx():
        return None  # sin cachear: la siguiente consulta vuelve a probar el trabajador
    try:
        base = _load_onnx(MODELS_DIR / spec[0], spec[1])
        _LOAD_ERRORS.pop(spec[0], None)
    except Exception as exc:
        base = None
        _LOAD_ERRORS[spec[0]] = f"{type(exc).__name__}: {exc}"[:300]
    _anotar_carga(spec, base is not None)
    if base is not None:
        base.update({
            "name": folder, "rel": rel, "license": lic, "pooling": pooling, "q_prefix": qp, "p_prefix": pp,
            "cand_sim": cand, "confirm_sim": confirm, "strong_sim": strong, "solo_sim": solo,
            "solo_margin": margin, "solo_z": solo_z,
            "key": f"{tag}u@{_model_fingerprint(MODELS_DIR / folder, MODELS_DIR / folder / rel)}",
        })
    _SEM_CACHE[key] = base
    return base


def _umbrales_entorno(spec: tuple) -> tuple:
    """MEM_RER_HIGH, MEM_RER_MID y MEM_RER_GAP sustituyen los umbrales del reranker: solo para calibrarlos."""
    vals = list(spec)
    for i, k in ((2, "MEM_RER_HIGH"), (3, "MEM_RER_MID"), (4, "MEM_RER_GAP")):
        v = os.environ.get(k, "").strip()
        if v:
            vals[i] = float(v)
    return tuple(vals)


def get_reranker_ctx(cfg: dict | None = None) -> dict | None:
    cfg = cfg or {}
    if os.environ.get("MEM_NO_SEMANTIC") == "1" or os.environ.get("MEM_NO_RERANK") == "1":
        return None
    spec = _pick(cfg, "MEM_RERANKER", "reranker", RERANK_MODELS, 6)
    if spec is None:
        return None
    spec = _umbrales_entorno(spec)
    key = ("rer", spec[0])
    if key in _SEM_CACHE:
        return _SEM_CACHE[key]
    if _worker_enabled() and (MODELS_DIR / spec[0] / spec[1]).is_file() and (MODELS_DIR / spec[0] / "tokenizer.json").is_file():
        st = _ensure_worker()
        if st is not None:
            base = {
                "remote": True, "worker": st, "name": spec[0], "rel": spec[1],
                "high": spec[2], "mid": spec[3], "gap": spec[4], "license": spec[5],
            }
            _SEM_CACHE[key] = base
            return base
    if _no_local_onnx():
        return None
    try:
        base = _load_onnx(MODELS_DIR / spec[0], spec[1])
        _LOAD_ERRORS.pop(spec[0], None)
    except Exception as exc:
        base = None
        _LOAD_ERRORS[spec[0]] = f"{type(exc).__name__}: {exc}"[:300]
    _anotar_carga(spec, base is not None)
    if base is not None:
        base.update({
            "name": spec[0], "rel": spec[1], "high": spec[2], "mid": spec[3], "gap": spec[4], "license": spec[5],
        })
    _SEM_CACHE[key] = base
    return base


def embed_texts(ctx: dict, texts: list[str], batch_size: int = 1):
    """Un texto por llamada: los modelos INT8 cuantizan sobre todo el lote y el vector de un texto
    cambiaria segun con cuales vaya. Uno a uno es determinista."""
    np = ctx["np"]
    if not texts:
        return np.zeros((0, 1), dtype=np.float32)
    if ctx.get("remote"):
        resp = _remote_call(ctx, {"op": "embed", "model": ctx["name"], "rel": ctx["rel"],
                                  "pooling": ctx["pooling"], "texts": texts, "batch_size": batch_size})
        if resp:
            return np.array(resp["vectors"], dtype=np.float32)
        # Fallback transparente en proceso si el worker fallo y no vuelve (fuera del perfil MCP)
        local = _load_onnx(MODELS_DIR / ctx["name"], ctx["rel"])
        if local is None:
            raise SemanticUnavailable("modelo no disponible")
        ctx.update(local)
        ctx["remote"] = False
    out = []
    for i in range(0, len(texts), batch_size):
        encs = ctx["tok"].encode_batch(texts[i:i + batch_size])
        ids = np.array([e.ids for e in encs], dtype=np.int64)
        mask = np.array([e.attention_mask for e in encs], dtype=np.int64)
        feed = {"input_ids": ids, "attention_mask": mask}
        if ctx["has_tti"]:
            feed["token_type_ids"] = np.zeros_like(ids)
        outs = ctx["sess"].run(None, feed)
        if ctx["pooling"] == "sent":
            pooled = outs[1] if (len(outs) > 1 and outs[1].ndim == 2) else outs[0][:, 0, :]
        else:
            m = mask[..., None].astype(np.float32)
            pooled = (outs[0] * m).sum(axis=1) / np.clip(m.sum(axis=1), 1e-9, None)
        norms = np.linalg.norm(pooled, axis=1, keepdims=True)
        out.append((pooled / np.clip(norms, 1e-9, None)).astype(np.float32))
    return np.vstack(out) if out else np.zeros((0, 1), dtype=np.float32)


def rerank_pairs(ctx: dict, pairs: list[tuple[str, str]]) -> list[float]:
    """Puntua cada par por separado (determinista; ver embed_texts)."""
    if not pairs:
        return []
    if ctx.get("remote"):
        resp = _remote_call(ctx, {"op": "rerank", "model": ctx["name"], "rel": ctx["rel"],
                                  "pairs": [list(p) for p in pairs]})
        if resp:
            return [float(x) for x in resp["scores"]]
        local = _load_onnx(MODELS_DIR / ctx["name"], ctx["rel"])
        if local is None:
            raise SemanticUnavailable("modelo no disponible")
        ctx.update(local)
        ctx["remote"] = False
    np = ctx["np"]
    out = []
    for pair in pairs:
        e = ctx["tok"].encode(*pair)
        feed = {"input_ids": np.array([e.ids], dtype=np.int64),
                "attention_mask": np.array([e.attention_mask], dtype=np.int64)}
        if ctx["has_tti"]:
            feed["token_type_ids"] = np.array([e.type_ids], dtype=np.int64)
        out.append(float(ctx["sess"].run(None, feed)[0].reshape(-1)[0]))
    return out


def semantic_selftest(cfg: dict | None = None) -> dict:
    """Inferencia minima para comprobar que los modelos instalados funcionan."""
    out = {"embedder": None, "reranker": None, "errores": []}
    _SEM_CACHE.clear()
    _LOAD_ERRORS.clear()
    prev_nw = os.environ.get("MEM_NO_WORKER")
    os.environ["MEM_NO_WORKER"] = "1"
    try:
        sem = get_semantic_ctx(cfg)
        if sem is not None:
            try:
                v = embed_texts(sem, [sem["q_prefix"] + "prueba de memoria"])
                out["embedder"] = {"modelo": sem["name"], "dim": int(v.shape[1]), "licencia": sem["license"]}
            except Exception as exc:
                out["errores"].append(f"embedder: {exc}")
        rer = get_reranker_ctx(cfg)
        if rer is not None:
            try:
                s = rerank_pairs(rer, [("prueba", "esto es una prueba")])
                out["reranker"] = {"modelo": rer["name"], "logit": round(s[0], 3), "licencia": rer["license"]}
            except Exception as exc:
                out["errores"].append(f"reranker: {exc}")
        out["errores"] += [f"{modelo} no carga: {err}" for modelo, err in _LOAD_ERRORS.items()]
        return out
    finally:
        if prev_nw is None:
            os.environ.pop("MEM_NO_WORKER", None)
        else:
            os.environ["MEM_NO_WORKER"] = prev_nw


def _vec_key(sem: dict) -> str:
    """Huella de los vectores: modelo y parametros del troceo. Si cambia cualquiera, se recalculan."""
    return f"{sem['key']}/{SEM_CHUNK_VERSION}-{SEM_CHUNK_CHARS}-{SEM_CHUNK_OVERLAP}-{SEM_PREFIX_CHARS}"


def _ensure_vectors(conn: sqlite3.Connection, sem: dict) -> int:
    key = _vec_key(sem)
    stale = conn.execute(
        "SELECT d.id, d.title, d.description, d.section, d.body, d.sem_hash FROM docs d "
        "LEFT JOIN docs_vec v ON v.id = d.id AND v.ord = 0 "
        "WHERE d.sem_ok = 1 AND (v.text_hash IS NULL OR v.text_hash != ? || ':' || d.sem_hash)",
        (key,),
    ).fetchall()
    if not stale:
        return 0
    np = sem["np"]
    conn.execute("DELETE FROM docs_vec WHERE substr(text_hash, 1, ?) != ?", (len(key) + 1, key + ":"))
    # Por lotes de ~64 trozos, cada uno en su transaccion: si el primer indexado de un proyecto grande se
    # corta (tiempo maximo del agente), lo ya calculado queda guardado y la siguiente consulta sigue.
    batch: list[tuple] = []

    def flush() -> None:
        if not batch:
            return
        vecs = embed_texts(sem, [sem["p_prefix"] + t for _, _, _, t in batch])
        ids = sorted({b[0] for b in batch})
        conn.execute("BEGIN IMMEDIATE")
        try:
            conn.executemany("DELETE FROM docs_vec WHERE id = ?", [(i,) for i in ids])
            conn.executemany("INSERT INTO docs_vec (id, ord, text_hash, vec) VALUES (?,?,?,?)",
                             [(b[0], b[1], b[2], np.asarray(v, dtype=np.float16).tobytes()) for b, v in zip(batch, vecs)])
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise
        batch.clear()

    for r in stale:
        texts = chunk_texts(r[1], r[2], r[3], r[4]) or [r[1] or r[0]]
        if len(batch) + len(texts) > 64:
            flush()
        batch.extend((r[0], k, f"{key}:{r[5]}", t) for k, t in enumerate(texts))
    flush()
    return len(stale)


def _vector_matrix(ctx: "Ctx", sem: dict, include_overturned: bool):
    embedded = _ensure_vectors(ctx.conn, sem)
    gen = _generation(ctx.conn)
    key = _vec_key(sem)
    cache_key = (str(ctx.db_path), gen, key, include_overturned)
    if not embedded and cache_key in _VEC_CACHE:
        return _VEC_CACHE[cache_key]
    status = "" if include_overturned else "AND d.status != 'overturned'"
    rows = ctx.conn.execute(
        f"SELECT v.id, v.vec FROM docs d JOIN docs_vec v ON v.id = d.id "
        f"WHERE d.sem_ok = 1 AND v.text_hash = ? || ':' || d.sem_hash {status} ORDER BY d.id, v.ord",
        (key,),
    ).fetchall()
    np = sem["np"]
    if rows:
        # Una fila por trozo; los trozos de una misma seccion comparten el mismo dict (ord = orden de aparicion).
        # Los campos de cada seccion se leen una sola vez, no una por trozo.
        by_id = {r[0]: _row_to_cand(r) for r in ctx.conn.execute(
            f"SELECT {DOC_SELECT} FROM docs d WHERE d.sem_ok = 1 {status}")}
        rows = [r for r in rows if r[0] in by_id]
        mat = np.vstack([np.frombuffer(r[1], dtype=np.float16) for r in rows]).astype(np.float32)
        cands = [by_id[r[0]] for r in rows]
    else:
        mat, cands = None, []
    _VEC_CACHE.clear()
    _VEC_CACHE[cache_key] = (cands, mat)
    return cands, mat


# =====================================================================
# BUSQUEDA
# =====================================================================
class Ctx:
    """Contexto de una consulta: configuracion, sinonimos y conexion se cargan una vez."""

    def __init__(self, root: Path, index: bool = True, conn: sqlite3.Connection | None = None,
                 cfg: dict | None = None, db_key: str = ""):
        """Con `conn` (perfil MCP) no lee config ni indexa ni llama a Git: usa la conexion y la config dadas,
        y `db_key` distingue su cache de vectores de la de otros proyectos."""
        self.root = root.resolve()
        self.git_cache: dict = {}
        self._own_conn = conn is None
        if conn is not None:
            self.cfg = dict(cfg or {})
            self.code_repo = None
            self.db_path = db_key or f"mcp:{self.root}"
            self.index_info = {}
            self.conn = conn
        else:
            self.cfg = load_config(self.root)
            self.code_repo = get_code_repo(self.root, self.cfg)
            self.db_path = index_path(self.root)
            self.index_info = build_index(self.root) if index else {}
            self.conn = connect(self.db_path)
        ensure_schema(self.conn)
        self.syn = get_synonym_map(self.cfg)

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
_COMPUESTO_RE = re.compile(rf"\b({'|'.join(_DECENAS)})\s+y\s+({'|'.join(_UNIDADES_ES)})\b")


def numeros_compuestos(texto_fold: str) -> str:
    """"treinta y cinco" -> "35" (texto ya plegado). Las decenas y unidades sueltas las cubre word_variants."""
    return _COMPUESTO_RE.sub(lambda m: str(int(NUM_PALABRAS[m.group(1)]) + int(NUM_PALABRAS.get(m.group(2), "1"))),
                             texto_fold)


def tokenize_query(query: str) -> list[str]:
    q = (query or "")[:MAX_QUERY_CHARS].lower()
    if _COMPUESTO_RE.search(fold(q)):
        q = numeros_compuestos(fold(q))
    seen: set[str] = set()
    raw = []
    # Versiones y numeros con puntos ("v2.6", "2.4.0", "1.200") son una sola pieza, sin la "v".
    puntos = [m.group(0).lstrip("v") for m in re.finditer(r"(?<![\w.])v?\d{1,3}(?:\.\d{1,3})+(?![\w.]*\w)", q)]
    q = re.sub(r"(?<![\w.])v?\d{1,3}(?:\.\d{1,3})+(?![\w.]*\w)", " ", q)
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


_ID_MEMORIA_RE = re.compile(r"\b(?:dec|not|lec|est|pen|doc|reg)-[0-9a-f]{6,16}\b", re.I)
_VERSION_RE = re.compile(r"\bv\d+(?:\.\d+)+\b|\b\d+\.\d+\.\d+\b", re.I)


def _tiene_codigo(query: str, tokens: list[str]) -> bool:
    """La consulta trae un identificador exacto: id de memoria, version o codigo con cifras (no un ano)."""
    q = query or ""
    return bool(_ID_MEMORIA_RE.search(q) or _VERSION_RE.search(q)) or any(_is_strong_code(fold(t)) for t in tokens)


# Numero pegado a su unidad ("150km", "8GB"): es una medida, no un codigo.
_UNIDADES = frozenset({"km", "kg", "g", "gr", "mg", "t", "m", "cm", "mm", "m2", "m3", "l", "ml", "h", "min", "s", "ms",
                       "seg", "kb", "mb", "gb", "tb", "eur", "usd", "px", "pt", "x", "k", "hz", "mhz", "ghz", "w",
                       "kw", "kwh", "v", "mah", "fps", "dpi", "rpm", "kmh", "a", "am", "pm", "hrs"})
_ID_TOKEN_RE = re.compile(r"[^\s,;:()\[\]{}¿?¡!\"'«»]+")
_VERSION_CONTEXTO = re.compile(r"(?:\bversion|\brama|\brelease|\bv)\s*$")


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
    return out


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


_TABLA_SEP = re.compile(r"^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?\s*$")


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
    pre = _prefijo(c["title"], c["description"], c["section"], responde_a(c["body"] or "")[0])
    cab = _cabecera_tabla(lines, i)
    if cab:
        fila = _sin_markdown(f"{cab} {lines[i]}")
        return f"{pre}. {fila}" if pre else fila
    for t in chunk_texts(c["title"], c["description"], c["section"], c["body"]):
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
    texts = chunk_texts(c["title"], c["description"], c["section"], c["body"])
    if not texts:
        return clean_passage(c["title"], c["description"], c["section"], "")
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
    return logit >= rer["high"] or (logit >= rer["mid"] and gap >= rer["gap"])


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
    for puente in sorted(pool, key=lambda c: -c["score_sem"])[:SALTO_TOP]:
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


def semantic_stage(ctx: Ctx, query: str, lex: list[dict], limit: int, include_overturned: bool, meta: dict,
                   ids: list[dict] | None = None) -> list[dict]:
    """Capa 2: un solo pool hibrido (lexicos + densos por su mejor trozo) ordenado por el reranker."""
    query = consulta_modelo(query)
    # Cargar cada modelo cuesta 1-3 s; el reranker se carga en paralelo (la carga es codigo nativo).
    import threading

    rer_box: dict = {}
    rer_thread = threading.Thread(target=lambda: rer_box.setdefault("ctx", get_reranker_ctx(ctx.cfg)), daemon=True)
    rer_thread.start()
    sem = get_semantic_ctx(ctx.cfg)
    if sem is None:
        errs = dict(_LOAD_ERRORS)
        if errs:
            meta["semantica"] = "error"
            meta["semantica_error"] = "; ".join(f"{k}: {v}" for k, v in errs.items())
        else:
            meta["semantica"] = "no instalada"
        return lex
    try:
        cands, mat = _vector_matrix(ctx, sem, include_overturned)
        if mat is None or not cands:
            meta["semantica"] = "sin vectores"
            return lex
        qv = embed_texts(sem, [sem["q_prefix"] + query])[0]
        sims = mat @ qv
    except Exception as exc:  # un fallo del modelo no tumba la busqueda: queda la lexica
        meta["semantica"] = "error"
        meta["semantica_error"] = f"{type(exc).__name__}: {exc}"[:300]
        return lex
    np = sem["np"]
    order, sim_by_id, best_ord = _dense_docs(cands, sims)
    chunk_sims: dict[str, list[float]] = {}  # similitud de cada trozo, por seccion (para el foco del pasaje)
    for c, s in zip(cands, sims):
        chunk_sims.setdefault(c["id"], []).append(float(s))
    doc_sims = np.array([sim_by_id[c["id"]] for c in order], dtype=np.float32)
    n = len(order)
    mean, std, med = float(np.mean(doc_sims)), float(np.std(doc_sims)) + 1e-6, float(np.median(doc_sims))
    # Con n documentos el z-score maximo posible es sqrt(n-1): el umbral se adapta al corpus.
    z_cap = 0.85 * math.sqrt(n - 1) if n > 1 else 0.0
    lex_by_id = {c["id"]: c for c in lex}
    lex_ids = set(lex_by_id)
    # Copias: los dicts de la matriz viven en la cache entre consultas y no se tocan.
    dense = [lex_by_id.get(c["id"]) or dict(c, origen="semantica")
             for c in order[:RERANK_BUDGET] if sim_by_id[c["id"]] >= sem["cand_sim"]]
    rer_thread.join()
    rer = rer_box.get("ctx")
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
    if not pool:
        meta["abstencion"] = "sin candidatos"
        return []
    terms = _query_terms(tokenize_query(query), ctx.syn)
    pares = pares_numero(query)
    # El reranker lee el trozo donde estan el codigo, la version o el par palabra + numero de la consulta.
    rxs = [i["rx"] for i in ids or []] + regex_pares(pares)
    try:
        texts = [_rerank_passage(c, best_ord, terms, rxs) for c in pool]
        logits = rerank_pairs(rer, [(query, t) for t in texts])
    except Exception as exc:
        meta["semantica"] = "error"
        meta["semantica_error"] = f"{type(exc).__name__}: {exc}"[:300]
        return lex
    med_logit = float(np.median(logits)) if len(logits) >= 3 else rer["mid"] - 1.0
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
    meta["_rer"] = {"med": med_logit, "notas": {c["id"]: (c["score_sem"], c["rer_gap"]) for c in pool}}
    ranked = sorted(pool, key=lambda c: -c["score_sem"])
    toks = tokenize_query(query)
    for c in ranked[:5]:
        c["rer_cov"] = _token_hits(c, toks, ctx.syn, allow_prefix=True)[1] / max(1, len(toks))
    meta["rerank"] = [(c["id"], round(c["score_sem"], 3), round(c["rer_gap"], 3),
                       round(sim_by_id.get(c["id"], 0.0), 3), round(c["rer_cov"], 3)) for c in ranked[:5]]
    # El par palabra + numero ("paso 4") basta con la nota media. Un codigo o version, no: sin la nota que
    # contesta, otra que solo nombra la version ("2.6.0 publicada el...") tambien la contiene.
    accepted = [c for c in ranked if rerank_accepts(rer, c["score_sem"], c["rer_gap"]) or c.get("vigente")
                or (c["exacto"] and pares and c["score_sem"] >= rer["mid"])]
    # Con "ahora"/"actual" manda la linea vigente del estado; despues, lo que contiene el codigo o el par exacto.
    # Entre los exactos, el que cubre mas palabras de la consulta; a igualdad, la ficha del codigo.
    accepted.sort(key=lambda c: (not c.get("vigente"), not c["exacto"], -c["cubre"], not c["ficha"]))
    _seccion_sujeto(accepted, ranked, terms, rer["mid"])
    # Firme: nota alta, linea vigente o evidencia exacta. Lo aceptado solo por nota media + salto es zona gris:
    # `ask` le exige el tipo de dato que pide la consulta (version, cifra, fecha).
    for c in accepted:
        c["firme"] = c["score_sem"] >= rer["high"] or bool(c.get("vigente")) or c["exacto"]
    # Rechazados con nota por encima del suelo (medio menos la distancia entre alto y medio, igual en cualquier
    # reranker): candidatos que `ask` puede ensenar como zona gris si se abstiene. Fijado antes de medir.
    suelo = rer["mid"] - (rer["high"] - rer["mid"])
    dentro = {id(c) for c in accepted}
    meta["_gris"] = [c for c in ranked if id(c) not in dentro and c["score_sem"] >= suelo]
    if TRAZA:
        meta["traza_umbrales"] = {k: rer[k] for k in ("high", "mid", "gap")}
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


def days_since_date(date_str: str) -> int:
    m = re.search(r"(\d{4}-\d{2}-\d{2})", date_str or "")
    if not m:
        return 0
    try:
        ts = time.mktime(time.strptime(m.group(1), "%Y-%m-%d"))
    except ValueError:
        return 0
    return max(0, int((time.time() - ts) / 86400))


def is_stale_in_git(code_repo: Path | None, verified_commit: str, ref_paths: list[str], cache: dict) -> bool:
    if code_repo is None or not verified_commit or not ref_paths:
        return False
    key = (verified_commit, tuple(ref_paths))
    if key not in cache:
        out = git_cmd(code_repo, "rev-list", "--count", f"{verified_commit}..HEAD", "--", *ref_paths)
        cache[key] = bool(out.isdigit() and int(out) > 0)
    return cache[key]


def _result_from(ctx: Ctx, c: dict, query_terms: list[str], score: float) -> dict:
    refs = json.loads(c["referenced_paths"]) if c["referenced_paths"] else []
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
    return {
        "id": c["id"], "kind": c["kind"], "file": c["file"], "title": c["title"], "section": c["section"],
        "snippet": snippet, "status": c["status"], "superseded_by": c["superseded_by"],
        "stale": stale_git or stale_age, "stale_git": stale_git, "stale_days": age if stale_age else 0,
        "cita_anulada": bool(c.get("cita_anulada")),
        "score": round(score, 3), "origen": c.get("origen", ""),
    }


def search_ctx(ctx: Ctx, query: str, limit: int = 5, include_overturned: bool = False,
               erratas: dict[str, str] | None = None) -> dict:
    """Busqueda completa. Devuelve {"results": [...], "meta": {...}, "cands": [...]}. `erratas` (palabra -> palabra
    del vocabulario) solo cambia la capa lexica: los modelos leen la consulta tal cual."""
    meta: dict = {"capa": "ninguna", "abstencion": None}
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
            id_docs.append((ident, docs))
        elif ident["estricto"]:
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
        # todas las palabras: no hace falta cargar modelos para saber que es ese documento.
        rows = lex
        meta["ruta"] = "codigo"
    else:
        rows = semantic_stage(ctx, query, lex, limit, include_overturned, meta, ids)
    if rows and not include_overturned:
        # Una nota caducada ([REVISAR] por antiguedad) no gana a estado, pendientes o decisiones vigentes que
        # tambien pasan el umbral: el valor viejo no se cuela delante del actual.
        # Tambien gana a una nota vigente que el reranker acepta con nota alta o evidencia exacta.
        viejas = [c for c in rows if _nota_caducada(c)]
        if viejas and rows[0] is viejas[0] and any(c["kind"] in ("estado", "pendiente", "decision")
                                                   or (c["kind"] == "nota" and c.get("firme"))
                                                   for c in rows if c not in viejas):
            rows = [c for c in rows if c not in viejas] + viejas
    if not include_overturned and rows:
        # Una nota que cita una decision anulada puede seguir vigente en lo demas: no se oculta,
        # se marca [REVISAR] y pasa detras de las que no citan ninguna anulada.
        over = _overturned_successors(ctx)
        for c in rows:
            c["cita_anulada"] = cites_overturned(c, over)
        rows = [c for c in rows if not c["cita_anulada"]] + [c for c in rows if c["cita_anulada"]]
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
        for k, r in enumerate(docs[:4]):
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


def search_docs(root: Path, query: str, limit: int = 5, include_overturned: bool = False, meta_out: dict | None = None) -> list[dict]:
    t0 = time.perf_counter()
    with Ctx(root) as ctx:
        erratas = corregir_erratas(ctx, query)
        res = search_ctx(ctx, query, limit, include_overturned, erratas)
        if erratas:
            res["meta"]["erratas"] = erratas
    res["meta"].pop("_rer", None)
    res["meta"].pop("_gris", None)
    if meta_out is not None:
        meta_out.update(res["meta"])
    log_query(root, "search", query, len(res["results"]), (time.perf_counter() - t0) * 1000.0, res["meta"]["capa"])
    return res["results"]


# ---------------------------------------------------------------------
# ask: pasaje completo del mejor resultado
# ---------------------------------------------------------------------
_SENT_SPLIT = re.compile(r"(?<=[.!?;])\s+(?=[\"'(¿¡A-ZÁÉÍÓÚÑ0-9])")
_UNIT_AFTER_NUM = re.compile(r"^[%€$]|^(eur|euros?|usd|kg|g|km|m|h|horas?|min|dias?|días|meses|años|anos|kb|mb|gb|ms|s)\b", re.I)


def _query_terms(tokens: list[str], syn: dict[str, set[str]]) -> set[str]:
    terms: set[str] = set()
    for t in tokens:
        tn = fold(t)
        terms.add(tn)
        terms.update(x for x in syn.get(tn, set()) if " " not in x)
        if (tn in NUM_PALABRAS or tn in _NUM_CIFRAS or tn in MES_NUM or tn in DIA_NUM or tn in NUM_INGLES
                or tn in ORDINALES or _ORDINAL_CIFRA_RE.fullmatch(tn)):
            terms.update(fold(v) for v in word_variants(t) if "." not in v)
        for part in re.findall(r"[^\W\d_]+|\d+", tn):
            if len(part) >= 2:
                terms.add(part)
    return terms


def _stem(w: str) -> str:
    """Raiz ligera (plural y genero) para comparar palabras; no depende de ningun dominio."""
    if len(w) > 5 and w.endswith("es"):
        return w[:-2]
    if len(w) > 4 and w[-1] in "sao":
        return w[:-1]
    return w


def _unit_hits(text: str, terms: set[str]) -> int:
    ws = word_set(text)
    stems = {_stem(w) for w in ws}
    hits = 0
    for t in terms:
        if t in ws or _stem(t) in stems or (len(t) >= 5 and any(w.startswith(t[:-1]) for w in ws)):
            hits += 1
    return hits


def _cut_words(text: str, cap: int) -> str:
    """Corta por palabra completa; nunca separa un numero de su unidad."""
    if len(text) <= cap:
        return text
    words = text.split()
    out = []
    size = 0
    for i, w in enumerate(words):
        if size + len(w) + (1 if out else 0) > cap and out:
            prev = out[-1]
            if re.search(r"\d[\d.,]*$", prev) and _UNIT_AFTER_NUM.match(w):
                out.append(w)
            break
        out.append(w)
        size += len(w) + (1 if len(out) > 1 else 0)
    return " ".join(out).rstrip(",;:") + "…"


def _weighted_hits(text: str, terms: set[str], head: set[str], weights: dict[str, float] | None = None) -> float:
    """Como _unit_hits, pero cada termino pesa segun lo raro que es en la memoria (`weights`), y uno que ya
    esta en el titulo o la seccion vale poco: no distingue lineas."""
    ws = word_set(text)
    stems = {_stem(w) for w in ws}
    total = 0.0
    for t in terms:
        if t in ws or _stem(t) in stems or (len(t) >= 5 and any(w.startswith(t[:-1]) for w in ws)):
            w = (weights or {}).get(t, 1.0)
            total += w * (0.35 if (t in head or _stem(t) in head) else 1.0)
    return total


def term_weights(ctx: Ctx, terms: set[str]) -> dict[str, float]:
    """Peso por rareza (IDF normalizado a 0,15-1) de cada termino en la memoria: "cada" o "que" pesan poco
    y "zapatillas" mucho. Es general: sale del propio indice, sin listas por proyecto."""
    n = ctx.conn.execute("SELECT COUNT(*) FROM docs").fetchone()[0]
    if n < 2:
        return {}
    out = {}
    for t in sorted(terms)[:40]:  # orden fijo: mismo resultado en cada proceso
        q = fts_phrase(t)
        if not q:
            continue
        try:
            df = ctx.conn.execute("SELECT COUNT(*) FROM (SELECT 1 FROM docs_fts WHERE docs_fts MATCH ? LIMIT ?)",
                                  (q, n)).fetchone()[0]
        except sqlite3.OperationalError:
            continue
        out[t] = max(0.15, math.log((n + 1) / (df + 1)) / math.log(n + 1))
    return out


_DEC_LINE_BONUS = (("decision:", 0.5), ("descartado:", -0.5))  # la decision es la respuesta; lo descartado, no


def pares_numero(query: str) -> list[tuple[str, set[str]]]:
    """Pares palabra + numero de la consulta ("paso 4", "dia 4", "lote de 12"): el numero solo vale junto a su
    palabra. Devuelve la raiz de la palabra y las formas del numero (cifra y letra)."""
    # Las piezas de un identificador ("restaurar_500_pestanas", "BRZ-1423") no forman pares.
    words = [w for tok in fold(query).split() if not re.search(r"[_/]|[^\W\d_]-?\d|\d-?[^\W\d_]|\d[.,]\d", tok)
             for w in re.findall(r"[^\W_]+", tok)]
    out = []
    for i, w in enumerate(words[:-1]):
        j = i + 2 if words[i + 1] in ("de", "del", "n", "no", "num", "numero") and i + 2 < len(words) else i + 1
        n = words[j]
        if (w.isalpha() and len(w) >= 3 and w not in QUERY_STOPWORDS
                and ((n.isdigit() and len(n) <= 3) or n in NUM_PALABRAS)):
            out.append((_stem(w), {n, NUM_PALABRAS.get(n) or _NUM_CIFRAS.get(n, n)}))
    return out


def regex_pares(pares: list[tuple[str, set[str]]]) -> list:
    return [re.compile(rf"\b{re.escape(raiz)}\w*\s+(?:(?:de|del|n|no|numero)\s+)?(?:{'|'.join(map(re.escape, sorted(nums)))})\b")
            for raiz, nums in pares]


def _tiene_par(texto_fold: str, pares: list[tuple[str, set[str]]]) -> bool:
    return any(rx.search(texto_fold) for rx in regex_pares(pares))


# Titulo de seccion con un dato propio: version, fecha o codigo ("2.6.3 · 25 de septiembre", "BRZ-1423").
_DATO_TITULO = re.compile(r"\d+\.\d+(?:\.\d+)*|\d{4}-\d{2}-\d{2}|\b\d{1,2} de [a-z]+(?: de \d{4})?|[^\W\d_]+[-_]?\d+")


_QV_CACHE: dict = {}


def _vector_consulta(sem: dict, query: str):
    """Vector de la consulta para desempatar pasajes: uno por consulta, no uno por candidato."""
    key = (sem["key"], query)
    if key not in _QV_CACHE:
        _QV_CACHE.clear()
        _QV_CACHE[key] = embed_texts(sem, [sem["q_prefix"] + query])[0]
    return _QV_CACHE[key]


_CELDA_VACIA = frozenset({"", "-", "--", "—", "–", "n/a", "na", "?", "s/d", "sin dato", "sin datos"})


def _celdas(fila: str) -> list[str]:
    return [x.strip() for x in fila.strip().strip("|").split("|")]


def _celda_pedida_vacia(cabecera: str, fila: str, terms: set[str]) -> bool:
    """La consulta nombra una columna de la tabla y esa celda de la fila esta vacia ("-")."""
    cols, vals = _celdas(cabecera), _celdas(fila)
    pedidas = [i for i, col in enumerate(cols) if i < len(vals) and _unit_hits(col, terms)]
    return bool(pedidas) and all(fold(vals[i]) in _CELDA_VACIA for i in pedidas)


def _md_fila(celdas: list[str]) -> str:
    return "| " + " | ".join(celdas) + " |"


def _partir_fila(cabecera: str, fila: str, max_chars: int) -> list[tuple[str, str]]:
    """Fila Markdown que no cabe en el pasaje: se parte por grupos de columnas y cada trozo lleva su parte de la
    cabecera y la primera columna (la que nombra la fila). Asi ningun trozo pierde los nombres de sus columnas."""
    cols, vals = _celdas(cabecera), _celdas(fila)
    n = max(len(cols), len(vals))
    cols, vals = cols + [""] * (n - len(cols)), vals + [""] * (n - len(vals))
    grupos: list[list[int]] = [[]]
    for i in range(1, n):
        idx = [0] + grupos[-1] + [i]
        if grupos[-1] and len(_md_fila([cols[k] for k in idx])) + 1 + len(_md_fila([vals[k] for k in idx])) > max_chars:
            grupos.append([i])
        else:
            grupos[-1].append(i)
    return [(_md_fila([cols[k] for k in [0] + g]), _md_fila([vals[k] for k in [0] + g])) for g in grupos]


_PAR_RE = re.compile(r"^\s*([^:;|]{1,40}):\s*(.*?)\s*$")


def _pares(linea: str) -> list[tuple[str, str]] | None:
    """Fila de tabla de un documento ("nombre: X; ciudad: Y; telefono: -"), o None si la linea no lo es."""
    trozos = linea.split("; ")
    if len(trozos) < 2:
        return None
    pares = [_PAR_RE.match(t) for t in trozos]
    return [(m.group(1), m.group(2)) for m in pares] if all(pares) else None


def _partir_pares(pares: list[tuple[str, str]], max_chars: int) -> list[str]:
    """Fila "columna: valor" que no cabe: trozos con el primer par (el que nombra la fila) delante."""
    clave = f"{pares[0][0]}: {pares[0][1]}"
    out: list[str] = []
    cur = clave
    for col, val in pares[1:]:
        par = f"{col}: {val}"
        if cur != clave and len(cur) + 2 + len(par) > max_chars:
            out.append(cur)
            cur = clave
        cur = f"{cur}; {par}"
    out.append(cur)
    return out


def _par_pedido_vacio(linea: str, terms: set[str]) -> bool:
    """Como _celda_pedida_vacia, para filas "columna: valor": la columna que se pregunta esta vacia ("-")."""
    pares = _pares(linea)
    if not pares:
        return False
    pedidos = [v for col, v in pares if _unit_hits(col, terms)]
    return bool(pedidos) and all(fold(v) in _CELDA_VACIA for v in pedidos)


def _fila_solo_sujeto(pasaje: str, head: str, terms: set[str]) -> bool:
    """Fila de tabla o de documento ("proveedor: Garbitu; importe: 1.296,70") que solo casa con una palabra de la
    consulta (el sujeto) y deja fuera dos o mas: tiene al sujeto, no el atributo pedido ("plazo de pago")."""
    if not (_pares(pasaje) or pasaje.lstrip().startswith("|")):
        return False
    hw = word_set(head)
    hw |= {_stem(w) for w in hw}
    propios = {t for t in terms if t not in hw and _stem(t) not in hw}
    hits = _unit_hits(pasaje, propios)
    return hits == 1 and len(propios) - hits >= 2


# Preguntas que piden varios hechos de una tabla: lista, todos, cuantos, cuales o "que" + plural.
_LISTADO_RE = re.compile(r"\b(?:lista\w*|enumera\w*|relacion de|tod[oa]s|cuant[oa]s|cuales|list|all|every|how many|"
                         r"which \w+s|what \w+s|que [^\W\d_]{3,}s)\b")


def pide_listado(query: str) -> bool:
    return bool(_LISTADO_RE.search(fold(query or "")))


FOCO_BONUS = 1.5  # una linea con terminos de la consulta dentro del trozo que prefiere el reranker
FOCO_BUDGET = 4  # trozos de la seccion ganadora que el reranker compara como mucho (incluido el ya puntuado)
FOCO_MIN_TROZOS = 3  # solo en secciones largas: en una corta la linea se elige bien por sus palabras


def _palabras(texto: str) -> str:
    """Texto plegado reducido a sus palabras separadas por un espacio (para comparar sin formato)."""
    return " ".join(WORD_RE.findall(fold(texto)))


def _en_foco(unidad: str, foco_f: str) -> bool:
    u = _palabras(unidad)
    return bool(u) and (u in foco_f or (len(u) > 40 and (u[:40] in foco_f or u[-40:] in foco_f)))


def _foco_reranker(ctx: Ctx, c: dict, query: str, terms: set[str]) -> str:
    """Trozo de la seccion que el reranker prefiere para la consulta ("" si cabe en un trozo o no hay reranker).
    Compara el trozo ya puntuado con los de mayor similitud y el de mas terminos, hasta FOCO_BUDGET."""
    if "rer_text" not in c:
        return ""
    rer = get_reranker_ctx(ctx.cfg)
    if rer is None:
        return ""
    ra, body = responde_a(c["body"] or "")
    trozos = chunk_body(_sin_markdown(body))
    if len(trozos) < FOCO_MIN_TROZOS:
        return ""
    pre = _prefijo(c["title"], c["description"], c["section"], ra)
    textos = [f"{pre}. {t}" if pre else t for t in trozos]
    sims = c.get("chunk_sims") or []
    if len(textos) <= FOCO_BUDGET:
        elegidos = list(range(len(textos)))
    else:
        lex = max(range(len(textos)), key=lambda k: _unit_hits(textos[k], terms))
        por_sim = sorted(range(len(sims)), key=lambda k: -sims[k])[:FOCO_BUDGET - 1] if len(sims) == len(textos) else []
        elegidos = list(dict.fromkeys(por_sim + [lex]))
    notas: dict[int, float] = {}
    if c["rer_text"] in textos:
        notas[textos.index(c["rer_text"])] = c["score_sem"]
    pend = [k for k in elegidos if k not in notas]
    if pend:
        try:
            for k, s in zip(pend, rerank_pairs(rer, [(consulta_modelo(query), textos[k]) for k in pend])):
                notas[k] = s
        except Exception:
            return ""
    return trozos[max(notas, key=lambda k: notas[k])] if notas else ""


def extract_passage(body: str, desc: str, terms: set[str], max_chars: int = ASK_MAX_CHARS,
                    query: str = "", sem: dict | None = None, head: str = "", must: set[str] | None = None,
                    weights: dict[str, float] | None = None, exactos: list | None = None, seccion: str = "",
                    foco: str = "", solo_foco: bool = False) -> str | None:
    """Elige la frase o linea completa con mas terminos (y su continuacion si es corta).
    Los terminos que ya estan en `head` (titulo y seccion) pesan menos; en decisiones gana la linea
    "Decisión:" y pierde "Descartado:"; si hay `must` (una entidad de la consulta) o `exactos` (patrones de un
    codigo o version), el pasaje sale de alrededor de su mencion real. En tablas Markdown cada fila puntua con su
    cabecera y sale "cabecera + fila". Un numero de la consulta cuenta junto a su palabra ("paso 4" no es "dia 4").
    Si la consulta es solo el titulo (un codigo), sale el principio de la seccion; si el titulo de la seccion lleva
    un dato propio (version, fecha) que el pasaje no repite, va delante. Si hay empate y la capa semantica ya esta
    cargada, decide por similitud. `foco` es el trozo de la seccion que el reranker prefiere: sus lineas con algun
    termino de la consulta llevan FOCO_BONUS (en una seccion larga, el dato vive donde el reranker lo vio). Con
    `solo_foco`, la frase sale solo de las lineas del foco (si alguna lo esta): la zona gris ensena lo que el reranker
    puntuo, no una linea de otra parte de la nota que comparte una palabra suelta con la consulta."""
    foco_f = _palabras(foco) if foco else ""
    units: list[str] = []
    headers: set[int] = set()  # unidades que son cabecera de tabla Markdown (la siguiente linea es | --- |)
    cab_of: dict[int, str] = {}  # fila de datos -> cabecera de su tabla
    num_of: dict[int, str] = {}  # elemento de lista numerada -> su numero
    lines = (body or "").splitlines()
    for li, line in enumerate(lines):
        if _RESPONDE_A_RE.match(line):
            continue  # "Responde a:" sirve para encontrar la seccion, no es la respuesta
        is_header = (line.lstrip().startswith("|") and li + 1 < len(lines) and _TABLA_SEP.match(lines[li + 1]) is not None)
        cab = "" if is_header else _cabecera_tabla(lines, li)
        mnum = re.match(r"^\s*(\d+)[.)]\s+", line)
        line = re.sub(r"^\s*(?:[-*+]|\d+[.)])\s+", "", line).strip()
        line = re.sub(r"^#+\s*", "", line)
        if not line or not WORD_RE.search(re.sub(r"^[^:]{1,30}:", "", line)):
            continue  # vacia o solo una etiqueta ("Descartado:")
        if cab and len(cab) + 1 + len(line) > max_chars:
            # Fila de tabla que no cabe junto a su cabecera: por grupos de columnas, cada uno con su parte de la
            # cabecera (sin los nombres de columna la fila no se entiende).
            for sub_cab, sub_fila in _partir_fila(cab, line, max_chars):
                cab_of[len(units)] = sub_cab
                units.append(sub_fila)
        elif len(line) > max_chars and _pares(line):
            units.extend(_partir_pares(_pares(line), max_chars))  # fila "columna: valor" de un documento
        elif len(line) > max_chars:
            units.extend(s.strip() for s in _SENT_SPLIT.split(line) if s.strip())
        else:
            if is_header:
                headers.add(len(units))
            elif cab:
                cab_of[len(units)] = cab
            if mnum:
                num_of[len(units)] = mnum.group(1)
            units.append(line)
    if not units:
        return _cut_words((desc or "").strip(), max(max_chars, 1))
    head_ws = word_set(head)
    head_ws |= {_stem(w) for w in head_ws}
    pares = pares_numero(query)
    cal_q = calificadores(query) if query else {"meses": set(), "dias": set()}
    meses, dias = sorted(cal_q["meses"]), sorted(cal_q["dias"])
    nucleo = [fold(t) for t in tokenize_query(query)] if query else []
    solo_titulo = bool(nucleo) and all(t in head_ws or _stem(t) in head_ws for t in nucleo)
    ficha_exacta = bool(exactos) and any(rx.search(fold(head)) for rx in exactos)
    hits = []
    rel: list[float] = []  # nota de cada unidad sin el plus del foco del reranker (para listados)
    # Una fila de tabla se elige por sus propias celdas: el trozo del reranker abarca varias filas, asi que su plus
    # solo desempata entre las filas que casan igual de bien con la consulta.
    tope_fila: dict[str, float] = {}
    if foco_f:
        for i, cab in cab_of.items():
            tope_fila[cab] = max(tope_fila.get(cab, 0.0), _weighted_hits(units[i], terms, head_ws, weights))
    dentro = [_en_foco(u, foco_f) for u in units] if solo_foco and foco_f else []
    if not any(dentro):
        dentro = []
    for i, u in enumerate(units):
        if dentro and not dentro[i]:
            hits.append(-1e9)
            rel.append(-1e9)
            continue
        h = base = _weighted_hits(u, terms, head_ws, weights)
        if i in cab_of:
            h += 0.35 * _weighted_hits(cab_of[i], terms, head_ws, weights)  # la fila lleva el nombre de sus columnas
        fu = fold(u)
        h += next((b for pre, b in _DEC_LINE_BONUS if fu.startswith(pre)), 0.0)
        if must and _unit_hits(u, must):
            h += 10.0  # el nombre tal cual: "las dos sedes" no es la "Sede Centro", ni "Arranotxo" es "Arrano"
        if exactos:
            h += 10.0 * sum(bool(rx.search(fu)) for rx in exactos) / len(exactos)
        if pares and (_tiene_par(fu, pares) or any(num_of.get(i) in nums for _, nums in pares)):
            h += 2.0
        if meses or dias:
            # Mes o dia que pide la pregunta ("en octubre", "los sabados"): el pasaje debe cubrirlo (si no, `ask` lo
            # descarta), asi que pesa como una entidad. "octubre" cubre tambien 2026-10-15 y 15/10/2026.
            fc = fold(f"{cab_of.get(i, '')} {u}")
            cub = sum(_cubre_mes(fc, n) for n in meses) + sum(_cubre_dia(fc, d) for d in dias)
            h += 10.0 * cub / (len(meses) + len(dias))
        rel.append(round(h, 6))
        if foco_f and base > 0 and _en_foco(u, foco_f) and (i not in cab_of or base >= tope_fila[cab_of[i]] - 1e-6):
            h += FOCO_BONUS
        hits.append(round(h, 6))
    best_hits = max(hits)
    tied = [i for i, h in enumerate(hits) if h == best_hits]
    best = tied[0]
    if (len(tied) > 1 and sem is not None and query
            and not ((solo_titulo or ficha_exacta) and len(tied) == len(units))):
        try:
            # Dentro del trozo del reranker (unos 450 caracteres) se comparan todas sus lineas empatadas.
            tied = tied[:2 * PASSAGE_TIE_BUDGET if dentro else PASSAGE_TIE_BUDGET]
            vecs = embed_texts(sem, [sem["p_prefix"] + units[i] for i in tied])
            best = tied[int((vecs @ _vector_consulta(sem, query)).argmax())]
        except Exception:
            best = tied[0]
    tabla = cab_of.get(best) or (units[best] if best in headers else "")
    filas: list[int] = []
    if tabla and query and not solo_foco and pide_listado(query):
        # Listado sobre una tabla: las filas que casan igual de bien que la mejor (en su orden), no solo una.
        cand = [i for i, cab in cab_of.items() if cab == tabla and rel[i] > -1e9
                and _weighted_hits(units[i], terms, head_ws, weights) > 0
                and not _celda_pedida_vacia(cab, units[i], terms)]
        # Sin el plus del foco: el trozo que puntuo el reranker no hace mejor a una fila que a otra igual.
        tope = max((rel[i] for i in cand), default=0.0)
        filas = sorted(i for i in cand if rel[i] >= tope - 1e-6)[:LISTADO_FILAS]
    if len(filas) < 2:
        filas = []
        if best in cab_of and _celda_pedida_vacia(cab_of[best], units[best], terms):
            return None  # la fila tiene la columna que se pregunta, pero vacia: la tabla no tiene ese dato
        if best not in cab_of and _par_pedido_vacio(units[best], terms):
            return None  # igual en una fila "columna: valor" de un documento
    if ficha_exacta and len(set(hits)) == 1:
        solo_titulo = True  # ficha del codigo sin ninguna linea que destaque: desde el principio
    text = units[best]
    if filas:
        text = tabla
        for i in filas:
            if len(text) + 1 + len(units[i]) > LISTADO_MAX_CHARS:
                break
            text = f"{text} {units[i]}"
    elif best in headers:
        # Una cabecera de tabla sola no dice nada: se anaden las filas de datos que quepan.
        j = best + 1
        while j < len(units) and units[j].startswith("|") and len(text) + 1 + len(units[j]) <= max_chars:
            text = f"{text} {units[j]}"
            j += 1
    elif best in cab_of:
        # Fila ganadora con su cabecera: sin los nombres de columna la fila no se entiende. Nunca otra fila.
        if len(cab_of[best]) + 1 + len(text) <= max_chars:
            text = f"{cab_of[best]} {text}"
    elif solo_titulo:
        # La consulta es solo el titulo ("BRZ-1423"): la ficha entera, desde el principio, hasta donde quepa.
        j = best + 1
        while j < len(units) and len(text) + 1 + len(units[j]) <= max_chars:
            text = f"{text} {units[j]}"
            j += 1
    elif len(text) < 70 and best + 1 < len(units) and len(text) + 1 + len(units[best + 1]) <= max_chars:
        text = f"{text} {units[best + 1]}"
    if len(meses) >= 2 and not solo_foco:
        # Comparacion entre meses ("en febrero frente a mayo"): si el pasaje solo cubre uno, se anade la mejor linea
        # que cubre cada mes que falta.
        for n in meses:
            if _cubre_mes(fold(text), n):
                continue
            otras = [i for i in range(len(units)) if i != best and hits[i] > -1e9 and _cubre_mes(fold(units[i]), n)]
            if otras:
                i = max(otras, key=lambda k: hits[k])
                extra = f"{cab_of[i]} {units[i]}" if i in cab_of and cab_of[i] not in text else units[i]
                if len(text) + 1 + len(extra) <= ASK_HARD_CAP:
                    text = f"{text} {extra}"
    cap = max_chars if len(text) <= max_chars else min(ASK_HARD_CAP, max(max_chars, len(text)))
    sec = (seccion or "").strip()
    fq, ft = fold(query), fold(text)
    if sec and any(d not in ft and d not in fq for d in _DATO_TITULO.findall(fold(sec))):
        return f"{sec}: {_cut_words(text, cap)}"
    return _cut_words(text, cap)


def _flags(c: dict, ctx: Ctx) -> str:
    flags = []
    if c["status"] == "overturned":
        flags.append(f"[ANULADA->{c['superseded_by']}]")
    refs = json.loads(c["referenced_paths"]) if c["referenced_paths"] else []
    if is_stale_in_git(ctx.code_repo, c["verified_commit"], refs, ctx.git_cache):
        flags.append("[REVISAR:código]")
    age = days_since_date(c["confirmada"]) if (c["kind"] == "nota" and "historico" not in c["file"].lower()) else 0
    if age > DIAS_CADUCA:
        flags.append(f"[REVISAR:{age}d]")
    if c.get("cita_anulada"):
        flags.append("[REVISAR:cita una decisión anulada]")
    return (" " + " ".join(flags)) if flags else ""


def _mayusculas(query: str) -> set[str]:
    """Palabras que el usuario escribe con mayuscula en mitad de la frase (nombres propios), plegadas."""
    out = set()
    for mt in re.finditer(r"[^\W\d_]+", query or ""):
        w = mt.group(0)
        before = query[:mt.start()].rstrip(" \t\"'«(*-")
        if len(w) >= 3 and w[0].isupper() and not w.isupper() and before and before[-1] not in ".?!¿¡:\n":
            out.add(fold(w))
    return out


def calificadores(query: str) -> dict:
    """Meses y dias de la semana que la pregunta exige ("los sabados", "en oct")."""
    ws = WORD_RE.findall(fold(query))
    dias = {DIA_NUM[w[:-1] if w not in DIA_NUM and w[:-1] in DIA_NUM else w] for w in ws
            if w in DIA_NUM or w[:-1] in DIA_NUM}
    return {"meses": {MES_NUM[w] for w in ws if w in MES_NUM}, "dias": dias}


_DIA_ALT = "|".join(f for grupo in DIAS_SEMANA for f in grupo)


def _cubre_dia(tf: str, d: int) -> bool:
    ws = set(WORD_RE.findall(tf))
    if any(f in ws or f + "s" in ws for f in DIAS_SEMANA[d]):
        return True
    if re.search(r"todos los dias|a diario|cada dia|diariamente|\bdiario\b|every day|\bdaily\b", tf):
        return True
    if d >= 5 and re.search(r"fines? de semana|weekends?", tf):
        return True
    if d <= 4 and re.search(r"laborables|entre semana|weekdays", tf):
        return True
    for m in re.finditer(rf"\b({_DIA_ALT})s?\s*(?:a|al|-|–|hasta|to)\s*({_DIA_ALT})s?\b", tf):
        a, b = DIA_NUM[m.group(1)], DIA_NUM[m.group(2)]
        if (a <= d <= b) if a <= b else (d >= a or d <= b):
            return True
    return False


def _mes_numerico(tf: str, n: int) -> bool:
    """El texto plegado trae una fecha numerica del mes n (2026-04, 2026-04-15, 15/04/2026)."""
    mm = f"{n:02d}"
    return re.search(rf"\b\d{{4}}-{mm}(?:-\d{{2}})?\b|\b\d{{1,2}}/0?{n}/\d{{2,4}}\b", tf) is not None


def _cubre_mes(tf: str, n: int) -> bool:
    return bool(set(WORD_RE.findall(tf)) & set(MESES[n - 1])) or _mes_numerico(tf, n)


def falta_calificador(tf: str, cal: dict, ids: list[dict]) -> str:
    """Primer calificador explicito de la pregunta que el texto (plegado) no cubre; "" si los cubre todos."""
    for i in ids:
        if not i["rx"].search(tf):
            return i["texto"]
    for n in sorted(cal["meses"]):
        if not _cubre_mes(tf, n):
            return MESES[n - 1][0]
    for d in sorted(cal["dias"]):
        if not _cubre_dia(tf, d):
            return DIAS_SEMANA[d][0]
    return ""


def _es_entidad(ctx: Ctx, tok: str, minimo: int = 2) -> bool:
    """Nombre propio del corpus: escrito con mayuscula en mitad de frase al menos `minimo` veces y nunca en minuscula."""
    if len(tok) < 3 or any(ch.isdigit() for ch in tok):
        return False
    try:
        rows = ctx.conn.execute("SELECT d.body, d.title, d.section FROM docs_fts JOIN docs d ON d.id = docs_fts.id "
                                "WHERE docs_fts MATCH ? LIMIT 30", (fts_phrase(tok),)).fetchall()
    except sqlite3.OperationalError:
        return False
    rx = re.compile(r"(^|[^\w])(" + re.escape(fold(tok)) + r")(?!\w)", re.I | re.M)
    cap = low = ini = 0
    for row in rows:
        text = strip_accents(" ".join(x or "" for x in row))  # sin acentos pero conservando mayusculas
        text = re.sub(r"\S+@\S+|https?://\S+|\bwww\.\S+", " ", text)  # correos y webs van siempre en minuscula
        for mt in rx.finditer(text):
            before = text[:mt.start(2)].rstrip(" \t\"'«(*-")
            if mt.group(2)[0].islower():
                low += 1
            elif not before or before[-1] in ".:!?\n#" or text[mt.start(2) - 1:mt.start(2)] == "\n":
                ini += 1  # inicio de frase o de linea: ahi la mayuscula no dice nada por si sola
            else:
                cap += 1
    # minimo 1: el usuario ya la escribio con mayuscula; basta que el corpus nunca la escriba en minuscula.
    return low == 0 and (cap >= minimo if minimo > 1 else cap + ini >= 1)


# En ingles los meses y los dias van con mayuscula; en espanol no, y "Abril" o "Mayo" pueden ser un nombre.
_FECHA_EN = frozenset({"january", "february", "april", "june", "july", "august", "september", "october", "november",
                       "december", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"})


def _nombres_ausentes(ctx: Ctx, query: str) -> list[str]:
    """Palabras con mayuscula en mitad de frase que no salen ni una vez en la memoria: entidades que faltan."""
    out = []
    for mt in re.finditer(r"[^\W\d_]+", query):
        w = mt.group(0)
        if len(w) < 3 or not w[0].isupper() or w.isupper() or fold(w) in _FECHA_EN:
            continue  # siglas (HTTPS, PDF) y meses o dias en ingles ("April") no son nombres propios
        before = query[:mt.start()].rstrip(" \t\"'«(*-")
        if not before or before[-1] in ".?!¿¡:\n":
            continue  # inicio de frase: ahi la mayuscula no dice nada
        q = " OR ".join(f for f in (fts_phrase(t) for t in _query_terms([w], ctx.syn)) if f)
        try:
            if q and ctx.conn.execute("SELECT 1 FROM docs_fts WHERE docs_fts MATCH ? LIMIT 1", (q,)).fetchone():
                continue
        except sqlite3.OperationalError:
            continue
        out.append(w)
    return out


# Palabras funcionales frecuentes (plegadas) para saber en que idioma va un texto. Sin las que comparten ambos.
_FUNC_ES = frozenset({"el", "la", "los", "las", "del", "que", "en", "por", "para", "con", "una", "es", "se", "al",
                      "lo", "como", "cual", "cuales", "donde", "cuando", "cuanto", "cuanta", "cuantos", "cuantas",
                      "quien", "quienes", "esta", "este", "hay", "son", "tiene", "tienen", "su", "sus", "y", "de",
                      "un", "le", "les", "pero", "mas", "muy", "sin", "sobre", "entre", "hasta", "desde"})
_FUNC_EN = frozenset({"the", "of", "and", "to", "in", "is", "are", "was", "were", "what", "which", "when", "where",
                      "who", "whom", "how", "does", "do", "did", "for", "with", "an", "on", "at", "by", "from", "this",
                      "that", "these", "those", "it", "its", "have", "our", "we", "my", "your", "be", "been", "there",
                      "their", "they", "into", "about", "after", "before", "than", "should", "would", "could", "will"})


def idioma(texto: str) -> str:
    """"es", "en" o "" (no se sabe) por sus palabras funcionales."""
    ws = WORD_RE.findall(fold(texto))
    es, en = sum(w in _FUNC_ES for w in ws), sum(w in _FUNC_EN for w in ws)
    return "es" if es > en else "en" if en > es else ""


def idioma_corpus(ctx: Ctx) -> str:
    """Idioma dominante de la memoria (documentos con palabras funcionales de cada idioma); "" si va mezclado."""
    if getattr(ctx, "_idioma", None) is None:
        ctx._idioma = ""
        if _vocab(ctx):
            todas = sorted(_FUNC_ES | _FUNC_EN)
            rows = ctx.conn.execute(f"SELECT term, doc FROM temp.docs_vocab WHERE term IN ({','.join('?' * len(todas))})",
                                    todas).fetchall()
            es = sum(d for t, d in rows if t in _FUNC_ES)
            en = sum(d for t, d in rows if t in _FUNC_EN)
            ctx._idioma = "es" if es > 0 and es >= 2 * en else "en" if en > 0 and en >= 2 * es else ""
    return ctx._idioma


def _cognado(ctx: Ctx, palabra: str) -> bool:
    """La memoria tiene una palabra con la misma raiz ("North" -> "norte", "Production" -> "produccion")."""
    f = fold(palabra)
    if len(f) < 5:
        return False
    raiz = f[:max(4, min(len(f) - 2, 6))]
    try:
        return ctx.conn.execute("SELECT 1 FROM docs_fts WHERE docs_fts MATCH ? LIMIT 1",
                                (fts_phrase(raiz, True),)).fetchone() is not None
    except sqlite3.OperationalError:
        return False


def _apellidos(query: str, ents: list[str]) -> set[str]:
    """Entidades que van justo detras de otra entidad en la consulta (el apellido de "Hugo Salcedo")."""
    folded = {fold(e): e for e in ents}
    words = list(re.finditer(r"[^\W\d_]+", query or ""))
    out = set()
    for a, b in zip(words, words[1:]):
        fa, fb = fold(a.group(0)), fold(b.group(0))
        if fa in folded and fb in folded and fa != fb and not query[a.end():b.start()].strip():
            out.add(folded[fb])
    return out


# Tipo de dato que la pregunta pide de forma explicita (espanol e ingles, sobre la consulta plegada). "cuando" y
# "when" solo al principio o tras desde/hasta/para: en mitad de la frase suelen ser conjuncion ("que hago cuando...").
# Primero las palabras interrogativas y despues los sustantivos: "desde cuando vale la tarifa" pide una fecha.
_PIDE_TIPO = (
    ("version", re.compile(r"\b(?:que|cual|which|what)\s+(?:version|release)\b")),
    ("fecha", re.compile(r"(?:^|[¿¡]|\b(?:desde|hasta|para|since|until)\s)\s*(?:cuando|when)\b|"
                         r"\b(?:que|what)\s+(?:dia|hora|mes|ano|day|time|month|year)\b")),
    ("cifra", re.compile(r"\bcuant[oa]s?\b(?!\s+(?:a|antes|mas|menos)\b)|\bhow (?:much|many)\b")),
    ("fecha", re.compile(r"\b(?:fecha|date)\b")),
    ("cifra", re.compile(r"\b(?:importe|precio|coste|costo|cuesta|cuestan|tarifa|price|cost|costs|amount|fee)\b")),
)
_NUM_EN = {"one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve",
           "twenty", "hundred", "thousand", "dozen", "half"}
_PALABRAS_CIFRA = set(NUM_PALABRAS) | _NUM_EN | {"un", "una", "medio", "media", "cien", "mil", "millon", "millones"}
_PALABRAS_FECHA = (set(MES_NUM) | set(DIA_NUM) | {d + "s" for d in DIA_NUM} | {
    "hoy", "manana", "ayer", "semana", "semanas", "mes", "meses", "ano", "anos", "trimestre", "quincena", "dia",
    "dias", "diario", "today", "tomorrow", "yesterday", "week", "weeks", "month", "months", "year", "years", "day",
    "days", "daily", "weekly", "monthly"})


def tipo_pedido(query: str) -> str:
    """"version", "cifra", "fecha" o "" segun lo que la pregunta pide explicitamente."""
    f = fold(query).strip()
    return next((t for t, rx in _PIDE_TIPO if rx.search(f)), "")


# Premisa desmentida: la consulta da por hecho algo (sin negarlo ella misma) y la frase del pasaje que habla de eso
# dice que no existe, se quito o ya no se hace. Marcas fijadas el 2026-12-09 solo con las baterias de desarrollo:
# "nunca" se retiro porque alli limita reglas ("nunca mas de 48 h") y no niega que algo exista.
_DESMIENTE_RE = re.compile(
    r"\b(?:no hay|ya no|no se (?:usa|hace|ofrece|imprime|traduce|cobra)|se elimin\w*|eliminad\w*|se quit\w*|"
    r"suprimid\w*|se suprim\w*|dej\w+ de|no existe\w*|cancelad\w*|se cancel\w*|no longer|removed|discontinued|"
    r"there is no|no (?:es|esta|son|estan) (?:disponible|vigente)\w*)\b")
# Fase B (2026-12-10, desarrollo): el servicio existe pero no funciona ("la ruta no sale los sabados"). Solo
# desmiente si la consulta usa ese mismo verbo: "a que hora abre ... y no sale ninguna ruta" no niega que abra.
_DESMIENTE_VERBO_RE = re.compile(r"\b(?:no|(?:does|do) not)\s+(sale|salen|abre|abren|funciona|funcionan|circula|"
                                 r"circulan|opera|operan|atiende|atienden|run|runs|open|opens|operate|operates)\b")
_CONSULTA_NIEGA_RE = re.compile(r"\b(?:no|ya no|nunca|sin|dej\w+ de|elimin\w*|quit\w*|not|no longer|never)\b")
_FRASE_RE = re.compile(r"(?<=[.!?;:|])\s+")


def premisa_desmentida(query: str, passage: str) -> str:
    """Frase del pasaje que niega lo que la consulta da por hecho (comparte con ella una palabra), o ""."""
    if not passage or _CONSULTA_NIEGA_RE.search(fold(query)):
        return ""
    toks = tokenize_query(query)
    raices_q = {_stem(w) for w in WORD_RE.findall(fold(query))}
    for frase in _FRASE_RE.split(fold(passage)):
        niega = _DESMIENTE_RE.search(frase) or any(_stem(m.group(1)) in raices_q
                                                   for m in _DESMIENTE_VERBO_RE.finditer(frase))
        if niega and any(_unit_hits(frase, _query_terms([t], {})) for t in toks):
            return frase.strip()
    return _par_contradicho(query, passage)


def _par_contradicho(query: str, passage: str) -> str:
    """Frase del pasaje que da otro numero a la misma palabra que la consulta ("paquete de ocho" frente a "el paquete
    de cuatro sesiones"), sin que el pasaje tenga en ningun sitio el par pedido; o "". Fase B, 2026-12-10."""
    pares = pares_numero(query)
    f = fold(passage)
    if not pares or _tiene_par(f, pares):
        return ""
    num = "|".join(sorted(NUM_PALABRAS, key=len, reverse=True))
    for raiz, nums in pares:
        rx = re.compile(rf"\b{re.escape(raiz)}\w*\s+(?:(?:de|del)\s+)?(\d{{1,3}}|{num})\b")
        for frase in _FRASE_RE.split(f):
            m = rx.search(frase)
            if m and m.group(1) not in nums:
                return frase.strip()
    return ""


def cumple_tipo(texto: str, tipo: str) -> bool:
    """El texto contiene un dato del tipo pedido: version x.y, alguna cifra (o numero escrito) o algo de fecha."""
    if not tipo:
        return True
    f = fold(texto)
    if tipo == "version":
        return re.search(r"\d+\.\d+", f) is not None
    ws = set(WORD_RE.findall(f))
    if tipo == "cifra":
        return re.search(r"\d|[€$£%]", f) is not None or bool(ws & _PALABRAS_CIFRA)
    return re.search(r"\d", f) is not None or bool(ws & _PALABRAS_FECHA)


# Subtipos estrictos (Fase B, fijados el 2026-12-10 solo con las baterias de desarrollo): "a que hora" pide una
# hora de reloj y "cuanto cuesta" un importe. Un pasaje con otra cifra ("24 pares", "13:30 del 23") no contesta, ni
# siquiera con nota alta del reranker: se prueba otra seccion aceptada y, si ninguna lo trae, no se responde.
_PIDE_SUBTIPO = (
    ("hora", re.compile(r"\bque hora\b|\bwhat time\b")),
    ("importe", re.compile(r"\bcuant[oa]s? (?:cuesta\w*|cobra\w*|vale\w*|se paga\w*|paga\w*)\b|"
                           r"\b(?:precio|importe|tarifa|coste|costo|price|cost|fee)s?\b|\bhow much (?:does|do|is|are)\b")),
)
_NUM_RELOJ = "una|dos|tres|cuatro|cinco|seis|siete|ocho|nueve|diez|once|doce"
_CUMPLE_SUBTIPO = {
    "hora": re.compile(rf"\b\d{{1,2}}[:.h]\d{{2}}\b|\b\d{{1,2}} ?h\b|\b\d{{1,2}} ?(?:am|pm)\b|"
                       rf"\blas (?:\d{{1,2}}|{_NUM_RELOJ})\b|\bmediodia\b|\bmedianoche\b|\bnoon\b|\bmidnight\b"),
    "importe": re.compile(r"\d[\d.,]*\s*(?:€|eur\b|euros?\b|\$|usd\b|£|centimos?\b)|(?:€|\$|£)\s?\d|"
                          r"\b(?:importe|precio|tarifa|coste|total|price|cost)\w*\s*:?\s*\d|"
                          r"\bgratis\b|\bgratuit\w*|\bsin coste\b|\bfree\b|\bno (?:se )?cobra\b"),
}


def subtipo_pedido(query: str) -> str:
    """"hora", "importe" o "" (ver _PIDE_SUBTIPO)."""
    f = fold(query)
    return next((t for t, rx in _PIDE_SUBTIPO if rx.search(f)), "")


def cumple_subtipo(texto: str, sub: str) -> bool:
    return not sub or _CUMPLE_SUBTIPO[sub].search(fold(texto)) is not None


CITA_MAX_CHARS = 160  # linea del destino que se anade a un pasaje que remite a otra nota o decision


def _destino_cita(ctx: Ctx, ref: str, kind: str, terms: set[str], src: dict) -> tuple[dict | None, bool]:
    """Documento al que remite una cita del pasaje y si es la sucesora de una decision anulada: una decision por id
    (si esta sustituida, su sucesora vigente) o la seccion de la nota [[enlazada]] con mas terminos de la consulta.
    Nunca la misma nota del pasaje."""
    if kind == "id":
        d = get_doc(ctx, ref.lower())[0]
        sucesora = d is not None and d["status"] in OVERTURNED_STATUSES
        if sucesora:
            d = get_doc(ctx, _overturned_successors(ctx).get(d["id"], "") or "")[0]
        ok = d is not None and d["file"] != src["file"] and d["status"] not in OVERTURNED_STATUSES
        return (d, sucesora) if ok else (None, False)
    ids = [i for i, f, t in ctx.conn.execute("SELECT id, file, title FROM docs WHERE kind != 'decision' ORDER BY file, ord")
           if f != src["file"] and ref in {_link_key(f), _link_key(t, path=False)}]
    secs = [d for d in (get_doc(ctx, i)[0] for i in ids) if d is not None and d["status"] not in OVERTURNED_STATUSES]
    return max(secs, key=lambda d: _unit_hits(f"{d['section']} {d['body']}", terms), default=None), False


def seguir_cita(ctx: Ctx, c: dict, passage: str, query: str, terms: set[str],
                weights: dict[str, float] | None = None, tipo: str = "", sub: str = "") -> tuple[str, dict | None]:
    """Si el pasaje remite a otra decision o nota ("la tarifa vigente es la de dec-1e10", "ver [[protocolo]]"), anade
    la linea del destino que contesta. Un solo salto, solo con la cita en el propio pasaje y solo si al pasaje le
    falta el tipo de dato pedido o palabras de la consulta que el destino si tiene ("el proveedor es
    [[talleres-ubago]]" ya contesta). Si el dato pedido (cifra, hora, importe...) solo esta en el destino, el destino
    pasa a ser la fuente, con la nota como via: "pasaje › linea". Si no, la nota sigue de fuente: "pasaje › [id] linea"
    (si citaba una decision anulada, la fuente es su sucesora vigente o, si no trae el dato pedido, la nota con su aviso
    [REVISAR] y "› vigente [id] linea")."""
    refs = [(m.group(0), "id") for m in _IDLINK_RE.finditer(passage)]
    refs += [(_link_key(m.group(1).split("|", 1)[0].split("#", 1)[0]), "wiki") for m in _WIKI_RE.finditer(passage)]
    if not refs:
        return passage, None
    propio = _WIKI_RE.sub(" ", _IDLINK_RE.sub(" ", passage))
    # "un"/"una" son casi siempre articulos ("una cuenta"): aqui no cuentan como la cifra pedida.
    sin_tipo = bool(tipo or sub) and not (cumple_tipo(re.sub(r"(?i)\bun[ao]?\b", " ", propio), tipo)
                                          and cumple_subtipo(propio, sub))
    toks = {fold(t) for t in tokenize_query(query)} - _FUNC_ES - _FUNC_EN
    faltan = {t for t in toks if len(t) >= 3 and t not in _MARCAS_VIGENTE and not _unit_hits(propio, {t})}
    for ref, kind in refs:
        d, sucesora = _destino_cita(ctx, ref, kind, terms, c)
        if d is None or not (sin_tipo or (faltan and _unit_hits(
                f"{d['title']} {d['description']} {d['section']} {d['body']}", faltan))):
            continue
        linea = extract_passage(d["body"], d["description"], terms, CITA_MAX_CHARS, query=query,
                                head=f"{d['title']} {d['section']}", weights=weights)
        if not linea:
            continue
        linea = _cut_words(linea, CITA_MAX_CHARS)
        if sin_tipo and cumple_tipo(linea, tipo) and cumple_subtipo(linea, sub):
            return f"{passage} › {linea}", d
        return f"{passage} › {'vigente ' if sucesora else ''}[{d['id']}] {linea}", None
    return passage, None


def _ask_pick(ctx: Ctx, query: str, limit: int, max_chars: int, guard: list[str] | None = None) -> dict:
    """Una consulta de `ask`: busqueda y pasaje del primer candidato valido. `guard` son las entidades de la
    pregunta original: una reformulacion no puede contestar con un pasaje que las pierda."""
    # Erratas: una palabra que no sale nunca en la memoria y esta a 1-2 letras de una que si sale. Solo cambia la
    # capa lexica y las palabras con que se elige el pasaje; los modelos leen la consulta original.
    erratas = corregir_erratas(ctx, query)
    # Antes de la busqueda: si la consulta nombra algo que la memoria no menciona nunca, se abstiene
    # en milisegundos sin cargar los modelos semanticos.
    ausentes = _nombres_ausentes(ctx, query)
    # Consulta en otro idioma que la memoria ("North" frente a "Norte"): una palabra con mayuscula que no sale puede
    # ser una traduccion. Si la memoria tiene su misma raiz, cuenta como presente; si no, no se abstiene de
    # entrada, pero solo vale una respuesta con nota alta del reranker. Sin reranker, se abstiene como siempre.
    blandos: list[str] = []
    if ausentes:
        iq, ic = idioma(query), idioma_corpus(ctx)
        if iq and ic and iq != ic:
            blandos = [w for w in ausentes if not _cognado(ctx, w)]
            ausentes = []
            if blandos and get_reranker_ctx(ctx.cfg) is None:
                ausentes, blandos = blandos, []
    toks = tokenize_query(query)
    mayus = _mayusculas(query)
    # Si la consulta nombra una entidad (nombre propio del corpus), el pasaje debe unirla con otra
    # palabra de la consulta: "furgoneta de Popescu" no se contesta con la furgoneta de otro. Si el usuario la
    # escribe con mayuscula, basta que el corpus la escriba asi una vez (y nunca en minuscula).
    ents = ([t for t in toks if _es_entidad(ctx, t, 1 if fold(t) in mayus else 2)]
            if len(toks) >= 2 and not ausentes else [])
    # Nombre y apellido seguidos ("Hugo Salcedo"): basta el nombre; el apellido no se exige.
    apellidos = _apellidos(query, ents)
    exigidas = [e for e in ents if e not in apellidos]
    if ausentes:
        res = {"results": [], "cands": [], "meta": {"capa": "ninguna", "tokens": len(toks),
                                                    "abstencion": f"la memoria no menciona nunca '{', '.join(ausentes)}'"}}
    else:
        res = search_ctx(ctx, query, limit, erratas=erratas)
    meta = res["meta"]
    if erratas:
        meta["erratas"] = erratas
    rer_alto = (get_reranker_ctx(ctx.cfg) or {}).get("high", float("inf")) if blandos else None
    top, passage = None, ""
    gris_cands = meta.get("_gris") or []
    gris: list[tuple[dict, str]] = []
    focos: dict[int, str] = {}  # solo con TRAZA: linea que eligio el reranker por candidato
    if res["cands"] or gris_cands:
        terms = _query_terms(toks + list(erratas.values()), ctx.syn)
        sem_on = str(meta.get("semantica") or "")
        sem = get_semantic_ctx(ctx.cfg) if sem_on and not sem_on.startswith(("no ", "sin ", "error")) else None
        # Las palabras del nombre ("Banco" de "Banco Ardatz") no cuentan como el resto de la consulta.
        resto = _query_terms([t for t in toks if t not in ents and fold(t) not in mayus], ctx.syn)
        must = _query_terms(exigidas, ctx.syn) if exigidas else None
        weights = term_weights(ctx, terms)
        ids = res.get("ids") or []
        cal = calificadores(query)
        tipo = tipo_pedido(query)
        sub = subtipo_pedido(query)

        def pasaje(c: dict, chars: int, sem_c=sem, solo: str = "") -> tuple[str | None, str, bool]:
            """(pasaje que pasa los filtros de entidad y calificadores, o None; calificador que falta; si falta en
            el pasaje y no ya en la seccion entera). `solo`: trozo del que debe salir la frase (zona gris)."""
            # Descarte barato con el documento entero: si ni la seccion tiene el nombre o el calificador, su
            # pasaje tampoco (y no se gasta en extraerlo). Un destino de enlace cuenta con el texto de su puente.
            via = c.get("via_texto", "")
            entero = f"{c['title']} {c['section']} {c['description']} {c['body']} {via}"
            if not all(_unit_hits(entero, _query_terms([e], ctx.syn)) for e in exigidas + list(guard or [])):
                return None, "", False
            falta_c = falta_calificador(fold(f"{entero} {c['file']}"), cal, ids)
            if falta_c:
                return None, falta_c, False
            # Con entidad, el pasaje sale de su mencion real aunque este al final de una seccion larga.
            foco = solo or (_foco_reranker(ctx, c, query, terms) if sem_c is not None and not c.get("vigente_linea")
                            else "")
            p = extract_passage(c["body"], c["description"], terms, chars, query=query, sem=sem_c,
                                head=f"{c['title']} {c['section']}", must=must, weights=weights,
                                exactos=[i["rx"] for i in ids],
                                seccion=c["section"] if c["kind"] != "decision" and c["section"] != c["title"] else "",
                                foco=foco, solo_foco=bool(solo))
            if TRAZA:
                focos[id(c)] = foco
            if c.get("vigente_linea"):
                p = _cut_words(c["vigente_linea"], chars)  # la linea del estado que el reranker eligio
            if p is None:
                return None, "", False  # la fila tiene la columna pedida vacia
            text = f"{c['title']} {c['section']} {p} {via}"
            if not ((not ents or (all(_unit_hits(text, _query_terms([e], ctx.syn)) for e in exigidas)
                                  and (not resto or _unit_hits(text, resto) > 0)))
                    and all(_unit_hits(text, _query_terms([e], ctx.syn)) for e in guard or [])):
                return None, "", False
            # Calificadores explicitos de la pregunta (dia, mes, codigo, version): el pasaje debe cubrirlos.
            falta_c = falta_calificador(fold(f"{text} {c['file']}"), cal, ids)
            return (None, falta_c, True) if falta_c else (p, "", False)

        falta, sin_tipo = "", False
        for k, primera in enumerate(res["cands"]):
            # Si la seccion que representa a la nota no pasa la validacion, se prueban sus reservas (otras
            # secciones aceptadas de la misma nota) antes de pasar al siguiente documento.
            for c in [primera] + primera.get("reservas", []):
                if blandos and c.get("score_sem", float("-inf")) < rer_alto:
                    continue  # consulta en otro idioma con un nombre que la memoria no tiene: solo vale nota alta
                p, falta_c, tardio = pasaje(c, max_chars)
                if falta_c or tardio:
                    falta = falta_c if tardio else (falta or falta_c)
                if p is None:
                    continue
                propio = p
                p, destino = seguir_cita(ctx, c, p, query, terms, weights, tipo, sub)
                # Las ids citadas (dec-35a1, [not-5b9d]) no son una cifra del dato pedido.
                p_dato = _IDLINK_RE.sub(" ", p)
                # Aceptado solo por nota media + salto (zona gris): debe traer el tipo de dato que se pide.
                if not c.get("firme", True) and not cumple_tipo(p_dato, tipo):
                    sin_tipo = True
                    continue
                # Zona gris con una fila que solo nombra al sujeto: el atributo pedido no esta en la tabla.
                if not c.get("firme", True) and _fila_solo_sujeto(propio, f"{c['title']} {c['section']}", terms):
                    sin_tipo = True
                    continue
                # Hora o importe: ni con nota alta vale otra cifra (salvo que el pasaje desmienta la premisa).
                if not cumple_subtipo(p_dato, sub) and not premisa_desmentida(query, propio):
                    sin_tipo = True
                    continue
                top, passage = c, p
                if destino is not None:
                    # El dato esta en lo citado: pasa a ser la fuente, con la nota que lo cita como via.
                    top = {**destino, "via": c["id"], "cita": True, "pasaje_puente": propio,
                           **{x: c[x] for x in ("firme", "score_sem", "rer_text") if x in c}}
                break
            if top is not None:
                if top is not primera:
                    # La reserva (o lo citado) ocupa el puesto de su nota en la lista de resultados.
                    res["results"] = [r for j, r in enumerate(res["results"]) if j == k or r["id"] != top["id"]]
                    res["cands"] = [x for j, x in enumerate(res["cands"]) if j == k or x["id"] != top["id"]]
                    k = next(j for j, x in enumerate(res["cands"]) if x is primera)
                    res["cands"][k] = top
                    res["results"][k] = _result_from(ctx, top, [fold(t) for t in toks],
                                                     top.get("score_sem", top.get("_rank", 0.0)))
                    if not top.get("cita"):
                        meta["reserva"] = primera["id"]
                break
        if top is None:
            if res["cands"] and blandos and not any(c.get("score_sem", float("-inf")) >= rer_alto for c in res["cands"]):
                meta["abstencion"] = f"la memoria no menciona '{', '.join(blandos)}' (consulta en otro idioma, sin nota alta)"
            elif res["cands"]:
                meta["abstencion"] = (f"ningun pasaje menciona '{falta}'" if falta else
                                      f"ningun pasaje trae el dato pedido ({sub or tipo})" if sin_tipo else
                                      f"ningun pasaje une '{', '.join(ents or guard or [])}' con el resto de la consulta")
            # Zona gris: los rechazados por poco que pasan los mismos filtros (y traen el tipo de dato pedido). La
            # frase sale del trozo que puntuo el reranker (rer_text); un empate dentro de ese trozo (parafrasis sin
            # palabras comunes) lo decide la similitud, solo entre sus pocas lineas.
            vistos: set[str] = set()
            for c in gris_cands:
                if len(gris) >= max(ZONA_GRIS_MAX, ZONA_GRIS_MEDIR):
                    break
                if c["id"] in vistos:
                    continue
                vistos.add(c["id"])
                p = pasaje(c, ZONA_GRIS_CHARS, solo=c.get("rer_text", ""))[0]
                if p is not None and cumple_tipo(p, tipo) and cumple_subtipo(p, sub):
                    gris.append((c, _cut_words(p, ZONA_GRIS_CHARS)))  # tope estricto: una frase larga no se parte sola
    return {"query": query, "res": res, "meta": meta, "top": top, "passage": passage,
            "ausentes": ausentes, "exigidas": exigidas, "gris": gris, "focos": focos}


def _alt_por_media(ctx: Ctx, picks: list[dict]) -> dict | None:
    """Respuesta de una reformulacion solo si su documento pasa el umbral de siempre con la nota media de todas
    las formulaciones, la original incluida: un intento suelto que roza el umbral por azar no basta."""
    rer = get_reranker_ctx(ctx.cfg)
    mejor, mejor_nota = None, float("-inf")
    for p in picks[1:]:
        top = p["top"]
        if top is None:
            continue
        if rer is None or "rer_text" not in top:
            # Sin reranker (o por la via de identificadores exactos) no hay nota que promediar: vale la cascada.
            return p
        notas, saltos = [], []
        for q in picks:
            r = q["meta"].get("_rer")
            if r is None:
                continue  # formulacion que se abstuvo antes de puntuar (nombra algo ausente)
            if top["id"] in r["notas"]:
                logit, salto = r["notas"][top["id"]]
            else:
                logit = rerank_pairs(rer, [(q["query"], top["rer_text"])])[0]
                salto = logit - r["med"]
            notas.append(logit)
            saltos.append(salto)
        nota, salto = sum(notas) / len(notas), sum(saltos) / len(saltos)
        if rerank_accepts(rer, nota, salto) and nota > mejor_nota:
            mejor, mejor_nota = p, nota
    return mejor


def ask(root: Path, query: str, limit: int = 3, max_chars: int = ASK_MAX_CHARS, alts: list[str] | None = None) -> dict:
    """Flujo real de `mem.py ask`: una busqueda y el pasaje del primer resultado. `alts` son reformulaciones de la
    misma pregunta (--alt): solo se prueban si la original se abstiene, con el mismo umbral y sin perder sus
    entidades; si la original nombra algo que la memoria no tiene, no se prueban."""
    t0 = time.perf_counter()
    with Ctx(root) as ctx:
        out = ask_ctx(ctx, query, limit, max_chars, alts)
    log_query(root, "ask", query, len(out["ids"]), (time.perf_counter() - t0) * 1000.0, out["meta"]["capa"])
    return out


def ask_ctx(ctx: Ctx, query: str, limit: int = 3, max_chars: int = ASK_MAX_CHARS, alts: list[str] | None = None) -> dict:
    """`ask` sobre un contexto ya abierto, sin registro de consultas (lo reutiliza el MCP)."""
    alts = [a for a in dict.fromkeys((a or "").strip() for a in alts or []) if a and a != query.strip()][:ASK_MAX_ALTS]
    pick = _ask_pick(ctx, query, limit, max_chars)
    # Cascada: la original manda; las reformulaciones solo cuentan si se abstiene (0 ms extra si contesta).
    if alts and pick["top"] is None and not pick["ausentes"]:
        picks = [pick] + [dict(_ask_pick(ctx, a, limit, max_chars, guard=pick["exigidas"]), alt=i)
                          for i, a in enumerate(alts, 1)]
        mejor = _alt_por_media(ctx, picks)
        if mejor is not None:
            pick = mejor
        else:
            pick["meta"]["abstencion"] = f"{pick['meta'].get('abstencion') or 'sin resultados'} (y {len(alts)} reformulaciones)"
    pick["meta"].pop("_rer", None)
    pick["meta"].pop("_gris", None)
    if pick.get("alt"):
        pick["meta"]["alt"] = pick["alt"]
        pick["meta"]["consulta"] = pick["query"]
    original = query
    query, res, meta, top, passage = pick["query"], pick["res"], pick["meta"], pick["top"], pick["passage"]
    if top is not None and premisa_desmentida(original, top.get("pasaje_puente") or passage):
        # La memoria dice que lo que da por hecho la pregunta no existe: no es una respuesta al dato pedido
        # (cuenta como abstencion), pero se ensena la frase que lo desmiente con su id.
        meta["abstencion"] = "la memoria desmiente la premisa de la pregunta"
        out = {"texto": f"[PREMISA DESMENTIDA] [{top['id']}] {top['title']}: {passage}", "top": None, "ids": [],
               "resultados": [], "pasaje": "", "meta": meta, "relacionados": [], "sin_resultados": True,
               "estado": "premisa_desmentida", "banda": "NO CONSTA", "candidatos": [], "texto_zona_gris": "",
               "desmiente": {"id": top["id"], "file": top["file"], "title": top["title"], "pasaje": passage}}
    elif top is None:
        # La abstencion no cambia (top None, texto "Sin resultados."): la zona gris va aparte, para que el
        # agente la verifique y para que las medidas de precision sigan siendo las del motor solo.
        todos = [{"id": c["id"], "file": c["file"], "title": c["title"], "section": c["section"], "pasaje": p,
                  "score": round(float(c.get("score_sem", 0.0)), 3)} for c, p in pick.get("gris") or []]
        cands, extra = todos[:ZONA_GRIS_MAX], todos[ZONA_GRIS_MAX:]
        zona = "\n".join([ZONA_GRIS_AVISO] + [
            f"{i}. [{z['id']}] {z['title']}" + (f" › {z['section']}" if z["section"] and z["section"] != z["title"]
                                               else "") + f": {z['pasaje']}" for i, z in enumerate(cands, 1)])
        # El motivo generico (umbral, sin candidatos) no le dice nada al agente: queda en meta, no en el texto.
        motivo = meta.get("abstencion", "")
        motivo = "" if motivo.startswith(("candidatos por debajo del umbral", "sin candidatos")) else motivo
        out = {"texto": "Sin resultados." + (f" ({motivo})" if motivo else ""),
               "top": None, "ids": [], "resultados": [], "pasaje": "", "meta": meta, "relacionados": [],
               "sin_resultados": True, "estado": "zona_gris" if cands else "sin_resultados",
               "banda": "VERIFICA" if cands else "NO CONSTA",
               "candidatos": cands, "texto_zona_gris": zona if cands else ""}
        if extra:
            out["candidatos_medir"] = extra  # solo con ZONA_GRIS_MEDIR (evaluar.py): fuera del texto
    else:
        i = next(k for k, c in enumerate(res["cands"]) if c is top)
        order = [top] + res["cands"][:i] + res["cands"][i + 1:]
        results = [res["results"][i]] + res["results"][:i] + res["results"][i + 1:]
        sec = top["section"] if top["section"] and top["section"] != top["title"] else ""
        sec = "" if sec and passage.startswith(f"{sec}: ") else sec  # ya va delante del pasaje
        head = (f"[{top['id']}] {top['title']}" + (f" › {sec}" if sec else "") + _flags(top, ctx)
                + (f" (vía {top['via']})" if top.get("via") else ""))
        # Tres bandas: FIRME (nota alta o via exacta) va limpia, sin las ids alternativas; VERIFICA (nota media +
        # salto) lo dice delante y conserva las alternativas para que el agente compruebe.
        firme = bool(top.get("firme", True))
        others = [] if firme else [c["id"] for c in order[1:]]
        texto = ("" if firme else "[VERIFICA] ") + f"{head}: {passage}" + (f" | +{', '.join(others)}" if others else "")
        rel = _related_ctx(ctx, top["id"]) if _has_links(ctx.conn) else []
        if rel:
            # Primero el vecino que cubre terminos de la consulta que faltan en el resultado principal.
            top_text = f"{top['title']} {top['description']} {top['section']} {top['body']}"
            missing = {t for t in (fold(x) for x in tokenize_query(query)) if not _unit_hits(top_text, {t})}
            gain: dict[str, int] = {}
            if missing:
                for r in rel:
                    row = ctx.conn.execute("SELECT title, description, section, body FROM docs WHERE id = ?",
                                           (r["id"],)).fetchone()
                    gain[r["id"]] = _unit_hits(" ".join(row), missing) if row else 0
                rel.sort(key=lambda r: -gain[r["id"]])
            rel = rel[:3]
            # En FIRME solo si un vecino trae palabras de la consulta que faltan en la respuesta.
            ver = [r for r in rel[:2] if not firme or gain.get(r["id"], 0) > 0]
            if ver:
                texto += " | rel: " + ", ".join(f"{r['id']} ({r['titulo']})" for r in ver)
        out = {"texto": texto, "cabecera": head, "top": results[0], "ids": [c["id"] for c in order],
               "resultados": results, "pasaje": passage, "seccion": top["section"], "meta": meta,
               "relacionados": rel, "sin_resultados": False, "estado": "respuesta",
               "banda": "FIRME" if firme else "VERIFICA", "candidatos": [],
               "texto_zona_gris": ""}
    if TRAZA:
        meta["traza"] = _traza(pick, out)
    return out


def _traza(pick: dict, out: dict) -> dict:
    """Solo para medir (TRAZA): por que via salio la respuesta y con que trozo y linea del reranker."""
    top, meta = pick["top"], pick["meta"]
    if out["estado"] == "premisa_desmentida":
        ruta = "premisa"
    elif top is None:
        ruta = "abstencion"
    elif meta.get("ruta") == "codigo":
        ruta = "codigo"
    elif pick.get("alt"):
        ruta = "alt"
    elif top.get("vigente"):
        ruta = "vigente"
    elif top.get("exacto"):
        ruta = "exacto"
    elif top.get("cita"):
        ruta = "cita"
    elif top.get("origen") in ("enlace", "ruta"):
        ruta = top["origen"]
    elif meta.get("reserva"):
        ruta = "reserva"
    else:
        ruta = "reranker" if "rer_text" in top else "lexica"
    foco = (pick.get("focos") or {}).get(id(top), "") if top is not None else ""
    return {"ruta": ruta, "motivo": meta.get("abstencion", ""),
            "firme": top.get("firme") if top is not None else None,
            "rer_text": (top or {}).get("rer_text", ""), "linea_elegida": foco or pick["passage"],
            "top_id": (top or {}).get("id"),
            "top_texto": f"{top.get('title', '')} {top.get('section', '')} {top.get('body', '')}" if top is not None else "",
            "umbrales": meta.get("traza_umbrales"), "candidatos": meta.get("traza_candidatos") or []}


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
    for did, title, section, body in ctx.conn.execute(
            "SELECT id, title, section, body FROM docs WHERE status != 'overturned' AND body LIKE '%premisa falsa%'"):
        lineas = (body or "").splitlines()
        preguntas = [_norm_pregunta(_tras_dos_puntos(l)) for l in lineas if _PREMISA_RE.match(fold(l))]
        correcciones = [_tras_dos_puntos(l) for l in lineas if _CORRECCION_RE.match(fold(l))]
        if q in preguntas and len(correcciones) == 1 and correcciones[0]:
            hallados.setdefault(correcciones[0], {"id": did, "title": title, "section": section,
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


# =====================================================================
# REGISTRO DE CONSULTAS (privado: sin texto literal salvo opt-in)
# =====================================================================
LOG_MAX_BYTES = 1024 * 1024


def _query_hash(query: str) -> str:
    return hashlib.sha256(" ".join(fold(query).split()).encode("utf-8")).hexdigest()[:12]


def log_query(root: Path, cmd: str, query: str, hits: int, elapsed_ms: float, capa: str = "") -> None:
    if os.environ.get("MEM_NO_LOG") == "1":
        return
    try:
        log_path = mem_dir(root) / "query.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        cfg = load_config(root)
        _migrate_query_log(log_path, cfg)
        text = ""
        if cfg.get("log_consultas_texto") is True:
            text = re.sub(r"[\t\r\n]+", " ", query).strip()[:200]
        ts = time.strftime("%Y-%m-%d %H:%M:%S")
        line = f"v2\t{ts}\t{cmd}\t{hits}\t{elapsed_ms:.1f}\t{capa}\t{len(query)}\t{_query_hash(query)}\t{text}\n"
        with open(log_path, "a", encoding="utf-8", newline="\n") as f:
            f.write(line)
    except OSError:
        pass


def _migrate_query_log(log_path: Path, cfg: dict) -> None:
    """Rota el log si crece y quita el texto literal de lineas antiguas (formato v1)."""
    if not log_path.exists():
        return
    size = log_path.stat().st_size
    with open(log_path, "r", encoding="utf-8", errors="replace") as fh:
        first = fh.readline()
    if first.startswith("v2\t") and size <= LOG_MAX_BYTES:
        return
    keep_text = cfg.get("log_consultas_texto") is True
    out = []
    for line in read_text(log_path).splitlines():
        parts = line.split("\t")
        if parts and parts[0] == "v2":
            out.append(line)
        elif len(parts) >= 5:
            q = parts[4]
            out.append("\t".join(["v2", parts[0], parts[1], parts[2], parts[3], "", str(len(q)), _query_hash(q),
                                  q if keep_text else ""]))
    write_atomic(log_path, "\n".join(out[-5000:]) + ("\n" if out else ""))


def stats_report(root: Path) -> str:
    log_path = mem_dir(root) / "query.log"
    if not log_path.exists():
        return "Sin consultas registradas todavia en memoria/.mem/query.log."
    _migrate_query_log(log_path, load_config(root))
    by_cmd: dict[str, dict] = {}
    zero: dict[str, list] = {}
    capas: dict[str, int] = {}
    total = 0
    total_ms = 0.0
    for l in read_text(log_path).splitlines():
        parts = l.split("\t")
        if len(parts) < 9 or parts[0] != "v2":
            continue
        cmd = parts[2]
        try:
            hits, ms = int(parts[3]), float(parts[4])
        except ValueError:
            continue
        total += 1
        total_ms += ms
        st = by_cmd.setdefault(cmd, {"total": 0, "zeros": 0, "ms": 0.0})
        st["total"] += 1
        st["ms"] += ms
        if parts[5]:
            capas[parts[5]] = capas.get(parts[5], 0) + 1
        if hits == 0:
            st["zeros"] += 1
            if cmd in ("search", "ask"):
                z = zero.setdefault(parts[7], [0, parts[8]])
                z[0] += 1
    if total == 0:
        return "Sin consultas validas registradas."
    out = [f"Consultas registradas: {total} | Latencia media global: {total_ms / total:.1f} ms"]
    for cmd in ("ask", "search", "for-file"):
        if cmd in by_cmd:
            st = by_cmd[cmd]
            pct_z = 100.0 * st["zeros"] / max(1, st["total"])
            out.append(
                f"  - {cmd:8s}: {st['total']} consultas | con resultados: {100.0 - pct_z:.1f}% "
                f"| sin resultados: {st['zeros']} ({pct_z:.1f}%) | latencia: {st['ms'] / max(1, st['total']):.1f} ms"
            )
    if capas:
        out.append("  Capa que respondio: " + ", ".join(f"{k}={v}" for k, v in sorted(capas.items())))
    if zero:
        out.append("Consultas sin resultados (huella; el texto solo se guarda con log_consultas_texto=true):")
        for h, (n, txt) in sorted(zero.items(), key=lambda x: -x[1][0])[:10]:
            out.append(f"  - ({n}x) {txt or '#' + h}")
    return "\n".join(out)


# =====================================================================
# CONFIRMAR NOTAS, BUZON, ARRANQUE Y LINT
# =====================================================================
def confirm_note(root: Path, note_ref: str) -> str:
    """Renueva `confirmada:` solo en notas de memoria/notas o de extra_dirs."""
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
    head = git_cmd(get_code_repo(root_r, cfg), "rev-parse", "--short", "HEAD")
    with lock_for(root_r, "datos"):
        raw, bom = read_text_strict(target)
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
    return f"Confirmada {target.name} ({hoy}" + (f", commit {head}" if head else "") + ")."


def inbox_add(root: Path, agent: str, section: str, text: str) -> Path:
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


def check_code_drift(root: Path, max_commits: int = 5) -> list[str]:
    cfg = load_config(root)
    code_repo = get_code_repo(root, cfg)
    if not (code_repo / ".git").exists():
        return []
    estados = list((root / "memoria").glob("estado*.md"))
    if not estados:
        return []
    since_ts = max(int(f.stat().st_mtime) for f in estados) + 120
    out = git_cmd(code_repo, "log", f"--since=@{since_ts}", f"-n{max_commits}", "--pretty=format:%h %ad %s",
                  "--date=short", "--", ".", ":(exclude)memoria")
    return [line.strip() for line in out.splitlines() if line.strip()] if out else []


def _porcelain_paths(line: str) -> list[str]:
    """Rutas de una linea de `git status --porcelain` (git_cmd quita el espacio inicial de la primera)."""
    m = re.match(r"^\s*\S{1,2}\s+(.+)$", line)
    if not m:
        return []
    return [p.strip().strip('"') for p in m.group(1).split(" -> ") if p.strip()]


def check_uncommitted_changes(root: Path, max_files: int = 5) -> dict:
    cfg = load_config(root)
    code_repo = get_code_repo(root, cfg)
    if not (code_repo / ".git").exists():
        return {"total": 0, "archivos": []}
    archivos = []
    for line in git_cmd(code_repo, "status", "--porcelain").splitlines():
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
    drift = check_code_drift(root, max_commits=4)
    if drift:
        avisos.append("Commits de codigo posteriores a memoria/estado.md (revisar si el estado se quedo atras):\n"
                      + "\n".join(f"  - {c}" for c in drift))
    unc = check_uncommitted_changes(root, max_files=5)
    if unc["total"]:
        resto = unc["total"] - len(unc["archivos"])
        lista = ", ".join(unc["archivos"]) + (f" +{resto} mas" if resto else "")
        avisos.append(f"Cambios sin commit fuera de memoria/: {unc['total']} archivo(s) ({lista})")
    conf = conflict_files(root)
    if conf:
        avisos.append(f"{len(conf)} archivo(s) en conflicto con la nube en memoria/.mem/conflictos "
                      "(resuelve con: memori.py nube resolver)")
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
    raw, bad = read_decisions_raw(root)
    if bad:
        avisos.append(f"decisiones.jsonl tiene {len(bad)} linea(s) corrupta(s) que se ignoran (lineas {', '.join(map(str, bad[:5]))})")
    _, info = resolve_decisions(raw)
    for old, news in info["forks"].items():
        avisos.append(f"la decision {old} esta sustituida por varias a la vez (bifurcacion): {', '.join(news)}")
    conf = conflict_files(root)
    if conf:
        avisos.append(f"{len(conf)} archivo(s) en conflicto con la nube en memoria/.mem/conflictos (resuelve con: memori.py nube resolver)")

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
    return avisos


# =====================================================================
# NUBE: marca duradera de pendientes y llamada a memori.py
# =====================================================================
def cloud_pending_path(root: Path) -> Path:
    return mem_dir(root) / "nube-pendiente"


def mark_cloud_pending(root: Path) -> None:
    write_atomic(cloud_pending_path(root), json.dumps({"ts": time.time(), "n": secrets.token_hex(4)}) + "\n")


def _cloud_configured() -> bool:
    return (Path.home() / ".memori" / "nube.json").exists() or bool(
        os.environ.get("MEMORI_GH_REPO") or os.environ.get("MEMORI_R2_ENDPOINT")
    )


def _memori_py() -> Path | None:
    cands = []
    if os.environ.get("MEMORI_HOME"):
        cands.append(Path(os.environ["MEMORI_HOME"]) / "memori.py")
    cands.append(Path.home() / "memori" / "memori.py")
    return next((c for c in cands if c.exists()), None)


def trigger_cloud_sync(root: Path, direction: str) -> str:
    """push: deja marca duradera y lanza un proceso desacoplado que consolida ediciones.
    pull: sincrono con plazo; el plazo se comprueba antes de tocar archivos locales."""
    if os.environ.get("MEM_NO_AUTO_SYNC") == "1" or not _cloud_configured():
        return ""
    if load_config(root).get("nube") is False:  # interruptor por proyecto en .mem-config.json
        return ""
    memori_py = _memori_py()
    if memori_py is None:
        return ""
    base = [sys.executable, str(memori_py), "nube", "sync", "--carpeta", str(root), "--silencioso"]
    if direction == "pull":
        try:
            r = subprocess.run(base + ["--direccion", "pull", "--plazo", "5"], capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=20)
            return (r.stdout or "").strip()
        except subprocess.TimeoutExpired:
            return "[AVISO SYNC] La nube no respondio a tiempo; se reintentara en la siguiente sincronizacion."
        except OSError:
            return ""
    try:
        mark_cloud_pending(root)
        # Si ya hay un trabajador subiendo este proyecto, vera la marca: no se lanza otro proceso.
        worker = lock_for(root, "nube-trabajador")
        if not worker.acquire(timeout=0):
            return ""
        worker.release()
        kwargs: dict = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, "stdin": subprocess.DEVNULL}
        if os.name == "nt":
            kwargs["creationflags"] = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
        else:
            kwargs["start_new_session"] = True
        subprocess.Popen(base + ["--direccion", "push", "--consolidar", "8"], **kwargs)
    except OSError:
        pass
    return ""


def _read_sync_state(root: Path) -> dict:
    p = mem_dir(root) / "nube-sync.json"
    if not p.exists():
        return {}
    try:
        data = json.loads(read_text(p))
        return data if isinstance(data, dict) else {"_error": "estado de sincronizacion danado"}
    except (OSError, json.JSONDecodeError):
        return {"_error": "estado de sincronizacion danado"}


def status_report(root: Path) -> dict:
    root = root.resolve()
    cfg = load_config(root)
    info = build_index(root)
    with Ctx(root, index=False) as ctx:
        kinds = dict(ctx.conn.execute("SELECT kind, COUNT(*) FROM docs GROUP BY kind").fetchall())
        gen = _generation(ctx.conn)
    raw, bad = read_decisions_raw(root)
    _, dinfo = resolve_decisions(raw)
    sem_spec = _pick(cfg, "MEM_EMBEDDER", "embedder", SEM_MODELS, None)
    rer_spec = _pick(cfg, "MEM_RERANKER", "reranker", RERANK_MODELS, 6)
    # Que los archivos esten no basta: se cargan para saber si de verdad funcionan.
    # Si ya cargaron bien con estos mismos archivos y versiones no se repite la carga (~1 s cada uno).
    if sem_spec and not _carga_verificada(sem_spec) and get_semantic_ctx(cfg) is None and sem_spec[0] in _LOAD_ERRORS:
        sem_spec = None
    if rer_spec and not _carga_verificada(rer_spec) and get_reranker_ctx(cfg) is None and rer_spec[0] in _LOAD_ERRORS:
        rer_spec = None
    sync = _read_sync_state(root)
    return {
        "motor": MOTOR_VERSION,
        "indice": {"documentos": info["total_docs"], "por_tipo": kinds, "generacion": gen},
        "capa_semantica": {
            "desactivada": os.environ.get("MEM_NO_SEMANTIC") == "1",
            "embedder": sem_spec[0] if sem_spec else None,
            "reranker": rer_spec[0] if rer_spec else None,
            "licencia_reranker": rer_spec[5] if rer_spec else None,
            "errores_carga": dict(_LOAD_ERRORS),
        },
        "decisiones": {"lineas_corruptas": bad, "bifurcaciones": dinfo["forks"]},
        "extra_dirs_problemas": info.get("problemas", []),
        "nube": {
            "desactivada": cfg.get("nube") is False,
            # Con la nube apagada no se sube nada: no hay nada pendiente aunque quede la marca antigua.
            "pendiente_subir": cfg.get("nube") is not False and cloud_pending_path(root).exists(),
            "remote_id": cfg.get("remote_id"),
            "ultimo_ok": sync.get("ultimo_ok"),
            "ultimo_error": sync.get("ultimo_error"),
            "conflictos": conflict_files(root),
            "estado_danado": bool(sync.get("_error")),
        },
    }


# =====================================================================
# CLI
# =====================================================================
def _hook_path_is_memory(root: Path, fp: str) -> bool:
    """True si el archivo editado es de memoria (acepta rutas absolutas y relativas)."""
    if not fp:
        return True
    p = Path(fp.replace("\\", "/"))
    if not p.is_absolute():
        p = root / p
    try:
        p = p.resolve()
    except OSError:
        return False
    root_r = root.resolve()
    if p in (root_r / "AGENTS.md", root_r / "CLAUDE.md"):
        return True
    if is_within(p, root_r / "memoria"):
        return True
    return any(is_within(p, d) for _, d in resolve_extra_dirs(root_r, load_config(root_r))[0])


def _cmd_hook(root: Path, cmd: str) -> None:
    if cmd == "session-start":
        avisos = _run_startup(root)["avisos"]
        if avisos:
            print("AVISO MEMORIA:\n" + "\n".join(avisos))
    elif cmd == "pre-compact":
        trigger_cloud_sync(root, "push")
        print(
            "AVISO MEMORIA (antes de compactar): si tomaste una decision guardala con "
            "`python memoria/mem.py decide ...`, y si cambio el estado actualiza `memoria/estado.md` "
            "(o `inbox-add` si trabajas en paralelo)."
        )
    elif cmd == "hook-check":
        try:
            # El agente manda JSON en UTF-8; la codificacion local de Windows romperia rutas con tildes.
            raw = sys.stdin.buffer.read().decode("utf-8-sig", errors="replace") if not sys.stdin.isatty() else ""
            payload = json.loads(raw) if raw.strip() else {}
        except (OSError, ValueError, AttributeError):
            payload = {}
        ti = payload.get("tool_input") or {} if isinstance(payload, dict) else {}
        fp = ti.get("file_path") or ti.get("path") or "" if isinstance(ti, dict) else ""
        if not _hook_path_is_memory(root, str(fp)):
            return
        avisos = lint_project(root, fast=True)
        trigger_cloud_sync(root, "push")
        if avisos:  # se imprime al final: stdout debe llevar un unico objeto JSON
            _print_post_tool_context(
                "AVISO MEMORIA: el vigilante de memoria/ ha encontrado esto tras la ultima edicion:\n"
                + "\n".join(f"- {a}" for a in avisos[:6])
            )


def _print_post_tool_context(text: str) -> None:
    """PostToolUse solo hace llegar al agente el campo additionalContext de un JSON en stdout."""
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": text}}))


def main() -> None:
    parser = argparse.ArgumentParser(description=f"Motor de memoria memori {MOTOR_VERSION}")
    parser.add_argument("--root", type=Path, default=None)
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_idx = sub.add_parser("index")
    p_idx.add_argument("--force", action="store_true")
    p_idx.add_argument("--vectores", action="store_true", help="Precalcula los vectores de la capa semantica")
    p_s = sub.add_parser("search")
    p_s.add_argument("query")
    p_s.add_argument("--limit", type=int, default=5)
    p_s.add_argument("--include-overturned", action="store_true")
    p_s.add_argument("--json", action="store_true")
    p_e = sub.add_parser("expand")
    p_e.add_argument("id")
    p_e.add_argument("--query", default="", help="Devuelve solo el pasaje relevante a esta consulta")
    p_e.add_argument("--max-chars", type=int, default=0)
    p_ask = sub.add_parser("ask")
    p_ask.add_argument("query")
    p_ask.add_argument("--limit", type=int, default=3)
    p_ask.add_argument("--max-chars", type=int, default=ASK_MAX_CHARS)
    p_ask.add_argument("--json", action="store_true")
    p_ask.add_argument("--alt", action="append", default=[],
                       help="Reformulacion de la misma pregunta (repetible): solo se usa si la original no encuentra nada")
    p_rel = sub.add_parser("relacionados")
    p_rel.add_argument("id")
    p_rel.add_argument("--saltos", type=int, choices=(1, 2), default=1)
    p_rel.add_argument("--limit", type=int, default=8)
    p_rel.add_argument("--include-overturned", action="store_true")
    p_rel.add_argument("--json", action="store_true")
    sub.add_parser("confirm").add_argument("nota", help="Nota de memoria/notas o de extra_dirs a confirmar")
    sub.add_parser("migrate-decisions")
    p_d = sub.add_parser("decide")
    p_d.add_argument("--title", required=True)
    p_d.add_argument("--decision", required=True)
    p_d.add_argument("--discarded", default="")
    p_d.add_argument("--why", default="")
    p_d.add_argument("--paths", nargs="*", default=[])
    p_sup = sub.add_parser("supersede")
    p_sup.add_argument("old_id")
    p_sup.add_argument("--title", required=True)
    p_sup.add_argument("--decision", required=True)
    p_sup.add_argument("--discarded", default="")
    p_sup.add_argument("--why", default="")
    p_sup.add_argument("--paths", nargs="*", default=[])
    for p_dec in (p_d, p_sup):
        p_dec.add_argument("--responde-a", default="",
                           help="Preguntas o alias con que se buscara (separados por |): ayudan a encontrarla con otras palabras")
    p_in = sub.add_parser("inbox-add")
    p_in.add_argument("--agent", required=True)
    p_in.add_argument("--section", default="General")
    p_in.add_argument("--text", required=True)
    sub.add_parser("inbox-flush")
    sub.add_parser("boot")
    p_l = sub.add_parser("lint")
    p_l.add_argument("--fast", action="store_true")
    p_l.add_argument("--json", action="store_true")
    p_ff = sub.add_parser("for-file")
    p_ff.add_argument("path")
    p_ff.add_argument("--limit", type=int, default=5)
    p_ff.add_argument("--include-overturned", action="store_true")
    p_ff.add_argument("--json", action="store_true")
    sub.add_parser("stats")
    sub.add_parser("estado").add_argument("--json", action="store_true")
    sub.add_parser("lecciones-repetidas")
    p_arr = sub.add_parser("arranque", help="Sincroniza, avisa y muestra estado y lecciones al empezar")
    p_arr.add_argument("--solo-avisos", action="store_true")
    p_arr.add_argument("--json", action="store_true")
    for hook in ("session-start", "pre-compact", "hook-check"):
        sub.add_parser(hook)
    p_wk = sub.add_parser("_semantic-worker")
    p_wk.add_argument("--idle", type=float, default=_WORKER_IDLE_DEFAULT)
    p_wk.add_argument("--stop", action="store_true")

    args = parser.parse_args()
    if args.cmd == "_semantic-worker":
        if args.stop:
            stopped = _stop_semantic_worker()
            print("Worker semantico detenido." if stopped else "No habia worker semantico activo.")
        else:
            _run_semantic_worker(idle_s=args.idle)
        return
    root = find_project_root(args.root)

    if args.cmd in ("session-start", "pre-compact", "hook-check"):
        try:
            _cmd_hook(root, args.cmd)
        except Exception as exc:  # un hook nunca debe romper la sesion del agente
            msg = f"AVISO MEMORIA: el hook {args.cmd} fallo ({type(exc).__name__}: {exc})."
            if args.cmd == "hook-check":
                _print_post_tool_context(msg)
            else:
                print(msg)
        sys.exit(0)

    try:
        _dispatch(root, args)
    except (DecisionError, CodificacionError, FileNotFoundError, PermissionError, TimeoutError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(2)


def _dispatch(root: Path, args) -> None:
    if args.cmd == "index":
        info = build_index(root, force=args.force, vectores=args.vectores)
        if args.vectores and not info["vectores"]["modelo"]:
            info["vectores"] = "capa semantica no instalada"
        print(json.dumps(info, ensure_ascii=False))
    elif args.cmd in ("search", "for-file"):
        if args.cmd == "search":
            res = search_docs(root, args.query, limit=args.limit, include_overturned=args.include_overturned)
        else:
            res = for_file_docs(root, args.path, limit=args.limit, include_overturned=args.include_overturned)
        print(json.dumps(res, ensure_ascii=False, indent=2) if args.json else format_search_output(res))
    elif args.cmd == "ask":
        out = ask(root, args.query, limit=args.limit, max_chars=args.max_chars, alts=args.alt)
        if args.json:
            print(json.dumps(out, ensure_ascii=False, indent=2))
        else:
            print(out["texto"] + (f"\n{out['texto_zona_gris']}" if out.get("texto_zona_gris") else ""))
    elif args.cmd == "expand":
        print(expand_doc(root, args.id, query=args.query, max_chars=args.max_chars))
    elif args.cmd == "relacionados":
        with Ctx(root) as ctx:
            c, err = get_doc(ctx, args.id)
            rel = _related_ctx(ctx, args.id, args.saltos, args.limit, args.include_overturned) if c else []
        if c is None:
            print(f"ERROR: {err}", file=sys.stderr)
            sys.exit(2)
        if args.json:
            print(json.dumps(rel, ensure_ascii=False, indent=2))
        elif not rel:
            print(f"Sin relacionados para {c['id']}.")
        else:
            for r in rel:
                via = f" vía {r['via']}" if r["via"] else ""
                anulada = " [ANULADA]" if r["estado"] in OVERTURNED_STATUSES else ""
                print(f"{'  ' * (r['salto'] - 1)}{r['dir']} [{r['id']}] {r['titulo']}{anulada}{via}")
    elif args.cmd == "stats":
        print(stats_report(root))
    elif args.cmd == "estado":
        rep = status_report(root)
        if args.json:
            print(json.dumps(rep, ensure_ascii=False, indent=2))
        else:
            n = rep["nube"]
            cs = rep["capa_semantica"]
            print(f"Motor {rep['motor']} | {rep['indice']['documentos']} documentos indexados")
            print(f"Capa semantica: {cs['embedder'] or 'no instalada'} + {cs['reranker'] or 'sin reranker'}"
                  + (f" (licencia {cs['licencia_reranker']})" if cs["licencia_reranker"] else ""))
            for modelo, err in cs["errores_carga"].items():
                print(f"ERROR: el modelo {modelo} esta instalado pero no carga: {err}")
            if n["desactivada"]:
                print('Nube: DESACTIVADA en este proyecto ("nube": false en memoria/.mem-config.json); no se sube ni se baja nada')
            else:
                print(f"Nube: id {n['remote_id'] or 'sin vincular'} | pendiente de subir: {'si' if n['pendiente_subir'] else 'no'}"
                      f" | ultimo ok: {n['ultimo_ok'] or '-'} | conflictos: {len(n['conflictos'])}")
                if n["ultimo_error"]:
                    print(f"Ultimo error de nube: {n['ultimo_error']}")
            for p in rep["extra_dirs_problemas"]:
                print(f"Aviso: {p}")
    elif args.cmd == "arranque":
        res = _run_startup(root)  # primero: pull e inbox pueden cambiar estado.md antes de leerlo
        avisos = res["avisos"]
        if args.solo_avisos and not args.json:
            print("AVISO MEMORIA:\n" + "\n".join(avisos) if avisos else "OK: memoria al dia.")
            return
        textos = {}
        for nombre in ("estado", "lecciones"):
            f = root / "memoria" / f"{nombre}.md"
            textos[nombre] = read_text(f) if f.exists() else ""
        if args.json:
            print(json.dumps({"avisos": avisos, "drift_commits": res["drift_commits"],
                              "uncommitted": res["uncommitted"], "conflictos": res["conflictos"], **textos},
                             ensure_ascii=False, indent=2))
            return
        print("AVISO MEMORIA:\n" + "\n".join(avisos) if avisos else "OK: memoria al dia (sin conflictos ni avisos).")
        for nombre, txt in textos.items():
            print(f"\n===== memoria/{nombre}.md =====\n{txt.rstrip()}")
    elif args.cmd == "lecciones-repetidas":
        reps = find_repeated_lessons(root)
        if not reps:
            print("Sin lecciones repetidas detectadas en memoria/lecciones.md.")
            return
        print(f"Detectado(s) {len(reps)} grupo(s) de lecciones repetidas (candidatas a candado o .automejora/):")
        for idx, g in enumerate(reps, 1):
            print(f"\n  [{idx}] ({g['count']}x)")
            for l in g["lines"]:
                print(f"      {l}")
        print("\nSiguiente paso (candado antes que texto):")
        print("  - Proyecto de codigo: anade test/linter/hook que lo bloquee.")
        print("  - Texto o regla general: python ~/memori/automejora/automejora.py desde-leccion . "
              "--texto \"<leccion>\" --prohibir \"...\" --entrada \"...\" --criterio \"...\"")
    elif args.cmd == "confirm":
        print(confirm_note(root, args.nota))
        trigger_cloud_sync(root, "push")
    elif args.cmd == "migrate-decisions":
        st = migrate_decisions_md(root)
        print(f"Migracion: {st['nuevas']} nuevas, {st['ya_existian']} ya existian, "
              f"{st['marcadas_superadas']} marcadas como superadas (de {st['total_md']} en decisiones.md).")
        for d in st["descartadas"]:
            print(f"Descartada por id repetido (revisala a mano): {d}")
        if st["nuevas"] or st["marcadas_superadas"]:
            trigger_cloud_sync(root, "push")
    elif args.cmd in ("decide", "supersede"):
        rec = add_decision(root, args.title, args.decision, args.discarded, args.why, args.paths,
                           supersedes=getattr(args, "old_id", ""), responde_a=args.responde_a)
        verb = f"Sustituida {rec['supersedes']} ->" if rec["supersedes"] else "Guardada"
        print(f"{verb} {rec['id']}: {rec['title']}")
        trigger_cloud_sync(root, "push")
    elif args.cmd == "inbox-add":
        print(f"Aviso guardado en {inbox_add(root, args.agent, args.section, args.text).name}")
    elif args.cmd == "inbox-flush":
        n = inbox_flush(root)
        print(f"Integrados {n} avisos en estado.md")
        if n:
            trigger_cloud_sync(root, "push")
    elif args.cmd == "boot":
        print(json.dumps(boot_check(root), ensure_ascii=False, indent=2))
    elif args.cmd == "lint":
        avisos = lint_project(root, fast=args.fast)
        if args.json:
            print(json.dumps({"ok": not avisos, "avisos": avisos}, ensure_ascii=False, indent=2))
        elif not avisos:
            print("OK: 0 avisos")
        else:
            for a in avisos:
                print(f"- {a}")
        sys.exit(1 if avisos else 0)


if __name__ == "__main__":
    main()
