"""Calibracion conformal sintetica por proyecto (100 % local, sin LLM).

Genera un conjunto sintetico de calibracion a partir exclusivamente de las notas y decisiones
activas del propio proyecto:
  - Positivas (respondibles): hechos con importes, fechas/horarios, porcentajes/cifras,
    responsables, filas de tabla y decisiones vigentes, con reformulacion ligera para no ser
    100 % literales.
  - Negativas (trampas): entidades inventadas ausentes del proyecto, atributos que no constan
    para entidades reales del proyecto, y premisas falsas con valores alterados.

Evalua esas consultas sinteticas con el propio buscador del proyecto (pool hibrido + reranker)
y aplica Split Conformal Prediction de muestra finita con contraccion (shrinkage) hacia los
umbrales base del modelo y cotas duras de seguridad para no descalibrar proyectos pequenos.

Guarda el resultado en `memoria/.mem/conformal.json` junto al indice SQLite para que el coste
en tiempo de consulta sea ~0 ms (lectura cacheada en memoria).
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import random
import re
import time
import unicodedata
from pathlib import Path

VERSION_CONFORMAL = 1
NOMBRE_ARCHIVO = "conformal.json"

# Hiperparametros por defecto (ajustados exclusivamente en dev + calibracion).
DEFAULT_PARAMS: dict = {
    "alpha_score": 0.25,
    "alpha_high": 0.05,
    "alpha_pos": 0.10,
    "score_beta": 0.50,
    "n0_shrinkage": 12.0,
    "min_neg": 6,
    "min_pos": 4,
    "max_pos": 12,
    "max_neg": 18,
    "usar_pos_err_como_neg": False,
    "proteger_pos": True,
    "cotas": {
        "high": [0.0, 0.25],
        "score": [0.0, 0.25],
    },
}

# ---------------------------------------------------------------------
# Normalizacion y utilidades de texto
# ---------------------------------------------------------------------
_WORD_RE = re.compile(r"[^\W_]+", re.UNICODE)
_MD_CLEAN_RE = re.compile(r"(`[^`]+`|\*\*|\*|__|~~|\[\[|\]\]|\[([^\]]+)\]\([^)]+\))")
_STOP_CAP = frozenset({
    "el", "la", "los", "las", "un", "una", "unos", "unas", "en", "de", "del", "al", "con", "sin",
    "por", "para", "sobre", "tras", "entre", "desde", "hasta", "ante", "bajo", "segun", "como",
    "cada", "todo", "toda", "todos", "todas", "este", "esta", "estos", "estas", "ese", "esa",
    "si", "no", "ni", "mas", "pero", "porque", "cuando", "donde", "quien", "que", "cual",
    "se", "su", "sus", "hay", "son", "fue", "era", "sera", "esta", "estan", "tiene", "tienen",
    "the", "and", "for", "with", "from", "into", "over", "under", "each", "every", "this", "that",
    "note", "notes", "summary", "status", "general", "resumen", "estado", "pendientes", "indice",
    "otros", "otras", "primero", "primera", "segundo", "segunda", "tercero", "nuevo", "nueva",
    "enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre",
    "octubre", "noviembre", "diciembre", "lunes", "martes", "miercoles", "jueves", "viernes",
    "sabado", "domingo", "decision", "motivo", "descartado", "contexto", "impacto", "historia",
})
_TITULO_GENERICO = frozenset({
    "general", "resumen", "estado", "pendientes", "pendiente", "indice", "notas", "nota",
    "lecciones", "historico", "en curso", "bloqueos", "siguientes pasos", "contexto", "otros",
    "sin seccion", "datos", "detalles", "informacion", "resumen ejecutivo", "memoria",
})

# Reformulacion ligera (sinonimos neutros ES/EN para evitar preguntas 100 % literales)
_REFORMULACIONES: dict[str, tuple[str, ...]] = {
    "precio": ("importe", "tarifa", "coste"),
    "precios": ("importes", "tarifas"),
    "coste": ("importe", "tarifa", "gasto"),
    "costo": ("importe", "tarifa"),
    "cuota": ("importe", "tarifa", "aportacion"),
    "tarifa": ("precio", "importe"),
    "pago": ("abono", "liquidacion"),
    "cobro": ("liquidacion", "abono"),
    "salario": ("sueldo", "retribucion"),
    "sueldo": ("salario", "remuneracion"),
    "plazo": ("fecha limite", "termino"),
    "fecha": ("dia", "calendario"),
    "inicio": ("arranque", "comienzo"),
    "arranque": ("inicio", "comienzo"),
    "fin": ("cierre", "finalizacion"),
    "cierre": ("fin", "clausura"),
    "maximo": ("tope", "limite superior"),
    "minimo": ("suelo", "limite inferior"),
    "limite": ("tope", "umbral"),
    "responsable": ("encargado", "persona a cargo"),
    "encargado": ("responsable", "titular"),
    "director": ("responsable", "jefe"),
    "jefa": ("responsable", "directora"),
    "jefe": ("responsable", "director"),
    "proveedor": ("suministrador", "empresa proveedora"),
    "contrato": ("acuerdo", "convenio"),
    "horario": ("franja horaria", "horas de atencion"),
    "capacidad": ("volumen", "aforo"),
    "presupuesto": ("partida", "dotacion"),
    "cliente": ("comprador", "cuenta"),
    "socios": ("miembros", "cooperativistas"),
    "equipo": ("personal", "plantilla"),
    "version": ("edicion", "release"),
    "poliza": ("seguro", "cobertura"),
    "franquicia": ("deducible", "tramo no cubierto"),
    "alquiler": ("arrendamiento", "renta"),
    "descuento": ("rebaja", "bonificacion"),
    "duration": ("length", "period"),
    "price": ("cost", "fee"),
    "deadline": ("due date", "cutoff"),
    "owner": ("lead", "person in charge"),
}

# Banco de entidades inventadas (sin codigos estrictos que cortocircuiten antes del reranker)
_ENTIDADES_INVENTADAS: tuple[str, ...] = (
    "Anselmo Valdivia", "Berta Quintanilla", "Claudio Bermejo", "Dorotea Peñalver",
    "Esteban Salcedo", "Fabiola Carrascosa", "Geronimo Talavera", "Herminia Villalba",
    "Isidoro Cifuentes", "Josefina Marchena", "Leandro Oropesa", "Matilde Santillana",
    "Nicanor Escalona", "Olimpia Belmonte", "Pascual Torrijos", "Rufina Chinchon",
    "Suministros Alcarria", "Consultora Pedregal", "Taller Montelirio", "Logistica Valdepenas",
    "Grupo Navacerrada", "Servicios Pinares", "Distribuciones Arlanza", "Ingenieria Tordesillas",
    "Operadora Guadiana", "Bodegas Cazorla", "Clinica Somontano", "Estudio Albarracin",
    "Oficina Ribera Norte", "Delegacion Sierra Sur", "Planta Valdeorras", "Centro Campina",
)

# Banco de atributos ausentes: (frase_atributo, conjunto de palabras plegadas que NO pueden estar en el proyecto)
_ATRIBUTOS_AUSENTES: tuple[tuple[str, frozenset[str]], ...] = (
    ("el numero de telefono de emergencias", frozenset({"emergencia", "emergencias", "sos", "urgencias", "telefono"})),
    ("el codigo SWIFT o IBAN bancario", frozenset({"iban", "swift", "bic", "ccc", "cuenta bancaria"})),
    ("la penalizacion por cancelacion anticipada", frozenset({"penalizacion", "rescision", "cancelacion", "indemnizacion"})),
    ("el responsable de proteccion de datos o DPO", frozenset({"dpo", "rgpd", "gdpr", "proteccion de datos", "lopd"})),
    ("el protocolo ante corte electrico o apagon", frozenset({"apagon", "corte electrico", "generador", "sai", "ups"})),
    ("el coste de la auditoria externa anual", frozenset({"auditoria", "auditor", "auditores", "interventor"})),
    ("la garantia extendida en anos", frozenset({"garantia", "garantias", "repuestos"})),
    ("el horario especial de festivos nacionales", frozenset({"festivo", "festivos", "navidad", "puente", "semana santa"})),
    ("la capacidad del aparcamiento para visitantes", frozenset({"aparcamiento", "parking", "garaje", "estacionamiento"})),
    ("la tarifa por hora extra nocturna", frozenset({"nocturna", "nocturno", "hora extra", "horas extra", "nocturnidad"})),
    ("el limite de gasto en dietas de viaje", frozenset({"dieta", "dietas", "kilometraje", "pernocta", "viaticos"})),
    ("la politica de acceso remoto por VPN", frozenset({"vpn", "wireguard", "openvpn", "acceso remoto"})),
    ("el descuento aplicable por pronto pago", frozenset({"pronto pago", "descuento", "bonificacion", "rebaja"})),
    ("el plazo maximo de devolucion o reembolso", frozenset({"devolucion", "reembolso", "desistimiento"})),
    ("el seguro de responsabilidad civil obligatorio", frozenset({"responsabilidad civil", "siniestro", "aseguradora"})),
    ("el idioma oficial del contrato marco", frozenset({"contrato marco", "idioma oficial", "traduccion jurada"})),
    ("la fianza exigida al firmar el acuerdo", frozenset({"fianza", "aval", "deposito bancario"})),
    ("el recargo por demora en los pagos", frozenset({"demora", "recargo", "mora", "intereses de demora"})),
    ("el procedimiento de homologacion de subcontratas", frozenset({"homologacion", "subcontrata", "subcontratas"})),
    ("el presupuesto reservado para formacion anual", frozenset({"formacion", "cursos", "capacitacion", "becas"})),
    ("la cuota de mantenimiento del software interno", frozenset({"licencia anual", "mantenimiento de software", "saas"})),
    ("el contacto de la asesoria juridica externa", frozenset({"asesoria juridica", "abogado", "letrado", "bufete"})),
    ("el protocolo de archivo y destruccion de documentos", frozenset({"destruccion", "custodia documental", "expurgo"})),
    ("la certificacion ISO de calidad ambiental", frozenset({"iso", "14001", "9001", "huella de carbono"})),
    ("el tiempo maximo de respuesta del soporte 24 horas", frozenset({"sla", "soporte 24", "guardia nocturna"})),
    ("la politica de compensacion por horas festivas", frozenset({"compensacion", "dias libres", "festivas"})),
    ("el limite de tamano para archivos adjuntos", frozenset({"adjunto", "adjuntos", "megabytes", "tamano maximo"})),
    ("la direccion postal de facturacion fisica", frozenset({"codigo postal", "apartado de correos", "direccion postal"})),
)

_MESES = (
    "enero", "febrero", "marzo", "abril", "mayo", "junio",
    "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre",
)
_MESES_EN = (
    "january", "february", "march", "april", "may", "june",
    "july", "august", "september", "october", "november", "december",
)
_MESES_RX = "|".join(_MESES + _MESES_EN)
_MES_RE = re.compile(rf"\b({'|'.join(_MESES)})\b", re.IGNORECASE)
_CLAVE_VALOR_RE = re.compile(r"^([A-ZÁÉÍÓÚÑa-záéíóúñ][^:]{3,48}?)\s*:\s*(.{4,90})$")

# Regex de hechos verificables
_IMPORTE_RE = re.compile(
    r"(?<!\w)(?:\d{1,3}(?:[.,]\d{3})*(?:[.,]\d{1,2})?\s*(?:€|EUR|euros?|USD|\$)(?:/[a-zA-Z]+)?|"
    r"(?:€|\$)\s*\d{1,3}(?:[.,]\d{3})*(?:[.,]\d{1,2})?)",
    re.IGNORECASE,
)
_FECHA_RE = re.compile(
    rf"(?<!\w)(?:\d{{4}}-\d{{2}}-\d{{2}}|"
    rf"\d{{1,2}}\s+de\s+(?:{_MESES_RX})(?:\s+de\s+\d{{4}})?|"
    rf"\d{{1,2}}:\d{{2}}(?:\s*h)?)",
    re.IGNORECASE,
)
_CIFRA_RE = re.compile(
    r"(?<!\w)(\d{1,3}(?:[.,]\d{3})*(?:[.,]\d+)?\s*"
    r"(?:%|por ciento|kg|km|m3|m³|litros?|hl|horas?|dias?|días?|meses?|anos?|años?|"
    r"kWp|kW|MW|mg/l|botellas?|hectareas?|hectáreas?|personas?|socios?|operarios?|"
    r"temporeros?|plazas?|unidades?|ms|MB|GB|TB|metros?))\b",
    re.IGNORECASE,
)
_ANIO_RE = re.compile(r"\b(20[12]\d)\b")
_PERSONA_LINEA_RE = re.compile(
    r"^([A-ZÁÉÍÓÚÑ][^:]{2,42}?)\s*:\s*([A-ZÁÉÍÓÚÑ][a-záéíóúñ]+(?:\s+[A-ZÁÉÍÓÚÑ][a-záéíóúñ]+){1,2})\b"
)
_PERSONA_PAR_RE = re.compile(
    r"\b([A-ZÁÉÍÓÚÑ][a-záéíóúñ]+(?:\s+[A-ZÁÉÍÓÚÑ][a-záéíóúñ]+){1,2})\s*\(([^)]{3,35})\)"
)
_ENTIDAD_PROPIA_RE = re.compile(
    r"\b([A-ZÁÉÍÓÚÑ][a-záéíóúñ0-9]+(?:\s+(?:de|del|la|las|los|y)?\s*[A-ZÁÉÍÓÚÑ][a-záéíóúñ0-9]+){1,3})\b"
)


def fold(texto: str) -> str:
    nfkd = unicodedata.normalize("NFKD", texto or "")
    sin_tildes = "".join(ch for ch in nfkd if not unicodedata.combining(ch))
    return sin_tildes.lower()


def _limpiar_md(texto: str) -> str:
    t = _MD_CLEAN_RE.sub(lambda m: m.group(2) or "", texto or "")
    t = re.sub(r"^\s*[-*+>#]+\s*", "", t)
    return re.sub(r"\s+", " ", t).strip()


def _palabras(texto: str) -> set[str]:
    return {w for w in _WORD_RE.findall(fold(texto)) if len(w) >= 2}


def _tiene_codigo_estricto(texto: str) -> bool:
    """Evita generar preguntas que contengan codigos tipo ABC-1234 o v2.1.0 que cortocircuitan el reranker."""
    if re.search(r"\b[A-Z]{2,5}-\d{2,}\b", texto):
        return True
    if re.search(r"\b(?:dec|not|est|pen|lec)-[0-9a-f]{6,}\b", texto, re.IGNORECASE):
        return True
    if re.search(r"\bv?\d+\.\d+\.\d+\b", texto):
        return True
    return False


def _reformular_ligero(texto: str, rng: random.Random) -> str:
    """Sustituye hasta 2 palabras por sinonimos neutros para que la pregunta no sea copia literal."""
    palabras = re.findall(r"[^\W_]+|\W+", texto)
    cambios = 0
    indices = [i for i, tok in enumerate(palabras) if fold(tok) in _REFORMULACIONES]
    rng.shuffle(indices)
    for i in indices[:2]:
        orig = palabras[i]
        opciones = _REFORMULACIONES[fold(orig)]
        rep = rng.choice(opciones)
        if orig and orig[0].isupper():
            rep = rep[0].upper() + rep[1:]
        palabras[i] = rep
        cambios += 1
    return "".join(palabras)


_PREP_FINAL_RE = re.compile(r"(?:\s+(?:de|del|al|el|la|los|las|a|en|por|con|para|un|una|su|sus|mas|más))+\s*$", re.IGNORECASE)


def _sujeto_de_linea(linea: str, valor: str, title: str, section: str,
                     secciones_repetidas: set[str] | None = None) -> str:
    """Construye un sujeto corto y natural a partir de la linea sin filtrar el valor respuesta."""
    limpia = _limpiar_md(linea).replace("|", " ")
    sin_val = limpia.replace(valor, " ").strip(" .,:;-()")
    # Si hay "etiqueta: valor", usar la etiqueta antes de ":"
    if ":" in limpia:
        izq, der = limpia.split(":", 1)
        if valor in der and 3 <= len(izq.strip()) <= 70:
            sin_val = izq.strip(" -*•")
    # Quedarse con la clausula previa a puntos si es muy larga
    if ". " in sin_val and len(sin_val) > 55:
        partes_p = [p.strip() for p in sin_val.split(". ") if len(p.strip()) >= 6]
        if partes_p:
            sin_val = partes_p[0]
    words = sin_val.split()
    if len(words) > 9:
        sin_val = " ".join(words[:9]).rstrip(",;:")
    sin_val = _PREP_FINAL_RE.sub("", sin_val).strip(" .,:;-()")
    sec_f = fold(section)
    tit_f = fold(title)
    sec_es_rep = bool(secciones_repetidas and sec_f in secciones_repetidas)
    base_sec = section if section and sec_f != tit_f and sec_f not in _TITULO_GENERICO and not sec_es_rep else ""
    base_tit = title if title and tit_f not in _TITULO_GENERICO and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", title) else ""
    partes = []
    if sin_val and len(sin_val) >= 4:
        partes.append(sin_val)
    if base_sec and sec_f not in fold(sin_val):
        partes.append(base_sec)
    if base_tit and tit_f not in fold(" ".join(partes)):
        if not base_sec or sec_es_rep or len(partes) < 2:
            partes.append(base_tit)
    sujeto = " en ".join(partes[:2]) if len(partes) >= 2 else (partes[0] if partes else (base_sec or base_tit))
    sujeto = re.sub(r"\s+", " ", sujeto).strip(" .,:;-")
    return sujeto


def _familia_archivo(ruta: str) -> str:
    """Agrupa notas seriadas (sprint-01..30, acta-01..20) para priorizar diversidad de temas."""
    stem = Path(ruta or "").stem.lower()
    return re.sub(r"[-_]?s?\d+$", "", stem) or stem


def _extraer_entidades_reales(docs: list[dict]) -> list[tuple[str, dict]]:
    """Extrae entidades reales (nombres propios y titulos/secciones limpios) con su doc."""
    vistas: set[str] = set()
    propias: list[tuple[str, dict]] = []
    titulos: list[tuple[str, dict]] = []
    for d in docs:
        if d.get("kind") not in ("nota", "decision", "doc", "estado"):
            continue
        if "historico" in (d.get("file") or "").lower():
            continue
        body = d.get("body") or ""
        for m in _ENTIDAD_PROPIA_RE.finditer(body):
            cand = m.group(1).strip()
            partes = cand.split()
            if len(partes) < 2 or len(partes) > 4 or fold(partes[0]) in _STOP_CAP or fold(partes[-1]) in _STOP_CAP:
                continue
            fc = fold(cand)
            if 5 <= len(cand) <= 45 and fc not in vistas and not _tiene_codigo_estricto(cand):
                vistas.add(fc)
                propias.append((cand, d))
        for campo in (d.get("section", ""), d.get("title", "")):
            c = _limpiar_md(campo)
            fc = fold(c)
            if (4 <= len(c) <= 40 and fc not in _TITULO_GENERICO and fc not in vistas
                    and not _tiene_codigo_estricto(c) and "-" not in c
                    and not re.fullmatch(r"[\d\s.-]+", c) and 1 <= len(c.split()) <= 4
                    and fold(c.split()[0]) not in _STOP_CAP):
                vistas.add(fc)
                titulos.append((c, d))
    return propias + titulos


def _extraer_hechos_positivos(docs: list[dict], rng: random.Random) -> list[dict]:
    """Extrae preguntas positivas candidatas de distintas categorias y documentos."""
    por_doc: dict[str, list[dict]] = {}
    plantillas_importe = (
        "¿Qué importe se estableció para {s}?",
        "¿Cuál es el coste vigente de {s}?",
        "¿Cuánto supone {s}?",
        "¿Qué tarifa corresponde a {s}?",
    )
    plantillas_fecha = (
        "¿En qué fecha está previsto {s}?",
        "¿Cuándo se fijó {s}?",
        "¿Qué día u horario corresponde a {s}?",
    )
    plantillas_cifra = (
        "¿Qué cifra se registró para {s}?",
        "¿Cuál es el volumen o valor fijado en {s}?",
        "¿Qué cantidad corresponde a {s}?",
    )
    plantillas_persona = (
        "¿Quién se encarga de {s}?",
        "¿Qué persona figura como responsable de {s}?",
        "¿Quién ocupa el rol de {s}?",
    )
    plantillas_decision = (
        "¿Qué se acordó sobre {s}?",
        "¿Cuál es la decisión vigente respecto a {s}?",
        "¿Qué criterio quedó fijado para {s}?",
    )

    sec_files: dict[str, set[str]] = {}
    for d in docs:
        sf = fold(_limpiar_md(d.get("section") or ""))
        if sf:
            sec_files.setdefault(sf, set()).add(d.get("file") or d["id"])
    secciones_repetidas = {sf for sf, fs in sec_files.items() if len(fs) > 1}

    for d in docs:
        kind = d.get("kind", "")
        if kind not in ("nota", "decision", "estado", "pendiente", "doc"):
            continue
        if "historico" in (d.get("file") or "").lower():
            continue
        did = d["id"]
        title = _limpiar_md(d.get("title") or "")
        section = _limpiar_md(d.get("section") or "")
        body = d.get("body") or ""
        bucket = por_doc.setdefault(d.get("file") or did, [])

        # Decisiones vigentes
        if kind == "decision" and title and len(title) >= 6 and not _tiene_codigo_estricto(title):
            suj = _reformular_ligero(title, rng)
            q = rng.choice(plantillas_decision).format(s=suj)
            val = ""
            for ln in body.splitlines():
                if ln.lower().startswith("decision:") or ln.lower().startswith("decisión:"):
                    val = ln.split(":", 1)[1].strip()[:60]
                    break
            bucket.append({"tipo": "pos", "subtipo": "decision", "pregunta": q,
                           "doc_id": did, "file": d.get("file", ""), "valor": val})
            continue

        lineas = [ln.strip() for ln in body.splitlines() if ln.strip()]
        cab_tabla: list[str] | None = None
        for ln in lineas:
            if ln.startswith("|") and ln.endswith("|"):
                celdas = [c.strip() for c in ln.strip("|").split("|")]
                if all(re.fullmatch(r"[-:\s]+", c or "-") for c in celdas):
                    continue
                if cab_tabla is None:
                    cab_tabla = celdas
                    continue
                if len(celdas) == len(cab_tabla) and len(celdas) >= 2:
                    ent = _limpiar_md(celdas[0])
                    if ent and len(ent) >= 3 and not _tiene_codigo_estricto(ent):
                        for ci in range(1, len(celdas)):
                            col = _limpiar_md(cab_tabla[ci])
                            val = _limpiar_md(celdas[ci])
                            if col and val and len(val) >= 2 and not _tiene_codigo_estricto(col):
                                suj = _reformular_ligero(f"{col} de {ent}", rng)
                                ctx_t = f" en {title}" if title and fold(title) not in fold(suj) else ""
                                q = f"¿Qué {suj}{ctx_t} consta en la memoria?"
                                bucket.append({"tipo": "pos", "subtipo": "tabla", "pregunta": q,
                                               "doc_id": did, "file": d.get("file", ""), "valor": val})
                                break
                continue
            cab_tabla = None

            if _tiene_codigo_estricto(ln):
                continue

            # 1. Importes
            m = _IMPORTE_RE.search(ln)
            if m:
                val = m.group(0).strip()
                suj = _sujeto_de_linea(ln, val, title, section, secciones_repetidas)
                if suj and len(_palabras(suj)) >= 2 and fold(val) not in fold(suj):
                    q = rng.choice(plantillas_importe).format(s=_reformular_ligero(suj, rng))
                    bucket.append({"tipo": "pos", "subtipo": "importe", "pregunta": q,
                                   "doc_id": did, "file": d.get("file", ""), "valor": val})
                    continue

            # 2. Fechas / horarios
            m = _FECHA_RE.search(ln)
            if m:
                val = m.group(0).strip()
                suj = _sujeto_de_linea(ln, val, title, section, secciones_repetidas)
                if suj and len(_palabras(suj)) >= 2 and fold(val) not in fold(suj):
                    q = rng.choice(plantillas_fecha).format(s=_reformular_ligero(suj, rng))
                    bucket.append({"tipo": "pos", "subtipo": "fecha", "pregunta": q,
                                   "doc_id": did, "file": d.get("file", ""), "valor": val})
                    continue

            # 3. Responsables / personas
            m_p1 = _PERSONA_LINEA_RE.match(_limpiar_md(ln))
            m_p2 = _PERSONA_PAR_RE.search(_limpiar_md(ln)) if not m_p1 else None
            if m_p1:
                rol, persona = m_p1.group(1).strip(), m_p1.group(2).strip()
                if fold(persona.split()[0]) not in _STOP_CAP and len(rol) >= 4:
                    suj = _reformular_ligero(f"{rol} ({title})" if title and fold(title) not in fold(rol) else rol, rng)
                    q = rng.choice(plantillas_persona).format(s=suj)
                    bucket.append({"tipo": "pos", "subtipo": "responsable", "pregunta": q,
                                   "doc_id": did, "file": d.get("file", ""), "valor": persona})
                    continue
            elif m_p2:
                persona, rol = m_p2.group(1).strip(), m_p2.group(2).strip()
                if fold(persona.split()[0]) not in _STOP_CAP and len(rol) >= 4:
                    suj = _reformular_ligero(f"{rol} en {title}" if title else rol, rng)
                    q = rng.choice(plantillas_persona).format(s=suj)
                    bucket.append({"tipo": "pos", "subtipo": "responsable", "pregunta": q,
                                   "doc_id": did, "file": d.get("file", ""), "valor": persona})
                    continue

            # 4. Cifras / porcentajes con unidad
            m = _CIFRA_RE.search(ln)
            if m:
                val = m.group(1).strip()
                suj = _sujeto_de_linea(ln, val, title, section, secciones_repetidas)
                if suj and len(_palabras(suj)) >= 2 and fold(val) not in fold(suj):
                    q = rng.choice(plantillas_cifra).format(s=_reformular_ligero(suj, rng))
                    bucket.append({"tipo": "pos", "subtipo": "cifra", "pregunta": q,
                                   "doc_id": did, "file": d.get("file", ""), "valor": val})
                    continue

            # 5. Hecho estructurado "Clave: Valor" (fallback universal para notas tecnicas o de gestion)
            m_kv = _CLAVE_VALOR_RE.match(_limpiar_md(ln))
            if m_kv:
                clave, val = m_kv.group(1).strip(), m_kv.group(2).strip(" .;")
                if (len(_palabras(clave)) >= 1 and len(_palabras(val)) >= 1
                        and fold(clave) not in _TITULO_GENERICO
                        and not fold(clave).startswith(("responde a", "confirmada", "fuente", "sustituye", "name"))):
                    ctx_t = f" en {title}" if title and fold(title) not in fold(clave) else ""
                    suj = _reformular_ligero(f"{clave}{ctx_t}", rng)
                    q = f"¿Cuál es el valor o detalle definido para {suj}?"
                    bucket.append({"tipo": "pos", "subtipo": "hecho", "pregunta": q,
                                   "doc_id": did, "file": d.get("file", ""), "valor": val[:60]})

    # Seleccion round-robin por familia de archivo (evita que 30 sprints/actas seriados acaparen la muestra)
    por_familia: dict[str, list[dict]] = {}
    for f in sorted(por_doc):
        items = por_doc[f]
        if not items:
            continue
        rng.shuffle(items)
        # Priorizar tipos especificos (importe, fecha, responsable, decision, cifra, tabla) sobre hecho generico
        items.sort(key=lambda x: x["subtipo"] == "hecho")
        por_familia.setdefault(_familia_archivo(f), []).extend(items)
    familias = sorted(por_familia)
    rng.shuffle(familias)
    out: list[dict] = []
    vistos_q: set[str] = set()
    progreso = True
    while progreso:
        progreso = False
        for fam in familias:
            while por_familia[fam]:
                item = por_familia[fam].pop(0)
                fq = fold(item["pregunta"])
                if fq not in vistos_q and not _tiene_codigo_estricto(item["pregunta"]):
                    vistos_q.add(fq)
                    out.append(item)
                    progreso = True
                    break
    return out


def _generar_negativas(docs: list[dict], vocab: set[str], texto_global_fold: str,
                       max_neg: int, rng: random.Random) -> list[dict]:
    """Genera negativas equilibradas entre entidad inventada, atributo ausente y premisa falsa."""
    entidades = _extraer_entidades_reales(docs)
    rng.shuffle(entidades)
    temas = [e for e, _ in entidades] or [
        _limpiar_md(d.get("title") or "") for d in docs if d.get("title")
    ]
    temas = [t for t in temas if t and fold(t) not in _TITULO_GENERICO and not _tiene_codigo_estricto(t)]
    if not temas:
        temas = ["el proyecto"]

    # 1. Entidades inventadas (verificadas 100 % ausentes del vocabulario)
    inv_disponibles = []
    for ent in _ENTIDADES_INVENTADAS:
        pals = [w for w in _palabras(ent) if len(w) >= 4]
        if pals and all(w not in vocab for w in pals):
            inv_disponibles.append(ent)
    rng.shuffle(inv_disponibles)

    plantillas_ent = (
        "¿Qué condiciones acordadas tiene {ent} en relación con {tema}?",
        "¿Cuál es la tarifa o importe asignado a {ent} para {tema}?",
        "¿Qué horario o calendario corresponde a {ent} en {tema}?",
        "¿Quién coordina la cuenta de {ent} dentro de {tema}?",
    )
    neg_ent: list[dict] = []
    for i, ent in enumerate(inv_disponibles):
        tema = temas[i % len(temas)]
        q = plantillas_ent[i % len(plantillas_ent)].format(ent=ent, tema=tema)
        neg_ent.append({"tipo": "neg", "subtipo": "neg_entidad", "pregunta": q, "entidad": ent, "tema": tema})

    # 2. Atributos que no constan para entidades reales del proyecto (verificados ausentes en todo el proyecto)
    attrs_ausentes = []
    for frase, prohibidas in _ATRIBUTOS_AUSENTES:
        if all(p not in texto_global_fold for p in prohibidas):
            attrs_ausentes.append((frase, prohibidas))
    rng.shuffle(attrs_ausentes)

    plantillas_attr = (
        "¿Cuál es {attr} para {ent}?",
        "¿Qué se estableció respecto a {attr} en {ent}?",
        "¿Cómo está definido {attr} de {ent}?",
    )
    neg_attr: list[dict] = []
    if entidades and attrs_ausentes:
        limite = min(len(attrs_ausentes), max(len(entidades), 8))
        for i in range(limite):
            ent, doc = entidades[i % len(entidades)]
            attr, _ = attrs_ausentes[i]
            q = plantillas_attr[i % len(plantillas_attr)].format(attr=attr, ent=ent)
            neg_attr.append({"tipo": "neg", "subtipo": "neg_atributo", "pregunta": q,
                             "entidad": ent, "doc_id": doc["id"], "file": doc.get("file", "")})

    # 3. Premisas falsas con valores alterados (verificando que el valor alterado no existe en la nota)
    neg_prem: list[dict] = []
    sec_files: dict[str, set[str]] = {}
    for d in docs:
        sf = fold(_limpiar_md(d.get("section") or ""))
        if sf:
            sec_files.setdefault(sf, set()).add(d.get("file") or d["id"])
    secciones_repetidas = {sf for sf, fs in sec_files.items() if len(fs) > 1}
    docs_copia = [d for d in docs if d.get("kind") in ("nota", "estado", "doc")
                  and "historico" not in (d.get("file") or "").lower()]
    rng.shuffle(docs_copia)
    plantillas_prem = (
        "¿Por qué se fijó en {falso} el parámetro de {suj}?",
        "¿Qué condiciones especiales aplican al tramo de {falso} en {suj}?",
        "¿Quién aprobó el cambio a {falso} para {suj}?",
    )
    usados_fam: set[str] = set()
    for d in docs_copia:
        fam = _familia_archivo(d.get("file") or d["id"])
        if fam in usados_fam:
            continue
        title = _limpiar_md(d.get("title") or "")
        section = _limpiar_md(d.get("section") or "")
        body = d.get("body") or ""
        texto_doc_f = fold(f"{title} {section} {body}")
        generado = False
        for ln in body.splitlines():
            ln = ln.strip()
            if not ln or ln.startswith("|") or _tiene_codigo_estricto(ln):
                continue
            # Alterar importe
            m = _IMPORTE_RE.search(ln)
            if m:
                orig = m.group(0).strip()
                num_m = re.search(r"\d+(?:[.,]\d+)?", orig)
                if num_m:
                    raw = num_m.group(0).replace(".", "").replace(",", ".")
                    try:
                        v = float(raw)
                        nuevo_v = int(round(v * 3.7 + 19)) if v >= 10 else round(v * 3.5 + 2.1, 2)
                        falso = f"{nuevo_v} €" if ("€" in orig or "eur" in orig.lower()) else f"{nuevo_v}"
                        if str(nuevo_v) not in texto_doc_f and str(nuevo_v) not in texto_global_fold:
                            suj = _sujeto_de_linea(ln, orig, title, section, secciones_repetidas)
                            if suj and len(_palabras(suj)) >= 2:
                                q = rng.choice(plantillas_prem).format(falso=falso, suj=_reformular_ligero(suj, rng))
                                neg_prem.append({"tipo": "neg", "subtipo": "neg_premisa", "pregunta": q,
                                                 "doc_id": d["id"], "valor_orig": orig, "valor_falso": falso})
                                usados_fam.add(fam)
                                generado = True
                                break
                    except ValueError:
                        pass
            # Alterar porcentaje / cifra
            m = _CIFRA_RE.search(ln)
            if m and not generado:
                orig = m.group(1).strip()
                num_m = re.match(r"(\d+(?:[.,]\d+)?)\s*(.+)", orig)
                if num_m:
                    raw, unidad = num_m.group(1).replace(".", "").replace(",", "."), num_m.group(2).strip()
                    try:
                        v = float(raw)
                        if "%" in unidad:
                            nuevo_v = 87 if v < 50 else 13
                        else:
                            nuevo_v = int(round(v * 4.3 + 17)) if v >= 5 else round(v * 4.5 + 3.0, 1)
                        falso = f"{nuevo_v} {unidad}"
                        if str(nuevo_v) not in texto_doc_f:
                            suj = _sujeto_de_linea(ln, orig, title, section, secciones_repetidas)
                            if suj and len(_palabras(suj)) >= 2:
                                q = rng.choice(plantillas_prem).format(falso=falso, suj=_reformular_ligero(suj, rng))
                                neg_prem.append({"tipo": "neg", "subtipo": "neg_premisa", "pregunta": q,
                                                 "doc_id": d["id"], "valor_orig": orig, "valor_falso": falso})
                                usados_fam.add(fam)
                                generado = True
                                break
                    except ValueError:
                        pass
            # Alterar mes
            m = _MES_RE.search(ln)
            if m and not generado:
                mes_orig = fold(m.group(1))
                idx_m = _MESES.index(mes_orig) if mes_orig in _MESES else 0
                for salto in (5, 7, 3, 9):
                    mes_falso = _MESES[(idx_m + salto) % 12]
                    if mes_falso not in texto_doc_f:
                        suj = _sujeto_de_linea(ln, m.group(1), title, section, secciones_repetidas)
                        if suj and len(_palabras(suj)) >= 2:
                            q = f"¿Qué condiciones se acordaron para el mes de {mes_falso} en {_reformular_ligero(suj, rng)}?"
                            neg_prem.append({"tipo": "neg", "subtipo": "neg_premisa", "pregunta": q,
                                             "doc_id": d["id"], "valor_orig": m.group(1), "valor_falso": mes_falso})
                            usados_fam.add(fam)
                            generado = True
                            break
                if generado:
                    break

            # Alterar ano
            m = _ANIO_RE.search(ln)
            if m and not generado:
                anio = int(m.group(1))
                falso_anio = str(anio + 6)
                if falso_anio not in texto_global_fold:
                    suj = _sujeto_de_linea(ln, m.group(1), title, section, secciones_repetidas)
                    if suj and len(_palabras(suj)) >= 2:
                        q = f"¿Qué acuerdos específicos entraron en vigor en {falso_anio} para {_reformular_ligero(suj, rng)}?"
                        neg_prem.append({"tipo": "neg", "subtipo": "neg_premisa", "pregunta": q,
                                         "doc_id": d["id"], "valor_orig": m.group(1), "valor_falso": falso_anio})
                        usados_fam.add(fam)
                        generado = True
                        break

    # Intercalar equitativamente los 3 subtipos hasta max_neg
    out: list[dict] = []
    vistos: set[str] = set()
    colas = [neg_attr, neg_prem, neg_ent]  # prioridad equilibrada empezando por las mas cercanas al dominio
    while len(out) < max_neg and any(colas):
        for cola in colas:
            while cola:
                item = cola.pop(0)
                fq = fold(item["pregunta"])
                if fq not in vistos and not _tiene_codigo_estricto(item["pregunta"]):
                    vistos.add(fq)
                    out.append(item)
                    break
            if len(out) >= max_neg:
                break
    return out[:max_neg]


def generar_conjunto_sintetico(docs: list[dict], max_pos: int = 16, max_neg: int = 24) -> dict:
    """Genera preguntas sinteticas positivas y negativas solo a partir de los docs activos del proyecto."""
    activos = [d for d in docs if (d.get("status") or "active") not in ("overturned", "superseded")]
    if not activos:
        return {"positivas": [], "negativas": [], "docs_activos": 0}
    huella = hashlib.sha256("|".join(sorted(str(d.get("id", "")) for d in activos)).encode("utf-8")).hexdigest()
    rng = random.Random(int(huella[:12], 16))

    textos = [f"{d.get('title', '')} {d.get('section', '')} {d.get('body', '')}" for d in activos]
    texto_global_fold = fold("\n".join(textos))
    vocab = _palabras(texto_global_fold)

    positivas = _extraer_hechos_positivos(activos, rng)[:max_pos]
    negativas = _generar_negativas(activos, vocab, texto_global_fold, max_neg, rng)
    return {
        "positivas": positivas,
        "negativas": negativas,
        "docs_activos": len(activos),
    }


# ---------------------------------------------------------------------
# Split Conformal Prediction (funcion pura, 100 % testeable sin ONNX)
# ---------------------------------------------------------------------
def cuantil_conformal_superior(valores: list[float], alpha: float) -> float:
    """Cuantil conformal de muestra finita para cota superior: elemento ceil((n+1)*(1-alpha)) en base 1."""
    if not valores:
        raise ValueError("lista vacia para cuantil conformal")
    s = sorted(float(v) for v in valores)
    n = len(s)
    k = math.ceil((n + 1) * (1.0 - alpha))
    idx = max(0, min(n - 1, k - 1))
    return s[idx]


def cuantil_conformal_inferior(valores: list[float], alpha: float) -> float:
    """Cuantil conformal de muestra finita para cota inferior: elemento floor((n+1)*alpha) en base 1."""
    if not valores:
        raise ValueError("lista vacia para cuantil conformal")
    s = sorted(float(v) for v in valores)
    n = len(s)
    k = math.floor((n + 1) * alpha)
    idx = max(0, min(n - 1, k - 1))
    return s[idx]


def _mediana(vals: list[float]) -> float | None:
    if not vals:
        return None
    s = sorted(float(v) for v in vals)
    m = len(s) // 2
    return s[m] if len(s) % 2 else 0.5 * (s[m - 1] + s[m])


def _clip(valor: float, minimo: float, maximo: float) -> float:
    return max(minimo, min(maximo, valor))


def calcular_umbrales_conformal(
    base: dict[str, float],
    pos_eval: list[dict],
    neg_eval: list[dict],
    params: dict | None = None,
) -> dict:
    """Calcula gate conformal S(l, g) = l + beta * g y cota firme `high` mediante Split Conformal Prediction.

    Mantiene `mid` y `gap` base intactos para no degradar `_lineas_vigentes`, `_seccion_sujeto` ni
    el suelo de zona gris; la calibracion por proyecto actua de forma acotada sobre la frontera de
    aceptacion (`score_min` en el plano logit-gap y `high` para aceptacion firme sin gap).

    `pos_eval`: lista de dicts {"logit": float, "gap": float, "doc_ok": bool, "llego_reranker": bool, ...}
    `neg_eval`: lista de dicts {"logit": float, "gap": float, "subtipo": str, "llego_reranker": bool, ...}
    """
    cfg = {**DEFAULT_PARAMS, **(params or {})}
    cotas = {**DEFAULT_PARAMS["cotas"], **((params or {}).get("cotas") or {})}

    pos_rer = [x for x in pos_eval if x.get("llego_reranker")]
    pos_ok = [x for x in pos_rer if x.get("doc_ok")]
    pos_err = [x for x in pos_rer if not x.get("doc_ok")]
    neg_rer = [x for x in neg_eval if x.get("llego_reranker")]

    e_neg = list(neg_rer)
    if cfg.get("usar_pos_err_como_neg", False):
        e_neg.extend(pos_err)

    b_high, b_mid, b_gap = float(base["high"]), float(base["mid"]), float(base["gap"])
    beta = float(cfg["score_beta"])
    s_base = round(b_mid + beta * b_gap, 4)

    resumen = {
        "n_pos_gen": len(pos_eval),
        "n_pos_eval": len(pos_rer),
        "n_pos_ok": len(pos_ok),
        "n_pos_err": len(pos_err),
        "n_neg_gen": len(neg_eval),
        "n_neg_eval": len(neg_rer),
        "n_e_neg": len(e_neg),
        "med_pos_logit": round(_mediana([x["logit"] for x in pos_ok]), 4) if pos_ok else None,
        "med_pos_gap": round(_mediana([x["gap"] for x in pos_ok]), 4) if pos_ok else None,
        "med_neg_logit": round(_mediana([x["logit"] for x in e_neg]), 4) if e_neg else None,
        "med_neg_gap": round(_mediana([x["gap"] for x in e_neg]), 4) if e_neg else None,
    }

    base_out = {"high": b_high, "mid": b_mid, "gap": b_gap, "score_beta": beta, "score_min": s_base}
    if len(e_neg) < int(cfg["min_neg"]) or len(pos_ok) < int(cfg["min_pos"]):
        return {
            "base": base_out,
            "calibrado": dict(base_out),
            "delta": {"high": 0.0, "mid": 0.0, "gap": 0.0, "score_min": 0.0},
            "aplicado": False,
            "motivo": f"muestra insuficiente (e_neg={len(e_neg)}<{cfg['min_neg']} o pos_ok={len(pos_ok)}<{cfg['min_pos']})",
            "params": cfg,
            "resumen": resumen,
        }

    # 1. Score combinado S(l, g) = l + beta * g sobre las 3 familias de negativas y positivas acertadas
    s_neg = [float(x["logit"]) + beta * float(x["gap"]) for x in e_neg]
    s_pos = [float(x["logit"]) + beta * float(x["gap"]) for x in pos_ok]
    q_neg_score = cuantil_conformal_superior(s_neg, float(cfg["alpha_score"]))
    q_pos_score = cuantil_conformal_inferior(s_pos, float(cfg["alpha_pos"]))

    # Proteccion de cobertura: si q_neg_score invade la cola inferior de positivas, promediar
    target_score = 0.5 * (q_neg_score + q_pos_score) if (cfg.get("proteger_pos", True) and q_neg_score > q_pos_score) else q_neg_score

    # 2. Rama high (aceptacion firme sin exigir gap): cuantil superior sobre logits negativos
    logits_neg_all = [float(x["logit"]) for x in e_neg]
    q_neg_high = cuantil_conformal_superior(logits_neg_all, float(cfg["alpha_high"]))
    target_high = q_neg_high

    # 3. Contraccion Empirical Bayes hacia el prior base segun tamano de muestra efectivo
    n_eff = float(min(len(e_neg), len(pos_ok) * 2))
    n0 = float(cfg["n0_shrinkage"])
    w = n_eff / (n_eff + n0) if (n_eff + n0) > 0 else 0.0

    shrunk_score = s_base + w * (target_score - s_base)
    shrunk_high = b_high + w * (target_high - b_high)

    # 4. Cotas duras de seguridad respecto al umbral base del modelo
    c_score = cotas["score"]
    c_high = cotas["high"]
    cal_score = round(_clip(shrunk_score, s_base + float(c_score[0]), s_base + float(c_score[1])), 4)
    cal_high = round(_clip(shrunk_high, b_high + float(c_high[0]), b_high + float(c_high[1])), 4)

    resumen.update({
        "s_base": s_base,
        "q_neg_score": round(q_neg_score, 4),
        "q_pos_score": round(q_pos_score, 4),
        "q_neg_high": round(q_neg_high, 4),
        "peso_shrinkage": round(w, 4),
    })
    return {
        "base": base_out,
        "calibrado": {"high": cal_high, "mid": b_mid, "gap": b_gap, "score_beta": beta, "score_min": cal_score},
        "delta": {
            "high": round(cal_high - b_high, 4),
            "mid": 0.0,
            "gap": 0.0,
            "score_min": round(cal_score - s_base, 4),
        },
        "aplicado": True,
        "motivo": "",
        "params": cfg,
        "resumen": resumen,
    }


# ---------------------------------------------------------------------
# Persistencia en memoria/.mem/conformal.json y evaluacion en proyecto
# ---------------------------------------------------------------------
def ruta_conformal(root: Path, mem_mod=None) -> Path:
    if mem_mod is not None and hasattr(mem_mod, "mem_dir"):
        return mem_mod.mem_dir(root) / NOMBRE_ARCHIVO
    return root.resolve() / "memoria" / ".mem" / NOMBRE_ARCHIVO


def guardar_calibracion(root: Path, datos: dict, mem_mod=None) -> Path:
    ruta = ruta_conformal(root, mem_mod)
    ruta.parent.mkdir(parents=True, exist_ok=True)
    tmp = ruta.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(datos, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(ruta)
    return ruta


def leer_calibracion(root: Path, mem_mod=None) -> dict | None:
    ruta = ruta_conformal(root, mem_mod)
    if not ruta.is_file():
        return None
    try:
        return json.loads(ruta.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def _leer_docs_activos(conn) -> list[dict]:
    rows = conn.execute(
        "SELECT id, kind, file, title, description, section, body, status FROM docs "
        "WHERE status NOT IN ('overturned', 'superseded') ORDER BY file, ord"
    ).fetchall()
    cols = ("id", "kind", "file", "title", "description", "section", "body", "status")
    return [dict(zip(cols, r)) for r in rows]


def _generation(conn) -> str:
    row = conn.execute("SELECT value FROM meta WHERE key = 'generation'").fetchone()
    return str(row[0]) if row else "0"


def _evaluar_pregunta(ctx, mem_mod, q: dict, file_por_id: dict[str, str]) -> dict:
    res = mem_mod.search_ctx(ctx, q["pregunta"], limit=5)
    meta = res.get("meta") or {}
    rer_info = meta.get("_rer") or {}
    notas = rer_info.get("notas") or {}
    base_out = {
        "tipo": q["tipo"],
        "subtipo": q.get("subtipo", ""),
        "llego_reranker": bool(notas),
    }
    if not notas:
        return base_out
    top_id, (top_logit, top_gap) = max(notas.items(), key=lambda kv: kv[1][0])
    base_out.update({
        "logit": round(float(top_logit), 4),
        "gap": round(float(top_gap), 4),
        "med_pool": round(float(rer_info.get("med", 0.0)), 4),
        "top_id": top_id,
    })
    if q["tipo"] == "pos":
        doc_ok = (top_id == q.get("doc_id")) or (
            bool(q.get("file")) and file_por_id.get(top_id) == q.get("file")
        )
        base_out["doc_ok"] = bool(doc_ok)
        src_pair = notas.get(q.get("doc_id", ""))
        if src_pair is not None:
            base_out["src_logit"] = round(float(src_pair[0]), 4)
            base_out["src_gap"] = round(float(src_pair[1]), 4)
    return base_out


def calibrar_proyecto(
    root: Path,
    mem_mod,
    params: dict | None = None,
    guardar_muestras: bool = False,
) -> dict:
    """Ejecuta la calibracion conformal sintetica completa sobre un proyecto ya indexado.

    No modifica los documentos ni registra consultas en logs. Guarda `memoria/.mem/conformal.json`.
    """
    t0 = time.perf_counter()
    root = root.resolve()
    cfg = {**DEFAULT_PARAMS, **(params or {})}
    if os.environ.get("MEM_CONFORMAL_MUESTRAS") == "1":
        guardar_muestras = True

    prev_no_log = os.environ.get("MEM_NO_LOG")
    prev_conformal = os.environ.get("MEM_CONFORMAL")
    os.environ["MEM_NO_LOG"] = "1"
    # Desactivar aplicacion previa durante la calibracion para medir scores crudos del modelo base
    os.environ["MEM_CONFORMAL"] = "0"
    try:
        with mem_mod.Ctx(root, index=False) as ctx:
            rer = mem_mod.get_reranker_ctx(ctx.cfg)
            if rer is None:
                ms = round((time.perf_counter() - t0) * 1000.0, 1)
                return {
                    "version": VERSION_CONFORMAL,
                    "modelo": "",
                    "generation": _generation(ctx.conn),
                    "aplicado": False,
                    "motivo": "reranker no disponible",
                    "calibracion_ms": ms,
                }
            base = {"high": float(rer["high"]), "mid": float(rer["mid"]), "gap": float(rer["gap"])}
            docs = _leer_docs_activos(ctx.conn)
            gen = _generation(ctx.conn)
            sint = generar_conjunto_sintetico(docs, max_pos=int(cfg["max_pos"]), max_neg=int(cfg["max_neg"]))
            file_por_id = {d["id"]: d.get("file", "") for d in docs}

            pos_eval = [_evaluar_pregunta(ctx, mem_mod, q, file_por_id) for q in sint["positivas"]]
            neg_eval = [_evaluar_pregunta(ctx, mem_mod, q, file_por_id) for q in sint["negativas"]]
    finally:
        if prev_no_log is None:
            os.environ.pop("MEM_NO_LOG", None)
        else:
            os.environ["MEM_NO_LOG"] = prev_no_log
        if prev_conformal is None:
            os.environ.pop("MEM_CONFORMAL", None)
        else:
            os.environ["MEM_CONFORMAL"] = prev_conformal

    cal = calcular_umbrales_conformal(base, pos_eval, neg_eval, cfg)
    ms = round((time.perf_counter() - t0) * 1000.0, 1)
    cal["resumen"]["docs_activos"] = sint["docs_activos"]
    cal["resumen"]["calibracion_ms"] = ms
    salida = {
        "version": VERSION_CONFORMAL,
        "modelo": rer["name"],
        "generation": gen,
        **cal,
        "calibracion_ms": ms,
    }
    if guardar_muestras:
        salida["muestras"] = {"pos": pos_eval, "neg": neg_eval}
    guardar_calibracion(root, salida, mem_mod)
    return salida
