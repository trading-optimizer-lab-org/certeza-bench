"""Motor plantilla/mem.py: indice, busqueda, concurrencia, privacidad y hooks."""
from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

from conftest import RAIZ, crear_proyecto, nota


# ---------------------------------------------------------------------
# A8: ids largos, compatibilidad y sin duplicados en FTS
# ---------------------------------------------------------------------
def test_a8_ids_de_12_hex_y_prefijo_antiguo(proyecto, motor):
    nota(proyecto, "n.md", "## Uno\nalfa\n## Dos\nbeta\n", name="n")
    res = motor.search_docs(proyecto, "alfa")
    full = res[0]["id"]
    assert len(full.split("-")[1]) == motor.ID_HEX
    assert full in motor.expand_doc(proyecto, full[:10]), "un id antiguo de 6 hex sigue abriendo la nota"


def test_a8_fts_nunca_duplica_filas(proyecto, motor):
    p = nota(proyecto, "n.md", "## A\nuno\n## B\ndos\n", name="n")
    for texto in ("## A\nuno cambiado\n## B\ndos\n", "## A\nuno\n## B\ndos\n## C\ntres\n"):
        motor.build_index(proyecto)
        p.write_text(f"---\nname: n\nconfirmada: 2026-12-01\nfuente: x\n---\n{texto}", encoding="utf-8")
    motor.build_index(proyecto)
    con = sqlite3.connect(motor.index_path(proyecto))
    docs = con.execute("SELECT COUNT(*) FROM docs").fetchone()[0]
    fts = con.execute("SELECT COUNT(*) FROM docs_fts").fetchone()[0]
    con.close()
    assert docs == fts


def test_a8_colision_de_id_se_resuelve(proyecto, motor, monkeypatch):
    original = motor.make_id
    monkeypatch.setattr(motor, "make_id", lambda prefix, seed, length=12: f"{prefix}-{'0' * 12}" if length == 12
                        else original(prefix, seed, length))
    nota(proyecto, "n.md", "## A\nuno\n## B\ndos\n## C\ntres\n", name="n")
    motor.build_index(proyecto, force=True)
    con = sqlite3.connect(motor.index_path(proyecto))
    ids = [r[0] for r in con.execute("SELECT id FROM docs WHERE file LIKE '%n.md'")]
    fts = con.execute("SELECT COUNT(*) FROM docs_fts").fetchone()[0]
    total = con.execute("SELECT COUNT(*) FROM docs").fetchone()[0]
    con.close()
    assert len(ids) == 3 and len(set(ids)) == 3 and fts == total


# ---------------------------------------------------------------------
# A9: candados del sistema, buzon idempotente e index --force en WAL
# ---------------------------------------------------------------------
def test_a9_candado_se_libera_si_el_proceso_muere(tmp_path, motor):
    lock = tmp_path / "x.lock"
    codigo = textwrap.dedent(f"""
        import importlib.util, sys, time
        spec = importlib.util.spec_from_file_location("m", r"{RAIZ / 'plantilla' / 'mem.py'}")
        m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
        l = m.FileLock(__import__("pathlib").Path(r"{lock}")); l.acquire()
        print("dentro", flush=True); time.sleep(60)
    """)
    proc = subprocess.Popen([sys.executable, "-c", codigo], stdout=subprocess.PIPE, text=True)
    assert proc.stdout.readline().strip() == "dentro"
    try:
        assert motor.FileLock(lock).acquire(timeout=0.3) is False
    finally:
        proc.kill()
        proc.wait()
    otro = motor.FileLock(lock)
    assert otro.acquire(timeout=5) is True, "el sistema libera el candado de un proceso muerto"
    otro.release()


def test_a9_buzon_idempotente_tras_corte(proyecto, motor, monkeypatch):
    motor.inbox_add(proyecto, "chat1", "General", "Aviso uno")
    motor.inbox_add(proyecto, "chat2", "General", "Aviso dos")
    original = Path.unlink

    def corte(self, *a, **k):
        if "inbox" in str(self):
            raise OSError("corte simulado tras escribir estado.md")
        return original(self, *a, **k)

    with monkeypatch.context() as mp:  # undo() desharia tambien el aislamiento de conftest
        mp.setattr(Path, "unlink", corte)
        with pytest.raises(OSError):
            motor.inbox_flush(proyecto)
    assert motor.inbox_flush(proyecto) == 2
    estado = (proyecto / "memoria" / "estado.md").read_text(encoding="utf-8")
    assert estado.count("Aviso uno") == 1 and estado.count("Aviso dos") == 1
    assert motor.inbox_flush(proyecto) == 0


def test_a9_buzon_ignora_archivos_a_medio_escribir(proyecto, motor):
    inbox = proyecto / "memoria" / ".mem" / "inbox"
    inbox.mkdir(parents=True)
    (inbox / ".x.md.123.tmp").write_text("---\nagent: a\n---\nmedio", encoding="utf-8")
    assert motor.inbox_flush(proyecto) == 0


