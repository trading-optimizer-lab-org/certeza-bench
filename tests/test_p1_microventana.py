"""Palanca 1B: micro-ventana y top-5 en la zona gris. Cada candidato ensena la frase que eligio el reranker y la mejor
otra linea de su trozo; al abstenerse salen hasta 5 candidatos y una respuesta [VERIFICA] ensena aparte sus
alternativas. FIRME no cambia ni paga nada, y el texto de la respuesta (lo que puntua) tampoco."""
from __future__ import annotations

import json

from conftest import nota
from test_zona_gris_doc2query import _modelos_falsos

EQUIPO = ("- Telmo Arriaga: lider tecnico; revisa la arquitectura y las ramas de version.\n"
          "- Ainhoa Lizarraga: QA; prueba cada candidata con la lista de comprobacion.\n"
          "- Iker Sola: soporte; contesta los correos de los usuarios.\n")
CONSULTA = "que compañera revisa la calidad antes de cada lanzamiento"


def test_ventana_junta_la_mejor_otra_linea_del_foco_en_orden(motor):
    terms = motor._query_terms(motor.tokenize_query(CONSULTA), {})
    foco = "equipo. " + EQUIPO.replace("- ", "")
    sola = motor.extract_passage(EQUIPO, "", terms, 120, query=CONSULTA, foco=foco, solo_foco=True)
    junta = motor.extract_passage(EQUIPO, "", terms, 120, query=CONSULTA, foco=foco, solo_foco=True, ventana=180)
    assert sola.startswith("Telmo") and "Ainhoa" not in sola
    # A igualdad de palabras de la consulta gana la linea mas cercana, y van en el orden del documento.
    assert junta.startswith("Telmo") and "Ainhoa Lizarraga" in junta and len(junta) <= 180
    # Sin sitio para las dos lineas, la ventana no se abre.
    assert motor.extract_passage(EQUIPO, "", terms, 120, query=CONSULTA, foco=foco, solo_foco=True, ventana=90) == sola


def test_ventana_en_tabla_solo_junta_filas_de_la_misma_tabla(motor):
    cuerpo = ("| Servicio | Tarifa |\n| --- | --- |\n| Fisioterapia | 45 EUR |\n| Osteopatia | 50 EUR |\n\n"
              "Las tarifas se revisan cada enero.\n")
    terms = motor._query_terms(motor.tokenize_query("tarifa de fisioterapia"), {})
    p = motor.extract_passage(cuerpo, "", terms, 120, query="tarifa de fisioterapia", ventana=180)
    assert p.startswith("| Servicio | Tarifa |") and "45 EUR" in p and "50 EUR" in p and "enero" not in p


def _equipo(proyecto):
    nota(proyecto, "equipo.md", EQUIPO, name="equipo")
    for i in range(6):
        nota(proyecto, f"otra{i}.md", f"La reunion {i} del equipo revisa los bugs abiertos del sprint {i}.",
             name=f"otra{i}")


def test_abstencion_ensena_top5_con_ventana(proyecto, motor, monkeypatch):
    _equipo(proyecto)
    _modelos_falsos(motor, monkeypatch, lambda q, p: -0.6 if "Telmo" in p else -0.9)
    r = motor.ask(proyecto, CONSULTA)
    assert r["top"] is None and r["estado"] == "zona_gris", r["texto"]
    assert 3 < len(r["candidatos"]) <= motor.ZONA_GRIS_MAX == 5
    eq = next(c for c in r["candidatos"] if c["file"].endswith("equipo.md"))
    assert "Ainhoa Lizarraga" in eq["pasaje"] and len(eq["pasaje"]) <= motor.ZONA_GRIS_VENTANA
    assert r["texto_zona_gris"].startswith(motor.ZONA_GRIS_AVISO_CORTO if motor.GRIS_COMPACTA_ON else motor.ZONA_GRIS_AVISO)
    json.dumps(r)


def test_verifica_ensena_alternativas_aparte_y_firme_no(proyecto, motor, monkeypatch):
    _equipo(proyecto)
    consulta = "quien revisa los bugs abiertos"
    # Nota media con salto: [VERIFICA] (entre medio -0,22 y alto 1,0; las demas muy por debajo).
    _modelos_falsos(motor, monkeypatch, lambda q, p: 0.5 if "sprint 3" in p else (-0.5 if "Telmo" in p else -1.0))
    r = motor.ask(proyecto, consulta)
    assert r["banda"] == "VERIFICA" and r["top"] is not None, r["texto"]
    assert r["texto"].startswith("[VERIFICA]") and "\n" not in r["texto"]
    assert 1 <= len(r["candidatos"]) <= motor.VERIFICA_ALTERNATIVAS
    assert all(c["id"] != r["top"]["id"] for c in r["candidatos"])
    assert r["texto_zona_gris"].startswith(motor.ZONA_GRIS_AVISO_CORTO if motor.GRIS_COMPACTA_ON else motor.ZONA_GRIS_AVISO)
    # Las alternativas no cambian el texto que puntua: es el mismo que sin alternativas.
    monkeypatch.setattr(motor, "VERIFICA_ALTERNATIVAS", 0)
    sin = motor.ask(proyecto, consulta)
    assert sin["texto"] == r["texto"] and sin["candidatos"] == [] and sin["texto_zona_gris"] == ""
    # FIRME (nota alta): ni alternativas ni zona gris.
    _modelos_falsos(motor, monkeypatch, lambda q, p: 2.0 if "sprint 3" in p else -1.0)
    monkeypatch.setattr(motor, "VERIFICA_ALTERNATIVAS", 4)
    f = motor.ask(proyecto, consulta)
    assert f["banda"] == "FIRME" and f["candidatos"] == [] and f["texto_zona_gris"] == ""


def test_zona_gris_lleva_las_marcas_de_la_nota(proyecto, motor, monkeypatch):
    """Un candidato de una nota caducada sale con su [REVISAR:...]: el agente no confunde un valor antiguo."""
    nota(proyecto, "tarifas-viejas.md", "zeta: limpieza dental a 42 EUR.", name="tarifas-viejas", confirmada="2024-01-10")
    nota(proyecto, "tarifas.md", "zeta: limpieza dental a 55 EUR.", name="tarifas")
    _modelos_falsos(motor, monkeypatch, lambda q, p: -0.8)
    r = motor.ask(proyecto, "precio de la limpieza dental zeta")
    assert r["top"] is None and len(r["candidatos"]) == 2, r["texto"]
    lineas = r["texto_zona_gris"].splitlines()[1:]
    vieja = next(x for x in lineas if "42 EUR" in x)
    nueva = next(x for x in lineas if "55 EUR" in x)
    assert "[REVISAR:" in vieja and "[REVISAR" not in nueva
