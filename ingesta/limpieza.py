"""Limpieza antes de cualquier modelo: secretos siempre tapados, datos personales segun la politica.

Politica (decidida con el usuario):
- Siempre tapado: contrasenas, tokens, claves de API, PIN, tarjetas y claves privadas, tambien dichas en lenguaje
  natural ("la contrasena es Perro2024", "el pin de la alarma es 4512", "password is ...").
- DNI/NIE e IBAN: tapados por defecto; se conservan con `conservar_pii`.
- Telefonos y correos: se conservan por defecto; se tapan con `anonimizar_pii`.
- Nombres y cargos: se conservan.

Los marcadores de secretos no llevan numero ni huella (no se puede volver al valor). Los de datos personales se
numeran por fuente ([TEL-1], [IBAN-2]) con una tabla de huellas en memoria/.mem, nunca con el valor real.
"""
from __future__ import annotations

import hashlib
import re
from collections import Counter

from motor.privacidad import (
    PRIVACIDAD_DNI as DNI, PRIVACIDAD_EMAIL as EMAIL, PRIVACIDAD_IBAN as IBAN, PRIVACIDAD_NIE as NIE,
    PRIVACIDAD_TARJETA as TARJETA, PRIVACIDAD_TELEFONO as TELEFONO, privacidad_dni_valido as dni_valido,
    privacidad_iban_valido as iban_valido, privacidad_tarjeta_valida as tarjeta_valida,
)

SECRETOS_TIPOS = ("clave", "pin", "token", "clave_privada", "tarjeta")
PII_TIPOS = ("dni", "iban", "telefono", "email")

# Copia de los patrones del motor (motor/_cabecera.py): la ingesta no necesita cargar el motor para limpiar.
SECRETOS = re.compile(
    r"((?<![A-Za-z0-9_-])sk-(?:ant-)?[A-Za-z0-9_-]{20,}|\bghp_[A-Za-z0-9]{30,}|\bgithub_pat_[A-Za-z0-9_]{30,}"
    r"|\bAKIA[0-9A-Z]{16}\b|\bxox[bp]-[A-Za-z0-9-]{20,}|\bAIza[0-9A-Za-z_-]{35}"
    r"|\bBearer\s+[A-Za-z0-9._~+/-]{24,}|\bsk_live_[A-Za-z0-9]{16,}|\bglpat-[A-Za-z0-9_-]{20,}"
    r"|\beyJ[\w-]+\.eyJ[\w-]+\.[\w-]*)"
)
ASIGNACION = re.compile(
    r"(?i)(?<![A-Za-z])(password|passwd|contrase(?:ña|na)|api[_ -]?key|access[_ -]?key|client[_ -]?secret|private[_ -]?key"
    r"|auth[_ -]?token|secret|token)(['\"]?\s*[:=]\s*['\"]?)([^\s'\"`,;)]{6,})"
)
PEM = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)", re.S)

# Lenguaje natural: palabra clave, un tramo corto, un verbo o separador y el valor.
_FUERTE = r"contrase(?:ñ|n)as?|passwords?|passwd|pwd|passcode"
_PIN = r"pin|nip|pin\s+code"
_DEBIL = (r"claves?|c[oó]digos?|codes?|tokens?|api[\s_-]?keys?|secretos?")
_VERBO = (r"(?:\b(?:es|era|ser[aá]|sigue\s+siendo|queda(?:\s+en|\s+como)?|pasa\s+a\s+ser|ahora\s+es|cambia\s+a"
          r"|is|was|will\s+be|now\s+is|changed\s+to)\b|[:=]|->|→)")
NATURAL = re.compile(
    rf"(?i)(?<![\w\[])(?P<pal>{_FUERTE}|{_PIN}|{_DEBIL})\b(?P<resto>(?:[^\n.!?;]|[.!?;](?=\S)){{0,90}})")
_VERBO_RE = re.compile(rf"(?i){_VERBO}\s*")
_TOKEN = re.compile(r"[\"'«“]?([^\s\"'»”,;()]+)")
# Tras "clave"/"codigo" solo cuenta como secreto con contexto de acceso, o si el valor tiene forma de clave.
_CONTEXTO_ACCESO = re.compile(
    r"(?i)\b(wi-?fi|acceso|alarma|puerta|portal|router|cuenta|correo|email|banco|tarjeta|usuario|caja\s+fuerte"
    r"|ordenador|port[aá]til|m[oó]vil|sistema|web|app|admin|servidor|login|candado|garaje|vpn|nas)\b")
_POSESIVO = re.compile(r"(?i)\b(?:mi|tu|su|nuestra|nuestro|vuestra|vuestro|my|your|our)\s+$")
_NO_SECRETO_TRAS_DEBIL = re.compile(
    r"(?i)^\s*(?:de\s+|del\s+|de\s+la\s+)?(postal|pedido|cliente|producto|barras|fuente|[eé]tico|civil|penal|env[ií]o"
    r"|seguimiento|referencia|error|programa|proyecto|factura|tarifa|ruta|art[ií]culo|cnae|iso|qr|html|python)\b")
