"""Adaptadores de benchmarks publicos: offline, sin ONNX y con datos mini inventados (nunca descargan nada)."""
from __future__ import annotations

import json
import types

import pytest

import benchmarks_publicos as bp
import registro


def _lme(qid="q1", tipo="single-session-user"):
    return {
        "question_id": qid, "question_type": tipo, "question": "What degree did I graduate with?",
        "question_date": "2023/05/30 (Tue) 23:40", "answer": "Business Administration",
        "answer_session_ids": ["answer_abc"],
        "haystack_session_ids": ["sharegpt_x_0", "answer_abc", "ultrachat_9"],
        "haystack_dates": ["2023/05/20 (Sat) 02:21", "2023/05/21 (Sun) 09:27", "2023/05/22 (Mon) 04:25"],
        "haystack_sessions": [
            [{"role": "user", "content": "hola"}, {"role": "assistant", "content": "## Paso 1\nhaz esto"}],
            [{"role": "user", "content": "I graduated in Business Administration", "has_answer": True},
             {"role": "assistant", "content": "Congrats"}],
            [{"role": "user", "content": "otra cosa"}],
        ],
    }


def test_longmemeval_una_nota_por_sesion_sin_pistas_y_un_turno_por_seccion():
    mem = registro.cargar_motor()
    archivos, c = bp.lme_corpus(_lme())
    assert sorted(archivos) == ["memoria/notas/s000.md", "memoria/notas/s001.md", "memoria/notas/s002.md"]
    assert not any("answer" in k for k in archivos)  # el nombre no delata la sesion con la respuesta
    assert c["relevantes"] == ["s001.md"] and c["turnos"] == ["s001.md|Turn 1 (user)"]
    assert c["grupo"] == "single-session-user" and not c["abstencion"] and c["dato"] == "Business Administration"
    meta, cuerpo = mem.parse_frontmatter(archivos["memoria/notas/s000.md"])
    assert meta["confirmada"] == "2023-05-20" and meta["name"] == "Chat session 2023/05/20 (Sat) 02:21"
    secciones = mem.split_markdown_sections(cuerpo, meta["name"])
    assert [t for t, _ in secciones] == ["Turn 1 (user)", "Turn 2 (assistant)"]  # el '## Paso 1' no parte el turno
    assert "Paso 1" in secciones[1][1]


def test_longmemeval_abstencion_sin_relevantes_ni_dato():
    _, c = bp.lme_corpus(_lme("q2_abs", "temporal-reasoning"))
    assert c["grupo"] == "abstention" and c["abstencion"] and c["relevantes"] == [] and c["dato"] == ""


def _locomo():
    return {"sample_id": "conv-1", "conversation": {
        "speaker_a": "Ana", "speaker_b": "Leo",
        "session_1_date_time": "1:56 pm on 8 May, 2023",
        "session_1": [{"speaker": "Ana", "dia_id": "D1:1", "text": "Hola Leo"},
                      {"speaker": "Leo", "dia_id": "D1:2", "text": "Fui al grupo", "blip_caption": "a park"}],
        "session_2_date_time": "10:37 am on 27 June, 2023",
        "session_2": [{"speaker": "Ana", "dia_id": "D2:1", "text": "Pinte un cuadro"}],
    }, "qa": [
        {"question": "Q multi", "answer": "x", "evidence": ["D1:2", "D2:1"], "category": 1},
        {"question": "Q temporal", "answer": "8 May 2023", "evidence": "['D1:2']", "category": "2"},
        {"question": "Q open", "answer": "Likely yes", "evidence": ["D2:1"], "category": 3},
        {"question": "Q single", "answer": 2022, "evidence": ["D2:1; D1:1"], "category": 4},
        {"question": "Q adversarial", "adversarial_answer": "y", "evidence": ["D1:1"], "category": 5},
    ]}


