"""Pruebas unitarias que blindan las optimizaciones de arranque CLI, tokenizador compacto,
cache de embeddings del worker, keep-alive y producto escalar ligero sin numpy."""
from __future__ import annotations

import array
import json
import math
import struct
import subprocess
import sys
import threading
import time
import unicodedata
from pathlib import Path

import pytest

from conftest import RAIZ, crear_proyecto, nota


def test_fold_y_strip_accents_equivalentes_a_nfd(motor):
    def nfd_strip(s: str) -> str:
        return "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn")

    muestras = [
        "", "hello world 123", "ÁÉÍÓÚÜÑáéíóúüñÇçÀÈÌÒÙâêîôû",
        "Café\u0301 — «guión»… €1.200", "Český język żółć Ūber",
        "日本語 123 español",
    ]
    for s in muestras:
        assert motor.strip_accents(s) == nfd_strip(s), repr(s)
        assert motor.fold(s) == nfd_strip(s.lower()), repr(s)


def test_days_since_date_puro_sin_strptime(motor):
    assert motor.days_since_date("") == 0
    assert motor.days_since_date("sin fecha") == 0
    assert motor.days_since_date("2026-02-30") == 0  # fecha invalida
    hoy = time.strftime("%Y-%m-%d")
    assert motor.days_since_date(hoy) == 0
    assert motor.days_since_date("2099-01-01") == 0
    d_pasado = motor.days_since_date("2020-01-01")
    assert d_pasado > 2000


def test_lre_compila_bajo_demanda_y_respeta_api(motor):
    rx = motor._lre(r"\bhola\s+(\d+)\b", motor.re.I)
    assert rx._rx is None
    assert rx.pattern == r"\bhola\s+(\d+)\b"
    m = rx.search("HOLA 42!")
    assert rx._rx is not None
    assert m and m.group(1) == "42"
    assert rx.findall("hola 1 y hola 2") == ["1", "2"]
    assert rx.sub("X", "hola 9") == "X"


def test_git_head_y_stale_cache_invalida_al_hacer_commit(tmp_path, motor):
    repo = crear_proyecto(tmp_path, "repo_git")
    archivo = repo / "app.py"
    archivo.write_text("x = 1\n", encoding="utf-8")
    env = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
    for cmd in (
        ["git", "-C", str(repo), "init", "-q"],
        ["git", "-C", str(repo), "add", "app.py"],
        ["git", "-C", str(repo), "commit", "-q", "-m", "c1"],
    ):
        subprocess.run(cmd, check=True, env={**__import__("os").environ, **env})
    sha1 = motor._git_head_sha(repo)
    assert len(sha1) == 40
    # Mismo commit que HEAD: no obsoleto sin lanzar subproceso git
    cache: dict = {}
    assert motor.is_stale_in_git(repo, sha1[:10], ["app.py"], cache) is False
    # Nuevo commit tocando app.py -> HEAD cambia -> detecta obsoleto inmediatamente
    archivo.write_text("x = 2\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "commit", "-q", "-am", "c2"], check=True,
                   env={**__import__("os").environ, **env})
    sha2 = motor._git_head_sha(repo)
    assert sha2 != sha1
    assert motor.is_stale_in_git(repo, sha1, ["app.py"], {}) is True
    # Segunda consulta con mismo HEAD sale de git-stale.json sin fallar
    assert motor.is_stale_in_git(repo, sha1, ["app.py"], {}) is True


def test_fast_vec_mat_y_py_vecs_exactos(motor):
    v1 = [0.5, -0.25, 0.75, 0.125]
    v2 = [-0.5, 0.5, 0.25, 0.5]
    qv = [1.0, 0.5, -0.5, 2.0]
    b1 = struct.pack("<4e", *v1)
    b2 = struct.pack("<4e", *v2)
    mat = motor._FastVecMat([b1, b2])
    scores = mat @ qv
    esp = [math.sumprod(v1, qv), math.sumprod(v2, qv)]
    assert len(scores) == 2
    assert all(abs(a - b) < 1e-3 for a, b in zip(scores, esp))
    assert scores.argmax() == (0 if esp[0] >= esp[1] else 1)

    pv = motor._PyVecs([v1, v2])
    assert pv.shape == (2, 4)
    sc2 = pv @ qv
    assert all(abs(a - b) < 1e-6 for a, b in zip(sc2, esp))


