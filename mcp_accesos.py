"""Registro local de accesos del servidor MCP en memoria/.mem/accesos.jsonl (F31, solo biblioteca estandar).

Una linea JSON por llamada: hora ISO (UTC), herramienta, cliente autodeclarado (clientInfo saneado y marcado como no
fiable), resultado y huella SHA-256 de los argumentos. Nunca el texto de la consulta ni el de la respuesta.

Escritura: append de la linea entera con un solo write bajo un candado de proceso (hilos) y un candado del sistema
sobre el propio archivo (procesos: msvcrt.locking en Windows, fcntl.flock en POSIX). No sigue enlaces: memoria/,
memoria/.mem y el archivo tienen que ser carpetas y archivo regulares de verdad. Un fallo nunca rompe el servidor.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import threading
import time
import unicodedata
from pathlib import Path

NOMBRE = "accesos.jsonl"
CLIENTE_MAX = 64
CODIGO_RE = re.compile(r"^[A-Z][A-Z_]{1,31}$")
ESPERA_CANDADO_S = 5.0
_HILOS = threading.Lock()


def sanear_cliente(info) -> str:
    """`nombre/version` de un clientInfo (dato del cliente, no fiable): solo texto, sin caracteres de control ni de
    formato, espacios colapsados y como mucho CLIENTE_MAX caracteres. Vacio si no trae nada usable."""
    if not isinstance(info, dict):
        return ""
    partes = []
    for k in ("name", "version"):
        v = info.get(k)
        if isinstance(v, str):
            v = "".join(c if not unicodedata.category(c).startswith(("C", "Z")) else " " for c in v[:4 * CLIENTE_MAX])
            v = " ".join(v.split())
            if v:
                partes.append(v)
    return "/".join(partes)[:CLIENTE_MAX].strip()


def huella(obj) -> str:
    """SHA-256 (16 hex) del JSON canonico de los argumentos: permite contar repeticiones sin guardar el texto."""
    datos = json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8", "surrogatepass")
    return hashlib.sha256(datos).hexdigest()[:16]


def codigo_resultado(texto: str, es_error: bool) -> str:
    """`ok`, o el codigo del error (`ROOT_REQUIRED`, `INVALID_ARGUMENT`...) si el texto empieza por uno."""
    if not es_error:
        return "ok"
    cod = str(texto or "").split(":", 1)[0].strip()
    return cod if CODIGO_RE.match(cod) else "ERROR"


def entrada(herramienta: str, cliente: str, resultado: str, args, ms: float) -> dict:
    return {"ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "herramienta": str(herramienta)[:64],
            "cliente": cliente, "cliente_fiable": False, "resultado": resultado, "huella": huella(args),
            "ms": round(max(0.0, ms), 1)}


def _no_enlace(p: Path, dir_: bool) -> bool:
    try:
        st = os.lstat(p)
    except FileNotFoundError:
        return False
    if stat.S_ISLNK(st.st_mode) or getattr(st, "st_file_attributes", 0) & 0x400:  # FILE_ATTRIBUTE_REPARSE_POINT
        raise OSError("enlace")
    if dir_ and not stat.S_ISDIR(st.st_mode):
        raise OSError("no es carpeta")
    if not dir_ and (not stat.S_ISREG(st.st_mode) or st.st_nlink > 1):
        raise OSError("no es archivo regular")
    return True


def ruta(root: Path | str) -> Path:
    return Path(root) / "memoria" / ".mem" / NOMBRE


def _bloquear(fd: int) -> None:
    limite = time.monotonic() + ESPERA_CANDADO_S
    if os.name == "nt":
        import msvcrt

        os.lseek(fd, 0, os.SEEK_SET)
        while True:
            try:
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)  # byte 0, aunque el archivo este vacio
                return
            except OSError:
                if time.monotonic() >= limite:
                    raise
                time.sleep(0.005)
    else:
        import fcntl

        fcntl.flock(fd, fcntl.LOCK_EX)


def _soltar(fd: int) -> None:
    if os.name == "nt":
        import msvcrt

        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
    else:
        import fcntl

        fcntl.flock(fd, fcntl.LOCK_UN)


def registrar(root: Path | str, reg: dict) -> bool:
    """Anade una linea a memoria/.mem/accesos.jsonl del proyecto. Devuelve False (sin lanzar) si no se pudo."""
    linea = (json.dumps(reg, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
    mem = Path(root) / "memoria"
    try:
        if not _no_enlace(mem, True):
            return False
        carpeta = mem / ".mem"
        if not _no_enlace(carpeta, True):
            carpeta.mkdir(exist_ok=True)
            _no_enlace(carpeta, True)
        p = carpeta / NOMBRE
        _no_enlace(p, False)
        flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
        with _HILOS:
            fd = os.open(p, flags, 0o600)
            try:
                st = os.fstat(fd)
                if not stat.S_ISREG(st.st_mode) or st.st_nlink > 1:
                    return False
                _bloquear(fd)
                try:
                    os.lseek(fd, 0, os.SEEK_END)
                    vista = memoryview(linea)
                    while vista:
                        n = os.write(fd, vista)
                        vista = vista[n:]
                finally:
                    _soltar(fd)
            finally:
                os.close(fd)
        return True
    except OSError:
        return False
