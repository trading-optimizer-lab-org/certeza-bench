"""Fase B, tanda 2 (reglas generales, fijadas solo con las baterias de desarrollo):
1. ids de decisiones fijas en el benchmark: dos montajes del mismo corpus dan las mismas ids (sin ruido del reranker);
2. estres de escala repartido en lotes del Turbo CI."""
from __future__ import annotations

from conftest import crear_proyecto


def _corpus_minimo() -> dict:
    return {"nombre": "mini", "archivos": {"memoria/notas/a.md": "---\nconfirmada: 2026-12-01\nfuente: x\n---\n# A\n"
                                                                  "Ver {{dec:2}}.\n"},
            "decisiones": [{"id": "1", "title": "Proveedor de cajas", "decision": "Cajas de Cartonajes Sur"},
                           {"id": "2", "title": "Proveedor de cajas vigente", "decision": "Cajas de Envases Norte",
                            "sustituye": "1"}],
            "preguntas": [{"pregunta": "quien da las cajas", "doc": "@2", "tipo": "directa"}]}


def test_ids_de_decisiones_del_benchmark_son_fijas(tmp_path, motor):
    import evaluar

    a = evaluar.montar_corpus(tmp_path / "a", _corpus_minimo(), motor, reindex=False)
    b = evaluar.montar_corpus(tmp_path / "b", _corpus_minimo(), motor, reindex=False)
    assert a == b and a[0]["doc"][0].startswith("dec-")
    ids_a = [r["id"] for r in motor.read_decisions_raw(tmp_path / "a")[0]]
    assert ids_a == [r["id"] for r in motor.read_decisions_raw(tmp_path / "b")[0]] and len(set(ids_a)) == 2
    assert a[0]["doc"][0] in (tmp_path / "a" / "memoria" / "notas" / "a.md").read_text(encoding="utf-8")


def test_sin_semilla_las_ids_siguen_siendo_aleatorias(tmp_path, motor):
    r1, r2 = crear_proyecto(tmp_path, "uno"), crear_proyecto(tmp_path, "dos")
    d1 = motor.add_decision(r1, title="Caja", decision="Cartonajes", reindex=False)
    d2 = motor.add_decision(r2, title="Caja", decision="Cartonajes", reindex=False)
    assert d1["id"] != d2["id"]
    s1 = motor.add_decision(r1, title="Caja", decision="Cartonajes", reindex=False, semilla="x")
    s2 = motor.add_decision(r2, title="Caja", decision="Cartonajes", reindex=False, semilla="x")
    assert s1["id"] == s2["id"]
    # Choque de ids con la misma semilla en el mismo proyecto: sale otra id fija, no se pisa la anterior.
    s3 = motor.add_decision(r1, title="Caja", decision="Cartonajes", reindex=False, semilla="x")
    assert s3["id"] not in (s1["id"], d1["id"])


def test_estres_repartido_en_lotes_cubre_cada_pregunta_una_vez():
    import turbo_bench as tb

    estres = [s for s in tb.shards() if s["tipo"] == "estres"]
    assert [s["lote"] for s in estres] == list(range(tb.ESTRES_LOTES))
    assert sorted(i for s in estres for i in tb.lote(65, s["lote"], tb.ESTRES_LOTES)) == list(range(65))
    assert "estres-escala" not in tb.EXTRAS
