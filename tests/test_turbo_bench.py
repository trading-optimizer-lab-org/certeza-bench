"""turbo_bench.py: reparto, metricas clave, McNemar, union, repeticion offline y traza del motor. Sin ONNX."""
from __future__ import annotations

import json
import sys
import time
from datetime import date
from pathlib import Path

import pytest

import turbo_bench as tb
from conftest import nota
from test_ask_alt import _corpus, _modelos_falsos


def _fila(qid, corpus, categoria, *, tipo="directa", doc="a.md", dato="30 %", respuesta=None, pasaje="",
          resultados=None, prohibido=(), zona=(), tokens=10, orden=0):
    """Fila de traza sintetica: la puntuacion sale de repuntuar(), como en una corrida real."""
    resultados = [{"id": "n1", "file": f"memoria/notas/{x}", "title": x} for x in (resultados or [])]
    r = {"id": qid, "corpus": corpus, "particion": tb.particion(corpus), "categoria": categoria, "tipo": tipo,
         "tipo_trampa": categoria if tipo == "sin_respuesta" else "", "pregunta": f"pregunta {qid}",
         "doc": [doc] if doc else [], "legado": False, "dato": [dato] if dato else [], "prohibido": list(prohibido),
         "ruta": "reranker" if resultados else "abstencion", "motivo": "", "firme": True, "rer_text": pasaje,
         "linea_elegida": pasaje, "dentro_rer_text": True, "dato_en_seccion": bool(dato and dato in pasaje),
         "dato_en_rer_text": bool(dato and dato in pasaje), "dato_en_pasaje": bool(dato and dato in pasaje),
         "tipo_pedido": "", "cumple_tipo": True, "prohibido_colado": [], "tokens_respuesta": tokens,
         "tokens_zona_gris": 0, "respuesta": respuesta if respuesta is not None else (
             f"[n1] x: {pasaje}" if resultados else "Sin resultados."),
         "pasaje": pasaje, "resultados": resultados, "zona_gris": list(zona), "umbrales": None, "candidatos": []}
    r["fila"] = {"tipo": tipo, "dominio": "", "pregunta": r["pregunta"], "categoria": categoria, "tokens": tokens,
                 "capa": "hibrida", "respuesta": r["respuesta"], "respondio": bool(resultados), "ms": 5.0 + orden,
                 "semantica_error": False, "zg_n": len(zona), "zg_tokens": 0, "rerank": None,
                 "con_dato": bool(dato), "datos_n": 1 if dato else 0, "corpus": corpus, "qid": qid, "orden": orden}
    r["fila"] = tb.repuntuar(r)
    resp = tipo != "sin_respuesta"
    r["acierto"] = bool(tb.evaluar._acierto(r["fila"]) if resp else r["fila"]["abstencion_ok"])
    r["erronea"] = bool(r["fila"]["respondio"] and not r["acierto"])
    r["abstencion"] = not r["fila"]["respondio"]
    r["prohibido_colado"] = r["fila"].get("prohibido_colado") or []
    return r


def _traza():
    return [
        _fila("brezo-000", "brezo", "nota_larga", resultados=["a.md"], pasaje="se adelanta un 30 % del pedido"),
        _fila("brezo-001", "brezo", "nota_larga", resultados=["a.md"], pasaje="sin cifra", orden=1),
        _fila("brezo-002", "brezo", "cadena", resultados=["b.md"], pasaje="un 30 % en otra", orden=2),
        _fila("solaris-000", "solaris", "trampa_in", tipo="sin_respuesta", doc="", dato=""),
        _fila("solaris-001", "solaris", "trampa_off", tipo="sin_respuesta", doc="", dato="", resultados=["z.md"],
              pasaje="algo", orden=1),
        _fila("solaris-002", "solaris", "cadena", resultados=[], orden=2),
    ]


