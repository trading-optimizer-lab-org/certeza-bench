"""Pruebas de `certeza demo`, `certeza relevo` y `certeza ver` (L12).

El entorno lo aisla conftest (HOME temporal, registro temporal, MEM_NO_SEMANTIC=1). Ninguna prueba usa red ni modelos.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import time
from pathlib import Path

from conftest import RAIZ
from comandos import demo

CERTEZA = RAIZ / "certeza.py"
CSP = ('<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; '
       'style-src \'unsafe-inline\'; base-uri \'none\'; form-action \'none\'">')
CITA = re.compile(r"\[(estado\.md|lecciones\.md|dec-[0-9a-f]{12})\]$")


def _cli(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(CERTEZA), *args], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=300)


def _dec(n: int, titulo: str, decision: str, supersedes: str = "") -> dict:
    return {"id": f"dec-{n:012x}", "date": "2026-12-01", "title": titulo, "decision": decision,
            "discarded": "", "why": "", "status": "active", "supersedes": supersedes}


def _proyecto(base: Path, estado: str = "# Estado\n\n- Primera tarea.\n",
              lecciones: str = "# Lecciones\n\n- 2026-11-02: Revisar el umbral.\n",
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


def _visor(base: Path) -> str:
    r = _cli("ver", "--carpeta", str(base), "--sin-abrir", "--json")
    assert r.returncode == 0, r.stderr
    return Path(json.loads(r.stdout)["ruta"]).read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# certeza demo
# ---------------------------------------------------------------------------
def test_demo_responde_vigente_sustituye_y_se_abstiene_en_menos_de_10_s():
    inicio = time.perf_counter()
    r = _cli("demo", "--json")
    total = time.perf_counter() - inicio
    assert r.returncode == 0, r.stderr
    d = json.loads(r.stdout)
    assert d["ok"] and d["modo"] == "lexico"
    assert d["segundos"] < 10 and total < 10, (d["segundos"], total)
    vigente, sustituida, abstencion = d["pasos"]
    assert vigente["estado"] == "respuesta" and "5000" in vigente["texto"]
    assert sustituida["estado"] == "respuesta" and "14 días" in sustituida["texto"]
    assert "30 días" not in sustituida["texto"]
    assert abstencion["estado"] == "sin_resultados"


def test_demo_texto_legible_muestra_los_tres_pasos():
    r = _cli("demo")
    assert r.returncode == 0, r.stderr
    assert "1. Respuesta con datos vigentes: correcto" in r.stdout
    assert "2. Decisión sustituida: correcto" in r.stdout
    assert "3. Pregunta sin respuesta en la memoria: correcto" in r.stdout


def test_demo_entorno_no_usa_red_ni_modelos_ni_la_casa_del_usuario(tmp_path):
    env = demo._entorno(tmp_path)
    for var in ("MEM_NO_SEMANTIC", "MEM_NO_WORKER", "MEM_NO_AUTO_SYNC", "MEM_NO_LOG"):
        assert env[var] == "1", var
    assert env["HOME"] == str(tmp_path) and env["CERTEZA_HOME"].startswith(str(tmp_path))


def test_demo_con_carpeta_deja_el_ejemplo_y_no_pisa_uno_existente(tmp_path):
    destino = tmp_path / "ejemplo"
    r = _cli("demo", "--carpeta", str(destino))
    assert r.returncode == 0, r.stderr
    decisiones = (destino / "memoria" / "decisiones.jsonl").read_text(encoding="utf-8").splitlines()
    assert len([x for x in decisiones if x.strip()]) == 2
    assert (destino / "memoria" / "notas" / "cuotas.md").is_file()
    otra = _cli("demo", "--carpeta", str(destino))
    assert otra.returncode == 2


# ---------------------------------------------------------------------------
# certeza relevo
# ---------------------------------------------------------------------------
def test_relevo_no_pasa_de_1536_bytes_con_un_proyecto_grande_y_cita_cada_linea(tmp_path):
    estado = "# Estado\n\n## En curso\n" + "".join(
        f"- Tarea {n} con texto de relleno para ocupar espacio en el bloque, incluida la ñ.\n" for n in range(400))
    lecciones = "# Lecciones\n\n" + "".join(
        f"- 2026-11-{n % 28 + 1:02d}: Corrección número {n}, con más detalle de relleno para la prueba.\n"
        for n in range(200))
    decisiones = [_dec(n, f"Decisión {n}", "Texto largo de la decisión, repetido. " * 8) for n in range(150)]
    base = _proyecto(tmp_path / "grande", estado=estado, lecciones=lecciones, decisiones=decisiones)

    r = _cli("relevo", "--carpeta", str(base), "--json")
    assert r.returncode == 0, r.stderr
    d = json.loads(r.stdout)
    assert d["bytes"] == len(d["texto"].encode("utf-8")) <= 1536
    assert d["recortado"] is True
    assert "\nLECCIONES\n" in d["texto"] and "\nDECISIONES VIGENTES\n" in d["texto"], "un estado largo no debe dejar fuera a los demas"
    lineas = [x for x in d["texto"].splitlines() if x.startswith("- ")]
    assert lineas and all(CITA.search(x) for x in lineas), [x for x in lineas if not CITA.search(x)][:3]

    texto_cli = _cli("relevo", "--carpeta", str(base))
    assert texto_cli.returncode == 0, texto_cli.stderr
    assert len(texto_cli.stdout.encode("utf-8")) <= 1536
    assert _cli("relevo", "--carpeta", str(base)).stdout == texto_cli.stdout, "el recorte debe ser determinista"


def test_relevo_proyecto_pequeno_sale_entero_y_se_escribe_en_archivo(tmp_path):
    base = _proyecto(tmp_path / "chico", estado="# Estado\n\n- Migrar el cobro.\n",
                     lecciones="# Lecciones\n\n- 2026-11-02: Revisar el umbral.\n",
                     decisiones=[_dec(1, "Plazo", "El plazo es de 30 días.")])
    salida = tmp_path / "relevo.txt"
    r = _cli("relevo", "--carpeta", str(base), "--salida", str(salida), "--json")
    assert r.returncode == 0, r.stderr
    d = json.loads(r.stdout)
    assert d["recortado"] is False and d["salida"] == str(salida.resolve())
    texto = salida.read_text(encoding="utf-8")
    assert texto == d["texto"]
    assert "[estado.md]" in texto and "[lecciones.md]" in texto and "[dec-000000000001]" in texto


def test_relevo_sin_memoria_sale_con_error(tmp_path):
    r = _cli("relevo", "--carpeta", str(tmp_path))
    assert r.returncode == 2


# ---------------------------------------------------------------------------
# certeza ver
# ---------------------------------------------------------------------------
def test_ver_genera_html_autocontenido_con_csp_y_sin_recursos_externos(tmp_path):
    vieja = _dec(1, "Plazo", "El plazo es de 30 días.")
    nueva = _dec(2, "Plazo nuevo", "El plazo es de 14 días.", supersedes=vieja["id"])
    base = _proyecto(tmp_path / "p", estado="# Estado\n\n- Tarea.\n", decisiones=[vieja, nueva])
    r = _cli("ver", "--carpeta", str(base), "--sin-abrir", "--json")
    assert r.returncode == 0, r.stderr
    info = json.loads(r.stdout)
    assert info["abierto"] is False
    assert info["ruta"].endswith(str(Path("memoria") / ".mem" / "visor.html"))
    html = Path(info["ruta"]).read_text(encoding="utf-8")

    assert CSP in html
    assert "<script" not in html.lower()
    assert "src=" not in html.lower()
    assert not re.search(r"(href|src)\s*=\s*[\"']?\s*https?://", html, re.I)
    assert not re.search(r"url\(\s*[\"']?https?:", html, re.I)
    assert "<link" not in html.lower() and "@import" not in html


def test_ver_escapa_scripts_y_atributos_de_notas_y_decisiones(tmp_path):
    carga = "<script>alert(1)</script>"
    img = "<img src=x onerror=alert(1)>"
    base = _proyecto(
        tmp_path / "xss",
        estado=f"# Estado\n\n- {carga} {img}\n",
        lecciones=f"# Lecciones\n\n- 2026-11-02: {img} javascript:alert(1)\n",
        notas={"a'&b=onerror=alert(1).md": f"---\nconfirmada: 2026-12-01\nfuente: prueba\n---\n{carga}\n{img}\n"},
        decisiones=[{**_dec(1, img, carga), "why": '"><script>alert(2)</script>'}],
    )
    html = _visor(base)
    assert "<script" not in html.lower()
    assert "<img" not in html.lower()
    assert not re.search(r"<[^>]*onerror", html, re.I)
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html
    assert "&lt;img src=x onerror=alert(1)&gt;" in html
    assert "a&#x27;&amp;b=onerror=alert(1).md" in html
    assert 'href="javascript:' not in html.lower() and 'src="javascript:' not in html.lower()


def test_ver_muestra_vigentes_y_sustituidas_con_enlace_a_la_que_sustituye(tmp_path):
    vieja = _dec(1, "Plazo", "El plazo es de 30 días.")
    nueva = _dec(2, "Plazo nuevo", "El plazo es de 14 días.", supersedes=vieja["id"])
    html = _visor(_proyecto(tmp_path / "dec", decisiones=[vieja, nueva]))
    assert "<h3>Vigentes (1)</h3>" in html and "<h3>Sustituidas (1)</h3>" in html
    assert "Sustituida por" in html and 'href="#d2"' in html
    assert "El plazo es de 30 días." in html and "El plazo es de 14 días." in html


def test_certeza_registra_los_tres_comandos_nuevos():
    r = _cli("--help")
    assert r.returncode == 0, r.stderr
    for orden in ("demo", "relevo", "ver"):
        assert re.search(rf"^\s+{orden}\s", r.stdout, re.M), orden


# Puerta P1: enlaces fuera de memoria/, superseded_by que no es texto y caracteres sueltos
def test_p1_visor_y_relevo_no_siguen_enlaces_fuera_de_memoria(tmp_path):
    import os

    import pytest

    from visor import generar

    secreto = tmp_path / "fuera" / "privado.md"
    secreto.parent.mkdir()
    secreto.write_text("# Privado\nCLAVE-FUERA-DE-MEMORIA\n", encoding="utf-8")
    p = _proyecto(tmp_path / "p")
    try:
        os.symlink(secreto, p / "memoria" / "notas" / "enlace.md")
        (p / "memoria" / "lecciones.md").unlink()
        os.symlink(secreto, p / "memoria" / "lecciones.md")
    except (OSError, NotImplementedError):
        pytest.skip("este sistema no deja crear enlaces simbolicos")
    datos = generar.leer_memoria(p)
    assert "enlace.md" not in [n for n, _ in datos["notas"]] and datos["lecciones"] == ""
    assert "CLAVE-FUERA-DE-MEMORIA" not in generar.html_memoria(p)


def test_p1_visor_aguanta_superseded_by_raro_y_caracteres_sueltos(tmp_path):
    from visor import generar

    rara = {**_dec(1, "Lista", "x"), "status": "superseded", "superseded_by": ["dec-000000000002"]}
    suelto = _dec(2, "Suelto \ud800", "y")
    p = _proyecto(tmp_path / "p")
    (p / "memoria" / "decisiones.jsonl").write_text("".join(json.dumps(d) + "\n" for d in (rara, suelto)),
                                                    encoding="utf-8")  # json escapa el surrogate como \ud800
    salida = generar.escribir(p, tmp_path / "visor.html")
    texto = salida.read_text(encoding="utf-8")
    assert "Suelto" in texto and "dec-000000000002" in texto
