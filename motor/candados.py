# =====================================================================
# CANDADOS PreToolUse (F41)
# =====================================================================
"""Candados deterministas que bloquean una llamada de herramienta del agente antes de que ocurra.

Las reglas viven en `.automejora/candados.json`, en la lista `herramientas` (las demas claves de ese archivo son
los candados de texto de automejora y no se tocan). Cada regla: `id`, `herramienta` ("Bash", "Edit|Write" o "*"),
`patron` (regex), `motivo`, y opcionales `campo` (campo de tool_input; por defecto el natural de cada herramienta)
y `activo` (false la apaga). `desactivado: true` en el archivo o CERTEZA_SIN_CANDADOS=1 apagan todos.

Fallo abierto: un archivo roto, una regla invalida o un error inesperado nunca bloquean; el hook deja pasar.

Proteccion fija (H11): Edit, Write, MultiEdit y NotebookEdit sobre `.automejora/candados.json`, `memoria/_mem_motor.py`
o los `.claude/settings*.json` del proyecto, y Bash o PowerShell que los nombren (o nombren CERTEZA_SIN_CANDADOS o
`candado desactivar`), se bloquean siempre. No se apaga desde candados.json (ni `desactivado` ni `activo: false`): una
sola edicion de ese archivo, del motor o del hook apagaria todos los candados. Solo CERTEZA_SIN_CANDADOS, que pone la
persona en el entorno del hook, la quita.

Proteccion ReDoS: el patron tiene tope de longitud; se rechazan los cuantificadores anidados en una repeticion
larga, las alternativas dentro de ella, las referencias hacia atras y mas de CANDADO_REPETICIONES_MAX repeticiones
largas (*, + o {n,m} con m > CANDADO_REPETICION_LARGA). El texto se mira en ventanas cuyo tamano baja con cada
repeticion larga (el coste de la regex crece como una potencia del tamano) y toda la evaluacion tiene un presupuesto de tiempo: si se agota, deja pasar
(salvo un texto largo, ver abajo).
Las ventanas cubren el texto entero, tambien su centro. Un texto de mas de CANDADO_TEXTO_MAX que no da tiempo a
revisar entero se bloquea (si no, bastaria con rellenar para esconder un comando prohibido en el medio).

La parte entre las dos marcas de abajo no usa nada del resto del motor (solo json, os, re, sys y time): el hook
ligero de certeza la lee de memoria/_mem_motor.py y la ejecuta sola, sin cargar el motor entero (<= 150 ms).

Prefijo reservado: todo nombre de nivel superior de este modulo empieza por `candado_`, `_candado_` o
`CANDADO_`. Todo motor/ se ensambla en un solo archivo y ensamblar_mem.py rechaza los nombres repetidos
entre modulos. Los subcomandos y opciones nuevos se registran en _EXTENSIONES_CLI y los avisos de arranque
en _AL_ARRANCAR (motor/_cabecera.py), sin tocar motor/cli.py.
"""
#@candado-ligero@#
CANDADO_ARCHIVO = (".automejora", "candados.json")
CANDADO_ENV_APAGADO = "CERTEZA_SIN_CANDADOS"
CANDADO_PATRON_MAX = 300
CANDADO_TEXTO_MAX = 20000
CANDADO_REPETICIONES_MAX = 3
CANDADO_REPETICION_LARGA = 10
# Ventana de texto segun las repeticiones largas del patron: con k repeticiones el peor caso crece como n^(k+1).
CANDADO_VENTANAS = (3000, 3000, 200, 80)
# Presupuesto de toda la evaluacion: arranque (~55 ms) + presupuesto + la ultima ventana (< 30 ms) <= 150 ms.
CANDADO_PRESUPUESTO_S = 0.06
CANDADO_CAMPOS = {
    "Bash": ("command",), "PowerShell": ("command",), "Edit": ("file_path",), "Write": ("file_path",),
    "MultiEdit": ("file_path",), "NotebookEdit": ("notebook_path",), "Read": ("file_path",),
}
CANDADO_CAMPOS_RUTA = ("file_path", "notebook_path", "path")
CANDADO_FIJO_ID = "proteccion-fija"
CANDADO_PROTEGIDOS = ((".automejora", "candados.json"), ("memoria", "_mem_motor.py"))
CANDADO_PROTEGIDOS_PROYECTO = ((".claude", "settings.json"), (".claude", "settings.local.json"))
CANDADO_PROTEGIDO_SHELL = re.compile(r"(?i)candados\.json|_mem_motor\.py|\.claude[/\\]+settings(?:\.local)?\.json"
                                     r"|certeza_sin_candados|\b(?:candado|lock)\s+desactivar\b")
