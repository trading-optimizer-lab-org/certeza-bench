"""Pruebas de la puerta anti-regresion y del arnes herramientas/bucle_eval.py."""
from __future__ import annotations

import importlib.util
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]


def _cargar():
    spec = importlib.util.spec_from_file_location("bucle_eval_test", RAIZ / "herramientas" / "bucle_eval.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _base_ejemplo() -> dict:
    return {
        "integridad": {"ensamblado_ok": True, "pytest_ok": True},
        "sistema": {
            "no_local_onnx_ok": True,
            "worker_priority_ok": True,
            "cli_lex_wall_ms": 200.0,
            "cli_lex_cpu_ms": 110.0,
            "cli_lex_ram_mb": 28.0,
            "client_sem_ram_mb": 41.0,
            "client_sem_cpu_ms": 250.0,
            "worker_cold_wall_ms": 5000.0,
            "worker_warm_wall_ms": 2500.0,
            "worker_warm_cpu_s": 8.0,
            "worker_repeat_wall_ms": 2500.0,
            "worker_repeat_cpu_s": 8.0,
            "worker_ram_ws_mb": 1260.0,
            "worker_ram_priv_mb": 1630.0,
            "worker_idle_cpu_pct": 0.0,
        },
        "clasicas": {
            "aciertos": 101,
            "erroneas": 1,
            "prohibidos": 0,
            "trampas_abstiene": 24,
            "retirada_abstiene": 90,
            "notas_largas_aciertos": 25,
            "anti_overfit_aciertos": 38,
            "tokens_por_acierto": 80.0,
        },
        "calibracion": {
            "parafrasis_aciertos": 7,
            "parafrasis_erroneas": 1,
            "trampas_abstiene": 27,
            "techo_verifica_pct": 77.5,
        },
        "diario": {
            "frescura_ok": True,
            "frescura_ms": 220.0,
            "arranque_wall_ms": 180.0,
            "arranque_tokens": 900.0,
            "pulso_wall_ms": 2000.0,
            "disco_cache_mb": 2400.0,
            "disco_bytes_por_trozo": 4200.0,
            "proyecto_grande_p50_ms": 950.0,
            "proyecto_grande_p95_ms": 1600.0,
            "concurrencia_4_p95_ms": 2400.0,
            "concurrencia_4_cpu_pct": 25.0,
            "ask_todos_wall_ms": 2600.0,
            "ask_todos_cobertura_pct": 100.0,
            "index_1000_lex_ms": 1200.0,
            "index_1_nota_ms": 450.0,
            "vector_trozos_por_s": 25.0,
            "search_recall_at_5_pct": 95.0,
            "search_tokens_medios": 180.0,
        },
    }


def test_aceptado_cuando_mejora_sin_regresiones():
    be = _cargar()
    base = _base_ejemplo()
    actual = _base_ejemplo()
    actual["sistema"]["worker_repeat_wall_ms"] = 450.0
    actual["sistema"]["worker_repeat_cpu_s"] = 0.2
    actual["calibracion"]["parafrasis_aciertos"] = 10
    comp = be.comparar_con_base(actual, base)
    assert comp["aceptado"] is True
    assert not comp["regresiones"]
    mej = {m["metrica"] for m in comp["mejoras"]}
    assert "sistema.worker_repeat_wall_ms" in mej
    assert "calibracion.parafrasis_aciertos" in mej


def test_rechazado_si_pierde_un_solo_acierto_o_suma_una_erronea():
    be = _cargar()
    base = _base_ejemplo()
    actual = _base_ejemplo()
    actual["sistema"]["worker_ram_ws_mb"] = 700.0  # gran mejora de RAM...
    actual["clasicas"]["aciertos"] = 100  # ...pero pierde 1 acierto -> RECHAZADO
    comp = be.comparar_con_base(actual, base)
    assert comp["aceptado"] is False
    assert [r["metrica"] for r in comp["regresiones"]] == ["clasicas.aciertos"]


def test_rechazado_si_empeora_cpu_o_ram_o_prioridad():
    be = _cargar()
    base = _base_ejemplo()
    actual = _base_ejemplo()
    actual["sistema"]["worker_idle_cpu_pct"] = 4.2
    actual["sistema"]["worker_ram_ws_mb"] = 1800.0
    actual["sistema"]["worker_priority_ok"] = False
    comp = be.comparar_con_base(actual, base)
    assert comp["aceptado"] is False
    regs = {r["metrica"] for r in comp["regresiones"]}
    assert {"sistema.worker_idle_cpu_pct", "sistema.worker_ram_ws_mb", "sistema.worker_priority_ok"} <= regs


def test_rechazado_si_falla_integridad():
    be = _cargar()
    base = _base_ejemplo()
    actual = _base_ejemplo()
    actual["integridad"]["pytest_ok"] = False
    comp = be.comparar_con_base(actual, base)
    assert comp["aceptado"] is False
    assert any(r["metrica"] == "integridad.pytest_ok" for r in comp["regresiones"])


def test_rechazado_si_empeoran_metricas_diarias():
    be = _cargar()
    base = _base_ejemplo()
    actual = _base_ejemplo()
    actual["diario"]["frescura_ok"] = False
    actual["diario"]["pulso_wall_ms"] = 3200.0
    actual["diario"]["disco_cache_mb"] = 2700.0
    actual["diario"]["search_recall_at_5_pct"] = 90.0
    comp = be.comparar_con_base(actual, base)
    assert comp["aceptado"] is False
    regs = {r["metrica"] for r in comp["regresiones"]}
    assert {
        "diario.frescura_ok",
        "diario.pulso_wall_ms",
        "diario.disco_cache_mb",
        "diario.search_recall_at_5_pct",
    } <= regs


def test_aceptado_si_mejoran_metricas_diarias_sin_regresiones():
    be = _cargar()
    base = _base_ejemplo()
    actual = _base_ejemplo()
    actual["diario"]["pulso_wall_ms"] = 250.0
    actual["diario"]["ask_todos_wall_ms"] = 450.0
    actual["diario"]["disco_cache_mb"] = 1800.0
    actual["diario"]["vector_trozos_por_s"] = 45.0
    comp = be.comparar_con_base(actual, base)
    assert comp["aceptado"] is True
    assert not comp["regresiones"]
    mej = {m["metrica"] for m in comp["mejoras"]}
    assert {"diario.pulso_wall_ms", "diario.ask_todos_wall_ms", "diario.disco_cache_mb", "diario.vector_trozos_por_s"} <= mej
