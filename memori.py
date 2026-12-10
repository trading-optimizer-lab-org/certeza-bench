#!/usr/bin/env python3
"""memori — Sistema estandarizado de memoria y automejora para cualquier proyecto.

Fuente unica de verdad (este repositorio, normalmente en ~/memori o $MEMORI_HOME) para proyectos tecnicos y no tecnicos.

Funciones 100 % locales: montar, registrar, listar, propagar, doctor, evaluar, nube manifiesto.
Funciones que usan la red (y que datos envian):
  - instalar-semantico: descarga modelos de Hugging Face (no envia datos tuyos).
  - nube ...: sube y baja tu memoria CIFRADA en el cliente (AES-256-GCM) a tu boveda privada.
  - automejora.py mejorar: envia instrucciones y casos a Claude o Codex (ver automejora/LEEME.md).
"""
from __future__ import annotations

import argparse
import getpass
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from copy import deepcopy
from datetime import date
from pathlib import Path

# Despacho temprano del servidor MCP: antes de tocar stdout, de importar registro y del analizador de la CLI.
# Con `-I` la carpeta del script no esta en sys.path: se anade a mano.
if __name__ == "__main__" and sys.argv[1:2] in (["mcp"], ["mcp-config"]):
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    if sys.argv[1] == "mcp":
        import mcp_server

        sys.exit(mcp_server.main(sys.argv[2:]))
    import mcp_config

    sys.exit(mcp_config.main(sys.argv[2:]))

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
RAIZ = Path(__file__).resolve().parent
if str(RAIZ) not in sys.path:
    sys.path.insert(0, str(RAIZ))

import registro  # noqa: E402

PLANTILLA = RAIZ / "plantilla"
SKILLS_DIR = RAIZ / "skills"
AUTOMEJORA_PY = RAIZ / "automejora" / "automejora.py"
DESTINOS_SKILLS = [Path.home() / ".claude" / "skills", Path.home() / ".agents" / "skills"]
REGLAS_GLOBALES = PLANTILLA / "reglas-globales.md"
REGLAS_INICIO = "<!-- memori:reglas-globales -->"
REGLAS_FIN = "<!-- /memori:reglas-globales -->"
SECCION_INICIO = "<!-- memori:seccion-memoria -->"
SECCION_FIN = "<!-- /memori:seccion-memoria -->"
# Huellas de versiones antiguas de plantilla/seccion-memoria.md (git ddcf594 y 9a1a93d): solo una
# seccion identica a una plantilla antigua se convierte en bloque gestionado; las personalizadas no se tocan.
SECCION_LEGADO_SHA = {
    "d433dd18de4138fe2ccc5836a2a0a8dc52e904e92c751592642999071effbe2d",
    "eeb288f217093c845f8af5b226aafa3b01385ad69bab0b82a62ba995a0195c1b",
}
GITIGNORE_REQUERIDO = [".mem/*", "!.mem/eval-preguntas.json", "*.tmp", "__pycache__/", "*.pyc"]
GITATTRIBUTES_REQUERIDO = ["*.sh text eol=lf", "decisiones.jsonl merge=union"]
MANAGED_HOOK_RE = re.compile(r"memoria/mem\.py\"?\s+(session-start|pre-compact|hook-check)\b")
HOOK_SUBCOMANDOS = ("session-start", "pre-compact", "hook-check")
HOOK_MARCA = "'memori-hook'"
# Lanzador portable (bash, cmd y PowerShell): sin comillas dobles, $, %, ` ni barras invertidas.
# Busca la raiz con memoria/mem.py en CLAUDE_PROJECT_DIR y luego subiendo desde la carpeta actual,
# entra en ella y ejecuta el motor en el mismo proceso (stdin intacto). Sin motor: sale con 0.
HOOK_LANZADOR = (
    f"{HOOK_MARCA};import os,sys,runpy;from pathlib import Path as P;"
    "e=os.environ.get('CLAUDE_PROJECT_DIR');c=[P(e)] if e else [];c+=[P.cwd(),*P.cwd().parents];"
    "r=next((x for x in c if (x/'memoria'/'mem.py').is_file()),None);r or sys.exit(0);"
    "os.chdir(r);sys.argv=[str(r/'memoria'/'mem.py')]+sys.argv[1:];runpy.run_path(sys.argv[0],run_name='__main__')"
)


def hook_command(sub: str, interprete: str = "python") -> str:
    return f'{interprete} -c "{HOOK_LANZADOR}" {sub}'


def interprete_hook() -> str:
    """Interprete para los hooks: `python` si esta en el PATH (Windows y la mayoria de equipos); si no,
    `python3` (Linux y macOS suelen tener solo ese); si tampoco, la ruta de este interprete con barras
    normales. Sin espacios, comillas ni barras invertidas para que valga en bash, cmd y PowerShell."""
    for nombre in ("python", "python3"):
        if shutil.which(nombre):
            return nombre
    exe = Path(sys.executable).as_posix()
    return exe if exe and not re.search(r"[\s\"'$%`]", exe) else "python"


def _plantilla_hooks(nombre: str) -> dict:
    """Plantilla de hooks con el interprete de esta maquina (las plantillas usan `python`)."""
    tpl = _leer_json(PLANTILLA / nombre)
    interp = interprete_hook()
    if interp == "python":
        return tpl
    texto = json.dumps(tpl, ensure_ascii=False).replace('"command": "python -c ', f'"command": "{interp} -c ')
    return json.loads(texto)


def motor():
    return registro.cargar_motor()


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else ""


def _leer_json(path: Path) -> dict:
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict):
        raise ValueError(f"{path} no es un objeto JSON")
    return data


def _escribir(path: Path, texto: str) -> None:
    motor().write_atomic(path, texto)


def _copiar(src: Path, dst: Path) -> None:
    """Copia a un temporal y sustituye de golpe: un hook de una sesion abierta que arranca justo
    entonces lee el motor viejo o el nuevo, nunca uno a medio copiar."""
    tmp = dst.with_name(f".{dst.name}.{os.getpid()}.tmp")
    try:
        shutil.copy2(src, tmp)
        motor()._replace_retry(tmp, dst)
    finally:
        tmp.unlink(missing_ok=True)


def _actualizar_agents(agents_p: Path, dry_run: bool) -> tuple[str | None, str]:
    """Actualiza la seccion gestionada de AGENTS.md. Lectura estricta (UTF-8 o UTF-16 con BOM, se
    conserva el BOM UTF-8): un AGENTS.md en ANSI no se reescribe, porque sus tildes quedarian rotas."""
    m = motor()
    try:
        texto, bom = m.read_text_strict(agents_p)
    except m.CodificacionError as exc:
        return None, f"ERROR AGENTS.md: {exc}"
    crlf = "\r\n" in texto
    nuevo, motivo = actualizar_seccion(texto.replace("\r\n", "\n"))
    if nuevo is not None and not dry_run:
        # Se conservan los saltos de linea del archivo (CRLF si git los convierte al descargar en Windows).
        _escribir(agents_p, ("\ufeff" if bom else "") + (nuevo.replace("\n", "\r\n") if crlf else nuevo))
    return nuevo, motivo


# =====================================================================
# BLOQUES GESTIONADOS: hooks, seccion de AGENTS.md, .gitignore
# =====================================================================
def _hook_gestionado(h: dict) -> bool:
    cmd = str(h.get("command", ""))
    if HOOK_MARCA in cmd or MANAGED_HOOK_RE.search(cmd):
        return True
    # Version antigua de memori: un echo que recordaba reescribir estado.md antes de compactar.
    return cmd.lstrip().startswith("echo") and "memoria/estado.md" in cmd and "mem.py decide" in cmd