def test_plan_reparte_en_39_trabajos_con_claves_por_dia():
    p = tb.plan(date(2026, 12, 10))
    nombres = [s["nombre"] for s in p["shards"]]
    assert len(nombres) == len(set(nombres)) == 39
    assert sum(s["tipo"] == "estres" for s in p["shards"]) == tb.ESTRES_LOTES
    assert sum(s["tipo"] == "estres_federado" for s in p["shards"]) == 1
    assert sum(s["tipo"] in ("preguntas", "retirada") for s in p["shards"]) == 25
    assert set(p["claves"]) == set(tb.CORPUS) and len(set(p["claves"].values())) == 5
    otro = tb.plan(date(2026, 12, 11))["claves"]
    assert all(otro[c] != p["claves"][c] for c in tb.CORPUS), "la fecha cambia el texto del corpus"
    assert set(tb.DEV) | set(tb.TEST) == set(tb.CORPUS) and not set(tb.DEV) & set(tb.TEST)


def test_lotes_cubren_cada_pregunta_una_vez():
    todos = sorted(i for k in range(tb.LOTES) for i in tb.lote(69, k))
    assert todos == list(range(69))
    assert max(len(tb.lote(69, k)) for k in range(4)) - min(len(tb.lote(69, k)) for k in range(4)) <= 1


def test_mcnemar_exacto():
    assert tb.mcnemar_exacto(0, 0) == 1.0
    assert tb.mcnemar_exacto(1, 9) == pytest.approx(22 / 1024)
    assert tb.mcnemar_exacto(5, 5) == 1.0


def test_metricas_clave_y_diagnostico():
    m = tb.metricas_clave(_traza())
    assert (m["respondibles"], m["aciertos"], m["erroneas"], m["trampas_contestadas"]) == (4, 1, 2, 1)
    assert m["precision_util_pct"] == 25.0 and m["no_engano_pct"] == 50.0
    assert m["tokens_por_acierto"] == 60.0
    d = tb.diagnostico(_traza())
    assert (d["erroneas"], d["doc1_correcto"], d["dato_en_ninguno"]) == (2, 1, 1)


def test_comparar_mcnemar_por_categoria_y_particion():
    a = _traza()
    b = json.loads(json.dumps(a))
    b[1]["acierto"] = True
    cmp = tb.comparar_mcnemar(a, b)
    assert cmp["global"]["solo_b"] == 1 and cmp["global"]["solo_a"] == 0 and cmp["global"]["diferencia"] == 1
    assert cmp["categoria"]["nota_larga"]["diferencia"] == 1 and cmp["particion"]["test"]["diferencia"] == 0
    assert [c["id"] for c in cmp["cambios"]] == ["brezo-001"]


def _partes(traza):
    partes = []
    for c in ("brezo", "solaris"):
        filas = [t["fila"] for t in traza if t["corpus"] == c]
        info = {"nombre": c, "archivos": 3, "secciones": 9, "decisiones": 1, "preguntas": 3, "indexado_s": 1.0,
                "memoria_total_tokens": 1000, "arranque_tokens": 100}
        partes.append({"shard": {"nombre": f"{c}-q0", "tipo": "preguntas", "corpus": c, "lote": 0},
                       "hoy": "2026-12-10", "info": info, "filas": filas, "ram_pico_mb": 100.0, "segundos": 1.0})
        partes.append({"shard": {"nombre": f"{c}-retirada", "tipo": "retirada", "corpus": c, "lote": -1},
                       "hoy": "2026-12-10", "info": info, "ram_pico_mb": 90.0, "segundos": 1.0,
                       "trampas_retirada": {"n": 2, "abstiene": 1, "abstencion_pct": 50.0, "fallos": [{"x": 1}]}})
    return partes


