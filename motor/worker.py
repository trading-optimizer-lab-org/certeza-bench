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
    """Por defecto ningun cliente carga ONNX en proceso cuando el trabajador esta activo: evita que N
    consultas en paralelo levanten N modelos (~640 MB y varios hilos cada una) y saturen la CPU. Si el
    trabajador no responde, la busqueda degrada limpiamente a FTS5/BM25. Con MEM_NO_WORKER=1 (pruebas,
    evaluar.py) o MEM_ALLOW_LOCAL_ONNX=1 se permite carga local; MEM_NO_LOCAL_ONNX=1 siempre la prohibe."""
    if os.environ.get("MEM_NO_LOCAL_ONNX") == "1":
        return True
    return _worker_enabled() and os.environ.get("MEM_ALLOW_LOCAL_ONNX") != "1"


def _fijar_raiz_worker(root: Path | None) -> None:
    global _WORKER_RAIZ
    _WORKER_RAIZ = root


def _worker_clave() -> str:
    """Huella de compatibilidad: protocolo, carpeta de modelos y modelos forzados por variable de entorno
    (pruebas de otra variante). Sin variables forzadas, todos los proyectos del usuario dan la misma."""
    import hashlib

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


_WORKER_CONN_LOCK = None
_WORKER_CONN: dict = {}  # (host, port, token) -> (sock, fh)


def _worker_conn_close(key=None) -> None:
    keys = list(_WORKER_CONN) if key is None else ([key] if key in _WORKER_CONN else [])
    for k in keys:
        pair = _WORKER_CONN.pop(k, None)
        if pair is not None:
            for obj in pair:
                try:
                    obj.close()
                except Exception:
                    pass


def _worker_send_ka(state: dict, payload: dict, timeout: float = 30.0) -> dict | None:
    """Reutiliza la conexion TCP+HMAC autenticada con el worker dentro del mismo proceso cliente
    (evita 3-5 handshakes TCP+HMAC por consulta). Si el socket murio, reconecta una vez."""
    import hmac
    import secrets
    import socket

    host = state.get("host") or "127.0.0.1"
    port = int(state["port"])
    token = str(state["token"])
    key = (host, port, token)
    for intento in range(2):
        pair = _WORKER_CONN.get(key)
        if pair is not None:
            sock, fh = pair
            try:
                sock.settimeout(timeout)
                req = {**payload, "ka": True}
                sock.sendall((json.dumps(req, ensure_ascii=False) + "\n").encode("utf-8"))
                line = fh.readline().rstrip(b"\n")
                if line:
                    resp = json.loads(line.decode("utf-8"))
                    if isinstance(resp, dict):
                        return resp
            except TimeoutError:
                _worker_conn_close(key)
                return {"ok": False, "error": "timeout"}
            except Exception:
                _worker_conn_close(key)
                if intento == 1:
                    return None
        # Abrir conexion nueva con reto HMAC mutuo
        nonce_c = secrets.token_hex(16)
        try:
            sock = socket.create_connection((host, port), timeout=timeout)
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            sock.settimeout(timeout)
            fh = sock.makefile("rb")
            sock.sendall((json.dumps({"hello": nonce_c}) + "\n").encode("utf-8"))
            hola = json.loads(fh.readline(4096).decode("utf-8"))
            nonce_s = str(hola.get("nonce", ""))
            if len(nonce_s) != 32 or not hmac.compare_digest(
                    str(hola.get("proof", "")), _worker_firma(token, "s", nonce_c, nonce_s)):
                fh.close()
                sock.close()
                return None
            req = {**payload, "auth": _worker_firma(token, "c", nonce_c, nonce_s), "ka": True}
            sock.sendall((json.dumps(req, ensure_ascii=False) + "\n").encode("utf-8"))
            try:
                line = fh.readline().rstrip(b"\n")
            except TimeoutError:
                fh.close()
                sock.close()
                return {"ok": False, "error": "timeout"}
            if not line:
                fh.close()
                sock.close()
                return None
            resp = json.loads(line.decode("utf-8"))
            if isinstance(resp, dict) and resp.get("ok") and payload.get("op") != "shutdown":
                _WORKER_CONN[key] = (sock, fh)
            else:
                fh.close()
                sock.close()
            return resp if isinstance(resp, dict) else None
        except Exception:
            return None
    return None