def test_locomo_sesiones_fechas_categorias_y_evidencias():
    m = _locomo()
    archivos = bp.locomo_corpus(m)
    assert sorted(archivos) == ["memoria/notas/session_01.md", "memoria/notas/session_02.md"]
    assert "confirmada: 2023-05-08" in archivos["memoria/notas/session_01.md"]
    assert "confirmada: 2023-06-27" in archivos["memoria/notas/session_02.md"]
    assert "## D1:2 Leo\nFui al grupo [shares a photo: a park]" in archivos["memoria/notas/session_01.md"]
    cs = bp.locomo_consultas(m)
    assert [c["grupo"] for c in cs] == ["multi-hop", "temporal", "open-domain", "single-hop", "adversarial"]
    assert cs[0]["relevantes"] == ["session_01.md", "session_02.md"]
    assert cs[0]["turnos"] == ["session_01.md|D1:2 Leo", "session_02.md|D2:1 Ana"]
    assert cs[3]["relevantes"] == ["session_01.md", "session_02.md"] and cs[3]["dato"] == "2022"
    assert cs[4]["abstencion"] and cs[4]["relevantes"] == [] and cs[4]["dato"] == ""


def test_fechas_de_los_dos_formatos():
    assert bp.fecha_iso("2023/05/20 (Sat) 02:21") == "2023-05-20"
    assert bp.fecha_iso("1:56 pm on 8 May, 2023") == "2023-05-08"
    assert bp.fecha_iso("sin fecha") == ""


def test_miracl_consultas_y_notas_neutras():
    topics = {"q1": "¿Qué es X?", "q2": "¿Y?", "q3": "¿Z?"}
    qrels = {"q1": {"10#0": 1, "11#2": 0}, "q2": {"12#0": 0}, "q3": {"13#1": 1, "14#0": 1, "15#0": 1, "16#0": 1}}
    cs = bp.miracl_consultas(topics, qrels, "es")
    assert [c["qid"] for c in cs] == ["q1", "q3"]  # q2 no tiene ningun relevante
    assert cs[0]["estrato"] == "1" and cs[1]["estrato"] == "4+" and cs[0]["grupo"] == "es"
    archivos, nombre_de = bp.miracl_corpus({"10#0": ("X", "texto de X"), "11#2": ("Y", "## raro\ntexto")}, "2026-01-01")
    assert sorted(nombre_de.values()) == ["p00000.md", "p00001.md"]
    nota = archivos[f"memoria/notas/{nombre_de['11#2']}"]
    assert nota.startswith("---\nname: Y\nconfirmada: 2026-01-01\nfuente: MIRACL\n---\n") and "\n ## raro" in nota
    assert bp.leer_tsv("a\tb\n\nmal\n", 2) == [["a", "b"]]


def test_muestra_estratificada_determinista_y_shards_sin_solapes():
    items = [{"id": f"a{i}", "g": "a"} for i in range(80)] + [{"id": f"b{i}", "g": "b"} for i in range(20)] + [
        {"id": "c0", "g": "c"}]
    m1 = bp.muestra_estratificada(items, 20, lambda x: x["g"], lambda x: x["id"])
    m2 = bp.muestra_estratificada(list(reversed(items)), 20, lambda x: x["g"], lambda x: x["id"])
    assert {x["id"] for x in m1} == {x["id"] for x in m2}
    cuenta = {g: sum(x["g"] == g for x in m1) for g in "abc"}
    assert cuenta == {"a": 16, "b": 4, "c": 1}
    assert bp.muestra_estratificada(items, 0, lambda x: x["g"], lambda x: x["id"]) == items
    partes = [bp.del_shard(m1, (i, 3)) for i in range(3)]
    assert sorted(x["id"] for p in partes for x in p) == sorted(x["id"] for x in m1)
    assert bp.parse_shard("2/5") == (2, 5)
    for mal in ("5/5", "x", "1/0"):
        with pytest.raises(Exception):
            bp.parse_shard(mal)


def _c(cid, rel, grupo="g", abst=False, dato="", turnos=()):
    return {"id": cid, "grupo": grupo, "relevantes": rel, "abstencion": abst, "dato": dato, "turnos": list(turnos)}


def _r(ranking, top=None, seccion="", pasaje="", gris=(), ms=10.0):
    return {"ranking": ranking, "top": top, "seccion": seccion, "pasaje": pasaje, "gris": list(gris), "ms": ms,
            "capa": "hibrida", "semantica": "x"}


