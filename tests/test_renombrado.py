"""Migracion desde el nombre anterior del producto: propagar renombra marcas, hooks y claves sin duplicar nada.

Las pruebas usan un prefijo inventado (`antiguo`): la deteccion es generica y no depende del nombre viejo.
"""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

from conftest import crear_proyecto

RAIZ = Path(__file__).resolve().parents[1]


@pytest.fixture
def certeza():
    spec = importlib.util.spec_from_file_location("certeza_cli_renombrado", RAIZ / "certeza.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["certeza_cli_renombrado"] = mod
    spec.loader.exec_module(mod)
    return mod


def _legado(texto: str) -> str:
    return texto.replace("<!-- certeza:", "<!-- antiguo:").replace("<!-- /certeza:", "<!-- /antiguo:")


def test_seccion_al_dia_con_marcas_antiguas_solo_renombra_marcas(certeza):
    actual = "# Proyecto\n\n" + certeza.bloque_seccion() + "\n\n## Otra\nlibre\n"

    nuevo, motivo = certeza.actualizar_seccion(_legado(actual))

    assert nuevo == actual
    assert motivo == "marcas del bloque gestionado renombradas"
    assert certeza.actualizar_seccion(nuevo) == (None, "al dia")


def test_seccion_vieja_con_marcas_antiguas_se_sustituye_sin_duplicar(certeza):
    viejo = "# Proyecto\n\n<!-- antiguo:seccion-memoria -->\n## Memoria\nviejo\n<!-- /antiguo:seccion-memoria -->\n"

    nuevo, _ = certeza.actualizar_seccion(viejo)

    assert nuevo == "# Proyecto\n\n" + certeza.bloque_seccion() + "\n"
    assert nuevo.count("seccion-memoria -->") == 2


def test_reglas_globales_con_marcas_antiguas_no_se_duplican(certeza):
    viejo = "# Mis reglas\n\n<!-- antiguo:reglas-globales -->\nviejas\n<!-- /antiguo:reglas-globales -->\n\n# Final\n"

    nuevo, _ = certeza.actualizar_bloque_reglas(viejo)

    assert nuevo == "# Mis reglas\n\n" + certeza.bloque_reglas_globales() + "\n\n# Final\n"
    assert certeza.actualizar_bloque_reglas(nuevo) == (None, "al_dia")
    al_dia_antiguo = _legado(nuevo)
    assert certeza.actualizar_bloque_reglas(al_dia_antiguo)[0] == nuevo


def test_hooks_claude_con_marca_antigua_se_sustituyen(certeza, tmp_path):
    carpeta = crear_proyecto(tmp_path)
    py = certeza.interprete_hook()
    viejo = certeza.hook_command("session-start", py).replace(certeza.HOOK_MARCA, "'antiguo-hook'")
    dst = carpeta / ".claude" / "settings.json"
    dst.parent.mkdir(parents=True)
    ajeno = {"type": "command", "command": "echo ajeno"}
    dst.write_text(json.dumps({"hooks": {"SessionStart": [{"hooks": [{"type": "command", "command": viejo}, ajeno]}]}}),
                   encoding="utf-8")

    assert certeza.fusionar_hooks_claude(carpeta)

    hooks = json.loads(dst.read_text(encoding="utf-8"))["hooks"]
    cmds = [h["command"] for b in hooks["SessionStart"] for h in b["hooks"]]
    assert cmds == ["echo ajeno", certeza.hook_command("session-start", py)]
    assert "antiguo-hook" not in dst.read_text(encoding="utf-8")


def test_antigravity_quita_la_clave_antigua_y_conserva_ajenas(certeza, tmp_path):
    carpeta = crear_proyecto(tmp_path)
    dst = carpeta / ".agents" / "hooks.json"
    dst.parent.mkdir(parents=True)
    plantilla = certeza._plantilla_hooks("hooks-antigravity.json")
    antiguo = json.loads(json.dumps(plantilla[certeza.CLAVE_ANTIGRAVITY]).replace("certeza-hook", "antiguo-hook"))
    ajeno = {"PostToolUse": [{"matcher": "*", "hooks": [{"type": "command", "command": "python registrar.py"}]}]}
    dst.write_text(json.dumps({"antiguo-check": antiguo, "otro-check": ajeno}), encoding="utf-8")

    cambios = certeza.fusionar_hooks_antigravity(carpeta)

    assert cambios == ["Hook Antigravity certeza-check actualizado (sustituye a antiguo-check)"]
    data = json.loads(dst.read_text(encoding="utf-8"))
    assert data == {"otro-check": ajeno, "certeza-check": plantilla["certeza-check"]}
    assert certeza.fusionar_hooks_antigravity(carpeta) == []
