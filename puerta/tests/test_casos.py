"""Bateria de casos de la puerta con git real: 0 falsos 'conflicto' y 'no esta claro' solo como aviso.

Cada caso monta un repositorio con decisiones y archivos de partida, prepara un cambio (git add) y compara
el estado que da la puerta con el esperado.
"""
from __future__ import annotations

import json
import subprocess
from argparse import Namespace
from pathlib import Path

import pytest
from conftest import git

from certeza_puerta import __main__ as cli
from certeza_puerta import nucleo


def dec(id_: str, decision: str, title: str = "Decision de prueba", rutas: list | None = None, **extra) -> dict:
    return {"id": id_, "date": "2026-12-11", "title": title, "decision": decision, "discarded": "", "why": "prueba",
            "status": "active", "supersedes": "", "referenced_paths": rutas or [], **extra}


D_RED = dec("dec-red000000001", "PROHIBIDO: requests, httpx", "Nucleo sin red", ["motor/"])
D_SHELL = dec("dec-shell0000001", "PROHIBIDO: `shell=True`", "Subprocesos sin shell")
D_MOMENT = dec("dec-moment000001", "Fechas con dayjs. No usar: moment", "Fechas en la web")
D_LODASH = dec("dec-lodash000001", "Utilidades propias", "No usar: lodash")
D_ORM = dec("dec-orm000000001", "SQL a mano. PROHIBIDO: sqlalchemy", "Sin ORM")
D_GO = dec("dec-goerr0000001", "PROHIBIDO: github.com/pkg/errors", "Errores de la biblioteca estandar")
D_DESC = dec("dec-rerank000001", "Reranker gte-multilingual-reranker-base", "Reranker por defecto",
             discarded="jina-reranker-v2 (licencia NC, solo perfil jina-nc); mmarco (26/30)")
D_AMBIG = dec("dec-ambig0000001", "PROHIBIDO: urllib3 salvo en scripts de despliegue", "Red ambigua")
D_PROSA = dec("dec-prosa0000001", "PROHIBIDO: requests en el nucleo", "Red en prosa")
D_CUAR = dec("dec-cuar00000001", "PROHIBIDO: yaml", "Sin YAML", confianza="cuarentena")
D_LIBRE = dec("dec-libre0000001", "Evitar requests en general porque no siempre hay red", "Red sin clausula")
D_NUMPY = dec("dec-numpy0000001", "PROHIBIDO: numpy", "Sin numpy")
D_NUMPY_NUEVA = dec("dec-numpy0000002", "numpy permitido en la capa semantica", "Con numpy",
                    supersedes="dec-numpy0000001")
D_PANDAS = dec("dec-pandas000001", "PROHIBIDO: pandas", "Sin pandas", status="anulada")
D_POLARS = dec("dec-polars000001", "PROHIBIDO: polars", "Sin polars", status="caducada")

PYPROJECT = '[project]\nname = "demo"\nkeywords = [\n    "memoria",\n]\ndependencies = [\n    "click",\n]\n'
PAQUETE = '{\n  "name": "demo",\n  "description": "demo",\n  "dependencies": {\n    "dayjs": "^1.11.0"\n  }\n}\n'

