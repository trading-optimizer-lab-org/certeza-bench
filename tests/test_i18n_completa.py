"""i18n completa (L63): el extractor, las salidas ES y EN de la CLI, y que motor y MCP no cambian."""
from __future__ import annotations

import ast
import importlib.util
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from comandos import i18n
from conftest import crear_proyecto

RAIZ = Path(__file__).resolve().parents[1]


def _cargar_extractor():
    spec = importlib.util.spec_from_file_location("extraer_mensajes", RAIZ / "herramientas" / "extraer_mensajes.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


EXTRACTOR = _cargar_extractor()


def _env(lang: str | None) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k not in ("CERTEZA_LANG", "LANG", "LC_ALL", "MEM_NO_SEMANTIC")}
    env["MEM_NO_SEMANTIC"] = "1"
    if lang:
        env["CERTEZA_LANG"] = lang
    return env


def _run(cmd: list[str], cwd: Path, lang: str | None) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, cwd=cwd, env=_env(lang), capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=180)


def _claves_es() -> set[str]:
    claves: set[str] = set()
    for ruta in EXTRACTOR.archivos():
        claves |= set(EXTRACTOR.catalogo(ast.parse(ruta.read_text(encoding="utf-8")))["es"])
    return claves


def _claves_crudas(salida: str, claves: set[str]) -> list[str]:
    return [k for k in sorted(claves) if re.search(rf"(?<![\w.]){re.escape(k)}(?![\w.])", salida)]


def test_extractor_check_sale_con_cero():
    r = _run([sys.executable, str(RAIZ / "herramientas" / "extraer_mensajes.py"), "--check"], RAIZ, None)
    assert r.returncode == 0, r.stdout[-2000:]
    assert "Todo cubierto." in r.stdout


def test_extractor_marca_frase_sin_traducir_y_acepta_t():
    sin = EXTRACTOR.sin_traducir(ast.parse('print("Hola a todos")\nprint(i18n.t("x.y"))'))
    assert [texto for texto, _ in sin] == ["Hola a todos"]


def test_extractor_lee_catalogos_claves_fijas_y_dinamicas():
    cat = EXTRACTOR.catalogo(ast.parse('X = {"es": {"a.b": "uno {n}"}, "en": {"a.b": "one {n}"}}\n'
                                       'i18n.MENSAJES["es"].update({"c": "tres"})'))
    assert set(cat["es"]) == {"a.b", "c"} and set(cat["en"]) == {"a.b"}
    fijas, prefijos = EXTRACTOR.usos_t(ast.parse('i18n.t("doctor.uso." + x)\ni18n.t("ayuda.lang")'))
    assert prefijos == [("doctor.uso.", 1)] and fijas == [("ayuda.lang", 2)]
    assert EXTRACTOR.marcas("a {n} {v[x]} {nombre:24s}") == {"n", "v", "nombre"}


@pytest.mark.parametrize("args", [
    ["--help"],
    ["montar", "--help"],
    ["doctor", "--help"],
    ["nube", "--help"],
    ["montar", "--listar-perfiles"],
    ["montar"],
    ["estado", "vacia"],
])
def test_salidas_cli_mismo_codigo_en_ambos_idiomas_sin_claves_crudas(args, tmp_path):
    (tmp_path / "vacia").mkdir()
    cmd = [sys.executable, str(RAIZ / "certeza.py"), *args]
    es = _run(cmd, tmp_path, "es")
    en = _run(cmd, tmp_path, "en")
    assert es.returncode == en.returncode
    claves = _claves_es()
    assert not _claves_crudas(es.stdout + es.stderr, claves)
    assert not _claves_crudas(en.stdout + en.stderr, claves)
    assert (es.stdout + es.stderr) != (en.stdout + en.stderr)


def test_doctor_de_un_proyecto_mismo_codigo_en_ambos_idiomas(tmp_path):
    proyecto = crear_proyecto(tmp_path, "proy")
    cmd = [sys.executable, str(RAIZ / "certeza.py"), "doctor", str(proyecto)]
    es, en = _run(cmd, tmp_path, "es"), _run(cmd, tmp_path, "en")
    assert es.returncode == en.returncode
    assert not _claves_crudas(en.stdout, _claves_es())


def test_motor_no_cambia_con_el_idioma(tmp_path):
    proyecto = crear_proyecto(tmp_path, "proy")
    mem = proyecto / "memoria" / "mem.py"
    _run([sys.executable, str(mem), "index", "--force"], proyecto, "es")
    es = _run([sys.executable, str(mem), "search", "decision"], proyecto, "es")
    en = _run([sys.executable, str(mem), "search", "decision"], proyecto, "en")
    assert (es.returncode, es.stdout) == (en.returncode, en.stdout)


def test_mcp_no_cambia_con_el_idioma(monkeypatch):
    import mcp_tools

    def canonico(lang: str) -> str:
        monkeypatch.setenv("CERTEZA_LANG", lang)
        monkeypatch.setattr(i18n, "_idioma", "")
        return mcp_tools.json_canonico(mcp_tools.catalogo(escritura=True, federada=False))

    assert canonico("es") == canonico("en")