def test_metricas_de_recuperacion_ask_zona_gris_y_abstencion():
    filas = [
        bp.fila_de(_c("1", ["a.md"], dato="Madrid", turnos=["a.md|T1"]),
                   _r(["a.md", "b.md"], top="a.md", seccion="T1", pasaje="vive en Madrid")),
        bp.fila_de(_c("2", ["c.md", "d.md"]), _r(["x.md", "y.md", "c.md", "z.md", "d.md"], top="x.md")),
        bp.fila_de(_c("3", ["e.md"], dato="una respuesta larguisima de muchas palabras que no es un dato corto"),
                   _r(["q.md"], top=None, gris=["e.md"])),
        bp.fila_de(_c("4", [], abst=True), _r(["a.md"], top=None)),
        bp.fila_de(_c("5", [], abst=True), _r(["a.md"], top="a.md")),
    ]
    b = bp.bloque(filas)
    assert b["n"] == 5 and b["n_recuperacion"] == 3
    assert (b["R@1"], b["R@3"], b["R@5"], b["R@10"]) == (33.3, 66.7, 66.7, 66.7)
    assert b["R_todas@5"] == 66.7 and b["R_todas@3"] == 33.3
    assert b["MRR@10"] == round((1 + 1 / 3 + 0) / 3, 3)
    assert b["ask_responde"] == 66.7 and b["ask_top1"] == 33.3
    assert b["zona_gris_n"] == 1 and b["zona_gris_cobertura"] == 100.0
    assert b["turno@1"] == 100.0 and b["dato_pasaje_n"] == 1 and b["dato_pasaje"] == 100.0
    assert b["abstencion_n"] == 2 and b["abstencion_ok"] == 50.0
    # MIRACL: R@k es la fraccion de relevantes recuperados; Hit@k, que haya alguno.
    m = bp.bloque([filas[1]], recall_fraccion=True)
    assert m["R@3"] == 50.0 and m["Hit@3"] == 100.0 and m["R@5"] == 100.0
    import math
    ideal = 1 + 1 / math.log2(3)
    assert m["NDCG@10"] == round((1 / math.log2(4) + 1 / math.log2(6)) / ideal, 3)


def test_resumen_por_grupos_en_orden_oficial_y_unir_shards(tmp_path, capsys):
    f1 = bp.fila_de(_c("1", ["a.md"], grupo="temporal"), _r(["a.md"], top="a.md", ms=5))
    f2 = bp.fila_de(_c("2", ["a.md"], grupo="single-hop"), _r(["b.md"], top="b.md", ms=50))
    f3 = bp.fila_de(_c("3", [], grupo="adversarial", abst=True), _r([], top=None, ms=7))
    def parte(fs, sh):
        return {"suites": {"locomo": {"suite": "locomo", "filas": fs, "corpus": [{"indexado_s": 2.0}], "shard": sh,
                                      "ram_pico_mb": 900, "segundos": 3, "total_dataset": 3, "muestra": None}}}

    rutas = []
    for i, p in enumerate([parte([f1, f2], "0/2"), parte([f3, f1], "1/2")]):
        rutas.append(tmp_path / f"p{i}.json")
        rutas[-1].write_text(json.dumps(p), encoding="utf-8")
    total = tmp_path / "total.json"
    bp.main(["--unir", *map(str, rutas), "--json", str(total), "--markdown"])
    s = json.loads(total.read_text(encoding="utf-8"))["suites"]["locomo"]
    assert len(s["filas"]) == 3 and s["partes"] == ["0/2", "1/2"] and s["indexado_s_total"] == 4.0
    assert list(s["resumen"]["grupos"]) == ["single-hop", "temporal", "adversarial"]
    assert s["resumen"]["global"]["R@1"] == 50.0 and s["resumen"]["grupos"]["adversarial"]["abstencion_ok"] == 100.0
    assert s["resumen"]["latencia_ms"]["n"] == 3
    out = capsys.readouterr().out
    assert "### locomo" in out and "| **global** |" in out


