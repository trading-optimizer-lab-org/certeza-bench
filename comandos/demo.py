"""`certeza demo`: un proyecto de ejemplo consultado en unos segundos, sin red y sin cargar modelos.

Muestra tres cosas: una respuesta con datos vigentes, una decision sustituida (solo sale la nueva) y una
pregunta que la memoria no contesta (certeza no inventa).
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from comandos import raiz

DESTINOS = {"AGENTS.md": "AGENTS.md", "estado.md": "memoria/estado.md", "lecciones.md": "memoria/lecciones.md",
            "decisiones.jsonl": "memoria/decisiones.jsonl", "notas-indice.md": "memoria/notas/MEMORY.md"}
PLAZO_ANTIGUO = "El plazo de devolución es de 30 días naturales desde la compra."
PLAZO_NUEVO = "El plazo de devolución es de 14 días naturales desde la compra."
ID_DECISION = re.compile(r"dec-[0-9a-f]{12}")


def registrar(sub) -> None:
    p = sub.add_parser("demo", help="Crea un proyecto de ejemplo y lo consulta (sin red, unos segundos)")
    p.add_argument("--carpeta", default="", help="Donde crear el ejemplo; por defecto, una carpeta temporal")
    p.add_argument("--json", action="store_true")


def ejecutar(args) -> None:
    try:
        with tempfile.TemporaryDirectory(prefix="certeza-demo-casa-", ignore_cleanup_errors=True) as casa:
            if args.carpeta:
                proy = Path(args.carpeta).resolve()
                if proy.exists() and any(proy.iterdir()):
                    print(f"La carpeta {proy} no está vacía; elige otra.", file=sys.stderr)
                    sys.exit(2)
                res = _demo(proy, Path(casa))
                res["carpeta"] = str(proy)
            else:
                with tempfile.TemporaryDirectory(prefix="certeza-demo-", ignore_cleanup_errors=True) as td:
                    res = _demo(Path(td), Path(casa))
                res["carpeta"] = "una carpeta temporal que se borra al terminar"
    except RuntimeError as exc:
        print(f"La demo no pudo completarse: {exc}", file=sys.stderr)
        sys.exit(1)
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        print(_texto(res), end="")
    sys.exit(0 if res["ok"] else 1)


def _entorno(casa: Path) -> dict:
    """Sin red ni modelos: modo lexico y todo dentro de una carpeta temporal, nunca en la casa del usuario."""
    return {"SYSTEMROOT": os.environ.get("SYSTEMROOT", ""), "PATH": os.environ.get("PATH", ""),
            "HOME": str(casa), "USERPROFILE": str(casa), "APPDATA": str(casa), "LOCALAPPDATA": str(casa),
            "CERTEZA_HOME": str(casa / "certeza"), "CERTEZA_LANG": "es", "MEM_NO_SEMANTIC": "1",
            "MEM_NO_WORKER": "1", "MEM_NO_AUTO_SYNC": "1", "MEM_NO_LOG": "1", "PYTHONUTF8": "1",
            "PYTHONIOENCODING": "utf-8"}


def _mem(proy: Path, casa: Path, *orden: str) -> str:
    r = subprocess.run([sys.executable, str(raiz().PLANTILLA / "mem.py"), "--root", str(proy), *orden],
                       env=_entorno(casa), capture_output=True, text=True, encoding="utf-8", errors="replace",
                       timeout=120)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout).strip()[-300:])
    return r.stdout


def _id(salida: str) -> str:
    m = ID_DECISION.search(salida)
    if not m:
        raise RuntimeError("no se pudo leer el id de la decisión")
    return m.group(0)


def _sembrar(proy: Path) -> None:
    for origen in sorted((raiz().PLANTILLA / "demo").iterdir()):
        if origen.name in DESTINOS:
            destino = proy / DESTINOS[origen.name]
        elif origen.name.startswith("nota-"):
            destino = proy / "memoria" / "notas" / origen.name[len("nota-"):]
        else:
            continue
        destino.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(origen, destino)  # fecha nueva: la limpieza de %TEMP% no debe borrar el ejemplo


def _consulta(proy: Path, casa: Path, pregunta: str) -> dict:
    datos = json.loads(_mem(proy, casa, "ask", "--json", pregunta))
    return {"pregunta": pregunta, "estado": datos.get("estado", ""), "banda": datos.get("banda", ""),
            "texto": datos.get("texto", ""), "ids": datos.get("ids", [])}


def _demo(proy: Path, casa: Path) -> dict:
    inicio = time.perf_counter()
    _sembrar(proy)
    pasos = []

    vigente = _consulta(proy, casa, "cuota mensual de la API")
    vigente["ok"] = vigente["estado"] == "respuesta" and "5000" in vigente["texto"]
    pasos.append({"titulo": "Respuesta con datos vigentes",
                  "explica": "La memoria tiene el dato y lo devuelve con su fuente.", **vigente})

    viejo = _id(_mem(proy, casa, "decide", "--title", "Plazo de devolución",
                     "--decision", PLAZO_ANTIGUO, "--why", "Condiciones iniciales"))
    _mem(proy, casa, "supersede", viejo, "--title", "Plazo de devolución (cambio)",
         "--decision", PLAZO_NUEVO, "--why", "Nueva política")
    sustituida = _consulta(proy, casa, "plazo de devolución")
    sustituida["ok"] = (sustituida["estado"] == "respuesta" and "14 días" in sustituida["texto"]
                        and viejo not in sustituida["ids"])
    pasos.append({"titulo": "Decisión sustituida",
                  "explica": "El plazo era de 30 días y luego se cambió a 14. Solo sale el vigente.",
                  **sustituida})

    sin_respuesta = _consulta(proy, casa, "precio de la licencia enterprise")
    sin_respuesta["ok"] = sin_respuesta["estado"] == "sin_resultados"
    pasos.append({"titulo": "Pregunta sin respuesta en la memoria",
                  "explica": "La memoria no tiene este dato. certeza no inventa una respuesta.",
                  **sin_respuesta})

    return {"ok": all(p["ok"] for p in pasos), "segundos": round(time.perf_counter() - inicio, 1),
            "modo": "lexico", "pasos": pasos}


def _texto(res: dict) -> str:
    lineas = [f"certeza demo: proyecto de ejemplo en {res['carpeta']}", ""]
    for n, p in enumerate(res["pasos"], 1):
        lineas += [f"{n}. {p['titulo']}: {'correcto' if p['ok'] else 'NO COMO SE ESPERABA'}",
                   f"   Pregunta: {p['pregunta']}",
                   f"   Respuesta: {p['texto']}",
                   f"   Qué muestra: {p['explica']}", ""]
    segundos = f"{res['segundos']:.1f}".replace(".", ",")
    lineas.append(f"Todo en local, sin red y sin cargar modelos. Tiempo: {segundos} s.")
    return "\n".join(lineas) + "\n"
