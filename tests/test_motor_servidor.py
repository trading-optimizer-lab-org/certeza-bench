"""Cambios genericos del motor que necesita certeza-server (y que valen tambien en local).

1. Cache de vectores aislada por el id aleatorio propio de cada base (tabla meta), no solo por db_key y generacion.
2. Cache de vectores con tope de bytes y _QV_CACHE sin carrera al vaciar y rellenar.
3. Consultas que no calculan vectores pendientes cuando se pide (Ctx(indexar_vectores=False)).
4. add_decision separado en construir_decision (pura) y escritura.
5. Direccion del servicio de modelos configurable (MEM_WORKER_ADDR), con el mismo reto HMAC.
Mas el candado de empaquetado: el paquete base sigue sin dependencias y sin modulos de servidor/.
"""
from __future__ import annotations

import hashlib
import socket
import sqlite3
import threading
import time
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]


def _sem(motor, monkeypatch, llamadas: list | None = None):
    np = pytest.importorskip("numpy")

    def emb(ctx, texts, batch_size=1):
        if llamadas is not None:
            llamadas.append(len(texts))
        return np.array([[1.0, 0.0, 0.0] if "alfa" in t else [0.0, 1.0, 0.0] for t in texts], dtype=np.float32)

    monkeypatch.setattr(motor, "embed_texts", emb)
    return {"np": np, "name": "falso", "license": "MIT", "pooling": "mean", "q_prefix": "", "p_prefix": "",
            "cand_sim": 0.5, "confirm_sim": 0.6, "strong_sim": 0.9, "solo_sim": 0.8, "solo_margin": 0.2,
            "solo_z": 2.5, "key": "falso@1"}


def _base(motor, tmp_path: Path, nombre: str, texto: str) -> sqlite3.Connection:
    conn = sqlite3.connect(str(tmp_path / f"{nombre}.sqlite"), isolation_level=None)
    motor.ensure_schema(conn)
    data = f"---\nname: {nombre}\nconfirmada: 2026-12-10\nfuente: prueba\n---\n{texto}\n".encode("utf-8")
    rel = f"memoria/notas/{nombre}.md"
    motor.index_verified(conn, tmp_path, [(rel, "nota", data, hashlib.sha256(data).hexdigest(), 1, len(data))], [], {})
    return conn


@pytest.fixture
def cache_limpia(motor):
    motor._VEC_CACHE.clear()
    yield
    motor._VEC_CACHE.clear()


def test_dos_bases_con_misma_db_key_y_generacion_nunca_comparten_candidatos(motor, tmp_path, monkeypatch, cache_limpia):
    sem = _sem(motor, monkeypatch)
    a = _base(motor, tmp_path, "uno", "Secreto del espacio uno: alfa")
    b = _base(motor, tmp_path, "dos", "Dato del espacio dos: beta")
    assert motor._generation(a) == motor._generation(b) == 1
    ida, idb = motor._db_ident(a)[0], motor._db_ident(b)[0]
    assert ida and idb and ida != idb, "cada base lleva su propio id aleatorio en meta"
    ctx_a = motor.Ctx(tmp_path, conn=a, cfg={}, db_key="mismo")
    ctx_b = motor.Ctx(tmp_path, conn=b, cfg={}, db_key="mismo")
    cands_a, _ = motor._vector_matrix(ctx_a, sem, False)
    cands_b, _ = motor._vector_matrix(ctx_b, sem, False)
    assert {c["file"] for c in cands_a} == {"memoria/notas/uno.md"}
    assert {c["file"] for c in cands_b} == {"memoria/notas/dos.md"}, "la segunda base no puede ver la cache de la primera"
    assert len(motor._VEC_CACHE) == 2


