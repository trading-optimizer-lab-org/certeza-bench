"""Mensajes de la CLI en espanol e ingles y vocabulario tecnico o de usuario.

Idioma: `--lang` (via `fijar_idioma`), si no `CERTEZA_LANG` y, por defecto, espanol. `LANG` del sistema no
cuenta: los runners de CI traen `en_US.UTF-8` y cambiarian la salida sin que nadie lo pida. Los mensajes nuevos se escriben con `t(clave, **kw)`; los antiguos siguen en espanol
hasta que se traduzcan. El motor y el MCP siguen en espanol.

Vocabulario (`plantilla/vocabulario.json`): cada termino tiene una forma `tecnico` y otra `usuario`
(para proyectos no tecnicos). En un mensaje se usa como `{v[decisiones]}`.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

IDIOMAS = ("es", "en")
POR_DEFECTO = "es"
MODOS = ("tecnico", "usuario")
VOCABULARIO = Path(__file__).resolve().parent.parent / "plantilla" / "vocabulario.json"

MENSAJES: dict[str, dict[str, str]] = {
    "es": {
        "ayuda.lang": "Idioma de los mensajes: es o en (por defecto, CERTEZA_LANG; si no, es)",
        "ayuda.estado": "Estado de la memoria de un proyecto: indice, capa semantica y nube (local)",
        "ayuda.estado.carpeta": "Proyecto con memoria/ (por defecto, la carpeta actual)",
        "estado.sin_memoria": "[ERROR] {carpeta} no tiene memoria/mem.py. Montala con: certeza montar \"{carpeta}\"",
    },
    "en": {
        "ayuda.lang": "Message language: es or en (default: CERTEZA_LANG, else es)",
        "ayuda.estado": "Memory status of a project: index, semantic layer and cloud (local)",
        "ayuda.estado.carpeta": "Project with memoria/ (default: the current folder)",
        "estado.sin_memoria": "[ERROR] {carpeta} has no memoria/mem.py. Set it up with: certeza init \"{carpeta}\"",
    },
}

_idioma: str = ""
_vocabulario: dict | None = None


def _normalizar(valor: str) -> str:
    codigo = (valor or "").strip().lower()[:2]
    return codigo if codigo in IDIOMAS else ""


def fijar_idioma(lang: str) -> str:
    """Fija el idioma de esta ejecucion (opcion --lang). Un valor desconocido vuelve a la deteccion."""
    global _idioma
    _idioma = _normalizar(lang)
    return idioma()


def idioma() -> str:
    if _idioma:
        return _idioma
    return _normalizar(os.environ.get("CERTEZA_LANG", "")) or POR_DEFECTO


def vocabulario(modo: str = "tecnico", lang: str = "") -> dict[str, str]:
    """Terminos de `plantilla/vocabulario.json` en el idioma y modo pedidos (`tecnico` o `usuario`)."""
    global _vocabulario
    if _vocabulario is None:
        try:
            _vocabulario = json.loads(VOCABULARIO.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            _vocabulario = {}
    modo = modo if modo in MODOS else "tecnico"
    datos = _vocabulario.get(_normalizar(lang) or idioma()) or _vocabulario.get(POR_DEFECTO) or {}
    return {clave: formas.get(modo) or formas.get("tecnico") or clave for clave, formas in datos.items()}


def termino(nombre: str, modo: str = "tecnico", lang: str = "") -> str:
    return vocabulario(modo, lang).get(nombre, nombre)


def t(clave: str, *, lang: str = "", modo: str = "tecnico", **kw) -> str:
    """Mensaje `clave` en el idioma activo (o `lang`), con `kw` y el vocabulario como `{v[termino]}`.
    Si falta en ese idioma se usa el espanol, y si tampoco existe se devuelve la clave."""
    lang = _normalizar(lang) or idioma()
    plantilla = MENSAJES.get(lang, {}).get(clave) or MENSAJES[POR_DEFECTO].get(clave)
    if plantilla is None:
        return clave
    return plantilla.format(v=vocabulario(modo, lang), **kw)
