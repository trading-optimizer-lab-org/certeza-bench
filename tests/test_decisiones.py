"""Decisiones: migracion idempotente (C3), supersede validado y notas que citan anuladas (A10)."""
from __future__ import annotations

import json

import pytest

from conftest import nota

MD_BLOQUES = """# Decisiones

## 2026-11-01 · Motor de base de datos
- Decisión: Usar SQLite local.
- Descartado: Postgres.
- Por qué: cero servidores.

## 2026-10-01 · Proveedor antiguo
- Decisión: Usar proveedor X.
- Esta decision esta superada.
"""


def test_c3_migracion_idempotente_preserva_decisiones(proyecto, motor):
    d1 = motor.add_decision(proyecto, "Navegador", "Usar Chrome", reindex=False)
    d2 = motor.add_decision(proyecto, "Fibra", "Orange", reindex=False)
    (proyecto / "memoria" / "decisiones.md").write_text(MD_BLOQUES, encoding="utf-8")
    st = motor.migrate_decisions_md(proyecto)
    assert st["nuevas"] == 2 and st["marcadas_superadas"] == 1
    ids = {r["id"]: r for r in motor.load_decisions(proyecto)}
    assert d1["id"] in ids and d2["id"] in ids, "migrar nunca borra decisiones creadas con decide"
    antes = (proyecto / "memoria" / "decisiones.jsonl").read_bytes()
    st2 = motor.migrate_decisions_md(proyecto)
    assert st2["nuevas"] == 0 and st2["ya_existian"] == 2
    assert (proyecto / "memoria" / "decisiones.jsonl").read_bytes() == antes
    superada = [r for r in ids.values() if r["title"] == "Proveedor antiguo"][0]
    assert superada["status"] == "overturned"


def test_c3_formato_lista_conserva_superada(proyecto, motor):
    (proyecto / "memoria" / "decisiones.md").write_text(
        "- 01/12/2026, tema viejo: algo que ya esta superada\n- 02/12/2026, tema nuevo: algo vigente\n", encoding="utf-8")
    motor.migrate_decisions_md(proyecto)
    by_title = {r["title"]: r for r in motor.load_decisions(proyecto)}
    assert by_title["tema viejo"]["status"] == "overturned"
    assert by_title["tema nuevo"]["status"] == "active"


def test_c3_marcar_superada_despues_anade_actualizacion(proyecto, motor):
    md = proyecto / "memoria" / "decisiones.md"
    md.write_text("## 2026-11-01 · Tema\n- Decisión: A.\n", encoding="utf-8")
    motor.migrate_decisions_md(proyecto)
    md.write_text("## 2026-11-01 · Tema\n- Decisión: A.\n- superada por otra.\n", encoding="utf-8")
    st = motor.migrate_decisions_md(proyecto)
    assert st["marcadas_superadas"] == 1
    assert motor.load_decisions(proyecto)[0]["status"] == "overturned"


def test_a10_supersede_valida_predecesora(proyecto, motor):
    with pytest.raises(motor.DecisionError, match="No existe"):
        motor.add_decision(proyecto, "X", "Y", supersedes="dec-000000000000", reindex=False)
    old = motor.add_decision(proyecto, "Base", "MongoDB", reindex=False)
    new = motor.add_decision(proyecto, "Base", "SQLite", supersedes=old["id"], reindex=False)
    with pytest.raises(motor.DecisionError) as exc:
        motor.add_decision(proyecto, "Base", "DuckDB", supersedes=old["id"], reindex=False)
    assert new["id"] in str(exc.value), "el error indica cual es la vigente"
    corto = new["id"][:10]
    newer = motor.add_decision(proyecto, "Base", "DuckDB", supersedes=corto, reindex=False)
    assert newer["supersedes"] == new["id"], "se acepta el prefijo de 6 hex de un id largo"


def test_a10_bifurcacion_y_lineas_corruptas_se_avisan(proyecto, motor):
    path = proyecto / "memoria" / "decisiones.jsonl"
    recs = [
        {"id": "dec-aaaaaa", "title": "base", "decision": "a"},
        {"id": "dec-bbbbbb", "title": "b1", "decision": "b", "supersedes": "dec-aaaaaa"},
        {"id": "dec-cccccc", "title": "b2", "decision": "c", "supersedes": "dec-aaaaaa"},
    ]
    path.write_text("\n".join(json.dumps(r) for r in recs) + "\n{roto\n", encoding="utf-8")
    raw, bad = motor.read_decisions_raw(proyecto)
    assert bad == [4]
    _, info = motor.resolve_decisions(raw)
    assert info["forks"] == {"dec-aaaaaa": ["dec-bbbbbb", "dec-cccccc"]}
    avisos = " ".join(motor.lint_project(proyecto, fast=True))
    assert "bifurcacion" in avisos and "corrupta" in avisos


def test_a10_notas_que_citan_anuladas_se_marcan_y_van_detras(proyecto, motor):
    old = motor.add_decision(proyecto, "Tema", "Valor viejo", reindex=False)
    new = motor.add_decision(proyecto, "Tema", "Valor nuevo", supersedes=old["id"], reindex=False)
    nota(proyecto, "vieja.md", f"Segun {old['id']} usamos el procedimiento qwertyfoo.", name="vieja")
    nota(proyecto, "limpia.md", "Procedimiento qwertyfoo actual sin citar nada.", name="limpia")
    nota(proyecto, "puente.md", f"{old['id']} quedo sustituida por {new['id']}; procedimiento qwertybar.", name="puente")
    res = motor.search_docs(proyecto, "qwertyfoo")
    assert [r["title"] for r in res] == ["limpia", "vieja"], "no se oculta: puede seguir vigente en lo demas"
    assert res[1]["cita_anulada"] is True and res[0]["cita_anulada"] is False
    assert "[REVISAR: cita una decisión anulada]" in motor.format_search_output(res)
    puente = motor.search_docs(proyecto, "qwertybar")
    assert puente and puente[0]["cita_anulada"] is False, "si tambien cita la vigente, no se marca"
    assert "REVISAR:cita" in motor.ask(proyecto, "qwertyfoo vieja segun")["texto"]