class _MemFalso:
    """Imita la forma de mem.py: ask llama a search_ctx a traves del modulo (asi la espia la ve)."""

    def __init__(self, notas, cands, top):
        self.notas, self.cands, self.top = notas, cands, top

    def search_ctx(self, ctx, query, limit=5, include_overturned=False):
        meta = {"capa": "hibrida"}
        if self.notas is not None:
            meta["_rer"] = {"med": 0.0, "notas": self.notas}
        return {"results": [], "meta": meta, "cands": [{"file": f} for f in self.cands]}

    def ask(self, root, query):
        res = self.search_ctx(None, query, 3)
        res["meta"].pop("_rer", None)  # como el motor real: ask descarta las notas del reranker
        top = {"file": f"memoria/notas/{self.top}"} if self.top else None
        return {"top": top, "seccion": "T", "pasaje": "p", "candidatos": [{"file": "memoria/notas/g.md"}],
                "meta": res["meta"]}


def test_consultar_motor_lee_el_orden_del_reranker_sin_cambiar_ask():
    mem = _MemFalso({"id1": (0.2, 0), "id2": (3.0, 0), "id3": (1.0, 0), "id4": (2.0, 0)}, [], None)
    mem.search_ctx = mem.search_ctx  # atributo de instancia, como el de un modulo
    espia = bp.Espia(mem)
    archivo_de = {"id1": "a.md", "id2": "b.md", "id3": "c.md", "id4": "b.md"}
    r = bp.consultar_motor(mem, None, espia, archivo_de)("pregunta")
    assert r["ranking"] == ["b.md", "c.md", "a.md"] and r["top"] is None and r["gris"] == ["g.md"]
    assert not r["sin_rerank"]
    mem2 = _MemFalso(None, ["memoria/notas/z.md", "memoria/notas/y.md"], "z.md")
    espia2 = bp.Espia(mem2)
    r2 = bp.consultar_motor(mem2, None, espia2, {})("pregunta")
    assert r2["ranking"] == ["z.md", "y.md"] and r2["top"] == "z.md" and r2["sin_rerank"]


def test_cache_de_embeddings_no_cambia_vectores_y_no_repite():
    np = pytest.importorskip("numpy")
    llamadas = []

    def embed(ctx, texts, batch_size=1):
        llamadas.append(list(texts))
        return np.array([[float(len(t)), 1.0] for t in texts], dtype=np.float32)

    mem = types.SimpleNamespace(embed_texts=embed)
    bp.cache_embeddings(mem)
    ctx = {"np": np, "name": "m"}
    a = mem.embed_texts(ctx, ["uno", "dos", "uno"])
    b = mem.embed_texts(ctx, ["dos", "tres"])
    assert a.tolist() == [[3.0, 1.0], [3.0, 1.0], [3.0, 1.0]] and b.tolist() == [[3.0, 1.0], [4.0, 1.0]]
    assert llamadas == [["uno", "dos"], ["tres"]]


def test_nunca_descarga_dentro_de_pytest(tmp_path, monkeypatch):
    def prohibido(*a, **k):
        raise AssertionError("pytest no puede abrir la red")

    monkeypatch.setattr(bp.urllib.request, "urlopen", prohibido)
    with pytest.raises(RuntimeError, match="pytest"):
        bp.descargar("https://example.invalid/x.json", tmp_path / "x.json")
    assert not (tmp_path / "x.json").exists()
    (tmp_path / "y.json").write_text("[]", encoding="utf-8")
    assert bp.descargar("https://example.invalid/y.json", tmp_path / "y.json") == tmp_path / "y.json"


def test_medir_corpus_con_el_motor_real_en_modo_lexico(monkeypatch):
    """Montaje, indice, espia y puntuacion de punta a punta con mem.py real (sin modelos: MEM_NO_SEMANTIC=1)."""
    import evaluar

    mem = evaluar.cargar_modulo_mem(evaluar.PLANTILLA_MEM)
    monkeypatch.setattr(mem, "search_ctx", mem.search_ctx)  # la espia se retira al acabar la prueba
    espia = bp.Espia(mem)
    m = _locomo()
    m["qa"] = [{"question": "Who painted a picture?", "answer": "Ana", "evidence": ["D2:1"], "category": 4}]
    m["conversation"]["session_2"][0]["text"] = "I painted a picture of a sunset"
    filas, info = bp.medir_corpus(mem, "mini", bp.locomo_corpus(m), bp.locomo_consultas(m), espia)
    assert info["archivos"] == 2 and info["consultas"] == 1 and info["secciones"] >= 3
    f = filas[0]
    assert f["grupo"] == "single-hop" and f["n_rel"] == 1 and f["respondio"] and f["top_ok"] and f["pos"][:1] == [1]
    assert f["turno_ok"] is True


