"""`certeza montar` (alias `init`): monta la memoria estandar en un proyecto, con perfil sectorial opcional."""
from __future__ import annotations

import json
import subprocess
import sys
from datetime import date
from pathlib import Path

from comandos import i18n, raiz

PRIVACIDAD = ("air-gapped", "privado", "equipo")
VOCABULARIOS = ("tecnico", "usuario")

# Textos de montar. Van aqui y no en comandos/i18n.py porque ese archivo queda fuera de este lote.
MENSAJES_MONTAR = {
    "es": {
        "montar.ok": "[OK] Memoria estándar montada en {carpeta} (tipo: {tipo}).",
        "montar.incompleto": "[INCOMPLETO] Memoria montada en {carpeta} (tipo: {tipo}) con fallos:",
        "montar.sin_carpeta": "[ERROR] Falta la carpeta del proyecto. Uso: certeza montar CARPETA [--perfil PERFIL]",
        "montar.perfil_desconocido": "[ERROR] Perfil desconocido: {perfil}. Perfiles: {lista}.",
        "montar.listar": "Perfiles disponibles:",
        "montar.perfil_linea": "  {nombre}: {titulo}. {descripcion}",
        "montar.perfil": "Perfil: {perfil}.",
        "montar.estructura": "Estructura: {v[estado]}, {v[decisiones]}, {v[lecciones]} y {v[notas]}.",
        "montar.privacidad": "Privacidad guardada: {valor}. Se aplica por código en cada proceso (revísala con `certeza politica`).",
        "montar.candados": "Candados PreToolUse activos ({n} reglas nuevas); revísalos con `certeza candado listar`.",
        "montar.ayuda": "Monta la memoria estandar en un proyecto (local)",
        "montar.ayuda.perfil": "perfil sectorial (ver --listar-perfiles)",
        "montar.ayuda.vocabulario": "terminos de los textos: tecnico o usuario",
        "montar.ayuda.privacidad": "air-gapped, privado o equipo (solo se guarda)",
        "montar.ayuda.listar": "muestra los perfiles sectoriales y sale",
        "montar.ayuda.candados": "anade candados PreToolUse (plantillas de plantilla/candados; sin nombres, todas) e instala el hook",
        "montar.error.configuracion": "configuracion: {exc}",
        "montar.error.id_remoto": "id remoto: {exc}",
        "montar.error.indexacion": "indexacion fallo: {detalle}",
        "montar.error.sin_automejora": "no existe automejora/automejora.py",
        "montar.error.automejora": "automejora fallo: {detalle}",
        "montar.aviso.py_ajenos": "[AVISO] memoria/ trae codigo Python que no es de certeza: {lista}. Los hooks y el "
                                  "motor podrian ejecutarlo; revisalo o borralo si no lo reconoces.",
    },
    "en": {
        "montar.ok": "[OK] Standard memory set up in {carpeta} (type: {tipo}).",
        "montar.incompleto": "[INCOMPLETE] Memory set up in {carpeta} (type: {tipo}) with errors:",
        "montar.sin_carpeta": "[ERROR] The project folder is missing. Usage: certeza init FOLDER [--perfil PROFILE]",
        "montar.perfil_desconocido": "[ERROR] Unknown profile: {perfil}. Profiles: {lista}.",
        "montar.listar": "Available profiles:",
        "montar.perfil_linea": "  {nombre}: {titulo}. {descripcion}",
        "montar.perfil": "Profile: {perfil}.",
        "montar.estructura": "Structure: {v[estado]}, {v[decisiones]}, {v[lecciones]} and {v[notas]}.",
        "montar.privacidad": "Privacy saved: {valor}. It is enforced by code in every process (check it with `certeza politica`).",
        "montar.candados": "PreToolUse locks active ({n} new rules); check them with `certeza candado listar`.",
        "montar.ayuda": "Set up the standard memory in a project (local)",
        "montar.ayuda.perfil": "sector profile (see --listar-perfiles)",
        "montar.ayuda.vocabulario": "terms used in the texts: tecnico (technical) or usuario (user)",
        "montar.ayuda.privacidad": "air-gapped, privado (private) or equipo (team); only saved",
        "montar.ayuda.listar": "lists the sector profiles and exits",
        "montar.ayuda.candados": "adds PreToolUse locks (templates from plantilla/candados; no names means all) and installs the hook",
        "montar.error.configuracion": "configuration: {exc}",
        "montar.error.id_remoto": "remote id: {exc}",
        "montar.error.indexacion": "indexing failed: {detalle}",
        "montar.error.sin_automejora": "automejora/automejora.py does not exist",
        "montar.error.automejora": "automejora failed: {detalle}",
        "montar.aviso.py_ajenos": "[WARNING] memoria/ contains Python code that is not from certeza: {lista}. Hooks "
                                  "and the engine could run it; review it or delete it if you do not recognise it.",
    },
}
for _lang, _msgs in MENSAJES_MONTAR.items():
    i18n.MENSAJES.setdefault(_lang, {}).update(_msgs)


