"""Cifrado E2EE AES-256-GCM de los paquetes de memoria (contrato: docs/politica-cripto.md).

Formato MEM3 (lo crea la migracion; cifrado envolvente):
    b"MEM3" | longitud de cabecera (4 bytes) | cabecera JSON | por cada bloque: nonce (12) | cifrado + tag
La cabecera lleva `fmt: 3`, `key_id` (identificador de la clave de datos) y la lista `bloques`
(id, key_id y longitud). Cada bloque se cifra con su clave de datos y AAD = prefijo + b"\\0" + id: el
bloque `comun` va con la clave activa y cada bloque `cliente-<key_id>` con la clave de su cliente (borrado
criptografico por cliente: destruir esa clave deja ilegible su bloque en todas las revisiones). Las claves
de datos viven en el llavero de la boveda, cifrado con la clave maestra:
    b"MEMK" | longitud | cabecera JSON (fmt, tipo, epoca, kek_id, kdf) | nonce | llavero JSON cifrado
Rotar la clave maestra solo vuelve a cifrar el llavero. El llavero guarda tambien la clave heredada de
MEM2 (`mem2`), con la que se sigue leyendo el historico MEM2 y MEM1. Campos de cliente del llavero:
`clientes` (carpeta -> key_id), `borradas` (key_id destruidos: su bloque se omite al leer) y
`clientes_borrados` (huellas de las carpetas borradas: no se vuelven a subir por error).

Formato MEM2:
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
from comandos import i18n

MAGIC_V1 = b"MEM1"
MAGIC_V2 = b"MEM2"
MAGIC_V3 = b"MEM3"
MAGIC_LLAVERO = b"MEMK"
FORMAT = 2
FORMAT_V3 = 3
LLAVERO_VERSION = 1
SCRYPT_N, SCRYPT_R, SCRYPT_P = 2**17, 8, 1  # ~128 MB y ~0,5 s por paquete: caro para ataques de diccionario
SCRYPT_MAXMEM = 256 * 1024 * 1024
MAX_HEADER = 64 * 1024


class IntegrityError(ValueError):
    pass


class ClaveIncorrecta(IntegrityError):
    """El cifrado no autentica: clave distinta a la usada al subir, o paquete manipulado."""


class LlaveroIlegible(ClaveIncorrecta):
    """La clave maestra de este equipo no abre el llavero de la boveda (p. ej. se roto en otro equipo)."""


class ClaveDesconocida(IntegrityError):
    """El paquete MEM3 usa una clave de datos que no esta en el llavero cargado."""


class Retroceso(IntegrityError):
    """Paquete MEM2 posterior al paso a MEM3, o intento de escribir MEM2 en una boveda que ya es MEM3."""


# Claves scrypt ya derivadas en este proceso: (huella de la frase, sal, n, r, p) -> clave. Descifrar
# varias veces la misma revision (rondas, restaurar) no repite los ~0,5 s de scrypt. La clave
# aleatoria de 32 bytes (la que genera certeza) es la recomendada: no necesita scrypt.
_SCRYPT_CACHE: dict[tuple, bytes] = {}


def _aesgcm(key: bytes):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM  # type: ignore

    return AESGCM(key)


def _derive(spec: tuple[str, bytes | str], kdf) -> bytes:
    """Deriva la clave. Cualquier cabecera malformada termina en IntegrityError (nunca en otro error)."""
    kind, material = spec
    if not isinstance(kdf, dict):
        raise IntegrityError(i18n.t("nube.lib.cripto_kdf_invalido"))
    if kdf.get("alg") == "raw":
        if kind != "raw":
            raise ClaveIncorrecta(i18n.t("nube.lib.cripto_clave_vs_frase"))
        return material  # type: ignore[return-value]
    if kdf.get("alg") == "scrypt":
        if kind != "passphrase":
            raise ClaveIncorrecta(i18n.t("nube.lib.cripto_frase_vs_clave"))
        try:
            n, r, p = (int(kdf.get(k, 0)) for k in ("n", "r", "p"))
            salt = base64.b64decode(str(kdf.get("salt", "")), validate=True)
        except (TypeError, ValueError) as exc:
            raise IntegrityError(i18n.t("nube.lib.cripto_scrypt_ilegible")) from exc
        if not (2**14 <= n <= 2**20 and 1 <= r <= 16 and 1 <= p <= 4) or 128 * n * r > SCRYPT_MAXMEM // 2:
            raise IntegrityError(i18n.t("nube.lib.cripto_scrypt_rango"))
        if len(salt) < 16:
            raise IntegrityError(i18n.t("nube.lib.cripto_scrypt_sal"))
        frase = str(material).encode("utf-8")
        ck = (hashlib.sha256(frase).digest(), salt, n, r, p)
        if ck not in _SCRYPT_CACHE:
            try:
                _SCRYPT_CACHE[ck] = hashlib.scrypt(frase, salt=salt, n=n, r=r, p=p, maxmem=SCRYPT_MAXMEM, dklen=32)
            except (ValueError, MemoryError) as exc:
                raise IntegrityError(i18n.t("nube.lib.cripto_scrypt_fallo", exc=exc)) from exc
        return _SCRYPT_CACHE[ck]
    raise IntegrityError(i18n.t("nube.lib.cripto_kdf_desconocido", alg=kdf.get('alg')))


def encrypt_v2(data: bytes, key_str: str, header: dict) -> bytes:
    spec = parse_key(key_str)
    hdr = dict(header)
    hdr["fmt"] = FORMAT
    hdr["kdf"] = _kdf_nuevo(spec)
    key = _derive(spec, hdr["kdf"])
    hb = _json(hdr)
    aad = MAGIC_V2 + len(hb).to_bytes(4, "big") + hb
    nonce = secrets.token_bytes(12)
    return aad + nonce + _aesgcm(key).encrypt(nonce, data, aad)


def _cabecera(blob: bytes, magic: bytes) -> tuple[dict, int]:
    """(cabecera sin autenticar, posicion donde acaba). Cualquier fallo es IntegrityError."""
    nombre = magic.decode("ascii")
    if len(blob) < 8 or not blob.startswith(magic):
        raise IntegrityError(i18n.t("nube.lib.cripto_no_es_paquete", nombre=nombre))
    n = int.from_bytes(blob[4:8], "big")
    if n <= 0 or n > MAX_HEADER or len(blob) < 8 + n + 12 + 16:
        raise IntegrityError(i18n.t("nube.lib.cripto_cabecera_invalida", nombre=nombre))
    try:
        hdr = json.loads(blob[8:8 + n].decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise IntegrityError(i18n.t("nube.lib.cripto_cabecera_ilegible", nombre=nombre)) from exc
    if not isinstance(hdr, dict):
        raise IntegrityError(i18n.t("nube.lib.cripto_cabecera_invalida", nombre=nombre))
    return hdr, 8 + n


def _json(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def formato(blob: bytes) -> int:
    """1, 2 o 3 segun la cabecera magica. Un formato desconocido (uno futuro) falla cerrado."""
    for n, magic in ((1, MAGIC_V1), (2, MAGIC_V2), (3, MAGIC_V3)):
        if blob[:4] == magic:
            return n
    raise IntegrityError(i18n.t("nube.lib.cripto_formato_desconocido"))


def peek_header(blob: bytes) -> dict:
    """Lee la cabecera de un MEM2 o MEM3 sin autenticar (solo para decidir como descifrar)."""
    return _cabecera(blob, MAGIC_V3 if blob[:4] == MAGIC_V3 else MAGIC_V2)[0]


def decrypt_v2(blob: bytes, key_str: str, expect: dict) -> tuple[dict, bytes]:
    """Descifra y comprueba que la cabecera autenticada coincide con lo esperado."""
    from cryptography.exceptions import InvalidTag  # type: ignore

    hdr = _cabecera(blob, MAGIC_V2)[0]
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
        raise ClaveIncorrecta(i18n.t("nube.lib.cripto_manipulado")) from exc
    if hdr.get("fmt") != FORMAT:
        raise IntegrityError(i18n.t("nube.lib.cripto_formato_no_soportado", fmt=hdr.get('fmt')))
    for k, v in expect.items():
        if hdr.get(k) != v:
            raise IntegrityError(i18n.t("nube.lib.cripto_no_corresponde", campo=k, valor=hdr.get(k), esperado=v))
    return hdr, data


def decrypt_legacy_v1(blob: bytes, key_str: str) -> bytes:
    """Solo lectura del formato antiguo (AAD fijo y derivacion antigua de la clave)."""
    from cryptography.exceptions import InvalidTag  # type: ignore

    if len(blob) < 32 or not blob.startswith(MAGIC_V1):
        raise IntegrityError(i18n.t("nube.lib.cripto_no_mem1"))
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
        raise IntegrityError(i18n.t("nube.lib.cripto_antiguo_manipulado")) from exc


# ---------------------------------------------------------------------
# MEM3: llavero (claves de datos cifradas con la clave maestra) y paquetes por bloques
# ---------------------------------------------------------------------
def key_id(key: bytes) -> str:
    """Identificador publico de una clave de 32 bytes (no permite recuperarla)."""
    return hashlib.sha256(b"certeza-key-id\x00" + key).hexdigest()[:16]


def nuevo_llavero(clave_mem2: str) -> dict:
    """Llavero de la epoca 1: una clave de datos nueva y la clave MEM2 heredada (para leer el historico)."""
    dek = secrets.token_bytes(32)
    kid = key_id(dek)
    return {"version": LLAVERO_VERSION, "epoca": 1, "activa": kid,
            "deks": {kid: base64.b64encode(dek).decode("ascii")}, "mem2": clave_mem2, "fmt_min": FORMAT_V3}


def _validar_llavero(ll) -> dict:
    if not isinstance(ll, dict) or ll.get("version") != LLAVERO_VERSION:
        raise IntegrityError(i18n.t("nube.lib.cripto_llavero_version"))
    deks = ll.get("deks")
    if not isinstance(deks, dict) or ll.get("activa") not in deks:
        raise IntegrityError(i18n.t("nube.lib.cripto_llavero_sin_activa"))
    for kid, v in deks.items():
        try:
            k = base64.b64decode(str(v), validate=True)
        except ValueError as exc:
            raise IntegrityError(i18n.t("nube.lib.cripto_llavero_clave_ilegible")) from exc
        if len(k) != 32 or key_id(k) != kid:
            raise IntegrityError(i18n.t("nube.lib.cripto_llavero_clave_danada"))
    if not isinstance(ll.get("epoca"), int) or ll["epoca"] < 1 or not isinstance(ll.get("mem2"), (str, type(None))):
        raise IntegrityError(i18n.t("nube.lib.cripto_llavero_campos"))
    clientes = ll.get("clientes", {})
    if not isinstance(clientes, dict) or not all(isinstance(k, str) and v in deks for k, v in clientes.items()):
        raise IntegrityError(i18n.t("nube.lib.cripto_llavero_claves_cliente"))
    for campo in ("borradas", "clientes_borrados"):
        v = ll.get(campo, [])
        if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
            raise IntegrityError(i18n.t("nube.lib.cripto_llavero_borrados"))
    if set(ll.get("borradas", [])) & set(deks):
        raise IntegrityError(i18n.t("nube.lib.cripto_llavero_borrada_presente"))
    return ll


def _kdf_nuevo(spec: tuple[str, bytes | str]) -> dict:
    if spec[0] == "raw":
        return {"alg": "raw"}
    return {"alg": "scrypt", "salt": base64.b64encode(secrets.token_bytes(16)).decode("ascii"),
            "n": SCRYPT_N, "r": SCRYPT_R, "p": SCRYPT_P}


def sellar_llavero(llavero: dict, clave_maestra: str) -> bytes:
    _validar_llavero(llavero)
    spec = parse_key(clave_maestra)
    hdr = {"fmt": FORMAT_V3, "tipo": "llavero", "epoca": llavero["epoca"], "kdf": _kdf_nuevo(spec)}
    kek = _derive(spec, hdr["kdf"])
    hdr["kek_id"] = key_id(kek)
    hb = _json(hdr)
    aad = MAGIC_LLAVERO + len(hb).to_bytes(4, "big") + hb
    nonce = secrets.token_bytes(12)
    return aad + nonce + _aesgcm(kek).encrypt(nonce, _json(llavero), aad)


def abrir_llavero(blob: bytes, claves: list[str]) -> dict:
    """Abre el llavero con la primera clave maestra que autentique (la configurada y, durante una rotacion,
    las de su diario). Si ninguna lo abre: LlaveroIlegible, sin tocar nada."""
    from cryptography.exceptions import InvalidTag  # type: ignore

    hdr, pos = _cabecera(blob, MAGIC_LLAVERO)
    if hdr.get("fmt") != FORMAT_V3 or hdr.get("tipo") != "llavero":
        raise IntegrityError(i18n.t("nube.lib.cripto_llavero_cabecera"))
    aad, nonce, ct = blob[:pos], blob[pos:pos + 12], blob[pos + 12:]
    for clave in dict.fromkeys(c for c in claves if c):
        try:
            kek = _derive(parse_key(clave), hdr.get("kdf"))
            data = _aesgcm(kek).decrypt(nonce, ct, aad)
        except (ConfigError, ClaveIncorrecta, InvalidTag):
            continue
        try:
            ll = json.loads(data.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise IntegrityError(i18n.t("nube.lib.cripto_llavero_ilegible")) from exc
        _validar_llavero(ll)
        if ll["epoca"] != hdr.get("epoca"):
            raise IntegrityError(i18n.t("nube.lib.cripto_llavero_epoca"))
        return ll
    raise LlaveroIlegible(
        i18n.t("nube.lib.cripto_llavero_no_abre", epoca=hdr.get('epoca')))


def _dek(llavero: dict, kid) -> bytes:
    v = (llavero.get("deks") or {}).get(kid) if isinstance(kid, str) else None
    if v is None:
        raise ClaveDesconocida(i18n.t("nube.lib.cripto_clave_no_en_llavero", kid=kid, epoca=llavero.get('epoca')))
    return base64.b64decode(v)


def encrypt_v3(bloques: dict[str, bytes], llavero: dict, header: dict,
               claves_bloque: dict[str, str] | None = None) -> bytes:
    """Paquete MEM3: cada bloque con la clave de datos que diga `claves_bloque` (bloque -> key_id, para los
    de cliente) y, si no esta, con la clave activa del llavero."""
    kid = llavero["activa"]
    kids = {bid: (claves_bloque or {}).get(bid, kid) for bid in bloques}
    claves = {k: _dek(llavero, k) for k in set(kids.values())}
    hdr = dict(header)
    hdr["fmt"] = FORMAT_V3
    hdr["key_id"] = kid
    orden = sorted(bloques)
    hdr["bloques"] = [{"id": bid, "key_id": kids[bid], "n": len(bloques[bid]) + 16} for bid in orden]
    hb = _json(hdr)
    prefijo = MAGIC_V3 + len(hb).to_bytes(4, "big") + hb
    out = [prefijo]
    for bid in orden:
        nonce = secrets.token_bytes(12)
        aad = prefijo + b"\0" + bid.encode("utf-8")
        out += [nonce, _aesgcm(claves[kids[bid]]).encrypt(nonce, bloques[bid], aad)]
    return b"".join(out)


def decrypt_v3(blob: bytes, llavero: dict, expect: dict) -> tuple[dict, dict[str, bytes]]:
    """(cabecera autenticada, bloque -> bytes). La cabecera va en el AAD de todos los bloques.
    Un bloque de cliente cuya clave se destruyo (esta en `borradas` del llavero) ya no se puede leer: se omite
    y su id queda en `hdr["_omitidos"]`. Quitar un bloque del paquete no es posible: la lista va en el AAD."""
    from cryptography.exceptions import InvalidTag  # type: ignore

    hdr, pos = _cabecera(blob, MAGIC_V3)
    prefijo = blob[:pos]
    bloques = hdr.get("bloques")
    if hdr.get("fmt") != FORMAT_V3 or not isinstance(bloques, list) or not 1 <= len(bloques) <= 64:
        raise IntegrityError(i18n.t("nube.lib.cripto_mem3_cabecera"))
    out: dict[str, bytes] = {}
    vistos: set[str] = set()
    omitidos: list[str] = []
    borradas = set(llavero.get("borradas") or [])
    for b in bloques:
        if (not isinstance(b, dict) or not isinstance(b.get("id"), str) or type(b.get("n")) is not int
                or b["n"] < 16 or b["id"] in vistos):
            raise IntegrityError(i18n.t("nube.lib.cripto_mem3_lista_bloques"))
        vistos.add(b["id"])
        nonce, ct = blob[pos:pos + 12], blob[pos + 12:pos + 12 + b["n"]]
        pos += 12 + b["n"]
        if len(ct) != b["n"]:
            raise IntegrityError(i18n.t("nube.lib.cripto_mem3_truncado"))
        if b["id"].startswith("cliente-") and b.get("key_id") in borradas:
            omitidos.append(b["id"])
            continue
        try:
            out[b["id"]] = _aesgcm(_dek(llavero, b.get("key_id"))).decrypt(
                nonce, ct, prefijo + b"\0" + b["id"].encode("utf-8"))
        except InvalidTag as exc:
            raise ClaveIncorrecta(i18n.t("nube.lib.cripto_mem3_manipulado")) from exc
    if pos != len(blob):
        raise IntegrityError(i18n.t("nube.lib.cripto_mem3_sobrantes"))
    for k, v in expect.items():
        if hdr.get(k) != v:
            raise IntegrityError(i18n.t("nube.lib.cripto_no_corresponde", campo=k, valor=hdr.get(k), esperado=v))
    if omitidos:
        hdr["_omitidos"] = omitidos
    return hdr, out
