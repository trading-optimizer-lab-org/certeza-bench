"""Kit de recuperacion: la clave maestra de 32 bytes como 24 palabras BIP-39 (ingles).

Codificacion BIP-39 exacta para 256 bits: entropia (256 bits) + suma de control (los 8 primeros bits
de su SHA-256) = 264 bits, cortados en 24 grupos de 11 bits; cada grupo es el indice de una palabra.
Solo biblioteca estandar.

Lista de palabras: `nube/palabras_en.txt` es copia byte a byte de `bip-0039/english.txt` del
repositorio bitcoin/bips (https://github.com/bitcoin/bips/blob/master/bip-0039/english.txt).
BIP-39 se publica bajo la licencia MIT ("This BIP falls under the MIT License", bip-0039.mediawiki).
Su SHA-256 (con saltos de linea LF) esta fijado en `HUELLA_LISTA` y en las pruebas.

Este modulo nunca imprime nada: quien lo use decide donde escribir las palabras (siempre a un
archivo protegido, nunca a la salida estandar ni a la de errores).
"""
from __future__ import annotations

import hashlib
import hmac
from pathlib import Path
from comandos import i18n

LISTA = Path(__file__).resolve().parent / "palabras_en.txt"
HUELLA_LISTA = "2f5eed53a4727b4bf8880d8f3f199efc90e58503646d9ff8eff3a2ed3b24dbda"
BYTES_CLAVE = 32
N_PALABRAS = 24

_palabras: list[str] | None = None
_indices: dict[str, int] | None = None


class ErrorRecuperacion(ValueError):
    """Palabras o clave no validas. El mensaje nunca incluye la clave ni la frase completa."""


def _bytes_lista(ruta: Path = LISTA) -> bytes:
    # Una copia con CRLF (core.autocrlf) sigue siendo la misma lista.
    return ruta.read_bytes().replace(b"\r\n", b"\n")


def palabras() -> list[str]:
    """Las 2.048 palabras oficiales. Falla cerrado si la lista no es la oficial."""
    global _palabras, _indices
    if _palabras is None:
        datos = _bytes_lista()
        if hashlib.sha256(datos).hexdigest() != HUELLA_LISTA:
            raise ErrorRecuperacion(i18n.t("nube.lib.lista_bip39_no_oficial", archivo=LISTA.name))
        lista = datos.decode("ascii").split("\n")[:-1]
        if len(lista) != 2048:
            raise ErrorRecuperacion(i18n.t("nube.lib.lista_bip39_tamano", archivo=LISTA.name, n=len(lista)))
        _palabras, _indices = lista, {p: i for i, p in enumerate(lista)}
    return _palabras


def a_palabras(clave: bytes) -> list[str]:
    """32 bytes -> 24 palabras BIP-39."""
    if not isinstance(clave, (bytes, bytearray)) or len(clave) != BYTES_CLAVE:
        raise ErrorRecuperacion(i18n.t("nube.lib.clave_bytes", n=BYTES_CLAVE))
    lista = palabras()
    suma = hashlib.sha256(bytes(clave)).digest()[0]
    bits = (int.from_bytes(bytes(clave), "big") << 8) | suma
    return [lista[(bits >> (11 * (N_PALABRAS - 1 - i))) & 0x7FF] for i in range(N_PALABRAS)]


def normalizar(texto: str | list[str]) -> list[str]:
    """Separa por espacios, comas o saltos de linea y pasa a minusculas. Admite '1. abandon' numerado."""
    trozos = texto if isinstance(texto, list) else texto.replace(",", " ").split()
    out = []
    for t in trozos:
        t = t.strip().lower()
        if not t or t.rstrip(".):").isdigit():
            continue
        out.append(t)
    return out


def de_palabras(texto: str | list[str]) -> bytes:
    """24 palabras BIP-39 -> 32 bytes. Rechaza longitud, palabras desconocidas y suma de control mala."""
    lista = normalizar(texto)
    if len(lista) != N_PALABRAS:
        raise ErrorRecuperacion(i18n.t("nube.lib.recuperar_faltan_palabras", n=N_PALABRAS, m=len(lista)))
    palabras()
    assert _indices is not None
    desconocidas = [str(i + 1) for i, p in enumerate(lista) if p not in _indices]
    if desconocidas:
        raise ErrorRecuperacion(i18n.t("nube.lib.palabra_desconocida") + ", ".join(desconocidas)
                                + i18n.t("nube.lib.palabra_desconocida_ayuda"))
    bits = 0
    for p in lista:
        bits = (bits << 11) | _indices[p]
    clave, suma = (bits >> 8).to_bytes(BYTES_CLAVE, "big"), bits & 0xFF
    if not hmac.compare_digest(bytes([hashlib.sha256(clave).digest()[0]]), bytes([suma])):
        raise ErrorRecuperacion(i18n.t("nube.lib.recuperar_suma"))
    return clave
