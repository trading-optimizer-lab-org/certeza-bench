"""Cifrado E2EE AES-256-GCM de los paquetes de memoria.

Formato MEM2 (actual):
    b"MEM2" | longitud de cabecera (4 bytes) | cabecera JSON | nonce (12) | texto cifrado + tag
Toda la cabecera (proyecto, revision, padres, formato, KDF y resumen del manifiesto) va como AAD:
si alguien cambia un byte o reutiliza el paquete de otro proyecto o revision, el descifrado falla.

Formato MEM1 (antiguo): b"MEM1" | nonce | cifrado, con AAD fijo. Solo se lee (lectura controlada
para migrar o restaurar copias antiguas); nunca se escribe.
"""
from __future__ import annotations

import base64
import hashlib
import json
import secrets

from .config import ConfigError, parse_key

MAGIC_V1 = b"MEM1"
MAGIC_V2 = b"MEM2"
FORMAT = 2
SCRYPT_N, SCRYPT_R, SCRYPT_P = 2**17, 8, 1  # ~128 MB y ~0,5 s por paquete: caro para ataques de diccionario
SCRYPT_MAXMEM = 256 * 1024 * 1024
MAX_HEADER = 64 * 1024


class IntegrityError(ValueError):
    pass


class ClaveIncorrecta(IntegrityError):
    """El cifrado no autentica: clave distinta a la usada al subir, o paquete manipulado."""


# Claves scrypt ya derivadas en este proceso: (huella de la frase, sal, n, r, p) -> clave. Descifrar
# varias veces la misma revision (rondas, restaurar) no repite los ~0,5 s de scrypt. La clave
# aleatoria de 32 bytes (la que genera memori) es la recomendada: no necesita scrypt.
_SCRYPT_CACHE: dict[tuple, bytes] = {}


def _aesgcm(key: bytes):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM  # type: ignore

    return AESGCM(key)


def _derive(spec: tuple[str, bytes | str], kdf) -> bytes:
    """Deriva la clave. Cualquier cabecera malformada termina en IntegrityError (nunca en otro error)."""
    kind, material = spec
    if not isinstance(kdf, dict):
        raise IntegrityError("Cabecera con KDF invalido")
    if kdf.get("alg") == "raw":
        if kind != "raw":
            raise ClaveIncorrecta("El paquete se cifro con clave aleatoria y la configurada es una frase de paso")
        return material  # type: ignore[return-value]
    if kdf.get("alg") == "scrypt":
        if kind != "passphrase":
            raise ClaveIncorrecta("El paquete se cifro con frase de paso y la configurada es una clave aleatoria")
        try:
            n, r, p = (int(kdf.get(k, 0)) for k in ("n", "r", "p"))
            salt = base64.b64decode(str(kdf.get("salt", "")), validate=True)
        except (TypeError, ValueError) as exc:
            raise IntegrityError("Parametros scrypt ilegibles") from exc
        if not (2**14 <= n <= 2**20 and 1 <= r <= 16 and 1 <= p <= 4) or 128 * n * r > SCRYPT_MAXMEM // 2:
            raise IntegrityError("Parametros scrypt fuera de rango")
        if len(salt) < 16:
            raise IntegrityError("Sal scrypt demasiado corta")
        frase = str(material).encode("utf-8")
        ck = (hashlib.sha256(frase).digest(), salt, n, r, p)
        if ck not in _SCRYPT_CACHE:
            try:
                _SCRYPT_CACHE[ck] = hashlib.scrypt(frase, salt=salt, n=n, r=r, p=p, maxmem=SCRYPT_MAXMEM, dklen=32)
            except (ValueError, MemoryError) as exc:
                raise IntegrityError(f"scrypt fallo: {exc}") from exc
        return _SCRYPT_CACHE[ck]
    raise IntegrityError(f"KDF desconocido: {kdf.get('alg')!r}")


def encrypt_v2(data: bytes, key_str: str, header: dict) -> bytes:
    spec = parse_key(key_str)
    hdr = dict(header)
    hdr["fmt"] = FORMAT
    if spec[0] == "raw":
        hdr["kdf"] = {"alg": "raw"}
    else:
        hdr["kdf"] = {"alg": "scrypt", "salt": base64.b64encode(secrets.token_bytes(16)).decode("ascii"),
                      "n": SCRYPT_N, "r": SCRYPT_R, "p": SCRYPT_P}
    key = _derive(spec, hdr["kdf"])
    hb = json.dumps(hdr, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    aad = MAGIC_V2 + len(hb).to_bytes(4, "big") + hb
    nonce = secrets.token_bytes(12)
    return aad + nonce + _aesgcm(key).encrypt(nonce, data, aad)


def peek_header(blob: bytes) -> dict:
    """Lee la cabecera sin autenticar (solo para decidir como descifrar)."""
    if len(blob) < 8 or not blob.startswith(MAGIC_V2):
        raise IntegrityError("No es un paquete MEM2")
    n = int.from_bytes(blob[4:8], "big")
    if n <= 0 or n > MAX_HEADER or len(blob) < 8 + n + 12 + 16:
        raise IntegrityError("Cabecera MEM2 invalida")
    try:
        hdr = json.loads(blob[8:8 + n].decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise IntegrityError("Cabecera MEM2 ilegible") from exc
    if not isinstance(hdr, dict):
        raise IntegrityError("Cabecera MEM2 invalida")
    return hdr


def decrypt_v2(blob: bytes, key_str: str, expect: dict) -> tuple[dict, bytes]:
    """Descifra y comprueba que la cabecera autenticada coincide con lo esperado."""
    from cryptography.exceptions import InvalidTag  # type: ignore

    hdr = peek_header(blob)
    n = int.from_bytes(blob[4:8], "big")
    aad = blob[:8 + n]
    nonce, ct = blob[8 + n:8 + n + 12], blob[8 + n + 12:]
    try:
        key = _derive(parse_key(key_str), hdr.get("kdf") or {})
    except ConfigError as exc:
        raise IntegrityError(str(exc)) from exc
    try:
        data = _aesgcm(key).decrypt(nonce, ct, aad)
    except InvalidTag as exc:
        raise ClaveIncorrecta("Paquete manipulado o clave incorrecta") from exc
    if hdr.get("fmt") != FORMAT:
        raise IntegrityError(f"Formato de paquete no soportado: {hdr.get('fmt')}")
    for k, v in expect.items():
        if hdr.get(k) != v:
            raise IntegrityError(f"El paquete no corresponde a lo esperado ({k}: {hdr.get(k)!r} != {v!r})")
    return hdr, data


def decrypt_legacy_v1(blob: bytes, key_str: str) -> bytes:
    """Solo lectura del formato antiguo (AAD fijo y derivacion antigua de la clave)."""
    from cryptography.exceptions import InvalidTag  # type: ignore

    if len(blob) < 32 or not blob.startswith(MAGIC_V1):
        raise IntegrityError("No es un paquete MEM1")
    raw = key_str.strip()
    key = None
    try:
        dec = base64.urlsafe_b64decode(raw.encode("ascii"))
        if len(dec) == 32:
            key = dec
    except (ValueError, UnicodeEncodeError):
        pass
    if key is None:
        key = hashlib.sha256(raw.encode("utf-8")).digest()
    try:
        return _aesgcm(key).decrypt(blob[4:16], blob[16:], MAGIC_V1)
    except InvalidTag as exc:
        raise IntegrityError("Paquete antiguo manipulado o clave incorrecta") from exc
