"""Auditoria del benchmark duro v2 (`evaluar.py --duro`): rapida, sin modelos ni indice.

Comprueba que el examen es justo: cada dato esta en su documento, ningun valor prohibido sigue vigente, las
entidades de trampa no existen, y la escala y las categorias son las prometidas.
"""
from __future__ import annotations

import importlib.util
import re
import sys
from collections import Counter
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ))
import benchmark_duro as bd  # noqa: E402
from duro.comun import secciones, texto  # noqa: E402

spec = importlib.util.spec_from_file_location("evaluar_duro_mod", RAIZ / "evaluar.py")
ev = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ev)

HOY = date(2026, 12, 9)
NUEVOS = ("klinik", "solaris", "academia")
INGLES = re.compile(r"\b(what|which|who|whom|how|when|where|why|is|are|does|do|the|our|we)\b", re.I)


@lru_cache(maxsize=None)
def C(nombre: str) -> dict:
    return bd.corpus_por_nombre(nombre, HOY)


def _lista(v):
    return [v] if isinstance(v, str) else list(v or [])


def _cuerpo(t: str) -> str:
    return t.split("\n---\n", 1)[-1] if t.startswith("---\n") else t


def _textos_doc(c: dict, doc: str) -> list[str]:
    if doc.startswith("@"):
        d = next((x for x in c["decisiones"] if x["id"] == doc[1:]), None)
        return [" ".join([d["title"], d["decision"], d.get("why", "")])] if d else []
    return [texto(t) for rel, t in c["archivos"].items() if rel == doc or rel.endswith("/" + doc)]


def _todo(c: dict) -> str:
    return ev.norm(" ".join(texto(t) for t in c["archivos"].values()) + " " + " ".join(
        f"{d['title']} {d['decision']} {d.get('why', '')}" for d in c["decisiones"]))


def _anuladas(c: dict) -> set[str]:
    return {d.get("sustituye") for d in c["decisiones"]} - {None, ""}


@pytest.mark.parametrize("nombre", bd.NOMBRES)
def test_formato_y_preguntas_validas(nombre):
    c = C(nombre)
    assert c["nombre"] == nombre
    ps = c["preguntas"]
    ev.validar_preguntas(ps)
    enun = [p["pregunta"] for p in ps]
    assert len(enun) == len(set(enun)), [e for e, n in Counter(enun).items() if n > 1]
    for p in ps:
        assert p["categoria"] in bd.CATEGORIAS, p
        assert (p["tipo"] == "sin_respuesta") == (p["categoria"] in bd.TRAMPAS), p["pregunta"]
    ids = [d["id"] for d in c["decisiones"]]
    assert len(ids) == len(set(ids)), "ids de decision repetidos"
    for i, d in enumerate(c["decisiones"]):
        assert d.get("sustituye", "") in ("", None) or d["sustituye"] in ids[:i], d
    for rel, t in c["archivos"].items():
        for ref in re.findall(r"\{\{dec:([^}]+)\}\}", texto(t)):
            assert ref in ids, f"{rel}: {{{{dec:{ref}}}}} no es una decision"
    assert bd.corpus_por_nombre(nombre, HOY) == c, "el corpus no es determinista"


@pytest.mark.parametrize("nombre", bd.NOMBRES)
def test_cada_dato_esta_en_alguno_de_sus_documentos(nombre):
    c = C(nombre)
    for p in c["preguntas"]:
        if p["tipo"] == "sin_respuesta":
            for d in _lista(p.get("doc")):
                assert _textos_doc(c, d), f"documento inexistente en la trampa '{p['pregunta']}': {d}"
            continue
        textos = [t for d in _lista(p["doc"]) for t in _textos_doc(c, d)]
        assert textos, f"documento inexistente en '{p['pregunta']}': {p['doc']}"
        datos = [ev.norm(x) for x in _lista(p["dato"])]
        assert any(all(ev.contiene(ev.norm(t), d) for d in datos) for t in textos), \
            f"el dato de '{p['pregunta']}' no esta en {p['doc']}"


@pytest.mark.parametrize("nombre", bd.NOMBRES)
def test_prohibidos_solo_en_notas_antiguas_y_decisiones_anuladas(nombre):
    c = C(nombre)
    ids = {d["id"] for d in c["decisiones"]}
    anuladas = _anuladas(c)
    vigentes = {rel: ev.norm(texto(t)) for rel, t in c["archivos"].items() if rel not in c["antiguos"]}
    for d in c["decisiones"]:
        if d["id"] not in anuladas:
            vigentes[f"@{d['id']}"] = ev.norm(" ".join([d["title"], d["decision"], d.get("why", "")]))
    for p in c["preguntas"]:
        for x in _lista(p.get("prohibido")):
            if x.startswith("@"):
                assert x[1:] in ids and x[1:] in anuladas, f"'{p['pregunta']}': {x} no es una decision anulada"
                continue
            colados = [rel for rel, t in vigentes.items() if ev.contiene(t, ev.norm(x))]
            assert not colados, f"'{p['pregunta']}': prohibido '{x}' aparece en texto vigente {colados}"


