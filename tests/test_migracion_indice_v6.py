"""Indice SQLite v5 -> v6 (docs/esquema-registros.md): columnas confianza, canal y capa; copia antes de migrar y
restauracion del v5 si la migracion falla a mitad; y compatibilidad con el mem.py de v0.2.0 (ola-1-ok)."""
from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys

import pytest

from conftest import RAIZ, nota

PROC = {"autor": "Revisora", "agente": "bot", "modelo": "m1", "canal": "mcp"}


def _con(motor, root):
    return sqlite3.connect(motor.index_path(root))


def _version(motor, root) -> int:
    con = _con(motor, root)
    try:
        return con.execute("PRAGMA user_version").fetchone()[0]
    finally:
        con.close()


def _columnas(motor, root) -> list[str]:
    con = _con(motor, root)
    try:
        return [f[1] for f in con.execute("PRAGMA table_info(docs)")]
    finally:
        con.close()


def _foto(motor, root) -> tuple:
    con = _con(motor, root)
    try:
        return (con.execute("PRAGMA user_version").fetchone()[0],
                [f[1] for f in con.execute("PRAGMA table_info(docs)")],
                con.execute("SELECT * FROM docs ORDER BY id").fetchall(),
                con.execute("SELECT * FROM files ORDER BY path").fetchall(),
                con.execute("SELECT id, body FROM docs_fts ORDER BY id").fetchall())
    finally:
        con.close()


def _copias(motor, root) -> list:
    return sorted(p.name for p in motor.index_path(root).parent.glob("*.bak"))


def _datos(root, motor):
    motor.add_decision(root, "Base de datos", "Usar SQLite local", procedencia=PROC, confianza="cuarentena",
                       reindex=False)
    motor.add_decision(root, "Navegador", "Usar Chrome", reindex=False)
    nota(root, "equipo.md", "## Reparto\nla factura la lleva Marta\n", autor="Revisora", confianza="cuarentena",
         capa="equipo")


def _a_v5(motor, root) -> None:
    """Deja el indice como lo deja hoy un motor v5: sin las columnas nuevas y con user_version 5."""
    con = _con(motor, root)
    try:
        if sqlite3.sqlite_version_info < (3, 35, 0):
            pytest.skip("SQLite sin DROP COLUMN")
        for col in ("confianza", "canal", "capa"):
            con.execute(f"ALTER TABLE docs DROP COLUMN {col}")
        con.execute("PRAGMA user_version=5")
        con.commit()
    finally:
        con.close()


def test_indice_nuevo_es_v6_con_columnas(proyecto, motor):
    _datos(proyecto, motor)
    motor.build_index(proyecto)
    assert motor.SCHEMA_VERSION == 6 and _version(motor, proyecto) == 6
    assert _columnas(motor, proyecto)[-3:] == ["confianza", "canal", "capa"]


def test_migra_v5_a_v6_en_caliente_y_rellena_columnas(proyecto, motor):
    _datos(proyecto, motor)
    motor.build_index(proyecto)
    _a_v5(motor, proyecto)
    assert "confianza" not in _columnas(motor, proyecto)
    info = motor.build_index(proyecto)
    assert not info.get("reconstruido"), "migra en caliente, sin tirar el indice"
    assert _version(motor, proyecto) == 6
    con = _con(motor, proyecto)
    try:
        filas = con.execute("SELECT kind, confianza, canal, capa FROM docs ORDER BY kind, title").fetchall()
    finally:
        con.close()
    assert ("decision", "cuarentena", "mcp", "") in filas
    assert ("decision", "verificada", "", "") in filas
    assert ("nota", "cuarentena", "", "equipo") in filas
    assert _copias(motor, proyecto) == [], "la copia previa se borra al acabar bien"
    assert motor.search_docs(proyecto, "factura Marta")


def test_migracion_idempotente_si_las_columnas_ya_estan(proyecto, motor):
    _datos(proyecto, motor)
    motor.build_index(proyecto)
    con = _con(motor, proyecto)
    con.execute("PRAGMA user_version=5")
    con.commit()
    con.close()
    info = motor.build_index(proyecto)
    assert not info.get("reconstruido") and _version(motor, proyecto) == 6


