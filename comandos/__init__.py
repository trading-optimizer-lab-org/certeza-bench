"""Subcomandos de la CLI de certeza en modulos aparte.

Cada `comandos/<nombre>.py` que defina `registrar(sub)` y `ejecutar(args)` se descubre solo:
`registrar` anade su subcomando (o varios) al analizador y `ejecutar` lo atiende. `certeza.py` coloca
los comandos heredados en su sitio de la ayuda y los nuevos se anaden al final con `registrar_resto`.
"""
from __future__ import annotations

import importlib
import pkgutil
from types import ModuleType


def raiz() -> ModuleType:
    """El modulo `certeza` ya cargado. Se pide al llamar y no al importar: asi no hay ciclo de importacion
    y un `monkeypatch.setattr(certeza, ...)` llega tambien a los comandos extraidos."""
    import certeza

    return certeza


def descubrir() -> list[ModuleType]:
    """Modulos de comandos/ con `registrar` y `ejecutar`, en orden alfabetico."""
    mods = []
    for info in sorted(pkgutil.iter_modules(__path__), key=lambda i: i.name):
        if info.name.startswith("_"):
            continue
        mod = importlib.import_module(f"{__name__}.{info.name}")
        if callable(getattr(mod, "registrar", None)) and callable(getattr(mod, "ejecutar", None)):
            mods.append(mod)
    return mods


def _registrar_modulo(sub, mod: ModuleType) -> None:
    antes = {id(p) for p in sub.choices.values()}
    mod.registrar(sub)
    for p in sub.choices.values():
        if id(p) not in antes:
            p.set_defaults(_ejecutar=mod.ejecutar)


def registrar(sub, nombre: str) -> None:
    """Registra el comando del modulo `comandos/<nombre>.py` en este punto de la ayuda."""
    _registrar_modulo(sub, importlib.import_module(f"{__name__}.{nombre}"))


def registrar_resto(sub) -> None:
    """Registra los modulos descubiertos que aun no tengan su subcomando en `sub`."""
    hechos = {p.get_default("_ejecutar") for p in sub.choices.values()}
    for mod in descubrir():
        if mod.ejecutar not in hechos:
            _registrar_modulo(sub, mod)


def despachar(args) -> bool:
    """Ejecuta el comando si lo registro un modulo de comandos/. Devuelve False si no es de ninguno."""
    ejecutar = getattr(args, "_ejecutar", None)
    if ejecutar is None:
        return False
    ejecutar(args)
    return True
