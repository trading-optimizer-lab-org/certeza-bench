"""Trabajador semantico unico por usuario: compartido entre proyectos, sin carreras y aislable.

Usa trabajadores reales por sockets (sin ONNX: solo ping) y nunca toca ~/.certeza real: conftest cambia HOME y
cada prueba fija MEM_WORKER_DIR o MEM_WORKER_LOCAL en tmp_path."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
MEM_PY = RAIZ / "plantilla" / "mem.py"
CODIGO = ("import importlib.util,json,sys;"
          "s=importlib.util.spec_from_file_location('m',sys.argv[1]);m=importlib.util.module_from_spec(s);"
          "s.loader.exec_module(m);st=m._ensure_worker(timeout_start=15);"
          "print(json.dumps(st and {'pid':st['pid'],'port':st['port'],'estado':str(m._worker_state_path())}))")


def _proyecto(base: Path, nombre: str) -> Path:
    """Proyecto con su propio motor en memoria/, como tras `certeza.py propagar`."""
    (base / nombre / "memoria").mkdir(parents=True)
    shutil.copy(MEM_PY, base / nombre / "memoria" / "_mem_motor.py")
    return base / nombre


def _env(**extra) -> dict:
    env = dict(os.environ)
    for v in ("MEM_NO_WORKER", "MEM_NO_SEMANTIC", "MEM_IS_WORKER", "MEM_WORKER_STATE", "MEM_WORKER_DIR",
              "MEM_WORKER_LOCAL", "MEM_EMBEDDER", "MEM_RERANKER"):
        env.pop(v, None)
    env["MEM_WORKER_IDLE_S"] = "30"
    env.update(extra)
    return env


def _lanzar(proyecto: Path, env: dict) -> subprocess.Popen:
    return subprocess.Popen([sys.executable, "-c", CODIGO, str(proyecto / "memoria" / "_mem_motor.py")],
                            env=env, stdout=subprocess.PIPE, text=True)


def _resultado(p: subprocess.Popen) -> dict | None:
    return json.loads(p.communicate(timeout=90)[0].strip() or "null")


def _parar(proyecto: Path, env: dict) -> None:
    subprocess.run([sys.executable, str(proyecto / "memoria" / "_mem_motor.py"), "_semantic-worker", "--stop"],
                   env=env, timeout=30, stdout=subprocess.DEVNULL)


def test_dos_proyectos_comparten_el_mismo_trabajador(tmp_path):
    a, b = _proyecto(tmp_path, "proj_a"), _proyecto(tmp_path, "proj_b")
    wdir = tmp_path / "worker"
    env = _env(MEM_WORKER_DIR=str(wdir))
    try:
        ra = _resultado(_lanzar(a, env))
        rb = _resultado(_lanzar(b, env))
        assert ra and rb
        assert (ra["pid"], ra["port"]) == (rb["pid"], rb["port"])
        estado = Path(ra["estado"])
        assert estado.parent == wdir and estado.name.startswith("semantic-worker-p2-") and estado.is_file()
        assert not (a / "memoria" / ".mem" / "worker").exists() and not (b / "memoria" / ".mem" / "worker").exists()
        assert len(list(wdir.glob("semantic-worker-*.json"))) == 1
    finally:
        _parar(a, env)


def test_arranque_simultaneo_desde_dos_proyectos_crea_un_solo_trabajador(tmp_path):
    a, b = _proyecto(tmp_path, "proj_a"), _proyecto(tmp_path, "proj_b")
    env = _env(MEM_WORKER_DIR=str(tmp_path / "worker"))
    try:
        procs = [_lanzar(p, env) for p in (a, b, a, b)]
        res = [_resultado(p) for p in procs]
        assert None not in res
        assert len({(r["pid"], r["port"]) for r in res}) == 1, res
    finally:
        _parar(a, env)
    # Sin huerfanos: tras pararlo no queda estado ni proceso que responda.
    assert not list((tmp_path / "worker").glob("semantic-worker-*.json"))


def test_mem_worker_local_aisla_cada_proyecto_en_su_memoria(tmp_path):
    a, b = _proyecto(tmp_path, "proj_a"), _proyecto(tmp_path, "proj_b")
    env = _env(MEM_WORKER_LOCAL="1", MEM_WORKER_DIR=str(tmp_path / "ignorada"))
    try:
        ra = _resultado(_lanzar(a, env))
        rb = _resultado(_lanzar(b, env))
        assert ra and rb and ra["pid"] != rb["pid"]
        assert Path(ra["estado"]).parent == a / "memoria" / ".mem" / "worker"
        assert Path(rb["estado"]).parent == b / "memoria" / ".mem" / "worker"
        assert not (tmp_path / "ignorada").exists()
    finally:
        _parar(a, env)
        _parar(b, env)


def test_huella_separa_variantes_y_protocolos(motor, tmp_path, monkeypatch):
    monkeypatch.setenv("MEM_WORKER_DIR", str(tmp_path))
    normal = motor._worker_state_path()
    assert normal.parent == tmp_path and f"-p{motor.WORKER_PROTOCOLO}-" in normal.name
    monkeypatch.setenv("MEM_RERANKER", "otra-variante-fp16")
    variante = motor._worker_state_path()
    assert variante != normal and variante.parent == tmp_path
    assert motor._worker_lock_path("alive") != normal.with_name(f"{normal.stem}-alive.lock")
    monkeypatch.delenv("MEM_RERANKER")
    # Un estado vivo de otro protocolo no se usa: el cliente no le manda nada.
    datos = {"host": "127.0.0.1", "port": 9, "token": "t", "pid": os.getpid(), "protocolo": 1,
             "models_dir": str(motor.MODELS_DIR.resolve(strict=False))}
    normal.write_text(json.dumps(datos), encoding="utf-8")
    assert motor._worker_read_state() is None
    normal.write_text(json.dumps({**datos, "protocolo": motor.WORKER_PROTOCOLO}), encoding="utf-8")
    assert motor._worker_read_state()["port"] == 9


def test_por_defecto_va_a_certeza_worker_del_usuario(motor, monkeypatch):
    for v in ("MEM_WORKER_STATE", "MEM_WORKER_DIR", "MEM_WORKER_LOCAL"):
        monkeypatch.delenv(v, raising=False)
    assert motor._worker_state_path().parent == Path.home() / ".certeza" / "worker"


def test_stop_para_tambien_el_trabajador_anterior_por_usuario(motor, monkeypatch):
    """Rollback limpio: el trabajador que lanzan proyectos sin propagar (~/.certeza/semantic-worker.json)
    no rompe nada y `_semantic-worker --stop` lo cierra igual."""
    antiguo = Path.home() / ".certeza" / "semantic-worker.json"
    monkeypatch.setenv("MEM_WORKER_STATE", str(antiguo))
    hilo = threading.Thread(target=motor._serve_semantic_worker,
                            kwargs={"idle_s": 30.0, "backend": lambda op, req: {"ok": True}, "poll": 0.02})
    hilo.start()
    try:
        for _ in range(500):
            if motor._worker_read_state():
                break
            time.sleep(0.01)
        assert antiguo.is_file()
        monkeypatch.delenv("MEM_WORKER_STATE")
        assert motor._worker_read_state() is None  # el cliente nuevo no lo usa
        assert motor._stop_semantic_worker() is True
        hilo.join(5.0)
        assert not hilo.is_alive() and not antiguo.exists()
    finally:
        monkeypatch.setenv("MEM_WORKER_STATE", str(antiguo))
        motor._stop_semantic_worker()
        hilo.join(5.0)
