"""Validador estricto de los hechos que propone el consolidador. Determinista y sin modelos.

Un hecho se rechaza (con motivo, sin frenar el resto del lote) si:
- cita mensajes que no estan en el lote o no cita ninguno;
- una cifra, importe u hora de `valor` o `texto` no aparece en los mensajes citados (tras normalizar
  "65 euros" = "65 €" = "65,00 €", "4.000" = "4000");
- una fecha de `valor`, `texto` o `desde` no aparece en los mensajes citados ni es la fecha de uno de ellos (o el
  dia que resuelve su "hoy"/"manana"/"ayer");
- usa tiempo relativo ("hoy", "ayer", "manana"...);
- lleva un secreto o un dato personal que la politica del lote tapa;
- faltan campos o se pasan de largo.
"""
from __future__ import annotations

import re
import unicodedata
from datetime import date, timedelta

from .limpieza import detecta_algo
from .lotes import TIPOS

MAX_TEMA = 80
MAX_CAMPO = 120
MAX_VALOR = 200
MAX_TEXTO = 600
MAX_PREGUNTA = 120
RESPONDE_A_MAX = 200

MESES = {"enero": 1, "febrero": 2, "marzo": 3, "abril": 4, "mayo": 5, "junio": 6, "julio": 7, "agosto": 8,
         "septiembre": 9, "setiembre": 9, "octubre": 10, "noviembre": 11, "diciembre": 12,
         "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6, "july": 7, "august": 8,
         "september": 9, "october": 10, "november": 11, "december": 12}
_MES_RE = "|".join(sorted(MESES, key=len, reverse=True))

# Copia de motor/_cabecera.py: TIEMPO_RELATIVO y sus excepciones nominales ("por la manana", "a dia de hoy").
TIEMPO_RELATIVO = re.compile(
    r"(?i)\b(hoy|anteayer|ayer|pasado mañana|mañana|esta semana|este mes|ahora mismo|today|yesterday|tomorrow)\b")
_REL_NOMINAL_ANTES = re.compile(r"(?i)\b(?:fecha|d[ií]a|jornada)\s+de\s+$")
_MANANA_NOMBRE_ANTES = re.compile(
    r"(?i)(?:\b(?:el|la|una|cada|toda|media|buena|otra|esa|aquella|misma|primera|cualquier)\s+"
    r"|\b(?:horario|turno)\s+de\s+|\btarde\s*(?:/|\b[yo]\b)\s*)$")
_MANANA_NOMBRE_DESPUES = re.compile(r"(?i)\s+(?:siguiente|anterior)\b|\s*(?:/|\b[yo]\b)\s*(?:de\s+)?tarde\b")
_FECHA_AL_LADO = re.compile(r"\W{0,3}(?:\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}\b)")


def tiempo_relativo(text: str) -> list[str]:
    hits = []
    for m in TIEMPO_RELATIVO.finditer(text or ""):
        palabra = m.group(1).lower()
        antes = text[max(0, m.start() - 30):m.start()]
        linea = text[text.rfind("\n", 0, m.start()) + 1:m.start()]
        if linea.count("«") > linea.count("»") or _FECHA_AL_LADO.match(text, m.end()):
            continue
        if palabra in ("hoy", "ayer", "mañana") and _REL_NOMINAL_ANTES.search(antes):
            continue
        if palabra == "mañana" and (_MANANA_NOMBRE_ANTES.search(antes) or _MANANA_NOMBRE_DESPUES.match(text, m.end())):
            continue
        hits.append(m.group(0))
    return hits


# --------------------------------------------------------------------------- fechas
_ISO = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
_DMY = re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{2,4})\b")
_DIA_MES = re.compile(rf"(?i)\b(\d{{1,2}})\s+de\s+({_MES_RE})(?:\s+(?:de|del)\s+(\d{{4}}))?\b")
_MES_DIA_EN = re.compile(rf"(?i)\b({_MES_RE})\s+(\d{{1,2}})(?:st|nd|rd|th)?(?:,?\s+(\d{{4}}))?\b")
_MES_ANIO = re.compile(rf"(?i)\b({_MES_RE})\s+(?:de\s+|del\s+)?(\d{{4}})\b")
_HORA = re.compile(r"\b(\d{1,2}):(\d{2})\b")