def test_compact_unigram_tokenizer_viterbi_y_truncado(motor):
    vocab = {"<s>": 0, "<pad>": 1, "</s>": 2, "<unk>": 3, "\u2581hola": 4, "\u2581ho": 5, "la": 6, "\u2581mundo": 7}
    scores = array.array("f", [0.0, 0.0, 0.0, 0.0, -2.0, -4.0, -4.0, -3.0])
    tok = motor._CompactUnigramTokenizer(vocab, scores, max_piece_len=6, max_length=6)
    e1 = tok.encode("hola mundo")
    assert e1.ids == [0, 4, 7, 2]
    assert e1.attention_mask == [1, 1, 1, 1]
    e2 = tok.encode("hola", "mundo")
    assert e2.ids == [0, 4, 2, 2, 7, 2]
    # Truncado LongestFirst
    e3 = tok.encode("hola mundo hola", "mundo")
    assert len(e3.ids) == 6
    assert e3.ids[0] == 0 and e3.ids[-1] == 2


def test_worker_embed_cache_y_keepalive(tmp_path, motor, monkeypatch):
    state_p = tmp_path / "w.json"
    monkeypatch.setenv("MEM_WORKER_STATE", str(state_p))
    monkeypatch.delenv("MEM_NO_WORKER", raising=False)
    monkeypatch.delenv("MEM_IS_WORKER", raising=False)
    monkeypatch.delenv("MEM_NO_SEMANTIC", raising=False)
    calls = {"embed": 0, "rerank": 0}

    def fake_backend(op, req):
        calls[op] += 1
        if op == "embed":
            return {"ok": True, "vectors": [[float(len(t)), 1.0] for t in req["texts"]]}
        return {"ok": True, "scores": [0.5 for _ in req["pairs"]]}

    # Para probar cache real de embed usamos el camino sin backend parcheado pero con _load_onnx falso
    monkeypatch.setattr(motor, "_load_onnx", lambda *a, **k: {"fake": True, "pooling": "mean"})

    def fake_embed(m, texts, batch_size=1):
        calls["embed"] += len(texts)

        class _Arr:
            def tolist(self):
                return [[float(len(t)), 1.0] for t in texts]

        return _Arr()

    monkeypatch.setattr(motor, "embed_texts", fake_embed)
    monkeypatch.setattr(motor, "rerank_pairs", lambda m, pairs: (calls.__setitem__("rerank", calls["rerank"] + len(pairs)) or [0.5] * len(pairs)))

    t = threading.Thread(target=motor._serve_semantic_worker, kwargs={"idle_s": 5.0, "poll": 0.05}, daemon=True)
    t.start()
    try:
        for _ in range(60):
            st = motor._worker_read_state()
            if st:
                break
            time.sleep(0.05)
        assert st is not None
        p = {"op": "embed", "model": "m", "rel": "r", "pooling": "mean", "texts": ["hola", "mundo"], "batch_size": 1}
        r1 = motor._worker_send(st, p)
        r2 = motor._worker_send(st, p)
        assert r1 == r2 and r1["ok"] is True
        assert calls["embed"] == 2, f"La segunda llamada debia salir de cache LRU: {calls}"
        # Keep-alive reutiliza el socket para rerank en la misma sesion
        r3 = motor._worker_send(st, {"op": "rerank", "model": "m", "rel": "r", "pairs": [["a", "b"]]})
        assert r3 and r3["ok"] is True
    finally:
        motor._stop_semantic_worker()
        t.join(timeout=3.0)


def test_fast_parse_cli_equivalencia_y_fallback(motor):
    f1 = motor._fast_parse_cli(["ask", "hola", "--json", "--limit", "5", "--alt", "otra"])
    assert f1 is not None and f1.cmd == "ask" and f1.query == "hola" and f1.json is True and f1.limit == 5 and f1.alt == ["otra"]
    # Opciones de extension o --help caen a argparse completo
    assert motor._fast_parse_cli(["ask", "hola", "--recibo"]) is None
    assert motor._fast_parse_cli(["ask", "hola", "--a-fecha", "2026-01-01"]) is None
    assert motor._fast_parse_cli(["ask", "--help"]) is None
    assert motor._fast_parse_cli(["estado", "--json"]) is None