@pytest.mark.parametrize("nombre", bd.NOMBRES)
def test_entidades_de_trampa_no_existen(nombre):
    c = C(nombre)
    todo = _todo(c)
    for p in c["preguntas"]:
        if p["categoria"] == "entidad_ausente":
            assert str(p.get("nota", "")).startswith("ausente:"), p["pregunta"]
            ausente = p["nota"].split(":", 1)[1].strip()
            assert ausente and ev.contiene(ev.norm(p["pregunta"]), ev.norm(ausente)), \
                f"'{ausente}' no sale en la pregunta '{p['pregunta']}'"
            assert not ev.contiene(todo, ev.norm(ausente)), f"'{ausente}' existe en el corpus"


@pytest.mark.parametrize("nombre", bd.NOMBRES)
def test_notas_largas_estado_y_tamano(nombre):
    c = C(nombre)
    a = c["archivos"]
    for p in c["preguntas"]:
        if p["categoria"] != "nota_larga":
            continue
        largos = [t for d in _lista(p["doc"]) for t in _textos_doc(c, d) if 4000 <= len(_cuerpo(t)) <= 10000]
        assert largos, f"'{p['pregunta']}': ningun documento de 4.000-10.000 caracteres"
        if nombre in NUEVOS:
            dato = ev.norm(_lista(p["dato"])[0])
            pos = [ev.norm(_cuerpo(t)).find(dato) / max(1, len(ev.norm(_cuerpo(t)))) for t in largos]
            assert max(pos) >= 0.5, f"'{p['pregunta']}': el dato no esta en la mitad final ({max(pos):.2f})"
    assert "AGENTS.md" in a
    assert len(a["memoria/estado.md"].encode("utf-8")) <= 4096
    assert len(a["memoria/lecciones.md"].encode("utf-8")) <= 3072
    assert len(c["decisiones"]) >= 20
    assert any(rel.startswith("memoria/documentos/") for rel in a)
    minimos = (50, 250, 60) if nombre in NUEVOS else (60, 230, 70)
    n_sec = sum(secciones(t) for t in a.values())
    assert (len(a), n_sec, len(c["preguntas"])) >= minimos and len(a) >= minimos[0] and n_sec >= minimos[1] \
        and len(c["preguntas"]) >= minimos[2], (len(a), n_sec, len(c["preguntas"]))
    limite = (HOY - timedelta(days=120)).isoformat()
    assert c["antiguos"], "sin notas antiguas"
    for rel in c["antiguos"]:
        conf = re.search(r"^confirmada: (\S+)", a[rel], re.M)
        assert conf and conf.group(1) <= limite, f"{rel}: la nota antigua no es antigua"


def _profundidad(c: dict) -> int:
    padre = {d["id"]: d.get("sustituye") for d in c["decisiones"]}
    def prof(i):
        return 1 + (prof(padre[i]) if padre.get(i) else 0)
    return max((prof(i) for i in padre), default=0)


@pytest.mark.parametrize("nombre", bd.NOMBRES)
def test_categorias_y_casos_especiales(nombre):
    c = C(nombre)
    cats = Counter(p["categoria"] for p in c["preguntas"])
    minimo = 3 if nombre in NUEVOS else 2
    faltan = {k: cats.get(k, 0) for k in bd.CATEGORIAS if cats.get(k, 0) < minimo}
    assert not faltan, f"categorias por debajo de {minimo}: {faltan}"
    assert _profundidad(c) >= 4, "sin cadena v1 -> v4"
    assert sum(bool(INGLES.search(p["pregunta"])) for p in c["preguntas"] if p["categoria"] == "cross_lingual") >= 1
    for p in c["preguntas"]:
        if p["categoria"] == "multi_salto":
            textos = [t for d in _lista(p["doc"]) for t in _textos_doc(c, d)]
            assert any("[[" in t or "{{dec:" in t or "](" in t for t in textos) or len(_lista(p["doc"])) > 1, \
                f"multi-salto sin enlace: '{p['pregunta']}'"
    if nombre == "klinik":
        assert any(isinstance(t, bytes) and rel.endswith(".docx") for rel, t in c["archivos"].items())
        assert any(rel.endswith(".csv") and t.count("\n") >= 61 for rel, t in c["archivos"].items()
                   if isinstance(t, str))
    if nombre == "solaris":
        assert sum(len(INGLES.findall(texto(t))) > 40 for t in c["archivos"].values()) >= 2, "sin notas en ingles"
        assert sum("[[" in texto(t) for t in c["archivos"].values()) >= 5
        assert any("{{dec:" in texto(t) for t in c["archivos"].values())


