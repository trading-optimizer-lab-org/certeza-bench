"""Motor de memoria de certeza (local, sin dependencias obligatorias).

Se copia tal cual en cada proyecto (`memoria/mem.py`), por eso es un unico archivo.

Piezas:
- Indice SQLite FTS5 incremental (memoria/.mem/index.sqlite, fuera de git) con cache por
  mtime+tamano+hash y reconstruccion transaccional (nunca borra la base abierta en WAL).
- Decisiones en decisiones.jsonl: solo se anaden lineas, cadenas `supersedes` validadas,
  bifurcaciones y lineas corruptas detectadas.
- Concurrencia: bloqueo del sistema operativo (msvcrt / fcntl) que se libera solo si el
  proceso muere, escrituras atomicas y buzon idempotente para chats paralelos.
- Busqueda en capas: lexica (FTS5 + BM25) y, si hay modelos ONNX instalados, semantica
  (bi-encoder + reranker) con umbrales que se adaptan al tamano del corpus.
- `ask`: devuelve el pasaje completo (frase entera, con su seccion) del mejor resultado.
- Vigilante determinista (`lint`), presupuesto de arranque (`boot`) y estado (`estado`).
"""
from __future__ import annotations

import collections
import json
import math
import os
import re
import sqlite3
import sys
import time
from pathlib import Path, PurePosixPath

_LAZY_STDLIB = frozenset({
    "argparse", "copy", "csv", "hashlib", "io", "secrets", "subprocess", "tempfile", "threading", "unicodedata",
    "urllib",
})


def __getattr__(name: str):
    if name in _LAZY_STDLIB:
        mod = __import__(name)
        globals()[name] = mod
        return mod
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


class _LRE:
    """Regex compilada bajo demanda: evita compilar decenas de patrones no usados al importar."""
    __slots__ = ("_pat", "_flags", "_rx")

    def __init__(self, pattern: str, flags: int = 0):
        self._pat = pattern
        self._flags = flags
        self._rx = None

    def _get(self):
        rx = self._rx
        if rx is None:
            rx = re.compile(self._pat, self._flags)
            self._rx = rx
        return rx

    def search(self, *a, **k):
        return self._get().search(*a, **k)

    def match(self, *a, **k):
        return self._get().match(*a, **k)

    def fullmatch(self, *a, **k):
        return self._get().fullmatch(*a, **k)

    def findall(self, *a, **k):
        return self._get().findall(*a, **k)

    def finditer(self, *a, **k):
        return self._get().finditer(*a, **k)

    def sub(self, *a, **k):
        return self._get().sub(*a, **k)

    def subn(self, *a, **k):
        return self._get().subn(*a, **k)

    def split(self, *a, **k):
        return self._get().split(*a, **k)

    @property
    def pattern(self) -> str:
        return self._pat

    @property
    def flags(self) -> int:
        return self._get().flags

    @property
    def groups(self) -> int:
        return self._get().groups

    @property
    def groupindex(self):
        return self._get().groupindex


def _lre(pattern: str, flags: int = 0) -> _LRE:
    return _LRE(pattern, flags)

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

MOTOR_VERSION = "1.0.0"  # fuente unica: pyproject.toml (sincronizado por ensamblar_mem.py)
KB = 1024
BOOT_TARGET_KB = 12
LIMITES = {
    "memoria/estado*.md": 4 * KB,
    "memoria/lecciones.md": 3 * KB,
    "AGENTS.md": 6 * KB,
    "CLAUDE.md": 2 * KB,
}
LINEA_LARGA = 400
DIAS_CADUCA = 30
FECHA_PLANTILLA = "2026-11-23"

