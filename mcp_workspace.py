"""Acceso seguro a la memoria de un proyecto para el servidor MCP de certeza (solo biblioteca estandar).

Frontera de datos:
- Solo se sirven fuentes de `memoria/`: estado*.md, lecciones.md, pendientes.md, decisiones.jsonl, notas/*.md
  (y notas/MEMORY.md como descripciones) y documentos de texto o .docx bajo memoria/documentos/.
  Nunca AGENTS.md, extra_dirs, .git, .mem, ocultos, scripts ni destinos de enlaces.
- Apertura segura: cada componente se comprueba sin seguir enlaces (symlinks, junctions y reparse points de
  nombre), se rechazan nombres reservados, ADS, ocultos, archivos especiales y con varios enlaces duros, y se
  leen, escanean e indexan los mismos bytes del mismo descriptor.
- Una fuente con algo que parece una clave sale entera de la proyeccion.
- Indice privado SQLite `:memory:` por proyecto: las lecturas no crean .mem, -wal, -shm ni registros. La unica
  escritura de una lectura es la linea de memoria/.mem/accesos.jsonl, y la hace el transporte (mcp_accesos.py).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import stat
import time
from pathlib import Path

import mcp_accesos

MAX_TEXTO = 5 * 1024 * 1024
MAX_BINARIO = 20 * 1024 * 1024
MAX_ARCHIVOS = 2000
MAX_CARPETAS = 500
MAX_TOTAL = 64 * 1024 * 1024
MAX_CONFIG = 64 * 1024
REVISION_COMPLETA_S = 30.0
DOC_TEXTO = frozenset({".md", ".txt", ".csv", ".tsv"})
DOC_BINARIO = frozenset({".docx"})  # unico binario con tope de descompresion propio en el motor
CFG_PERMITIDA = ("synonyms", "embedder", "reranker", "pulso_privado")
RECURSOS = {
    "certeza://project/estado": ("estado", "memoria/estado.md", 4 * 1024),
    "certeza://project/lecciones": ("lecciones", "memoria/lecciones.md", 3 * 1024),
}
_RESERVADOS = frozenset({"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)),
                         *(f"LPT{i}" for i in range(1, 10)), "CONIN$", "CONOUT$"})
_NAME_SURROGATE = 0x20000000  # bit de los reparse points que redirigen a otro nombre (symlink, junction...)
ALIAS_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")


class Denegado(Exception):
    """Operacion fuera de la frontera. `code` es un codigo generico sin datos del archivo."""

    def __init__(self, code: str, detalle: str = ""):
        super().__init__(code)
        self.code = code
        self.detalle = detalle


class Cancelado(Exception):
    pass


# ---------------------------------------------------------------------
# Rutas y apertura segura
# ---------------------------------------------------------------------
def _boveda() -> Path:
    return Path.home() / ".certeza"


def _misma(a: Path | str, b: Path | str) -> bool:
    return os.path.normcase(os.path.abspath(str(a))) == os.path.normcase(os.path.abspath(str(b)))


def nombre_valido(nombre: str) -> bool:
    if not nombre or nombre in (".", "..") or nombre.startswith((".", "~$")):
        return False
    if any(c in nombre for c in '<>:"/\\|?*') or any(ord(c) < 32 for c in nombre):
        return False  # ":" tambien cierra la puerta a los flujos alternativos (ADS) de NTFS
    if nombre.endswith((" ", ".")):
        return False  # Windows los recorta y dos nombres distintos acabarian en el mismo archivo
    return nombre.split(".", 1)[0].upper() not in _RESERVADOS


def _es_enlace(st: os.stat_result) -> bool:
    if stat.S_ISLNK(st.st_mode):
        return True
    return bool(getattr(st, "st_reparse_tag", 0) & _NAME_SURROGATE)


def validar_raiz(ruta: str) -> Path:
    """Raiz de proyecto dada por el operador: absoluta, local, existente y con memoria/ real."""
    if not ruta or not os.path.isabs(ruta):
        raise Denegado("ROOT_INVALID", "la carpeta debe ser una ruta absoluta")
    if ruta.startswith(("\\\\", "//")):
        raise Denegado("ROOT_INVALID", "no se admiten rutas UNC ni de dispositivo")
    try:
        root = Path(ruta).resolve(strict=True)
    except OSError:
        raise Denegado("ROOT_INVALID", "la carpeta no existe") from None
    if not root.is_dir():
        raise Denegado("ROOT_INVALID", "no es una carpeta")
    boveda = _boveda()
    if _misma(root, boveda) or str(os.path.normcase(root)).startswith(os.path.normcase(str(boveda)) + os.sep):
        raise Denegado("ROOT_INVALID", "la carpeta de credenciales de certeza no es un proyecto")
    _dir_seguro(root / "memoria")
    return root


def _dir_seguro(p: Path) -> os.stat_result:
    try:
        st = os.lstat(p)
    except OSError:
        raise Denegado("NOT_FOUND") from None
    if _es_enlace(st) or not stat.S_ISDIR(st.st_mode):
        raise Denegado("UNSAFE_PATH")
    return st


def _componentes(root: Path, rel: str) -> list[str]:
    partes = rel.split("/")
    if not partes or partes[0] != "memoria" or any(not nombre_valido(x) for x in partes):
        raise Denegado("UNSAFE_PATH")
    return partes


def _identidad(st: os.stat_result) -> tuple:
    return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns)


def leer_seguro(root: Path, rel: str, max_bytes: int) -> tuple[bytes, tuple]:
    """Lee una fuente sin seguir enlaces y devuelve (bytes, identidad del objeto leido)."""
    partes = _componentes(root, rel)
    destino = root.joinpath(*partes)
    if _misma(destino, _boveda() / "nube.json"):
        raise Denegado("UNSAFE_PATH")
    if os.name != "nt":
        return _leer_posix(root, partes, max_bytes)
    dirs = [root.joinpath(*partes[:i]) for i in range(1, len(partes))]
    antes = [(_dir_seguro(d).st_dev, os.lstat(d).st_ino) for d in dirs]
    try:
        st = os.lstat(destino)
    except OSError:
        raise Denegado("NOT_FOUND") from None
    _archivo_aceptable(st, max_bytes)
    fd = os.open(destino, os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOINHERIT", 0))
    try:
        abierto = os.fstat(fd)
        if (abierto.st_dev, abierto.st_ino) != (st.st_dev, st.st_ino):
            raise Denegado("UNSAFE_PATH")  # lo abierto no es lo comprobado: se sustituyo entre medias
        if not _misma(_ruta_final(fd), destino):
            raise Denegado("UNSAFE_PATH")  # un componente se cambio por una union y se restauro despues
        _archivo_aceptable(abierto, max_bytes)
        data = _leer_fd(fd, max_bytes)
    finally:
        os.close(fd)
    despues = [(_dir_seguro(d).st_dev, os.lstat(d).st_ino) for d in dirs]
    if antes != despues:
        raise Denegado("UNSAFE_PATH")
    return data, _identidad(abierto)


def _ruta_final(fd: int) -> str:
    """Ruta real del archivo abierto segun Windows (resuelve uniones y enlaces de todos los componentes)."""
    import ctypes
    import msvcrt

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.GetFinalPathNameByHandleW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32]
    k32.GetFinalPathNameByHandleW.restype = ctypes.c_uint32
    buf = ctypes.create_unicode_buffer(32768)
    n = k32.GetFinalPathNameByHandleW(msvcrt.get_osfhandle(fd), buf, len(buf), 0)
    if not n or n >= len(buf):
        raise Denegado("UNSAFE_PATH")
    ruta = buf.value
    if ruta.startswith("\\\\?\\UNC\\"):
        raise Denegado("UNSAFE_PATH")
    return ruta[4:] if ruta.startswith("\\\\?\\") else ruta


def _leer_posix(root: Path, partes: list[str], max_bytes: int) -> tuple[bytes, tuple]:
    flags_dir = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
    fd_dir = os.open(root, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_CLOEXEC", 0))
    try:
        for comp in partes[:-1]:
            try:
                nuevo = os.open(comp, flags_dir, dir_fd=fd_dir)
            except OSError:
                raise Denegado("UNSAFE_PATH") from None
            os.close(fd_dir)
            fd_dir = nuevo
        try:
            fd = os.open(partes[-1], os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
                         | getattr(os, "O_CLOEXEC", 0), dir_fd=fd_dir)
        except FileNotFoundError:
            raise Denegado("NOT_FOUND") from None
        except OSError:
            raise Denegado("UNSAFE_PATH") from None
    finally:
        os.close(fd_dir)
    try:
        st = os.fstat(fd)
        _archivo_aceptable(st, max_bytes)
        return _leer_fd(fd, max_bytes), _identidad(st)
    finally:
        os.close(fd)


def _archivo_aceptable(st: os.stat_result, max_bytes: int) -> None:
    if _es_enlace(st) or not stat.S_ISREG(st.st_mode):
        raise Denegado("UNSAFE_PATH")
    if st.st_nlink > 1:
        raise Denegado("UNSAFE_PATH")  # con varios enlaces duros, el mismo contenido vive tambien fuera
    if st.st_size > max_bytes:
        raise Denegado("INDEX_LIMIT")


def _leer_fd(fd: int, max_bytes: int) -> bytes:
    trozos, total = [], 0
    while True:
        b = os.read(fd, 1 << 20)
        if not b:
            break
        total += len(b)
        if total > max_bytes:
            raise Denegado("INDEX_LIMIT")
        trozos.append(b)
    return b"".join(trozos)


# ---------------------------------------------------------------------
# Inventario de fuentes permitidas
# ---------------------------------------------------------------------
def _tipo_raiz_memoria(nombre: str) -> str | None:
    if nombre == "decisiones.jsonl":
        return "decision"
    if nombre == "lecciones.md":
        return "leccion"
    if nombre == "pendientes.md":
        return "pendiente"
    if nombre.startswith("estado") and nombre.endswith(".md"):
        return "estado"
    return None


def _lstat_archivo(p: Path) -> os.stat_result | None:
    try:
        st = os.lstat(p)
    except OSError:
        return None
    if _es_enlace(st) or not stat.S_ISREG(st.st_mode) or st.st_nlink > 1:
        return None
    return st


def listar_fuentes(root: Path) -> dict[str, tuple[str, tuple]]:
    """rel -> (tipo, identidad). Incluye notas/MEMORY.md con tipo `memory`. Sin seguir enlaces."""
    mem = root / "memoria"
    _dir_seguro(mem)
    out: dict[str, tuple[str, tuple]] = {}

    def anadir(rel: str, p: Path, tipo: str) -> None:
        st = _lstat_archivo(p)
        if st is not None:
            out[rel] = (tipo, _identidad(st))
            if len(out) > MAX_ARCHIVOS:
                raise Denegado("INDEX_LIMIT")

    with os.scandir(mem) as it:
        entradas = sorted(it, key=lambda e: e.name)
    for e in entradas:
        if not nombre_valido(e.name):
            continue
        tipo = _tipo_raiz_memoria(e.name)
        if tipo:
            anadir(f"memoria/{e.name}", Path(e.path), tipo)
    notas = mem / "notas"
    if _es_dir_real(notas):
        with os.scandir(notas) as it:
            for e in sorted(it, key=lambda e: e.name):
                if nombre_valido(e.name) and e.name.lower().endswith(".md"):
                    anadir(f"memoria/notas/{e.name}", Path(e.path), "memory" if e.name == "MEMORY.md" else "nota")
    docs = mem / "documentos"
    if _es_dir_real(docs):
        pila = [(docs, "memoria/documentos")]
        carpetas = 0
        while pila:
            d, rel_d = pila.pop()
            carpetas += 1
            if carpetas > MAX_CARPETAS:
                raise Denegado("INDEX_LIMIT")
            with os.scandir(d) as it:
                for e in sorted(it, key=lambda e: e.name):
                    if not nombre_valido(e.name):
                        continue
                    p = Path(e.path)
                    if _es_dir_real(p):
                        pila.append((p, f"{rel_d}/{e.name}"))
                    elif Path(e.name).suffix.lower() in DOC_TEXTO | DOC_BINARIO:
                        anadir(f"{rel_d}/{e.name}", p, "doc")
    return out


def _es_dir_real(p: Path) -> bool:
    try:
        st = os.lstat(p)
    except OSError:
        return False
    return stat.S_ISDIR(st.st_mode) and not _es_enlace(st)


def _decodificar(raw: bytes) -> str:
    """Igual que federacion._leer_texto_seguro. Con BOM UTF-16 decodifica UTF-16. Si no, prueba UTF-8 con o sin BOM,
    cp1252 y UTF-16 sin BOM, y al final UTF-8 con reemplazo. El UTF-16 sin BOM va tras cp1252 para no leer binarios como texto."""
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16", errors="replace")
    for enc in ("utf-8-sig", "cp1252", "utf-16"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def leer_config(root: Path, claves: tuple = CFG_PERMITIDA) -> dict:
    """Solo las claves de .mem-config.json que necesita la busqueda (o las `claves` pedidas, como `capas`); el
    archivo nunca se devuelve.
    Es oculto: se abre aparte, por su nombre exacto, con las mismas comprobaciones de identidad."""
    try:
        _dir_seguro(root / "memoria")
    except Denegado:
        return {}
    p = root / "memoria" / ".mem-config.json"
    if not os.path.lexists(p):
        return {}
    # Existe pero no se puede leer o no es valido: `_corrupto`, para que pulso lo trate como privado (fail-closed).
    roto = {"_corrupto": True}
    st = _lstat_archivo(p)
    if st is None or st.st_size > MAX_CONFIG:
        return roto
    try:
        fd = os.open(p, os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
                     | getattr(os, "O_NONBLOCK", 0))
    except OSError:
        return roto
    try:
        abierto = os.fstat(fd)
        if (abierto.st_dev, abierto.st_ino) != (st.st_dev, st.st_ino) or not stat.S_ISREG(abierto.st_mode):
            return roto
        raw = _leer_fd(fd, MAX_CONFIG)
    except Denegado:
        return roto
    finally:
        os.close(fd)
    try:
        cfg = json.loads(_decodificar(raw))
    except (ValueError, RecursionError):
        return roto
    if not isinstance(cfg, dict):
        return roto
    return {k: cfg[k] for k in claves if k in cfg}


# ---------------------------------------------------------------------
# Proyeccion privada (vive en el proceso hijo, junto al motor)
# ---------------------------------------------------------------------
class Proyeccion:
    """Indice SQLite :memory: de un proyecto autorizado, al dia antes de cada consulta."""

    def __init__(self, root: Path, alias: str, motor, reloj=time.monotonic):
        self.root = root
        self.alias = alias
        self.motor = motor
        self.reloj = reloj
        self.conn = sqlite3.connect(":memory:", isolation_level=None)
        self.conn.execute("PRAGMA temp_store=MEMORY")
        motor.ensure_schema(self.conn)
        self.cfg: dict = {}
        self.fuentes: dict[str, tuple] = {}  # rel -> (tipo, identidad, sha256)
        self.excluidas: dict[str, tuple] = {}  # rel -> identidad (con secretos o ilegibles)
        self.memory: tuple = (None, "", {})  # (identidad, sha, descripciones)
        self.ultima_completa = None
        self.ctx = None
        self.cancelar = lambda: False

    def _comprobar(self) -> None:
        if self.cancelar():
            raise Cancelado()

    def contexto(self):
        if self.ctx is None or self.ctx.cfg != self.cfg:
            self.ctx = self.motor.Ctx(self.root, conn=self.conn, cfg=self.cfg, db_key=f"mcp:{self.root}")
        return self.ctx

    def _secretos(self, texto: str) -> bool:
        return bool(self.motor.secret_lines(texto.replace("\x00", "")))

    def refrescar(self) -> int:
        """Coteja identidad, tamano y mtime_ns; relee y compara SHA-256 solo lo que cambia (y todo cada 30 s,
        por si una edicion conservo tamano y fecha). Devuelve cuantos archivos cambiaron en el indice."""
        ahora = self.reloj()
        completa = self.ultima_completa is None or ahora - self.ultima_completa >= REVISION_COMPLETA_S
        self.cfg = leer_config(self.root)
        actuales = listar_fuentes(self.root)
        total = sum(ident[2] for _, ident in actuales.values())
        if total > MAX_TOTAL:
            raise Denegado("INDEX_LIMIT")
        mem_rel = "memoria/notas/MEMORY.md"
        memory_cambio = False
        if mem_rel in actuales:
            ident = actuales.pop(mem_rel)[1]
            if completa or ident != self.memory[0]:
                try:
                    data, ident = leer_seguro(self.root, mem_rel, MAX_TEXTO)
                    texto = self.motor.decode_text(data)
                    sha = hashlib.sha256(data).hexdigest()
                    descs = {} if self._secretos(texto) else self.motor.parse_memory_md(texto)
                except Denegado:
                    sha, descs = "", {}
                except OSError:
                    sha = None  # bloqueado por otro proceso: se conserva lo indexado y se reintenta
                if sha is not None:
                    memory_cambio = sha != self.memory[1]
                    self.memory = (ident, sha, descs)
        elif self.memory[1]:
            self.memory, memory_cambio = (None, "", {}), True
        cambios, borradas = [], []
        for rel, (tipo, ident) in actuales.items():
            self._comprobar()
            previa = self.fuentes.get(rel)
            relee_nota = memory_cambio and tipo == "nota"
            if not completa and not relee_nota:
                if previa is not None and previa[1] == ident:
                    continue
                if previa is None and self.excluidas.get(rel) == ident:
                    continue
            limite = MAX_BINARIO if Path(rel).suffix.lower() in DOC_BINARIO else MAX_TEXTO
            try:
                data, ident = leer_seguro(self.root, rel, limite)
            except Denegado:
                self.excluidas[rel] = ident
                if previa is not None:
                    borradas.append(rel)
                    del self.fuentes[rel]
                continue
            except OSError:
                continue  # bloqueado por otro proceso: si estaba indexado se conserva, y si es nuevo se omite hasta la siguiente pasada
            sha = hashlib.sha256(data).hexdigest()
            if previa is not None and previa[2] == sha and not relee_nota:
                self.fuentes[rel] = (tipo, ident, sha)
                continue
            if self._secretos(self._texto_de(rel, data)):
                self.excluidas[rel] = ident
                if previa is not None:
                    borradas.append(rel)
                    del self.fuentes[rel]
                continue
            self.excluidas.pop(rel, None)
            self.fuentes[rel] = (tipo, ident, sha)
            cambios.append((rel, tipo, data, sha, ident[3], ident[2]))
        for rel in list(self.fuentes):
            if rel not in actuales:
                borradas.append(rel)
                del self.fuentes[rel]
        for rel in list(self.excluidas):
            if rel not in actuales:
                del self.excluidas[rel]
        if completa:
            self.ultima_completa = ahora
        if cambios or borradas:
            self._comprobar()
            self.motor.index_verified(self.conn, self.root, cambios, borradas, self.memory[2])
        return len(cambios) + len(borradas)

    def _texto_de(self, rel: str, data: bytes) -> str:
        if Path(rel).suffix.lower() in DOC_BINARIO:
            try:
                secciones, _ = self.motor._extract_doc_sections(Path(rel), data)
            except Exception:
                return ""
            return "\n".join(f"{t}\n{c}" for t, c in secciones)
        return self.motor.decode_text(data)

    def decisiones_crudas(self) -> list[dict]:
        """Registros de decisiones.jsonl de los mismos bytes indexados (apertura segura); vacio si cambio."""
        rel = "memoria/decisiones.jsonl"
        if rel not in self.fuentes:
            return []
        try:
            data, _ = leer_seguro(self.root, rel, MAX_TEXTO)
        except (Denegado, OSError):
            return []
        if hashlib.sha256(data).hexdigest() != self.fuentes[rel][2]:
            return []
        return self.motor._parse_jsonl_text(self.motor.decode_text(data))

    def citas_vigentes(self, ids: list[str]) -> bool:
        """Relee los archivos de las citas y comprueba que siguen siendo los bytes indexados."""
        for did in ids:
            row = self.conn.execute("SELECT file FROM docs WHERE id = ?", (did,)).fetchone()
            if row is None or row[0] not in self.fuentes:
                return False
            rel = row[0]
            limite = MAX_BINARIO if Path(rel).suffix.lower() in DOC_BINARIO else MAX_TEXTO
            try:
                data, _ = leer_seguro(self.root, rel, limite)
            except Denegado:
                return False
            if hashlib.sha256(data).hexdigest() != self.fuentes[rel][2]:
                return False
        return True

    def cerrar(self) -> None:
        self.conn.close()


# ---------------------------------------------------------------------
# Recursos, pulso y escritura
# ---------------------------------------------------------------------
def leer_recurso(root: Path, uri: str, motor) -> str:
    if uri not in RECURSOS:
        raise Denegado("NOT_FOUND")
    _, rel, tope = RECURSOS[uri]
    data, _ = leer_seguro(root, rel, MAX_TEXTO)
    texto = motor.decode_text(data).replace("\r\n", "\n").replace("\r", "\n")
    if motor.secret_lines(texto.replace("\x00", "")):
        raise Denegado("SECRET_BLOCKED")
    raw = texto.encode("utf-8")
    if len(raw) > tope:
        texto = raw[:tope].decode("utf-8", errors="ignore").rstrip() + "\n[…]"
    return texto


def recursos_legibles(root: Path, motor) -> list[dict]:
    out = []
    for uri, (nombre, _, _) in RECURSOS.items():
        try:
            leer_recurso(root, uri, motor)
        except Denegado:
            continue
        out.append({"uri": uri, "name": nombre, "mimeType": "text/markdown"})
    return out


def pulso_alias(root: Path, alias: str, motor, federacion) -> str:
    """Una linea `alias (fecha): resumen | Siguiente: ...` sin rutas ni remote_id y con `pulso_privado`."""
    fuentes = listar_fuentes(root)
    act = {"decisiones": 0, "notas": sum(1 for t, _ in fuentes.values() if t == "nota"), "lecciones": 0}
    textos = {}
    for rel, (tipo, _) in sorted(fuentes.items()):
        if tipo not in ("estado", "decision", "leccion"):
            continue
        try:
            data, _ = leer_seguro(root, rel, MAX_TEXTO)
        except Denegado:
            continue
        texto = motor.decode_text(data)
        if motor.secret_lines(texto.replace("\x00", "")):
            continue
        if tipo == "decision":
            act["decisiones"] = sum(1 for l in texto.splitlines() if l.strip())
        elif tipo == "leccion":
            act["lecciones"] = sum(1 for l in texto.splitlines() if l.lstrip().startswith("- "))
        else:
            textos[rel] = texto
    reales = [r for r in sorted(textos, key=lambda r: (r != "memoria/estado.md", r))
              if federacion._estado_tiene_contenido(textos[r])]
    elegido = "memoria/estado.md" if ("memoria/estado.md" in reales or not reales) else reales[0]
    if elegido not in textos:
        return f"{alias}: sin estado legible"
    cfg = leer_config(root)
    privado = cfg.get("pulso_privado") is True or bool(cfg.get("_corrupto"))
    fecha, resumen, siguiente = federacion.resumen_estado(textos[elegido], privado, act)
    linea = f"{alias}" + (f" ({fecha})" if fecha else "") + f": {resumen or 'sin resumen en estado.md'}"
    return linea + (f" | Siguiente: {siguiente}" if siguiente else "")


def decidir(root: Path, motor, titulo: str, decision: str, motivo: str, clave: str, lock_timeout: float,
            agente: str = "") -> dict:
    """Commit idempotente en decisiones.jsonl con el mismo candado `datos` que la CLI, sin Git ni reindexado.
    Lo escrito por MCP entra en cuarentena con procedencia `canal: mcp` y, como `agente`, el clientInfo saneado
    (autodeclarado por el cliente: no prueba quien escribe; si parece una clave, se omite)."""
    if motor.secret_lines("\n".join((titulo, decision, motivo, clave))):
        raise Denegado("SECRET_BLOCKED")
    agente = mcp_accesos.sanear_cliente({"name": agente}) if isinstance(agente, str) else ""
    if agente and motor.secret_lines(agente):
        agente = ""
    mem = root / "memoria"
    _dir_seguro(mem)
    for nombre in ("decisiones.jsonl", "decisiones-indice.md"):
        p = mem / nombre
        if os.path.lexists(p):
            st = os.lstat(p)
            if _es_enlace(st) or not stat.S_ISREG(st.st_mode) or st.st_nlink > 1:
                raise Denegado("UNSAFE_PATH")
    if os.path.lexists(mem / ".mem"):
        _dir_seguro(mem / ".mem")
    try:
        return motor.add_decision(root, titulo, decision, why=motivo, reindex=False, clave=clave, git=False,
                                  lock_timeout=lock_timeout, procedencia={"canal": "mcp", "agente": agente},
                                  confianza="cuarentena")
    except motor.ClaveEnConflicto:
        raise Denegado("KEY_CONFLICT") from None
    except (motor.DatosInvalidos, motor.CodificacionError):
        raise Denegado("DATA_INVALID") from None
    except TimeoutError:
        raise Denegado("BUSY") from None