def test_escala_global():
    cs = [C(n) for n in bd.NOMBRES]
    ps = [p for c in cs for p in c["preguntas"]]
    archivos = sum(len(c["archivos"]) for c in cs)
    secs = sum(secciones(t) for c in cs for t in c["archivos"].values())
    assert 250 <= archivos <= 360, archivos
    assert 1200 <= secs <= 1900, secs
    assert 300 <= len(ps) <= 380, len(ps)
    cats = Counter(p["categoria"] for p in ps)
    assert all(cats[k] >= 12 for k in bd.CATEGORIAS), cats


def test_muestra_estratificada_es_determinista_y_cubre_todo():
    ps = [p for n in bd.NOMBRES for p in C(n)["preguntas"]]
    m = ev.muestra_estratificada(ps, 80)
    assert m == ev.muestra_estratificada(ps, 80)
    assert 70 <= len(m) <= 90
    assert {p["categoria"] for p in m} == {p["categoria"] for p in ps}


def test_resumen_duro_cuenta_por_categoria_y_wilson():
    def fila(cat, tipo, **kw):
        base = {"categoria": cat, "corpus": "x", "tipo": tipo, "pregunta": f"{cat}-{len(kw)}", "respuesta": "r",
                "respondio": True, "ms": 10.0, "tokens": 5, "dominio": "", "zg_n": kw.get("zg", 0), "zg_tokens": 0}
        if tipo == "sin_respuesta":
            base["abstencion_ok"] = kw.get("abst", True)
            base["respondio"] = not base["abstencion_ok"]
            base["refuta"] = kw.get("refuta")
        else:
            base.update({"con_dato": True, "dato_ok": kw.get("ok", True), "doc_1": kw.get("doc1", True),
                         "prohibido_colado": kw.get("prohib", []), "respondio": kw.get("resp", True)})
        return base

    filas = [fila("cadena", "cambio"), fila("cadena", "cambio", ok=False, prohib=["v1"]),
             fila("parafrasis", "otras_palabras", ok=False, resp=False, doc1=False),
             fila("trampa_in", "sin_respuesta", abst=False), fila("trampa_off", "sin_respuesta", zg=3),
             fila("presuposicion_falsa", "sin_respuesta", abst=False, refuta=True)]
    r = ev.resumir_duro(filas, [{"nombre": "x", "memoria_total_tokens": 1000}])
    g = r["global"]
    assert (g["n"], g["aciertos"], g["erroneas"], g["abstenciones"], g["prohibidos"]) == (3, 1, 1, 1, 1)
    assert r["categorias"]["trampa_in"]["falsas"] == 1 and r["categorias"]["trampa_off"]["abstiene"] == 1
    assert r["trampas"]["trampa_off"]["con_zona_gris"] == 1 and r["trampas"]["trampa_in"]["con_zona_gris"] == 0
    assert r["trampas"]["presuposicion_falsa"]["refuta"] == 1
    assert r["trampas"]["total"]["n"] == 3 and r["trampas"]["total"]["falsas"] == 2
    lo, hi = r["categorias"]["cadena"]["ic95"]
    assert lo < 50 < hi
    assert r["latencia_ms"]["p95"] == 10.0 and r["latencia_ms"]["p99"] == 10.0 and len(r["fallos"]) == 4


def test_montar_corpus_con_docx_y_citas_a_decisiones(tmp_path):
    from duro.comun import docx

    mem = ev.cargar_modulo_mem(ev.PLANTILLA_MEM)
    data = {"archivos": {"memoria/notas/a.md": "# A\n\nLa regla vigente es {{dec:x2}}.\n",
                         "memoria/documentos/d.docx": docx([("h1", "Tarifas"), ("p", "Primera visita 45 euros"),
                                                            ("tabla", [["sede", "precio"], ["Norte", "50"]])])},
            "decisiones": [{"id": "x1", "title": "Regla", "decision": "uno"},
                           {"id": "x2", "title": "Regla", "decision": "dos", "sustituye": "x1"}],
            "preguntas": [{"pregunta": "regla", "doc": "@x2", "dato": "dos"}]}
    root = (tmp_path / "c").resolve()
    ps = ev.montar_corpus(root, data, mem)
    citado = re.search(r"dec-[0-9a-f]+", (root / "memoria/notas/a.md").read_text(encoding="utf-8")).group(0)
    assert ps[0]["doc"] == [citado]
    ruta = root / "memoria/documentos/d.docx"
    secs, aviso = mem._extract_doc_sections(ruta, ruta.read_bytes())
    plano = " ".join(t for s in secs for t in s)
    assert aviso is None and "Primera visita 45 euros" in plano and "Norte" in plano
