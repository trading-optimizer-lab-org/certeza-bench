"""Un unico punto de entrada al motor de certeza 1.0.0 desde el proceso de la app (como servidor/motor_ref.py).

- Instalado: `registro`, `comandos` e `ingesta` vienen del paquete `certeza` fijado a la misma version.
- En el repositorio: la carpeta de `registro.py` se anade AL FINAL de sys.path (nunca delante: no puede tapar un
  modulo de la biblioteca estandar).
- Cada llamada activa antes la privacidad del proyecto (`politica_activar`): en air-gapped el proceso queda con la
  guarda de red puesta y nunca se relaja mientras viva.
- `traducir` convierte las excepciones del motor en los codigos del contrato; el mensaje nunca sale (podria llevar
  texto de una nota o de la consulta).
"""
from __future__ import annotations

import importlib
import json
import sqlite3
import sys
from contextlib import contextmanager
from pathlib import Path

from certeza_app.metodos import Contexto, ErrorMetodo, ErrorParametros

_MOTOR = None


def _asegurar_ruta() -> None:
    try:
        importlib.import_module("registro")
    except ImportError:
        repo = Path(__file__).resolve().parents[2]
        if (repo / "registro.py").is_file() and (repo / "plantilla" / "mem.py").is_file():
            if str(repo) not in sys.path:
                sys.path.append(str(repo))


def motor():
    """El motor maestro (plantilla/mem.py) cargado una sola vez."""
    global _MOTOR
    if _MOTOR is None:
        _asegurar_ruta()
        _MOTOR = importlib.import_module("registro").cargar_motor()
    return _MOTOR


def modulo(nombre: str):
    """Un modulo del paquete certeza (`comandos.salud`, `ingesta.flujo`...), con el motor ya cargado."""
    motor()
    return importlib.import_module(nombre)


def para(ctx: Contexto):
    """Motor con la privacidad del proyecto ya activa en este proceso."""
    m = motor()
    m.politica_activar(ctx.raiz)
    return m


def barrera(m, obj) -> None:
    """Ultima barrera de secretos: nada que parezca una clave sale hacia la interfaz (como el MCP y el servidor)."""
    if m.secret_lines(json.dumps(obj, ensure_ascii=False, default=str)):
        raise ErrorMetodo("SECRETO_BLOQUEADO")


@contextmanager
def traducir(m):
    try:
        yield
    except (ErrorMetodo, ErrorParametros):
        raise
    except m.politica_ErrorRed:
        raise ErrorMetodo("BLOQUEADO_POR_PRIVACIDAD") from None
    except m.ClaveEnConflicto:
        raise ErrorMetodo("CONFLICTO") from None
    except m.CodificacionError:
        raise ErrorMetodo("NO_ES_TEXTO") from None
    except m.DatosInvalidos:
        raise
    except m.DecisionError:
        raise ErrorParametros("PARAMETRO_INVALIDO") from None
    except TimeoutError:
        raise ErrorMetodo("OCUPADO") from None
    except FileNotFoundError:
        raise ErrorMetodo("NO_EXISTE") from None
    except sqlite3.OperationalError as exc:
        if "locked" in str(exc).lower():
            raise ErrorMetodo("OCUPADO") from None
        raise
