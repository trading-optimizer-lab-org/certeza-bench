"""Trabajador semantico sin bloqueo: E/S concurrente, cola de prioridad hacia un solo hilo de inferencia y
micro-lotes en los embed largos. Backend falso con retardo por micro-lote: nunca carga ONNX."""
from __future__ import annotations

import threading
import time
from pathlib import Path

import pytest

from test_semantic_worker import _cargar_mem

RETARDO = 0.03  # por micro-lote del backend falso


@pytest.fixture
def trabajador(tmp_path: Path, monkeypatch):
    mem = _cargar_mem()
    monkeypatch.setenv("MEM_WORKER_STATE", str(tmp_path / "w.json"))
    llamadas: list[tuple[str, int, float]] = []  # (op, textos o pares, instante de fin)
    en_curso = threading.Lock()  # el backend nunca se ejecuta en paralelo consigo mismo
    solapes = []

    def backend(op, req):
        if not en_curso.acquire(blocking=False):
            solapes.append(op)
            en_curso.acquire()
        try:
            if op == "embed":
                textos = list(req.get("texts") or [])
                if len(textos) > 8:
                    time.sleep(RETARDO)
                llamadas.append((op, len(textos), time.perf_counter()))
                return {"ok": True, "vectors": [[float(t) if t.isdigit() else -1.0] for t in textos]}
            llamadas.append((op, len(req.get("pairs") or []), time.perf_counter()))
            return {"ok": True, "scores": [1.5 for _ in req.get("pairs") or []]}
        finally:
            en_curso.release()

    hilo = threading.Thread(target=mem._serve_semantic_worker,
                            kwargs={"idle_s": 60.0, "backend": backend, "poll": 0.02})
    hilo.start()
    for _ in range(500):
        st = mem._worker_read_state()
        if st:
            break
        time.sleep(0.01)
    assert st
    try:
        yield mem, st, llamadas, solapes
    finally:
        mem._worker_send(st, {"op": "shutdown"}, timeout=2.0)
        hilo.join(5.0)
        assert not hilo.is_alive()


def _indexar(mem, st, n: int, resultado: dict, batch_size: int = 1) -> threading.Thread:
    def correr():
        resultado["resp"] = mem._worker_send(st, {"op": "embed", "model": "m", "rel": "r", "batch_size": batch_size,
                                                  "texts": [str(i) for i in range(n)]}, timeout=30.0)
        resultado["fin"] = time.perf_counter()

    h = threading.Thread(target=correr)
    h.start()
    return h


def _esperar_micro_lotes(llamadas, n: int) -> None:
    for _ in range(1000):
        if sum(1 for op, k, _ in llamadas if op == "embed" and k > 8) >= n:
            return
        time.sleep(0.002)
    raise AssertionError("el indexado no avanzo")


def test_consulta_en_medio_de_un_embed_largo_responde_en_menos_de_100_ms(trabajador):
    mem, st, llamadas, solapes = trabajador
    indexado: dict = {}
    h = _indexar(mem, st, 200, indexado)
    _esperar_micro_lotes(llamadas, 3)
    latencias = []
    for consulta in ({"op": "rerank", "model": "m", "rel": "r", "pairs": [["q", "p"]] * 15},
                     {"op": "embed", "model": "m", "rel": "r", "texts": ["consulta corta"]},
                     {"op": "ping"}):
        t0 = time.perf_counter()
        resp = mem._worker_send(st, consulta, timeout=30.0)
        latencias.append(time.perf_counter() - t0)
        assert resp and resp["ok"]
    hechos_al_responder = sum(1 for op, k, _ in llamadas if op == "embed" and k > 8)
    h.join(10.0)
    resp = indexado["resp"]
    # Cada consulta paso entre dos micro-lotes: como mucho un micro-lote de espera (30 ms) mas el apreton de manos.
    assert max(latencias) < 0.100, latencias
    # El indexado seguia vivo cuando contestaron las consultas, y termino integro y en orden.
    assert hechos_al_responder < 13 and indexado["fin"] > t0
    assert resp and resp["ok"] and resp["vectors"] == [[float(i)] for i in range(200)]
    lotes = [k for op, k, _ in llamadas if op == "embed" and k > 1]
    assert lotes == [16] * 12 + [8] and sum(lotes) == 200
    assert not solapes  # el backend ONNX nunca corrio dos inferencias a la vez