ID_HEX = 12  # 48 bits: probabilidad de colision ~4e-8 con 5.000 secciones
SCHEMA_VERSION = 6
MAX_QUERY_CHARS = 500
MAX_QUERY_TOKENS = 24
SNIPPET_CHARS = 110
ASK_MAX_CHARS = 280
ASK_MAX_ALTS = 5  # reformulaciones (--alt) que prueba ask como mucho
LISTADO_FILTRO_ON = True  # listado con condicion sobre una columna de tabla (numero o si/no)
LISTADO_RESERVA_ON = True  # listado con condicion: primero la seccion de la nota con la tabla que la cumple
LISTADO_TIPO_ON = True  # listado de varias filas: no se le exige el tipo de dato de una palabra suelta
LISTADO_BLOQUES_ON = True  # listado repartido: misma etiqueta en otras secciones o notas
CITA_TIPO_ON = True  # salto por [[enlace]]: primero la seccion del destino con el tipo de dato pedido
SALTO_HERMANA_ON = True  # multisalto en 2 pasos por una seccion hermana que cita otro documento
CRONO_ON = True  # modo temporal sobre cronologias (antes de, dejamos de, en <mes>, cuando)
ASK_HARD_CAP = 600
# Listados: si la pregunta pide una lista, todos o cuantos y varias filas de una tabla casan igual de bien, `ask`
# devuelve la cabecera y hasta LISTADO_FILAS filas (dentro de LISTADO_MAX_CHARS) en vez de una sola.
LISTADO_FILAS = 5
LISTADO_MAX_CHARS = 600
# Reservas: otras secciones aceptadas de una nota que ya esta en la lista; `ask` las prueba si la primera no pasa
# la validacion del pasaje (entidad, calificadores, celda vacia) antes de pasar al siguiente documento.
SECCION_RESERVAS = 3
# Zona gris de `ask`: si se abstiene por el umbral del reranker, ensena hasta 3 pasajes cortos para que el agente
# decida si alguno contesta. No cuenta como respuesta (top sigue en None).
ZONA_GRIS_MAX = 5
ZONA_GRIS_CHARS = 120
# Micro-ventana de cada candidato de zona gris: la frase que eligio el reranker y la mejor otra linea de su trozo,
# en el orden del documento (un dato que se reparte en dos lineas, o el vecino que responde de verdad).
ZONA_GRIS_VENTANA = 180
# Respuesta [VERIFICA] (nota media + salto): tambien ensena aparte la alternativa siguiente del reranker con su
# micro-ventana. No cambia la respuesta; FIRME no paga nada. Fijado en dev (2026-12-10): la primera alternativa
# trae 5 de los 6 rescates; las tres siguientes, 1 mas por un 36 % mas de tokens por acierto del techo.
VERIFICA_ALTERNATIVAS = 1
# Solo para medir (evaluar.py): candidatos de zona gris que se calculan de mas, fuera del texto (top-5 frente a top-3).
ZONA_GRIS_MEDIR = 0
# Solo para medir (turbo_bench.py): meta["traza"] con la ruta, el trozo del reranker, la linea elegida y el top-15
# de candidatos. Apagado no cambia nada; encendido tampoco cambia la respuesta, solo anade datos a meta.
TRAZA = False
TRAZA_CANDIDATOS = 15
TRAZA_TEXTO = 1500
_PERFIL: dict = {}  # solo con TRAZA: ms y llamadas a los modelos en la consulta en curso
ZONA_GRIS_AVISO = "[ZONA GRIS — verifica si alguno responde exactamente; si no, responde que no consta]"
# Ola 2 (docs/ola2-techo-entrega.md). Abstencion del filtro de entidades: los pasajes que el reranker acepto y nombran
# la entidad van a la zona gris aunque no repitan otra palabra de la consulta.
GRIS_ENTIDAD = True
# Pares del reranker en paralelo: sesion de 1 hilo y hasta onnx_hilos() pares a la vez (mismas notas que en serie).
RERANK_PARALELO = True
# Textos del embedder en paralelo: sesion de 1 hilo + pool LPT en lotes (0.0 diff exacto y concurrencia real).
EMBED_PARALELO = True
# Ola 3 y Ola 4 (docs/ola3-4-optimizador.md): cada pieza tras su interruptor. Las que no pasaron la ablacion
# (0 aciertos perdidos y 0 erroneas nuevas en dev, retirada, estres y calibracion) quedan en False.
UNIDAD_ON = True  # 2: "cuantos/cuantas <nombre>" exige un numero junto a ese nombre o su unidad
UNIDAD_V2_ON = True  # Ola 5: excluye unidades de tiempo (conversiones) y compara idioma del pasaje, no del corpus
PERSONA_ON = True  # 2: "quien/who" exige un nombre propio que no este en la consulta, o una organizacion o cargo
PERSONA_V2_ON = True  # Ola 5: "que <empresa/constructora/firma/proveedor...>" tambien pide nombre propio u org
IMPORTE_V2_ON = True  # 2: "cuanto" o "que/cual es" + sueldo, salario, cuota u honorarios piden un importe
IMPORTE_V3_ON = True  # Ola 5: verbos de coste/pago en pasado ("cuanto se pago/costo/encarecio") piden importe
PREMISA_V2_ON = True  # 3: premisa antes que tipo; "sin" no niega; "se retira" y "aplazado" desmienten
PREMISA_V3_ON = True  # Ola 5: "no tiene"/"prohibido" desmienten; pregunta con premisa negativa refutada por afirmacion
CONSENSO_PARAFRASIS_ON = True  # Ola 5: consenso bi-encoder + cross-encoder en parafrasis/bilingue sin solape lexico
DEC_PORQUE_ON = True  # Ola 5: en preguntas causales ("por que") incluye la linea "Por que:" de la decision
DEC_SIN_SUSTITUIDO_ON = True  # Ola 5: omite clausula "Sustituye a la decision anterior: ..." salvo pregunta historica
IDENT_ESPACIO_ON = True  # Ola 5: codigos alfanumericos con espacios y minusculas ("exp 1062", "albu 551028 3")
PERIODO_TARIFA_ON = True  # Ola 5: exige coherencia de periodo en tarifas ("al ano" vs "al mes") y proximo vs ultimo
FUENTE_ON = True  # 4: "segun X" ordena primero la fuente X entre los aceptados
VIGENTE_CADUCA_ON = True  # 5: estado con nota >= medio delante de una nota caducada que encabeza
FIRME_DOBLE_ON = True  # 6: FIRME solo con nota alta, o atajo + tipo + nota >= medio
ENTIDAD_TITULO_ON = True  # 7: sin el +10 a la linea que repite la entidad si ya esta en el titulo de la seccion
GRIS_COMPACTA_ON = True  # 9: aviso corto y candidatos de la misma nota bajo un solo titulo
LISTA_ON = False  # 12: modo lista explicito (descartada: +1 acierto y +2 erroneas en el estres)
CACHE_ON = True  # 14: cache determinista de notas del reranker por (consulta, texto) y de respuestas
CACHE_PARES_MAX = 4096
CACHE_RESPUESTAS_MAX = 256
CACHE_RESPUESTAS_TTL = 300.0  # segundos
ZONA_GRIS_AVISO_CORTO = "[ZONA GRIS]"
VERIFICA_PASAJE_ON = False  # 8: descartada: no separa (con tau -0,6, -1 erronea pero -1 acierto en anti_overfit)
VERIFICA_PASAJE_MEDIR = False  # 8: solo mide (TRAZA): nota del pasaje en todas las respuestas
VERIFICA_PASAJE_TAU = -2.0
GRIS_ADAPTATIVA_ON = False  # 10: descartada: -15 % de tokens pero pierde rescates del techo (7 con el 0,3)
GRIS_MARGEN = 0.5
GRIS_MARGEN_ALT = 0.3
HERMANAS_EVIDENCIA_ON = False  # 13: descartada: 0 aciertos y -1 en retirada
RERANK_DOS_TANDAS_ON = False  # 15: descartada: mismas respuestas y -2 % de mediana, dentro del ruido
RERANK_TANDA1 = 6
RERANK_PARADA_MARGEN = 1.0
RERANK_MAX_LEN = 160  # truncado del cross-encoder (128 perdio techo y aciertos en dev/dev2)
RERANK_PODA_ON = True  # poda en 2 fases con anclas de cola (conserva mediana y salta cola cuando ya decide)
RERANK_PODA_TOP = 4  # candidatos prioritarios puntuados en fase 1 (+ 2 anclas de cola = 6 pares max en fase 1)
RERANK_SALTO_ON = True  # salto seguro del cross-encoder cuando lexico valido + denso alto/separado ya deciden
SEM_VEC_Q8_ON = True  # almacena vectores en int8 simetrico + escala float32 (774 B vs 1.536 B f16, retrocompatible)
ID_ESTRICTO_POOL_ON = True  # acota el pool del reranker a candidatos con el codigo estricto cuando hay >= 3 secciones
RERANK_SIN_DESC_ON = False  # 16: descartada: -5 aciertos en dev y -2 en benchmark
ORT_MEMORIA_ON = False  # 17: descartada: RAM igual (-1 MB) y +15 % de mediana
CONVERSACION_CONTEXTO_ON = False  # 18: descartada: -13 aciertos en dev+dev2 y LoCoMo turno@1 41 -> 31 %
HABLANTE_ON = False  # 19: descartada: LoCoMo adversarial igual (60,8 -> 60,5 %)
CONVERSACION_MIN_TURNOS = 8
CONVERSACION_TURNO_CHARS = 400
CONVERSACION_CONTEXTO_CHARS = 160

