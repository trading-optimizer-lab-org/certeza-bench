# =====================================================================
# POLITICA DE RED: air-gapped | privado | equipo (F29)
# =====================================================================
"""Guarda de red de privacidad: air-gapped|privado|equipo.

Prefijo reservado: todo nombre de nivel superior de este modulo empieza por `politica_`, `_politica_` o
`POLITICA_`. Todo motor/ se ensambla en un solo archivo y ensamblar_mem.py rechaza los nombres repetidos
entre modulos. Los subcomandos y opciones nuevos se registran en _EXTENSIONES_CLI y los avisos de arranque
en _AL_ARRANCAR (motor/_cabecera.py), sin tocar motor/cli.py.

Modo: clave `privacidad` de memoria/.mem-config.json (docs/esquema-registros.md). Si falta, `privado`, que no
cambia nada de hoy: solo veta el backend `servidor` (centralizado, sin E2EE). Un valor desconocido o un config
danado valen `air-gapped` (falla cerrado). La variable CERTEZA_PRIVACIDAD solo puede endurecer el modo: manda el
mas estricto de los dos. `air-gapped` la exporta para que los procesos hijos (mem.py, mcp_tools.py, certeza.py
nube sync) instalen la misma guarda al cargar el motor.

Guarda de `air-gapped` (por codigo, en este proceso): socket.connect/connect_ex/sendto/bind, create_connection y
getaddrinfo solo aceptan el propio equipo (127.0.0.0/8, ::1, localhost) y sockets Unix; subprocess.Popen y
os.system rechazan los verbos de red de git (fetch, pull, push, clone, ls-remote, remote update...) y gh, curl,
wget, ssh, scp, sftp, claude y codex. El worker semantico local (127.0.0.1) sigue funcionando.
"""

POLITICA_MODOS = ("air-gapped", "privado", "equipo")
POLITICA_POR_DEFECTO = "privado"
POLITICA_ENV = "CERTEZA_PRIVACIDAD"
_POLITICA_RIGOR = {"equipo": 0, "privado": 1, "air-gapped": 2}
# Backends de nube que acepta cada modo. Todos menos `servidor` suben paquetes cifrados de extremo a extremo.
POLITICA_BACKENDS = {
    "air-gapped": frozenset(),
    "privado": frozenset({"github", "gdrive", "carpeta", "s3"}),
    "equipo": frozenset({"github", "gdrive", "carpeta", "s3", "servidor"}),
}
POLITICA_GIT_RED = frozenset({"fetch", "pull", "push", "clone", "ls-remote", "fetch-pack", "send-pack"})
POLITICA_GIT_RED_SUB = {"remote": frozenset({"update", "show", "prune"}), "submodule": frozenset({"update"})}
POLITICA_PROGRAMAS_RED = frozenset({"gh", "curl", "wget", "ssh", "scp", "sftp", "claude", "codex"})
_POLITICA_ENVOLTORIOS = frozenset({"env", "sudo", "nohup", "nice", "time", "start", "call", "exec", "command"})
_POLITICA_SHELLS = frozenset({"cmd", "sh", "bash", "zsh", "dash", "powershell", "pwsh"})
_POLITICA_SHELL_C = frozenset({"-c", "/c", "/k", "-command", "-encodedcommand"})
_POLITICA_GIT_OPC_ARG = frozenset({"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--exec-path",
                                   "--config-env", "--super-prefix"})
_POLITICA_ESTADO: dict = {"modo": None, "originales": None, "env_previo": None, "env_tocado": False}


class politica_ErrorRed(PermissionError):
    """La politica de privacidad del proyecto bloquea esta salida a la red. Es OSError: el codigo que ya trata
    'sin conexion' lo trata igual, sin abrir nada."""
    __qualname__ = "ErrorPoliticaRed"


politica_ErrorRed.__name__ = "ErrorPoliticaRed"


def politica_mas_estricto(*modos) -> str:
    """El modo mas estricto de los dados (vacios fuera). Un valor desconocido cuenta como air-gapped."""
    vistos = [str(m).strip().lower() for m in modos if m is not None and str(m).strip()]
    if not vistos:
        return POLITICA_POR_DEFECTO
    if any(m not in _POLITICA_RIGOR for m in vistos):
        return "air-gapped"
    return max(vistos, key=_POLITICA_RIGOR.__getitem__)