def test_a9_index_force_con_lector_abierto_en_wal(proyecto, motor):
    nota(proyecto, "n.md", "contenido zarzamora", name="n")
    motor.build_index(proyecto)
    db = motor.index_path(proyecto)
    lector = sqlite3.connect(db)
    lector.execute("BEGIN")
    antes = lector.execute("SELECT COUNT(*) FROM docs").fetchone()[0]
    nota(proyecto, "m.md", "otra nota frambuesa", name="m")
    info = motor.build_index(proyecto, force=True)
    assert db.exists()
    assert lector.execute("SELECT COUNT(*) FROM docs").fetchone()[0] == antes, "el lector ve su instantanea"
    lector.rollback()
    lector.close()
    assert info["total_docs"] == antes + 1
    assert motor.search_docs(proyecto, "frambuesa")


def test_a9_esquema_antiguo_se_migra(proyecto, motor):
    db = motor.index_path(proyecto)
    db.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE file_hashes (path TEXT PRIMARY KEY, sha256 TEXT NOT NULL)")
    con.commit()
    con.close()
    nota(proyecto, "n.md", "texto migrado arandano", name="n")
    assert motor.search_docs(proyecto, "arandano")


# ---------------------------------------------------------------------
# Medios 1-2: BM25 y escape FTS5
# ---------------------------------------------------------------------
def test_m1_pesos_bm25_alineados_con_columnas(proyecto, motor):
    assert motor.BM25_WEIGHTS[0] == 0.0 and len(motor.BM25_WEIGHTS) == 5
    nota(proyecto, "titulo.md", "texto sin relacion alguna con nada", name="zorblax manual")
    nota(proyecto, "cuerpo.md", "la palabra zorblax aparece aqui en el cuerpo, zorblax otra vez", name="otra cosa")
    res = motor.search_docs(proyecto, "zorblax")
    assert res[0]["file"].endswith("titulo.md"), "coincidir en el titulo pesa mas que en el cuerpo"


def test_m2_sinonimos_con_comillas_y_operadores(proyecto, motor):
    cfg = {"synonyms": {"foo": ['ba"r', "x OR y", "NEAR(a b)", "***", "col:umna"]}}
    (proyecto / "memoria" / ".mem-config.json").write_text(json.dumps(cfg), encoding="utf-8")
    nota(proyecto, "n.md", 'contiene ba"r literal', name="n")
    meta: dict = {}
    motor.search_docs(proyecto, "foo", meta_out=meta)
    assert not meta.get("errores")


def test_m2_consulta_larga_vacia_y_error_distinguido(proyecto, motor, monkeypatch):
    meta: dict = {}
    motor.search_docs(proyecto, "palabra " * 200, meta_out=meta)
    assert "recortada" in meta.get("aviso", "")
    meta = {}
    motor.search_docs(proyecto, "!!! ???", meta_out=meta)
    assert meta["abstencion"] == "consulta vacia"
    monkeypatch.setattr(motor, "build_fts_query", lambda *a, **k: "AND AND")
    meta = {}
    assert motor.search_docs(proyecto, "algo", meta_out=meta) == []
    assert meta.get("errores"), "un error de sintaxis no se confunde con 0 resultados"


# ---------------------------------------------------------------------
# A11: tokenizacion Unicode y capa semantica con corpus pequeno
# ---------------------------------------------------------------------
def test_a11_tokenizacion_unicode(proyecto, motor):
    nota(proyecto, "ru.md", "Данные клиента хранятся здесь", name="ru")
    nota(proyecto, "el.md", "Τα δεδομένα του πελάτη", name="el")
    assert motor.tokenize_query("данные клиента") == ["данные", "клиента"]
    assert motor.search_docs(proyecto, "данные")[0]["file"].endswith("ru.md")
    assert motor.search_docs(proyecto, "πελάτη")[0]["file"].endswith("el.md")


def _fake_sem(motor, monkeypatch):
    np = pytest.importorskip("numpy")

    def emb(ctx, texts, batch_size=1):
        return np.array([[1.0, 0.0, 0.0] if ("alfa" in t or "qqq" in t) else [0.0, 1.0, 0.0] for t in texts],
                        dtype=np.float32)

    fake = {"np": np, "name": "falso", "license": "MIT", "pooling": "mean", "q_prefix": "", "p_prefix": "",
            "cand_sim": 0.5, "confirm_sim": 0.6, "strong_sim": 0.9, "solo_sim": 0.8, "solo_margin": 0.2,
            "solo_z": 2.5, "key": "falso@1"}
    monkeypatch.setattr(motor, "get_semantic_ctx", lambda cfg=None: fake)
    monkeypatch.setattr(motor, "get_reranker_ctx", lambda cfg=None: None)
    monkeypatch.setattr(motor, "embed_texts", emb)


def test_a11_umbral_z_se_adapta_a_corpus_pequeno(tmp_path, motor, monkeypatch):
    root = crear_proyecto(tmp_path, "p")
    nota(root, "objetivo.md", "Contenido alfa que responde a la pregunta de verdad.", name="objetivo")
    for i in range(4):
        nota(root, f"ruido{i}.md", f"Contenido de relleno numero {i} sin relacion ninguna.", name=f"ruido{i}")
    _fake_sem(motor, monkeypatch)
    meta: dict = {}
    res = motor.search_docs(root, "qqq", meta_out=meta)
    assert res and res[0]["file"].endswith("objetivo.md"), "con 5 docs el z maximo es 2: el umbral 2.5 era imposible"
    assert meta["capa"] == "semantica"