# Lo que es "dato de memoria": se indexa, se escanea en busca de secretos y se respalda en la nube.
DATA_SUFFIXES = frozenset({".md", ".jsonl", ".json", ".txt", ".csv"})
EXCLUDED_PARTS = frozenset({".mem", ".git", "__pycache__", "node_modules", ".venv", "venv"})
MAX_DATA_FILE_BYTES = 5 * 1024 * 1024
# Documentos que se buscan con `ask` (memoria/documentos y extra_dirs). Los binarios se indexan SOLO en el
# SQLite local: no estan en DATA_SUFFIXES, asi que nunca entran en data_files(), scan_secrets() ni la nube.
DOC_TEXT_SUFFIXES = frozenset({".md", ".txt", ".csv", ".tsv"})
DOC_BIN_SUFFIXES = frozenset({".pdf", ".docx", ".xlsx"})
MAX_DOC_BIN_BYTES = 20 * 1024 * 1024
DOC_CHUNK_CHARS = 1500
DOC_TABLE_ROWS = 25
_DOC_LIBS = ("pypdf", "pymupdf", "fitz", "docx", "openpyxl")
_WIN_RESERVED = frozenset({
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
    "CONIN$", "CONOUT$",
})
OVERTURNED_STATUSES = frozenset({"overturned", "superseded", "anulada", "superada"})

