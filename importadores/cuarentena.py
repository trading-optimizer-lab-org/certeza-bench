"""Escribe lo importado como notas en cuarentena (memoria/notas/importados/). Cada nota nace con
`confianza: cuarentena`, pasa por el limpiador de secretos y no sobrescribe nunca: si el archivo ya existe,
cuenta como duplicada. La huella sale del contenido normalizado, así repetir una importación no duplica nada.
"""
from __future__ import annotations

import re
import unicodedata
from pathlib import Path

from ingesta import huella, slug
from ingesta.limpieza import Limpiador

CARPETA = "importados"


def _normalizar(texto: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFC", texto)).strip().lower()


def _una_linea(valor) -> str:
    return re.sub(r"\s+", " ", str(valor or "")).strip()


def _nota(item: dict, hoy: str) -> str:
    pares = [("confianza", "cuarentena"), ("autor", item["autor"]), ("agente", item["agente"]),
             ("confirmada", hoy), ("fuente", item["fuente"]), ("fuente_sha", item["sha"]),
             ("description", item["titulo"])]
    cabecera = "".join(f"{k}: {_una_linea(v)[:120]}\n" for k, v in pares if _una_linea(v))
    return f"---\n{cabecera}---\n# {item['titulo']}\n\n{item['cuerpo']}\n"


def escribir_cuarentena(root: Path, tipo: str, items: list[dict], simular: bool, hoy: str) -> dict:
    """Items con titulo, cuerpo, autor, agente y fuente. Devuelve las rutas creadas (o que se crearían con
    `simular`) y las que ya existían. Con `simular` no se escribe nada ni se crea la carpeta."""
    carpeta = root / "memoria" / "notas" / CARPETA
    lim = Limpiador()
    creadas: list[str] = []
    duplicadas: list[str] = []
    for it in items:
        titulo = _una_linea(lim.limpiar(it["titulo"]))
        cuerpo = lim.limpiar(it["cuerpo"]).strip()
        sha = huella(_normalizar(titulo + "\n" + cuerpo))
        item = {**it, "titulo": titulo, "cuerpo": cuerpo, "sha": sha}
        ruta = carpeta / f"{tipo}-{slug(titulo, 40)}-{sha}.md"
        rel = ruta.relative_to(root).as_posix()
        if ruta.exists():
            duplicadas.append(rel)
            continue
        if simular:
            creadas.append(rel)
            continue
        carpeta.mkdir(parents=True, exist_ok=True)
        try:
            with ruta.open("x", encoding="utf-8", newline="\n") as f:
                f.write(_nota(item, hoy))
        except FileExistsError:
            duplicadas.append(rel)
            continue
        creadas.append(rel)
    return {"creadas": creadas, "duplicadas": duplicadas}