def test_a11_candidatos_lexicos_se_conservan_si_no_hay_vectores(tmp_path, motor, monkeypatch):
    root = crear_proyecto(tmp_path, "p")
    nota(root, "a.md", "manzana pera", name="a")
    _fake_sem(motor, monkeypatch)
    monkeypatch.setattr(motor, "_vector_matrix", lambda ctx, sem, inc: ([], None))
    res = motor.search_docs(root, "manzana pera kiwi")
    assert res and res[0]["file"].endswith("a.md")


# ---------------------------------------------------------------------
# Medio 3: pasaje completo con su seccion
# ---------------------------------------------------------------------
def test_m3_ask_no_corta_negaciones_ni_unidades(proyecto, motor):
    nota(proyecto, "envios.md", "## Condiciones de envio\n- El envío urgente cuesta 14,50 EUR salvo que no haya stock; "
         "en ese caso no se envía y se avisa al cliente por correo.\n- Otra linea distinta.\n", name="envios")
    out = motor.ask(proyecto, "envío urgente")
    assert "14,50 EUR" in out["texto"] and "no se envía" in out["texto"]
    assert "› Condiciones de envio" in out["texto"]


def test_m3_corte_por_palabras_sin_separar_numero_y_unidad(motor):
    texto = "Paso previo " + "palabra " * 20 + "importe total 1250 EUR y luego mas texto de relleno"
    cut = motor._cut_words(texto, 190)
    assert cut.endswith("…") and not cut.endswith("1250…")


# ---------------------------------------------------------------------
# Medios 4-5: indice incremental y vectores huerfanos
# ---------------------------------------------------------------------
def test_m4_indice_no_relee_archivos_sin_cambios(proyecto, motor, monkeypatch):
    for i in range(5):
        nota(proyecto, f"n{i}.md", f"texto {i}", name=f"n{i}")
    motor.build_index(proyecto)
    leidos = []
    original = Path.read_bytes
    # Solo cuentan las notas: la configuracion se lee siempre (no es un archivo indexado).
    monkeypatch.setattr(Path, "read_bytes",
                        lambda self: (self.suffix == ".md" and leidos.append(self.name)) or original(self))
    motor.build_index(proyecto)
    assert leidos == []
    time.sleep(0.01)
    nota(proyecto, "n2.md", "texto cambiado", name="n2")
    motor.build_index(proyecto)
    assert leidos == ["n2.md"]


def test_m5_vectores_huerfanos_se_purgan(proyecto, motor):
    p = nota(proyecto, "n.md", "contenido", name="n")
    motor.build_index(proyecto)
    con = sqlite3.connect(motor.index_path(proyecto))
    doc_id = con.execute("SELECT id FROM docs WHERE file LIKE '%n.md'").fetchone()[0]
    con.execute("INSERT INTO docs_vec VALUES (?, 0, 'x:y', x'00')", (doc_id,))
    con.commit()
    con.close()
    p.unlink()
    motor.build_index(proyecto)
    con = sqlite3.connect(motor.index_path(proyecto))
    assert con.execute("SELECT COUNT(*) FROM docs_vec").fetchone()[0] == 0
    con.close()


# ---------------------------------------------------------------------
# Medio 9: rutas, BOM y extra_dirs
# ---------------------------------------------------------------------
def test_m9_confirm_solo_en_raices_permitidas(tmp_path, motor):
    root = crear_proyecto(tmp_path, "p", extra_dirs=["procesos"])
    (tmp_path / "fuera.md").write_text("x", encoding="utf-8")
    for ref in ("AGENTS.md", str(tmp_path / "fuera.md"), "../fuera.md"):
        with pytest.raises((PermissionError, FileNotFoundError)):
            motor.confirm_note(root, ref)
    (root / "procesos" / "p.md").write_bytes(b"\xef\xbb\xbf---\nname: p\nconfirmada: 2020-01-01\n---\ncuerpo\n")
    motor.confirm_note(root, "procesos/p.md")
    raw = (root / "procesos" / "p.md").read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf") and time.strftime("%Y-%m-%d").encode() in raw


def test_m9_bom_y_extra_dirs_fuera_del_proyecto(tmp_path, motor):
    root = crear_proyecto(tmp_path, "p", extra_dirs=["procesos", "../fuera", "no-existe"])
    (tmp_path / "fuera").mkdir(exist_ok=True)
    (root / "no-existe").rmdir()
    (tmp_path / "fuera" / "x.md").write_text("secreto fuera del proyecto", encoding="utf-8")
    (root / "memoria" / "notas" / "bom.md").write_bytes(b"\xef\xbb\xbf---\nname: con-bom\n---\ntexto granada\n")
    res = motor.search_docs(root, "granada")
    assert res and res[0]["title"] == "con-bom"
    assert not motor.search_docs(root, "secreto")
    avisos = " ".join(motor.lint_project(root, fast=True))
    assert "fuera del proyecto" in avisos and "no existe" in avisos