def fusionar_hooks_claude(carpeta: Path, dry_run: bool = False) -> list[str]:
    """Sustituye solo los hooks de memori (deduplicados) y conserva los ajenos."""
    dst = carpeta / ".claude" / "settings.json"
    tpl = _plantilla_hooks("hooks-claude.json")
    try:
        actual = _leer_json(dst)
    except (ValueError, json.JSONDecodeError) as exc:
        return [f"ERROR: {dst} no es JSON valido; no se toca ({exc})"]
    nuevo = deepcopy(actual)
    hooks = nuevo.setdefault("hooks", {})
    cambios = []
    for evento, bloques_tpl in tpl["hooks"].items():
        antes = hooks.get(evento, [])
        lista = []
        quitados = 0
        for b in antes:
            hs = b.get("hooks", []) if isinstance(b, dict) else []
            keep = [h for h in hs if not _hook_gestionado(h)]
            quitados += len(hs) - len(keep)
            if keep or not hs:
                lista.append({**b, "hooks": keep} if hs else b)
        lista.extend(deepcopy(bloques_tpl))
        if lista != antes:
            hooks[evento] = lista
            cambios.append(f"Hooks Claude {evento}: {quitados} de memori sustituido(s) por la version actual")
    if cambios and not dry_run:
        _escribir(dst, json.dumps(nuevo, ensure_ascii=False, indent=2) + "\n")
    return cambios


def fusionar_hooks_antigravity(carpeta: Path, dry_run: bool = False) -> list[str]:
    dst = carpeta / ".agents" / "hooks.json"
    tpl = _plantilla_hooks("hooks-antigravity.json")
    try:
        actual = _leer_json(dst)
    except (ValueError, json.JSONDecodeError) as exc:
        return [f"ERROR: {dst} no es JSON valido; no se toca ({exc})"]
    if actual.get("memori-check") == tpl["memori-check"]:
        return []
    nuevo = dict(actual)
    nuevo["memori-check"] = tpl["memori-check"]
    if not dry_run:
        _escribir(dst, json.dumps(nuevo, ensure_ascii=False, indent=2) + "\n")
    return ["Hook Antigravity memori-check actualizado"]


def _norm_seccion(texto: str) -> str:
    lineas = [l.rstrip() for l in texto.replace("\r\n", "\n").split("\n")]
    while lineas and not lineas[0].strip():
        lineas.pop(0)
    while lineas and not lineas[-1].strip():
        lineas.pop()
    return "\n".join(lineas)


def bloque_seccion() -> str:
    return f"{SECCION_INICIO}\n{(PLANTILLA / 'seccion-memoria.md').read_text(encoding='utf-8').strip()}\n{SECCION_FIN}"


def actualizar_seccion(texto: str) -> tuple[str | None, str]:
    """Devuelve (texto nuevo o None si no se toca, motivo)."""
    bloque = bloque_seccion()
    ini = texto.find(SECCION_INICIO)
    fin = texto.find(SECCION_FIN, ini + 1) if ini >= 0 else -1
    if ini >= 0 and fin >= 0:
        fin += len(SECCION_FIN)
        if texto[ini:fin] == bloque:
            return None, "al dia"
        return texto[:ini] + bloque + texto[fin:], "bloque gestionado actualizado"
    if ini >= 0 or SECCION_FIN in texto:
        return None, "marcadores de memori incompletos o desordenados (no se toca; revisalo a mano)"
    lineas = texto.split("\n")
    ini = next((i for i, l in enumerate(lineas) if l.strip() == "## Memoria"), None)
    if ini is None:
        return texto.rstrip() + "\n\n" + bloque + "\n", "seccion Memoria anadida"
    fin = next((j for j in range(ini + 1, len(lineas)) if lineas[j].startswith("## ") or lineas[j].startswith("<!--")),
               len(lineas))
    actual = "\n".join(lineas[ini:fin])
    if hashlib.sha256(_norm_seccion(actual).encode("utf-8")).hexdigest() in SECCION_LEGADO_SHA:
        nuevo = lineas[:ini] + bloque.split("\n") + ([""] if fin < len(lineas) else []) + lineas[fin:]
        return "\n".join(nuevo).rstrip() + "\n", "plantilla antigua convertida en bloque gestionado"
    return None, "seccion Memoria personalizada (no se toca)"


def asegurar_lineas(path: Path, requeridas: list[str], dry_run: bool) -> list[str]:
    """Anade las lineas que falten. Lectura estricta: un archivo en ANSI no se reescribe (se informa con
    ERROR) y no corta la propagacion del resto de proyectos."""
    m = motor()
    try:
        texto, bom = m.read_text_strict(path) if path.exists() else ("", False)
    except m.CodificacionError as exc:
        return [f"ERROR {path.name}: {exc}"]
    actual = texto.splitlines()
    faltan = [l for l in requeridas if l not in actual]
    if faltan and not dry_run:
        fin = "\r\n" if "\r\n" in texto else "\n"
        _escribir(path, ("\ufeff" if bom else "") + fin.join(actual + faltan) + fin)
    return [f"{path.name}: anadidas {', '.join(faltan)}"] if faltan else []