def test_opt_onnx_path_y_desactivacion_entorno(tmp_path, motor, monkeypatch):
    mod_p = tmp_path / "m" / "onnx" / "model_int8.onnx"
    mod_p.parent.mkdir(parents=True)
    mod_p.write_bytes(b"fake")
    monkeypatch.setattr(motor, "MODELS_DIR", tmp_path)
    p = motor._opt_onnx_path(mod_p, "1.20.0")
    assert p is not None and ".opt-cache" in str(p) and p.name.endswith(".onnx")
    monkeypatch.setenv("MEM_NO_OPT_CACHE", "1")
    assert motor._opt_onnx_path(mod_p, "1.20.0") is None


def test_worker_ttl_escalonado_descarga_reranker_antes_que_embedder(tmp_path, motor, monkeypatch):
    state_p = tmp_path / "w_ttl.json"
    monkeypatch.setenv("MEM_WORKER_STATE", str(state_p))
    monkeypatch.setenv("MEM_WORKER_RERANK_IDLE_S", "0.25")
    monkeypatch.setenv("MEM_WORKER_TRIM_S", "0")
    monkeypatch.delenv("MEM_NO_WORKER", raising=False)
    monkeypatch.delenv("MEM_IS_WORKER", raising=False)
    monkeypatch.delenv("MEM_NO_SEMANTIC", raising=False)

    loads = {"emb": 0, "rer": 0}

    def fake_load(folder, rel, par=False):
        if par:
            loads["rer"] += 1
        else:
            loads["emb"] += 1
        p = tmp_path / f"{'rer' if par else 'emb'}.onnx"
        motor._ONNX_PROCESO[str(p.resolve())] = {"path": p, "par": 4 if par else 1}
        return {"path": p, "pooling": "mean", "par": 4 if par else 1}

    monkeypatch.setattr(motor, "_load_onnx", fake_load)

    class _Arr:
        def __init__(self, n):
            self.n = n
        def tolist(self):
            return [[1.0, 0.0] for _ in range(self.n)]

    monkeypatch.setattr(motor, "embed_texts", lambda m, texts, batch_size=1: _Arr(len(texts)))
    monkeypatch.setattr(motor, "rerank_pairs", lambda m, pairs: [0.5 for _ in pairs])

    t = threading.Thread(target=motor._serve_semantic_worker, kwargs={"idle_s": 5.0, "poll": 0.05}, daemon=True)
    t.start()
    try:
        st = None
        for _ in range(60):
            st = motor._worker_read_state()
            if st:
                break
            time.sleep(0.05)
        assert st is not None
        assert motor._worker_send(st, {"op": "embed", "model": "e", "rel": "e.onnx", "pooling": "mean", "texts": ["q1"]})["ok"]
        assert motor._worker_send(st, {"op": "rerank", "model": "r", "rel": "r.onnx", "pairs": [["q1", "d1"]]})["ok"]
        assert loads == {"emb": 1, "rer": 1}
        # Esperar > 0.25 s para que descargue solo el reranker y conserve el embedder
        time.sleep(0.45)
        assert motor._worker_send(st, {"op": "embed", "model": "e", "rel": "e.onnx", "pooling": "mean", "texts": ["q2"]})["ok"]
        assert loads["emb"] == 1, "El embedder debia seguir cargado"
        assert motor._worker_send(st, {"op": "rerank", "model": "r", "rel": "r.onnx", "pairs": [["q2", "d2"]]})["ok"]
        assert loads["rer"] == 2, "El reranker debia haberse descargado por TTL escalonado y recargado bajo demanda"
    finally:
        motor._stop_semantic_worker()
        t.join(timeout=3.0)


