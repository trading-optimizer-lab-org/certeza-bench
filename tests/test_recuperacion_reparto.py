"""F26 (24 palabras BIP-39) y F28 (reparto Shamir k-de-n sobre GF(256))."""
from __future__ import annotations

import hashlib
import itertools
import secrets
from collections import Counter
from pathlib import Path

import pytest

from nube import recuperacion as rec
from nube import reparto as rp

RAIZ = Path(__file__).resolve().parents[1]

# Vectores oficiales de 256 bits (trezor/python-mnemonic, vectors.json, lista inglesa).
VECTORES = [
    ("0000000000000000000000000000000000000000000000000000000000000000",
     "abandon abandon abandon abandon abandon abandon abandon abandon abandon abandon abandon abandon "
     "abandon abandon abandon abandon abandon abandon abandon abandon abandon abandon abandon art"),
    ("7f7f7f7f7f7f7f7f7f7f7f7f7f7f7f7f7f7f7f7f7f7f7f7f7f7f7f7f7f7f7f7f",
     "legal winner thank year wave sausage worth useful legal winner thank year wave sausage worth useful "
     "legal winner thank year wave sausage worth title"),
    ("8080808080808080808080808080808080808080808080808080808080808080",
     "letter advice cage absurd amount doctor acoustic avoid letter advice cage absurd amount doctor acoustic "
     "avoid letter advice cage absurd amount doctor acoustic bless"),
    ("ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff",
     "zoo zoo zoo zoo zoo zoo zoo zoo zoo zoo zoo zoo zoo zoo zoo zoo zoo zoo zoo zoo zoo zoo zoo vote"),
    ("68a79eaca2324873eacc50cb9c6eca8cc68ea5d936f98787c60c7ebc74e6ce7c",
     "hamster diagram private dutch cause delay private meat slide toddler razor book happy fancy gospel "
     "tennis maple dilemma loan word shrug inflict delay length"),
    ("9f6a2878b2520799a44ef18bc7df394e7061a224d2c33cd015b157d746869863",
     "panda eyebrow bullet gorilla call smoke muffin taste mesh discover soft ostrich alcohol speed nation "
     "flash devote level hobby quick inner drive ghost inside"),
    ("066dca1a2bb7e8a1db2832148ce9933eea0f3ac9548d793112d9a95c9407efad",
     "all hour make first leader extend hole alien behind guard gospel lava path output census museum "
     "junior mass reopen famous sing advance salt reform"),
    ("f585c11aec520db57dd353c69554b21a89b20fb0650966fa0a9d6f74fd989d8f",
     "void come effort suffer camp survey warrior heavy shoot primary clutch crush open amazing screen "
     "patrol group space point ten exist slush involve unfold"),
]


# ------------------------------------------------------------------ BIP-39
def test_lista_oficial_bip39_fijada_por_sha256():
    datos = (RAIZ / "nube" / "palabras_en.txt").read_bytes().replace(b"\r\n", b"\n")
    assert hashlib.sha256(datos).hexdigest() == \
        "2f5eed53a4727b4bf8880d8f3f199efc90e58503646d9ff8eff3a2ed3b24dbda"
    assert rec.HUELLA_LISTA == hashlib.sha256(datos).hexdigest()
    lista = rec.palabras()
    assert len(lista) == len(set(lista)) == 2048
    assert lista[0] == "abandon" and lista[-1] == "zoo" and lista == sorted(lista)


def test_licencia_mit_de_bitcoin_bips_citada():
    doc = rec.__doc__ or ""
    assert "MIT" in doc and "bitcoin/bips" in doc and "bip-0039/english.txt" in doc


@pytest.mark.parametrize("entropia,frase", VECTORES)
def test_vectores_oficiales_256_bits(entropia, frase):
    assert " ".join(rec.a_palabras(bytes.fromhex(entropia))) == frase
    assert rec.de_palabras(frase) == bytes.fromhex(entropia)


def test_ida_y_vuelta_10000_claves_aleatorias():
    for _ in range(10_000):
        clave = secrets.token_bytes(32)
        palabras = rec.a_palabras(clave)
        assert len(palabras) == 24
        assert rec.de_palabras(palabras) == clave