def _ok(y: int, m: int, d: int) -> bool:
    try:
        date(y, m, d)
        return True
    except ValueError:
        return False


def fechas(texto: str) -> tuple[set[str], str]:
    """(fechas normalizadas, texto sin ellas). Formatos: 'AAAA-MM-DD', 'MM-DD' (sin anio) y 'AAAA-MM' (mes)."""
    out: set[str] = set()
    t = texto or ""

    def quita(rx, fn):
        nonlocal t
        def rep(m):
            v = fn(m)
            if v:
                out.add(v)
                return " "
            return m.group(0)
        t = rx.sub(rep, t)

    quita(_ISO, lambda m: m.group(0) if _ok(int(m.group(1)), int(m.group(2)), int(m.group(3))) else "")

    def dmy(m):
        d, mes, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        y = y + 2000 if y < 100 else y
        return f"{y:04d}-{mes:02d}-{d:02d}" if _ok(y, mes, d) else ""
    quita(_DMY, dmy)

    def dia_mes(m, orden_en=False):
        if orden_en:
            mes, d, y = MESES[m.group(1).lower()], int(m.group(2)), m.group(3)
        else:
            d, mes, y = int(m.group(1)), MESES[m.group(2).lower()], m.group(3)
        if not _ok(int(y) if y else 2000, mes, d):
            return ""
        return f"{int(y):04d}-{mes:02d}-{d:02d}" if y else f"{mes:02d}-{d:02d}"
    quita(_DIA_MES, dia_mes)
    quita(_MES_DIA_EN, lambda m: dia_mes(m, True))
    quita(_MES_ANIO, lambda m: f"{int(m.group(2)):04d}-{MESES[m.group(1).lower()]:02d}")
    return out, t


def _fecha_cubierta(f: str, disponibles: set[str]) -> bool:
    if f in disponibles:
        return True
    if len(f) == 5:  # MM-DD sin anio
        return any(len(d) == 10 and d[5:] == f for d in disponibles) or f in disponibles
    if len(f) == 7:  # AAAA-MM
        return any(d.startswith(f) for d in disponibles)
    return False


_RELATIVOS_DIAS = {"anteayer": -2, "ayer": -1, "hoy": 0, "mañana": 1, "pasado mañana": 2,
                   "today": 0, "yesterday": -1, "tomorrow": 1}


def fechas_de_mensajes(msgs: list[dict]) -> set[str]:
    """Fechas que un hecho puede usar: las escritas en los mensajes, el dia de cada mensaje y lo que resuelve su
    tiempo relativo ("manana" del 2026-05-11 = 2026-05-12)."""
    out: set[str] = set()
    for m in msgs:
        fs, _ = fechas(m.get("texto", ""))
        dia = str(m.get("fecha", ""))[:10]
        out |= fs
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", dia):
            out.add(dia)
            base = date.fromisoformat(dia)
            for fs_dia in fs:
                if len(fs_dia) == 5 and _ok(base.year, int(fs_dia[:2]), int(fs_dia[3:])):
                    out.add(f"{base.year}-{fs_dia}")
            for palabra in re.findall(r"(?i)\b(pasado mañana|anteayer|ayer|hoy|mañana|today|yesterday|tomorrow)\b",
                                      m.get("texto", "")):
                out.add((base + timedelta(days=_RELATIVOS_DIAS[palabra.lower()])).isoformat())
    return out


# --------------------------------------------------------------------------- cifras
_MONEDAS = {"€": "EUR", "eur": "EUR", "euro": "EUR", "euros": "EUR", "$": "USD", "usd": "USD", "dolar": "USD",
            "dolares": "USD", "dólar": "USD", "dólares": "USD", "%": "%", "por ciento": "%", "percent": "%"}
_NUM = r"\d+(?:[.,  ]\d{3})*(?:[.,]\d+)?|\d+"
_CIFRA = re.compile(
    rf"(?i)(?P<pre>€|\$)?\s?(?P<num>{_NUM})(?:\s?(?P<suf>€|\$|%|eur\b|euros?\b|usd\b|d[oó]lar(?:es)?\b|por ciento\b"
    rf"|percent\b))?")
_MARCADOR = re.compile(r"\[[A-Z_-]+(?:-\d+)?\]|\bm-[0-9a-f]{6,}\b|\bnota:\S+")