def test_db_id_estable_y_creado_en_bases_antiguas(motor, tmp_path):
    conn = sqlite3.connect(str(tmp_path / "vieja.sqlite"), isolation_level=None)
    motor.ensure_schema(conn)
    conn.execute("DELETE FROM meta WHERE key = 'db_id'")  # base creada antes del cambio
    dbid, gen = motor._db_ident(conn)
    assert len(dbid) == 32 and gen == 0
    assert motor._db_ident(conn)[0] == dbid
    conn.close()
    conn = sqlite3.connect(str(tmp_path / "vieja.sqlite"), isolation_level=None)
    assert motor._db_ident(conn)[0] == dbid, "el id se guarda en la base y sobrevive al reabrirla"


def test_cache_de_vectores_respeta_el_tope_de_bytes(motor, tmp_path, monkeypatch, cache_limpia):
    sem = _sem(motor, monkeypatch)
    monkeypatch.setattr(motor, "VEC_CACHE_PROYECTOS", 50)
    bases = [_base(motor, tmp_path, f"b{i}", f"Texto {i} alfa " * 20) for i in range(3)]
    for i, c in enumerate(bases):
        motor._vector_matrix(motor.Ctx(tmp_path, conn=c, cfg={}, db_key=f"k{i}"), sem, False)
    assert len(motor._VEC_CACHE) == 3, "con el tope por defecto caben todas"
    monkeypatch.setenv("MEM_VEC_CACHE_MB", "0.0001")  # ~100 bytes: solo cabe la entrada en uso
    motor._vector_matrix(motor.Ctx(tmp_path, conn=bases[0], cfg={}, db_key="k0"), sem, False)
    assert len(motor._VEC_CACHE) == 1
    (k, ent), = motor._VEC_CACHE.items()
    assert k[0] == "k0" and ent[False][2] > 0, "la entrada recien usada nunca se expulsa y lleva su tamano"


def test_consulta_sin_indexar_vectores_no_bloquea_y_ve_los_del_paso_de_escritura(motor, tmp_path, monkeypatch,
                                                                                cache_limpia):
    llamadas: list = []
    sem = _sem(motor, monkeypatch, llamadas)
    conn = _base(motor, tmp_path, "nota", "Contenido alfa pendiente de vector")
    ctx = motor.Ctx(tmp_path, conn=conn, cfg={}, db_key="srv", indexar_vectores=False)
    cands, mat = motor._vector_matrix(ctx, sem, False)
    assert cands == [] and mat is None and llamadas == [], "la consulta no calcula vectores en caliente"
    motor._ensure_vectors(conn, sem)  # paso de escritura del servidor (no cambia la generacion)
    n = len(llamadas)
    cands, mat = motor._vector_matrix(ctx, sem, False)
    assert [c["file"] for c in cands] == ["memoria/notas/nota.md"] and mat is not None
    assert len(llamadas) == n
    # Sin pendientes, la siguiente consulta reutiliza la matriz sin volver a mirar.
    assert motor._vector_matrix(ctx, sem, False)[0] is cands


def test_por_defecto_la_consulta_sigue_calculando_los_pendientes(motor, tmp_path, monkeypatch, cache_limpia):
    llamadas: list = []
    sem = _sem(motor, monkeypatch, llamadas)
    conn = _base(motor, tmp_path, "nota", "Contenido alfa con texto suficiente para vectores")
    cands, _ = motor._vector_matrix(motor.Ctx(tmp_path, conn=conn, cfg={}, db_key="local"), sem, False)
    assert llamadas and [c["file"] for c in cands] == ["memoria/notas/nota.md"]


def test_qv_cache_sin_keyerror_si_otro_hilo_la_vacia(motor, monkeypatch):
    np = pytest.importorskip("numpy")

    class Carrera(dict):
        def __setitem__(self, k, v):
            super().__setitem__(k, v)
            self.clear()  # otro hilo vacia la cache justo despues de rellenarla

    monkeypatch.setattr(motor, "_QV_CACHE", Carrera())
    monkeypatch.setattr(motor, "embed_texts", lambda ctx, texts, batch_size=1: np.ones((len(texts), 3), np.float32))
    v = motor._vector_consulta({"key": "k", "q_prefix": ""}, "consulta")
    assert v.shape == (3,)