def test_admite_mayusculas_comas_y_numeracion():
    entropia, frase = VECTORES[4]
    numerada = "\n".join(f"{i}. {p.upper()}," for i, p in enumerate(frase.split(), 1))
    assert rec.de_palabras(numerada) == bytes.fromhex(entropia)


def test_rechaza_longitud_incorrecta():
    frase = VECTORES[4][1].split()
    with pytest.raises(rec.ErrorRecuperacion, match="24 palabras y hay 23"):
        rec.de_palabras(frase[:-1])
    with pytest.raises(rec.ErrorRecuperacion, match="y hay 25"):
        rec.de_palabras(frase + ["zoo"])
    with pytest.raises(rec.ErrorRecuperacion, match="32 bytes"):
        rec.a_palabras(b"\x00" * 16)


def test_rechaza_palabra_desconocida_sin_mostrar_la_frase():
    frase = VECTORES[4][1].split()
    frase[2] = "privado"
    with pytest.raises(rec.ErrorRecuperacion, match="posicion 3") as exc:
        rec.de_palabras(frase)
    assert "hamster" not in str(exc.value)


def test_rechaza_suma_de_control_invalida():
    frase = VECTORES[4][1].split()
    rechazos = 0
    for otra in ("zoo", "abandon", "ability", "able"):
        prueba = frase[:-1] + [otra]
        try:
            rec.de_palabras(prueba)
        except rec.ErrorRecuperacion as exc:
            assert "suma de control" in str(exc)
            rechazos += 1
    assert rechazos >= 3
    cambiadas = frase[:]
    cambiadas[0], cambiadas[1] = cambiadas[1], cambiadas[0]
    with pytest.raises(rec.ErrorRecuperacion, match="suma de control"):
        rec.de_palabras(cambiadas)


# ------------------------------------------------------------------ GF(256)
def test_cuerpo_gf256_con_polinomio_aes():
    assert rp.POLINOMIO == 0x11B and rp.GENERADOR == 0x03
    assert len(set(rp.EXP[:255])) == 255 and 0 not in rp.EXP[:255]
    assert rp.mul(0x57, 0x83) == 0xC1  # ejemplo de FIPS-197, seccion 4.2
    assert rp.mul(0x57, 0x13) == 0xFE
    for a in range(1, 256):
        assert rp.mul(a, rp.inv(a)) == 1


# ------------------------------------------------------------------ Shamir
def test_2_de_3_todas_las_parejas_reconstruyen_y_una_sola_no():
    clave = secrets.token_bytes(32)
    partes = rp.repartir(clave, 2, 3)
    assert len(partes) == 3
    for pareja in itertools.combinations(partes, 2):
        assert rp.reconstruir(list(pareja)) == clave
        assert rp.reconstruir(list(reversed(pareja))) == clave
    assert rp.reconstruir(partes) == clave
    for sola in partes:
        with pytest.raises(rp.ErrorReparto, match="Faltan partes: hay 1 y hacen falta 2 de 3"):
            rp.reconstruir([sola])


def test_3_de_5_cualquier_trio_reconstruye_y_dos_no():
    clave = secrets.token_bytes(32)
    partes = rp.repartir(clave, 3, 5)
    for r in (3, 4, 5):
        for grupo in itertools.combinations(partes, r):
            assert rp.reconstruir(list(grupo)) == clave
    for pareja in itertools.combinations(partes, 2):
        with pytest.raises(rp.ErrorReparto, match="Faltan partes"):
            rp.reconstruir(list(pareja))


def test_reparto_grande_3_de_255():
    clave = secrets.token_bytes(32)
    partes = rp.repartir(clave, 3, 255)
    assert rp.reconstruir([partes[0], partes[127], partes[254]]) == clave