def _norm_num(num: str) -> str:
    n = num.replace(" ", "").replace(" ", "")
    if "," in n and "." in n:
        dec = "," if n.rfind(",") > n.rfind(".") else "."
        n = n.replace("." if dec == "," else ",", "").replace(dec, ".")
    elif "," in n:
        n = n.replace(",", "", n.count(",") - 1).replace(",", ".") if n.count(",") == 1 else n.replace(",", "")
    elif "." in n:
        if re.fullmatch(r"\d{1,3}(?:\.\d{3})+", n):
            n = n.replace(".", "")
    if "." in n:
        n = n.rstrip("0").rstrip(".")
    n = n.lstrip("0") or "0"
    return n


def cifras(texto: str) -> list[tuple[str, str]]:
    """[(numero normalizado, unidad)] sin fechas ni marcadores. Las horas cuentan como 'HH:MM'."""
    _, t = fechas(_MARCADOR.sub(" ", texto or ""))
    out = []

    def hora(m):
        out.append((f"{int(m.group(1)):02d}:{m.group(2)}", "hora"))
        return " "
    t = _HORA.sub(hora, t)
    for m in _CIFRA.finditer(t):
        unidad = (m.group("pre") or m.group("suf") or "").lower()
        out.append((_norm_num(m.group("num")), _MONEDAS.get(unidad, "")))
    return out


def cifras_cubiertas(hecho: str, fuentes: str, extra: set[str] | None = None) -> list[str]:
    """Cifras del hecho que no estan en las fuentes (vacio = todo cubierto). Una unidad distinta (€ frente a $)
    no cubre; una cifra sin unidad en el mensaje si cubre la misma cifra con unidad en el hecho."""
    disp = cifras(fuentes)
    nums = {n for n, _ in disp} | set(extra or ())
    con_unidad = {(n, u) for n, u in disp if u}
    faltan = []
    for n, u in cifras(hecho):
        if n not in nums:
            faltan.append(n)
        elif u and u != "hora" and any(nn == n for nn, _ in con_unidad) and (n, u) not in con_unidad:
            faltan.append(f"{n} {u}")
    return faltan


# --------------------------------------------------------------------------- hecho
def _txt(v) -> str:
    return re.sub(r"\s+", " ", str(v or "")).strip()


def norm_valor(valor: str) -> str:
    """Forma comparable de un valor: sus cifras normalizadas ("65 euros" = "65 €"); sin cifras, el texto en
    minusculas y sin tildes."""
    nums = " ".join(f"{n}{u.lower()}" for n, u in cifras(valor))
    if nums:
        return nums
    v = unicodedata.normalize("NFKD", valor or "").encode("ascii", "ignore").decode("ascii").lower()
    return re.sub(r"[^a-z0-9]+", " ", v).strip()