def test_unir_miracl_junta_los_idiomas_y_suma_el_total(tmp_path):
    def parte(idioma, n_dev):
        f = bp.fila_de(dict(_c(f"{idioma}:1", ["a.md"]), grupo=idioma), _r(["a.md"], top="a.md"))
        return {"suites": {"miracl": {"suite": "miracl", "filas": [f], "corpus": [], "shard": "0/1",
                                      "total_dataset": n_dev, "idiomas": {idioma: {"consultas_dev": n_dev}}}}}

    s = bp.unir([parte("es", 648), parte("en", 799)])["suites"]["miracl"]
    assert set(s["idiomas"]) == {"es", "en"} and s["total_dataset"] == 1447
    assert list(s["resumen"]["grupos"]) == ["en", "es"] and s["resumen"]["global"]["Hit@1"] == 100.0


# ---------------------------------------------------------------------
# Ola 1 (2026-12-10): fecha de la pregunta como "hoy", fecha de sesion en preguntas de fecha y adversarial_answer
# ---------------------------------------------------------------------
def test_longmemeval_pregunta_de_fecha_lleva_la_fecha_de_sesion_en_el_turno():
    q = dict(_lme(), question="When did I graduate with a degree?")
    archivos, c = bp.lme_corpus(q)
    assert "## Turn 1 (user) 2023-05-21\nI graduated" in archivos["memoria/notas/s001.md"]
    assert c["turnos"] == ["s001.md|Turn 1 (user) 2023-05-21"] and c["hoy"] == "2023-05-30"
    archivos, c = bp.lme_corpus(_lme())  # no pide fecha: los turnos no cambian
    assert "## Turn 1 (user)\nI graduated" in archivos["memoria/notas/s001.md"]


def test_fijar_hoy_mueve_la_edad_de_las_notas_y_se_restaura():
    mem = registro.cargar_motor()
    real = mem.days_since_date
    try:
        bp.fijar_hoy(mem, "2023-05-30")
        assert mem.days_since_date("2023-05-20") in (9, 10)  # 10 dias antes de la pregunta (+-1 por redondeo)
        assert mem.days_since_date("2023-06-15") == 0  # posterior a la pregunta
        assert mem._nota_caducada({"kind": "nota", "file": "memoria/notas/s.md", "confirmada": "2023-05-20"}) is False
        assert mem._nota_caducada({"kind": "nota", "file": "memoria/notas/s.md", "confirmada": "2023-03-01"}) is True
    finally:
        bp.fijar_hoy(mem, "")
    assert mem.days_since_date is real


def test_locomo_adversarial_guarda_la_respuesta_trampa_y_mide_el_engano():
    cs = bp.locomo_consultas(_locomo())
    adv = cs[4]
    assert adv["abstencion"] and adv["trampa"] == "y" and adv["turnos_trampa"] == ["session_01.md|D1:1 Ana"]
    c = dict(adv, trampa="adoption agencies")
    enganada = bp.fila_de(c, _r(["session_01.md"], top="session_01.md", seccion="D1:1 Ana",
                                pasaje="Ana researched adoption agencies"))
    calla = bp.fila_de(c, _r(["session_01.md"], top=None))
    assert enganada["trampa_turno"] is True and enganada["trampa_dato"] is True
    assert calla["trampa_turno"] is False and calla["trampa_dato"] is False
    b = bp.bloque([enganada, calla])
    assert b["trampa_turno"] == 50.0 and b["trampa_dato"] == 50.0 and b["abstencion_ok"] == 50.0
    assert bp.fila_de(dict(adv, trampa="Yes"), _r([], top="session_01.md"))["trampa_dato"] is None