def _worker_send(state: dict, payload: dict, timeout: float = 30.0) -> dict | None:
    """Prueba mutua antes de hablar: el trabajador firma el reto del cliente con el token y solo entonces el
    cliente manda la consulta firmada. El token nunca viaja, y quien escuche en un puerto huerfano no recibe
    ni el token ni la consulta."""
    if payload.get("op") in ("embed", "rerank", "embed_search"):
        return _worker_send_ka(state, payload, timeout=timeout)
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
            try:
                line = fh.readline().rstrip(b"\n")
            except TimeoutError:
                return {"ok": False, "error": "timeout"}
        if not line:
            return None
        resp = json.loads(line.decode("utf-8"))
        return resp if isinstance(resp, dict) else None
    except Exception:
        return None


def _worker_fast_state() -> dict | None:
    """Devuelve el estado del worker vivo sin hacer ping TCP si el archivo de estado apunta a un PID vivo.
    Si no existe (arranque en frio) o es externo, cae a _ensure_worker()."""
    if not _worker_enabled():
        return None
    if os.environ.get("MEM_WORKER_ADDR", "").strip():
        return _ensure_worker()
    st = _worker_read_state()
    if st is not None:
        return st
    return _ensure_worker()


def _remote_call(ctx: dict, payload: dict) -> dict | None:
    """Envia una inferencia al trabajador. Si no responde o estaba cerrando (p. ej. por TTL), su direccion ya
    no vale: se olvida y se reconecta una sola vez. Si expiro por carga (timeout) o devolvio error, no duplica
    el trabajo reintentando en caliente. Sin respuesta y con _no_local_onnx() lanza SemanticUnavailable (la
    busqueda degrada a FTS5/BM25 sin cargar ONNX en proceso)."""
    st = ctx.get("worker") or _ensure_worker()
    resp = _worker_send(st, payload) if st else None
    if resp is None or (not resp.get("ok") and resp.get("error") == "shutdown"):
        _worker_conn_close()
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
    import subprocess

    idle_s = float(os.environ.get("MEM_WORKER_IDLE_S", str(_WORKER_IDLE_DEFAULT)) or _WORKER_IDLE_DEFAULT)
    env = dict(os.environ)
    env["MEM_IS_WORKER"] = "1"
    env["MEM_WORKER_STATE"] = str(_worker_state_path())  # el hijo usa exactamente la misma ruta que el cliente
    env.pop("MEM_NO_LOCAL_ONNX", None)  # el trabajador es justo quien carga los modelos
    # Evita que OpenBLAS de numpy reserve cientos de MB de hilos ociosos en el proceso del worker.
    for _blas_var in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"):
        env.setdefault(_blas_var, "1")
    script = Path(__file__).resolve()
    if script.name == "_mem_motor.py" and (script.parent / "mem.py").is_file():
        script = script.parent / "mem.py"  # reutiliza __pycache__/_mem_motor.*.pyc (~280 ms menos al arrancar)
    cmd = [sys.executable, str(script), "_semantic-worker", "--idle", str(idle_s)]
    kw: dict = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, "env": env}
    if os.name == "nt":
        kw["creationflags"] = (
            getattr(subprocess, "CREATE_NO_WINDOW", 0)
            | getattr(subprocess, "DETACHED_PROCESS", 0)
            | getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0x00004000)
        )
    else:
        kw["start_new_session"] = True
    try:
        subprocess.Popen(cmd, **kw)
    except Exception:
        return None
    deadline = time.monotonic() + timeout_start
    while time.monotonic() < deadline:
        time.sleep(0.01)
        st = _worker_read_state()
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
    _worker_conn_close()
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
    if os.name == "nt":
        try:
            import ctypes

            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            k32.GetCurrentProcess.restype = ctypes.c_void_p
            k32.SetPriorityClass.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
            k32.SetPriorityClass(k32.GetCurrentProcess(), 0x00004000)  # BELOW_NORMAL_PRIORITY_CLASS
        except Exception:
            pass
    elif hasattr(os, "nice"):
        try:
            os.nice(10)
        except OSError:
            pass
    try:
        _serve_semantic_worker(idle_s)
        return True
    finally:
        alive.release()