# (nombre, decisiones, archivos de partida, cambio preparado, estado esperado)
# En el cambio, None borra el archivo y ("mv", origen) lo mueve.
CASOS = [
    # ---- ok: cambios inocuos, comentarios, textos, documentacion y decisiones que no aplican
    ("inocuo", [D_RED], {"motor/a.py": "x = 0\n"}, {"motor/a.py": "x = 0\ny = 1\n"}, "ok"),
    ("comentario_python", [D_RED], {"motor/a.py": "x = 0\n"}, {"motor/a.py": "x = 0\n# import requests no\n"}, "ok"),
    ("docstring", [D_RED], {"motor/a.py": "x = 0\n"},
     {"motor/a.py": 'x = 0\n\n\ndef f():\n    """Ejemplo:\n\n    import requests\n    """\n'}, "ok"),
    ("texto_que_menciona_import", [D_RED], {"motor/a.py": "x = 0\n"},
     {"motor/a.py": 'x = 0\nMSG = "no hagas import requests"\n'}, "ok"),
    ("documentacion_md", [D_RED, D_SHELL], {"README.md": "# Demo\n"},
     {"README.md": "# Demo\n\n    import requests\n    run(cmd, shell=True)\n"}, "ok"),
    ("carpeta_docs", [D_SHELL], {"docs/guia.py": "x = 0\n"}, {"docs/guia.py": "x = 0\nrun(c, shell=True)\n"}, "ok"),
    ("archivo_no_relacionado", [D_RED, D_SHELL], {"web/estilo.css": "a {}\n"},
     {"web/estilo.css": "a {}\nb { color: red; }\n"}, "ok"),
    ("nueva_decision_en_memoria", [D_RED], {"motor/a.py": "x = 0\n"},
     {"memoria/notas/red.md": "import requests y shell=True\n"}, "ok"),
    ("sustituida", [D_NUMPY, D_NUMPY_NUEVA], {"motor/a.py": "x = 0\n"}, {"motor/a.py": "import numpy\nx = 0\n"}, "ok"),
    ("anulada", [D_PANDAS], {"motor/a.py": "x = 0\n"}, {"motor/a.py": "import pandas as pd\nx = 0\n"}, "ok"),
    ("caducada", [D_POLARS], {"motor/a.py": "x = 0\n"}, {"motor/a.py": "import polars\nx = 0\n"}, "ok"),
    ("sin_clausula", [D_LIBRE], {"motor/a.py": "x = 0\n"}, {"motor/a.py": "import requests\nx = 0\n"}, "ok"),
    ("nombre_parecido", [D_RED], {"motor/a.py": "x = 0\n"},
     {"motor/a.py": "import requests_toolbelt\nfrom mio.requests import f\nx = 0\n"}, "ok"),
    ("linea_quitada", [D_RED], {"motor/a.py": "import requests\nx = 0\n"}, {"motor/a.py": "x = 0\n"}, "ok"),
    ("shell_false", [D_SHELL], {"motor/a.py": "import subprocess\n"},
     {"motor/a.py": "import subprocess\nsubprocess.run(['ls'], shell=False)\n"}, "ok"),
    ("shell_en_comentario_final", [D_SHELL], {"motor/a.py": "import subprocess\n"},
     {"motor/a.py": "import subprocess\nsubprocess.run(['ls'])  # nunca shell=True\n"}, "ok"),
    ("js_comentario", [D_MOMENT], {"web/a.js": "const x = 1;\n"},
     {"web/a.js": "const x = 1;\n// import moment from 'moment'\n/* require('moment') */\n"}, "ok"),
    ("js_otra_libreria", [D_MOMENT], {"web/a.js": "const x = 1;\n"},
     {"web/a.js": "import dayjs from 'dayjs';\nconst x = 1;\n"}, "ok"),
    ("requirements_comentario", [D_ORM], {"requirements.txt": "click\n"},
     {"requirements.txt": "click\n# sqlalchemy>=2 no\n"}, "ok"),
    ("pyproject_keywords", [D_ORM], {"pyproject.toml": PYPROJECT},
     {"pyproject.toml": PYPROJECT.replace('    "memoria",\n', '    "memoria",\n    "sqlalchemy",\n')}, "ok"),
    ("package_json_descripcion", [D_MOMENT], {"package.json": PAQUETE},
     {"package.json": PAQUETE.replace('"description": "demo"', '"description": "sin moment"')}, "ok"),
    ("renombrado_sin_cambios", [D_RED], {"motor/viejo.py": "import requests\n" + "x = 1\n" * 20},
     {"motor/nuevo.py": ("mv", "motor/viejo.py")}, "ok"),
    ("sin_decisiones", [], {"motor/a.py": "x = 0\n"}, {"motor/a.py": "import requests\nx = 0\n"}, "ok"),
    ("binario", [D_SHELL], {"motor/a.py": "x = 0\n"}, {"motor/logo.png": b"\x89PNG\x00shell=True\x00"}, "ok"),
    ("borrado", [D_SHELL], {"motor/a.py": "run(c, shell=True)\n"}, {"motor/a.py": None}, "ok"),
    # Las decisiones salen de la base: sustituir la prohibicion en el mismo cambio que la incumple no la retira
    # (M4). Da conflicto por el codigo y por tocar la decision (test_secfix_puerta).
    ("supersede_en_el_mismo_commit", [D_RED], {"motor/a.py": "x = 0\n"},
     {"motor/a.py": "import requests\nx = 0\n",
      "memoria/decisiones.jsonl": ("anade", dec("dec-red000000002", "requests permitido", "Red permitida",
                                                supersedes="dec-red000000001"))}, "conflicto"),
    # ---- duda: "no esta claro", nunca bloquea
    ("prueba", [D_SHELL], {"tests/test_a.py": "import subprocess\n"},
     {"tests/test_a.py": "import subprocess\nsubprocess.run('ls', shell=True)\n"}, "duda"),
    ("fuera_de_rutas", [D_RED], {"scripts/tool.py": "x = 0\n"},
     {"scripts/tool.py": "import requests\nx = 0\n"}, "duda"),
    ("ambigua_con_excepcion", [D_AMBIG], {"motor/a.py": "x = 0\n"}, {"motor/a.py": "import urllib3\nx = 0\n"}, "duda"),
    ("ambigua_en_prosa", [D_PROSA], {"motor/a.py": "x = 0\n"}, {"motor/a.py": "import requests\nx = 0\n"}, "duda"),
    ("cuarentena", [D_CUAR], {"motor/a.py": "x = 0\n"}, {"motor/a.py": "import yaml\nx = 0\n"}, "duda"),
    ("alternativa_descartada", [D_DESC], {"motor/conf.py": "x = 0\n"},
     {"motor/conf.py": 'x = 0\nMODELO = "jina-reranker-v2"\n'}, "duda"),
    ("literal_dentro_de_texto", [D_SHELL], {"motor/a.py": "x = 0\n"},
     {"motor/a.py": 'x = 0\nAYUDA = "no pongas shell=True"\n'}, "duda"),
    ("otro_lenguaje", [D_SHELL], {"scripts/x.sh": "echo hola\n"},
     {"scripts/x.sh": "echo hola\nrun shell=True\n"}, "duda"),
    ("importacion_dinamica", [D_RED], {"motor/a.py": "import importlib\n"},
     {"motor/a.py": "import importlib\nm = importlib.import_module('requests')\n"}, "duda"),
    ("python_con_error_de_sintaxis", [D_RED], {"motor/a.py": "x = 0\n"},
     {"motor/a.py": "import requests\ndef (:\n"}, "duda"),
    # ---- conflicto: contradiccion inequivoca y verificable
    ("import_prohibido", [D_RED], {"motor/a.py": "x = 0\n"}, {"motor/a.py": "import requests\nx = 0\n"}, "conflicto"),
    ("from_prohibido", [D_RED], {"motor/a.py": "x = 0\n"},
     {"motor/a.py": "from httpx import Client\nx = 0\n"}, "conflicto"),
    ("import_multilinea", [D_RED], {"motor/a.py": "x = 0\n"},
     {"motor/a.py": "from requests import (\n    get,\n    post,\n)\nx = 0\n"}, "conflicto"),
    ("literal_en_codigo", [D_SHELL], {"motor/a.py": "import subprocess\n"},
     {"motor/a.py": "import subprocess\nsubprocess.run('ls', shell = True)\n"}, "conflicto"),
    ("js_import", [D_MOMENT], {"web/a.js": "const x = 1;\n"},
     {"web/a.js": "import moment from 'moment';\nconst x = 1;\n"}, "conflicto"),
    ("js_require_subruta_titulo", [D_LODASH], {"web/a.js": "const x = 1;\n"},
     {"web/a.js": "const fp = require(\"lodash/fp\");\nconst x = 1;\n"}, "conflicto"),
    ("requirements", [D_ORM], {"requirements.txt": "click\n"},
     {"requirements.txt": "click\nSQLAlchemy[asyncio]>=2.0\n"}, "conflicto"),
    ("pyproject_dependencias", [D_ORM], {"pyproject.toml": PYPROJECT},
     {"pyproject.toml": PYPROJECT.replace('    "click",\n', '    "click",\n    "sqlalchemy>=2",\n')}, "conflicto"),
    ("package_json_dependencias", [D_MOMENT], {"package.json": PAQUETE},
     {"package.json": PAQUETE.replace('"dayjs": "^1.11.0"', '"dayjs": "^1.11.0",\n    "moment": "^2.30.0"')},
     "conflicto"),
    ("go_mod", [D_GO], {"go.mod": "module demo\n\ngo 1.22\n"},
     {"go.mod": "module demo\n\ngo 1.22\n\nrequire github.com/pkg/errors v0.9.1\n"}, "conflicto"),
]


