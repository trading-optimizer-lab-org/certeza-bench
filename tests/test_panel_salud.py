"""Pruebas de `certeza salud`, `certeza examen` y la linea temporal SVG de `certeza ver` (L62).

El entorno lo aisla conftest (HOME temporal, registro temporal, MEM_NO_SEMANTIC=1). Ninguna prueba usa red ni modelos.
"""
from __future__ import annotations

import datetime
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

from conftest import RAIZ
from visor.linea import linea_svg

CERTEZA = RAIZ / "certeza.py"
CSP = ('<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; '
       'style-src \'unsafe-inline\'; base-uri \'none\'; form-action \'none\'">')
XSS = ["<script>alert(1)</script>", '"><svg onload=alert(1)>', "a & b", "x' onmouseover='alert(1)"]
HOY = datetime.date.today()
RECIENTE = HOY.isoformat()
ANTIGUA = (HOY - datetime.timedelta(days=400)).isoformat()


def _cli(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(CERTEZA), *args], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=300)


def _dec(n: int, titulo: str, decision: str, supersedes: str = "", why: str = "", discarded: str = "") -> dict:
    return {"id": f"dec-{n:012x}", "date": "2026-12-01", "title": titulo, "decision": decision,
            "discarded": discarded, "why": why, "status": "active", "supersedes": supersedes}


def _proyecto(base: Path, estado: str = "# Estado\n\n- Tarea.\n", lecciones: str = "# Lecciones\n\n- Una.\n",
              notas: dict[str, str] | None = None, decisiones: list[dict] | None = None) -> Path:
    mem = base / "memoria"
    (mem / "notas").mkdir(parents=True)
    (base / "AGENTS.md").write_text("# Proyecto de prueba\n", encoding="utf-8")
    (mem / "estado.md").write_text(estado, encoding="utf-8")
    (mem / "lecciones.md").write_text(lecciones, encoding="utf-8")
    (mem / "decisiones.jsonl").write_text("".join(json.dumps(d, ensure_ascii=False) + "\n"
                                                  for d in decisiones or []), encoding="utf-8")
    for nombre, cuerpo in (notas or {}).items():
        (mem / "notas" / nombre).write_text(cuerpo, encoding="utf-8")
    return base


def _proyecto_mixto(base: Path) -> Path:
    vieja = _dec(1, "Plazo", "El plazo es de 30 días.")
    nueva = _dec(2, "Plazo nuevo", "El plazo es de 14 días.", supersedes=vieja["id"])
    anulada = {**_dec(3, "Tarifa antigua", "Tarifa de 9 euros."), "status": "anulada", "confianza": "cuarentena"}
    notas = {
        "a.md": f"---\nconfirmada: {RECIENTE}\nfuente: prueba\n---\nTexto.\n",
        "b.md": "---\nconfianza: cuarentena\n---\nTexto suelto.\n",
        "c.md": f"---\nconfirmada: {ANTIGUA}\n---\nNota vieja.\n",
    }
    return _proyecto(base, notas=notas, decisiones=[vieja, nueva, anulada])


def _huellas(raiz: Path) -> dict:
    return {p.relative_to(raiz).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(raiz.rglob("*")) if p.is_file()}


def _visor(base: Path) -> str:
    r = _cli("ver", "--carpeta", str(base), "--sin-abrir", "--json")
    assert r.returncode == 0, r.stderr
    return Path(json.loads(r.stdout)["ruta"]).read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# certeza salud
# ---------------------------------------------------------------------------
def test_salud_json_da_cada_metrica_con_su_formula_y_los_valores_esperados(tmp_path):
    base = _proyecto_mixto(tmp_path / "p")
    r = _cli("salud", "--carpeta", str(base), "--json")
    assert r.returncode == 0, r.stderr
    datos = json.loads(r.stdout)
    for clave, met in datos["metricas"].items():
        assert met["formula"].strip(), clave
    assert datos["salud"]["formula"].strip()
    m = datos["metricas"]
    assert (m["notas"]["valor"], m["decisiones"]["valor"]) == (3, 3)
    assert (m["decisiones_vigentes"]["valor"], m["decisiones_sustituidas"]["valor"],
            m["decisiones_anuladas"]["valor"]) == (1, 1, 1)
    assert m["cuarentena"]["valor"] == 2
    assert m["notas_revisar"]["valor"] == 1
    assert m["notas_con_fuente"]["valor"] == 33.3
    assert m["notas_confirmadas"]["valor"] == 66.7
    assert m["estado"]["dentro_limite"] is True
    assert datos["salud"]["valor"] == 72.2


