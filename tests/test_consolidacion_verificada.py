"""F45 (consolidacion verificada contra la fuente) y F11 (Obsidian sin plugin). Sin modelos ni red."""
from __future__ import annotations

import hashlib
import sqlite3
from datetime import date
from pathlib import Path

from conftest import nota
from ingesta import escribir, flujo, verificacion
from test_ingesta import buscar_id, chat_basico, foto, hecho, ids_por_texto, resultado

NOTA = "tarifas-de-envio.md"


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _notas(root: Path) -> dict[str, str]:
    return {p.name: _sha(p) for p in (root / "memoria" / "notas").glob("*.md")}


def _ingerir(proyecto: Path, tmp_path: Path) -> tuple[Path, str]:
    chat = chat_basico(tmp_path)
    lote = flujo.preparar(proyecto, chat)["lotes"][0]
    ids = ids_por_texto(proyecto, lote)
    resultado(proyecto, lote, [hecho("50 €", "2026-01-10", buscar_id(ids, "50 euros")),
                               hecho("65 €", "2026-05-15", buscar_id(ids, "65 €"))])
    escribir.aplicar(proyecto, lote)
    return chat, lote


def _avisos_fuente(motor, root: Path) -> list[str]:
    return [a for a in motor.lint_project(root) if "sale de la fuente" in a]


# --------------------------------------------------------------------------- F45
def test_la_nota_generada_lleva_la_huella_de_su_fuente(proyecto, tmp_path, motor):
    chat, _ = _ingerir(proyecto, tmp_path)
    texto = (proyecto / "memoria" / "notas" / NOTA).read_text(encoding="utf-8")
    cabecera, cuerpo = texto.split("\n---\n", 1)
    assert f'fuente_sha:\n  - "chat:{chat.stat().st_size}:{_sha(chat)}"' in cabecera
    assert "\ngenerada: certeza-ingerir\n" in texto[:600]  # sigue reconociendose como generada
    assert _sha(chat) not in cuerpo
    assert motor.fuente_sha_items(texto) == [("chat", chat.stat().st_size, _sha(chat))]
    # La huella va en la cabecera: no entra en el texto que se indexa.
    motor.build_index(proyecto)
    con = sqlite3.connect(motor.index_path(proyecto))
    try:
        assert con.execute("SELECT count(*) FROM docs_fts WHERE docs_fts MATCH ?", (f'"{_sha(chat)}"',)).fetchone()[0] == 0
        assert con.execute("SELECT count(*) FROM docs_fts WHERE docs_fts MATCH 'fuente_sha'").fetchone()[0] == 0
    finally:
        con.close()


def test_fuente_sin_cambios_no_se_marca(proyecto, tmp_path, motor, entorno_aislado):
    _ingerir(proyecto, tmp_path)
    assert verificacion.revisar(proyecto) == []
    assert _avisos_fuente(motor, proyecto) == []
    inf = flujo.consolidar(proyecto, hoy=date(2026, 6, 1))
    assert inf["fuente_cambiada"] == [] and NOTA not in inf["revisar"]


def test_fuente_que_solo_crece_no_se_marca(proyecto, tmp_path, motor):
    chat, _ = _ingerir(proyecto, tmp_path)
    with open(chat, "a", encoding="utf-8") as fh:
        fh.write("17/05/2026, 09:00 - Ana: Mensaje nuevo al final\n")
    assert verificacion.revisar(proyecto) == []
    assert _avisos_fuente(motor, proyecto) == []


def test_fuente_cambiada_marca_revisar_sin_reescribir_la_nota(proyecto, tmp_path, motor, entorno_aislado):
    chat, _ = _ingerir(proyecto, tmp_path)
    antes = _notas(proyecto)
    chat.write_text(chat.read_text(encoding="utf-8").replace("50 euros", "55 euros"), encoding="utf-8")
    rev = verificacion.revisar(proyecto)
    assert [(r["nota"], r["fuente"]) for r in rev] == [(NOTA, "chat")]
    assert rev[0]["aviso"].startswith("[REVISAR]")
    avisos = _avisos_fuente(motor, proyecto)
    assert len(avisos) == 1 and avisos[0].startswith(f"[REVISAR] la nota {NOTA}")
    inf = flujo.consolidar(proyecto, hoy=date(2026, 6, 1))
    assert [r["nota"] for r in inf["fuente_cambiada"]] == [NOTA] and NOTA in inf["revisar"]
    assert _notas(proyecto) == antes  # ni lint ni consolidar reescriben la nota (mismo hash)


