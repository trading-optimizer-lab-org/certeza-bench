"""Tests de modularidad (SQLite amalgamation), reproducibilidad byte a byte y version unica."""
from __future__ import annotations

import ast
import importlib.util
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import ensamblar_mem
import mcp_server
import mcp_tools
import motor
from conftest import RAIZ


def _cargar_modulo(nombre: str, ruta: Path):
    spec = importlib.util.spec_from_file_location(nombre, ruta)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_modulos_en_motor_son_validos_y_registrados():
    ensamblar_mem.validar_modulos(RAIZ / "motor")
    for nombre in ensamblar_mem.MODULOS:
        p = RAIZ / "motor" / nombre
        assert p.is_file(), f"Falta {p}"
        ast.parse(p.read_text(encoding="utf-8"), filename=str(p))


def test_plantilla_mem_coincide_byte_a_byte_con_ensamblar():
    esperado = ensamblar_mem.ensamblar(RAIZ)
    actual = (RAIZ / "plantilla" / "mem.py").read_bytes()
    assert actual == esperado, "plantilla/mem.py difiere de motor/: ejecuta `python ensamblar_mem.py`"
    assert actual.startswith(ensamblar_mem.AVISO_GENERADO.encode("utf-8"))


def _sin_memoria_propia() -> bool:
    """La instantanea publica (certeza-bench) se sube sin memoria/: no hay copia local que comparar."""
    return not (RAIZ / "memoria" / "mem.py").is_file()


@pytest.mark.skipif(_sin_memoria_propia(), reason="instantanea publica sin memoria/ propia")
def test_memoria_local_coincide_con_plantilla():
    plantilla = (RAIZ / "plantilla" / "mem.py").read_bytes()
    mem_dir = RAIZ / "memoria"
    motor_local = mem_dir / "_mem_motor.py"
    lanzador = RAIZ / "plantilla" / "mem_lanzador.py"
    if motor_local.is_file() and lanzador.is_file():
        assert motor_local.read_bytes() == plantilla, "memoria/_mem_motor.py difiere de plantilla/mem.py"
        assert (mem_dir / "mem.py").read_bytes().replace(b"\r\n", b"\n") == lanzador.read_bytes().replace(b"\r\n", b"\n")
    else:
        assert (mem_dir / "mem.py").read_bytes() == plantilla, "memoria/mem.py difiere de plantilla/mem.py"


def test_ensamblar_check_cli_en_verde():
    r = subprocess.run(
        [sys.executable, str(RAIZ / "ensamblar_mem.py"), "--check"],
        cwd=RAIZ, capture_output=True, text=True, encoding="utf-8",
    )
    assert r.returncode == 0, r.stderr or r.stdout


def test_version_unica_sincronizada_en_todo_el_repositorio():
    ver = ensamblar_mem.leer_version_pyproject(RAIZ / "pyproject.toml")
    assert ver, "version vacia en pyproject.toml"
    assert motor.VERSION == ver
    assert ensamblar_mem.leer_version_modulo(RAIZ / "motor" / "_version.py") == ver
    assert mcp_tools.VERSION == ver
    assert mcp_server.SERVER_INFO["version"] == ver

    mod_plantilla = _cargar_modulo("mem_plantilla_ver", RAIZ / "plantilla" / "mem.py")
    assert mod_plantilla.MOTOR_VERSION == ver

    if not _sin_memoria_propia():
        mod_local = _cargar_modulo("mem_local_ver", RAIZ / "memoria" / "mem.py")
        assert mod_local.MOTOR_VERSION == ver


def test_ensamblador_detecta_version_desincronizada(tmp_path):
    shutil.copytree(RAIZ / "motor", tmp_path / "motor")
    shutil.copy2(RAIZ / "pyproject.toml", tmp_path / "pyproject.toml")
    (tmp_path / "motor" / "_version.py").write_text('VERSION = "9.9.9"\n', encoding="utf-8")
    with pytest.raises(ValueError, match="Version desincronizada"):
        ensamblar_mem.ensamblar(tmp_path)


def test_ensamblador_detecta_modulo_huerfano(tmp_path):
    shutil.copytree(RAIZ / "motor", tmp_path / "motor")
    shutil.copy2(RAIZ / "pyproject.toml", tmp_path / "pyproject.toml")
    (tmp_path / "motor" / "extra_no_registrado.py").write_text("X = 1\n", encoding="utf-8")
    with pytest.raises(ValueError, match="no registrados"):
        ensamblar_mem.ensamblar(tmp_path)