def registrar(sub) -> None:
    p = sub.add_parser("montar", aliases=["init"], help=i18n.t("montar.ayuda"))
    p.add_argument("carpeta", nargs="?", default="")
    p.add_argument("--tipo", choices=["auto", "codigo", "general"], default="auto")
    p.add_argument("--nombre", default="")
    p.add_argument("--con-automejora", action="store_true")
    p.add_argument("--perfil", default="", help=i18n.t("montar.ayuda.perfil"))
    p.add_argument("--vocabulario", choices=VOCABULARIOS, default="", help=i18n.t("montar.ayuda.vocabulario"))
    p.add_argument("--privacidad", choices=PRIVACIDAD, default="", help=i18n.t("montar.ayuda.privacidad"))
    p.add_argument("--listar-perfiles", action="store_true", help=i18n.t("montar.ayuda.listar"))
    p.add_argument("--con-candados", nargs="*", default=None, metavar="PLANTILLA",
                   help=i18n.t("montar.ayuda.candados"))


def ejecutar(args) -> None:
    raiz().cmd_montar(args)


def _perfiles(c) -> dict[str, dict]:
    """Perfiles de plantilla/perfiles/*.json, indexados por nombre de archivo."""
    return {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in sorted((c.PLANTILLA / "perfiles").glob("*.json"))}


def _archivos_base(nombre: str, hoy: str) -> dict[str, str]:
    """Textos iniciales sin perfil: los de siempre."""
    return {
        "estado.md": f"# {nombre} · estado\n\nMáximo 4 KB. Se reescribe entero al cerrar tarea. Última revisión: {hoy}.\n\n"
                     "## En curso\n- Proyecto inicializado con `certeza`.\n\n## Siguiente\n- Definir objetivo y primeras tareas.\n",
        "lecciones.md": f"# {nombre} · lecciones activas\n\nTope 3 KB. Una línea por corrección con fecha y motivo. "
                        "Si un fallo se repite 2 veces: primero candado en código/hook; solo si es imposible, sube a `AGENTS.md`.\n",
        "decisiones.jsonl": "",
        "notas/MEMORY.md": f"# {nombre} · índice de notas\n\n",
    }


def _archivos_perfil(nombre: str, hoy: str, perfil: dict, modo: str) -> dict[str, str]:
    """Textos iniciales de un perfil: su estructura y sus notas semilla, con el vocabulario pedido (siempre en espanol)."""
    v = i18n.vocabulario(modo, "es")
    estado = "".join(f"- {linea.format(v=v)}\n" for linea in perfil["estado"])
    base = {
        "estado.md": f"# {nombre} · {v['estado']}\n\nMáximo 4 KB. Se reescribe entero al cerrar tarea. Última revisión: {hoy}.\n\n"
                     f"## {v['estado']}\n{estado}\n## Siguiente\n- Definir objetivo y primeras tareas.\n",
        "lecciones.md": f"# {nombre} · {v['lecciones']}\n\nTope 3 KB. Una línea por corrección con fecha y motivo. "
                        "Si un fallo se repite 2 veces: primero candado en código/hook; solo si es imposible, sube a `AGENTS.md`.\n\n"
                        f"{perfil['lecciones'].format(v=v)}\n",
        "decisiones.jsonl": "",
        "notas/MEMORY.md": f"# {nombre} · {v['notas']}\n\n"
                           + "".join(f"- [{n['titulo']}]({n['archivo']}) - {n['descripcion']}\n" for n in perfil["notas"]),
    }
    for n in perfil["notas"]:
        cuerpo = "\n\n".join(parrafo.format(v=v) for parrafo in n["cuerpo"])
        base[f"notas/{n['archivo']}"] = (
            f"---\nname: {n['titulo']}\ndescription: {n['descripcion']}\nconfirmada: {hoy}\n"
            f"fuente: perfil {perfil['nombre']} de certeza\n---\n\n# {n['titulo']}\n\n{cuerpo}\n")
    return base


