"""certeza-server: version opcional de certeza para muchos usuarios (paquete hermano del paquete base).

Una base SQLite por espacio con sus archivos fuente, el mismo motor que en local, servicio de modelos aparte y MCP por
HTTP sin estado. No es cifrado de extremo a extremo: la privacidad viene de alojarlo uno mismo (docs/certeza-server.md).
"""
from __future__ import annotations

__all__ = ["crear_app"]


def crear_app(cfg=None):
    from .app import crear_app as _crear

    return _crear(cfg)