def test_salud_texto_pone_la_formula_debajo_de_cada_metrica(tmp_path):
    base = _proyecto_mixto(tmp_path / "p")
    r = _cli("salud", "--carpeta", str(base))
    assert r.returncode == 0, r.stderr
    metricas = json.loads(_cli("salud", "--carpeta", str(base), "--json").stdout)["metricas"]
    assert "Salud global:" in r.stdout
    assert r.stdout.count("  Fórmula: ") == len(metricas) + 1


def test_salud_sin_memoria_sale_con_error(tmp_path):
    r = _cli("salud", "--carpeta", str(tmp_path))
    assert r.returncode == 2
    assert "No hay memoria/" in r.stderr


def test_salud_no_cambia_la_memoria(tmp_path):
    base = _proyecto_mixto(tmp_path / "p")
    antes = _huellas(base / "memoria")
    assert _cli("salud", "--carpeta", str(base), "--json").returncode == 0
    assert _huellas(base / "memoria") == antes


# ---------------------------------------------------------------------------
# certeza examen
# ---------------------------------------------------------------------------
def test_examen_no_cambia_ni_un_byte_de_la_memoria_real(tmp_path):
    base = _proyecto_mixto(tmp_path / "p")
    antes = _huellas(base / "memoria")
    r = _cli("examen", "--carpeta", str(base), "--json")
    assert r.returncode == 0, r.stderr
    datos = json.loads(r.stdout)
    assert datos["ok"] is True
    assert datos["preguntas"] == 3
    assert _huellas(base / "memoria") == antes
    assert not (base / "memoria" / ".mem").exists()


def test_examen_no_lee_ni_nombra_la_variable_externa():
    codigo = (RAIZ / "comandos" / "examen.py").read_text(encoding="utf-8")
    assert "CERTEZA_EXAMEN_EXTERNO" not in codigo
    assert "environ" not in codigo and "getenv" not in codigo


def test_examen_texto_resume_el_resultado(tmp_path):
    r = _cli("examen", "--carpeta", str(_proyecto_mixto(tmp_path / "p")))
    assert r.returncode == 0, r.stderr
    assert r.stdout.startswith("certeza examen: 3 de 3 preguntas bien")
    assert "la memoria real no cambia" in r.stdout


# ---------------------------------------------------------------------------
# linea temporal SVG y certeza ver
# ---------------------------------------------------------------------------
def test_linea_svg_escapa_cargas_xss_en_fechas_titulos_y_motivos():
    decisiones = [
        {"id": "dec-000000000001", "date": "<img src=x onerror=alert(1)>", "title": f"{XSS[0]} {XSS[1]}",
         "decision": XSS[1],
         "why": XSS[2], "status": "overturned", "superseded_by": "dec-000000000002"},
        {"id": "dec-000000000002", "date": "2026-12-02", "title": f"Nueva {XSS[2]}", "decision": "Nueva",
         "why": XSS[3], "status": "active", "superseded_by": ""},
    ]
    svg = linea_svg(decisiones)
    assert svg.startswith("<svg") and svg.endswith("</svg>")
    assert "<script" not in svg.lower() and "javascript:" not in svg.lower()
    assert "<img" not in svg.lower()
    assert not re.search(r"<[^>]*\son\w+\s*=", svg, re.I)
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in svg
    assert "&quot;&gt;&lt;svg onload=alert(1)&gt;" in svg
    assert "Nueva a &amp; b (vigente)" in svg
    assert svg.count("<path") == 1


def test_linea_svg_sin_decisiones_no_dibuja_nada():
    assert linea_svg([]) == ""


def test_ver_con_cargas_xss_mantiene_csp_y_pone_la_linea_svg(tmp_path):
    vieja = _dec(1, XSS[0], XSS[1], why=XSS[2], discarded=XSS[3])
    nueva = _dec(2, XSS[1], "El plazo nuevo.", supersedes=vieja["id"], why=XSS[0])
    base = _proyecto(tmp_path / "xss", decisiones=[vieja, nueva],
                     notas={"nota.md": f"---\nconfirmada: {RECIENTE}\nfuente: {XSS[0]}\n---\n{XSS[1]}\n"},
                     lecciones=f"# Lecciones\n\n- {XSS[2]}\n")
    html = _visor(base)
    assert CSP in html
    assert "<script" not in html.lower() and "javascript:" not in html.lower()
    assert not re.search(r"<[^>]*\son\w+\s*=", html, re.I)
    assert '<section id="linea">' in html and "<svg" in html
    assert 'href="#linea"' in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html
