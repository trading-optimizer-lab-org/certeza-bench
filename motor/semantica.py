
def _model_fingerprint(folder: Path, onnx_path: Path) -> str:
    manifest = folder / "certeza-modelo.json"
    if manifest.exists():
        try:
            data = json.loads(read_text(manifest))
            rev = str(data.get("revision", ""))[:8]
            sha = str((data.get("sha256") or {}).get(onnx_path.relative_to(folder).as_posix(), ""))[:8]
            if rev or sha:
                return f"{rev}{sha}"
        except (OSError, json.JSONDecodeError, ValueError):
            pass
    st = onnx_path.stat()
    return f"{st.st_size:x}{st.st_mtime_ns % 0xFFFFFF:x}"


def onnx_hilos() -> int:
    """Hilos de ONNX: como mucho la mitad de los nucleos y nunca mas de 4, para no congelar el equipo."""
    return min(4, max(1, (os.cpu_count() or 4) // 2))


# Sesiones ONNX compartidas por todo el proceso, por ruta del modelo: aunque mem.py se cargue varias veces como
# modulo (evaluar.py, federacion, varios proyectos), cada modelo se carga una sola vez en memoria.
_ONNX_PROCESO: dict = sys.modules.setdefault("certeza_onnx_compartido", type(sys)("certeza_onnx_compartido")).__dict__ \
    .setdefault("sesiones", {})


def _load_onnx(folder: Path, onnx_rel: str, par: bool = False):
    """`par` (reranker): sesion de 1 hilo; rerank_pairs puntua hasta onnx_hilos() pares a la vez (mismo tope)."""
    mod_p = folder / onnx_rel
    tok_p = folder / "tokenizer.json"
    if not (mod_p.exists() and tok_p.exists()):
        return None
    key = str(mod_p.resolve())
    if key in _ONNX_PROCESO:
        return dict(_ONNX_PROCESO[key])  # copia: quien la recibe le anade sus umbrales
    import numpy as np  # type: ignore
    import onnxruntime as ort  # type: ignore
    from tokenizers import Tokenizer  # type: ignore

    tok = Tokenizer.from_file(str(tok_p))
    tok.enable_truncation(max_length=160)
    pad_id = tok.token_to_id("<pad>")
    tok.enable_padding(pad_id=1 if pad_id is None else pad_id, pad_token="<pad>")
    so = ort.SessionOptions()
    so.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    so.intra_op_num_threads = 1 if par else onnx_hilos()
    so.inter_op_num_threads = 1
    so.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    # Sin arena: con textos de longitud variable la arena crece hasta el maximo visto y no devuelve memoria.
    so.enable_cpu_mem_arena = False
    if ORT_MEMORIA_ON:
        so.enable_mem_pattern = False  # idea 17
        so.add_session_config_entry("session.disable_prepacking", "1")
    so.log_severity_level = 3
    sess = ort.InferenceSession(str(mod_p), sess_options=so, providers=["CPUExecutionProvider"])
    inputs = {i.name for i in sess.get_inputs()}
    _ONNX_PROCESO[key] = {"np": np, "tok": tok, "sess": sess, "has_tti": "token_type_ids" in inputs, "path": mod_p,
                          "par": onnx_hilos() if par else 1}
    return dict(_ONNX_PROCESO[key])


def _pick(cfg: dict, env: str, key: str, table: tuple, allow_idx: int | None) -> tuple | None:
    wanted = os.environ.get(env) or str(cfg.get(key) or "")
    if wanted.lower() in ("ninguno", "none", "off"):
        return None
    for spec in table:
        if wanted and spec[0] != wanted:
            continue
        if not wanted and allow_idx is not None and not spec[allow_idx]:
            continue
        if (MODELS_DIR / spec[0] / spec[1]).exists() and (MODELS_DIR / spec[0] / "tokenizer.json").exists():
            return spec
    return None


def _carga_huella(spec: tuple) -> str | None:
    """Huella de lo que decide si un modelo carga: sus archivos y las versiones de Python y librerias."""
    try:
        import importlib.metadata as md

        partes = [sys.version.split()[0], md.version("onnxruntime"), md.version("tokenizers")]
        carpeta = MODELS_DIR / spec[0]
        for f in (carpeta / spec[1], carpeta / "tokenizer.json"):
            f.stat()  # sin el modelo o el tokenizador no hay huella
        # Todos los archivos de la carpeta (pesos externos .onnx_data, configuraciones...), no solo esos dos.
        for f in sorted(x for x in carpeta.rglob("*") if x.is_file()):
            st = f.stat()
            partes.append(f"{f.relative_to(carpeta).as_posix()}={st.st_size}:{st.st_mtime_ns}")
    except Exception:
        return None
    return "|".join(partes)


def _cargas_path() -> Path:
    return MODELS_DIR / "cargas-verificadas.json"


def _carga_verificada(spec: tuple) -> bool:
    """`estado` no carga de nuevo (~1 s por modelo) lo que ya cargo bien con esta misma huella."""
    huella = _carga_huella(spec)
    try:
        return bool(huella) and json.loads(read_text(_cargas_path())).get(spec[0]) == huella
    except (OSError, ValueError, AttributeError):
        return False


def _anotar_carga(spec: tuple, ok: bool) -> None:
    try:
        datos = json.loads(read_text(_cargas_path())) if _cargas_path().exists() else {}
        if not isinstance(datos, dict):
            datos = {}
    except (OSError, ValueError):
        datos = {}
    huella = _carga_huella(spec) if ok else None
    if datos.get(spec[0]) == huella:
        return
    if huella:
        datos[spec[0]] = huella
    else:
        datos.pop(spec[0], None)
    try:
        write_atomic(_cargas_path(), json.dumps(datos, indent=1) + "\n")
    except OSError:
        pass


def get_semantic_ctx(cfg: dict | None = None) -> dict | None:
    cfg = cfg or {}
    if os.environ.get("MEM_NO_SEMANTIC") == "1":
        return None
    spec = _pick(cfg, "MEM_EMBEDDER", "embedder", SEM_MODELS, None)
    if spec is None:
        return None
    key = ("sem", spec[0])
    if key in _SEM_CACHE:
        return _SEM_CACHE[key]
    (folder, rel, tag, pooling, qp, pp, cand, confirm, strong, solo, margin, solo_z, lic) = spec
    if _worker_enabled() and (MODELS_DIR / folder / rel).is_file() and (MODELS_DIR / folder / "tokenizer.json").is_file():
        st = _ensure_worker()
        if st is not None:
            try:
                import numpy as np  # type: ignore

                base = {
                    "remote": True, "worker": st, "np": np, "name": folder, "rel": rel, "license": lic,
                    "pooling": pooling, "q_prefix": qp, "p_prefix": pp, "cand_sim": cand, "confirm_sim": confirm,
                    "strong_sim": strong, "solo_sim": solo, "solo_margin": margin, "solo_z": solo_z,
                    "key": f"{tag}u@{_model_fingerprint(MODELS_DIR / folder, MODELS_DIR / folder / rel)}",
                }
                _SEM_CACHE[key] = base
                return base
            except Exception:
                pass
    if _no_local_onnx():
        return None  # sin cachear: la siguiente consulta vuelve a probar el trabajador
    try:
        base = _load_onnx(MODELS_DIR / spec[0], spec[1])
        _LOAD_ERRORS.pop(spec[0], None)
    except Exception as exc:
        base = None
        _LOAD_ERRORS[spec[0]] = f"{type(exc).__name__}: {exc}"[:300]
    _anotar_carga(spec, base is not None)
    if base is not None:
        base.update({
            "name": folder, "rel": rel, "license": lic, "pooling": pooling, "q_prefix": qp, "p_prefix": pp,
            "cand_sim": cand, "confirm_sim": confirm, "strong_sim": strong, "solo_sim": solo,
            "solo_margin": margin, "solo_z": solo_z,
            "key": f"{tag}u@{_model_fingerprint(MODELS_DIR / folder, MODELS_DIR / folder / rel)}",
        })
    _SEM_CACHE[key] = base
    return base


def _umbrales_entorno(spec: tuple) -> tuple:
    """MEM_RER_HIGH, MEM_RER_MID y MEM_RER_GAP sustituyen los umbrales del reranker: solo para calibrarlos."""
    vals = list(spec)
    for i, k in ((2, "MEM_RER_HIGH"), (3, "MEM_RER_MID"), (4, "MEM_RER_GAP")):
        v = os.environ.get(k, "").strip()
        if v:
            vals[i] = float(v)
    return tuple(vals)


def get_reranker_ctx(cfg: dict | None = None) -> dict | None:
    cfg = cfg or {}
    if os.environ.get("MEM_NO_SEMANTIC") == "1" or os.environ.get("MEM_NO_RERANK") == "1":
        return None
    spec = _pick(cfg, "MEM_RERANKER", "reranker", RERANK_MODELS, 6)
    if spec is None:
        return None
    spec = _umbrales_entorno(spec)
    key = ("rer", spec[0])
    if key in _SEM_CACHE:
        return _SEM_CACHE[key]
    if _worker_enabled() and (MODELS_DIR / spec[0] / spec[1]).is_file() and (MODELS_DIR / spec[0] / "tokenizer.json").is_file():
        st = _ensure_worker()
        if st is not None:
            base = {
                "remote": True, "worker": st, "name": spec[0], "rel": spec[1],
                "high": spec[2], "mid": spec[3], "gap": spec[4], "license": spec[5],
            }
            _SEM_CACHE[key] = base
            return base
    if _no_local_onnx():
        return None
    try:
        base = _load_onnx(MODELS_DIR / spec[0], spec[1], par=RERANK_PARALELO)
        _LOAD_ERRORS.pop(spec[0], None)
    except Exception as exc:
        base = None
        _LOAD_ERRORS[spec[0]] = f"{type(exc).__name__}: {exc}"[:300]
    _anotar_carga(spec, base is not None)
    if base is not None:
        base.update({
            "name": spec[0], "rel": spec[1], "high": spec[2], "mid": spec[3], "gap": spec[4], "license": spec[5],
        })
    _SEM_CACHE[key] = base
    return base


def _perfilado(fn, clave: str):
    """Solo con TRAZA: suma los ms y los elementos de cada llamada al modelo en _PERFIL."""
    def envuelta(ctx, items, *a, **k):
        if not TRAZA:
            return fn(ctx, items, *a, **k)
        t0 = time.perf_counter()
        try:
            return fn(ctx, items, *a, **k)
        finally:
            _PERFIL[f"{clave}_ms"] = round(_PERFIL.get(f"{clave}_ms", 0.0) + (time.perf_counter() - t0) * 1000.0, 1)
            _PERFIL[f"{clave}_n"] = _PERFIL.get(f"{clave}_n", 0) + len(items)
    return envuelta


def embed_texts(ctx: dict, texts: list[str], batch_size: int = 1):
    """Un texto por llamada: los modelos INT8 cuantizan sobre todo el lote y el vector de un texto
    cambiaria segun con cuales vaya. Uno a uno es determinista."""
    np = ctx["np"]
    if not texts:
        return np.zeros((0, 1), dtype=np.float32)
    if ctx.get("remote"):
        resp = _remote_call(ctx, {"op": "embed", "model": ctx["name"], "rel": ctx["rel"],
                                  "pooling": ctx["pooling"], "texts": texts, "batch_size": batch_size})
        if resp:
            return np.array(resp["vectors"], dtype=np.float32)
        # Fallback transparente en proceso si el worker fallo y no vuelve (fuera del perfil MCP)
        local = _load_onnx(MODELS_DIR / ctx["name"], ctx["rel"])
        if local is None:
            raise SemanticUnavailable("modelo no disponible")
        ctx.update(local)
        ctx["remote"] = False
    out = []
    for i in range(0, len(texts), batch_size):
        encs = ctx["tok"].encode_batch(texts[i:i + batch_size])
        ids = np.array([e.ids for e in encs], dtype=np.int64)
        mask = np.array([e.attention_mask for e in encs], dtype=np.int64)
        feed = {"input_ids": ids, "attention_mask": mask}
        if ctx["has_tti"]:
            feed["token_type_ids"] = np.zeros_like(ids)
        outs = ctx["sess"].run(None, feed)
        if ctx["pooling"] == "sent":
            pooled = outs[1] if (len(outs) > 1 and outs[1].ndim == 2) else outs[0][:, 0, :]
        else:
            m = mask[..., None].astype(np.float32)
            pooled = (outs[0] * m).sum(axis=1) / np.clip(m.sum(axis=1), 1e-9, None)
        norms = np.linalg.norm(pooled, axis=1, keepdims=True)
        out.append((pooled / np.clip(norms, 1e-9, None)).astype(np.float32))
    return np.vstack(out) if out else np.zeros((0, 1), dtype=np.float32)


def rerank_pairs(ctx: dict, pairs: list[tuple[str, str]]) -> list[float]:
    """Puntua cada par por separado (determinista; ver embed_texts). Idea 14: la nota de un par ya puntuado con el
    mismo modelo sale de la cache (misma nota, sin pasar por ONNX). La cache vive en el contexto del modelo: otro
    modelo, o el mismo recargado, empieza vacio."""
    if not pairs:
        return []
    if not CACHE_ON:
        return _rerank_pairs(ctx, pairs)
    cache = ctx.setdefault("_cache_pares", collections.OrderedDict())
    claves = [(q, t) for q, t in pairs]
    faltan = [i for i, k in enumerate(claves) if k not in cache]
    for i, nota in zip(faltan, _rerank_pairs(ctx, [pairs[i] for i in faltan]) if faltan else []):
        cache[claves[i]] = nota
    out = []
    for k in claves:
        cache.move_to_end(k)
        out.append(cache[k])
    while len(cache) > CACHE_PARES_MAX:
        cache.popitem(last=False)
    return out


def _rerank_pairs(ctx: dict, pairs: list[tuple[str, str]]) -> list[float]:
    if not pairs:
        return []
    if ctx.get("remote"):
        resp = _remote_call(ctx, {"op": "rerank", "model": ctx["name"], "rel": ctx["rel"],
                                  "pairs": [list(p) for p in pairs]})
        if resp:
            return [float(x) for x in resp["scores"]]
        local = _load_onnx(MODELS_DIR / ctx["name"], ctx["rel"], par=RERANK_PARALELO)
        if local is None:
            raise SemanticUnavailable("modelo no disponible")
        ctx.update(local)
        ctx["remote"] = False
    np = ctx["np"]
    feeds = []
    for pair in pairs:
        e = ctx["tok"].encode(*pair)
        feed = {"input_ids": np.array([e.ids], dtype=np.int64),
                "attention_mask": np.array([e.attention_mask], dtype=np.int64)}
        if ctx["has_tti"]:
            feed["token_type_ids"] = np.array([e.type_ids], dtype=np.int64)
        feeds.append(feed)

    def nota(feed: dict) -> float:
        return float(ctx["sess"].run(None, feed)[0].reshape(-1)[0])

    par = min(ctx.get("par", 1), len(feeds))
    if par > 1:
        # Cada par se puntua solo (mismo calculo que en serie: determinista); ONNX suelta el GIL al ejecutar.
        return list(_pool_rerank(par).map(nota, feeds))
    return [nota(f) for f in feeds]


_POOL_RERANK: dict = {}


def _pool_rerank(n: int):
    if n not in _POOL_RERANK:
        from concurrent.futures import ThreadPoolExecutor

        _POOL_RERANK[n] = ThreadPoolExecutor(max_workers=n, thread_name_prefix="certeza-rerank")
    return _POOL_RERANK[n]


embed_texts = _perfilado(embed_texts, "emb")
_rerank_pairs = _perfilado(_rerank_pairs, "rer")


def semantic_selftest(cfg: dict | None = None) -> dict:
    """Inferencia minima para comprobar que los modelos instalados funcionan."""
    out = {"embedder": None, "reranker": None, "errores": []}
    _SEM_CACHE.clear()
    _LOAD_ERRORS.clear()
    prev_nw = os.environ.get("MEM_NO_WORKER")
    os.environ["MEM_NO_WORKER"] = "1"
    try:
        sem = get_semantic_ctx(cfg)
        if sem is not None:
            try:
                v = embed_texts(sem, [sem["q_prefix"] + "prueba de memoria"])
                out["embedder"] = {"modelo": sem["name"], "dim": int(v.shape[1]), "licencia": sem["license"]}
            except Exception as exc:
                out["errores"].append(f"embedder: {exc}")
        rer = get_reranker_ctx(cfg)
        if rer is not None:
            try:
                s = rerank_pairs(rer, [("prueba", "esto es una prueba")])
                out["reranker"] = {"modelo": rer["name"], "logit": round(s[0], 3), "licencia": rer["license"]}
            except Exception as exc:
                out["errores"].append(f"reranker: {exc}")
        out["errores"] += [f"{modelo} no carga: {err}" for modelo, err in _LOAD_ERRORS.items()]
        return out
    finally:
        if prev_nw is None:
            os.environ.pop("MEM_NO_WORKER", None)
        else:
            os.environ["MEM_NO_WORKER"] = prev_nw


def _vec_key(sem: dict) -> str:
    """Huella de los vectores: modelo y parametros del troceo. Si cambia cualquiera, se recalculan."""
    return f"{sem['key']}/{SEM_CHUNK_VERSION}-{SEM_CHUNK_CHARS}-{SEM_CHUNK_OVERLAP}-{SEM_PREFIX_CHARS}"


_SQL_PENDIENTES = ("FROM docs d LEFT JOIN docs_vec v ON v.id = d.id AND v.ord = 0 "
                   "WHERE d.sem_ok = 1 AND (v.text_hash IS NULL OR v.text_hash != ? || ':' || d.sem_hash)")


def _vectores_pendientes(conn: sqlite3.Connection, key: str) -> int:
    return conn.execute(f"SELECT COUNT(*) {_SQL_PENDIENTES}", (key,)).fetchone()[0]


def _ensure_vectors(conn: sqlite3.Connection, sem: dict) -> int:
    key = _vec_key(sem)
    stale = conn.execute(
        f"SELECT d.id, d.title, d.description, d.section, d.body, d.sem_hash {_SQL_PENDIENTES}", (key,)
    ).fetchall()
    if not stale:
        return 0
    np = sem["np"]
    conn.execute("DELETE FROM docs_vec WHERE substr(text_hash, 1, ?) != ?", (len(key) + 1, key + ":"))
    # Por lotes de ~64 trozos, cada uno en su transaccion: si el primer indexado de un proyecto grande se
    # corta (tiempo maximo del agente), lo ya calculado queda guardado y la siguiente consulta sigue.
    batch: list[tuple] = []

    def flush() -> None:
        if not batch:
            return
        vecs = embed_texts(sem, [sem["p_prefix"] + t for _, _, _, t in batch])
        ids = sorted({b[0] for b in batch})
        conn.execute("BEGIN IMMEDIATE")
        try:
            conn.executemany("DELETE FROM docs_vec WHERE id = ?", [(i,) for i in ids])
            conn.executemany("INSERT INTO docs_vec (id, ord, text_hash, vec) VALUES (?,?,?,?)",
                             [(b[0], b[1], b[2], np.asarray(v, dtype=np.float16).tobytes()) for b, v in zip(batch, vecs)])
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise
        batch.clear()

    for r in stale:
        texts = chunk_texts(r[1], r[2], r[3], r[4]) or [r[1] or r[0]]
        if len(batch) + len(texts) > 64:
            flush()
        batch.extend((r[0], k, f"{key}:{r[5]}", t) for k, t in enumerate(texts))
    flush()
    return len(stale)


VEC_CACHE_PROYECTOS = 4  # matrices de vectores en memoria a la vez (un servidor MCP o la federacion alternan proyectos)
# Tope de bytes de toda la cache (matrices float32 y texto de los candidatos). MEM_VEC_CACHE_MB lo cambia: un servidor
# con muchos espacios sube VEC_CACHE_PROYECTOS y limita la RAM por aqui. La entrada en uso nunca se expulsa.
VEC_CACHE_BYTES = 1024 * 1024 * 1024
_VEC_LOCK = threading.Lock()


def _vec_cache_bytes() -> int:
    mb = os.environ.get("MEM_VEC_CACHE_MB", "").strip()
    try:
        return int(float(mb) * 1024 * 1024) if mb else VEC_CACHE_BYTES
    except ValueError:
        return VEC_CACHE_BYTES


def _cands_bytes(cands: list, mat) -> int:
    n = 0 if mat is None else int(mat.nbytes)
    vistos: set = set()
    for c in cands:
        if id(c) not in vistos:  # los trozos de una seccion comparten el mismo dict
            vistos.add(id(c))
            n += 200 + sum(len(v) for v in c.values() if isinstance(v, str))
    return n


def _recortar_vec_cache() -> None:
    """Expulsa las entradas mas antiguas hasta caber en VEC_CACHE_PROYECTOS y en el tope de bytes."""
    tope = _vec_cache_bytes()

    def total() -> int:
        return sum(v[2] for e in _VEC_CACHE.values() for k, v in e.items() if isinstance(k, bool))

    while len(_VEC_CACHE) > 1 and (len(_VEC_CACHE) > VEC_CACHE_PROYECTOS or total() > tope):
        _VEC_CACHE.pop(next(iter(_VEC_CACHE)))


def _vector_matrix(ctx: "Ctx", sem: dict, include_overturned: bool):
    # Una entrada por base (las ultimas usadas). La clave lleva la db_key y el id aleatorio propio de la base: dos bases
    # con la misma db_key y la misma generacion nunca comparten candidatos. Con la misma generacion y el mismo modelo,
    # los vectores ya se comprobaron: no se recorre la tabla otra vez en cada consulta.
    # Con ctx.indexar_vectores = False (servidor) la consulta no calcula vectores pendientes: usa los que hay y se
    # vuelve a mirar mientras queden pendientes, porque los calcula el paso de escritura sin cambiar la generacion.
    key = _vec_key(sem)
    dbid, gen = _db_ident(ctx.conn)
    ck = (str(ctx.db_path), dbid)
    with _VEC_LOCK:
        ent = _VEC_CACHE.pop(ck, None)
    if ent is None or ent["gen"] != gen or ent["key"] != key or ent.get("pendientes"):
        if getattr(ctx, "indexar_vectores", True):
            _ensure_vectors(ctx.conn, sem)
            pend = 0
        else:
            pend = _vectores_pendientes(ctx.conn, key)
        if ent is None or ent["gen"] != gen or ent["key"] != key or ent.get("pendientes") != pend:
            ent = {"gen": gen, "key": key, "pendientes": pend}
    if include_overturned not in ent:
        cands, mat = _vector_rows(ctx, sem, key, include_overturned)
        ent[include_overturned] = (cands, mat, _cands_bytes(cands, mat))
    with _VEC_LOCK:
        _VEC_CACHE[ck] = ent
        _recortar_vec_cache()
    return ent[include_overturned][:2]


def _vector_rows(ctx: "Ctx", sem: dict, key: str, include_overturned: bool):
    status = "" if include_overturned else "AND d.status != 'overturned'"
    rows = ctx.conn.execute(
        f"SELECT v.id, v.vec FROM docs d JOIN docs_vec v ON v.id = d.id "
        f"WHERE d.sem_ok = 1 AND v.text_hash = ? || ':' || d.sem_hash {status} ORDER BY d.id, v.ord",
        (key,),
    ).fetchall()
    np = sem["np"]
    if rows:
        # Una fila por trozo; los trozos de una misma seccion comparten el mismo dict (ord = orden de aparicion).
        # Los campos de cada seccion se leen una sola vez, no una por trozo.
        by_id = {r[0]: _row_to_cand(r) for r in ctx.conn.execute(
            f"SELECT {DOC_SELECT} FROM docs d WHERE d.sem_ok = 1 {status}")}
        rows = [r for r in rows if r[0] in by_id]
        mat = np.vstack([np.frombuffer(r[1], dtype=np.float16) for r in rows]).astype(np.float32)
        cands = [by_id[r[0]] for r in rows]
    else:
        mat, cands = None, []
    return cands, mat


