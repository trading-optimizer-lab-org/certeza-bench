# =====================================================================
# CAPAS DE MEMORIA: proyecto | privada | equipo (F16)
# =====================================================================
"""Capas de memoria: proyecto (la de siempre), privada (local, opcional) y equipo (certeza-server remoto).

Prefijo reservado: todo nombre de nivel superior de este modulo empieza por `capa_`, `_capa_` o
`CAPA_`. Todo motor/ se ensambla en un solo archivo y ensamblar_mem.py rechaza los nombres repetidos
entre modulos. Los subcomandos y opciones nuevos se registran en _EXTENSIONES_CLI y los avisos de arranque
en _AL_ARRANCAR (motor/_cabecera.py), sin tocar motor/cli.py.

Configuracion (clave `capas` de memoria/.mem-config.json; si falta o esta vacia, todo sale igual que siempre):
    "capas": {
      "privada": {"carpeta": "../notas-privadas"},
      "equipo": {"url": "https://memoria.ejemplo.org", "clave_archivo": "~/.certeza/equipo.txt", "timeout": 3}
    }
- `privada`: otra raiz de memoria (con su propio `memoria/`), relativa al proyecto o absoluta. Nunca dentro del
  `memoria/` del proyecto (lo indexaria la capa proyecto y lo subiria la nube) ni en ~/.certeza. Solo se lee en
  local: nunca va al servidor, a la nube, al federado (ask-todos) ni a otro proyecto.
- `equipo`: `POST /v1/ask` y `/v1/expand` de certeza-server con urllib (sin dependencias). Solo con
  `privacidad: equipo`; en `privado` y `air-gapped` queda bloqueada por codigo antes de abrir ninguna conexion.
  `https://` salvo en el propio equipo. La credencial se lee de `clave_archivo` (nunca va en el config), que solo
  puede ser un archivo dentro de ~/.certeza/ (ruta real, sin escapes por enlaces) y nunca la clave maestra de la
  nube: un config ajeno no puede mandar como credencial `~/.git-credentials` ni otro archivo cualquiera. Sin
  redirecciones (la credencial no viaja a otro host). Si tarda o falla, la capa queda "no disponible" y la
  respuesta local sale igual.
- Cada capa se busca con su propio indice: nunca se comparan puntuaciones BM25 entre capas. Se ordenan por banda
  (FIRME o premisa desmentida, VERIFICA, zona gris, sin resultados, no disponible) y, a igual banda, por capa
  (proyecto, privada, equipo). Cada bloque lleva `[capa: ...]` en texto y el campo `capa` en JSON.
- `expand privada:<id>` y `expand equipo:<id>` amplian una cita de esas capas (CLI y MCP).
"""

CAPA_NOMBRES = ("proyecto", "privada", "equipo")  # orden = prioridad a igual banda
CAPA_TIMEOUT = 3.0
CAPA_TIMEOUT_MAX = 10.0
CAPA_RESPUESTA_MAX = 256 * 1024
CAPA_TEXTO_MAX = 8 * 1024
_CAPA_CONTROL_RE = _lre(r"[\x00-\x08\x0b-\x1f\x7f]")


def capa_config(root, cfg: dict | None = None) -> dict:
    """Capas extra configuradas y validadas: {"privada": {"carpeta", "error"}, "equipo": {...}}. Vacio = solo la
    capa proyecto (comportamiento de siempre). `cfg` permite pasar un config ya leido (el MCP lo lee seguro)."""
    root = Path(root)
    if cfg is None:
        cfg = load_config(root)
    if not isinstance(cfg, dict) or cfg.get("_error") or cfg.get("_corrupto"):
        return {}
    capas = cfg.get("capas")
    if not isinstance(capas, dict):
        return {}
    out: dict = {}
    priv = capas.get("privada")
    if isinstance(priv, dict) and priv.get("activa", True) is not False and priv.get("carpeta"):
        out["privada"] = _capa_validar_privada(root, priv.get("carpeta"))
    eq = capas.get("equipo")
    if isinstance(eq, dict) and eq.get("activa", True) is not False and eq.get("url"):
        out["equipo"] = _capa_validar_equipo(root, eq)
    return out