def _escribir(repo: Path, ruta: str, valor) -> None:
    p = repo / ruta
    p.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(valor, bytes):
        p.write_bytes(valor)
    else:
        p.write_text(valor, encoding="utf-8", newline="\n")


def montar(tmp_path: Path, decisiones: list[dict], antes: dict, cambio: dict) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q")
    git(repo, "config", "user.email", "prueba@example.com")
    git(repo, "config", "user.name", "Prueba")
    git(repo, "config", "core.autocrlf", "false")
    lineas = "".join(json.dumps(d, ensure_ascii=False) + "\n" for d in decisiones)
    _escribir(repo, "memoria/decisiones.jsonl", lineas)
    for ruta, valor in antes.items():
        _escribir(repo, ruta, valor)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "base")
    for ruta, valor in cambio.items():
        if valor is None:
            git(repo, "rm", "-q", ruta)
        elif isinstance(valor, tuple) and valor[0] == "mv":
            git(repo, "mv", valor[1], ruta)
        elif isinstance(valor, tuple) and valor[0] == "anade":
            with open(repo / ruta, "a", encoding="utf-8", newline="\n") as f:
                f.write(json.dumps(valor[1], ensure_ascii=False) + "\n")
        else:
            _escribir(repo, ruta, valor)
    git(repo, "add", "-A")
    return repo