CANDADO_FIJO_MOTIVO = ("los candados, el motor de memoria y los hooks de Claude no los cambia un agente. Puedes leerlos "
                       "con Read; si hay que cambiarlos, que lo haga la persona.")
CANDADO_LARGO_MOTIVO = "el texto es demasiado largo para revisarlo entero a tiempo; divide la orden en partes mas cortas."


def _candado_parser():
    try:
        import re._parser as p  # Python 3.11+
    except ImportError:  # Python 3.10
        import sre_parse as p
    return p


def _candado_recorrer(sub, p, larga: bool, cuenta: list) -> str:
    """Recorre el arbol de la regex. `larga`: dentro de una repeticion sin tope o de mas de
    CANDADO_REPETICION_LARGA. Devuelve el motivo de rechazo o ''."""
    repeticiones = tuple(x for x in (getattr(p, "MAX_REPEAT", None), getattr(p, "MIN_REPEAT", None),
                                     getattr(p, "POSSESSIVE_REPEAT", None)) if x is not None)
    for op, av in getattr(sub, "data", sub):
        motivo = ""
        if op in repeticiones:
            _lo, hi, item = av
            if hi > 1 and larga:
                return "cuantificador anidado dentro de una repeticion larga (riesgo de bloqueo)"
            es_larga = hi == p.MAXREPEAT or hi > CANDADO_REPETICION_LARGA
            cuenta[0] += 1 if es_larga else 0
            motivo = _candado_recorrer(item, p, larga or es_larga, cuenta)
        elif op is p.BRANCH:
            if larga:
                return "alternativa (|) dentro de una repeticion larga (riesgo de bloqueo)"
            for rama in av[1]:
                motivo = motivo or _candado_recorrer(rama, p, larga, cuenta)
        elif op is p.SUBPATTERN:
            motivo = _candado_recorrer(av[-1], p, larga, cuenta)
        elif op in (p.ASSERT, p.ASSERT_NOT):
            motivo = _candado_recorrer(av[1], p, larga, cuenta)
        elif op is getattr(p, "ATOMIC_GROUP", object()):
            motivo = _candado_recorrer(av, p, larga, cuenta)
        elif op in (p.GROUPREF, getattr(p, "GROUPREF_IGNORE", None), getattr(p, "GROUPREF_LOC_IGNORE", None),
                    getattr(p, "GROUPREF_UNI_IGNORE", None), p.GROUPREF_EXISTS):
            return "referencias hacia atras (\\1, (?P=...)) no permitidas"
        if motivo:
            return motivo
    return ""


def candado_validar_patron(patron) -> tuple[str, int]:
    """(motivo de rechazo o '', repeticiones largas). Solo analiza el patron: nunca lo ejecuta."""
    if not isinstance(patron, str) or not patron.strip():
        return "patron vacio", 0
    if len(patron) > CANDADO_PATRON_MAX:
        return f"patron de mas de {CANDADO_PATRON_MAX} caracteres", 0
    p = _candado_parser()
    try:
        arbol = p.parse(patron)
    except Exception as exc:
        return f"regex no valida ({exc})", 0
    cuenta = [0]
    motivo = _candado_recorrer(arbol, p, False, cuenta)
    if not motivo and cuenta[0] > CANDADO_REPETICIONES_MAX:
        motivo = (f"{cuenta[0]} repeticiones largas (*, + o topes de mas de {CANDADO_REPETICION_LARGA}); "
                  f"el maximo es {CANDADO_REPETICIONES_MAX}")
    return motivo, cuenta[0]


