"""Andamiaje del motor (L02): detector de nombres repetidos entre modulos y registros _EXTENSIONES_CLI y _AL_ARRANCAR."""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import ensamblar_mem
from conftest import RAIZ, crear_proyecto, nota

MODULOS_RESERVADOS = ("procedencia", "privacidad", "politica", "temporal", "capas", "recibo", "candados")
# Ya implementados en su oleada (O2): se comprueba su orden, pero no que esten vacios.
MODULOS_IMPLEMENTADOS = ("procedencia", "politica", "recibo", "privacidad", "temporal", "candados", "capas")


def _copia_motor(tmp_path: Path) -> Path:
    raiz = tmp_path / "repo"
    shutil.copytree(RAIZ / "motor", raiz / "motor", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copy2(RAIZ / "pyproject.toml", raiz / "pyproject.toml")
    return raiz


def _anadir(raiz: Path, modulo: str, codigo: str) -> None:
    p = raiz / "motor" / modulo
    p.write_text(p.read_text(encoding="utf-8") + codigo, encoding="utf-8", newline="\n")


def test_modulos_reservados_registrados_antes_de_cli_y_vacios():
    orden = list(ensamblar_mem.MODULOS)
    for nombre in MODULOS_RESERVADOS:
        assert f"{nombre}.py" in orden
        assert orden.index(f"{nombre}.py") < orden.index("cli.py")
        codigo = (RAIZ / "motor" / f"{nombre}.py").read_text(encoding="utf-8")
        if nombre not in MODULOS_IMPLEMENTADOS:
            assert ensamblar_mem.nombres_nivel_superior(codigo) == {}, f"motor/{nombre}.py deberia estar vacio"
        assert "Prefijo reservado" in codigo


def test_motor_actual_no_tiene_nombres_repetidos_y_la_lista_blanca_esta_vacia():
    fuentes = [(m, (RAIZ / "motor" / m).read_text(encoding="utf-8")) for m in ensamblar_mem.MODULOS]
    ensamblar_mem.comprobar_nombres_repetidos(fuentes)
    assert ensamblar_mem.DUPLICADOS_PERMITIDOS == {}


@pytest.mark.parametrize("codigo, nombre", [
    ("\n\ndef ask(root, query):\n    return None\n", "ask"),
    ("\n\nclass Ctx:\n    pass\n", "Ctx"),
    ("\n\nASK_MAX_CHARS = 999\n", "ASK_MAX_CHARS"),
    ("\n\nif True:\n    a_otro, SNIPPET_CHARS = 1, 2\n", "SNIPPET_CHARS"),
    ("\n\nfrom json import loads as fold\n", "fold"),
])
def test_ensamblador_rechaza_nombre_repetido_entre_modulos(tmp_path, codigo, nombre):
    raiz = _copia_motor(tmp_path)
    _anadir(raiz, "capas.py", codigo)
    with pytest.raises(ValueError, match="Nombres repetidos") as exc:
        ensamblar_mem.ensamblar(raiz)
    msg = str(exc.value)
    assert f"- {nombre}: " in msg and "motor/capas.py:" in msg and "DUPLICADOS_PERMITIDOS" in msg


def test_lista_blanca_solo_admite_exactamente_los_modulos_declarados(tmp_path, monkeypatch):
    raiz = _copia_motor(tmp_path)
    _anadir(raiz, "capas.py", "\n\nASK_MAX_CHARS = 999\n")
    monkeypatch.setattr(ensamblar_mem, "DUPLICADOS_PERMITIDOS",
                        {"ASK_MAX_CHARS": frozenset({"_cabecera.py", "capas.py"})})
    ensamblar_mem.ensamblar(raiz)
    _anadir(raiz, "recibo.py", "\n\nASK_MAX_CHARS = 5\n")  # un tercer modulo ya no esta permitido
    with pytest.raises(ValueError, match="ASK_MAX_CHARS"):
        ensamblar_mem.ensamblar(raiz)


def test_nombres_nivel_superior_ignora_cuerpos_y_reasignacion_en_el_mismo_modulo():
    codigo = (
        "from __future__ import annotations\nimport os.path\n"
        "def f():\n    interno = 1\n    return interno\n"
        "class C:\n    atributo = 2\n"
        "f = envolver(f)\n"
        "try:\n    import tomllib\nexcept ImportError:\n    tomllib = None\nfinally:\n    FIN = 1\n"
        "for i_x in ():\n    pass\n"
        "X: int = 3\nY += 1\n"
    )
    nombres = ensamblar_mem.nombres_nivel_superior(codigo)
    assert set(nombres) == {"os", "f", "C", "tomllib", "FIN", "i_x", "X"}
    assert nombres["f"] == 3  # primera definicion; la reasignacion del mismo modulo no cuenta como choque


EXTENSION = '''

def _temporal_registrar_cli(sub, parsers):
    sub.add_parser("saludo-prueba").add_argument("--nombre", default="mundo")
    parsers["ask"].add_argument("--eco-prueba", action="store_true")
    return {"saludo-prueba": _temporal_saludo, "ask": _temporal_ask_eco}


def _temporal_saludo(root, args):
    print(f"hola {args.nombre} desde {root.name}")
    return True


def _temporal_ask_eco(root, args):
    if not args.eco_prueba:
        return False  # sin la opcion, ask de siempre
    print(f"ECO: {args.query}")
    return True


def _temporal_al_arrancar(root):
    return ["AVISO EXTRA de prueba"]


def _temporal_al_arrancar_roto(root):
    raise RuntimeError("roto a proposito")


_EXTENSIONES_CLI.append(_temporal_registrar_cli)
_AL_ARRANCAR.extend([_temporal_al_arrancar, _temporal_al_arrancar_roto])
'''


NOTA = "# Proveedores\n\n## Papel\nEl proveedor de papel es Papelera Norte."


def _run(mem: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(mem), *args], cwd=mem.parent.parent, capture_output=True,
                          text=True, encoding="utf-8", timeout=120)