def _reglas(perfil: dict | None, modo: str) -> str:
    if perfil is None:
        return "- (Añade aquí solo reglas fijas y límites).\n"
    v = i18n.vocabulario(modo, "es")
    return "".join(f"- {regla.format(v=v)}\n" for regla in perfil["reglas"])


def _fijar_config(c, carpeta: Path, claves: dict) -> list[str]:
    """Escribe claves en memoria/.mem-config.json y deja el resto como estaba. Si el archivo no se lee, no lo toca."""
    if not claves:
        return []
    try:
        cfg = c.registro.leer_config(carpeta)
    except c.registro.RegistroError as exc:
        return [i18n.t("montar.error.configuracion", exc=exc)]
    cfg.update(claves)
    c._escribir(carpeta / "memoria" / ".mem-config.json", json.dumps(cfg, ensure_ascii=False, indent=2) + "\n")
    return []


MOTOR_PLANTILLA = ("mem.py", "_mem_motor.py")


def py_ajenos(mem: Path) -> list[str]:
    """Modulos Python de memoria/ que no son de la plantilla: un `json.py` o un paquete `json/` ahi podria
    sombrear la biblioteca estandar cuando el lanzador pone memoria/ en sys.path."""
    sueltos = [p.name for p in mem.glob("*.py") if p.name not in MOTOR_PLANTILLA]
    paquetes = [f"{p.parent.name}/" for p in mem.glob("*/__init__.py")]
    return sorted(sueltos + paquetes)