def test_union_replay_y_comparacion_con_la_base(tmp_path):
    traza = _traza()
    salida = tb.unir(_partes(traza), traza)
    assert salida["duro"]["global"]["aciertos"] == 1 and salida["duro"]["retirada"]["n"] == 4
    assert "brezo-q1" in salida["turbo"]["faltan"] and len(salida["turbo"]["faltan"]) == 35
    assert "Precision util" in tb.tabla(salida)
    ruta, resumen = tmp_path / "traza.jsonl", tmp_path / "turbo.json"
    tb._escribir_jsonl(ruta, tb.cabeceras_traza(salida) + traza)
    resumen.write_text(json.dumps(salida), encoding="utf-8")
    t0 = time.perf_counter()
    r = tb.replay(ruta, resumen)
    assert time.perf_counter() - t0 < 2
    assert r["puntuado_distinto"] == [] and all(r["reproduce"].values()), r
    # Una puntuacion guardada que no sale de la respuesta se detecta.
    mala = json.loads(json.dumps(traza))
    mala[1]["fila"]["dato_ok"] = True
    tb._escribir_jsonl(ruta, tb.cabeceras_traza(salida) + mala)
    assert [d["id"] for d in tb.replay(ruta)["puntuado_distinto"]] == ["brezo-001"]
    assert tb.comparar_base(salida, salida)["identico"]
    otra = json.loads(json.dumps(salida))
    otra["duro"]["global"]["aciertos"] = 2
    assert not tb.comparar_base(salida, otra)["identico"]


def test_simular_umbrales_mas_altos_abstienen():
    r = _fila("brezo-000", "brezo", "nota_larga", resultados=["a.md"], pasaje="un 30 % del pedido")
    r["umbrales"] = {"high": 1.0, "mid": -0.22, "gap": 0.6}
    r["candidatos"] = [{"id": "n1", "file": "memoria/notas/a.md", "title": "a", "rer_text": "un 30 % del pedido",
                        "logit": 0.5, "salto": 1.0, "vigente": False, "exacto": False, "aceptado": True}]
    assert tb.simular_umbrales([r], 1.0, -0.22, 0.6)["aciertos"] == 1
    s = tb.simular_umbrales([r], 1.0, 0.8, 0.6)
    assert s["cambian"] == 1 and s["aciertos"] == 0 and s["erroneas"] == 0


def test_traza_del_motor_no_cambia_la_respuesta(proyecto, motor, monkeypatch):
    assert motor.TRAZA is False
    _corpus(proyecto)
    _modelos_falsos(motor, monkeypatch, {"adelantar": 2.0}, [])
    q = "porcentaje que se puede adelantar al proveedor"
    sin = motor.ask(proyecto, q)
    monkeypatch.setattr(motor, "TRAZA", True)
    con = motor.ask(proyecto, q)
    tr = con["meta"].pop("traza")
    for k in ("traza_umbrales", "traza_candidatos"):
        con["meta"].pop(k)
    assert json.dumps(sin, sort_keys=True, default=str) == json.dumps(con, sort_keys=True, default=str)
    assert tr["ruta"] == "reranker" and tr["firme"] and "30 %" in tr["rer_text"] and "30 %" in tr["linea_elegida"]
    assert tr["candidatos"][0]["aceptado"] and tr["candidatos"][0]["logit"] == 2.0
    assert set(tr["umbrales"]) == {"high", "mid", "gap"}
    assert "traza" not in sin["meta"]


def test_workflow_turbo_solo_en_repos_publicos_y_30_trabajos():
    wf = (Path(tb.RAIZ) / ".github" / "workflows" / "benchmark-turbo.yml").read_text(encoding="utf-8")
    assert "github.event.repository.private == false" in wf
    assert "cancel-in-progress: true" in wf and "max-parallel: 40" in wf
    assert "--replay-traza" in wf and "retention-days: 90" in wf
    assert "base_ref:" in wf and "ab_responde_a:" in wf and "clave_estres" in wf


