# =====================================================================
# CAPA SEMANTICA OPCIONAL (ONNX CPU). Si no hay modelos, no hace nada.
# =====================================================================
MODELS_DIR = Path.home() / ".cache" / "certeza" / "models"
# carpeta, onnx, etiqueta, pooling, prefijo consulta, prefijo pasaje,
# cand_sim, confirm_sim, strong_sim, solo_sim, solo_margin, solo_z, licencia
SEM_MODELS = (
    ("snowflake-arctic-embed-m-v2.0", "onnx/model_int8.onnx", "arctic2", "sent", "query: ", "",
     0.20, 0.28, 0.35, 0.38, 0.20, 2.5, "Apache-2.0"),
    ("multilingual-e5-small", "onnx/model_quantized.onnx", "e5s", "mean", "query: ", "passage: ",
     0.77, 0.815, 0.99, 0.852, 0.048, 2.6, "MIT"),
)
# carpeta, onnx, logit alto, logit medio, salto minimo sobre la mediana del pool, licencia, permitido por defecto.
# Misma vara para cualquier candidato, lexico o semantico: se acepta con logit >= alto, o con logit >= medio si
# ademas destaca de la mediana del pool hibrido. gte calibrado el 2026-12-09 SOLO con las baterias de desarrollo de
# evaluar.py (estandar, desarrollo y notas largas, con sus trampas del mismo tema; 104 consultas dependientes del
# umbral). Criterio fijado antes de mirar: maximo de aciertos, desempate por menos erroneas y solo puntos cuyos
# vecinos no caen mas de 1. Resultado: medio -0,25..-0,20 (centro -0,22) y salto 0,6. Cualquier alto >= +0,1 daba
# lo mismo: +1,0 queda lejos de la peor trampa (+0,08). Anti-sobreajuste, externo y proyectos reales: solo control.
# mmarco y jina conservan sus valores anteriores (sin recalibrar).
RERANK_MODELS = (
    ("gte-multilingual-reranker-base", "onnx/model_int8.onnx", 1.00, -0.22, 0.60, "Apache-2.0", True),
    ("mmarco-mMiniLMv2-L12-H384-v1", "onnx/model_quint8_avx2.onnx", -2.20, -3.20, 1.50, "Apache-2.0", True),
    ("jina-reranker-v2-base-multilingual", "onnx/model_int8.onnx", -1.20, -2.25, 0.95, "CC-BY-NC-4.0", False),
)
# Gate fijo de la banda media: nota + 0,5 * salto >= tau (docs/gate-fijo.md). Solo para el reranker en el que se
# eligio tau (dev + calibracion); con calibracion conformal activa manda su score_min por proyecto.
GATE_FIJO = {"gte-multilingual-reranker-base": 0.20}
GATE_BETA = 0.5
RERANK_BUDGET = 15  # pool hibrido: pares (consulta, mejor trozo) que puntua el reranker por busqueda
PASSAGE_TIE_BUDGET = 6  # lineas empatadas que se comparan por significado en `ask`
_SEM_CACHE: dict = {}
_VEC_CACHE: dict = {}
_LOAD_ERRORS: dict = {}  # modelo -> error al cargarlo (se muestra en estado, meta y autoprueba)
_WORKER_IDLE_DEFAULT = 300.0  # 5 min sin uso -> se cierra solo (0 RAM en reposo)
# Version del protocolo cliente-trabajador (1: token en claro; 2: reto HMAC mutuo). Subela si cambia el formato
# de las peticiones o respuestas: entra en la huella del archivo de estado, asi un trabajador viejo no sirve a un
# cliente nuevo ni al reves (docs/worker-global.md).
WORKER_PROTOCOLO = 2
# Cola del trabajador: un embed de mas de WORKER_EMBED_CONSULTA textos es indexado (prioridad baja) y se hace en
# micro-lotes de WORKER_MICRO_LOTE; entre uno y otro pasan antes las consultas (rerank, embed corto).
WORKER_MICRO_LOTE = 16
WORKER_EMBED_CONSULTA = 8
WORKER_CONEXIONES = 32  # conexiones atendidas a la vez; el resto espera en la cola del socket
_WORKER_RAIZ: Path | None = None  # raiz del proyecto (cli.main la fija); solo cuenta con MEM_WORKER_LOCAL=1


