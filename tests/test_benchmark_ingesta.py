"""Auditoria sin modelos del corpus de ingesta (fase 0) y del flujo completo con el consolidador oraculo."""
from __future__ import annotations

import json
import re

import pytest

import benchmark_ingesta as b
from ingesta import escribir, flujo
from ingesta.formatos import leer


@pytest.fixture
def corpus_dir(tmp_path):
    carpeta = tmp_path / "corpus"
    return carpeta, b.escribir_corpus(carpeta)


def test_corpus_determinista():
    a, c = b.generar(), b.generar()
    assert a["archivos"] == c["archivos"] and a["preguntas"] == c["preguntas"]


def test_auditoria_del_corpus(corpus_dir):
    carpeta, corpus = corpus_dir
    crudo = {f: (carpeta / f).read_bytes().decode("utf-8") for f in corpus["archivos"]}
    fuentes = corpus["fuentes"]
    for h in corpus["hechos"]:
        texto_fuente = crudo[fuentes[h["fuente"]]]
        fechas = []
        for valor, desde, frase, retirada, _ in h["afirmaciones"]:
            assert frase in texto_fuente, (h["id"], frase)  # cada dato esta en algun mensaje
            assert valor.split()[0].strip(".") in frase or retirada or valor in frase, (h["id"], valor)
            fechas.append(desde)
        assert fechas == sorted(fechas)
        # Cada valor prohibido es antiguo: aparece en una afirmacion anterior a la vigente.
        vig = b.vigente(h)
        desde_vig = max(a[1] for a in h["afirmaciones"] if a[0] == vig and not a[3])
        for p in b.PROHIBIDO.get(h["id"], []):
            assert any(p in a[0] and a[1] < desde_vig or p in a[0] and a[3] for a in h["afirmaciones"]), (h["id"], p)
    todo = "".join(crudo.values())
    for v in list(corpus["secretos"].values()) + list(corpus["pii_tapar"].values()) + list(corpus["pii_conservar"].values()):
        assert v in todo, v  # cada secreto o dato personal sembrado esta en la lista y en el corpus
    pregs = corpus["preguntas"]
    assert len(pregs) >= 100 and len({q["id"] for q in pregs}) == len(pregs)
    assert {q["split"] for q in pregs} == {"dev", "test"}
    assert sum(q["split"] == "test" for q in pregs) >= 30
    por_id = {h["id"]: h for h in corpus["hechos"]}
    del_chat = {texto for _, texto in b.PREGUNTAS_CHAT.values()}
    for q in pregs:
        if q["tipo"] == "vigente":
            h = por_id[q["hecho"]]
            vig_txt = " ".join(a[4] for a in h["afirmaciones"] if a[0] == b.vigente(h))
            assert q["respuesta"].lower() in vig_txt.lower() or q["respuesta"] in vig_txt, q["id"]
        # Las preguntas de examen no copian las del chat (parafrasis escrita aparte).
        assert q["pregunta"] not in del_chat and f": {q['pregunta']}\n" not in todo


def test_exports_de_whatsapp(corpus_dir):
    carpeta, _ = corpus_dir
    e1, e2, e3 = (carpeta / f"whatsapp-export{i}.txt" for i in (1, 2, 3))
    l1, l2 = e1.read_text(encoding="utf-8"), e2.read_text(encoding="utf-8")
    assert l2.startswith(l1)
    assert len(re.findall(r"(?m)^\d\d/\d\d/2026, \d\d:\d\d - \w+: ", l1)) == 4000
    assert len(re.findall(r"(?m)^\d\d/\d\d/2026, \d\d:\d\d - \w+: ", l2)) == 4300
    lec = leer(e1)
    assert lec.meta["orden_fecha"] == "dmy" and not lec.meta["orden_ambiguo"]
    assert "<Se editó este mensaje.>" in e3.read_text(encoding="utf-8")