@pytest.mark.parametrize("modo", ["excepcion", "commit_parcial"])
def test_fallo_a_mitad_restaura_el_indice_v5_intacto(proyecto, motor, monkeypatch, modo):
    _datos(proyecto, motor)
    motor.build_index(proyecto)
    _a_v5(motor, proyecto)
    antes = _foto(motor, proyecto)
    copias_vistas: list = []

    def migracion_rota(conn):
        conn.execute("ALTER TABLE docs ADD COLUMN confianza TEXT NOT NULL DEFAULT 'verificada'")
        copias_vistas.extend(_copias(motor, proyecto))
        if modo == "commit_parcial":
            # Peor caso: algo deja la mitad de la migracion confirmada antes de fallar.
            conn.execute("PRAGMA user_version=6")
            conn.execute("COMMIT")
        raise RuntimeError("fallo inyectado a mitad de la migracion")

    monkeypatch.setattr(motor, "_migrar_indice_v6", migracion_rota)
    conn = motor.connect(motor.index_path(proyecto))
    try:
        with pytest.raises(RuntimeError, match="fallo inyectado"):
            motor.ensure_schema(conn)
    finally:
        conn.close()
    assert copias_vistas, "la copia se hace antes de tocar nada"
    assert _foto(motor, proyecto) == antes, "el indice v5 queda tal cual estaba"
    assert _copias(motor, proyecto) == []
    monkeypatch.undo()
    motor.build_index(proyecto)
    assert _version(motor, proyecto) == 6 and "confianza" in _columnas(motor, proyecto)


def test_base_en_memoria_migra_sin_copia(motor):
    conn = sqlite3.connect(":memory:", isolation_level=None)
    try:
        motor.ensure_schema(conn)
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 6
        cols = [f[1] for f in conn.execute("PRAGMA table_info(docs)")]
        assert cols[-3:] == ["confianza", "canal", "capa"]
    finally:
        conn.close()


# ---------------------------------------------------------------------
# Compatibilidad hacia atras con el mem.py de v0.2.0 (ola-1-ok)
# ---------------------------------------------------------------------
@pytest.fixture
def mem_v020(tmp_path):
    r = subprocess.run(["git", "show", "ola-1-ok:plantilla/mem.py"], cwd=RAIZ, capture_output=True)
    if r.returncode != 0 or b"SCHEMA_VERSION = 5" not in r.stdout:
        pytest.skip("sin la etiqueta ola-1-ok en este clon")
    d = tmp_path / "v020"
    d.mkdir()
    p = d / "mem.py"
    p.write_bytes(r.stdout)
    return p


def _viejo(mem_py, root, *args):
    r = subprocess.run([sys.executable, str(mem_py), "--root", str(root), *args], capture_output=True, text=True,
                       encoding="utf-8", cwd=root, env=dict(os.environ))
    assert r.returncode == 0, (args, r.stdout[-500:], r.stderr[-1500:])
    assert "Traceback" not in r.stderr
    return r.stdout


def test_mem_py_v020_reconstruye_un_indice_v6_y_lee_los_campos_nuevos(proyecto, motor, mem_v020):
    _datos(proyecto, motor)
    motor.build_index(proyecto)
    assert _version(motor, proyecto) == 6
    # El motor viejo ve un esquema que no conoce: lo reconstruye como v5 desde los archivos, sin romperse.
    _viejo(mem_v020, proyecto, "index")
    assert _version(motor, proyecto) == 5 and "confianza" not in _columnas(motor, proyecto)
    res = json.loads(_viejo(mem_v020, proyecto, "search", "SQLite", "--json"))
    assert any(r.get("kind") == "decision" for r in (res if isinstance(res, list) else res.get("results", [])))
    assert "Marta" in _viejo(mem_v020, proyecto, "ask", "quien lleva la factura")
    # Lee decisiones.jsonl con procedencia/confianza y anade la suya sin estropear las nuevas.
    _viejo(mem_v020, proyecto, "decide", "--title", "Correo", "--decision", "Usar Fastmail")
    recs = {r["title"]: r for r in motor.load_decisions(proyecto)}
    assert recs["Base de datos"]["procedencia"] == PROC and recs["Base de datos"]["confianza"] == "cuarentena"
    assert "Correo" in recs
    # Y el motor nuevo vuelve a dejarlo en v6 con las columnas rellenas.
    motor.build_index(proyecto)
    assert _version(motor, proyecto) == 6
    con = _con(motor, proyecto)
    try:
        assert con.execute("SELECT confianza, canal FROM docs WHERE title = 'Base de datos'").fetchone() == (
            "cuarentena", "mcp")
    finally:
        con.close()
    assert _copias(motor, proyecto) == []