def test_index_verified_dentro_de_la_transaccion_de_quien_llama(motor, tmp_path):
    conn = sqlite3.connect(str(tmp_path / "t.sqlite"), isolation_level=None)
    motor.ensure_schema(conn)
    conn.execute("CREATE TABLE fuentes (ruta TEXT PRIMARY KEY, datos BLOB)")
    data = b"# Estado\n\n## Hoy\n- algo\n"
    cambio = [("memoria/estado.md", "estado", data, hashlib.sha256(data).hexdigest(), 1, len(data))]
    conn.execute("BEGIN IMMEDIATE")
    conn.execute("INSERT INTO fuentes VALUES ('memoria/estado.md', ?)", (data,))
    motor.index_verified(conn, tmp_path, cambio, [], {})
    assert conn.in_transaction
    conn.execute("ROLLBACK")
    assert conn.execute("SELECT COUNT(*) FROM docs").fetchone()[0] == 0, "fuentes e indice se deshacen juntos"
    conn.execute("BEGIN IMMEDIATE")
    conn.execute("INSERT INTO fuentes VALUES ('memoria/estado.md', ?)", (data,))
    motor.index_verified(conn, tmp_path, cambio, [], {})
    conn.execute("COMMIT")
    assert conn.execute("SELECT COUNT(*) FROM docs").fetchone()[0] > 0
    assert motor._generation(conn) == 1, "la generacion deshecha no cuenta"


def test_construir_decision_es_pura_y_resuelve_supersedes_y_clave(motor, tmp_path):
    a = motor.construir_decision([], [], "Base", "MongoDB", why="rapido", date_iso="2026-12-10")
    assert a["status"] == "active" and a["date"] == "2026-12-10" and a["supersedes"] == ""
    b = motor.construir_decision([a], [], "Base", "SQLite", supersedes=a["id"][:10], date_iso="2026-12-10")
    assert b["supersedes"] == a["id"] and b["id"] != a["id"]
    with pytest.raises(motor.DecisionError):
        motor.construir_decision([a, b], [], "Base", "DuckDB", supersedes=a["id"])  # ya no es la vigente
    with pytest.raises(motor.DecisionError):
        motor.construir_decision([], [], " ", "x")
    c = motor.construir_decision([a], [], "T", "D", why="m", clave="k1")
    assert motor.construir_decision([a, c], [], "T", "D", why="m", clave="k1")["reutilizada"] is True
    with pytest.raises(motor.ClaveEnConflicto):
        motor.construir_decision([a, c], [], "T", "Otra", why="m", clave="k1")
    with pytest.raises(motor.DatosInvalidos):
        motor.construir_decision([a], ["linea rota"], "T", "D", clave="k2")
    assert [p.name for p in tmp_path.iterdir()] == ["home"], "no toca disco (home lo crea el entorno aislado)"
    assert list((tmp_path / "home").iterdir()) == []


def test_add_decision_sigue_igual_tras_separar_la_parte_pura(motor, proyecto):
    rec = motor.add_decision(proyecto, "Navegador", "Usar Chrome", why="w", reindex=False, git=False,
                             clave="c1", responde_a="que   navegador")
    assert rec["body"].endswith("\n- Responde a: que navegador") and rec["op_key"] == "c1"
    otra = motor.add_decision(proyecto, "Navegador", "Usar Chrome", why="w", reindex=False, git=False, clave="c1")
    assert otra["reutilizada"] is True and otra["id"] == rec["id"]
    lineas = (proyecto / "memoria" / "decisiones.jsonl").read_text(encoding="utf-8").splitlines()
    assert len([x for x in lineas if x.strip()]) == 1


