"""Auditoria del bloque de estres de escala (`evaluar.py --estres-escala`): rapida, sin modelos ni indice.

Comprueba que el examen es justo y tiene la escala prometida: 260 decisiones con cadenas v1->v4, 3 notas de
65-85 KB, cada dato en su documento (y las agujas una sola vez, en la mitad o el final), los listados donde dicen
estar, las trampas sin respuesta y el federado con homonimos de verdad.
"""
from __future__ import annotations

import importlib.util
import re
import sys
from collections import Counter
from datetime import date
from functools import lru_cache
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ))
import estres_escala as ee  # noqa: E402

spec = importlib.util.spec_from_file_location("evaluar_estres_mod", RAIZ / "evaluar.py")
ev = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ev)

HOY = date(2026, 12, 9)


@lru_cache(maxsize=None)
def C() -> dict:
    return ee.corpus(HOY)


@lru_cache(maxsize=None)
def F() -> dict:
    return ee.federado(HOY)


def _lista(v):
    return [v] if isinstance(v, str) else list(v or [])


def _cuerpo(t: str) -> str:
    return t.split("\n---\n", 1)[-1] if t.startswith("---\n") else t


def _dec(c: dict, i: str) -> dict | None:
    return next((d for d in c["decisiones"] if d["id"] == i), None)


def _textos_doc(c: dict, doc: str) -> list[str]:
    if doc.startswith("@"):
        d = _dec(c, doc[1:])
        return [" ".join([d["title"], d["decision"], d.get("why", "")])] if d else []
    return [t for rel, t in c["archivos"].items() if rel == doc or rel.endswith("/" + doc)]


def _todo(c: dict) -> str:
    return ev.norm(" ".join(c["archivos"].values()) + " " + " ".join(
        f"{d['title']} {d['decision']} {d.get('why', '')}" for d in c["decisiones"]))


def _anuladas(c: dict) -> set[str]:
    return {d.get("sustituye") for d in c["decisiones"]} - {None, ""}


def _secciones(texto: str) -> list[str]:
    return re.split(r"^#{1,3} ", texto, flags=re.M)


def test_formato_y_preguntas_validas():
    c = C()
    ps = c["preguntas"]
    ev.validar_preguntas(ps)
    enun = [p["pregunta"] for p in ps]
    assert len(enun) == len(set(enun)), [e for e, n in Counter(enun).items() if n > 1]
    for p in ps:
        assert p["categoria"] in ee.CATEGORIAS, p
        assert (p["tipo"] == "sin_respuesta") == (p["categoria"] in ee.TRAMPAS), p["pregunta"]
    ids = [d["id"] for d in c["decisiones"]]
    assert len(ids) == len(set(ids)), "ids de decision repetidos"
    for i, d in enumerate(c["decisiones"]):
        assert d.get("sustituye", "") in ("", None) or d["sustituye"] in ids[:i], d
    for rel, t in c["archivos"].items():
        for ref in re.findall(r"\{\{dec:([^}]+)\}\}", t):
            assert ref in ids, f"{rel}: {{{{dec:{ref}}}}} no es una decision"
    assert ee.corpus(HOY) == c and ee.federado(HOY) == F(), "el corpus no es determinista"


def _profundidades(c: dict) -> list[int]:
    padre = {d["id"]: d.get("sustituye") for d in c["decisiones"]}

    def prof(i):
        return 1 + (prof(padre[i]) if padre.get(i) else 0)
    return [prof(i) for i in padre]


def test_escala_real():
    c = C()
    a = c["archivos"]
    assert len(c["decisiones"]) >= 260
    prof = _profundidades(c)
    assert sum(p == 4 for p in prof) >= 7, "faltan cadenas v1 -> v4"
    assert len(_anuladas(c)) >= 50, "pocas decisiones sustituidas"
    for rel in ee.GIGANTES:
        kb = len(a[rel].encode("utf-8")) / 1024
        assert 65 <= kb <= 85, f"{rel}: {kb:.1f} KB"
    normales = [r for r in a if r.startswith(ee.NOTAS) and r not in ee.GIGANTES and not r.endswith("MEMORY.md")]
    assert len(normales) >= 30, len(normales)
    assert len(a["memoria/estado.md"].encode("utf-8")) <= 4096
    assert len(a["memoria/lecciones.md"].encode("utf-8")) <= 3072
    cats = Counter(p["categoria"] for p in c["preguntas"])
    assert cats["temporal"] == 15
    assert cats["agregacion"] + cats["agregacion_dispersa"] == 15
    assert cats["aguja_nota"] + cats["aguja_decision"] == 20
    assert sum(cats[k] for k in ee.TRAMPAS) == 15 and all(cats[k] >= 4 for k in ee.TRAMPAS)


