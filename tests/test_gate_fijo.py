"""Gate fijo de la banda media del reranker: nota + 0,5 * salto >= tau (docs/gate-fijo.md)."""
from __future__ import annotations

import importlib.util
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]


def _cargar_mem():
    spec = importlib.util.spec_from_file_location("mem_test_gate_fijo", RAIZ / "plantilla" / "mem.py")
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(mod)
    return mod


mem = _cargar_mem()
GTE = {"name": "gte-multilingual-reranker-base", "high": 1.0, "mid": -0.22, "gap": 0.6}


def test_tau_congelado_solo_para_gte():
    assert mem.GATE_FIJO == {"gte-multilingual-reranker-base": 0.20}
    assert mem.GATE_BETA == 0.5


def test_banda_media_por_debajo_del_gate_se_rechaza():
    # ortzadar-013 en dev: nota -0,217, salto 0,770 -> 0,168 < 0,20
    assert mem.rerank_accepts(GTE, -0.217, 0.770) is False
    # parafrasis buena de calibracion: -0,104 + 0,5 * 0,649 = 0,2205 >= 0,20
    assert mem.rerank_accepts(GTE, -0.104, 0.649) is True
    assert mem.rerank_accepts(GTE, -0.20, 0.80) is True  # 0,20 justo: pasa


def test_nota_alta_y_cortes_previos_no_cambian():
    assert mem.rerank_accepts(GTE, 1.0, 0.0) is True  # nota alta: firme sin mirar el gate
    assert mem.rerank_accepts(GTE, -0.23, 2.0) is False  # por debajo de medio
    assert mem.rerank_accepts(GTE, 0.5, 0.59) is False  # salto insuficiente


def test_otro_reranker_sin_gate():
    mmarco = {"name": "mmarco-mMiniLMv2-L12-H384-v1", "high": -2.2, "mid": -3.2, "gap": 1.5}
    assert mem.rerank_accepts(mmarco, -3.2, 1.5) is True  # -2,45 en la escala de mmarco: sin gate


def test_conformal_sustituye_al_gate_fijo():
    flojo = {**GTE, "conformal_score_min": 0.0925, "conformal_beta": 0.5}
    assert mem.rerank_accepts(flojo, -0.217, 0.770) is True  # 0,168 >= 0,0925
    duro = {**GTE, "conformal_score_min": 0.33, "conformal_beta": 0.5}
    assert mem.rerank_accepts(duro, -0.104, 0.649) is False  # 0,2205 < 0,33
