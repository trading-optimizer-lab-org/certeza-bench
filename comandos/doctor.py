"""`certeza doctor`: audita la salud de la memoria de uno o de todos los proyectos registrados."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from comandos import doctor_arreglos as arreglos
from comandos import i18n, raiz

# Textos de doctor. Van aqui y no en comandos/i18n.py porque ese archivo queda fuera de este lote.
MENSAJES_DOCTOR = {
    "es": {
        "doctor.ayuda": "Audita uno o todos los proyectos (local)",
        "doctor.cuenta": "  ({dec} dec, {notas} notas, {lecc} lecc)",
        "doctor.linea": "\n[{etiqueta}] {nombre} — {nota}/100{cuenta}  ({ruta})",
        "doctor.todo_correcto": "  [+] Todo correcto.",
        "doctor.uso.vivo": "VIVO",
        "doctor.uso.solo-notas": "SOLO-NOTAS",
        "doctor.uso.sin-uso": "SIN USO",
        "doctor.estado.correcto": "correcto",
        "doctor.estado.advertencia": "advertencia",
        "doctor.estado.fallo": "fallo",
        "doctor.estado.incompleto": "incompleto",
        "doctor.sin_proyectos": "No hay proyectos registrados en proyectos.json.",
        "doctor.media": " | media {media}/100",
        "doctor.resumen": "\nResumen: {total} proyectos | {cuentas}{media}",
        "doctor.uso_real": "Uso real: {vivos} vivos, {solo_notas} solo-notas, {sin_uso} sin uso (plantilla)",
        "doctor.skills_aviso": "\n[AVISO] Skills globales desincronizadas (usa: certeza propagar-skills):",
        "doctor.skills_ok": "\n[OK] Skills globales sincronizadas ({n} destinos: {dests}).",
        "doctor.reglas_aviso": "[AVISO] Reglas globales desincronizadas (usa: certeza propagar-reglas):",
        "doctor.reglas_ok": "[OK] Reglas globales sincronizadas ({etiquetas}).",
    },
    "en": {
        "doctor.ayuda": "Audits one or all projects (local)",
        "doctor.cuenta": "  ({dec} dec, {notas} notes, {lecc} lessons)",
        "doctor.linea": "\n[{etiqueta}] {nombre} — {nota}/100{cuenta}  ({ruta})",
        "doctor.todo_correcto": "  [+] All correct.",
        "doctor.uso.vivo": "LIVE",
        "doctor.uso.solo-notas": "NOTES-ONLY",
        "doctor.uso.sin-uso": "UNUSED",
        "doctor.estado.correcto": "correct",
        "doctor.estado.advertencia": "warning",
        "doctor.estado.fallo": "failed",
        "doctor.estado.incompleto": "incomplete",
        "doctor.sin_proyectos": "No projects registered in proyectos.json.",
        "doctor.media": " | average {media}/100",
        "doctor.resumen": "\nSummary: {total} projects | {cuentas}{media}",
        "doctor.uso_real": "Real use: {vivos} live, {solo_notas} notes-only, {sin_uso} unused (template)",
        "doctor.skills_aviso": "\n[AVISO] Global skills out of sync (run: certeza propagar-skills):",
        "doctor.skills_ok": "\n[OK] Global skills in sync ({n} targets: {dests}).",
        "doctor.reglas_aviso": "[AVISO] Global rules out of sync (run: certeza propagar-reglas):",
        "doctor.reglas_ok": "[OK] Global rules in sync ({etiquetas}).",
    },
}
for _lang, _msgs in MENSAJES_DOCTOR.items():
    i18n.MENSAJES.setdefault(_lang, {}).update(_msgs)


def registrar(sub) -> None:
    p = sub.add_parser("doctor", help=i18n.t("doctor.ayuda"))
    p.add_argument("carpeta", nargs="?", default="")
    p.add_argument("--todos", action="store_true")
    p.add_argument("--json", action="store_true")
    p.add_argument("--arreglar", "--fix", dest="arreglar", action="store_true",
                   help=arreglos.t("doctor.ayuda.arreglar"))
    p.add_argument("--simular", "--dry-run", dest="simular", action="store_true",
                   help=arreglos.t("doctor.ayuda.simular"))
    p.add_argument("--restaurar", metavar="COPIA", default="", help=arreglos.t("doctor.ayuda.restaurar"))


def ejecutar(args) -> None:
    raiz().cmd_doctor(args)


def _hooks_exigidos() -> list[str]:
    """Subcomandos de HOOK_SUBCOMANDOS que la plantilla de hooks de Claude instala. `pre-tool` ya se reconoce
    como hook gestionado, pero doctor no lo exige mientras la plantilla no lo lleve."""
    c = raiz()
    tpl = c._leer_json(c.PLANTILLA / "hooks-claude.json").get("hooks") or {}
    cmds = [str(h.get("command", "")).rstrip() for bloques in tpl.values() for b in bloques for h in b.get("hooks", [])]
    return [k for k in c.HOOK_SUBCOMANDOS if any(cmd.endswith(k) for cmd in cmds)]


def _lint_proyecto(carpeta: Path) -> tuple[list[str], str | None]:
    """Ejecuta el lint del propio proyecto. Devuelve (avisos, error si mem.py fallo)."""
    mem_py = carpeta / "memoria" / "mem.py"
    try:
        r = subprocess.run(raiz().orden_motor(mem_py, "lint", "--fast", "--json"), cwd=carpeta,
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    except (OSError, subprocess.SubprocessError) as exc:
        return [], f"no se pudo ejecutar mem.py lint: {exc}"
    if r.returncode not in (0, 1):
        return [], f"mem.py lint fallo (codigo {r.returncode}): {(r.stderr or r.stdout).strip()[-300:]}"
    try:
        data = json.loads(r.stdout)
        if not isinstance(data, dict):
            return [], f"mem.py lint devolvio una salida inesperada: {r.stdout.strip()[:120]}"
        return list(data.get("avisos") or []), None
    except json.JSONDecodeError:
        return [linea[2:].strip() for linea in r.stdout.splitlines() if linea.startswith("- ")], None


def diagnosticar_proyecto(carpeta: Path) -> dict:
    c = raiz()
    import federacion  # misma cuenta de uso que `pulso`

    m = c.motor()
    carpeta = carpeta.resolve()
    act = federacion.actividad_proyecto(carpeta)
    # `comandos[i]` es el comando exacto que arregla `avisos[i]`.
    base = {"nombre": carpeta.name, "ruta": str(carpeta), "nota": 0, "avisos": [], "comandos": [], "ok": [],
            "uso": act["uso"], "actividad": federacion.resumen_actividad(act)}
    if not carpeta.exists():
        return {**base, "existe": False, "estado": "fallo", "avisos": ["La carpeta no existe"],
                "comandos": ['certeza registrar "<ruta nueva del proyecto>"']}
    mem = carpeta / "memoria"
    if not mem.exists():
        return {**base, "existe": True, "estado": "incompleto",
                "avisos": ["No tiene carpeta memoria/ (ejecuta: certeza montar)"],
                "comandos": [arreglos.cmd_montar(carpeta)]}
    avisos, comandos_aviso, ok = [], [], []

    def avisar(texto: str, comando: str) -> None:
        avisos.append(texto)
        comandos_aviso.append(comando)

    arreglar = arreglos.cmd_arreglar(carpeta)
    lint_cmd = arreglos.cmd_lint(carpeta)
    pen = 0
    fallo = incompleto = False
    for rel in ("memoria/estado.md", "memoria/lecciones.md", "memoria/decisiones.jsonl", "AGENTS.md"):
        if not (carpeta / rel).exists():
            avisar(f"Falta {rel}", arreglos.cmd_montar(carpeta))
            pen += 10
            incompleto = True
    for patron, maximo in m.LIMITES.items():
        for f in carpeta.glob(patron):
            n = f.stat().st_size
            if n > maximo:
                rel = f.relative_to(carpeta).as_posix()
                avisar(f"{rel} pasa el tope: {n / 1024:.1f} KB > {maximo // 1024} KB", arreglos.cmd_tope(carpeta, rel))
                pen += 8
    boot = m.boot_check(carpeta)
    if not boot["hard_cap_ok"]:
        avisar(f"Arranque pesado: {boot['total_kb']} KB > {boot['hard_cap_kb']} KB",
               arreglos.cmd_tope(carpeta, "AGENTS.md, memoria/estado.md o memoria/lecciones.md"))
        pen += 10
    else:
        ok.append(f"Arranque: {boot['total_kb']} KB (<= {boot['hard_cap_kb']} KB)")

    hash_local = c.sha256_file(mem / "mem.py")
    hash_motor = c.sha256_file(mem / "_mem_motor.py")
    hash_plantilla = c.sha256_file(c.PLANTILLA / "mem.py")
    hash_lanzador = c.sha256_file(c.PLANTILLA / "mem_lanzador.py")
    if not hash_local:
        avisar("Falta memoria/mem.py", arreglar)
        pen += 15
        fallo = True
    elif hash_lanzador and hash_local == hash_lanzador and hash_motor == hash_plantilla:
        ok.append("mem.py al dia con la plantilla (cache .pyc)")
    elif hash_local == hash_plantilla and not hash_motor:
        ok.append("mem.py al dia con la plantilla")
    else:
        avisar("memoria/mem.py desactualizado respecto a la plantilla (usa: certeza propagar)", arreglar)
        pen += 5

    if hash_local:
        lint, err = c._lint_proyecto(carpeta)
        if err:
            avisar(err, lint_cmd if arreglos.motor_al_dia(mem) else arreglar)
            pen += 15
            fallo = True
        else:
            for a in lint:
                avisar(f"lint: {a}", lint_cmd)
            pen += min(20, 2 * len(lint))

    json_roto = False
    try:
        hooks_cfg = c._leer_json(carpeta / ".claude" / "settings.json").get("hooks") or {}
    except (ValueError, json.JSONDecodeError):
        hooks_cfg = {}
        json_roto = True
    cmd_hooks = (arreglos.t("doctor.cmd.json", ruta=".claude/settings.json", comando=arreglar) if json_roto
                 else arreglar)
    comandos = [str(h.get("command", "")) for bloques in hooks_cfg.values() if isinstance(bloques, list)
                for b in bloques if isinstance(b, dict) for h in b.get("hooks", []) if isinstance(h, dict)]
    faltan = [k for k in _hooks_exigidos()
              if not any(c._hook_gestionado({"command": cmd}) and cmd.rstrip().endswith(k) for cmd in comandos)]
    if faltan:
        avisar(f"Hooks Claude incompletos (faltan: {', '.join(faltan)}); usa: certeza propagar", cmd_hooks)
        pen += 8
    elif c.fusionar_hooks_claude(carpeta, dry_run=True):
        avisar("Hooks Claude duplicados o antiguos; usa: certeza propagar", cmd_hooks)
        pen += 3
    else:
        ok.append("Hooks Claude al dia")
    ag = c.fusionar_hooks_antigravity(carpeta, dry_run=True)
    if ag:
        avisar("Hook Antigravity ausente o antiguo; usa: certeza propagar",
               arreglos.t("doctor.cmd.json", ruta=".agents/hooks.json", comando=arreglar)
               if ag[0].startswith("ERROR") else arreglar)
        pen += 3

    # Arreglos seguros que solo doctor --arreglar comprueba (los demas ya salen arriba).
    plan = arreglos.planificar(carpeta)
    for a in plan["arreglos"]:
        if a["id"] in PENALIZACION_ARREGLO:
            avisar(a["problema"], arreglar)
            pen += PENALIZACION_ARREGLO[a["id"]]
    for a in plan["manuales"]:
        if a["id"] == "codificacion":
            avisar(a["aviso"], a["comando"])
            pen += 2

    cfg = m.load_config(carpeta)
    st = m._read_sync_state(carpeta)
    if cfg.get("nube") is not False and m.cloud_pending_path(carpeta).exists():
        avisar("Hay cambios de memoria pendientes de subir a la nube", f'certeza nube subir --carpeta "{carpeta}"')
        pen += 2
    from nube.sincro import RETENCIONES  # la misma lista que avisa al arrancar sesion

    accion = (st.get("ultimo_error") or {}).get("accion")
    if accion in RETENCIONES:
        avisar(f"Nube: {st['ultimo_error']['mensaje'][:120]}",
               lint_cmd if accion in ("retenido_secretos", "retenido_privacidad") else f'certeza nube estado --carpeta "{carpeta}"')
        pen += 5
    rid = cfg.get("remote_id")
    if rid and rid in c.registro.colisiones_registro():
        avisar(f"El id remoto {rid} lo usan varias carpetas registradas",
               f'certeza nube vincular --carpeta "{carpeta}" --nuevo-id')
        pen += 10
        fallo = True

    nota = max(0, 100 - pen)
    estado = "fallo" if fallo else ("incompleto" if incompleto else ("correcto" if nota >= 90 and not avisos else "advertencia"))
    return {**base, "existe": True, "nota": nota, "estado": estado, "arranque_kb": boot["total_kb"],
            "avisos": avisos, "comandos": comandos_aviso, "ok": ok}


# Penalizacion de los avisos que solo detecta doctor_arreglos.planificar.
PENALIZACION_ARREGLO = {"gitignore": 2, "gitattributes": 2, "memory_md": 2, "indice": 5}
USO_ETIQUETA = {"vivo": "VIVO", "solo-notas": "SOLO-NOTAS", "sin-uso": "SIN USO"}


def imprimir_diagnostico(res: dict) -> None:
    c = raiz()
    uso = i18n.t("doctor.uso." + res["uso"]) if res.get("uso", "") in c.USO_ETIQUETA else ""
    estado = i18n.t("doctor.estado." + res["estado"]).upper()
    etiqueta = f"{estado} · {uso}" if uso else estado
    a = res.get("actividad") or {}
    cuenta = i18n.t("doctor.cuenta", dec=a.get("decisiones", 0), notas=a.get("notas", 0), lecc=a.get("lecciones", 0)) if a else ""
    print(i18n.t("doctor.linea", etiqueta=etiqueta, nombre=res["nombre"], nota=res["nota"], cuenta=cuenta, ruta=res["ruta"]))
    comandos_aviso = res.get("comandos") or []
    for i, a in enumerate(res["avisos"]):
        print(f"  [!] {a}")
        if i < len(comandos_aviso) and comandos_aviso[i]:
            print(f"      {arreglos.t('doctor.comando', comando=comandos_aviso[i])}")
    if not res["avisos"]:
        print(i18n.t("doctor.todo_correcto"))


def cmd_doctor(args) -> None:
    c = raiz()
    if getattr(args, "restaurar", ""):
        arreglos.ejecutar_restaurar(args)
    if getattr(args, "arreglar", False) or getattr(args, "simular", False):
        arreglos.ejecutar_arreglar(args)
    if args.carpeta and not args.todos:
        res = c.diagnosticar_proyecto(Path(args.carpeta))
        print(json.dumps(res, ensure_ascii=False, indent=2)) if args.json else c.imprimir_diagnostico(res)
        sys.exit(0 if res["estado"] in ("correcto", "advertencia") else 2)
    proys = c.registro.cargar_proyectos()
    if not proys:
        print(i18n.t("doctor.sin_proyectos"))
        sys.exit(2)
    resultados = [c.diagnosticar_proyecto(Path(p["ruta"])) for p in proys]
    if args.json:
        print(json.dumps(resultados, ensure_ascii=False, indent=2))
    else:
        for r in resultados:
            c.imprimir_diagnostico(r)
        notas = [r["nota"] for r in resultados if r.get("existe")]
        cuenta = {e: sum(1 for r in resultados if r["estado"] == e) for e in ("correcto", "advertencia", "fallo", "incompleto")}
        media = i18n.t("doctor.media", media=f"{sum(notas) / len(notas):.1f}") if notas else ""
        cuentas = ", ".join(f"{i18n.t('doctor.estado.' + k)}: {v}" for k, v in cuenta.items())
        print(i18n.t("doctor.resumen", total=len(resultados), cuentas=cuentas, media=media))
        usos = {u: sum(1 for r in resultados if r.get("uso") == u) for u in ("vivo", "solo-notas", "sin-uso")}
        print(i18n.t("doctor.uso_real", vivos=usos["vivo"], solo_notas=usos["solo-notas"], sin_uso=usos["sin-uso"]))
        sk = c.diagnosticar_skills_globales()
        dests = ", ".join(str(d) for d in c.destinos_skills())
        print(i18n.t("doctor.skills_aviso") if sk else i18n.t("doctor.skills_ok", n=len(c.destinos_skills()), dests=dests))
        for a in sk:
            print(f"  [!] {a}")
        rg = c.diagnosticar_reglas_globales()
        dests_rg = c.destinos_reglas_globales()
        if dests_rg:
            etiquetas = ", ".join(e for e, _ in dests_rg)
            print(i18n.t("doctor.reglas_aviso") if rg else i18n.t("doctor.reglas_ok", etiquetas=etiquetas))
            for a in rg:
                print(f"  [!] {a}")
    sys.exit(2 if any(r["estado"] in ("fallo", "incompleto") for r in resultados) else 0)