def test_claves_desacopladas_de_commits_del_motor_y_preguntas(monkeypatch):
    hoy = date(2026, 12, 10)
    p1 = tb.plan(hoy)
    assert p1["clave_estres"].startswith("turbo-vec-estres-2026-12-10-")
    assert set(p1["claves_todas"]) == set(tb.CORPUS) | {"estres"}

    # Cambiar el hash de plantilla/mem.py o evaluar.py NO debe cambiar ninguna clave de vectores.
    orig_hash = tb._hash_archivo

    def fake_hash(rel: str) -> str:
        if rel in ("plantilla/mem.py", "evaluar.py"):
            return "deadbeef" * 8
        return orig_hash(rel)

    monkeypatch.setattr(tb, "_hash_archivo", fake_hash)
    p2 = tb.plan(hoy)
    assert p2["claves"] == p1["claves"]
    assert p2["clave_estres"] == p1["clave_estres"]

    # Cambiar preguntas del corpus NO cambia el hash de contenido indexable.
    data = tb._corpus_duro("brezo", hoy)
    h_con = tb._hash_contenido_corpus(data)
    h_sin = tb._hash_contenido_corpus({**data, "preguntas": []})
    assert h_con == h_sin

    # Cambiar el modo Responde a: SI cambia las claves del duro, no la de estres.
    p_ra = tb.plan(hoy, responde_a_ciego=True)
    assert all(p_ra["claves"][c] != p1["claves"][c] for c in tb.CORPUS)
    assert p_ra["claves_std"] == p1["claves"]
    assert p_ra["clave_estres"] == p1["clave_estres"]

    # Cambiar SEM_CHUNK_VERSION en el motor SI invalida la huella.
    mem = tb.evaluar.cargar_modulo_mem(tb.evaluar.PLANTILLA_MEM)
    monkeypatch.setattr(mem, "SEM_CHUNK_VERSION", "t99")
    assert tb.clave_estres(hoy) != p1["clave_estres"]
    assert tb.clave_corpus("brezo", hoy) != p1["claves"]["brezo"]


def test_ab_pareado_merge_y_tabla(tmp_path):
    base_tr = _traza()
    cand_tr = json.loads(json.dumps(base_tr))
    for r in base_tr:
        r["cpu"] = "Intel Xeon [avx512_vnni]"
    for r in cand_tr:
        r["cpu"] = "Intel Xeon [avx512_vnni]"
    # Candidata gana brezo-001 (nota_larga en dev) y mantiene el resto
    cand_tr[1]["acierto"] = True
    cand_tr[1]["erronea"] = False
    cand_tr[1]["fila"]["dato_ok"] = True

    d_partes = tmp_path / "partes"
    d_partes.mkdir()
    for i, pt in enumerate(_partes(cand_tr)):
        (d_partes / f"parte-{i}.json").write_text(json.dumps(pt), encoding="utf-8")
    for i, pt in enumerate(_partes(base_tr)):
        (d_partes / f"parte-base-{i}.json").write_text(json.dumps(pt), encoding="utf-8")
    tb._escribir_jsonl(d_partes / "traza-0.jsonl", cand_tr)
    tb._escribir_jsonl(d_partes / "traza-base-0.jsonl", base_tr)

    out_json = tmp_path / "turbo.json"
    base_json = tmp_path / "turbo-base.json"
    traza_base = tmp_path / "traza-base.jsonl"
    tb.main(["merge", str(d_partes), "--json", str(out_json), "--guardar-base", str(base_json),
             "--guardar-traza-base", str(traza_base)])
    salida = json.loads(out_json.read_text(encoding="utf-8"))
    ab = salida["ab_pareado"]
    assert ab["pares"] == len(base_tr)
    assert ab["misma_cpu"]["iguales"] == len(base_tr) and ab["misma_cpu"]["pct"] == 100.0
    assert ab["mcnemar"]["global"]["solo_b"] == 1 and ab["mcnemar"]["global"]["solo_a"] == 0
    assert ab["deltas"]["dev"]["aciertos"]["delta"] == 1
    assert ab["deltas"]["test"]["aciertos"]["delta"] == 0
    md = tb.tabla(salida)
    assert "A/B pareado (mismo runner)" in md and "100.0 %" in md
    assert base_json.exists() and traza_base.exists()