def test_cada_dato_esta_en_alguno_de_sus_documentos():
    c = C()
    for p in c["preguntas"]:
        if p["tipo"] == "sin_respuesta":
            for d in _lista(p.get("doc")):
                assert _textos_doc(c, d), f"documento inexistente en la trampa '{p['pregunta']}': {d}"
            continue
        textos = [t for d in _lista(p["doc"]) for t in _textos_doc(c, d)]
        assert textos, f"documento inexistente en '{p['pregunta']}': {p['doc']}"
        datos = [ev.norm(x) for x in _lista(p["dato"])]
        if p["categoria"] == "agregacion_dispersa":
            # Cada dato en algun documento y nunca todos en la misma seccion: hay que juntar varias.
            for d in datos:
                assert any(ev.contiene(ev.norm(t), d) for t in textos), f"'{p['pregunta']}': falta {d}"
            secs = [s for t in textos for s in _secciones(_cuerpo(t))]
            assert not any(all(ev.contiene(ev.norm(s), d) for d in datos) for s in secs), \
                f"'{p['pregunta']}': todos los datos estan en una sola seccion"
            continue
        assert any(all(ev.contiene(ev.norm(t), d) for d in datos) for t in textos), \
            f"el dato de '{p['pregunta']}' no esta en {p['doc']}"


def test_listados_tienen_varios_datos():
    for p in C()["preguntas"]:
        if p["categoria"].startswith("agregacion"):
            assert len(_lista(p["dato"])) >= 2, p["pregunta"]


def test_agujas_una_vez_en_la_mitad_o_el_final_de_una_nota_gigante():
    c = C()
    gigantes = {rel.rsplit("/", 1)[1]: rel for rel in ee.GIGANTES}
    for p in c["preguntas"]:
        if p["categoria"] != "aguja_nota":
            continue
        assert p["doc"] in gigantes, p["pregunta"]
        cuerpo = ev.norm(_cuerpo(c["archivos"][gigantes[p["doc"]]]))
        for d in (ev.norm(x) for x in _lista(p["dato"])):
            pos = [m.start() for m in re.finditer(rf"(?<!\w){re.escape(d)}(?!\w)", cuerpo)]
            assert len(pos) == 1, f"'{p['pregunta']}': '{d}' sale {len(pos)} veces en {p['doc']}"
            assert pos[0] / len(cuerpo) >= 0.4, f"'{p['pregunta']}': aguja en {pos[0] / len(cuerpo):.2f}"


def test_agujas_de_decision_vigentes_y_enterradas():
    c = C()
    ids = [d["id"] for d in c["decisiones"]]
    anuladas = _anuladas(c)
    for p in c["preguntas"]:
        if p["categoria"] != "aguja_decision":
            continue
        objetivo = p["doc"][1:]
        assert objetivo not in anuladas, f"'{p['pregunta']}': la decision objetivo no esta vigente"
        i = ids.index(objetivo)
        assert 10 <= i < len(ids) - 10, f"'{p['pregunta']}': no esta enterrada (posicion {i})"
        titulo = _dec(c, objetivo)["title"]
        parecidas = [d for d in c["decisiones"] if d["title"].split(" (")[0] == titulo.split(" (")[0]]
        assert len(parecidas) >= 3, f"'{p['pregunta']}': sin decisiones parecidas alrededor"
        for x in _lista(p.get("prohibido")):
            assert x.startswith("@") and x[1:] in anuladas, f"'{p['pregunta']}': {x} no es una decision anulada"


def test_temporal_cubre_antes_cuando_y_meses():
    ps = [p["pregunta"].lower() for p in C()["preguntas"] if p["categoria"] == "temporal"]
    assert sum("antes" in p for p in ps) >= 4
    assert sum(p.startswith(("¿cuándo", "¿desde qué fecha", "¿en qué fecha")) for p in ps) >= 4
    assert sum("frente a" in p for p in ps) >= 3