class SemanticUnavailable(RuntimeError):
    """El trabajador semantico no responde y este proceso no puede cargar ONNX (perfil MCP)."""


def _worker_enabled() -> bool:
    return (
        os.environ.get("MEM_NO_WORKER") != "1"
        and os.environ.get("MEM_IS_WORKER") != "1"
        and os.environ.get("MEM_NO_SEMANTIC") != "1"
    )


def _no_local_onnx() -> bool:
    """Perfil MCP: el proceso nunca carga ONNX; solo usa el trabajador compartido o se queda en lexico."""
    return os.environ.get("MEM_NO_LOCAL_ONNX") == "1"


def _fijar_raiz_worker(root: Path | None) -> None:
    global _WORKER_RAIZ
    _WORKER_RAIZ = root


def _worker_clave() -> str:
    """Huella de compatibilidad: protocolo, carpeta de modelos y modelos forzados por variable de entorno
    (pruebas de otra variante). Sin variables forzadas, todos los proyectos del usuario dan la misma."""
    partes = (str(WORKER_PROTOCOLO), os.path.normcase(str(MODELS_DIR.resolve(strict=False))),
              os.environ.get("MEM_EMBEDDER", ""), os.environ.get("MEM_RERANKER", ""))
    return hashlib.sha256("|".join(partes).encode("utf-8")).hexdigest()[:12]


def _worker_dir() -> Path:
    """Un solo trabajador por usuario en ~/.certeza/worker/ (o MEM_WORKER_DIR). MEM_WORKER_LOCAL=1 lo aisla en
    memoria/.mem/worker/ del proyecto (fuera de git y de la nube)."""
    if os.environ.get("MEM_WORKER_LOCAL") == "1":
        return mem_dir(_WORKER_RAIZ or find_project_root()) / "worker"
    env = os.environ.get("MEM_WORKER_DIR", "").strip()
    return Path(env) if env else Path.home() / ".certeza" / "worker"


def _worker_state_path() -> Path:
    env = os.environ.get("MEM_WORKER_STATE", "").strip()  # ruta exacta: la hereda el hijo que se lanza
    if env:
        return Path(env)
    return _worker_dir() / f"semantic-worker-p{WORKER_PROTOCOLO}-{_worker_clave()}.json"


def _worker_lock_path(nombre: str) -> Path:
    p = _worker_state_path()
    return p.with_name(f"{p.stem}-{nombre}.lock")