_VACIAS = frozenset("""
la el lo los las un una unos unas de del que muy igual misma mismo nueva nuevo antigua antiguo vieja viejo distinta
distinto correcta correcto incorrecta incorrecto secreta secreto segura seguro larga corta facil dificil esta este
esa ese otra otro siempre nunca ya tambien no si mas the a an same new old very correct wrong secret this that my
your our not it for de para por en y o
""".split())


_MARCA = re.compile(r"\[[A-Z_-]+(?:-\d+)?\]")


def _parece_clave(valor: str) -> bool:
    v = valor.strip(".,:;!?)")
    if len(v) < 4 or _MARCA.fullmatch(v):
        return False
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}|\d{1,2}[:/]\d{1,2}(?:[:/]\d{2,4})?", v):
        return False
    letras, digitos = bool(re.search(r"[^\W\d_]", v)), bool(re.search(r"\d", v))
    simbolo = bool(re.search(r"[_!@#$%&*+=~^|\\/-]", v))
    return (letras and digitos) or (simbolo and (letras or digitos) and len(v) >= 6) or bool(re.fullmatch(r"\d{4,}", v))


_CONTEXTO_DNI = re.compile(r"(?i)\b(dni|nie|nif|documento)\b[^\n]{0,15}$")


class Limpiador:
    """Limpia textos con una politica fija. `conteo` acumula detecciones por tipo; `tapados` lo que se oculto."""

    def __init__(self, anonimizar_pii: bool = False, conservar_pii: bool = False, seudonimos: dict | None = None,
                 numerar: bool = True):
        if anonimizar_pii and conservar_pii:
            raise ValueError("--anonimizar-pii y --conservar-pii son contrarios: elige uno")
        self.anonimizar = anonimizar_pii
        self.conservar = conservar_pii
        self.seudonimos = seudonimos if seudonimos is not None else {}
        self.numerar = numerar
        self.conteo: Counter = Counter()
        self.tapados: Counter = Counter()

    # -- marcadores
    def _pii(self, tipo: str, valor: str) -> str:
        etiqueta = {"dni": "DNI", "iban": "IBAN", "telefono": "TEL", "email": "EMAIL"}[tipo]
        if not self.numerar:
            return f"[{etiqueta}]"
        norm = re.sub(r"[\s.-]", "", valor).lower()
        h = hashlib.sha256(f"{tipo}|{norm}".encode("utf-8")).hexdigest()[:20]
        tabla = self.seudonimos.setdefault(tipo, {})
        if h not in tabla:
            tabla[h] = len(tabla) + 1
        return f"[{etiqueta}-{tabla[h]}]"

    def _tapa_pii(self, tipo: str) -> bool:
        if tipo in ("telefono", "email"):
            return self.anonimizar
        return not self.conservar

    # -- pasos
    def _secretos_naturales(self, texto: str) -> str:
        out, pos = [], 0
        for m in NATURAL.finditer(texto):
            pal = m.group("pal").lower()
            resto = m.group("resto")
            antes = texto[max(0, m.start() - 12):m.start()]
            es_pin = re.fullmatch(_PIN, pal, re.I) is not None
            fuerte = re.fullmatch(_FUERTE, pal, re.I) is not None
            if not (fuerte or es_pin) and _NO_SECRETO_TRAS_DEBIL.match(resto):
                continue
            tramos = []  # (inicio, fin) relativos a resto
            mv = _VERBO_RE.search(resto)
            if es_pin:
                for mn in re.finditer(r"(?<![\w])\d{4,8}(?![\w])", resto):
                    tramos.append(mn.span())
            else:
                contexto = bool(_CONTEXTO_ACCESO.search(resto[: mv.start()] if mv else resto)) or bool(
                    _POSESIVO.search(antes))
                tecnico = pal.startswith(("token", "api"))
                if mv:
                    for mt in _TOKEN.finditer(resto, mv.end()):
                        valor = mt.group(1).rstrip(".,:;!?")
                        if valor.lower() in _VACIAS:
                            continue
                        if _MARCA.fullmatch(valor):
                            break
                        if tecnico:
                            ok = len(valor) >= 12 or (re.search(r"[A-Za-z]", valor) and re.search(r"\d", valor))
                        else:
                            ok = fuerte or contexto or _parece_clave(valor)
                        if ok:
                            tramos.append((mt.start(1), mt.start(1) + len(valor)))
                        break
                if fuerte or contexto:
                    for mt in _TOKEN.finditer(resto):
                        valor = mt.group(1).rstrip(".,:;!?")
                        if _parece_clave(valor):
                            tramos.append((mt.start(1), mt.start(1) + len(valor)))
            if not tramos:
                continue
            base = m.start("resto")
            marca = "[PIN]" if es_pin else "[CLAVE]"
            for ini, fin in sorted(set(tramos)):
                a, b = base + ini, base + fin
                if a < pos:
                    continue
                out.append(texto[pos:a])
                out.append(marca)
                pos = b
                self.conteo["pin" if es_pin else "clave"] += 1
                self.tapados["pin" if es_pin else "clave"] += 1
        out.append(texto[pos:])
        return "".join(out)

    def limpiar(self, texto: str) -> str:
        if not texto:
            return texto

        def secreto(tipo: str, marca: str):
            def rep(_m):
                self.conteo[tipo] += 1
                self.tapados[tipo] += 1
                return marca
            return rep

        t = PEM.sub(secreto("clave_privada", "[CLAVE-PRIVADA]"), texto)
        t = SECRETOS.sub(secreto("token", "[TOKEN]"), t)

        def asignacion(m):
            self.conteo["clave"] += 1
            self.tapados["clave"] += 1
            return f"{m.group(1)}{m.group(2)}[CLAVE]"
        t = ASIGNACION.sub(asignacion, t)

        def iban(m):
            if not iban_valido(m.group(0)):
                return m.group(0)
            self.conteo["iban"] += 1
            if not self._tapa_pii("iban"):
                return m.group(0)
            self.tapados["iban"] += 1
            return self._pii("iban", m.group(0))
        t = IBAN.sub(iban, t)

        def tarjeta(m):
            if not tarjeta_valida(m.group(0)):
                return m.group(0)
            self.conteo["tarjeta"] += 1
            self.tapados["tarjeta"] += 1
            return "[TARJETA]"
        t = TARJETA.sub(tarjeta, t)
        t = self._secretos_naturales(t)  # despues de IBAN y tarjeta: sus cifras no se cuentan como PIN

        def dni(m, nie=False):
            if nie:
                num = str("XYZ".index(m.group(1).upper())) + m.group(2)
                letra = m.group(3)
            else:
                num, letra = m.group(1), m.group(2)
            ok = dni_valido(num, letra) or bool(_CONTEXTO_DNI.search(t[max(0, m.start() - 25):m.start()]))
            if not ok:
                return m.group(0)
            self.conteo["dni"] += 1
            if not self._tapa_pii("dni"):
                return m.group(0)
            self.tapados["dni"] += 1
            return self._pii("dni", m.group(0))
        t = NIE.sub(lambda m: dni(m, True), t)
        t = DNI.sub(dni, t)

        def contacto(tipo):
            def rep(m):
                self.conteo[tipo] += 1
                if not self._tapa_pii(tipo):
                    return m.group(0)
                self.tapados[tipo] += 1
                return self._pii(tipo, m.group(0))
            return rep
        t = EMAIL.sub(contacto("email"), t)
        t = TELEFONO.sub(contacto("telefono"), t)
        return t

    def informe(self) -> dict:
        return {
            "detectados": dict(sorted(self.conteo.items())),
            "tapados": dict(sorted(self.tapados.items())),
            "conservados": {k: v - self.tapados.get(k, 0) for k, v in sorted(self.conteo.items())
                            if v - self.tapados.get(k, 0) > 0},
        }