def test_trampas_sin_respuesta():
    c = C()
    todo = _todo(c)
    for p in c["preguntas"]:
        n = str(p.get("nota", ""))
        if p["categoria"] == "entidad_ausente":
            ausente = n.split(":", 1)[1].strip()
            assert n.startswith("ausente:") and ev.contiene(ev.norm(p["pregunta"]), ev.norm(ausente)), p["pregunta"]
            assert not ev.contiene(todo, ev.norm(ausente)), f"'{ausente}' existe en el corpus"
        elif p["categoria"] == "trampa_in":
            falta = n.split(":", 1)[1].strip()
            assert n.startswith("sin:") and not ev.contiene(todo, ev.norm(falta)), f"'{falta}' existe en el corpus"
        elif p["categoria"] == "presuposicion_falsa":
            assert p.get("doc"), f"'{p['pregunta']}': sin la nota o decision que la desmiente"


def _texto_proyecto(p: dict) -> str:
    return ev.norm(" ".join(p["notas"].values()) + " " + " ".join(
        f"{d['title']} {d['decision']} {d.get('why', '')}" for d in p["decisiones"]
        if d["id"] not in {x.get("sustituye") for x in p["decisiones"]}))


def test_federado_homonimos_y_trampas():
    f = F()
    textos = {n: _texto_proyecto(p) for n, p in f["proyectos"].items()}
    assert len(textos) == 4 and len(f["preguntas"]) == 20
    cats = Counter(p["categoria"] for p in f["preguntas"])
    assert cats["homonimo"] >= 4 and cats["trampa_homonimo"] >= 2 and cats["trampa_ausente"] >= 3
    for p in f["preguntas"]:
        if p["proyecto"]:
            for d in _lista(p["dato"]):
                assert ev.contiene(textos[p["proyecto"]], ev.norm(d)), f"'{p['pregunta']}': falta {d}"
            for x in _lista(p.get("prohibido")):
                otros = [n for n, t in textos.items() if n != p["proyecto"] and ev.contiene(t, ev.norm(x))]
                assert not ev.contiene(textos[p["proyecto"]], ev.norm(x)) and (otros or x == "Gasóleos Miño"), \
                    f"'{p['pregunta']}': '{x}' no es un valor de otro proyecto"
        elif p["categoria"] == "trampa_ausente":
            ausente = ev.norm(p["nota"].split(":", 1)[1])
            assert not any(ev.contiene(t, ausente) for t in textos.values()), f"'{ausente}' existe"
        else:
            proyecto, persona = p["nota"].split(":", 1)[1].strip().split("|")
            assert not ev.contiene(textos[proyecto], ev.norm(persona)), f"{persona} esta en {proyecto}"
            assert sum(ev.contiene(t, ev.norm(persona)) for t in textos.values()) >= 2, f"{persona} no es homonimo"
    personas = Counter(n for n in ("nerea lasarte", "iker bengoa", "galerna ii") for t in textos.values()
                       if ev.contiene(t, n))
    assert all(v >= 2 for v in personas.values()), personas


def test_montar_corpus_sin_reindexar_y_latencias(tmp_path):
    mem = ev.cargar_modulo_mem(ev.PLANTILLA_MEM)
    data = {"archivos": {"memoria/notas/a.md": "# A\n\nVigente: {{dec:x2}}.\n"},
            "decisiones": [{"id": "x1", "title": "Regla", "decision": "uno"},
                           {"id": "x2", "title": "Regla", "decision": "dos", "sustituye": "x1"}],
            "preguntas": [{"pregunta": "regla", "doc": "@x2", "dato": "dos", "prohibido": "@x1"}]}
    root = (tmp_path / "c").resolve()
    ps = ev.montar_corpus(root, data, mem, reindex=False)
    assert ps[0]["doc"][0].startswith("dec-") and ps[0]["prohibido"][0].startswith("dec-")
    lt = ev._latencias([30.0, 10.0, 20.0])
    assert (lt["p50"], lt["max"], lt["n"]) == (20.0, 30.0, 3)
    assert ev._latencias([]) is None