def candado_reglas(datos) -> tuple[list, list]:
    """([(regla, regex compilada, ventana)], [errores]) de las reglas activas de `herramientas`."""
    activas, errores = [], []
    reglas = datos.get("herramientas") if isinstance(datos, dict) else None
    if not isinstance(reglas, list):
        return activas, errores
    for i, regla in enumerate(reglas):
        if not isinstance(regla, dict):
            errores.append(f"regla {i + 1}: no es un objeto")
            continue
        rid = str(regla.get("id") or f"regla-{i + 1}")
        if regla.get("activo") is False:
            continue
        motivo, repes = candado_validar_patron(regla.get("patron"))
        if not motivo and not str(regla.get("motivo") or "").strip():
            motivo = "falta el motivo"
        if motivo:
            errores.append(f"{rid}: {motivo}")
            continue
        try:
            rx = re.compile(regla["patron"])
        except Exception as exc:
            errores.append(f"{rid}: regex no valida ({exc})")
            continue
        activas.append((dict(regla, id=rid), rx, CANDADO_VENTANAS[min(repes, len(CANDADO_VENTANAS) - 1)]))
    return activas, errores


def _candado_ruta_es(ruta: str, partes: tuple, raiz, sufijo: bool = True) -> bool:
    """`ruta` es `partes`: por final de ruta (con `sufijo`) o, con `raiz`, por ruta real dentro del proyecto."""
    r = ruta.replace("\\", "/").rstrip("/").lower()
    fin = "/".join(partes).lower()
    if sufijo and (r == fin or r.endswith("/" + fin)):
        return True
    if not raiz:
        return False
    try:
        objetivo = os.path.normcase(os.path.realpath(os.path.join(str(raiz), ruta)))
        return objetivo == os.path.normcase(os.path.realpath(os.path.join(str(raiz), *partes)))
    except (OSError, ValueError):
        return False


def candado_protegido(nombre: str, entrada, raiz="") -> bool:
    """True si la llamada toca un archivo de la proteccion fija (ver la cabecera del modulo)."""
    if not isinstance(entrada, dict):
        return False
    if nombre in ("Bash", "PowerShell"):
        cmd = entrada.get("command")
        return isinstance(cmd, str) and bool(CANDADO_PROTEGIDO_SHELL.search(cmd))
    if nombre not in ("Edit", "Write", "MultiEdit", "NotebookEdit"):
        return False
    ruta = entrada.get("file_path") or entrada.get("notebook_path")
    if not isinstance(ruta, str) or not ruta.strip():
        return False
    if any(_candado_ruta_es(ruta, partes, raiz) for partes in CANDADO_PROTEGIDOS):
        return True
    # Los ajustes de Claude, solo los del proyecto (con raiz): los globales del usuario no llevan este hook.
    return any(_candado_ruta_es(ruta, partes, raiz, sufijo=not raiz) for partes in CANDADO_PROTEGIDOS_PROYECTO)


def _candado_aplica(herramienta: str, nombre: str) -> bool:
    for h in str(herramienta or "").split("|"):
        h = h.strip()
        if h == "*" or h == nombre or (h.endswith("*") and nombre.startswith(h[:-1])):
            return True
    return False


def _candado_texto(nombre: str, entrada, campo: str) -> str:
    if not isinstance(entrada, dict):
        return ""
    campos = (campo,) if campo and campo != "*" else (() if campo == "*" else CANDADO_CAMPOS.get(nombre, ()))
    if campos:
        partes = []
        for c in campos:
            v = entrada.get(c)
            if isinstance(v, str):
                partes.append(v.replace("\\", "/") if c in CANDADO_CAMPOS_RUTA else v)
    else:
        partes = [v for v in entrada.values() if isinstance(v, str)]
    return "\n".join(partes)  # entero: _candado_busca lo recorre en ventanas, centro incluido