def test_responde_a_ciego_es_determinista_y_no_mira_preguntas(motor):
    from duro.responde_a_ciego import MAX_CHARS, anotar_corpus

    hoy = date(2026, 12, 10)
    data = tb._corpus_duro("brezo", hoy)
    an_con = anotar_corpus(data)
    an_sin = anotar_corpus({**data, "preguntas": []})
    assert an_con["archivos"] == an_sin["archivos"]
    assert an_con["decisiones"] == an_sin["decisiones"]
    assert an_con["preguntas"] == data["preguntas"]

    notas_anotadas = [
        txt for rel, txt in an_con["archivos"].items()
        if isinstance(txt, str) and rel.startswith("memoria/notas/") and "Responde a:" in txt
    ]
    assert len(notas_anotadas) >= 10
    for txt in notas_anotadas:
        for line in txt.splitlines():
            if line.startswith("Responde a:"):
                val = line.split("Responde a:", 1)[1].strip()
                assert len(val) <= MAX_CHARS
                assert not any(w in val.lower().split() for w in ("cuanto", "cuando", "donde", "quien"))
                ra, cuerpo = motor.responde_a(f"Dato de prueba.\n{line}")
                assert ra and "Responde a:" not in cuerpo
    assert any(d.get("responde_a") for d in an_con["decisiones"])


def test_evaluar_trampas_tema_restaura_vectores_sin_recalcular(proyecto, motor, monkeypatch):
    import sqlite3

    nota(proyecto, "tarifas.md", "# Tarifas\nLa tarifa mensual de soporte es 450 EUR.", name="tarifas")
    nota(proyecto, "horarios.md", "# Horarios\nEl almacen abre a las 08:30.", name="horarios")
    llamadas = []

    np = pytest.importorskip("numpy")

    def emb(ctx, texts, batch_size=1):
        llamadas.append(len(texts))
        return np.ones((len(texts), 2), dtype=np.float32)

    sem = {"np": np, "name": "falso", "q_prefix": "", "p_prefix": "", "cand_sim": 0.5, "confirm_sim": 0.6,
           "strong_sim": 0.9, "solo_sim": 0.8, "solo_margin": 0.2, "solo_z": 2.5, "key": "falso@1"}
    rer = {"name": "rer-falso", "high": 1.0, "mid": -0.22, "gap": 0.6}
    monkeypatch.setattr(motor, "get_semantic_ctx", lambda cfg=None: sem)
    monkeypatch.setattr(motor, "get_reranker_ctx", lambda cfg=None: rer)
    monkeypatch.setattr(motor, "embed_texts", emb)
    monkeypatch.setattr(motor, "rerank_pairs", lambda ctx, pares: [-3.0 for _ in pares])

    motor.build_index(proyecto, force=True, vectores=True)
    n_tras_idx = len(llamadas)
    preguntas = [
        {"pregunta": "cual es la tarifa mensual", "doc": "tarifas.md", "dato": "450 EUR"},
        {"pregunta": "a que hora abre el almacen", "doc": "horarios.md", "dato": "08:30"},
    ]
    res = tb.evaluar.evaluar_trampas_tema(proyecto, motor, preguntas)
    assert res["n"] == 2 and res["abstiene"] == 2
    # Solo se vectorizan las 2 consultas (len(texts)==1), nunca se re-vectorizan los documentos repuestos.
    assert all(n == 1 for n in llamadas[n_tras_idx:])
    with sqlite3.connect(str(motor.index_path(proyecto))) as conn:
        assert conn.execute("SELECT COUNT(*) FROM docs_vec").fetchone()[0] >= 2


