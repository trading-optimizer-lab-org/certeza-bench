#!/usr/bin/env python3
"""Ensamblador determinista de plantilla/mem.py a partir de motor/ (estilo SQLite amalgamation).

Uso:
    python ensamblar_mem.py          # genera plantilla/mem.py y sincroniza memoria/
    python ensamblar_mem.py --check  # comprueba sin escribir (salida 0 si coincide byte a byte)
"""
from __future__ import annotations

import argparse
import ast
import os
import re
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parent
MOTOR_DIR = RAIZ / "motor"
PLANTILLA_MEM = RAIZ / "plantilla" / "mem.py"
PLANTILLA_LANZADOR = RAIZ / "plantilla" / "mem_lanzador.py"
MEMORIA_DIR = RAIZ / "memoria"
PYPROJECT = RAIZ / "pyproject.toml"

AVISO_GENERADO = (
    "# ARCHIVO GENERADO AUTOMATICAMENTE desde motor/ por ensamblar_mem.py — NO EDITAR A MANO.\n"
    "# Edita los modulos en motor/ y ejecuta: python ensamblar_mem.py\n"
)

# Orden exacto de ensamblado de los modulos cohesivos bajo motor/.
MODULOS: tuple[str, ...] = (
    "_cabecera.py",
    "util.py",
    "datos.py",
    "decisiones.py",
    "indice.py",
    "worker.py",
    "semantica.py",
    "busqueda.py",
    "pasaje.py",
    "expandir.py",
    "telemetria.py",
    "mantenimiento.py",
    "nube_hooks.py",
    "procedencia.py",
    "privacidad.py",
    "politica.py",
    "temporal.py",
    "capas.py",
    "recibo.py",
    "candados.py",
    "cli.py",
)

# Nombres de nivel superior que se repiten a proposito entre modulos de motor/: {nombre: modulos que lo definen}.
# Hoy no hay ninguno. Un nombre repetido entre dos modulos se pisa en silencio en plantilla/mem.py, asi que todo
# nombre nuevo repetido rompe el ensamblado salvo que se anada aqui con su motivo.
DUPLICADOS_PERMITIDOS: dict[str, frozenset[str]] = {}

_AUXILIARES_MOTOR = {"__init__.py", "_version.py"}
_VERSION_PROJECT_RE = re.compile(r'(?ms)^\[project\]\s.*?^version\s*=\s*"([^"]+)"')
_MOTOR_VERSION_RE = re.compile(r'(?m)^MOTOR_VERSION\s*=\s*"([^"]+)"')


def leer_version_pyproject(pyproject: Path = PYPROJECT) -> str:
    """Lee la version unica del proyecto desde pyproject.toml (compatible Python 3.10+)."""
    texto = pyproject.read_text(encoding="utf-8")
    try:
        import tomllib  # Python 3.11+

        data = tomllib.loads(texto)
        ver = str(data["project"]["version"]).strip()
        if ver:
            return ver
    except ModuleNotFoundError:
        pass
    m = _VERSION_PROJECT_RE.search(texto)
    if not m:
        raise ValueError(f"No se encontro [project].version en {pyproject}")
    return m.group(1).strip()


def leer_version_modulo(version_py: Path = MOTOR_DIR / "_version.py") -> str:
    texto = version_py.read_text(encoding="utf-8")
    m = re.search(r'(?m)^VERSION\s*=\s*"([^"]+)"', texto)
    if not m:
        raise ValueError(f"No se encontro VERSION en {version_py}")
    return m.group(1).strip()


def validar_modulos(motor_dir: Path = MOTOR_DIR) -> None:
    """Comprueba que todos los modulos declarados existen y que no hay .py huerfanos en motor/."""
    faltan = [m for m in MODULOS if not (motor_dir / m).is_file()]
    if faltan:
        raise FileNotFoundError(f"Faltan modulos en {motor_dir}: {', '.join(faltan)}")
    esperados = set(MODULOS) | _AUXILIARES_MOTOR
    huerfanos = sorted(p.name for p in motor_dir.glob("*.py") if p.name not in esperados)
    if huerfanos:
        raise ValueError(f"Modulos no registrados en ensamblar_mem.py: {', '.join(huerfanos)}")


