"""Registro de accesos de cada espacio (F31 en el servidor): `tenants/<uuid>/accesos.jsonl`.

Una linea JSON por peticion autenticada: hora ISO (UTC), operacion, canal (`rest` o `mcp`), identidad autenticada
(`clave:<id>` o `jwt:<sub>`), cliente autodeclarado (saneado y marcado como no fiable), resultado, milisegundos y la
huella SHA-256 de los argumentos. Nunca el texto de una consulta, de una ruta ni del contenido de una nota: solo
huellas, que permiten contar repeticiones y casar un acceso con un archivo sin guardar lo que decia.

Lo escribe el proceso principal (un hilo aparte por peticion): un candado de hilos y una sola escritura en modo
append por linea. Al pasar de TOPE_BYTES se rota a `accesos.1.jsonl` (una generacion). Un fallo nunca rompe la API.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
from pathlib import Path

NOMBRE = "accesos.jsonl"
ROTADO = "accesos.1.jsonl"
TOPE_BYTES = 8 * 1024 * 1024
CODIGO_RE = re.compile(r"^[A-Z][A-Z_]{1,31}$")
_HILOS = threading.Lock()


def huella(obj) -> str:
    """SHA-256 (hex completo) de unos bytes o del JSON canonico de un objeto."""
    if isinstance(obj, (bytes, bytearray)):
        datos = bytes(obj)
    else:
        datos = json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                           default=lambda b: {"sha256": hashlib.sha256(b).hexdigest()} if isinstance(
                               b, (bytes, bytearray)) else str(b)).encode("utf-8", "surrogatepass")
    return hashlib.sha256(datos).hexdigest()


def codigo(resultado: str) -> str:
    """`ok` o un codigo de error estable; cualquier otra cosa queda como `ERROR` (nunca texto libre)."""
    resultado = str(resultado or "")
    return resultado if resultado == "ok" or CODIGO_RE.match(resultado) else "ERROR"


def entrada(operacion: str, canal: str, identidad: str, resultado: str, args, ms: float, cliente: str = "") -> dict:
    return {"ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "operacion": str(operacion)[:64],
            "canal": canal, "identidad": str(identidad)[:200], "cliente": str(cliente or "")[:64],
            "cliente_fiable": False, "resultado": codigo(resultado), "huella": huella(args),
            "ms": round(max(0.0, ms), 1)}


def ruta(raiz_datos: Path | str, espacio: str) -> Path:
    return Path(raiz_datos) / "tenants" / espacio / NOMBRE


def registrar(raiz_datos: Path | str, espacio: str, reg: dict) -> bool:
    """Anade una linea al registro del espacio. Devuelve False (sin lanzar) si no se pudo."""
    linea = (json.dumps(reg, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
    p = ruta(raiz_datos, espacio)
    try:
        if not p.parent.is_dir() or p.parent.is_symlink():
            return False
        with _HILOS:
            try:
                if p.stat().st_size > TOPE_BYTES:
                    os.replace(p, p.with_name(ROTADO))
            except FileNotFoundError:
                pass
            flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
            fd = os.open(p, flags, 0o600)
            try:
                vista = memoryview(linea)
                while vista:
                    vista = vista[os.write(fd, vista):]
            finally:
                os.close(fd)
        return True
    except OSError:
        return False


def leer(raiz_datos: Path | str, espacio: str) -> list[dict]:
    """Lineas del registro actual (para pruebas y para la herramienta de administracion)."""
    p = ruta(raiz_datos, espacio)
    if not p.is_file():
        return []
    out = []
    for linea in p.read_text(encoding="utf-8").splitlines():
        try:
            out.append(json.loads(linea))
        except ValueError:
            continue
    return out
