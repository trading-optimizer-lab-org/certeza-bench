"""Importadores de memoria de otras herramientas. Todo lo que traen entra en cuarentena (memoria/notas/importados/)
y ninguna importación toca las notas existentes. Sin dependencias externas.
"""
from __future__ import annotations

import time
from pathlib import Path

from importadores.agentes import importar_codex, importar_reglas
from importadores.exportaciones import importar_conversaciones, importar_mem0, importar_notion
from ingesta import IngestaError

TIPOS = ("chatgpt", "claude", "notion", "mem0", "reglas", "codex")


def importar(root: Path, tipo: str, origen: Path, simular: bool = False, hoy: str = "") -> dict:
    """Importa `origen` (archivo, carpeta o zip) como notas en cuarentena. Devuelve creadas, duplicadas, omitidas
    y ya_importada (la memoria de Codex solo se importa una vez). Con `simular` no escribe nada."""
    if tipo not in TIPOS:
        raise IngestaError(f"Tipo de importacion no valido: {tipo} (usa {' | '.join(TIPOS)})")
    if not origen.exists():
        raise IngestaError(f"No existe el origen: {origen.name}")
    hoy = hoy or time.strftime("%Y-%m-%d")
    if tipo == "reglas":
        res = importar_reglas(root, origen, simular, hoy)
    elif tipo == "codex":
        res = importar_codex(root, origen, simular, hoy)
    elif tipo == "notion":
        res = importar_notion(root, origen, simular, hoy)
    elif tipo == "mem0":
        res = importar_mem0(root, origen, simular, hoy)
    else:
        res = importar_conversaciones(root, origen, tipo, simular, hoy)
    base = {"tipo": tipo, "origen": origen.name, "simulacion": simular, "creadas": [], "duplicadas": [],
            "omitidas": 0, "ya_importada": False, "fecha_previa": ""}
    return {**base, **res}