def _capa_dentro(p: Path, base: Path) -> bool:
    a, b = os.path.normcase(str(p)), os.path.normcase(str(base))
    return a == b or a.startswith(b.rstrip("\\/") + os.sep)


def _capa_validar_privada(root: Path, carpeta) -> dict:
    if not isinstance(carpeta, str) or not carpeta.strip():
        return {"carpeta": None, "error": "la carpeta debe ser una ruta"}
    p = Path(carpeta.strip()).expanduser()
    try:
        p = (p if p.is_absolute() else root / p).resolve()
        raiz = root.resolve()
    except OSError:
        return {"carpeta": None, "error": "la carpeta no se puede resolver"}
    if p == raiz or _capa_dentro(p, raiz / "memoria"):
        return {"carpeta": None, "error": "la carpeta privada no puede ser el proyecto ni estar dentro de memoria/"}
    if _capa_dentro(p, Path.home() / ".certeza"):
        return {"carpeta": None, "error": "la carpeta de credenciales de certeza no es una capa"}
    if not (p / "memoria").is_dir():
        return {"carpeta": None, "error": "la carpeta privada necesita su propia carpeta memoria/"}
    return {"carpeta": p, "error": ""}


def _capa_clave_no_permitida(ruta: Path) -> str:
    """Motivo si `ruta` no es un archivo de ~/.certeza/ apto como credencial; vacio si vale."""
    try:
        base = Path(os.path.realpath(Path.home() / ".certeza"))
        real = Path(os.path.realpath(ruta))
    except (OSError, ValueError):
        return "clave_archivo no se puede resolver"
    if not _capa_dentro(real, base) or os.path.normcase(str(real)) == os.path.normcase(str(base)):
        return "clave_archivo debe ser un archivo dentro de ~/.certeza/"
    if _capa_dentro(real, base / "llaveros") or real.name.lower() in ("nube.json", "rotacion-clave.json"):
        return "clave_archivo no puede ser la clave maestra ni el llavero de la nube"
    return ""


def _capa_validar_equipo(root: Path, eq: dict) -> dict:
    import urllib.parse

    url = str(eq.get("url") or "").strip().rstrip("/")
    parte = urllib.parse.urlsplit(url)
    error = ""
    if parte.scheme not in ("https", "http") or not parte.hostname or parte.username or parte.password:
        error = "url no valida"
    elif parte.scheme == "http" and not politica_direccion_local(parte.hostname):
        error = "exige https:// salvo en el propio equipo"
    try:
        timeout = float(eq.get("timeout", CAPA_TIMEOUT))
    except (TypeError, ValueError):
        timeout = CAPA_TIMEOUT
    timeout = min(max(timeout, 0.2), CAPA_TIMEOUT_MAX) if timeout == timeout else CAPA_TIMEOUT
    clave = eq.get("clave_archivo")
    ruta = None
    if isinstance(clave, str) and clave.strip():
        ruta = Path(clave.strip()).expanduser()
        ruta = ruta if ruta.is_absolute() else root / ruta
        motivo = _capa_clave_no_permitida(ruta)
        if motivo:
            ruta, error = None, error or motivo
    elif not error:
        error = "falta clave_archivo"
    return {"url": url, "clave_archivo": ruta, "timeout": timeout, "error": error}


class capa_NoDisponible(Exception):
    """La capa de equipo no responde o no esta permitida. `motivo` es corto y nunca lleva la credencial."""

    def __init__(self, motivo: str):
        super().__init__(motivo)
        self.motivo = motivo


def _capa_opener():
    import urllib.request

    class SinRedirecciones(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *a, **k):  # una redireccion no se sigue: la credencial no sale a otro host
            return None

    return urllib.request.build_opener(SinRedirecciones)