def _candado_busca(rx, texto: str, ventana: int, limite: float) -> bool | None:
    """True si casa, False si no, None si se agota el presupuesto. Ventanas solapadas a la mitad: encuentra
    todo lo que mida hasta media ventana."""
    if len(texto) <= ventana:
        return bool(rx.search(texto))
    paso = max(1, ventana // 2)
    for ini in range(0, max(1, len(texto) - paso), paso):
        if rx.search(texto, ini, min(len(texto), ini + ventana)):
            return True
        if time.perf_counter() > limite:
            return None
    return False


def candado_evaluar(payload, datos, presupuesto: float = CANDADO_PRESUPUESTO_S, raiz=""):
    """Primera regla que bloquea la llamada ({id, motivo, herramienta}) o None. Nunca lanza excepciones por
    datos raros: lo que no entiende lo deja pasar. La proteccion fija va antes que el archivo y no depende de el."""
    if not isinstance(payload, dict) or payload.get("hook_event_name") not in (None, "PreToolUse"):
        return None
    nombre = str(payload.get("tool_name") or "")
    if candado_protegido(nombre, payload.get("tool_input"), raiz):
        return {"id": CANDADO_FIJO_ID, "motivo": CANDADO_FIJO_MOTIVO, "herramienta": nombre}
    if not isinstance(datos, dict) or datos.get("desactivado") is True:
        return None
    limite = time.perf_counter() + presupuesto
    for regla, rx, ventana in candado_reglas(datos)[0]:
        if not _candado_aplica(regla.get("herramienta"), nombre):
            continue
        texto = _candado_texto(nombre, payload.get("tool_input"), str(regla.get("campo") or ""))
        largo = {"id": regla["id"], "motivo": CANDADO_LARGO_MOTIVO, "herramienta": nombre}
        if time.perf_counter() > limite:
            # Sin presupuesto: una regla con texto normal se salta (fallo abierto); con texto largo se bloquea, para
            # que el relleno no sirva para esconder nada, sea cual sea el orden de las reglas.
            if len(texto) > CANDADO_TEXTO_MAX:
                return largo
            continue
        casa = _candado_busca(rx, texto, ventana, limite) if texto else False
        if casa:
            return {"id": regla["id"], "motivo": str(regla["motivo"]).strip(), "herramienta": nombre}
        if casa is None and len(texto) > CANDADO_TEXTO_MAX:
            return largo
    return None


def candado_respuesta(bloqueo: dict) -> dict:
    """JSON de PreToolUse de Claude Code que deniega la llamada con el motivo."""
    if bloqueo["id"] == CANDADO_FIJO_ID:
        motivo = f"Bloqueado por la proteccion fija de certeza: {bloqueo['motivo']}"
    else:
        motivo = (f"Bloqueado por el candado '{bloqueo['id']}' de certeza: {bloqueo['motivo']} "
                  f"Si de verdad hace falta, pide a la persona que lo revise (certeza candado desactivar {bloqueo['id']}).")
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                   "permissionDecisionReason": motivo}}


def candado_apagado_por_entorno() -> bool:
    return os.environ.get(CANDADO_ENV_APAGADO, "").strip().lower() not in ("", "0", "false", "no")


def candado_leer(raiz) -> dict:
    """Contenido de .automejora/candados.json ({} si falta o esta roto: fallo abierto)."""
    try:
        with open(os.path.join(str(raiz), *CANDADO_ARCHIVO), encoding="utf-8-sig") as f:
            datos = json.load(f)
        return datos if isinstance(datos, dict) else {}
    except (OSError, ValueError):
        return {}


def candado_hook(raw, raiz) -> str:
    """Entrada del hook (bytes o texto JSON) -> salida para stdout ('' = dejar pasar)."""
    try:
        if candado_apagado_por_entorno():
            return ""
        texto = raw.decode("utf-8-sig", errors="replace") if isinstance(raw, (bytes, bytearray)) else str(raw or "")
        payload = json.loads(texto) if texto.strip() else {}
        bloqueo = candado_evaluar(payload, candado_leer(raiz), raiz=raiz)
        return json.dumps(candado_respuesta(bloqueo)) if bloqueo else ""
    except Exception:  # fallo abierto: un error del hook nunca bloquea al usuario
        return ""


def candado_hook_main(raiz="") -> None:
    """Hook PreToolUse: lee el JSON de stdin y, si una regla dispara, escribe la denegacion en stdout."""
    try:
        if candado_apagado_por_entorno():
            return
        raw = sys.stdin.buffer.read() if not sys.stdin.isatty() else b""
        salida = candado_hook(raw, raiz or os.getcwd())
        if salida:
            sys.stdout.write(salida + "\n")
            sys.stdout.flush()
    except Exception:
        return
#@candado-ligero@#


def _candado_registrar_cli(sub, parsers):
    """`mem.py pre-tool`: el mismo hook desde el motor entero (mas lento que el ligero, mismo resultado)."""
    sub.add_parser("pre-tool", help="Hook PreToolUse: aplica los candados de .automejora/candados.json")
    return {"pre-tool": _candado_manejar}


def _candado_manejar(root: Path, args) -> bool:
    candado_hook_main(str(root))
    return True


_EXTENSIONES_CLI.append(_candado_registrar_cli)
