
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
    """Hilos de ONNX: MEM_ONNX_THREADS si esta fijada; si no, como mucho la mitad de los nucleos y nunca mas de 4."""
    raw = os.environ.get("MEM_ONNX_THREADS", "").strip()
    if raw:
        try:
            return max(1, int(raw))
        except ValueError:
            pass
    return min(4, max(1, (os.cpu_count() or 4) // 2))


# Sesiones ONNX compartidas por todo el proceso, por ruta del modelo: aunque mem.py se cargue varias veces como
# modulo (evaluar.py, federacion, varios proyectos), cada modelo se carga una sola vez en memoria.
_ONNX_PROCESO: dict = sys.modules.setdefault("certeza_onnx_compartido", type(sys)("certeza_onnx_compartido")).__dict__ \
    .setdefault("sesiones", {})
_TOK_PROCESO: dict = sys.modules["certeza_onnx_compartido"].__dict__.setdefault("tokenizers", {})
import _thread as _tok_thread  # noqa: E402
_TOK_LOCK = _tok_thread.allocate_lock()


class _FastEnc:
    __slots__ = ("ids", "attention_mask", "type_ids")

    def __init__(self, ids: list[int], mask: list[int], tti: list[int]):
        self.ids = ids
        self.attention_mask = mask
        self.type_ids = tti


class _CompactUnigramTokenizer:
    """Tokenizador SentencePiece Unigram Viterbi compacto (~35 MB y ~130 ms frente a ~265 MB y ~880 ms de HF
    tokenizers), compartido entre embedder y reranker cuando comparten vocabulario (XLM-RoBERTa)."""

    def __init__(self, vocab: dict[str, int], scores, max_piece_len: int,
                 unk_id: int = 3, bos_id: int = 0, eos_id: int = 2, pad_id: int = 1, max_length: int = 160):
        self.vocab = vocab
        self.scores = scores
        self.max_piece_len = max_piece_len
        self.unk_id = unk_id
        self.bos_id = bos_id
        self.eos_id = eos_id
        self.pad_id = pad_id
        self.max_length = max_length
        min_s = min((s for s in scores if s < 0.0), default=-15.0)
        self.unk_score = min_s - 10.0
        self._word_cache: dict[str, list[int]] = {}

    def enable_truncation(self, max_length: int = 160) -> None:
        self.max_length = max_length

    def enable_padding(self, pad_id: int = 1, pad_token: str = "<pad>") -> None:
        self.pad_id = pad_id

    def token_to_id(self, tok: str):
        return self.vocab.get(tok)

    def _encode_word(self, word: str) -> list[int]:
        cached = self._word_cache.get(word)
        if cached is not None:
            return cached
        s = "\u2581" + word
        n = len(s)
        vocab = self.vocab
        scores = self.scores
        max_l = self.max_piece_len
        unk_id = self.unk_id
        unk_score = self.unk_score
        best_score = [-1e30] * (n + 1)
        best_prev = [0] * (n + 1)
        best_id = [unk_id] * (n + 1)
        best_score[0] = 0.0
        for i in range(n):
            base = best_score[i]
            if base <= -1e29:
                continue
            end_lim = n if i + max_l > n else i + max_l
            matched = False
            for j in range(i + 1, end_lim + 1):
                tid = vocab.get(s[i:j])
                if tid is not None:
                    sc = base + scores[tid]
                    if sc > best_score[j]:
                        best_score[j] = sc
                        best_prev[j] = i
                        best_id[j] = tid
                    if j == i + 1:
                        matched = True
            if not matched:
                sc = base + unk_score
                if sc > best_score[i + 1]:
                    best_score[i + 1] = sc
                    best_prev[i + 1] = i
                    best_id[i + 1] = unk_id
        rev: list[int] = []
        pos = n
        while pos > 0:
            tid = best_id[pos]
            if tid != unk_id or not rev or rev[-1] != unk_id:
                rev.append(tid)
            pos = best_prev[pos]
        rev.reverse()
        if len(self._word_cache) < 8192:
            self._word_cache[word] = rev
        return rev

    def _encode_text(self, text: str) -> list[int]:
        if not text:
            return []
        if not text.isascii():
            import unicodedata

            text = unicodedata.normalize("NFKC", text)
        ids: list[int] = []
        for w in text.split():
            ids.extend(self._encode_word(w))
        return ids

    def encode(self, a: str, b: str | None = None) -> _FastEnc:
        ia = self._encode_text(a)
        if b is None:
            lim = self.max_length - 2
            if len(ia) > lim:
                ia = ia[:lim]
            ids = [self.bos_id] + ia + [self.eos_id]
        else:
            ib = self._encode_text(b)
            lim = self.max_length - 4
            excess = len(ia) + len(ib) - lim
            if excess > 0:
                la, lb = len(ia), len(ib)
                while excess > 0:
                    if la > lb:
                        la -= 1
                    else:
                        lb -= 1
                    excess -= 1
                ia = ia[:la]
                ib = ib[:lb]
            ids = [self.bos_id] + ia + [self.eos_id, self.eos_id] + ib + [self.eos_id]
        n = len(ids)
        return _FastEnc(ids, [1] * n, [0] * n)

    def encode_batch(self, items) -> list[_FastEnc]:
        encs = [self.encode(*x) if isinstance(x, tuple) else self.encode(x) for x in items]
        if len(encs) <= 1:
            return encs
        ml = max(len(e.ids) for e in encs)
        for e in encs:
            pad = ml - len(e.ids)
            if pad > 0:
                e.ids = e.ids + [self.pad_id] * pad
                e.attention_mask = e.attention_mask + [0] * pad
                e.type_ids = e.type_ids + [0] * pad
        return encs


def _es_unigram_xlmr(data: dict) -> tuple[int, int, int, int] | None:
    """Devuelve (unk_id, bos_id, eos_id, pad_id) si tokenizer.json es Unigram XLM-R estandar; si no, None."""
    mod = data.get("model") or {}
    if mod.get("type") != "Unigram" or mod.get("byte_fallback"):
        return None
    pre = data.get("pre_tokenizer") or {}
    pts = pre.get("pretokenizers") if pre.get("type") == "Sequence" else [pre]
    if not (isinstance(pts, list) and len(pts) == 2 and pts[0].get("type") == "WhitespaceSplit"
            and pts[1].get("type") == "Metaspace" and pts[1].get("replacement") == "\u2581"
            and pts[1].get("prepend_scheme", "always") == "always"):
        return None
    pp = data.get("post_processor") or {}
    if pp.get("type") != "TemplateProcessing":
        return None
    single = pp.get("single") or []
    pair = pp.get("pair") or []
    if len(single) != 3 or len(pair) != 6:
        return None
    if not (single[0].get("SpecialToken", {}).get("id") == "<s>" and single[2].get("SpecialToken", {}).get("id") == "</s>"
            and pair[0].get("SpecialToken", {}).get("id") == "<s>" and pair[2].get("SpecialToken", {}).get("id") == "</s>"
            and pair[3].get("SpecialToken", {}).get("id") == "</s>" and pair[5].get("SpecialToken", {}).get("id") == "</s>"):
        return None
    sp = pp.get("special_tokens") or {}
    bos_ids = (sp.get("<s>") or {}).get("ids") or []
    eos_ids = (sp.get("</s>") or {}).get("ids") or []
    if not bos_ids or not eos_ids:
        return None
    unk_id = int(mod.get("unk_id", 3))
    vlist = mod.get("vocab") or []
    pad_id = next((i for i, (p, _) in enumerate(vlist[:32]) if p == "<pad>"), 1)
    return unk_id, int(bos_ids[0]), int(eos_ids[0]), pad_id


def _load_tokenizer(tok_p: Path, max_length: int = 160):
    """Carga tokenizador compacto compartido para modelos Unigram XLM-R (con cache binaria en .tok-cache);
    cualquier otro tipo cae limpiamente a `tokenizers.Tokenizer.from_file`. Embedder (160) y reranker (128)
    comparten el mismo diccionario vocab/scores en memoria sin duplicar RAM."""
    import array
    import marshal

    st = tok_p.stat()
    cache_dir = MODELS_DIR / ".tok-cache"
    ref_p = cache_dir / f"{tok_p.parent.name}-{st.st_size}-{st.st_mtime_ns}.ref"
    if os.environ.get("MEM_NO_FAST_TOK") != "1":
        with _TOK_LOCK:
            try:
                vid = ref_p.read_text(encoding="utf-8").strip() if ref_p.is_file() else ""
                if vid == "FALLBACK":
                    vid = ""
                elif vid:
                    ck = (vid, max_length)
                    if ck in _TOK_PROCESO:
                        return _TOK_PROCESO[ck]
                    base_k = ("_base", vid)
                    if base_k in _TOK_PROCESO:
                        vmap, scores, max_l, unk_id, bos_id, eos_id, pad_id = _TOK_PROCESO[base_k]
                        tok = _CompactUnigramTokenizer(vmap, scores, max_l, unk_id, bos_id, eos_id, pad_id, max_length)
                        _TOK_PROCESO[ck] = tok
                        return tok
                    bin_p = cache_dir / f"{vid}.bin"
                    if bin_p.is_file():
                        vmap, sc_bytes, max_l, unk_id, bos_id, eos_id, pad_id = marshal.loads(bin_p.read_bytes())
                        scores = array.array("f")
                        scores.frombytes(sc_bytes)
                        _TOK_PROCESO[base_k] = (vmap, scores, max_l, unk_id, bos_id, eos_id, pad_id)
                        tok = _CompactUnigramTokenizer(vmap, scores, max_l, unk_id, bos_id, eos_id, pad_id, max_length)
                        _TOK_PROCESO[ck] = tok
                        return tok
                if not ref_p.is_file():
                    data = json.loads(tok_p.read_text(encoding="utf-8"))
                    meta_u = _es_unigram_xlmr(data)
                    cache_dir.mkdir(parents=True, exist_ok=True)
                    if meta_u is None:
                        ref_p.write_text("FALLBACK", encoding="utf-8")
                    else:
                        import hashlib

                        unk_id, bos_id, eos_id, pad_id = meta_u
                        vlist = data["model"]["vocab"]
                        vmap = {piece: idx for idx, (piece, _sc) in enumerate(vlist)}
                        scores = array.array("f", (float(sc) for _p, sc in vlist))
                        max_l = max((len(p) for p in vmap), default=1)
                        sc_bytes = scores.tobytes()
                        payload = marshal.dumps((vmap, sc_bytes, max_l, unk_id, bos_id, eos_id, pad_id))
                        vid = hashlib.sha256(payload).hexdigest()[:16]
                        bin_p = cache_dir / f"{vid}.bin"
                        if not bin_p.is_file():
                            tmp_b = bin_p.with_name(f".{bin_p.name}.{os.getpid()}.tmp")
                            tmp_b.write_bytes(payload)
                            _replace_retry(tmp_b, bin_p)
                        tmp_r = ref_p.with_name(f".{ref_p.name}.{os.getpid()}.tmp")
                        tmp_r.write_text(vid, encoding="utf-8")
                        _replace_retry(tmp_r, ref_p)
                        base_k = ("_base", vid)
                        _TOK_PROCESO.setdefault(base_k, (vmap, scores, max_l, unk_id, bos_id, eos_id, pad_id))
                        vmap, scores, max_l, unk_id, bos_id, eos_id, pad_id = _TOK_PROCESO[base_k]
                        ck = (vid, max_length)
                        tok = _TOK_PROCESO.get(ck) or _CompactUnigramTokenizer(
                            vmap, scores, max_l, unk_id, bos_id, eos_id, pad_id, max_length)
                        _TOK_PROCESO[ck] = tok
                        return tok
            except Exception:
                pass
    from tokenizers import Tokenizer  # type: ignore

    tok = Tokenizer.from_file(str(tok_p))
    tok.enable_truncation(max_length=max_length)
    pad_id = tok.token_to_id("<pad>")
    tok.enable_padding(pad_id=1 if pad_id is None else pad_id, pad_token="<pad>")
    return tok


def _pb_varint(v: int) -> bytes:
    out = bytearray()
    while True:
        b = v & 0x7F
        v >>= 7
        if v:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def _pb_ld(field: int, payload: bytes) -> bytes:
    return _pb_varint((field << 3) | 2) + _pb_varint(len(payload)) + payload


def _pb_kv(k: str, v: str) -> bytes:
    return _pb_ld(1, k.encode("utf-8")) + _pb_ld(2, v.encode("utf-8"))


def _pb_iter(buf, start: int = 0, end: int | None = None):
    if end is None:
        end = len(buf)
    pos = start
    while pos < end:
        fs = pos
        tag = shift = 0
        while True:
            b = buf[pos]
            pos += 1
            tag |= (b & 0x7F) << shift
            if not (b & 0x80):
                break
            shift += 7
        f, w = tag >> 3, tag & 7
        if w == 0:
            val = shift = 0
            while True:
                b = buf[pos]
                pos += 1
                val |= (b & 0x7F) << shift
                if not (b & 0x80):
                    break
                shift += 7
            yield f, w, fs, pos, val
        elif w == 1:
            pos += 8
            yield f, w, fs, pos, None
        elif w == 2:
            ln = shift = 0
            while True:
                b = buf[pos]
                pos += 1
                ln |= (b & 0x7F) << shift
                if not (b & 0x80):
                    break
                shift += 7
            ep = pos + ln
            yield f, w, fs, ep, (pos, ep)
            pos = ep
        elif w == 5:
            pos += 4
            yield f, w, fs, pos, None
        else:
            raise ValueError(f"protobuf wire invalido: {w}")


def _indexar_tensores_onnx(orig_p: Path, min_bytes: int = 65536) -> dict[tuple[bytes, int], int]:
    """Indexa los tensores raw_data >= min_bytes de un ONNX original por (sha256, len) -> offset."""
    import hashlib

    raw = orig_p.read_bytes()
    mv = memoryview(raw)
    idx: dict[tuple[bytes, int], int] = {}
    for f, w, _fs, _fe, v in _pb_iter(mv, 0, len(mv)):
        if f == 7 and w == 2:
            for gf, gw, _gfs, _gfe, gv in _pb_iter(mv, v[0], v[1]):
                if gf == 5 and gw == 2:
                    for tf, tw, _tfs, _tfe, tv in _pb_iter(mv, gv[0], gv[1]):
                        if tf == 9 and tw == 2 and (tv[1] - tv[0]) >= min_bytes:
                            ln = tv[1] - tv[0]
                            idx[(hashlib.sha256(mv[tv[0]:tv[1]]).digest(), ln)] = tv[0]
    return idx


def _externalize_onnx(src: Path, dst_onnx: Path, min_bytes: int = 65536,
                      orig_onnx: Path | None = None, orig_loc: str = "") -> bool:
    """Convierte un grafo ONNX optimizado a External Data (mmap en ORT, salida bit-exacta).
    Si se pasan `orig_onnx` y `orig_loc`, cualquier tensor identico byte-a-byte al modelo original
    se referencia directamente en `orig_loc` por (offset, length) sin duplicar ningun byte en disco."""
    import hashlib

    data = src.read_bytes()
    mv = memoryview(data)
    orig_idx = _indexar_tensores_onnx(orig_onnx, min_bytes) if (orig_onnx and orig_loc and orig_onnx.is_file()) else {}
    ext_name = dst_onnx.name + ".data"
    ext_path = dst_onnx.with_name(ext_name)
    tmp_onnx = dst_onnx.with_name(f".{dst_onnx.name}.{os.getpid()}.tmp")
    tmp_data = dst_onnx.with_name(f".{ext_name}.{os.getpid()}.tmp")
    chunks: list = []
    offset = 0
    n_ext = 0

    def _rw_tensor(ts: int, te: int) -> bytes:
        nonlocal offset, n_ext
        raw_span = None
        is_ext = False
        for f, w, _fs, _fe, v in _pb_iter(mv, ts, te):
            if f == 9 and w == 2:
                raw_span = v
            elif f == 14 and w == 0 and v == 1:
                is_ext = True
        if is_ext or raw_span is None or (raw_span[1] - raw_span[0]) < min_bytes:
            return bytes(mv[ts:te])
        ln = raw_span[1] - raw_span[0]
        loc = ext_name
        off = -1
        if orig_idx:
            h = hashlib.sha256(mv[raw_span[0]:raw_span[1]]).digest()
            hit = orig_idx.get((h, ln))
            if hit is not None:
                loc = orig_loc
                off = hit
        if off < 0:
            pad = (-offset) & 4095
            if pad:
                chunks.append(b"\x00" * pad)
                offset += pad
            off = offset
            chunks.append(mv[raw_span[0]:raw_span[1]])
            offset += ln
        n_ext += 1
        out = bytearray()
        for f, _w, fs, fe, _v in _pb_iter(mv, ts, te):
            if f not in (9, 13, 14):
                out.extend(mv[fs:fe])
        out.extend(_pb_varint((14 << 3) | 0) + _pb_varint(1))
        out.extend(_pb_ld(13, _pb_kv("location", loc)))
        out.extend(_pb_ld(13, _pb_kv("offset", str(off))))
        out.extend(_pb_ld(13, _pb_kv("length", str(ln))))
        return bytes(out)

    model_out = bytearray()
    for f, w, fs, fe, v in _pb_iter(mv, 0, len(mv)):
        if f == 7 and w == 2:
            g_out = bytearray()
            for gf, gw, gfs, gfe, gv in _pb_iter(mv, v[0], v[1]):
                if gf == 5 and gw == 2:
                    g_out.extend(_pb_ld(5, _rw_tensor(gv[0], gv[1])))
                else:
                    g_out.extend(mv[gfs:gfe])
            model_out.extend(_pb_ld(7, bytes(g_out)))
        else:
            model_out.extend(mv[fs:fe])
    if not n_ext:
        return False
    try:
        dst_onnx.parent.mkdir(parents=True, exist_ok=True)
        if chunks:
            with open(tmp_data, "wb") as fh:
                for ch in chunks:
                    fh.write(ch)
            _replace_retry(tmp_data, ext_path)
        else:
            ext_path.unlink(missing_ok=True)
        tmp_onnx.write_bytes(model_out)
        _replace_retry(tmp_onnx, dst_onnx)
        return True
    except Exception:
        tmp_data.unlink(missing_ok=True)
        tmp_onnx.unlink(missing_ok=True)
        return False


_OPT_GC_HECHO = False


def _opt_onnx_path(mod_p: Path, ort_ver: str) -> Path | None:
    """Ruta en MODELS_DIR del grafo pre-optimizado zero-copy (.opt-<tag>.zc.onnx, 0.0 diff).
    Vive en MODELS_DIR para referenciar <modelo>/<rel> hacia abajo sin '..' ni duplicar pesos."""
    if os.environ.get("MEM_NO_OPT_CACHE") == "1":
        return None
    try:
        st = mod_p.stat()
        rel_dir = mod_p.relative_to(MODELS_DIR).parts[0]
        tag = re.sub(r"[^A-Za-z0-9_.-]+", "_", f"{rel_dir}-{ort_ver}-{st.st_size}-{st.st_mtime_ns}")
        return MODELS_DIR / f".opt-cache-{tag}.zc.onnx"
    except (OSError, ValueError):
        return None


def _limpiar_opt_cache(ort_ver: str) -> None:
    """GC seguro de artefactos obsoletos en .opt-cache/ y .opt-*.zc.onnx viejos. Nunca toca modelos ni .tmp recientes."""
    global _OPT_GC_HECHO
    if _OPT_GC_HECHO or not MODELS_DIR.is_dir():
        return
    _OPT_GC_HECHO = True
    ahora = time.time()
    # 1. Limpiar .opt-cache/ legado (emb.opt.onnx, rer.opt.onnx y .ext.onnx[.data] ya sustituidos por zero-copy).
    opt_dir = MODELS_DIR / ".opt-cache"
    if opt_dir.is_dir():
        try:
            with os.scandir(opt_dir) as it:
                for e in it:
                    if not e.is_file():
                        continue
                    if e.name.endswith(".tmp"):
                        try:
                            if ahora - e.stat().st_mtime < 300:
                                continue
                        except OSError:
                            continue
                    if e.name.endswith((".onnx", ".onnx.data", ".tmp")):
                        try:
                            os.unlink(e.path)
                        except OSError:
                            pass
        except OSError:
            pass
    # 2. En MODELS_DIR, conservar solo los .opt-<tag>.zc.onnx[.data] de modelos presentes y ort_ver actual.
    valid_prefixes: set[str] = set()
    for table in (SEM_MODELS, RERANK_MODELS):
        for spec in table:
            mp = MODELS_DIR / spec[0] / spec[1]
            p = _opt_onnx_path(mp, ort_ver) if mp.is_file() else None
            if p is not None:
                valid_prefixes.add(p.name)
                valid_prefixes.add(p.name + ".data")
    try:
        with os.scandir(MODELS_DIR) as it:
            for e in it:
                if not e.is_file() or not e.name.startswith(".opt-"):
                    continue
                if e.name.endswith(".tmp"):
                    try:
                        if ahora - e.stat().st_mtime < 300:
                            continue
                    except OSError:
                        continue
                if e.name not in valid_prefixes and e.name.endswith((".zc.onnx", ".zc.onnx.data", ".tmp")):
                    try:
                        os.unlink(e.path)
                    except OSError:
                        pass
    except OSError:
        pass


def _embed_hilos() -> int:
    """Hilos para lotes del embedder: respeta MEM_ONNX_THREADS; en worker con intra_op=4 usa 6 hilos
    (~58 tr/s en bulk y ~42 ms en 1 texto), en local usa onnx_hilos() (4) para mantener la RAM pico acotada."""
    if os.environ.get("MEM_ONNX_THREADS", "").strip():
        return onnx_hilos()
    if os.environ.get("MEM_IS_WORKER") == "1":
        nc = os.cpu_count() or 4
        if nc >= 8:
            return 6
        return max(onnx_hilos(), nc // 2)
    return onnx_hilos()


def _rerank_hilos() -> int:
    """Hilos para pares del reranker: respeta MEM_ONNX_THREADS; en worker con >= 10 nucleos usa 5 para que los
    5 pares de fase 1 (RERANK_PODA_TOP + 1 ancla) corran en 1 sola oleada con 0.0 diff; en local usa onnx_hilos()."""
    if os.environ.get("MEM_ONNX_THREADS", "").strip():
        return onnx_hilos()
    if os.environ.get("MEM_IS_WORKER") == "1" and (os.cpu_count() or 4) >= 10:
        return 5
    return onnx_hilos()


def _load_onnx(folder: Path, onnx_rel: str, par: bool = False):
    """`par` (reranker): sesion de 1 hilo; rerank_pairs puntua hasta onnx_hilos() pares a la vez (mismo tope).
    Con EMBED_PARALELO, el embedder tambien usa sesion de 1 hilo y paraleliza lotes con 0.0 diff exacto."""
    mod_p = folder / onnx_rel
    tok_p = folder / "tokenizer.json"
    if not (mod_p.exists() and tok_p.exists()):
        return None
    key = str(mod_p.resolve())
    if key in _ONNX_PROCESO:
        return dict(_ONNX_PROCESO[key])  # copia: quien la recibe le anade sus umbrales
    for _blas_var in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"):
        os.environ.setdefault(_blas_var, "1")
    import numpy as np  # type: ignore
    import onnxruntime as ort  # type: ignore

    ort_ver = getattr(ort, "__version__", "0")
    _limpiar_opt_cache(ort_ver)
    tok = _load_tokenizer(tok_p, max_length=RERANK_MAX_LEN if par else 160)
    so = ort.SessionOptions()
    if par:
        so.intra_op_num_threads = 1
    elif EMBED_PARALELO:
        # En worker con >=8 nucleos, intra_op=4 recorta ~20 ms en 1 texto manteniendo ~58 tr/s con 6 hilos;
        # en local, intra_op=1 mantiene la RAM pico acotada.
        if os.environ.get("MEM_IS_WORKER") == "1":
            nc = os.cpu_count() or 4
            so.intra_op_num_threads = 4 if nc >= 8 else (2 if onnx_hilos() >= 2 else 1)
        else:
            so.intra_op_num_threads = 1
    else:
        so.intra_op_num_threads = onnx_hilos()
    so.inter_op_num_threads = 1
    so.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    # Sin arena: con textos de longitud variable la arena crece hasta el maximo visto y no devuelve memoria.
    so.enable_cpu_mem_arena = False
    # Sin spin-wait en el pool de hilos: evita que los hilos de ONNX quemen CPU al 100 % esperando entre ops.
    so.add_session_config_entry("session.intra_op.allow_spinning", "0")
    so.add_session_config_entry("session.inter_op.allow_spinning", "0")
    if ORT_MEMORIA_ON:
        so.enable_mem_pattern = False  # idea 17
        so.add_session_config_entry("session.disable_prepacking", "1")
    so.log_severity_level = 3
    opt_p = _opt_onnx_path(mod_p, ort_ver)
    orig_loc = ""
    if opt_p is not None:
        try:
            orig_loc = mod_p.relative_to(opt_p.parent).as_posix()
        except ValueError:
            orig_loc = ""
    if opt_p is not None and opt_p.is_file():
        so.graph_optimization_level = ort.GraphOptimizationLevel.ORT_DISABLE_ALL
        try:
            sess = ort.InferenceSession(str(opt_p), sess_options=so, providers=["CPUExecutionProvider"])
        except Exception:
            opt_p.unlink(missing_ok=True)
            opt_p.with_name(opt_p.name + ".data").unlink(missing_ok=True)
            so.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
            sess = ort.InferenceSession(str(mod_p), sess_options=so, providers=["CPUExecutionProvider"])
    else:
        so.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        tmp_opt = None
        if opt_p is not None:
            try:
                opt_p.parent.mkdir(parents=True, exist_ok=True)
                tmp_opt = opt_p.with_name(f".{opt_p.name}.{os.getpid()}.raw.tmp")
                so.optimized_model_filepath = str(tmp_opt)
            except OSError:
                tmp_opt = None
        sess = ort.InferenceSession(str(mod_p), sess_options=so, providers=["CPUExecutionProvider"])
        if tmp_opt is not None and tmp_opt.is_file() and opt_p is not None:
            try:
                if not opt_p.is_file():
                    _externalize_onnx(tmp_opt, opt_p, orig_onnx=mod_p, orig_loc=orig_loc)
            except Exception:
                pass
            finally:
                tmp_opt.unlink(missing_ok=True)
    inputs = {i.name for i in sess.get_inputs()}
    n_par = _rerank_hilos() if par else (_embed_hilos() if EMBED_PARALELO else 1)
    _ONNX_PROCESO[key] = {"np": np, "tok": tok, "sess": sess, "has_tti": "token_type_ids" in inputs, "path": mod_p,
                          "par": n_par}
    return dict(_ONNX_PROCESO[key])


def _pick(cfg: dict, env: str, key: str, table: tuple, allow_idx: int | None) -> tuple | None:
    if cfg.get("_sin_semantico"):
        return None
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


class _PyScores(list):
    """Lista de similitudes con .argmax() para evitar importar numpy en clientes ligeros."""

    def argmax(self) -> int:
        return max(range(len(self)), key=self.__getitem__) if self else 0


class _PyVecs:
    """Matriz ligera en Python puro (math.sumprod en C) cuando el cliente usa worker remoto sin numpy."""
    __slots__ = ("_rows", "shape", "nbytes")

    def __init__(self, rows: list):
        self._rows = rows
        cols = len(rows[0]) if rows else 1
        self.shape = (len(rows), cols)
        self.nbytes = len(rows) * cols * 4

    def __len__(self) -> int:
        return len(self._rows)

    def __getitem__(self, i):
        return self._rows[i]

    def __iter__(self):
        return iter(self._rows)

    def tolist(self):
        return self._rows

    def __matmul__(self, qv) -> _PyScores:
        sumprod = math.sumprod
        return _PyScores(sumprod(r, qv) for r in self._rows)


_VEC_Q8_MAGIC = b"Q8"


def _pack_vec_bytes(v, np_mod=None) -> bytes:
    """Codifica un vector normalizado en Q8 simetrico (2B magia + 4B escala f32 + dim int8 = 774 B) o float16."""
    import struct

    if SEM_VEC_Q8_ON:
        if np_mod is not None:
            arr = np_mod.asarray(v, dtype=np_mod.float32)
            mx = float(np_mod.max(np_mod.abs(arr))) if arr.size else 0.0
            scale = (mx / 127.0) if mx > 1e-12 else 1.0
            q = np_mod.clip(np_mod.rint(arr / scale), -127, 127).astype(np_mod.int8)
            return _VEC_Q8_MAGIC + struct.pack("<f", scale) + q.tobytes()
        mx = max((abs(x) for x in v), default=0.0)
        scale = (mx / 127.0) if mx > 1e-12 else 1.0
        inv = 1.0 / scale
        q_vals = [max(-127, min(127, int(round(x * inv)))) for x in v]
        return _VEC_Q8_MAGIC + struct.pack(f"<f{len(q_vals)}b", scale, *q_vals)
    if np_mod is not None:
        return np_mod.asarray(v, dtype=np_mod.float16).tobytes()
    return struct.pack(f"<{len(v)}e", *v)


def _unpack_vec_np(blobs: list[bytes], np_mod):
    """Decodifica blobs homogeneos o mixtos (Q8 int8+escala y float16 legado) a matriz float32."""
    import struct

    if all(len(b) > 6 and b[:2] == _VEC_Q8_MAGIC for b in blobs):
        scales = np_mod.fromiter((struct.unpack_from("<f", b, 2)[0] for b in blobs),
                                 dtype=np_mod.float32, count=len(blobs))
        raw = b"".join(memoryview(b)[6:] for b in blobs)
        dim = len(blobs[0]) - 6
        mat = np_mod.frombuffer(raw, dtype=np_mod.int8).reshape(len(blobs), dim).astype(np_mod.float32)
        mat *= scales[:, None]
        return mat
    if all(not (len(b) > 6 and b[:2] == _VEC_Q8_MAGIC) for b in blobs):
        raw = b"".join(blobs)
        dim = len(blobs[0]) // 2
        return np_mod.frombuffer(raw, dtype=np_mod.float16).reshape(len(blobs), dim).astype(np_mod.float32)
    out = []
    for b in blobs:
        if len(b) > 6 and b[:2] == _VEC_Q8_MAGIC:
            sc = struct.unpack_from("<f", b, 2)[0]
            out.append(np_mod.frombuffer(memoryview(b)[6:], dtype=np_mod.int8).astype(np_mod.float32) * sc)
        else:
            out.append(np_mod.frombuffer(b, dtype=np_mod.float16).astype(np_mod.float32))
    return np_mod.vstack(out)


class _FastVecMat:
    """Desempaqueta vectores Q8 o float16 bajo demanda con struct+math.sumprod en C sin importar numpy."""
    __slots__ = ("_blobs", "_rows", "_scales", "nbytes")

    def __init__(self, blobs: list[bytes]):
        self._blobs = blobs
        self._rows: list[tuple] | None = None
        self._scales: list[float] | None = None
        self.nbytes = sum(len(b) for b in blobs)

    def __matmul__(self, qv) -> _PyScores:
        rows = self._rows
        scales = self._scales
        if rows is None:
            import struct

            unpack = struct.unpack
            unpack_from = struct.unpack_from
            rows = []
            scales = []
            for b in self._blobs:
                if len(b) > 6 and b[:2] == _VEC_Q8_MAGIC:
                    sc = unpack_from("<f", b, 2)[0]
                    rows.append(unpack(f"<{len(b) - 6}b", memoryview(b)[6:]))
                    scales.append(sc)
                else:
                    rows.append(unpack(f"<{len(b) // 2}e", b))
                    scales.append(1.0)
            self._rows = rows
            self._scales = scales
            self._blobs = []
        sumprod = math.sumprod
        return _PyScores(sumprod(r, qv) * sc for r, sc in zip(rows, scales))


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
        st = _worker_fast_state()
        if st is not None:
            base = {
                "remote": True, "worker": st, "np": None, "name": folder, "rel": rel, "license": lic,
                "pooling": pooling, "q_prefix": qp, "p_prefix": pp, "cand_sim": cand, "confirm_sim": confirm,
                "strong_sim": strong, "solo_sim": solo, "solo_margin": margin, "solo_z": solo_z,
                "key": f"{tag}u@{_model_fingerprint(MODELS_DIR / folder, MODELS_DIR / folder / rel)}",
            }
            _SEM_CACHE[key] = base
            return base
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
        st = _worker_fast_state()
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


def embed_texts(ctx: dict, texts: list[str], batch_size: int = 1, preload: tuple[str, str] | None = None):
    """Un texto por llamada: los modelos INT8 cuantizan sobre todo el lote y el vector de un texto
    cambiaria segun con cuales vaya. Uno a uno es determinista. Deduplica textos repetidos y paraleliza
    lotes en hilos con sesion intra_op=1 (0.0 diff exacto)."""
    np = ctx.get("np")
    if not texts:
        return np.zeros((0, 1), dtype=np.float32) if np is not None else _PyVecs([])
    # Deduplicacion exacta (0.0 diff): textos repetidos se vectorizan una sola vez.
    inv_idx: list[int] | None = None
    work_texts = texts
    if len(texts) > 1:
        pos_map: dict[str, int] = {}
        uniq: list[str] = []
        inv: list[int] = []
        for t in texts:
            j = pos_map.get(t)
            if j is None:
                j = len(uniq)
                pos_map[t] = j
                uniq.append(t)
            inv.append(j)
        if len(uniq) < len(texts):
            work_texts = uniq
            inv_idx = inv
    if ctx.get("remote"):
        req_p: dict = {"op": "embed", "model": ctx["name"], "rel": ctx["rel"],
                       "pooling": ctx["pooling"], "texts": work_texts, "batch_size": batch_size}
        if preload:
            req_p["preload"] = list(preload)
        resp = _remote_call(ctx, req_p)
        if resp:
            vecs = resp["vectors"]
            if inv_idx is not None:
                vecs = [vecs[i] for i in inv_idx]
            return np.array(vecs, dtype=np.float32) if np is not None else _PyVecs(vecs)
        # Fallback transparente en proceso si el worker fallo y no vuelve (fuera del perfil MCP)
        local = _load_onnx(MODELS_DIR / ctx["name"], ctx["rel"])
        if local is None:
            raise SemanticUnavailable("modelo no disponible")
        ctx.update(local)
        ctx["remote"] = False
        np = ctx["np"]
    has_tti = ctx["has_tti"]
    pooling = ctx["pooling"]
    sess = ctx["sess"]
    tok = ctx["tok"]

    def _run_one(text: str):
        e = tok.encode(text)
        ids = np.array([e.ids], dtype=np.int64)
        mask = np.array([e.attention_mask], dtype=np.int64)
        feed = {"input_ids": ids, "attention_mask": mask}
        if has_tti:
            feed["token_type_ids"] = np.zeros_like(ids)
        outs = sess.run(None, feed)
        if pooling == "sent":
            pooled = outs[1] if (len(outs) > 1 and outs[1].ndim == 2) else outs[0][:, 0, :]
        else:
            m = mask[..., None].astype(np.float32)
            pooled = (outs[0] * m).sum(axis=1) / np.clip(m.sum(axis=1), 1e-9, None)
        norms = np.linalg.norm(pooled, axis=1, keepdims=True)
        return (pooled / np.clip(norms, 1e-9, None)).astype(np.float32)[0]

    par = min(ctx.get("par", 1), len(work_texts))
    if batch_size == 1 and par > 1 and len(work_texts) > 1:
        # Planificacion LPT (mas largos primero) sobre sesion de 1 hilo: 0.0 diff exacto.
        order = sorted(range(len(work_texts)), key=lambda i: -len(work_texts[i]))
        vecs_ord = list(_pool_embed(par).map(_run_one, [work_texts[i] for i in order]))
        mat = np.empty((len(work_texts), vecs_ord[0].shape[0]), dtype=np.float32)
        for i_orig, v in zip(order, vecs_ord):
            mat[i_orig] = v
    elif batch_size == 1:
        mat = np.vstack([_run_one(t) for t in work_texts])
    else:
        out = []
        for i in range(0, len(work_texts), batch_size):
            encs = tok.encode_batch(work_texts[i:i + batch_size])
            ids = np.array([e.ids for e in encs], dtype=np.int64)
            mask = np.array([e.attention_mask for e in encs], dtype=np.int64)
            feed = {"input_ids": ids, "attention_mask": mask}
            if has_tti:
                feed["token_type_ids"] = np.zeros_like(ids)
            outs = sess.run(None, feed)
            if pooling == "sent":
                pooled = outs[1] if (len(outs) > 1 and outs[1].ndim == 2) else outs[0][:, 0, :]
            else:
                m = mask[..., None].astype(np.float32)
                pooled = (outs[0] * m).sum(axis=1) / np.clip(m.sum(axis=1), 1e-9, None)
            norms = np.linalg.norm(pooled, axis=1, keepdims=True)
            out.append((pooled / np.clip(norms, 1e-9, None)).astype(np.float32))
        mat = np.vstack(out) if out else np.zeros((0, 1), dtype=np.float32)
    return mat[inv_idx] if inv_idx is not None else mat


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
        # Planificacion LPT (mas largos primero): minimiza el tiempo total del lote en paralelo con 0.0 diff.
        order = sorted(range(len(feeds)), key=lambda i: -feeds[i]["input_ids"].shape[1])
        scores_ord = list(_pool_rerank(par).map(nota, [feeds[i] for i in order]))
        out = [0.0] * len(feeds)
        for idx_i, sc in zip(order, scores_ord):
            out[idx_i] = sc
        return out
    return [nota(f) for f in feeds]


_POOL_RERANK: dict = {}
_POOL_EMBED: dict = {}


def _pool_rerank(n: int):
    if n not in _POOL_RERANK:
        from concurrent.futures import ThreadPoolExecutor

        _POOL_RERANK[n] = ThreadPoolExecutor(max_workers=n, thread_name_prefix="certeza-rerank")
    return _POOL_RERANK[n]


def _pool_embed(n: int):
    if n not in _POOL_EMBED:
        from concurrent.futures import ThreadPoolExecutor

        _POOL_EMBED[n] = ThreadPoolExecutor(max_workers=n, thread_name_prefix="certeza-embed")
    return _POOL_EMBED[n]


def _embed_texts_packed(ctx: dict, texts: list[str]) -> list[bytes]:
    """Devuelve blobs Q8/f16 listos para SQLite. En modo remoto usa IPC binario compacto (vecs_b64)
    cuando el worker lo soporta, evitando JSON de floats y struct.pack en Python puro."""
    if not texts:
        return []
    if ctx.get("remote") and SEM_VEC_Q8_ON:
        resp = _remote_call(ctx, {"op": "embed", "model": ctx["name"], "rel": ctx["rel"],
                                  "pooling": ctx["pooling"], "texts": texts, "batch_size": 1, "fmt": "q8"})
        if resp and isinstance(resp.get("vecs_b64"), str) and int(resp.get("stride", 0)) > 6:
            import base64

            raw = base64.b64decode(resp["vecs_b64"])
            stride = int(resp["stride"])
            if len(raw) == len(texts) * stride:
                return [raw[i * stride:(i + 1) * stride] for i in range(len(texts))]
        if resp and "vectors" in resp:
            return [_pack_vec_bytes(v, None) for v in resp["vectors"]]
    vecs = embed_texts(ctx, texts)
    np = ctx.get("np")
    return [_pack_vec_bytes(v, np) for v in vecs]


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


_VEC_LOCK_TIMEOUT_DEFAULT = 10.0
_VEC_BUILD_LOCKS: dict = {}


def _vec_lock_timeout() -> float:
    raw = os.environ.get("MEM_VEC_LOCK_TIMEOUT", "").strip()
    try:
        return max(0.0, float(raw)) if raw else _VEC_LOCK_TIMEOUT_DEFAULT
    except ValueError:
        return _VEC_LOCK_TIMEOUT_DEFAULT


def _db_vec_lock_path(conn: sqlite3.Connection) -> Path | None:
    try:
        for _, name, fpath in conn.execute("PRAGMA database_list").fetchall():
            if name == "main" and fpath:
                return Path(fpath).with_name("vectores.lock")
    except sqlite3.DatabaseError:
        pass
    return None


def _vec_build_lock(clave: str):
    import _thread

    with _VEC_LOCK:
        lk = _VEC_BUILD_LOCKS.get(clave)
        if lk is None:
            lk = _thread.allocate_lock()
            _VEC_BUILD_LOCKS[clave] = lk
        return lk


def _compactar_vectores_q8(conn: sqlite3.Connection, np_mod=None) -> int:
    """Migra blobs float16 antiguos a Q8 in-place (~15 ms, 0 llamadas ONNX) y compacta la BD si libera espacio."""
    if not SEM_VEC_Q8_ON:
        return 0
    row = conn.execute("SELECT value FROM meta WHERE key = 'vec_fmt'").fetchone()
    if row and row[0] == "q8":
        return 0
    legacy = conn.execute(
        "SELECT id, ord, text_hash, vec FROM docs_vec WHERE substr(vec, 1, 2) != ? AND length(vec) >= 128",
        (_VEC_Q8_MAGIC,),
    ).fetchall()
    if not legacy:
        try:
            conn.execute("INSERT OR REPLACE INTO meta VALUES ('vec_fmt', 'q8')")
        except sqlite3.DatabaseError:
            pass
        return 0
    import struct

    updates = []
    for rid, ord_, th, blob in legacy:
        if np_mod is not None:
            arr = np_mod.frombuffer(blob, dtype=np_mod.float16).astype(np_mod.float32)
            q8 = _pack_vec_bytes(arr, np_mod)
        else:
            vals = struct.unpack(f"<{len(blob) // 2}e", blob)
            q8 = _pack_vec_bytes(vals, None)
        updates.append((rid, ord_, th, q8))
    conn.execute("BEGIN IMMEDIATE")
    try:
        # Recrear docs_vec como WITHOUT ROWID si era tabla vieja con rowid y volcar filas Q8 compactas.
        sql_tbl = (conn.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='docs_vec'").fetchone() or [""])[0]
        if "WITHOUT ROWID" not in (sql_tbl or "").upper():
            otras = conn.execute(
                "SELECT id, ord, text_hash, vec FROM docs_vec WHERE substr(vec, 1, 2) = ? OR length(vec) < 128",
                (_VEC_Q8_MAGIC,),
            ).fetchall()
            conn.execute("DROP TABLE docs_vec")
            for stmt in _VEC_SCHEMA:
                conn.execute(stmt)
            conn.executemany("INSERT INTO docs_vec (id, ord, text_hash, vec) VALUES (?,?,?,?)", otras + updates)
        else:
            conn.executemany("UPDATE docs_vec SET vec = ? WHERE id = ? AND ord = ?",
                             [(q8, rid, ord_) for rid, ord_, _th, q8 in updates])
        conn.execute("INSERT OR REPLACE INTO meta VALUES ('vec_fmt', 'q8')")
        conn.execute("COMMIT")
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    try:
        conn.execute("VACUUM")
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    except sqlite3.DatabaseError:
        pass
    return len(updates)


def _ensure_vectors(conn: sqlite3.Connection, sem: dict, candidate_ids: list[str] | None = None) -> int:
    key = _vec_key(sem)
    meta_vals = dict(conn.execute("SELECT key, value FROM meta WHERE key IN ('vec_fmt', 'vec_key', 'vec_gen', 'generation')").fetchall())
    cur_gen = meta_vals.get("generation") or "0"
    if SEM_VEC_Q8_ON and meta_vals.get("vec_fmt") != "q8":
        lock_p = _db_vec_lock_path(conn)
        clave_mem = str(lock_p.resolve(strict=False)) if lock_p is not None else f"mem:{id(conn)}"
        with _vec_build_lock(clave_mem):
            _compactar_vectores_q8(conn, sem.get("np"))
        meta_vals["vec_fmt"] = "q8"
    if not candidate_ids and meta_vals.get("vec_key") == key and meta_vals.get("vec_gen") == cur_gen:
        return 0
    # Camino rapido incremental: si el modelo ya coincidia y solo se tocaron unos pocos IDs,
    # comprobamos unicamente esos IDs en vez de escanear toda la tabla docs_vec.
    usar_cands = bool(candidate_ids and meta_vals.get("vec_key") == key)
    if usar_cands:
        marks = ",".join("?" * len(candidate_ids))
        stale_pre = conn.execute(
            f"SELECT d.id, d.title, d.description, d.section, d.body, d.sem_hash {_SQL_PENDIENTES} "
            f"AND d.id IN ({marks})",
            (key, *candidate_ids),
        ).fetchall()
        if not stale_pre:
            try:
                conn.execute("INSERT OR REPLACE INTO meta VALUES ('vec_gen', ?)", (cur_gen,))
            except sqlite3.DatabaseError:
                pass
            return 0
    elif not _vectores_pendientes(conn, key):
        try:
            conn.execute("INSERT OR REPLACE INTO meta VALUES ('vec_key', ?)", (key,))
            conn.execute("INSERT OR REPLACE INTO meta VALUES ('vec_gen', ?)", (cur_gen,))
        except sqlite3.DatabaseError:
            pass
        return 0
    lock_p = _db_vec_lock_path(conn)
    clave_mem = str(lock_p.resolve(strict=False)) if lock_p is not None else f"mem:{id(conn)}"
    # Un solo indexador de vectores por base (hilos y procesos): si dos consultas llegan a la vez
    # sobre un proyecto pendiente, la segunda espera y al re-comprobar encuentra 0 pendientes sin
    # duplicar llamadas ONNX. Si el primero cae a mitad, el SO suelta el candado y el segundo retoma.
    with _vec_build_lock(clave_mem):
        flock: FileLock | None = None
        if lock_p is not None:
            try:
                flock = FileLock(lock_p, timeout=_vec_lock_timeout())
                if not flock.acquire():
                    return 0
            except OSError:
                flock = None
        try:
            if usar_cands:
                marks = ",".join("?" * len(candidate_ids))
                stale = conn.execute(
                    f"SELECT d.id, d.title, d.description, d.section, d.body, d.sem_hash {_SQL_PENDIENTES} "
                    f"AND d.id IN ({marks})",
                    (key, *candidate_ids),
                ).fetchall()
            else:
                stale = conn.execute(
                    f"SELECT d.id, d.title, d.description, d.section, d.body, d.sem_hash {_SQL_PENDIENTES}", (key,)
                ).fetchall()
            if not stale:
                return 0
            np = sem.get("np")
            if meta_vals.get("vec_key") != key:
                conn.execute("DELETE FROM docs_vec WHERE substr(text_hash, 1, ?) != ?", (len(key) + 1, key + ":"))
            # En remoto enviamos lotes de 64 (el worker trocea en 16 para ceder paso a consultas prioritarias);
            # en local procesamos en un lote amplio (hasta 512) para maximizar la planificacion LPT sin barreras.
            lote_max = max(64, WORKER_MICRO_LOTE) if sem.get("remote") else 512
            batch: list[tuple] = []
            seen_blobs: dict[str, bytes] = {}

            def flush() -> None:
                if not batch:
                    return
                faltan_txt: list[str] = []
                faltan_set: set[str] = set()
                for _, _, _, t in batch:
                    pt = sem["p_prefix"] + t
                    if pt not in seen_blobs and pt not in faltan_set:
                        faltan_set.add(pt)
                        faltan_txt.append(pt)
                if faltan_txt:
                    blobs = _embed_texts_packed(sem, faltan_txt)
                    for pt, bl in zip(faltan_txt, blobs):
                        seen_blobs[pt] = bl
                ids = sorted({b[0] for b in batch})
                conn.execute("BEGIN IMMEDIATE")
                try:
                    conn.executemany("DELETE FROM docs_vec WHERE id = ?", [(i,) for i in ids])
                    conn.executemany(
                        "INSERT INTO docs_vec (id, ord, text_hash, vec) VALUES (?,?,?,?)",
                        [(b[0], b[1], b[2], seen_blobs[sem["p_prefix"] + b[3]]) for b in batch],
                    )
                    conn.execute("INSERT OR REPLACE INTO meta VALUES ('vec_key', ?)", (key,))
                    if SEM_VEC_Q8_ON:
                        conn.execute("INSERT OR REPLACE INTO meta VALUES ('vec_fmt', 'q8')")
                    conn.execute("INSERT OR REPLACE INTO meta VALUES ('vec_gen', ?)", (cur_gen,))
                    conn.execute("COMMIT")
                except BaseException:
                    conn.execute("ROLLBACK")
                    raise
                batch.clear()

            for r in stale:
                texts = chunk_texts(r[1], r[2], r[3], r[4]) or [r[1] or r[0]]
                if batch and len(batch) + len(texts) > lote_max:
                    flush()
                batch.extend((r[0], k, f"{key}:{r[5]}", t) for k, t in enumerate(texts))
            flush()
            return len(stale)
        finally:
            if flock is not None:
                flock.release()


VEC_CACHE_PROYECTOS = 4  # matrices de vectores en memoria a la vez (un servidor MCP o la federacion alternan proyectos)
# Tope de bytes de toda la cache (matrices float32 y texto de los candidatos). MEM_VEC_CACHE_MB lo cambia: un servidor
# con muchos espacios sube VEC_CACHE_PROYECTOS y limita la RAM por aqui. La entrada en uso nunca se expulsa.
VEC_CACHE_BYTES = 1024 * 1024 * 1024
import _thread as _vec_thread  # noqa: E402
_VEC_LOCK = _vec_thread.allocate_lock()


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
    np = sem.get("np")
    if rows:
        # Una fila por trozo; los trozos de una misma seccion comparten el mismo dict (ord = orden de aparicion).
        # Los campos de cada seccion se leen una sola vez, no una por trozo.
        by_id = {r[0]: _row_to_cand(r) for r in ctx.conn.execute(
            f"SELECT {DOC_SELECT} FROM docs d WHERE d.sem_ok = 1 {status}")}
        rows = [r for r in rows if r[0] in by_id]
        if np is None and len(rows) > 512:
            for _blas_var in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"):
                os.environ.setdefault(_blas_var, "1")
            import numpy as np  # type: ignore

            sem["np"] = np
        if np is not None:
            mat = _unpack_vec_np([r[1] for r in rows], np)
        else:
            mat = _FastVecMat([r[1] for r in rows])
        cands = [by_id[r[0]] for r in rows]
    else:
        mat, cands = None, []
    return cands, mat


