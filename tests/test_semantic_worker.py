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

        # Token incorrecto: la prueba del trabajador no cuadra y el cliente no llega a mandar la consulta
        assert mem._worker_send({**st, "token": "0000000000000000"}, {"op": "ping"}, timeout=2.0) is None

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


def test_ttl_cuenta_desde_la_ultima_inferencia_y_el_ping_no_lo_renueva(tmp_path: Path, monkeypatch) -> None:
    import threading

    mem = _cargar_mem()
    state_p = tmp_path / "w.json"
    monkeypatch.setenv("MEM_WORKER_STATE", str(state_p))
    reloj = [0.0]
    llamadas = []

    def backend(op, req):
        llamadas.append(op)
        return {"ok": True, "vectors": [[1.0]]}

    hilo = threading.Thread(target=mem._serve_semantic_worker,
                            kwargs={"idle_s": 10.0, "clock": lambda: reloj[0], "backend": backend, "poll": 0.02})
    hilo.start()
    try:
        for _ in range(500):
            st = mem._worker_read_state()
            if st:
                break
            time.sleep(0.01)
        assert st and st["idle_s"] == 10.0
        reloj[0] = 9.0
        assert mem._worker_send(st, {"op": "ping"}, timeout=2.0)["idle_s"] == 10.0
        assert mem._worker_send(st, {"op": "embed", "model": "m", "rel": "r"}, timeout=2.0)["ok"]
        reloj[0] = 18.5  # 9,5 s desde la inferencia: sigue vivo aunque hubo un ping a los 9 s
        assert mem._worker_send(st, {"op": "ping"}, timeout=2.0)["ok"]
        reloj[0] = 19.5  # 10,5 s desde la ultima inferencia: se cierra aunque acaba de recibir un ping
        hilo.join(5.0)
        assert not hilo.is_alive() and not state_p.exists() and llamadas == ["embed"]
    finally:
        reloj[0] = 1e9
        hilo.join(5.0)


def test_reconecta_una_vez_tras_ttl_y_en_perfil_mcp_nunca_carga_onnx(monkeypatch) -> None:
    import pytest

    np = pytest.importorskip("numpy")
    mem = _cargar_mem()
    viejo, nuevo = {"port": 1, "token": "a"}, {"port": 2, "token": "b"}
    enviados = []

    def send(st, payload, timeout=30.0):
        enviados.append(st["port"])
        return {"ok": True, "vectors": [[0.6, 0.8]]} if st is nuevo else None

    def prohibido(*a, **k):
        raise AssertionError("el cliente MCP no puede cargar ONNX")

    monkeypatch.setattr(mem, "_worker_send", send)
    monkeypatch.setattr(mem, "_ensure_worker", lambda timeout_start=3.0: nuevo)
    monkeypatch.setattr(mem, "_load_onnx", prohibido)
    monkeypatch.setenv("MEM_NO_LOCAL_ONNX", "1")
    ctx = {"remote": True, "worker": viejo, "np": np, "name": "m", "rel": "r", "pooling": "mean"}
    assert mem.embed_texts(ctx, ["hola"]).tolist() == [[np.float32(0.6), np.float32(0.8)]]
    assert enviados == [1, 2] and ctx["worker"] is nuevo  # la direccion caducada se olvido
    monkeypatch.setattr(mem, "_ensure_worker", lambda timeout_start=3.0: None)
    ctx["worker"] = viejo
    with pytest.raises(mem.SemanticUnavailable):
        mem.rerank_pairs(ctx, [("a", "b")])
    # Sin trabajador, get_semantic_ctx no carga en proceso ni cachea el fallo.
    monkeypatch.delenv("MEM_NO_SEMANTIC", raising=False)
    monkeypatch.setattr(mem, "_pick", lambda *a: mem.SEM_MODELS[0])
    assert mem.get_semantic_ctx({}) is None and mem.get_reranker_ctx({}) is None
    assert not mem._SEM_CACHE


def test_impostor_en_el_puerto_no_recibe_ni_el_token_ni_la_consulta() -> None:
    import socket
    import threading

    mem = _cargar_mem()
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    recibido = bytearray()

    def impostor():
        conn, _ = srv.accept()
        with conn:
            conn.settimeout(2.0)
            try:
                while True:
                    trozo = conn.recv(65536)
                    if not trozo:
                        break
                    recibido.extend(trozo)
                    conn.sendall(b'{"nonce": "' + b"0" * 32 + b'", "proof": "inventada", "ok": true}\n')
            except OSError:
                pass

    hilo = threading.Thread(target=impostor)
    hilo.start()
    st = {"port": srv.getsockname()[1], "token": "token-secreto-del-trabajador"}
    assert mem._worker_send(st, {"op": "embed", "texts": ["consulta privada"]}, timeout=2.0) is None
    hilo.join(5.0)
    srv.close()
    assert b"hello" in recibido
    assert b"token-secreto" not in recibido and b"consulta privada" not in recibido