def _cliente_desconectado(conn) -> bool:
    """Detecta si el cliente cerro el socket mientras espera la inferencia (protocolo de 1 linea por conexion)."""
    if conn is None:
        return False
    import select
    import socket

    try:
        r, _, _ = select.select([conn], [], [], 0.0)
        if not r:
            return False
        return conn.recv(1, socket.MSG_PEEK) == b""
    except (OSError, ValueError):
        return True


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


_TRIM_FN_CACHE: list = []


def _init_trim_memory() -> None:
    if _TRIM_FN_CACHE:
        return
    try:
        if os.name == "nt":
            import ctypes
            from ctypes import wintypes

            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            psapi = ctypes.WinDLL("psapi", use_last_error=True)
            k32.GetCurrentProcess.restype = ctypes.c_void_p
            psapi.EmptyWorkingSet.argtypes = [ctypes.c_void_p]
            psapi.EmptyWorkingSet.restype = wintypes.BOOL
            proc = k32.GetCurrentProcess()
            _TRIM_FN_CACHE.append(lambda: psapi.EmptyWorkingSet(proc))
        else:
            import ctypes

            libc = ctypes.CDLL("libc.so.6")
            if hasattr(libc, "malloc_trim"):
                libc.malloc_trim.argtypes = [ctypes.c_size_t]
                libc.malloc_trim.restype = ctypes.c_int
                _TRIM_FN_CACHE.append(lambda: libc.malloc_trim(0))
            else:
                _TRIM_FN_CACHE.append(lambda: None)
    except Exception:
        _TRIM_FN_CACHE.append(lambda: None)


def _trim_process_memory() -> None:
    """Devuelve al SO las paginas inactivas del working set (Windows) o el heap libre (Linux) con 0% CPU."""
    if not _TRIM_FN_CACHE:
        _init_trim_memory()
    try:
        _TRIM_FN_CACHE[0]()
    except Exception:
        pass