def test_preparar_corpus_en_caliente_no_recalcula_vectores(tmp_path, motor, monkeypatch):
    np = pytest.importorskip("numpy")
    llamadas = []

    def emb(ctx, texts, batch_size=1):
        llamadas.append(len(texts))
        return np.ones((len(texts), 2), dtype=np.float32)

    sem = {"np": np, "name": "falso", "q_prefix": "", "p_prefix": "", "cand_sim": 0.5, "confirm_sim": 0.6,
           "strong_sim": 0.9, "solo_sim": 0.8, "solo_margin": 0.2, "solo_z": 2.5, "key": "falso@1"}
    monkeypatch.setattr(motor, "get_semantic_ctx", lambda cfg=None: sem)
    monkeypatch.setattr(motor, "embed_texts", emb)

    hoy = date(2026, 12, 10)
    mini = {
        "nombre": "mini",
        "archivos": {"memoria/notas/uno.md": "---\nname: uno\ndescription: d\n---\n# Uno\nTexto suficiente para vectorizar sin problemas.\n"},
        "decisiones": [{"id": "d1", "title": "Tema", "decision": "Elegimos opcion A por claridad."}],
        "preguntas": [{"pregunta": "que elegimos", "doc": "@d1", "dato": "opcion A", "categoria": "cadena", "tipo": "cambio"}],
    }
    monkeypatch.setattr(tb, "_corpus_duro", lambda nombre, h, responde_a_ciego=False: mini)

    cache = tmp_path / "cache"
    _, _, info1 = tb.preparar_corpus("mini", hoy, motor, cache)
    assert info1["desde_cache"] is False
    n_frio = len(llamadas)
    assert n_frio >= 1

    _, _, info2 = tb.preparar_corpus("mini", hoy, motor, cache)
    assert info2["desde_cache"] is True
    assert info2["vectores_recalculados"] == 0
    assert len(llamadas) == n_frio, "en caliente no debe llamar a embed_texts"


def test_techo_con_verifica_y_mcnemar_del_techo():
    """Una erronea [VERIFICA] cuyas alternativas traen el documento y el dato cuenta en el techo con [VERIFICA],
    no en el top-3/top-5 de abstenciones; el McNemar del techo la ve y el del motor solo no."""
    alt = [{"id": "n2", "file": "memoria/notas/a.md", "title": "a", "pasaje": "se adelanta un 30 % del pedido"}]
    base = _traza()
    cand = _traza()
    cand[2] = _fila("brezo-002", "brezo", "cadena", resultados=["b.md"], pasaje="un 30 % en otra", orden=2,
                    zona=alt)
    cand[5] = _fila("solaris-002", "solaris", "cadena", resultados=[], orden=2, doc="a.md", zona=alt * 4)
    mb, mc = tb.metricas_clave(base), tb.metricas_clave(cand)
    assert mb["techo_top3_pct"] == mb["techo_verifica_pct"] == mb["precision_util_pct"]
    assert mc["techo_top3_pct"] == mc["techo_top5_pct"] == 50.0 and mc["techo_verifica_pct"] == 75.0
    assert mc["tokens_por_acierto_motor"] == mc["tokens_por_acierto"]  # tokens_zona_gris sinteticos a 0
    assert tb.comparar_mcnemar(base, cand)["global"]["diferencia"] == 0
    assert tb.comparar_mcnemar(base, cand, tb.techo)["global"]["diferencia"] == 2


def test_techo_entregado_por_mcp_se_mide_sobre_su_texto():
    """El techo MCP cuenta un rescate solo si la linea del texto MCP trae el pasaje entero del documento correcto
    con su dato: alternativa de [VERIFICA] y zona gris hasta top-5 (el sexto no llega al agente)."""
    p = {"pregunta": "q", "doc": "a.md", "dato": "30 %"}

    def z(i, archivo="b.md", pasaje="otro dato"):
        return {"id": f"n{i}", "file": f"memoria/notas/{archivo}", "title": archivo, "section": "", "marcas": "",
                "pasaje": pasaje}

    bueno = z(9, "a.md", "se adelanta un 30 % del pedido")
    verifica = {"estado": "respuesta", "banda": "VERIFICA", "meta": {}, "top": {"id": "n0"}, "cabecera": "[n0] b",
                "pasaje": "sin cifra", "texto": "", "candidatos": [bueno]}
    assert tb.salida_mcp(verifica, p)[0] is True
    assert tb.salida_mcp(dict(verifica, banda="FIRME"), p)[0] is False  # FIRME no lleva alternativas
    gris = {"estado": "zona_gris", "meta": {}, "texto": "Sin resultados.", "candidatos": [z(i) for i in range(4)]}
    assert tb.salida_mcp(dict(gris, candidatos=gris["candidatos"] + [bueno]), p)[0] is True  # quinto: llega
    assert tb.salida_mcp(dict(gris, candidatos=gris["candidatos"] + [z(4), bueno]), p)[0] is False  # sexto: no
    assert tb.salida_mcp(dict(gris, candidatos=[z(9, "a.md", "sin el dato")]), p)[0] is False
    assert tb.salida_mcp({"texto": "Sin resultados.", "meta": {}}, p) == (False, 4)  # motor sin estado

    traza = _traza()
    for r in traza:
        r.update(mcp_rescate=False, mcp_tokens=10)
    m = tb.metricas_clave(traza)
    assert m["techo_mcp_pct"] == m["techo_verifica_pct"] and m["techo_mcp_difiere_cli"] == 0
    traza[5]["mcp_rescate"] = True  # abstencion rescatada por MCP pero no por la CLI: se cuenta como diferencia
    m = tb.metricas_clave(traza)
    assert m["techo_mcp_pct"] == 50.0 and m["techo_mcp_difiere_cli"] == 1
    assert tb.metricas_clave(_traza())["techo_mcp_pct"] is None  # traza antigua: sin dato, no un 0