def _pid_vivo(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name != "nt":
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            return False  # es de otro usuario: no es nuestro trabajador
        return True
    import ctypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
    k32.OpenProcess.restype = ctypes.c_void_p
    k32.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
    k32.GetExitCodeProcess.restype = ctypes.c_int
    k32.CloseHandle.argtypes = [ctypes.c_void_p]
    k32.CloseHandle.restype = ctypes.c_int
    h = k32.OpenProcess(0x1000, 0, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return False  # no existe o es de otro usuario: no es nuestro trabajador
    try:
        code = ctypes.c_uint32(0)
        return bool(k32.GetExitCodeProcess(h, ctypes.byref(code))) and code.value == 259  # STILL_ACTIVE
    finally:
        k32.CloseHandle(h)


def _worker_read_state(p: Path | None = None) -> dict | None:
    """Estado del trabajador vivo y compatible. Con `p` lee un archivo concreto sin exigir protocolo (el
    trabajador anterior en ~/.certeza/semantic-worker.json, solo para pararlo)."""
    exigir = p is None
    p = p or _worker_state_path()
    if not p.is_file():
        return None
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return None
        if data.get("host") != "127.0.0.1" or not isinstance(data.get("port"), int) or not data.get("token"):
            return None
        if os.path.normcase(str(data.get("models_dir", ""))) != os.path.normcase(str(MODELS_DIR.resolve(strict=False))):
            return None
        if exigir and data.get("protocolo") != WORKER_PROTOCOLO:
            return None
        # Estado huerfano (el trabajador murio sin borrarlo): no se manda el token a quien escuche ahora en ese puerto.
        if not isinstance(data.get("pid"), int) or not _pid_vivo(data["pid"]):
            return None
        return data
    except Exception:
        return None


def _worker_token_archivo() -> str:
    """Token compartido de un servicio de modelos fijo (MEM_WORKER_TOKEN_FILE): se lee del archivo, nunca del entorno."""
    ruta = os.environ.get("MEM_WORKER_TOKEN_FILE", "").strip()
    if not ruta:
        return ""
    try:
        return Path(ruta).read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _worker_externo() -> dict | None:
    """Servicio de modelos en una direccion fija (MEM_WORKER_ADDR=host:puerto, p. ej. otro contenedor en una red
    privada). Mismo protocolo y mismo reto HMAC que el trabajador local; el token sale de MEM_WORKER_TOKEN_FILE.
    Sin la variable (lo normal) no hay cambio: trabajador propio en 127.0.0.1 con su archivo de estado."""
    addr = os.environ.get("MEM_WORKER_ADDR", "").strip()
    if not addr:
        return None
    host, _, port = addr.rpartition(":")
    token = _worker_token_archivo()
    if not host or not port.isdigit() or not token:
        return {}  # mal configurado: no se arranca un trabajador local en su lugar
    return {"host": host.strip("[]"), "port": int(port), "token": token, "externo": True}


def _worker_firma(token: str, lado: str, nonce_c: str, nonce_s: str) -> str:
    import hmac

    return hmac.new(token.encode("utf-8"), f"{lado}|{nonce_c}|{nonce_s}".encode("utf-8"), "sha256").hexdigest()


def _worker_send(state: dict, payload: dict, timeout: float = 30.0) -> dict | None:
    """Prueba mutua antes de hablar: el trabajador firma el reto del cliente con el token y solo entonces el
    cliente manda la consulta firmada. El token nunca viaja, y quien escuche en un puerto huerfano no recibe
    ni el token ni la consulta."""
    import hmac
    import secrets
    import socket

    token = str(state["token"])
    nonce_c = secrets.token_hex(16)
    try:
        with socket.create_connection((state.get("host") or "127.0.0.1", int(state["port"])), timeout=timeout) as sock:
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            sock.settimeout(timeout)
            fh = sock.makefile("rb")
            sock.sendall((json.dumps({"hello": nonce_c}) + "\n").encode("utf-8"))
            hola = json.loads(fh.readline(4096).decode("utf-8"))
            nonce_s = str(hola.get("nonce", ""))
            if len(nonce_s) != 32 or not hmac.compare_digest(
                    str(hola.get("proof", "")), _worker_firma(token, "s", nonce_c, nonce_s)):
                return None
            req = {**payload, "auth": _worker_firma(token, "c", nonce_c, nonce_s)}
            sock.sendall((json.dumps(req, ensure_ascii=False) + "\n").encode("utf-8"))
            line = fh.readline().rstrip(b"\n")
        if not line:
            return None
        resp = json.loads(line.decode("utf-8"))
        return resp if isinstance(resp, dict) else None
    except Exception:
        return None


def _remote_call(ctx: dict, payload: dict) -> dict | None:
    """Envia una inferencia al trabajador. Si no responde (p. ej. cerro por TTL), su direccion ya no vale: se
    olvida y se reconecta una sola vez. Sin respuesta y en perfil MCP lanza SemanticUnavailable; si no, None
    (quien llama decide si carga el modelo en proceso)."""
    st = ctx.get("worker") or _ensure_worker()
    resp = _worker_send(st, payload) if st else None
    if not (resp and resp.get("ok")):
        ctx["worker"] = None
        st = _ensure_worker()
        if st:
            ctx["worker"] = st
            resp = _worker_send(st, payload)
    if resp and resp.get("ok"):
        return resp
    if _no_local_onnx():
        raise SemanticUnavailable("trabajador semantico no disponible")
    return None


def _probe_worker() -> dict | None:
    st = _worker_read_state()
    if st and (_worker_send(st, {"op": "ping"}, timeout=0.5) or {}).get("ok"):
        return st
    return None


def _ensure_worker(timeout_start: float = 3.0) -> dict | None:
    """Devuelve el estado de un worker semantico local vivo; si no existe, lo arranca bajo demanda.

    Candado de arranque con doble comprobacion: aunque muchos procesos lleguen a la vez en frio,
    solo uno lanza el hijo y los demas esperan y lo encuentran vivo.
    """
    if not _worker_enabled():
        return None
    ext = _worker_externo()
    if ext is not None:
        ok = ext and (_worker_send(ext, {"op": "ping"}, timeout=2.0) or {}).get("ok")
        return ext if ok else None
    st = _probe_worker()
    if st:
        return st
    boot = FileLock(_worker_lock_path("boot"), timeout=12.0)
    if not boot.acquire():
        return _probe_worker()
    try:
        st = _probe_worker()
        if st:
            return st
        return _spawn_worker(timeout_start)
    finally:
        boot.release()


def _spawn_worker(timeout_start: float) -> dict | None:
    idle_s = float(os.environ.get("MEM_WORKER_IDLE_S", str(_WORKER_IDLE_DEFAULT)) or _WORKER_IDLE_DEFAULT)
    env = dict(os.environ)
    env["MEM_IS_WORKER"] = "1"
    env["MEM_WORKER_STATE"] = str(_worker_state_path())  # el hijo usa exactamente la misma ruta que el cliente
    env.pop("MEM_NO_LOCAL_ONNX", None)  # el trabajador es justo quien carga los modelos
    cmd = [sys.executable, str(Path(__file__).resolve()), "_semantic-worker", "--idle", str(idle_s)]
    kw: dict = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, "env": env}
    if os.name == "nt":
        kw["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "DETACHED_PROCESS", 0)
    else:
        kw["start_new_session"] = True
    try:
        subprocess.Popen(cmd, **kw)
    except Exception:
        return None
    deadline = time.monotonic() + timeout_start
    while time.monotonic() < deadline:
        time.sleep(0.05)
        st = _probe_worker()
        if st:
            return st
    return None


def _stop_semantic_worker() -> bool:
    """Para el trabajador compatible y, sin rutas forzadas, tambien el anterior por usuario
    (~/.certeza/semantic-worker.json), que lanzan los proyectos aun sin propagar."""
    estados = [_worker_read_state()]
    if not any(os.environ.get(v) for v in ("MEM_WORKER_STATE", "MEM_WORKER_DIR", "MEM_WORKER_LOCAL")):
        estados.append(_worker_read_state(Path.home() / ".certeza" / "semantic-worker.json"))
    parado = False
    for st in estados:
        if st:
            resp = _worker_send(st, {"op": "shutdown"}, timeout=2.0)
            parado = bool(resp and resp.get("ok")) or parado
    return parado


def _worker_alive_lock() -> FileLock:
    return FileLock(_worker_lock_path("alive"), timeout=0)


def _run_semantic_worker(idle_s: float = _WORKER_IDLE_DEFAULT) -> bool:
    """Un solo worker por usuario y huella: candado exclusivo de vida antes de cargar nada.

    Si otro worker vivo ya lo tiene, sale al momento sin abrir puerto ni cargar ONNX. Devuelve si sirvio.
    """
    alive = _worker_alive_lock()
    if not alive.acquire():
        return False
    try:
        _serve_semantic_worker(idle_s)
        return True
    finally:
        alive.release()


def _crear_socket_worker(host: str = "127.0.0.1", port: int = 0):
    """Crea y enlaza el socket del worker, por defecto en 127.0.0.1:0 (MEM_WORKER_BIND y MEM_WORKER_PORT lo cambian
    para un servicio de modelos en una red privada; el reto HMAC sigue igual).

    En Windows evita SO_REUSEADDR (que permite secuestrar puertos en uso) y activa SO_EXCLUSIVEADDRUSE
    si la plataforma lo ofrece; en POSIX mantiene SO_REUSEADDR."""
    import socket

    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    if os.name == "nt":
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            srv.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    else:
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind((host, port))
    return srv


def _serve_semantic_worker(idle_s: float, clock=time.monotonic, backend=None, poll: float = 0.5) -> None:
    """Worker semantico local bajo demanda: escucha solo en 127.0.0.1 y se cierra tras `idle_s` sin inferencia.

    El TTL cuenta desde la ultima inferencia terminada (embed o rerank): los ping, que hacen los clientes solo
    para saber si sigue vivo, no lo renuevan. `clock`, `backend(op, req)` y `poll` permiten probarlo sin modelos
    ni esperas largas."""
    import itertools
    import queue
    import secrets
    import socket
    import threading

    state_p = _worker_state_path()
    state_p.parent.mkdir(parents=True, exist_ok=True)
    lock_p = state_p.with_suffix(".lock")
    with FileLock(lock_p, timeout=5.0):
        existing = _worker_read_state()
        if existing and (_worker_send(existing, {"op": "ping"}, timeout=0.5) or {}).get("ok"):
            return
        srv = _crear_socket_worker(os.environ.get("MEM_WORKER_BIND", "").strip() or "127.0.0.1",
                                   int(os.environ.get("MEM_WORKER_PORT", "0") or 0))
        srv.listen(16)
        srv.settimeout(poll)
        port = srv.getsockname()[1]
        token = _worker_token_archivo() or secrets.token_hex(16)
        state = {
            "host": "127.0.0.1",
            "port": port,
            "token": token,
            "pid": os.getpid(),
            "models_dir": str(MODELS_DIR.resolve(strict=False)),
            "version": MOTOR_VERSION,
            "protocolo": WORKER_PROTOCOLO,
            "idle_s": idle_s,
        }
        tmp = state_p.with_name(f".{state_p.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
        if os.name != "nt":
            try:
                os.chmod(tmp, 0o600)
            except OSError:
                pass
        _replace_retry(tmp, state_p)

    local_models: dict[tuple[str, str], dict] = {}

    def _get_local(model_name: str, rel: str, pooling: str = "", par: bool = False) -> dict:
        key = (model_name, rel)
        if key not in local_models:
            base = _load_onnx(MODELS_DIR / model_name, rel, par=par and RERANK_PARALELO)
            if pooling:
                base["pooling"] = pooling
            local_models[key] = base
        elif pooling and "pooling" not in local_models[key]:
            local_models[key]["pooling"] = pooling
        return local_models[key]

    def _infer(op: str, req: dict) -> dict:
        if backend is not None:
            return backend(op, req)
        if op == "embed":
            m = _get_local(str(req["model"]), str(req["rel"]), str(req.get("pooling", "mean")))
            arr = embed_texts(m, list(req.get("texts") or []), batch_size=int(req.get("batch_size", 1)))
            return {"ok": True, "vectors": arr.tolist()}
        m = _get_local(str(req["model"]), str(req["rel"]), par=True)
        pairs = [(str(a), str(b)) for a, b in (req.get("pairs") or [])]
        return {"ok": True, "scores": rerank_pairs(m, pairs)}

    # Conexiones en hilos ligeros de E/S (el ping se contesta al momento) y un solo hilo de inferencia ONNX que
    # saca trabajos de una cola de prioridad: consultas antes que indexado. Un embed largo se hace en micro-lotes y
    # vuelve a la cola entre uno y otro, asi una consulta que llega en medio espera como mucho un micro-lote.
    cola: queue.PriorityQueue = queue.PriorityQueue()
    turno = itertools.count()
    parar = threading.Event()
    candado = threading.Lock()
    marcas = {"ultima": clock(), "activas": 0}
    huecos = threading.BoundedSemaphore(WORKER_CONEXIONES)

    def _borrar_estado() -> None:
        try:
            cur = json.loads(state_p.read_text(encoding="utf-8")) if state_p.is_file() else {}
            if cur.get("token") == token:
                state_p.unlink(missing_ok=True)
        except Exception:
            pass

    def _terminar(trabajo: dict, resp: dict) -> None:
        trabajo["resp"] = resp
        trabajo["hecho"].set()

    def _inferencia() -> None:
        while True:
            _, _, trabajo = cola.get()
            if trabajo is None:
                break
            if parar.is_set():
                _terminar(trabajo, {"ok": False, "error": "shutdown"})
                continue
            req = trabajo["req"]
            try:
                textos = trabajo["textos"]
                if trabajo["op"] == "embed" and len(textos) > trabajo["lote"]:
                    trozo = textos[trabajo["hechos"]:trabajo["hechos"] + trabajo["lote"]]
                    resp = _infer("embed", {**req, "texts": trozo})
                    if resp.get("ok"):
                        trabajo["vectores"].extend(resp.get("vectors") or [])
                        trabajo["hechos"] += len(trozo)
                        if trabajo["hechos"] < len(textos):
                            with candado:
                                marcas["ultima"] = clock()
                            cola.put((trabajo["prio"], trabajo["turno"], trabajo))  # cede el paso a las consultas
                            continue
                        resp = {**resp, "vectors": trabajo["vectores"]}
                else:
                    resp = _infer(trabajo["op"], req)
            except Exception as exc:
                resp = {"ok": False, "error": f"{type(exc).__name__}: {exc}"[:300]}
            with candado:
                marcas["ultima"] = clock()
            _terminar(trabajo, resp)

    def _encolar(op: str, req: dict) -> dict:
        textos = list(req.get("texts") or []) if op == "embed" else []
        bs = max(1, int(req.get("batch_size", 1) or 1))
        consulta = op == "rerank" or len(textos) <= WORKER_EMBED_CONSULTA
        trabajo = {"op": op, "req": req, "textos": textos, "hechos": 0, "vectores": [], "hecho": threading.Event(),
                   "prio": 0 if consulta else 1, "turno": next(turno),
                   # Multiplo de batch_size: los lotes internos de embed_texts quedan iguales que sin trocear.
                   "lote": bs * max(1, WORKER_MICRO_LOTE // bs)}
        cola.put((trabajo["prio"], trabajo["turno"], trabajo))
        while not trabajo["hecho"].wait(1.0):
            if not motor_hilo.is_alive():  # llego tras el cierre: nadie lo va a atender
                return {"ok": False, "error": "shutdown"}
        return trabajo["resp"]

    def _atender(conn) -> None:
        try:
            conn.settimeout(30.0)
            conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            fh = conn.makefile("rb")
            line = fh.readline(16 * 1024 * 1024)
            req = json.loads(line.decode("utf-8")) if line.strip() else {}
            autorizado = False
            if isinstance(req, dict) and isinstance(req.get("hello"), str) and len(req["hello"]) == 32:
                nonce_c, nonce_s = req["hello"], secrets.token_hex(16)
                prueba = {"nonce": nonce_s, "proof": _worker_firma(token, "s", nonce_c, nonce_s)}
                conn.sendall((json.dumps(prueba) + "\n").encode("utf-8"))
                line = fh.readline(16 * 1024 * 1024)
                req = json.loads(line.decode("utf-8")) if line.strip() else {}
                autorizado = isinstance(req, dict) and secrets.compare_digest(
                    str(req.get("auth", "")), _worker_firma(token, "c", nonce_c, nonce_s))
            elif isinstance(req, dict):
                # Clientes anteriores al reto (proyectos aun sin propagar): token directo.
                autorizado = secrets.compare_digest(str(req.get("token", "")), token)
            if not autorizado:
                resp: dict = {"ok": False, "error": "unauthorized"}
            else:
                op = req.get("op")
                if op == "ping":
                    resp = {"ok": True, "pid": os.getpid(), "models_dir": state["models_dir"], "idle_s": idle_s,
                            "protocolo": WORKER_PROTOCOLO}
                elif op == "shutdown":
                    resp = {"ok": True}
                    parar.set()
                    _borrar_estado()  # antes de contestar: quien pidio parar ya no lo encuentra
                elif op in ("embed", "rerank"):
                    resp = _encolar(op, req)
                else:
                    resp = {"ok": False, "error": f"op desconocida: {op}"}
            conn.sendall((json.dumps(resp, ensure_ascii=False) + "\n").encode("utf-8"))
        except Exception as exc:
            try:
                conn.sendall((json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"[:300]}) + "\n").encode("utf-8"))
            except Exception:
                pass
        finally:
            try:
                conn.close()
            except Exception:
                pass
            with candado:
                marcas["activas"] -= 1
            huecos.release()

    motor_hilo = threading.Thread(target=_inferencia, name="certeza-inferencia", daemon=True)
    motor_hilo.start()
    try:
        while not parar.is_set():
            with candado:
                # El TTL cuenta desde la ultima inferencia terminada y nunca corta una conexion en curso.
                if marcas["activas"] == 0 and clock() - marcas["ultima"] >= max(0.5, idle_s):
                    break
            if not huecos.acquire(timeout=poll):
                continue
            try:
                conn, _ = srv.accept()
            except socket.timeout:
                huecos.release()
                continue
            with candado:
                marcas["activas"] += 1
            threading.Thread(target=_atender, args=(conn,), name="certeza-conexion", daemon=True).start()
    finally:
        parar.set()
        cola.put((2, -1, None))  # tras lo pendiente, que el hilo de inferencia contesta con "shutdown"
        try:
            srv.close()
        except Exception:
            pass
        _borrar_estado()