def politica_modo_proyecto(root) -> tuple[str, str]:
    """(modo, origen) del proyecto: `proyecto`, `por defecto`, `config danado` o `valor desconocido`."""
    cfg = load_config(find_project_root(Path(root)))
    if cfg.get("_error"):
        return "air-gapped", "config danado"
    valor = cfg.get("privacidad")
    if valor is None or (isinstance(valor, str) and not valor.strip()):
        return POLITICA_POR_DEFECTO, "por defecto"
    if isinstance(valor, str) and valor.strip().lower() in POLITICA_MODOS:
        return valor.strip().lower(), "proyecto"
    return "air-gapped", "valor desconocido"


def politica_modo_proceso() -> str:
    """Modo en vigor en este proceso: el activado y la variable de entorno, el mas estricto."""
    return politica_mas_estricto(_POLITICA_ESTADO["modo"], os.environ.get(POLITICA_ENV))


def politica_modo(*roots) -> str:
    """Modo que tocaria a estos proyectos en este proceso, sin activar nada."""
    return politica_mas_estricto(_POLITICA_ESTADO["modo"], os.environ.get(POLITICA_ENV),
                                 *(politica_modo_proyecto(r)[0] for r in roots if r))


def politica_activar(*roots) -> str:
    """Fija el modo de este proceso (el mas estricto de proyecto, variable y lo ya activo) y, en air-gapped,
    instala la guarda y exporta la variable para los hijos. Idempotente; nunca relaja un modo ya activo."""
    modo = politica_modo(*roots)
    _POLITICA_ESTADO["modo"] = modo
    if modo == "air-gapped":
        _politica_instalar_guarda()
        if os.environ.get(POLITICA_ENV) != "air-gapped":
            if not _POLITICA_ESTADO["env_tocado"]:
                _POLITICA_ESTADO["env_previo"] = os.environ.get(POLITICA_ENV)
                _POLITICA_ESTADO["env_tocado"] = True
            os.environ[POLITICA_ENV] = "air-gapped"
    return modo


def politica_desactivar() -> None:
    """Quita la guarda y deja el proceso como estaba (para pruebas y para quien incrusta el motor)."""
    import socket
    import subprocess

    orig = _POLITICA_ESTADO["originales"]
    if orig is not None:
        for nombre in ("connect", "connect_ex", "sendto", "bind"):
            setattr(socket.socket, nombre, orig[nombre])
        socket.create_connection = orig["create_connection"]
        socket.getaddrinfo = orig["getaddrinfo"]
        subprocess.Popen = orig["Popen"]
        os.system = orig["system"]
    if _POLITICA_ESTADO["env_tocado"]:
        if _POLITICA_ESTADO["env_previo"] is None:
            os.environ.pop(POLITICA_ENV, None)
        else:
            os.environ[POLITICA_ENV] = _POLITICA_ESTADO["env_previo"]
    _POLITICA_ESTADO.update(modo=None, originales=None, env_previo=None, env_tocado=False)


def politica_guarda_activa() -> bool:
    import socket
    import subprocess

    orig = _POLITICA_ESTADO["originales"]
    return bool(orig) and getattr(socket.socket.connect, "_politica", False) \
        and getattr(socket.getaddrinfo, "_politica", False) and getattr(subprocess.Popen, "_politica", False)


def politica_direccion_local(host) -> bool:
    """True si `host` es el propio equipo: 127.0.0.0/8, ::1 (tambien ::ffff:127.x) o localhost."""
    import ipaddress

    if host is None:
        return True
    if isinstance(host, (bytes, bytearray)):
        host = bytes(host).decode("ascii", "replace")
    h = str(host).strip().strip("[]").lower().split("%", 1)[0]
    if h in ("localhost", "localhost.", "ip6-localhost", "ip6-loopback"):
        return True
    try:
        ip = ipaddress.ip_address(h)
    except ValueError:
        return False
    if ip.is_loopback:
        return True
    mapeada = getattr(ip, "ipv4_mapped", None)
    return bool(mapeada and mapeada.is_loopback)