def test_u2028_no_parte_decisiones(proyecto, motor):
    titulo = "Separador raro aqui"
    d = motor.add_decision(proyecto, titulo, "Texto con salto unicode", reindex=False)
    raw = (proyecto / "memoria" / "decisiones.jsonl").read_text(encoding="utf-8")
    assert " " not in raw and " " not in raw, "se escriben escapados"
    recs, bad = motor.read_decisions_raw(proyecto)
    assert bad == [] and recs[0]["title"] == titulo
    # Un archivo escrito por otra herramienta con U+2028 literal tampoco se rompe al leer ni al indexar.
    literal = json.dumps({"id": "dec-abcdefabcdef", "title": "lit eral", "decision": "zarzaparrilla"},
                         ensure_ascii=False)
    with open(proyecto / "memoria" / "decisiones.jsonl", "a", encoding="utf-8", newline="") as fh:
        fh.write(literal + "\n")
    recs, bad = motor.read_decisions_raw(proyecto)
    assert bad == [] and [r["id"] for r in recs] == [d["id"], "dec-abcdefabcdef"]
    assert motor._parse_jsonl_text(literal + "\n")[0]["title"] == "lit eral"
    assert motor.search_docs(proyecto, "zarzaparrilla")


def test_supersede_concurrente_deja_una_sola_sucesora(proyecto, motor):
    from concurrent.futures import ThreadPoolExecutor

    base = motor.add_decision(proyecto, "Base", "MongoDB", reindex=False)

    def sustituir(i):
        try:
            return motor.add_decision(proyecto, "Base", f"Opcion {i}", supersedes=base["id"], reindex=False)["id"]
        except motor.DecisionError:
            return None

    with ThreadPoolExecutor(max_workers=8) as ex:
        hechos = [r for r in ex.map(sustituir, range(8)) if r]
    assert len(hechos) == 1
    raw, bad = motor.read_decisions_raw(proyecto)
    _, info = motor.resolve_decisions(raw)
    assert bad == [] and info["forks"] == {} and len(raw) == 2


def test_migracion_no_descarta_bloques_con_misma_fecha_y_titulo(proyecto, motor):
    md = ("## 2026-11-01 · Reunion\n- Decisión: Usar A.\n\n"
          "## 2026-11-01 · Reunion\n- Decisión: Usar B.\n\n"
          "## 2026-11-02 · Otra\n- Decisión: Usar C.\n")
    (proyecto / "memoria" / "decisiones.md").write_text(md, encoding="utf-8")
    st = motor.migrate_decisions_md(proyecto)
    assert st["nuevas"] == 3 and st["descartadas"] == []
    ids = [r["id"] for r in motor.load_decisions(proyecto)]
    assert len(set(ids)) == 3 and all(len(i) == len("dec-") + motor.ID_HEX for i in ids)
    assert {r["decision"] for r in motor.load_decisions(proyecto)} == {"Usar A.", "Usar B.", "Usar C."}
    assert motor.migrate_decisions_md(proyecto)["nuevas"] == 0, "sigue siendo idempotente"


def test_migracion_reconoce_ids_antiguos_de_6_hex(proyecto, motor):
    viejo = motor.make_id("dec", "2026-11-01|Motor de base de datos", 6)
    rec = {"id": viejo, "date": "2026-11-01", "title": "Motor de base de datos", "decision": "Usar SQLite local."}
    (proyecto / "memoria" / "decisiones.jsonl").write_text(json.dumps(rec) + "\n", encoding="utf-8")
    (proyecto / "memoria" / "decisiones.md").write_text(MD_BLOQUES, encoding="utf-8")
    st = motor.migrate_decisions_md(proyecto)
    assert st["ya_existian"] == 1 and st["nuevas"] == 1, "no se duplica lo migrado con la version anterior"
    assert [r["title"] for r in motor.load_decisions(proyecto)].count("Motor de base de datos") == 1


def test_decisiones_ids_largos_y_unicos(proyecto, motor):
    ids = {motor.add_decision(proyecto, "Mismo titulo", f"d{i}", reindex=False)["id"] for i in range(30)}
    assert len(ids) == 30 and all(len(i) == len("dec-") + motor.ID_HEX for i in ids)


@pytest.mark.parametrize("codificar", [
    lambda t: t.encode("utf-16"),
    lambda t: t.encode("utf-16-le"),
    lambda t: t.replace("Frutasol", "Frutasol año").encode("cp1252"),
])
def test_decide_no_mezcla_codificaciones_en_decisiones_jsonl(motor, proyecto, codificar):
    p = proyecto / "memoria" / "decisiones.jsonl"
    original = codificar('{"id": "dec-aaaaaaaaaaaa", "title": "Proveedor", "decision": "Usar Frutasol"}\n')
    p.write_bytes(original)
    with pytest.raises(motor.CodificacionError):
        motor.add_decision(proyecto, "Envios", "Usar GLS", reindex=False)
    assert p.read_bytes() == original
