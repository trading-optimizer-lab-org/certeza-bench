"""Reparto de la clave maestra en partes Shamir k-de-n sobre GF(256). Solo biblioteca estandar.

Cada byte del secreto es el termino independiente de un polinomio de grado k-1 con coeficientes al
azar (`secrets`, nunca `random`). La parte x es el polinomio evaluado en x (1..n). Con k partes la
interpolacion de Lagrange en 0 devuelve el secreto exacto; con k-1 partes cualquier secreto es igual
de compatible con lo visto (por cada secreto candidato hay un unico polinomio que pasa por esas k-1
partes), asi que no revelan nada.

Cuerpo: GF(2^8) con el polinomio irreducible de AES, x^8 + x^4 + x^3 + x + 1 (0x11b), y el generador
0x03 para las tablas de logaritmos.

Formato de una parte (una sola linea de texto):
    certeza-parte-1:<k>:<n>:<x>:<grupo>:<verif>:<datos>:<suma>
- grupo: 8 bytes al azar comunes a las n partes de un mismo reparto (detecta mezclar repartos).
- verif: HMAC-SHA256(secreto, "certeza-reparto-1" + grupo)[:8]; comprueba que lo reconstruido es la
  clave original (detecta una parte alterada aunque su suma este bien recalculada).
- datos: los bytes de la parte en hexadecimal.
- suma: SHA-256 de todo lo anterior, 4 bytes; detecta una parte corrupta antes de usarla.
Este modulo nunca imprime nada.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
from comandos import i18n

PREFIJO = "certeza-parte-1"
POLINOMIO = 0x11B
GENERADOR = 0x03


class ErrorReparto(ValueError):
    """Parte o parametros no validos. El mensaje nunca incluye el secreto ni los datos de una parte."""


def _tablas() -> tuple[list[int], list[int]]:
    exp, log = [0] * 510, [0] * 256
    v = 1
    for i in range(255):
        exp[i] = v
        log[v] = i
        # v * 3 = v * 2 xor v, reduciendo por 0x11b
        doble = v << 1
        if doble & 0x100:
            doble ^= POLINOMIO
        v = doble ^ v
    for i in range(255, 510):
        exp[i] = exp[i - 255]
    return exp, log


EXP, LOG = _tablas()


def mul(a: int, b: int) -> int:
    if a == 0 or b == 0:
        return 0
    return EXP[LOG[a] + LOG[b]]


def inv(a: int) -> int:
    if a == 0:
        raise ZeroDivisionError(i18n.t("nube.lib.reparto_sin_inverso"))
    return EXP[255 - LOG[a]]


def evaluar(coefs: list[int], x: int) -> int:
    """Horner: coefs[0] + coefs[1]*x + ... en GF(256)."""
    y = 0
    for c in reversed(coefs):
        y = mul(y, x) ^ c
    return y


def interpolar_en_cero(puntos: list[tuple[int, int]]) -> int:
    """Lagrange en x=0. En GF(2^8) restar es xor: (0 - xj) = xj."""
    total = 0
    for i, (xi, yi) in enumerate(puntos):
        num, den = 1, 1
        for j, (xj, _) in enumerate(puntos):
            if i != j:
                num = mul(num, xj)
                den = mul(den, xi ^ xj)
        total ^= mul(yi, mul(num, inv(den)))
    return total


def _verif(secreto: bytes, grupo: bytes) -> str:
    return hmac.new(secreto, PREFIJO.encode("ascii") + grupo, hashlib.sha256).digest()[:8].hex()


def _suma(cuerpo: str) -> str:
    return hashlib.sha256(cuerpo.encode("ascii")).hexdigest()[:8]


def repartir(secreto: bytes, k: int = 2, n: int = 3) -> list[str]:
    """n partes; cualesquiera k reconstruyen el secreto. 2 <= k <= n <= 255."""
    if not isinstance(secreto, (bytes, bytearray)) or not 1 <= len(secreto) <= 1024:
        raise ErrorReparto(i18n.t("nube.lib.reparto_secreto_tamano"))
    if not (isinstance(k, int) and isinstance(n, int) and 2 <= k <= n <= 255):
        raise ErrorReparto(i18n.t("nube.lib.reparto_umbral", k=k, n=n))
    secreto = bytes(secreto)
    grupo = secrets.token_bytes(8)
    ys = [bytearray(len(secreto)) for _ in range(n)]
    for pos, byte in enumerate(secreto):
        coefs = [byte] + [secrets.randbelow(256) for _ in range(k - 1)]
        for x in range(1, n + 1):
            ys[x - 1][pos] = evaluar(coefs, x)
    verif = _verif(secreto, grupo)
    partes = []
    for x in range(1, n + 1):
        cuerpo = f"{PREFIJO}:{k}:{n}:{x}:{grupo.hex()}:{verif}:{bytes(ys[x - 1]).hex()}"
        partes.append(f"{cuerpo}:{_suma(cuerpo)}")
    return partes


def leer_parte(texto: str) -> dict:
    """Busca y valida la linea de la parte dentro de un texto (por ejemplo, el archivo entero)."""
    lineas = [ln.strip() for ln in texto.splitlines() if ln.strip().startswith(PREFIJO + ":")]
    if len(lineas) != 1:
        raise ErrorReparto(i18n.t("nube.lib.reparto_sin_parte") if not lineas
                           else i18n.t("nube.lib.reparto_varias_partes"))
    campos = lineas[0].split(":")
    if len(campos) != 8:
        raise ErrorReparto(i18n.t("nube.lib.reparto_campos"))
    cuerpo, suma = ":".join(campos[:7]), campos[7]
    if not hmac.compare_digest(_suma(cuerpo), suma.lower()):
        raise ErrorReparto(i18n.t("nube.lib.reparto_corrupta"))
    try:
        k, n, x = int(campos[1]), int(campos[2]), int(campos[3])
        grupo, datos = bytes.fromhex(campos[4]), bytes.fromhex(campos[6])
        bytes.fromhex(campos[5])
    except ValueError as exc:
        raise ErrorReparto(i18n.t("nube.lib.reparto_campos_ilegibles")) from exc
    if not (2 <= k <= n <= 255 and 1 <= x <= n) or len(grupo) != 8 or not datos:
        raise ErrorReparto(i18n.t("nube.lib.reparto_rango"))
    return {"k": k, "n": n, "x": x, "grupo": campos[4], "verif": campos[5].lower(), "datos": datos}


def reconstruir(textos: list[str]) -> bytes:
    """Reune k o mas partes del mismo reparto y devuelve el secreto exacto."""
    partes = [leer_parte(t) for t in textos]
    if not partes:
        raise ErrorReparto(i18n.t("nube.lib.reparto_ninguna"))
    primera = partes[0]
    for p in partes[1:]:
        if (p["k"], p["n"], p["grupo"], p["verif"]) != (primera["k"], primera["n"], primera["grupo"], primera["verif"]):
            raise ErrorReparto(i18n.t("nube.lib.reparto_distintos"))
        if len(p["datos"]) != len(primera["datos"]):
            raise ErrorReparto(i18n.t("nube.lib.reparto_longitudes"))
    xs = [p["x"] for p in partes]
    repetidas = sorted({x for x in xs if xs.count(x) > 1})
    if repetidas:
        raise ErrorReparto(i18n.t("nube.lib.reparto_repetida") + ", ".join(map(str, repetidas)) + i18n.t("nube.lib.reparto_repetida_fin"))
    if len(partes) < primera["k"]:
        raise ErrorReparto(i18n.t("nube.lib.reparto_faltan", hay=len(partes), hacen=primera['k'], de=primera['n']))
    secreto = bytes(interpolar_en_cero([(p["x"], p["datos"][pos]) for p in partes])
                    for pos in range(len(primera["datos"])))
    if not hmac.compare_digest(_verif(secreto, bytes.fromhex(primera["grupo"])), primera["verif"]):
        raise ErrorReparto(i18n.t("nube.lib.reparto_clave_alterada"))
    return secreto
