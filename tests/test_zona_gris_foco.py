"""Zona gris guiada por el trozo del reranker: la frase de cada candidato sale del trozo que el reranker puntuo
(rer_text), no de una linea de otra parte de la nota que comparte una palabra suelta con la consulta. Ademas: el
top-5 solo para medir (ZONA_GRIS_MEDIR) no cambia el texto, y los umbrales del reranker se pueden fijar por entorno
para calibrarlos."""
from __future__ import annotations

import json

import pytest

from conftest import nota
from test_zona_gris_doc2query import _modelos_falsos

RELLENO = "\n".join(f"Muelle {i} abre a las {8 + i}:00." for i in range(22))
CUERPO = f"El proveedor de cajas entrega los martes.\n{RELLENO}\nzeta: anticipo maximo del 30 % sobre cada pedido.\n"
CONSULTA = "porcentaje que se puede adelantar al proveedor"


def test_extract_passage_solo_foco_elige_dentro_del_trozo(motor):
    terms = motor._query_terms(motor.tokenize_query(CONSULTA), {})
    foco = "Compras. zeta: anticipo maximo del 30 % sobre cada pedido."
    libre = motor.extract_passage(CUERPO, "", terms, 120, query=CONSULTA)
    guiado = motor.extract_passage(CUERPO, "", terms, 120, query=CONSULTA, foco=foco, solo_foco=True)
    assert "proveedor de cajas" in libre, "sin restriccion gana la palabra suelta 'proveedor'"
    assert "30 %" in guiado and "proveedor" not in guiado
    # Si ninguna linea esta en el foco, la restriccion no se aplica.
    assert motor.extract_passage(CUERPO, "", terms, 120, query=CONSULTA, foco="otra cosa", solo_foco=True) == libre


def test_zona_gris_usa_el_trozo_del_reranker(proyecto, motor, monkeypatch):
    np = pytest.importorskip("numpy")
    nota(proyecto, "compras.md", CUERPO, name="compras")
    _modelos_falsos(motor, monkeypatch, lambda q, p: -0.8 if "zeta" in p else -3.0)
    # La consulta y el trozo con "zeta" se parecen; el resto no: el reranker puntua el trozo del 30 %.
    monkeypatch.setattr(motor, "embed_texts", lambda ctx, texts, batch_size=1: np.array(
        [[1.0, 0.0] if ("zeta" in t or "adelantar" in t) else [0.0, 1.0] for t in texts], dtype=np.float32))
    r = motor.ask(proyecto, CONSULTA)
    assert r["top"] is None and r["estado"] == "zona_gris", r["texto"]
    assert len(r["candidatos"]) == 1 and "30 %" in r["candidatos"][0]["pasaje"]
    assert "proveedor de cajas" not in r["texto_zona_gris"]
    assert "candidatos_medir" not in r


def test_medir_top5_no_cambia_el_texto(proyecto, motor, monkeypatch):
    for i in range(6):
        nota(proyecto, f"p{i}.md", f"zeta proveedor {i}: se adelanta un {10 + i} % del pedido.", name=f"p{i}")
    _modelos_falsos(motor, monkeypatch, lambda q, p: -0.9)
    normal = motor.ask(proyecto, "zeta proveedor porcentaje")
    monkeypatch.setattr(motor, "ZONA_GRIS_MEDIR", motor.ZONA_GRIS_MAX + 2)
    medido = motor.ask(proyecto, "zeta proveedor porcentaje")
    assert len(normal["candidatos"]) == motor.ZONA_GRIS_MAX and "candidatos_medir" not in normal
    assert medido["texto_zona_gris"] == normal["texto_zona_gris"] and medido["candidatos"] == normal["candidatos"]
    assert len(medido["candidatos_medir"]) == 6 - motor.ZONA_GRIS_MAX
    json.dumps(medido)


def test_umbrales_del_reranker_por_entorno(motor, monkeypatch):
    spec = ("modelo", "onnx/m.onnx", 1.0, -0.22, 0.6, "Apache-2.0", True)
    for k in ("MEM_RER_HIGH", "MEM_RER_MID", "MEM_RER_GAP"):
        monkeypatch.delenv(k, raising=False)
    assert motor._umbrales_entorno(spec) == spec
    monkeypatch.setenv("MEM_RER_HIGH", "1.4")
    monkeypatch.setenv("MEM_RER_MID", "-0.42")
    assert motor._umbrales_entorno(spec)[2:5] == (1.4, -0.42, 0.6)
