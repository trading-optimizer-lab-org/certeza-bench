"""Auditoria sin modelos de la bateria de calibracion ciega (calibracion_dura.py): conteos, datos reales en su
documento, parafrasis sin las palabras de la nota, trampas sin respuesta en el corpus e independencia del duro."""
from __future__ import annotations

import re
import sys
from datetime import date
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ))

import calibracion_dura as cal  # noqa: E402
import evaluar  # noqa: E402

CORPUS = cal.corpus(date(2026, 12, 9))
# Palabras de pregunta que no cuentan como clave: interrogativos, articulos, pronombres y verbos comodin.
VACIAS = frozenset("""
cual cuales cuanto cuanta cuantos cuantas como donde cuando quien quienes para porque sobre entre desde hasta
este esta estos estas tiene tienen tenemos nuestro nuestra nuestros nuestras todo toda todos todas cada
what which when where whose does much many long with from that this have there their each into over before
after about they them then than will would should could your ours
""".split())
NUM = re.compile(r"\d+(?:[.,]\d+)*")


def _texto_doc(proy: dict, doc: str) -> str:
    if doc.startswith("@"):
        d = next(d for d in proy["decisiones"] if d["id"] == doc[1:])
        return f"# {d['title']}\n{d['decision']}\n{d['why']}"
    return proy["archivos"][doc]


def _cuerpo(texto: str) -> str:
    """Sin la cabecera de metadatos (name, confirmada, fuente): eso no es contenido de la nota."""
    return texto.split("\n---\n", 1)[1] if texto.startswith("---\n") else texto


def _raices(texto: str) -> set[str]:
    return {w[:5] for w in re.findall(r"[a-z]+", evaluar.norm(texto)) if len(w) >= 4 and w not in VACIAS}


def _zona_dato(texto: str, datos: list[str]) -> str:
    """Titulo de la nota, encabezado de la seccion del dato y las lineas que lo contienen."""
    lineas = _cuerpo(texto).splitlines()
    zona = [l for l in lineas if l.startswith("# ")]
    seccion = ""
    for l in lineas:
        if l.startswith("## "):
            seccion = l
        if any(evaluar.contiene(evaluar.norm(l), evaluar.norm(d)) for d in datos):
            zona += [seccion, l]
    return "\n".join(zona)


def _todas():
    for c in CORPUS:
        for q in c["auditoria"]:
            yield c, q


def _parafrasis():
    return [(c, q) for c, q in _todas() if q["categoria"] == "parafrasis"]


def _trampas():
    return [(c, q) for c, q in _todas() if q["categoria"] != "parafrasis"]


def _textos(c: dict) -> list[str]:
    return [evaluar.norm(_cuerpo(t)) for t in c["archivos"].values()] + [
        evaluar.norm(f"{d['title']} {d['decision']} {d['why']}") for d in c["decisiones"]]


def test_conteos_exactos():
    cats = [q["categoria"] for _, q in _todas()]
    assert len(CORPUS) == 2
    assert {c: cats.count(c) for c in cal.CATEGORIAS} == {
        "parafrasis": 40, "trampa_tema": 25, "trampa_presuposicion": 10, "trampa_off": 5}
    for c in CORPUS:
        notas = [r for r in c["archivos"] if r.startswith("memoria/notas/") and not r.endswith("MEMORY.md")]
        assert len(notas) + len(c["decisiones"]) >= 15
        assert len({q["pregunta"] for q in c["auditoria"]}) == len(c["auditoria"])
    ingles = [q for _, q in _parafrasis() if not q["pregunta"].startswith("¿")]
    assert 10 <= len(ingles) <= 30, "mezcla de espanol e ingles"


def test_formato_valido_para_evaluar_y_montar_corpus(tmp_path):
    class MemFalso:
        n = 0

        def add_decision(self, root, title, decision, why, supersedes, **kw):
            self.n += 1
            return {"id": f"dec-{self.n:04d}"}

    for c in CORPUS:
        evaluar.validar_preguntas(c["preguntas"])
        root = (tmp_path / c["nombre"]).resolve()
        preguntas = evaluar.montar_corpus(root, c, MemFalso())
        assert all(not str(d).startswith("@") for p in preguntas for d in evaluar._lista(p.get("doc")))
        for rel in c["archivos"]:
            assert (root / rel).exists()
        assert "{CONF}" not in "".join(c["archivos"].values())


def test_los_40_datos_existen_en_su_documento_y_solo_en_el():
    for c, q in _parafrasis():
        texto = evaluar.norm(_cuerpo(_texto_doc(c, q["doc"])))
        otros = [evaluar.norm(_cuerpo(t)) for r, t in c["archivos"].items() if r != q["doc"]] + [
            evaluar.norm(f"{d['title']} {d['decision']} {d['why']}") for d in c["decisiones"]
            if "@" + d["id"] != q["doc"]]
        for d in evaluar._lista(q["dato"]):
            assert evaluar.contiene(texto, evaluar.norm(d)), (q["pregunta"], d)
            assert not any(evaluar.contiene(t, evaluar.norm(d)) for t in otros), ("dato ambiguo", q["pregunta"], d)