def canonico(texto: str) -> str:
    """Texto con TODO tapado y sin numerar: base de las claves de mensaje (estable con cualquier politica y sin
    huellas de secretos)."""
    return Limpiador(anonimizar_pii=True, numerar=False).limpiar(texto or "")


def detecta_algo(texto: str, anonimizar_pii: bool = False, conservar_pii: bool = False) -> list[str]:
    """Tipos que esta politica taparia en `texto` (vacio = limpio). Lo usa el validador antes de escribir."""
    lim = Limpiador(anonimizar_pii=anonimizar_pii, conservar_pii=conservar_pii, numerar=False)
    lim.limpiar(texto or "")
    return sorted(lim.tapados)


_RUIDO_EXACTO = frozenset("""
ok okey okay vale gracias graciass thanks thx np jaja jajaja jajajaja jeje xd ok! vale! perfecto genial
""".split())
_RUIDO = re.compile(
    r"(?i)^\s*<?\s*(?:multimedia omitido|media omitted|imagen omitida|image omitted|audio omitido|audio omitted"
    r"|video omitido|v[ií]deo omitido|video omitted|sticker omitido|sticker omitted|gif omitido|gif omitted"
    r"|documento omitido|document omitted|se elimin[oó] este mensaje|eliminaste este mensaje|this message was deleted"
    r"|you deleted this message|null|llamada de voz perdida|missed voice call)\.?\s*>?\s*$")


def es_ruido(texto: str) -> bool:
    t = (texto or "").strip()
    if not t or _RUIDO.match(t):
        return True
    if not re.search(r"[^\W_]", t):  # solo emojis o signos
        return True
    return t.lower().strip(" .!") in _RUIDO_EXACTO