def validar_hecho(h: dict, msgs_lote: dict[str, dict], politica: dict | None = None) -> tuple[dict | None, str]:
    """(hecho normalizado, '') o (None, motivo)."""
    politica = politica or {}
    if not isinstance(h, dict):
        return None, "no es un objeto"
    tema, valor, texto = _txt(h.get("tema")), _txt(h.get("valor")), _txt(h.get("texto"))
    entidad, atributo = _txt(h.get("entidad")), _txt(h.get("atributo"))
    tipo = _txt(h.get("tipo") or "dato").lower()
    if not tema or not valor or not texto:
        return None, "faltan tema, valor o texto"
    if len(tema) > MAX_TEMA or len(entidad) > MAX_CAMPO or len(atributo) > MAX_CAMPO:
        return None, "tema, entidad o atributo demasiado largos"
    if len(valor) > MAX_VALOR or len(texto) > MAX_TEXTO:
        return None, "valor o texto demasiado largos"
    if tipo not in TIPOS:
        return None, f"tipo no valido: {tipo}"
    ids = h.get("msgs")
    if not isinstance(ids, list) or not ids or not all(isinstance(x, str) for x in ids):
        return None, "no cita mensajes (msgs)"
    ids = list(dict.fromkeys(ids))
    faltan = [x for x in ids if x not in msgs_lote]
    if faltan:
        return None, f"cita mensajes que no estan en el lote: {', '.join(faltan[:3])}"
    citados = [msgs_lote[x] for x in ids]
    rel = tiempo_relativo(f"{tema}\n{entidad}\n{atributo}\n{valor}\n{texto}")
    if rel:
        return None, f"usa tiempo relativo: {rel[0]}"
    sensibles = detecta_algo(f"{tema}\n{entidad}\n{atributo}\n{valor}\n{texto}",
                             anonimizar_pii=bool(politica.get("anonimizar_pii")),
                             conservar_pii=bool(politica.get("conservar_pii")))
    if sensibles:
        return None, f"contiene datos que la politica tapa: {', '.join(sensibles)}"
    if h.get("retirada") not in (None, True, False):
        return None, "retirada debe ser true o false"
    fuente_txt = "\n".join(m.get("texto", "") for m in citados)
    disponibles = fechas_de_mensajes(citados)
    anios = {d[:4] for d in disponibles if len(d) >= 7}
    faltan_c = cifras_cubiertas(f"{valor}\n{texto}\n{entidad}\n{atributo}", fuente_txt, anios)
    if faltan_c:
        return None, f"cifra que no esta en los mensajes citados: {faltan_c[0]}"
    fs, _ = fechas(f"{tema}\n{entidad}\n{atributo}\n{valor}\n{texto}")
    malas = sorted(f for f in fs if not _fecha_cubierta(f, disponibles))
    if malas:
        return None, f"fecha que no esta en los mensajes citados: {malas[0]}"
    desde = _txt(h.get("desde"))
    if desde:
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", desde) or not _ok(*map(int, desde.split("-"))):
            return None, f"desde no es AAAA-MM-DD: {desde}"
        if not _fecha_cubierta(desde, disponibles):
            return None, f"desde {desde} no sale de los mensajes citados"
    else:
        desde = max(str(m.get("fecha", ""))[:10] for m in citados)
    preguntas = []
    for p in h.get("preguntas") if isinstance(h.get("preguntas"), list) else []:
        p = _txt(p)
        if p and len(p) <= MAX_PREGUNTA and not tiempo_relativo(p) and not detecta_algo(p) \
                and not cifras_cubiertas(p, fuente_txt, anios):
            preguntas.append(p)
    return {
        "tema": tema, "entidad": entidad, "atributo": atributo, "valor": valor, "texto": texto, "tipo": tipo,
        "desde": desde, "msgs": ids, "retirada": h.get("retirada") is True, "preguntas": preguntas[:2],
        "fecha_msgs": max(str(m.get("fecha", ""))[:10] for m in citados),
    }, ""


def preguntas_del_chat(ids: list[str], orden: list[dict], ventana: int = 4) -> list[str]:
    """Preguntas reales vinculadas a los mensajes citados: la pregunta de otra persona que hay justo antes de
    cada mensaje citado (dentro de `ventana` mensajes)."""
    pos = {m["id"]: i for i, m in enumerate(orden)}
    out: list[str] = []
    for mid in ids:
        i = pos.get(mid)
        if i is None:
            continue
        autor = orden[i].get("autor")
        for j in range(i - 1, max(-1, i - 1 - ventana), -1):
            m = orden[j]
            if m.get("pregunta") and m.get("autor") != autor:
                out.append(m.get("texto", ""))
                break
    return out


def limpiar_pregunta(p: str) -> str:
    p = re.sub(r"@\S+", "", p or "")
    p = _MARCADOR.sub("", p)
    p = re.sub(r"\s+", " ", p).strip(" ,;:-")
    return p


def responde_a(preguntas_chat: list[str], preguntas_agente: list[str], maximo: int = RESPONDE_A_MAX) -> str:
    """Linea `Responde a:` de una seccion: preguntas del chat primero, luego como mucho 2 del consolidador. Sin
    tiempo relativo, sin datos sensibles y cortada por preguntas enteras a `maximo` caracteres."""
    out: list[str] = []
    vistos: set[str] = set()
    for p in list(preguntas_chat) + list(preguntas_agente[:2]):
        p = limpiar_pregunta(p)
        if not p or len(p) > MAX_PREGUNTA or tiempo_relativo(p) or detecta_algo(p):
            continue
        k = p.lower().strip("¿?¡! ")
        if k in vistos:
            continue
        cand = " | ".join(out + [p])
        if len(cand) > maximo:
            continue
        vistos.add(k)
        out.append(p)
    return " | ".join(out)
