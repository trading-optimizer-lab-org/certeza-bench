"""F08: reglas y memoria de agentes (.cursorrules, .cursor/rules, CLAUDE.md, memoria automática de Claude Code y
memoria de Codex). Todo entra en cuarentena. La memoria de Codex se importa una sola vez: queda una marca local
y, si se pide otra vez, se avisa sin volver a importar.
"""
from __future__ import annotations

from pathlib import Path
from typing import Callable

from importadores.cuarentena import escribir_cuarentena
from importadores.seguridad import archivos_de
from ingesta import dir_ingesta, escribir_json, leer_json

EXT_TEXTO = (".md", ".mdc", ".txt")


def _es_texto(nombre: str) -> bool:
    base = nombre.rsplit("/", 1)[-1].lower()
    return base == ".cursorrules" or base.endswith(EXT_TEXTO)


def _items(origen: Path, archivos: dict[str, bytes], autor: str, agente_de: Callable[[str], str]) -> tuple[list, int]:
    items, omitidas = [], 0
    for nombre in sorted(archivos):
        texto = archivos[nombre].decode("utf-8-sig", errors="replace").strip()
        if not _es_texto(nombre) or not texto:
            omitidas += 1
            continue
        fuente = origen.name if nombre == origen.name else f"{origen.name}/{nombre}"
        items.append({"titulo": nombre, "cuerpo": texto, "autor": autor, "agente": agente_de(nombre),
                      "fuente": fuente})
    return items, omitidas


def importar_reglas(root: Path, origen: Path, simular: bool, hoy: str) -> dict:
    archivos = archivos_de(origen)
    items, omitidas = _items(origen, archivos, "reglas", lambda n: "cursor" if "cursor" in n.lower() else "claude")
    res = escribir_cuarentena(root, "reglas", items, simular, hoy)
    return {**res, "omitidas": omitidas}


def importar_codex(root: Path, origen: Path, simular: bool, hoy: str) -> dict:
    marca = dir_ingesta(root) / "importados-codex.json"
    previa = leer_json(marca)
    if previa is not None:
        return {"creadas": [], "duplicadas": [], "omitidas": 0, "ya_importada": True,
                "fecha_previa": str(previa.get("fecha") or "")}
    archivos = archivos_de(origen)
    items, omitidas = _items(origen, archivos, "codex", lambda n: "codex")
    res = escribir_cuarentena(root, "codex", items, simular, hoy)
    if not simular:
        escribir_json(marca, {"fecha": hoy, "origen": origen.name, "notas": len(res["creadas"])})
    return {**res, "omitidas": omitidas}
