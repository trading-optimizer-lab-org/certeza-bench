"""Validador estricto de rutas de certeza-app (solo biblioteca estandar).

Toda ruta que llega de la interfaz es relativa a `memoria/` y usa "/" como separador. Se rechaza, con un codigo
generico sin datos del archivo:
- `..`, `.` y componentes vacios; rutas absolutas, unidades de Windows (`C:`), UNC (`\\\\server\\share`) y
  prefijos de dispositivo (`\\\\?\\`, `\\\\.\\`); barras invertidas; caracteres nulos y de control;
- nombres reservados de Windows (CON, PRN, AUX, NUL, COM1..9, LPT1..9, tambien con extension) y los demas nombres
  que rechaza la frontera del MCP local (ocultos, `~$`, `<>:"|?*`, terminados en espacio o punto), y la forma de
  los alias cortos 8.3 de Windows (`~` seguido de cifra, como `DECISI~1.JSO`);
- cualquier enlace (symlink, junction o reparse point de nombre) en el camino, enlaces duros y archivos especiales,
  y como segunda barrera cualquier ruta cuyo destino real quede fuera de `memoria/`.

Las reglas de nombre incluyen todas las de `mcp_workspace.nombre_valido`; app/tests comprueba que no se separan.
"""
from __future__ import annotations

import os
import re
import stat
from pathlib import Path

MAX_RUTA = 1024
RESERVADOS = frozenset({"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$",
                        *(f"COM{i}" for i in (*range(1, 10), "¹", "²", "³")),
                        *(f"LPT{i}" for i in (*range(1, 10), "¹", "²", "³"))})
_NAME_SURROGATE = 0x20000000  # bit de los reparse points que redirigen a otro nombre (symlink, junction...)
_UNIDAD = re.compile(r"^[A-Za-z]:")
_ALIAS_CORTO = re.compile(r"~\d")


class RutaInvalida(ValueError):
    """Ruta fuera de la frontera. `codigo` no lleva datos del archivo: se puede registrar y devolver tal cual."""

    def __init__(self, codigo: str):
        super().__init__(codigo)
        self.codigo = codigo


def nombre_valido(nombre: str) -> bool:
    if not nombre or nombre in (".", "..") or nombre.startswith((".", "~$")):
        return False
    if any(c in nombre for c in '<>:"/\\|?*') or any(ord(c) < 32 or ord(c) == 127 for c in nombre):
        return False  # ":" tambien cierra la puerta a los flujos alternativos (ADS) de NTFS
    if nombre.endswith((" ", ".")):
        return False  # Windows los recorta y dos nombres distintos acabarian en el mismo archivo
    if _ALIAS_CORTO.search(nombre):
        return False  # forma de alias corto 8.3 (DECISI~1.JSO): en Windows abre otro archivo con otro nombre
    return not es_reservado(nombre)


def es_reservado(nombre: str) -> bool:
    return nombre.split(".", 1)[0].rstrip(" ").upper() in RESERVADOS


def normalizar(rel) -> str:
    """Comprueba la forma de una ruta relativa a memoria/ sin tocar el disco y la devuelve tal cual."""
    if not isinstance(rel, str) or not rel:
        raise RutaInvalida("RUTA_VACIA")
    if len(rel) > MAX_RUTA:
        raise RutaInvalida("RUTA_LARGA")
    if "\x00" in rel:
        raise RutaInvalida("RUTA_NULO")
    if rel.startswith(("\\\\?\\", "\\\\.\\", "//?/", "//./", "\\??\\")):
        raise RutaInvalida("RUTA_DISPOSITIVO")
    if rel.startswith(("\\\\", "//")):
        raise RutaInvalida("RUTA_UNC")
    if _UNIDAD.match(rel):
        raise RutaInvalida("RUTA_UNIDAD")
    if rel.startswith(("/", "\\")) or os.path.isabs(rel):
        raise RutaInvalida("RUTA_ABSOLUTA")
    if "\\" in rel:
        raise RutaInvalida("RUTA_SEPARADOR")
    for parte in rel.split("/"):
        if parte == "..":
            raise RutaInvalida("RUTA_SUBE")
        if parte in ("", "."):
            raise RutaInvalida("RUTA_COMPONENTE")
        if es_reservado(parte):
            raise RutaInvalida("RUTA_RESERVADA")
        if not nombre_valido(parte):
            raise RutaInvalida("RUTA_NOMBRE")
    return rel


def _es_enlace(st: os.stat_result) -> bool:
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_reparse_tag", 0) & _NAME_SURROGATE)


def _dentro(base: str, ruta: str) -> bool:
    base, ruta = os.path.normcase(base), os.path.normcase(ruta)
    try:
        return os.path.commonpath([base, ruta]) == base
    except ValueError:  # otra unidad
        return False


def resolver(memoria: Path, rel) -> Path:
    """Ruta absoluta dentro de `memoria` para `rel`. Los componentes que ya existen se comprueban sin seguir
    enlaces; los que faltan (una nota nueva) se admiten. No abre nada: quien escriba debe abrir sin seguir enlaces."""
    rel = normalizar(rel)
    memoria = Path(memoria)
    try:
        st = os.lstat(memoria)
    except OSError:
        raise RutaInvalida("SIN_MEMORIA") from None
    if _es_enlace(st) or not stat.S_ISDIR(st.st_mode):
        raise RutaInvalida("RUTA_ENLACE")
    actual = memoria
    for parte in rel.split("/"):
        actual = actual / parte
        try:
            st = os.lstat(actual)
        except (FileNotFoundError, NotADirectoryError):
            break
        except OSError:
            raise RutaInvalida("RUTA_ILEGIBLE") from None
        if _es_enlace(st):
            raise RutaInvalida("RUTA_ENLACE")
        if stat.S_ISREG(st.st_mode):
            if st.st_nlink > 1:
                raise RutaInvalida("RUTA_ENLACE_DURO")
        elif not stat.S_ISDIR(st.st_mode):
            raise RutaInvalida("RUTA_ESPECIAL")
    destino = memoria.joinpath(*rel.split("/"))
    if not _dentro(os.path.realpath(memoria), os.path.realpath(destino)):
        raise RutaInvalida("RUTA_FUERA")
    return destino


def validar_carpeta(ruta) -> Path:
    """Carpeta de proyecto que da quien lanza el proceso: absoluta, local, existente y con memoria/ real."""
    if not isinstance(ruta, str) or not ruta or "\x00" in ruta:
        raise RutaInvalida("CARPETA_INVALIDA")
    if ruta.startswith(("\\\\", "//")):
        raise RutaInvalida("CARPETA_UNC")
    if not os.path.isabs(ruta):
        raise RutaInvalida("CARPETA_RELATIVA")
    try:
        raiz = Path(ruta).resolve(strict=True)
    except (OSError, RuntimeError):
        raise RutaInvalida("CARPETA_NO_EXISTE") from None
    if not raiz.is_dir():
        raise RutaInvalida("CARPETA_NO_EXISTE")
    boveda = str(Path.home() / ".certeza")
    if _dentro(boveda, str(raiz)):
        raise RutaInvalida("CARPETA_BOVEDA")
    try:
        st = os.lstat(raiz / "memoria")
    except OSError:
        raise RutaInvalida("SIN_MEMORIA") from None
    if _es_enlace(st) or not stat.S_ISDIR(st.st_mode):
        raise RutaInvalida("SIN_MEMORIA")
    return raiz