SECRETOS = _lre(
    r"((?<![A-Za-z0-9_-])sk-(?:ant-)?[A-Za-z0-9_-]{20,}|\bghp_[A-Za-z0-9]{30,}|\bgithub_pat_[A-Za-z0-9_]{30,}"
    r"|\bAKIA[0-9A-Z]{16}\b|\bxox[bp]-[A-Za-z0-9-]{20,}|\bAIza[0-9A-Za-z_-]{35}|-----BEGIN [A-Z ]*PRIVATE KEY"
    r"|\bBearer\s+[A-Za-z0-9._~+/-]{24,}|\bsk_live_[A-Za-z0-9]{16,}|\bglpat-[A-Za-z0-9_-]{20,}"
    r"|\beyJ[\w-]+\.eyJ[\w-]+\.)"
)
# Credencial etiquetada, tambien como campo JSON entrecomillado ("api_key": "...") y con prefijo de variable de
# entorno (OPENAI_API_KEY=, DB_PASSWORD=): basta con que no la preceda una letra; `\b` no veia tras "_".
ASIGNACION = _lre(
    r"(?i)(?<![A-Za-z])(password|passwd|contrase(?:ña|na)|api[_ -]?key|access[_ -]?key|client[_ -]?secret|private[_ -]?key"
    r"|auth[_ -]?token|secret|token)['\"]?\s*[:=]\s*['\"]?([^\s'\"`,;)]{12,})"
)
TIEMPO_RELATIVO = _lre(
    r"(?i)\b(hoy|anteayer|ayer|pasado mañana|mañana|esta semana|este mes|ahora mismo|today|yesterday|tomorrow)\b"
)
# Usos que no caducan: "la fecha de hoy", "a día de hoy", y "mañana" como parte del día
# ("cada mañana", "por la mañana", "la mañana siguiente", "turno de mañana", "mañana/tarde").
# "Esta mañana" sí es relativa. Tampoco cuenta si lleva la fecha al lado ("mañana (2026-12-09)")
# o si va dentro de una cita entre comillas latinas («Gestionamos para mañana»).
_REL_NOMINAL_ANTES = _lre(r"(?i)\b(?:fecha|d[ií]a|jornada)\s+de\s+$")
_MANANA_NOMBRE_ANTES = _lre(
    r"(?i)(?:\b(?:el|la|una|cada|toda|media|buena|otra|esa|aquella|misma|primera|cualquier)\s+"
    r"|\b(?:horario|turno)\s+de\s+|\btarde\s*(?:/|\b[yo]\b)\s*)$")
