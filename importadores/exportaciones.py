"""F09: exportaciones de ChatGPT, Claude, Notion y Mem0. Cada conversación, página o memoria se guarda como una
nota en cuarentena. Los lectores de cada formato están en ingesta/formatos.py.
"""
from __future__ import annotations

import json
from pathlib import Path

from importadores.cuarentena import escribir_cuarentena
from importadores.seguridad import ImportacionError, archivos_de
from ingesta import formatos


def _texto(data: bytes) -> str:
    return data.decode("utf-8-sig", errors="replace")


def _json(data: bytes, nombre: str):
    try:
        return json.loads(_texto(data))
    except json.JSONDecodeError:
        raise ImportacionError(f"{nombre} no es JSON valido") from None


def _por_hilo(lectura: formatos.Lectura, autor: str, agente: str, fuente: str) -> list[dict]:
    grupos: dict[str, list] = {}
    for m in lectura.mensajes:
        grupos.setdefault(m.hilo, []).append(m)
    items = []
    for msgs in grupos.values():
        primero = msgs[0]
        cuerpo = "\n\n".join(f"{m.autor} ({m.fecha}): {m.texto}" if m.autor else m.texto for m in msgs)
        items.append({"titulo": primero.asunto or primero.fecha[:10], "cuerpo": cuerpo, "autor": autor,
                      "agente": agente, "fuente": fuente})
    return items


def importar_conversaciones(root: Path, origen: Path, tipo: str, simular: bool, hoy: str) -> dict:
    """ChatGPT o Claude: conversations.json suelto, dentro de un zip o en una carpeta."""
    archivos = archivos_de(origen)
    ruta = next((n for n in sorted(archivos) if n.rsplit("/", 1)[-1].lower() == "conversations.json"), None)
    if ruta is None:
        raise ImportacionError(f"No hay conversations.json en {origen.name}")
    datos = _json(archivos[ruta], ruta)
    lec = formatos.leer_chatgpt(datos) if tipo == "chatgpt" else formatos.leer_claude_export(datos)
    return escribir_cuarentena(root, tipo, _por_hilo(lec, tipo, tipo, origen.name), simular, hoy)


def importar_notion(root: Path, origen: Path, simular: bool, hoy: str) -> dict:
    """Notion en Markdown o CSV: un zip, una carpeta o un archivo suelto."""
    archivos = archivos_de(origen)
    paginas = [(n, _texto(d)) for n, d in sorted(archivos.items()) if n.lower().endswith((".md", ".csv"))]
    lec = formatos.leer_notion(paginas, hoy)
    return escribir_cuarentena(root, "notion", _por_hilo(lec, "notion", "", origen.name), simular, hoy)


def importar_mem0(root: Path, origen: Path, simular: bool, hoy: str) -> dict:
    """Mem0: exportación JSON de memorias (el primer .json del origen)."""
    archivos = archivos_de(origen)
    ruta = next((n for n in sorted(archivos) if n.lower().endswith(".json")), None)
    if ruta is None:
        raise ImportacionError(f"No hay ningun .json en {origen.name}")
    lec = formatos.leer_mem0(_json(archivos[ruta], ruta), hoy)
    return escribir_cuarentena(root, "mem0", _por_hilo(lec, "mem0", "", origen.name), simular, hoy)