def test_trabajador_rechaza_firma_falsa_y_acepta_clientes_antiguos(tmp_path: Path, monkeypatch) -> None:
    import json
    import socket
    import threading

    mem = _cargar_mem()
    monkeypatch.setenv("MEM_WORKER_STATE", str(tmp_path / "w.json"))
    hilo = threading.Thread(target=mem._serve_semantic_worker,
                            kwargs={"idle_s": 30.0, "backend": lambda op, req: {"ok": True}, "poll": 0.02})
    hilo.start()
    try:
        for _ in range(500):
            st = mem._worker_read_state()
            if st:
                break
            time.sleep(0.01)
        assert st

        def charla(*lineas):
            with socket.create_connection(("127.0.0.1", st["port"]), timeout=2.0) as s:
                fh = s.makefile("rb")
                out = []
                for linea in lineas:
                    s.sendall((json.dumps(linea) + "\n").encode("utf-8"))
                    out.append(json.loads(fh.readline()))
                return out

        hola, resp = charla({"hello": "a" * 32}, {"op": "ping", "auth": "f" * 64})
        assert hola["proof"] == mem._worker_firma(st["token"], "s", "a" * 32, hola["nonce"])
        assert resp == {"ok": False, "error": "unauthorized"}
        assert charla({"op": "ping", "token": st["token"]})[0]["ok"] is True
        assert mem._worker_send(st, {"op": "ping"}, timeout=2.0)["ok"] is True
    finally:
        mem._stop_semantic_worker()
        hilo.join(5.0)
    assert not hilo.is_alive()


def test_cliente_cli_con_worker_activo_no_carga_onnx_local_y_permite_opt_in(monkeypatch) -> None:
    import pytest

    np = pytest.importorskip("numpy")
    mem = _cargar_mem()
    monkeypatch.delenv("MEM_NO_WORKER", raising=False)
    monkeypatch.delenv("MEM_IS_WORKER", raising=False)
    monkeypatch.delenv("MEM_NO_SEMANTIC", raising=False)
    monkeypatch.delenv("MEM_NO_LOCAL_ONNX", raising=False)
    monkeypatch.delenv("MEM_ALLOW_LOCAL_ONNX", raising=False)
    monkeypatch.setattr(mem, "_ensure_worker", lambda timeout_start=3.0: None)
    monkeypatch.setattr(mem, "_pick", lambda *a: mem.SEM_MODELS[0])

    llamadas_local = []

    def prohibido(*a, **k):
        llamadas_local.append(a)
        return None

    monkeypatch.setattr(mem, "_load_onnx", prohibido)

    # Por defecto en CLI con worker activo: nunca carga ONNX en proceso (evita N modelos x N consultas).
    assert mem._no_local_onnx() is True
    assert mem.get_semantic_ctx({}) is None and not llamadas_local
    ctx = {"remote": True, "worker": None, "np": np, "name": "m", "rel": "r", "pooling": "mean"}
    with pytest.raises(mem.SemanticUnavailable):
        mem.embed_texts(ctx, ["hola"])
    assert not llamadas_local

    # Opt-in explicito: MEM_ALLOW_LOCAL_ONNX=1 vuelve a permitir carga local.
    monkeypatch.setenv("MEM_ALLOW_LOCAL_ONNX", "1")
    assert mem._no_local_onnx() is False


def test_timeout_en_worker_vivo_no_reintenta_ni_duplica_carga(tmp_path: Path, monkeypatch) -> None:
    import pytest
    import threading

    np = pytest.importorskip("numpy")
    mem = _cargar_mem()
    monkeypatch.delenv("MEM_NO_WORKER", raising=False)
    monkeypatch.delenv("MEM_NO_SEMANTIC", raising=False)
    monkeypatch.setenv("MEM_WORKER_STATE", str(tmp_path / "w_to.json"))

    ev = threading.Event()
    llamadas = []

    def backend_lento(op, req):
        llamadas.append(op)
        ev.wait(2.0)
        return {"ok": True, "vectors": [[1.0]]}

    hilo = threading.Thread(target=mem._serve_semantic_worker,
                            kwargs={"idle_s": 30.0, "backend": backend_lento, "poll": 0.02})
    hilo.start()
    try:
        for _ in range(500):
            st = mem._worker_read_state()
            if st:
                break
            time.sleep(0.01)
        assert st
        resp = mem._worker_send(st, {"op": "embed", "model": "m", "rel": "r", "texts": ["q"]}, timeout=0.15)
        assert resp == {"ok": False, "error": "timeout"}

        # _remote_call no debe reintentar tras un timeout en un worker vivo.
        envios = []

        def send_to(s, payload, timeout=30.0):
            envios.append(payload["op"])
            return {"ok": False, "error": "timeout"}

        with monkeypatch.context() as mp:
            mp.setattr(mem, "_worker_send", send_to)
            ctx = {"remote": True, "worker": st, "np": np, "name": "m", "rel": "r", "pooling": "mean"}
            with pytest.raises(mem.SemanticUnavailable):
                mem.embed_texts(ctx, ["q"])
            assert envios == ["embed"]
    finally:
        ev.set()
        mem._stop_semantic_worker()
        hilo.join(5.0)
    assert not hilo.is_alive()