def test_externalize_onnx_protobuf_puro(tmp_path, motor):
    """_externalize_onnx saca pesos >= min_bytes a .data alineado a 4 KB y conserva intactos los pequenos."""
    big_raw = bytes((i * 37) & 0xFF for i in range(5000))
    small_raw = b"\x01\x02\x03\x04"
    t_big = (motor._pb_varint((1 << 3) | 0) + motor._pb_varint(5000)
             + motor._pb_varint((2 << 3) | 0) + motor._pb_varint(2)
             + motor._pb_ld(8, b"word_emb") + motor._pb_ld(9, big_raw))
    t_small = (motor._pb_varint((1 << 3) | 0) + motor._pb_varint(4)
               + motor._pb_varint((2 << 3) | 0) + motor._pb_varint(2)
               + motor._pb_ld(8, b"bias") + motor._pb_ld(9, small_raw))
    graph = motor._pb_ld(5, t_big) + motor._pb_ld(5, t_small)
    model = motor._pb_varint((1 << 3) | 0) + motor._pb_varint(8) + motor._pb_ld(7, graph)

    src = tmp_path / "m.onnx"
    dst = tmp_path / "m.ext.onnx"
    src.write_bytes(model)
    assert motor._externalize_onnx(src, dst, min_bytes=1024) is True
    data_p = tmp_path / "m.ext.onnx.data"
    assert dst.is_file() and data_p.is_file()
    assert data_p.read_bytes() == big_raw
    # El modelo resultante es mucho menor que el original y conserva bias inline
    assert dst.stat().st_size < 500
    assert small_raw in dst.read_bytes()
    assert b"m.ext.onnx.data" in dst.read_bytes()


def test_ask_solo_lectura_en_proceso_y_connect_ro(tmp_path, motor):
    """ask_solo_lectura_en_proceso consulta en modo ro/immutable sin escribir ni activar semantica."""
    proj = tmp_path / "proy"
    (proj / "memoria" / "notas").mkdir(parents=True)
    (proj / "memoria" / "estado.md").write_text("# Estado\nActualizado 2026-12-19.\n", encoding="utf-8")
    (proj / "memoria" / "lecciones.md").write_text("# Lecciones\n", encoding="utf-8")
    (proj / "memoria" / "notas" / "clave.md").write_text(
        "---\nconfirmada: 2026-12-19\nfuente: prueba\n---\n# Clave\nEl codigo maestro es ORION-774.\n",
        encoding="utf-8",
    )
    motor.build_index(proj, force=True)
    db_p = motor.index_path(proj)
    mtime_antes = db_p.stat().st_mtime_ns
    out = motor.ask_solo_lectura_en_proceso(proj, "cual es el codigo maestro ORION-774")
    assert out["top"] is not None
    assert "ORION-774" in (out.get("pasaje") or out.get("texto") or "")
    assert out["meta"].get("semantica") in (None, "desactivada")
    assert db_p.stat().st_mtime_ns == mtime_antes


def test_fast_parse_cli_arranque_y_decide(motor):
    """_fast_parse_cli cubre arranque, session-start, decide y supersede sin importar argparse."""
    a = motor._fast_parse_cli(["arranque", "--solo-avisos", "--json"])
    assert a is not None and a.cmd == "arranque" and a.solo_avisos is True and a.json is True
    s = motor._fast_parse_cli(["session-start"])
    assert s is not None and s.cmd == "session-start"
    d = motor._fast_parse_cli(["decide", "--title", "T", "--decision", "D", "--paths", "a.py", "b.py"])
    assert d is not None and d.cmd == "decide" and d.title == "T" and d.decision == "D" and d.paths == ["a.py", "b.py"]
    assert motor._fast_parse_cli(["decide", "--title", "T"]) is None  # falta --decision -> cae a argparse


def test_vectores_q8_pack_unpack_y_retrocompat_f16(motor):
    """Q8 ocupa 774 B (vs 1.536 B f16), mantiene coseno > 0.999 y convive con blobs float16 legados."""
    import math
    import struct

    dim = 768
    raw = [math.sin(i * 0.13) for i in range(dim)]
    norm = math.sqrt(sum(x * x for x in raw))
    vec = [x / norm for x in raw]
    q8 = motor._pack_vec_bytes(vec, None)
    f16 = struct.pack(f"<{dim}e", *vec)
    assert len(q8) == dim + 6 and q8.startswith(b"Q8")
    assert len(f16) == dim * 2
    mat = motor._FastVecMat([q8, f16])
    scores = mat @ vec
    assert scores[0] > 0.9985 and scores[1] > 0.999