def capa_equipo_peticion(root, eq: dict, ruta: str, cuerpo: dict) -> dict:
    """POST JSON a certeza-server. Comprueba la politica ANTES de abrir nada: solo `privacidad: equipo`."""
    import urllib.error
    import urllib.request

    modo = politica_modo(root)
    if modo != "equipo":
        raise capa_NoDisponible(f"bloqueada por la privacidad {modo}; solo funciona con privacidad: equipo")
    if eq.get("error"):
        raise capa_NoDisponible(f"mal configurada: {eq['error']}")
    if not isinstance(eq.get("clave_archivo"), Path) or _capa_clave_no_permitida(eq["clave_archivo"]):
        raise capa_NoDisponible("mal configurada: clave_archivo debe ser un archivo dentro de ~/.certeza/")
    try:
        clave = eq["clave_archivo"].read_text(encoding="utf-8-sig").strip()
    except (OSError, UnicodeError):
        raise capa_NoDisponible("no se puede leer clave_archivo") from None
    if not clave or len(clave) > 8192 or any(c.isspace() for c in clave):
        raise capa_NoDisponible("clave_archivo no tiene una credencial valida")
    req = urllib.request.Request(eq["url"] + ruta, data=json.dumps(cuerpo, ensure_ascii=False).encode("utf-8"),
                                 method="POST", headers={"Authorization": f"Bearer {clave}",
                                                         "Content-Type": "application/json",
                                                         "Accept": "application/json",
                                                         "User-Agent": f"certeza/{MOTOR_VERSION}"})
    try:
        with _capa_opener().open(req, timeout=eq["timeout"]) as r:
            raw = r.read(CAPA_RESPUESTA_MAX + 1)
    except urllib.error.HTTPError as exc:
        motivo = {401: "credencial rechazada", 403: "acceso denegado", 429: "cuota agotada"}.get(exc.code)
        raise capa_NoDisponible(motivo or f"el servidor respondio {exc.code}") from None
    except (TimeoutError, OSError) as exc:  # URLError, socket.timeout y ErrorPoliticaRed son OSError
        lento = isinstance(exc, TimeoutError) or "timed out" in str(exc).lower()
        raise capa_NoDisponible("tiempo agotado" if lento else "sin conexion") from None
    if len(raw) > CAPA_RESPUESTA_MAX:
        raise capa_NoDisponible("respuesta demasiado grande")
    try:
        datos = json.loads(raw.decode("utf-8"))
    except (UnicodeError, ValueError):
        raise capa_NoDisponible("respuesta no valida") from None
    if not isinstance(datos, dict):
        raise capa_NoDisponible("respuesta no valida")
    return datos


def _capa_texto_remoto(texto) -> str:
    """Texto del servidor (no confiable): sin controles, acotado y nunca algo que parezca una clave."""
    if not isinstance(texto, str):
        raise capa_NoDisponible("respuesta no valida")
    t = _CAPA_CONTROL_RE.sub(" ", texto.replace("\r\n", "\n").replace("\r", "\n")).strip()
    if len(t) > CAPA_TEXTO_MAX:
        t = t[:CAPA_TEXTO_MAX].rstrip() + " […]"
    if secret_lines(t):
        raise capa_NoDisponible("respuesta retenida: parece contener una clave")
    return t


def capa_no_disponible(capa: str, motivo: str) -> dict:
    return {"capa": capa, "estado": "no_disponible", "banda": "NO CONSTA", "ids": [],
            "texto": f"No disponible ({motivo}).", "error": motivo}


def capa_equipo_ask(root, eq: dict, query: str, alts=None) -> dict:
    """Respuesta de la capa de equipo: {capa, estado, banda, ids, texto} o la de "no disponible". Nunca lanza."""
    cuerpo: dict = {"q": query}
    alts = [a for a in (alts or []) if isinstance(a, str) and a.strip()][:ASK_MAX_ALTS]
    if alts:
        cuerpo["alt"] = alts
    try:
        d = capa_equipo_peticion(root, eq, "/v1/ask", cuerpo)
        estado, banda, ids = d.get("estado"), d.get("banda"), d.get("ids")
        if not isinstance(estado, str) or not isinstance(banda, str) or not isinstance(ids, list):
            raise capa_NoDisponible("respuesta no valida")
        return {"capa": "equipo", "estado": estado, "banda": banda, "ids": [str(i)[:64] for i in ids[:20]],
                "texto": _capa_texto_remoto(d.get("texto"))}
    except capa_NoDisponible as exc:
        return capa_no_disponible("equipo", exc.motivo)
    except Exception as exc:  # la capa remota nunca tumba la respuesta local
        return capa_no_disponible("equipo", f"error {type(exc).__name__}")


