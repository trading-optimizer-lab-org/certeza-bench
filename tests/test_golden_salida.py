"""Fotos de referencia del comportamiento actual (L01).

Fotografian, en modo lexico (MEM_NO_SEMANTIC=1) y sobre un corpus sintetico:
- mem ask, search, expand, for-file y arranque: codigo de salida, salida estandar y de error.
- ask --json pasado por formatear_ask, que es lo que recibe un agente por MCP.
- El catalogo MCP completo: bytes, huella (sha256 en 16 hex) y texto.

Las fotos solo cambian con una orden explicita:
    python tests/test_golden_salida.py --actualizar-fotos
    CERTEZA_ACTUALIZAR_FOTOS=1 python -m pytest -q tests/test_golden_salida.py
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]
if str(RAIZ) not in sys.path:
    sys.path.insert(0, str(RAIZ))

import mcp_tools  # noqa: E402

GOLDEN = Path(__file__).resolve().parent / "golden"
MEM_PY = RAIZ / "plantilla" / "mem.py"
VAR_ACTUALIZAR = "CERTEZA_ACTUALIZAR_FOTOS"
ID_CUOTA = "not-93c2900a2ca9"  # id por contenido de memoria/notas/cuotas.md en el corpus de abajo

CASOS_CLI = {
    "ask-firme": ["ask", "cuota mensual de la API"],
    "ask-verifica": ["ask", "cuota mensual"],
    "ask-sin-resultados": ["ask", "plazo de devolucion de la tarifa basica"],
    "search-cuota": ["search", "cuota"],
    "expand-cuota": ["expand", ID_CUOTA],
    "for-file-tarifas": ["for-file", "memoria/notas/tarifas.md"],
    "arranque": ["arranque"],
    "arranque-solo-avisos": ["arranque", "--solo-avisos"],
}
CASOS_ASK_JSON = {
    "firme": ["ask", "--json", "cuota mensual de la API"],
    "verifica": ["ask", "--json", "cuota mensual"],
    "sin-resultados": ["ask", "--json", "plazo de devolucion de la tarifa basica"],
}
NOTAS = {
    "tarifas.md": "El plazo de devolucion de la tarifa basica es de 30 dias naturales desde la compra.",
    "despliegue.md": "El despliegue usa el script de release y requiere aprobacion del responsable.",
    "cuotas.md": "La cuota mensual de la API es de 5000 peticiones por cuenta.",
    "cuotas-dos.md": "La cuota mensual de la API para cuentas de equipo es de 20000 peticiones.",
}


def _crear_corpus(base: Path) -> Path:
    proy = base / "proyecto-ejemplo"
    mem = proy / "memoria"
    (mem / "notas").mkdir(parents=True)
    (proy / "AGENTS.md").write_text("# Proyecto de ejemplo\n", encoding="utf-8")
    (mem / "estado.md").write_text("# Estado\n\n## En curso\n- Migrar la facturacion a la nueva API.\n", encoding="utf-8")
    (mem / "lecciones.md").write_text("# Lecciones\n\n- 2026-11-02: Revisar el umbral antes de publicar.\n",
                                      encoding="utf-8")
    (mem / "decisiones.jsonl").write_text("", encoding="utf-8")
    (mem / "notas" / "MEMORY.md").write_text("# Indice\n", encoding="utf-8")
    for nombre, cuerpo in NOTAS.items():
        (mem / "notas" / nombre).write_text(f"---\nconfirmada: 2026-11-20\nfuente: prueba\n---\n{cuerpo}\n",
                                            encoding="utf-8")
    return proy


def _entorno(base: Path) -> dict:
    casa = base / "casa"
    return {
        "SYSTEMROOT": os.environ.get("SYSTEMROOT", ""),
        "PATH": os.environ.get("PATH", ""),
        "HOME": str(casa),
        "USERPROFILE": str(casa),
        "APPDATA": str(base / "appdata"),
        "LOCALAPPDATA": str(base / "local"),
        "CERTEZA_HOME": str(base / "certeza"),
        "CERTEZA_LANG": "es",
        "MEM_NO_SEMANTIC": "1",
        "MEM_NO_WORKER": "1",
        "MEM_NO_AUTO_SYNC": "1",
        "MEM_NO_LOG": "1",
        "PYTHONUTF8": "1",
        "PYTHONIOENCODING": "utf-8",
        "PYTHONDONTWRITEBYTECODE": "1",
    }


def _normalizar(texto: str, base: Path) -> str:
    texto = texto.replace("\r\n", "\n")
    for ruta in {str(base), str(base).replace("\\", "/")}:
        texto = texto.replace(ruta, "<TEMP>")
    return texto


def _correr(proy: Path, base: Path, argv: list[str]) -> dict:
    r = subprocess.run([sys.executable, str(MEM_PY), "--root", str(proy), *argv], env=_entorno(base),
                       capture_output=True, text=True, encoding="utf-8", timeout=300)
    return {"argv": argv, "codigo": r.returncode,
            "stdout": _normalizar(r.stdout, base), "stderr": _normalizar(r.stderr, base)}


def _foto_cli(nombre: str) -> dict:
    with tempfile.TemporaryDirectory(prefix="certeza-foto-") as td:
        base = Path(td)
        return _correr(_crear_corpus(base), base, CASOS_CLI[nombre])


def _foto_ask_json(nombre: str) -> dict:
    with tempfile.TemporaryDirectory(prefix="certeza-foto-") as td:
        base = Path(td)
        caso = _correr(_crear_corpus(base), base, CASOS_ASK_JSON[nombre])
    out = json.loads(caso["stdout"])
    ids, texto = mcp_tools.formatear_ask(out)
    return {"codigo": caso["codigo"], "estado": out["estado"], "banda": out.get("banda"),
            "ids": ids, "texto": texto}


def _foto_catalogo() -> dict:
    texto = mcp_tools.json_canonico(mcp_tools.catalogo(True, True, True))
    datos = texto.encode("utf-8")
    return {"algoritmo": "sha256 del JSON canonico, primeros 16 hex",
            "bytes": len(datos), "huella": hashlib.sha256(datos).hexdigest()[:16], "catalogo": texto}


def _guardar(nombre: str, datos: dict) -> None:
    with open(GOLDEN / nombre, "w", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(datos, ensure_ascii=False, indent=2) + "\n")


def _escribir_fotos() -> None:
    GOLDEN.mkdir(parents=True, exist_ok=True)
    _guardar("mem_lexico.json", {"modo": "MEM_NO_SEMANTIC=1",
                                 "corpus": "sintetico: estado, lecciones y cuatro notas",
                                 "casos": {n: _foto_cli(n) for n in CASOS_CLI}})
    _guardar("formatear_ask.json", {"entrada": "ask --json sobre el mismo corpus",
                                    "casos": {n: _foto_ask_json(n) for n in CASOS_ASK_JSON}})
    _guardar("catalogo_mcp.json", _foto_catalogo())


@pytest.fixture(scope="module", autouse=True)
def _fotos_si_se_pide():
    if os.environ.get(VAR_ACTUALIZAR) == "1":
        _escribir_fotos()
    yield


def _leer(nombre: str) -> dict:
    ruta = GOLDEN / nombre
    assert ruta.is_file(), f"Falta la foto {nombre}: ejecuta python tests/test_golden_salida.py --actualizar-fotos"
    return json.loads(ruta.read_text(encoding="utf-8"))


@pytest.mark.parametrize("nombre", list(CASOS_CLI))
def test_mem_lexico_coincide_con_la_foto(nombre):
    assert _foto_cli(nombre) == _leer("mem_lexico.json")["casos"][nombre]


@pytest.mark.parametrize("nombre", list(CASOS_ASK_JSON))
def test_formatear_ask_coincide_con_la_foto(nombre):
    assert _foto_ask_json(nombre) == _leer("formatear_ask.json")["casos"][nombre]


def test_catalogo_mcp_coincide_con_la_foto():
    esperado = _leer("catalogo_mcp.json")
    assert _foto_catalogo() == esperado


if __name__ == "__main__":
    if "--actualizar-fotos" not in sys.argv[1:]:
        print("Uso: python tests/test_golden_salida.py --actualizar-fotos", file=sys.stderr)
        raise SystemExit(2)
    _escribir_fotos()
    print(f"Fotos actualizadas en {GOLDEN}")