def test_salida_mcp_usa_el_mcp_tools_de_la_candidata_aunque_la_base_vaya_antes(tmp_path, monkeypatch):
    """En el A/B, --motor mete la carpeta base al principio de sys.path; su mcp_tools antiguo no debe colarse."""
    (tmp_path / "mcp_tools.py").write_text("VERSION = 'base'\n", encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.delitem(sys.modules, "mcp_tools")
    out = {"estado": "zona_gris", "meta": {}, "texto": "", "candidatos": [
        {"id": "n1", "file": "memoria/notas/a.md", "title": "a", "section": "", "pasaje": "un 30 % del pedido"}]}
    assert tb.salida_mcp(out, {"pregunta": "q", "doc": "a.md", "dato": "30 %"})[0] is True
    assert tb.mcp_tools.__file__ == str(tb.RAIZ / "mcp_tools.py")


def test_union_con_dev2(tmp_path):
    base = [t for t in _traza() if t["corpus"] == "brezo"]
    dos = json.loads(json.dumps(base))
    for t in dos:
        t["corpus"] = "brezo2"
        t["particion"] = "dev2"
        t["id"] = t["id"].replace("brezo", "brezo2")
    traza = base + dos
    partes = []
    for c in ("brezo", "brezo2"):
        info = {"nombre": c, "archivos": 3, "secciones": 9, "decisiones": 1, "preguntas": 3, "indexado_s": 1.0,
                "memoria_total_tokens": 1000, "arranque_tokens": 100}
        partes.append({"shard": {"nombre": f"{c}-q0", "tipo": "preguntas", "corpus": c, "lote": 0},
                       "hoy": "2026-12-10", "info": info, "filas": [t["fila"] for t in traza if t["corpus"] == c],
                       "ram_pico_mb": 100.0, "segundos": 1.0})
    salida = tb.unir(partes, traza)
    assert "brezo2-q0" not in salida["turbo"]["faltan"] and "brezo2-q1" in salida["turbo"]["faltan"]
    assert "Precision util" in tb.tabla(salida)
    assert tb.particion("klinik2") == "dev2"


def test_salida_mcp_cuenta_el_rescate_en_la_zona_gris_agrupada():
    cands = [{"id": f"not-{i}", "file": "memoria/notas/tarifas.md", "title": "tarifas", "section": f"S{i}",
              "pasaje": f"La limpieza cuesta {40 + i} EUR.", "score": 0.1, "marcas": ""} for i in range(2)]
    ans = {"estado": "zona_gris", "candidatos": cands, "compacta": True, "meta": {}, "texto": "Sin resultados."}
    p = {"doc": "tarifas.md", "dato": "41 EUR"}
    assert tb.salida_mcp(ans, p)[0]
    assert tb.salida_mcp({**ans, "compacta": False}, p)[0]
