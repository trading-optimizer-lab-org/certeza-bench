"""F18 + F42: consulta a fecha (`mem.py ask --a-fecha`, motor/temporal.py). Decisiones por su cadena de
sustituciones, notas por su historial de Git y "no consta" cuando no hay historia. Sin red ni modelos."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import crear_proyecto, nota

RAIZ = Path(__file__).resolve().parents[1]

CUERPOS = {  # nota de proveedores en tres commits con fecha distinta
    "2026-01-15": "## Transporte\nEl proveedor de transporte es Logística Alfa.\n",
    "2026-03-15": "## Transporte\nEl proveedor de transporte es Logística Beta.\n",
    "2026-06-15": "## Transporte\nEl proveedor de transporte es Logística Gamma.\n",
}


def _mem(root: Path, *args: str, ok: bool = True) -> subprocess.CompletedProcess:
    r = subprocess.run([sys.executable, str(root / "memoria" / "mem.py"), *args], cwd=root, capture_output=True,
                       env=dict(os.environ, PYTHONIOENCODING="utf-8"), timeout=120)
    if ok:
        assert r.returncode == 0, r.stderr.decode("utf-8", "replace")
    return r


def _git(root: Path, *args: str, fecha: str = "2026-01-01") -> None:
    env = dict(os.environ, GIT_AUTHOR_NAME="prueba", GIT_AUTHOR_EMAIL="prueba@example.invalid",
               GIT_COMMITTER_NAME="prueba", GIT_COMMITTER_EMAIL="prueba@example.invalid",
               GIT_AUTHOR_DATE=f"{fecha}T12:00:00+00:00", GIT_COMMITTER_DATE=f"{fecha}T12:00:00+00:00")
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True, env=env, timeout=30)


def _con_historial(root: Path) -> Path:
    """Repo Git con la nota de proveedores en 3 fechas y, en disco, una cuarta version sin commit."""
    _git(root, "init", "-q")
    for fecha, cuerpo in CUERPOS.items():
        nota(root, "proveedores.md", cuerpo)
        _git(root, "add", "-A", fecha=fecha)
        _git(root, "commit", "-q", "-m", f"proveedores {fecha}", fecha=fecha)
    return nota(root, "proveedores.md", "## Transporte\nEl proveedor de transporte es Logística Delta.\n")


@pytest.fixture
def cadena(proyecto, motor):
    """Base de datos: PostgreSQL (2026-01-10) -> MySQL (2026-03-01) -> SQLite (2026-06-01)."""
    a = motor.add_decision(proyecto, "Base de datos", "Usar PostgreSQL", fecha="2026-01-10", reindex=False)
    b = motor.add_decision(proyecto, "Base de datos", "Usar MySQL", supersedes=a["id"], fecha="2026-03-01",
                           reindex=False)
    c = motor.add_decision(proyecto, "Base de datos", "Usar SQLite", supersedes=b["id"], fecha="2026-06-01",
                           reindex=False)
    return proyecto, a["id"], b["id"], c["id"]


def _a_fecha(motor, root: Path, did: str, fecha: str) -> dict:
    return motor.temporal_decision_a_fecha(motor.temporal_cadenas(motor.read_decisions_raw(root)[0]), did, fecha)


# ---------------------------------------------------------------------
# Fecha estricta
# ---------------------------------------------------------------------
@pytest.mark.parametrize("malo", ["2026-02-30", "2026-13-01", "26-01-01", "2026/01/01", "2026-1-1", "--output=x",
                                  "2026-01-01; rm -rf /", "2026-01-01\n", "２０２６-01-01", "HEAD~1",
                                  "2026-01-01..HEAD", "", None, 20260101])
def test_fecha_invalida_o_inyeccion_se_rechaza(motor, malo):
    with pytest.raises(ValueError):
        motor.temporal_validar_fecha(malo)


def test_fecha_valida_y_bisiesto(motor):
    assert motor.temporal_validar_fecha("2024-02-29") == "2024-02-29"
    with pytest.raises(ValueError):
        motor.temporal_validar_fecha("2026-02-29")


# ---------------------------------------------------------------------
# Decisiones
# ---------------------------------------------------------------------
def test_decision_antes_de_crearse_no_existia(cadena, motor):
    root, a, _, _ = cadena
    r = _a_fecha(motor, root, a, "2026-01-09")
    assert r["estado"] == "no_existia" and r["fecha"] == "2026-01-10"


def test_decision_original_antes_de_supersede(cadena, motor):
    root, a, b, _ = cadena
    r = _a_fecha(motor, root, a, "2026-02-01")
    assert r["estado"] == "vigente" and r["id"] == a
    assert r["despues"] == f"sustituida el 2026-03-01 por {b}"


def test_decision_nueva_tras_supersede_y_el_mismo_dia(cadena, motor):
    root, a, b, _ = cadena
    assert _a_fecha(motor, root, a, "2026-03-01")["id"] == b  # creada ese dia: ya cuenta
    assert _a_fecha(motor, root, a, "2026-04-01")["id"] == b


@pytest.mark.parametrize("fecha,esperada", [("2026-01-09", None), ("2026-02-01", 0), ("2026-04-01", 1),
                                            ("2026-07-01", 2)])
def test_cadena_de_tres_desde_cualquier_eslabon(cadena, motor, fecha, esperada):
    root, *ids = cadena
    for did in ids:
        r = _a_fecha(motor, root, did, fecha)
        if esperada is None:
            assert r["estado"] == "no_existia" and (r["id"], r["fecha"]) == (ids[0], "2026-01-10")
        else:
            assert r["estado"] == "vigente" and r["id"] == ids[esperada]
    if esperada == 2:
        assert _a_fecha(motor, root, ids[0], fecha)["despues"] == "sigue vigente"


def test_anulada_en_medio_da_no_consta(cadena, motor):
    root, a, b, c = cadena
    motor.anular_decisiones(root, [b], "error al copiar", reindex=False)
    r = _a_fecha(motor, root, c, "2026-04-01")
    assert r["estado"] == "no_consta" and r["id"] == b and "anuló" in r["motivo"]
    assert _a_fecha(motor, root, c, "2026-02-01")["id"] == a
    assert _a_fecha(motor, root, a, "2026-07-01")["id"] == c


def test_ask_a_fecha_decisiones_cli(cadena, motor):
    root, a, b, c = cadena
    motor.build_index(root)
    out = motor.temporal_ask(root, "que base de datos usamos", "2026-02-01")
    assert out["estado"] == "respuesta" and out["top"]["id"] == a and out["pasaje"] == "Usar PostgreSQL"
    assert out["texto"].startswith("[A FECHA 2026-02-01] ") and "sustituida el 2026-03-01" in out["texto"]
    assert motor.temporal_ask(root, "que base de datos usamos", "2026-04-01")["pasaje"] == "Usar MySQL"
    antes = motor.temporal_ask(root, "que base de datos usamos", "2025-12-31")
    assert antes["estado"] == "no_consta" and "aún no existía" in antes["texto"] and "SQLite" not in antes["texto"]
    txt = _mem(root, "ask", "que base de datos usamos", "--a-fecha", "2026-04-01").stdout.decode("utf-8")
    assert txt.startswith("[A FECHA 2026-04-01] ") and "Usar MySQL" in txt and "SQLite" not in txt
    js = json.loads(_mem(root, "ask", "que base de datos usamos", "--a-fecha", "2026-04-01", "--json").stdout)
    assert js["top"]["id"] == b and js["a_fecha"] == "2026-04-01"


# ---------------------------------------------------------------------
# Notas con historial de Git
# ---------------------------------------------------------------------
@pytest.mark.parametrize("fecha,esperado", [("2026-02-01", "Alfa"), ("2026-03-15", "Beta"), ("2026-05-31", "Beta"),
                                            ("2026-07-01", "Gamma")])
def test_nota_con_commits_en_tres_fechas(proyecto, motor, fecha, esperado):
    _con_historial(proyecto)
    out = motor.temporal_ask(proyecto, "proveedor de transporte", fecha)
    assert out["estado"] == "respuesta" and out["origen"] == "git", out["texto"]
    assert f"Logística {esperado}" in out["pasaje"]
    assert "Delta" not in out["texto"]  # la version sin commit nunca se da por historica
    assert out["top"]["file"] == "memoria/notas/proveedores.md" and "commit" in out["top"]["detalle"]


def test_nota_antes_del_primer_commit_no_consta(proyecto, motor):
    _con_historial(proyecto)
    out = motor.temporal_ask(proyecto, "proveedor de transporte", "2026-01-14")
    assert out["estado"] == "no_consta" and out["top"] is None
    assert "no consta" in out["texto"] and "Alfa" not in out["texto"] and "Delta" not in out["texto"]


def test_nota_sin_git_no_consta_y_no_da_el_texto_de_hoy(proyecto, motor):
    nota(proyecto, "proveedores.md", "## Transporte\nEl proveedor de transporte es Logística Delta.\n")
    out = motor.temporal_ask(proyecto, "proveedor de transporte", "2026-02-01")
    assert out["estado"] == "no_consta" and out["banda"] == "NO CONSTA"
    assert "Delta" not in out["texto"] and "no tiene historial de Git" in out["texto"]
    txt = _mem(proyecto, "ask", "proveedor de transporte", "--a-fecha", "2026-02-01").stdout.decode("utf-8")
    assert "No consta" in txt and "Delta" not in txt


def test_nota_sin_commits_en_repo_git_no_consta(proyecto, motor):
    _git(proyecto, "init", "-q")
    nota(proyecto, "proveedores.md", "## Transporte\nEl proveedor de transporte es Logística Delta.\n")
    out = motor.temporal_ask(proyecto, "proveedor de transporte", "2026-12-01")
    assert out["estado"] == "no_consta" and "Delta" not in out["texto"]


@pytest.mark.parametrize("rel", ["-p", "--output=x.md", "../fuera.md", ":(glob)*.md", "C:/x.md", "/etc/x.md",
                                 "memoria/notas/a\nb.md"])
def test_rutas_peligrosas_no_llegan_a_git(proyecto, motor, rel):
    _con_historial(proyecto)
    assert motor.temporal_version_git(proyecto, rel, "2026-07-01")["estado"] == "sin_historial"


def test_inyeccion_en_la_fecha_no_ejecuta_git(proyecto, motor, monkeypatch):
    _con_historial(proyecto)
    llamadas = []
    monkeypatch.setattr(motor, "_temporal_git", lambda *a: llamadas.append(a))
    for malo in ("--output=pwned", "2026-01-01 --all", "HEAD"):
        with pytest.raises(ValueError):
            motor.temporal_version_git(proyecto, "memoria/notas/proveedores.md", malo)
    assert llamadas == [] and not (proyecto / "pwned").exists()
    r = _mem(proyecto, "ask", "proveedor", "--a-fecha", "2026-02-30", ok=False)
    assert r.returncode == 2 and b"no existe" in r.stderr


# ---------------------------------------------------------------------
# Cero impacto sin --a-fecha
# ---------------------------------------------------------------------
def test_sin_a_fecha_la_salida_es_identica_byte_a_byte(cadena, motor, capsys):
    root = cadena[0]
    nota(root, "proveedores.md", "## Transporte\nEl proveedor de transporte es Logística Delta.\n")
    for q in ("que base de datos usamos", "proveedor de transporte", "kumquat zorrocotroco"):
        out = motor.ask(root, q)
        esperado = out["texto"] + (f"\n{out['texto_zona_gris']}" if out.get("texto_zona_gris") else "") + "\n"
        assert _mem(root, "ask", q).stdout.decode("utf-8").replace("\r\n", "\n") == esperado
        js = json.loads(_mem(root, "ask", q, "--json").stdout)
        assert "a_fecha" not in js and js["texto"] == out["texto"]
    args = type("A", (), {"a_fecha": None})()
    assert motor._temporal_manejar_ask(root, args) is False
    assert capsys.readouterr().out == ""


def test_proyecto_nuevo_sin_decisiones_ni_git(tmp_path, motor):
    root = crear_proyecto(tmp_path, "vacio")
    out = motor.temporal_ask(root, "algo que no existe", "2026-01-01")
    assert out["estado"] == "no_consta" and out["texto"] == "[A FECHA 2026-01-01] No consta: sin resultados."