def test_externalize_onnx_zero_copy_sin_duplicar_data(tmp_path, motor):
    """Con orig_onnx y orig_loc, los tensores identicos apuntan al original sin crear archivo .data."""
    big_raw = bytes((i * 41) & 0xFF for i in range(5000))
    t_big = (motor._pb_varint((1 << 3) | 0) + motor._pb_varint(5000)
             + motor._pb_varint((2 << 3) | 0) + motor._pb_varint(2)
             + motor._pb_ld(8, b"word_emb") + motor._pb_ld(9, big_raw))
    model = motor._pb_varint((1 << 3) | 0) + motor._pb_varint(8) + motor._pb_ld(7, motor._pb_ld(5, t_big))
    orig = tmp_path / "m" / "onnx" / "model_int8.onnx"
    orig.parent.mkdir(parents=True)
    orig.write_bytes(model)
    src = tmp_path / "opt_tmp.onnx"
    src.write_bytes(model)
    dst = tmp_path / ".opt-cache-m.zc.onnx"
    assert motor._externalize_onnx(src, dst, min_bytes=1024, orig_onnx=orig, orig_loc="m/onnx/model_int8.onnx") is True
    assert dst.is_file()
    assert not dst.with_name(dst.name + ".data").exists(), "0 tensores modificados -> no debe crear .data"
    assert b"m/onnx/model_int8.onnx" in dst.read_bytes()


def test_embed_texts_deduplica_textos_repetidos(motor):
    """embed_texts vectoriza cada texto unico una sola vez manteniendo el orden y la forma exacta."""
    import numpy as np

    llamadas = []

    class _FakeTok:
        def encode(self, s):
            class _E:
                ids = [1, 2, len(s)]
                attention_mask = [1, 1, 1]
            return _E()

    class _FakeSess:
        def run(self, _out, feed):
            llamadas.append(int(feed["input_ids"][0][-1]))
            v = float(feed["input_ids"][0][-1])
            return [np.array([[[v, 1.0, 0.0]]], dtype=np.float32)]

    ctx = {"np": np, "tok": _FakeTok(), "sess": _FakeSess(), "has_tti": False, "pooling": "sent", "par": 2}
    mat = motor.embed_texts(ctx, ["alfa", "betaa", "alfa", "alfa", "betaa"])
    assert mat.shape == (5, 3)
    assert len(llamadas) == 2, f"Debia inferir solo 2 textos unicos, hizo {len(llamadas)}"
    assert np.allclose(mat[0], mat[2]) and np.allclose(mat[0], mat[3]) and np.allclose(mat[1], mat[4])