# ---------------------------------------------------------------------
# A7: el lint escanea lo mismo que se sube; registro de consultas privado
# ---------------------------------------------------------------------
def test_a7_lint_escanea_jsonl_y_extra_dirs(tmp_path, motor):
    root = crear_proyecto(tmp_path, "p", extra_dirs=["procesos"])
    (root / "memoria" / "decisiones.jsonl").write_text('{"id":"dec-1","x":"ghp_' + "a" * 36 + '"}\n', encoding="utf-8")
    (root / "procesos" / "p.md").write_text("password: Abc123456789xyz\n", encoding="utf-8")
    avisos = motor.lint_project(root, fast=True)
    assert any("decisiones.jsonl:1" in a for a in avisos) and any("procesos/p.md:1" in a for a in avisos)


def test_a7_manifiesto_de_lint_igual_al_de_la_nube(tmp_path, motor):
    from nube import paquete

    root = crear_proyecto(tmp_path, "p", extra_dirs=["procesos"])
    (root / "procesos" / "a.md").write_text("x", encoding="utf-8")
    (root / "procesos" / "b.exe").write_bytes(b"MZ")
    files, _ = motor.data_files(root)
    local, _ = paquete.read_local(root)
    assert [r for r, _ in files] == sorted(local)
    assert "procesos/b.exe" not in local and "memoria/mem.py" not in local


def test_a7_registro_de_consultas_sin_texto_por_defecto(proyecto, motor, monkeypatch):
    monkeypatch.delenv("MEM_NO_LOG", raising=False)
    log = proyecto / "memoria" / ".mem" / "query.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text("2026-12-01 10:00:00\tsearch\t0\t5.0\tconsulta privada antigua\n", encoding="utf-8")
    motor.search_docs(proyecto, "telefono de Ana Garcia")
    txt = log.read_text(encoding="utf-8")
    assert "Ana Garcia" not in txt and "consulta privada antigua" not in txt
    assert "Ana Garcia" not in motor.stats_report(proyecto)
    cfg = json.loads((proyecto / "memoria" / ".mem-config.json").read_text(encoding="utf-8"))
    cfg["log_consultas_texto"] = True
    (proyecto / "memoria" / ".mem-config.json").write_text(json.dumps(cfg), encoding="utf-8")
    motor.search_docs(proyecto, "consulta con permiso")
    assert "consulta con permiso" in log.read_text(encoding="utf-8")


# ---------------------------------------------------------------------
# Medio 10: hook-check con rutas relativas; A6: el hook deja marca duradera
# ---------------------------------------------------------------------
def _hook(root: Path, ruta: str) -> str:
    """Lanza hook-check como lo hace Claude Code (JSON en UTF-8 por stdin) y devuelve additionalContext.

    En PostToolUse Claude solo ve el stdout si es un unico objeto JSON con
    hookSpecificOutput.additionalContext; texto suelto con codigo 0 no le llega."""
    payload = json.dumps({"tool_input": {"file_path": ruta}}, ensure_ascii=False).encode("utf-8")
    r = subprocess.run([sys.executable, str(root / "memoria" / "mem.py"), "hook-check"], input=payload,
                       capture_output=True, cwd=root, env=dict(os.environ))
    assert r.returncode == 0
    out = r.stdout.decode("utf-8").strip()
    if not out:
        return ""
    data = json.loads(out)  # falla si hay algo mas que un unico objeto JSON
    assert data["hookSpecificOutput"]["hookEventName"] == "PostToolUse"
    return data["hookSpecificOutput"]["additionalContext"]


def test_m10_hook_check_acepta_rutas_relativas(proyecto):
    (proyecto / "memoria" / "estado.md").write_text("# Estado\n- token: Abc123456789xyz\n", encoding="utf-8")
    ctx = _hook(proyecto, "memoria/estado.md")
    assert "AVISO MEMORIA" in ctx and "estado.md:2 parece una clave" in ctx
    assert "parece una clave" in _hook(proyecto, "memoria\\estado.md")
    assert _hook(proyecto, "src/app.py") == ""


def test_hook_check_lee_stdin_en_utf8_con_rutas_absolutas_con_tildes(tmp_path):
    p = crear_proyecto(tmp_path, "Año con ñandú")
    (p / "memoria" / "estado.md").write_text("# Estado\n- token: Abc123456789xyz\n", encoding="utf-8")
    assert "parece una clave" in _hook(p, str(p / "memoria" / "estado.md"))


def test_git_cmd_decodifica_utf8_aunque_la_consola_no_lo_sea(tmp_path, motor):
    repo = tmp_path / "repo"
    repo.mkdir()
    for args in (["init", "-q"], ["config", "user.email", "t@t"], ["config", "user.name", "t"]):
        subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)
    (repo / "a.txt").write_text("x", encoding="utf-8")
    subprocess.run(["git", "add", "a.txt"], cwd=repo, check=True, capture_output=True)
    msg = "arreglo ŝ ✍ 😀"  # 0x9D y 0x8D no existen en cp1252: antes UnicodeDecodeError sin capturar
    subprocess.run(["git", "commit", "-q", "-m", msg], cwd=repo, check=True, capture_output=True)
    assert motor.git_cmd(repo, "log", "-1", "--format=%s") == msg


