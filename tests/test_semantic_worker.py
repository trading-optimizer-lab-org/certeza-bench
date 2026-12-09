"""Tests del worker semantico bajo demanda con auto-cierre por inactividad."""
from __future__ import annotations

import importlib.util
import time
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]


def _cargar_mem():
    spec = importlib.util.spec_from_file_location("mem_worker_test", RAIZ / "plantilla" / "mem.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_worker_arranca_responde_ping_rechaza_token_invalido_y_se_detiene(tmp_path: Path, monkeypatch) -> None:
    mem = _cargar_mem()
    state_p = tmp_path / "semantic-worker.json"
    monkeypatch.setenv("MEM_WORKER_STATE", str(state_p))
    monkeypatch.setenv("MEM_WORKER_IDLE_S", "10")
    monkeypatch.delenv("MEM_NO_WORKER", raising=False)
    monkeypatch.delenv("MEM_NO_SEMANTIC", raising=False)

    try:
        st = mem._ensure_worker(timeout_start=5.0)
        assert st is not None
        assert state_p.is_file()
        assert st["host"] == "127.0.0.1"

        # Ping valido
        pong = mem._worker_send(st, {"op": "ping"}, timeout=2.0)
        assert pong and pong.get("ok") is True

        # Token incorrecto -> rechazado
        bad = mem._worker_send({**st, "token": "0000000000000000"}, {"op": "ping"}, timeout=2.0)
        assert bad and bad.get("ok") is False and bad.get("error") == "unauthorized"

        # Parada explicita limpia el archivo de estado
        assert mem._stop_semantic_worker() is True
        for _ in range(30):
            if not state_p.exists():
                break
            time.sleep(0.05)
        assert not state_p.exists()
    finally:
        mem._stop_semantic_worker()


def test_worker_se_cierra_solo_por_inactividad(tmp_path: Path, monkeypatch) -> None:
    mem = _cargar_mem()
    state_p = tmp_path / "semantic-worker-idle.json"
    monkeypatch.setenv("MEM_WORKER_STATE", str(state_p))
    monkeypatch.setenv("MEM_WORKER_IDLE_S", "1.0")
    monkeypatch.delenv("MEM_NO_WORKER", raising=False)
    monkeypatch.delenv("MEM_NO_SEMANTIC", raising=False)

    try:
        st = mem._ensure_worker(timeout_start=5.0)
        assert st is not None
        # Espera a que venza el idle (1.0s + margen)
        for _ in range(50):
            if not state_p.exists():
                break
            time.sleep(0.1)
        assert not state_p.exists()
    finally:
        mem._stop_semantic_worker()
