"""Los manifiestos de pre-commit y de GitHub Actions son validos y llaman a la puerta sin LLM ni red."""
from __future__ import annotations

import re
import shutil
import subprocess
import sys

import pytest
from conftest import PUERTA, RAIZ

yaml = pytest.importorskip("yaml")

HOOKS = RAIZ / ".pre-commit-hooks.yaml"
ACTION = RAIZ / "action.yml"
CI = RAIZ / ".github" / "workflows" / "ci.yml"


def _cargar(ruta):
    return yaml.safe_load(ruta.read_text(encoding="utf-8"))


def test_pre_commit_hooks_validos():
    hooks = _cargar(HOOKS)
    assert isinstance(hooks, list) and {h["id"] for h in hooks} == {"certeza-puerta", "certeza-puerta-estricta"}
    for h in hooks:
        assert h["language"] == "python" and h["pass_filenames"] is False and h["verbose"] is True
        assert h["additional_dependencies"] == ["./puerta"]
        assert h["entry"].split()[0] == "certeza-puerta"
    normal, estricta = sorted(hooks, key=lambda h: h["id"])
    assert "--estricto" not in normal["entry"] and estricta["entry"].endswith("--estricto")


def test_el_ejecutable_del_gancho_existe_en_el_paquete_hermano():
    texto = (PUERTA / "pyproject.toml").read_text(encoding="utf-8")
    assert re.search(r'(?m)^certeza-puerta = "certeza_puerta\.__main__:main"$', texto)
    assert re.search(r"(?m)^dependencies = \[\]$", texto)


@pytest.mark.skipif(shutil.which("pre-commit") is None and not __import__("importlib").util.find_spec("pre_commit"),
                    reason="pre-commit no esta instalado")
def test_pre_commit_valida_el_manifiesto():
    r = subprocess.run([sys.executable, "-m", "pre_commit", "validate-manifest", str(HOOKS)],
                       capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stdout + r.stderr


def test_action_compuesta_valida_y_sin_inyeccion():
    accion = _cargar(ACTION)
    assert accion["runs"]["using"] == "composite"
    assert set(accion["inputs"]) == {"estricto", "base", "head"} and accion["inputs"]["estricto"]["default"] == "false"
    assert "estado" in accion["outputs"]
    pasos = accion["runs"]["steps"]
    assert len(pasos) == 1 and pasos[0]["shell"] == "bash" and pasos[0]["id"] == "puerta"
    guion = pasos[0]["run"]
    assert "${{" not in guion, "las entradas van por variables de entorno, nunca pegadas en el guion"
    # Modo aislado y ruta del archivo: nunca `-m` desde la copia del pull request (H3, test_secfix_puerta).
    assert '-I "$PUERTA_DIR/certeza_puerta/__main__.py"' in guion and "-m certeza_puerta" not in guion
    assert "--github" in guion and "--estricto" in guion
    assert "PUERTA_ESTRICTO" in pasos[0]["env"] and "github.action_path" in pasos[0]["env"]["PUERTA_DIR"]


def test_ci_ejecuta_las_pruebas_de_la_puerta():
    ci = _cargar(CI)
    job = ci["jobs"]["puerta"]
    comandos = " ".join(p.get("run", "") for p in job["steps"])
    assert "pytest -q puerta/tests" in comandos
    assert any(p.get("uses") == "./" for p in job["steps"]), "la propia accion se prueba en los pull requests"