def capa_equipo_expand(root, eq: dict, ident: str, query: str = "") -> str:
    """Texto de `expand` de una cita de la capa de equipo. Lanza capa_NoDisponible si no se puede."""
    cuerpo = {"id": ident[:64]}
    if query.strip():
        cuerpo["q"] = query[:500]
    return _capa_texto_remoto(capa_equipo_peticion(root, eq, "/v1/expand", cuerpo).get("texto"))


def capa_en_hilo(fn, timeout: float):
    """Lanza fn() en un hilo y devuelve esperar() -> resultado o None si no acabo a tiempo (nunca bloquea mas)."""
    import threading

    caja: dict = {}
    hilo = threading.Thread(target=lambda: caja.update(r=fn()), daemon=True)
    hilo.start()

    def esperar():
        hilo.join(timeout)
        return caja.get("r")

    return esperar


def capa_rango(r: dict) -> int:
    est, banda = r.get("estado"), r.get("banda")
    if est == "premisa_desmentida" or (est == "respuesta" and banda == "FIRME"):
        return 0
    return {"respuesta": 1, "zona_gris": 2, "sin_resultados": 3}.get(est, 4)


def capa_ordenar(resultados: list[dict]) -> list[dict]:
    """Por banda y, a igual banda, por prioridad de capa. Nunca por puntuacion: cada capa tiene su propio BM25."""
    return sorted(resultados, key=lambda r: (capa_rango(r), CAPA_NOMBRES.index(r["capa"])))


def capa_etiquetar(capa: str, texto: str) -> str:
    return f"[capa: {capa}] {texto}"


def capa_texto(resultados: list[dict]) -> str:
    return "\n".join(capa_etiquetar(r["capa"], r["texto"]) for r in resultados)


def _capa_texto_cli(out: dict) -> str:
    return out["texto"] + (f"\n{out['texto_zona_gris']}" if out.get("texto_zona_gris") else "")


def capa_ask(root, query: str, limit: int = 3, max_chars: int = ASK_MAX_CHARS, alts=None,
             conf: dict | None = None) -> dict:
    """`ask` en todas las capas configuradas. Cada una con su indice; la remota en paralelo y con plazo."""
    root = Path(root)
    conf = capa_config(root) if conf is None else conf
    eq = conf.get("equipo")
    esperar = capa_en_hilo(lambda: capa_equipo_ask(root, eq, query, alts), eq["timeout"] + 1.0) if eq else None
    out = ask(root, query, limit=limit, max_chars=max_chars, alts=alts)
    resultados = [dict(out, capa="proyecto", texto=_capa_texto_cli(out))]
    priv = conf.get("privada")
    if priv:
        if priv["error"]:
            resultados.append(capa_no_disponible("privada", priv["error"]))
        else:
            try:
                o = ask(priv["carpeta"], query, limit=limit, max_chars=max_chars, alts=alts)
                resultados.append(dict(o, capa="privada", texto=_capa_texto_cli(o)))
            except Exception as exc:
                resultados.append(capa_no_disponible("privada", f"error {type(exc).__name__}"))
    if esperar is not None:
        resultados.append(esperar() or capa_no_disponible("equipo", "tiempo agotado"))
    orden = capa_ordenar(resultados)
    g = orden[0]
    return {"texto": capa_texto(orden), "capa": g["capa"], "estado": g["estado"], "banda": g.get("banda", ""),
            "ids": list(g.get("ids") or []), "capas": orden}


def _capa_sin_capas(args) -> bool:
    """El federado (ask-todos) y los otros proyectos nunca ven las capas privada ni de equipo de este."""
    return os.environ.get("MEM_SOLO_LECTURA") == "1"


def _capa_manejar_ask(root: Path, args) -> bool:
    if _capa_sin_capas(args) or getattr(args, "recibo", False) or getattr(args, "a_fecha", None) is not None:
        return False
    conf = capa_config(root)
    if not conf:
        return False
    res = capa_ask(root, args.query, limit=args.limit, max_chars=args.max_chars, alts=args.alt, conf=conf)
    print(json.dumps(res, ensure_ascii=False, indent=2, default=str) if args.json else res["texto"])
    return True