_MANANA_NOMBRE_DESPUES = _lre(r"(?i)\s+(?:siguiente|anterior)\b|\s*(?:/|\b[yo]\b)\s*(?:de\s+)?tarde\b")
_FECHA_AL_LADO = _lre(r"\W{0,3}(?:\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}\b)")


def relative_time_hits(text: str) -> list[str]:
    """Palabras de tiempo relativo que caducan ('hoy se hizo', 'ayer', 'mañana toca')."""
    hits = []
    for m in TIEMPO_RELATIVO.finditer(text):
        palabra = m.group(1).lower()
        antes = text[max(0, m.start() - 30):m.start()]
        linea = text[text.rfind("\n", 0, m.start()) + 1:m.start()]
        if linea.count("«") > linea.count("»") or _FECHA_AL_LADO.match(text, m.end()):
            continue
        if palabra in ("hoy", "ayer", "mañana") and _REL_NOMINAL_ANTES.search(antes):
            continue
        if palabra == "mañana" and (_MANANA_NOMBRE_ANTES.search(antes)
                                    or _MANANA_NOMBRE_DESPUES.match(text, m.end())):
            continue
        hits.append(m.group(0))
    return hits
DEC_REF_RE = _lre(r"\bdec-[0-9a-f]{6,16}\b")
QUERY_TOKEN_RE = _lre(r"\w{2,}|\b\d\b")
WORD_RE = _lre(r"\w+")

# Pesos BM25 en el orden de columnas de docs_fts: id (UNINDEXED), title, description, section, body.
BM25_WEIGHTS = (0.0, 10.0, 5.0, 2.5, 1.0)
ESTADO_TEMA_BOOST = 1.30  # seccion de estado/pendientes cuyo titulo cubre la consulta: lo vigente gana a decisiones viejas
QUERY_STOPWORDS = {
    "de", "la", "el", "en", "y", "a", "los", "las", "del", "un", "una", "por", "para",
    "con", "se", "que", "es", "al", "lo", "como", "mas", "pero", "si", "su", "o", "mi",
    "cual", "donde", "cuando", "sobre", "hay", "esta", "este", "son",
}

