"""Puerta de lote: rechaza un lote si cambia archivos fuera de su lista en herramientas/lotes.json.

Uso:
    python herramientas/puerta_lote.py --lote L01 --base ola-0-base [--repo RUTA]

Compara `git diff --name-only --no-renames BASE...HEAD`. Salida 0 si todo cae en la lista del lote,
1 si hay archivos fuera de alcance o protegidos, 2 si el lote o la base no existen.
"""
from __future__ import annotations

import argparse
import fnmatch
import json
import subprocess
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
LOTES = Path(__file__).resolve().parent / "lotes.json"


def cargar_lotes(ruta: Path = LOTES) -> dict:
    return json.loads(ruta.read_text(encoding="utf-8"))


def archivos_cambiados(repo: Path, base: str) -> list[str]:
    cmd = ["git", "-c", "core.quotepath=off", "-C", str(repo), "diff", "--name-only", "--no-renames", f"{base}...HEAD"]
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")
    if r.returncode != 0:
        raise RuntimeError(r.stderr.strip() or f"git diff termino con codigo {r.returncode}")
    return [linea for linea in r.stdout.splitlines() if linea.strip()]


def clasificar(cambiados: list[str], permitidos: list[str], prohibidos: list[str]) -> tuple[list[str], list[str]]:
    fuera, protegidos = [], []
    for ruta in cambiados:
        if any(fnmatch.fnmatchcase(ruta, p) for p in prohibidos):
            protegidos.append(ruta)
        elif not any(fnmatch.fnmatchcase(ruta, p) for p in permitidos):
            fuera.append(ruta)
    return fuera, protegidos


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Comprueba que un lote solo toca los archivos de su lista.")
    parser.add_argument("--lote", required=True, help="Identificador del lote, por ejemplo L01 o R2")
    parser.add_argument("--base", required=True, help="Referencia base, por ejemplo ola-0-base")
    parser.add_argument("--repo", type=Path, default=RAIZ, help="Repositorio a comprobar (por defecto, este)")
    args = parser.parse_args(argv)

    datos = cargar_lotes()
    if args.lote not in datos["lotes"]:
        print(f"ERROR: lote desconocido {args.lote}", file=sys.stderr)
        return 2
    try:
        cambiados = archivos_cambiados(args.repo, args.base)
    except RuntimeError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    fuera, protegidos = clasificar(cambiados, datos["lotes"][args.lote], datos["prohibidos"])
    for ruta in protegidos:
        print(f"PROTEGIDO (nunca lo toca un lote): {ruta}")
    for ruta in fuera:
        print(f"FUERA DEL LOTE {args.lote}: {ruta}")
    if fuera or protegidos:
        print(f"RECHAZADO: {len(fuera) + len(protegidos)} archivo(s) fuera de alcance en {args.lote}.")
        return 1
    print(f"OK: {len(cambiados)} archivo(s), todos dentro del lote {args.lote}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