def _capa_manejar_search(root: Path, args) -> bool:
    """Con capa privada: resultados del proyecto y de la privada, cada lista con su propio BM25 y su capa."""
    if _capa_sin_capas(args):
        return False
    priv = capa_config(root).get("privada")
    if not priv:
        return False
    bloques = [("proyecto", search_docs(root, args.query, limit=args.limit,
                                        include_overturned=args.include_overturned), "")]
    if priv["error"]:
        bloques.append(("privada", [], f"No disponible ({priv['error']})."))
    else:
        bloques.append(("privada", search_docs(priv["carpeta"], args.query, limit=args.limit,
                                               include_overturned=args.include_overturned), ""))
    if args.json:
        print(json.dumps([dict(r, capa=c) for c, rs, _ in bloques for r in rs], ensure_ascii=False, indent=2))
    else:
        print("\n".join(f"[capa: {c}]\n{aviso or format_search_output(rs)}" for c, rs, aviso in bloques))
    return True


def capa_separar_id(ident: str) -> tuple[str, str]:
    """("privada" | "equipo", id) si el id lleva el prefijo de una capa; si no, ("", id)."""
    capa, sep, resto = str(ident).partition(":")
    return (capa, resto) if sep and capa in ("privada", "equipo") and resto else ("", str(ident))


def _capa_manejar_expand(root: Path, args) -> bool:
    capa, ident = capa_separar_id(args.id)
    if not capa:
        return False
    conf = capa_config(root).get(capa)
    if not conf:
        raise FileNotFoundError(f"la capa {capa} no esta configurada en memoria/.mem-config.json")
    if capa == "privada":
        if conf["error"]:
            raise FileNotFoundError(f"capa privada no disponible: {conf['error']}")
        texto = expand_doc(conf["carpeta"], ident, query=args.query, max_chars=args.max_chars)
    else:
        try:
            texto = capa_equipo_expand(root, conf, ident, args.query)
        except capa_NoDisponible as exc:
            texto = f"No disponible ({exc.motivo})."
    print(capa_etiquetar(capa, texto))
    return True


def _capa_registrar_cli(sub, parsers):
    return {"ask": _capa_manejar_ask, "search": _capa_manejar_search, "expand": _capa_manejar_expand}


def _capa_git_no_ignora(root: Path, carpeta: Path) -> bool:
    if not _capa_dentro(carpeta, root.resolve()) or not (root / ".git").exists():
        return False
    git = exe_sin_cwd("git")  # motor/util.py: en Windows, nunca un git.exe de la carpeta actual
    if git is None:
        return False
    import subprocess

    try:
        r = subprocess.run([git, "-C", str(root), "check-ignore", "-q", str(carpeta)], capture_output=True,
                           timeout=5)
    except (OSError, subprocess.SubprocessError):
        return False
    return r.returncode == 1


def _capa_al_arrancar(root: Path) -> list:
    conf = capa_config(root)
    avisos = []
    priv = conf.get("privada")
    if priv and priv["error"]:
        avisos.append(f"[AVISO CAPAS] Capa privada desactivada: {priv['error']}.")
    elif priv and _capa_git_no_ignora(root, priv["carpeta"]):
        avisos.append("[AVISO CAPAS] La carpeta de la capa privada esta dentro del repositorio y Git no la ignora: "
                      "anadela a .gitignore.")
    eq = conf.get("equipo")
    if eq:
        modo = politica_modo(root)
        if eq["error"]:
            avisos.append(f"[AVISO CAPAS] Capa de equipo mal configurada: {eq['error']}.")
        elif modo != "equipo":
            avisos.append(f"[AVISO CAPAS] Capa de equipo bloqueada por la privacidad {modo} (solo con "
                          "privacidad: equipo).")
    return avisos


_EXTENSIONES_CLI.append(_capa_registrar_cli)
_AL_ARRANCAR.append(_capa_al_arrancar)