def test_worker_embed_q8_y_embed_search(tmp_path, motor, monkeypatch):
    """El worker soporta fmt='q8' (vecs_b64) y embed_search con cache LRU en int8 sin numpy en cliente."""
    import base64
    import numpy as np

    state_p = tmp_path / "w_es.json"
    monkeypatch.setenv("MEM_WORKER_STATE", str(state_p))
    monkeypatch.delenv("MEM_NO_WORKER", raising=False)
    monkeypatch.delenv("MEM_IS_WORKER", raising=False)
    monkeypatch.delenv("MEM_NO_SEMANTIC", raising=False)

    proj = tmp_path / "proy"
    (proj / "memoria" / "notas").mkdir(parents=True)
    (proj / "memoria" / "estado.md").write_text("# Estado\nActualizado 2026-12-19.\n", encoding="utf-8")
    (proj / "memoria" / "lecciones.md").write_text("# Lecciones\n", encoding="utf-8")
    (proj / "memoria" / "notas" / "n1.md").write_text(
        "---\nconfirmada: 2026-12-19\nfuente: test\n---\n# Red\nEl servicio escucha en el puerto 8443.\n",
        encoding="utf-8",
    )
    (proj / "memoria" / "notas" / "n2.md").write_text(
        "---\nconfirmada: 2026-12-19\nfuente: test\n---\n# Facturas\nLa cuota mensual es 120 euros.\n",
        encoding="utf-8",
    )
    motor.build_index(proj, force=True)

    def fake_load(*a, **k):
        return {"np": np, "pooling": "mean", "par": 1}

    def fake_embed(m, texts, batch_size=1):
        out = []
        for t in texts:
            v = np.zeros(16, dtype=np.float32)
            v[0 if "puerto" in t.lower() or "red" in t.lower() else 1] = 1.0
            out.append(v)
        return np.vstack(out)

    monkeypatch.setattr(motor, "_load_onnx", fake_load)
    monkeypatch.setattr(motor, "embed_texts", fake_embed)

    t = threading.Thread(target=motor._serve_semantic_worker, kwargs={"idle_s": 5.0, "poll": 0.05}, daemon=True)
    t.start()
    try:
        st = None
        for _ in range(60):
            st = motor._worker_read_state()
            if st:
                break
            time.sleep(0.05)
        assert st is not None
        # 1. Probar fmt='q8'
        r_q8 = motor._worker_send(st, {
            "op": "embed", "model": "m", "rel": "r", "pooling": "mean",
            "texts": ["puerto 8443", "cuota mensual"], "fmt": "q8",
        })
        assert r_q8 and r_q8["ok"] and r_q8["stride"] == 22
        raw = base64.b64decode(r_q8["vecs_b64"])
        assert len(raw) == 44 and raw[:2] == b"Q8" and raw[22:24] == b"Q8"

        # 2. Insertar esos vectores Q8 en index.sqlite y probar embed_search
        conn = motor.connect(motor.index_path(proj))
        try:
            docs = conn.execute("SELECT id, title, sem_hash FROM docs WHERE sem_ok = 1").fetchall()
            vk = "fakekey"
            for did, title, sh in docs:
                blob = raw[:22] if title == "n1" else raw[22:44]
                conn.execute("INSERT INTO docs_vec VALUES (?, 0, ?, ?)", (did, f"{vk}:{sh}", blob))
            dbid, gen = motor._db_ident(conn)
        finally:
            conn.close()
        r_es = motor._worker_send(st, {
            "op": "embed_search", "model": "m", "rel": "r", "pooling": "mean",
            "text": "cual es el puerto", "db_path": str(motor.index_path(proj)),
            "db_id": dbid, "gen": gen, "vec_key": vk, "include_overturned": False,
            "top_k": 5, "cand_sim": 0.1, "lex_ids": [],
        })
        assert r_es and r_es["ok"] and not r_es.get("empty")
        assert r_es["n"] >= 2 and len(r_es["top_ids"]) >= 1
        top_id = r_es["top_ids"][0]
        assert r_es["sim_by_id"][top_id] > 0.98
    finally:
        motor._stop_semantic_worker()
        t.join(timeout=3.0)


def test_autocache_pyc_plantilla_crea_reutiliza_y_recupera_corrupto(tmp_path):
    """El envoltorio _envolver_autocache_pyc crea .pyc en __pycache__, sobrevive a corrupcion y limpia viejos."""
    import importlib.util
    import ensamblar_mem

    src = "VALOR_PRUEBA = 42\ndef doble(x):\n    return x * 2\n"
    wrapped = ensamblar_mem._envolver_autocache_pyc(src)
    script = tmp_path / "mini_mem.py"
    script.write_text(wrapped, encoding="utf-8")
    pycache = tmp_path / "__pycache__"
    pycache.mkdir()
    viejo = pycache / f"_mem_bc_0000000000000000_{sys.implementation.cache_tag}.pyc"
    viejo.write_bytes(b"basura")

    def _load(name):
        spec = importlib.util.spec_from_file_location(name, script)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod

    m1 = _load("mini_mem_1")
    assert m1.VALOR_PRUEBA == 42 and m1.doble(21) == 42
    assert not viejo.exists(), "Debe limpiar _mem_bc_*.pyc de versiones anteriores"
    pycs = list(pycache.glob("_mem_bc_*.pyc"))
    assert len(pycs) == 1

    # Corromper el .pyc: debe caer limpiamente a compile() y regenerarlo
    pycs[0].write_bytes(b"CMBC1:corrupto")
    m2 = _load("mini_mem_2")
    assert m2.VALOR_PRUEBA == 42 and m2.doble(7) == 14
    assert pycs[0].read_bytes().startswith(b"CMBC1:") and len(pycs[0].read_bytes()) > 32


def test_trunc_commit_line_acota_titulos_largos(motor):
    """_trunc_commit_line conserva intactos los cortos y recorta limpiamente los largos con elipsis."""
    corto = "abc1234 2026-12-19 fix: arreglo corto"
    assert motor._trunc_commit_line(corto) == corto
    largo = "abc1234 2026-12-19 " + "x" * 120
    rec = motor._trunc_commit_line(largo)
    assert len(rec) <= 76 and rec.endswith("…") and rec.startswith("abc1234 2026-12-19 ")





