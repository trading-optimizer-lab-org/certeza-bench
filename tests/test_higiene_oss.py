"""Higiene para publicar el repositorio: ningun archivo puede llevar rutas personales ni nombres reales.

Los nombres prohibidos (personas, clientes, proyectos privados y cuentas) se guardan como huellas
SHA-256 de cada palabra: asi este test no publica la misma lista que intenta proteger.
"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
EXCLUIR = {"memoria", ".git", "__pycache__", ".pytest_cache", ".ruff_cache", ".benchmarks",
           ".venv", "venv", "build", "dist", "node_modules", "target"}
HUELLAS = {
    "1b2fc9341a16ae4e30082965", "0064936a2dbe669830728b4a", "4021de6902bc4b487f85abf5",
    "5513778b4b76688bb7853f88", "df59c257785d70706a411e70", "f823ff30d70782d2f0d22ff3",
    "4ea7ea4917057a1fcbb3bffd", "9dcdf704e8821b50dfc4c762", "4a87c5c0cce0a235de9dd356",
    "4a86dfba5d5d0dd046379ae5", "07d046d5fac12b3f82daf503",
}
RUTA_PERSONAL = re.compile(r"[A-Za-z]:[\\/]+Users[\\/]+HP\b|/c/Users/+HP\b", re.IGNORECASE)
PALABRA = re.compile(r"[^\W_]+(?:[-_][^\W_]+)*")


def _huella(palabra: str) -> str:
    return hashlib.sha256(palabra.encode("utf-8")).hexdigest()[:24]


def _archivos() -> list[Path]:
    out = []
    for p in RAIZ.rglob("*"):
        rel = p.relative_to(RAIZ).parts
        if p.is_file() and not any(parte in EXCLUIR or parte.endswith(".egg-info") for parte in rel):
            out.append(p)
    return out


def _hallazgos(texto: str, cache: dict[str, bool], huellas: set[str] = HUELLAS) -> set[str]:
    malos = set()
    for m in PALABRA.finditer(texto):
        palabra = m.group(0).lower().replace("_", "-")
        for cand in (palabra, *palabra.split("-")):
            if cand not in cache:
                cache[cand] = _huella(cand) in huellas
            if cache[cand]:
                malos.add(cand)
    return malos


def test_las_huellas_detectan_palabras_sueltas_y_compuestas():
    huellas = {_huella("zarzamora"), _huella("perfil-oculto")}
    assert _hallazgos("Hola Zarzamora_PLUS y zarzamora+", {}, huellas) == {"zarzamora"}
    assert _hallazgos("ver PERFIL_OCULTO/notas", {}, huellas) == {"perfil-oculto"}
    assert _hallazgos("zarzamoral y perfil", {}, huellas) == set()
    assert RUTA_PERSONAL.search("C:" + "\\Users\\" + "HP\\certeza")
    assert not RUTA_PERSONAL.search("C:\\Users\\tu-usuario\\certeza")


def test_repositorio_sin_datos_personales():
    cache: dict[str, bool] = {}
    problemas = []
    for p in _archivos():
        try:
            texto = p.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        rel = p.relative_to(RAIZ).as_posix()
        if RUTA_PERSONAL.search(texto):
            problemas.append(f"{rel}: ruta personal")
        malos = _hallazgos(texto, cache)
        if malos:
            problemas.append(f"{rel}: {len(malos)} nombre(s) real(es) prohibido(s)")
    assert not problemas, "\n".join(problemas)
