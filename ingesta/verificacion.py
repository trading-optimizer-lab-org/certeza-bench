"""Consolidacion verificada contra la fuente (F45).

- Al preparar una fuente se guarda en su `fuente.json` local (memoria/.mem/ingesta/fuentes/<fuente>/, no se sube) la
  ruta del archivo, sus bytes y su sha256.
- Cada nota generada lleva en el encabezado `fuente_sha:` una lista "<fuente>:<bytes>:<sha256>" (campo del contrato
  en docs/esquema-registros.md). El encabezado no entra en el texto que se indexa.
- `revisar` (lo usan `certeza consolidar` y `mem.py lint`) avisa con [REVISAR] de las notas cuya fuente cambio. Nunca
  reescribe ni borra la nota: solo la senala. Que la fuente solo crezca por el final no cuenta como cambio.
"""
from __future__ import annotations

import hashlib
from pathlib import Path

from .registro_msgs import Registro


def _motor():
    import registro

    return registro.cargar_motor()


def huella_archivo(ruta: Path) -> dict:
    """Datos de la fuente que se guardan en su fuente.json: ruta absoluta, bytes y sha256."""
    ruta = Path(ruta).resolve()
    h, tam = hashlib.sha256(), 0
    with open(ruta, "rb") as fh:
        for bloque in iter(lambda: fh.read(1 << 20), b""):
            h.update(bloque)
            tam += len(bloque)
    return {"ruta": str(ruta), "fuente_bytes": tam, "fuente_sha256": h.hexdigest()}


def items_fuentes(root: Path, fuentes: set[str] | list[str]) -> list[str]:
    """Lineas "<fuente>:<bytes>:<sha256>" de las fuentes con huella guardada (las antiguas sin huella se omiten)."""
    out = []
    for f in sorted(set(fuentes)):
        cfg = Registro(root, f).config() if f else {}
        sha, tam = cfg.get("fuente_sha256"), cfg.get("fuente_bytes")
        if isinstance(sha, str) and len(sha) == 64 and isinstance(tam, int):
            out.append(f"{f}:{tam}:{sha}")
    return out


def con_fuente_sha(texto: str | None, items: list[str]) -> str | None:
    """Anade `fuente_sha:` al encabezado de una nota generada, justo antes del cierre (no aparta `generada:` de los
    primeros bytes, que es como se reconoce una nota generada)."""
    if not texto or not items or not texto.startswith("---\n"):
        return texto
    fin = texto.find("\n---\n", 3)
    if fin < 0:
        return texto
    lista = "".join(f'\n  - "{i}"' for i in items)
    return f"{texto[:fin]}\nfuente_sha:{lista}{texto[fin:]}"


def revisar(root: Path) -> list[dict]:
    """[{nota, fuente, aviso}] de las notas cuya fuente cambio desde que se consolidaron. Solo lee."""
    return _motor().notas_fuente_cambiada(Path(root).resolve())


__all__ = ["huella_archivo", "items_fuentes", "con_fuente_sha", "revisar"]