def test_micro_lote_respeta_batch_size_para_no_cambiar_los_vectores(trabajador):
    mem, st, llamadas, _ = trabajador
    indexado: dict = {}
    _indexar(mem, st, 40, indexado, batch_size=5).join(10.0)
    assert indexado["resp"]["vectors"] == [[float(i)] for i in range(40)]
    assert [k for op, k, _ in llamadas if op == "embed"] == [15, 15, 10]  # multiplos de batch_size


def test_dos_indexados_largos_no_retrasan_una_consulta_y_ambos_terminan(trabajador):
    mem, st, llamadas, solapes = trabajador
    a, b = {}, {}
    ha, hb = _indexar(mem, st, 100, a), _indexar(mem, st, 100, b)
    _esperar_micro_lotes(llamadas, 2)
    t0 = time.perf_counter()
    assert mem._worker_send(st, {"op": "rerank", "model": "m", "rel": "r", "pairs": [["q", "p"]]}, timeout=30.0)["ok"]
    assert time.perf_counter() - t0 < 0.100
    ha.join(10.0)
    hb.join(10.0)
    assert a["resp"]["vectors"] == b["resp"]["vectors"] == [[float(i)] for i in range(100)]
    assert not solapes


def test_error_del_backend_en_un_micro_lote_se_devuelve_y_el_trabajador_sigue(tmp_path: Path, monkeypatch):
    mem = _cargar_mem()
    monkeypatch.setenv("MEM_WORKER_STATE", str(tmp_path / "w.json"))

    def backend(op, req):
        textos = req.get("texts") or []
        if "falla" in textos:
            raise RuntimeError("modelo roto")
        return {"ok": True, "vectors": [[1.0] for _ in textos]}

    hilo = threading.Thread(target=mem._serve_semantic_worker,
                            kwargs={"idle_s": 60.0, "backend": backend, "poll": 0.02})
    hilo.start()
    try:
        for _ in range(500):
            st = mem._worker_read_state()
            if st:
                break
            time.sleep(0.01)
        textos = ["x"] * 20 + ["falla"] + ["x"] * 20
        resp = mem._worker_send(st, {"op": "embed", "model": "m", "rel": "r", "texts": textos}, timeout=5.0)
        assert resp and not resp["ok"] and "modelo roto" in resp["error"]
        assert mem._worker_send(st, {"op": "embed", "model": "m", "rel": "r", "texts": ["x"] * 20}, timeout=5.0)["ok"]
    finally:
        mem._worker_send(st, {"op": "shutdown"}, timeout=2.0)
        hilo.join(5.0)


def test_desconexion_del_cliente_cancela_un_embed_largo(trabajador):
    import json
    import secrets
    import socket

    mem, st, llamadas, solapes = trabajador
    token = str(st["token"])
    nonce_c = secrets.token_hex(16)
    sock = socket.create_connection((st["host"], int(st["port"])), timeout=5.0)
    try:
        fh = sock.makefile("rb")
        sock.sendall((json.dumps({"hello": nonce_c}) + "\n").encode("utf-8"))
        hola = json.loads(fh.readline(4096).decode("utf-8"))
        req = {
            "op": "embed", "model": "m", "rel": "r", "batch_size": 1,
            "texts": [str(i) for i in range(400)],  # 25 micro-lotes de 16 (~750 ms)
            "auth": mem._worker_firma(token, "c", nonce_c, str(hola["nonce"])),
        }
        sock.sendall((json.dumps(req) + "\n").encode("utf-8"))
        _esperar_micro_lotes(llamadas, 2)
    finally:
        sock.close()

    # Damos margen a que acabe el micro-lote en curso y se cancele el resto (sin completar los 25).
    time.sleep(0.45)
    hechos = sum(1 for op, k, _ in llamadas if op == "embed" and k > 8)
    assert 2 <= hechos < 20, f"el worker debia cancelar tras cerrar el cliente, pero hizo {hechos}/25 micro-lotes"
    # El worker sigue sano tras la cancelacion.
    resp = mem._worker_send(st, {"op": "embed", "model": "m", "rel": "r", "texts": ["ok"]}, timeout=5.0)
    assert resp and resp["ok"] and not solapes
