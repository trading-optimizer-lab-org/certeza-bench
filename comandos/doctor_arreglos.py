"""`certeza doctor --arreglar`: lista cerrada de arreglos mecanicos y reversibles.

- Solo escribe los archivos de `GESTIONADOS`. Nunca toca `PROTEGIDOS` ni las notas que ya existen: si tienen
  algun problema se informa con el comando que lo arregla.
- Antes de escribir guarda una copia en `memoria/.mem/backups/doctor-<fecha>/` con su `manifiesto.json`;
  `--restaurar <copia>` deja los mismos bytes. Si un arreglo falla a medias, se restaura la copia sola.
- `--simular` solo lee. Una segunda pasada no encuentra nada que arreglar y no crea otra copia.

No define `registrar` ni `ejecutar`: lo usa `comandos/doctor.py` y no es un subcomando propio.
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from comandos import i18n, raiz

BACKUPS = "memoria/.mem/backups"
MANIFIESTO = "manifiesto.json"
INDICE = "memoria/.mem/index.sqlite"
INDICE_ARCHIVOS = (INDICE, INDICE + "-wal", INDICE + "-shm")
MEMORY_MD = "memoria/notas/MEMORY.md"
# Unicos archivos que `--arreglar` puede escribir y `--restaurar` devolver (relativos al proyecto).
GESTIONADOS = frozenset({
    "memoria/mem.py", "memoria/_mem_motor.py", "memoria/.gitignore", "memoria/.gitattributes",
    ".claude/settings.json", ".agents/hooks.json", MEMORY_MD, *INDICE_ARCHIVOS,
})
# Nunca se modifican de forma automatica.
PROTEGIDOS = frozenset({"memoria/decisiones.jsonl", "memoria/lecciones.md", "memoria/estado.md"})
FALTAN_MONTAR = ("memoria/estado.md", "memoria/lecciones.md", "memoria/decisiones.jsonl", "AGENTS.md")

MENSAJES = {
    "es": {
        "doctor.ayuda.arreglar": "Aplica solo arreglos seguros de una lista cerrada, con copia restaurable",
        "doctor.ayuda.simular": "Muestra que arreglaria --arreglar sin escribir nada",
        "doctor.ayuda.restaurar": "Restaura una copia de doctor --arreglar (ruta o nombre doctor-...)",
        "doctor.comando": "arreglo: {comando}",
        "doctor.problema.motor": "memoria/mem.py ausente o desactualizado respecto a la plantilla",
        "doctor.accion.motor": "se copia el motor de la plantilla (mem.py y _mem_motor.py)",
        "doctor.problema.gitignore": "memoria/.gitignore sin lineas gestionadas: {lineas}",
        "doctor.problema.gitattributes": "memoria/.gitattributes sin lineas gestionadas: {lineas}",
        "doctor.accion.lineas": "se anaden las lineas que faltan, sin tocar las demas",
        "doctor.problema.hooks_claude": "Hooks Claude ausentes, duplicados o antiguos",
        "doctor.accion.hooks_claude": "se sustituyen solo los hooks de certeza y se conservan los ajenos",
        "doctor.problema.hooks_antigravity": "Hook Antigravity ausente o antiguo",
        "doctor.accion.hooks_antigravity": "se actualiza solo la clave de certeza",
        "doctor.problema.memory_md": "Falta memoria/notas/MEMORY.md",
        "doctor.accion.memory_md": "se crea con solo su titulo",
        "doctor.problema.indice": "Indice de busqueda danado (memoria/.mem/index.sqlite)",
        "doctor.accion.indice": "se reconstruye desde las notas, que no se tocan",
        "doctor.manual.codificacion": "{ruta} no se puede leer como UTF-8 y no se toca: {error}",
        "doctor.manual.json": "{ruta} no es JSON valido y no se toca",
        "doctor.manual.tope": "{ruta} pasa el tope: {kb:.1f} KB > {max} KB (no se recorta solo)",
        "doctor.manual.enlace": "{ruta} (o una carpeta de su camino) es un enlace que sale del proyecto; no se toca",
        "doctor.manual.lectura": "{ruta} no se puede leer y no se toca: {error}",
        "doctor.cmd.enlace": "revisa el enlace de {ruta} y repite: {comando}",
        "doctor.arreglar.falta_carpeta": "[ERROR] Indica la carpeta del proyecto o --todos para arreglar todos los registrados.",
        "doctor.restaurar.cambiado": "{rutas} cambiaron despues del arreglo; no se restaura para no perder esos cambios",
        "doctor.cmd.codificacion": "guarda {ruta} en UTF-8 y repite: {comando}",
        "doctor.cmd.json": "corrige el JSON de {ruta} y repite: {comando}",
        "doctor.cmd.tope": "recorta {ruta} a mano y comprueba con: {comando}",
        "doctor.arreglar.nada": "[OK] {nombre}: nada que arreglar.",
        "doctor.arreglar.simular": "[SIMULACION] {nombre}: {n} arreglo(s) pendiente(s); no se escribe nada.",
        "doctor.arreglar.hecho": "[ARREGLADO] {nombre}: {n} arreglo(s). Copia: {copia}",
        "doctor.arreglar.deshacer": "  Para deshacerlo: {comando}",
        "doctor.arreglar.resto": "  Para revisar el resto: {comando}",
        "doctor.arreglar.error": "[ERROR] {nombre}: {error}.",
        "doctor.arreglar.revertido": "  Se ha restaurado la copia: no queda nada a medias.",
        "doctor.arreglar.no_existe": "[ERROR] {nombre}: la carpeta no existe ({ruta}).",
        "doctor.arreglar.sin_proyectos": "No hay proyectos registrados en proyectos.json.",
        "doctor.restaurar.hecho": "[RESTAURADO] {n} archivo(s) desde {copia}",
        "doctor.restaurar.error": "[ERROR] No se pudo restaurar {copia}: {error}",
    },
    "en": {
        "doctor.ayuda.arreglar": "Apply only safe fixes from a closed list, with a restorable backup",
        "doctor.ayuda.simular": "Show what --fix would do without writing anything",
        "doctor.ayuda.restaurar": "Restore a doctor --fix backup (path or doctor-... name)",
        "doctor.comando": "fix: {comando}",
        "doctor.problema.motor": "memoria/mem.py missing or outdated against the template",
        "doctor.accion.motor": "the engine is copied from the template (mem.py and _mem_motor.py)",
        "doctor.problema.gitignore": "memoria/.gitignore lacks managed lines: {lineas}",
        "doctor.problema.gitattributes": "memoria/.gitattributes lacks managed lines: {lineas}",
        "doctor.accion.lineas": "the missing lines are added, the rest is kept",
        "doctor.problema.hooks_claude": "Claude hooks missing, duplicated or outdated",
        "doctor.accion.hooks_claude": "only certeza hooks are replaced; other hooks are kept",
        "doctor.problema.hooks_antigravity": "Antigravity hook missing or outdated",
        "doctor.accion.hooks_antigravity": "only the certeza key is updated",
        "doctor.problema.memory_md": "memoria/notas/MEMORY.md is missing",
        "doctor.accion.memory_md": "it is created with just its title",
        "doctor.problema.indice": "Search index damaged (memoria/.mem/index.sqlite)",
        "doctor.accion.indice": "it is rebuilt from the notes, which are not touched",
        "doctor.manual.codificacion": "{ruta} cannot be read as UTF-8 and is not touched: {error}",
        "doctor.manual.json": "{ruta} is not valid JSON and is not touched",
        "doctor.manual.tope": "{ruta} is over its limit: {kb:.1f} KB > {max} KB (not trimmed automatically)",
        "doctor.manual.enlace": "{ruta} (or a folder on its path) is a link that leaves the project; left untouched",
        "doctor.manual.lectura": "{ruta} cannot be read and is left untouched: {error}",
        "doctor.cmd.enlace": "check the link at {ruta} and run again: {comando}",
        "doctor.arreglar.falta_carpeta": "[ERROR] Pass the project folder, or --todos to fix every registered project.",
        "doctor.restaurar.cambiado": "{rutas} changed after the fix; not restored so those changes are not lost",
        "doctor.cmd.codificacion": "save {ruta} as UTF-8 and run again: {comando}",
        "doctor.cmd.json": "fix the JSON in {ruta} and run again: {comando}",
        "doctor.cmd.tope": "trim {ruta} by hand and check with: {comando}",
        "doctor.arreglar.nada": "[OK] {nombre}: nothing to fix.",
        "doctor.arreglar.simular": "[DRY RUN] {nombre}: {n} pending fix(es); nothing is written.",
        "doctor.arreglar.hecho": "[FIXED] {nombre}: {n} fix(es). Backup: {copia}",
        "doctor.arreglar.deshacer": "  To undo it: {comando}",
        "doctor.arreglar.resto": "  To check the rest: {comando}",
        "doctor.arreglar.error": "[ERROR] {nombre}: {error}.",
        "doctor.arreglar.revertido": "  The backup was restored: nothing is left half done.",
        "doctor.arreglar.no_existe": "[ERROR] {nombre}: the folder does not exist ({ruta}).",
        "doctor.arreglar.sin_proyectos": "No projects registered in proyectos.json.",
        "doctor.restaurar.hecho": "[RESTORED] {n} file(s) from {copia}",
        "doctor.restaurar.error": "[ERROR] Could not restore {copia}: {error}",
    },
}
for _lang, _textos in MENSAJES.items():
    for _clave, _texto in _textos.items():
        i18n.MENSAJES.setdefault(_lang, {}).setdefault(_clave, _texto)
t = i18n.t


class ArregloError(Exception):
    pass


# ---------------------------------------------------------------------
# Comandos exactos que se sugieren
# ---------------------------------------------------------------------
def cmd_arreglar(carpeta: Path) -> str:
    return f'certeza doctor "{carpeta}" --arreglar'


def cmd_doctor(carpeta: Path) -> str:
    return f'certeza doctor "{carpeta}"'


def cmd_montar(carpeta: Path) -> str:
    return f'certeza montar "{carpeta}"'


def cmd_lint(carpeta: Path) -> str:
    return f'python "{carpeta / "memoria" / "mem.py"}" lint'


def cmd_restaurar(carpeta: Path, copia: Path) -> str:
    return f'certeza doctor "{carpeta}" --restaurar "{copia}"'


def cmd_tope(carpeta: Path, rel: str) -> str:
    return t("doctor.cmd.tope", ruta=rel, comando=cmd_lint(carpeta))


# ---------------------------------------------------------------------
# Deteccion (solo lee)
# ---------------------------------------------------------------------
def _sha(datos: bytes) -> str:
    return hashlib.sha256(datos).hexdigest()


def motor_al_dia(mem: Path) -> bool:
    """Misma regla que doctor: lanzador + motor iguales a la plantilla, o copia directa (modo legado)."""
    c = raiz()
    local = c.sha256_file(mem / "mem.py")
    motor = c.sha256_file(mem / "_mem_motor.py")
    plantilla = c.sha256_file(c.PLANTILLA / "mem.py")
    lanzador = c.sha256_file(c.PLANTILLA / "mem_lanzador.py")
    if not local:
        return False
    return bool(lanzador and local == lanzador and motor == plantilla) or (local == plantilla and not motor)


def indice_danado(carpeta: Path) -> bool:
    """True si index.sqlite existe y SQLite dice que no es una base de datos o que esta danada. Se abre como
    inmutable: `mode=ro` crearia -wal y -shm, e `immutable=1` no escribe nada. Con un -wal con datos (indice en
    uso) no se comprueba; un indice ocupado o que no se puede abrir no cuenta como danado."""
    p = carpeta / INDICE
    wal = carpeta / (INDICE + "-wal")
    if not p.is_file() or (wal.is_file() and wal.stat().st_size > 0):
        return False
    try:
        con = sqlite3.connect(f"{p.resolve().as_uri()}?mode=ro&immutable=1", uri=True, timeout=2)
    except sqlite3.Error:
        return False
    try:
        fila = con.execute("PRAGMA quick_check").fetchone()
        return not fila or str(fila[0]).lower() != "ok"
    except sqlite3.OperationalError:
        return False
    except sqlite3.DatabaseError:
        return True
    finally:
        con.close()


def fuera_del_proyecto(carpeta: Path, rel: str) -> bool:
    """La ruta, o una carpeta de su camino, es un enlace o una union que sale del proyecto: escribir ahi tocaria
    archivos ajenos (p. ej. un .claude enlazado a la configuracion global)."""
    try:
        return not (carpeta / rel).resolve().is_relative_to(carpeta.resolve())
    except OSError:
        return True


def _lineas_que_faltan(path: Path, requeridas: list[str]) -> list[str]:
    m = raiz().motor()
    texto = m.read_text_strict(path)[0] if path.exists() else ""
    actual = texto.splitlines()
    return [linea for linea in requeridas if linea not in actual]


def _apunte(id_: str, problema: str, archivos: tuple[str, ...], accion: str = "") -> dict:
    return {"id": id_, "problema": problema, "accion": t(accion or f"doctor.accion.{id_}"), "archivos": list(archivos)}


def planificar(carpeta: Path) -> dict:
    """Plan de arreglos de un proyecto. Solo lee: no crea ni escribe nada."""
    c = raiz()
    carpeta = carpeta.resolve()
    plan = {"nombre": carpeta.name, "ruta": str(carpeta), "existe": carpeta.is_dir(), "arreglos": [], "manuales": []}
    manual = plan["manuales"]
    if not plan["existe"]:
        return plan
    mem = carpeta / "memoria"
    if not mem.is_dir():
        manual.append({"id": "montar", "aviso": "No tiene carpeta memoria/", "comando": cmd_montar(carpeta)})
        return plan
    arreglos = plan["arreglos"]
    for rel in FALTAN_MONTAR:
        if not (carpeta / rel).exists():
            manual.append({"id": "montar", "aviso": f"Falta {rel}", "comando": cmd_montar(carpeta)})
    for patron, maximo in c.motor().LIMITES.items():
        for f in sorted(carpeta.glob(patron)):
            n = f.stat().st_size
            if n > maximo:
                rel = f.relative_to(carpeta).as_posix()
                aviso = t("doctor.manual.tope", ruta=rel, kb=n / 1024, max=maximo // 1024)
                manual.append({"id": "tope", "aviso": aviso,
                               "comando": cmd_tope(carpeta, rel)})

    if not motor_al_dia(mem):
        arreglos.append(_apunte("motor", t("doctor.problema.motor"), ("memoria/mem.py", "memoria/_mem_motor.py")))
    m = c.motor()
    for id_, nombre, requeridas in (("gitignore", ".gitignore", c.GITIGNORE_REQUERIDO),
                                    ("gitattributes", ".gitattributes", c.GITATTRIBUTES_REQUERIDO)):
        rel = f"memoria/{nombre}"
        try:
            faltan = _lineas_que_faltan(carpeta / rel, requeridas)
        except m.CodificacionError as exc:
            manual.append({"id": "codificacion", "aviso": t("doctor.manual.codificacion", ruta=rel, error=exc),
                           "comando": t("doctor.cmd.codificacion", ruta=rel, comando=cmd_arreglar(carpeta))})
            continue
        except OSError as exc:  # p. ej. una carpeta con ese nombre
            manual.append({"id": "lectura", "aviso": t("doctor.manual.lectura", ruta=rel, error=exc),
                           "comando": cmd_doctor(carpeta)})
            continue
        if faltan:
            arreglos.append(_apunte(id_, t(f"doctor.problema.{id_}", lineas=", ".join(faltan)), (rel,),
                                    "doctor.accion.lineas"))
    for id_, rel, fusionar in (("hooks_claude", ".claude/settings.json", c.fusionar_hooks_claude),
                               ("hooks_antigravity", ".agents/hooks.json", c.fusionar_hooks_antigravity)):
        cambios = fusionar(carpeta, dry_run=True)
        if cambios and cambios[0].startswith("ERROR"):
            manual.append({"id": "json", "aviso": t("doctor.manual.json", ruta=rel),
                           "comando": t("doctor.cmd.json", ruta=rel, comando=cmd_arreglar(carpeta))})
        elif cambios:
            arreglos.append(_apunte(id_, t(f"doctor.problema.{id_}"), (rel,)))
    if not (carpeta / MEMORY_MD).exists():
        arreglos.append(_apunte("memory_md", t("doctor.problema.memory_md"), (MEMORY_MD,)))
    if indice_danado(carpeta):
        arreglos.append(_apunte("indice", t("doctor.problema.indice"), INDICE_ARCHIVOS))
    for a in list(arreglos):
        fuera = [r for r in a["archivos"] if fuera_del_proyecto(carpeta, r)]
        if fuera:
            arreglos.remove(a)
            manual.append({"id": "enlace", "aviso": t("doctor.manual.enlace", ruta=fuera[0]),
                           "comando": t("doctor.cmd.enlace", ruta=fuera[0], comando=cmd_arreglar(carpeta))})
    return plan


# ---------------------------------------------------------------------
# Aplicacion
# ---------------------------------------------------------------------
def _arreglar_motor(carpeta: Path) -> None:
    raiz()._desplegar_motor(carpeta / "memoria", dry_run=False)


def _arreglar_lineas(carpeta: Path, nombre: str, requeridas: list[str]) -> None:
    res = raiz().asegurar_lineas(carpeta / "memoria" / nombre, requeridas, False)
    if res and res[0].startswith("ERROR"):
        raise ArregloError(res[0])


def _arreglar_hooks(fusionar, carpeta: Path) -> None:
    res = fusionar(carpeta, dry_run=False)
    if res and res[0].startswith("ERROR"):
        raise ArregloError(res[0])


def _arreglar_memory_md(carpeta: Path) -> None:
    p = carpeta / MEMORY_MD
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "xb") as fh:  # "x": si alguien la crea a la vez, falla en vez de pisarla
        fh.write(f"# {carpeta.name} · índice de notas\n\n".encode("utf-8"))


def _arreglar_indice(carpeta: Path) -> None:
    for rel in INDICE_ARCHIVOS:
        (carpeta / rel).unlink(missing_ok=True)
    env = {**os.environ, "MEM_NO_SEMANTIC": "1", "MEM_NO_AUTO_SYNC": "1", "MEM_NO_WORKER": "1"}
    r = subprocess.run(raiz().orden_motor(carpeta / "memoria" / "mem.py", "index"), cwd=carpeta, env=env,
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)
    if r.returncode != 0:
        raise ArregloError(f"mem.py index fallo (codigo {r.returncode}): {(r.stderr or r.stdout).strip()[-300:]}")


def _aplicar_uno(id_: str, carpeta: Path) -> None:
    c = raiz()
    if id_ == "motor":
        _arreglar_motor(carpeta)
    elif id_ == "gitignore":
        _arreglar_lineas(carpeta, ".gitignore", c.GITIGNORE_REQUERIDO)
    elif id_ == "gitattributes":
        _arreglar_lineas(carpeta, ".gitattributes", c.GITATTRIBUTES_REQUERIDO)
    elif id_ == "hooks_claude":
        _arreglar_hooks(c.fusionar_hooks_claude, carpeta)
    elif id_ == "hooks_antigravity":
        _arreglar_hooks(c.fusionar_hooks_antigravity, carpeta)
    elif id_ == "memory_md":
        _arreglar_memory_md(carpeta)
    elif id_ == "indice":
        _arreglar_indice(carpeta)
    else:
        raise ArregloError(f"arreglo desconocido: {id_}")


# Lista cerrada, en el orden en que se aplican (el motor va antes que el indice, que lo usa).
ARREGLOS = ("motor", "gitignore", "gitattributes", "hooks_claude", "hooks_antigravity", "memory_md", "indice")


def _carpetas_nuevas(carpeta: Path, rels: list[str]) -> list[str]:
    nuevas = set()
    for rel in rels:
        for padre in Path(rel).parents:
            if str(padre) != "." and not (carpeta / padre).exists():
                nuevas.add(padre.as_posix())
    return sorted(nuevas, key=lambda r: (r.count("/"), r))


def crear_copia(carpeta: Path, rels: list[str], ids: list[str]) -> Path:
    """Copia los archivos que se van a tocar y escribe el manifiesto al final (sin manifiesto no se restaura)."""
    base = carpeta / BACKUPS
    sello = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    for n in range(100):
        copia = base / (f"doctor-{sello}" + (f"-{n}" if n else ""))
        try:
            copia.mkdir(parents=True)
            break
        except FileExistsError:
            continue
    else:
        raise ArregloError("no se pudo crear la carpeta de la copia")
    entradas = []
    for rel in rels:
        src = carpeta / rel
        entrada = {"ruta": rel, "existia": src.is_file()}
        if entrada["existia"]:
            datos = src.read_bytes()
            dst = copia / "archivos" / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(datos)
            if _sha(dst.read_bytes()) != _sha(datos):
                raise ArregloError(f"la copia de {rel} no coincide con el original")
            entrada.update(sha256=_sha(datos), bytes=len(datos))
        entradas.append(entrada)
    manifiesto = {"formato": 1, "creada": datetime.now().isoformat(timespec="seconds"), "arreglos": ids,
                  "archivos": entradas, "carpetas_nuevas": _carpetas_nuevas(carpeta, rels)}
    raiz().motor().write_atomic(copia / MANIFIESTO, json.dumps(manifiesto, ensure_ascii=False, indent=2) + "\n")
    return copia


def _raiz_de_copia(copia: Path) -> Path:
    copia = copia.resolve()
    if len(copia.parents) < 4 or [copia.parents[i].name for i in range(3)] != ["backups", ".mem", "memoria"]:
        raise ArregloError(f"{copia} no esta dentro de memoria/.mem/backups/")
    return copia.parents[3]


def restaurar(copia: Path) -> dict:
    """Devuelve los archivos de la copia a sus bytes originales y borra los que no existian. Comprueba toda la
    copia antes de tocar nada y solo acepta rutas de la lista cerrada `GESTIONADOS`."""
    carpeta = _raiz_de_copia(copia)
    try:
        manifiesto = json.loads((copia / MANIFIESTO).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ArregloError(f"manifiesto ilegible: {exc}") from exc
    entradas = manifiesto.get("archivos")
    if not isinstance(entradas, list):
        raise ArregloError("manifiesto sin lista de archivos")
    datos: dict[str, bytes | None] = {}
    for e in entradas:
        rel = e.get("ruta") if isinstance(e, dict) else None
        if rel not in GESTIONADOS or rel in PROTEGIDOS:
            raise ArregloError(f"ruta fuera de la lista cerrada: {rel!r}")
        if fuera_del_proyecto(carpeta, rel):
            raise ArregloError(t("doctor.manual.enlace", ruta=rel))
        if e.get("existia"):
            try:
                contenido = (copia / "archivos" / rel).read_bytes()
            except OSError as exc:
                raise ArregloError(f"falta la copia de {rel}") from exc
            if _sha(contenido) != e.get("sha256"):
                raise ArregloError(f"la copia de {rel} esta alterada (sha256 distinto)")
            datos[rel] = contenido
        else:
            datos[rel] = None
    despues = manifiesto.get("despues")  # sha de cada archivo al acabar el arreglo (None: no existia)
    if isinstance(despues, dict):
        cambiados = []
        for rel, contenido in datos.items():
            if rel in INDICE_ARCHIVOS:  # el indice cambia con cada consulta y se puede reconstruir
                continue
            p = carpeta / rel
            actual = _sha(p.read_bytes()) if p.is_file() else None
            if actual not in (despues.get(rel), None if contenido is None else _sha(contenido)):
                cambiados.append(rel)
        if cambiados:
            raise ArregloError(t("doctor.restaurar.cambiado", rutas=", ".join(cambiados)))
    nuevas = [r for r in manifiesto.get("carpetas_nuevas") or [] if isinstance(r, str)]
    if any(Path(r).is_absolute() or ".." in Path(r).parts for r in nuevas):
        raise ArregloError("carpeta nueva fuera del proyecto en el manifiesto")
    m = raiz().motor()
    restaurados, borrados = [], []
    for rel, contenido in datos.items():
        destino = carpeta / rel
        if contenido is None:
            if destino.exists():
                destino.unlink()
                borrados.append(rel)
        elif not destino.is_file() or destino.read_bytes() != contenido:
            m.write_atomic(destino, contenido)
            restaurados.append(rel)
    for rel in sorted(nuevas, key=lambda r: -r.count("/")):
        try:
            (carpeta / rel).rmdir()  # solo si quedo vacia
        except OSError:
            pass
    return {"ruta": str(carpeta), "copia": str(copia), "restaurados": restaurados, "borrados": borrados}


def arreglar_proyecto(carpeta: Path, simular: bool = False) -> dict:
    """Planifica y, si no es simulacion, copia y aplica. Si un arreglo falla, restaura la copia entera."""
    plan = planificar(carpeta)
    plan.update(modo="simular" if simular else "arreglar", copia=None, restaurar=None, error=None)
    if simular or not plan["arreglos"]:
        return plan
    carpeta = Path(plan["ruta"])
    rels = sorted({r for a in plan["arreglos"] for r in a["archivos"]})
    ids = [a["id"] for a in plan["arreglos"]]
    if any(r not in GESTIONADOS or r in PROTEGIDOS for r in rels):
        plan.update(error=f"ruta fuera de la lista cerrada: {rels}")
        return plan
    try:
        copia = crear_copia(carpeta, rels, ids)
    except (OSError, ArregloError) as exc:  # aun no se ha tocado nada
        plan.update(error=f"no se pudo crear la copia: {exc}")
        return plan
    plan.update(copia=str(copia), restaurar=cmd_restaurar(carpeta, copia))
    try:
        for id_ in ARREGLOS:
            if id_ in ids:
                _aplicar_uno(id_, carpeta)
    except BaseException as exc:  # cualquier fallo, tambien Ctrl+C: se vuelve al estado de antes
        error = f"{type(exc).__name__}: {exc}"
        try:
            restaurar(copia)
            plan.update(error=error, restaurar=None)
        except Exception as exc2:  # la copia sigue en disco: se deja el comando para restaurarla a mano
            plan.update(error=f"{error}; la restauracion automatica fallo ({exc2})")
        if not isinstance(exc, Exception):
            raise
        return plan
    try:  # huella de lo que dejo el arreglo: --restaurar no pisa lo que se escriba despues
        ruta_man = copia / MANIFIESTO
        man = json.loads(ruta_man.read_text(encoding="utf-8"))
        man["despues"] = {r: (_sha((carpeta / r).read_bytes()) if (carpeta / r).is_file() else None) for r in rels}
        raiz().motor().write_atomic(ruta_man, json.dumps(man, ensure_ascii=False, indent=2) + "\n")
    except (OSError, ValueError):
        pass  # sin huella, --restaurar se comporta como antes
    return plan


# ---------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------
def _imprimir_plan(plan: dict) -> None:
    nombre, carpeta = plan["nombre"], Path(plan["ruta"])
    if not plan["existe"]:
        print(t("doctor.arreglar.no_existe", nombre=nombre, ruta=plan["ruta"]))
        return
    n = len(plan["arreglos"])
    if plan["error"]:
        print(t("doctor.arreglar.error", nombre=nombre, error=plan["error"]))
        if not plan["restaurar"]:
            print(t("doctor.arreglar.revertido"))
    elif not n:
        print(t("doctor.arreglar.nada", nombre=nombre))
    elif plan["modo"] == "simular":
        print(t("doctor.arreglar.simular", nombre=nombre, n=n))
    else:
        print(t("doctor.arreglar.hecho", nombre=nombre, n=n, copia=plan["copia"]))
    for a in plan["arreglos"]:
        print(f"  - {a['problema']} -> {a['accion']}")
    if plan["restaurar"]:
        print(t("doctor.arreglar.deshacer", comando=plan["restaurar"]))
    for m in plan["manuales"]:
        print(f"  [!] {m['aviso']}")
        print(f"      {t('doctor.comando', comando=m['comando'])}")
    if plan["modo"] == "arreglar" and not plan["error"]:
        print(t("doctor.arreglar.resto", comando=cmd_doctor(carpeta)))


def ejecutar_arreglar(args) -> None:
    c = raiz()
    simular = bool(getattr(args, "simular", False))
    if not simular and not args.carpeta and not args.todos:
        print(t("doctor.arreglar.falta_carpeta"))
        sys.exit(2)
    if args.carpeta and not args.todos:
        carpetas = [Path(args.carpeta)]
    else:
        proys = c.registro.cargar_proyectos()
        if not proys:
            print(t("doctor.arreglar.sin_proyectos"))
            sys.exit(2)
        carpetas = [Path(p["ruta"]) for p in proys]
    planes = [arreglar_proyecto(cp, simular=simular) for cp in carpetas]
    if args.json:
        salida = planes[0] if args.carpeta and not args.todos else planes
        print(json.dumps(salida, ensure_ascii=False, indent=2))
    else:
        for plan in planes:
            _imprimir_plan(plan)
    sys.exit(2 if any(p["error"] or not p["existe"] for p in planes) else 0)


def ejecutar_restaurar(args) -> None:
    valor = Path(args.restaurar)
    copia = valor
    if not (valor / MANIFIESTO).is_file():
        copia = Path(args.carpeta or ".") / BACKUPS / args.restaurar
    try:
        res = restaurar(copia)
    except (ArregloError, OSError) as exc:
        if args.json:
            print(json.dumps({"copia": str(copia), "error": str(exc)}, ensure_ascii=False, indent=2))
        else:
            print(t("doctor.restaurar.error", copia=copia, error=exc))
        sys.exit(2)
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        print(t("doctor.restaurar.hecho", n=len(res["restaurados"]) + len(res["borrados"]), copia=res["copia"]))
        for rel in res["restaurados"]:
            print(f"  = {rel}")
        for rel in res["borrados"]:
            print(f"  - {rel}")
    sys.exit(0)