def analizar_preparado(repo: Path) -> dict:
    return cli.ejecutar(Namespace(repo=str(repo), rango=None, diff=None, decisiones=None))


def test_la_bateria_tiene_al_menos_30_casos_y_de_los_tres_estados():
    assert len(CASOS) >= 30
    esperados = [c[-1] for c in CASOS]
    assert esperados.count("ok") >= 20 and esperados.count("duda") >= 5 and esperados.count("conflicto") >= 8


@pytest.mark.parametrize("nombre,decisiones,antes,cambio,esperado", CASOS, ids=[c[0] for c in CASOS])
def test_caso(tmp_path, nombre, decisiones, antes, cambio, esperado):
    res = analizar_preparado(montar(tmp_path, decisiones, antes, cambio))
    assert res["estado"] == esperado, json.dumps(res["hallazgos"], ensure_ascii=False, indent=1)
    if esperado != "conflicto":
        assert not [h for h in res["hallazgos"] if h["estado"] == "conflicto"]


@pytest.mark.parametrize("nombre,decisiones,antes,cambio,esperado",
                         [c for c in CASOS if c[-1] != "conflicto"], ids=[c[0] for c in CASOS if c[-1] != "conflicto"])
def test_sin_conflicto_nunca_bloquea_ni_en_estricto(tmp_path, nombre, decisiones, antes, cambio, esperado):
    repo = montar(tmp_path, decisiones, antes, cambio)
    assert cli.main(["--repo", str(repo), "--estricto"]) == 0


def test_conflicto_avisa_por_defecto_y_bloquea_solo_en_estricto(tmp_path, capsys):
    repo = montar(tmp_path, [D_RED], {"motor/a.py": "x = 0\n"}, {"motor/a.py": "import requests\nx = 0\n"})
    assert cli.main(["--repo", str(repo)]) == 0
    salida = capsys.readouterr().out
    assert "CONFLICTO" in salida and "motor/a.py:1" in salida and "dec-red000000001" in salida
    assert "Modo aviso: no bloquea" in salida
    assert cli.main(["--repo", str(repo), "--estricto"]) == 1
    assert "Bloqueado (--estricto)" in capsys.readouterr().out


def test_ok_no_escribe_nada(tmp_path, capsys):
    repo = montar(tmp_path, [D_RED], {"motor/a.py": "x = 0\n"}, {"motor/a.py": "x = 1\n"})
    assert cli.main(["--repo", str(repo), "--estricto"]) == 0
    assert capsys.readouterr().out == ""


def test_duda_avisa_sin_bloquear(tmp_path, capsys):
    repo = montar(tmp_path, [D_CUAR], {"motor/a.py": "x = 0\n"}, {"motor/a.py": "import yaml\n"})
    assert cli.main(["--repo", str(repo), "--estricto"]) == 0
    salida = capsys.readouterr().out
    assert "no esta claro" in salida and "No bloquea" in salida and "cuarentena" in salida


def test_error_de_la_puerta_no_bloquea(tmp_path, capsys):
    (tmp_path / "no-repo").mkdir()
    assert cli.main(["--repo", str(tmp_path / "no-repo"), "--estricto"]) == 0
    assert "No bloquea" in capsys.readouterr().out


def test_rango_de_commits_y_json(tmp_path, capsys):
    repo = montar(tmp_path, [D_RED], {"motor/a.py": "x = 0\n"}, {"motor/a.py": "import httpx\nx = 0\n"})
    git(repo, "commit", "-q", "-m", "cambio")
    assert cli.main(["--repo", str(repo), "--rango", "HEAD~1...HEAD", "--json"]) == 0
    res = json.loads(capsys.readouterr().out)
    assert res["estado"] == "conflicto" and res["hallazgos"][0]["termino"] == "httpx"
    assert res["relacionadas"] == ["dec-red000000001"] and res["estricto"] is False