def test_un_modulo_registra_subcomando_opcion_y_aviso_sin_tocar_cli(tmp_path):
    raiz = _copia_motor(tmp_path)
    _anadir(raiz, "temporal.py", EXTENSION)
    datos = ensamblar_mem.ensamblar(raiz)
    assert (raiz / "motor" / "cli.py").read_bytes() == (RAIZ / "motor" / "cli.py").read_bytes()

    p = crear_proyecto(tmp_path, "proy_ext")
    nota(p, "proveedores.md", NOTA)
    mem = p / "memoria" / "mem.py"
    mem.write_bytes(datos)

    r = _run(mem, "saludo-prueba", "--nombre", "Ana")
    assert r.returncode == 0 and r.stdout.strip() == "hola Ana desde proy_ext", r.stderr

    r = _run(mem, "ask", "proveedor de papel", "--eco-prueba")
    assert r.returncode == 0 and r.stdout.strip() == "ECO: proveedor de papel", r.stderr

    r_ext = _run(mem, "ask", "proveedor de papel")
    p_base = crear_proyecto(tmp_path, "proy_base")
    nota(p_base, "proveedores.md", NOTA)
    r_base = _run(p_base / "memoria" / "mem.py", "ask", "proveedor de papel")
    assert r_ext.returncode == 0 and "Papelera Norte" in r_ext.stdout, r_ext.stderr
    assert r_ext.stdout == r_base.stdout

    r = _run(mem, "arranque", "--solo-avisos")
    assert r.returncode == 0, r.stderr
    assert "AVISO EXTRA de prueba" in r.stdout
    assert "_temporal_al_arrancar_roto fallo (RuntimeError: roto a proposito)" in r.stdout


def test_registros_vacios_no_cambian_la_ayuda_ni_el_arranque(tmp_path):
    p = crear_proyecto(tmp_path, "proy_vacio")
    mem = p / "memoria" / "mem.py"
    ayuda = _run(mem, "--help")
    assert ayuda.returncode == 0 and "saludo-prueba" not in ayuda.stdout
    r = _run(mem, "arranque", "--solo-avisos")
    assert r.returncode == 0 and "extension de arranque" not in r.stdout, r.stdout