def cmd_montar(args) -> None:
    c = raiz()
    perfiles = _perfiles(c)
    if args.listar_perfiles:
        print(i18n.t("montar.listar"))
        for clave, p in perfiles.items():
            print(i18n.t("montar.perfil_linea", nombre=clave, titulo=p["titulo"], descripcion=p["descripcion"]))
        return
    if not args.carpeta:
        print(i18n.t("montar.sin_carpeta"), file=sys.stderr)
        sys.exit(2)
    if args.perfil and args.perfil not in perfiles:
        print(i18n.t("montar.perfil_desconocido", perfil=args.perfil, lista=", ".join(perfiles)), file=sys.stderr)
        sys.exit(2)
    perfil = perfiles.get(args.perfil)
    modo = args.vocabulario or (perfil["vocabulario"] if perfil else "tecnico")
    carpeta = Path(args.carpeta).resolve()
    carpeta.mkdir(parents=True, exist_ok=True)
    tipo = c.registro.detectar_tipo(carpeta) if args.tipo == "auto" else args.tipo
    nombre = args.nombre or carpeta.name
    mem = carpeta / "memoria"
    (mem / "notas").mkdir(parents=True, exist_ok=True)
    hoy = date.today().isoformat()
    base = _archivos_perfil(nombre, hoy, perfil, modo) if perfil else _archivos_base(nombre, hoy)
    for rel, contenido in base.items():
        if not (mem / rel).exists():
            c._escribir(mem / rel, contenido)
    c._desplegar_motor(mem, dry_run=False)
    ajenos = py_ajenos(mem)
    if ajenos:
        print(i18n.t("montar.aviso.py_ajenos", lista=", ".join(ajenos)), file=sys.stderr)
    errores_lineas = [x for x in c.asegurar_lineas(mem / ".gitignore", c.GITIGNORE_REQUERIDO, False)
                      + c.asegurar_lineas(mem / ".gitattributes", c.GITATTRIBUTES_REQUERIDO, False) if x.startswith("ERROR")]
    if tipo == "codigo" and (carpeta / ".git").exists():
        c._copiar(c.PLANTILLA / "sincronizar.sh", mem / "sincronizar.sh")
    if not (mem / ".mem-config.json").exists():
        c._escribir(mem / ".mem-config.json", json.dumps(
            {"code_repo": "." if tipo == "codigo" else "", "tipo": tipo, "boot_hard_cap_kb": 12, "extra_dirs": []},
            ensure_ascii=False, indent=2) + "\n")
    errores_config = _fijar_config(c, carpeta, {k: v for k, v in (("perfil", args.perfil), ("privacidad", args.privacidad)) if v})
    agents_p = carpeta / "AGENTS.md"
    if not agents_p.exists():
        c._escribir(agents_p, f"# {nombre}\n\nTipo de proyecto: `{tipo}`.\n\n## Reglas del proyecto\n"
                            f"{_reglas(perfil, modo)}\n{c.bloque_seccion()}\n")
        motivo_agents = ""
    else:
        motivo_agents = c._actualizar_agents(agents_p, False)[1]
    if not (carpeta / "CLAUDE.md").exists():
        c._escribir(carpeta / "CLAUDE.md", "@AGENTS.md\n@memoria/estado.md\n@memoria/lecciones.md\n")
    fallos = [x for x in c.fusionar_hooks_claude(carpeta) + c.fusionar_hooks_antigravity(carpeta) if x.startswith("ERROR")]
    candados_nuevos = None
    if args.con_candados is not None:
        from comandos import candado

        try:
            candados_nuevos = candado.anadir_plantillas(carpeta, args.con_candados)
            fallos += [x for x in c.fusionar_hook_pre_tool(carpeta, instalar=True) if x.startswith("ERROR")]
        except ValueError as exc:
            fallos.append(str(exc))
    if motivo_agents.startswith("ERROR"):
        fallos.append(motivo_agents)
    fallos += errores_lineas + errores_config
    c.registro.registrar(carpeta, tipo=tipo)
    try:
        c.registro.asignar_remote_id(carpeta)
    except c.registro.RegistroError as exc:
        fallos.append(i18n.t("montar.error.id_remoto", exc=exc))
    r = subprocess.run(c.orden_motor(mem / "mem.py", "index", "--force"), cwd=carpeta,
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        fallos.append(i18n.t("montar.error.indexacion", detalle=(r.stderr or r.stdout).strip()[-300:]))
    if args.con_automejora:
        if not c.AUTOMEJORA_PY.exists():
            fallos.append(i18n.t("montar.error.sin_automejora"))
        else:
            r2 = subprocess.run([sys.executable, str(c.AUTOMEJORA_PY), "iniciar", str(carpeta), "--tipo", tipo],
                                capture_output=True, text=True, encoding="utf-8", errors="replace")
            if r2.returncode != 0:
                fallos.append(i18n.t("montar.error.automejora", detalle=(r2.stderr or r2.stdout).strip()[-300:]))
    if fallos:
        print(i18n.t("montar.incompleto", carpeta=carpeta, tipo=tipo))
        for f in fallos:
            print(f"  [!] {f}")
    else:
        print(i18n.t("montar.ok", carpeta=carpeta, tipo=tipo))
    if args.perfil:
        print(i18n.t("montar.perfil", perfil=args.perfil))
    if args.perfil or args.vocabulario:
        print(i18n.t("montar.estructura", modo=modo))
    if args.privacidad:
        print(i18n.t("montar.privacidad", valor=args.privacidad))
    if candados_nuevos is not None:
        print(i18n.t("montar.candados", n=len(candados_nuevos)))
    c.imprimir_diagnostico(c.diagnosticar_proyecto(carpeta))
    sys.exit(1 if fallos else 0)