def _puerto_libre() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_servicio_de_modelos_en_direccion_configurada_con_reto_hmac(motor, tmp_path, monkeypatch):
    monkeypatch.delenv("MEM_NO_SEMANTIC", raising=False)
    monkeypatch.delenv("MEM_NO_WORKER", raising=False)
    monkeypatch.setenv("MEM_WORKER_STATE", str(tmp_path / "w.json"))
    token = tmp_path / "token"
    token.write_text("token-de-prueba-123\n", encoding="utf-8")
    puerto = _puerto_libre()
    monkeypatch.setenv("MEM_WORKER_BIND", "127.0.0.1")
    monkeypatch.setenv("MEM_WORKER_PORT", str(puerto))
    monkeypatch.setenv("MEM_WORKER_TOKEN_FILE", str(token))

    def backend(op, req):
        return {"ok": True, "scores": [2.5 for _ in req.get("pairs") or []]}

    hilo = threading.Thread(target=motor._serve_semantic_worker,
                            kwargs={"idle_s": 60.0, "backend": backend, "poll": 0.02})
    hilo.start()
    try:
        for _ in range(500):
            if motor._worker_read_state():
                break
            time.sleep(0.01)
        monkeypatch.setenv("MEM_WORKER_ADDR", f"127.0.0.1:{puerto}")
        monkeypatch.setattr(motor, "_spawn_worker", lambda *a: pytest.fail("no debe arrancar un trabajador local"))
        st = motor._ensure_worker()
        assert st and st["externo"] and st["port"] == puerto
        resp = motor._worker_send(st, {"op": "rerank", "model": "m", "rel": "r", "pairs": [["a", "b"]]})
        assert resp and resp["scores"] == [2.5]
        malo = dict(st, token="otro-token")
        assert motor._worker_send(malo, {"op": "ping"}, timeout=2.0) is None, "sin el token no hay respuesta"
        token_mal = tmp_path / "vacio"
        token_mal.write_text("", encoding="utf-8")
        monkeypatch.setenv("MEM_WORKER_TOKEN_FILE", str(token_mal))
        assert motor._ensure_worker() is None, "mal configurado: ni conecta ni arranca uno local"
    finally:
        monkeypatch.setenv("MEM_WORKER_TOKEN_FILE", str(token))
        motor._worker_send({"host": "127.0.0.1", "port": puerto, "token": "token-de-prueba-123"},
                           {"op": "shutdown"}, timeout=2.0)
        hilo.join(5.0)
    assert not hilo.is_alive()


def test_sin_direccion_configurada_el_cliente_sigue_en_localhost(motor, monkeypatch):
    monkeypatch.delenv("MEM_WORKER_ADDR", raising=False)
    assert motor._worker_externo() is None
    monkeypatch.setenv("MEM_WORKER_ADDR", "sin-puerto")
    assert motor._worker_externo() == {}


def test_paquete_base_sin_dependencias_ni_modulos_de_servidor():
    texto = (RAIZ / "pyproject.toml").read_text(encoding="utf-8")
    proyecto = texto.split("[project]", 1)[1].split("\n[", 1)[0]
    deps = [ln for ln in proyecto.splitlines() if ln.strip().startswith("dependencies")]
    assert deps == ["dependencies = []"]
    st = texto.split("[tool.setuptools]", 1)[1].split("\n[", 1)[0]
    assert "py-modules" in st and "packages = [" in st, "listas explicitas: nada se descubre solo"
    assert "servidor" not in st and "certeza_server" not in st
    modulos = [m.strip().strip('"') for m in st.split("py-modules", 1)[1].split("]", 1)[0].strip(" =[").split(",")]
    for archivo in list((RAIZ / "motor").glob("*.py")) + [RAIZ / f"{m}.py" for m in modulos if m]:
        codigo = archivo.read_text(encoding="utf-8")
        for mod in ("starlette", "uvicorn", "certeza_server", "jwt"):
            assert f"import {mod}" not in codigo and f"from {mod}" not in codigo, f"{archivo.name} importa {mod}"
