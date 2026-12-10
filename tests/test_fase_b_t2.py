"""Fase B, tanda 2 (reglas generales, fijadas solo con las baterias de desarrollo):
1. ids de decisiones fijas en el benchmark (duro y baterias clasicas): sin ruido del reranker entre corridas;
2. estres de escala repartido en lotes del Turbo CI;
3. desempate entre secciones de la misma nota por el sujeto del titulo;
4. el plus de entidad del pasaje exige la palabra exacta;
5. una flexion ("llego" -> "llega") no es una errata y pesa lo que pesa su familia."""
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


def _sec(file: str, title: str, section: str, nota: float, **kw) -> dict:
    return {"kind": "nota", "file": file, "title": title, "section": section, "score_sem": nota, "exacto": False,
            **kw}


def test_seccion_hermana_con_el_sujeto_en_su_titulo_pasa_delante(motor):
    terms = motor._query_terms(motor.tokenize_query("A que hora cierra la Sede Centro los lunes"), {})
    verano = _sec("horarios.md", "horarios", "Horario de verano", 1.08)
    centro = _sec("horarios.md", "horarios", "Sede Centro", 0.60)
    otra = _sec("cierres.md", "cierres", "Navidad", 0.9)
    accepted, ranked = [verano, otra], [verano, otra, centro]
    motor._seccion_sujeto(accepted, ranked, terms, -0.22)
    assert accepted == [centro, verano, otra]
    # Por debajo de la nota media del reranker no entra; tampoco con dos hermanas candidatas (ambiguo).
    accepted = [verano]
    motor._seccion_sujeto(accepted, [verano, _sec("horarios.md", "horarios", "Sede Centro", -0.5)], terms, -0.22)
    assert accepted == [verano]
    accepted = [verano]
    motor._seccion_sujeto(accepted, [verano, centro, _sec("horarios.md", "horarios", "Centro", 0.5)], terms, -0.22)
    assert accepted == [verano]


def test_seccion_inicial_de_la_nota_no_es_un_sujeto(motor):
    terms = motor._query_terms(motor.tokenize_query("en que mes se evalua a los proveedores"), {})
    anual = _sec("proveedores.md", "proveedores", "Evaluacion anual", 1.04)
    intro = _sec("proveedores.md", "proveedores", "proveedores", -0.14)
    accepted = [anual]
    motor._seccion_sujeto(accepted, [anual, intro], terms, -0.22)
    assert accepted == [anual]


def test_entidad_cuenta_solo_con_la_palabra_exacta(motor):
    body = ("- Decisión: La app antigua ya no se usa. Las citas se piden en el portal web de la clinica.\n"
            "- Descartado: \n- Por qué: Un solo canal para las dos sedes")
    q = "Como se piden las citas de la Sede Centro"
    terms = motor._query_terms(motor.tokenize_query(q), {})
    p = motor.extract_passage(body, "", terms, query=q, head="Reserva de citas vigente", must={"sede", "centro"})
    assert "portal web" in p
    body2 = "Mutua Arranotxo: copago de 18 EUR.\nMutua Arrano: copago de 12 EUR."
    t2 = motor._query_terms(motor.tokenize_query("copago de la mutua Arrano"), {})
    assert "12 EUR" in motor.extract_passage(body2, "", t2, query="copago de la mutua Arrano", must={"arrano"})


def test_flexion_no_cuenta_como_errata_al_elegir_la_fila(proyecto, motor):
    from conftest import nota

    # Como brezo-003 de dev: "llego" no sale nunca en la memoria y su familia ("llega") si.
    nota(proyecto, "postmortem-caida.md", "# postmortem-caida\n\nPostmortem de la caida.\n\n## Cronologia\n\n"
         "| Hora | Que paso |\n|---|---|\n| 07:42 | Primer aviso en el foro: no esta la sesion de ayer |\n"
         "| 08:10 | Segundo aviso con el mismo patron |\n| 10:15 | En el registro se ve que llega el mensaje con retraso |\n")
    nota(proyecto, "pedidos.md", "# pedidos\n\nEl pedido llega los martes.\n")
    for i in range(3):
        nota(proyecto, f"relleno{i}.md", f"# relleno{i}\n\nPrimer aviso del turno {i} sobre sesiones.\n")
    motor.build_index(proyecto, force=True)
    q = "a que hora llego el primer aviso de la caida de sesiones"
    with motor.Ctx(proyecto, index=False) as ctx:
        assert motor.corregir_erratas(ctx, q).get("llego") == "llega"
        w = motor.term_weights(ctx, {"llego", "llega", "zzqxj"})
    assert w["llego"] == w["llega"] < 1.0 and w["zzqxj"] == 1.0  # sin familia sigue siendo la mas rara
    assert "07:42" in motor.ask(proyecto, q)["texto"]


def test_baterias_clasicas_con_ids_fijas(tmp_path, motor):
    import evaluar

    r1, r2 = crear_proyecto(tmp_path, "uno"), crear_proyecto(tmp_path, "dos")
    a = evaluar.decision_fija(motor, r1, title="Transportista", decision="GLS 24h", reindex=False)
    b = evaluar.decision_fija(motor, r2, title="Transportista", decision="GLS 24h", reindex=False)
    assert a["id"] == b["id"]