# Tesauro generico de lengua (sin marcas ni sectores). Lo especifico de un negocio va en
# "synonyms" de memoria/.mem-config.json de ese proyecto.
DEFAULT_SYNONYMS: dict[str, list[str]] = {
    "login": ["auth", "autenticacion", "sesion", "credenciales", "acceso"],
    "auth": ["login", "autenticacion", "sesion", "token", "jwt"],
    "error": ["fallo", "bug", "excepcion", "crash", "incidencia"],
    "bug": ["error", "fallo", "defecto", "incidencia"],
    "bd": ["db", "sqlite", "postgres", "base", "datos", "sql"],
    "db": ["bd", "sqlite", "postgres", "base", "sql"],
    "deploy": ["despliegue", "produccion", "release", "publish"],
    "despliegue": ["deploy", "produccion", "release"],
    "backup": ["copia", "respaldo"],
    "test": ["prueba", "pruebas", "eval", "verificacion"],
    "hook": ["gancho", "settings", "posttooluse", "precompact"],
    "correo": ["email", "emails", "mail", "mensaje"],
    "escribir": ["redactar", "contestar", "responder"],
    "precio": ["coste", "importe", "tarifa"],
    "pagar": ["abonar", "pago", "transferencia"],
}
# Numeros basicos escritos con letra <-> cifra (en la consulta y en el texto valen igual).
NUM_PALABRAS = {"cero": "0", "uno": "1", "dos": "2", "tres": "3", "cuatro": "4", "cinco": "5", "seis": "6",
                "siete": "7", "ocho": "8", "nueve": "9", "diez": "10", "once": "11", "doce": "12", "trece": "13",
                "catorce": "14", "quince": "15", "dieciseis": "16", "diecisiete": "17", "dieciocho": "18",
                "diecinueve": "19", "veinte": "20", "veintiuno": "21", "veintidos": "22", "veintitres": "23",
                "veinticuatro": "24", "veinticinco": "25", "veintiseis": "26", "veintisiete": "27",
                "veintiocho": "28", "veintinueve": "29", "treinta": "30", "cuarenta": "40", "cincuenta": "50",
                "sesenta": "60", "setenta": "70", "ochenta": "80", "noventa": "90", "cien": "100",
                "doscientos": "200", "trescientos": "300", "cuatrocientos": "400", "quinientos": "500",
                "seiscientos": "600", "setecientos": "700", "ochocientos": "800", "novecientos": "900",
                "mil": "1000"}
_NUM_CIFRAS = {v: k for k, v in NUM_PALABRAS.items()}
# Numeros en ingles (solo palabra -> cifra: la cifra se sigue escribiendo en espanol).
NUM_INGLES = {"one": "1", "two": "2", "three": "3", "four": "4", "five": "5", "six": "6", "seven": "7", "eight": "8",
              "nine": "9", "ten": "10", "eleven": "11", "twelve": "12", "thirteen": "13", "fourteen": "14",
              "fifteen": "15", "sixteen": "16", "seventeen": "17", "eighteen": "18", "nineteen": "19",
              "twenty": "20", "thirty": "30", "forty": "40", "fifty": "50", "sixty": "60", "seventy": "70",
              "eighty": "80", "ninety": "90", "hundred": "100", "thousand": "1000"}
# Ordinales 1-10 en letra (masculino, femenino y apocope) <-> "1º", "1ª".
ORDINALES = {"primero": 1, "primera": 1, "primer": 1, "segundo": 2, "segunda": 2, "tercero": 3, "tercera": 3,
             "tercer": 3, "cuarto": 4, "cuarta": 4, "quinto": 5, "quinta": 5, "sexto": 6, "sexta": 6,
             "septimo": 7, "septima": 7, "octavo": 8, "octava": 8, "noveno": 9, "novena": 9, "decimo": 10,
             "decima": 10}
_ORDINAL_CIFRA_RE = _lre(r"(\d{1,2})[ºª]")
_MILES_RE = _lre(r"\d{1,3}(?:\.\d{3})+")
# Meses (espanol e ingles) con sus abreviaturas. Fuera quedan las ambiguas: "mar" y "set" son palabras
# corrientes, "may" y "march" tambien en ingles, y "dec" es el prefijo de los ids de decision.
MESES = (("enero", "ene", "january", "jan"), ("febrero", "feb", "february"), ("marzo",), ("abril", "abr", "april", "apr"),
         ("mayo",), ("junio", "jun", "june"), ("julio", "jul", "july"), ("agosto", "ago", "august", "aug"),
         ("septiembre", "setiembre", "sep", "sept", "september"), ("octubre", "oct", "october"),
         ("noviembre", "nov", "november"), ("diciembre", "dic", "december"))
MES_NUM = {forma: i for i, grupo in enumerate(MESES, 1) for forma in grupo}
DIAS_SEMANA = (("lunes", "monday"), ("martes", "tuesday"), ("miercoles", "wednesday"), ("jueves", "thursday"),
               ("viernes", "friday"), ("sabado", "saturday"), ("domingo", "sunday"))
DIA_NUM = {forma: i for i, grupo in enumerate(DIAS_SEMANA) for forma in grupo}
_VERSION_TOK_RE = _lre(r"v?\d{1,3}(?:\.\d{1,3})+")