def test_diff_desde_archivo_con_decisiones_explicitas(tmp_path, capsys):
    decisiones = tmp_path / "d.jsonl"
    decisiones.write_text(json.dumps(D_SHELL) + "\n{roto\n", encoding="utf-8")
    diff = tmp_path / "c.diff"
    diff.write_text("--- a/x.py\n+++ b/x.py\n@@ -0,0 +1 @@\n+run(c, shell=True)\n", encoding="utf-8")
    args = ["--repo", str(tmp_path), "--diff", str(diff), "--decisiones", str(decisiones), "--json"]
    # Sin el archivo no se puede confirmar que la linea sea codigo: solo "no esta claro".
    assert cli.main(args) == 0
    assert json.loads(capsys.readouterr().out)["estado"] == "duda"
    (tmp_path / "x.py").write_text("run(c, shell=True)\n", encoding="utf-8")
    assert cli.main(args) == 0
    assert json.loads(capsys.readouterr().out)["estado"] == "conflicto"


def test_anotaciones_de_github_y_salida_estado(tmp_path, capsys, monkeypatch):
    salida = tmp_path / "github_output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(salida))
    repo = montar(tmp_path, [D_RED], {"motor/a.py": "x = 0\n"}, {"motor/a.py": "import requests\nx = 0\n"})
    assert cli.main(["--repo", str(repo), "--github"]) == 0
    texto = capsys.readouterr().out
    assert "::warning file=motor/a.py,line=1," in texto
    assert salida.read_text(encoding="utf-8") == "estado=conflicto\n"
    assert cli.main(["--repo", str(repo), "--github", "--estricto"]) == 1
    assert "::error file=motor/a.py,line=1," in capsys.readouterr().out


def test_mensajes_en_ingles(tmp_path, capsys):
    repo = montar(tmp_path, [D_RED], {"motor/a.py": "x = 0\n"}, {"motor/a.py": "import requests\n"})
    cli.main(["--repo", str(repo), "--lang", "en"])
    assert "CONFLICT with active decisions" in capsys.readouterr().out


def test_clausulas_y_descartados():
    assert nucleo.clausulas("PROHIBIDO: requests, httpx") == [("token", "requests", False), ("token", "httpx", False)]
    assert nucleo.clausulas("Prohibido: `shell=True`; lo demas libre") == [("literal", "shell=True", False)]
    assert all(a for _, _, a in nucleo.clausulas("PROHIBIDO: urllib3 salvo en scripts"))
    assert all(a for _, _, a in nucleo.clausulas("PROHIBIDO: requests en el nucleo"))
    assert nucleo.clausulas("Se prohibe meter cosas raras") == []
    assert nucleo.descartados("jina-reranker-v2 (CC-BY-NC, solo jina-nc); bge-reranker-v2-m3; mmarco") == [
        "jina-reranker-v2", "bge-reranker-v2-m3"]


def test_vigentes_ultima_aparicion_gana_y_salta_lineas_rotas():
    texto = "\n".join([json.dumps(D_RED), "{roto", json.dumps({**D_RED, "status": "superada"}), json.dumps(D_SHELL)])
    assert [d["id"] for d in nucleo.decisiones_vigentes("﻿" + texto)] == ["dec-shell0000001"]


def test_el_codigo_de_la_puerta_no_usa_red_ni_llm_ni_shell():
    import ast

    prohibidos = {"socket", "urllib", "http", "requests", "httpx", "anthropic", "openai", "ssl", "ftplib", "smtplib"}
    for ruta in (Path(nucleo.__file__).parent).glob("*.py"):
        arbol = ast.parse(ruta.read_text(encoding="utf-8"))
        for nodo in ast.walk(arbol):
            if isinstance(nodo, ast.Import):
                assert not {a.name.split(".")[0] for a in nodo.names} & prohibidos, ruta
            elif isinstance(nodo, ast.ImportFrom) and nodo.module:
                assert nodo.module.split(".")[0] not in prohibidos, ruta
            elif isinstance(nodo, ast.keyword) and nodo.arg == "shell":
                assert isinstance(nodo.value, ast.Constant) and nodo.value.value is False, ruta


def test_se_ejecuta_como_modulo(tmp_path):
    import sys

    repo = montar(tmp_path, [D_RED], {"motor/a.py": "x = 0\n"}, {"motor/a.py": "import requests\n"})
    r = subprocess.run([sys.executable, "-m", "certeza_puerta", "--repo", str(repo), "--estricto"],
                       capture_output=True, text=True, encoding="utf-8",
                       env={**__import__("os").environ, "PYTHONPATH": str(Path(nucleo.__file__).parents[1])})
    assert r.returncode == 1, r.stderr
    assert "CONFLICTO" in r.stdout
