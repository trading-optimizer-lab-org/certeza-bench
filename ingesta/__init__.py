"""Ingesta de chats y sesiones de agentes en la memoria de certeza (solo biblioteca estandar).

Separa decidir de escribir:
- formatos -> limpieza -> registro_msgs -> lotes: deterministas. Preparan lotes limpios para el agente.
- El agente (o cualquier consolidador) devuelve hechos en un JSON cerrado.
- validar -> escribir: deterministas e idempotentes. Rechazan lo inventado y escriben con el motor.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import unicodedata
from pathlib import Path

MODOS_DISPARO = ("manual", "cierre", "umbral", "programado")
CONFIG_DEFECTO = {"modo": "manual", "umbral": 5, "dias": 14, "sesiones": []}


class IngestaError(Exception):
    """Error de uso o de datos que se explica al usuario sin traza."""


def slug(texto: str, maximo: int = 48) -> str:
    t = unicodedata.normalize("NFKD", texto or "").encode("ascii", "ignore").decode("ascii").lower()
    t = re.sub(r"[^a-z0-9]+", "-", t).strip("-")
    return (t[:maximo].rstrip("-") or "sin-nombre")


def huella(datos: str | bytes, n: int = 16) -> str:
    if isinstance(datos, str):
        datos = datos.encode("utf-8")
    return hashlib.sha256(datos).hexdigest()[:n]


def dir_ingesta(root: Path) -> Path:
    """Estado local de la ingesta: memoria/.mem/ingesta (fuera de git, de la nube y del indice)."""
    return root / "memoria" / ".mem" / "ingesta"


def escribir_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{secrets.token_hex(4)}.tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def escribir_json(path: Path, datos) -> None:
    escribir_bytes(path, (json.dumps(datos, ensure_ascii=False, indent=1, sort_keys=True) + "\n").encode("utf-8"))


def leer_json(path: Path, defecto=None):
    if not path.is_file():
        return defecto
    return json.loads(path.read_text(encoding="utf-8-sig"))


def config_ingesta(root: Path) -> dict:
    """Bloque "ingesta" de memoria/.mem-config.json con sus valores por defecto. El disparo es "manual" salvo que
    el usuario elija otro."""
    cfg_path = root / "memoria" / ".mem-config.json"
    datos = {}
    if cfg_path.is_file():
        try:
            datos = json.loads(cfg_path.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError):
            datos = {}
    bloque = datos.get("ingesta") if isinstance(datos, dict) else None
    out = dict(CONFIG_DEFECTO)
    if isinstance(bloque, dict):
        out.update({k: v for k, v in bloque.items() if k in CONFIG_DEFECTO})
    if out["modo"] not in MODOS_DISPARO:
        raise IngestaError(f"ingesta.modo no valido en .mem-config.json: {out['modo']!r} "
                           f"(usa {', '.join(MODOS_DISPARO)})")
    return out
