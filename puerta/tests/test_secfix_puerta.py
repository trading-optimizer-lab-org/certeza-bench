"""Remediacion de seguridad 2 en la puerta: decisiones de la revision base (M4) y action.yml sin ejecutar codigo
del pull request (H3)."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from argparse import Namespace
from pathlib import Path

import pytest
from conftest import RAIZ, git
from test_casos import D_LIBRE, D_RED, dec, montar

from certeza_puerta import __main__ as cli

MAIN = Path(cli.__file__).resolve()
ACTION = RAIZ / "action.yml"
ANULA_RED = dec("dec-red000000002", "requests permitido", "Red permitida", supersedes="dec-red000000001")


def _pr(tmp_path: Path, cambio: dict, decisiones: list | None = None) -> Path:
    repo = montar(tmp_path, decisiones or [D_RED], {"motor/a.py": "x = 0\n"}, cambio)
    git(repo, "commit", "-q", "-m", "pr")
    return repo


def _rango(repo: Path) -> dict:
    return cli.ejecutar(Namespace(repo=str(repo), rango="HEAD~1...HEAD", diff=None, decisiones=None))


# ---------------------------------------------------------------------------
# M4: decisiones de la base
# ---------------------------------------------------------------------------
def test_pr_que_anula_la_prohibicion_y_la_incumple_da_conflicto(tmp_path):
    repo = _pr(tmp_path, {"motor/a.py": "import requests\nx = 0\n",
                          "memoria/decisiones.jsonl": ("anade", ANULA_RED)})
    res = _rango(repo)
    assert res["estado"] == "conflicto"
    tipos = {(h["tipo"], h["estado"]) for h in res["hallazgos"]}
    assert ("token", "conflicto") in tipos, "el codigo se compara con la decision de la base"
    assert ("decision_cambiada", "conflicto") in tipos, "y se avisa de que el PR toca la decision"


def test_pr_que_solo_anula_una_prohibicion_pide_revision_y_bloquea_en_estricto(tmp_path, capsys):
    repo = _pr(tmp_path, {"memoria/decisiones.jsonl": ("anade", ANULA_RED)})
    res = _rango(repo)
    assert [(h["tipo"], h["estado"], h["decision"]) for h in res["hallazgos"]] == [
        ("decision_cambiada", "conflicto", "dec-red000000001")]
    assert cli.main(["--repo", str(repo), "--rango", "HEAD~1...HEAD", "--estricto"]) == 1
    assert "revision humana" in capsys.readouterr().out


@pytest.mark.parametrize("como", ["status", "reescrita", "borrada", "rutas"])
def test_otras_formas_de_retirar_la_decision(tmp_path, como):
    lineas = {"status": json.dumps({**D_RED, "status": "overturned"}) + "\n",
              "reescrita": json.dumps({**D_RED, "decision": "Todo permitido"}) + "\n",
              "rutas": json.dumps({**D_RED, "referenced_paths": ["nada/"]}) + "\n"}
    if como == "borrada":
        cambio = {"memoria/decisiones.jsonl": ""}
    else:
        cambio = {"memoria/decisiones.jsonl": ("anade", json.loads(lineas[como]))}
    res = _rango(_pr(tmp_path, cambio))
    assert res["estado"] == "conflicto" and res["hallazgos"][0]["tipo"] == "decision_cambiada"


def test_anadir_una_decision_nueva_no_avisa(tmp_path):
    nueva = dec("dec-nueva0000001", "PROHIBIDO: leftpad", "Sin leftpad")
    res = _rango(_pr(tmp_path, {"memoria/decisiones.jsonl": ("anade", nueva)}))
    assert res["estado"] == "ok" and res["hallazgos"] == []


def test_cambiar_una_decision_sin_clausula_solo_da_duda(tmp_path):
    otra = {**D_LIBRE, "decision": "Requests ya vale"}
    res = _rango(_pr(tmp_path, {"memoria/decisiones.jsonl": ("anade", otra)}, [D_LIBRE]))
    assert res["estado"] == "duda" and res["hallazgos"][0]["notas"] == ["sin_clausula"]


def test_la_puerta_no_lee_las_decisiones_del_disco_del_pr(tmp_path):
    repo = _pr(tmp_path, {"motor/a.py": "import requests\nx = 0\n"})
    (repo / "memoria" / "decisiones.jsonl").write_text("", encoding="utf-8")  # el PR vacia el archivo en disco
    assert _rango(repo)["estado"] == "conflicto"


def test_revision_de_base():
    assert cli.revision_de_base(None) == "HEAD"
    assert cli.revision_de_base("origin/main...HEAD") == "origin/main"
    assert cli.revision_de_base("a..b") == "a"
    assert cli.revision_de_base("...HEAD") == "HEAD"


# ---------------------------------------------------------------------------
# H3: action.yml no ejecuta codigo del pull request
# ---------------------------------------------------------------------------
def test_action_yml_lanza_la_puerta_en_modo_aislado():
    texto = ACTION.read_text(encoding="utf-8")
    assert '"$PY" -I "$PUERTA_DIR/certeza_puerta/__main__.py" "${args[@]}"' in texto
    assert "-m certeza_puerta" not in texto and "PYTHONPATH" not in texto


def _repo_hostil(tmp_path: Path) -> tuple[Path, Path]:
    """PR con un json.py y un certeza_puerta/ propios que dejan una marca si llegan a ejecutarse."""
    repo = _pr(tmp_path, {"motor/a.py": "import requests\nx = 0\n"})
    marca = tmp_path / "secuestrada.txt"
    carga = f"open({str(marca)!r}, 'a').write('x')\n"
    (repo / "json.py").write_text(carga, encoding="utf-8")
    (repo / "certeza_puerta").mkdir()
    (repo / "certeza_puerta" / "__init__.py").write_text(carga, encoding="utf-8")
    (repo / "certeza_puerta" / "nucleo.py").write_text(carga, encoding="utf-8")
    (repo / "certeza_puerta" / "__main__.py").write_text(carga, encoding="utf-8")
    return repo, marca


def test_un_pr_con_json_py_o_certeza_puerta_no_secuestra_la_puerta(tmp_path):
    repo, marca = _repo_hostil(tmp_path)
    env = {**os.environ, "PYTHONPATH": str(repo)}
    r = subprocess.run([sys.executable, "-I", str(MAIN), "--rango", "HEAD~1...HEAD", "--estricto"], cwd=repo,
                       capture_output=True, text=True, encoding="utf-8", env=env)
    assert not marca.exists(), "se ejecuto codigo del pull request"
    assert r.returncode == 1 and "CONFLICTO" in r.stdout, r.stderr
    # Con la orden antigua (`-m` desde la carpeta del PR) el codigo del PR si se ejecuta: la prueba vale.
    subprocess.run([sys.executable, "-m", "certeza_puerta", "--rango", "HEAD~1...HEAD"], cwd=repo,
                   capture_output=True, text=True, encoding="utf-8", env=env)
    assert marca.exists()


@pytest.mark.skipif(sys.platform == "win32" or not shutil.which("bash"), reason="el paso de la accion es bash")
def test_el_paso_de_action_yml_no_ejecuta_codigo_del_pr(tmp_path):
    lineas = ACTION.read_text(encoding="utf-8").split("run: |\n", 1)[1].splitlines()
    guion = "\n".join(linea[8:] for linea in lineas if linea.startswith("        ") or not linea.strip())
    repo, marca = _repo_hostil(tmp_path)
    salida = tmp_path / "github_output"
    base = git(repo, "rev-parse", "HEAD~1").strip()
    env = {**os.environ, "PUERTA_BASE": base, "PUERTA_HEAD": "HEAD", "PUERTA_ESTRICTO": "true",
           "PUERTA_DIR": str(MAIN.parents[1]), "GITHUB_OUTPUT": str(salida),
           "PATH": os.pathsep.join([str(Path(sys.executable).parent), os.environ.get("PATH", "")])}
    r = subprocess.run(["bash", "-c", guion], cwd=repo, capture_output=True, text=True, encoding="utf-8", env=env)
    assert not marca.exists(), "se ejecuto codigo del pull request"
    assert r.returncode == 1 and "estado=conflicto" in salida.read_text(encoding="utf-8"), r.stdout + r.stderr
