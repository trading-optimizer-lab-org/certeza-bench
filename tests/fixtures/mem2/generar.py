"""Genera los paquetes MEM2 sinteticos de las pruebas de migracion y retroceso (L33).

Todo es inventado: la clave sale de un texto fijo y publico (no es ni fue nunca una clave real) y el
proyecto `fixture-mem2` no existe. La salida es reproducible: mismo nonce por revision (derivado de su id),
tar.gz determinista (mtime 0) y cabecera fija. Solo vale para pruebas: reutilizar nonces con una clave
de verdad seria inseguro.

    python tests/fixtures/mem2/generar.py              # reescribe los .mem.enc de esta carpeta
    python tests/fixtures/mem2/generar.py --comprobar  # sale con 1 si no coinciden
"""
from __future__ import annotations

import base64
import hashlib
import json
import sys
from pathlib import Path

AQUI = Path(__file__).resolve().parent
RAIZ = AQUI.parents[2]
if str(RAIZ) not in sys.path:
    sys.path.insert(0, str(RAIZ))

from nube import paquete  # noqa: E402

RID = "fixture-mem2"
# Clave sintetica: sha256 de un texto publico. No protege nada.
CLAVE = base64.urlsafe_b64encode(hashlib.sha256(b"certeza: clave sintetica de fixtures MEM2").digest()).decode("ascii")

_CONFIG = b'{"remote_id": "fixture-mem2"}\n'
_BASE = {
    "memoria/.mem-config.json": _CONFIG,
    "memoria/estado.md": b"# Estado\n\n## En curso\n- Fixture sintetico MEM2.\n",
    "memoria/notas/MEMORY.md": b"# Indice\n- [tarifas](tarifas.md)\n",
    # Saltos CRLF y bytes no ASCII: la restauracion tiene que devolverlos bit a bit.
    "memoria/notas/crlf.md": "linea uno\r\nlinea dos con tilde: camion, año\r\n".encode("utf-8"),
}

# (rev, padres, archivos): una cadena lineal de tres revisiones.
REVISIONES = [
    ("20261101T100000000Z-0000000a", [], {**_BASE, "memoria/notas/tarifas.md": b"Envio urgente: 9,90 EUR.\n"}),
    ("20261102T100000000Z-0000000b", ["20261101T100000000Z-0000000a"],
     {**_BASE, "memoria/notas/tarifas.md": b"Envio urgente: 11,20 EUR.\n"}),
    ("20261103T100000000Z-0000000c", ["20261102T100000000Z-0000000b"],
     {**_BASE, "memoria/notas/tarifas.md": b"Envio urgente: 12,50 EUR.\n",
      "memoria/notas/horario.md": b"Recogidas de 9 a 14.\n"}),
]


def nombre(rev: str, padres: list[str]) -> str:
    return f"r-{rev}" + (f"--p-{'_'.join(padres)}" if padres else "") + ".mem.enc"


def paquete_mem2(rev: str, padres: list[str], archivos: dict[str, bytes]) -> bytes:
    """Mismo formato que cripto.encrypt_v2, con nonce fijo para que el resultado sea reproducible."""
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    hdr = {"proj": RID, "rev": rev, "parents": padres,
           "manifest_sha": paquete.manifest_hash(paquete.manifest_of(archivos)),
           "created": f"{rev[0:4]}-{rev[4:6]}-{rev[6:8]}T10:00:00", "files": len(archivos), "fmt": 2,
           "kdf": {"alg": "raw"}}
    hb = json.dumps(hdr, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    aad = b"MEM2" + len(hb).to_bytes(4, "big") + hb
    nonce = hashlib.sha256(f"nonce:{rev}".encode("ascii")).digest()[:12]
    key = base64.urlsafe_b64decode(CLAVE)
    return aad + nonce + AESGCM(key).encrypt(nonce, paquete.pack(archivos), aad)


def construir() -> dict[str, bytes]:
    return {nombre(rev, padres): paquete_mem2(rev, padres, archivos) for rev, padres, archivos in REVISIONES}


def guardados() -> dict[str, bytes]:
    return {p.name: p.read_bytes() for p in sorted(AQUI.glob("r-*.mem.enc"))}


def main(argv: list[str]) -> int:
    nuevos = construir()
    if "--comprobar" in argv:
        iguales = guardados() == nuevos
        print("fixtures MEM2 al dia" if iguales else "fixtures MEM2 distintos: regeneralos")
        return 0 if iguales else 1
    for viejo in AQUI.glob("r-*.mem.enc"):
        viejo.unlink()
    for n, blob in nuevos.items():
        (AQUI / n).write_bytes(blob)
    print(f"{len(nuevos)} paquetes MEM2 escritos en {AQUI}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
