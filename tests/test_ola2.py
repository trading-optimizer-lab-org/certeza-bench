"""Ola 2 (docs/ola2-techo-entrega.md): zona gris en abstenciones del filtro de entidades (2C) y cache de vectores por
proyecto + reranker en paralelo (2D). Las piezas 2A y 2B se midieron y se descartaron."""
from __future__ import annotations

import pytest

from conftest import crear_proyecto, nota


def _modelos_falsos(motor, monkeypatch, nota_de):
    np = pytest.importorskip("numpy")
    vistos: list = []

    def emb(ctx, texts, batch_size=1):
        return np.array([[1.0, 0.0] for _ in texts], dtype=np.float32)

    def rerank(ctx, pares):
        vistos.extend(pares)
        return [nota_de(q, p) for q, p in pares]

    sem = {"np": np, "name": "falso", "q_prefix": "", "p_prefix": "", "cand_sim": 0.5, "confirm_sim": 0.6,
           "strong_sim": 0.9, "solo_sim": 0.8, "solo_margin": 0.2, "solo_z": 2.5, "key": "falso@1"}
    rer = {"name": "rer-falso", "high": 1.0, "mid": -0.22, "gap": 0.6}
    monkeypatch.setattr(motor, "get_semantic_ctx", lambda cfg=None: sem)
    monkeypatch.setattr(motor, "get_reranker_ctx", lambda cfg=None: rer)
    monkeypatch.setattr(motor, "embed_texts", emb)
    monkeypatch.setattr(motor, "rerank_pairs", rerank)
    return vistos


# ---------------------------------------------------------------------
# 2C. Zona gris en abstenciones del filtro de entidades
# ---------------------------------------------------------------------
def _plantilla(proyecto):
    nota(proyecto, "conductores.md", "## Oihane Lasarte\n\nEntro el 2026-11-16. Hace la ruta Norte-2 los martes.\n\n"
         "## Ander Urrutia\n\nLleva la furgoneta grande desde marzo.", name="conductores")
    nota(proyecto, "otra.md", "La nave cierra en agosto por vacaciones.", name="otra")


def test_2c_pasaje_con_la_entidad_va_a_zona_gris_sin_contestar(proyecto, motor, monkeypatch):
    _plantilla(proyecto)
    _modelos_falsos(motor, monkeypatch, lambda q, p: 1.5 if "Oihane" in p else -3.0)
    r = motor.ask(proyecto, "desde cuando trabaja Oihane Lasarte en la empresa")
    assert r["top"] is None and r["texto"].startswith("Sin resultados."), r["texto"]
    assert "ningun pasaje une" in r["meta"]["abstencion"]
    assert r["estado"] == "zona_gris" and "2026-11-16" in r["candidatos"][0]["pasaje"]
    assert "Oihane" in r["texto_zona_gris"]


def test_2c_exige_la_entidad_en_el_pasaje(proyecto, motor, monkeypatch):
    _plantilla(proyecto)
    _modelos_falsos(motor, monkeypatch, lambda q, p: 1.5 if "Oihane" in p else -3.0)
    r = motor.ask(proyecto, "desde cuando trabaja Oihane Lasarte en la empresa")
    assert all("Oihane" in c["pasaje"] or "Oihane" in c["section"] for c in r["candidatos"])
    monkeypatch.setattr(motor, "GRIS_ENTIDAD", False)
    r = motor.ask(proyecto, "desde cuando trabaja Oihane Lasarte en la empresa")
    assert r["top"] is None and r["candidatos"] == []


def test_2c_solo_relaja_lo_que_acepto_el_reranker(proyecto, motor, monkeypatch):
    _plantilla(proyecto)
    # -0,8: rechazado por el reranker (banda gris de siempre): se le sigue exigiendo otra palabra de la consulta.
    _modelos_falsos(motor, monkeypatch, lambda q, p: -0.8 if "Oihane" in p else -3.0)
    r = motor.ask(proyecto, "desde cuando trabaja Oihane Lasarte en la empresa")
    assert r["top"] is None and r["candidatos"] == []


# ---------------------------------------------------------------------
# 2D. Cache de vectores por proyecto y reranker en paralelo
# ---------------------------------------------------------------------
def test_2d_vectores_se_comprueban_una_vez_por_generacion_y_4_proyectos(tmp_path, motor, monkeypatch):
    _modelos_falsos(motor, monkeypatch, lambda q, p: 1.5 if "agosto" in p else -3.0)
    llamadas: list = []
    real = motor._ensure_vectors
    monkeypatch.setattr(motor, "_ensure_vectors", lambda conn, sem: llamadas.append(1) or real(conn, sem))
    motor._VEC_CACHE.clear()
    raices = []
    for i in range(5):
        root = crear_proyecto(tmp_path, f"p{i}")
        nota(root, "nave.md", "La nave cierra en agosto por vacaciones.", name="nave")
        raices.append(root)
    motor.ask(raices[0], "cuando cierra la nave")
    motor.ask(raices[0], "cuando cierra la nave por vacaciones")
    assert len(llamadas) == 1, "misma generacion: no se recorre la tabla otra vez"
    for root in raices[1:]:
        motor.ask(root, "cuando cierra la nave")
    assert len(motor._VEC_CACHE) == motor.VEC_CACHE_PROYECTOS == 4 and len(llamadas) == 5
    motor.ask(raices[4], "cuando cierra la nave")
    assert len(llamadas) == 5, "sigue en la cache"
    motor.ask(raices[0], "cuando cierra la nave")
    assert len(llamadas) == 6, "el menos usado salio de la cache"
    nota(raices[4], "nave2.md", "El muelle abre a las 7.", name="nave2")
    motor.ask(raices[4], "cuando abre el muelle")
    assert len(llamadas) == 7, "otra generacion del indice: se comprueban los vectores"


class _Tok:
    def encode(self, a, b):
        e = type("E", (), {})()
        e.ids, e.attention_mask, e.type_ids = [len(a), len(b)], [1, 1], [0, 1]
        return e


class _Sess:
    def run(self, _, feed):
        np = pytest.importorskip("numpy")
        return [np.array([[float(feed["input_ids"][0][1]) / 10.0]])]


def test_2d_paralelo_da_las_mismas_notas_en_el_mismo_orden(motor):
    np = pytest.importorskip("numpy")
    pares = [("q", "x" * n) for n in (5, 1, 9, 3, 7, 2)]
    serie = motor.rerank_pairs({"np": np, "tok": _Tok(), "sess": _Sess(), "has_tti": False, "par": 1}, pares)
    par = motor.rerank_pairs({"np": np, "tok": _Tok(), "sess": _Sess(), "has_tti": False, "par": 3}, pares)
    assert serie == par == [0.5, 0.1, 0.9, 0.3, 0.7, 0.2]