def word_variants(tok: str) -> list[str]:
    """Formas equivalentes de una palabra de la consulta: singular/plural ligero, numero en letra o cifra,
    mes completo o abreviado, version con o sin "v" y codigo pegado o separado ("7788kzt" = "7788 kzt").
    General para el espanol; no depende de ningun dominio ni proyecto."""
    t = tok.lower()
    f = fold(t)
    out = [t]
    partes = re.findall(r"\d+|[^\W\d_]+", f)
    if f in NUM_PALABRAS:
        out.append(NUM_PALABRAS[f])
    elif f in NUM_INGLES:
        out.append(NUM_INGLES[f])
    elif f in _NUM_CIFRAS:
        out.append(_NUM_CIFRAS[f])
        if len(f) >= 4:
            out.append(f"{int(f):,}".replace(",", "."))  # 1000 -> 1.000
    elif f.isdigit() and len(f) >= 4 and not (len(f) == 4 and 1900 <= int(f) <= 2099):
        out.append(f"{int(f):,}".replace(",", "."))  # 1500 -> 1.500 (miles con punto); los anos no
    elif f in ORDINALES:
        n = ORDINALES[f]
        out += [f"{n}º", f"{n}ª"]
    elif ("º" in f or "ª" in f) and _ORDINAL_CIFRA_RE.fullmatch(f):
        n = int(_ORDINAL_CIFRA_RE.fullmatch(f).group(1))
        out += sorted({w for w, k in ORDINALES.items() if k == n})
    elif f in MES_NUM:
        out += [m for m in MESES[MES_NUM[f] - 1] if m != f]
    elif f in DIA_NUM:
        out += [d for d in DIAS_SEMANA[DIA_NUM[f]] if d != f]
    elif "." in f and _MILES_RE.fullmatch(f) and not f.startswith("0"):
        out.append(f.replace(".", ""))  # 1.500 -> 1500
    elif "." in f and _VERSION_TOK_RE.fullmatch(f):
        v = f.lstrip("v")
        out.append(v if f.startswith("v") else "v" + v)
        if v.endswith(".0") and v.count(".") >= 2:
            out.append(v[:-2])  # 2.6.0 = 2.6
    elif 2 <= len(partes) <= 3 and any(p.isdigit() for p in partes) and any(p.isalpha() for p in partes):
        out.append(" ".join(partes))  # codigo pegado: 7788kzt -> 7788 kzt, brz1477 -> brz 1477
    elif len(f) >= 4 and f.isalpha():
        if f.endswith("es") and len(f) >= 6:
            out += [t[:-2], t[:-1]]  # proveedores -> proveedor, clases -> clase
        elif f.endswith("s"):
            out.append(t[:-1])  # vehiculos -> vehiculo
        else:
            out.append(t + "s")
            if f[-1] not in "aeiou":
                out.append(t + "es")  # proveedor -> proveedores
    return list(dict.fromkeys(out))


# Registros de extension (L02). Los modulos de motor/ se enganchan aqui y no tocan motor/cli.py.
# _EXTENSIONES_CLI: funciones registrar(sub, parsers) que se llaman, en el orden de MODULOS, despues de crear los
#   subcomandos de serie. `sub` permite anadir subcomandos (sub.add_parser) y `parsers` ({nombre: parser}) anadir
#   opciones a uno existente, por ejemplo parsers["ask"].add_argument(...). Devuelven None o {subcomando: manejador};
#   manejador(root, args) -> True si atendio la orden; con False sigue el siguiente y, al final, el de serie.
#   Los hooks (session-start, pre-compact, hook-check) y _semantic-worker no pasan por los manejadores.
# _AL_ARRANCAR: funciones f(root) -> list[str] de avisos extra para `arranque` y el hook session-start. Se anaden al
#   final, en orden de registro; si una falla, su aviso dice que fallo y el arranque sigue.
# Vacios no cambian nada: la salida y la ayuda son las de siempre.
_EXTENSIONES_CLI: list = []
_AL_ARRANCAR: list = []