def _nombres_destino(destino: ast.AST) -> list[str]:
    if isinstance(destino, ast.Name):
        return [destino.id]
    if isinstance(destino, (ast.Tuple, ast.List)):
        return [n for elt in destino.elts for n in _nombres_destino(elt)]
    if isinstance(destino, ast.Starred):
        return _nombres_destino(destino.value)
    return []


def nombres_nivel_superior(codigo: str, archivo: str = "<motor>") -> dict[str, int]:
    """Nombres que un modulo define a nivel superior ({nombre: primera linea}): def, class, asignaciones e imports,
    tambien dentro de if/try/for/while/with de nivel superior (no dentro de funciones ni clases)."""
    nombres: dict[str, int] = {}
    pendientes = list(ast.parse(codigo, filename=archivo).body)
    while pendientes:
        nodo = pendientes.pop(0)
        encontrados: list[str] = []
        if isinstance(nodo, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            encontrados = [nodo.name]
        elif isinstance(nodo, ast.Assign):
            encontrados = [n for t in nodo.targets for n in _nombres_destino(t)]
        elif isinstance(nodo, ast.AnnAssign):
            encontrados = _nombres_destino(nodo.target)
        elif isinstance(nodo, (ast.Import, ast.ImportFrom)):
            if not (isinstance(nodo, ast.ImportFrom) and nodo.module == "__future__"):
                encontrados = [(a.asname or a.name).split(".")[0] for a in nodo.names if a.name != "*"]
        elif isinstance(nodo, (ast.For, ast.AsyncFor)):
            encontrados = _nombres_destino(nodo.target)
        elif isinstance(nodo, (ast.With, ast.AsyncWith)):
            encontrados = [n for it in nodo.items if it.optional_vars for n in _nombres_destino(it.optional_vars)]
        for n in encontrados:
            nombres.setdefault(n, nodo.lineno)
        for campo in ("body", "orelse", "finalbody"):
            if not isinstance(nodo, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                pendientes.extend(getattr(nodo, campo, None) or [])
        for manejador in getattr(nodo, "handlers", None) or []:
            pendientes.extend(manejador.body)
    return nombres


def comprobar_nombres_repetidos(fuentes: list[tuple[str, str]]) -> None:
    """Falla si dos modulos de motor/ definen el mismo nombre de nivel superior (en plantilla/mem.py el ultimo
    pisaria al primero sin avisar), salvo los de DUPLICADOS_PERMITIDOS con exactamente esos modulos."""
    donde: dict[str, list[tuple[str, int]]] = {}
    for modulo, codigo in fuentes:
        for nombre, linea in nombres_nivel_superior(codigo, modulo).items():
            donde.setdefault(nombre, []).append((modulo, linea))
    choques = []
    for nombre, sitios in sorted(donde.items()):
        if len(sitios) < 2 or DUPLICADOS_PERMITIDOS.get(nombre) == frozenset(m for m, _ in sitios):
            continue
        choques.append(f"  - {nombre}: " + ", ".join(f"motor/{m}:{ln}" for m, ln in sitios))
    if choques:
        raise ValueError(
            "Nombres repetidos entre modulos de motor/ (en plantilla/mem.py el ultimo pisa al primero sin avisar):\n"
            + "\n".join(choques)
            + "\nRenombra con el prefijo reservado del modulo, pon los imports en motor/_cabecera.py o, si es a "
            "proposito, anadelo con su motivo a DUPLICADOS_PERMITIDOS en ensamblar_mem.py."
        )


def ensamblar(raiz: Path = RAIZ) -> bytes:
    """Genera el contenido exacto en bytes (UTF-8, LF) de plantilla/mem.py."""
    motor_dir = raiz / "motor"
    validar_modulos(motor_dir)
    ver_pyproject = leer_version_pyproject(raiz / "pyproject.toml")
    ver_modulo = leer_version_modulo(motor_dir / "_version.py")
    if ver_modulo != ver_pyproject:
        raise ValueError(
            f"Version desincronizada: pyproject.toml={ver_pyproject!r} != motor/_version.py={ver_modulo!r}"
        )

    partes: list[str] = [AVISO_GENERADO]
    for nombre in MODULOS:
        contenido = (motor_dir / nombre).read_text(encoding="utf-8").replace("\r\n", "\n")
        if not contenido.endswith("\n"):
            contenido += "\n"
        if nombre == "_cabecera.py":
            m = _MOTOR_VERSION_RE.search(contenido)
            if not m:
                raise ValueError("Falta MOTOR_VERSION en motor/_cabecera.py")
            if m.group(1) != ver_pyproject:
                raise ValueError(
                    f"Version desincronizada: pyproject.toml={ver_pyproject!r} != motor/_cabecera.py={m.group(1)!r}"
                )
        partes.append(contenido)

    comprobar_nombres_repetidos(list(zip(MODULOS, partes[1:])))
    ensamblado = "".join(partes)
    ast.parse(ensamblado, filename="plantilla/mem.py")
    return ensamblado.encode("utf-8")


def _escribir_atomico(dst: Path, data: bytes) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(f".{dst.name}.{os.getpid()}.tmp")
    try:
        tmp.write_bytes(data)
        os.replace(tmp, dst)
    finally:
        tmp.unlink(missing_ok=True)


def _leer_lf(path: Path) -> bytes:
    return path.read_bytes().replace(b"\r\n", b"\n")


def sincronizar_memoria(raiz: Path, data_motor: bytes, check: bool = False) -> list[str]:
    """Sincroniza memoria/ del repositorio maestro con plantilla/mem.py (y lanzador si existe)."""
    mem_dir = raiz / "memoria"
    if not mem_dir.is_dir():
        return []
    lanzador = raiz / "plantilla" / "mem_lanzador.py"
    motor_local = mem_dir / "_mem_motor.py"
    mem_local = mem_dir / "mem.py"
    diferencias: list[str] = []

    if lanzador.is_file():
        data_lanz = _leer_lf(lanzador)
        if not motor_local.is_file() or _leer_lf(motor_local) != data_motor:
            diferencias.append("memoria/_mem_motor.py")
            if not check:
                _escribir_atomico(motor_local, data_motor)
        if not mem_local.is_file() or _leer_lf(mem_local) != data_lanz:
            diferencias.append("memoria/mem.py")
            if not check:
                _escribir_atomico(mem_local, data_lanz)
    else:
        if not mem_local.is_file() or _leer_lf(mem_local) != data_motor:
            diferencias.append("memoria/mem.py")
            if not check:
                _escribir_atomico(mem_local, data_motor)
    return diferencias


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Ensambla plantilla/mem.py desde motor/")
    parser.add_argument("--check", action="store_true", help="Verifica byte a byte sin modificar archivos")
    parser.add_argument("--solo-plantilla", action="store_true", help="No toca memoria/ del repositorio")
    args = parser.parse_args(argv)

    data = ensamblar(RAIZ)
    diffs: list[str] = []
    if not PLANTILLA_MEM.is_file() or PLANTILLA_MEM.read_bytes() != data:
        diffs.append("plantilla/mem.py")
        if not args.check:
            _escribir_atomico(PLANTILLA_MEM, data)

    if not args.solo_plantilla:
        diffs.extend(sincronizar_memoria(RAIZ, data, check=args.check))

    if args.check:
        if diffs:
            print(f"DESINCRONIZADO: {', '.join(diffs)} (ejecuta: python ensamblar_mem.py)", file=sys.stderr)
            return 1
        print("OK: plantilla/mem.py y memoria/ coinciden byte a byte con motor/.")
        return 0

    if diffs:
        print(f"Generado y sincronizado: {', '.join(diffs)} ({len(data)} bytes).")
    else:
        print(f"Sin cambios: plantilla/mem.py y memoria/ ya estan al dia ({len(data)} bytes).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
