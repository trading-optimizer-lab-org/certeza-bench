"""turbo_bench.py: reparto, metricas clave, McNemar, union, repeticion offline y traza del motor. Sin ONNX."""
from __future__ import annotations

import json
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


def test_plan_reparte_en_33_trabajos_con_claves_por_dia():
    p = tb.plan(date(2026, 12, 10))
    nombres = [s["nombre"] for s in p["shards"]]
    assert len(nombres) == len(set(nombres)) == 33
    assert sum(s["tipo"] == "estres" for s in p["shards"]) == tb.ESTRES_LOTES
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
    assert "brezo-q1" in salida["turbo"]["faltan"] and len(salida["turbo"]["faltan"]) == 29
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
