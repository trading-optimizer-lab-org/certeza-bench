"""Lectura segura de los orígenes que se importan (archivo, carpeta o zip). Nada se extrae a disco: los archivos se
leen en memoria después de validar el origen entero. Rechaza rutas peligrosas, enlaces simbólicos, compresiones
sospechosas y tamaños o números de archivos por encima de los topes.
"""
from __future__ import annotations

import re
import stat
import zipfile
import zlib
from pathlib import Path

from ingesta import IngestaError

MAX_BYTES = 50 * 1024 * 1024
MAX_ARCHIVOS = 500
MAX_RATIO = 100
MIN_RATIO_BYTES = 1024 * 1024
_UNIDAD = re.compile(r"^[A-Za-z]:")


class ImportacionError(IngestaError):
    """Origen rechazado por seguridad o por formato. Se explica al usuario sin traza."""


def _ruta_segura(nombre: str) -> str:
    n = nombre.replace("\\", "/")
    if n.startswith("/") or _UNIDAD.match(n) or ".." in n.split("/") or "\x00" in n:
        raise ImportacionError(f"Ruta peligrosa dentro del origen: {nombre!r}")
    return n


def _leer_acotado(f, restante: int) -> bytes:
    out = bytearray()
    while True:
        bloque = f.read(65536)
        if not bloque:
            break
        out += bloque
        if len(out) > restante:
            raise ImportacionError(f"El origen descomprimido supera el tope de {MAX_BYTES // (1024 * 1024)} MB")
    return bytes(out)


def _leer_zip(ruta: Path) -> dict[str, bytes]:
    try:
        zf = zipfile.ZipFile(ruta)
    except zipfile.BadZipFile:
        raise ImportacionError(f"{ruta.name} no es un zip valido") from None
    with zf:
        infos = [i for i in zf.infolist() if not i.is_dir()]
        if len(infos) > MAX_ARCHIVOS:
            raise ImportacionError(f"El zip tiene mas de {MAX_ARCHIVOS} archivos")
        for info in infos:
            _ruta_segura(info.filename)
            if stat.S_ISLNK((info.external_attr >> 16) & 0xFFFF):
                raise ImportacionError(f"Enlace simbolico dentro del zip: {info.filename}")
        if sum(i.file_size for i in infos) > MAX_BYTES:
            raise ImportacionError(f"El zip descomprimido supera el tope de {MAX_BYTES // (1024 * 1024)} MB")
        out: dict[str, bytes] = {}
        restante = MAX_BYTES
        for info in infos:
            try:
                with zf.open(info) as f:
                    data = _leer_acotado(f, restante)
            except (RuntimeError, NotImplementedError, zipfile.BadZipFile, zlib.error, EOFError) as exc:
                raise ImportacionError(f"No se puede leer {info.filename} del zip: {exc}") from None
            restante -= len(data)
            if len(data) > MIN_RATIO_BYTES and len(data) > MAX_RATIO * max(info.compress_size, 1):
                raise ImportacionError(f"Compresion sospechosa en {info.filename} (posible bomba de compresion)")
            out[_ruta_segura(info.filename)] = data
    return out


def _leer_carpeta(carpeta: Path) -> dict[str, bytes]:
    out: dict[str, bytes] = {}
    total = 0
    for p in sorted(carpeta.rglob("*")):
        if p.is_symlink():
            raise ImportacionError(f"Enlace simbolico dentro de la carpeta: {p.name}")
        if not p.is_file():
            continue
        if len(out) >= MAX_ARCHIVOS:
            raise ImportacionError(f"La carpeta tiene mas de {MAX_ARCHIVOS} archivos")
        total += p.stat().st_size
        if total > MAX_BYTES:
            raise ImportacionError(f"La carpeta supera el tope de {MAX_BYTES // (1024 * 1024)} MB")
        out[p.relative_to(carpeta).as_posix()] = p.read_bytes()
    return out


def archivos_de(origen: Path) -> dict[str, bytes]:
    """Contenido de un origen como {ruta_relativa: bytes}. Un zip o una carpeta se recorren; un archivo suelto
    da una sola entrada con su nombre."""
    if origen.is_dir():
        return _leer_carpeta(origen)
    if origen.suffix.lower() == ".zip":
        return _leer_zip(origen)
    if origen.stat().st_size > MAX_BYTES:
        raise ImportacionError(f"{origen.name} supera el tope de {MAX_BYTES // (1024 * 1024)} MB")
    return {origen.name: origen.read_bytes()}