def test_reexport_4000_mas_300_solo_procesa_los_nuevos(corpus_dir, proyecto):
    carpeta, _ = corpus_dir
    p1 = flujo.preparar(proyecto, carpeta / "whatsapp-export1.txt", fuente="whatsapp")
    ruido1 = p1["ruido"]
    assert p1["nuevos"] == 4000 - ruido1 and p1["nuevos"] > 3900
    p2 = flujo.preparar(proyecto, carpeta / "whatsapp-export2.txt", fuente="whatsapp")
    assert p2["ya_vistos"] == p1["nuevos"]
    assert p2["nuevos"] == 300 - (p2["ruido"] - ruido1)
    assert all(l.startswith("whatsapp-") for l in p2["lotes"])
    nuevos_lotes = [flujo.cargar_entrada(proyecto, l) for l in p2["lotes"]]
    assert all(m["fecha"] >= "2026-05-01" for e in nuevos_lotes for m in e["mensajes"])
    # Export 3: un mensaje editado (nuevo) y otro borrado (ruido, no hace nada).
    p3 = flujo.preparar(proyecto, carpeta / "whatsapp-export3.txt", fuente="whatsapp")
    assert p3["nuevos"] == 1
    assert flujo.preparar(proyecto, carpeta / "whatsapp-export3.txt", fuente="whatsapp")["nuevos"] == 0


def test_flujo_completo_con_oraculo_sin_fugas_e_idempotente(corpus_dir, proyecto):
    carpeta, corpus = corpus_dir
    informes = b.montar_brazo(proyecto, carpeta, "C", corpus)
    aplicados = [i for i in informes if "validos" in i]
    assert aplicados and all(i["rechazos"] == [] for i in aplicados)
    total = sum(len(h["afirmaciones"]) for h in corpus["hechos"])
    assert sum(i["validos"] for i in aplicados) == total
    assert b.fugas(proyecto, corpus) == []
    datos = b"".join(p.read_bytes() for p in (proyecto / "memoria").rglob("*") if p.is_file() and p.name != "mem.py")
    for k, v in corpus["pii_conservar"].items():
        if k != "email_compras":  # ese solo va en la cabecera From: el autor se guarda por su nombre
            assert v.encode("utf-8") in datos, k  # telefonos y correos del texto se conservan por defecto
    notas = proyecto / "memoria" / "notas"
    tarifas = (notas / "tarifas-de-envio.md").read_text(encoding="utf-8")
    vigente = tarifas.split("## Historial")[0]
    assert "65 €" in vigente and "50 €" not in vigente
    assert "Responde a: ¿Cuánto cobramos ahora por el urgente?" in vigente
    prov = (notas / "proveedores.md").read_text(encoding="utf-8").split("## Historial")[0]
    assert "Cartonajes Sur" in prov and "Embalajes Delta" not in prov
    # Repetir todo (mismos exports) no cambia ni un byte ni crea decisiones.
    antes = {p: p.read_bytes() for p in (proyecto / "memoria").rglob("*.md")}
    jsonl = (proyecto / "memoria" / "decisiones.jsonl").read_bytes()
    otra = b.montar_brazo(proyecto, carpeta, "C", corpus)
    assert all(i.get("lotes") == [] for i in otra)
    for i in [x["lote"] for x in aplicados]:
        assert escribir.aplicar(proyecto, i)["ya_aplicado"]
    assert {p: p.read_bytes() for p in (proyecto / "memoria").rglob("*.md")} == antes
    assert (proyecto / "memoria" / "decisiones.jsonl").read_bytes() == jsonl
    decs = [json.loads(l) for l in jsonl.decode("utf-8").splitlines() if l.strip()]
    assert {d["date"] for d in decs} >= {"2026-01-12", "2026-05-12", "2026-06-03"}  # fechas reales, no la de hoy


def test_medicion_sin_modelos_no_empeora(corpus_dir, proyecto, tmp_path):
    """Suelo de regresion medido el 2026-12-10 (lexico, oraculo, split dev): brazo C 76 % de acierto vigente con
    1 valor prohibido; brazo A (transcripcion) 40 % en todo el corpus."""
    carpeta, corpus = corpus_dir
    b.montar_brazo(proyecto, carpeta, "C", corpus)
    dev = [q for q in corpus["preguntas"] if q["split"] == "dev" and q["tipo"] == "vigente"]
    r = b.medir(proyecto, dev)
    assert r["acierto"] >= 0.70 and r["prohibido"] <= 2, r
    brazo_a = b.proyecto_vacio(tmp_path, "brazo-a")
    b.montar_brazo(brazo_a, carpeta, "A", corpus)
    assert b.fugas(brazo_a, corpus) == []
    assert b.medir(brazo_a, dev)["acierto"] < r["acierto"]