# =====================================================================
# DOCTOR
# =====================================================================
def _lint_proyecto(carpeta: Path) -> tuple[list[str], str | None]:
    """Ejecuta el lint del propio proyecto. Devuelve (avisos, error si mem.py fallo)."""
    mem_py = carpeta / "memoria" / "mem.py"
    try:
        r = subprocess.run([sys.executable, str(mem_py), "lint", "--fast", "--json"], cwd=carpeta,
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    except (OSError, subprocess.SubprocessError) as exc:
        return [], f"no se pudo ejecutar mem.py lint: {exc}"
    if r.returncode not in (0, 1):
        return [], f"mem.py lint fallo (codigo {r.returncode}): {(r.stderr or r.stdout).strip()[-300:]}"
    try:
        data = json.loads(r.stdout)
        return list(data.get("avisos") or []), None
    except json.JSONDecodeError:
        return [l[2:].strip() for l in r.stdout.splitlines() if l.startswith("- ")], None


def diagnosticar_proyecto(carpeta: Path) -> dict:
    import federacion  # misma cuenta de uso que `pulso`

    m = motor()
    carpeta = carpeta.resolve()
    act = federacion.actividad_proyecto(carpeta)
    base = {"nombre": carpeta.name, "ruta": str(carpeta), "nota": 0, "avisos": [], "ok": [],
            "uso": act["uso"], "actividad": federacion.resumen_actividad(act)}
    if not carpeta.exists():
        return {**base, "existe": False, "estado": "fallo", "avisos": ["La carpeta no existe"]}
    mem = carpeta / "memoria"
    if not mem.exists():
        return {**base, "existe": True, "estado": "incompleto",
                "avisos": ["No tiene carpeta memoria/ (ejecuta: memori montar)"]}
    avisos, ok = [], []
    pen = 0
    fallo = incompleto = False
    for rel in ("memoria/estado.md", "memoria/lecciones.md", "memoria/decisiones.jsonl", "AGENTS.md"):
        if not (carpeta / rel).exists():
            avisos.append(f"Falta {rel}")
            pen += 10
            incompleto = True
    for patron, maximo in m.LIMITES.items():
        for f in carpeta.glob(patron):
            n = f.stat().st_size
            if n > maximo:
                avisos.append(f"{f.relative_to(carpeta).as_posix()} pasa el tope: {n / 1024:.1f} KB > {maximo // 1024} KB")
                pen += 8
    boot = m.boot_check(carpeta)
    if not boot["hard_cap_ok"]:
        avisos.append(f"Arranque pesado: {boot['total_kb']} KB > {boot['hard_cap_kb']} KB")
        pen += 10
    else:
        ok.append(f"Arranque: {boot['total_kb']} KB (<= {boot['hard_cap_kb']} KB)")

    hash_local = sha256_file(mem / "mem.py")
    if not hash_local:
        avisos.append("Falta memoria/mem.py")
        pen += 15
        fallo = True
    elif hash_local != sha256_file(PLANTILLA / "mem.py"):
        avisos.append("memoria/mem.py desactualizado respecto a la plantilla (usa: memori propagar)")
        pen += 5
    else:
        ok.append("mem.py al dia con la plantilla")

    if hash_local:
        lint, err = _lint_proyecto(carpeta)
        if err:
            avisos.append(err)
            pen += 15
            fallo = True
        else:
            for a in lint:
                avisos.append(f"lint: {a}")
            pen += min(20, 2 * len(lint))

    try:
        hooks_cfg = _leer_json(carpeta / ".claude" / "settings.json").get("hooks") or {}
    except (ValueError, json.JSONDecodeError):
        hooks_cfg = {}
    comandos = [str(h.get("command", "")) for bloques in hooks_cfg.values() if isinstance(bloques, list)
                for b in bloques if isinstance(b, dict) for h in b.get("hooks", []) if isinstance(h, dict)]
    faltan = [k for k in HOOK_SUBCOMANDOS
              if not any(_hook_gestionado({"command": c}) and c.rstrip().endswith(k) for c in comandos)]
    if faltan:
        avisos.append(f"Hooks Claude incompletos (faltan: {', '.join(faltan)}); usa: memori propagar")
        pen += 8
    elif fusionar_hooks_claude(carpeta, dry_run=True):
        avisos.append("Hooks Claude duplicados o antiguos; usa: memori propagar")
        pen += 3
    else:
        ok.append("Hooks Claude al dia")
    if fusionar_hooks_antigravity(carpeta, dry_run=True):
        avisos.append("Hook Antigravity ausente o antiguo; usa: memori propagar")
        pen += 3

    cfg = m.load_config(carpeta)
    st = m._read_sync_state(carpeta)
    if cfg.get("nube") is not False and m.cloud_pending_path(carpeta).exists():
        avisos.append("Hay cambios de memoria pendientes de subir a la nube")
        pen += 2
    from nube.sincro import RETENCIONES  # la misma lista que avisa al arrancar sesion

    if (st.get("ultimo_error") or {}).get("accion") in RETENCIONES:
        avisos.append(f"Nube: {st['ultimo_error']['mensaje'][:120]}")
        pen += 5
    rid = cfg.get("remote_id")
    if rid and rid in registro.colisiones_registro():
        avisos.append(f"El id remoto {rid} lo usan varias carpetas registradas")
        pen += 10
        fallo = True

    nota = max(0, 100 - pen)
    estado = "fallo" if fallo else ("incompleto" if incompleto else ("correcto" if nota >= 90 and not avisos else "advertencia"))
    return {**base, "existe": True, "nota": nota, "estado": estado, "arranque_kb": boot["total_kb"],
            "avisos": avisos, "ok": ok}


USO_ETIQUETA = {"vivo": "VIVO", "solo-notas": "SOLO-NOTAS", "sin-uso": "SIN USO"}


def imprimir_diagnostico(res: dict) -> None:
    uso = USO_ETIQUETA.get(res.get("uso", ""), "")
    etiqueta = f"{res['estado'].upper()} · {uso}" if uso else res["estado"].upper()
    a = res.get("actividad") or {}
    cuenta = f"  ({a.get('decisiones', 0)} dec, {a.get('notas', 0)} notas, {a.get('lecciones', 0)} lecc)" if a else ""
    print(f"\n[{etiqueta}] {res['nombre']} — {res['nota']}/100{cuenta}  ({res['ruta']})")
    for a in res["avisos"]:
        print(f"  [!] {a}")
    if not res["avisos"]:
        print("  [+] Todo correcto.")


def cmd_doctor(args) -> None:
    if args.carpeta and not args.todos:
        res = diagnosticar_proyecto(Path(args.carpeta))
        print(json.dumps(res, ensure_ascii=False, indent=2)) if args.json else imprimir_diagnostico(res)
        sys.exit(0 if res["estado"] in ("correcto", "advertencia") else 2)
    proys = registro.cargar_proyectos()
    if not proys:
        print("No hay proyectos registrados en proyectos.json.")
        sys.exit(2)
    resultados = [diagnosticar_proyecto(Path(p["ruta"])) for p in proys]
    if args.json:
        print(json.dumps(resultados, ensure_ascii=False, indent=2))
    else:
        for r in resultados:
            imprimir_diagnostico(r)
        notas = [r["nota"] for r in resultados if r.get("existe")]
        cuenta = {e: sum(1 for r in resultados if r["estado"] == e) for e in ("correcto", "advertencia", "fallo", "incompleto")}
        print(f"\nResumen: {len(resultados)} proyectos | " + ", ".join(f"{k}: {v}" for k, v in cuenta.items())
              + (f" | media {sum(notas) / len(notas):.1f}/100" if notas else ""))
        usos = {u: sum(1 for r in resultados if r.get("uso") == u) for u in ("vivo", "solo-notas", "sin-uso")}
        print(f"Uso real: {usos['vivo']} vivos, {usos['solo-notas']} solo-notas, {usos['sin-uso']} sin uso (plantilla)")
        sk = diagnosticar_skills_globales()
        dests = ", ".join(str(d) for d in destinos_skills())
        print("\n[AVISO] Skills globales desincronizadas (usa: memori propagar-skills):" if sk
              else f"\n[OK] Skills globales sincronizadas ({len(destinos_skills())} destinos: {dests}).")
        for a in sk:
            print(f"  [!] {a}")
        rg = diagnosticar_reglas_globales()
        dests_rg = destinos_reglas_globales()
        if dests_rg:
            etiquetas = ", ".join(e for e, _ in dests_rg)
            print("[AVISO] Reglas globales desincronizadas (usa: memori propagar-reglas):" if rg
                  else f"[OK] Reglas globales sincronizadas ({etiquetas}).")
            for a in rg:
                print(f"  [!] {a}")
    sys.exit(2 if any(r["estado"] in ("fallo", "incompleto") for r in resultados) else 0)


# =====================================================================
# MONTAR Y PROPAGAR
# =====================================================================
def cmd_montar(args) -> None:
    carpeta = Path(args.carpeta).resolve()
    carpeta.mkdir(parents=True, exist_ok=True)
    tipo = registro.detectar_tipo(carpeta) if args.tipo == "auto" else args.tipo
    nombre = args.nombre or carpeta.name
    mem = carpeta / "memoria"
    (mem / "notas").mkdir(parents=True, exist_ok=True)
    hoy = date.today().isoformat()
    base = {
        "estado.md": f"# {nombre} · estado\n\nMáximo 4 KB. Se reescribe entero al cerrar tarea. Última revisión: {hoy}.\n\n"
                     "## En curso\n- Proyecto inicializado con `memori`.\n\n## Siguiente\n- Definir objetivo y primeras tareas.\n",
        "lecciones.md": f"# {nombre} · lecciones activas\n\nTope 3 KB. Una línea por corrección con fecha y motivo. "
                        "Si un fallo se repite 2 veces: primero candado en código/hook; solo si es imposible, sube a `AGENTS.md`.\n",
        "decisiones.jsonl": "",
        "notas/MEMORY.md": f"# {nombre} · índice de notas\n\n",
    }
    for rel, contenido in base.items():
        if not (mem / rel).exists():
            _escribir(mem / rel, contenido)
    _copiar(PLANTILLA / "mem.py", mem / "mem.py")
    errores_lineas = [c for c in asegurar_lineas(mem / ".gitignore", GITIGNORE_REQUERIDO, False)
                      + asegurar_lineas(mem / ".gitattributes", GITATTRIBUTES_REQUERIDO, False) if c.startswith("ERROR")]
    if tipo == "codigo" and (carpeta / ".git").exists():
        _copiar(PLANTILLA / "sincronizar.sh", mem / "sincronizar.sh")
    if not (mem / ".mem-config.json").exists():
        _escribir(mem / ".mem-config.json", json.dumps(
            {"code_repo": "." if tipo == "codigo" else "", "tipo": tipo, "boot_hard_cap_kb": 12, "extra_dirs": []},
            ensure_ascii=False, indent=2) + "\n")
    agents_p = carpeta / "AGENTS.md"
    if not agents_p.exists():
        _escribir(agents_p, f"# {nombre}\n\nTipo de proyecto: `{tipo}`.\n\n## Reglas del proyecto\n"
                            f"- (Añade aquí solo reglas fijas y límites).\n\n{bloque_seccion()}\n")
        motivo_agents = ""
    else:
        motivo_agents = _actualizar_agents(agents_p, False)[1]
    if not (carpeta / "CLAUDE.md").exists():
        _escribir(carpeta / "CLAUDE.md", "@AGENTS.md\n@memoria/estado.md\n@memoria/lecciones.md\n")
    fallos = [c for c in fusionar_hooks_claude(carpeta) + fusionar_hooks_antigravity(carpeta) if c.startswith("ERROR")]
    if motivo_agents.startswith("ERROR"):
        fallos.append(motivo_agents)
    fallos += errores_lineas
    registro.registrar(carpeta, tipo=tipo)
    try:
        registro.asignar_remote_id(carpeta)
    except registro.RegistroError as exc:
        fallos.append(f"id remoto: {exc}")
    r = subprocess.run([sys.executable, str(mem / "mem.py"), "index", "--force"], cwd=carpeta,
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        fallos.append(f"indexacion fallo: {(r.stderr or r.stdout).strip()[-300:]}")
    if args.con_automejora:
        if not AUTOMEJORA_PY.exists():
            fallos.append("no existe automejora/automejora.py")
        else:
            r2 = subprocess.run([sys.executable, str(AUTOMEJORA_PY), "iniciar", str(carpeta), "--tipo", tipo],
                                capture_output=True, text=True, encoding="utf-8", errors="replace")
            if r2.returncode != 0:
                fallos.append(f"automejora fallo: {(r2.stderr or r2.stdout).strip()[-300:]}")
    if fallos:
        print(f"[INCOMPLETO] Memoria montada en {carpeta} (tipo: {tipo}) con fallos:")
        for f in fallos:
            print(f"  [!] {f}")
    else:
        print(f"[OK] Memoria estándar montada en {carpeta} (tipo: {tipo}).")
    imprimir_diagnostico(diagnosticar_proyecto(carpeta))
    sys.exit(1 if fallos else 0)


def destinos_skills() -> list[Path]:
    """Devuelve los destinos de skills globales (Claude, Codex/Antigravity y Hermes si esta instalado)."""
    destinos: list[Path] = []
    vistos: set[str] = set()

    def _anadir(p: Path) -> None:
        clave = os.path.normcase(str(p.resolve(strict=False)))
        if clave not in vistos:
            vistos.add(clave)
            destinos.append(p)

    for d in DESTINOS_SKILLS:
        _anadir(d)
    local_app = os.environ.get("LOCALAPPDATA", "").strip()
    if local_app:
        hermes_local = Path(local_app) / "hermes" / "skills"
        if hermes_local.is_dir():
            _anadir(hermes_local / "productivity")
    hermes_home = Path.home() / ".hermes" / "skills"
    if hermes_home.is_dir():
        _anadir(hermes_home / "productivity")
    return destinos


def propagar_skills(dry_run: bool = False) -> list[str]:
    cambios = []
    if not SKILLS_DIR.exists():
        return cambios
    destinos = destinos_skills()
    for skill_dir in sorted(p for p in SKILLS_DIR.iterdir() if p.is_dir() and (p / "SKILL.md").exists()):
        src = skill_dir / "SKILL.md"
        for base_dst in destinos:
            dst = base_dst / skill_dir.name / "SKILL.md"
            if sha256_file(dst) != sha256_file(src):
                cambios.append(f"Sincronizada skill '{skill_dir.name}' -> {dst}")
                if not dry_run:
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(src, dst)
    return cambios


def diagnosticar_skills_globales() -> list[str]:
    avisos = []
    if not SKILLS_DIR.exists():
        return avisos
    destinos = destinos_skills()
    for skill_dir in sorted(SKILLS_DIR.iterdir()):
        src = skill_dir / "SKILL.md"
        if not skill_dir.is_dir() or not src.exists():
            continue
        for base_dst in destinos:
            dst = base_dst / skill_dir.name / "SKILL.md"
            if not dst.exists():
                avisos.append(f"Falta skill '{skill_dir.name}' en {base_dst}")
            elif sha256_file(dst) != sha256_file(src):
                avisos.append(f"Skill '{skill_dir.name}' desactualizada en {base_dst}")
    return avisos


def destinos_reglas_globales() -> list[tuple[str, Path]]:
    """Devuelve los archivos de reglas globales existentes en este equipo (Claude, Codex, Antigravity, Hermes)."""
    candidatos: list[tuple[str, Path]] = [
        ("Claude", Path.home() / ".claude" / "CLAUDE.md"),
        ("Codex", Path.home() / ".codex" / "AGENTS.md"),
        ("Antigravity", Path.home() / ".gemini" / "config" / "GEMINI.md"),
    ]
    local_app = os.environ.get("LOCALAPPDATA", "").strip()
    if local_app:
        candidatos.append(("Hermes", Path(local_app) / "hermes" / "SOUL.md"))
    candidatos.append(("Hermes (~/.hermes)", Path.home() / ".hermes" / "SOUL.md"))
    destinos: list[tuple[str, Path]] = []
    vistos: set[str] = set()
    for etiqueta, ruta in candidatos:
        if not ruta.is_file():
            continue
        clave = os.path.normcase(str(ruta.resolve(strict=False)))
        if clave not in vistos:
            vistos.add(clave)
            destinos.append((etiqueta, ruta))
    return destinos


def reglas_personales() -> Path:
    """Preferencias propias de este equipo (idioma, rutas, herramientas): fuera de git, en ~/.memori."""
    return Path.home() / ".memori" / "reglas-personales.md"


def bloque_reglas_globales() -> str:
    cuerpo = REGLAS_GLOBALES.read_text(encoding="utf-8").replace("\r\n", "\n").strip()
    personal = reglas_personales()
    if personal.is_file():
        extra = personal.read_text(encoding="utf-8-sig").replace("\r\n", "\n").strip()
        if extra:
            cuerpo += "\n\n" + extra
    return f"{REGLAS_INICIO}\n{cuerpo}\n{REGLAS_FIN}"


def actualizar_bloque_reglas(texto: str) -> tuple[str | None, str]:
    bloque = bloque_reglas_globales()
    if REGLAS_INICIO in texto and REGLAS_FIN in texto:
        i = texto.index(REGLAS_INICIO)
        f = texto.index(REGLAS_FIN, i) + len(REGLAS_FIN)
        if texto[i:f] == bloque:
            return None, "al_dia"
        return texto[:i] + bloque + texto[f:], "bloque de reglas globales actualizado"
    base = texto.rstrip("\n")
    nuevo = (base + "\n\n" + bloque + "\n") if base else (bloque + "\n")
    return nuevo, "bloque de reglas globales anadido"


def propagar_reglas_globales(dry_run: bool = False) -> list[str]:
    cambios = []
    if not REGLAS_GLOBALES.is_file():
        return cambios
    m = motor()
    for etiqueta, ruta in destinos_reglas_globales():
        try:
            texto, bom = m.read_text_strict(ruta)
        except m.CodificacionError as exc:
            cambios.append(f"ERROR {etiqueta} ({ruta}): {exc}")
            continue
        crlf = "\r\n" in texto
        nuevo, motivo = actualizar_bloque_reglas(texto.replace("\r\n", "\n"))
        if nuevo is not None:
            if not dry_run:
                try:
                    _escribir(ruta, ("\ufeff" if bom else "") + (nuevo.replace("\n", "\r\n") if crlf else nuevo))
                except OSError as exc:  # un destino bloqueado no impide actualizar los demas, pero cuenta
                    cambios.append(f"ERROR {etiqueta} ({ruta}): no se pudo escribir ({exc})")
                    continue
            cambios.append(f"{etiqueta} ({ruta}): {motivo}")
    return cambios


def diagnosticar_reglas_globales() -> list[str]:
    avisos = []
    if not REGLAS_GLOBALES.is_file():
        return avisos
    m = motor()
    for etiqueta, ruta in destinos_reglas_globales():
        try:
            texto, _ = m.read_text_strict(ruta)
        except m.CodificacionError as exc:
            avisos.append(f"{etiqueta} ({ruta}): codificacion no valida ({exc})")
            continue
        nuevo, motivo = actualizar_bloque_reglas(texto.replace("\r\n", "\n"))
        if nuevo is not None:
            avisos.append(f"{etiqueta} ({ruta}): {motivo}")
    return avisos


def _git_en(carpeta: Path, *args: str) -> subprocess.CompletedProcess | None:
    try:
        return subprocess.run(["git", *args], cwd=carpeta, capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=15)
    except (OSError, subprocess.SubprocessError):
        return None


def destrackear_mem(mem: Path, dry_run: bool) -> list[str]:
    """Saca del indice de git lo de memoria/.mem/ que .gitignore excluye pero entro antes en git.
    No borra nada del disco ni hace commit ni push: lo guarda el propio proyecto (sincronizar.sh o su chat)."""
    if not (mem / ".mem").is_dir():
        return []
    r = _git_en(mem, "ls-files", "-z", "-ci", "--exclude-standard", "--", ".mem")
    if r is None or r.returncode != 0:
        return []  # sin git, sin repositorio o git ocupado: no hay nada que hacer aqui
    rutas = [x for x in r.stdout.split("\0") if x]
    if not rutas:
        return []
    nombres = ", ".join(Path(x).name for x in rutas[:4]) + (f" y {len(rutas) - 4} mas" if len(rutas) > 4 else "")
    if dry_run:
        return [f"Se sacaran de git {len(rutas)} archivo(s) ignorados de .mem/ ({nombres}), sin borrarlos del disco"]
    r = _git_en(mem, "rm", "-q", "--cached", "--ignore-unmatch", "--", *rutas)
    if r is None or r.returncode != 0:
        err = "" if r is None else (r.stderr or r.stdout).strip()[-200:]
        return [f"AVISO: no se pudieron sacar de git {len(rutas)} archivo(s) de .mem/: {err}"]
    return [f"Sacados de git {len(rutas)} archivo(s) ignorados de .mem/ ({nombres}); siguen en disco, sin commit"]


def propagar_proyecto(carpeta: Path, dry_run: bool, con_hooks: bool = True) -> list[str]:
    mem = carpeta / "memoria"
    cambios = []
    # El id remoto va antes que el motor: un hook de una sesion abierta puede sincronizar en cuanto
    # se copia el motor nuevo, y debe encontrar ya el id (si no, crearia uno distinto).
    if not registro.remote_id_de(carpeta):
        if dry_run:
            cambios.append("Se asignara id remoto")
        else:
            try:
                rid = registro.asignar_remote_id(carpeta, legado="forzar")
                cambios.append(f"Id remoto asignado: {rid}")
            except registro.RegistroError as exc:
                cambios.append(f"ERROR id remoto: {exc}")
    if sha256_file(mem / "mem.py") != sha256_file(PLANTILLA / "mem.py"):
        cambios.append("Actualizado memoria/mem.py")
        if not dry_run:
            _copiar(PLANTILLA / "mem.py", mem / "mem.py")
    if (mem / "sincronizar.sh").exists() and sha256_file(mem / "sincronizar.sh") != sha256_file(PLANTILLA / "sincronizar.sh"):
        cambios.append("Actualizado memoria/sincronizar.sh")
        if not dry_run:
            _copiar(PLANTILLA / "sincronizar.sh", mem / "sincronizar.sh")
    cambios += asegurar_lineas(mem / ".gitignore", GITIGNORE_REQUERIDO, dry_run)
    cambios += asegurar_lineas(mem / ".gitattributes", GITATTRIBUTES_REQUERIDO, dry_run)
    cambios += destrackear_mem(mem, dry_run)
    if con_hooks:
        cambios += fusionar_hooks_claude(carpeta, dry_run) + fusionar_hooks_antigravity(carpeta, dry_run)
    agents_p = carpeta / "AGENTS.md"
    if agents_p.exists():
        nuevo, motivo = _actualizar_agents(agents_p, dry_run)
        if motivo.startswith("ERROR"):
            cambios.append(motivo)
        elif nuevo is not None:
            cambios.append(f"AGENTS.md: {motivo}")
        elif "personalizada" in motivo or "desordenados" in motivo:
            cambios.append(f"AGENTS.md: {motivo}")
    return cambios


def cmd_propagar(args) -> None:
    rutas = [Path(args.proyecto).resolve()] if args.proyecto else [Path(p["ruta"]).resolve() for p in registro.cargar_proyectos()]
    etiqueta = "SIMULACION" if args.dry_run else "APLICADO"
    errores = 0
    for carpeta in rutas:
        if not (carpeta / "memoria").exists():
            print(f"[SKIP] {carpeta} (sin memoria/)")
            continue
        cambios = propagar_proyecto(carpeta, args.dry_run, con_hooks=not args.sin_hooks)
        errores += sum(1 for c in cambios if c.startswith("ERROR"))
        print(f"[{etiqueta}] {carpeta.name}: {len(cambios)} cambio(s)")
        for c in cambios:
            print(f"  - {c}")
    if args.con_skills:
        sk = propagar_skills(dry_run=args.dry_run)
        print(f"[{etiqueta}] Skills globales: {len(sk)} cambio(s)")
        for c in sk:
            print(f"  - {c}")
    if getattr(args, "con_reglas", False):
        rg = propagar_reglas_globales(dry_run=args.dry_run)
        errores += sum(1 for c in rg if c.startswith("ERROR"))
        print(f"[{etiqueta}] Reglas globales: {len(rg)} cambio(s)")
        for c in rg:
            print(f"  - {c}")
    sys.exit(1 if errores else 0)


def cmd_propagar_skills(args) -> None:
    cambios = propagar_skills(dry_run=args.dry_run)
    print(f"[{'SIMULACION' if args.dry_run else 'APLICADO'}] Skills globales: {len(cambios)} cambio(s)")
    for c in cambios:
        print(f"  - {c}")


def cmd_propagar_reglas(args) -> None:
    cambios = propagar_reglas_globales(dry_run=args.dry_run)
    print(f"[{'SIMULACION' if args.dry_run else 'APLICADO'}] Reglas globales: {len(cambios)} cambio(s)")
    for c in cambios:
        print(f"  - {c}")
    if any(c.startswith("ERROR") for c in cambios):
        sys.exit(1)


def cmd_evaluar(args) -> None:
    cmd = [sys.executable, str(RAIZ / "evaluar.py")]
    for flag in ("benchmark", "anti_overfit", "federado", "todos", "json"):
        if getattr(args, flag):
            cmd.append("--" + flag.replace("_", "-"))
    if args.proyecto:
        cmd += ["--proyecto", args.proyecto]
    sys.exit(subprocess.run(cmd, check=False).returncode)


def cmd_pulso(args) -> None:
    import federacion

    items = federacion.generar_pulso(solo_activos_dias=args.solo_activos, limite=args.limite)
    if args.json:
        print(json.dumps({"proyectos": items, "total": len(items)}, ensure_ascii=False, indent=2))
        return
    texto = federacion.formatear_pulso(items, max_bytes=args.max_bytes)
    if args.guardar:
        dest = Path(args.guardar).expanduser().resolve()
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(texto, encoding="utf-8")
        print(f"[OK] Pulso guardado en {dest} ({len(items)} proyectos, {len(texto.encode('utf-8'))} B)")
        return
    print(texto, end="")


def cmd_ask_todos(args) -> None:
    import federacion

    cobertura: dict = {}
    hits = federacion.buscar_en_todos(
        args.consulta,
        limite=args.limit,
        proyecto_filtro=args.proyecto,
        semantico=args.semantico,
        timeout_s=args.timeout,
        cobertura=cobertura,
    )
    fallidos = cobertura.get("fallidos") or []
    if args.json:
        print(json.dumps({"consulta": args.consulta, "resultados": hits, "total": len(hits),
                          "cobertura": {"parcial": bool(fallidos), "consultados": cobertura.get("consultados", 0),
                                        "fallidos": fallidos}}, ensure_ascii=False, indent=2))
        return
    if not hits:
        donde = "los proyectos que respondieron" if fallidos else "los proyectos registrados"
        print(f"Sin resultados en {donde} para: {args.consulta}")
    for h in hits:
        sec = f" · {h['seccion']}" if h["seccion"] else ""
        hid = f" [{h['id']}]" if h["id"] else ""
        print(f"[{h['proyecto']}]{sec}{hid}")
        print(f"  {h['respuesta']}")
    if fallidos:
        print(f"[AVISO] Cobertura parcial: {len(fallidos)} proyecto(s) no se pudieron consultar "
              f"(el dato podria estar ahi):")
        for f in fallidos:
            print(f"  - {f['proyecto']}: {f['motivo']}")


# =====================================================================
# CAPA SEMANTICA (modelos con revision y hash fijados)
# =====================================================================
def _check_pkg(mod_name: str) -> bool:
    try:
        __import__(mod_name)
        return True
    except Exception:
        return False


def cmd_instalar_semantico(args) -> None:
    from nube import modelos

    pkgs = ["onnxruntime", "tokenizers", "numpy", "huggingface_hub"]
    faltan = [p for p in pkgs if not _check_pkg(p)]
    if args.estado:
        print("=== CAPA SEMANTICA OPCIONAL (ONNX CPU, 0 EUR, todo en local tras descargar) ===")
        print(f"Carpeta de modelos: {modelos.models_dir()}")
        for p in pkgs:
            print(f"   [{'OK' if p not in faltan else 'FALTA'}] {p}")
        for perfil, specs in modelos.PROFILES.items():
            print(f"   Perfil '{perfil}':")
            for s in specs:
                ok = modelos.installed(s, verify=args.verificar)
                print(f"     [{'OK' if ok else '--'}] {s['rol']}: {s['carpeta']} ({s['tamano']}, licencia {s['licencia']})")
        if faltan:
            print(f"\nPara instalar dependencias: pip install {' '.join(faltan)}")
        return
    if faltan:
        print(f"[!] Faltan paquetes: {', '.join(faltan)}. Instala con: pip install {' '.join(faltan)}")
        print("    Sin ellos memori sigue funcionando al 100 % con la capa lexica (SQLite FTS5).")
        sys.exit(1)
    specs = modelos.PROFILES[args.perfil]
    if args.perfil == "jina-nc":
        print("[AVISO] jina-reranker-v2 tiene licencia CC-BY-NC-4.0: solo uso NO comercial.")
    print(f"=== INSTALANDO CAPA SEMANTICA (perfil: {args.perfil}) en {modelos.models_dir()} ===")
    for s in specs:
        hechos = modelos.install_from_hf(s, force=args.forzar)
        print(f"[OK] {s['carpeta']} ({s['licencia']}): {len(hechos)} archivo(s) descargados y verificados")
    prueba = modelos.smoke_test({"reranker": specs[1]["carpeta"], "embedder": specs[0]["carpeta"]})
    if prueba["errores"] or not prueba["embedder"]:
        print(f"[FALLO] La prueba de inferencia fallo: {prueba['errores'] or 'no se cargo el embedder'}")
        sys.exit(1)
    print(f"[OK] Prueba de inferencia: {prueba['embedder']} | {prueba['reranker']}")
    if args.perfil != "completo":
        print(f"Para usar este perfil en un proyecto: \"embedder\": \"{specs[0]['carpeta']}\", "
              f"\"reranker\": \"{specs[1]['carpeta']}\" en memoria/.mem-config.json")


# =====================================================================
# NUBE
# =====================================================================
SILENCIABLES = {"al_dia", "subido", "pendiente_subida", "deshabilitado", "sin_configurar", "ocupado", "sin_conflictos"}


def _imprimir_res(res: dict, silencioso: bool) -> None:
    # Un resultado "tranquilo" con avisos (subida retenida, revision apartada...) si se muestra.
    if silencioso and res["accion"] in SILENCIABLES and not res.get("avisos"):
        return
    if silencioso and res["accion"] == "sin_red":
        return
    etiqueta = "[SYNC]" if res["codigo"] == 0 and not res.get("avisos") else "[AVISO SYNC]"
    print(f"{etiqueta} {res['mensaje'] or res['accion']}")
    for extra in ("aviso_estado", "recuperado"):
        if res.get(extra):
            print(f"  ({res[extra]})")


def _carpeta_de(args, obligatoria: bool = True) -> Path | None:
    if args.carpeta:
        return Path(args.carpeta).resolve()
    if args.proyecto:
        p = registro.buscar_proyecto(args.proyecto)
        if p is None:
            raise SystemExit(f"No hay ningun proyecto registrado con id o nombre '{args.proyecto}'")
        return Path(p["ruta"]).resolve()
    if obligatoria:
        return Path.cwd().resolve()
    return None


def _nube_configurar(nb, args) -> int:
    for viejo in ("token", "key", "access_key", "secret_key"):
        if getattr(args, viejo):
            print(f"[ERROR] Por seguridad ya no se aceptan secretos como argumento (--{viejo.replace('_', '-')}). "
                  "Usa --clave-archivo/--clave-stdin para la clave E2EE, --credenciales-s3 para S3 y "
                  "`gh auth login` o GITHUB_TOKEN para GitHub.")
            return nb.CONFIG
    try:
        cfg = nb.load_persisted()
    except nb.ConfigError as exc:
        print(f"[ERROR] {exc}")
        return nb.CONFIG
    if args.backend:
        cfg["backend"] = args.backend
    elif args.repo:
        cfg["backend"] = "github"
    elif args.endpoint:
        cfg["backend"] = "s3"
    for k in ("repo", "endpoint", "bucket", "region"):
        if getattr(args, k):
            cfg[k] = getattr(args, k).strip()
    if args.olvidar_token:
        cfg.pop("token", None)
    if args.permitir_visibilidad_desconocida:
        cfg["permitir_visibilidad_desconocida"] = True
    if args.clave_archivo:
        cfg["key"] = Path(args.clave_archivo).read_text(encoding="utf-8").strip()
    elif args.clave_stdin:
        cfg["key"] = sys.stdin.readline().strip()
    if args.credenciales_s3:
        cfg["access_key"] = getpass.getpass("Access key S3/R2: ").strip()
        cfg["secret_key"] = getpass.getpass("Secret key S3/R2: ").strip()
    nueva = False
    if not cfg.get("key"):
        cfg["key"] = nb.generate_key_b64()
        nueva = True
    try:
        nb.parse_key(cfg["key"])
        path = nb.save_persisted(cfg)
    except nb.ConfigError as exc:
        print(f"[ERROR] {exc}")
        return nb.CONFIG
    if nueva:
        print("[OK] Generada una clave E2EE AES-256 nueva. Guarda una copia segura de ~/.memori/nube.json: "
              "sin esa clave no se puede descifrar la boveda.")
    print(f"[OK] Configuracion ({cfg.get('backend', 'github')}) guardada con permisos privados en {path} "
          f"({nb.describe_permissions(path)}). Los tokens de entorno no se guardan.")
    return nb.OK


def _nube_estado(nb, args) -> int:
    try:
        persisted = nb.load_persisted()
        cfg = nb.effective_config(use_gh=True)
    except nb.ConfigError as exc:
        print(f"[ERROR] {exc}")
        return nb.CONFIG
    print(f"=== NUBE E2EE (backend {cfg.get('backend')}) ===")
    path = nb.config_file()
    print(f"nube.json: {'existe' if path.exists() else 'no creado'} | permisos: {nb.describe_permissions(path)}")
    if cfg.get("backend") == "github":
        print(f"  repo  : {cfg.get('repo') or 'FALTA'}")
        print(f"  token : {'disponible (entorno o gh)' if cfg.get('token') else 'FALTA'}"
              + (" | AVISO: hay un token guardado en nube.json (quitalo con: nube configurar --olvidar-token)"
                 if persisted.get("token") else ""))
    else:
        print(f"  endpoint/bucket: {cfg.get('endpoint') or 'FALTA'} / {cfg.get('bucket') or 'FALTA'}")
        print(f"  credenciales   : {'disponibles' if cfg.get('access_key') and cfg.get('secret_key') else 'FALTAN'}")
        if nb.aviso_r2(cfg.get("endpoint", "")):
            print(f"  AVISO: {nb.aviso_r2(cfg.get('endpoint', ''))}")
    try:
        kind = nb.parse_key(cfg.get("key", ""))[0]
        print(f"  clave E2EE: {'aleatoria de 32 bytes' if kind == 'raw' else 'frase de paso (scrypt; mas lenta, se recomienda la aleatoria)'}")
    except nb.ConfigError as exc:
        print(f"  clave E2EE: {exc}")
    m = motor()
    for p in registro.cargar_proyectos():
        ruta = Path(p["ruta"])
        if not (ruta / "memoria").exists():
            continue
        st = m._read_sync_state(ruta)
        pend = m.cloud_pending_path(ruta).exists()
        err = st.get("ultimo_error") or {}
        q = st.get("cuarentena") or {}
        print(f"  - {p['nombre']:22s} id={p.get('remote_id') or '-':28s} ok={st.get('ultimo_ok') or '-'} "
              f"pendiente={'si' if pend else 'no'} conflictos={len(st.get('conflictos') or [])}"
              + (f" cuarentena={len(q)}" if q else "")
              + (f" | ultimo error: {err.get('accion')}: {str(err.get('mensaje'))[:80]}" if err else ""))
        for rev in sorted(q):
            info = q[rev] if isinstance(q, dict) and isinstance(q[rev], dict) else {}
            print(f"      cuarentena {rev} desde {info.get('fecha') or '?'}: {str(info.get('motivo') or '?')[:100]}")
        if q:
            print(f"      (se reintenta sola a las 24 h; ya: python memori.py nube liberar-cuarentena --carpeta \"{ruta}\")")
    return nb.OK


def cmd_nube(args) -> None:
    import nube as nb
    from nube import modelos

    if args.accion == "configurar":
        sys.exit(_nube_configurar(nb, args))
    if args.accion == "estado":
        sys.exit(_nube_estado(nb, args))
    if args.accion == "proteger":
        ok = all(nb.protect_path(p) for p in (nb.config_file().parent, nb.config_file()) if p.exists())
        print(f"[{'OK' if ok else 'ERROR'}] Permisos de {nb.config_file()}: {nb.describe_permissions(nb.config_file())}")
        sys.exit(0 if ok else 1)
    if args.accion == "manifiesto":
        rep = nb.manifest_report(_carpeta_de(args))
        print(f"Se subirian {len(rep['archivos'])} archivo(s) de datos (nunca mem.py ni scripts):")
        for a in rep["archivos"]:
            print(f"  {a}")
        for p in rep["problemas"]:
            print(f"  [!] {p}")
        for s in rep["secretos"]:
            print(f"  [SECRETO] {s}")
        sys.exit(nb.SECRETOS if rep["secretos"] else 0)
    if args.accion == "vincular":
        carpeta = _carpeta_de(args)
        try:
            rid = registro.asignar_remote_id(carpeta, preferido=args.id, nuevo=args.nuevo_id)
        except registro.RegistroError as exc:
            print(f"[ERROR] {exc}")
            sys.exit(nb.CONFIG)
        print(f"[OK] {carpeta} vinculada al id remoto {rid}")
        return
    if args.accion in ("subir", "sync"):
        if args.silencioso and (os.environ.get("MEM_NO_AUTO_SYNC") == "1" or not nb.is_configured()):
            return
        if args.accion == "subir" and not (args.todos or args.carpeta or args.proyecto):
            print("[ERROR] Indica --carpeta RUTA, --proyecto ID o, para subir todos, --todos.")
            sys.exit(nb.CONFIG)
        if args.accion == "subir" and args.todos:
            peor = 0
            m = motor()
            for p in registro.cargar_proyectos():
                ruta = Path(p["ruta"])
                if (ruta / "memoria").exists():
                    if m.load_config(ruta).get("nube") is False and not args.forzar:
                        print(f"[SKIP] {p['nombre']}: nube desactivada en .mem-config.json")
                        continue
                    res = nb.sync(ruta, "push")
                    print(f"- {p['nombre']}: ", end="")
                    _imprimir_res(res, False)
                    peor = max(peor, res["codigo"])
            sys.exit(peor)
        carpeta = _carpeta_de(args)
        if motor().load_config(carpeta).get("nube") is False and not args.forzar:
            if not args.silencioso:
                print(f"[SKIP] {carpeta.name}: nube desactivada en .mem-config.json")
            return
        if args.dry_run:
            rep = nb.manifest_report(carpeta)
            print(f"[SIMULACION] Se subirian {len(rep['archivos'])} archivo(s) de {carpeta}; secretos: {len(rep['secretos'])}")
            return
        if args.consolidar:
            res = nb.sync_worker(carpeta, consolidar=args.consolidar)
        else:
            direction = "push" if args.accion == "subir" else args.direccion
            res = nb.sync(carpeta, "push" if direction == "auto" else direction, plazo=args.plazo or None)
        _imprimir_res(res, args.silencioso)
        sys.exit(0 if args.silencioso else res["codigo"])
    if args.accion == "bajar":
        carpeta = Path(args.carpeta).resolve() if args.carpeta else Path.cwd().resolve()
        rid = args.id or args.proyecto
        if rid:
            (carpeta / "memoria").mkdir(parents=True, exist_ok=True)
            try:
                registro.asignar_remote_id(carpeta, preferido=rid)
            except registro.RegistroError as exc:
                print(f"[ERROR] {exc}")
                sys.exit(nb.CONFIG)
        res = nb.sync(carpeta, "pull")
        _asegurar_motor(carpeta)
        _imprimir_res(res, False)
        sys.exit(res["codigo"])
    if args.accion == "liberar-cuarentena":
        res = nb.liberar_cuarentena(_carpeta_de(args))
        _imprimir_res(res, False)
        sys.exit(res["codigo"])
    if args.accion == "resolver":
        res = nb.resolve(_carpeta_de(args), args.usar)
        _imprimir_res(res, False)
        sys.exit(res["codigo"])
    if args.accion == "restaurar":
        ref = args.revision or args.snapshot
        if not ref:
            print("[ERROR] Indica --revision ID (mira: nube historial)")
            sys.exit(nb.CONFIG)
        res = nb.restore(_carpeta_de(args), ref, forzar=args.forzar)
        _imprimir_res(res, False)
        sys.exit(res["codigo"])
    cfg = nb.require(nb.effective_config(), need_key=args.accion in ("historial", "bootstrap"))
    backend = nb.backend_from_config(cfg)
    try:
        if args.accion == "historial":
            carpeta = _carpeta_de(args, obligatoria=False)
            rid = args.id or (registro.remote_id_de(carpeta) if carpeta else "")
            if not rid:
                print("[ERROR] Indica --carpeta de un proyecto vinculado o --id")
                sys.exit(nb.CONFIG)
            h = nb.history(backend, rid)
            print(f"Revisiones de {rid} ({len(h['revisiones'])}):")
            for r in h["revisiones"]:
                print(f"  {'*' if r['cabeza'] else ' '} {r['rev']}  padres: {', '.join(r['padres']) or '-'}")
            if h["legado"]:
                print("Copias del formato antiguo (restaurables con --revision legado o el sello): " + ", ".join(h["legado"]))
        elif args.accion == "subir-modelos":
            up = modelos.push_models(backend, modelos.PROFILES[args.perfil])
            print(f"[OK] Subidos {len(up)} archivo(s) de modelos verificados ({args.perfil}).")
        elif args.accion in ("bajar-modelos", "bootstrap"):
            dl = modelos.pull_models(backend, modelos.PROFILES[args.perfil], force=args.forzar)
            print(f"[OK] Modelos ({args.perfil}): {len(dl)} descargado(s) y verificados por hash.")
            if args.accion == "bootstrap":
                if not (args.id or args.proyecto):
                    print("[ERROR] Indica --id (o --proyecto) del proyecto a bajar")
                    sys.exit(nb.CONFIG)
                carpeta = Path(args.carpeta or ".").resolve()
                (carpeta / "memoria").mkdir(parents=True, exist_ok=True)
                registro.asignar_remote_id(carpeta, preferido=args.id or args.proyecto)
                res = nb.sync(carpeta, "pull", backend=backend, cfg=cfg)
                _asegurar_motor(carpeta)
                _imprimir_res(res, False)
                sys.exit(res["codigo"])
    finally:
        backend.close()


def _asegurar_motor(carpeta: Path) -> None:
    """El motor viene siempre de la plantilla maestra (fuente de confianza), nunca de la nube."""
    mem_py = carpeta / "memoria" / "mem.py"
    if not mem_py.exists() and (carpeta / "memoria").exists():
        _copiar(PLANTILLA / "mem.py", mem_py)
    if (carpeta / "memoria").exists():
        motor().build_index(carpeta)


# =====================================================================
# OTROS
# =====================================================================
def cmd_registrar(args) -> None:
    carpeta = Path(args.carpeta).resolve()
    registro.registrar(carpeta, tipo=args.tipo)
    if (carpeta / "memoria").exists():
        registro.asignar_remote_id(carpeta)
    print(f"[OK] Registrado: {carpeta}")


def cmd_listar(_args) -> None:
    for p in registro.cargar_proyectos():
        existe = Path(p["ruta"]).exists()
        print(f"- {p['nombre']:24s} [{p.get('tipo', '?'):7s}] id={p.get('remote_id') or '-':28s} "
              f"{'OK' if existe else 'NO EXISTE'}  {p['ruta']}")


def main() -> None:
    if sys.argv[1:2] in (["mcp"], ["mcp-config"]):  # entrada `memori mcp` instalada con pip
        import mcp_config
        import mcp_server

        sys.exit((mcp_server.main if sys.argv[1] == "mcp" else mcp_config.main)(sys.argv[2:]))
    epilog = (
        "Flujo habitual:\n"
        "  0. Servidor MCP          : python memori.py mcp-config --client cursor --carpeta RUTA\n"
        "  1. Montar en un proyecto : python memori.py montar \"C:\\ruta\\proyecto\" --con-automejora\n"
        "  2. ONNX opcional (red)   : python memori.py instalar-semantico\n"
        "  3. Auditar salud global  : python memori.py doctor --todos\n"
        "  4. Propagar mejoras      : python memori.py propagar --con-skills\n"
        "  5. Medir precision       : python memori.py evaluar --benchmark --anti-overfit\n"
        "  6. Nube E2EE (red)       : python memori.py nube subir --carpeta X | nube subir --todos\n"
    )
    ap = argparse.ArgumentParser(description="memori — memoria y automejora para cualquier proyecto.",
                                 epilog=epilog, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True, metavar="COMANDO")

    p_m = sub.add_parser("montar", help="Monta la memoria estandar en un proyecto (local)")
    p_m.add_argument("carpeta")
    p_m.add_argument("--tipo", choices=["auto", "codigo", "general"], default="auto")
    p_m.add_argument("--nombre", default="")
    p_m.add_argument("--con-automejora", action="store_true")
    p_r = sub.add_parser("registrar", help="Registra un proyecto existente en proyectos.json (local)")
    p_r.add_argument("carpeta")
    p_r.add_argument("--tipo", choices=["auto", "codigo", "general"], default="auto")
    sub.add_parser("listar", help="Lista los proyectos registrados (local)")

    p_p = sub.add_parser("propagar", help="Actualiza motor, hooks gestionados, seccion y .gitignore (local)")
    p_p.add_argument("--proyecto", default="")
    p_p.add_argument("--sin-hooks", action="store_true", help="No tocar los hooks")
    p_p.add_argument("--con-hooks", action="store_true", help=argparse.SUPPRESS)
    p_p.add_argument("--con-skills", action="store_true", help="Sincroniza tambien las skills globales")
    p_p.add_argument("--con-reglas", action="store_true", help="Sincroniza tambien las reglas globales entre entornos")
    p_p.add_argument("--dry-run", action="store_true")
    sub.add_parser("propagar-skills", help="Sincroniza skills maestras (local)").add_argument("--dry-run", action="store_true")
    sub.add_parser("propagar-reglas", help="Sincroniza reglas globales compartidas en Claude, Codex, Antigravity y Hermes (local)").add_argument("--dry-run", action="store_true")

    p_d = sub.add_parser("doctor", help="Audita uno o todos los proyectos (local)")
    p_d.add_argument("carpeta", nargs="?", default="")
    p_d.add_argument("--todos", action="store_true")
    p_d.add_argument("--json", action="store_true")
    p_ev = sub.add_parser("evaluar", help="Mide precision y tokens (local)")
    for f in ("--benchmark", "--anti-overfit", "--federado", "--todos", "--json"):
        p_ev.add_argument(f, action="store_true")
    p_ev.add_argument("--proyecto", default="")

    p_pu = sub.add_parser("pulso", help="Resumen vivo (< 4 KB) de todos los proyectos registrados (local)")
    p_pu.add_argument("--solo-activos", type=int, default=0, help="Solo proyectos tocados en los ultimos N dias")
    p_pu.add_argument("--limite", type=int, default=0, help="Maximo de proyectos a mostrar")
    p_pu.add_argument("--max-bytes", type=int, default=4000, help="Tope de tamano del resumen Markdown")
    p_pu.add_argument("--guardar", default="", help="Guarda el pulso en un archivo Markdown")
    p_pu.add_argument("--json", action="store_true")

    p_at = sub.add_parser("ask-todos", aliases=["buscar-todos"],
                          help="Busca una consulta en paralelo en todos los proyectos registrados (local)")
    p_at.add_argument("consulta", help="Pregunta o tema a buscar")
    p_at.add_argument("--limit", type=int, default=8, help="Maximo de proyectos devueltos")
    p_at.add_argument("--proyecto", default="", help="Filtra proyectos por nombre o id remoto")
    p_at.add_argument("--semantico", action="store_true", help="Activa la capa semantica ONNX (mas lento)")
    p_at.add_argument("--timeout", type=float, default=15.0, help="Segundos maximos por proyecto")
    p_at.add_argument("--json", action="store_true")

    p_sem = sub.add_parser("instalar-semantico", help="Descarga modelos ONNX verificados (red: Hugging Face)")
    p_sem.add_argument("--perfil", choices=["completo", "ligero", "jina-nc"], default="completo")
    p_sem.add_argument("--estado", action="store_true")
    p_sem.add_argument("--verificar", action="store_true", help="Con --estado, comprueba el hash de cada archivo")
    p_sem.add_argument("--forzar", action="store_true")

    p_n = sub.add_parser("nube", help="Copia cifrada E2EE en tu boveda privada (red)")
    p_n.add_argument("accion", choices=["estado", "configurar", "proteger", "vincular", "manifiesto", "subir", "sync",
                                        "bajar", "resolver", "liberar-cuarentena", "historial", "restaurar",
                                        "subir-modelos",
                                        "bajar-modelos", "bootstrap"])
    p_n.add_argument("--carpeta", default="")
    p_n.add_argument("--proyecto", default="", help="Id remoto o nombre de un proyecto registrado")
    p_n.add_argument("--id", default="", help="Id remoto explicito (vincular, bajar, bootstrap, historial)")
    p_n.add_argument("--nuevo-id", action="store_true", help="Con vincular: asigna un id nuevo")
    p_n.add_argument("--todos", action="store_true", help="Con subir: todos los proyectos registrados")
    p_n.add_argument("--dry-run", action="store_true")
    p_n.add_argument("--direccion", choices=["auto", "pull", "push"], default="auto")
    p_n.add_argument("--silencioso", action="store_true", help="Modo hook: solo imprime lo relevante")
    p_n.add_argument("--plazo", type=float, default=0.0, help="Segundos maximos de red antes de tocar archivos")
    p_n.add_argument("--consolidar", type=float, default=0.0, help="Modo trabajador: espera N s sin ediciones")
    p_n.add_argument("--usar", choices=["local", "remoto"], default="local", help="Con resolver")
    p_n.add_argument("--revision", default="")
    p_n.add_argument("--snapshot", default="", help=argparse.SUPPRESS)
    p_n.add_argument("--perfil", choices=["completo", "ligero", "jina-nc"], default="completo")
    p_n.add_argument("--forzar", action="store_true",
                     help="Con restaurar o bajar-modelos: sobrescribe; con subir --todos: incluye proyectos con 'nube': false")
    p_n.add_argument("--backend", choices=["github", "s3"], default="")
    p_n.add_argument("--repo", default="")
    p_n.add_argument("--endpoint", default="")
    p_n.add_argument("--bucket", default="")
    p_n.add_argument("--region", default="")
    p_n.add_argument("--clave-archivo", default="", help="Importa la clave E2EE desde un archivo")
    p_n.add_argument("--clave-stdin", action="store_true", help="Lee la clave E2EE de la entrada estandar")
    p_n.add_argument("--credenciales-s3", action="store_true", help="Pide las credenciales S3 sin eco")
    p_n.add_argument("--olvidar-token", action="store_true", help="Quita un token guardado en nube.json")
    p_n.add_argument("--permitir-visibilidad-desconocida", action="store_true")
    for viejo in ("--token", "--key", "--access-key", "--secret-key"):
        p_n.add_argument(viejo, default="", help=argparse.SUPPRESS)

    args = ap.parse_args()
    {
        "montar": cmd_montar, "registrar": cmd_registrar, "listar": cmd_listar, "propagar": cmd_propagar,
        "propagar-skills": cmd_propagar_skills, "propagar-reglas": cmd_propagar_reglas,
        "doctor": cmd_doctor, "evaluar": cmd_evaluar,
        "pulso": cmd_pulso, "ask-todos": cmd_ask_todos, "buscar-todos": cmd_ask_todos,
        "instalar-semantico": cmd_instalar_semantico, "nube": cmd_nube,
    }[args.cmd](args)


if __name__ == "__main__":
    main()