def test_k_menos_1_partes_no_revelan_nada():
    """Una parte de un 2-de-3 encaja con cualquier clave: para cada candidata hay una recta que pasa por
    (0, candidata) y por la parte. Asi que la parte sola no descarta ninguna clave."""
    clave = secrets.token_bytes(32)
    x, y = 2, rp.leer_parte(rp.repartir(clave, 2, 3)[1])["datos"]
    for candidata in (bytes(32), b"\xff" * 32, secrets.token_bytes(32), clave):
        for pos in range(32):
            a1 = rp.mul(y[pos] ^ candidata[pos], rp.inv(x))
            assert rp.evaluar([candidata[pos], a1], x) == y[pos]
            assert rp.interpolar_en_cero([(x, y[pos]), (3, rp.evaluar([candidata[pos], a1], 3))]) == candidata[pos]


def test_partes_uniformes_con_clave_fija():
    """Con la misma clave, el primer byte de la parte 1 recorre los 256 valores de forma uniforme."""
    clave = bytes(32)
    cuenta = Counter(rp.leer_parte(rp.repartir(clave, 2, 3)[0])["datos"][0] for _ in range(5120))
    assert len(cuenta) == 256
    assert max(cuenta.values()) < 60 and min(cuenta.values()) > 2  # media 20


def test_detecta_parte_corrupta():
    partes = rp.repartir(secrets.token_bytes(32), 2, 3)
    campos = partes[0].split(":")
    campos[6] = ("0" if campos[6][0] != "0" else "1") + campos[6][1:]
    with pytest.raises(rp.ErrorReparto, match="corrupta"):
        rp.reconstruir([":".join(campos), partes[1]])


def test_detecta_parte_alterada_con_suma_recalculada():
    partes = rp.repartir(secrets.token_bytes(32), 2, 3)
    campos = partes[0].split(":")
    campos[6] = ("0" if campos[6][0] != "0" else "1") + campos[6][1:]
    cuerpo = ":".join(campos[:7])
    alterada = f"{cuerpo}:{hashlib.sha256(cuerpo.encode()).hexdigest()[:8]}"
    with pytest.raises(rp.ErrorReparto, match="alterada"):
        rp.reconstruir([alterada, partes[1]])


def test_detecta_parte_duplicada():
    partes = rp.repartir(secrets.token_bytes(32), 2, 3)
    with pytest.raises(rp.ErrorReparto, match="repetida: el indice 1"):
        rp.reconstruir([partes[0], partes[0]])


def test_detecta_partes_de_repartos_distintos():
    clave = secrets.token_bytes(32)
    a, b = rp.repartir(clave, 2, 3), rp.repartir(clave, 2, 3)
    with pytest.raises(rp.ErrorReparto, match="repartos distintos"):
        rp.reconstruir([a[0], b[1]])
    otra = rp.repartir(secrets.token_bytes(32), 2, 3)
    with pytest.raises(rp.ErrorReparto, match="repartos distintos"):
        rp.reconstruir([a[0], otra[1]])


def test_parte_dentro_de_un_archivo_con_texto():
    clave = secrets.token_bytes(32)
    partes = rp.repartir(clave, 2, 3)
    textos = [f"PARTE {i}\n\nSola no sirve.\n\n{p}\n" for i, p in enumerate(partes, 1)]
    assert rp.reconstruir(textos[1:]) == clave
    with pytest.raises(rp.ErrorReparto, match="mas de una parte"):
        rp.leer_parte(partes[0] + "\n" + partes[1])
    with pytest.raises(rp.ErrorReparto, match="No hay una parte"):
        rp.leer_parte("nada por aqui")


@pytest.mark.parametrize("k,n", [(1, 3), (4, 3), (2, 256), (0, 0)])
def test_umbral_fuera_de_rango(k, n):
    with pytest.raises(rp.ErrorReparto, match="Umbral no valido"):
        rp.repartir(secrets.token_bytes(32), k, n)


def test_azar_criptografico_y_sin_dependencias():
    for nombre in ("reparto.py", "recuperacion.py"):
        fuente = (RAIZ / "nube" / nombre).read_text(encoding="utf-8")
        assert "import random" not in fuente and "from random" not in fuente
    assert "secrets.randbelow(256)" in (RAIZ / "nube" / "reparto.py").read_text(encoding="utf-8")
