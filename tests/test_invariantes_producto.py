"""Invariantes de producto que no deben romperse entre lotes (L01).

- Sin dependencias de terceros en el paquete base, y sin importaciones de terceros a nivel de modulo en el nucleo.
- seccion-memoria.md cabe en 2.483 B con finales de linea LF, y plantilla/mem.py y memoria/_mem_motor.py van en LF.
- plantilla/.gitattributes coincide con certeza.GITATTRIBUTES_REQUERIDO.
- ensamblar_mem.py --check da 0.
- El catalogo MCP no supera 1,35 veces la base medida en la foto.
- Ningun paquete hermano entra en el paquete base.
- Los puntos de version coinciden (subir_version.py --check).
"""
from __future__ import annotations

import ast
import json
import re
import subprocess
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
if str(RAIZ) not in sys.path:
    sys.path.insert(0, str(RAIZ))

import mcp_tools  # noqa: E402

TOPE_SECCION_MEMORIA = 2483
FACTOR_CATALOGO = 135  # 1,35 con enteros, para no usar coma flotante
HERMANOS = ("servidor", "puerta", "distribucion", "integraciones")


def _secciones(texto: str) -> dict[str, str]:
    return {p.split("]", 1)[0]: p for p in re.split(r"(?m)^\[", texto) if "]" in p}


def _nucleo() -> list[Path]:
    return sorted((RAIZ / "motor").glob("*.py")) + [RAIZ / "mcp_tools.py", RAIZ / "plantilla" / "mem.py"]


def _modulos_locales() -> set[str]:
    locales = {p.stem for p in RAIZ.glob("*.py")}
    locales |= {d.name for d in RAIZ.iterdir() if d.is_dir() and (d / "__init__.py").is_file()}
    return locales


def _importaciones_de_nivel_modulo(ruta: Path) -> list[str]:
    arbol = ast.parse(ruta.read_text(encoding="utf-8"), filename=str(ruta))
    pendientes = list(arbol.body)
    raices = []
    while pendientes:
        nodo = pendientes.pop()
        if isinstance(nodo, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if isinstance(nodo, ast.Import):
            raices += [a.name.split(".")[0] for a in nodo.names]
        elif isinstance(nodo, ast.ImportFrom):
            if nodo.level == 0 and nodo.module:
                raices.append(nodo.module.split(".")[0])
        else:
            pendientes.extend(ast.iter_child_nodes(nodo))
    return raices


def _ensamblar_check() -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(RAIZ / "ensamblar_mem.py"), "--check"], cwd=str(RAIZ),
                          capture_output=True, text=True, encoding="utf-8")


def test_dependencies_del_proyecto_vacias():
    seccion = _secciones((RAIZ / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert re.search(r"(?m)^dependencies\s*=\s*\[\s*\]\s*$", seccion), "el paquete base no puede tener dependencias"


def test_nucleo_sin_importaciones_de_terceros_a_nivel_de_modulo():
    permitidos = set(sys.stdlib_module_names) | _modulos_locales()
    problemas = []
    for ruta in _nucleo():
        for modulo in _importaciones_de_nivel_modulo(ruta):
            if modulo not in permitidos:
                problemas.append(f"{ruta.relative_to(RAIZ).as_posix()}: {modulo}")
    assert not problemas, "\n".join(problemas)


def test_seccion_memoria_cabe_en_2483_bytes_en_lf():
    datos = (RAIZ / "plantilla" / "seccion-memoria.md").read_bytes().replace(b"\r\n", b"\n")
    assert len(datos) <= TOPE_SECCION_MEMORIA, f"{len(datos)} B > {TOPE_SECCION_MEMORIA} B"


def test_mem_py_y_motor_local_van_en_lf():
    for rel in ("plantilla/mem.py", "memoria/_mem_motor.py"):
        if rel.startswith("memoria/") and not (RAIZ / "memoria").is_dir():
            continue  # la instantanea saneada de certeza-bench no lleva memoria/
        assert b"\r" not in (RAIZ / rel).read_bytes(), f"{rel} tiene finales de linea CRLF"


def test_gitattributes_de_plantilla_igual_al_requerido():
    import certeza
    lineas = [x.strip() for x in (RAIZ / "plantilla" / ".gitattributes").read_text(encoding="utf-8").splitlines()]
    assert [x for x in lineas if x] == certeza.GITATTRIBUTES_REQUERIDO


def test_ensamblar_check_da_cero():
    r = _ensamblar_check()
    assert r.returncode == 0, r.stderr or r.stdout


def test_catalogo_mcp_no_supera_1_35_veces_la_base_medida():
    base = json.loads((RAIZ / "tests" / "golden" / "catalogo_mcp.json").read_text(encoding="utf-8"))["bytes"]
    actual = len(mcp_tools.json_canonico(mcp_tools.catalogo(True, True, True)).encode("utf-8"))
    assert actual * 100 <= base * FACTOR_CATALOGO, f"catalogo MCP {actual} B > 1,35 x {base} B"


def test_ningun_paquete_hermano_entra_en_el_base():
    for nombre, seccion in _secciones((RAIZ / "pyproject.toml").read_text(encoding="utf-8")).items():
        if not nombre.startswith("tool.setuptools"):
            continue
        for cadena in re.findall(r'"([^"]+)"', seccion):
            assert cadena.replace("/", ".").split(".")[0] not in HERMANOS, f"[{nombre}] declara {cadena}"


def test_puntos_de_version_coinciden():
    r = subprocess.run([sys.executable, str(RAIZ / "herramientas" / "subir_version.py"), "--check"],
                       cwd=str(RAIZ), capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr or r.stdout
