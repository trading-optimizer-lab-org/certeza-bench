"""`certeza candado`: candados PreToolUse que bloquean llamadas peligrosas del agente antes de que ocurran.

El motor esta en motor/candados.py (validacion anti-ReDoS, evaluacion y salida PreToolUse); este comando solo
lista, anade, prueba, activa o desactiva las reglas de `.automejora/candados.json` (lista `herramientas`; las
demas claves son los candados de texto de automejora y se conservan) e instala el hook en .claude/settings.json.
Las plantillas listas para usar estan en plantilla/candados/*.json.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

from comandos import i18n, raiz

ACCIONES = ("listar", "anadir", "probar", "activar", "desactivar", "instalar-hook")

MENSAJES_CANDADO = {
    "es": {
        "candado.ayuda": "Candados PreToolUse: bloquean llamadas peligrosas del agente (listar, anadir, probar, "
                         "activar, desactivar, instalar-hook)",
        "candado.estado": "Candados: {estado}. Hook PreToolUse: {hook}.",
        "candado.activos": "activos",
        "candado.desactivados": "desactivados en {origen}",
        "candado.instalado": "instalado",
        "candado.no_instalado": "no instalado (certeza candado instalar-hook)",
        "candado.vacio": "Sin reglas. Añade una plantilla: certeza candado anadir --plantilla git-peligroso",
        "candado.regla": "  [{marca}] {id} ({herramienta}): {motivo}",
        "candado.error_regla": "  [IGNORADA] {detalle}",
        "candado.plantillas": "Plantillas disponibles:",
        "candado.plantilla": "  {nombre}: {titulo}. {descripcion} ({n} reglas)",
        "candado.json_roto": "[ERROR] {ruta} no es un objeto JSON válido; arréglalo antes (no se ha tocado).",
        "candado.plantilla_desconocida": "[ERROR] Plantilla desconocida: {nombre}. Plantillas: {lista}.",
        "candado.faltan_datos": "[ERROR] Para una regla propia hacen falta ID, --herramienta, --patron y --motivo "
                                "(o usa --plantilla NOMBRE).",
        "candado.patron_rechazado": "[ERROR] Patrón rechazado para {id}: {motivo}.",
        "candado.anadidas": "[OK] Candados añadidos o actualizados: {ids}.",
        "candado.sin_cambios": "Sin cambios: esas reglas ya estaban.",
        "candado.recordar_hook": "Para que bloqueen de verdad, instala el hook: certeza candado instalar-hook",
        "candado.no_existe": "[ERROR] No hay ningún candado con id {id}.",
        "candado.global_on": "[OK] Candados activados.",
        "candado.global_off": "[OK] Candados desactivados: el hook deja pasar todo hasta `certeza candado activar`.",
        "candado.regla_on": "[OK] Candado {id} activado.",
        "candado.regla_off": "[OK] Candado {id} desactivado.",
        "candado.entorno_off": "[AVISO] CERTEZA_SIN_CANDADOS está puesto en este entorno: el hook deja pasar todo.",
        "candado.falta_prueba": "[ERROR] Indica qué probar: --comando TEXTO, --archivo RUTA o --entrada JSON.",
        "candado.entrada_rota": "[ERROR] --entrada no es un objeto JSON válido.",
        "candado.deny": "BLOQUEADO ({ms} ms): {motivo}",
        "candado.allow": "PERMITIDO ({ms} ms): ningún candado activo bloquea esta llamada.",
        "candado.sin_memoria": "[ERROR] {carpeta} no tiene memoria/mem.py: el hook no tendría motor. Móntala con: "
                               "certeza montar \"{carpeta}\"",
        "candado.hook_al_dia": "[OK] El hook PreToolUse de candados ya estaba al día.",
        "candado.hook_cambio": "[OK] {cambio}.",
    },
    "en": {
        "candado.ayuda": "PreToolUse locks: block dangerous agent tool calls (listar, anadir, probar, activar, "
                         "desactivar, instalar-hook)",
        "candado.estado": "Locks: {estado}. PreToolUse hook: {hook}.",
        "candado.activos": "active",
        "candado.desactivados": "disabled in {origen}",
        "candado.instalado": "installed",
        "candado.no_instalado": "not installed (certeza candado instalar-hook)",
        "candado.vacio": "No rules. Add a template: certeza candado anadir --plantilla git-peligroso",
        "candado.regla": "  [{marca}] {id} ({herramienta}): {motivo}",
        "candado.error_regla": "  [IGNORED] {detalle}",
        "candado.plantillas": "Available templates:",
        "candado.plantilla": "  {nombre}: {titulo}. {descripcion} ({n} rules)",
        "candado.json_roto": "[ERROR] {ruta} is not a valid JSON object; fix it first (left untouched).",
        "candado.plantilla_desconocida": "[ERROR] Unknown template: {nombre}. Templates: {lista}.",
        "candado.faltan_datos": "[ERROR] A custom rule needs ID, --herramienta, --patron and --motivo "
                                "(or use --plantilla NAME).",
        "candado.patron_rechazado": "[ERROR] Pattern rejected for {id}: {motivo}.",
        "candado.anadidas": "[OK] Locks added or updated: {ids}.",
        "candado.sin_cambios": "No changes: those rules were already there.",
        "candado.recordar_hook": "To really block, install the hook: certeza candado instalar-hook",
        "candado.no_existe": "[ERROR] There is no lock with id {id}.",
        "candado.global_on": "[OK] Locks enabled.",
        "candado.global_off": "[OK] Locks disabled: the hook lets everything through until `certeza candado activar`.",
        "candado.regla_on": "[OK] Lock {id} enabled.",
        "candado.regla_off": "[OK] Lock {id} disabled.",
        "candado.entorno_off": "[WARNING] CERTEZA_SIN_CANDADOS is set here: the hook lets everything through.",
        "candado.falta_prueba": "[ERROR] Say what to test: --comando TEXT, --archivo PATH or --entrada JSON.",
        "candado.entrada_rota": "[ERROR] --entrada is not a valid JSON object.",
        "candado.deny": "BLOCKED ({ms} ms): {motivo}",
        "candado.allow": "ALLOWED ({ms} ms): no active lock blocks this call.",
        "candado.sin_memoria": "[ERROR] {carpeta} has no memoria/mem.py: the hook would have no engine. Set it up "
                               "with: certeza init \"{carpeta}\"",
        "candado.hook_al_dia": "[OK] The PreToolUse lock hook was already up to date.",
        "candado.hook_cambio": "[OK] {cambio}.",
    },
}
for _lang, _msgs in MENSAJES_CANDADO.items():
    i18n.MENSAJES.setdefault(_lang, {}).update(_msgs)


def registrar(sub) -> None:
    p = sub.add_parser("candado", aliases=["lock"], help=i18n.t("candado.ayuda"))
    p.add_argument("accion", choices=ACCIONES)
    p.add_argument("id", nargs="?", default="", help="Id del candado (anadir, activar, desactivar)")
    p.add_argument("--carpeta", default=".", help="Proyecto (por defecto, la carpeta actual)")
    p.add_argument("--plantilla", default="", help="anadir: plantilla de plantilla/candados (sin .json)")
    p.add_argument("--plantillas", action="store_true", help="listar: muestra tambien las plantillas")
    p.add_argument("--herramienta", default="", help="Bash, Edit|Write, ... o * (anadir y probar)")
    p.add_argument("--patron", default="", help="anadir: expresion regular que bloquea")
    p.add_argument("--motivo", default="", help="anadir: por que se bloquea (lo lee el agente)")
    p.add_argument("--campo", default="", help="anadir: campo de tool_input (por defecto, el natural)")
    p.add_argument("--comando", default="", help="probar: orden de consola (herramienta Bash por defecto)")
    p.add_argument("--archivo", default="", help="probar: ruta de archivo (herramienta Edit por defecto)")
    p.add_argument("--entrada", default="", help="probar: tool_input completo en JSON")
    p.add_argument("--dry-run", action="store_true", help="instalar-hook: solo muestra el cambio")
    p.add_argument("--json", action="store_true")


def _ruta(carpeta: Path) -> Path:
    return carpeta / ".automejora" / "candados.json"


def _leer(carpeta: Path) -> dict:
    """Lectura estricta para escribir: un archivo roto no se pisa (el hook, en cambio, lo ignora y deja pasar)."""
    ruta = _ruta(carpeta)
    if not ruta.exists():
        return {}
    try:
        datos = json.loads(ruta.read_text(encoding="utf-8-sig"))
    except ValueError:
        datos = None
    if not isinstance(datos, dict):
        print(i18n.t("candado.json_roto", ruta=ruta), file=sys.stderr)
        sys.exit(2)
    return datos


def _modificar(carpeta: Path, cambiar) -> object:
    """Lee, aplica `cambiar(datos)` y guarda de forma atomica bajo el mismo cerrojo que automejora."""
    m = raiz().motor()
    ruta = _ruta(carpeta)
    ruta.parent.mkdir(parents=True, exist_ok=True)
    with m.FileLock(ruta.parent / "casos.lock", timeout=30):
        datos = _leer(carpeta)
        resultado = cambiar(datos)
        if resultado:
            m.write_atomic(ruta, json.dumps(datos, ensure_ascii=False, indent=2) + "\n")
    return resultado


def plantillas() -> dict[str, dict]:
    out = {}
    for f in sorted((raiz().PLANTILLA / "candados").glob("*.json")):
        out[f.stem] = json.loads(f.read_text(encoding="utf-8"))
    return out


def anadir_reglas(carpeta: Path, nuevas: list[dict], sustituir: bool) -> list[str]:
    """Anade las reglas (ya validadas) y devuelve sus ids. Con `sustituir`, una regla con el mismo id se cambia;
    sin el (plantillas), la que ya estaba se respeta aunque el usuario la haya retocado."""
    def cambiar(datos: dict) -> list[str]:
        reglas = datos.setdefault("herramientas", [])
        hechos = []
        for r in nuevas:
            previa = next((i for i, x in enumerate(reglas) if isinstance(x, dict) and x.get("id") == r["id"]), None)
            if previa is None:
                reglas.append(r)
                hechos.append(r["id"])
            elif sustituir and reglas[previa] != r:
                reglas[previa] = r
                hechos.append(r["id"])
        return hechos

    return _modificar(carpeta, cambiar)


def anadir_plantillas(carpeta: Path, nombres: list[str]) -> list[str]:
    """Anade las plantillas (todas si `nombres` esta vacio). Nombre desconocido: ValueError."""
    tpl = plantillas()
    desconocidas = [n for n in nombres if n not in tpl]
    if desconocidas:
        raise ValueError(i18n.t("candado.plantilla_desconocida", nombre=", ".join(desconocidas), lista=", ".join(tpl)))
    nuevas = [dict(r, origen=f"plantilla:{n}") for n in (nombres or list(tpl)) for r in tpl[n]["reglas"]]
    return anadir_reglas(carpeta, nuevas, sustituir=False)


def _hook_instalado(carpeta: Path) -> bool:
    c = raiz()
    try:
        bloques = (c._leer_json(carpeta / ".claude" / "settings.json").get("hooks") or {}).get("PreToolUse") or []
    except ValueError:
        return False
    return any(c._es_hook_candados(h) for b in bloques if isinstance(b, dict) for h in b.get("hooks", []))


def _emitir(args, datos: dict, texto: list[str]) -> None:
    if args.json:
        print(json.dumps(datos, ensure_ascii=False, indent=2))
    else:
        print("\n".join(texto))


def _listar(args, carpeta: Path) -> None:
    m = raiz().motor()
    datos = _leer(carpeta)
    _activas, errores = m.candado_reglas(datos)
    reglas = [r for r in datos.get("herramientas") or [] if isinstance(r, dict)]
    apagado_env = m.candado_apagado_por_entorno()
    hook = _hook_instalado(carpeta)
    tpl = plantillas() if args.plantillas else {}
    if args.json:
        _emitir(args, {"desactivado": datos.get("desactivado") is True, "desactivado_por_entorno": apagado_env,
                       "hook_instalado": hook, "reglas": reglas, "errores": errores,
                       "plantillas": {k: {"titulo": v.get("titulo", ""), "reglas": len(v.get("reglas", []))}
                                      for k, v in tpl.items()}}, [])
        return
    if apagado_env:
        estado = i18n.t("candado.desactivados", origen="CERTEZA_SIN_CANDADOS")
    elif datos.get("desactivado") is True:
        estado = i18n.t("candado.desactivados", origen=".automejora/candados.json")
    else:
        estado = i18n.t("candado.activos")
    lineas = [i18n.t("candado.estado", estado=estado,
                     hook=i18n.t("candado.instalado") if hook else i18n.t("candado.no_instalado"))]
    lineas += [i18n.t("candado.regla", marca="x" if r.get("activo") is not False else " ", id=r.get("id", "?"),
                      herramienta=r.get("herramienta", "?"), motivo=r.get("motivo", "")) for r in reglas]
    lineas += [i18n.t("candado.error_regla", detalle=e) for e in errores]
    if not reglas:
        lineas.append(i18n.t("candado.vacio"))
    if tpl:
        lineas.append(i18n.t("candado.plantillas"))
        lineas += [i18n.t("candado.plantilla", nombre=k, titulo=v.get("titulo", ""), descripcion=v.get("descripcion", ""),
                          n=len(v.get("reglas", []))) for k, v in tpl.items()]
    print("\n".join(lineas))


def _anadir(args, carpeta: Path) -> None:
    m = raiz().motor()
    if args.plantilla:
        tpl = plantillas()
        if args.plantilla not in tpl:
            print(i18n.t("candado.plantilla_desconocida", nombre=args.plantilla, lista=", ".join(tpl)), file=sys.stderr)
            sys.exit(2)
        nuevas = [dict(r, origen=f"plantilla:{args.plantilla}") for r in tpl[args.plantilla]["reglas"]]
    elif args.id and args.herramienta and args.patron and args.motivo.strip():
        nuevas = [{"id": args.id, "herramienta": args.herramienta, "patron": args.patron,
                   "motivo": args.motivo.strip(), **({"campo": args.campo} if args.campo else {})}]
    else:
        print(i18n.t("candado.faltan_datos"), file=sys.stderr)
        sys.exit(2)
    for r in nuevas:
        motivo, _ = m.candado_validar_patron(r["patron"])
        if motivo:
            print(i18n.t("candado.patron_rechazado", id=r["id"], motivo=motivo), file=sys.stderr)
            sys.exit(2)
    hechos = anadir_reglas(carpeta, nuevas, sustituir=not args.plantilla)
    hook = _hook_instalado(carpeta)
    if hook and hechos:
        raiz().fusionar_hook_pre_tool(carpeta)  # el matcher del hook cubre las herramientas nuevas
    texto = [i18n.t("candado.anadidas", ids=", ".join(hechos)) if hechos else i18n.t("candado.sin_cambios")]
    if not hook:
        texto.append(i18n.t("candado.recordar_hook"))
    _emitir(args, {"anadidas": hechos, "hook_instalado": hook}, texto)


def _activar(args, carpeta: Path, activo: bool) -> None:
    if args.id:
        def cambiar(datos: dict):
            regla = next((r for r in datos.get("herramientas") or [] if isinstance(r, dict) and r.get("id") == args.id),
                         None)
            if regla is None:
                return None
            if activo:
                regla.pop("activo", None)
            else:
                regla["activo"] = False
            return [args.id]

        if not _modificar(carpeta, cambiar):
            print(i18n.t("candado.no_existe", id=args.id), file=sys.stderr)
            sys.exit(2)
        texto = [i18n.t("candado.regla_on" if activo else "candado.regla_off", id=args.id)]
    else:
        def cambiar(datos: dict):
            if activo:
                return ["desactivado"] if datos.pop("desactivado", None) is not None else []
            datos["desactivado"] = True
            return ["desactivado"]

        _modificar(carpeta, cambiar)
        texto = [i18n.t("candado.global_on" if activo else "candado.global_off")]
    if activo and raiz().motor().candado_apagado_por_entorno():
        texto.append(i18n.t("candado.entorno_off"))
    _emitir(args, {"id": args.id or None, "activo": activo}, texto)


def _probar(args, carpeta: Path) -> None:
    m = raiz().motor()
    if args.entrada:
        try:
            entrada = json.loads(args.entrada)
        except ValueError:
            entrada = None
        if not isinstance(entrada, dict):
            print(i18n.t("candado.entrada_rota"), file=sys.stderr)
            sys.exit(2)
        herramienta = args.herramienta or "Bash"
    elif args.comando:
        entrada, herramienta = {"command": args.comando}, args.herramienta or "Bash"
    elif args.archivo:
        entrada, herramienta = {"file_path": args.archivo}, args.herramienta or "Edit"
    else:
        print(i18n.t("candado.falta_prueba"), file=sys.stderr)
        sys.exit(2)
    payload = {"hook_event_name": "PreToolUse", "tool_name": herramienta, "tool_input": entrada}
    t0 = time.perf_counter()
    salida = m.candado_hook(json.dumps(payload), carpeta)  # lo mismo que hara el hook, con su fallo abierto
    ms = round((time.perf_counter() - t0) * 1000, 2)
    respuesta = json.loads(salida) if salida else None
    motivo = respuesta["hookSpecificOutput"]["permissionDecisionReason"] if respuesta else ""
    texto = [i18n.t("candado.deny", ms=ms, motivo=motivo) if respuesta else i18n.t("candado.allow", ms=ms)]
    if m.candado_apagado_por_entorno():
        texto.append(i18n.t("candado.entorno_off"))
    _emitir(args, {"decision": "deny" if respuesta else "allow", "motivo": motivo, "ms": ms,
                   "salida_hook": respuesta}, texto)


def _instalar_hook(args, carpeta: Path) -> None:
    if not (carpeta / "memoria" / "mem.py").is_file():
        print(i18n.t("candado.sin_memoria", carpeta=carpeta), file=sys.stderr)
        sys.exit(2)
    cambios = raiz().fusionar_hook_pre_tool(carpeta, dry_run=args.dry_run, instalar=True)
    if any(c.startswith("ERROR") for c in cambios):
        print("\n".join(cambios), file=sys.stderr)
        sys.exit(2)
    texto = [i18n.t("candado.hook_cambio", cambio=c) for c in cambios] or [i18n.t("candado.hook_al_dia")]
    _emitir(args, {"cambios": cambios, "dry_run": args.dry_run}, texto)


def ejecutar(args) -> None:
    carpeta = Path(args.carpeta).resolve()
    if args.accion == "listar":
        _listar(args, carpeta)
    elif args.accion == "anadir":
        _anadir(args, carpeta)
    elif args.accion in ("activar", "desactivar"):
        _activar(args, carpeta, args.accion == "activar")
    elif args.accion == "probar":
        _probar(args, carpeta)
    else:
        _instalar_hook(args, carpeta)
