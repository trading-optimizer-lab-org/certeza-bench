# =====================================================================
# PRIVACIDAD Y DATOS PERSONALES (fuente unica de los detectores de PII)
# =====================================================================
"""Fuente unica de los detectores de datos personales: DNI, NIE, CIF, IBAN, tarjetas, telefonos y correos.

Los usan la ingesta (ingesta/limpieza.py), que tapa los datos, y el lint (motor/mantenimiento.py), que en los
perfiles regulados retiene la subida a la nube. Las cifras con digito de control (DNI, NIE, CIF, IBAN y tarjeta)
solo cuentan si el digito cuadra. Los avisos dan archivo y linea, nunca el dato.

Prefijo reservado: todo nombre de nivel superior de este modulo empieza por `privacidad_`, `_privacidad_` o
`PRIVACIDAD_`. Todo motor/ se ensambla en un solo archivo y ensamblar_mem.py rechaza los nombres repetidos
entre modulos. Este modulo no usa los imports de _cabecera.py: ingesta/limpieza.py lo importa solo, por eso
importa `re` con un nombre propio.
"""
import re as _privacidad_re


class _PrivacidadLRE:
    __slots__ = ("_p", "_f", "_r")

    def __init__(self, p: str, f: int = 0):
        self._p, self._f, self._r = p, f, None

    def _g(self):
        if self._r is None:
            self._r = _privacidad_re.compile(self._p, self._f)
        return self._r

    def search(self, *a, **k): return self._g().search(*a, **k)
    def match(self, *a, **k): return self._g().match(*a, **k)
    def fullmatch(self, *a, **k): return self._g().fullmatch(*a, **k)
    def findall(self, *a, **k): return self._g().findall(*a, **k)
    def finditer(self, *a, **k): return self._g().finditer(*a, **k)
    def sub(self, *a, **k): return self._g().sub(*a, **k)


# Perfiles con datos de clientes o de terceros: ahi un dato personal en la memoria retiene la subida a la nube.
PRIVACIDAD_PERFILES_REGULADOS = frozenset({"despacho", "consultoria"})
PRIVACIDAD_LETRAS_DNI = "TRWAGMYFPDXBNJZSQVHLCKE"
# Dominios de ejemplo (RFC 2606): no son personas reales, no cuentan como correo personal en el lint.
PRIVACIDAD_DOMINIOS_RESERVADOS = ("example.com", "example.org", "example.net")
PRIVACIDAD_TLD_RESERVADOS = frozenset({"example", "test", "invalid", "localhost"})

PRIVACIDAD_TARJETA = _PrivacidadLRE(r"(?<![\w\[-])(?:\d[ -]?){12,18}\d(?![\w-])")
PRIVACIDAD_IBAN = _PrivacidadLRE(
    r"(?<![\w\[])[A-Z]{2}\d{2}(?:[ -]?[A-Z0-9]{4}){2,7}(?:[ -]?[A-Z0-9]{1,3})?(?![\w])", _privacidad_re.I)
