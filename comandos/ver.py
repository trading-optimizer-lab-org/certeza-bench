"""`certeza ver`: genera un visor HTML de solo lectura con la memoria del proyecto."""
from __future__ import annotations

import json
import sys
import webbrowser
from pathlib import Path

from visor.generar import escribir


def registrar(sub) -> None:
    p = sub.add_parser("ver", help="Genera un visor HTML de la memoria (un archivo, sin scripts ni red)")
    p.add_argument("--carpeta", default=".")
    p.add_argument("--salida", default="", help="Archivo HTML de salida (por defecto memoria/.mem/visor.html)")
    p.add_argument("--sin-abrir", action="store_true", help="No abre el navegador al terminar")
    p.add_argument("--json", action="store_true")


def ejecutar(args) -> None:
    carpeta = Path(args.carpeta).resolve()
    if not (carpeta / "memoria").is_dir():
        print(f"No hay memoria/ en {carpeta}", file=sys.stderr)
        sys.exit(2)
    salida = Path(args.salida).resolve() if args.salida else carpeta / "memoria" / ".mem" / "visor.html"
    ruta = escribir(carpeta, salida)
    abierto = False if args.sin_abrir else bool(webbrowser.open(ruta.as_uri()))
    if args.json:
        print(json.dumps({"ruta": str(ruta), "bytes": ruta.stat().st_size, "abierto": abierto},
                         ensure_ascii=False, indent=2))
    else:
        print(f"Visor generado: {ruta}")