def test_parafrasis_sin_la_respuesta_dentro():
    for _, q in _parafrasis():
        nq = evaluar.norm(q["pregunta"])
        for d in evaluar._lista(q["dato"]):
            assert evaluar.norm(d) not in nq, q["pregunta"]
            for n in NUM.findall(d):
                assert n not in NUM.findall(nq), (q["pregunta"], n)


def test_parafrasis_sin_las_palabras_clave_de_la_nota():
    """Ninguna raiz (5 letras) de la pregunta esta en el titulo, el encabezado de la seccion del dato ni la linea
    del dato; y la pregunta comparte como mucho 2 raices con toda la nota."""
    malos = []
    for c, q in _parafrasis():
        texto = _texto_doc(c, q["doc"])
        rq = _raices(q["pregunta"])
        zona = rq & _raices(_zona_dato(texto, evaluar._lista(q["dato"])))
        total = rq & _raices(_cuerpo(texto))
        if zona or len(total) > 2:
            malos.append((q["pregunta"], sorted(zona), sorted(total)))
    assert not malos, malos


def test_trampas_sin_dato_que_responda_en_el_corpus():
    for c, q in _trampas():
        assert q.get("ausente"), q["pregunta"]
        for t in _textos(c):
            for rx in q["ausente"]:
                assert not re.search(rx, t), (q["pregunta"], rx)
        # La pregunta no trae una cifra candidata (solo anos de 4 cifras).
        for n in NUM.findall(q["pregunta"]):
            assert re.fullmatch(r"(19|20)\d\d", n), (q["pregunta"], n)


def test_trampas_del_mismo_tema_hablan_del_tema():
    for c, q in _trampas():
        if q["categoria"] != "trampa_tema":
            continue
        assert q["tema"] in c["archivos"], q["pregunta"]
        assert _raices(q["pregunta"]) & _raices(_cuerpo(c["archivos"][q["tema"]])), q["pregunta"]


def test_presuposiciones_desmentidas_por_su_nota():
    for c, q in _trampas():
        if q["categoria"] == "trampa_presuposicion":
            assert evaluar.norm(q["desmiente"]) in evaluar.norm(_cuerpo(c["archivos"][q["doc"]])), q["pregunta"]


def test_preguntas_limpias_para_evaluar():
    for c in CORPUS:
        for limpia, q in zip(c["preguntas"], c["auditoria"]):
            assert set(limpia) <= evaluar.CLAVES_PREGUNTA
            assert limpia["tipo"] == ("otras_palabras" if q["categoria"] == "parafrasis" else "sin_respuesta")
            assert ("doc" in limpia) == (q["categoria"] in ("parafrasis", "trampa_presuposicion"))


def test_independiente_del_benchmark_duro():
    """Ninguna pregunta ni linea de nota de esta bateria aparece en el duro (solo cuenta, no ensena nada)."""
    fuentes = [RAIZ / "benchmark_duro.py", *sorted((RAIZ / "duro").rglob("*.py"))]
    if not fuentes[0].exists():
        pytest.skip("sin benchmark duro en este arbol")
    duro = evaluar.norm("\n".join(p.read_text(encoding="utf-8", errors="replace") for p in fuentes))
    piezas = [q["pregunta"] for _, q in _todas()]
    piezas += [l for c in CORPUS for t in c["archivos"].values() for l in _cuerpo(t).splitlines() if len(l) >= 40]
    repetidas = sum(evaluar.norm(x) in duro for x in piezas)
    assert repetidas == 0, f"{repetidas} piezas compartidas con el benchmark duro"


def test_resumen_de_calibracion_sin_modelos():
    filas = []
    for c in CORPUS:
        for p in c["preguntas"]:
            trampa = p["tipo"] == "sin_respuesta"
            filas.append({"tipo": p["tipo"], "categoria": p["categoria"], "corpus": c["nombre"],
                          "pregunta": p["pregunta"], "respondio": not trampa, "abstencion_ok": trampa,
                          "dato_ok": True, "con_dato": not trampa, "doc_1": True, "prohibido_colado": [],
                          "respuesta": "x", "ms": 1.0, "tokens": 5, "zg_n": 0, "zg_tokens": 0,
                          "rerank": [["c1", 1.5, 0.9, 0.7, 0.5]], "capa": "hibrida"})
    r = evaluar.resumir_calibracion(filas, [{"nombre": c["nombre"]} for c in CORPUS])
    assert r["parafrasis"]["n"] == 40 and r["parafrasis"]["aciertos"] == 40
    assert r["trampas"]["total"]["n"] == 40 and r["trampas"]["total"]["abstiene"] == 40
    assert {k: r["trampas"][k]["n"] for k in cal.TRAMPAS} == {
        "trampa_tema": 25, "trampa_presuposicion": 10, "trampa_off": 5}
    assert len(r["detalle"]) == 80 and r["detalle"][0]["rerank_top"] == [1.5, 0.9]