PRIVACIDAD_DNI = _PrivacidadLRE(r"(?<![\w\[])(\d{8})[ -]?([A-Za-z])(?![\w])")
PRIVACIDAD_NIE = _PrivacidadLRE(r"(?<![\w\[])([XYZxyz])[ -]?(\d{7})[ -]?([A-Za-z])(?![\w])")
PRIVACIDAD_CIF = _PrivacidadLRE(r"(?<![\w\[])([ABCDEFGHJNPQRSUVW])[ -]?(\d{7})[ -]?([0-9A-J])(?![\w])")
PRIVACIDAD_EMAIL = _PrivacidadLRE(
    r"(?<![\w.+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
PRIVACIDAD_TELEFONO = _PrivacidadLRE(
    r"(?<![\w+\[])(?:(?:\+|00)\d{2,3}[ .-]?(?:\d[ .-]?){6,11}\d|[6-9](?:[ .-]?\d){8})(?![\w])")


def privacidad_luhn(numero):
    ds = [int(c) for c in numero][::-1]
    total = 0
    for i, d in enumerate(ds):
        if i % 2:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return total % 10 == 0


def privacidad_tarjeta_valida(texto):
    digitos = _privacidad_re.sub(r"\D", "", texto)
    return 13 <= len(digitos) <= 19 and privacidad_luhn(digitos)


def privacidad_iban_valido(iban):
    s = _privacidad_re.sub(r"[\s-]", "", iban).upper()
    if not _privacidad_re.fullmatch(r"[A-Z]{2}\d{2}[A-Z0-9]{11,30}", s):
        return False
    mov = s[4:] + s[:4]
    num = "".join(str(int(c, 36)) for c in mov)
    return int(num) % 97 == 1


def privacidad_dni_valido(numero, letra):
    return PRIVACIDAD_LETRAS_DNI[int(numero) % 23] == letra.upper()


def privacidad_nie_valido(prefijo, numero, letra):
    return privacidad_dni_valido(str("XYZ".index(prefijo.upper())) + numero, letra)


def privacidad_cif_valido(cif):
    s = cif.upper()
    if not _privacidad_re.fullmatch(r"[ABCDEFGHJNPQRSUVW]\d{7}[0-9A-J]", s):
        return False
    total = 0
    for i, d in enumerate(int(c) for c in s[1:8]):
        if i % 2 == 0:  # 1.a, 3.a, 5.a y 7.a cifras: se doblan y se suman sus cifras
            d *= 2
            total += d // 10 + d % 10
        else:
            total += d
    control = (10 - total % 10) % 10
    return s[8] in (str(control), "JABCDEFGHI"[control])  # digito, o letra en los CIF que la usan


def privacidad_dominio_reservado(correo):
    dominio = correo.rsplit("@", 1)[-1].lower()
    if dominio.rsplit(".", 1)[-1] in PRIVACIDAD_TLD_RESERVADOS:
        return True
    return any(dominio == d or dominio.endswith("." + d) for d in PRIVACIDAD_DOMINIOS_RESERVADOS)


def privacidad_leer_texto(datos):
    """Texto de un archivo: UTF-16 con BOM (LE o BE), UTF-8 con o sin BOM. Lo que no se decodifica se sustituye
    y el archivo se escanea igual."""
    if datos[:2] == b"\xff\xfe":
        return datos[2:].decode("utf-16-le", errors="replace")
    if datos[:2] == b"\xfe\xff":
        return datos[2:].decode("utf-16-be", errors="replace")
    return datos.decode("utf-8-sig", errors="replace")


def privacidad_hallazgos(texto):
    """(linea, tipo) de cada dato personal valido en `texto`. Solo devuelve el tipo, nunca el valor."""
    hallazgos = set()
    for n, linea in enumerate(texto.splitlines(), 1):
        for m in PRIVACIDAD_DNI.finditer(linea):
            if privacidad_dni_valido(m.group(1), m.group(2)):
                hallazgos.add((n, "DNI"))
        for m in PRIVACIDAD_NIE.finditer(linea):
            if privacidad_nie_valido(m.group(1), m.group(2), m.group(3)):
                hallazgos.add((n, "NIE"))
        for m in PRIVACIDAD_CIF.finditer(linea):
            if privacidad_cif_valido(m.group(0)):
                hallazgos.add((n, "CIF"))
        for m in PRIVACIDAD_IBAN.finditer(linea):
            if privacidad_iban_valido(m.group(0)):
                hallazgos.add((n, "IBAN"))
        for m in PRIVACIDAD_TARJETA.finditer(linea):
            if privacidad_tarjeta_valida(m.group(0)):
                hallazgos.add((n, "tarjeta"))
        if PRIVACIDAD_TELEFONO.search(linea):
            hallazgos.add((n, "telefono"))
        for m in PRIVACIDAD_EMAIL.finditer(linea):
            if not privacidad_dominio_reservado(m.group(0)):
                hallazgos.add((n, "email"))
    return sorted(hallazgos)


def privacidad_avisos(archivos, cfg):
    """Avisos de datos personales que retienen la subida en un perfil regulado; vacio en el resto de perfiles.
    `archivos` lleva (ruta relativa, ruta o bytes ya leidos), igual que scan_secrets."""
    if str(cfg.get("perfil", "")).strip().lower() not in PRIVACIDAD_PERFILES_REGULADOS:
        return []
    avisos = []
    for rel, src in archivos:
        if isinstance(src, bytes):
            datos = src
        else:
            try:
                with open(src, "rb") as f:
                    datos = f.read()
            except OSError:
                continue
        for n, tipo in privacidad_hallazgos(privacidad_leer_texto(datos)):
            avisos.append(f"{rel}:{n} posible dato personal ({tipo}): la subida a la nube queda retenida en este perfil")
    return avisos
