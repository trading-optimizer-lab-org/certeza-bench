"""Concurrencia en _ensure_vectors: candado por base (hilos y procesos) para no duplicar embeddings ONNX."""
from __future__ import annotations

import hashlib
import sqlite3
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]


def _base_con_notas(motor, db_path: Path, root: Path, n: int = 6) -> None:
    conn = sqlite3.connect(str(db_path), isolation_level=None)
    motor.ensure_schema(conn)
    archivos = []
    for i in range(n):
        data = (
            f"---\nname: nota-{i}\nconfirmada: 2026-12-19\nfuente: prueba\n---\n"
            f"Contenido alfa {i} con texto suficiente para activar los vectores semanticos.\n"
        ).encode("utf-8")
        archivos.append((f"memoria/notas/nota-{i}.md", "nota", data, hashlib.sha256(data).hexdigest(), 1, len(data)))
    motor.index_verified(conn, root, archivos, [], {})
    assert conn.execute("SELECT COUNT(*) FROM docs WHERE sem_ok = 1").fetchone()[0] == n
    conn.close()


def _sem_lento(motor, monkeypatch, llamadas: list[int], retardo: float = 0.05):
    np = pytest.importorskip("numpy")

    def emb(ctx, texts, batch_size=1):
        llamadas.append(len(texts))
        if retardo:
            time.sleep(retardo)
        return np.array([[1.0, 0.0, 0.0] for _ in texts], dtype=np.float32)

    monkeypatch.setattr(motor, "embed_texts", emb)
    return {
        "np": np, "name": "falso", "license": "MIT", "pooling": "mean",
        "q_prefix": "", "p_prefix": "", "cand_sim": 0.5, "confirm_sim": 0.6,
        "strong_sim": 0.9, "solo_sim": 0.8, "solo_margin": 0.2, "solo_z": 2.5,
        "key": "falso@1",
    }


def test_dos_hilos_sobre_la_misma_base_no_duplican_embeddings(motor, tmp_path: Path, monkeypatch):
    db_path = tmp_path / "index.sqlite"
    _base_con_notas(motor, db_path, tmp_path, n=6)
    llamadas: list[int] = []
    sem = _sem_lento(motor, monkeypatch, llamadas, retardo=0.15)
    barrera = threading.Barrier(2)
    resultados: list[int] = []
    errores: list[Exception] = []

    def correr():
        conn = sqlite3.connect(str(db_path), isolation_level=None)
        try:
            barrera.wait(timeout=5.0)
            resultados.append(motor._ensure_vectors(conn, sem))
        except Exception as exc:
            errores.append(exc)
        finally:
            conn.close()

    h1 = threading.Thread(target=correr)
    h2 = threading.Thread(target=correr)
    h1.start()
    h2.start()
    h1.join(10.0)
    h2.join(10.0)

    assert not errores
    assert sorted(resultados) == [0, 6], f"solo un hilo debe calcular los 6 docs: {resultados}"
    assert sum(llamadas) == 6, f"no se deben duplicar embeddings: {llamadas}"


def test_lock_entre_procesos_evita_duplicar_y_no_envenena_cache(motor, tmp_path: Path, monkeypatch):
    motor._VEC_CACHE.clear()
    db_path = tmp_path / "index.sqlite"
    lock_path = db_path.with_name("vectores.lock")
    _base_con_notas(motor, db_path, tmp_path, n=3)
    llamadas: list[int] = []
    sem = _sem_lento(motor, monkeypatch, llamadas, retardo=0.0)
    monkeypatch.setenv("MEM_VEC_LOCK_TIMEOUT", "0.2")

    # Otro proceso real mantiene el candado de vectores mientras indexa.
    script = (
        f"import importlib.util, pathlib, sys; "
        f"spec = importlib.util.spec_from_file_location('m', r'{RAIZ / 'plantilla' / 'mem.py'}'); "
        f"m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); "
        f"l = m.FileLock(pathlib.Path(r'{lock_path}')); assert l.acquire(); "
        f"print('LOCKED', flush=True); sys.stdin.readline(); l.release()"
    )
    proc = subprocess.Popen(
        [sys.executable, "-c", script],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    conn = sqlite3.connect(str(db_path), isolation_level=None)
    try:
        assert proc.stdout.readline().strip() == "LOCKED"
        ctx = motor.Ctx(tmp_path, conn=conn, cfg={}, db_key="conc")
        cands, mat = motor._vector_matrix(ctx, sem, False)
        assert cands == [] and mat is None and llamadas == [], "si otro proceso tiene el lock, no duplica trabajo"
    finally:
        proc.communicate("\n", timeout=5)

    # Una vez liberado el candado, la siguiente consulta no queda atrapada en una cache vacia y calcula 1 vez.
    try:
        cands, mat = motor._vector_matrix(ctx, sem, False)
        assert len(cands) == 3 and mat is not None and sum(llamadas) == 3
    finally:
        conn.close()
        motor._VEC_CACHE.clear()


def test_segundo_proceso_que_espera_el_lock_encuentra_cero_pendientes(motor, tmp_path: Path, monkeypatch):
    db_path = tmp_path / "index.sqlite"
    lock_path = db_path.with_name("vectores.lock")
    _base_con_notas(motor, db_path, tmp_path, n=4)
    llamadas: list[int] = []
    sem = _sem_lento(motor, monkeypatch, llamadas, retardo=0.0)
    key = motor._vec_key(sem)
    monkeypatch.setenv("MEM_VEC_LOCK_TIMEOUT", "5.0")

    # El subproceso toma vectores.lock, inserta los 4 vectores tras una pausa y suelta el lock.
    script = (
        f"import importlib.util, pathlib, sqlite3, struct, time; "
        f"spec = importlib.util.spec_from_file_location('m', r'{RAIZ / 'plantilla' / 'mem.py'}'); "
        f"m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); "
        f"l = m.FileLock(pathlib.Path(r'{lock_path}')); assert l.acquire(); "
        f"print('LOCKED', flush=True); time.sleep(0.25); "
        f"c = sqlite3.connect(r'{db_path}', isolation_level=None); "
        f"vec = struct.pack('<3e', 1.0, 0.0, 0.0); "
        f"rows = c.execute('SELECT id, sem_hash FROM docs WHERE sem_ok = 1').fetchall(); "
        f"c.execute('BEGIN IMMEDIATE'); "
        f"c.executemany('INSERT INTO docs_vec (id, ord, text_hash, vec) VALUES (?,0,?,?)', "
        f"[(rid, f'{key}:' + sh, vec) for rid, sh in rows]); "
        f"c.execute('COMMIT'); c.close(); l.release()"
    )
    proc = subprocess.Popen(
        [sys.executable, "-c", script],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    conn = sqlite3.connect(str(db_path), isolation_level=None)
    try:
        assert proc.stdout.readline().strip() == "LOCKED"
        n = motor._ensure_vectors(conn, sem)
        assert n == 0 and llamadas == [], "el segundo proceso espera al primero y no recalcula nada"
        assert motor._vectores_pendientes(conn, key) == 0
    finally:
        proc.wait(timeout=10)
        conn.close()