def _politica_error(que: str) -> politica_ErrorRed:
    return politica_ErrorRed(f"Politica de privacidad air-gapped: no se permite {que}. Solo se admite el propio equipo "
                             "(127.0.0.1, ::1, localhost). Para cambiarla: certeza politica fijar privado")


def _politica_comprobar_destino(family, address, que: str) -> None:
    import socket

    if family == getattr(socket, "AF_UNIX", object()):
        return
    if family not in (socket.AF_INET, socket.AF_INET6):
        raise _politica_error(f"{que} por una familia de red no local ({family!r})")
    host = address[0] if isinstance(address, tuple) and address else address
    if not politica_direccion_local(host):
        raise _politica_error(f"{que} a {host!r}")


def _politica_programa(tok: str) -> str:
    nombre = re.split(r"[\\/]", str(tok).strip().strip("\"'"))[-1].lower()
    for ext in (".exe", ".cmd", ".bat", ".com", ".ps1"):
        if nombre.endswith(ext):
            return nombre[: -len(ext)]
    return nombre


def _politica_motivo_tokens(toks: list) -> str:
    toks = [str(t).strip().strip("\"'") for t in toks if str(t).strip()]
    i = 0
    while i < len(toks) and (_politica_programa(toks[i]) in _POLITICA_ENVOLTORIOS
                             or re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", toks[i])):
        i += 1
    if i >= len(toks):
        return ""
    prog = _politica_programa(toks[i])
    if prog in POLITICA_PROGRAMAS_RED:
        return prog
    if prog in _POLITICA_SHELLS:
        for j in range(i + 1, len(toks)):
            if toks[j].lower() in _POLITICA_SHELL_C:
                return politica_comando_de_red(" ".join(toks[j + 1:]))
        return ""
    if prog != "git":
        return ""
    j = i + 1
    while j < len(toks) and toks[j].startswith("-"):
        j += 2 if toks[j] in _POLITICA_GIT_OPC_ARG else 1
    verbo = toks[j].lower() if j < len(toks) else ""
    resto = [t.lower() for t in toks[j + 1:] if not t.startswith("-")]
    if verbo in POLITICA_GIT_RED:
        return f"git {verbo}"
    if resto and resto[0] in POLITICA_GIT_RED_SUB.get(verbo, ()):
        return f"git {verbo} {resto[0]}"
    return ""


def politica_comando_de_red(args) -> str:
    """Motivo si la orden saldria a la red (git fetch/push..., gh, curl...); "" si es local."""
    import shlex

    if isinstance(args, (str, bytes, os.PathLike)):
        listas = []
        for trozo in re.split(r"&&|\|\||[;|&\n]", os.fsdecode(args)):
            try:
                listas.append(shlex.split(trozo, posix=os.name != "nt"))
            except ValueError:
                listas.append(trozo.split())
    else:
        try:
            listas = [[os.fsdecode(a) if isinstance(a, (bytes, os.PathLike)) else str(a) for a in args]]
        except TypeError:
            return ""
    for toks in listas:
        motivo = _politica_motivo_tokens(toks)
        if motivo:
            return motivo
    return ""


def politica_comprobar_subproceso(args, executable=None) -> None:
    if politica_modo_proceso() != "air-gapped":
        return
    motivo = politica_comando_de_red(args)
    if not motivo and executable and _politica_programa(os.fsdecode(executable)) in POLITICA_PROGRAMAS_RED:
        motivo = _politica_programa(os.fsdecode(executable))
    if motivo:
        raise _politica_error(f"el comando de red `{motivo}`")


def _politica_instalar_guarda() -> None:
    import socket
    import subprocess

    if _POLITICA_ESTADO["originales"] is not None:
        return
    orig = {"connect": socket.socket.connect, "connect_ex": socket.socket.connect_ex, "sendto": socket.socket.sendto,
            "bind": socket.socket.bind, "create_connection": socket.create_connection,
            "getaddrinfo": socket.getaddrinfo, "Popen": subprocess.Popen, "system": os.system}

    def connect(self, address):
        _politica_comprobar_destino(self.family, address, "la conexion")
        return orig["connect"](self, address)

    def connect_ex(self, address):
        _politica_comprobar_destino(self.family, address, "la conexion")
        return orig["connect_ex"](self, address)

    def sendto(self, data, *args):
        if args:
            _politica_comprobar_destino(self.family, args[-1], "el envio")
        return orig["sendto"](self, data, *args)

    def bind(self, address):
        _politica_comprobar_destino(self.family, address, "escuchar en")
        return orig["bind"](self, address)

    def create_connection(address, *args, **kwargs):
        if not politica_direccion_local(address[0] if isinstance(address, tuple) and address else address):
            raise _politica_error(f"la conexion a {address[0]!r}")
        return orig["create_connection"](address, *args, **kwargs)

    def getaddrinfo(host, *args, **kwargs):
        if not politica_direccion_local(host):
            raise _politica_error(f"la resolucion DNS de {host!r}")
        return orig["getaddrinfo"](host, *args, **kwargs)

    class Popen(orig["Popen"]):
        _politica = True

        def __init__(self, args, *a, **kw):
            politica_comprobar_subproceso(args, kw.get("executable"))
            super().__init__(args, *a, **kw)

    def system(command):
        politica_comprobar_subproceso(command)
        return orig["system"](command)

    for fn in (connect, connect_ex, sendto, bind, create_connection, getaddrinfo, system):
        fn._politica = True
    socket.socket.connect, socket.socket.connect_ex = connect, connect_ex
    socket.socket.sendto, socket.socket.bind = sendto, bind
    socket.create_connection, socket.getaddrinfo = create_connection, getaddrinfo
    subprocess.Popen, os.system = Popen, system
    _POLITICA_ESTADO["originales"] = orig


def politica_exigir_red(accion: str) -> None:
    """Para las ordenes que solo sirven con red (descargar modelos, dar de alta Google, llamar a un modelo):
    en air-gapped fallan antes de empezar, con un mensaje claro."""
    if politica_modo_proceso() == "air-gapped":
        raise _politica_error(accion)


def politica_comprobar_backend(tipo: str) -> None:
    modo = politica_modo_proceso()
    tipo = str(tipo or "github")
    if modo == "air-gapped":
        raise _politica_error(f"la nube ({tipo})")
    if tipo in POLITICA_BACKENDS["equipo"] and tipo not in POLITICA_BACKENDS.get(modo, frozenset()):
        raise politica_ErrorRed(f"Politica de privacidad {modo}: el backend '{tipo}' no esta permitido (solo "
                                f"{', '.join(sorted(POLITICA_BACKENDS.get(modo, ())))}). 'servidor' guarda los "
                                "datos sin cifrado de extremo a extremo; solo se acepta en modo equipo.")


def politica_entorno_hijo(env: dict, root=None) -> dict:
    """Prepara el entorno de un proceso hijo que trabaja en `root`: si le toca air-gapped, lo hereda."""
    if politica_modo(*([root] if root else [])) == "air-gapped":
        env[POLITICA_ENV] = "air-gapped"
    return env


def politica_variable_externa():
    """CERTEZA_PRIVACIDAD tal como llego a este proceso, sin la que exporta la propia guarda."""
    return _POLITICA_ESTADO["env_previo"] if _POLITICA_ESTADO["env_tocado"] else os.environ.get(POLITICA_ENV)


def politica_informe(root=None) -> dict:
    modo_p, origen = politica_modo_proyecto(root) if root else (None, "sin proyecto")
    modo = politica_modo(*([root] if root else []))
    return {
        "modo": modo,
        "modo_proyecto": modo_p,
        "origen": origen if modo_p is None or modo == modo_p else (POLITICA_ENV if politica_variable_externa()
                                                                    else "proceso"),
        "variable": politica_variable_externa() or None,
        "backends_permitidos": sorted(POLITICA_BACKENDS.get(modo, ())),
        "guarda_activa": politica_guarda_activa(),
        "guarda_necesaria": modo == "air-gapped",
    }


def _politica_al_arrancar(root: Path) -> list:
    politica_activar(root)
    return []


_AL_ARRANCAR.append(_politica_al_arrancar)
if os.environ.get(POLITICA_ENV, "").strip():  # hijo de un proceso con politica: la guarda llega con el motor
    politica_activar()
