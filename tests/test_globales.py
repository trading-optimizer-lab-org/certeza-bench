"""Tests de sincronizacion global de skills (incluyendo Hermes) y reglas compartidas."""
from __future__ import annotations

from pathlib import Path

import certeza


def test_propagar_skills_incluye_hermes_si_existe(tmp_path: Path, monkeypatch) -> None:
    fake_home = tmp_path / "home"
    fake_local = tmp_path / "local"
    (fake_local / "hermes" / "skills").mkdir(parents=True)
    (fake_home / ".hermes" / "skills").mkdir(parents=True)

    monkeypatch.setattr(Path, "home", classmethod(lambda cls: fake_home))
    monkeypatch.setenv("LOCALAPPDATA", str(fake_local))
    monkeypatch.setattr(
        certeza,
        "DESTINOS_SKILLS",
        [fake_home / ".claude" / "skills", fake_home / ".agents" / "skills"],
    )

    destinos = certeza.destinos_skills()
    assert fake_home / ".claude" / "skills" in destinos
    assert fake_home / ".agents" / "skills" in destinos
    assert fake_local / "hermes" / "skills" / "productivity" in destinos
    assert fake_home / ".hermes" / "skills" / "productivity" in destinos

    # Antes de propagar debe avisar
    avisos_antes = certeza.diagnosticar_skills_globales()
    assert avisos_antes

    cambios = certeza.propagar_skills(dry_run=False)
    assert any("metaharness" in c for c in cambios)
    assert (fake_local / "hermes" / "skills" / "productivity" / "metaharness" / "SKILL.md").is_file()
    assert (fake_home / ".hermes" / "skills" / "productivity" / "memoria" / "SKILL.md").is_file()

    # Segunda vez idempotente y sin avisos
    assert certeza.propagar_skills(dry_run=False) == []
    assert certeza.diagnosticar_skills_globales() == []


def test_propagar_skills_no_crea_hermes_si_no_instalado(tmp_path: Path, monkeypatch) -> None:
    fake_home = tmp_path / "home"
    fake_local = tmp_path / "local"
    fake_home.mkdir(exist_ok=True)
    fake_local.mkdir(exist_ok=True)

    monkeypatch.setattr(Path, "home", classmethod(lambda cls: fake_home))
    monkeypatch.setenv("LOCALAPPDATA", str(fake_local))
    monkeypatch.setattr(
        certeza,
        "DESTINOS_SKILLS",
        [fake_home / ".claude" / "skills", fake_home / ".agents" / "skills"],
    )

    destinos = certeza.destinos_skills()
    assert len(destinos) == 2
    certeza.propagar_skills(dry_run=False)
    assert not (fake_local / "hermes").exists()
    assert not (fake_home / ".hermes").exists()


def test_propagar_reglas_globales_preserva_contenido_y_crlf(tmp_path: Path, monkeypatch) -> None:
    fake_home = tmp_path / "home"
    fake_local = tmp_path / "local"

    claude = fake_home / ".claude" / "CLAUDE.md"
    codex = fake_home / ".codex" / "AGENTS.md"
    gemini = fake_home / ".gemini" / "config" / "GEMINI.md"
    hermes = fake_local / "hermes" / "SOUL.md"
    for p in (claude, codex, gemini, hermes):
        p.parent.mkdir(parents=True, exist_ok=True)

    claude.write_bytes(b"# Claude propio\r\nRegla Claude intacta.\r\n")
    codex.write_text("# Codex propio\nRegla Codex intacta.\n", encoding="utf-8")
    gemini.write_text("# Antigravity propio\nRegla AGY intacta.\n", encoding="utf-8")
    hermes.write_text("# Hermes propio\nRegla WhatsApp intacta.\n", encoding="utf-8")

    monkeypatch.setattr(Path, "home", classmethod(lambda cls: fake_home))
    monkeypatch.setenv("LOCALAPPDATA", str(fake_local))

    avisos_antes = certeza.diagnosticar_reglas_globales()
    assert len(avisos_antes) == 4

    # Dry-run no modifica archivos
    cambios_dry = certeza.propagar_reglas_globales(dry_run=True)
    assert len(cambios_dry) == 4
    assert certeza.REGLAS_INICIO not in codex.read_text(encoding="utf-8")

    # Aplicacion real
    cambios = certeza.propagar_reglas_globales(dry_run=False)
    assert len(cambios) == 4
    assert certeza.diagnosticar_reglas_globales() == []
    assert certeza.propagar_reglas_globales(dry_run=False) == []

    # Verifica que se preserva el contenido especifico de cada entorno y CRLF en Claude
    claude_bytes = claude.read_bytes()
    assert b"Regla Claude intacta.\r\n" in claude_bytes
    assert certeza.REGLAS_INICIO.encode("utf-8") in claude_bytes
    assert b"\r\n" in claude_bytes and b"\n" not in claude_bytes.replace(b"\r\n", b"")

    for p, marca in ((codex, "Regla Codex intacta."), (gemini, "Regla AGY intacta."), (hermes, "Regla WhatsApp intacta.")):
        txt = p.read_text(encoding="utf-8")
        assert marca in txt
        assert certeza.REGLAS_INICIO in txt and certeza.REGLAS_FIN in txt
        assert "anti-CENTRAL" in txt

    # Si alguien edita el bloque gestionado, doctor lo detecta y propagar lo repara sin tocar lo propio
    codex.write_text(codex.read_text(encoding="utf-8").replace("anti-CENTRAL", "ROTO"), encoding="utf-8")
    assert len(certeza.diagnosticar_reglas_globales()) == 1
    assert len(certeza.propagar_reglas_globales(dry_run=False)) == 1
    assert "anti-CENTRAL" in codex.read_text(encoding="utf-8")
    assert "Regla Codex intacta." in codex.read_text(encoding="utf-8")


def test_reglas_personales_se_anaden_tras_la_plantilla(tmp_path: Path, monkeypatch) -> None:
    fake_home = tmp_path / "home"
    claude = fake_home / ".claude" / "CLAUDE.md"
    claude.parent.mkdir(parents=True)
    claude.write_text("# Propio\n", encoding="utf-8")
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: fake_home))
    monkeypatch.delenv("LOCALAPPDATA", raising=False)

    # Sin archivo personal: solo la plantilla generica.
    assert certeza.propagar_reglas_globales() != []
    texto = claude.read_text(encoding="utf-8")
    assert "anti-CENTRAL" in texto and "Preferencia de prueba" not in texto

    # Con archivo personal (BOM y CRLF incluidos): va dentro del bloque, despues de la plantilla.
    personal = fake_home / ".certeza" / "reglas-personales.md"
    personal.parent.mkdir(parents=True)
    personal.write_bytes("﻿### Mias\r\n- Preferencia de prueba.\r\n".encode("utf-8"))
    assert certeza.diagnosticar_reglas_globales() != [], "doctor detecta que faltan las personales"
    certeza.propagar_reglas_globales()
    texto = claude.read_text(encoding="utf-8")
    i, f = texto.index(certeza.REGLAS_INICIO), texto.index(certeza.REGLAS_FIN)
    bloque = texto[i:f]
    assert bloque.index("anti-CENTRAL") < bloque.index("- Preferencia de prueba.")
    assert "﻿" not in bloque and "\r" not in bloque
    assert certeza.diagnosticar_reglas_globales() == []

    # Si se borra el archivo personal, el bloque vuelve a ser solo la plantilla.
    personal.unlink()
    assert certeza.diagnosticar_reglas_globales() != []
    certeza.propagar_reglas_globales()
    assert "Preferencia de prueba" not in claude.read_text(encoding="utf-8")
