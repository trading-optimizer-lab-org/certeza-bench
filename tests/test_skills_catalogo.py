"""Tests para skills_catalogo.py (índice híbrido bajo demanda de skills)."""
from __future__ import annotations

from pathlib import Path

import skills_catalogo as sc


def _crear_skill(raiz: Path, nombre: str, desc: str, cuerpo: str = "") -> Path:
    d = raiz / nombre
    d.mkdir(parents=True, exist_ok=True)
    p = d / "SKILL.md"
    p.write_text(f"---\nname: {nombre}\ndescription: {desc}\n---\n\n# {nombre}\n\n{cuerpo}\n", encoding="utf-8")
    return p


def test_indexar_y_buscar_lexico_es_en(tmp_path: Path):
    cat = tmp_path / "catalogo"
    db = tmp_path / "skills.db"
    _crear_skill(cat, "cro", "When the user wants more conversions from a landing page or form.")
    _crear_skill(cat, "chrome-extensions", "Build and publish Chrome Extensions using Manifest V3.")
    _crear_skill(cat, "e2e-testing", "Playwright E2E testing patterns and Page Object Model.")
    _crear_skill(cat, "security-audit", "Security vulnerability review and penetration testing.")
    _crear_skill(cat, "obsidian-bases", "Create and edit Obsidian Bases (.base files) with views and formulas.")

    ix = sc.indexar_catalogo(catalogo=cat, db_path=db, con_semantico=False)
    assert ix["total"] == 5
    assert ix["reindexado"] is True

    # Segunda vez sin cambios: no reindexa
    ix2 = sc.indexar_catalogo(catalogo=cat, db_path=db, con_semantico=False)
    assert ix2["reindexado"] is False

    # Consultas en español encuentran skills redactadas en inglés
    r1 = sc.buscar_skills("subir conversion de una landing", limit=3, catalogo=cat, db_path=db, con_semantico=False)
    assert r1["resultados"][0]["nombre"] == "cro"

    r2 = sc.buscar_skills("crear una extension de Chrome Manifest V3", limit=3, catalogo=cat, db_path=db, con_semantico=False)
    assert r2["resultados"][0]["nombre"] == "chrome-extensions"

    r3 = sc.buscar_skills("pruebas E2E con Playwright", limit=3, catalogo=cat, db_path=db, con_semantico=False)
    assert r3["resultados"][0]["nombre"] == "e2e-testing"

    r4 = sc.buscar_skills("auditar vulnerabilidades de seguridad", limit=3, catalogo=cat, db_path=db, con_semantico=False)
    assert r4["resultados"][0]["nombre"] == "security-audit"

    r5 = sc.buscar_skills("notas y bases en Obsidian", limit=3, catalogo=cat, db_path=db, con_semantico=False)
    assert r5["resultados"][0]["nombre"] == "obsidian-bases"


def test_leer_y_auto_reindex_al_anadir_skill(tmp_path: Path):
    cat = tmp_path / "catalogo"
    db = tmp_path / "skills.db"
    _crear_skill(cat, "vitest", "Vitest unit testing framework for Vite.", "Usa vi.mock para mocks.")

    res = sc.buscar_skills("vitest", limit=3, catalogo=cat, db_path=db, con_semantico=False)
    assert len(res["resultados"]) == 1

    # Añadimos una skill nueva: buscar debe auto-reindexar sin llamar a indexar
    _crear_skill(cat, "pricing", "Set pricing tiers, freemium and willingness to pay.")
    res2 = sc.buscar_skills("precios y tarifas", limit=3, catalogo=cat, db_path=db, con_semantico=False)
    assert res2["resultados"][0]["nombre"] == "pricing"

    ruta, contenido = sc.leer_skill("vitest", catalogo=cat)
    assert ruta is not None
    assert "vi.mock" in contenido

    ruta_err, msg = sc.leer_skill("no-existe", catalogo=cat)
    assert ruta_err is None
    assert "no encontrada" in msg.lower()
