"""`certeza importar`: trae reglas, memoria y exportaciones de otras herramientas como notas en cuarentena.

Todo lo importado entra con confianza cuarentena: no cuenta como verificado hasta que alguien lo confirme.
Con --simular no se escribe nada. Un zip o una carpeta se valida antes de leerlo: rutas peligrosas, enlaces y
compresiones sospechosas se rechazan.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from comandos import i18n
from comandos.i18n import t
from importadores import TIPOS
from importadores import importar as importar_origen
from ingesta import IngestaError

MENSAJES_IMPORTAR = {
    "es": {
        "importar.ayuda": "Trae reglas, memoria o exportaciones de otras herramientas como notas en cuarentena",
        "importar.ayuda.origen": "Archivo, carpeta o zip que se importa",
        "importar.ayuda.tipo": "Que se importa: " + ", ".join(TIPOS),
        "importar.ayuda.carpeta": "Proyecto con memoria/ (por defecto, la carpeta actual)",
        "importar.ayuda.simular": "Muestra que se importaria sin escribir nada",
        "importar.ayuda.json": "Salida en JSON",
        "importar.sin_memoria": "[ERROR] {carpeta} no tiene memoria/. Montala antes con: certeza montar \"{carpeta}\"",
        "importar.codex_ya": "La memoria de Codex ya se importo el {fecha}. No se vuelve a importar y no se ha "
                             "escrito nada.",
        "importar.resumen": "Importado en cuarentena ({tipo}): {creadas} notas nuevas y {duplicadas} que ya existian.",
        "importar.simular": "Simulacion, no se ha escrito nada ({tipo}): se crearian {creadas} notas nuevas y "
                            "{duplicadas} ya existen.",
        "importar.lista": "  {ruta}",
        "importar.omitidas": "Se omiten {omitidas} archivos (no son texto o estan vacios).",
        "importar.cuarentena": "Todo queda en cuarentena: no cuenta como verificado hasta que lo confirmes.",
        "importar.error": "[ERROR] {mensaje}",
    },
    "en": {
        "importar.ayuda": "Bring rules, memory or exports from other tools in as quarantined notes",
        "importar.ayuda.origen": "File, folder or zip to import",
        "importar.ayuda.tipo": "What to import: " + ", ".join(TIPOS),
        "importar.ayuda.carpeta": "Project with memoria/ (default: the current folder)",
        "importar.ayuda.simular": "Show what would be imported without writing anything",
        "importar.ayuda.json": "Output as JSON",
        "importar.sin_memoria": "[ERROR] {carpeta} has no memoria/. Set it up first with: certeza init \"{carpeta}\"",
        "importar.codex_ya": "The Codex memory was already imported on {fecha}. It is not imported again and nothing "
                             "was written.",
        "importar.resumen": "Imported in quarantine ({tipo}): {creadas} new notes and {duplicadas} that already existed.",
        "importar.simular": "Simulation, nothing was written ({tipo}): {creadas} new notes would be created and "
                            "{duplicadas} already exist.",
        "importar.lista": "  {ruta}",
        "importar.omitidas": "{omitidas} files are skipped (not text or empty).",
        "importar.cuarentena": "Everything stays in quarantine: it does not count as verified until you confirm it.",
        "importar.error": "[ERROR] {mensaje}",
    },
}

for _lang, _msgs in MENSAJES_IMPORTAR.items():
    i18n.MENSAJES.setdefault(_lang, {}).update(_msgs)


def registrar(sub) -> None:
    p = sub.add_parser("importar", help=t("importar.ayuda"))
    p.add_argument("origen", help=t("importar.ayuda.origen"))
    p.add_argument("--tipo", required=True, choices=TIPOS, help=t("importar.ayuda.tipo"))
    p.add_argument("--carpeta", default=".", help=t("importar.ayuda.carpeta"))
    p.add_argument("--simular", action="store_true", help=t("importar.ayuda.simular"))
    p.add_argument("--json", action="store_true", help=t("importar.ayuda.json"))


def ejecutar(args) -> None:
    root = Path(args.carpeta).expanduser().resolve()
    origen = Path(args.origen).expanduser().resolve()
    if not (root / "memoria").is_dir():
        _error(t("importar.sin_memoria", carpeta=root))
    try:
        res = importar_origen(root, args.tipo, origen, simular=args.simular)
    except IngestaError as exc:
        _error(str(exc))
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=1))
    else:
        _imprimir(res)


def _imprimir(res: dict) -> None:
    if res["ya_importada"]:
        print(t("importar.codex_ya", fecha=res["fecha_previa"]))
        return
    n, d = len(res["creadas"]), len(res["duplicadas"])
    if res["simulacion"]:
        print(t("importar.simular", tipo=res["tipo"], creadas=n, duplicadas=d))
        for ruta in res["creadas"]:
            print(t("importar.lista", ruta=ruta))
    else:
        print(t("importar.resumen", tipo=res["tipo"], creadas=n, duplicadas=d))
    if res["omitidas"]:
        print(t("importar.omitidas", omitidas=res["omitidas"]))
    print(t("importar.cuarentena"))


def _error(mensaje: str) -> None:
    print(t("importar.error", mensaje=mensaje), file=sys.stderr)
    raise SystemExit(1)