# ---------------------------------------------------------------------
# Capa semantica: errores visibles y abstencion sin reranker
# ---------------------------------------------------------------------
def test_fallo_al_cargar_modelo_se_ve_en_estado_y_meta(proyecto, motor, monkeypatch, tmp_path):
    spec = motor.SEM_MODELS[0]
    d = tmp_path / "models" / spec[0]
    (d / spec[1]).parent.mkdir(parents=True, exist_ok=True)
    (d / spec[1]).write_bytes(b"no es un modelo")
    (d / "tokenizer.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(motor, "MODELS_DIR", tmp_path / "models")
    monkeypatch.setattr(motor, "_SEM_CACHE", {})
    monkeypatch.setattr(motor, "_LOAD_ERRORS", {})
    monkeypatch.setenv("MEM_NO_SEMANTIC", "0")
    monkeypatch.setenv("MEM_RERANKER", "ninguno")
    rep = motor.status_report(proyecto)["capa_semantica"]
    assert rep["embedder"] is None, "no se da por instalado un modelo que no carga"
    assert spec[0] in rep["errores_carga"]
    meta: dict = {}
    motor.search_docs(proyecto, "zzzqqq inexistente", meta_out=meta)
    assert meta.get("semantica") == "error" and spec[0] in meta.get("semantica_error", "")
    assert any(spec[0] in e for e in motor.semantic_selftest({})["errores"])


def _sem_falsa(motor, monkeypatch, sims_por_id: dict, embed_falla: bool = False):
    np = pytest.importorskip("numpy")
    sem = {"name": "falso", "np": np, "q_prefix": "", "p_prefix": "", "cand_sim": 0.3, "confirm_sim": 0.5,
           "strong_sim": 0.8, "solo_sim": 0.8, "solo_margin": 0.2, "solo_z": 1.5, "key": "falso"}

    def matriz(ctx, sem_, inc):
        rows = ctx.conn.execute(f"SELECT {motor.DOC_SELECT} FROM docs d").fetchall()
        cands = [motor._row_to_cand(r) for r in rows]
        mat = np.array([[sims_por_id.get(c["title"], 0.0)] for c in cands], dtype=np.float32)
        return cands, mat

    def embed(ctx, texts, batch_size=1):
        if embed_falla:
            raise RuntimeError("onnx roto")
        return np.ones((len(texts), 1), dtype=np.float32)

    monkeypatch.setattr(motor, "get_semantic_ctx", lambda cfg=None: sem)
    monkeypatch.setattr(motor, "get_reranker_ctx", lambda cfg=None: None)
    monkeypatch.setattr(motor, "_vector_matrix", matriz)
    monkeypatch.setattr(motor, "embed_texts", embed)


def test_sin_reranker_los_parciales_debiles_se_abstienen(proyecto, motor, monkeypatch):
    nota(proyecto, "a.md", "El horario de la tienda es de nueve a dos.", name="a")
    nota(proyecto, "b.md", "Inventario trimestral del almacen central.", name="b")
    _sem_falsa(motor, monkeypatch, {"a": 0.1, "b": 0.1})
    meta: dict = {}
    res = motor.search_docs(proyecto, "horario tienda verano", meta_out=meta)
    assert res == [] and meta["abstencion"], "un parcial de 2 de 3 palabras sin apoyo semantico no se devuelve"


def test_sin_reranker_parcial_con_apoyo_semantico_se_conserva(proyecto, motor, monkeypatch):
    nota(proyecto, "a.md", "El horario de la tienda es de nueve a dos.", name="a")
    for i in range(6):
        nota(proyecto, f"r{i}.md", f"Relleno sin relacion numero {i} sobre otra cosa.", name=f"r{i}")
    _sem_falsa(motor, monkeypatch, {"a": 0.95})
    res = motor.search_docs(proyecto, "horario tienda verano")
    assert res and res[0]["title"] == "a"


def test_error_de_inferencia_cae_a_lexica(proyecto, motor, monkeypatch):
    nota(proyecto, "a.md", "El horario de la tienda es de nueve a dos.", name="a")
    _sem_falsa(motor, monkeypatch, {}, embed_falla=True)
    meta: dict = {}
    res = motor.search_docs(proyecto, "horario tienda verano", meta_out=meta)
    assert meta["semantica"] == "error" and "onnx roto" in meta["semantica_error"]
    assert res and res[0]["title"] == "a", "sin capa semantica queda la busqueda lexica de siempre"
    out = motor.ask(proyecto, "horario tienda verano")
    assert out["top"] is not None


def test_a6_hook_deja_marca_pendiente_duradera(proyecto, motor, monkeypatch, entorno_aislado):
    (entorno_aislado / ".certeza").mkdir()
    (entorno_aislado / ".certeza" / "nube.json").write_text("{}", encoding="utf-8")
    monkeypatch.delenv("MEM_NO_AUTO_SYNC", raising=False)
    monkeypatch.setenv("CERTEZA_HOME", str(proyecto))  # sin certeza.py ahi: no lanza nada
    assert motor.trigger_cloud_sync(proyecto, "push") == ""
    fake_home = proyecto / "fake_certeza"
    fake_home.mkdir()
    (fake_home / "certeza.py").write_text("import sys; sys.exit(0)\n", encoding="utf-8")
    monkeypatch.setenv("CERTEZA_HOME", str(fake_home))
    motor.trigger_cloud_sync(proyecto, "push")
    assert motor.cloud_pending_path(proyecto).exists()


def test_push_no_lanza_otro_trabajador_si_ya_hay_uno(proyecto, motor, monkeypatch, entorno_aislado):
    (entorno_aislado / ".certeza").mkdir()
    (entorno_aislado / ".certeza" / "nube.json").write_text("{}", encoding="utf-8")
    monkeypatch.delenv("MEM_NO_AUTO_SYNC", raising=False)
    fake_home = proyecto / "fake_certeza"
    fake_home.mkdir()
    (fake_home / "certeza.py").write_text("import sys; sys.exit(0)\n", encoding="utf-8")
    monkeypatch.setenv("CERTEZA_HOME", str(fake_home))
    lanzados = []
    monkeypatch.setattr(motor.subprocess, "Popen", lambda *a, **k: lanzados.append(a))
    with motor.lock_for(proyecto, "nube-trabajador"):
        for _ in range(5):
            motor.trigger_cloud_sync(proyecto, "push")
    assert lanzados == [] and motor.cloud_pending_path(proyecto).exists(), "solo deja la marca"
    motor.trigger_cloud_sync(proyecto, "push")
    assert len(lanzados) == 1


def test_estado_json(proyecto):
    r = subprocess.run([sys.executable, str(proyecto / "memoria" / "mem.py"), "estado", "--json"],
                       capture_output=True, text=True, cwd=proyecto, env=dict(os.environ))
    data = json.loads(r.stdout)
    assert data["motor"] and "nube" in data and "capa_semantica" in data


# ---------------------------------------------------------------------
# A6: confirm e inbox_flush nunca corrompen archivos que no estan en UTF-8
# ---------------------------------------------------------------------
def test_confirm_no_corrompe_cp1252(proyecto, motor):
    p = proyecto / "memoria" / "notas" / "vieja.md"
    original = "---\nconfirmada: 2026-01-01\n---\nCaña de azúcar\n".encode("cp1252")
    p.write_bytes(original)
    with pytest.raises(motor.CodificacionError, match="UTF-8"):
        motor.confirm_note(proyecto, "vieja.md")
    assert p.read_bytes() == original
    r = subprocess.run([sys.executable, str(proyecto / "memoria" / "mem.py"), "confirm", "vieja.md"],
                       capture_output=True, text=True, encoding="utf-8", cwd=proyecto, env=dict(os.environ))
    assert r.returncode == 2 and "ERROR" in r.stderr and "Traceback" not in r.stderr


def test_confirm_convierte_utf16_a_utf8(proyecto, motor):
    p = proyecto / "memoria" / "notas" / "u16.md"
    p.write_bytes("---\nconfirmada: 2026-01-01\n---\nCaña\n".encode("utf-16"))
    motor.confirm_note(proyecto, "u16.md")
    texto = p.read_bytes().decode("utf-8")
    assert "Caña" in texto and "confirmada: " + time.strftime("%Y-%m-%d") in texto


def test_inbox_flush_no_corrompe_estado_cp1252(proyecto, motor):
    estado = proyecto / "memoria" / "estado.md"
    original = "# Estado\n- Revisión del almacén\n".encode("cp1252")
    estado.write_bytes(original)
    aviso = motor.inbox_add(proyecto, "chat1", "General", "Aviso uno")
    with pytest.raises(motor.CodificacionError):
        motor.inbox_flush(proyecto)
    assert estado.read_bytes() == original and aviso.exists(), "ni se toca estado.md ni se pierde el aviso"


def test_nota_en_utf16_se_indexa_y_su_clave_se_detecta(motor, proyecto):
    """Windows PowerShell 5 escribe UTF-16 con BOM al redirigir (`>`): la nota se busca y se revisa igual."""
    p = proyecto / "memoria" / "notas" / "powershell.md"
    p.write_text("Proveedor de mermelada: Frutasol.\nclave: sk-ant-api03-" + "a" * 30 + "\n", encoding="utf-16")
    motor.build_index(proyecto)
    assert any("Frutasol" in r.get("text", "") + r.get("snippet", "") for r in motor.search_docs(proyecto, "mermelada"))
    files, _ = motor.data_files(proyecto)
    assert any(a.startswith("memoria/notas/powershell.md:") for a in motor.scan_secrets(files))


def test_estado_no_recarga_un_modelo_ya_verificado_y_si_tras_un_fallo(proyecto, motor, monkeypatch, tmp_path):
    spec = motor.SEM_MODELS[0]
    d = tmp_path / "models" / spec[0]
    (d / spec[1]).parent.mkdir(parents=True, exist_ok=True)
    (d / spec[1]).write_bytes(b"modelo")
    (d / "tokenizer.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(motor, "MODELS_DIR", tmp_path / "models")
    monkeypatch.setattr(motor, "_SEM_CACHE", {})
    monkeypatch.setattr(motor, "_LOAD_ERRORS", {})
    monkeypatch.setenv("MEM_NO_SEMANTIC", "0")
    monkeypatch.setenv("MEM_RERANKER", "ninguno")
    if motor._carga_huella(spec) is None:
        pytest.skip("onnxruntime o tokenizers no instalados")
    cargas = []
    resultado = {"ok": True}

    def cargar(folder, rel):
        cargas.append(folder.name)
        if not resultado["ok"]:
            raise RuntimeError("dll rota")
        return {"np": None, "tok": None, "sess": None, "has_tti": False, "path": folder / rel}

    monkeypatch.setattr(motor, "_load_onnx", cargar)
    assert motor.status_report(proyecto)["capa_semantica"]["embedder"] == spec[0]
    assert len(cargas) == 1
    motor._SEM_CACHE.clear()  # otro proceso
    assert motor.status_report(proyecto)["capa_semantica"]["embedder"] == spec[0]
    assert len(cargas) == 1, "un modelo que ya cargo con la misma huella no se vuelve a cargar en estado"
    # Si una carga real falla (p. ej. en una busqueda), estado vuelve a comprobarlo de verdad.
    motor._SEM_CACHE.clear()
    resultado["ok"] = False
    motor.get_semantic_ctx({})
    motor._SEM_CACHE.clear()
    assert motor.status_report(proyecto)["capa_semantica"]["embedder"] is None
    assert len(cargas) == 3
    # Cambiar el archivo del modelo invalida la verificacion.
    resultado["ok"] = True
    motor._SEM_CACHE.clear()
    motor.status_report(proyecto)
    (d / spec[1]).write_bytes(b"modelo nuevo y distinto")
    motor._SEM_CACHE.clear()
    motor.status_report(proyecto)
    assert len(cargas) == 5


def test_integrar_avisos_al_arrancar_marca_la_subida(proyecto, motor, monkeypatch):
    llamadas = []
    monkeypatch.setattr(motor, "trigger_cloud_sync", lambda root, d: llamadas.append(d) or "")
    motor.inbox_add(proyecto, "chat2", "Pendiente", "Revisar tarifas de enero")
    motor._cmd_hook(proyecto, "session-start")
    assert llamadas == ["pull", "push"], "estado.md cambio en local: tiene que subir como cualquier edicion"
    llamadas.clear()
    motor._cmd_hook(proyecto, "session-start")
    assert llamadas == ["pull"]


def test_read_text_normaliza_saltos_de_linea_como_open(motor, tmp_path):
    """Leer bytes para admitir UTF-16 no puede cambiar los saltos: CRLF y CR pasan a LF como en modo texto."""
    p = tmp_path / "x.md"
    p.write_bytes(b"uno\r\ndos\rtres\n")
    assert motor.read_text(p) == "uno\ndos\ntres\n"
    p.write_bytes("uno\r\ndos\r\n".encode("utf-16"))
    assert motor.read_text(p) == "uno\ndos\n"


def test_peso_de_arranque_no_cuenta_los_retornos_de_carro(motor, proyecto):
    estado = proyecto / "memoria" / "estado.md"
    estado.write_bytes(b"# Estado\r\n- uno\r\n")
    assert motor.boot_check(proyecto)["files"]["memoria/estado.md"] == len(b"# Estado\n- uno\n")


def test_utf16_sin_bom_no_se_reescribe_y_su_clave_se_ve(motor, tmp_path):
    p = tmp_path / "n.md"
    p.write_bytes("# Nota\n".encode("utf-16-le"))
    with pytest.raises(motor.CodificacionError):
        motor.read_text_strict(p)
    assert motor.scan_secrets([("n.md", "password = Xq7mZ2kP9wR4tY8u\n".encode("utf-16-le"))])


def test_huella_de_carga_cambia_con_cualquier_archivo_del_modelo(motor, monkeypatch, tmp_path):
    spec = motor.SEM_MODELS[0]
    d = tmp_path / "models" / spec[0]
    (d / spec[1]).parent.mkdir(parents=True)
    (d / spec[1]).write_bytes(b"m")
    (d / "tokenizer.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(motor, "MODELS_DIR", tmp_path / "models")
    antes = motor._carga_huella(spec)
    if antes is None:
        pytest.skip("onnxruntime o tokenizers no instalados")
    (d / "onnx" / "model.onnx_data").write_bytes(b"pesos externos")
    assert motor._carga_huella(spec) != antes


# ---------------------------------------------------------------------
# Abstencion por entidad ausente (casos reales, 2026-12-08)
# ---------------------------------------------------------------------
def _corpus_entidades(root: Path) -> None:
    nota(root, "conductores.md", "El conductor Popescu cubre la ruta norte. El turno de noche lo hace Popescu "
         "con apoyo de Marta.", name="conductores")
    nota(root, "flota.md", "La furgoneta de Perez pasa la ITV en marzo y la otra furgoneta en abril.", name="flota")
    nota(root, "equipo.md", "La coordinadora Jimena revisa los pedidos. Las altas las firma Jimena cada lunes.",
         name="equipo")
    nota(root, "oficina.md", "El telefono de la oficina central es el 910 000 000.", name="oficina")


@pytest.mark.parametrize("consulta", ["furgoneta de Popescu", "telefono de Jimena"])
def test_entidad_ausente_en_el_pasaje_se_abstiene(proyecto, motor, consulta):
    _corpus_entidades(proyecto)
    out = motor.ask(proyecto, consulta)
    assert out["top"] is None, out["texto"]
    assert "ningun pasaje une" in out["texto"]


def test_entidad_presente_si_responde(proyecto, motor):
    _corpus_entidades(proyecto)
    out = motor.ask(proyecto, "ruta de Popescu")
    assert out["top"] is not None and out["top"]["file"].endswith("conductores.md")
    assert "relacionados" in out


def test_nombre_ausente_se_abstiene_antes_de_buscar(proyecto, motor, monkeypatch):
    """Caso real con un navegador que no sale en la memoria (Safari): la abstencion llega sin pasar por la busqueda (ni cargar modelos)."""
    _corpus_entidades(proyecto)

    def no_buscar(*a, **k):
        raise AssertionError("no deberia buscar")

    monkeypatch.setattr(motor, "search_ctx", no_buscar)
    out = motor.ask(proyecto, "ruta de Popescu en Safari")
    assert out["top"] is None
    assert "no menciona nunca 'Safari'" in out["texto"]


def test_nombre_y_apellido_basta_el_nombre(proyecto, motor):
    """Caso real "facturas de octubre de Hugo Salcedo": la nota reciente solo escribe el nombre."""
    nota(proyecto, "mensajeros.md", "El mensajero Lucas Ferrero tiene cuenta de cliente. Le paga Lucas Ferrero "
         "a la gestoria por transferencia.", name="mensajeros")
    nota(proyecto, "pagos.md", "Las facturas de octubre de Lucas siguen sin llegar a la oficina.", name="pagos")
    out = motor.ask(proyecto, "facturas de octubre de Lucas Ferrero")
    assert out["top"] is not None and out["top"]["file"].endswith("pagos.md"), out["texto"]


def test_estado_del_tema_entra_aunque_muchas_notas_lo_tapen(proyecto, motor):
    """Caso real "fichero de armas de la 0102": la seccion del estado no puede quedar fuera del corte."""
    (proyecto / "memoria" / "estado.md").write_text(
        "# Estado\n\n## Fichero de armas 0102\n- Encendido hasta 2026-12-24.\n\n"
        "## Otros\n- Revisar el fichero de armas de la 0102 con calma.\n", encoding="utf-8")
    for i in range(14):
        nota(proyecto, f"fichero-armas-0102-{i}.md", f"Prueba {i} del fichero de armas de la 0102.",
             name=f"fichero-armas-0102-{i}")
    with motor.Ctx(proyecto) as ctx:
        rows = motor.lexical_stage(ctx, ["fichero", "armas", "0102"], 3, False, {})
    estado = {r["section"]: r for r in rows if r["kind"] == "estado"}
    assert estado["Fichero de armas 0102"]["seccion_tema"] is True
    assert estado.get("Otros", {}).get("seccion_tema") in (None, False)
    tema = estado["Fichero de armas 0102"]
    assert motor._lexical_rank(tema) == pytest.approx(-tema["bm25"] * motor.ESTADO_TEMA_BOOST)


def test_apellidos_solo_pares_seguidos(motor):
    assert motor._apellidos("facturas de Hugo Salcedo", ["hugo", "salcedo"]) == {"salcedo"}
    assert motor._apellidos("Hugo y Salcedo", ["hugo", "salcedo"]) == set()
    assert motor._apellidos("furgoneta de Popescu", ["popescu"]) == set()


def test_tres_palabras_normales_no_bastan_sin_codigo(tmp_path, motor, monkeypatch):
    root = crear_proyecto(tmp_path, "p")
    nota(root, "git.md", "Para subir la rama a GitHub se usa git push desde la terminal.", name="git")
    for i in range(4):
        nota(root, f"ruido{i}.md", f"Contenido de relleno numero {i} sin relacion ninguna.", name=f"ruido{i}")
    _fake_sem(motor, monkeypatch)
    out = motor.ask(root, "ordenador para subir la rama a GitHub")
    assert out["top"] is None, out["texto"]
    # Con un codigo entre los aciertos el atajo de 3 puntos sigue valiendo.
    nota(root, "pc.md", "El script deploy4471 sube la rama a GitHub cada noche.", name="pc")
    out = motor.ask(root, "ordenador deploy4471 rama GitHub")
    assert out["top"] is not None and out["top"]["file"].endswith("pc.md")
