"""Premisa desmentida: si la pregunta da por hecho algo que la memoria dice que no existe o se quito, `ask` no lo
cuenta como respuesta (top None) pero ensena la frase que lo desmiente con su id."""
from __future__ import annotations

import json

from conftest import nota
from test_zona_gris_doc2query import _modelos_falsos


def _corpus(proyecto):
    nota(proyecto, "guardias.md", "Sabados: guardia de 9:00 a 14:00. Domingos: no hay guardia de domingo.",
         name="guardias")
    nota(proyecto, "muestras.md", "Las muestras se conservan a 4 grados y nunca mas de 48 h en la nevera.",
         name="muestras")


def test_desmiente_lo_que_la_pregunta_da_por_hecho(proyecto, motor, monkeypatch):
    _corpus(proyecto)
    _modelos_falsos(motor, monkeypatch, lambda q, p: 2.0 if "domingo" in p.lower() else -3.0)
    r = motor.ask(proyecto, "a que hora empieza la guardia del domingo")
    assert r["top"] is None and r["estado"] == "premisa_desmentida", r["texto"]
    assert r["texto"].startswith("[PREMISA DESMENTIDA] [not-") and "no hay guardia" in r["texto"]
    assert r["desmiente"]["file"].endswith("guardias.md")
    json.dumps(r)


def test_nunca_y_preguntas_negativas_no_desmienten(motor):
    # "nunca" limita una regla, no niega que exista; y si la pregunta ya niega, el pasaje negativo la contesta.
    assert motor.premisa_desmentida("cuanto tiempo puede esperar una muestra", "nunca mas de 48 h") == ""
    assert motor.premisa_desmentida("desde cuando ya no hay guardia", "Ya no hay guardia desde marzo.") == ""
    assert motor.premisa_desmentida("cuanto cuesta Grafana", "Se elimina Grafana: el panel dibuja sus graficos.")
    # Una consulta telegrafica no presupone nada: "se eliminan a los 12 meses" es su respuesta.
    assert motor.premisa_desmentida("RGPD candidatos 12 meses", "Los historiales se eliminan a los 12 meses.") == ""
    # La frase negativa debe hablar de algo de la pregunta.
    assert motor.premisa_desmentida("cuanto cuesta Grafana", "Ya no se usa el fax.") == ""