def test_fuente_borrada_o_sin_ruta_no_se_marca(proyecto, tmp_path, motor):
    chat, _ = _ingerir(proyecto, tmp_path)
    chat.unlink()  # la fuente ya no esta: no se puede comprobar, no es un cambio
    assert verificacion.revisar(proyecto) == []
    assert motor.estado_fuente(None, 10, "0" * 64) == "desconocida"


def test_confirmar_a_mano_renueva_la_huella_y_quita_el_aviso(proyecto, tmp_path, motor):
    chat, _ = _ingerir(proyecto, tmp_path)
    p = proyecto / "memoria" / "notas" / NOTA
    cuerpo_antes = p.read_text(encoding="utf-8").split("\n---\n", 1)[1]
    chat.write_text(chat.read_text(encoding="utf-8").replace("50 euros", "55 euros"), encoding="utf-8")
    assert verificacion.revisar(proyecto)
    motor.confirm_note(proyecto, NOTA)
    assert verificacion.revisar(proyecto) == []
    texto = p.read_text(encoding="utf-8")
    assert f'"chat:{chat.stat().st_size}:{_sha(chat)}"' in texto
    assert texto.split("\n---\n", 1)[1] == cuerpo_antes  # el contenido de la nota no se toca


def test_deshacer_sigue_restaurando_exacto_con_huella(proyecto, tmp_path, motor):
    antes = foto(proyecto)
    chat, lote = _ingerir(proyecto, tmp_path)
    assert foto(proyecto) != antes
    des = escribir.deshacer(proyecto, lote)
    assert des["conflictos"] == [] and foto(proyecto) == antes
    otra = escribir.aplicar(proyecto, lote)
    assert NOTA.replace(".md", "") in " ".join(otra["archivos"])
    assert "fuente_sha:" in (proyecto / "memoria" / "notas" / NOTA).read_text(encoding="utf-8")


def test_nota_sin_huella_o_a_mano_no_cambia(proyecto, motor):
    nota(proyecto, "manual.md", "# Manual\n\nNota escrita a mano sin fuente de ingesta.")
    assert motor.fuente_sha_items((proyecto / "memoria" / "notas" / "manual.md").read_text(encoding="utf-8")) == []
    assert verificacion.revisar(proyecto) == []
    assert verificacion.con_fuente_sha("---\nfuente: x\n---\n# T\n", []) == "---\nfuente: x\n---\n# T\n"


# --------------------------------------------------------------------------- F11 Obsidian
OBSIDIAN = """---
tags:
  - logistica
  - clientes/norte
aliases:
  - Ruta del norte
  - Reparto norte
created: 2026-11-02
updated: 2026-12-01
confirmada: 2026-12-01
fuente: prueba
description: >
  Quien lleva la ruta
  y a que hora sale
---
# Ruta norte

> [!note] Horario de salida
> La furgoneta sale a las 7:00 del almacen.

> [!warning]
> Los lunes hay retraso.

Coordina [[equipo-reparto|el equipo de reparto]] y sigue [[procedimientos#Carga de la furgoneta]].

| Persona | Enlace |
|---|---|
| Marta | [[marta-ruiz\\|Marta]] |
"""


def _filas(motor, root: Path, sql: str, args: tuple = ()) -> list[tuple]:
    con = sqlite3.connect(motor.index_path(root))
    try:
        return con.execute(sql, args).fetchall()
    finally:
        con.close()


def test_obsidian_frontmatter_alias_tags_y_texto_en_bloque(motor):
    meta, cuerpo = motor.parse_frontmatter(OBSIDIAN)
    assert meta["tags"] == "logistica, clientes/norte"
    assert meta["aliases"] == "Ruta del norte, Reparto norte"
    assert meta["created"] == "2026-11-02" and meta["updated"] == "2026-12-01"
    assert meta["confirmada"] == "2026-12-01" and meta["fuente"] == "prueba"
    assert meta["description"] == "Quien lleva la ruta y a que hora sale"
    assert cuerpo.startswith("# Ruta norte") and "tags:" not in cuerpo
    # Un encabezado de siempre se lee igual que antes.
    std = "---\nconfirmada: 2026-12-01\nfuente: chat\nsustituye: [[vieja]]\n---\n# T\n\nTexto."
    assert motor.parse_frontmatter(std) == ({"confirmada": "2026-12-01", "fuente": "chat", "sustituye": "[[vieja]]"},
                                            "# T\n\nTexto.")