def test_ensamblador_detecta_nombre_repetido_entre_modulos(tmp_path):
    fuentes = [(m, (RAIZ / "motor" / m).read_text(encoding="utf-8")) for m in ensamblar_mem.MODULOS]
    ensamblar_mem.comprobar_nombres_repetidos(fuentes)  # el motor de hoy no tiene ninguno
    shutil.copytree(RAIZ / "motor", tmp_path / "motor")
    shutil.copy2(RAIZ / "pyproject.toml", tmp_path / "pyproject.toml")
    with open(tmp_path / "motor" / "recibo.py", "a", encoding="utf-8", newline="\n") as f:
        f.write("\n\ndef search_docs(*args, **kwargs):\n    return []\n")
    with pytest.raises(ValueError, match=r"search_docs: motor/busqueda\.py:\d+, motor/recibo\.py:\d+"):
        ensamblar_mem.ensamblar(tmp_path)


def test_lanzador_pyc_genera_bytecode_y_no_contamina_nube_ni_lint(tmp_path):
    """Al propagar, memoria/mem.py es lanzador fino + _mem_motor.py, genera __pycache__/*.pyc y queda
    totalmente fuera de data_files, nube, lint y doctor."""
    import certeza
    from conftest import crear_proyecto
    from nube import paquete

    p = crear_proyecto(tmp_path, "proy_pyc")
    cambios = certeza.propagar_proyecto(p, dry_run=False)
    assert "Actualizado memoria/mem.py" in cambios
    assert (p / "memoria" / "_mem_motor.py").is_file()

    # Una ejecucion CLI genera __pycache__/_mem_motor.*.pyc y funciona normalmente
    r = subprocess.run(
        [sys.executable, str(p / "memoria" / "mem.py"), "estado", "--json"],
        cwd=p, capture_output=True, text=True, encoding="utf-8",
    )
    assert r.returncode == 0, r.stderr
    pycs = list((p / "memoria" / "__pycache__").glob("_mem_motor*.pyc"))
    assert pycs, "El lanzador deberia generar bytecode .pyc de _mem_motor.py"

    # Ni _mem_motor.py ni __pycache__/*.pyc entran en datos, nube ni lint
    archivos_nube, probs = paquete.read_local(p)
    assert probs == []
    assert not any(k.endswith((".py", ".pyc")) or "__pycache__" in k for k in archivos_nube)

    # Doctor da ok en modo lanzador y tambien acepta el modo archivo unico legado
    diag = certeza.diagnosticar_proyecto(p)
    assert not any("desactualizado" in a or "Falta memoria/mem.py" in a for a in diag["avisos"]), diag["avisos"]
    assert any("cache .pyc" in o for o in diag["ok"]), diag["ok"]

    # Compatibilidad: importar memoria/mem.py de dos proyectos distintos no colisiona y expone la API
    p2 = crear_proyecto(tmp_path, "proy_pyc_2")
    certeza.propagar_proyecto(p2, dry_run=False)
    m1 = _cargar_modulo("mem_proy_1", p / "memoria" / "mem.py")
    m2 = _cargar_modulo("mem_proy_2", p2 / "memoria" / "mem.py")
    assert m1.MOTOR_VERSION == m2.MOTOR_VERSION == motor.VERSION
    assert callable(m1.ask) and callable(m2.ask)

    # Modo legado (copia directa de plantilla/mem.py sin _mem_motor.py) sigue siendo valido en doctor
    p_legado = crear_proyecto(tmp_path, "proy_legado")
    diag_leg = certeza.diagnosticar_proyecto(p_legado)
    assert not any("desactualizado" in a for a in diag_leg["avisos"]), diag_leg["avisos"]



def test_help_y_version_de_los_dos_comandos_salen_por_stdout():
    """`certeza` y `certeza-mcp` (entradas del wheel) ensenan ayuda y version; el MCP las lee antes de blindar
    stdout, si no se perdian en el dispositivo nulo."""
    ver = ensamblar_mem.leer_version_pyproject(RAIZ / "pyproject.toml")
    for script, nombre in (("certeza.py", "certeza"), ("mcp_server.py", "certeza-mcp")):
        for flag in ("--help", "--version"):
            r = subprocess.run([sys.executable, str(RAIZ / script), flag], capture_output=True, text=True,
                               encoding="utf-8", timeout=60)
            assert r.returncode == 0 and f"{ver}" in r.stdout, (script, flag, r.stdout, r.stderr)
        assert r.stdout.strip() == f"{nombre} {ver}"


def test_pyproject_licencia_spdx_sin_formato_obsoleto():
    texto = (RAIZ / "pyproject.toml").read_text(encoding="utf-8")
    assert 'license = "MIT"' in texto and 'license-files = ["LICENSE"]' in texto
    assert "License ::" not in texto and "license = {" not in texto  # setuptools los rechaza desde 2027-02-18
