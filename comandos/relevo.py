"""`certeza relevo`: bloque de 1,5 KB como maximo para que otro agente o sesion retome el trabajo.

Sale del estado, las lecciones y las decisiones vigentes mas recientes. Cada linea de dato cita su
fuente. Si no cabe todo, entran primero las lineas de mas prioridad (estado, luego lecciones, luego
decisiones) y se avisa del recorte.
"""
from __future__ import annotations

import datetime
import json
import sys
from pathlib import Path

from visor.generar import leer_memoria

TOPE = 1536
LINEA_MAX = 240
DECISIONES_MAX = 5
AVISO = "(recortado para caber en 1,5 KB)"
GRUPOS = ((0, "ESTADO"), (1, "LECCIONES"), (2, "DECISIONES VIGENTES"))


def registrar(sub) -> None:
    p = sub.add_parser("relevo", help="Bloque de relevo de 1,5 KB como maximo (estado, lecciones y decisiones)")
    p.add_argument("--carpeta", default=".")
    p.add_argument("--salida", default="", help="Escribe el relevo en este archivo")
    p.add_argument("--json", action="store_true")


def ejecutar(args) -> None:
    carpeta = Path(args.carpeta).resolve()
    if not (carpeta / "memoria").is_dir():
        print(f"No hay memoria/ en {carpeta}", file=sys.stderr)
        sys.exit(2)
    res = construir(carpeta)
    if args.salida:
        salida = Path(args.salida).resolve()
        salida.parent.mkdir(parents=True, exist_ok=True)
        salida.write_text(res["texto"], encoding="utf-8", newline="\n")
        res["salida"] = str(salida)
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    elif args.salida:
        print(f"Relevo escrito en {res['salida']} ({res['bytes']} bytes)")
    else:
        print(res["texto"], end="")


def _recortar(texto: str, maximo: int) -> str:
    raw = texto.encode("utf-8")
    if len(raw) <= maximo:
        return texto
    return raw[: maximo - 3].decode("utf-8", "ignore").rstrip() + "..."


def _linea(texto: str, fuente: str) -> str:
    return f"- {_recortar(' '.join(texto.split()), LINEA_MAX)} [{fuente}]"


def _sin_vineta(linea: str) -> str:
    return linea[2:] if linea.startswith("- ") else linea


def _candidatos(datos: dict) -> list[tuple[int, int, str]]:
    """(grupo, orden dentro del grupo, linea) por turnos: la primera linea de cada grupo, luego la segunda...
    Asi un estado largo no deja fuera a las lecciones ni a las decisiones. Lo primero es lo ultimo en caer."""
    estado, seccion = [], ""
    for bruta in datos["estado"].splitlines():
        s = bruta.strip()
        if s.startswith("#"):
            seccion = s.lstrip("#").strip()
        elif s:
            texto = _sin_vineta(s)
            estado.append(_linea(f"{seccion}: {texto}" if seccion else texto, "estado.md"))
    lecciones = [_linea(_sin_vineta(s.strip()), "lecciones.md") for s in reversed(datos["lecciones"].splitlines())
                 if s.strip() and not s.strip().startswith("#")]
    vigentes = [d for d in datos["decisiones"] if d.get("status") == "active"]
    recientes = sorted(reversed(vigentes), key=lambda d: d.get("date", ""), reverse=True)[:DECISIONES_MAX]
    decisiones = []
    for d in recientes:
        cabecera = f"{d.get('date', '')} {d.get('title', '')}".strip()
        texto = f"{cabecera}: {d['decision']}" if d.get("decision") else cabecera
        decisiones.append(_linea(texto, d["id"]))
    todas = ([(0, n, linea) for n, linea in enumerate(estado)]
             + [(1, n, linea) for n, linea in enumerate(lecciones)]
             + [(2, n, linea) for n, linea in enumerate(decisiones)])
    return sorted(todas, key=lambda t: (t[1], t[0]))


def _componer(proyecto: str, hoy: str, elegidos: list[tuple[int, int, str]]) -> str:
    grupos: dict[int, list[str]] = {}
    for grupo, _, linea in sorted(elegidos, key=lambda t: (t[0], t[1])):
        grupos.setdefault(grupo, []).append(linea)
    partes = [f"RELEVO certeza - {proyecto} - {hoy}"]
    for grupo, titulo in GRUPOS:
        if grupos.get(grupo):
            partes.append(titulo)
            partes.extend(grupos[grupo])
    return "\n".join(partes) + "\n"


def _seleccionar(candidatos: list[tuple[int, int, str]], proyecto: str, hoy: str, tope: int) -> list[tuple[int, int, str]]:
    """Entra cada candidato en orden de prioridad si el bloque sigue cabiendo; el que no cabe se salta."""
    elegidos: list[tuple[int, int, str]] = []
    for cand in candidatos:
        prueba = [*elegidos, cand]
        if len(_componer(proyecto, hoy, prueba).encode("utf-8")) <= tope:
            elegidos = prueba
    return elegidos


def construir(carpeta: Path) -> dict:
    datos = leer_memoria(carpeta)
    proyecto, hoy = datos["proyecto"], datetime.date.today().isoformat()
    candidatos = _candidatos(datos)
    if not candidatos:
        texto = _componer(proyecto, hoy, []) + "Sin datos en la memoria.\n"
        return {"texto": texto, "bytes": len(texto.encode("utf-8")), "tope": TOPE, "recortado": False}
    elegidos = _seleccionar(candidatos, proyecto, hoy, TOPE)
    recortado = len(elegidos) < len(candidatos)
    texto = _componer(proyecto, hoy, elegidos)
    if recortado:
        # Reserva el sitio del aviso: el bloque con aviso nunca pasa del tope.
        reserva = len((AVISO + "\n").encode("utf-8"))
        elegidos = _seleccionar(candidatos, proyecto, hoy, TOPE - reserva)
        texto = _componer(proyecto, hoy, elegidos) + AVISO + "\n"
    return {"texto": texto, "bytes": len(texto.encode("utf-8")), "tope": TOPE, "recortado": recortado}