def _serve_semantic_worker(idle_s: float, clock=time.monotonic, backend=None, poll: float = 0.5) -> None:
    """Worker semantico local bajo demanda: escucha solo en 127.0.0.1 y se cierra tras `idle_s` sin inferencia.

    El TTL cuenta desde la ultima inferencia terminada (embed o rerank): los ping, que hacen los clientes solo
    para saber si sigue vivo, no lo renuevan. `clock`, `backend(op, req)` y `poll` permiten probarlo sin modelos
    ni esperas largas."""
    import gc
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
    local_rerank_keys: set[tuple[str, str]] = set()
    models_lock = threading.Lock()
    embed_cache: "collections.OrderedDict" = collections.OrderedDict()
    embed_cache_lock = threading.Lock()
    proj_vec_cache: "collections.OrderedDict" = collections.OrderedDict()
    proj_vec_lock = threading.Lock()
    bulk_embed_lock = threading.Lock()
    PROJ_CACHE_MAX = 4
    PROJ_CACHE_BYTES = 16 * 1024 * 1024  # tope estricto <= 16 MB para matrices cuantizadas por proyecto
    preloading: dict[tuple[str, str], threading.Thread] = {}

    def _get_local(model_name: str, rel: str, pooling: str = "", par: bool = False) -> dict:
        key = (model_name, rel)
        t_pre = preloading.get(key)
        if t_pre is not None and t_pre.is_alive() and t_pre is not threading.current_thread():
            t_pre.join()
        with models_lock:
            if key in local_models:
                if pooling and "pooling" not in local_models[key]:
                    local_models[key]["pooling"] = pooling
                return local_models[key]
        base = _load_onnx(MODELS_DIR / model_name, rel, par=par and RERANK_PARALELO)
        if pooling:
            base["pooling"] = pooling
        with models_lock:
            local_models[key] = base
            if par:
                local_rerank_keys.add(key)
        return base

    # Pre-calentamiento en segundo plano de librerias base, tokenizador y embedder por defecto.
    if backend is None:
        spec_emb = _pick({}, "MEM_EMBEDDER", "embedder", SEM_MODELS, None)

        def _warm_tok() -> None:
            try:
                if spec_emb is not None:
                    tok_p = MODELS_DIR / spec_emb[0] / "tokenizer.json"
                    if tok_p.is_file():
                        _load_tokenizer(tok_p, max_length=160)
            except Exception:
                pass

        def _warm_imports() -> None:
            for _v in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"):
                os.environ.setdefault(_v, "1")
            _init_trim_memory()
            try:
                import numpy  # noqa: F401
                import onnxruntime  # noqa: F401
                _pool_rerank(onnx_hilos())
                if spec_emb is not None:
                    _get_local(spec_emb[0], spec_emb[1], spec_emb[3], par=False)
            except Exception:
                pass

        if spec_emb is not None:
            threading.Thread(target=_warm_tok, name="certeza-warm-tok", daemon=True).start()
        t_warm = threading.Thread(target=_warm_imports, name="certeza-warm-imp", daemon=True)
        if spec_emb is not None:
            preloading[(spec_emb[0], spec_emb[1])] = t_warm
        t_warm.start()

    def _preload_async(model_name: str, rel: str) -> None:
        key = (model_name, rel)
        with models_lock:
            if key in local_models or (key in preloading and preloading[key].is_alive()):
                return
            t = threading.Thread(target=lambda: _get_local(model_name, rel, par=True),
                                 name="certeza-preload", daemon=True)
            preloading[key] = t
        t.start()

    def _unload_rerankers() -> bool:
        descargados = 0
        with models_lock:
            for key in list(local_rerank_keys):
                m = local_models.pop(key, None)
                local_rerank_keys.discard(key)
                if m is not None:
                    p = m.get("path")
                    if p is not None:
                        _ONNX_PROCESO.pop(str(Path(p).resolve()), None)
                    descargados += 1
        if descargados:
            gc.collect()
            _trim_process_memory()
        return descargados > 0

    def _get_cached_embed_np(model_n: str, rel_n: str, pool_n: str, texts: list[str], batch_size: int = 1):
        """Obtiene matriz float32 (N, dim) usando embed_cache compacta en bytes float16 (1,5 KB/vector)."""
        import numpy as np  # type: ignore

        claves = [(model_n, rel_n, pool_n, t) for t in texts]
        out_raw: list[bytes | None] = [None] * len(texts)
        faltan_idx: list[int] = []
        if CACHE_ON:
            with embed_cache_lock:
                for i, k in enumerate(claves):
                    v = embed_cache.get(k)
                    if v is not None:
                        embed_cache.move_to_end(k)
                        out_raw[i] = v
                    else:
                        faltan_idx.append(i)
        else:
            faltan_idx = list(range(len(texts)))
        if faltan_idx:
            m = _get_local(model_n, rel_n, pool_n)
            raw_arr = embed_texts(m, [texts[i] for i in faltan_idx], batch_size=batch_size)
            arr = raw_arr if isinstance(raw_arr, np.ndarray) else np.asarray(raw_arr.tolist(), dtype=np.float32)
            for pos, i in enumerate(faltan_idx):
                b = arr[pos].astype(np.float16).tobytes()
                out_raw[i] = b
                if CACHE_ON:
                    with embed_cache_lock:
                        embed_cache[claves[i]] = b
                        embed_cache.move_to_end(claves[i])
                        while len(embed_cache) > CACHE_PARES_MAX:
                            embed_cache.popitem(last=False)
        dim = len(out_raw[0]) // 2 if out_raw and out_raw[0] else 1
        return np.frombuffer(b"".join(out_raw), dtype=np.float16).reshape(len(texts), dim).astype(np.float32)  # type: ignore[arg-type]

    def _get_proj_matrix(db_path_s: str, db_id: str, gen: int, vec_key: str, inc_over: bool) -> dict | None:
        """Carga en el worker la matriz de vectores de un proyecto en formato compacto int8+escala (<= 16 MB LRU)."""
        ck = (db_path_s, db_id, gen, vec_key, inc_over)
        with proj_vec_lock:
            ent = proj_vec_cache.get(ck)
            if ent is not None:
                proj_vec_cache.move_to_end(ck)
                return ent
        db_p = Path(db_path_s)
        if not db_p.is_file():
            return None
        import struct
        import numpy as np  # type: ignore

        conn_ro = connect_ro(db_p)
        try:
            status = "" if inc_over else "AND d.status != 'overturned'"
            rows = conn_ro.execute(
                f"SELECT v.id, v.vec FROM docs_vec v JOIN docs d ON d.id = v.id "
                f"WHERE d.sem_ok = 1 AND v.text_hash = ? || ':' || d.sem_hash {status} ORDER BY v.id, v.ord",
                (vec_key,),
            ).fetchall()
        finally:
            conn_ro.close()
        if not rows:
            return {"ids": [], "fmt": "empty", "mat": None, "scales": None, "nbytes": 0}
        ids = [r[0] for r in rows]
        blobs = [r[1] for r in rows]
        if all(len(b) > 6 and b[:2] == _VEC_Q8_MAGIC for b in blobs):
            scales = np.fromiter((struct.unpack_from("<f", b, 2)[0] for b in blobs),
                                 dtype=np.float32, count=len(blobs))
            dim = len(blobs[0]) - 6
            mat = np.frombuffer(b"".join(memoryview(b)[6:] for b in blobs), dtype=np.int8).reshape(len(blobs), dim)
            ent = {"ids": ids, "fmt": "q8", "mat": mat, "scales": scales,
                   "nbytes": int(mat.nbytes + scales.nbytes + len(ids) * 64)}
        elif all(not (len(b) > 6 and b[:2] == _VEC_Q8_MAGIC) for b in blobs):
            dim = len(blobs[0]) // 2
            mat = np.frombuffer(b"".join(blobs), dtype=np.float16).reshape(len(blobs), dim)
            ent = {"ids": ids, "fmt": "f16", "mat": mat, "scales": None,
                   "nbytes": int(mat.nbytes + len(ids) * 64)}
        else:
            mat = _unpack_vec_np(blobs, np).astype(np.float16)
            ent = {"ids": ids, "fmt": "f16", "mat": mat, "scales": None,
                   "nbytes": int(mat.nbytes + len(ids) * 64)}
        with proj_vec_lock:
            proj_vec_cache[ck] = ent
            proj_vec_cache.move_to_end(ck)
            while len(proj_vec_cache) > 1 and (
                    len(proj_vec_cache) > PROJ_CACHE_MAX
                    or sum(e["nbytes"] for e in proj_vec_cache.values()) > PROJ_CACHE_BYTES):
                proj_vec_cache.popitem(last=False)
        return ent

    def _infer(op: str, req: dict) -> dict:
        if backend is not None:
            if op == "embed_search":
                return {"ok": False, "error": "unsupported"}
            return backend(op, req)
        if op == "embed_search":
            pl = req.get("preload")
            if isinstance(pl, list) and len(pl) == 2:
                _preload_async(str(pl[0]), str(pl[1]))
            ent = _get_proj_matrix(str(req["db_path"]), str(req["db_id"]), int(req["gen"]),
                                   str(req["vec_key"]), bool(req.get("include_overturned")))
            if ent is None or ent["mat"] is None or not ent["ids"]:
                return {"ok": True, "empty": True}
            import numpy as np  # type: ignore

            qv = _get_cached_embed_np(str(req["model"]), str(req["rel"]), str(req.get("pooling", "mean")),
                                      [str(req["text"])], batch_size=1)[0]
            mat = ent["mat"]
            if ent["fmt"] == "q8":
                sims = (mat.astype(np.float32) @ qv) * ent["scales"]
            else:
                sims = mat.astype(np.float32) @ qv
            sims_list = sims.tolist()
            ids_all = ent["ids"]
            best_sim: dict[str, float] = {}
            best_ord: dict[str, int] = {}
            ord_count: dict[str, int] = {}
            chunk_sims_all: dict[str, list[float]] = {}
            for cid, s in zip(ids_all, sims_list):
                ord_c = ord_count.get(cid, 0)
                ord_count[cid] = ord_c + 1
                chunk_sims_all.setdefault(cid, []).append(s)
                if cid not in best_sim or s > best_sim[cid]:
                    best_sim[cid] = s
                    best_ord[cid] = ord_c
            order_ids = sorted(best_sim, key=best_sim.__getitem__, reverse=True)
            doc_sims = [best_sim[cid] for cid in order_ids]
            n = len(doc_sims)
            mean = sum(doc_sims) / n
            std = math.sqrt(sum((x - mean) ** 2 for x in doc_sims) / n) + 1e-6
            s_ord = doc_sims  # ya ordenado descendente
            mid = n // 2
            med = float(s_ord[mid]) if (n & 1) else 0.5 * (s_ord[mid - 1] + s_ord[mid])
            top_k = max(2, int(req.get("top_k", RERANK_BUDGET)))
            cand_sim = float(req.get("cand_sim", -1.0))
            top_ids = order_ids[:2] + [cid for cid in order_ids[2:top_k] if best_sim[cid] >= cand_sim]
            keep = set(top_ids) | {str(x) for x in (req.get("lex_ids") or [])}
            return {
                "ok": True,
                "n": n, "mean": mean, "std": std, "med": med,
                "top_ids": top_ids,
                "sim_by_id": {cid: best_sim[cid] for cid in keep if cid in best_sim},
                "best_ord": {cid: best_ord[cid] for cid in keep if cid in best_ord},
                "chunk_sims": {cid: chunk_sims_all[cid] for cid in keep if cid in chunk_sims_all},
                "qv": qv.tolist(),
            }
        if op == "embed":
            pl = req.get("preload")
            if isinstance(pl, list) and len(pl) == 2:
                _preload_async(str(pl[0]), str(pl[1]))
            model_n = str(req["model"])
            rel_n = str(req["rel"])
            pool_n = str(req.get("pooling", "mean"))
            texts = list(req.get("texts") or [])
            fmt = str(req.get("fmt") or "")
            bs = int(req.get("batch_size", 1))
            if CACHE_ON and texts and len(texts) <= WORKER_EMBED_CONSULTA and not fmt:
                arr = _get_cached_embed_np(model_n, rel_n, pool_n, texts, batch_size=bs)
                return {"ok": True, "vectors": arr.tolist()}
            m = _get_local(model_n, rel_n, pool_n)
            if len(texts) > WORKER_EMBED_CONSULTA:
                with bulk_embed_lock:
                    arr = embed_texts(m, texts, batch_size=bs)
            else:
                arr = embed_texts(m, texts, batch_size=bs)
            if fmt == "q8":
                import base64

                np_m = m.get("np")
                blobs = [_pack_vec_bytes(arr[i], np_m) for i in range(len(texts))]
                stride = len(blobs[0]) if blobs else 0
                return {"ok": True, "vecs_b64": base64.b64encode(b"".join(blobs)).decode("ascii"), "stride": stride}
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
    trim_s = float(os.environ.get("MEM_WORKER_TRIM_S", "5.0") or 5.0)
    rer_idle_s = float(os.environ.get("MEM_WORKER_RERANK_IDLE_S", "45.0") or 45.0)
    marcas = {"ultima": clock(), "activas": 0, "trimmed": False, "en_vuelo": 0}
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
            if trabajo["cancelado"].is_set():
                _terminar(trabajo, {"ok": False, "error": "cancelled"})
                continue
            with candado:
                marcas["en_vuelo"] += 1
                marcas["trimmed"] = False
            req = trabajo["req"]
            try:
                textos = trabajo["textos"]
                if trabajo["op"] == "embed" and len(textos) > trabajo["lote"]:
                    trozo = textos[trabajo["hechos"]:trabajo["hechos"] + trabajo["lote"]]
                    resp = _infer("embed", {**req, "texts": trozo})
                    if resp.get("ok"):
                        if "vecs_b64" in resp:
                            import base64

                            trabajo.setdefault("blobs", []).append(base64.b64decode(resp["vecs_b64"]))
                            trabajo["stride"] = resp.get("stride", 0)
                        else:
                            trabajo["vectores"].extend(resp.get("vectors") or [])
                        trabajo["hechos"] += len(trozo)
                        if trabajo["hechos"] < len(textos):
                            with candado:
                                marcas["ultima"] = clock()
                                marcas["en_vuelo"] -= 1
                            if trabajo["cancelado"].is_set():
                                _terminar(trabajo, {"ok": False, "error": "cancelled"})
                                continue
                            cola.put((trabajo["prio"], trabajo["turno"], trabajo))  # cede el paso a las consultas
                            continue
                        if "blobs" in trabajo:
                            import base64

                            resp = {"ok": True, "vecs_b64": base64.b64encode(b"".join(trabajo["blobs"])).decode("ascii"),
                                    "stride": trabajo.get("stride", 0)}
                        else:
                            resp = {**resp, "vectors": trabajo["vectores"]}
                else:
                    resp = _infer(trabajo["op"], req)
            except Exception as exc:
                resp = {"ok": False, "error": f"{type(exc).__name__}: {exc}"[:300]}
            hacer_trim_ws = False
            with candado:
                marcas["ultima"] = clock()
                marcas["en_vuelo"] -= 1
                marcas["hechas"] = marcas.get("hechas", 0) + 1
                if backend is None and marcas["en_vuelo"] == 0 and marcas["hechas"] % 5 == 0:
                    hacer_trim_ws = True
            _terminar(trabajo, resp)
            if hacer_trim_ws and os.name == "nt":
                # En rafagas largas sin pausa, podar paginas mmap frias solo si el WS supera el techo (~340 MB).
                try:
                    import ctypes
                    from ctypes import wintypes

                    class _PMC(ctypes.Structure):
                        _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                                    ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                                    ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]

                    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
                    psapi = ctypes.WinDLL("psapi", use_last_error=True)
                    k32.GetCurrentProcess.restype = ctypes.c_void_p
                    psapi.GetProcessMemoryInfo.argtypes = [ctypes.c_void_p, ctypes.POINTER(_PMC), wintypes.DWORD]
                    pmc = _PMC()
                    pmc.cb = ctypes.sizeof(_PMC)
                    if psapi.GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(pmc), pmc.cb):
                        if pmc.WorkingSetSize > 340 * 1024 * 1024:
                            _trim_process_memory()
                except Exception:
                    pass

    def _encolar(op: str, req: dict, conn=None) -> dict:
        textos = list(req.get("texts") or []) if op == "embed" else []
        bs = max(1, int(req.get("batch_size", 1) or 1))
        consulta = op in ("rerank", "embed_search") or len(textos) <= WORKER_EMBED_CONSULTA
        trabajo = {"op": op, "req": req, "textos": textos, "hechos": 0, "vectores": [], "hecho": threading.Event(),
                   "cancelado": threading.Event(), "prio": 0 if consulta else 1, "turno": next(turno),
                   # Multiplo de batch_size: los lotes internos de embed_texts quedan iguales que sin trocear.
                   "lote": bs * max(1, WORKER_MICRO_LOTE // bs)}
        cola.put((trabajo["prio"], trabajo["turno"], trabajo))
        while not trabajo["hecho"].wait(0.25):
            if not any(h.is_alive() for h in motor_hilos):  # llego tras el cierre: nadie lo va a atender
                return {"ok": False, "error": "shutdown"}
            if _cliente_desconectado(conn):
                trabajo["cancelado"].set()
                return {"ok": False, "error": "cancelled"}
        return trabajo["resp"]

    def _atender(conn) -> None:
        activo = True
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
                conn.sendall((json.dumps({"ok": False, "error": "unauthorized"}, ensure_ascii=False) + "\n").encode("utf-8"))
                return
            ka_wait = min(2.0, max(0.25, idle_s * 0.4))
            while True:
                op = req.get("op")
                ka = bool(req.get("ka"))
                if op == "ping":
                    resp = {"ok": True, "pid": os.getpid(), "models_dir": state["models_dir"], "idle_s": idle_s,
                            "protocolo": WORKER_PROTOCOLO}
                elif op == "shutdown":
                    resp = {"ok": True}
                    parar.set()
                    _borrar_estado()  # antes de contestar: quien pidio parar ya no lo encuentra
                    ka = False
                elif op in ("embed", "rerank", "embed_search"):
                    resp = _encolar(op, req, conn)
                else:
                    resp = {"ok": False, "error": f"op desconocida: {op}"}
                conn.sendall((json.dumps(resp, ensure_ascii=False) + "\n").encode("utf-8"))
                if not ka or parar.is_set():
                    break
                # Esperando la siguiente peticion en keep-alive no bloquea el TTL de reposo.
                with candado:
                    marcas["activas"] -= 1
                    activo = False
                conn.settimeout(ka_wait)
                try:
                    line = fh.readline(16 * 1024 * 1024)
                except (TimeoutError, socket.timeout, OSError):
                    break
                if not line or not line.strip() or parar.is_set():
                    break
                with candado:
                    marcas["activas"] += 1
                    activo = True
                conn.settimeout(30.0)
                req = json.loads(line.decode("utf-8"))
                if not isinstance(req, dict):
                    break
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
            if activo:
                with candado:
                    marcas["activas"] -= 1
            huecos.release()

    n_cons = min(4, max(2, onnx_hilos())) if backend is None else 1
    motor_hilos = [threading.Thread(target=_inferencia, name=f"certeza-inferencia-{i}", daemon=True)
                   for i in range(n_cons)]
    for _mh in motor_hilos:
        _mh.start()
    try:
        while not parar.is_set():
            hacer_trim = False
            hacer_unload_rer = False
            with candado:
                ocioso = clock() - marcas["ultima"]
                # El TTL cuenta desde la ultima inferencia terminada y nunca corta una conexion en curso.
                if marcas["activas"] == 0 and marcas["en_vuelo"] == 0:
                    if ocioso >= max(0.5, idle_s):
                        break
                    if backend is None and rer_idle_s > 0 and ocioso >= rer_idle_s and local_rerank_keys:
                        hacer_unload_rer = True
                        marcas["trimmed"] = True
                    elif backend is None and trim_s > 0 and ocioso >= trim_s and not marcas["trimmed"]:
                        hacer_trim = True
                        marcas["trimmed"] = True
            if hacer_unload_rer:
                _unload_rerankers()
            elif hacer_trim:
                _trim_process_memory()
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
        for _ in motor_hilos:
            cola.put((2, -1, None))  # tras lo pendiente, que los hilos de inferencia contesten con "shutdown"
        try:
            srv.close()
        except Exception:
            pass
        _borrar_estado()