def test_obsidian_texto_legible_y_destinos_de_enlace(motor):
    legible = motor.obsidian_legible(OBSIDIAN)
    assert "el equipo de reparto" in legible and "[[equipo-reparto" not in legible
    assert "procedimientos > Carga de la furgoneta" in legible
    assert "> Horario de salida" in legible and "[!note]" not in legible and "> warning" in legible
    assert "| Marta |" in legible
    destinos = {t for t, k in motor.extract_doc_links(OBSIDIAN) if k == "wiki"}
    assert {"equipo-reparto", "procedimientos", "marta-ruiz"} <= destinos
    sin = "# Nota\n\nTexto con [[enlace-simple]] y > cita normal."
    assert motor.obsidian_legible(sin) == sin


def test_obsidian_se_indexa_sin_perder_contenido_e_ignora_carpeta_obsidian(proyecto, motor):
    (proyecto / "memoria" / "notas" / "ruta-norte.md").write_text(OBSIDIAN, encoding="utf-8")
    ajustes = proyecto / "memoria" / "documentos" / ".obsidian"
    ajustes.mkdir(parents=True)
    (ajustes / "app.json").write_text('{"clave": "ajuste-secreto-obsidian"}', encoding="utf-8")
    (ajustes / "plantilla.md").write_text("# Plantilla\n\npalabraunicaobsidian", encoding="utf-8")
    (proyecto / "memoria" / "documentos" / ".trash").mkdir()
    (proyecto / "memoria" / "documentos" / ".trash" / "borrada.md").write_text("palabraunicapapelera", encoding="utf-8")
    (proyecto / "memoria" / "documentos" / "manual.md").write_text("# Manual\n\nTexto del manual.", encoding="utf-8")
    huellas = {p: _sha(p) for p in ajustes.iterdir()}
    motor.build_index(proyecto)
    archivos = {f for (f,) in _filas(motor, proyecto, "SELECT DISTINCT file FROM docs")}
    assert "memoria/documentos/manual.md" in archivos
    assert not [f for f in archivos if ".obsidian" in f or ".trash" in f]
    assert {p: _sha(p) for p in ajustes.iterdir()} == huellas  # .obsidian/ no se toca

    def busca(q: str) -> list[str]:
        return [f for (f,) in _filas(motor, proyecto, "SELECT d.file FROM docs_fts JOIN docs d ON d.id = docs_fts.id "
                                                      "WHERE docs_fts MATCH ?", (q,))]

    ruta = "memoria/notas/ruta-norte.md"
    assert ruta in busca('"Reparto norte"')  # alias
    assert ruta in busca("logistica")  # etiqueta
    assert ruta in busca('"equipo de reparto"') and ruta in busca("equipo")  # alias del enlace y destino
    assert ruta in busca("furgoneta") and ruta in busca("retraso")  # callouts
    assert not busca("palabraunicaobsidian") and not busca("palabraunicapapelera")
    cuerpo = " ".join(b for (b,) in _filas(motor, proyecto, "SELECT body FROM docs WHERE file = ?", (ruta,)))
    assert "[[equipo-reparto|el equipo de reparto]]" in cuerpo and "> [!note] Horario de salida" in cuerpo
    assert "aliases" not in cuerpo and "2026-11-02" not in cuerpo  # la cabecera no contamina el cuerpo
    titulos = {t for (t,) in _filas(motor, proyecto, "SELECT title FROM docs WHERE file = ?", (ruta,))}
    assert titulos == {"ruta-norte"}  # el titulo que se muestra no cambia
    destinos = {t for (t,) in _filas(motor, proyecto, "SELECT dst_target FROM doc_links l JOIN docs d ON d.id = l.src_id "
                                                       "WHERE d.file = ?", (ruta,))}
    assert {"equipo-reparto", "procedimientos", "marta-ruiz"} <= destinos


def test_nota_sin_sintaxis_obsidian_se_indexa_igual(proyecto, motor):
    raw = "---\nconfirmada: 2026-12-01\nfuente: prueba\n---\n# Envios\n\n## Urgente\nEl urgente cuesta 65 euros.\n"
    docs = motor._docs_for_file(proyecto, "memoria/notas/envios.md", "nota", raw, {})
    assert all(d["fts_extra"] == "" for d in docs)
    for d in docs:
        material = "\x1f".join((motor.SEM_CHUNK_VERSION, d["title"], d["description"], d["section"], d["body"]))
        assert motor._sem_fields("nota", d["title"], d["description"], d["section"], d["body"])[0] == \
            hashlib.sha256(material.encode("utf-8")).hexdigest()[:16]
