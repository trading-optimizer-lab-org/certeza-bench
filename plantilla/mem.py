# ARCHIVO GENERADO AUTOMATICAMENTE desde motor/ por ensamblar_mem.py — NO EDITAR A MANO.
# Edita los modulos en motor/ y ejecuta: python ensamblar_mem.py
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

import argparse
import collections
import copy
import csv
import hashlib
import io
import json
import math
import os
import re
import secrets
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
import urllib.parse
from pathlib import Path, PurePosixPath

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
# Ola 3 y Ola 4 (docs/ola3-4-optimizador.md): cada pieza tras su interruptor. Las que no pasaron la ablacion
# (0 aciertos perdidos y 0 erroneas nuevas en dev, retirada, estres y calibracion) quedan en False.
UNIDAD_ON = True  # 2: "cuantos/cuantas <nombre>" exige un numero junto a ese nombre o su unidad
PERSONA_ON = True  # 2: "quien/who" exige un nombre propio que no este en la consulta, o una organizacion o cargo
IMPORTE_V2_ON = True  # 2: "cuanto" o "que/cual es" + sueldo, salario, cuota u honorarios piden un importe
PREMISA_V2_ON = True  # 3: premisa antes que tipo; "sin" no niega; "se retira" y "aplazado" desmienten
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

SECRETOS = re.compile(
    r"((?<![A-Za-z0-9_-])sk-(?:ant-)?[A-Za-z0-9_-]{20,}|\bghp_[A-Za-z0-9]{30,}|\bgithub_pat_[A-Za-z0-9_]{30,}"
    r"|\bAKIA[0-9A-Z]{16}\b|\bxox[bp]-[A-Za-z0-9-]{20,}|\bAIza[0-9A-Za-z_-]{35}|-----BEGIN [A-Z ]*PRIVATE KEY"
    r"|\bBearer\s+[A-Za-z0-9._~+/-]{24,}|\bsk_live_[A-Za-z0-9]{16,}|\bglpat-[A-Za-z0-9_-]{20,}"
    r"|\beyJ[\w-]+\.eyJ[\w-]+\.)"
)
# Credencial etiquetada, tambien como campo JSON entrecomillado ("api_key": "...") y con prefijo de variable de
# entorno (OPENAI_API_KEY=, DB_PASSWORD=): basta con que no la preceda una letra; `\b` no veia tras "_".
ASIGNACION = re.compile(
    r"(?i)(?<![A-Za-z])(password|passwd|contrase(?:ña|na)|api[_ -]?key|access[_ -]?key|client[_ -]?secret|private[_ -]?key"
    r"|auth[_ -]?token|secret|token)['\"]?\s*[:=]\s*['\"]?([^\s'\"`,;)]{12,})"
)
TIEMPO_RELATIVO = re.compile(
    r"(?i)\b(hoy|anteayer|ayer|pasado mañana|mañana|esta semana|este mes|ahora mismo|today|yesterday|tomorrow)\b"
)
# Usos que no caducan: "la fecha de hoy", "a día de hoy", y "mañana" como parte del día
# ("cada mañana", "por la mañana", "la mañana siguiente", "turno de mañana", "mañana/tarde").
# "Esta mañana" sí es relativa. Tampoco cuenta si lleva la fecha al lado ("mañana (2026-12-09)")
# o si va dentro de una cita entre comillas latinas («Gestionamos para mañana»).
_REL_NOMINAL_ANTES = re.compile(r"(?i)\b(?:fecha|d[ií]a|jornada)\s+de\s+$")
_MANANA_NOMBRE_ANTES = re.compile(
    r"(?i)(?:\b(?:el|la|una|cada|toda|media|buena|otra|esa|aquella|misma|primera|cualquier)\s+"
    r"|\b(?:horario|turno)\s+de\s+|\btarde\s*(?:/|\b[yo]\b)\s*)$")
_MANANA_NOMBRE_DESPUES = re.compile(r"(?i)\s+(?:siguiente|anterior)\b|\s*(?:/|\b[yo]\b)\s*(?:de\s+)?tarde\b")
_FECHA_AL_LADO = re.compile(r"\W{0,3}(?:\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}\b)")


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
DEC_REF_RE = re.compile(r"\bdec-[0-9a-f]{6,16}\b")
QUERY_TOKEN_RE = re.compile(r"\w{2,}|\b\d\b")
WORD_RE = re.compile(r"\w+")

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
_ORDINAL_CIFRA_RE = re.compile(r"(\d{1,2})[ºª]")
_MILES_RE = re.compile(r"\d{1,3}(?:\.\d{3})+")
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
_VERSION_TOK_RE = re.compile(r"v?\d{1,3}(?:\.\d{1,3})+")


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
    elif _ORDINAL_CIFRA_RE.fullmatch(f):
        n = int(_ORDINAL_CIFRA_RE.fullmatch(f).group(1))
        out += sorted({w for w, k in ORDINALES.items() if k == n})
    elif f in MES_NUM:
        out += [m for m in MESES[MES_NUM[f] - 1] if m != f]
    elif f in DIA_NUM:
        out += [d for d in DIAS_SEMANA[DIA_NUM[f]] if d != f]
    elif _MILES_RE.fullmatch(f) and not f.startswith("0"):
        out.append(f.replace(".", ""))  # 1.500 -> 1500
    elif _VERSION_TOK_RE.fullmatch(f):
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


# =====================================================================
# UTILIDADES BASICAS
# =====================================================================
def strip_accents(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", text) if unicodedata.category(c) != "Mn")


def fold(text: str) -> str:
    return strip_accents((text or "").lower())


def word_set(text: str) -> set[str]:
    return {w for w in WORD_RE.findall(fold(text)) if len(w) >= 2 or w.isdigit()}


def decode_text(data: bytes) -> str:
    """Decodificacion tolerante: UTF-8 con o sin BOM y UTF-16 con BOM (lo que escribe por defecto la
    redireccion `>` de Windows PowerShell 5). Sin esto, una nota en UTF-16 no se encuentra al buscar
    y el detector de claves no ve lo que lleva dentro."""
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", errors="replace")
    return data.decode("utf-8-sig", errors="replace")


def read_text(path: Path) -> str:
    """Lectura unica de texto: UTF-8 con o sin BOM o UTF-16 con BOM, sin romper ante bytes raros. Saltos de
    linea universales como `open()` en modo texto: "\r\n" y "\r" pasan a "\n"."""
    return decode_text(path.read_bytes()).replace("\r\n", "\n").replace("\r", "\n")


class CodificacionError(ValueError):
    pass


def read_text_strict(path: Path) -> tuple[str, bool]:
    """Lectura para reescribir: devuelve (texto, tenia_bom_utf8). Acepta UTF-8 (con o sin BOM) y
    UTF-16 con BOM (se reescribira en UTF-8). Si no, error claro y el archivo no se toca."""
    data = path.read_bytes()
    try:
        if data.startswith((b"\xff\xfe", b"\xfe\xff")):
            text = data.decode("utf-16")
            if "\x00" in text:
                raise UnicodeDecodeError("utf-16", data, 0, len(data), "contiene caracteres nulos")
            return text, False
        text = data.decode("utf-8-sig")
        if "\x00" in text:  # UTF-16 sin BOM tambien es UTF-8 "valido": no se reescribe mezclando codificaciones
            raise UnicodeDecodeError("utf-8", data, 0, len(data), "contiene caracteres nulos (UTF-16 sin BOM?)")
        return text, data.startswith(b"\xef\xbb\xbf")
    except UnicodeDecodeError as exc:
        raise CodificacionError(
            f"{path} no esta en UTF-8 ({exc.reason}); no se ha tocado. Guardalo como UTF-8 y repite."
        ) from None


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _replace_retry(src: str | Path, dst: str | Path, tries: int = 40) -> None:
    for i in range(tries):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if i == tries - 1:
                raise
            time.sleep(0.05)


def write_atomic(path: Path, data: str | bytes) -> None:
    """Escribe en un temporal de la misma carpeta y lo sustituye de golpe."""
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = data.encode("utf-8") if isinstance(data, str) else data
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
        _replace_retry(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def is_within(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


class FileLock:
    """Bloqueo exclusivo del sistema operativo sobre un archivo.

    Windows usa msvcrt.locking y POSIX fcntl.flock. El sistema lo libera solo si el
    proceso muere, asi que no hace falta adivinar si un candado esta "huerfano".
    El archivo de candado no se borra nunca (borrarlo abre carreras).
    """

    def __init__(self, path: Path, timeout: float = 10.0, poll: float = 0.05):
        self.path = Path(path)
        self.timeout = timeout
        self.poll = poll
        self._fh = None

    def acquire(self, timeout: float | None = None) -> bool:
        wait = self.timeout if timeout is None else timeout
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fh = open(self.path, "a+b")
        deadline = time.monotonic() + max(0.0, wait)
        while True:
            try:
                self._os_lock(fh)
                self._fh = fh
                return True
            except OSError:
                if time.monotonic() >= deadline:
                    fh.close()
                    return False
                time.sleep(self.poll)

    def release(self) -> None:
        if self._fh is None:
            return
        try:
            self._os_unlock(self._fh)
        except OSError:
            pass
        self._fh.close()
        self._fh = None

    @staticmethod
    def _os_lock(fh) -> None:
        if os.name == "nt":
            import msvcrt

            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)

    @staticmethod
    def _os_unlock(fh) -> None:
        if os.name == "nt":
            import msvcrt

            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)

    def __enter__(self):
        if not self.acquire():
            raise TimeoutError(f"No se pudo adquirir el candado {self.path}")
        return self

    def __exit__(self, exc_type, exc, tb):
        self.release()


def mem_dir(root: Path) -> Path:
    return root / "memoria" / ".mem"


def lock_for(root: Path, name: str, timeout: float = 10.0) -> FileLock:
    return FileLock(mem_dir(root) / f"{name}.lock", timeout=timeout)


def find_project_root(start: Path | None = None) -> Path:
    p = (start or Path(__file__).resolve().parent).resolve()
    if p.name == "memoria":
        return p.parent
    for cand in [p, *p.parents]:
        if (cand / "memoria").is_dir():
            return cand
    return p


def load_config(root: Path) -> dict:
    cfg_path = root / "memoria" / ".mem-config.json"
    if not cfg_path.exists():
        return {}
    try:
        data = json.loads(read_text(cfg_path))
    except (OSError, json.JSONDecodeError):
        # Fail-closed: un config roto nunca sube a la nube un proyecto que quiza tenia "nube": false.
        return {"nube": False, "_error": "memoria/.mem-config.json no es JSON valido; nube desactivada hasta arreglarlo"}
    if not isinstance(data, dict):
        return {"nube": False, "_error": "memoria/.mem-config.json debe ser un objeto JSON; nube desactivada hasta arreglarlo"}
    return data


def get_code_repo(root: Path, cfg: dict) -> Path:
    cr = cfg.get("code_repo")
    if cr:
        p = Path(cr)
        return p if p.is_absolute() else (root / p).resolve()
    return root


_EXE_SIN_CWD_CACHE: dict = {}


def exe_sin_cwd(nombre: str) -> str | None:
    """Ruta absoluta de un ejecutable sin mirar la carpeta actual (M5). En Windows, CreateProcess y shutil.which de
    Python < 3.12 buscan primero en la carpeta actual: un git.exe dentro de un repositorio ajeno se ejecutaria. Se
    busca, en el orden de CreateProcess, en System32, en Windows y en las carpetas absolutas del PATH (nunca en la
    actual), y solo .exe o .com. None si no esta (la llamada falla como si no hubiera la herramienta). Fuera de
    Windows, el nombre tal cual."""
    if os.name != "nt":
        return nombre
    cwd = os.path.normcase(os.path.abspath(os.getcwd()))
    clave = (nombre, cwd, os.environ.get("PATH", ""))
    if clave in _EXE_SIN_CWD_CACHE:
        return _EXE_SIN_CWD_CACHE[clave]
    raiz_win = os.environ.get("SystemRoot") or "C:\\Windows"
    carpetas = [os.path.join(raiz_win, "System32"), raiz_win, *(d.strip().strip('"') for d in clave[2].split(os.pathsep))]
    hallado = None
    for d in carpetas:
        if not d or not os.path.isabs(d) or os.path.normcase(os.path.abspath(d)) == cwd:
            continue
        for ext in (".exe", ".com"):
            ruta = os.path.join(d, nombre + ext)
            if os.path.isfile(ruta):
                hallado = ruta
                break
        if hallado:
            break
    _EXE_SIN_CWD_CACHE[clave] = hallado
    return hallado


def git_cmd(repo: Path, *args: str) -> str:
    if not (repo / ".git").exists():
        return ""
    git = exe_sin_cwd("git")
    if git is None:
        return ""
    try:
        r = subprocess.run([git, "-C", str(repo), *args], capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=5)
        return r.stdout.strip() if r.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def make_id(prefix: str, seed: str, length: int = ID_HEX) -> str:
    return f"{prefix}-{hashlib.sha256(seed.encode('utf-8')).hexdigest()[:length]}"


# =====================================================================
# MANIFIESTO DE DATOS (compartido por indice, lint y nube)
# =====================================================================
def resolve_extra_dirs(root: Path, cfg: dict) -> tuple[list[tuple[str, Path]], list[str]]:
    """Valida extra_dirs: deben existir, ser carpetas y estar dentro del proyecto."""
    root_r = root.resolve()
    out: list[tuple[str, Path]] = []
    problems: list[str] = []
    raw_list = cfg.get("extra_dirs") or []
    if not isinstance(raw_list, list):
        return [], ["extra_dirs debe ser una lista; se ignora"]
    for raw in raw_list:
        if not isinstance(raw, str) or not raw.strip():
            problems.append(f"extra_dirs contiene un valor no valido ({raw!r}); se omite")
            continue
        p = Path(raw.strip())
        try:
            pr = (p if p.is_absolute() else root_r / p).resolve()
        except OSError:
            problems.append(f"extra_dirs '{raw}' no se puede resolver; se omite")
            continue
        if not is_within(pr, root_r) or pr == root_r:
            problems.append(f"extra_dirs '{raw}' esta fuera del proyecto o es su raiz; se omite")
            continue
        if not pr.is_dir():
            problems.append(f"extra_dirs '{raw}' no existe o no es una carpeta; se omite")
            continue
        out.append((pr.relative_to(root_r).as_posix(), pr))
    return out, problems


def _es_nombre_reservado_win(parte: str) -> bool:
    """Detecta nombres reservados de dispositivo de Windows con una o varias extensiones (CON.txt.md, NUL.foo.md...)."""
    return parte.split(".", 1)[0].rstrip(" ").upper() in _WIN_RESERVED


def is_data_rel(rel: str, extra_rels: list[str]) -> bool:
    """Politica unica de rutas de datos (relativas, POSIX, sin ejecutables)."""
    if not rel or rel.startswith("/") or "\\" in rel or ":" in rel:
        return False
    parts = rel.split("/")
    if any(p in ("", ".", "..") for p in parts) or any(p in EXCLUDED_PARTS for p in parts):
        return False
    # Nada oculto (.claude, .git, .agents...): ahi viven configuraciones de herramientas y hooks.
    if any(p.startswith(".") for p in parts) and rel != "memoria/.mem-config.json":
        return False
    if any(_es_nombre_reservado_win(p) for p in parts):
        return False
    if PurePosixPath(rel).suffix.lower() not in DATA_SUFFIXES:
        return False
    if parts[0] == "memoria" and len(parts) >= 2:
        return True
    return any(rel.startswith(e + "/") for e in extra_rels)


def _es_enlace_dir(d: str) -> bool:
    """Enlace simbolico o union de carpeta de Windows (junction): islink no ve las uniones."""
    return os.path.islink(d) or getattr(os.path, "isjunction", lambda _: False)(d)


def data_files(root: Path, cfg: dict | None = None, grandes: list[str] | None = None,
               carpetas_ilegibles: list[str] | None = None) -> tuple[list[tuple[str, Path]], list[str]]:
    """Lista exacta de archivos de datos del proyecto (lo que se respalda y se escanea).
    En `grandes` (si se pasa) se anaden las rutas que existen pero quedan fuera por tamano, y en
    `carpetas_ilegibles` las carpetas que no se pudieron listar (su contenido es desconocido, no vacio)."""
    cfg = load_config(root) if cfg is None else cfg
    root_r = root.resolve()
    real_root = Path(os.path.realpath(root_r))
    extras, problems = resolve_extra_dirs(root_r, cfg)
    extra_rels = [rel for rel, _ in extras]
    found: dict[str, Path] = {}
    for base in [root_r / "memoria"] + [p for _, p in extras]:
        if not base.is_dir():
            continue
        def no_listada(exc: OSError) -> None:
            ruta = Path(getattr(exc, "filename", "") or base)
            rel = ruta.relative_to(root_r).as_posix() if is_within(ruta, root_r) else str(ruta)
            problems.append(f"{rel} no se pudo listar: {exc.strerror or exc}")
            if carpetas_ilegibles is not None:
                carpetas_ilegibles.append(rel)

        for dirpath, dirnames, filenames in os.walk(base, followlinks=False, onerror=no_listada):
            dirnames[:] = sorted(d for d in dirnames if d not in EXCLUDED_PARTS and not _es_enlace_dir(os.path.join(dirpath, d)))
            for name in sorted(filenames):
                p = Path(dirpath) / name
                if p.is_symlink() or not p.is_file():
                    continue
                if not is_within(Path(os.path.realpath(p)), real_root):  # union de carpeta o enlace por el camino
                    problems.append(f"{p.relative_to(root_r).as_posix()} apunta fuera del proyecto; no se indexa ni se respalda")
                    continue
                rel = p.relative_to(root_r).as_posix()
                if rel in found or not is_data_rel(rel, extra_rels):
                    continue
                if p.stat().st_size > MAX_DATA_FILE_BYTES:
                    problems.append(f"{rel} supera {MAX_DATA_FILE_BYTES // (1024 * 1024)} MB; no se indexa ni se respalda")
                    if grandes is not None:
                        grandes.append(rel)
                    continue
                found[rel] = p
    return sorted(found.items()), problems


def secret_lines(text: str) -> list[int]:
    hits = []
    for i, linea in enumerate(text.splitlines(), 1):
        # Todas las asignaciones de la linea: una primera inocua no tapa una clave posterior.
        if SECRETOS.search(linea) or any(parece_clave(m.group(2)) for m in ASIGNACION.finditer(linea)):
            hits.append(i)
    return hits


def parece_clave(valor: str) -> bool:
    return bool(
        re.search(r"[A-Za-z]", valor)
        and re.search(r"\d", valor)
        and not re.fullmatch(r"[A-Z0-9_]+", valor)
        and "(" not in valor
    )


def scan_secrets(files: list[tuple[str, Path | bytes]]) -> list[str]:
    """Acepta rutas o, para revisar exactamente lo que se va a subir, los bytes ya leidos."""
    avisos = []
    for rel, src in files:
        try:
            text = decode_text(src) if isinstance(src, bytes) else read_text(src)
        except OSError:
            continue
        # UTF-16 sin BOM llega con un nulo entre letras: sin ellos la clave se ve (igual que sincronizar.sh).
        text = text.replace("\x00", "")
        for n in secret_lines(text):
            avisos.append(f"{rel}:{n} parece una clave o contrasena")
    return avisos


def secret_scan_targets(root: Path, cfg: dict | None = None) -> list[tuple[str, Path]]:
    files, _ = data_files(root, cfg)
    extra = [(n, root / n) for n in ("AGENTS.md", "CLAUDE.md") if (root / n).is_file()]
    return extra + files


# =====================================================================
# DECISIONES (decisiones.jsonl, solo se anaden lineas)
# =====================================================================
class DecisionError(ValueError):
    pass


class ClaveEnConflicto(DecisionError):
    """La clave idempotente ya se uso con otro contenido."""


class DatosInvalidos(DecisionError):
    """decisiones.jsonl tiene lineas corruptas: una escritura idempotente no puede fiarse de el."""


# Un id de decision llega de archivos compartidos (nube, Git, OAMF, servidor) y acaba en nombres de archivo y en
# comandos: nunca separadores de ruta, `..`, `:`, caracteres reservados de Windows ni de control.
_ID_DECISION_PELIGROSO = re.compile(r'[/\\:<>"|?*\x00-\x1f\x7f-\x9f\u2028\u2029]|\.\.')
ID_DECISION_MAX = 200


def id_decision_seguro(rid) -> bool:
    """True si `rid` es un id de decision que se puede usar sin riesgo como nombre de archivo o argumento."""
    return (isinstance(rid, str) and 0 < len(rid) <= ID_DECISION_MAX and rid.strip() == rid
            and not _ID_DECISION_PELIGROSO.search(rid))


def huella_decision(title: str, decision: str, why: str, discarded: str = "", supersedes: str = "") -> str:
    campos = [re.sub(r"\s+", " ", x or "").strip() for x in (title, decision, why, discarded, supersedes)]
    return hashlib.sha256(json.dumps(campos, ensure_ascii=False).encode("utf-8")).hexdigest()[:32]


def decisions_path(root: Path) -> Path:
    return root / "memoria" / "decisiones.jsonl"


def read_decisions_raw(root: Path) -> tuple[list[dict], list[int]]:
    """Devuelve (registros en orden, numeros de linea corruptos)."""
    path = decisions_path(root)
    if not path.exists():
        return [], []
    records: list[dict] = []
    bad: list[int] = []
    # Solo "\n" separa registros: splitlines tambien corta en U+2028/U+2029, que son texto valido.
    for i, line in enumerate(read_text(path).split("\n"), 1):
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            bad.append(i)
            continue
        if not isinstance(rec, dict) or not id_decision_seguro(rec.get("id")):
            bad.append(i)  # un id peligroso cuenta como linea corrupta: se aplica al leer, no solo al escribir
            continue
        records.append(rec)
    return records, bad


def resolve_decisions(raw: list[dict]) -> tuple[list[dict], dict]:
    """Aplica 'ultima aparicion gana' por id y resuelve cadenas supersedes."""
    by_id: dict[str, dict] = {}
    order: list[str] = []
    for rec in raw:
        rid = rec["id"]
        if rid not in by_id:
            order.append(rid)
        by_id[rid] = dict(rec)
    successors: dict[str, list[str]] = {}
    for rid in order:
        old = by_id[rid].get("supersedes")
        if isinstance(old, str) and old:
            lst = successors.setdefault(old, [])
            if rid not in lst:
                lst.append(rid)
    out = []
    for rid in order:
        rec = by_id[rid]
        if rid in successors:
            rec["status"] = "overturned"
            rec["superseded_by"] = successors[rid][-1]
        elif str(rec.get("status", "active")).lower() in OVERTURNED_STATUSES:
            rec["status"] = "overturned"
            rec.setdefault("superseded_by", "")
        else:
            rec["status"] = "active"
            rec["superseded_by"] = ""
        out.append(rec)
    info = {
        "forks": {old: news for old, news in successors.items() if len(news) > 1},
        "missing": sorted(old for old in successors if old not in by_id),
    }
    return out, info


def load_decisions(root: Path) -> list[dict]:
    return resolve_decisions(read_decisions_raw(root)[0])[0]


def _resolve_decision_ref(records: list[dict], ref: str) -> dict | None:
    exact = [r for r in records if r["id"] == ref]
    if exact:
        return exact[0]
    pref = [r for r in records if r["id"].startswith(ref)] if len(ref) >= 10 else []
    if len(pref) > 1:
        raise DecisionError(f"El id {ref} es ambiguo: {', '.join(r['id'] for r in pref)}")
    return pref[0] if pref else None


def _final_successor(by_id: dict[str, dict], rid: str) -> str:
    seen = set()
    cur = rid
    while cur in by_id and by_id[cur].get("status") == "overturned" and by_id[cur].get("superseded_by"):
        if cur in seen:
            break
        seen.add(cur)
        cur = by_id[cur]["superseded_by"]
    return cur


def jsonl_line(rec: dict) -> str:
    """Una linea JSON sin U+2028/U+2029 literales (otros lectores cortan lineas en ellos)."""
    return json.dumps(rec, ensure_ascii=False).replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")


def _append_jsonl_atomic(path: Path, lines: list[str]) -> None:
    old = path.read_bytes() if path.exists() else b""
    try:
        if old.startswith((b"\xff\xfe", b"\xfe\xff")) or b"\x00" in old:
            raise UnicodeDecodeError("utf-8", old, 0, 1, "parece UTF-16")
        old.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        # Anadir UTF-8 a un archivo en otra codificacion lo dejaria mezclado e ilegible.
        raise CodificacionError(f"{path} no esta en UTF-8 ({exc.reason}); no se ha tocado. "
                                "Guardalo como UTF-8 y repite.") from None
    if old and not old.endswith(b"\n"):
        old += b"\n"
    write_atomic(path, old + "".join(l + "\n" for l in lines).encode("utf-8"))


def construir_decision(raw: list[dict], bad: list, title: str, decision: str, discarded: str = "", why: str = "",
                       paths: list[str] | None = None, supersedes: str = "", responde_a: str = "", clave: str = "",
                       head: str = "", date_iso: str = "", semilla: str = "", procedencia: dict | None = None,
                       confianza: str = "") -> dict:
    """Parte pura de add_decision: valida y construye el registro a partir de las lineas ya leidas (`raw`, `bad`) sin
    tocar disco. Resuelve `supersedes` (solo la vigente) y la idempotencia de `clave`: un reintento con la misma clave y
    contenido devuelve el registro original con `reutilizada`. La usan decisiones.jsonl en local y la transaccion
    SQLite de certeza-server. `procedencia` ({autor, agente, modelo, canal}) y `confianza` (verificada | cuarentena)
    van al final y por nombre: con None y "" el registro sale igual que siempre. No entran en el id, ni en la huella
    de la clave, ni en `body` (el texto que se indexa)."""
    if not title.strip() or not decision.strip():
        raise DecisionError("El titulo y la decision no pueden estar vacios")
    procedencia = procedencia_normalizar(procedencia)
    confianza = procedencia_validar_confianza(confianza)
    date_iso = date_iso or time.strftime("%Y-%m-%d")
    huella = huella_decision(title, decision, why, discarded, supersedes) if clave else ""
    if clave:
        if bad:
            raise DatosInvalidos(f"decisiones.jsonl tiene {len(bad)} linea(s) corrupta(s)")
        previa = next((r for r in raw if r.get("op_key") == clave), None)
        if previa is not None:
            if previa.get("op_hash") != huella:
                raise ClaveEnConflicto("La clave ya se uso con otro contenido")
            return dict(previa, reutilizada=True)
    records, _ = resolve_decisions(raw)
    old_id = ""
    if supersedes:
        old = _resolve_decision_ref(records, supersedes.strip())
        if old is None:
            raise DecisionError(f"No existe la decision {supersedes}; no se puede sustituir")
        if old["status"] == "overturned":
            by_id = {r["id"]: r for r in records}
            succ = _final_successor(by_id, old["id"])
            hint = f"; la vigente es {succ}" if succ != old["id"] else ""
            raise DecisionError(f"La decision {old['id']} ya no esta vigente{hint}. Sustituye la vigente.")
        old_id = old["id"]
    taken = {r["id"] for r in records}
    if semilla:
        new_id = make_id("dec", f"{semilla}|{title.strip()}|{decision.strip()}")
    else:
        new_id = make_id("dec", f"{date_iso}|{title}|{time.time_ns()}|{secrets.token_hex(4)}")
    while new_id in taken:
        new_id = make_id("dec", f"{new_id}|{'x' if semilla else secrets.token_hex(4)}")
    rec = {
        "id": new_id,
        "date": date_iso,
        "title": title.strip(),
        "decision": decision.strip(),
        "discarded": discarded.strip(),
        "why": why.strip(),
        "body": f"- Decisión: {decision.strip()}\n- Descartado: {discarded.strip()}\n- Por qué: {why.strip()}",
        "status": "active",
        "supersedes": old_id,
        "verified_commit": head,
        "referenced_paths": list(paths or []),
    }
    if responde_a.strip():
        # Preguntas o alias con que se buscara la decision (doc2query): sin ellos el jsonl queda como siempre.
        rec["responde_a"] = re.sub(r"\s+", " ", responde_a).strip()
        rec["body"] += f"\n- Responde a: {rec['responde_a']}"
    if clave:
        rec["op_key"] = clave
        rec["op_hash"] = huella
    if procedencia:
        rec["procedencia"] = procedencia
    if confianza:
        rec["confianza"] = confianza
    return rec


def add_decision(
    root: Path,
    title: str,
    decision: str,
    discarded: str = "",
    why: str = "",
    paths: list[str] | None = None,
    supersedes: str = "",
    reindex: bool = True,
    responde_a: str = "",
    clave: str = "",
    git: bool = True,
    lock_timeout: float = 10.0,
    semilla: str = "",
    fecha: str = "",
    procedencia: dict | None = None,
    confianza: str = "",
) -> dict:
    """Anade una decision. Con `semilla` la id sale de un hash fijo (semilla, titulo, decision): la usa el benchmark
    para que dos montajes del mismo corpus den las mismas ids. Con `clave` (idempotente, la usa el MCP): la clave y la huella del contenido viajan en
    el mismo registro; un reintento con la misma clave y contenido devuelve el registro original (`reutilizada`),
    y con otro contenido lanza ClaveEnConflicto. Si falla el indice Markdown derivado tras guardar, se devuelve
    el registro con `indice_pendiente` en vez de lanzar (lanzar haria que el cliente reintentara y duplicara).
    La validacion y el registro salen de construir_decision; aqui solo van el candado, Git y la escritura.
    `fecha` (AAAA-MM-DD) es el dia real del acuerdo cuando no es el de hoy (la usa `certeza ingerir`).
    `procedencia` y `confianza` (docs/esquema-registros.md): si lo escribe un agente y no se pide confianza, entra
    con la `confianza_agente` de .mem-config.json."""
    if not title.strip() or not decision.strip():
        raise DecisionError("El titulo y la decision no pueden estar vacios")
    if fecha and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", fecha.strip()):
        raise DecisionError(f"Fecha no valida (usa AAAA-MM-DD): {fecha}")
    cfg = load_config(root)
    procedencia = procedencia_normalizar(procedencia)
    confianza = procedencia_confianza_entrada(cfg, procedencia, confianza)
    head = git_cmd(get_code_repo(root, cfg), "rev-parse", "--short", "HEAD") if git else ""
    date_iso = fecha.strip() or time.strftime("%Y-%m-%d")
    with lock_for(root, "datos", timeout=lock_timeout):
        raw, bad = read_decisions_raw(root)
        rec = construir_decision(raw, bad, title, decision, discarded, why, paths, supersedes, responde_a, clave,
                                 head, date_iso, semilla, procedencia=procedencia, confianza=confianza)
        if rec.get("reutilizada"):
            return rec
        _append_jsonl_atomic(decisions_path(root), [jsonl_line(rec)])
        if clave:
            try:
                write_decisions_index(root)
            except OSError:
                rec = dict(rec, indice_pendiente=True)
        else:
            write_decisions_index(root)
    if reindex:
        build_index(root)
    return rec


def anular_decisiones(root: Path, ids: list[str], motivo: str, reindex: bool = True, revertir: bool = False) -> list[str]:
    """Anula decisiones anadiendo lineas (la ultima aparicion gana; nunca se borra nada). La anulada deja de sustituir
    a nadie: si estaba vigente, la anterior vuelve a quedar vigente; si estaba en medio de una cadena, su sucesora se
    reengancha a la anterior. Con `revertir` se deshace una anulacion (llamar en orden inverso al de anular): vuelve el
    ultimo registro no anulado y la sucesora reenganchada vuelve a apuntar a ella. Devuelve las ids tocadas."""
    hechas: list[str] = []
    limpia = ("superseded_by", "reutilizada", "indice_pendiente")
    with lock_for(root, "datos"):
        raw, _ = read_decisions_raw(root)
        nuevas: list[dict] = []

        def ultimo(rid: str) -> dict | None:
            return next((r for r in reversed(raw) if r["id"] == rid), None)

        def anade(rec: dict) -> None:
            rec = {k: v for k, v in rec.items() if k not in limpia}
            raw.append(rec)
            nuevas.append(rec)

        for rid in dict.fromkeys(ids):
            rec = ultimo(rid)
            if rec is None:
                continue
            anulada = str(rec.get("status", "")).lower() == "anulada"
            if revertir:
                previo = next((r for r in reversed(raw) if r["id"] == rid
                               and str(r.get("status", "")).lower() != "anulada"), None)
                if not anulada or previo is None:
                    continue
                anade(dict(previo, reactivada=motivo))
                suc = ultimo(rec.get("religada", "")) if rec.get("religada") else None
                if suc is not None and suc.get("supersedes", "") == rec.get("supersedes_original", ""):
                    anade(dict(suc, supersedes=rid))
                hechas.append(rid)
                continue
            if anulada:
                continue
            resuelto = {r["id"]: r for r in resolve_decisions(raw)[0]}
            anterior = rec.get("supersedes", "") or ""
            upd = dict(rec, status="anulada", anulada=motivo, supersedes="")
            if anterior:
                upd["supersedes_original"] = anterior
            sucesora = resuelto.get(rid, {}).get("superseded_by", "")
            if sucesora and ultimo(sucesora) is not None:
                anade(dict(ultimo(sucesora), supersedes=anterior))
                upd["religada"] = sucesora
            anade(upd)
            hechas.append(rid)
        if nuevas:
            _append_jsonl_atomic(decisions_path(root), [jsonl_line(r) for r in nuevas])
            write_decisions_index(root)
    if hechas and reindex:
        build_index(root)
    return hechas


def _iso_from_dmy(raw_date: str) -> str:
    dm = re.match(r"^(\d{1,2})/(\d{1,2})/(\d{4})$", raw_date)
    return f"{dm.group(3)}-{int(dm.group(2)):02d}-{int(dm.group(1)):02d}" if dm else raw_date


def parse_decisions_md(text: str) -> list[dict]:
    """Convierte decisiones.md antiguo en registros con id estable (misma semilla siempre).

    Ids de ID_HEX: la n-esima repeticion de la misma semilla lleva un contador, asi dos bloques con
    la misma fecha y titulo ya no chocan. La primera conserva como prefijo el id antiguo de 6 hex."""
    records: list[dict] = []
    counts: dict[str, int] = {}

    def stable_id(seed: str) -> str:
        counts[seed] = counts.get(seed, 0) + 1
        return make_id("dec", seed if counts[seed] == 1 else f"{seed}|{counts[seed]}")

    blocks = re.split(r"(?m)^##\s+", text)
    if len(blocks) <= 1:
        for line in text.splitlines():
            m = re.match(
                r"^\s*-\s*(\d{1,2}/\d{1,2}/\d{4}|\d{4}-\d{2}-\d{2})\s*(?:,\s*([^:]{2,80}))?\s*:\s*(.+)$", line
            )
            if not m:
                continue
            date_iso = _iso_from_dmy(m.group(1))
            topic, rest = (m.group(2) or "").strip(), m.group(3).strip()
            title = topic or rest[:75].rstrip("., ")
            superada = bool(re.search(r"\b(superada|cambia lo decidido)\b", rest, re.I))
            records.append({
                "id": stable_id(f"{date_iso}|{title}|{rest[:40]}"),
                "date": date_iso, "title": title, "decision": rest, "discarded": "", "why": "",
                "body": rest, "status": "overturned" if superada else "active",
                "verified_commit": "", "referenced_paths": [],
            })
        return records
    for block in blocks[1:]:
        lines = block.splitlines()
        if not lines:
            continue
        header, body_lines = lines[0].strip(), lines[1:]
        m = re.match(r"^(\d{1,2}/\d{1,2}/\d{4}|\d{4}-\d{2}-\d{2})\s*[·\-–:]\s*(.+)$", header)
        date_iso, title = (_iso_from_dmy(m.group(1).strip()), m.group(2).strip()) if m else ("", header)
        decision_parts, discarded_parts, why_parts, extra_parts = [], [], [], []
        for l in body_lines:
            ls = l.strip()
            if not ls:
                continue
            low = ls.lower()
            if low.startswith(("- decisión:", "- decision:")):
                decision_parts.append(ls.split(":", 1)[1].strip())
            elif low.startswith("- descartado"):
                discarded_parts.append(ls.split(":", 1)[1].strip() if ":" in ls else ls)
            elif low.startswith(("- por qué:", "- por que:")):
                why_parts.append(ls.split(":", 1)[1].strip())
            else:
                extra_parts.append(ls)
        full_body = "\n".join(body_lines).strip()
        superada = bool(re.search(r"\bsuperada\b", full_body, re.I))
        records.append({
            "id": stable_id(f"{date_iso}|{title}"),
            "date": date_iso, "title": title,
            "decision": " ".join(decision_parts) or " ".join(extra_parts[:2]),
            "discarded": " ".join(discarded_parts), "why": " ".join(why_parts), "body": full_body,
            "status": "overturned" if superada else "active",
            "verified_commit": "", "referenced_paths": [],
        })
    return records


def migrate_decisions_md(root: Path) -> dict:
    """Importacion idempotente: anade solo lo nuevo y nunca borra decisiones existentes."""
    md_path = root / "memoria" / "decisiones.md"
    if not md_path.exists():
        return {"nuevas": 0, "ya_existian": 0, "marcadas_superadas": 0, "descartadas": [], "total_md": 0}
    parsed = parse_decisions_md(read_text(md_path))
    for rec in parsed:
        if not rec.get("title") or not isinstance(rec.get("decision"), str):
            raise DecisionError(f"Decision sin titulo o texto en decisiones.md: {rec.get('id')}")
    with lock_for(root, "datos"):
        raw, _ = read_decisions_raw(root)
        current = {r["id"]: r for r in resolve_decisions(raw)[0]}
        new_lines: list[str] = []
        stats = {"nuevas": 0, "ya_existian": 0, "marcadas_superadas": 0, "descartadas": [], "total_md": len(parsed)}
        seen: set[str] = set()
        for rec in parsed:
            if rec["id"] in seen:
                stats["descartadas"].append(f"{rec['date']} {rec['title']}")
                continue
            seen.add(rec["id"])
            # Migraciones anteriores usaban ids de 6 hex: el id nuevo los lleva como prefijo.
            legacy = rec["id"][:len("dec-") + 6]
            cur = current.get(rec["id"])
            if cur is None and legacy in current and legacy not in seen:
                seen.add(legacy)
                cur = current[legacy]
            if cur is None:
                new_lines.append(jsonl_line(rec))
                stats["nuevas"] += 1
                if rec["status"] == "overturned":
                    stats["marcadas_superadas"] += 1
            else:
                stats["ya_existian"] += 1
                if rec["status"] == "overturned" and cur.get("status") != "overturned":
                    upd = {k: v for k, v in cur.items() if k != "superseded_by"}
                    upd["status"] = "overturned"
                    new_lines.append(jsonl_line(upd))
                    stats["marcadas_superadas"] += 1
        if new_lines:
            _append_jsonl_atomic(decisions_path(root), new_lines)
        write_decisions_index(root)
    build_index(root)
    return stats


def write_decisions_index(root: Path, records: list[dict] | None = None) -> None:
    recs = records if records is not None else load_decisions(root)
    lines = [
        "# Indice de decisiones activas",
        "",
        "Generado desde `decisiones.jsonl`. Para buscar detalle usa `python memoria/mem.py search \"<tema>\"`.",
        "",
    ]
    for r in recs:
        if r.get("status") == "overturned":
            continue
        dec_short = (r.get("decision") or "").replace("\n", " ").strip()[:100]
        lines.append(f"- `{r['id']}` | {r.get('date', '')} | {r.get('title', '')} — {dec_short}")
    write_atomic(root / "memoria" / "decisiones-indice.md", "\n".join(lines) + "\n")


# =====================================================================
# INDICE SQLITE FTS5
# =====================================================================
DOC_COLS = (
    "id", "kind", "file", "title", "description", "section", "body", "status",
    "superseded_by", "verified_commit", "referenced_paths", "confirmada",
)
DOC_SELECT = ", ".join(f"d.{c}" for c in DOC_COLS)


def index_path(root: Path) -> Path:
    return mem_dir(root) / "index.sqlite"


def _reset_corrupt_index(db_path: Path) -> None:
    """Elimina index.sqlite y sus ficheros WAL/SHM corruptos para reconstruirlo desde cero."""
    for suffix in ("", "-wal", "-shm"):
        p = db_path if not suffix else db_path.with_name(db_path.name + suffix)
        for intento in range(10):
            try:
                p.unlink(missing_ok=True)
                break
            except PermissionError:
                if intento == 9:
                    raise
                time.sleep(0.05)
    vc = globals().get("_VEC_CACHE")
    if isinstance(vc, dict):
        for k in [k for k in list(vc) if k[0] == str(db_path)]:
            vc.pop(k, None)


def connect(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=15, isolation_level=None)
    try:
        conn.execute("PRAGMA busy_timeout=15000")
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
    except BaseException:
        conn.close()
        raise
    return conn


_SCHEMA = [
    "CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)",
    "CREATE TABLE files (path TEXT PRIMARY KEY, mtime_ns INTEGER NOT NULL, size INTEGER NOT NULL, sha256 TEXT NOT NULL)",
    """CREATE TABLE docs (
        id TEXT PRIMARY KEY, kind TEXT NOT NULL, file TEXT NOT NULL, ord INTEGER NOT NULL,
        title TEXT NOT NULL, description TEXT NOT NULL, section TEXT NOT NULL, body TEXT NOT NULL,
        status TEXT NOT NULL, superseded_by TEXT NOT NULL, verified_commit TEXT NOT NULL,
        referenced_paths TEXT NOT NULL, confirmada TEXT NOT NULL, fuente TEXT NOT NULL,
        sem_hash TEXT NOT NULL, sem_ok INTEGER NOT NULL,
        confianza TEXT NOT NULL DEFAULT 'verificada', canal TEXT NOT NULL DEFAULT '',
        capa TEXT NOT NULL DEFAULT '')""",
    "CREATE INDEX docs_file ON docs(file)",
    "CREATE VIRTUAL TABLE docs_fts USING fts5(id UNINDEXED, title, description, section, body, tokenize='unicode61')",
    "CREATE TABLE doc_paths (path TEXT NOT NULL, id TEXT NOT NULL)",
    "CREATE INDEX doc_paths_path ON doc_paths(path)",
]
# Un vector por trozo (ord 0, 1, ...) de cada seccion, en float16: la mitad de espacio que float32.
_VEC_SCHEMA = [
    "CREATE TABLE docs_vec (id TEXT NOT NULL, ord INTEGER NOT NULL, text_hash TEXT NOT NULL, vec BLOB NOT NULL, "
    "PRIMARY KEY (id, ord))",
]
_SCHEMA += _VEC_SCHEMA
_LINKS_SCHEMA = [
    "CREATE TABLE doc_links (src_id TEXT NOT NULL, dst_target TEXT NOT NULL, kind TEXT NOT NULL)",
    "CREATE INDEX doc_links_src ON doc_links(src_id)",
    "CREATE INDEX doc_links_dst ON doc_links(dst_target)",
]
_SCHEMA += _LINKS_SCHEMA
_OLD_TABLES = ("meta", "files", "file_hashes", "docs", "docs_fts", "doc_paths", "docs_vec", "doc_links")
# v6 (docs/esquema-registros.md): procedencia fuera del texto indexado, en columnas propias de docs.
_V6_COLUMNAS = {
    "confianza": "ALTER TABLE docs ADD COLUMN confianza TEXT NOT NULL DEFAULT 'verificada'",
    "canal": "ALTER TABLE docs ADD COLUMN canal TEXT NOT NULL DEFAULT ''",
    "capa": "ALTER TABLE docs ADD COLUMN capa TEXT NOT NULL DEFAULT ''",
}


def _migrar_indice_v6(conn: sqlite3.Connection) -> None:
    """5 -> 6 dentro de la transaccion de ensure_schema: anade las columnas que falten (idempotente) y marca todo
    para releer, asi se rellenan con lo que dicen los archivos."""
    tiene = {fila[1] for fila in conn.execute("PRAGMA table_info(docs)")}
    for col, stmt in _V6_COLUMNAS.items():
        if col not in tiene:
            conn.execute(stmt)
    conn.execute("UPDATE files SET mtime_ns = -1, size = -1, sha256 = ''")


def _ruta_base(conn: sqlite3.Connection) -> str:
    """Archivo de la base principal de `conn` ('' si es :memory: o temporal)."""
    for fila in conn.execute("PRAGMA database_list").fetchall():
        if fila[1] == "main":
            return fila[2] or ""
    return ""


def _copia_previa_migracion(conn: sqlite3.Connection) -> Path | None:
    """Copia el indice antes de migrarlo (API de copia de SQLite: incluye lo que aun esta en el WAL)."""
    ruta = _ruta_base(conn)
    if not ruta:
        return None
    copia = Path(f"{ruta}.v{conn.execute('PRAGMA user_version').fetchone()[0]}-{os.getpid()}.bak")
    destino = sqlite3.connect(str(copia))
    try:
        conn.backup(destino)
    finally:
        destino.close()
    return copia


def _restaurar_copia(conn: sqlite3.Connection, copia: Path) -> None:
    origen = sqlite3.connect(str(copia))
    try:
        origen.backup(conn)
    finally:
        origen.close()


def ensure_schema(conn: sqlite3.Connection) -> None:
    if conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION:
        return
    previa = conn.execute("PRAGMA user_version").fetchone()[0]
    # Antes de migrar en caliente se copia el indice; si la migracion falla a mitad, se restaura tal cual estaba.
    copia = _copia_previa_migracion(conn) if previa in (3, 4, 5) else None
    conn.execute("BEGIN IMMEDIATE")
    try:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if version in (3, 4, 5):
            # En caliente: 3 -> 4 anade doc_links; 4 -> 5 pasa a un vector por trozo; 5 -> 6 anade confianza, canal
            # y capa. Se conservan las filas de files con huella invalida: el siguiente indexado relee todo (enlaces,
            # huellas y columnas nuevas), sigue detectando los archivos borrados y los vectores se recalculan por
            # trozos al buscar.
            if version == 3:
                conn.execute("DROP TABLE IF EXISTS doc_links")
                for stmt in _LINKS_SCHEMA:
                    conn.execute(stmt)
            if version in (3, 4):
                conn.execute("DROP TABLE IF EXISTS docs_vec")
                for stmt in _VEC_SCHEMA:
                    conn.execute(stmt)
            _migrar_indice_v6(conn)
            conn.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
        elif version != SCHEMA_VERSION:
            for t in _OLD_TABLES:
                conn.execute(f"DROP TABLE IF EXISTS {t}")
            for stmt in _SCHEMA:
                conn.execute(stmt)
            conn.execute("INSERT INTO meta VALUES ('generation', '0')")
            conn.execute("INSERT INTO meta VALUES ('db_id', ?)", (secrets.token_hex(16),))
            conn.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
        conn.execute("COMMIT")
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        if copia is not None:
            _restaurar_copia(conn, copia)
            copia.unlink(missing_ok=True)
        raise
    if copia is not None:
        copia.unlink(missing_ok=True)


def parse_frontmatter(text: str) -> tuple[dict, str]:
    """Encabezado YAML sencillo: `clave: valor` por linea. Propiedades de Obsidian (F11): una lista en bloque
    (`tags:` y debajo `  - a`) queda como "a, b" y un texto en bloque (`description: >` o `|`) como una linea; sus
    lineas hijas nunca se leen como claves sueltas. Lo que no tenga esa forma se lee como siempre."""
    meta: dict = {}
    body = text.lstrip("\ufeff")
    if body.startswith("---"):
        parts = re.split(r"^---\s*$", body, maxsplit=2, flags=re.M)
        if len(parts) == 3:
            fm, body = parts[1], parts[2].lstrip("\r\n")
            bloque: tuple[str, str, list[str]] | None = None  # (clave, "lista" | "texto", lineas hijas)

            def cerrar() -> None:
                clave, modo, hijas = bloque
                if modo == "texto":
                    if hijas:
                        meta[clave] = " ".join(hijas)
                    return
                items = [h[1:].strip().strip("\"'") for h in hijas if h.startswith("-")]
                items = [i for i in items if i]
                if items:
                    meta[clave] = ", ".join(items)

            for line in fm.splitlines():
                if bloque is not None:
                    s = line.strip()
                    if not s or line[:1] in " \t" or (bloque[1] == "lista" and s.startswith("-")):
                        if s:
                            bloque[2].append(s)
                        continue
                    cerrar()
                    bloque = None
                m = re.match(r"^\s*([A-Za-z0-9_-]+)\s*:\s*(.*?)\s*$", line)
                if not m:
                    continue
                if not m.group(2):
                    bloque = (m.group(1).strip(), "lista", [])
                elif re.fullmatch(r"[|>][+-]?", m.group(2)):
                    bloque = (m.group(1).strip(), "texto", [])
                else:
                    meta[m.group(1).strip()] = m.group(2).strip().strip("\"'")
            if bloque is not None:
                cerrar()
    return meta, body


# Sintaxis de Obsidian (F11) en el texto legible de vectores y reranker: [[nota|Alias]] -> Alias,
# [[nota#Seccion]] -> nota > Seccion y "> [!note] Titulo" -> "> Titulo". El indice lexico guarda el texto tal cual
# (destino y alias se buscan los dos) y una nota sin esta sintaxis sale identica.
_OBS_ALIAS_RE = re.compile(r"\[\[([^\[\]\n|]*?)\\?\|([^\[\]\n]+?)\]\]")
_OBS_SECCION_RE = re.compile(r"\[\[([^\[\]\n|#]*)#\^?([^\[\]\n|#]+)\]\]")
_OBS_CALLOUT_RE = re.compile(r"(?m)^([ \t]*(?:>[ \t]*)+)\[!([A-Za-z][\w-]*)\][+-]?[ \t]*(.*)$")


def obsidian_legible(text: str) -> str:
    if not text or ("[[" not in text and "[!" not in text):
        return text
    text = _OBS_ALIAS_RE.sub(lambda m: m.group(2).strip(), text)
    text = _OBS_SECCION_RE.sub(lambda m: f"{m.group(1).strip()} > {m.group(2).strip()}" if m.group(1).strip()
                               else m.group(2).strip(), text)
    return _OBS_CALLOUT_RE.sub(lambda m: m.group(1) + (m.group(3).strip() or m.group(2).lower()), text)


def _obsidian_fts_extra(meta: dict) -> str:
    """Alias y etiquetas de las propiedades de Obsidian: entran en la columna de titulo del indice lexico (no en el
    cuerpo ni en el titulo que se muestra). Vacio si la nota no las tiene."""
    partes = []
    for clave in ("aliases", "alias", "tags", "tag"):
        v = (meta.get(clave) or "").strip()
        if v.startswith("[") and v.endswith("]"):
            v = v[1:-1]
        partes += [x.strip().strip("\"'").lstrip("#") for x in v.split(",") if x.strip()]
    return " ".join(p for p in partes if p)


def split_markdown_sections(body: str, default_title: str) -> list[tuple[str, str]]:
    sections: list[tuple[str, str]] = []
    cur_title, cur_lines = default_title, []
    for line in body.splitlines():
        m = re.match(r"^(#{2,3})\s+(.+?)\s*$", line)
        if m:
            if any(l.strip() for l in cur_lines):
                sections.append((cur_title, "\n".join(cur_lines).strip()))
            cur_title, cur_lines = m.group(2).strip(), []
        else:
            cur_lines.append(line)
    if any(l.strip() for l in cur_lines):
        sections.append((cur_title, "\n".join(cur_lines).strip()))
    return sections or [(default_title, body.strip())]


def clean_passage(title: str, desc: str, sec: str, body: str, max_body: int = 600) -> str:
    """Texto limpio de una seccion (sin sintaxis markdown) para embeddings y reranker."""
    t_clean = re.sub(r"[-_]+", " ", title or "").strip()
    s_clean = re.sub(r"[-_]+", " ", sec or "").strip()
    parts = [p for p in (t_clean, (desc or "").strip()) if p]
    if s_clean and s_clean.lower() != t_clean.lower():
        parts.append(s_clean)
    b_clean = re.sub(r"\s+", " ", re.sub(r"[#*`|]+", " ", obsidian_legible((body or "")[:max_body]))).strip()
    if b_clean:
        parts.append(b_clean)
    return ". ".join(parts)


SEM_MIN_CONTENT_CHARS = 24  # regla explicita: secciones con menos contenido no entran en la capa semantica
# Troceo para la capa semantica: cada trozo cabe en los 160 tokens del modelo junto a su contexto
# (titulo, descripcion y seccion). El solape evita partir en dos la frase que contiene el dato.
SEM_CHUNK_CHARS = 450
SEM_CHUNK_OVERLAP = 90
SEM_PREFIX_CHARS = 140
SEM_CHUNK_VERSION = "t1"  # junto con los tamanos de troceo forma la huella de los vectores (_vec_key)


def _sem_prefix(title: str, desc: str, sec: str) -> str:
    pre = clean_passage(title, desc, sec, "")
    if len(pre) <= SEM_PREFIX_CHARS:
        return pre
    return pre[:SEM_PREFIX_CHARS].rsplit(" ", 1)[0]


def chunk_body(text: str, size: int = SEM_CHUNK_CHARS, overlap: int = SEM_CHUNK_OVERLAP) -> list[str]:
    """Trozos de ~size caracteres que cubren todo el texto, con solape y cortados en frase o palabra."""
    text = text.strip()
    if len(text) <= size:
        return [text] if text else []
    out, start, n = [], 0, len(text)
    while start < n:
        end = min(n, start + size)
        if end < n:
            cut = max(text.rfind(". ", start + size * 2 // 3, end), text.rfind("; ", start + size * 2 // 3, end))
            if cut > start:
                end = cut + 1
            else:
                sp = text.rfind(" ", start + size // 2, end)
                end = sp if sp > start else end
        out.append(text[start:end].strip())
        if end >= n:
            break
        # El siguiente trozo empieza en frase completa si la hay dentro del solape; si no, en palabra completa.
        cands = [i for i in (text.find(". ", end - overlap, end), text.find("; ", end - overlap, end)) if i >= 0]
        fs = min(cands) if cands else -1
        sp = text.find(" ", end - overlap, end)
        start = fs + 2 if fs >= 0 else (sp + 1 if sp >= 0 else end - overlap)
    return [c for c in out if c]


# Doc2Query en escritura: "Responde a: <preguntas o alias>" (linea del cuerpo, campo responde_a de la cabecera de una
# nota o --responde-a de decide). Entra en el indice lexico y delante de cada trozo vectorial; nunca sale como pasaje.
# Blancos sin salto de linea (`[^\S\n]`: espacio, tabulador, \r de CRLF, NBSP...): la expresion nunca cruza lineas,
# no tiene dos cuantificadores que se disputen los mismos caracteres y el valor (desde el primer caracter visible hasta
# el ultimo de la linea) se lee sin retroceso: tiempo lineal. Con `\s` y re.M era cubica: 3.000 saltos de linea, 139 s
# (H7). En una sola linea acepta y captura lo mismo que aquella version salvo un valor vacio (solo blancos o
# asteriscos tras los dos puntos), que ahora captura "" en vez de su ultimo blanco.
_RESPONDE_A_RE = re.compile(r"^[^\S\n]*(?:[-*+][^\S\n]*)?(?:\*+[^\S\n]*)?(?:responde a|answers to)[^\S\n]*"
                            r"(?:\*+[^\S\n]*)?:(?=[^\n])[^\S\n]*(?:\*+[^\S\n]*)?(\S(?:[^\S\n]*\S)*)?[^\S\n]*$",
                            re.I | re.M)
RESPONDE_A_CHARS = 200


def responde_a(body: str) -> tuple[str, str]:
    """(preguntas de las lineas "Responde a:" unidas, cuerpo sin esas lineas)."""
    found = _RESPONDE_A_RE.findall(body or "")
    if not found:
        return "", body or ""
    return " | ".join(f.strip("* ") for f in found), _RESPONDE_A_RE.sub("", body).strip()


def _prefijo(title: str, desc: str, sec: str, ra: str) -> str:
    pre = _sem_prefix(title, desc, sec)
    if not ra:
        return pre
    ra = f"Responde a: {_cut_words(ra, RESPONDE_A_CHARS)}"
    return f"{pre}. {ra}" if pre else ra


def chunk_texts(title: str, desc: str, sec: str, body: str) -> list[str]:
    """Textos que se vectorizan de una seccion: cada trozo del cuerpo con su contexto (y su "Responde a:") delante."""
    ra, body = responde_a(body)
    pre = _prefijo(title, desc, sec, ra)
    b_clean = re.sub(r"\s+", " ", re.sub(r"[#*`|]+", " ", obsidian_legible(body or ""))).strip()
    chunks = chunk_body(b_clean)
    if not chunks:
        return [pre] if pre else []
    return [f"{pre}. {c}" if pre else c for c in chunks]


def _sem_fields(kind: str, title: str, desc: str, sec: str, body: str) -> tuple[str, int]:
    material = "\x1f".join((SEM_CHUNK_VERSION, title or "", desc or "", sec or "", body or ""))
    if obsidian_legible(body or "") != (body or ""):
        material += "\x1fobsidian"  # su texto vectorial cambio con F11: vectores nuevos (el resto, la misma huella)
    content = re.sub(r"[#*`|\-\s]+", " ", f"{desc} {body}").strip()
    ok = 1 if (kind == "decision" or len(content) >= SEM_MIN_CONTENT_CHARS) else 0
    return hashlib.sha256(material.encode("utf-8")).hexdigest()[:16], ok


OBSIDIAN_IGNORADAS = frozenset({".obsidian", ".trash"})


def index_sources(root: Path, cfg: dict) -> tuple[list[tuple[str, Path, str]], list[str]]:
    """Archivos que entran en el indice: (ruta relativa, ruta, tipo)."""
    mem = root / "memoria"
    out: list[tuple[str, Path, str]] = []
    seen: set[str] = set()

    def add(p: Path, kind: str) -> None:
        rel = p.relative_to(root).as_posix()
        if rel not in seen and p.is_file():
            seen.add(rel)
            out.append((rel, p, kind))

    notas = mem / "notas"
    if notas.is_dir():
        for p in sorted(notas.glob("*.md")):
            if p.name != "MEMORY.md":
                add(p, "nota")
    add(mem / "decisiones.jsonl", "decision")
    add(mem / "lecciones.md", "leccion")
    add(mem / "pendientes.md", "pendiente")
    for p in sorted(mem.glob("estado*.md")):
        add(p, "estado")
    add(root / "AGENTS.md", "regla")  # reglas propias del proyecto (sin el bloque gestionado por certeza)
    extras, problems = resolve_extra_dirs(root, cfg)
    doc_dirs = [("memoria/documentos", mem / "documentos")] if (mem / "documentos").is_dir() else []
    for rel_dir, d in doc_dirs + extras:
        for dirpath, dirnames, filenames in os.walk(d):
            # .obsidian/ (ajustes de la boveda) y .trash/ (papelera de Obsidian) nunca se leen ni se tocan (F11).
            dirnames[:] = sorted(x for x in dirnames if x not in EXCLUDED_PARTS and x not in OBSIDIAN_IGNORADAS)
            for name in sorted(filenames):
                suffix = Path(name).suffix.lower()
                # "~$..." son los archivos de bloqueo que deja Office con el documento abierto.
                if suffix not in DOC_TEXT_SUFFIXES | DOC_BIN_SUFFIXES or name.startswith("~$"):
                    continue
                p = Path(dirpath) / name
                rel = f"{rel_dir}/{p.relative_to(d).as_posix()}"
                if rel in seen or not p.is_file():
                    continue
                if suffix in DOC_BIN_SUFFIXES and p.stat().st_size > MAX_DOC_BIN_BYTES:
                    problems.append(f"{rel} supera {MAX_DOC_BIN_BYTES // (1024 * 1024)} MB; no se indexa")
                    continue
                seen.add(rel)
                out.append((rel, p, "doc"))
    return out, problems


def _chunk_text(text: str, size: int = DOC_CHUNK_CHARS) -> list[str]:
    """Trozos de ~size caracteres sin partir parrafos (salvo los que por si solos ya son mas largos)."""
    chunks: list[str] = []
    cur = ""
    for para in re.split(r"\n\s*\n", text):
        para = para.strip()
        while len(para) > size:
            if cur:
                chunks.append(cur)
                cur = ""
            cut = para.rfind("\n", 0, size)
            if cut <= 0:
                cut = para.rfind(" ", 0, size)
            if cut <= 0:
                cut = size
            chunks.append(para[:cut].strip())
            para = para[cut:].strip()
        if not para:
            continue
        if cur and len(cur) + 2 + len(para) > size:
            chunks.append(cur)
            cur = para
        else:
            cur = f"{cur}\n\n{para}" if cur else para
    if cur:
        chunks.append(cur)
    return chunks


def _text_sections(text: str, title: str) -> list[tuple[str, str]]:
    chunks = _chunk_text(text)
    if len(chunks) == 1:
        return [(title, chunks[0])]
    return [(f"Parte {i}", c) for i, c in enumerate(chunks, 1)]


def _table_sections(rows: list[list[str]], label) -> list[tuple[str, str]]:
    """Filas -> bloques de DOC_TABLE_ROWS con la cabecera repetida en cada uno. `label(a, b, unico)` titula."""
    rows = [[c.strip() for c in r] for r in rows]
    rows = [r for r in rows if any(r)]
    if not rows:
        return []
    header, data = rows[0], rows[1:]
    if not data:
        return [(label(1, 1, True), "Cabecera: " + " | ".join(header))]
    out = []
    for start in range(0, len(data), DOC_TABLE_ROWS):
        block = data[start:start + DOC_TABLE_ROWS]
        lines = ["Cabecera: " + " | ".join(header)]
        for r in block:
            cells = []
            # Cada celda va con el nombre de su columna. Una celda vacia de una columna con nombre sale como "-":
            # asi la fila no aparenta tener solo los datos que si estan y `ask` sabe que ese dato falta.
            for i in range(max(len(r), len(header))):
                v = r[i] if i < len(r) else ""
                col = header[i] if i < len(header) else ""
                if v or col:
                    cells.append(f"{col or f'col{i + 1}'}: {v or '-'}")
            lines.append("; ".join(cells))
        out.append((label(start + 1, start + len(block), len(data) <= DOC_TABLE_ROWS), "\n".join(lines)))
    return out


def _csv_delimiter(text: str, suffix: str) -> str:
    if suffix == ".tsv":
        return "\t"
    header = next((l for l in text.split("\n") if l.strip()), "")
    counts = {d: header.count(d) for d in (";", ",", "\t")}
    best = max(counts, key=counts.get)
    if counts[best]:
        return best  # la cabecera manda: los CSV de Excel en Espana usan ";" y "," para decimales
    try:
        return csv.Sniffer().sniff(text[:4096], delimiters=";,\t").delimiter
    except csv.Error:
        return ","


def _extract_doc_sections(p: Path, data: bytes) -> tuple[list[tuple[str, str]], str | None]:
    """Secciones (titulo, texto) de un documento .txt/.csv/.tsv/.pdf/.docx/.xlsx y un aviso opcional.
    Las librerias de PDF, Word y Excel son opcionales: si faltan, se avisa y se omite el archivo."""
    suffix = p.suffix.lower()
    name = p.name
    if suffix == ".txt":
        text = decode_text(data).replace("\r\n", "\n").replace("\r", "\n")
        return _text_sections(text, p.stem), None
    if suffix in (".csv", ".tsv"):
        text = decode_text(data).replace("\r\n", "\n").replace("\r", "\n")
        rows = list(csv.reader(io.StringIO(text), delimiter=_csv_delimiter(text, suffix)))
        return _table_sections(rows, lambda a, b, unico: f"Filas {a}-{b}"), None
    if suffix == ".pdf":
        pages: list[str] = []
        try:
            import pypdf

            reader = pypdf.PdfReader(io.BytesIO(data))
            for page in reader.pages:
                try:
                    pages.append(page.extract_text() or "")
                except Exception:
                    pages.append("")
        except ImportError:
            try:
                try:
                    import pymupdf as fitz
                except ImportError:
                    import fitz
            except ImportError:
                return [], f"PDF omitido (instala pypdf para indexar PDFs): {name}"
            with fitz.open(stream=data, filetype="pdf") as doc:
                pages = [page.get_text() or "" for page in doc]
        if pages and not any(t.strip() for t in pages):
            return [], f"PDF sin capa de texto (posible escaneo): {name}"
        out = []
        for i, t in enumerate(pages, 1):
            chunks = _chunk_text(t.replace("\r\n", "\n").replace("\r", "\n"))
            for j, c in enumerate(chunks, 1):
                out.append((f"Pagina {i}" + (f" ({j})" if len(chunks) > 1 else ""), c))
        return out, None
    if suffix == ".docx":
        import zipfile
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            z.getinfo("word/document.xml")
            # Se cuenta lo que de verdad sale al descomprimir (la cabecera ZIP puede mentir) y se para en el tope.
            xml_size = 0
            for info in z.infolist():
                with z.open(info) as fh:
                    while xml_size <= DOCX_MAX_XML:
                        trozo = fh.read(1 << 20)
                        if not trozo:
                            break
                        xml_size += len(trozo)
                if xml_size > DOCX_MAX_XML:
                    break
        if xml_size > DOCX_MAX_XML:
            return [], f"DOCX omitido (su texto descomprimido pasa de {DOCX_MAX_XML // 2**20} MB): {name}"
        paras, tables = _docx_parts(data)
        groups: list[tuple[str, list[str]]] = [(p.stem, [])]
        for style_name, raw in paras:
            text = raw.strip()
            if not text:
                continue
            style = fold(style_name)
            if style.startswith(("heading", "titulo", "title")):
                groups.append((text, []))
            else:
                groups[-1][1].append(text)
        out = []
        for title, paras in groups:
            chunks = _chunk_text("\n\n".join(paras))
            for j, c in enumerate(chunks, 1):
                out.append((title + (f" ({j})" if len(chunks) > 1 else ""), c))
        for k, rows in enumerate(tables, 1):
            out += _table_sections(rows, lambda a, b, unico, k=k: f"Tabla {k}" + ("" if unico else f" (filas {a}-{b})"))
        return out, None
    if suffix == ".xlsx":
        try:
            import openpyxl
        except ImportError:
            return [], f"XLSX omitido (instala openpyxl para indexar Excel): {name}"
        wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        out = []
        try:
            for ws in wb.worksheets:
                rows = [["" if v is None else str(v) for v in row] for row in ws.iter_rows(values_only=True)]
                sheet = ws.title
                out += _table_sections(
                    rows, lambda a, b, unico, s=sheet: f"Hoja: {s}" if unico else f"{s} (filas {a}-{b})")
        finally:
            wb.close()
        return out, None
    return [], None


def _docx_parts(data: bytes) -> tuple[list[tuple[str, str]], list[list[list[str]]]]:
    """Parrafos (nombre de estilo, texto) y tablas de un .docx: python-docx si esta, si no la libreria estandar."""
    try:
        import docx
    except ImportError:
        return _docx_parts_stdlib(data)
    document = docx.Document(io.BytesIO(data))
    paras = [(para.style.name if para.style is not None else "", para.text) for para in document.paragraphs]
    tables = [[[cell.text for cell in row.cells] for row in table.rows] for table in document.tables]
    return paras, tables


DOCX_MAX_XML = 50 * 1024 * 1024  # tope de word/document.xml descomprimido (zip bomb)
_W_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def _docx_parts_stdlib(data: bytes) -> tuple[list[tuple[str, str]], list[list[list[str]]]]:
    """Lector de Word sin dependencias: zipfile + ElementTree sobre word/document.xml (y styles.xml)."""
    import xml.etree.ElementTree as ET
    import zipfile

    w = _W_NS
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        body = ET.fromstring(z.read("word/document.xml")).find(f"{w}body")
        # El id del estilo cambia con el idioma de Word ("Ttulo1" en espanol); el nombre ("heading 1") no.
        names: dict[str, str] = {}
        if "word/styles.xml" in z.namelist():
            for s in ET.fromstring(z.read("word/styles.xml")).iter(f"{w}style"):
                n = s.find(f"{w}name")
                names[s.get(f"{w}styleId", "")] = n.get(f"{w}val", "") if n is not None else ""

    def text_of(el) -> str:
        parts = []
        for node in el.iter():
            if node.tag == f"{w}t":
                parts.append(node.text or "")
            elif node.tag == f"{w}tab":
                parts.append("\t")
            elif node.tag in (f"{w}br", f"{w}cr"):
                parts.append("\n")
        return "".join(parts)

    def span(el, tag: str) -> int:
        n = el.find(tag)
        try:
            return max(0, int(n.get(f"{w}val", "1"))) if n is not None else 0
        except ValueError:
            return 0

    def celdas_fila(tr) -> list[str]:
        """Celdas de una fila alineadas con la rejilla de la tabla, como python-docx: las columnas que la fila se
        salta al principio (gridBefore) van vacias y una celda combinada (gridSpan) se repite en cada columna."""
        fila = [""] * span(tr, f"{w}trPr/{w}gridBefore")
        for tc in tr.findall(f"{w}tc"):
            texto = "\n".join(text_of(p) for p in tc.iter(f"{w}p"))
            fila += [texto] * max(1, span(tc, f"{w}tcPr/{w}gridSpan"))
        return fila

    def blocks(parent):
        for el in parent:
            if el.tag == f"{w}sdt":  # controles de contenido: su texto va dentro de sdtContent
                content = el.find(f"{w}sdtContent")
                if content is not None:
                    yield from blocks(content)
            else:
                yield el

    paras: list[tuple[str, str]] = []
    tables: list[list[list[str]]] = []
    for el in blocks(body if body is not None else []):
        if el.tag == f"{w}p":
            st = el.find(f"{w}pPr/{w}pStyle")
            sid = st.get(f"{w}val", "") if st is not None else ""
            paras.append((names.get(sid) or sid, text_of(el)))
        elif el.tag == f"{w}tbl":
            tables.append([celdas_fila(tr) for tr in el.findall(f"{w}tr")])
    return paras, tables


def _doc_libs_signature() -> str:
    """Que librerias opcionales de documentos hay instaladas: si cambia, se reintentan los omitidos."""
    import importlib.util

    return ",".join(m for m in _DOC_LIBS if importlib.util.find_spec(m) is not None)


def _docs_for_sections(rel: str, sections: list[tuple[str, str]]) -> list[dict]:
    title = Path(rel).stem
    return [{
        "id": None, "seed": f"{rel}|{idx}|{sec_title}", "title": title, "description": "",
        "section": sec_title, "body": sec_body, "fts_section": sec_title, "status": "active",
        "superseded_by": "", "verified_commit": "", "referenced_paths": [], "confirmada": "", "fuente": rel,
        "confianza": "verificada", "canal": "", "capa": "",
    } for idx, (sec_title, sec_body) in enumerate(sections) if sec_body.strip()]


_KIND_PREFIX = {"nota": "not", "leccion": "lec", "pendiente": "pen", "estado": "est", "doc": "doc", "regla": "reg"}
# Bloque que certeza.py inyecta igual en el AGENTS.md de todos los proyectos: no se indexa (ruido repetido).
_MANAGED_BLOCK_RE = re.compile(r"<!-- certeza:seccion-memoria -->.*?<!-- /certeza:seccion-memoria -->\n?", re.S)


def _docs_for_file(root: Path, rel: str, kind: str, raw: str, memory_desc: dict[str, str] | None = None) -> list[dict]:
    """Convierte un archivo fuente en filas de docs (sin ids definitivos de colision). `memory_desc` evita leer
    notas/MEMORY.md del disco (el MCP pasa las descripciones de unos bytes ya verificados)."""
    docs = []
    if kind == "decision":
        records, _ = resolve_decisions(_parse_jsonl_text(raw))
        for rec in records:
            desc = str(rec.get("decision", ""))
            body = rec.get("body") or f"Decisión: {desc}\nDescartado: {rec.get('discarded', '')}\nPor qué: {rec.get('why', '')}"
            ra = str(rec.get("responde_a") or "").strip()
            if ra and not _RESPONDE_A_RE.search(str(body)):
                body = f"{body}\n- Responde a: {ra}"
            docs.append({
                "id": rec["id"], "seed": None, "title": str(rec.get("title", "")), "description": desc,
                "section": str(rec.get("date", "")), "body": str(body), "fts_section": str(rec.get("discarded", "")),
                "status": rec["status"], "superseded_by": rec.get("superseded_by", ""),
                "verified_commit": str(rec.get("verified_commit", "")),
                "referenced_paths": [str(p) for p in rec.get("referenced_paths") or []],
                "confirmada": str(rec.get("date", "")), "fuente": "decisiones.jsonl",
                "confianza": procedencia_confianza(rec.get("confianza")), "canal": procedencia_de(rec)["canal"],
                "capa": "",
            })
        return docs
    stem = Path(rel).stem
    if kind in ("nota", "doc"):
        meta, body = parse_frontmatter(raw)
        title = meta.get("name") or stem
        descs = (memory_desc if memory_desc is not None else _memory_md_desc(root)) if kind == "nota" else {}
        desc = meta.get("description") or descs.get(Path(rel).name.lower(), "")
        confirmada = meta.get("confirmada") or meta.get("modified") or ""
        fuente = meta.get("fuente") or ("" if kind == "nota" else rel)
        vcommit = meta.get("verified_commit") or "" if kind == "nota" else ""
        ref_raw = (meta.get("referenced_paths") or meta.get("code_paths") or "") if kind == "nota" else ""
        refs = [p.strip() for p in re.split(r"[,;]", ref_raw) if p.strip()]
        ra = (meta.get("responde_a") or meta.get("responde-a") or "").strip()
        sust = meta.get("sustituye") or meta.get("supersedes") or ""
        sustituye = [_link_key(m.split("|", 1)[0]) for m in _WIKI_RE.findall(sust)] or [
            _link_key(x) for x in re.split(r"[,;]", sust) if x.strip()]
        fts_extra = _obsidian_fts_extra(meta)
    else:
        title, desc, confirmada, vcommit, refs, body = stem, "", "", "", [], raw
        ra, sustituye, meta, fts_extra = "", [], {}, ""
        fuente = rel
        if kind in ("leccion", "pendiente"):
            title = {"leccion": "lecciones", "pendiente": "pendientes"}[kind]
        elif kind == "regla":
            body = _MANAGED_BLOCK_RE.sub("", raw)
    for idx, (sec_title, sec_body) in enumerate(split_markdown_sections(body, title)):
        if ra:
            sec_body = f"{sec_body}\nResponde a: {ra}"  # la cabecera de la nota vale para todas sus secciones
        docs.append({
            "id": None, "seed": f"{rel}|{idx}|{sec_title}", "title": title, "description": desc,
            "section": sec_title, "body": sec_body, "fts_section": sec_title, "status": "active",
            "superseded_by": "", "verified_commit": vcommit, "referenced_paths": refs,
            "confirmada": confirmada, "fuente": fuente, "sustituye": sustituye if idx == 0 else [],
            "confianza": procedencia_confianza(meta.get("confianza")), "canal": "", "capa": meta.get("capa") or "",
            "fts_extra": fts_extra,
        })
    if CONVERSACION_CONTEXTO_ON and kind == "nota" and len(docs) >= CONVERSACION_MIN_TURNOS and sum(
            len(d["body"]) <= CONVERSACION_TURNO_CHARS for d in docs) >= 0.8 * len(docs):
        # Idea 18: conversacion (casi todo turnos cortos): cada turno contesta al anterior. Va como linea
        # "Responde a:", que entra en los vectores y el reranker y no sale en los pasajes.
        previos = [re.sub(r"\s+", " ", _RESPONDE_A_RE.sub("", d["body"])).strip() for d in docs]
        for i in range(len(docs) - 1, 0, -1):
            antes = previos[i - 1][:CONVERSACION_CONTEXTO_CHARS].rsplit(" ", 1)[0] if len(
                previos[i - 1]) > CONVERSACION_CONTEXTO_CHARS else previos[i - 1]
            if antes:
                docs[i]["body"] = f"{docs[i]['body']}\nResponde a: {docs[i - 1]['section']}: {antes}"
    return docs


_MEMORY_DESC_CACHE: dict = {}
_MEMORY_LINE_RE = re.compile(r"^\s*[-*]\s*(?:\[[^\]\n]*\]\(\s*<?([^)\s>]+?\.md)>?\s*\)|`([^`\n]+?\.md)`)\s*[—–:-]+\s*(.+?)\s*$")


def _memory_md_desc(root: Path) -> dict[str, str]:
    """Descripcion de cada nota segun su linea en notas/MEMORY.md (respaldo si la nota no trae description)."""
    out: dict[str, str] = {}
    p = mem_dir(root).parent / "notas" / "MEMORY.md"
    if p.is_file():
        st = p.stat()
        key = (str(p), st.st_mtime_ns, st.st_size)
        if key in _MEMORY_DESC_CACHE:
            return _MEMORY_DESC_CACHE[key]
        _MEMORY_DESC_CACHE.clear()
        _MEMORY_DESC_CACHE[key] = out
        out.update(parse_memory_md(read_text(p)))
    return out


def parse_memory_md(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for line in text.splitlines():
        m = _MEMORY_LINE_RE.match(line)
        if m:
            name = (m.group(1) or m.group(2)).replace("\\", "/").rsplit("/", 1)[-1].lower()
            out.setdefault(name, m.group(3)[:200])
    return out


def _parse_jsonl_text(raw: str) -> list[dict]:
    out = []
    for line in raw.split("\n"):  # no splitlines: U+2028 dentro de un texto no separa registros
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(rec, dict) and isinstance(rec.get("id"), str) and rec["id"]:
            out.append(rec)
    return out


def _norm_path(p: str) -> str:
    return p.replace("\\", "/").strip().lstrip("./").lower()


def _delete_file_docs(conn: sqlite3.Connection, rel: str) -> None:
    ids = [r[0] for r in conn.execute("SELECT id FROM docs WHERE file = ?", (rel,))]
    for i in range(0, len(ids), 500):
        chunk = ids[i:i + 500]
        marks = ",".join("?" * len(chunk))
        conn.execute(f"DELETE FROM docs_fts WHERE id IN ({marks})", chunk)
        conn.execute(f"DELETE FROM doc_paths WHERE id IN ({marks})", chunk)
        conn.execute(f"DELETE FROM doc_links WHERE src_id IN ({marks})", chunk)
    conn.execute("DELETE FROM docs WHERE file = ?", (rel,))


# ---------------------------------------------------------------------
# Red ligera de enlaces: [[wikilinks]], [texto](nota.md) y citas dec-/not-
# ---------------------------------------------------------------------
_WIKI_RE = re.compile(r"\[\[([^\[\]\n]+?)\]\]")
_MDLINK_RE = re.compile(r"\[[^\]\n]*\]\(\s*<?([^)\s>]+)>?(?:\s+\"[^\"]*\")?\s*\)")
_IDLINK_RE = re.compile(r"\b(?:dec|not)-[0-9a-f]{6,12}\b", re.I)


def _link_key(text: str, path: bool = True) -> str:
    """Clave comparable de un destino: basename sin .md, sin tildes, minusculas y espacios como guiones."""
    s = (text or "").strip()
    if path:
        s = s.replace("\\", "/").rsplit("/", 1)[-1]
        if s.lower().endswith(".md"):
            s = s[:-3]
    return re.sub(r"[\s_]+", "-", fold(s).strip()).strip("-")


def extract_doc_links(body: str, description: str = "") -> list[tuple[str, str]]:
    """Pares unicos (destino_normalizado, tipo) con tipo wiki, md o id."""
    text = f"{description}\n{body}" if description else (body or "")
    if "[[" not in text and "](" not in text and "dec-" not in text.lower() and "not-" not in text.lower():
        return []
    out: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()

    def add(target: str, kind: str) -> None:
        if target and (target, kind) not in seen:
            seen.add((target, kind))
            out.append((target, kind))

    for m in _WIKI_RE.finditer(text):
        # [[nota|Alias]], [[nota#Seccion]] y, dentro de tablas de Obsidian, [[nota\|Alias]]: el destino es "nota".
        add(_link_key(m.group(1).split("|", 1)[0].rstrip("\\").split("#", 1)[0]), "wiki")
    for m in _MDLINK_RE.finditer(text):
        dst = urllib.parse.unquote(m.group(1))
        if dst.startswith("#") or re.match(r"^[a-z][a-z0-9+.-]+:", dst, re.I):
            continue  # ancla pura o URL (http, https, mailto...)
        dst = dst.split("#", 1)[0].split("?", 1)[0]
        if dst.lower().endswith(".md"):
            add(_link_key(dst), "md")
    for m in _IDLINK_RE.finditer(text):
        add(m.group(0).lower(), "id")
    return out


def _insert_docs(conn: sqlite3.Connection, rel: str, kind: str, docs: list[dict]) -> int:
    prefix = _KIND_PREFIX.get(kind, "doc")
    n = 0
    for ord_, d in enumerate(docs):
        doc_id = d["id"] or make_id(prefix, d["seed"])
        clash = conn.execute("SELECT file FROM docs WHERE id = ?", (doc_id,)).fetchone()
        if clash is not None:
            if kind == "decision":
                continue  # id repetido en el jsonl: gana la primera aparicion resuelta
            base_seed = d["seed"] or doc_id
            doc_id = make_id(prefix, base_seed, 16)
            k = 2
            while conn.execute("SELECT 1 FROM docs WHERE id = ?", (doc_id,)).fetchone():
                doc_id = make_id(prefix, f"{base_seed}|{k}", 16)
                k += 1
        sem_hash, sem_ok = _sem_fields(kind, d["title"], d["description"], d["section"], d["body"])
        refs = d["referenced_paths"]
        conn.execute(
            "INSERT INTO docs VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (doc_id, kind, rel, ord_, d["title"], d["description"], d["section"], d["body"], d["status"],
             d["superseded_by"] or "", d["verified_commit"], json.dumps(refs, ensure_ascii=False),
             d["confirmada"], d["fuente"], sem_hash, sem_ok, d.get("confianza") or "verificada",
             d.get("canal") or "", d.get("capa") or ""),
        )
        conn.execute("DELETE FROM docs_fts WHERE id = ?", (doc_id,))
        conn.execute(
            "INSERT INTO docs_fts (id, title, description, section, body) VALUES (?,?,?,?,?)",
            (doc_id, d["title"].replace("-", " ") + (" " + d["fts_extra"] if d.get("fts_extra") else ""),
             d["description"], d["fts_section"], d["body"]),
        )
        for rp in refs:
            np_ = _norm_path(rp)
            if np_:
                conn.execute("INSERT INTO doc_paths VALUES (?,?)", (np_, doc_id))
                base = np_.rsplit("/", 1)[-1]
                if base != np_:
                    conn.execute("INSERT INTO doc_paths VALUES (?,?)", (base, doc_id))
        links = [(doc_id, t, k) for t, k in extract_doc_links(d["body"], d["description"])
                 if not (k == "id" and doc_id.startswith(t))]
        links += [(doc_id, t, "sustituye") for t in d.get("sustituye") or [] if t]
        if links:
            conn.executemany("INSERT INTO doc_links VALUES (?,?,?)", links)
        n += 1
    return n


def _aplicar_sustituye(conn: sqlite3.Connection) -> None:
    """Vigencia explicita entre notas: la cabecera `sustituye: [[nota-vieja]]` anula la nota vieja en el indice (como
    `supersedes` en decisiones): sale de la busqueda normal y, con anuladas, lleva [ANULADA->id de la nueva]. Se
    recalcula entera tras cada indexado, asi que reindexar solo la vieja no la resucita."""
    conn.execute("UPDATE docs SET status = 'active', superseded_by = '' WHERE kind != 'decision' AND status = 'overturned'")
    pares = conn.execute("SELECT l.src_id, l.dst_target, d.file FROM doc_links l JOIN docs d ON d.id = l.src_id "
                         "WHERE l.kind = 'sustituye'").fetchall()
    if not pares:
        return
    por_clave: dict[str, set[str]] = {}
    for f, t in conn.execute("SELECT DISTINCT file, title FROM docs WHERE kind != 'decision'"):
        for k in {_link_key(f), _link_key(t, path=False)} - {""}:
            por_clave.setdefault(k, set()).add(f)
    anuladas = {f for _, t, src_f in pares for f in por_clave.get(t, ()) if f != src_f}
    for src, t, src_f in pares:
        if src_f in anuladas:
            continue  # una nota ya sustituida no anula a otras (evita ciclos)
        for f in por_clave.get(t, ()):
            if f != src_f:
                conn.execute("UPDATE docs SET status = 'overturned', superseded_by = ? WHERE file = ? AND kind != 'decision'",
                             (src, f))


def _generation(conn: sqlite3.Connection) -> int:
    row = conn.execute("SELECT value FROM meta WHERE key = 'generation'").fetchone()
    return int(row[0]) if row else 0


def _db_ident(conn: sqlite3.Connection) -> tuple[str, int]:
    """(id propio de la base, generacion). El id aleatorio vive en `meta` (se crea la primera vez): dos bases con la
    misma db_key y la misma generacion, como dos espacios de un servidor, nunca comparten la cache de vectores."""
    vals = dict(conn.execute("SELECT key, value FROM meta WHERE key IN ('db_id', 'generation')").fetchall())
    dbid = vals.get("db_id")
    if not dbid:
        try:
            conn.execute("INSERT OR IGNORE INTO meta VALUES ('db_id', ?)", (secrets.token_hex(16),))
            dbid = conn.execute("SELECT value FROM meta WHERE key = 'db_id'").fetchone()[0]
        except sqlite3.DatabaseError:
            dbid = "efimero-" + secrets.token_hex(16)  # base de solo lectura: sin id estable, la cache no se reutiliza
    return dbid, int(vals.get("generation") or 0)


def _modelos_cargados() -> bool:
    return any(v is not None for k, v in _SEM_CACHE.items() if k[0] == "sem")


def precalcular_vectores(root: Path) -> dict:
    """Vectores pendientes de la capa semantica (0 dependencias: si no hay modelos, no hace nada)."""
    sem = get_semantic_ctx(load_config(root))
    if sem is None:
        return {"calculados": 0, "modelo": None}
    t0 = time.perf_counter()
    conn = connect(index_path(root))
    try:
        n = _ensure_vectors(conn, sem)
    except Exception as exc:  # un fallo del modelo no rompe el indexado: la consulta los calculara
        return {"calculados": 0, "modelo": sem["name"], "error": f"{type(exc).__name__}: {exc}"[:200]}
    finally:
        conn.close()
    return {"calculados": n, "modelo": sem["name"], "segundos": round(time.perf_counter() - t0, 1)}


_CONFORMAL_CACHE: dict[str, tuple[int, int, dict | None]] = {}


def _cargar_modulo_conformal():
    """Carga opcional de `calibracion_conformal.py` (nunca falla si no existe en el proyecto)."""
    import importlib
    import importlib.util

    try:
        return importlib.import_module("calibracion_conformal")
    except ImportError:
        pass
    for cand in (Path(__file__).resolve().parent / "calibracion_conformal.py",
                 Path(__file__).resolve().parent.parent / "calibracion_conformal.py"):
        if cand.is_file():
            spec = importlib.util.spec_from_file_location("calibracion_conformal", cand)
            if spec and spec.loader:
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
                return mod
    return None


def _aplicar_umbrales_conformal(ctx: Ctx, rer: dict) -> dict:
    """Aplica umbrales calibrados desde memoria/.mem/conformal.json si esta activo (coste ~0 ms con cache)."""
    env = os.environ.get("MEM_CONFORMAL", "").strip()
    if env == "0" or (env != "1" and not ctx.cfg.get("calibracion_conformal")):
        return rer
    ruta = mem_dir(ctx.root) / "conformal.json"
    try:
        st = ruta.stat()
    except OSError:
        return rer
    key = str(ruta)
    prev = _CONFORMAL_CACHE.get(key)
    if prev is not None and prev[0] == st.st_mtime_ns and prev[1] == st.st_size:
        data = prev[2]
    else:
        try:
            data = json.loads(ruta.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            data = None
        _CONFORMAL_CACHE[key] = (st.st_mtime_ns, st.st_size, data)
    if not data or not data.get("aplicado") or data.get("modelo") != rer.get("name"):
        return rer
    cal = data.get("calibrado") or {}
    if not all(k in cal for k in ("high", "mid", "gap")):
        return rer
    out = {**rer, "high": float(cal["high"]), "mid": float(cal["mid"]), "gap": float(cal["gap"])}
    if "score_min" in cal and cal["score_min"] is not None:
        out["conformal_score_min"] = float(cal["score_min"])
        out["conformal_beta"] = float(cal.get("score_beta", 0.5))
    return out


def build_index(root: Path, force: bool = False, vectores: bool = False,
                calibrar_conformal: bool | None = None) -> dict:
    """Indexa de forma incremental. `force` reconstruye todo dentro de una transaccion. Los vectores pendientes se
    calculan aqui (fuera del candado del indice) si se piden o si los modelos ya estan cargados en este proceso y
    algo cambio: asi la primera consulta no paga el arranque en frio."""
    info = _build_index(root, force)
    con_vectores = bool(vectores or (info["updated_files"] and _modelos_cargados()))
    if con_vectores or calibrar_conformal is True:
        info["vectores"] = precalcular_vectores(root.resolve())
    activar_conf = calibrar_conformal if calibrar_conformal is not None else (
        os.environ.get("MEM_CONFORMAL") == "1" and bool(vectores)
    )
    if activar_conf:
        mod = _cargar_modulo_conformal()
        if mod is not None:
            import types
            mem_ref = sys.modules.get(__name__) or types.SimpleNamespace(
                Ctx=Ctx, get_reranker_ctx=get_reranker_ctx, search_ctx=search_ctx, mem_dir=mem_dir,
            )
            info["conformal"] = mod.calibrar_proyecto(root.resolve(), mem_ref)
    return info


def _build_index(root: Path, force: bool = False) -> dict:
    root = root.resolve()
    cfg = load_config(root)
    db_p = index_path(root)
    with lock_for(root, "index", timeout=30):
        try:
            return _build_index_once(root, cfg, db_p, force)
        except sqlite3.DatabaseError:
            _reset_corrupt_index(db_p)
            info = _build_index_once(root, cfg, db_p, force=True)
            info["reconstruido"] = True
            return info


def _build_index_once(root: Path, cfg: dict, db_p: Path, force: bool = False) -> dict:
    conn = connect(db_p)
    try:
        ensure_schema(conn)
        sources, problems = index_sources(root, cfg)
        known = {r[0]: (r[1], r[2], r[3]) for r in conn.execute("SELECT path, mtime_ns, size, sha256 FROM files")}
        current = {rel for rel, _, _ in sources}
        # Avisos de documentos (PDF escaneado, libreria ausente...) guardados para que se sigan viendo
        # aunque el archivo no se vuelva a leer. Si cambian las librerias instaladas, se reintentan.
        row = conn.execute("SELECT value FROM meta WHERE key = 'doc_avisos'").fetchone()
        stored = json.loads(row[0]) if row else {}
        avisos: dict = dict(stored.get("avisos") or {})
        libs = _doc_libs_signature() if avisos else stored.get("libs", "")
        retry = set(avisos) if avisos and libs != stored.get("libs") else set()
        # Si cambia notas/MEMORY.md se releen las notas: su linea es la descripcion de las que no traen una.
        idx_md = root / "memoria" / "notas" / "MEMORY.md"
        md_st = idx_md.stat() if idx_md.is_file() else None
        md_hash = f"{md_st.st_mtime_ns}:{md_st.st_size}" if md_st else ""  # sin leerlo en cada consulta
        row = conn.execute("SELECT value FROM meta WHERE key = 'memory_md'").fetchone()
        if (row[0] if row else "") != md_hash:
            retry |= {rel for rel, _, kind in sources if kind == "nota"}
        stats_cache = {}
        todo = []
        for rel, p, kind in sources:
            st = p.stat()
            stats_cache[rel] = (st.st_mtime_ns, st.st_size)
            prev = known.get(rel)
            if force or rel in retry or prev is None or prev[0] != st.st_mtime_ns or prev[1] != st.st_size:
                todo.append((rel, p, kind))
        removed = [rel for rel in known if rel not in current]

        def with_avisos(probs: list[str]) -> list[str]:
            return probs + [avisos[r] for r in sorted(avisos) if r in current]

        if not todo and not removed and not force:
            total = conn.execute("SELECT COUNT(*) FROM docs").fetchone()[0]
            return {"updated_files": 0, "total_docs": total, "problemas": with_avisos(problems)}
        updated = 0
        conn.execute("BEGIN IMMEDIATE")
        try:
            if force:
                for t in ("docs", "docs_fts", "doc_paths", "doc_links", "files"):
                    conn.execute(f"DELETE FROM {t}")
                known = {}
                avisos = {}
            for rel, p, kind in todo:
                data = p.read_bytes()
                digest = sha256_bytes(data)
                mtime_ns, size = stats_cache[rel]
                prev = known.get(rel)
                if prev is not None and prev[2] == digest and rel not in retry:
                    conn.execute("UPDATE files SET mtime_ns = ?, size = ? WHERE path = ?", (mtime_ns, size, rel))
                    continue
                avisos.pop(rel, None)
                if kind == "doc" and p.suffix.lower() != ".md":
                    try:
                        sections, aviso = _extract_doc_sections(p, data)
                    except Exception as exc:  # documento corrupto o cifrado: se avisa, nunca rompe el indice
                        sections, aviso = [], f"No se pudo leer {p.name}: {type(exc).__name__}: {exc}"[:300]
                    if aviso:
                        avisos[rel] = aviso
                    docs = _docs_for_sections(rel, sections)
                else:
                    docs = _docs_for_file(root, rel, kind, decode_text(data))
                _delete_file_docs(conn, rel)
                _insert_docs(conn, rel, kind, docs)
                conn.execute("INSERT OR REPLACE INTO files VALUES (?,?,?,?)", (rel, mtime_ns, size, digest))
                updated += 1
            for rel in removed:
                _delete_file_docs(conn, rel)
                conn.execute("DELETE FROM files WHERE path = ?", (rel,))
                avisos.pop(rel, None)
                updated += 1
            conn.execute("INSERT OR REPLACE INTO meta VALUES ('memory_md', ?)", (md_hash,))
            if avisos != stored.get("avisos", {}) or (avisos and libs != stored.get("libs")):
                libs = _doc_libs_signature() if avisos else ""
                conn.execute("INSERT OR REPLACE INTO meta VALUES ('doc_avisos', ?)",
                             (json.dumps({"libs": libs, "avisos": avisos}, ensure_ascii=False),))
            if updated or force:
                _aplicar_sustituye(conn)
                conn.execute("DELETE FROM docs_vec WHERE id NOT IN (SELECT id FROM docs)")
                conn.execute(
                    "UPDATE meta SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT) WHERE key = 'generation'"
                )
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise
        total = conn.execute("SELECT COUNT(*) FROM docs").fetchone()[0]
        return {"updated_files": updated, "total_docs": total, "problemas": with_avisos(problems)}
    finally:
        conn.close()


def index_verified(conn: sqlite3.Connection, root: Path, changed: list[tuple], removed: list[str],
                   memory_desc: dict[str, str] | None = None) -> int:
    """Indexa en `conn` fuentes que quien llama ya ha leido y verificado: (rel, tipo, bytes, sha256, mtime_ns,
    tamano). No abre archivos, no toma candados ni llama a Git: lo usa el MCP sobre una base `:memory:` privada.
    Si quien llama ya tiene una transaccion abierta (el servidor guarda las fuentes en la misma), va dentro de ella
    con un SAVEPOINT y el COMMIT final es suyo."""
    if not conn.in_transaction:
        ensure_schema(conn)
    if not changed and not removed:
        return 0
    anidada = conn.in_transaction
    conn.execute("SAVEPOINT index_verified" if anidada else "BEGIN IMMEDIATE")
    try:
        for rel, kind, data, digest, mtime_ns, size in changed:
            if kind == "doc" and Path(rel).suffix.lower() != ".md":
                try:
                    sections, _ = _extract_doc_sections(Path(rel), data)
                except Exception:  # documento corrupto: se omite, nunca rompe el indice
                    sections = []
                docs = _docs_for_sections(rel, sections)
            else:
                docs = _docs_for_file(root, rel, kind, decode_text(data), memory_desc=memory_desc)
            _delete_file_docs(conn, rel)
            _insert_docs(conn, rel, kind, docs)
            conn.execute("INSERT OR REPLACE INTO files VALUES (?,?,?,?)", (rel, mtime_ns, size, digest))
        for rel in removed:
            _delete_file_docs(conn, rel)
            conn.execute("DELETE FROM files WHERE path = ?", (rel,))
        _aplicar_sustituye(conn)
        conn.execute("DELETE FROM docs_vec WHERE id NOT IN (SELECT id FROM docs)")
        conn.execute("UPDATE meta SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT) WHERE key = 'generation'")
        conn.execute("RELEASE index_verified" if anidada else "COMMIT")
    except BaseException:
        if anidada:
            conn.execute("ROLLBACK TO index_verified")
            conn.execute("RELEASE index_verified")
        else:
            conn.execute("ROLLBACK")
        raise
    return len(changed) + len(removed)


# =====================================================================
# CAPA SEMANTICA OPCIONAL (ONNX CPU). Si no hay modelos, no hace nada.
# =====================================================================
MODELS_DIR = Path.home() / ".cache" / "certeza" / "models"
# carpeta, onnx, etiqueta, pooling, prefijo consulta, prefijo pasaje,
# cand_sim, confirm_sim, strong_sim, solo_sim, solo_margin, solo_z, licencia
SEM_MODELS = (
    ("snowflake-arctic-embed-m-v2.0", "onnx/model_int8.onnx", "arctic2", "sent", "query: ", "",
     0.20, 0.28, 0.35, 0.38, 0.20, 2.5, "Apache-2.0"),
    ("multilingual-e5-small", "onnx/model_quantized.onnx", "e5s", "mean", "query: ", "passage: ",
     0.77, 0.815, 0.99, 0.852, 0.048, 2.6, "MIT"),
)
# carpeta, onnx, logit alto, logit medio, salto minimo sobre la mediana del pool, licencia, permitido por defecto.
# Misma vara para cualquier candidato, lexico o semantico: se acepta con logit >= alto, o con logit >= medio si
# ademas destaca de la mediana del pool hibrido. gte calibrado el 2026-12-09 SOLO con las baterias de desarrollo de
# evaluar.py (estandar, desarrollo y notas largas, con sus trampas del mismo tema; 104 consultas dependientes del
# umbral). Criterio fijado antes de mirar: maximo de aciertos, desempate por menos erroneas y solo puntos cuyos
# vecinos no caen mas de 1. Resultado: medio -0,25..-0,20 (centro -0,22) y salto 0,6. Cualquier alto >= +0,1 daba
# lo mismo: +1,0 queda lejos de la peor trampa (+0,08). Anti-sobreajuste, externo y proyectos reales: solo control.
# mmarco y jina conservan sus valores anteriores (sin recalibrar).
RERANK_MODELS = (
    ("gte-multilingual-reranker-base", "onnx/model_int8.onnx", 1.00, -0.22, 0.60, "Apache-2.0", True),
    ("mmarco-mMiniLMv2-L12-H384-v1", "onnx/model_quint8_avx2.onnx", -2.20, -3.20, 1.50, "Apache-2.0", True),
    ("jina-reranker-v2-base-multilingual", "onnx/model_int8.onnx", -1.20, -2.25, 0.95, "CC-BY-NC-4.0", False),
)
# Gate fijo de la banda media: nota + 0,5 * salto >= tau (docs/gate-fijo.md). Solo para el reranker en el que se
# eligio tau (dev + calibracion); con calibracion conformal activa manda su score_min por proyecto.
GATE_FIJO = {"gte-multilingual-reranker-base": 0.20}
GATE_BETA = 0.5
RERANK_BUDGET = 15  # pool hibrido: pares (consulta, mejor trozo) que puntua el reranker por busqueda
PASSAGE_TIE_BUDGET = 6  # lineas empatadas que se comparan por significado en `ask`
_SEM_CACHE: dict = {}
_VEC_CACHE: dict = {}
_LOAD_ERRORS: dict = {}  # modelo -> error al cargarlo (se muestra en estado, meta y autoprueba)
_WORKER_IDLE_DEFAULT = 300.0  # 5 min sin uso -> se cierra solo (0 RAM en reposo)
# Version del protocolo cliente-trabajador (1: token en claro; 2: reto HMAC mutuo). Subela si cambia el formato
# de las peticiones o respuestas: entra en la huella del archivo de estado, asi un trabajador viejo no sirve a un
# cliente nuevo ni al reves (docs/worker-global.md).
WORKER_PROTOCOLO = 2
# Cola del trabajador: un embed de mas de WORKER_EMBED_CONSULTA textos es indexado (prioridad baja) y se hace en
# micro-lotes de WORKER_MICRO_LOTE; entre uno y otro pasan antes las consultas (rerank, embed corto).
WORKER_MICRO_LOTE = 16
WORKER_EMBED_CONSULTA = 8
WORKER_CONEXIONES = 32  # conexiones atendidas a la vez; el resto espera en la cola del socket
_WORKER_RAIZ: Path | None = None  # raiz del proyecto (cli.main la fija); solo cuenta con MEM_WORKER_LOCAL=1


class SemanticUnavailable(RuntimeError):
    """El trabajador semantico no responde y este proceso no puede cargar ONNX (perfil MCP)."""


def _worker_enabled() -> bool:
    return (
        os.environ.get("MEM_NO_WORKER") != "1"
        and os.environ.get("MEM_IS_WORKER") != "1"
        and os.environ.get("MEM_NO_SEMANTIC") != "1"
    )


def _no_local_onnx() -> bool:
    """Perfil MCP: el proceso nunca carga ONNX; solo usa el trabajador compartido o se queda en lexico."""
    return os.environ.get("MEM_NO_LOCAL_ONNX") == "1"


def _fijar_raiz_worker(root: Path | None) -> None:
    global _WORKER_RAIZ
    _WORKER_RAIZ = root


def _worker_clave() -> str:
    """Huella de compatibilidad: protocolo, carpeta de modelos y modelos forzados por variable de entorno
    (pruebas de otra variante). Sin variables forzadas, todos los proyectos del usuario dan la misma."""
    partes = (str(WORKER_PROTOCOLO), os.path.normcase(str(MODELS_DIR.resolve(strict=False))),
              os.environ.get("MEM_EMBEDDER", ""), os.environ.get("MEM_RERANKER", ""))
    return hashlib.sha256("|".join(partes).encode("utf-8")).hexdigest()[:12]


def _worker_dir() -> Path:
    """Un solo trabajador por usuario en ~/.certeza/worker/ (o MEM_WORKER_DIR). MEM_WORKER_LOCAL=1 lo aisla en
    memoria/.mem/worker/ del proyecto (fuera de git y de la nube)."""
    if os.environ.get("MEM_WORKER_LOCAL") == "1":
        return mem_dir(_WORKER_RAIZ or find_project_root()) / "worker"
    env = os.environ.get("MEM_WORKER_DIR", "").strip()
    return Path(env) if env else Path.home() / ".certeza" / "worker"


def _worker_state_path() -> Path:
    env = os.environ.get("MEM_WORKER_STATE", "").strip()  # ruta exacta: la hereda el hijo que se lanza
    if env:
        return Path(env)
    return _worker_dir() / f"semantic-worker-p{WORKER_PROTOCOLO}-{_worker_clave()}.json"


def _worker_lock_path(nombre: str) -> Path:
    p = _worker_state_path()
    return p.with_name(f"{p.stem}-{nombre}.lock")


def _pid_vivo(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name != "nt":
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            return False  # es de otro usuario: no es nuestro trabajador
        return True
    import ctypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
    k32.OpenProcess.restype = ctypes.c_void_p
    k32.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
    k32.GetExitCodeProcess.restype = ctypes.c_int
    k32.CloseHandle.argtypes = [ctypes.c_void_p]
    k32.CloseHandle.restype = ctypes.c_int
    h = k32.OpenProcess(0x1000, 0, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return False  # no existe o es de otro usuario: no es nuestro trabajador
    try:
        code = ctypes.c_uint32(0)
        return bool(k32.GetExitCodeProcess(h, ctypes.byref(code))) and code.value == 259  # STILL_ACTIVE
    finally:
        k32.CloseHandle(h)


def _worker_read_state(p: Path | None = None) -> dict | None:
    """Estado del trabajador vivo y compatible. Con `p` lee un archivo concreto sin exigir protocolo (el
    trabajador anterior en ~/.certeza/semantic-worker.json, solo para pararlo)."""
    exigir = p is None
    p = p or _worker_state_path()
    if not p.is_file():
        return None
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return None
        if data.get("host") != "127.0.0.1" or not isinstance(data.get("port"), int) or not data.get("token"):
            return None
        if os.path.normcase(str(data.get("models_dir", ""))) != os.path.normcase(str(MODELS_DIR.resolve(strict=False))):
            return None
        if exigir and data.get("protocolo") != WORKER_PROTOCOLO:
            return None
        # Estado huerfano (el trabajador murio sin borrarlo): no se manda el token a quien escuche ahora en ese puerto.
        if not isinstance(data.get("pid"), int) or not _pid_vivo(data["pid"]):
            return None
        return data
    except Exception:
        return None


def _worker_token_archivo() -> str:
    """Token compartido de un servicio de modelos fijo (MEM_WORKER_TOKEN_FILE): se lee del archivo, nunca del entorno."""
    ruta = os.environ.get("MEM_WORKER_TOKEN_FILE", "").strip()
    if not ruta:
        return ""
    try:
        return Path(ruta).read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _worker_externo() -> dict | None:
    """Servicio de modelos en una direccion fija (MEM_WORKER_ADDR=host:puerto, p. ej. otro contenedor en una red
    privada). Mismo protocolo y mismo reto HMAC que el trabajador local; el token sale de MEM_WORKER_TOKEN_FILE.
    Sin la variable (lo normal) no hay cambio: trabajador propio en 127.0.0.1 con su archivo de estado."""
    addr = os.environ.get("MEM_WORKER_ADDR", "").strip()
    if not addr:
        return None
    host, _, port = addr.rpartition(":")
    token = _worker_token_archivo()
    if not host or not port.isdigit() or not token:
        return {}  # mal configurado: no se arranca un trabajador local en su lugar
    return {"host": host.strip("[]"), "port": int(port), "token": token, "externo": True}


def _worker_firma(token: str, lado: str, nonce_c: str, nonce_s: str) -> str:
    import hmac

    return hmac.new(token.encode("utf-8"), f"{lado}|{nonce_c}|{nonce_s}".encode("utf-8"), "sha256").hexdigest()


def _worker_send(state: dict, payload: dict, timeout: float = 30.0) -> dict | None:
    """Prueba mutua antes de hablar: el trabajador firma el reto del cliente con el token y solo entonces el
    cliente manda la consulta firmada. El token nunca viaja, y quien escuche en un puerto huerfano no recibe
    ni el token ni la consulta."""
    import hmac
    import secrets
    import socket

    token = str(state["token"])
    nonce_c = secrets.token_hex(16)
    try:
        with socket.create_connection((state.get("host") or "127.0.0.1", int(state["port"])), timeout=timeout) as sock:
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            sock.settimeout(timeout)
            fh = sock.makefile("rb")
            sock.sendall((json.dumps({"hello": nonce_c}) + "\n").encode("utf-8"))
            hola = json.loads(fh.readline(4096).decode("utf-8"))
            nonce_s = str(hola.get("nonce", ""))
            if len(nonce_s) != 32 or not hmac.compare_digest(
                    str(hola.get("proof", "")), _worker_firma(token, "s", nonce_c, nonce_s)):
                return None
            req = {**payload, "auth": _worker_firma(token, "c", nonce_c, nonce_s)}
            sock.sendall((json.dumps(req, ensure_ascii=False) + "\n").encode("utf-8"))
            line = fh.readline().rstrip(b"\n")
        if not line:
            return None
        resp = json.loads(line.decode("utf-8"))
        return resp if isinstance(resp, dict) else None
    except Exception:
        return None


def _remote_call(ctx: dict, payload: dict) -> dict | None:
    """Envia una inferencia al trabajador. Si no responde (p. ej. cerro por TTL), su direccion ya no vale: se
    olvida y se reconecta una sola vez. Sin respuesta y en perfil MCP lanza SemanticUnavailable; si no, None
    (quien llama decide si carga el modelo en proceso)."""
    st = ctx.get("worker") or _ensure_worker()
    resp = _worker_send(st, payload) if st else None
    if not (resp and resp.get("ok")):
        ctx["worker"] = None
        st = _ensure_worker()
        if st:
            ctx["worker"] = st
            resp = _worker_send(st, payload)
    if resp and resp.get("ok"):
        return resp
    if _no_local_onnx():
        raise SemanticUnavailable("trabajador semantico no disponible")
    return None


def _probe_worker() -> dict | None:
    st = _worker_read_state()
    if st and (_worker_send(st, {"op": "ping"}, timeout=0.5) or {}).get("ok"):
        return st
    return None


def _ensure_worker(timeout_start: float = 3.0) -> dict | None:
    """Devuelve el estado de un worker semantico local vivo; si no existe, lo arranca bajo demanda.

    Candado de arranque con doble comprobacion: aunque muchos procesos lleguen a la vez en frio,
    solo uno lanza el hijo y los demas esperan y lo encuentran vivo.
    """
    if not _worker_enabled():
        return None
    ext = _worker_externo()
    if ext is not None:
        ok = ext and (_worker_send(ext, {"op": "ping"}, timeout=2.0) or {}).get("ok")
        return ext if ok else None
    st = _probe_worker()
    if st:
        return st
    boot = FileLock(_worker_lock_path("boot"), timeout=12.0)
    if not boot.acquire():
        return _probe_worker()
    try:
        st = _probe_worker()
        if st:
            return st
        return _spawn_worker(timeout_start)
    finally:
        boot.release()


def _spawn_worker(timeout_start: float) -> dict | None:
    idle_s = float(os.environ.get("MEM_WORKER_IDLE_S", str(_WORKER_IDLE_DEFAULT)) or _WORKER_IDLE_DEFAULT)
    env = dict(os.environ)
    env["MEM_IS_WORKER"] = "1"
    env["MEM_WORKER_STATE"] = str(_worker_state_path())  # el hijo usa exactamente la misma ruta que el cliente
    env.pop("MEM_NO_LOCAL_ONNX", None)  # el trabajador es justo quien carga los modelos
    cmd = [sys.executable, str(Path(__file__).resolve()), "_semantic-worker", "--idle", str(idle_s)]
    kw: dict = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, "env": env}
    if os.name == "nt":
        kw["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "DETACHED_PROCESS", 0)
    else:
        kw["start_new_session"] = True
    try:
        subprocess.Popen(cmd, **kw)
    except Exception:
        return None
    deadline = time.monotonic() + timeout_start
    while time.monotonic() < deadline:
        time.sleep(0.05)
        st = _probe_worker()
        if st:
            return st
    return None


def _stop_semantic_worker() -> bool:
    """Para el trabajador compatible y, sin rutas forzadas, tambien el anterior por usuario
    (~/.certeza/semantic-worker.json), que lanzan los proyectos aun sin propagar."""
    estados = [_worker_read_state()]
    if not any(os.environ.get(v) for v in ("MEM_WORKER_STATE", "MEM_WORKER_DIR", "MEM_WORKER_LOCAL")):
        estados.append(_worker_read_state(Path.home() / ".certeza" / "semantic-worker.json"))
    parado = False
    for st in estados:
        if st:
            resp = _worker_send(st, {"op": "shutdown"}, timeout=2.0)
            parado = bool(resp and resp.get("ok")) or parado
    return parado


def _worker_alive_lock() -> FileLock:
    return FileLock(_worker_lock_path("alive"), timeout=0)


def _run_semantic_worker(idle_s: float = _WORKER_IDLE_DEFAULT) -> bool:
    """Un solo worker por usuario y huella: candado exclusivo de vida antes de cargar nada.

    Si otro worker vivo ya lo tiene, sale al momento sin abrir puerto ni cargar ONNX. Devuelve si sirvio.
    """
    alive = _worker_alive_lock()
    if not alive.acquire():
        return False
    try:
        _serve_semantic_worker(idle_s)
        return True
    finally:
        alive.release()


def _crear_socket_worker(host: str = "127.0.0.1", port: int = 0):
    """Crea y enlaza el socket del worker, por defecto en 127.0.0.1:0 (MEM_WORKER_BIND y MEM_WORKER_PORT lo cambian
    para un servicio de modelos en una red privada; el reto HMAC sigue igual).

    En Windows evita SO_REUSEADDR (que permite secuestrar puertos en uso) y activa SO_EXCLUSIVEADDRUSE
    si la plataforma lo ofrece; en POSIX mantiene SO_REUSEADDR."""
    import socket

    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    if os.name == "nt":
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            srv.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    else:
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind((host, port))
    return srv


def _serve_semantic_worker(idle_s: float, clock=time.monotonic, backend=None, poll: float = 0.5) -> None:
    """Worker semantico local bajo demanda: escucha solo en 127.0.0.1 y se cierra tras `idle_s` sin inferencia.

    El TTL cuenta desde la ultima inferencia terminada (embed o rerank): los ping, que hacen los clientes solo
    para saber si sigue vivo, no lo renuevan. `clock`, `backend(op, req)` y `poll` permiten probarlo sin modelos
    ni esperas largas."""
    import itertools
    import queue
    import secrets
    import socket
    import threading

    state_p = _worker_state_path()
    state_p.parent.mkdir(parents=True, exist_ok=True)
    lock_p = state_p.with_suffix(".lock")
    with FileLock(lock_p, timeout=5.0):
        existing = _worker_read_state()
        if existing and (_worker_send(existing, {"op": "ping"}, timeout=0.5) or {}).get("ok"):
            return
        srv = _crear_socket_worker(os.environ.get("MEM_WORKER_BIND", "").strip() or "127.0.0.1",
                                   int(os.environ.get("MEM_WORKER_PORT", "0") or 0))
        srv.listen(16)
        srv.settimeout(poll)
        port = srv.getsockname()[1]
        token = _worker_token_archivo() or secrets.token_hex(16)
        state = {
            "host": "127.0.0.1",
            "port": port,
            "token": token,
            "pid": os.getpid(),
            "models_dir": str(MODELS_DIR.resolve(strict=False)),
            "version": MOTOR_VERSION,
            "protocolo": WORKER_PROTOCOLO,
            "idle_s": idle_s,
        }
        tmp = state_p.with_name(f".{state_p.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
        if os.name != "nt":
            try:
                os.chmod(tmp, 0o600)
            except OSError:
                pass
        _replace_retry(tmp, state_p)

    local_models: dict[tuple[str, str], dict] = {}

    def _get_local(model_name: str, rel: str, pooling: str = "", par: bool = False) -> dict:
        key = (model_name, rel)
        if key not in local_models:
            base = _load_onnx(MODELS_DIR / model_name, rel, par=par and RERANK_PARALELO)
            if pooling:
                base["pooling"] = pooling
            local_models[key] = base
        elif pooling and "pooling" not in local_models[key]:
            local_models[key]["pooling"] = pooling
        return local_models[key]

    def _infer(op: str, req: dict) -> dict:
        if backend is not None:
            return backend(op, req)
        if op == "embed":
            m = _get_local(str(req["model"]), str(req["rel"]), str(req.get("pooling", "mean")))
            arr = embed_texts(m, list(req.get("texts") or []), batch_size=int(req.get("batch_size", 1)))
            return {"ok": True, "vectors": arr.tolist()}
        m = _get_local(str(req["model"]), str(req["rel"]), par=True)
        pairs = [(str(a), str(b)) for a, b in (req.get("pairs") or [])]
        return {"ok": True, "scores": rerank_pairs(m, pairs)}

    # Conexiones en hilos ligeros de E/S (el ping se contesta al momento) y un solo hilo de inferencia ONNX que
    # saca trabajos de una cola de prioridad: consultas antes que indexado. Un embed largo se hace en micro-lotes y
    # vuelve a la cola entre uno y otro, asi una consulta que llega en medio espera como mucho un micro-lote.
    cola: queue.PriorityQueue = queue.PriorityQueue()
    turno = itertools.count()
    parar = threading.Event()
    candado = threading.Lock()
    marcas = {"ultima": clock(), "activas": 0}
    huecos = threading.BoundedSemaphore(WORKER_CONEXIONES)

    def _borrar_estado() -> None:
        try:
            cur = json.loads(state_p.read_text(encoding="utf-8")) if state_p.is_file() else {}
            if cur.get("token") == token:
                state_p.unlink(missing_ok=True)
        except Exception:
            pass

    def _terminar(trabajo: dict, resp: dict) -> None:
        trabajo["resp"] = resp
        trabajo["hecho"].set()

    def _inferencia() -> None:
        while True:
            _, _, trabajo = cola.get()
            if trabajo is None:
                break
            if parar.is_set():
                _terminar(trabajo, {"ok": False, "error": "shutdown"})
                continue
            req = trabajo["req"]
            try:
                textos = trabajo["textos"]
                if trabajo["op"] == "embed" and len(textos) > trabajo["lote"]:
                    trozo = textos[trabajo["hechos"]:trabajo["hechos"] + trabajo["lote"]]
                    resp = _infer("embed", {**req, "texts": trozo})
                    if resp.get("ok"):
                        trabajo["vectores"].extend(resp.get("vectors") or [])
                        trabajo["hechos"] += len(trozo)
                        if trabajo["hechos"] < len(textos):
                            with candado:
                                marcas["ultima"] = clock()
                            cola.put((trabajo["prio"], trabajo["turno"], trabajo))  # cede el paso a las consultas
                            continue
                        resp = {**resp, "vectors": trabajo["vectores"]}
                else:
                    resp = _infer(trabajo["op"], req)
            except Exception as exc:
                resp = {"ok": False, "error": f"{type(exc).__name__}: {exc}"[:300]}
            with candado:
                marcas["ultima"] = clock()
            _terminar(trabajo, resp)

    def _encolar(op: str, req: dict) -> dict:
        textos = list(req.get("texts") or []) if op == "embed" else []
        bs = max(1, int(req.get("batch_size", 1) or 1))
        consulta = op == "rerank" or len(textos) <= WORKER_EMBED_CONSULTA
        trabajo = {"op": op, "req": req, "textos": textos, "hechos": 0, "vectores": [], "hecho": threading.Event(),
                   "prio": 0 if consulta else 1, "turno": next(turno),
                   # Multiplo de batch_size: los lotes internos de embed_texts quedan iguales que sin trocear.
                   "lote": bs * max(1, WORKER_MICRO_LOTE // bs)}
        cola.put((trabajo["prio"], trabajo["turno"], trabajo))
        while not trabajo["hecho"].wait(1.0):
            if not motor_hilo.is_alive():  # llego tras el cierre: nadie lo va a atender
                return {"ok": False, "error": "shutdown"}
        return trabajo["resp"]

    def _atender(conn) -> None:
        try:
            conn.settimeout(30.0)
            conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            fh = conn.makefile("rb")
            line = fh.readline(16 * 1024 * 1024)
            req = json.loads(line.decode("utf-8")) if line.strip() else {}
            autorizado = False
            if isinstance(req, dict) and isinstance(req.get("hello"), str) and len(req["hello"]) == 32:
                nonce_c, nonce_s = req["hello"], secrets.token_hex(16)
                prueba = {"nonce": nonce_s, "proof": _worker_firma(token, "s", nonce_c, nonce_s)}
                conn.sendall((json.dumps(prueba) + "\n").encode("utf-8"))
                line = fh.readline(16 * 1024 * 1024)
                req = json.loads(line.decode("utf-8")) if line.strip() else {}
                autorizado = isinstance(req, dict) and secrets.compare_digest(
                    str(req.get("auth", "")), _worker_firma(token, "c", nonce_c, nonce_s))
            elif isinstance(req, dict):
                # Clientes anteriores al reto (proyectos aun sin propagar): token directo.
                autorizado = secrets.compare_digest(str(req.get("token", "")), token)
            if not autorizado:
                resp: dict = {"ok": False, "error": "unauthorized"}
            else:
                op = req.get("op")
                if op == "ping":
                    resp = {"ok": True, "pid": os.getpid(), "models_dir": state["models_dir"], "idle_s": idle_s,
                            "protocolo": WORKER_PROTOCOLO}
                elif op == "shutdown":
                    resp = {"ok": True}
                    parar.set()
                    _borrar_estado()  # antes de contestar: quien pidio parar ya no lo encuentra
                elif op in ("embed", "rerank"):
                    resp = _encolar(op, req)
                else:
                    resp = {"ok": False, "error": f"op desconocida: {op}"}
            conn.sendall((json.dumps(resp, ensure_ascii=False) + "\n").encode("utf-8"))
        except Exception as exc:
            try:
                conn.sendall((json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"[:300]}) + "\n").encode("utf-8"))
            except Exception:
                pass
        finally:
            try:
                conn.close()
            except Exception:
                pass
            with candado:
                marcas["activas"] -= 1
            huecos.release()

    motor_hilo = threading.Thread(target=_inferencia, name="certeza-inferencia", daemon=True)
    motor_hilo.start()
    try:
        while not parar.is_set():
            with candado:
                # El TTL cuenta desde la ultima inferencia terminada y nunca corta una conexion en curso.
                if marcas["activas"] == 0 and clock() - marcas["ultima"] >= max(0.5, idle_s):
                    break
            if not huecos.acquire(timeout=poll):
                continue
            try:
                conn, _ = srv.accept()
            except socket.timeout:
                huecos.release()
                continue
            with candado:
                marcas["activas"] += 1
            threading.Thread(target=_atender, args=(conn,), name="certeza-conexion", daemon=True).start()
    finally:
        parar.set()
        cola.put((2, -1, None))  # tras lo pendiente, que el hilo de inferencia contesta con "shutdown"
        try:
            srv.close()
        except Exception:
            pass
        _borrar_estado()


def _model_fingerprint(folder: Path, onnx_path: Path) -> str:
    manifest = folder / "certeza-modelo.json"
    if manifest.exists():
        try:
            data = json.loads(read_text(manifest))
            rev = str(data.get("revision", ""))[:8]
            sha = str((data.get("sha256") or {}).get(onnx_path.relative_to(folder).as_posix(), ""))[:8]
            if rev or sha:
                return f"{rev}{sha}"
        except (OSError, json.JSONDecodeError, ValueError):
            pass
    st = onnx_path.stat()
    return f"{st.st_size:x}{st.st_mtime_ns % 0xFFFFFF:x}"


def onnx_hilos() -> int:
    """Hilos de ONNX: como mucho la mitad de los nucleos y nunca mas de 4, para no congelar el equipo."""
    return min(4, max(1, (os.cpu_count() or 4) // 2))


# Sesiones ONNX compartidas por todo el proceso, por ruta del modelo: aunque mem.py se cargue varias veces como
# modulo (evaluar.py, federacion, varios proyectos), cada modelo se carga una sola vez en memoria.
_ONNX_PROCESO: dict = sys.modules.setdefault("certeza_onnx_compartido", type(sys)("certeza_onnx_compartido")).__dict__ \
    .setdefault("sesiones", {})


def _load_onnx(folder: Path, onnx_rel: str, par: bool = False):
    """`par` (reranker): sesion de 1 hilo; rerank_pairs puntua hasta onnx_hilos() pares a la vez (mismo tope)."""
    mod_p = folder / onnx_rel
    tok_p = folder / "tokenizer.json"
    if not (mod_p.exists() and tok_p.exists()):
        return None
    key = str(mod_p.resolve())
    if key in _ONNX_PROCESO:
        return dict(_ONNX_PROCESO[key])  # copia: quien la recibe le anade sus umbrales
    import numpy as np  # type: ignore
    import onnxruntime as ort  # type: ignore
    from tokenizers import Tokenizer  # type: ignore

    tok = Tokenizer.from_file(str(tok_p))
    tok.enable_truncation(max_length=160)
    pad_id = tok.token_to_id("<pad>")
    tok.enable_padding(pad_id=1 if pad_id is None else pad_id, pad_token="<pad>")
    so = ort.SessionOptions()
    so.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    so.intra_op_num_threads = 1 if par else onnx_hilos()
    so.inter_op_num_threads = 1
    so.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    # Sin arena: con textos de longitud variable la arena crece hasta el maximo visto y no devuelve memoria.
    so.enable_cpu_mem_arena = False
    if ORT_MEMORIA_ON:
        so.enable_mem_pattern = False  # idea 17
        so.add_session_config_entry("session.disable_prepacking", "1")
    so.log_severity_level = 3
    sess = ort.InferenceSession(str(mod_p), sess_options=so, providers=["CPUExecutionProvider"])
    inputs = {i.name for i in sess.get_inputs()}
    _ONNX_PROCESO[key] = {"np": np, "tok": tok, "sess": sess, "has_tti": "token_type_ids" in inputs, "path": mod_p,
                          "par": onnx_hilos() if par else 1}
    return dict(_ONNX_PROCESO[key])


def _pick(cfg: dict, env: str, key: str, table: tuple, allow_idx: int | None) -> tuple | None:
    wanted = os.environ.get(env) or str(cfg.get(key) or "")
    if wanted.lower() in ("ninguno", "none", "off"):
        return None
    for spec in table:
        if wanted and spec[0] != wanted:
            continue
        if not wanted and allow_idx is not None and not spec[allow_idx]:
            continue
        if (MODELS_DIR / spec[0] / spec[1]).exists() and (MODELS_DIR / spec[0] / "tokenizer.json").exists():
            return spec
    return None


def _carga_huella(spec: tuple) -> str | None:
    """Huella de lo que decide si un modelo carga: sus archivos y las versiones de Python y librerias."""
    try:
        import importlib.metadata as md

        partes = [sys.version.split()[0], md.version("onnxruntime"), md.version("tokenizers")]
        carpeta = MODELS_DIR / spec[0]
        for f in (carpeta / spec[1], carpeta / "tokenizer.json"):
            f.stat()  # sin el modelo o el tokenizador no hay huella
        # Todos los archivos de la carpeta (pesos externos .onnx_data, configuraciones...), no solo esos dos.
        for f in sorted(x for x in carpeta.rglob("*") if x.is_file()):
            st = f.stat()
            partes.append(f"{f.relative_to(carpeta).as_posix()}={st.st_size}:{st.st_mtime_ns}")
    except Exception:
        return None
    return "|".join(partes)


def _cargas_path() -> Path:
    return MODELS_DIR / "cargas-verificadas.json"


def _carga_verificada(spec: tuple) -> bool:
    """`estado` no carga de nuevo (~1 s por modelo) lo que ya cargo bien con esta misma huella."""
    huella = _carga_huella(spec)
    try:
        return bool(huella) and json.loads(read_text(_cargas_path())).get(spec[0]) == huella
    except (OSError, ValueError, AttributeError):
        return False


def _anotar_carga(spec: tuple, ok: bool) -> None:
    try:
        datos = json.loads(read_text(_cargas_path())) if _cargas_path().exists() else {}
        if not isinstance(datos, dict):
            datos = {}
    except (OSError, ValueError):
        datos = {}
    huella = _carga_huella(spec) if ok else None
    if datos.get(spec[0]) == huella:
        return
    if huella:
        datos[spec[0]] = huella
    else:
        datos.pop(spec[0], None)
    try:
        write_atomic(_cargas_path(), json.dumps(datos, indent=1) + "\n")
    except OSError:
        pass


def get_semantic_ctx(cfg: dict | None = None) -> dict | None:
    cfg = cfg or {}
    if os.environ.get("MEM_NO_SEMANTIC") == "1":
        return None
    spec = _pick(cfg, "MEM_EMBEDDER", "embedder", SEM_MODELS, None)
    if spec is None:
        return None
    key = ("sem", spec[0])
    if key in _SEM_CACHE:
        return _SEM_CACHE[key]
    (folder, rel, tag, pooling, qp, pp, cand, confirm, strong, solo, margin, solo_z, lic) = spec
    if _worker_enabled() and (MODELS_DIR / folder / rel).is_file() and (MODELS_DIR / folder / "tokenizer.json").is_file():
        st = _ensure_worker()
        if st is not None:
            try:
                import numpy as np  # type: ignore

                base = {
                    "remote": True, "worker": st, "np": np, "name": folder, "rel": rel, "license": lic,
                    "pooling": pooling, "q_prefix": qp, "p_prefix": pp, "cand_sim": cand, "confirm_sim": confirm,
                    "strong_sim": strong, "solo_sim": solo, "solo_margin": margin, "solo_z": solo_z,
                    "key": f"{tag}u@{_model_fingerprint(MODELS_DIR / folder, MODELS_DIR / folder / rel)}",
                }
                _SEM_CACHE[key] = base
                return base
            except Exception:
                pass
    if _no_local_onnx():
        return None  # sin cachear: la siguiente consulta vuelve a probar el trabajador
    try:
        base = _load_onnx(MODELS_DIR / spec[0], spec[1])
        _LOAD_ERRORS.pop(spec[0], None)
    except Exception as exc:
        base = None
        _LOAD_ERRORS[spec[0]] = f"{type(exc).__name__}: {exc}"[:300]
    _anotar_carga(spec, base is not None)
    if base is not None:
        base.update({
            "name": folder, "rel": rel, "license": lic, "pooling": pooling, "q_prefix": qp, "p_prefix": pp,
            "cand_sim": cand, "confirm_sim": confirm, "strong_sim": strong, "solo_sim": solo,
            "solo_margin": margin, "solo_z": solo_z,
            "key": f"{tag}u@{_model_fingerprint(MODELS_DIR / folder, MODELS_DIR / folder / rel)}",
        })
    _SEM_CACHE[key] = base
    return base


def _umbrales_entorno(spec: tuple) -> tuple:
    """MEM_RER_HIGH, MEM_RER_MID y MEM_RER_GAP sustituyen los umbrales del reranker: solo para calibrarlos."""
    vals = list(spec)
    for i, k in ((2, "MEM_RER_HIGH"), (3, "MEM_RER_MID"), (4, "MEM_RER_GAP")):
        v = os.environ.get(k, "").strip()
        if v:
            vals[i] = float(v)
    return tuple(vals)


def get_reranker_ctx(cfg: dict | None = None) -> dict | None:
    cfg = cfg or {}
    if os.environ.get("MEM_NO_SEMANTIC") == "1" or os.environ.get("MEM_NO_RERANK") == "1":
        return None
    spec = _pick(cfg, "MEM_RERANKER", "reranker", RERANK_MODELS, 6)
    if spec is None:
        return None
    spec = _umbrales_entorno(spec)
    key = ("rer", spec[0])
    if key in _SEM_CACHE:
        return _SEM_CACHE[key]
    if _worker_enabled() and (MODELS_DIR / spec[0] / spec[1]).is_file() and (MODELS_DIR / spec[0] / "tokenizer.json").is_file():
        st = _ensure_worker()
        if st is not None:
            base = {
                "remote": True, "worker": st, "name": spec[0], "rel": spec[1],
                "high": spec[2], "mid": spec[3], "gap": spec[4], "license": spec[5],
            }
            _SEM_CACHE[key] = base
            return base
    if _no_local_onnx():
        return None
    try:
        base = _load_onnx(MODELS_DIR / spec[0], spec[1], par=RERANK_PARALELO)
        _LOAD_ERRORS.pop(spec[0], None)
    except Exception as exc:
        base = None
        _LOAD_ERRORS[spec[0]] = f"{type(exc).__name__}: {exc}"[:300]
    _anotar_carga(spec, base is not None)
    if base is not None:
        base.update({
            "name": spec[0], "rel": spec[1], "high": spec[2], "mid": spec[3], "gap": spec[4], "license": spec[5],
        })
    _SEM_CACHE[key] = base
    return base


def _perfilado(fn, clave: str):
    """Solo con TRAZA: suma los ms y los elementos de cada llamada al modelo en _PERFIL."""
    def envuelta(ctx, items, *a, **k):
        if not TRAZA:
            return fn(ctx, items, *a, **k)
        t0 = time.perf_counter()
        try:
            return fn(ctx, items, *a, **k)
        finally:
            _PERFIL[f"{clave}_ms"] = round(_PERFIL.get(f"{clave}_ms", 0.0) + (time.perf_counter() - t0) * 1000.0, 1)
            _PERFIL[f"{clave}_n"] = _PERFIL.get(f"{clave}_n", 0) + len(items)
    return envuelta


def embed_texts(ctx: dict, texts: list[str], batch_size: int = 1):
    """Un texto por llamada: los modelos INT8 cuantizan sobre todo el lote y el vector de un texto
    cambiaria segun con cuales vaya. Uno a uno es determinista."""
    np = ctx["np"]
    if not texts:
        return np.zeros((0, 1), dtype=np.float32)
    if ctx.get("remote"):
        resp = _remote_call(ctx, {"op": "embed", "model": ctx["name"], "rel": ctx["rel"],
                                  "pooling": ctx["pooling"], "texts": texts, "batch_size": batch_size})
        if resp:
            return np.array(resp["vectors"], dtype=np.float32)
        # Fallback transparente en proceso si el worker fallo y no vuelve (fuera del perfil MCP)
        local = _load_onnx(MODELS_DIR / ctx["name"], ctx["rel"])
        if local is None:
            raise SemanticUnavailable("modelo no disponible")
        ctx.update(local)
        ctx["remote"] = False
    out = []
    for i in range(0, len(texts), batch_size):
        encs = ctx["tok"].encode_batch(texts[i:i + batch_size])
        ids = np.array([e.ids for e in encs], dtype=np.int64)
        mask = np.array([e.attention_mask for e in encs], dtype=np.int64)
        feed = {"input_ids": ids, "attention_mask": mask}
        if ctx["has_tti"]:
            feed["token_type_ids"] = np.zeros_like(ids)
        outs = ctx["sess"].run(None, feed)
        if ctx["pooling"] == "sent":
            pooled = outs[1] if (len(outs) > 1 and outs[1].ndim == 2) else outs[0][:, 0, :]
        else:
            m = mask[..., None].astype(np.float32)
            pooled = (outs[0] * m).sum(axis=1) / np.clip(m.sum(axis=1), 1e-9, None)
        norms = np.linalg.norm(pooled, axis=1, keepdims=True)
        out.append((pooled / np.clip(norms, 1e-9, None)).astype(np.float32))
    return np.vstack(out) if out else np.zeros((0, 1), dtype=np.float32)


def rerank_pairs(ctx: dict, pairs: list[tuple[str, str]]) -> list[float]:
    """Puntua cada par por separado (determinista; ver embed_texts). Idea 14: la nota de un par ya puntuado con el
    mismo modelo sale de la cache (misma nota, sin pasar por ONNX). La cache vive en el contexto del modelo: otro
    modelo, o el mismo recargado, empieza vacio."""
    if not pairs:
        return []
    if not CACHE_ON:
        return _rerank_pairs(ctx, pairs)
    cache = ctx.setdefault("_cache_pares", collections.OrderedDict())
    claves = [(q, t) for q, t in pairs]
    faltan = [i for i, k in enumerate(claves) if k not in cache]
    for i, nota in zip(faltan, _rerank_pairs(ctx, [pairs[i] for i in faltan]) if faltan else []):
        cache[claves[i]] = nota
    out = []
    for k in claves:
        cache.move_to_end(k)
        out.append(cache[k])
    while len(cache) > CACHE_PARES_MAX:
        cache.popitem(last=False)
    return out


def _rerank_pairs(ctx: dict, pairs: list[tuple[str, str]]) -> list[float]:
    if not pairs:
        return []
    if ctx.get("remote"):
        resp = _remote_call(ctx, {"op": "rerank", "model": ctx["name"], "rel": ctx["rel"],
                                  "pairs": [list(p) for p in pairs]})
        if resp:
            return [float(x) for x in resp["scores"]]
        local = _load_onnx(MODELS_DIR / ctx["name"], ctx["rel"], par=RERANK_PARALELO)
        if local is None:
            raise SemanticUnavailable("modelo no disponible")
        ctx.update(local)
        ctx["remote"] = False
    np = ctx["np"]
    feeds = []
    for pair in pairs:
        e = ctx["tok"].encode(*pair)
        feed = {"input_ids": np.array([e.ids], dtype=np.int64),
                "attention_mask": np.array([e.attention_mask], dtype=np.int64)}
        if ctx["has_tti"]:
            feed["token_type_ids"] = np.array([e.type_ids], dtype=np.int64)
        feeds.append(feed)

    def nota(feed: dict) -> float:
        return float(ctx["sess"].run(None, feed)[0].reshape(-1)[0])

    par = min(ctx.get("par", 1), len(feeds))
    if par > 1:
        # Cada par se puntua solo (mismo calculo que en serie: determinista); ONNX suelta el GIL al ejecutar.
        return list(_pool_rerank(par).map(nota, feeds))
    return [nota(f) for f in feeds]


_POOL_RERANK: dict = {}


def _pool_rerank(n: int):
    if n not in _POOL_RERANK:
        from concurrent.futures import ThreadPoolExecutor

        _POOL_RERANK[n] = ThreadPoolExecutor(max_workers=n, thread_name_prefix="certeza-rerank")
    return _POOL_RERANK[n]


embed_texts = _perfilado(embed_texts, "emb")
_rerank_pairs = _perfilado(_rerank_pairs, "rer")


def semantic_selftest(cfg: dict | None = None) -> dict:
    """Inferencia minima para comprobar que los modelos instalados funcionan."""
    out = {"embedder": None, "reranker": None, "errores": []}
    _SEM_CACHE.clear()
    _LOAD_ERRORS.clear()
    prev_nw = os.environ.get("MEM_NO_WORKER")
    os.environ["MEM_NO_WORKER"] = "1"
    try:
        sem = get_semantic_ctx(cfg)
        if sem is not None:
            try:
                v = embed_texts(sem, [sem["q_prefix"] + "prueba de memoria"])
                out["embedder"] = {"modelo": sem["name"], "dim": int(v.shape[1]), "licencia": sem["license"]}
            except Exception as exc:
                out["errores"].append(f"embedder: {exc}")
        rer = get_reranker_ctx(cfg)
        if rer is not None:
            try:
                s = rerank_pairs(rer, [("prueba", "esto es una prueba")])
                out["reranker"] = {"modelo": rer["name"], "logit": round(s[0], 3), "licencia": rer["license"]}
            except Exception as exc:
                out["errores"].append(f"reranker: {exc}")
        out["errores"] += [f"{modelo} no carga: {err}" for modelo, err in _LOAD_ERRORS.items()]
        return out
    finally:
        if prev_nw is None:
            os.environ.pop("MEM_NO_WORKER", None)
        else:
            os.environ["MEM_NO_WORKER"] = prev_nw


def _vec_key(sem: dict) -> str:
    """Huella de los vectores: modelo y parametros del troceo. Si cambia cualquiera, se recalculan."""
    return f"{sem['key']}/{SEM_CHUNK_VERSION}-{SEM_CHUNK_CHARS}-{SEM_CHUNK_OVERLAP}-{SEM_PREFIX_CHARS}"


_SQL_PENDIENTES = ("FROM docs d LEFT JOIN docs_vec v ON v.id = d.id AND v.ord = 0 "
                   "WHERE d.sem_ok = 1 AND (v.text_hash IS NULL OR v.text_hash != ? || ':' || d.sem_hash)")


def _vectores_pendientes(conn: sqlite3.Connection, key: str) -> int:
    return conn.execute(f"SELECT COUNT(*) {_SQL_PENDIENTES}", (key,)).fetchone()[0]


def _ensure_vectors(conn: sqlite3.Connection, sem: dict) -> int:
    key = _vec_key(sem)
    stale = conn.execute(
        f"SELECT d.id, d.title, d.description, d.section, d.body, d.sem_hash {_SQL_PENDIENTES}", (key,)
    ).fetchall()
    if not stale:
        return 0
    np = sem["np"]
    conn.execute("DELETE FROM docs_vec WHERE substr(text_hash, 1, ?) != ?", (len(key) + 1, key + ":"))
    # Por lotes de ~64 trozos, cada uno en su transaccion: si el primer indexado de un proyecto grande se
    # corta (tiempo maximo del agente), lo ya calculado queda guardado y la siguiente consulta sigue.
    batch: list[tuple] = []

    def flush() -> None:
        if not batch:
            return
        vecs = embed_texts(sem, [sem["p_prefix"] + t for _, _, _, t in batch])
        ids = sorted({b[0] for b in batch})
        conn.execute("BEGIN IMMEDIATE")
        try:
            conn.executemany("DELETE FROM docs_vec WHERE id = ?", [(i,) for i in ids])
            conn.executemany("INSERT INTO docs_vec (id, ord, text_hash, vec) VALUES (?,?,?,?)",
                             [(b[0], b[1], b[2], np.asarray(v, dtype=np.float16).tobytes()) for b, v in zip(batch, vecs)])
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise
        batch.clear()

    for r in stale:
        texts = chunk_texts(r[1], r[2], r[3], r[4]) or [r[1] or r[0]]
        if len(batch) + len(texts) > 64:
            flush()
        batch.extend((r[0], k, f"{key}:{r[5]}", t) for k, t in enumerate(texts))
    flush()
    return len(stale)


VEC_CACHE_PROYECTOS = 4  # matrices de vectores en memoria a la vez (un servidor MCP o la federacion alternan proyectos)
# Tope de bytes de toda la cache (matrices float32 y texto de los candidatos). MEM_VEC_CACHE_MB lo cambia: un servidor
# con muchos espacios sube VEC_CACHE_PROYECTOS y limita la RAM por aqui. La entrada en uso nunca se expulsa.
VEC_CACHE_BYTES = 1024 * 1024 * 1024
_VEC_LOCK = threading.Lock()


def _vec_cache_bytes() -> int:
    mb = os.environ.get("MEM_VEC_CACHE_MB", "").strip()
    try:
        return int(float(mb) * 1024 * 1024) if mb else VEC_CACHE_BYTES
    except ValueError:
        return VEC_CACHE_BYTES


def _cands_bytes(cands: list, mat) -> int:
    n = 0 if mat is None else int(mat.nbytes)
    vistos: set = set()
    for c in cands:
        if id(c) not in vistos:  # los trozos de una seccion comparten el mismo dict
            vistos.add(id(c))
            n += 200 + sum(len(v) for v in c.values() if isinstance(v, str))
    return n


def _recortar_vec_cache() -> None:
    """Expulsa las entradas mas antiguas hasta caber en VEC_CACHE_PROYECTOS y en el tope de bytes."""
    tope = _vec_cache_bytes()

    def total() -> int:
        return sum(v[2] for e in _VEC_CACHE.values() for k, v in e.items() if isinstance(k, bool))

    while len(_VEC_CACHE) > 1 and (len(_VEC_CACHE) > VEC_CACHE_PROYECTOS or total() > tope):
        _VEC_CACHE.pop(next(iter(_VEC_CACHE)))


def _vector_matrix(ctx: "Ctx", sem: dict, include_overturned: bool):
    # Una entrada por base (las ultimas usadas). La clave lleva la db_key y el id aleatorio propio de la base: dos bases
    # con la misma db_key y la misma generacion nunca comparten candidatos. Con la misma generacion y el mismo modelo,
    # los vectores ya se comprobaron: no se recorre la tabla otra vez en cada consulta.
    # Con ctx.indexar_vectores = False (servidor) la consulta no calcula vectores pendientes: usa los que hay y se
    # vuelve a mirar mientras queden pendientes, porque los calcula el paso de escritura sin cambiar la generacion.
    key = _vec_key(sem)
    dbid, gen = _db_ident(ctx.conn)
    ck = (str(ctx.db_path), dbid)
    with _VEC_LOCK:
        ent = _VEC_CACHE.pop(ck, None)
    if ent is None or ent["gen"] != gen or ent["key"] != key or ent.get("pendientes"):
        if getattr(ctx, "indexar_vectores", True):
            _ensure_vectors(ctx.conn, sem)
            pend = 0
        else:
            pend = _vectores_pendientes(ctx.conn, key)
        if ent is None or ent["gen"] != gen or ent["key"] != key or ent.get("pendientes") != pend:
            ent = {"gen": gen, "key": key, "pendientes": pend}
    if include_overturned not in ent:
        cands, mat = _vector_rows(ctx, sem, key, include_overturned)
        ent[include_overturned] = (cands, mat, _cands_bytes(cands, mat))
    with _VEC_LOCK:
        _VEC_CACHE[ck] = ent
        _recortar_vec_cache()
    return ent[include_overturned][:2]


def _vector_rows(ctx: "Ctx", sem: dict, key: str, include_overturned: bool):
    status = "" if include_overturned else "AND d.status != 'overturned'"
    rows = ctx.conn.execute(
        f"SELECT v.id, v.vec FROM docs d JOIN docs_vec v ON v.id = d.id "
        f"WHERE d.sem_ok = 1 AND v.text_hash = ? || ':' || d.sem_hash {status} ORDER BY d.id, v.ord",
        (key,),
    ).fetchall()
    np = sem["np"]
    if rows:
        # Una fila por trozo; los trozos de una misma seccion comparten el mismo dict (ord = orden de aparicion).
        # Los campos de cada seccion se leen una sola vez, no una por trozo.
        by_id = {r[0]: _row_to_cand(r) for r in ctx.conn.execute(
            f"SELECT {DOC_SELECT} FROM docs d WHERE d.sem_ok = 1 {status}")}
        rows = [r for r in rows if r[0] in by_id]
        mat = np.vstack([np.frombuffer(r[1], dtype=np.float16) for r in rows]).astype(np.float32)
        cands = [by_id[r[0]] for r in rows]
    else:
        mat, cands = None, []
    return cands, mat


# =====================================================================
# BUSQUEDA
# =====================================================================
class Ctx:
    """Contexto de una consulta: configuracion, sinonimos y conexion se cargan una vez."""

    def __init__(self, root: Path, index: bool = True, conn: sqlite3.Connection | None = None,
                 cfg: dict | None = None, db_key: str = "", indexar_vectores: bool = True):
        """Con `conn` (perfil MCP) no lee config ni indexa ni llama a Git: usa la conexion y la config dadas,
        y `db_key` distingue su cache de vectores de la de otros proyectos. Con `indexar_vectores=False` (servidor)
        la consulta no calcula vectores pendientes: los calcula el paso de escritura."""
        self.root = root.resolve()
        self.indexar_vectores = indexar_vectores
        self.git_cache: dict = {}
        self._own_conn = conn is None
        if conn is not None:
            self.cfg = dict(cfg or {})
            self.code_repo = None
            self.db_path = db_key or f"mcp:{self.root}"
            self.index_info = {}
            self.conn = conn
            ensure_schema(self.conn)
        else:
            self.cfg = load_config(self.root)
            self.code_repo = get_code_repo(self.root, self.cfg)
            self.db_path = index_path(self.root)
            self.index_info = build_index(self.root) if index else {}
            self.conn = None
            try:
                self.conn = connect(self.db_path)
                ensure_schema(self.conn)
            except sqlite3.DatabaseError:
                if self.conn is not None:
                    self.conn.close()
                    self.conn = None
                with lock_for(self.root, "index", timeout=30):
                    _reset_corrupt_index(self.db_path)
                self.index_info = build_index(self.root, force=True)
                self.conn = connect(self.db_path)
                ensure_schema(self.conn)
        self.syn = get_synonym_map(self.cfg)
        self.cuarentena = ids_en_cuarentena(self)  # F43; search_ctx lo relee en cada consulta

    def close(self) -> None:
        if self._own_conn:
            self.conn.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def get_synonym_map(cfg: dict) -> dict[str, set[str]]:
    syn: dict[str, set[str]] = {}

    def add_group(k: str, vals: list[str]) -> None:
        group = {fold(k)} | {fold(v) for v in vals}
        group = {g.strip() for g in group if WORD_RE.search(g)}
        for w in group:
            syn.setdefault(w, set()).update(group - {w})

    for k, vals in DEFAULT_SYNONYMS.items():
        add_group(k, vals)
    user = cfg.get("synonyms") or {}
    if isinstance(user, dict):
        for k, vals in user.items():
            if isinstance(vals, list):
                add_group(str(k), [str(v) for v in vals])
    return syn


_DECENAS = ("treinta", "cuarenta", "cincuenta", "sesenta", "setenta", "ochenta", "noventa")
_UNIDADES_ES = ("uno", "una", "dos", "tres", "cuatro", "cinco", "seis", "siete", "ocho", "nueve")
_COMPUESTO_RE = re.compile(rf"\b({'|'.join(_DECENAS)})\s+y\s+({'|'.join(_UNIDADES_ES)})\b")


def numeros_compuestos(texto_fold: str) -> str:
    """"treinta y cinco" -> "35" (texto ya plegado). Las decenas y unidades sueltas las cubre word_variants."""
    return _COMPUESTO_RE.sub(lambda m: str(int(NUM_PALABRAS[m.group(1)]) + int(NUM_PALABRAS.get(m.group(2), "1"))),
                             texto_fold)


def tokenize_query(query: str) -> list[str]:
    q = (query or "")[:MAX_QUERY_CHARS].lower()
    if _COMPUESTO_RE.search(fold(q)):
        q = numeros_compuestos(fold(q))
    seen: set[str] = set()
    raw = []
    # Versiones y numeros con puntos ("v2.6", "2.4.0", "1.200") son una sola pieza, sin la "v".
    puntos = [m.group(0).lstrip("v") for m in re.finditer(r"(?<![\w.])v?\d{1,3}(?:\.\d{1,3})+(?![\w.]*\w)", q)]
    q = re.sub(r"(?<![\w.])v?\d{1,3}(?:\.\d{1,3})+(?![\w.]*\w)", " ", q)
    for t in puntos + QUERY_TOKEN_RE.findall(q):
        if t not in seen:
            seen.add(t)
            raw.append(t)
    toks = [t for t in raw if fold(t) not in QUERY_STOPWORDS]
    return (toks or raw)[:MAX_QUERY_TOKENS]


def fts_phrase(term: str, prefix: bool = False) -> str:
    """Frase FTS5 segura: comillas dobladas; operadores quedan como texto literal."""
    t = (term or "").strip()
    if not WORD_RE.search(t):
        return ""
    return '"' + t.replace('"', '""') + '"' + ("*" if prefix else "")


def fechas_mes(tok: str, anos: list[str]) -> list[str]:
    """Un mes de la consulta escrito como en las fechas numericas de esos anos: "abril" -> "2026 04" (2026-04-15) y
    "04 2026" (15/04/2026). El indice parte las fechas por sus guiones y barras."""
    n = MES_NUM.get(fold(tok))
    if not n:
        return []
    return [f for a in anos for f in (f"{a} {n:02d}", f"{n:02d} {a}")]


def anos_busqueda(ctx: "Ctx", tokens: list[str]) -> list[str]:
    """Anos con los que se expande un mes: los de la consulta o, si no trae ninguno, los que salen en la memoria
    (como mucho los 12 mas frecuentes). Vacio si la consulta no nombra ningun mes."""
    if not any(fold(t) in MES_NUM for t in tokens):
        return []
    propios = [fold(t) for t in tokens if re.fullmatch(r"(?:19|20)\d\d", fold(t))]
    if propios:
        return propios
    if getattr(ctx, "_anos", None) is None:
        ctx._anos = []
        if _vocab(ctx):
            ctx._anos = [r[0] for r in ctx.conn.execute(
                "SELECT term FROM temp.docs_vocab WHERE term GLOB '[12][09][0-9][0-9]' AND term BETWEEN '1990' AND "
                "'2099' ORDER BY doc DESC LIMIT 12")]
    return ctx._anos


def build_fts_query(tokens: list[str], op: str = "AND", prefix: bool = False, anos: list[str] | None = None) -> str:
    if prefix:
        parts = [fts_phrase(t, len(t) >= 4) for t in tokens]
    else:
        parts = []
        for t in tokens:
            alts = [p for p in (fts_phrase(v) for v in word_variants(t) + fechas_mes(t, anos or [])) if p]
            parts.append("(" + " OR ".join(alts) + ")" if len(alts) > 1 else (alts[0] if alts else ""))
    return f" {op} ".join(p for p in parts if p)


def build_synonym_fts_query(tokens: list[str], syn_map: dict[str, set[str]]) -> str:
    groups = []
    expanded = False
    for t in tokens:
        alts = sorted(syn_map.get(fold(t), set()))[:6]
        terms = [p for p in [fts_phrase(t)] + [fts_phrase(a) for a in alts] if p]
        if alts:
            expanded = True
        if terms:
            groups.append("(" + " OR ".join(terms) + ")" if len(terms) > 1 else terms[0])
    return " OR ".join(groups) if expanded else ""


def _row_to_cand(row) -> dict:
    c = dict(zip(DOC_COLS, row[:12]))
    if len(row) > 12:
        c["bm25"] = float(row[12])
    return c


def _is_strong_code(tok: str) -> bool:
    # Numero con puntos: cuenta como antes de juntarlo en una pieza, por grupos ("1.240" si, "2.14" no).
    if "." in tok:
        return any(_is_strong_code(p) for p in tok.split("."))
    if len(tok) < 3 or not any(ch.isdigit() for ch in tok):
        return False
    return not (tok.isdigit() and 2020 <= int(tok) <= 2035)


_ID_MEMORIA_RE = re.compile(r"\b(?:dec|not|lec|est|pen|doc|reg)-[0-9a-f]{6,16}\b", re.I)
_VERSION_RE = re.compile(r"\bv\d+(?:\.\d+)+\b|\b\d+\.\d+\.\d+\b", re.I)


def _tiene_codigo(query: str, tokens: list[str]) -> bool:
    """La consulta trae un identificador exacto: id de memoria, version o codigo con cifras (no un ano)."""
    q = query or ""
    return bool(_ID_MEMORIA_RE.search(q) or _VERSION_RE.search(q)) or any(_is_strong_code(fold(t)) for t in tokens)


# Numero pegado a su unidad ("150km", "8GB"): es una medida, no un codigo.
_UNIDADES = frozenset({"km", "kg", "g", "gr", "mg", "t", "m", "cm", "mm", "m2", "m3", "l", "ml", "h", "min", "s", "ms",
                       "seg", "kb", "mb", "gb", "tb", "eur", "usd", "px", "pt", "x", "k", "hz", "mhz", "ghz", "w",
                       "kw", "kwh", "v", "mah", "fps", "dpi", "rpm", "kmh", "a", "am", "pm", "hrs"})
_ID_TOKEN_RE = re.compile(r"[^\s,;:()\[\]{}¿?¡!\"'«»]+")
_VERSION_CONTEXTO = re.compile(r"(?:\bversion|\brama|\brelease|\bv)\s*$")


def identificadores(query: str) -> list[dict]:
    """Codigos y versiones exactos de la consulta ("RC-77199", "7788KZT", "v2.6", "2.4.0") y referencias de numero
    y siglas ("5190 LHP"). Cada uno lleva un patron sobre texto plegado que admite otra separacion ("7788 KZT",
    "BRZ1477" = "BRZ-1477", "v2.6" = "2.6.0") y sus frases FTS. Los estrictos (codigos y versiones) que no salen en
    ningun documento activo indican que la consulta pregunta por algo que la memoria no tiene."""
    q = (query or "")[:MAX_QUERY_CHARS]
    out: list[dict] = []
    vistos: set[str] = set()

    def anade(texto: str, rx: str, frases: list[str], estricto: bool) -> None:
        if rx not in vistos:
            vistos.add(rx)
            out.append({"texto": texto, "rx": re.compile(rx), "fts": [f for f in frases if f], "estricto": estricto})

    for m in _ID_TOKEN_RE.finditer(q):
        raw = m.group(0).strip(".-_/")
        low = fold(raw)
        mv = re.fullmatch(r"v?(\d{1,3}(?:\.\d{1,3}){1,3})", low)
        if mv:
            partes = mv.group(1).split(".")
            # "1.200" es un millar; "2.7" solo es version con "v" delante o detras de "version"/"rama".
            if not (low.startswith("v") or len(partes) >= 3
                    or (len(partes[-1]) <= 2 and _VERSION_CONTEXTO.search(fold(q[:m.start()]).rstrip()))):
                continue
            while len(partes) > 2 and partes[-1] == "0":
                partes.pop()
            base = r"\.".join(partes)
            anade(raw, rf"(?<![\w.])v?{base}(?:\.0)*(?!\w|\.\d)",
                  [fts_phrase(" ".join(partes)), fts_phrase("v" + " ".join(partes))], True)
            continue
        if not (any(ch.isdigit() for ch in low) and any(ch.isalpha() for ch in low)):
            continue
        compacto = re.sub(r"[\W_]+", "", low)
        mu = re.fullmatch(r"\d+(?:[.,]\d+)?([^\W\d_]+)", low)
        if len(compacto) < 4 or (mu and mu.group(1) in _UNIDADES) or re.fullmatch(r"\d{1,2}h\d{2}", low):
            continue
        piezas = re.findall(r"\d+|[^\W\d_]+", low)
        rx = r"(?<![^\W_])" + r"[\W_]*".join(re.escape(p) for p in piezas) + r"(?![^\W_])"
        anade(raw, rx, [fts_phrase(" ".join(re.findall(r"[^\W_]+", low))), fts_phrase(compacto),
                        fts_phrase(" ".join(piezas)) if len(piezas) <= 3 else ""], True)
    # Numero de 3+ cifras junto a unas siglas ("5190 LHP", "ISO 9001"): referencia blanda (no se exige que exista).
    for m in re.finditer(r"(?<![\w-])(?:(\d{3,})\s+([A-Z]{2,4})|([A-Z]{2,4})\s+(\d{3,}))(?![\w-])", q):
        num, sig = (m.group(1), m.group(2)) if m.group(1) else (m.group(4), m.group(3))
        if fold(sig) in _UNIDADES or (len(num) == 4 and 2000 <= int(num) <= 2099):
            continue
        a, b = (num, fold(sig)) if m.group(1) else (fold(sig), num)
        anade(m.group(0), rf"(?<![^\W_]){a}[\W_]*{b}(?![^\W_])", [fts_phrase(f"{a} {b}"), fts_phrase(f"{a}{b}")], False)
    return out


def _docs_con_id(ctx: "Ctx", ident: dict, include_overturned: bool, n: int = 200) -> list[dict]:
    """Secciones que contienen el identificador de verdad (la frase FTS se confirma con su patron). Se recorren
    todas las que casan con la frase hasta reunir `n` confirmadas: con un corte previo por BM25, una frase corriente
    ("2 6" de "v2.6") deja fuera la seccion que si lo contiene y el codigo pareceria no existir."""
    out: list[dict] = []
    try:
        cur = _fts_cursor(ctx, " OR ".join(ident["fts"]), -1, include_overturned)
        while len(out) < n:
            filas = cur.fetchmany(256)
            if not filas:
                break
            for r in map(_row_to_cand, filas):
                if ident["rx"].search(fold(f"{r['title']} {r['description']} {r['section']} {r['body']}")):
                    out.append(r)
    except sqlite3.OperationalError:
        return out
    return out[:n]


def _cand_words(c: dict) -> set[str]:
    if "_words" not in c:
        c["_words"] = word_set(f"{c['title']} {c['description']} {c['section']} {c['body']}")
    return c["_words"]


def _token_hits(c: dict, tokens: list[str], syn: dict[str, set[str]], allow_prefix: bool) -> tuple[int, int]:
    """Devuelve (puntos, terminos cubiertos). Codigos fuertes valen doble en puntos."""
    hay = _cand_words(c)
    points = covered = 0
    for t in tokens:
        tn = fold(t)
        hit = False
        for cand in {fold(v) for v in word_variants(t)} | syn.get(tn, set()):
            parts = WORD_RE.findall(cand)
            if parts and all(p in hay for p in parts):
                hit = True
                break
        if not hit and allow_prefix and len(tn) >= 5:
            stem = tn[:-1] if len(tn) >= 6 and tn.endswith(("s", "es")) else tn
            hit = any(w.startswith(stem) for w in hay)
        if not hit and tn in MES_NUM:
            # "abril" cubre una fecha numerica de abril (2026-04-15, 15/04/2026).
            if "_fold" not in c:
                c["_fold"] = fold(f"{c['title']} {c['description']} {c['section']} {c['body']}")
            hit = _cubre_mes(c["_fold"], MES_NUM[tn])
        if hit:
            covered += 1
            points += 2 if _is_strong_code(tn) else 1
    return points, covered


LEX_MAX_TOKENS = 8  # consulta larga: la capa lexica usa solo sus palabras mas raras; los modelos, la consulta entera
LEX_CLAVE_TOKENS = 6


def _vocab(ctx: "Ctx") -> bool:
    """Tabla temporal con el vocabulario del indice FTS5 (fts5vocab): no cambia el esquema guardado."""
    if getattr(ctx, "_vocab_ok", None) is None:
        try:
            ctx.conn.execute("CREATE VIRTUAL TABLE IF NOT EXISTS temp.docs_vocab USING fts5vocab(main, docs_fts, row)")
            ctx._vocab_ok = True
        except sqlite3.OperationalError:
            ctx._vocab_ok = False
    return ctx._vocab_ok


def _distancia(a: str, b: str, tope: int) -> int:
    """Distancia de edicion con trasposicion de letras vecinas (OSA). Devuelve tope + 1 si se pasa."""
    if abs(len(a) - len(b)) > tope:
        return tope + 1
    prev2: list[int] | None = None
    prev = list(range(len(b) + 1))
    for i in range(1, len(a) + 1):
        cur = [i] + [0] * len(b)
        for j in range(1, len(b) + 1):
            v = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (a[i - 1] != b[j - 1]))
            if prev2 is not None and j > 1 and a[i - 1] == b[j - 2] and a[i - 2] == b[j - 1]:
                v = min(v, prev2[j - 2] + 1)
            cur[j] = v
        if min(cur) > tope:
            return tope + 1
        prev2, prev = prev, cur
    return prev[-1]


def _sin_aciertos(ctx: "Ctx", tok: str) -> bool:
    """La palabra no sale en la memoria ni con sus variantes, sinonimos o como prefijo de otra."""
    f = fold(tok)
    alts = [fts_phrase(v) for v in word_variants(tok)] + [fts_phrase(s) for s in sorted(ctx.syn.get(f, set()))]
    alts.append(fts_phrase(f[:-1] if len(f) >= 6 else f, True))
    try:
        return ctx.conn.execute("SELECT 1 FROM docs_fts WHERE docs_fts MATCH ? LIMIT 1",
                                (" OR ".join(a for a in alts if a),)).fetchone() is None
    except sqlite3.OperationalError:
        return False


def corregir_erratas(ctx: "Ctx", query: str) -> dict[str, str]:
    """Erratas de la consulta: palabra de 5+ letras en minuscula que no sale nunca en la memoria y tiene en el
    vocabulario del indice una palabra a distancia 1 (5-7 letras) o 2 (8+), con la misma inicial. Gana la mas
    cercana y, a igualdad, la mas frecuente. Los nombres con mayuscula no se corrigen: un nombre parecido a otro
    del corpus es otra entidad, no una errata."""
    mayus = _mayusculas(query)
    out: dict[str, str] = {}
    for mt in re.finditer(r"[^\W\d_]{5,}", (query or "")[:MAX_QUERY_CHARS]):
        w = mt.group(0)
        f = fold(w)
        if (w[0].isupper() or f in mayus or f in QUERY_STOPWORDS or f in out or f in MES_NUM or f in DIA_NUM
                or not _sin_aciertos(ctx, f)):  # un mes o un dia no es una errata aunque solo haya fechas numericas
            continue
        if not _vocab(ctx):
            break
        tope = 1 if len(f) <= 7 else 2
        rows = ctx.conn.execute("SELECT term, doc FROM temp.docs_vocab WHERE term >= ? AND term < ? "
                                "AND length(term) BETWEEN ? AND ?",
                                (f[0], chr(ord(f[0]) + 1), len(f) - tope, len(f) + tope)).fetchall()
        best = None
        for term, df in rows:
            if not term.isalpha():
                continue
            d = _distancia(f, term, tope)
            if d <= tope and (best is None or (d, -df, term) < best):
                best = (d, -df, term)
        if best:
            out[f] = best[2]
    return out


def tokens_clave(ctx: "Ctx", tokens: list[str]) -> list[str]:
    """Consulta larga con paja: para la capa lexica, solo las LEX_CLAVE_TOKENS palabras mas raras que si salen en
    la memoria (y siempre los codigos), en su orden. Las que no salen nunca no ayudan a un AND."""
    if len(tokens) <= LEX_MAX_TOKENS:
        return tokens
    n = ctx.conn.execute("SELECT COUNT(*) FROM docs").fetchone()[0] or 1
    df: dict[str, int] = {}
    for t in tokens:
        q = " OR ".join(p for p in (fts_phrase(v) for v in word_variants(t)) if p)
        try:
            df[t] = ctx.conn.execute("SELECT COUNT(*) FROM (SELECT 1 FROM docs_fts WHERE docs_fts MATCH ? LIMIT ?)",
                                     (q, n)).fetchone()[0] if q else 0
        except sqlite3.OperationalError:
            df[t] = 0
    codigos = [t for t in tokens if _is_strong_code(fold(t))]
    raras = sorted((t for t in tokens if df[t] > 0 and t not in codigos), key=lambda t: (df[t], tokens.index(t)))
    elegidas = set(codigos + raras[:max(0, LEX_CLAVE_TOKENS - len(codigos))])
    out = [t for t in tokens if t in elegidas]
    return out if len(out) >= 2 else tokens


def _min_hits(n_tokens: int, has_and: bool) -> int:
    if n_tokens <= 1:
        return 1
    if n_tokens == 2:
        return 2 if has_and else 1
    return 2


def _fts_cursor(ctx: Ctx, match: str, n: int, include_overturned: bool, kinds: tuple = ()) -> sqlite3.Cursor:
    """Cursor FTS5 por BM25; n = -1 no pone tope (SQLite: LIMIT -1)."""
    status = "" if include_overturned else "AND d.status != 'overturned'"
    w = ", ".join(str(x) for x in BM25_WEIGHTS)
    kf = f"AND d.kind IN ({', '.join('?' * len(kinds))})" if kinds else ""
    sql = (
        f"SELECT {DOC_SELECT}, bm25(docs_fts, {w}) AS score FROM docs_fts "
        f"JOIN docs d ON d.id = docs_fts.id WHERE docs_fts MATCH ? {status} {kf} ORDER BY score ASC LIMIT ?"
    )
    return ctx.conn.execute(sql, (match, *kinds, n))


def _run_fts(ctx: Ctx, match: str, n: int, include_overturned: bool, meta: dict, kinds: tuple = ()) -> list[dict]:
    if not match:
        return []
    try:
        return [_row_to_cand(r) for r in _fts_cursor(ctx, match, n, include_overturned, kinds).fetchall()]
    except sqlite3.OperationalError as exc:
        meta.setdefault("errores", []).append(f"FTS5: {exc}")
        return []


def lexical_stage(ctx: Ctx, tokens: list[str], limit: int, include_overturned: bool, meta: dict) -> list[dict]:
    n = max(limit * 4, 12)
    anos = anos_busqueda(ctx, tokens)  # un mes de la consulta casa tambien con fechas numericas (2026-04-15)
    rows = _run_fts(ctx, build_fts_query(tokens, "AND", anos=anos), n, include_overturned, meta)
    # El estado y los pendientes son pocas secciones y lo mas actual: si casan con todas las palabras
    # entran aunque muchas decisiones antiguas sobre el mismo tema las dejen fuera del corte.
    ids = {r["id"] for r in rows}
    rows += [r for r in _run_fts(ctx, build_fts_query(tokens, "AND", anos=anos), 2, include_overturned, meta,
                                 kinds=("estado", "pendiente")) if r["id"] not in ids]
    for r in rows:
        r["origen"] = "and"
    had_and = bool(rows)
    seen = {r["id"] for r in rows}

    def add(new: list[dict], origin: str, allow_prefix: bool = False, strict: bool = True) -> None:
        req = _min_hits(len(tokens), had_and)
        for r in new:
            if r["id"] in seen:
                continue
            if strict and _token_hits(r, tokens, ctx.syn, allow_prefix)[0] < req:
                continue
            r["origen"] = origin
            seen.add(r["id"])
            rows.append(r)

    if len(rows) < limit and len(tokens) > 1:
        add(_run_fts(ctx, build_fts_query(tokens, "OR", anos=anos), n, include_overturned, meta), "or")
    if not rows or (len(rows) < limit and len(tokens) >= 2):
        add(_run_fts(ctx, build_synonym_fts_query(tokens, ctx.syn), n, include_overturned, meta), "sinonimos")
    if not rows:
        long_toks = [t for t in tokens if len(t) >= 5]
        stems = [t[:-1] if len(t) >= 6 and t.endswith(("s", "es")) else t for t in long_toks]
        add(_run_fts(ctx, build_fts_query(stems, "OR", prefix=True), n, include_overturned, meta), "prefijo", True)
    if not rows:
        split: list[str] = []
        changed = False
        for t in tokens:
            parts = re.findall(r"[^\W\d_]+|\d+", t)
            if len(parts) > 1:
                changed = True
                split.extend(p for p in parts if len(p) >= 2)
            else:
                split.append(t)
        if changed and split:
            found = _run_fts(ctx, build_fts_query(split, "AND"), n, include_overturned, meta)
            for r in found:
                r["and_split"] = True
            add(found, "codigos", strict=False)
            if not rows:
                add(_run_fts(ctx, build_fts_query(split, "OR"), n, include_overturned, meta), "codigos", strict=False)
    for r in rows:
        pts, cov = _token_hits(r, tokens, ctx.syn, allow_prefix=True)
        r["lex_hits"] = pts
        r["lex_codigo"] = pts > cov  # algun acierto es un codigo fuerte (vale doble en puntos)
        r["valido"] = r.get("origen") == "and" or r.get("and_split", False) or cov == len(tokens)
        if r["kind"] in ("estado", "pendiente"):
            # La seccion del estado trata del tema solo si su titulo cubre la consulta ("Fichero de armas
            # 0102"); una mencion de paso en "Otros" no cuenta.
            r["seccion_tema"] = _unit_hits(r["section"] or "", {fold(t) for t in tokens}) >= max(2, (len(tokens) + 1) // 2)
    return rows


def _lexical_rank(c: dict) -> float:
    rel = -c.get("bm25", 0.0)
    if c["kind"] == "nota":
        return rel * 1.20
    if c["kind"] == "decision":
        age = days_since_date(c["confirmada"]) if c["confirmada"] else 365
        return rel * (1.0 + max(0.0, (30 - min(age, 30)) / 30.0) * 0.18)
    if c.get("seccion_tema"):
        return rel * ESTADO_TEMA_BOOST
    return rel


def _atajo_lexico(c: dict) -> bool:
    """3 puntos lexicos bastan solo si entre los aciertos hay un codigo; con palabras normales, no."""
    return c.get("lex_hits", 0) >= 3 and bool(c.get("lex_codigo"))


def _dense_docs(cands: list[dict], sims) -> tuple[list[dict], dict[str, float], dict[str, int]]:
    """Agrupa los trozos por seccion: similitud del mejor trozo y su numero (ord). Orden: mejor primero."""
    best_sim: dict[str, float] = {}
    best_ord: dict[str, int] = {}
    docs: dict[str, dict] = {}
    seen: dict[str, int] = {}
    for c, s in zip(cands, sims):
        k = seen.get(c["id"], 0)
        seen[c["id"]] = k + 1
        s = float(s)
        if c["id"] not in best_sim or s > best_sim[c["id"]]:
            best_sim[c["id"]], best_ord[c["id"]] = s, k
            docs[c["id"]] = c
    order = sorted(docs.values(), key=lambda c: -best_sim[c["id"]])
    return order, best_sim, best_ord


_TABLA_SEP = re.compile(r"^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?\s*$")


def _cabecera_tabla(lines: list[str], i: int) -> str:
    """Cabecera de la tabla Markdown a la que pertenece la fila de datos `i` ("" si no es fila de datos)."""
    if not lines[i].lstrip().startswith("|") or _TABLA_SEP.match(lines[i]):
        return ""
    j = i
    while j > 0 and lines[j - 1].lstrip().startswith("|"):
        j -= 1
    if j < i and j + 1 < len(lines) and _TABLA_SEP.match(lines[j + 1]) and j + 1 != i:
        return lines[j].strip()
    return ""


def _sin_markdown(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[#*`|]+", " ", text or "")).strip()


def _texto_con_id(c: dict, rxs: list) -> str | None:
    """Texto para el reranker alrededor del codigo o version de la consulta: la fila de tabla con su cabecera,
    o el trozo que lo contiene. None si solo esta en el titulo (vale el trozo de siempre) o no esta."""
    lines = (c["body"] or "").splitlines()
    hits = [i for i, ln in enumerate(lines) if any(rx.search(fold(ln)) for rx in rxs)]
    if not hits:
        return None
    i = max(hits, key=lambda k: sum(bool(rx.search(fold(lines[k]))) for rx in rxs))
    desc = "" if RERANK_SIN_DESC_ON else c["description"]
    pre = _prefijo(c["title"], desc, c["section"], responde_a(c["body"] or "")[0])
    cab = _cabecera_tabla(lines, i)
    if cab:
        fila = _sin_markdown(f"{cab} {lines[i]}")
        return f"{pre}. {fila}" if pre else fila
    for t in chunk_texts(c["title"], desc, c["section"], c["body"]):
        if any(rx.search(fold(t)) for rx in rxs):
            return t
    return None


def _rerank_passage(c: dict, best_ord: dict[str, int], terms: set[str], rxs: list | None = None) -> str:
    """Solo el mejor trozo de la seccion va al reranker: el que contiene el codigo o la version de la consulta, el de
    mayor similitud o, sin vector, el de mas terminos."""
    if rxs:
        t = _texto_con_id(c, rxs)
        if t:
            return t
    desc = "" if RERANK_SIN_DESC_ON else c["description"]  # idea 16 (los vectores no cambian)
    texts = chunk_texts(c["title"], desc, c["section"], c["body"])
    if not texts:
        return clean_passage(c["title"], desc, c["section"], "")
    k = best_ord.get(c["id"])
    if k is None or k >= len(texts):
        k = max(range(len(texts)), key=lambda i: _unit_hits(texts[i], terms))
    return texts[k]



def _hybrid_pool(lex: list[dict], dense: list[dict], size: int) -> list[dict]:
    """Un solo pool: lexicos y densos intercalados por su propio orden, sin repetir seccion."""
    out, seen = [], set()
    for i in range(max(len(lex), len(dense))):
        for src in (lex, dense):
            if i < len(src) and src[i]["id"] not in seen:
                seen.add(src[i]["id"])
                out.append(src[i])
    return out[:size]


def rerank_accepts(rer: dict, logit: float, gap: float) -> bool:
    """Misma vara para cualquier candidato (lexico o semantico): nota alta, o nota media que destaque del pool."""
    if logit >= rer["high"]:
        return True
    if logit < rer["mid"] or gap < rer["gap"]:
        return False
    s_min = rer.get("conformal_score_min", GATE_FIJO.get(rer.get("name")))
    if s_min is not None and (logit + rer.get("conformal_beta", GATE_BETA) * gap) < s_min:
        return False
    return True


_MARCAS_VIGENTE = frozenset({"ahora", "actual", "actuales", "actualmente", "vigente", "vigentes", "hoy", "now",
                             "current", "currently"})


def pide_vigente(query: str) -> bool:
    """La consulta pregunta por lo de ahora ("quien lleva X ahora", "version actual", "en curso")."""
    f = fold(query)
    return bool(set(WORD_RE.findall(f)) & _MARCAS_VIGENTE) or "en curso" in f or "este momento" in f


def consulta_modelo(query: str) -> str:
    """La consulta tal como la ven los modelos: meses abreviados escritos enteros ("oct" -> "octubre") y la "v" de
    version como palabra ("v2.6" -> "version 2.6"): el reranker no entiende las abreviaturas igual de bien."""
    q = re.sub(r"(?<![\w.])[vV](\d+(?:\.\d+)+)\b", r"version \1", query or "")
    return re.sub(r"[^\W\d_]+", lambda m: _ABREV_MES.get(fold(m.group(0)), m.group(0)), q)


_ABREV_MES = {"ene": "enero", "feb": "febrero", "abr": "abril", "jun": "junio", "jul": "julio", "ago": "agosto",
              "sep": "septiembre", "sept": "septiembre", "oct": "octubre", "nov": "noviembre", "dic": "diciembre",
              "jan": "january", "apr": "april", "aug": "august"}


def _lineas_vigentes(ctx: Ctx, rer: dict, query: str, pool: list[dict], terms: set[str], med: float) -> None:
    """Si la consulta pide lo vigente, las secciones de estado y pendientes del pool se puntuan tambien por sus
    mejores lineas: una lista larga diluye la linea que contesta. Una linea con nota >= media marca la seccion."""
    # "actual" o "ahora" dicen que se pide lo vigente, no de que tema: no eligen linea ("Actualizado el...").
    terms = {t for t in terms if t not in _MARCAS_VIGENTE and t not in ("curso", "momento")}
    for c in pool:
        if c["kind"] not in ("estado", "pendiente"):
            continue
        lines = [ln.strip(" -*+\t") for ln in (c["body"] or "").splitlines() if WORD_RE.search(ln)]
        best = sorted((ln for ln in lines if _unit_hits(ln, terms)), key=lambda ln: -_unit_hits(ln, terms))[:3]
        if not best:
            continue
        # "En curso: <linea>": el nombre de la seccion del estado dice que es lo vigente; el titulo no aporta.
        textos = [f"{c['section']}: {_sin_markdown(ln)}" for ln in best]
        notas = rerank_pairs(rer, [(query, t) for t in textos])
        k = max(range(len(best)), key=lambda i: notas[i])
        if notas[k] >= rer["mid"] and notas[k] > c["score_sem"]:
            c.update(score_sem=notas[k], rer_gap=notas[k] - med, vigente=True, rer_text=textos[k],
                     vigente_linea=best[k])


SALTO_TOP = 3  # puentes: los mejores del pool tras el reranker
SALTO_MAX = 5  # destinos de enlace que entran al pool como mucho


def _destinos_enlazados(ctx: Ctx, pool: list[dict], query: str, include_overturned: bool) -> list[dict]:
    """Destinos (1 salto, sin repetir ni volver al pool) de los enlaces salientes ([[nota]], [texto](nota.md),
    dec-xxxx) de los SALTO_TOP mejores del pool, solo si al puente le faltan palabras de la consulta y el destino
    tiene alguna de ellas."""
    if not pool or not _has_links(ctx.conn):
        return []
    toks = {fold(t) for t in tokenize_query(query)} - _FUNC_ES - _FUNC_EN
    toks = {t for t in toks if len(t) >= 3 and t not in _MARCAS_VIGENTE}
    en_pool = {c["id"]: c for c in pool}
    vistos: set[str] = set()
    out: list[dict] = []
    for puente in sorted(pool, key=lambda c: -c["score_sem"])[:SALTO_TOP]:
        if ctx.conn.execute("SELECT 1 FROM doc_links WHERE src_id = ? LIMIT 1", (puente["id"],)).fetchone() is None:
            continue
        texto_p = f"{puente['title']} {puente['description']} {puente['section']} {puente['body']}"
        faltan = {t for t in toks if not _unit_hits(texto_p, {t})}
        if not faltan:
            continue  # el puente ya tiene todo lo que se pregunta: no hace falta saltar
        cab = puente["title"] + (f" › {puente['section']}" if puente["section"] and puente["section"] != puente["title"] else "")
        for r in _related_ctx(ctx, puente["id"], hops=1, limit=20, include_overturned=include_overturned):
            if r["dir"] != "->" or r["id"] in vistos or r["id"] == puente["id"]:
                continue
            # Un destino que ya esta en el pool se puntua otra vez, ahora con su puente delante.
            d = dict(en_pool[r["id"]]) if r["id"] in en_pool else get_doc(ctx, r["id"])[0]
            if d is None or not _unit_hits(f"{d['title']} {d['description']} {d['section']} {d['body']}", faltan):
                continue
            vistos.add(d["id"])
            d.update(via=puente["id"], via_cabecera=cab, via_texto=texto_p, _puente_score=puente["score_sem"],
                     _en_pool=en_pool.get(d["id"]))
            out.append(d)
            if len(out) >= SALTO_MAX:
                return out
    return out


def semantic_stage(ctx: Ctx, query: str, lex: list[dict], limit: int, include_overturned: bool, meta: dict,
                   ids: list[dict] | None = None) -> list[dict]:
    """Capa 2: un solo pool hibrido (lexicos + densos por su mejor trozo) ordenado por el reranker."""
    query = consulta_modelo(query)
    # Cargar cada modelo cuesta 1-3 s; el reranker se carga en paralelo (la carga es codigo nativo).
    import threading

    rer_box: dict = {}
    rer_thread = threading.Thread(target=lambda: rer_box.setdefault("ctx", get_reranker_ctx(ctx.cfg)), daemon=True)
    rer_thread.start()
    sem = get_semantic_ctx(ctx.cfg)
    if sem is None:
        errs = dict(_LOAD_ERRORS)
        if errs:
            meta["semantica"] = "error"
            meta["semantica_error"] = "; ".join(f"{k}: {v}" for k, v in errs.items())
        else:
            meta["semantica"] = "no instalada"
        return lex
    try:
        t_vec = time.perf_counter()
        cands, mat = _vector_matrix(ctx, sem, include_overturned)
        if TRAZA:
            _PERFIL["vec_ms"] = round((time.perf_counter() - t_vec) * 1000.0, 1)
        if mat is None or not cands:
            meta["semantica"] = "sin vectores"
            return lex
        qv = embed_texts(sem, [sem["q_prefix"] + query])[0]
        sims = mat @ qv
    except Exception as exc:  # un fallo del modelo no tumba la busqueda: queda la lexica
        meta["semantica"] = "error"
        meta["semantica_error"] = f"{type(exc).__name__}: {exc}"[:300]
        return lex
    np = sem["np"]
    order, sim_by_id, best_ord = _dense_docs(cands, sims)
    chunk_sims: dict[str, list[float]] = {}  # similitud de cada trozo, por seccion (para el foco del pasaje)
    for c, s in zip(cands, sims):
        chunk_sims.setdefault(c["id"], []).append(float(s))
    doc_sims = np.array([sim_by_id[c["id"]] for c in order], dtype=np.float32)
    n = len(order)
    mean, std, med = float(np.mean(doc_sims)), float(np.std(doc_sims)) + 1e-6, float(np.median(doc_sims))
    # Con n documentos el z-score maximo posible es sqrt(n-1): el umbral se adapta al corpus.
    z_cap = 0.85 * math.sqrt(n - 1) if n > 1 else 0.0
    lex_by_id = {c["id"]: c for c in lex}
    lex_ids = set(lex_by_id)
    # Copias: los dicts de la matriz viven en la cache entre consultas y no se tocan.
    dense = [lex_by_id.get(c["id"]) or dict(c, origen="semantica")
             for c in order[:RERANK_BUDGET] if sim_by_id[c["id"]] >= sem["cand_sim"]]
    rer_thread.join()
    rer = rer_box.get("ctx")
    if rer is not None:
        rer = _aplicar_umbrales_conformal(ctx, rer)
    meta["semantica"] = sem["name"] + (f" + {rer['name']}" if rer else "")
    if rer is None:
        if _LOAD_ERRORS:
            meta["semantica_error"] = "; ".join(f"{k}: {v}" for k, v in _LOAD_ERRORS.items())
        # Sin reranker: los lexicos validos se conservan y los parciales o densos solo si muchas palabras de
        # la consulta coinciden o su similitud destaca del resto del corpus.
        valid = [c for c in lex if c["valido"]]
        partial = [c for c in lex if not c["valido"]]
        z_need = min(sem["solo_z"], z_cap)

        def dense_ok(cid: str) -> bool:
            if cid not in sim_by_id:
                return False
            s = sim_by_id[cid]
            z = (s - mean) / std
            return s >= sem["solo_sim"] and (s - med) >= sem["solo_margin"] and (n <= 1 or z >= z_need)

        kept = [c for c in partial if _atajo_lexico(c) or dense_ok(c["id"])]
        picked = []
        for c in dense:
            if c["id"] not in lex_ids and dense_ok(c["id"]):
                c["score_sem"] = sim_by_id[c["id"]]
                picked.append(c)
        if not valid and not kept and not picked and (partial or dense):
            meta["abstencion"] = "candidatos por debajo del umbral (sin reranker)"
        return valid + kept + picked[:limit]
    pool = _hybrid_pool(lex, dense, RERANK_BUDGET)
    vigente = pide_vigente(query)
    if vigente:
        # Lo vigente vive en estado y pendientes: sus secciones del tema entran al pool aunque no lo encabecen.
        en_pool = {c["id"] for c in pool}
        pool += [r for r in _run_fts(ctx, build_fts_query(tokenize_query(query), "OR"), 3, include_overturned, meta,
                                     kinds=("estado", "pendiente")) if r["id"] not in en_pool]
    if not pool:
        meta["abstencion"] = "sin candidatos"
        return []
    terms = _query_terms(tokenize_query(query), ctx.syn)
    pares = pares_numero(query)
    # El reranker lee el trozo donde estan el codigo, la version o el par palabra + numero de la consulta.
    rxs = [i["rx"] for i in ids or []] + regex_pares(pares)
    try:
        texts = [_rerank_passage(c, best_ord, terms, rxs) for c in pool]
        if RERANK_DOS_TANDAS_ON and not rxs and not vigente and len(pool) > RERANK_TANDA1:
            # Idea 15: si en la primera tanda la mejor es alta y le saca margen a la segunda, no sigue.
            l1 = [float(x) for x in rerank_pairs(rer, [(query, t) for t in texts[:RERANK_TANDA1]])]
            o = sorted(l1, reverse=True)
            if o[0] >= rer["high"] and o[0] - o[1] >= RERANK_PARADA_MARGEN:
                pool, texts, logits = pool[:RERANK_TANDA1], texts[:RERANK_TANDA1], l1
                meta["rerank_tandas"] = 1
            else:
                logits = l1 + [float(x) for x in rerank_pairs(rer, [(query, t) for t in texts[RERANK_TANDA1:]])]
        else:
            logits = rerank_pairs(rer, [(query, t) for t in texts])
    except Exception as exc:
        meta["semantica"] = "error"
        meta["semantica_error"] = f"{type(exc).__name__}: {exc}"[:300]
        return lex
    # Proyecto pequeno (cabe entero en el pool: nada se filtro por similitud) con pool < 5: ni su mediana ni
    # medio - 1,0 dicen que es "destacar", y con medio - 1,0 pasaba cualquier candidato con nota media. La
    # referencia es la nota media fija del reranker (o la mediana real si es mayor): nota media + salto sobre
    # ella, o nota alta. En un proyecto grande un pool corto ya es evidencia (los demas no pasaron el filtro).
    n_docs = ctx.conn.execute("SELECT COUNT(*) FROM docs").fetchone()[0]
    if len(logits) < 5 and n_docs <= RERANK_BUDGET:
        med_logit = max(rer["mid"], float(np.median(logits)) if len(logits) >= 3 else rer["mid"])
    else:
        med_logit = float(np.median(logits)) if len(logits) >= 3 else rer["mid"] - 1.0
    for logit, c, t in zip(logits, pool, texts):
        c.setdefault("origen", "vigente")
        c["score_sem"] = logit
        c["rer_gap"] = logit - med_logit
        c["rer_text"] = t
        c["chunk_sims"] = chunk_sims.get(c["id"], [])
        c.pop("vigente", None)
        c.pop("vigente_linea", None)
    # Multi-salto (1 enlace): si a uno de los 3 mejores le faltan palabras de la consulta y enlaza a otra nota
    # que las tiene, esa nota entra al pool puntuada con el nombre del puente delante. Solo se queda si gana al
    # puente: el dato vive en el destino.
    try:
        extra = _destinos_enlazados(ctx, pool, query, include_overturned)
        if extra:
            ex_texts = [f"{d['via_cabecera']}. {_rerank_passage(d, best_ord, terms, rxs)}" for d in extra]
            for logit, d, t in zip(rerank_pairs(rer, [(query, t) for t in ex_texts]), extra, ex_texts):
                d.update(origen="enlace", score_sem=logit, rer_gap=logit - med_logit, rer_text=t,
                         chunk_sims=chunk_sims.get(d["id"], []))
            for d in extra:
                previo = d.pop("_en_pool")
                if d["score_sem"] <= d["_puente_score"] or (previo is not None and d["score_sem"] <= previo["score_sem"]):
                    continue
                if previo is not None:
                    pool.remove(previo)
                pool.append(d)
    except Exception as exc:
        meta["semantica_error"] = f"{type(exc).__name__}: {exc}"[:300]
    if vigente:
        try:
            _lineas_vigentes(ctx, rer, query, pool, terms, med_logit)
        except Exception as exc:
            meta["semantica_error"] = f"{type(exc).__name__}: {exc}"[:300]
    # Evidencia exacta: la seccion contiene el codigo o la version de la consulta, o su par palabra + numero
    # ("paso 4"). Ordena a los aceptados y, con par, basta la nota media del reranker.
    estrictos = [i["rx"] for i in ids or [] if i["estricto"]]
    for c in pool:
        tf = fold(f"{c['title']} {c['section']} {c['body']}") if (estrictos or pares) else ""
        c["exacto"] = bool(tf) and all(rx.search(tf) for rx in estrictos) and (not pares or _tiene_par(tf, pares))
        # Ficha: la seccion cuyo titulo es el codigo o la version ("### 2.6.0 · 4 de agosto").
        c["ficha"] = c["exacto"] and bool(estrictos) and all(rx.search(fold(c["section"] or "")) for rx in estrictos)
        c["cubre"] = _token_hits(c, tokenize_query(query), ctx.syn, allow_prefix=True)[1] if c["exacto"] else 0
    # Para `ask --alt`: notas de todo el pool, para promediar un candidato entre formulaciones.
    meta["_rer"] = {"med": med_logit, "mid": rer["mid"],
                    "notas": {c["id"]: (c["score_sem"], c["rer_gap"]) for c in pool}}
    ranked = sorted(pool, key=lambda c: -c["score_sem"])
    toks = tokenize_query(query)
    for c in ranked[:5]:
        c["rer_cov"] = _token_hits(c, toks, ctx.syn, allow_prefix=True)[1] / max(1, len(toks))
    meta["rerank"] = [(c["id"], round(c["score_sem"], 3), round(c["rer_gap"], 3),
                       round(sim_by_id.get(c["id"], 0.0), 3), round(c["rer_cov"], 3)) for c in ranked[:5]]
    # El par palabra + numero ("paso 4") basta con la nota media. Un codigo o version, no: sin la nota que
    # contesta, otra que solo nombra la version ("2.6.0 publicada el...") tambien la contiene.
    accepted = [c for c in ranked if rerank_accepts(rer, c["score_sem"], c["rer_gap"]) or c.get("vigente")
                or (c["exacto"] and pares and c["score_sem"] >= rer["mid"])]
    # Con "ahora"/"actual" manda la linea vigente del estado; despues, lo que contiene el codigo o el par exacto.
    # Entre los exactos, el que cubre mas palabras de la consulta; a igualdad, la ficha del codigo.
    fuente = fuente_pedida(query) if FUENTE_ON else []
    accepted.sort(key=lambda c: (not (fuente and es_fuente(c, fuente)), not c.get("vigente"), not c["exacto"],
                                 -c["cubre"], not c["ficha"]))
    _seccion_sujeto(accepted, ranked, terms, rer["mid"])
    # Firme: nota alta, linea vigente o evidencia exacta. Lo aceptado solo por nota media + salto es zona gris:
    # `ask` le exige el tipo de dato que pide la consulta (version, cifra, fecha).
    for c in accepted:
        c["firme"] = c["score_sem"] >= rer["high"] or bool(c.get("vigente")) or c["exacto"]
        if FIRME_DOBLE_ON and c["firme"] and c["score_sem"] < rer["high"]:
            # Idea 6: el atajo sigue valiendo para elegir y validar el pasaje; la banda la decide `ask` con el tipo.
            c["atajo_firme"], c["atajo_mid"] = True, rer["mid"]
    # Rechazados con nota por encima del suelo (medio menos la distancia entre alto y medio, igual en cualquier
    # reranker): candidatos que `ask` puede ensenar como zona gris si se abstiene. Fijado antes de medir.
    suelo = rer["mid"] - (rer["high"] - rer["mid"])
    dentro = {id(c) for c in accepted}
    meta["_gris"] = [c for c in ranked if id(c) not in dentro and c["score_sem"] >= suelo]
    if TRAZA:
        tr_u = {k: rer[k] for k in ("high", "mid", "gap")}
        if "conformal_score_min" in rer:
            tr_u["conformal_score_min"] = rer["conformal_score_min"]
            tr_u["conformal_beta"] = rer.get("conformal_beta", 0.5)
        elif rer.get("name") in GATE_FIJO:
            tr_u["gate_fijo"] = GATE_FIJO[rer["name"]]
        meta["traza_umbrales"] = tr_u
        meta["traza_candidatos"] = [
            {"id": c["id"], "file": c["file"], "titulo": c["title"], "seccion": c["section"],
             "texto": (c["body"] or "")[:TRAZA_TEXTO], "rer_text": c.get("rer_text", ""),
             "logit": round(c["score_sem"], 4), "salto": round(c["rer_gap"], 4), "vigente": bool(c.get("vigente")),
             "exacto": bool(c["exacto"]), "aceptado": id(c) in dentro} for c in ranked[:TRAZA_CANDIDATOS]]
    if not accepted:
        meta["abstencion"] = "candidatos por debajo del umbral del reranker"
    return accepted


def _cabecera_en_consulta(c: dict, terms: set[str]) -> bool:
    """Todas las palabras del titulo de la seccion estan en la consulta ("Sede Centro", "Mutua Arrano")."""
    ws = {w for w in word_set(c["section"] or "") if w not in QUERY_STOPWORDS}
    raices = {_stem(t) for t in terms}
    return bool(ws) and all(w in terms or _stem(w) in raices for w in ws)


def _seccion_sujeto(accepted: list[dict], ranked: list[dict], terms: set[str], medio: float) -> None:
    """Desempate entre secciones de la misma nota: si la que la representa no tiene en su titulo lo que pide la
    consulta y una sola hermana con nota media del reranker si ("A que hora cierra la Sede Centro": seccion "Sede
    Centro" frente a "Horario de verano"), la hermana pasa delante. La seccion inicial (titulo = el de la nota) no
    cuenta: su titulo es el tema de toda la nota, no un sujeto. No toca los umbrales: la hermana sigue en zona
    gris si su nota no da para firme."""
    hechas: set[str] = set()
    for c in list(accepted):
        if c["kind"] != "nota" or c["file"] in hechas:
            continue
        hechas.add(c["file"])
        if c.get("vigente") or c["exacto"] or _cabecera_en_consulta(c, terms):
            continue
        h = [s for s in ranked if s["file"] == c["file"] and s is not c and s["score_sem"] >= medio
             and (s["section"] or "") != (s["title"] or "") and _cabecera_en_consulta(s, terms)]
        if len(h) == 1:
            if h[0] in accepted:
                accepted.remove(h[0])
            accepted.insert(accepted.index(c), h[0])


def ids_en_cuarentena(ctx: Ctx) -> frozenset:
    """F43: ids con `confianza = cuarentena` (columna del indice v6). Vacio si no hay ninguno, o si el indice es
    anterior a v6 (lectura sin reindexar): entonces la busqueda y `ask` salen igual que siempre. Recorrer `docs` cuesta
    ~5 ms con 5.000 secciones: se guarda en el contexto mientras no cambien la base (`db_id`) ni su `generation`."""
    try:
        clave = tuple(ctx.conn.execute(
            "SELECT key, value FROM meta WHERE key IN ('db_id', 'generation') ORDER BY key").fetchall())
        guardada = getattr(ctx, "_cuarentena_cache", None)
        if guardada is not None and guardada[0] == clave:
            return guardada[1]
        ids = frozenset(r[0] for r in ctx.conn.execute("SELECT id FROM docs WHERE confianza = 'cuarentena'"))
    except sqlite3.Error:
        return frozenset()
    if len(clave) == 2:  # sin generation no hay como saber si cambio: no se guarda
        ctx._cuarentena_cache = (clave, ids)
    return ids


def motivo_cuarentena(c: dict) -> str:
    """Marca de un documento en cuarentena: por que no es firme y como sacarlo de ella."""
    ref = c["id"] if c.get("kind") == "decision" else (c.get("file") or c["id"])
    return f"[CUARENTENA: en cuarentena, procedencia sin confirmar; confirma con `mem.py confirm {ref}`]"


def _cuarentena_sin_suplantar(ctx: Ctx, rows: list[dict]) -> list[dict]:
    """F43: un documento en cuarentena no suplanta a uno verificado que ya es firme. Los que van delante del primer
    verificado firme pasan justo detras de el; sin verificado firme, el orden no cambia (`ask` lo da como VERIFICA)."""
    j = next((k for k, c in enumerate(rows) if c.get("firme") and c["id"] not in ctx.cuarentena), 0)
    delante = [c for c in rows[:j] if c["id"] in ctx.cuarentena]
    if not delante:
        return rows
    return [c for c in rows[:j] if c["id"] not in ctx.cuarentena] + [rows[j]] + delante + rows[j + 1:]


def _overturned_successors(ctx: Ctx) -> dict[str, str]:
    rows = ctx.conn.execute("SELECT id, status, superseded_by FROM docs WHERE kind = 'decision'").fetchall()
    by_id = {r[0]: {"status": r[1], "superseded_by": r[2]} for r in rows}
    return {rid: _final_successor(by_id, rid) for rid, d in by_id.items() if d["status"] == "overturned"}


def cites_overturned(c: dict, over: dict[str, str]) -> bool:
    if c["kind"] == "decision" or not over:
        return False
    refs = set(DEC_REF_RE.findall(f"{c['title']} {c['description']} {c['section']} {c['body']}"))
    for r in refs:
        if r in over:
            succ = over[r]
            if succ and succ != r and succ in refs:
                continue
            return True
    return False


def days_since_date(date_str: str) -> int:
    m = re.search(r"(\d{4}-\d{2}-\d{2})", date_str or "")
    if not m:
        return 0
    try:
        ts = time.mktime(time.strptime(m.group(1), "%Y-%m-%d"))
    except ValueError:
        return 0
    return max(0, int((time.time() - ts) / 86400))


def is_stale_in_git(code_repo: Path | None, verified_commit: str, ref_paths: list[str], cache: dict) -> bool:
    if code_repo is None or not verified_commit or not ref_paths:
        return False
    key = (verified_commit, tuple(ref_paths))
    if key not in cache:
        out = git_cmd(code_repo, "rev-list", "--count", f"{verified_commit}..HEAD", "--", *ref_paths)
        cache[key] = bool(out.isdigit() and int(out) > 0)
    return cache[key]


def _result_from(ctx: Ctx, c: dict, query_terms: list[str], score: float) -> dict:
    refs = json.loads(c["referenced_paths"]) if c["referenced_paths"] else []
    stale_git = is_stale_in_git(ctx.code_repo, c["verified_commit"], refs, ctx.git_cache)
    age = days_since_date(c["confirmada"]) if (c["kind"] == "nota" and "historico" not in c["file"].lower()) else 0
    stale_age = age > DIAS_CADUCA
    src = c["description"]
    if not src and c["body"]:
        for bline in c["body"].splitlines():
            if _RESPONDE_A_RE.match(bline):
                continue
            bw = word_set(bline)
            if any(t in bw for t in query_terms):
                src = bline.strip()
                break
    src = (src or c["body"]).replace("\n", " ").strip()
    snippet = src[:SNIPPET_CHARS].rstrip() + ("..." if len(src) > SNIPPET_CHARS else "")
    en_cuarentena = c["id"] in ctx.cuarentena
    if en_cuarentena:
        snippet = f"{motivo_cuarentena(c)} {snippet}"  # visible en `search` (consola y MCP) sin tocar su formato
    out = {
        "id": c["id"], "kind": c["kind"], "file": c["file"], "title": c["title"], "section": c["section"],
        "snippet": snippet, "status": c["status"], "superseded_by": c["superseded_by"],
        "stale": stale_git or stale_age, "stale_git": stale_git, "stale_days": age if stale_age else 0,
        "cita_anulada": bool(c.get("cita_anulada")),
        "score": round(score, 3), "origen": c.get("origen", ""),
    }
    if en_cuarentena:
        out["cuarentena"] = True
    return out


def search_ctx(ctx: Ctx, query: str, limit: int = 5, include_overturned: bool = False,
               erratas: dict[str, str] | None = None) -> dict:
    """Busqueda completa. Devuelve {"results": [...], "meta": {...}, "cands": [...]}. `erratas` (palabra -> palabra
    del vocabulario) solo cambia la capa lexica: los modelos leen la consulta tal cual."""
    meta: dict = {"capa": "ninguna", "abstencion": None}
    ctx.cuarentena = ids_en_cuarentena(ctx)
    tokens = tokenize_query(query)
    meta["tokens"] = len(tokens)
    if len(query or "") > MAX_QUERY_CHARS:
        meta["aviso"] = f"consulta recortada a {MAX_QUERY_CHARS} caracteres"
    if not tokens:
        meta["abstencion"] = "consulta vacia"
        return {"results": [], "meta": meta, "cands": [], "ids": []}
    # Codigo o version exactos que no salen en ningun documento activo: la memoria no tiene ese dato, aunque
    # haya filas de otros codigos o versiones del mismo tema. Se abstiene sin cargar modelos.
    id_docs, faltan = [], []
    for ident in identificadores(query):
        docs = _docs_con_id(ctx, ident, include_overturned)
        if docs:
            id_docs.append((ident, docs))
        elif ident["estricto"]:
            faltan.append(ident["texto"])
    if faltan:
        meta["abstencion"] = f"la memoria no menciona nunca '{', '.join(faltan)}'"
        return {"results": [], "meta": meta, "cands": [], "ids": []}
    ids = [i for i, _ in id_docs]
    lex_tokens = tokens_clave(ctx, list(dict.fromkeys(erratas.get(fold(t), t) for t in tokens)) if erratas else tokens)
    if lex_tokens != tokens:
        meta["tokens_lexicos"] = len(lex_tokens)
    lex = lexical_stage(ctx, lex_tokens, limit, include_overturned, meta)
    if id_docs:
        lex = _con_identificadores(ctx, lex, id_docs, lex_tokens)
    for c in lex:
        c["_rank"] = _lexical_rank(c)
    valid = sorted((c for c in lex if c["valido"]), key=lambda c: -c["_rank"])
    # Los parciales que contienen el codigo o la version de la consulta van delante: asi entran al pool.
    partial = sorted((c for c in lex if not c["valido"]),
                     key=lambda c: (not c.get("con_id"), c.get("id_prio", 9), -c["_rank"]))
    lex = valid + partial
    if valid and _tiene_codigo(query, tokens):
        # Camino rapido solo para identificadores exactos (id, codigo, matricula, version) que casan con
        # todas las palabras: no hace falta cargar modelos para saber que es ese documento. Solo los validos:
        # un parcial no casa con todas las palabras y no tiene esa evidencia.
        rows = valid
        for c in rows:
            c["firme"] = True
        meta["ruta"] = "codigo"
        if FIRME_DOBLE_ON and len(valid) > 1 and not _es_ficha(valid[0], ids):
            # Idea 6: varias secciones con el codigo y ninguna es su ficha: el reranker puntua las 4 primeras (el
            # orden no cambia); la banda FIRME necesita nota alta, o nota media y el tipo de dato pedido.
            _puntuar_codigo(ctx, query, valid[:4], ids, meta)
    else:
        rows = semantic_stage(ctx, query, lex, limit, include_overturned, meta, ids)
    for c in rows:
        # Sin reranker no hay nota que diga "firme": solo la evidencia exacta del codigo o la version de la
        # consulta (o, en `ask`, la entidad nombrada en el pasaje). Lo demas sale como VERIFICA.
        c.setdefault("firme", bool(c.get("con_id")) and bool(ids))
    if rows and not include_overturned:
        # Una nota caducada ([REVISAR] por antiguedad) no gana a ningun candidato aceptado mas reciente del mismo
        # tema (estado, pendientes, decisiones o una nota confirmada despues), aunque este solo en zona VERIFICA:
        # el valor viejo no se cuela delante del actual.
        viejas = [c for c in rows if _nota_caducada(c)]
        if VIGENTE_CADUCA_ON and viejas and rows[0] is viejas[0] and meta.get("_rer"):
            # Idea 5: un estado o pendientes del tema con nota >= media (aunque no aceptado) va delante de la
            # nota caducada que encabeza: el valor viejo no se cuela delante del vigente.
            medio = meta["_rer"].get("mid", float("inf"))
            vig = [g for g in meta.get("_gris") or [] if g["kind"] in ("estado", "pendiente")
                   and g.get("score_sem", float("-inf")) >= medio]
            if vig:
                meta["_gris"] = [g for g in meta["_gris"] if g is not vig[0]]
                vig[0]["firme"] = False
                rows = [vig[0]] + rows
        if viejas and rows[0] is viejas[0]:
            f_vieja = _fecha_confirmada(viejas[0])
            if any(c["kind"] in ("estado", "pendiente", "decision")
                   or (c["kind"] == "nota" and _fecha_confirmada(c) > f_vieja)
                   for c in rows if c not in viejas):
                rows = [c for c in rows if c not in viejas] + viejas
    if not include_overturned and rows:
        # Una nota que cita una decision anulada puede seguir vigente en lo demas: no se oculta,
        # se marca [REVISAR] y pasa detras de las que no citan ninguna anulada.
        over = _overturned_successors(ctx)
        for c in rows:
            c["cita_anulada"] = cites_overturned(c, over)
        rows = [c for c in rows if not c["cita_anulada"]] + [c for c in rows if c["cita_anulada"]]
    if ctx.cuarentena and rows:
        rows = _cuarentena_sin_suplantar(ctx, rows)
    deduped, overflow, seen_files = [], [], {}
    has_notes = any(c["kind"] == "nota" for c in rows)
    dec_count = 0
    for c in rows:
        if c["kind"] == "nota":
            if c["file"] in seen_files:
                # Otra seccion de una nota que ya esta en la lista: no sale como resultado, pero queda de reserva
                # (en su orden) por si la primera no pasa la validacion del pasaje de `ask`.
                reservas = seen_files[c["file"]].setdefault("reservas", [])
                if len(reservas) < SECCION_RESERVAS:
                    reservas.append(c)
                continue
            seen_files[c["file"]] = c
            c["reservas"] = []
            deduped.append(c)
        elif c["kind"] == "decision" and has_notes and dec_count >= 2:
            overflow.append(c)
        else:
            dec_count += c["kind"] == "decision"
            deduped.append(c)
    if HERMANAS_EVIDENCIA_ON and meta.get("_rer") and meta.get("_gris"):
        # Idea 13: otras secciones de la misma nota con nota >= medio, aunque el reranker no las aceptara, se
        # prueban como reservas (`ask` les exige el tipo de dato: no son firmes).
        medio = meta["_rer"]["mid"]
        for c in deduped:
            if c["kind"] != "nota":
                continue
            res_c = c.setdefault("reservas", [])
            ya = {c["id"]} | {r["id"] for r in res_c}
            for g in meta["_gris"]:
                if len(res_c) >= SECCION_RESERVAS:
                    break
                if g["file"] == c["file"] and g["id"] not in ya and g.get("score_sem", float("-inf")) >= medio:
                    res_c.append(g)
                    ya.add(g["id"])
    final = (deduped + overflow)[:limit]
    origins = {c.get("origen") for c in final}
    if not final:
        meta["capa"] = "ninguna"
        if not meta["abstencion"]:
            meta["abstencion"] = "sin coincidencias" + ("" if "semantica" in meta else " lexicas")
    elif "rerank" in meta or ("semantica" in origins and any(c.get("origen") != "semantica" for c in final)):
        meta["capa"] = "hibrida"  # el reranker ordeno el pool hibrido
    elif "semantica" in origins:
        meta["capa"] = "semantica"
    elif any(c.get("valido") for c in final):
        meta["capa"] = "lexica"
    else:
        meta["capa"] = "lexica-parcial"
    terms = [fold(t) for t in tokens]
    results = [_result_from(ctx, c, terms, c.get("score_sem", c.get("_rank", 0.0))) for c in final]
    return {"results": results, "meta": meta, "cands": final, "ids": ids}


_FUENTE_RE = re.compile(r"\b(?:segun|de acuerdo con|conforme a|according to)\s+(.+)$")
_FUENTE_VACIAS = frozenset({"el", "la", "los", "las", "lo", "del", "de", "la", "nuestra", "nuestro", "su", "sus", "the",
                            "a", "an", "our", "of"})


def fuente_pedida(query: str) -> list[str]:
    """Idea 4: palabras de la fuente que nombra la consulta ("segun la agenda de tarifas" -> agenda, tarifas)."""
    m = _FUENTE_RE.search(fold(query))
    if not m:
        return []
    ws = [w for w in WORD_RE.findall(re.split(r"[,;?]", m.group(1))[0]) if w not in _FUENTE_VACIAS]
    return ws[:3]


def es_fuente(c: dict, fuente: list[str]) -> bool:
    """El archivo o el titulo del candidato es la fuente pedida (todas sus palabras, con plural)."""
    ws = word_set(f"{c.get('file', '')} {c.get('title', '')} {c.get('fuente', '')}".replace("-", " ").replace("_", " "))
    raices = {_stem(w) for w in ws}
    return all(w in ws or _stem(w) in raices for w in fuente)


def _es_ficha(c: dict, ids: list[dict]) -> bool:
    return bool(ids) and all(i["rx"].search(fold(f"{c['title']} {c['section']}")) for i in ids)


def _puntuar_codigo(ctx: Ctx, query: str, cs: list[dict], ids: list[dict], meta: dict) -> None:
    """Idea 6: nota del reranker para las secciones del camino de codigo, sin cambiar su orden."""
    rer = get_reranker_ctx(ctx.cfg)
    if rer is None:
        return
    try:
        rer = _aplicar_umbrales_conformal(ctx, rer)
        q = consulta_modelo(query)
        terms = _query_terms(tokenize_query(q), ctx.syn)
        texts = [_rerank_passage(c, {}, terms, [i["rx"] for i in ids]) for c in cs]
        logits = rerank_pairs(rer, [(q, t) for t in texts])
    except Exception as exc:
        meta["semantica_error"] = f"{type(exc).__name__}: {exc}"[:300]
        return
    for c, t, logit in zip(cs, texts, logits):
        c.update(score_sem=logit, rer_text=t, rer_gap=0.0)
        if logit < rer["high"]:
            c["atajo_firme"], c["atajo_mid"] = True, rer["mid"]


def _fecha_confirmada(c: dict) -> str:
    m = re.search(r"\d{4}-\d{2}-\d{2}", c.get("confirmada") or "")
    return m.group(0) if m else ""


def _nota_caducada(c: dict) -> bool:
    return (c["kind"] == "nota" and "historico" not in c["file"].lower()
            and days_since_date(c["confirmada"]) > DIAS_CADUCA if c["confirmada"] else False)


def _con_identificadores(ctx: Ctx, lex: list[dict], id_docs: list[tuple[dict, list[dict]]], tokens: list[str]) -> list[dict]:
    """Anade al lexico las secciones que contienen el codigo o la version de la consulta (primero las que lo
    llevan en el titulo, despues por BM25) y marca `con_id` las que los contienen todos."""
    by_id = {c["id"]: c for c in lex}
    for ident, docs in id_docs:
        # Primero la ficha del codigo (en el titulo), luego su fila de tabla, luego el resto por BM25.
        docs = sorted(docs, key=lambda r: (not ident["rx"].search(fold(f"{r['title']} {r['section']}")),
                                           not any(ln.lstrip().startswith("|") and ident["rx"].search(fold(ln))
                                                   for ln in (r["body"] or "").splitlines()), r["bm25"]))
        for k, r in enumerate(docs[:4]):
            if r["id"] in by_id:
                by_id[r["id"]]["id_prio"] = min(k, by_id[r["id"]].get("id_prio", k))
                continue
            by_id[r["id"]] = r
            r["id_prio"] = k
            pts, cov = _token_hits(r, tokens, ctx.syn, allow_prefix=True)
            r.update(origen="identificador", lex_hits=pts, lex_codigo=pts > cov, valido=cov == len(tokens))
            if r["kind"] in ("estado", "pendiente"):
                r["seccion_tema"] = False
            lex.append(r)
    for c in lex:
        texto = fold(f"{c['title']} {c['description']} {c['section']} {c['body']}")
        c["con_id"] = all(i["rx"].search(texto) for i, _ in id_docs)
    return lex


def _ejecutar_con_indice_sano(root: Path, fn):
    """Ejecuta `fn(ctx)` y si salta sqlite3.DatabaseError por corrupcion interior (p.ej. FTS5),
    reconstruye index.sqlite desde cero y reintenta una sola vez."""
    try:
        with Ctx(root) as ctx:
            return fn(ctx)
    except sqlite3.DatabaseError:
        root_r = root.resolve()
        with lock_for(root_r, "index", timeout=30):
            _reset_corrupt_index(index_path(root_r))
        with Ctx(root_r) as ctx:
            return fn(ctx)


def search_docs(root: Path, query: str, limit: int = 5, include_overturned: bool = False, meta_out: dict | None = None) -> list[dict]:
    t0 = time.perf_counter()

    def _run(ctx: Ctx) -> dict:
        erratas = corregir_erratas(ctx, query)
        res = search_ctx(ctx, query, limit, include_overturned, erratas)
        if erratas:
            res["meta"]["erratas"] = erratas
        return res

    res = _ejecutar_con_indice_sano(root, _run)
    res["meta"].pop("_rer", None)
    res["meta"].pop("_gris", None)
    if meta_out is not None:
        meta_out.update(res["meta"])
    log_query(root, "search", query, len(res["results"]), (time.perf_counter() - t0) * 1000.0, res["meta"]["capa"])
    return res["results"]


# ---------------------------------------------------------------------
# ask: pasaje completo del mejor resultado
# ---------------------------------------------------------------------
_SENT_SPLIT = re.compile(r"(?<=[.!?;])\s+(?=[\"'(¿¡A-ZÁÉÍÓÚÑ0-9])")
_UNIT_AFTER_NUM = re.compile(r"^[%€$]|^(eur|euros?|usd|kg|g|km|m|h|horas?|min|dias?|días|meses|años|anos|kb|mb|gb|ms|s)\b", re.I)


def _query_terms(tokens: list[str], syn: dict[str, set[str]]) -> set[str]:
    terms: set[str] = set()
    for t in tokens:
        tn = fold(t)
        terms.add(tn)
        terms.update(x for x in syn.get(tn, set()) if " " not in x)
        if (tn in NUM_PALABRAS or tn in _NUM_CIFRAS or tn in MES_NUM or tn in DIA_NUM or tn in NUM_INGLES
                or tn in ORDINALES or _ORDINAL_CIFRA_RE.fullmatch(tn)):
            terms.update(fold(v) for v in word_variants(t) if "." not in v)
        for part in re.findall(r"[^\W\d_]+|\d+", tn):
            if len(part) >= 2:
                terms.add(part)
    return terms


def _stem(w: str) -> str:
    """Raiz ligera (plural y genero) para comparar palabras; no depende de ningun dominio."""
    if len(w) > 5 and w.endswith("es"):
        return w[:-2]
    if len(w) > 4 and w[-1] in "sao":
        return w[:-1]
    return w


def _unit_hits(text: str, terms: set[str]) -> int:
    ws = word_set(text)
    stems = {_stem(w) for w in ws}
    hits = 0
    for t in terms:
        if t in ws or _stem(t) in stems or (len(t) >= 5 and any(w.startswith(t[:-1]) for w in ws)):
            hits += 1
    return hits


def _cut_words(text: str, cap: int) -> str:
    """Corta por palabra completa; nunca separa un numero de su unidad."""
    if len(text) <= cap:
        return text
    words = text.split()
    out = []
    size = 0
    for i, w in enumerate(words):
        if size + len(w) + (1 if out else 0) > cap and out:
            prev = out[-1]
            if re.search(r"\d[\d.,]*$", prev) and _UNIT_AFTER_NUM.match(w):
                out.append(w)
            break
        out.append(w)
        size += len(w) + (1 if len(out) > 1 else 0)
    return " ".join(out).rstrip(",;:") + "…"


def _weighted_hits(text: str, terms: set[str], head: set[str], weights: dict[str, float] | None = None) -> float:
    """Como _unit_hits, pero cada termino pesa segun lo raro que es en la memoria (`weights`), y uno que ya
    esta en el titulo o la seccion vale poco: no distingue lineas."""
    ws = word_set(text)
    stems = {_stem(w) for w in ws}
    total = 0.0
    for t in terms:
        if t in ws or _stem(t) in stems or (len(t) >= 5 and any(w.startswith(t[:-1]) for w in ws)):
            w = (weights or {}).get(t, 1.0)
            total += w * (0.35 if (t in head or _stem(t) in head) else 1.0)
    return total


def term_weights(ctx: Ctx, terms: set[str]) -> dict[str, float]:
    """Peso por rareza (IDF normalizado a 0,15-1) de cada termino en la memoria: "cada" o "que" pesan poco
    y "zapatillas" mucho. Es general: sale del propio indice, sin listas por proyecto."""
    n = ctx.conn.execute("SELECT COUNT(*) FROM docs").fetchone()[0]
    if n < 2:
        return {}
    out = {}
    for t in sorted(terms)[:40]:  # orden fijo: mismo resultado en cada proceso
        q = fts_phrase(t)
        if not q:
            continue
        try:
            df = ctx.conn.execute("SELECT COUNT(*) FROM (SELECT 1 FROM docs_fts WHERE docs_fts MATCH ? LIMIT ?)",
                                  (q, n)).fetchone()[0]
            raiz = _stem(t)
            if df == 0 and raiz != t and len(raiz) >= 4:
                # Palabra que no sale nunca, pero si su familia ("llego" -> "llega", "llegada"): al elegir la linea
                # casa por la raiz, asi que pesa lo que pesa esa familia, no como la palabra mas rara de la memoria.
                df = ctx.conn.execute("SELECT COUNT(*) FROM (SELECT 1 FROM docs_fts WHERE docs_fts MATCH ? LIMIT ?)",
                                      (fts_phrase(raiz, prefix=True), n)).fetchone()[0]
        except sqlite3.OperationalError:
            continue
        out[t] = max(0.15, math.log((n + 1) / (df + 1)) / math.log(n + 1))
    return out


_DEC_LINE_BONUS = (("decision:", 0.5), ("descartado:", -0.5))  # la decision es la respuesta; lo descartado, no


def pares_numero(query: str) -> list[tuple[str, set[str]]]:
    """Pares palabra + numero de la consulta ("paso 4", "dia 4", "lote de 12"): el numero solo vale junto a su
    palabra. Devuelve la raiz de la palabra y las formas del numero (cifra y letra)."""
    # Las piezas de un identificador ("restaurar_500_pestanas", "BRZ-1423") no forman pares.
    words = [w for tok in fold(query).split() if not re.search(r"[_/]|[^\W\d_]-?\d|\d-?[^\W\d_]|\d[.,]\d", tok)
             for w in re.findall(r"[^\W_]+", tok)]
    out = []
    for i, w in enumerate(words[:-1]):
        j = i + 2 if words[i + 1] in ("de", "del", "n", "no", "num", "numero") and i + 2 < len(words) else i + 1
        n = words[j]
        if (w.isalpha() and len(w) >= 3 and w not in QUERY_STOPWORDS
                and ((n.isdigit() and len(n) <= 3) or n in NUM_PALABRAS)):
            out.append((_stem(w), {n, NUM_PALABRAS.get(n) or _NUM_CIFRAS.get(n, n)}))
    return out


def regex_pares(pares: list[tuple[str, set[str]]]) -> list:
    return [re.compile(rf"\b{re.escape(raiz)}\w*\s+(?:(?:de|del|n|no|numero)\s+)?(?:{'|'.join(map(re.escape, sorted(nums)))})\b")
            for raiz, nums in pares]


def _tiene_par(texto_fold: str, pares: list[tuple[str, set[str]]]) -> bool:
    return any(rx.search(texto_fold) for rx in regex_pares(pares))


# Titulo de seccion con un dato propio: version, fecha o codigo ("2.6.3 · 25 de septiembre", "BRZ-1423").
_DATO_TITULO = re.compile(r"\d+\.\d+(?:\.\d+)*|\d{4}-\d{2}-\d{2}|\b\d{1,2} de [a-z]+(?: de \d{4})?|[^\W\d_]+[-_]?\d+")


_QV_CACHE: dict = {}


def _vector_consulta(sem: dict, query: str):
    """Vector de la consulta para desempatar pasajes: uno por consulta, no uno por candidato."""
    key = (sem["key"], query)
    v = _QV_CACHE.get(key)  # una sola lectura: otro hilo puede vaciar la cache entre comprobar y leer
    if v is None:
        v = embed_texts(sem, [sem["q_prefix"] + query])[0]
        _QV_CACHE.clear()
        _QV_CACHE[key] = v
    return v


_CELDA_VACIA = frozenset({"", "-", "--", "—", "–", "n/a", "na", "?", "s/d", "sin dato", "sin datos"})


def _celdas(fila: str) -> list[str]:
    return [x.strip() for x in fila.strip().strip("|").split("|")]


def _celda_pedida_vacia(cabecera: str, fila: str, terms: set[str]) -> bool:
    """La consulta nombra una columna de la tabla y esa celda de la fila esta vacia ("-")."""
    cols, vals = _celdas(cabecera), _celdas(fila)
    pedidas = [i for i, col in enumerate(cols) if i < len(vals) and _unit_hits(col, terms)]
    return bool(pedidas) and all(fold(vals[i]) in _CELDA_VACIA for i in pedidas)


def _md_fila(celdas: list[str]) -> str:
    return "| " + " | ".join(celdas) + " |"


def _partir_fila(cabecera: str, fila: str, max_chars: int) -> list[tuple[str, str]]:
    """Fila Markdown que no cabe en el pasaje: se parte por grupos de columnas y cada trozo lleva su parte de la
    cabecera y la primera columna (la que nombra la fila). Asi ningun trozo pierde los nombres de sus columnas."""
    cols, vals = _celdas(cabecera), _celdas(fila)
    n = max(len(cols), len(vals))
    cols, vals = cols + [""] * (n - len(cols)), vals + [""] * (n - len(vals))
    grupos: list[list[int]] = [[]]
    for i in range(1, n):
        idx = [0] + grupos[-1] + [i]
        if grupos[-1] and len(_md_fila([cols[k] for k in idx])) + 1 + len(_md_fila([vals[k] for k in idx])) > max_chars:
            grupos.append([i])
        else:
            grupos[-1].append(i)
    return [(_md_fila([cols[k] for k in [0] + g]), _md_fila([vals[k] for k in [0] + g])) for g in grupos]


_PAR_RE = re.compile(r"^\s*([^:;|]{1,40}):\s*(.*?)\s*$")


def _pares(linea: str) -> list[tuple[str, str]] | None:
    """Fila de tabla de un documento ("nombre: X; ciudad: Y; telefono: -"), o None si la linea no lo es."""
    trozos = linea.split("; ")
    if len(trozos) < 2:
        return None
    pares = [_PAR_RE.match(t) for t in trozos]
    return [(m.group(1), m.group(2)) for m in pares] if all(pares) else None


def _partir_pares(pares: list[tuple[str, str]], max_chars: int) -> list[str]:
    """Fila "columna: valor" que no cabe: trozos con el primer par (el que nombra la fila) delante."""
    clave = f"{pares[0][0]}: {pares[0][1]}"
    out: list[str] = []
    cur = clave
    for col, val in pares[1:]:
        par = f"{col}: {val}"
        if cur != clave and len(cur) + 2 + len(par) > max_chars:
            out.append(cur)
            cur = clave
        cur = f"{cur}; {par}"
    out.append(cur)
    return out


def _par_pedido_vacio(linea: str, terms: set[str]) -> bool:
    """Como _celda_pedida_vacia, para filas "columna: valor": la columna que se pregunta esta vacia ("-")."""
    pares = _pares(linea)
    if not pares:
        return False
    pedidos = [v for col, v in pares if _unit_hits(col, terms)]
    return bool(pedidos) and all(fold(v) in _CELDA_VACIA for v in pedidos)


# Preguntas que piden varios hechos de una tabla: lista, todos, cuantos, cuales o "que" + plural.
_LISTADO_RE = re.compile(r"\b(?:lista\w*|enumera\w*|relacion de|tod[oa]s|cuant[oa]s|cuales|list|all|every|how many|"
                         r"which \w+s|what \w+s|que [^\W\d_]{3,}s)\b")


def pide_listado(query: str) -> bool:
    return bool(_LISTADO_RE.search(fold(query or "")))


# Condicion numerica de un listado: "superan los 1.200 TEU", "por debajo de 10 metros", "more than 50".
_COND_RE = re.compile(r"\b(?P<op>superan?|supera|mas de|por encima de|mayor(?:es)? (?:de|que)|exceed\w*|over|more than|"
                      r"above|greater than|por debajo de|menos de|inferior(?:es)? a|below|under|less than)\s+"
                      r"(?:(?:los|las|el|la|a|de|the)\s+)?(?P<n>\d{1,3}(?:\.\d{3})+|\d+(?:,\d+)?)\s*(?P<u>[^\W\d_]+)?")
_MENOR = ("por debajo", "menos", "inferior", "below", "under", "less")
_NUM_CELDA = re.compile(r"(?<![\d.,-])(\d{1,3}(?:\.\d{3})+|\d+(?:,\d+)?)(?![\d-])")
_SI = frozenset({"si", "yes", "x", "✓", "✔"})
_NO = frozenset({"no", "-", "", "—", "–"})


def _numero(texto: str) -> float:
    return float(texto.replace(".", "").replace(",", "."))


def condicion_listado(query: str) -> tuple[bool, float, str] | None:
    """(pide menor que, umbral, unidad) de "superan los 1.200 TEU" o "por debajo de 10 metros"; None si no hay."""
    m = _COND_RE.search(fold(query or ""))
    if not m:
        return None
    return m.group("op").startswith(_MENOR), _numero(m.group("n")), m.group("u") or ""


def _cumple_condicion(texto: str, cond: tuple[bool, float, str]) -> bool:
    """El primer numero del texto (que no sea parte de una fecha o un codigo) cumple la condicion."""
    m = _NUM_CELDA.search(texto)
    if not m:
        return False
    v = _numero(m.group(1))
    return v < cond[1] if cond[0] else v > cond[1]


def tabla_filtrable(body: str, query: str, terms: set[str]) -> bool:
    """La seccion tiene una tabla con una columna que cumple la condicion del listado (ver _filtro_tabla)."""
    lines = (body or "").splitlines()
    cab_of: dict[int, str] = {}
    units: list[str] = []
    for li, line in enumerate(lines):
        cab = _cabecera_tabla(lines, li)
        if cab:
            cab_of[len(units)] = cab
            units.append(line.strip())
    return bool(cab_of) and bool(_filtro_tabla(query, terms, cab_of, units)[1])


def _filtro_tabla(query: str, terms: set[str], cab_of: dict[int, str], units: list[str]) -> tuple[str, list[int]]:
    """Listado sobre una columna de una tabla: filas cuya columna nombrada en la consulta cumple la condicion
    numerica ("superan los 1.200 TEU") o vale si en una columna de si/no ("con clausula reefer")."""
    cond = condicion_listado(query)
    for cab in dict.fromkeys(cab_of.values()):
        cols = [fold(x) for x in _celdas(cab)]
        filas = [i for i, c in cab_of.items() if c == cab]
        vals = [[fold(x) for x in _celdas(units[i])] for i in filas]
        if cond:
            unidad = {cond[2]} if cond[2] else set()
            js = [j for j, col in enumerate(cols) if unidad and _unit_hits(col, unidad)] or \
                 [j for j, col in enumerate(cols) if _unit_hits(col, terms)]
            for j in js:
                if sum(bool(_NUM_CELDA.fullmatch(v[j])) for v in vals if j < len(v)) >= 2:
                    sel = [i for i, v in zip(filas, vals) if j < len(v) and _NUM_CELDA.fullmatch(v[j])
                           and _cumple_condicion(v[j], cond)]
                    if sel:
                        return cab, sel
        else:
            for j, col in enumerate(cols):
                col_vals = {v[j] for v in vals if j < len(v)}
                if (_unit_hits(col, terms) and col_vals <= _SI | _NO and col_vals & _SI and col_vals & _NO):
                    return cab, [i for i, v in zip(filas, vals) if j < len(v) and v[j] in _SI]
    return "", []


FOCO_BONUS = 1.5  # una linea con terminos de la consulta dentro del trozo que prefiere el reranker
FOCO_BUDGET = 4  # trozos de la seccion ganadora que el reranker compara como mucho (incluido el ya puntuado)
FOCO_MIN_TROZOS = 3  # solo en secciones largas: en una corta la linea se elige bien por sus palabras


def _palabras(texto: str) -> str:
    """Texto plegado reducido a sus palabras separadas por un espacio (para comparar sin formato)."""
    return " ".join(WORD_RE.findall(fold(texto)))


def _en_foco(unidad: str, foco_f: str) -> bool:
    u = _palabras(unidad)
    return bool(u) and (u in foco_f or (len(u) > 40 and (u[:40] in foco_f or u[-40:] in foco_f)))


def _foco_reranker(ctx: Ctx, c: dict, query: str, terms: set[str]) -> str:
    """Trozo de la seccion que el reranker prefiere para la consulta ("" si cabe en un trozo o no hay reranker).
    Compara el trozo ya puntuado con los de mayor similitud y el de mas terminos, hasta FOCO_BUDGET."""
    if "rer_text" not in c:
        return ""
    rer = get_reranker_ctx(ctx.cfg)
    if rer is None:
        return ""
    ra, body = responde_a(c["body"] or "")
    trozos = chunk_body(_sin_markdown(body))
    if len(trozos) < FOCO_MIN_TROZOS:
        return ""
    pre = _prefijo(c["title"], c["description"], c["section"], ra)
    textos = [f"{pre}. {t}" if pre else t for t in trozos]
    sims = c.get("chunk_sims") or []
    if len(textos) <= FOCO_BUDGET:
        elegidos = list(range(len(textos)))
    else:
        lex = max(range(len(textos)), key=lambda k: _unit_hits(textos[k], terms))
        por_sim = sorted(range(len(sims)), key=lambda k: -sims[k])[:FOCO_BUDGET - 1] if len(sims) == len(textos) else []
        elegidos = list(dict.fromkeys(por_sim + [lex]))
    notas: dict[int, float] = {}
    if c["rer_text"] in textos:
        notas[textos.index(c["rer_text"])] = c["score_sem"]
    pend = [k for k in elegidos if k not in notas]
    if pend:
        try:
            for k, s in zip(pend, rerank_pairs(rer, [(consulta_modelo(query), textos[k]) for k in pend])):
                notas[k] = s
        except Exception:
            return ""
    return trozos[max(notas, key=lambda k: notas[k])] if notas else ""


def extract_passage(body: str, desc: str, terms: set[str], max_chars: int = ASK_MAX_CHARS,
                    query: str = "", sem: dict | None = None, head: str = "", must: set[str] | None = None,
                    weights: dict[str, float] | None = None, exactos: list | None = None, seccion: str = "",
                    foco: str = "", solo_foco: bool = False, ventana: int = 0) -> str | None:
    """Elige la frase o linea completa con mas terminos (y su continuacion si es corta).
    Los terminos que ya estan en `head` (titulo y seccion) pesan menos; en decisiones gana la linea
    "Decisión:" y pierde "Descartado:"; si hay `must` (una entidad de la consulta) o `exactos` (patrones de un
    codigo o version), el pasaje sale de alrededor de su mencion real. En tablas Markdown cada fila puntua con su
    cabecera y sale "cabecera + fila". Un numero de la consulta cuenta junto a su palabra ("paso 4" no es "dia 4").
    Si la consulta es solo el titulo (un codigo), sale el principio de la seccion; si el titulo de la seccion lleva
    un dato propio (version, fecha) que el pasaje no repite, va delante. Si hay empate y la capa semantica ya esta
    cargada, decide por similitud. `foco` es el trozo de la seccion que el reranker prefiere: sus lineas con algun
    termino de la consulta llevan FOCO_BONUS (en una seccion larga, el dato vive donde el reranker lo vio). Con
    `solo_foco`, la frase sale solo de las lineas del foco (si alguna lo esta): la zona gris ensena lo que el reranker
    puntuo, no una linea de otra parte de la nota que comparte una palabra suelta con la consulta. Con `ventana`
    (tope en caracteres), micro-ventana: la frase elegida mas la mejor otra linea del foco (sin foco, una vecina),
    en el orden del documento; una fila de tabla solo se junta con otra de su misma tabla."""
    foco_f = _palabras(foco) if foco else ""
    units: list[str] = []
    headers: set[int] = set()  # unidades que son cabecera de tabla Markdown (la siguiente linea es | --- |)
    cab_of: dict[int, str] = {}  # fila de datos -> cabecera de su tabla
    num_of: dict[int, str] = {}  # elemento de lista numerada -> su numero
    lines = (body or "").splitlines()
    for li, line in enumerate(lines):
        if _RESPONDE_A_RE.match(line):
            continue  # "Responde a:" sirve para encontrar la seccion, no es la respuesta
        is_header = (line.lstrip().startswith("|") and li + 1 < len(lines) and _TABLA_SEP.match(lines[li + 1]) is not None)
        cab = "" if is_header else _cabecera_tabla(lines, li)
        mnum = re.match(r"^\s*(\d+)[.)]\s+", line)
        line = re.sub(r"^\s*(?:[-*+]|\d+[.)])\s+", "", line).strip()
        line = re.sub(r"^#+\s*", "", line)
        if not line or not WORD_RE.search(re.sub(r"^[^:]{1,30}:", "", line)):
            continue  # vacia o solo una etiqueta ("Descartado:")
        if cab and len(cab) + 1 + len(line) > max_chars:
            # Fila de tabla que no cabe junto a su cabecera: por grupos de columnas, cada uno con su parte de la
            # cabecera (sin los nombres de columna la fila no se entiende).
            for sub_cab, sub_fila in _partir_fila(cab, line, max_chars):
                cab_of[len(units)] = sub_cab
                units.append(sub_fila)
        elif len(line) > max_chars and _pares(line):
            units.extend(_partir_pares(_pares(line), max_chars))  # fila "columna: valor" de un documento
        elif len(line) > max_chars:
            units.extend(s.strip() for s in _SENT_SPLIT.split(line) if s.strip())
        else:
            if is_header:
                headers.add(len(units))
            elif cab:
                cab_of[len(units)] = cab
            if mnum:
                num_of[len(units)] = mnum.group(1)
            units.append(line)
    if not units:
        return _cut_words((desc or "").strip(), max(max_chars, 1))
    head_ws = word_set(head)
    head_ws |= {_stem(w) for w in head_ws}
    pares = pares_numero(query)
    cal_q = calificadores(query) if query else {"meses": set(), "dias": set()}
    meses, dias = sorted(cal_q["meses"]), sorted(cal_q["dias"])
    nucleo = [fold(t) for t in tokenize_query(query)] if query else []
    solo_titulo = bool(nucleo) and all(t in head_ws or _stem(t) in head_ws for t in nucleo)
    ficha_exacta = bool(exactos) and any(rx.search(fold(head)) for rx in exactos)
    hits = []
    rel: list[float] = []  # nota de cada unidad sin el plus del foco del reranker (para listados)
    dentro = [_en_foco(u, foco_f) for u in units] if solo_foco and foco_f else []
    if not any(dentro):
        dentro = []
    for i, u in enumerate(units):
        if dentro and not dentro[i]:
            hits.append(-1e9)
            rel.append(-1e9)
            continue
        h = base = _weighted_hits(u, terms, head_ws, weights)
        if i in cab_of:
            h += 0.35 * _weighted_hits(cab_of[i], terms, head_ws, weights)  # la fila lleva el nombre de sus columnas
        fu = fold(u)
        h += next((b for pre, b in _DEC_LINE_BONUS if fu.startswith(pre)), 0.0)
        if must and must & word_set(u):
            h += 10.0  # el nombre tal cual: "las dos sedes" no es la "Sede Centro", ni "Arranotxo" es "Arrano"
        if exactos:
            h += 10.0 * sum(bool(rx.search(fu)) for rx in exactos) / len(exactos)
        if pares and (_tiene_par(fu, pares) or any(num_of.get(i) in nums for _, nums in pares)):
            h += 2.0
        if meses or dias:
            # Mes o dia que pide la pregunta ("en octubre", "los sabados"): el pasaje debe cubrirlo (si no, `ask` lo
            # descarta), asi que pesa como una entidad. "octubre" cubre tambien 2026-10-15 y 15/10/2026.
            fc = fold(f"{cab_of.get(i, '')} {u}")
            cub = sum(_cubre_mes(fc, n) for n in meses) + sum(_cubre_dia(fc, d) for d in dias)
            h += 10.0 * cub / (len(meses) + len(dias))
        rel.append(round(h, 6))
        if foco_f and base > 0 and _en_foco(u, foco_f):
            h += FOCO_BONUS
        hits.append(round(h, 6))
    best_hits = max(hits)
    tied = [i for i, h in enumerate(hits) if h == best_hits]
    best = tied[0]
    if (len(tied) > 1 and sem is not None and query
            and not ((solo_titulo or ficha_exacta) and len(tied) == len(units))):
        try:
            # Dentro del trozo del reranker (unos 450 caracteres) se comparan todas sus lineas empatadas.
            tied = tied[:2 * PASSAGE_TIE_BUDGET if dentro else PASSAGE_TIE_BUDGET]
            vecs = embed_texts(sem, [sem["p_prefix"] + units[i] for i in tied])
            best = tied[int((vecs @ _vector_consulta(sem, query)).argmax())]
        except Exception:
            best = tied[0]
    tabla = cab_of.get(best) or (units[best] if best in headers else "")
    filas: list[int] = []
    filtradas: list[int] = []
    if LISTADO_FILTRO_ON and query and not solo_foco and pide_listado(query):
        # Listado con condicion sobre una columna (numero o si/no): esas filas, aunque la mejor linea sea otra.
        cab_f, filtradas = _filtro_tabla(query, terms, cab_of, units)
        if filtradas:
            tabla = cab_f
    if filtradas:
        filas = filtradas
    elif tabla and query and not solo_foco and pide_listado(query):
        # Listado sobre una tabla: las filas que casan igual de bien que la mejor (en su orden), no solo una.
        cand = [i for i, cab in cab_of.items() if cab == tabla and rel[i] > -1e9
                and _weighted_hits(units[i], terms, head_ws, weights) > 0
                and not _celda_pedida_vacia(cab, units[i], terms)]
        # Sin el plus del foco: el trozo que puntuo el reranker no hace mejor a una fila que a otra igual.
        tope = max((rel[i] for i in cand), default=0.0)
        filas = sorted(i for i in cand if rel[i] >= tope - 1e-6)[:LISTADO_FILAS]
    if len(filas) < (1 if filtradas else 2):
        filas = []
        if best in cab_of and _celda_pedida_vacia(cab_of[best], units[best], terms):
            return None  # la fila tiene la columna que se pregunta, pero vacia: la tabla no tiene ese dato
        if best not in cab_of and _par_pedido_vacio(units[best], terms):
            return None  # igual en una fila "columna: valor" de un documento
    if ficha_exacta and len(set(hits)) == 1:
        solo_titulo = True  # ficha del codigo sin ninguna linea que destaque: desde el principio
    text = units[best]
    if filas:
        text = tabla
        for i in filas:
            if len(text) + 1 + len(units[i]) > LISTADO_MAX_CHARS:
                break
            text = f"{text} {units[i]}"
    elif best in headers:
        # Una cabecera de tabla sola no dice nada: se anaden las filas de datos que quepan.
        j = best + 1
        while j < len(units) and units[j].startswith("|") and len(text) + 1 + len(units[j]) <= max_chars:
            text = f"{text} {units[j]}"
            j += 1
    elif best in cab_of:
        # Fila ganadora con su cabecera: sin los nombres de columna la fila no se entiende. Nunca otra fila.
        if len(cab_of[best]) + 1 + len(text) <= max_chars:
            text = f"{cab_of[best]} {text}"
    elif solo_titulo:
        # La consulta es solo el titulo ("BRZ-1423"): la ficha entera, desde el principio, hasta donde quepa.
        j = best + 1
        while j < len(units) and len(text) + 1 + len(units[j]) <= max_chars:
            text = f"{text} {units[j]}"
            j += 1
    elif len(text) < 70 and best + 1 < len(units) and len(text) + 1 + len(units[best + 1]) <= max_chars:
        text = f"{text} {units[best + 1]}"
    if ventana and not filas and not solo_titulo and best not in headers:
        cab = cab_of.get(best, "")
        cerca = [j for j in (range(len(units)) if dentro else (best - 1, best + 1))
                 if 0 <= j < len(units) and j != best and (not dentro or dentro[j]) and j not in headers
                 and cab_of.get(j, "") == cab and units[j] not in text]
        if cerca:
            # La mejor otra linea; a igualdad, la mas cercana (un dato partido en dos lineas seguidas).
            j = max(cerca, key=lambda k: (hits[k], -abs(k - best)))
            pre = f"{cab} " if cab and text.startswith(f"{cab} ") else ""
            nucleo = text[len(pre):]
            junto = pre + (f"{units[j]} {nucleo}" if j < best else f"{nucleo} {units[j]}")
            if len(junto) <= ventana:
                text = junto
    if len(meses) >= 2 and not solo_foco:
        # Comparacion entre meses ("en febrero frente a mayo"): si el pasaje solo cubre uno, se anade la mejor linea
        # que cubre cada mes que falta.
        for n in meses:
            if _cubre_mes(fold(text), n):
                continue
            otras = [i for i in range(len(units)) if i != best and hits[i] > -1e9 and _cubre_mes(fold(units[i]), n)]
            if otras:
                i = max(otras, key=lambda k: hits[k])
                extra = f"{cab_of[i]} {units[i]}" if i in cab_of and cab_of[i] not in text else units[i]
                if len(text) + 1 + len(extra) <= ASK_HARD_CAP:
                    text = f"{text} {extra}"
    cap = max_chars if len(text) <= max_chars else min(ASK_HARD_CAP, max(max_chars, len(text)))
    sec = (seccion or "").strip()
    fq, ft = fold(query), fold(text)
    if sec and any(d not in ft and d not in fq for d in _DATO_TITULO.findall(fold(sec))):
        return f"{sec}: {_cut_words(text, cap)}"
    return _cut_words(text, cap)


def _flags(c: dict, ctx: Ctx) -> str:
    flags = []
    if c["status"] == "overturned":
        flags.append(f"[ANULADA->{c['superseded_by']}]")
    refs = json.loads(c["referenced_paths"]) if c["referenced_paths"] else []
    if is_stale_in_git(ctx.code_repo, c["verified_commit"], refs, ctx.git_cache):
        flags.append("[REVISAR:código]")
    age = days_since_date(c["confirmada"]) if (c["kind"] == "nota" and "historico" not in c["file"].lower()) else 0
    if age > DIAS_CADUCA:
        flags.append(f"[REVISAR:{age}d]")
    if c.get("cita_anulada"):
        flags.append("[REVISAR:cita una decisión anulada]")
    if _en_cuarentena(ctx, c):
        flags.append(motivo_cuarentena(c))
    return (" " + " ".join(flags)) if flags else ""


def _en_cuarentena(ctx: Ctx, c: dict) -> bool:
    """F43: el documento esta en cuarentena (nunca sale FIRME)."""
    return c["id"] in ctx.cuarentena


def _mayusculas(query: str) -> set[str]:
    """Palabras que el usuario escribe con mayuscula en mitad de la frase (nombres propios), plegadas."""
    out = set()
    for mt in re.finditer(r"[^\W\d_]+", query or ""):
        w = mt.group(0)
        before = query[:mt.start()].rstrip(" \t\"'«(*-")
        if len(w) >= 3 and w[0].isupper() and not w.isupper() and before and before[-1] not in ".?!¿¡:\n":
            out.add(fold(w))
    return out


def calificadores(query: str) -> dict:
    """Meses y dias de la semana que la pregunta exige ("los sabados", "en oct")."""
    ws = WORD_RE.findall(fold(query))
    dias = {DIA_NUM[w[:-1] if w not in DIA_NUM and w[:-1] in DIA_NUM else w] for w in ws
            if w in DIA_NUM or w[:-1] in DIA_NUM}
    return {"meses": {MES_NUM[w] for w in ws if w in MES_NUM}, "dias": dias}


_DIA_ALT = "|".join(f for grupo in DIAS_SEMANA for f in grupo)


def _cubre_dia(tf: str, d: int) -> bool:
    ws = set(WORD_RE.findall(tf))
    if any(f in ws or f + "s" in ws for f in DIAS_SEMANA[d]):
        return True
    if re.search(r"todos los dias|a diario|cada dia|diariamente|\bdiario\b|every day|\bdaily\b", tf):
        return True
    if d >= 5 and re.search(r"fines? de semana|weekends?", tf):
        return True
    if d <= 4 and re.search(r"laborables|entre semana|weekdays", tf):
        return True
    for m in re.finditer(rf"\b({_DIA_ALT})s?\s*(?:a|al|-|–|hasta|to)\s*({_DIA_ALT})s?\b", tf):
        a, b = DIA_NUM[m.group(1)], DIA_NUM[m.group(2)]
        if (a <= d <= b) if a <= b else (d >= a or d <= b):
            return True
    return False


def _mes_numerico(tf: str, n: int) -> bool:
    """El texto plegado trae una fecha numerica del mes n (2026-04, 2026-04-15, 15/04/2026)."""
    mm = f"{n:02d}"
    return re.search(rf"\b\d{{4}}-{mm}(?:-\d{{2}})?\b|\b\d{{1,2}}/0?{n}/\d{{2,4}}\b", tf) is not None


def _cubre_mes(tf: str, n: int) -> bool:
    return bool(set(WORD_RE.findall(tf)) & set(MESES[n - 1])) or _mes_numerico(tf, n)


def falta_calificador(tf: str, cal: dict, ids: list[dict]) -> str:
    """Primer calificador explicito de la pregunta que el texto (plegado) no cubre; "" si los cubre todos."""
    for i in ids:
        if not i["rx"].search(tf):
            return i["texto"]
    for n in sorted(cal["meses"]):
        if not _cubre_mes(tf, n):
            return MESES[n - 1][0]
    for d in sorted(cal["dias"]):
        if not _cubre_dia(tf, d):
            return DIAS_SEMANA[d][0]
    return ""


_INTERROGATIVOS = frozenset({
    "cuanto", "cuanta", "cuantos", "cuantas", "cuando", "donde", "quien", "quienes",
    "como", "cual", "cuales", "que", "what", "when", "where", "who", "how", "which", "why", "whose", "whom",
})


def _es_entidad(ctx: Ctx, tok: str, minimo: int = 2) -> bool:
    """Nombre propio del corpus: escrito con mayuscula en mitad de frase al menos `minimo` veces y nunca en minuscula."""
    if len(tok) < 3 or any(ch.isdigit() for ch in tok) or fold(tok) in _INTERROGATIVOS:
        return False
    try:
        rows = ctx.conn.execute("SELECT d.body, d.title, d.section FROM docs_fts JOIN docs d ON d.id = docs_fts.id "
                                "WHERE docs_fts MATCH ? LIMIT 30", (fts_phrase(tok),)).fetchall()
    except sqlite3.OperationalError:
        return False
    rx = re.compile(r"(^|[^\w])(" + re.escape(fold(tok)) + r")(?!\w)", re.I | re.M)
    cap = low = ini = 0
    for row in rows:
        text = strip_accents(" ".join(x or "" for x in row))  # sin acentos pero conservando mayusculas
        text = re.sub(r"\S+@\S+|https?://\S+|\bwww\.\S+", " ", text)  # correos y webs van siempre en minuscula
        for mt in rx.finditer(text):
            before = text[:mt.start(2)].rstrip(" \t\"'«(*-")
            if mt.group(2)[0].islower():
                low += 1
            elif not before or before[-1] in ".:!?¿¡\n#" or text[mt.start(2) - 1:mt.start(2)] == "\n":
                ini += 1  # inicio de frase o de linea: ahi la mayuscula no dice nada por si sola
            else:
                cap += 1
    # minimo 1: el usuario ya la escribio con mayuscula; basta que el corpus nunca la escriba en minuscula.
    return low == 0 and (cap >= minimo if minimo > 1 else cap + ini >= 1)


# En ingles los meses y los dias van con mayuscula; en espanol no, y "Abril" o "Mayo" pueden ser un nombre.
_FECHA_EN = frozenset({"january", "february", "april", "june", "july", "august", "september", "october", "november",
                       "december", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"})


# Titulo contenedor: una entidad que sale en el titulo de muchas notas ("Conversation between A and B, session 3",
# "Cliente X - visita 4") no distingue ninguna; para ella el filtro de entidad mira la seccion y el cuerpo.
FILTRO_CONTENEDOR = True
CONTENEDOR_MIN = 0.30  # fraccion de notas (archivos) con la entidad en el titulo
CONTENEDOR_MIN_NOTAS = 3


def _entidades_contenedor(ctx: Ctx, ents: list[str]) -> set[str]:
    """Entidades de la consulta que salen en el titulo de mas del 30 % de las notas (y de 3 como minimo)."""
    if not FILTRO_CONTENEDOR or not ents:
        return set()
    rows = ctx.conn.execute("SELECT title, COUNT(DISTINCT file) FROM docs GROUP BY title").fetchall()
    total = ctx.conn.execute("SELECT COUNT(DISTINCT file) FROM docs").fetchone()[0] or 0
    out = set()
    for e in ents:
        terms, pre = _query_terms([e], ctx.syn), fold(e)[:4]
        n = sum(k for t, k in rows if pre in fold(t or "") and _unit_hits(t or "", terms))
        if n >= CONTENEDOR_MIN_NOTAS and n > CONTENEDOR_MIN * total:
            out.add(e)
    return out


def _nombres_ausentes(ctx: Ctx, query: str) -> list[str]:
    """Palabras con mayuscula en mitad de frase que no salen ni una vez en la memoria: entidades que faltan."""
    out = []
    for mt in re.finditer(r"[^\W\d_]+", query):
        w = mt.group(0)
        if len(w) < 3 or not w[0].isupper() or w.isupper() or fold(w) in _FECHA_EN:
            continue  # siglas (HTTPS, PDF) y meses o dias en ingles ("April") no son nombres propios
        before = query[:mt.start()].rstrip(" \t\"'«(*-")
        if not before or before[-1] in ".?!¿¡:\n":
            continue  # inicio de frase: ahi la mayuscula no dice nada
        q = " OR ".join(f for f in (fts_phrase(t) for t in _query_terms([w], ctx.syn)) if f)
        try:
            if q and ctx.conn.execute("SELECT 1 FROM docs_fts WHERE docs_fts MATCH ? LIMIT 1", (q,)).fetchone():
                continue
        except sqlite3.OperationalError:
            continue
        out.append(w)
    return out


# Palabras funcionales frecuentes (plegadas) para saber en que idioma va un texto. Sin las que comparten ambos.
_FUNC_ES = frozenset({"el", "la", "los", "las", "del", "que", "en", "por", "para", "con", "una", "es", "se", "al",
                      "lo", "como", "cual", "cuales", "donde", "cuando", "cuanto", "cuanta", "cuantos", "cuantas",
                      "quien", "quienes", "esta", "este", "hay", "son", "tiene", "tienen", "su", "sus", "y", "de",
                      "un", "le", "les", "pero", "mas", "muy", "sin", "sobre", "entre", "hasta", "desde"})
_FUNC_EN = frozenset({"the", "of", "and", "to", "in", "is", "are", "was", "were", "what", "which", "when", "where",
                      "who", "whom", "how", "does", "do", "did", "for", "with", "an", "on", "at", "by", "from", "this",
                      "that", "these", "those", "it", "its", "have", "our", "we", "my", "your", "be", "been", "there",
                      "their", "they", "into", "about", "after", "before", "than", "should", "would", "could", "will"})


def idioma(texto: str) -> str:
    """"es", "en" o "" (no se sabe) por sus palabras funcionales."""
    ws = WORD_RE.findall(fold(texto))
    es, en = sum(w in _FUNC_ES for w in ws), sum(w in _FUNC_EN for w in ws)
    return "es" if es > en else "en" if en > es else ""


def idioma_corpus(ctx: Ctx) -> str:
    """Idioma dominante de la memoria (documentos con palabras funcionales de cada idioma); "" si va mezclado."""
    if getattr(ctx, "_idioma", None) is None:
        ctx._idioma = ""
        if _vocab(ctx):
            todas = sorted(_FUNC_ES | _FUNC_EN)
            rows = ctx.conn.execute(f"SELECT term, doc FROM temp.docs_vocab WHERE term IN ({','.join('?' * len(todas))})",
                                    todas).fetchall()
            es = sum(d for t, d in rows if t in _FUNC_ES)
            en = sum(d for t, d in rows if t in _FUNC_EN)
            ctx._idioma = "es" if es > 0 and es >= 2 * en else "en" if en > 0 and en >= 2 * es else ""
    return ctx._idioma


def _cognado(ctx: Ctx, palabra: str) -> bool:
    """La memoria tiene una palabra con la misma raiz ("North" -> "norte", "Production" -> "produccion")."""
    f = fold(palabra)
    if len(f) < 5:
        return False
    raiz = f[:max(4, min(len(f) - 2, 6))]
    try:
        return ctx.conn.execute("SELECT 1 FROM docs_fts WHERE docs_fts MATCH ? LIMIT 1",
                                (fts_phrase(raiz, True),)).fetchone() is not None
    except sqlite3.OperationalError:
        return False


def _apellidos(query: str, ents: list[str]) -> set[str]:
    """Entidades que van justo detras de otra entidad en la consulta (el apellido de "Hugo Salcedo")."""
    folded = {fold(e): e for e in ents}
    words = list(re.finditer(r"[^\W\d_]+", query or ""))
    out = set()
    for a, b in zip(words, words[1:]):
        fa, fb = fold(a.group(0)), fold(b.group(0))
        if fa in folded and fb in folded and fa != fb and not query[a.end():b.start()].strip():
            out.add(folded[fb])
    return out


# Tipo de dato que la pregunta pide de forma explicita (espanol e ingles, sobre la consulta plegada). "cuando" y
# "when" solo al principio o tras desde/hasta/para: en mitad de la frase suelen ser conjuncion ("que hago cuando...").
# Primero las palabras interrogativas y despues los sustantivos: "desde cuando vale la tarifa" pide una fecha.
_PIDE_TIPO = (
    ("version", re.compile(r"\b(?:que|cual|which|what)\s+(?:version|release)\b")),
    ("fecha", re.compile(r"(?:^|[¿¡]|\b(?:desde|hasta|para|since|until)\s)\s*(?:cuando|when)\b|"
                         r"\b(?:que|what)\s+(?:dia|hora|mes|ano|day|time|month|year)\b")),
    ("cifra", re.compile(r"\bcuant[oa]s?\b(?!\s+(?:a|antes|mas|menos)\b)|\bhow (?:much|many)\b")),
    ("fecha", re.compile(r"\b(?:fecha|date)\b")),
    ("cifra", re.compile(r"\b(?:importe|precio|coste|costo|cuesta|cuestan|tarifa|price|cost|costs|amount|fee)\b")),
)
_NUM_EN = {"one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve",
           "twenty", "hundred", "thousand", "dozen", "half"}
_PALABRAS_CIFRA = set(NUM_PALABRAS) | _NUM_EN | {"un", "una", "medio", "media", "cien", "mil", "millon", "millones"}
_PALABRAS_FECHA = (set(MES_NUM) | set(DIA_NUM) | {d + "s" for d in DIA_NUM} | {
    "hoy", "manana", "ayer", "semana", "semanas", "mes", "meses", "ano", "anos", "trimestre", "quincena", "dia",
    "dias", "diario", "today", "tomorrow", "yesterday", "week", "weeks", "month", "months", "year", "years", "day",
    "days", "daily", "weekly", "monthly"})


def tipo_pedido(query: str) -> str:
    """"version", "cifra", "fecha" o "" segun lo que la pregunta pide explicitamente."""
    f = fold(query).strip()
    return next((t for t, rx in _PIDE_TIPO if rx.search(f)), "")


# Premisa desmentida: la consulta da por hecho algo (sin negarlo ella misma) y la frase del pasaje que habla de eso
# dice que no existe, se quito o ya no se hace. Marcas fijadas el 2026-12-09 solo con las baterias de desarrollo:
# "nunca" se retiro porque alli limita reglas ("nunca mas de 48 h") y no niega que algo exista.
_DESMIENTE_RE = re.compile(
    r"\b(?:no hay|ya no|no se (?:usa|hace|ofrece|imprime|traduce|cobra)|se elimin\w*|eliminad\w*|se quit\w*|"
    r"suprimid\w*|se suprim\w*|dej\w+ de|no existe\w*|cancelad\w*|se cancel\w*|no longer|removed|discontinued|"
    r"there is no|no (?:es|esta|son|estan) (?:disponible|vigente)\w*)\b")
# Fase B (2026-12-10, desarrollo): el servicio existe pero no funciona ("la ruta no sale los sabados"). Solo
# desmiente si la consulta usa ese mismo verbo: "a que hora abre ... y no sale ninguna ruta" no niega que abra.
_DESMIENTE_VERBO_RE = re.compile(r"\b(?:no|(?:does|do) not)\s+(sale|salen|abre|abren|funciona|funcionan|circula|"
                                 r"circulan|opera|operan|atiende|atienden|run|runs|open|opens|operate|operates)\b")
_CONSULTA_NIEGA_RE = re.compile(r"\b(?:no|ya no|nunca|sin|dej\w+ de|elimin\w*|quit\w*|not|no longer|never)\b")
# Ola 3 (idea 3): "sin" no niega ("el modo sin conexion" es un nombre), y "se retira" o "aplazado" desmienten.
_CONSULTA_NIEGA_V2_RE = re.compile(r"\b(?:no|ya no|nunca|dej\w+ de|elimin\w*|quit\w*|retir\w*|aplaz\w*|not|no longer|"
                                   r"never)\b")
_DESMIENTE_V2_RE = re.compile(r"\b(?:se retir\w*|retirad[oa]s?|se aplaz\w*|aplazad[oa]s?)\b")
_FRASE_RE = re.compile(r"(?<=[.!?;:|])\s+")


def premisa_desmentida(query: str, passage: str) -> str:
    """Frase del pasaje que niega lo que la consulta da por hecho (comparte con ella una palabra), o ""."""
    if not passage or (_CONSULTA_NIEGA_V2_RE if PREMISA_V2_ON else _CONSULTA_NIEGA_RE).search(fold(query)):
        return ""
    toks = tokenize_query(query)
    raices_q = {_stem(w) for w in WORD_RE.findall(fold(query))}
    for frase in _FRASE_RE.split(fold(passage)):
        niega = (_DESMIENTE_RE.search(frase) or (PREMISA_V2_ON and _DESMIENTE_V2_RE.search(frase))
                 or any(_stem(m.group(1)) in raices_q for m in _DESMIENTE_VERBO_RE.finditer(frase)))
        if niega and any(_unit_hits(frase, _query_terms([t], {})) for t in toks):
            return frase.strip()
    return _par_contradicho(query, passage)


def _par_contradicho(query: str, passage: str) -> str:
    """Frase del pasaje que da otro numero a la misma palabra que la consulta ("paquete de ocho" frente a "el paquete
    de cuatro sesiones"), sin que el pasaje tenga en ningun sitio el par pedido; o "". Fase B, 2026-12-10."""
    pares = pares_numero(query)
    f = fold(passage)
    if not pares or _tiene_par(f, pares):
        return ""
    num = "|".join(sorted(NUM_PALABRAS, key=len, reverse=True))
    for raiz, nums in pares:
        rx = re.compile(rf"\b{re.escape(raiz)}\w*\s+(?:(?:de|del)\s+)?(\d{{1,3}}|{num})\b")
        for frase in _FRASE_RE.split(f):
            m = rx.search(frase)
            if m and m.group(1) not in nums:
                return frase.strip()
    return ""


def cumple_tipo(texto: str, tipo: str) -> bool:
    """El texto contiene un dato del tipo pedido: version x.y, alguna cifra (o numero escrito) o algo de fecha."""
    if not tipo:
        return True
    f = fold(texto)
    if tipo == "version":
        return re.search(r"\d+\.\d+", f) is not None
    ws = set(WORD_RE.findall(f))
    if tipo == "cifra":
        return re.search(r"\d|[€$£%]", f) is not None or bool(ws & _PALABRAS_CIFRA)
    return re.search(r"\d", f) is not None or bool(ws & _PALABRAS_FECHA)


# Subtipos estrictos (Fase B, fijados el 2026-12-10 solo con las baterias de desarrollo): "a que hora" pide una
# hora de reloj y "cuanto cuesta" un importe. Un pasaje con otra cifra ("24 pares", "13:30 del 23") no contesta, ni
# siquiera con nota alta del reranker: se prueba otra seccion aceptada y, si ninguna lo trae, no se responde.
_PIDE_SUBTIPO = (
    ("hora", re.compile(r"\bque hora\b|\bwhat time\b")),
    ("importe", re.compile(r"\bcuant[oa]s? (?:cuesta\w*|cobra\w*|vale\w*|se paga\w*|paga\w*)\b|"
                           r"\b(?:precio|importe|tarifa|coste|costo|price|cost|fee)s?\b|\bhow much (?:does|do|is|are)\b")),
)
_NUM_RELOJ = "una|dos|tres|cuatro|cinco|seis|siete|ocho|nueve|diez|once|doce"
_CUMPLE_SUBTIPO = {
    "hora": re.compile(rf"\b\d{{1,2}}[:.h]\d{{2}}\b|\b\d{{1,2}} ?h\b|\b\d{{1,2}} ?(?:am|pm)\b|"
                       rf"\blas (?:\d{{1,2}}|{_NUM_RELOJ})\b|\bmediodia\b|\bmedianoche\b|\bnoon\b|\bmidnight\b"),
    "importe": re.compile(r"\d[\d.,]*\s*(?:€|eur\b|euros?\b|\$|usd\b|£|centimos?\b)|(?:€|\$|£)\s?\d|"
                          r"\b(?:importe|precio|tarifa|coste|total|price|cost)\w*\s*:?\s*\d|"
                          r"\bgratis\b|\bgratuit\w*|\bsin coste\b|\bfree\b|\bno (?:se )?cobra\b"),
}


# Ola 3 (idea 2): otros nombres de un importe, solo los que siempre son dinero (nomina, alquiler, fianza o multa
# pueden ser un banco, una gestoria o "dos mensualidades": la ablacion v1 perdio 3 aciertos con ellos) y solo si la
# pregunta pide la cantidad ("cuanto", "que sueldo", "cual es la cuota").
_IMPORTE_V2_NOMBRES = r"(?:sueldo|salario|cuota|honorario)s?"
_IMPORTE_V2 = re.compile(rf"\b(?:cuant[oa]s?|how much)\b.*\b{_IMPORTE_V2_NOMBRES}\b|"
                         rf"\b(?:que|cual(?:es)?(?: es| son)?(?: el| la| los| las)?)\s+{_IMPORTE_V2_NOMBRES}\b")


def subtipo_pedido(query: str) -> str:
    """"hora", "importe" o "" (ver _PIDE_SUBTIPO)."""
    f = fold(query)
    sub = next((t for t, rx in _PIDE_SUBTIPO if rx.search(f)), "")
    if (not sub and IMPORTE_V2_ON and _IMPORTE_V2.search(f) and tipo_pedido(query) not in ("fecha", "version")
            and not _QUIEN_RE.search(f)):
        sub = "importe"
    return sub


def cumple_subtipo(texto: str, sub: str) -> bool:
    return not sub or _CUMPLE_SUBTIPO[sub].search(fold(texto)) is not None


# Ola 3 (idea 2), unidad contada: "cuantos/cuantas/how many <nombre>" pide un numero de ese nombre. El pasaje debe
# traer un numero a 3 palabras o menos del nombre (o de su unidad); en una tabla basta el nombre en la cabecera y un
# numero en la fila. Fijado con dev y el estres; no se aplica si la consulta va en otro idioma que la memoria.
_CONTADO_RE = re.compile(r"\b(?:cuant[oa]s|how many)\s+([^\W\d_]{3,})")
_UNIDAD_FORMAS = {"dia": {"jornada", "d"}, "jornada": {"dia"}, "day": {"d"}, "hora": {"h"}, "hour": {"h"},
                  "minuto": {"min"}, "minute": {"min"}, "euro": {"eur"}, "metro": {"m2", "m"}, "kilometro": {"km"},
                  "kilo": {"kg"}}
_NUM_CONTADO = set(NUM_PALABRAS) | set(NUM_INGLES) | {"un", "una", "media", "medio", "dozen", "half", "a", "an",
                                                       "doble", "triple", "mil", "cien", "ciento"}


# Nombres genericos que el texto casi nunca repite ("cuantas personas" frente a "14 temporeros"): no se exigen.
_CONTADO_GENERICO = frozenset({"persona", "personas", "gente", "people", "person", "empleados", "trabajadores",
                               "miembros", "cosas", "elementos", "unidades", "veces", "times", "items"})


def unidad_pedida(ctx: Ctx | None, query: str) -> str:
    """Nombre contado que pide la consulta ("cuantos dias" -> "dias"), o "" (sin ella, generico o en otro idioma)."""
    if not UNIDAD_ON:
        return ""
    m = _CONTADO_RE.search(fold(query))
    if not m or m.group(1) in _CONTADO_GENERICO:
        return ""
    if ctx is not None:
        iq, ic = idioma(query), idioma_corpus(ctx)
        if iq and ic and iq != ic:
            return ""
    return m.group(1)


def cumple_unidad(texto: str, nombre: str) -> bool:
    if not nombre:
        return True
    def singular(w: str) -> str:
        return w[:-2] if len(w) > 5 and w.endswith("es") else w[:-1] if len(w) > 3 and w.endswith("s") else w

    raiz = singular(nombre)
    formas = {nombre, raiz, _stem(nombre)} | _UNIDAD_FORMAS.get(raiz, set())
    toks = WORD_RE.findall(fold(texto.replace("|", " | ")))

    def es_num(w: str) -> bool:
        return any(ch.isdigit() for ch in w) or w in _NUM_CONTADO

    for i, w in enumerate(toks):
        pegado = re.fullmatch(r"\d+(?:[.,]\d+)?([^\W\d_]+\d?)", w)
        if pegado:
            if pegado.group(1) in formas:
                return True  # "8h", "120m2"
        elif w in formas or singular(w) in formas or (len(nombre) >= 5 and w.startswith(nombre[:-1])):
            if any(es_num(x) for x in toks[max(0, i - 3):i] + toks[i + 1:i + 3]):
                return True
    if raiz in ("euro",) and _CUMPLE_SUBTIPO["importe"].search(fold(texto)):
        return True
    return "|" in texto and bool(formas & {singular(w) for w in toks}) and any(ch.isdigit() for ch in texto)


# Ola 3 (idea 2), persona: "quien/quienes/who" pide un nombre propio que no este en la consulta, o una organizacion o
# un cargo. Las palabras con mayuscula al principio de frase no cuentan.
_QUIEN_RE = re.compile(r"(?:^|[¿\s])(?:quien(?:es)?|who|whom)\b")
_ORG_RE = re.compile(r"\b(?:s\.?l\.?|s\.?a\.?|gestoria|empresa|equipo|asesoria|mutua|banco|proveedor|taller|clinica|"
                     r"departamento|servicio|responsable|coordinador\w*|direccion|director\w*|jefe|jefa|team|ltd|inc)\b")


def pide_persona(query: str) -> bool:
    return PERSONA_ON and _QUIEN_RE.search(fold(query)) is not None


def cumple_persona(texto: str, query: str) -> bool:
    qf = set(WORD_RE.findall(fold(query)))
    for mt in re.finditer(r"[^\W\d_]{3,}", texto):
        w = mt.group(0)
        antes = texto[:mt.start()].rstrip(" \t\"'«(*-")
        if w[0].isupper() and not w.isupper() and antes and antes[-1] not in ".?!:;\n›|" and fold(w) not in qf:
            return True
    return bool(_ORG_RE.search(fold(texto)))


CITA_MAX_CHARS = 160  # linea del destino que se anade a un pasaje que remite a otra nota o decision


# Cronologia: seccion con al menos CRONO_MIN lineas "AAAA-MM-DD: que paso" (historial de cambios). Una pregunta
# temporal se contesta con la entrada que toca por fecha, no por palabras: "antes de X" (la anterior a X), "dejamos
# de X" (la siguiente), "en junio de 2026" (la vigente ese mes) o "cuando ..." (la del cambio y la anterior).
CRONO_MIN = 3
_CRONO_RE = re.compile(r"^\s*(?:[-*+]\s+)?(\d{4})-(\d{2})-(\d{2})\s*:\s*(\S.*?)\s*$")
_CRONO_TITULO = re.compile(r"historial|cronolog|history|changelog|evolucion|cambios")
_ANTES_RE = re.compile(r"\b(?:antes de(?:l| la| las| los| que)?|before)\s+(.+)$")
_DESPUES_RE = re.compile(r"\b(?:dej\w+ de|despues de(?:l| la| las| los| que)?|tras|after|stopp?ed)\s+(.+)$")


def cronologia(body: str, cabecera: str) -> list[tuple[str, str]]:
    """Entradas (fecha, linea) de una cronologia ordenadas por fecha, o [] si la seccion no lo es. La nota debe
    presentarse como historial de cambios (titulo, descripcion o seccion): un registro de sucesos con fecha
    (lecciones, cierres) no dice que estaba vigente entre una entrada y la siguiente."""
    if not _CRONO_TITULO.search(fold(cabecera)):
        return []
    ents = sorted((f"{m[1]}-{m[2]}-{m[3]}", f"{m[1]}-{m[2]}-{m[3]}: {m[4]}")
                  for m in map(_CRONO_RE.match, (body or "").splitlines()) if m)
    return ents if len(ents) >= CRONO_MIN else []


def pasaje_cronologia(body: str, cabecera: str, query: str, terms: set[str], weights: dict[str, float] | None,
                      cal: dict, tipo: str) -> str | None:
    """Pasaje de una pregunta temporal sobre una cronologia (None si no es cronologia o la pregunta no es temporal)."""
    crono = cronologia(body, cabecera)
    if not crono:
        return None
    fq = fold(query)
    antes, despues = _ANTES_RE.search(fq), _DESPUES_RE.search(fq)

    def mejor(ts: set[str]) -> int | None:
        notas = [_weighted_hits(linea, ts, set(), weights) for _, linea in crono]
        k = max(range(len(crono)), key=lambda i: (notas[i], i))  # a igualdad, la entrada mas reciente
        return k if notas[k] > 0 else None

    if antes or despues:
        k = mejor(_query_terms(tokenize_query((antes or despues).group(1)), {}))
        if k is None:
            return None
        sel = [k - 1, k] if antes else [k, k + 1]
    elif cal["meses"]:
        anos = [int(a) for a in re.findall(r"\b((?:19|20)\d{2})\b", fq)]
        sel = []
        for mes in sorted(cal["meses"]):
            # Sin ano en la pregunta: el ano mas reciente de la cronologia en que ese mes ya tiene una entrada vigente.
            for ano in anos[:1] or range(int(crono[-1][0][:4]), int(crono[0][0][:4]) - 1, -1):
                vig = [i for i, (f, _) in enumerate(crono) if f <= f"{ano}-{mes:02d}-31"]
                if vig:
                    sel.append(vig[-1])
                    break
            else:
                return None
    elif tipo == "fecha":
        k = mejor(terms)
        if k is None:
            return None
        sel = [k - 1, k]
    else:
        return None
    sel = sorted({i for i in sel if 0 <= i < len(crono)})
    if len(sel) < (2 if antes or despues else 1):
        return None
    return " ".join(crono[i][1] for i in sel)


def _destino_cita(ctx: Ctx, ref: str, kind: str, terms: set[str], src: dict, tipo: str = "",
                  sub: str = "") -> tuple[dict | None, bool]:
    """Documento al que remite una cita del pasaje y si es la sucesora de una decision anulada: una decision por id
    (si esta sustituida, su sucesora vigente) o la seccion de la nota [[enlazada]] con mas terminos de la consulta.
    Con `tipo` (al puente le falta el dato pedido), primero las secciones que traen ese tipo de dato. Nunca la misma
    nota del pasaje."""
    if kind == "id":
        d = get_doc(ctx, ref.lower())[0]
        sucesora = d is not None and d["status"] in OVERTURNED_STATUSES
        if sucesora:
            d = get_doc(ctx, _overturned_successors(ctx).get(d["id"], "") or "")[0]
        ok = d is not None and d["file"] != src["file"] and d["status"] not in OVERTURNED_STATUSES
        return (d, sucesora) if ok else (None, False)
    ids = [i for i, f, t in ctx.conn.execute("SELECT id, file, title FROM docs WHERE kind != 'decision' ORDER BY file, ord")
           if f != src["file"] and ref in {_link_key(f), _link_key(t, path=False)}]
    secs = [d for d in (get_doc(ctx, i)[0] for i in ids) if d is not None and d["status"] not in OVERTURNED_STATUSES]
    def trae_tipo(d: dict) -> bool:
        cuerpo = re.sub(r"(?i)\bun[ao]?\b", " ", d["body"] or "")
        return bool(CITA_TIPO_ON and (tipo or sub)) and cumple_tipo(cuerpo, tipo) and cumple_subtipo(cuerpo, sub)

    return max(secs, key=lambda d: (trae_tipo(d), _unit_hits(f"{d['section']} {d['body']}", terms)), default=None), False


def seguir_cita(ctx: Ctx, c: dict, passage: str, query: str, terms: set[str],
                weights: dict[str, float] | None = None, tipo: str = "", sub: str = "") -> tuple[str, dict | None]:
    """Si el pasaje remite a otra decision o nota ("la tarifa vigente es la de dec-1e10", "ver [[protocolo]]"), anade
    la linea del destino que contesta. Un solo salto, solo con la cita en el propio pasaje y solo si al pasaje le
    falta el tipo de dato pedido o palabras de la consulta que el destino si tiene ("el proveedor es
    [[talleres-ubago]]" ya contesta). Si el dato pedido (cifra, hora, importe...) solo esta en el destino, el destino
    pasa a ser la fuente, con la nota como via: "pasaje › linea". Si no, la nota sigue de fuente: "pasaje › [id] linea"
    (si citaba una decision anulada, la fuente es su sucesora vigente o, si no trae el dato pedido, la nota con su aviso
    [REVISAR] y "› vigente [id] linea")."""
    refs = [(m.group(0), "id") for m in _IDLINK_RE.finditer(passage)]
    refs += [(_link_key(m.group(1).split("|", 1)[0].split("#", 1)[0]), "wiki") for m in _WIKI_RE.finditer(passage)]
    if not refs:
        return passage, None
    propio = _WIKI_RE.sub(" ", _IDLINK_RE.sub(" ", passage))
    # "un"/"una" son casi siempre articulos ("una cuenta"): aqui no cuentan como la cifra pedida.
    sin_tipo = bool(tipo or sub) and not (cumple_tipo(re.sub(r"(?i)\bun[ao]?\b", " ", propio), tipo)
                                          and cumple_subtipo(propio, sub))
    toks = {fold(t) for t in tokenize_query(query)} - _FUNC_ES - _FUNC_EN
    faltan = {t for t in toks if len(t) >= 3 and t not in _MARCAS_VIGENTE and not _unit_hits(propio, {t})}
    for ref, kind in refs:
        d, sucesora = _destino_cita(ctx, ref, kind, terms, c, tipo if sin_tipo else "", sub if sin_tipo else "")
        if d is None or not (sin_tipo or (faltan and _unit_hits(
                f"{d['title']} {d['description']} {d['section']} {d['body']}", faltan))):
            continue
        linea = extract_passage(d["body"], d["description"], terms, CITA_MAX_CHARS, query=query,
                                head=f"{d['title']} {d['section']}", weights=weights)
        if not linea:
            continue
        linea = _cut_words(linea, CITA_MAX_CHARS)
        if sin_tipo and cumple_tipo(linea, tipo) and cumple_subtipo(linea, sub):
            return f"{passage} › {linea}", d
        return f"{passage} › {'vigente ' if sucesora else ''}[{d['id']}] {linea}", None
    return passage, None


def salto_hermana(ctx: Ctx, c: dict, passage: str, query: str, terms: set[str], weights: dict[str, float] | None,
                  tipo: str, sub: str, ents: list[str]) -> tuple[str, dict | None]:
    """Multisalto en 2 pasos: al pasaje de la seccion c le falta una palabra de la consulta (el atributo pedido:
    "bultos" de "cuantos bultos lleva la Norte-2") y una seccion hermana de la misma nota la tiene y remite a otro
    documento ("el tope de bultos es el de dec-0a7d"). Se sigue esa cita (un solo salto mas) y vale solo si la linea
    del destino trae esa palabra y el tipo de dato pedido. Devuelve (pasaje unido, destino) o (pasaje, None)."""
    if c["kind"] == "decision" or not (tipo or sub):
        return passage, None
    propio = f"{c['title']} {c['section']} {passage}"
    toks = {fold(t) for t in tokenize_query(query)} - _FUNC_ES - _FUNC_EN - _MARCAS_VIGENTE - _INTERROGATIVOS
    faltan = {t for t in toks if len(t) >= 4 and t not in ents and not _unit_hits(propio, {t})}
    if not faltan:
        return passage, None
    filas = ctx.conn.execute("SELECT id FROM docs WHERE file = ? AND id != ? ORDER BY ord", (c["file"], c["id"])).fetchall()
    for (hid,) in filas:
        h = get_doc(ctx, hid)[0]
        if h is None or not (_IDLINK_RE.search(h["body"] or "") or _WIKI_RE.search(h["body"] or "")):
            continue
        clave = {t for t in faltan if _unit_hits(f"{h['section']} {h['body']}", {t})}
        if not clave:
            continue
        p_h = extract_passage(h["body"], h["description"], terms, CITA_MAX_CHARS, query=query,
                              head=f"{h['title']} {h['section']}", weights=weights)
        if not p_h or not _unit_hits(p_h, clave):
            continue
        refs = [(m.group(0), "id") for m in _IDLINK_RE.finditer(p_h)]
        refs += [(_link_key(m.group(1).split("|", 1)[0].split("#", 1)[0]), "wiki") for m in _WIKI_RE.finditer(p_h)]
        for ref, kind in refs:
            d = _destino_cita(ctx, ref, kind, terms, h, tipo, sub)[0]
            if d is None or d["file"] == c["file"]:
                continue
            linea = extract_passage(d["body"], d["description"], terms, CITA_MAX_CHARS, query=query,
                                    head=f"{d['title']} {d['section']}", weights=weights)
            if (linea and _unit_hits(linea, clave) and cumple_tipo(_IDLINK_RE.sub(" ", linea), tipo)
                    and cumple_subtipo(linea, sub)):
                linea = _cut_words(linea, CITA_MAX_CHARS)
                return _cut_words(f"{passage} › {_cut_words(p_h, CITA_MAX_CHARS)} › {linea}", ASK_HARD_CAP), d
    return passage, None


LISTADO_BLOQUES = 8  # bloques de otras secciones o notas que anade un listado repartido como mucho


def pide_bloques(query: str, ids: list[dict]) -> bool:
    """Listado repartido: pide varios elementos y no nombra un codigo concreto ("cuantos puntos tiene BRZ-1531" pide
    una cifra de una ficha). "Cuantos" solo cuenta si tambien pide cuales son."""
    fq = fold(query or "")
    return (not ids and pide_listado(query)
            and (not re.search(r"\bcuant[oa]s\b|\bhow many\b", fq) or re.search(r"\bcuales\b|\bwhich\b", fq)))


def _cabecera_bloque(d: dict) -> str:
    """Nombre de la seccion o, en la inicial de una nota, su descripcion (el titulo es el nombre del archivo)."""
    return d["section"] if d["section"] and d["section"] != d["title"] else (d["description"] or d["title"])


def agregar_bloques(ctx: Ctx, top: dict, passage: str, query: str) -> str:
    """Listado repartido ("que buques pasaron por dique seco en 2026", "que cursos tiene pendientes X"): si el pasaje
    es una linea "etiqueta: valor", se anaden las lineas con la misma etiqueta y las mismas palabras de la consulta de
    otras secciones u otras notas del mismo tipo, cada una con el nombre de su seccion (y la condicion numerica de la
    consulta, si la hay). Sin una etiqueta comun o sin dos palabras de la consulta en la linea no se agrega nada."""
    if "|" in passage or top["kind"] != "nota":
        return passage  # solo notas: entre decisiones, una etiqueta comun ("Decision:") no dice que sea la misma lista
    # La frase "etiqueta: valor" del pasaje con al menos dos palabras de la consulta.
    cond = condicion_listado(query)
    for frase in _SENT_SPLIT.split(passage) + [passage]:
        m = _PAR_RE.match(frase)
        m = m if m and ". " not in m.group(1) else None  # una etiqueta no lleva dentro el final de otra frase
        # El numero de la condicion ("por debajo de 10") no es una palabra que deban repetir los demas bloques.
        toks = [t for t in tokenize_query(query) if _unit_hits(frase, _query_terms([t], ctx.syn))
                and not (cond and t.isdigit())] if m else []
        if len(toks) >= 2:
            break
    else:
        return passage
    etiqueta = fold(m.group(1)).strip()
    firma = [_query_terms([t], ctx.syn) for t in toks]
    bloques: list[str] = []
    vistos = {top["id"]}
    for d in _run_fts(ctx, build_fts_query(toks, "AND"), 120, False, {}):
        if d["id"] in vistos or d["kind"] != top["kind"]:
            continue
        vistos.add(d["id"])
        frases = [f.strip() for ln in (d["body"] or "").splitlines()
                  for f in _SENT_SPLIT.split(re.sub(r"^\s*(?:[-*+]|\d+[.)])\s+", "", ln))]
        for ln in frases:
            mm = _PAR_RE.match(ln)
            if (mm and fold(mm.group(1)).strip() == etiqueta and all(_unit_hits(ln, f) for f in firma)
                    and (cond is None or _cumple_condicion(mm.group(2), cond))):
                bloques.append(f"{_cabecera_bloque(d)}: {ln}")
                break
    if not bloques:
        return passage
    cab = _cabecera_bloque(top)
    text = passage if fold(cab) in fold(passage) else f"{cab}: {passage}"
    for b in sorted(bloques)[:LISTADO_BLOQUES]:
        if len(text) + 3 + len(b) > LISTADO_MAX_CHARS:
            break
        text = f"{text} · {b}"
    return text


LISTA_LIMIT = 10  # idea 12: documentos que mira el modo lista
LISTA_BLOQUES = 8
LISTA_MAX_CHARS = 1200


def _bloques_lista(top: dict, passage: str, pool: list[dict], pasaje_de) -> str:
    """Idea 12 (modo lista explicito): al pasaje del primero se anade un bloque por seccion del pool ancho (aceptados,
    reservas y zona gris, sin repetir seccion ni linea), cada uno con el nombre de su seccion o nota y su linea, si
    pasa los mismos filtros. Los elementos de un listado repartido viven en secciones de la misma nota o de otras."""
    vistos = {top.get("id")}
    text = passage
    n = 0
    for c in pool:
        if n >= LISTA_BLOQUES:
            break
        if c is top or c.get("id") in vistos:
            continue
        vistos.add(c.get("id"))
        p = pasaje_de(c)
        if not p or p in text:
            continue
        b = f"{_cabecera_bloque(c)}: {p}"
        if len(text) + 3 + len(b) > LISTA_MAX_CHARS:
            break
        text = f"{text} · {b}"
        n += 1
    return text


def _ask_pick(ctx: Ctx, query: str, limit: int, max_chars: int, guard: list[str] | None = None,
              lista: bool = False) -> dict:
    """Una consulta de `ask`: busqueda y pasaje del primer candidato valido. `guard` son las entidades de la
    pregunta original: una reformulacion no puede contestar con un pasaje que las pierda."""
    # Erratas: una palabra que no sale nunca en la memoria y esta a 1-2 letras de una que si sale. Solo cambia la
    # capa lexica y las palabras con que se elige el pasaje; los modelos leen la consulta original.
    erratas = corregir_erratas(ctx, query)
    # Antes de la busqueda: si la consulta nombra algo que la memoria no menciona nunca, se abstiene
    # en milisegundos sin cargar los modelos semanticos.
    ausentes = _nombres_ausentes(ctx, query)
    # Consulta en otro idioma que la memoria ("North" frente a "Norte"): una palabra con mayuscula que no sale puede
    # ser una traduccion. Si la memoria tiene su misma raiz, cuenta como presente; si no, no se abstiene de
    # entrada, pero solo vale una respuesta con nota alta del reranker. Sin reranker, se abstiene como siempre.
    blandos: list[str] = []
    if ausentes:
        iq, ic = idioma(query), idioma_corpus(ctx)
        if iq and ic and iq != ic:
            blandos = [w for w in ausentes if not _cognado(ctx, w)]
            ausentes = []
            if blandos and get_reranker_ctx(ctx.cfg) is None:
                ausentes, blandos = blandos, []
    toks = tokenize_query(query)
    mayus = _mayusculas(query)
    # Si la consulta nombra una entidad (nombre propio del corpus), el pasaje debe unirla con otra
    # palabra de la consulta: "furgoneta de Popescu" no se contesta con la furgoneta de otro. Si el usuario la
    # escribe con mayuscula, basta que el corpus la escriba asi una vez (y nunca en minuscula).
    ents = ([t for t in toks if _es_entidad(ctx, t, 1 if fold(t) in mayus else 2)]
            if len(toks) >= 2 and not ausentes else [])
    # Nombre y apellido seguidos ("Hugo Salcedo"): basta el nombre; el apellido no se exige.
    apellidos = _apellidos(query, ents)
    exigidas = [e for e in ents if e not in apellidos]
    if ausentes:
        res = {"results": [], "cands": [], "meta": {"capa": "ninguna", "tokens": len(toks),
                                                    "abstencion": f"la memoria no menciona nunca '{', '.join(ausentes)}'"}}
    else:
        res = search_ctx(ctx, query, limit, erratas=erratas)
    meta = res["meta"]
    if erratas:
        meta["erratas"] = erratas
    rer_alto = (get_reranker_ctx(ctx.cfg) or {}).get("high", float("inf")) if blandos else None
    top, passage = None, ""
    gris_cands = meta.get("_gris") or []
    gris: list[tuple[dict, str]] = []
    focos: dict[int, str] = {}  # solo con TRAZA: linea que eligio el reranker por candidato
    if res["cands"] or gris_cands:
        # Una "errata" con la misma raiz es una flexion ("llego" -> "llega"): la raiz ya casa con ella, y sumarla
        # aparte contaria dos veces el mismo verbo al elegir la linea.
        terms = _query_terms(toks + [v for k, v in erratas.items() if _stem(fold(k)) != _stem(fold(v))], ctx.syn)
        sem_on = str(meta.get("semantica") or "")
        sem = get_semantic_ctx(ctx.cfg) if sem_on and not sem_on.startswith(("no ", "sin ", "error")) else None
        # Las palabras del nombre ("Banco" de "Banco Ardatz") no cuentan como el resto de la consulta.
        resto = _query_terms([t for t in toks if t not in ents and fold(t) not in mayus], ctx.syn)
        must = _query_terms(exigidas, ctx.syn) if exigidas else None
        weights = term_weights(ctx, terms)
        ids = res.get("ids") or []
        cal = calificadores(query)
        tipo = tipo_pedido(query)
        sub = subtipo_pedido(query)
        uni = unidad_pedida(ctx, query)
        persona = pide_persona(query)
        contenedor = _entidades_contenedor(ctx, exigidas + list(guard or []))

        def tiene(e: str, con_titulo: str, sin_titulo: str) -> bool:
            return _unit_hits(sin_titulo if e in contenedor else con_titulo, _query_terms([e], ctx.syn)) > 0

        def pasaje(c: dict, chars: int, sem_c=sem, solo: str = "", ventana: int = 0,
                   laxo: bool = False) -> tuple[str | None, str, bool]:
            """(pasaje que pasa los filtros de entidad y calificadores, o None; calificador que falta; si falta en
            el pasaje y no ya en la seccion entera). `solo`: trozo del que debe salir la frase (zona gris). `laxo`
            (solo zona gris): basta que el pasaje nombre la entidad, aunque no repita otra palabra de la consulta."""
            # Descarte barato con el documento entero: si ni la seccion tiene el nombre o el calificador, su
            # pasaje tampoco (y no se gasta en extraerlo). Un destino de enlace cuenta con el texto de su puente.
            via = c.get("via_texto", "")
            sin_tit = f"{c['section']} {c['description']} {c['body']} {via}"
            entero = f"{c['title']} {sin_tit}"
            if not all(tiene(e, entero, sin_tit) for e in exigidas + list(guard or [])):
                return None, "", False
            # Pregunta temporal sobre una cronologia: el mes pedido lo cubre la entrada vigente ese mes.
            crono = (pasaje_cronologia(c["body"], f"{c['title']} {c['description']} {c['section']}", query, terms,
                                       weights, cal, tipo)
                     if CRONO_ON and not solo and c["kind"] != "decision" else None)
            cal_c = {**cal, "meses": set()} if crono else cal
            falta_c = falta_calificador(fold(f"{entero} {c['file']}"), cal_c, ids)
            if falta_c:
                return None, falta_c, False
            # Con entidad, el pasaje sale de su mencion real aunque este al final de una seccion larga.
            foco = solo or (_foco_reranker(ctx, c, query, terms) if sem_c is not None and not c.get("vigente_linea")
                            else "")
            must_c = must
            if ENTIDAD_TITULO_ON and must and exigidas:
                # Idea 7: si la entidad ya esta en el titulo de la seccion, toda la seccion trata de ella; la linea
                # que la repite ("Terminal X de Huelva...") no gana por eso a la que trae el dato.
                cab_ws = word_set(f"{c['title']} {c['section']}")
                cab_ws |= {_stem(w) for w in cab_ws}
                if all(fold(e) in cab_ws or _stem(fold(e)) in cab_ws for e in exigidas):
                    must_c = None
            p = extract_passage(c["body"], c["description"], terms, chars, query=query, sem=sem_c,
                                head=f"{c['title']} {c['section']}", must=must_c, weights=weights,
                                exactos=[i["rx"] for i in ids],
                                seccion=c["section"] if c["kind"] != "decision" and c["section"] != c["title"] else "",
                                foco=foco, solo_foco=bool(solo), ventana=ventana)
            if TRAZA:
                focos[id(c)] = foco
            if c.get("vigente_linea"):
                p = _cut_words(c["vigente_linea"], chars)  # la linea del estado que el reranker eligio
            if crono:
                p = _cut_words(crono, ASK_HARD_CAP)
            if p is None:
                return None, "", False  # la fila tiene la columna pedida vacia
            text_sin = f"{c['section']} {p} {via}"
            text = f"{c['title']} {text_sin}"
            if not ((not ents or (all(tiene(e, text, text_sin) for e in exigidas)
                                  and (laxo or not resto or crono or _unit_hits(text, resto) > 0)))
                    and all(tiene(e, text, text_sin) for e in guard or [])):
                return None, "", False
            # Calificadores explicitos de la pregunta (dia, mes, codigo, version): el pasaje debe cubrirlos.
            falta_c = falta_calificador(fold(f"{text} {c['file']}"), cal_c, ids)
            return (None, falta_c, True) if falta_c else (p, "", False)

        def ventanas(cs: list[dict], n: int, fuera: set[str], laxos: list[dict] = ()) -> list[tuple[dict, str]]:
            """Hasta `n` candidatos, en su orden, con su micro-ventana. La frase sale del trozo que puntuo el reranker
            (rer_text); un empate dentro de ese trozo (parafrasis sin palabras comunes) lo decide la similitud. Los de
            `laxos` (2C, aceptados por el reranker) solo tienen que nombrar la entidad."""
            out: list[tuple[dict, str]] = []
            vistos = set(fuera)
            for c in cs:
                if len(out) >= n:
                    break
                if c["id"] in vistos:
                    continue
                vistos.add(c["id"])
                p = pasaje(c, ZONA_GRIS_CHARS, solo=c.get("rer_text", ""), ventana=ZONA_GRIS_VENTANA,
                           laxo=any(c is a for a in laxos))[0]
                if p is not None and cumple_tipo(p, tipo) and cumple_subtipo(p, sub):
                    out.append((c, _cut_words(p, ZONA_GRIS_VENTANA)))  # tope estricto
            return out

        falta, sin_tipo = "", False
        for k, primera in enumerate(res["cands"]):
            # Si la seccion que representa a la nota no pasa la validacion, se prueban sus reservas (otras
            # secciones aceptadas de la misma nota) antes de pasar al siguiente documento.
            secciones = [primera] + primera.get("reservas", [])
            if LISTADO_RESERVA_ON and len(secciones) > 1 and pide_listado(query):
                # Listado con condicion sobre una columna: primero la seccion de la nota cuya tabla la cumple
                # (la tabla de clientes, no la introduccion que solo nombra la clausula).
                secciones.sort(key=lambda x: not tabla_filtrable(x["body"], query, terms))
            for c in secciones:
                if blandos and c.get("score_sem", float("-inf")) < rer_alto:
                    continue  # consulta en otro idioma con un nombre que la memoria no tiene: solo vale nota alta
                p, falta_c, tardio = pasaje(c, max_chars)
                if falta_c or tardio:
                    falta = falta_c if tardio else (falta or falta_c)
                if p is None:
                    continue
                propio = p
                p, destino = seguir_cita(ctx, c, p, query, terms, weights, tipo, sub)
                if SALTO_HERMANA_ON and destino is None and not c.get("vigente_linea"):
                    p, destino = salto_hermana(ctx, c, p, query, terms, weights, tipo, sub, exigidas)
                # Las ids citadas (dec-35a1, [not-5b9d]) no son una cifra del dato pedido.
                p_dato = _IDLINK_RE.sub(" ", p)
                if not c.get("firme") and "rer_text" not in c and exigidas:
                    c["firme"] = True  # sin reranker, la entidad nombrada esta en el pasaje: evidencia exacta
                # Aceptado solo por nota media + salto (zona gris) o sin evidencia: debe traer el tipo de dato.
                # Listado de varias filas de una tabla: lo pedido son las filas ("que proveedores tienen tarifa
                # especial"), no el tipo de dato que sugiere una palabra de la consulta (tarifa -> importe).
                filas_listado = LISTADO_TIPO_ON and pide_listado(query) and p.count("| |") >= 2
                # Idea 3: si el pasaje desmiente la premisa, vale aunque no traiga el tipo de dato (ask_ctx lo
                # convierte en [PREMISA DESMENTIDA]).
                desmiente = PREMISA_V2_ON and bool(premisa_desmentida(query, propio))
                if not desmiente and not c.get("firme") and not cumple_tipo(p_dato, tipo) and not filas_listado:
                    sin_tipo = True
                    continue
                # Zona gris con una fila que solo nombra al sujeto: el atributo pedido no esta en la tabla.
                # Hora o importe: ni con nota alta vale otra cifra (salvo que el pasaje desmienta la premisa).
                if (not desmiente and not cumple_subtipo(p_dato, sub) and not premisa_desmentida(query, propio)
                        and not filas_listado):
                    sin_tipo = True
                    continue
                # Idea 2: unidad contada y persona, igual de estrictos que el subtipo.
                if (not desmiente and not filas_listado
                        and not (cumple_unidad(p_dato, uni) and (not persona or cumple_persona(p_dato, query)))):
                    sin_tipo = True
                    continue
                if HABLANTE_ON and not desmiente and otro_hablante(ctx, c, query, p_dato):
                    continue
                if FIRME_DOBLE_ON and c.get("atajo_firme"):
                    # Idea 6: un atajo (evidencia exacta o camino de codigo) da FIRME solo si el pasaje trae el tipo
                    # pedido y el reranker le da al menos nota media; la linea vigente, solo con nota alta.
                    if not (not c.get("vigente") and c.get("score_sem", float("-inf")) >= c.get("atajo_mid", float("inf"))
                            and cumple_tipo(p_dato, tipo) and cumple_subtipo(p_dato, sub)
                            and cumple_unidad(p_dato, uni) and (not persona or cumple_persona(p_dato, query))):
                        c["firme"] = False
                if LISTADO_BLOQUES_ON and destino is None and pide_bloques(query, ids):
                    p = agregar_bloques(ctx, c, p, query)
                top, passage = c, p
                if destino is not None:
                    # El dato esta en lo citado: pasa a ser la fuente, con la nota que lo cita como via.
                    top = {**destino, "via": c["id"], "cita": True, "pasaje_puente": propio,
                           **{x: c[x] for x in ("firme", "score_sem", "rer_text") if x in c}}
                break
            if top is not None:
                if top is not primera:
                    # La reserva (o lo citado) ocupa el puesto de su nota en la lista de resultados.
                    res["results"] = [r for j, r in enumerate(res["results"]) if j == k or r["id"] != top["id"]]
                    res["cands"] = [x for j, x in enumerate(res["cands"]) if j == k or x["id"] != top["id"]]
                    k = next(j for j, x in enumerate(res["cands"]) if x is primera)
                    res["cands"][k] = top
                    res["results"][k] = _result_from(ctx, top, [fold(t) for t in toks],
                                                     top.get("score_sem", top.get("_rank", 0.0)))
                    if not top.get("cita"):
                        meta["reserva"] = primera["id"]
                break
        pool_lista = ([x for q in res["cands"] for x in [q] + q.get("reservas", [])] + gris_cands) if lista else []
        if lista and top is None and not blandos:
            # Listado pedido de forma explicita y nada aceptado: si dos o mas candidatos del pool pasan los filtros,
            # la lista sale de ellos en banda VERIFICA (el agente comprueba cada elemento).
            elegidos = []
            for c in pool_lista:
                p_c = pasaje(c, ZONA_GRIS_CHARS)[0]
                if p_c:
                    elegidos.append((c, p_c))
                if len(elegidos) >= 2:
                    break
            if len(elegidos) >= 2:
                top, passage = elegidos[0]
                top["firme"] = False
                res["cands"] = [top] + [x for x in res["cands"] if x is not top]
                res["results"] = [_result_from(ctx, top, [fold(t) for t in toks], top.get("score_sem", 0.0))] + [
                    r for r in res["results"] if r["id"] != top["id"]]
                meta.pop("abstencion", None)
        if lista and top is not None:
            passage = _bloques_lista(top, passage, pool_lista, lambda c: pasaje(c, ZONA_GRIS_CHARS)[0])
        if top is not None and _en_cuarentena(ctx, top):
            # F43: lo que esta en cuarentena nunca sale FIRME (ni por codigo, evidencia exacta, linea vigente o nota
            # alta): pasa a VERIFICA, con sus alternativas y el motivo en las marcas.
            top["firme"] = False
            meta["cuarentena"] = top["id"]
        if top is None:
            if res["cands"] and blandos and not any(c.get("score_sem", float("-inf")) >= rer_alto for c in res["cands"]):
                meta["abstencion"] = f"la memoria no menciona '{', '.join(blandos)}' (consulta en otro idioma, sin nota alta)"
            elif res["cands"]:
                meta["abstencion"] = (f"ningun pasaje menciona '{falta}'" if falta else
                                      f"ningun pasaje trae el dato pedido ({sub or tipo})" if sin_tipo else
                                      f"ningun pasaje une '{', '.join(ents or guard or [])}' con el resto de la consulta")
            # Zona gris: los rechazados por poco que pasan los mismos filtros (y traen el tipo de dato pedido).
            # 2C: si la consulta nombra una entidad y el reranker acepto un pasaje que la nombra pero no repite otra
            # palabra de la consulta ("trabaja" frente a "entro"), ese pasaje va el primero a la zona gris. A los
            # rechazados por el reranker se les sigue exigiendo todo.
            laxo = GRIS_ENTIDAD and bool(ents) and not falta and not sin_tipo and not blandos
            aceptados = [x for q in res["cands"] for x in [q] + q.get("reservas", [])] if laxo else []
            gris = ventanas(aceptados + gris_cands, max(ZONA_GRIS_MAX, ZONA_GRIS_MEDIR), set(), aceptados)
        elif not top.get("firme"):
            # [VERIFICA]: las alternativas siguientes del reranker (aceptadas, reservas y rechazadas por poco), en su
            # orden, con su micro-ventana. La respuesta no cambia; solo se ensenan aparte.
            pool = [x for c in res["cands"] for x in [c] + c.get("reservas", [])] + gris_cands
            pool = sorted((c for c in pool if "score_sem" in c), key=lambda c: -c["score_sem"])
            gris = ventanas(pool, VERIFICA_ALTERNATIVAS, {top["id"], top.get("via") or ""})
    return {"query": query, "res": res, "meta": meta, "top": top, "passage": passage,
            "ausentes": ausentes, "exigidas": exigidas, "gris": gris, "focos": focos}


def _hablantes(ctx: Ctx, file: str) -> set[str]:
    """Hablantes de una nota de conversacion: la ultima palabra del titulo de casi todas sus secciones, de 2 a 4
    valores distintos y cada uno al menos 2 veces ("D3:5 Caroline"). Vacio si la nota no es una conversacion."""
    secs = [r[0] or "" for r in ctx.conn.execute("SELECT section FROM docs WHERE file = ?", (file,))]
    if len(secs) < CONVERSACION_MIN_TURNOS:
        return set()
    fin = [m.group(1) for m in (re.search(r"\s([A-Z][^\W\d_]+)$", s) for s in secs) if m]
    cuenta = collections.Counter(fin)
    if len(fin) < 0.8 * len(secs) or not 2 <= len(cuenta) <= 4 or min(cuenta.values()) < 2:
        return set()
    return set(cuenta)


def otro_hablante(ctx: Ctx, c: dict, query: str, texto: str) -> bool:
    """Idea 19: la consulta nombra a un solo hablante de la conversacion y el turno es de otro que no lo nombra."""
    if c.get("kind") != "nota":
        return False
    hab = _hablantes(ctx, c["file"])
    if not hab:
        return False
    qw = word_set(query)
    nombrados = [h for h in hab if fold(h) in qw]
    m = re.search(r"\s([A-Z][^\W\d_]+)$", c.get("section") or "")
    return (len(nombrados) == 1 and m is not None and m.group(1) in hab and m.group(1) != nombrados[0]
            and fold(nombrados[0]) not in word_set(texto))


def _alt_por_media(ctx: Ctx, picks: list[dict]) -> dict | None:
    """Respuesta de una reformulacion solo si su documento pasa el umbral de siempre con la nota media de todas
    las formulaciones, la original incluida: un intento suelto que roza el umbral por azar no basta."""
    rer = get_reranker_ctx(ctx.cfg)
    mejor, mejor_nota = None, float("-inf")
    for p in picks[1:]:
        top = p["top"]
        if top is None:
            continue
        if rer is None or "rer_text" not in top:
            # Sin reranker (o por la via de identificadores exactos) no hay nota que promediar: vale la cascada.
            return p
        notas, saltos = [], []
        for q in picks:
            r = q["meta"].get("_rer")
            if r is None:
                continue  # formulacion que se abstuvo antes de puntuar (nombra algo ausente)
            if top["id"] in r["notas"]:
                logit, salto = r["notas"][top["id"]]
            else:
                logit = rerank_pairs(rer, [(q["query"], top["rer_text"])])[0]
                salto = logit - r["med"]
            notas.append(logit)
            saltos.append(salto)
        nota, salto = sum(notas) / len(notas), sum(saltos) / len(saltos)
        if rerank_accepts(rer, nota, salto) and nota > mejor_nota:
            mejor, mejor_nota = p, nota
    return mejor


def _texto_zona_gris(cands: list[dict]) -> str:
    """Aviso y una linea por candidato ("" sin candidatos): lo que el agente verifica. Cada linea lleva las mismas
    marcas que una respuesta ([ANULADA->...], [REVISAR:...]): un valor antiguo no se confunde con el vigente."""
    if not cands:
        return ""
    if GRIS_COMPACTA_ON:
        # Idea 9: aviso corto (la instruccion va una vez en seccion-memoria.md y en la herramienta MCP) y los
        # candidatos de la misma nota bajo un solo titulo, en el orden del primero de cada nota.
        grupos: dict[tuple, list[dict]] = {}
        for z in cands:
            grupos.setdefault((z.get("file") or z["id"], z["title"]), []).append(z)
        lineas = [ZONA_GRIS_AVISO_CORTO]
        for i, ((_, titulo), zs) in enumerate(grupos.items(), 1):
            if len(zs) == 1:
                z = zs[0]
                sec = f" › {z['section']}" if z["section"] and z["section"] != z["title"] else ""
                lineas.append(f"{i}. [{z['id']}] {titulo}{sec}{z.get('marcas', '')}: {z['pasaje']}")
                continue
            lineas.append(f"{i}. {titulo}")
            for z in zs:
                sec = f" {z['section']}" if z["section"] and z["section"] != z["title"] else ""
                lineas.append(f"   [{z['id']}]{sec}{z.get('marcas', '')}: {z['pasaje']}")
        return "\n".join(lineas)
    return "\n".join([ZONA_GRIS_AVISO] + [
        f"{i}. [{z['id']}] {z['title']}" + (f" › {z['section']}" if z["section"] and z["section"] != z["title"]
                                           else "") + z.get("marcas", "") + f": {z['pasaje']}"
        for i, z in enumerate(cands, 1)])


def ask(root: Path, query: str, limit: int = 3, max_chars: int = ASK_MAX_CHARS, alts: list[str] | None = None,
        lista: bool = False) -> dict:
    """Flujo real de `mem.py ask`: una busqueda y el pasaje del primer resultado. `alts` son reformulaciones de la
    misma pregunta (--alt): solo se prueban si la original se abstiene, con el mismo umbral y sin perder sus
    entidades; si la original nombra algo que la memoria no tiene, no se prueban. `lista` (--lista): listado
    repartido en varias notas, con un bloque por archivo."""
    t0 = time.perf_counter()
    if os.environ.get("MEM_SOLO_LECTURA") == "1" and index_path(root.resolve()).exists():
        # ask-todos: lee el indice tal cual, sin reindexar (ni escribir ni gastar el plazo del federado).
        with Ctx(root, index=False) as ctx:
            out = ask_ctx(ctx, query, limit, max_chars, alts, lista=lista)
    else:
        out = _ejecutar_con_indice_sano(root, lambda ctx: ask_ctx(ctx, query, limit, max_chars, alts, lista=lista))
    log_query(root, "ask", query, len(out["ids"]), (time.perf_counter() - t0) * 1000.0, out["meta"]["capa"])
    return out


def ask_ctx(ctx: Ctx, query: str, limit: int = 3, max_chars: int = ASK_MAX_CHARS, alts: list[str] | None = None,
            lista: bool = False, cache: bool = False) -> dict:
    """`ask` sobre un contexto ya abierto, sin registro de consultas (lo reutiliza el MCP). `cache` (procesos largos,
    como el MCP): la misma consulta sobre la misma memoria sale de la cache de respuestas."""
    lista = bool(lista) and LISTA_ON
    clave = _clave_respuesta(ctx, query, limit, max_chars, alts, lista) if cache else None
    if clave is not None and clave in _CACHE_RESPUESTAS:
        t, guardada = _CACHE_RESPUESTAS[clave]
        if time.monotonic() - t <= CACHE_RESPUESTAS_TTL:
            _CACHE_RESPUESTAS.move_to_end(clave)
            return copy.deepcopy(guardada)
        del _CACHE_RESPUESTAS[clave]
    out = _ask_ctx(ctx, query, limit, max_chars, alts, lista)
    if clave is not None and not out["meta"].get("semantica_error") and out["meta"].get("semantica") != "error":
        _CACHE_RESPUESTAS[clave] = (time.monotonic(), copy.deepcopy(out))
        while len(_CACHE_RESPUESTAS) > CACHE_RESPUESTAS_MAX:
            _CACHE_RESPUESTAS.popitem(last=False)
    return out


_CACHE_RESPUESTAS: "collections.OrderedDict" = collections.OrderedDict()


def _clave_respuesta(ctx: Ctx, query: str, limit: int, max_chars: int, alts, lista: bool):
    """Idea 14: la respuesta solo depende del contenido indexado (huella de los archivos y de meta), de la fecha
    (marcas de caducidad), de la configuracion y de los argumentos. Sin TRAZA (anade datos de medida a meta). Las
    marcas de git ([REVISAR] por commits nuevos) pueden cambiar sin tocar la memoria: por eso el plazo de
    CACHE_RESPUESTAS_TTL segundos."""
    if not CACHE_ON or TRAZA:
        return None
    try:
        filas = ctx.conn.execute("SELECT path, mtime_ns, size, sha256 FROM files ORDER BY path").fetchall()
        filas += ctx.conn.execute("SELECT key, value, '', '' FROM meta ORDER BY key").fetchall()
    except sqlite3.Error:
        return None
    huella = hashlib.sha1("|".join(":".join(map(str, f)) for f in filas).encode("utf-8")).hexdigest()
    cfg = json.dumps(ctx.cfg, sort_keys=True, default=str) if isinstance(ctx.cfg, dict) else repr(ctx.cfg)
    entorno = tuple(os.environ.get(k, "") for k in ("MEM_NO_SEMANTIC", "MEM_CONFORMAL", "MEM_SEMANTIC_MODEL",
                                                    "MEM_RERANK_MODEL"))
    return (str(getattr(ctx, "db_path", "")), huella, time.strftime("%Y-%m-%d"), cfg, entorno, query, limit, max_chars,
            tuple(alts or ()), bool(lista))


def _ask_ctx(ctx: Ctx, query: str, limit: int, max_chars: int, alts: list[str] | None, lista: bool) -> dict:
    # Pregunta registrada como refutada (`Premisa falsa:` + `Corrección:`): manda en todas las vias (CLI, MCP,
    # federado, benchmarks) y no carga modelos.
    pre = premisa_registrada(ctx, query)
    if pre is not None and pre["id"] in ids_en_cuarentena(ctx):
        pre = None  # F43: una correccion en cuarentena no desmiente con autoridad; sigue el flujo normal (VERIFICA)
    if pre is not None:
        meta = {"capa": "premisa", "tokens": len(tokenize_query(query)),
                "abstencion": "la memoria desmiente la premisa de la pregunta (premisa registrada)"}
        if TRAZA:
            meta["traza"] = {"ruta": "premisa_registrada", "motivo": meta["abstencion"], "firme": None,
                             "top_id": pre["id"], "candidatos": []}
        return {"texto": f"[PREMISA DESMENTIDA] [{pre['id']}] {pre['correccion']}", "top": None, "ids": [],
                "resultados": [], "pasaje": "", "meta": meta, "relacionados": [], "sin_resultados": True,
                "estado": "premisa_desmentida", "banda": "NO CONSTA", "candidatos": [], "texto_zona_gris": "",
                "desmiente": {"id": pre["id"], "file": pre["file"], "title": pre["title"], "pasaje": pre["correccion"]}}
    alts = [a for a in dict.fromkeys((a or "").strip() for a in alts or []) if a and a != query.strip()][:ASK_MAX_ALTS]
    if TRAZA:
        _PERFIL.clear()
        t_ask = time.perf_counter()
    pick = _ask_pick(ctx, query, max(limit, LISTA_LIMIT) if lista else limit, max_chars, lista=lista)
    # Cascada: la original manda; las reformulaciones solo cuentan si se abstiene (0 ms extra si contesta).
    if alts and pick["top"] is None and not pick["ausentes"]:
        picks = [pick] + [dict(_ask_pick(ctx, a, limit, max_chars, guard=pick["exigidas"]), alt=i)
                          for i, a in enumerate(alts, 1)]
        mejor = _alt_por_media(ctx, picks)
        if mejor is not None:
            pick = mejor
        else:
            pick["meta"]["abstencion"] = f"{pick['meta'].get('abstencion') or 'sin resultados'} (y {len(alts)} reformulaciones)"
    pick["meta"].pop("_rer", None)
    pick["meta"].pop("_gris", None)
    if pick.get("alt"):
        pick["meta"]["alt"] = pick["alt"]
        pick["meta"]["consulta"] = pick["query"]
    original = query
    query, res, meta, top, passage = pick["query"], pick["res"], pick["meta"], pick["top"], pick["passage"]
    todos = [{"id": c["id"], "file": c["file"], "title": c["title"], "section": c["section"], "pasaje": p,
              "score": round(float(c.get("score_sem", 0.0)), 3), "marcas": _flags(c, ctx)}
             for c, p in pick.get("gris") or []]
    if top is not None and (VERIFICA_PASAJE_ON or VERIFICA_PASAJE_MEDIR) and "rer_text" in top and (
            VERIFICA_PASAJE_MEDIR or not top.get("firme")):
        # Idea 8: lo que se afirma es el pasaje, no el trozo que puntuo el reranker.
        rer_v = get_reranker_ctx(ctx.cfg)
        if rer_v is not None:
            sec_v = top["section"] if top["section"] and top["section"] != top["title"] else ""
            par_v = f"{top['title']}" + (f" › {sec_v}" if sec_v else "") + f": {passage}"
            meta["nota_pasaje"] = round(float(rerank_pairs(rer_v, [(query, par_v)])[0]), 4)
            if (VERIFICA_PASAJE_ON and not top.get("firme") and meta["nota_pasaje"] < VERIFICA_PASAJE_TAU
                    and not premisa_desmentida(original, top.get("pasaje_puente") or passage)):
                todos = [{"id": top["id"], "file": top["file"], "title": top["title"], "section": top["section"],
                          "pasaje": _cut_words(passage, ZONA_GRIS_VENTANA),
                          "score": round(float(top.get("score_sem", 0.0)), 3), "marcas": _flags(top, ctx)}] + [
                    z for z in todos if z["id"] != top["id"]]
                meta["abstencion"] = "candidatos por debajo del umbral (pasaje sin confirmar)"
                top = None
    if GRIS_ADAPTATIVA_ON and todos:
        # Idea 10: solo los candidatos cerca del primero (en abstencion, 2 como minimo) o de la respuesta.
        if top is None:
            todos = todos[:2] + [z for z in todos[2:] if z["score"] >= todos[0]["score"] - GRIS_MARGEN]
        elif "score_sem" in top:
            todos = [z for z in todos if z["score"] >= float(top["score_sem"]) - GRIS_MARGEN_ALT]
    if (top is not None and not _en_cuarentena(ctx, top)
            and premisa_desmentida(original, top.get("pasaje_puente") or passage)):
        # La memoria dice que lo que da por hecho la pregunta no existe: no es una respuesta al dato pedido
        # (cuenta como abstencion), pero se ensena la frase que lo desmiente con su id.
        meta["abstencion"] = "la memoria desmiente la premisa de la pregunta"
        out = {"texto": f"[PREMISA DESMENTIDA] [{top['id']}] {top['title']}: {passage}", "top": None, "ids": [],
               "resultados": [], "pasaje": "", "meta": meta, "relacionados": [], "sin_resultados": True,
               "estado": "premisa_desmentida", "banda": "NO CONSTA", "candidatos": [], "texto_zona_gris": "",
               "desmiente": {"id": top["id"], "file": top["file"], "title": top["title"], "pasaje": passage}}
    elif top is None:
        # La abstencion no cambia (top None, texto "Sin resultados."): la zona gris va aparte, para que el
        # agente la verifique y para que las medidas de precision sigan siendo las del motor solo.
        cands, extra = todos[:ZONA_GRIS_MAX], todos[ZONA_GRIS_MAX:]
        zona = _texto_zona_gris(cands)
        # El motivo generico (umbral, sin candidatos) no le dice nada al agente: queda en meta, no en el texto.
        motivo = meta.get("abstencion", "")
        motivo = "" if motivo.startswith(("candidatos por debajo del umbral", "sin candidatos")) else motivo
        out = {"texto": "Sin resultados." + (f" ({motivo})" if motivo else ""),
               "top": None, "ids": [], "resultados": [], "pasaje": "", "meta": meta, "relacionados": [],
               "sin_resultados": True, "estado": "zona_gris" if cands else "sin_resultados",
               "banda": "VERIFICA" if cands else "NO CONSTA",
               "candidatos": cands, "texto_zona_gris": zona if cands else ""}
        if extra:
            out["candidatos_medir"] = extra  # solo con ZONA_GRIS_MEDIR (evaluar.py): fuera del texto
    else:
        i = next(k for k, c in enumerate(res["cands"]) if c is top)
        order = [top] + res["cands"][:i] + res["cands"][i + 1:]
        results = [res["results"][i]] + res["results"][:i] + res["results"][i + 1:]
        sec = top["section"] if top["section"] and top["section"] != top["title"] else ""
        sec = "" if sec and passage.startswith(f"{sec}: ") else sec  # ya va delante del pasaje
        head = (f"[{top['id']}] {top['title']}" + (f" › {sec}" if sec else "") + _flags(top, ctx)
                + (f" (vía {top['via']})" if top.get("via") else ""))
        # Tres bandas: FIRME (nota alta o via exacta) va limpia, sin las ids alternativas; VERIFICA (nota media +
        # salto) lo dice delante y conserva las alternativas para que el agente compruebe.
        firme = bool(top.get("firme")) and not _en_cuarentena(ctx, top)  # F43: candado final
        others =[] if firme else [c["id"] for c in order[1:]]
        texto = ("" if firme else "[VERIFICA] ") + f"{head}: {passage}" + (f" | +{', '.join(others)}" if others else "")
        rel = _related_ctx(ctx, top["id"]) if _has_links(ctx.conn) else []
        if rel:
            # Primero el vecino que cubre terminos de la consulta que faltan en el resultado principal.
            top_text = f"{top['title']} {top['description']} {top['section']} {top['body']}"
            missing = {t for t in (fold(x) for x in tokenize_query(query)) if not _unit_hits(top_text, {t})}
            gain: dict[str, int] = {}
            if missing:
                for r in rel:
                    row = ctx.conn.execute("SELECT title, description, section, body FROM docs WHERE id = ?",
                                           (r["id"],)).fetchone()
                    gain[r["id"]] = _unit_hits(" ".join(row), missing) if row else 0
                rel.sort(key=lambda r: -gain[r["id"]])
            rel = rel[:3]
            # En FIRME solo si un vecino trae palabras de la consulta que faltan en la respuesta.
            ver = [r for r in rel[:2] if not firme or gain.get(r["id"], 0) > 0]
            if ver:
                texto += " | rel: " + ", ".join(f"{r['id']} ({r['titulo']})" for r in ver)
        # VERIFICA: las alternativas con su micro-ventana van aparte (el texto y su puntuacion no cambian).
        alternativas = [] if firme else todos[:VERIFICA_ALTERNATIVAS]
        out = {"texto": texto, "cabecera": head, "top": results[0], "ids": [c["id"] for c in order],
               "resultados": results, "pasaje": passage, "seccion": top["section"], "meta": meta,
               "relacionados": rel, "sin_resultados": False, "estado": "respuesta",
               "banda": "FIRME" if firme else "VERIFICA", "candidatos": alternativas,
               "texto_zona_gris": _texto_zona_gris(alternativas)}
    out["compacta"] = GRIS_COMPACTA_ON
    if TRAZA:
        meta["traza"] = _traza(pick, out)
        meta["traza"]["perfil"] = {**_PERFIL, "ask_ms": round((time.perf_counter() - t_ask) * 1000.0, 1)}
    return out


def _traza(pick: dict, out: dict) -> dict:
    """Solo para medir (TRAZA): por que via salio la respuesta y con que trozo y linea del reranker."""
    top, meta = pick["top"], pick["meta"]
    if out["estado"] == "premisa_desmentida":
        ruta = "premisa"
    elif top is None:
        ruta = "abstencion"
    elif meta.get("ruta") == "codigo":
        ruta = "codigo"
    elif pick.get("alt"):
        ruta = "alt"
    elif top.get("vigente"):
        ruta = "vigente"
    elif top.get("exacto"):
        ruta = "exacto"
    elif top.get("cita"):
        ruta = "cita"
    elif top.get("origen") in ("enlace", "ruta"):
        ruta = top["origen"]
    elif meta.get("reserva"):
        ruta = "reserva"
    else:
        ruta = "reranker" if "rer_text" in top else "lexica"
    foco = (pick.get("focos") or {}).get(id(top), "") if top is not None else ""
    return {"ruta": ruta, "motivo": meta.get("abstencion", ""),
            "firme": top.get("firme") if top is not None else None,
            "rer_text": (top or {}).get("rer_text", ""), "linea_elegida": foco or pick["passage"],
            "top_id": (top or {}).get("id"),
            "top_texto": f"{top.get('title', '')} {top.get('section', '')} {top.get('body', '')}" if top is not None else "",
            "umbrales": meta.get("traza_umbrales"), "candidatos": meta.get("traza_candidatos") or [],
            "nota_pasaje": meta.get("nota_pasaje")}


# ---------------------------------------------------------------------
# expand y for-file
# ---------------------------------------------------------------------
def get_doc(ctx: Ctx, doc_id: str) -> tuple[dict | None, str]:
    row = ctx.conn.execute(f"SELECT {DOC_SELECT} FROM docs d WHERE d.id = ?", (doc_id,)).fetchone()
    if row:
        return _row_to_cand(row), ""
    if len(doc_id) >= 8 and re.fullmatch(r"[a-z]{3}-[0-9a-f]+", doc_id):
        rows = ctx.conn.execute(f"SELECT {DOC_SELECT} FROM docs d WHERE d.id LIKE ? LIMIT 3", (doc_id + "%",)).fetchall()
        if len(rows) == 1:
            return _row_to_cand(rows[0]), ""
        if len(rows) > 1:
            return None, f"El id {doc_id} es ambiguo; usa el id completo"
    return None, f"No existe el id {doc_id}"


def _has_links(conn: sqlite3.Connection) -> bool:
    return conn.execute("SELECT 1 FROM doc_links LIMIT 1").fetchone() is not None


def _related_ctx(ctx: Ctx, doc_id: str, hops: int = 1, limit: int = 8, include_overturned: bool = False) -> list[dict]:
    start, _ = get_doc(ctx, doc_id)
    if start is None or not _has_links(ctx.conn):
        return []
    info: dict[str, dict] = {}
    first_of_file: dict[str, tuple[int, str]] = {}
    by_key: dict[str, list[str]] = {}
    for did, kind, file, ord_, title, section, status in ctx.conn.execute(
            "SELECT id, kind, file, ord, title, section, status FROM docs ORDER BY file, ord"):
        info[did] = {"kind": kind, "file": file, "title": title, "section": section, "status": status}
        if kind == "decision":
            by_key.setdefault(_link_key(title, path=False), []).append(did)
        elif file not in first_of_file:
            first_of_file[file] = (ord_, did)
    for file, (_, did) in first_of_file.items():
        for key in {_link_key(file), _link_key(info[did]["title"], path=False)} - {""}:
            by_key.setdefault(key, []).append(did)

    def active(did: str) -> bool:
        return include_overturned or info[did]["status"] not in OVERTURNED_STATUSES

    def same_unit(a: str, b: str) -> bool:
        if a == b:
            return True
        da, db = info[a], info[b]
        return da["file"] == db["file"] and not (da["kind"] == "decision" and db["kind"] == "decision")

    def resolve(target: str, kind: str) -> list[str]:
        if kind == "id":
            return [target] if target in info else sorted(i for i in info if i.startswith(target))
        return by_key.get(target, [])

    def neighbors(did: str) -> list[tuple[str, str]]:
        out = []
        for target, kind in ctx.conn.execute("SELECT dst_target, kind FROM doc_links WHERE src_id = ?", (did,)):
            out.extend((nid, "->") for nid in resolve(target, kind))
        d = info[did]
        id_keys = {did[:n] for n in range(10, len(did) + 1)}
        name_keys = {_link_key(d["title"], path=False)}
        if d["kind"] != "decision":
            name_keys.add(_link_key(d["file"]))
        keys = sorted(id_keys | (name_keys - {""}))
        rows = ctx.conn.execute(
            f"SELECT src_id, dst_target, kind FROM doc_links WHERE dst_target IN ({','.join('?' * len(keys))})", keys)
        for src, target, kind in rows:
            if (kind == "id" and target in id_keys) or (kind != "id" and target in name_keys):
                out.append((src, "<-"))
        return out

    start_id = start["id"]
    seen = {start_id}
    res: list[dict] = []

    def push(nid: str, direction: str, salto: int, via: str) -> bool:
        if nid in seen or nid not in info or same_unit(nid, start_id) or not active(nid):
            return False
        seen.add(nid)
        d = info[nid]
        res.append({"id": nid, "titulo": d["title"], "seccion": d["section"], "tipo": d["kind"],
                    "archivo": d["file"], "estado": d["status"], "dir": direction, "salto": salto, "via": via})
        return True

    hop1 = [nid for nid, direction in neighbors(start_id) if push(nid, direction, 1, "")]
    if hops >= 2:
        for mid in hop1:
            for nid, direction in neighbors(mid):
                if nid in info and not same_unit(nid, mid):
                    push(nid, direction, 2, mid)
    return res[:max(limit, 0)]


def related_docs(root_or_ctx, doc_id: str, hops: int = 1, limit: int = 8,
                 include_overturned: bool = False) -> list[dict]:
    """Vecinos de un documento por enlaces: salientes (->) y entrantes (<-), a 1 o 2 saltos."""
    if isinstance(root_or_ctx, Ctx):
        return _related_ctx(root_or_ctx, doc_id, hops, limit, include_overturned)
    with Ctx(Path(root_or_ctx)) as ctx:
        return _related_ctx(ctx, doc_id, hops, limit, include_overturned)


def _related_line(rel: list[dict]) -> str:
    outs = [f"[{r['id']}] {r['titulo']}" for r in rel if r["dir"] == "->"]
    ins = [f"[{r['id']}] {r['titulo']}" for r in rel if r["dir"] == "<-"]
    parts = (["-> " + ", ".join(outs)] if outs else []) + (["<- citado por: " + ", ".join(ins)] if ins else [])
    return "Relacionados: " + " | ".join(parts)


def expand_doc(root: Path, doc_id: str, query: str = "", max_chars: int = 0) -> str:
    with Ctx(root) as ctx:
        return expand_ctx(ctx, doc_id, query, max_chars)


_PREMISA_RE = re.compile(r"^\s*(?:[-*+]\s*)?\**\s*premisa falsa\s*\**\s*:")
_CORRECCION_RE = re.compile(r"^\s*(?:[-*+]\s*)?\**\s*correccion\s*\**\s*:")


def _norm_pregunta(texto: str) -> str:
    return " ".join(re.sub(r"[^\w\s]", " ", fold(texto)).split())


def _tras_dos_puntos(linea: str) -> str:
    return linea.split(":", 1)[1].strip().strip("*").strip()


def premisa_registrada(ctx: Ctx, query: str) -> dict | None:
    """Pregunta registrada como refutada en una seccion vigente (`Premisa falsa: <pregunta>` y `Corrección: <texto>`
    en la misma seccion). Exige coincidencia exacta de la pregunta normalizada (sin tildes, mayusculas ni
    signos; negaciones, fechas y nombres se conservan). Si dos secciones la corrigen distinto, no contesta."""
    q = _norm_pregunta(query)
    if not q:
        return None
    hallados: dict[str, dict] = {}
    for did, file, title, section, body in ctx.conn.execute(
            "SELECT id, file, title, section, body FROM docs WHERE status != 'overturned' AND body LIKE '%premisa falsa%'"):
        lineas = (body or "").splitlines()
        preguntas = [_norm_pregunta(_tras_dos_puntos(l)) for l in lineas if _PREMISA_RE.match(fold(l))]
        correcciones = [_tras_dos_puntos(l) for l in lineas if _CORRECCION_RE.match(fold(l))]
        if q in preguntas and len(correcciones) == 1 and correcciones[0]:
            hallados.setdefault(correcciones[0], {"id": did, "file": file, "title": title, "section": section,
                                                  "correccion": correcciones[0]})
    return next(iter(hallados.values())) if len(hallados) == 1 else None


def expand_ctx(ctx: Ctx, doc_id: str, query: str = "", max_chars: int = 0) -> str:
    c, err = get_doc(ctx, doc_id)
    if c is None:
        return err
    if query:
        terms = _query_terms(tokenize_query(query), ctx.syn)
        passage = extract_passage(c["body"], c["description"], terms, max_chars or ASK_MAX_CHARS,
                                  head=f"{c['title']} {c['section']}") or ""
        sec = c["section"] if c["section"] and c["section"] != c["title"] else ""
        return f"[{c['id']}] {c['title']}" + (f" › {sec}" if sec else "") + f"{_flags(c, ctx)}: {passage}"
    header = [f"# {c['title']} [{c['id']}] ({c['file']})"]
    if c["section"] and c["section"] != c["title"]:
        header.append(f"Sección: {c['section']}")
    if c["description"]:
        header.append(f"Resumen: {c['description']}")
    if c["status"] == "overturned":
        header.append(f"AVISO: decisión ANULADA, sustituida por {c['superseded_by']}")
    flags = _flags(c, ctx)
    if "REVISAR" in flags:
        header.append(f"Avisos:{flags}")
    text = "\n".join(header) + "\n\n" + c["body"]
    rel = _related_ctx(ctx, c["id"])
    return text.rstrip("\n") + "\n\n" + _related_line(rel) if rel else text


def for_file_docs(root: Path, target_path: str, limit: int = 5, include_overturned: bool = False) -> list[dict]:
    """Decisiones, notas y avisos sobre una ruta, usando el indice de rutas y FTS (sin leer todo)."""
    t0 = time.perf_counter()
    norm = _norm_path(target_path)
    p_obj = PurePosixPath(norm)
    fname, stem = p_obj.name, p_obj.stem
    parent = p_obj.parent.name if p_obj.parent.name not in ("", ".") else ""
    with Ctx(root) as ctx:
        ids: set[str] = set()
        q = "SELECT id FROM doc_paths WHERE path = ? OR path = ? OR path LIKE ? ESCAPE '\\'"
        like = "%/" + fname.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        ids.update(r[0] for r in ctx.conn.execute(q, (norm, fname, like)))
        meta: dict = {}
        for term in {fname, stem, parent} - {""}:
            if len(term) >= 4:
                for c in _run_fts(ctx, fts_phrase(term), 200, include_overturned, meta):
                    ids.add(c["id"])
        rows = []
        status = "" if include_overturned else "AND d.status != 'overturned'"
        for i in range(0, len(ids), 500):
            chunk = list(ids)[i:i + 500]
            rows.extend(_row_to_cand(r) for r in ctx.conn.execute(
                f"SELECT {DOC_SELECT} FROM docs d WHERE d.id IN ({','.join('?' * len(chunk))}) {status}", chunk))
        scored = []
        for c in rows:
            refs = json.loads(c["referenced_paths"]) if c["referenced_paths"] else []
            score = 0.0
            for rp in refs:
                rp_norm = _norm_path(rp)
                if rp_norm == norm or norm.endswith("/" + rp_norm) or rp_norm.endswith("/" + norm):
                    score += 100.0
                elif fname and (rp_norm.endswith("/" + fname) or rp_norm == fname):
                    score += 60.0
            hay = f"{c['title']}\n{c['description']}\n{c['section']}\n{c['body']}".lower()
            if norm and norm in hay:
                score += 40.0
            if fname and len(fname) >= 4 and fname in hay:
                score += 25.0
            if stem and len(stem) >= 4 and re.search(rf"\b{re.escape(stem)}\b", hay):
                score += 10.0
            if parent and len(parent) >= 4 and re.search(rf"\b{re.escape(parent)}\b", hay):
                score += 4.0
            if score > 0:
                scored.append((score * (1.15 if c["kind"] == "nota" else 1.0), c))
        scored.sort(key=lambda x: (-x[0], x[1]["id"]))
        out, seen_notes = [], set()
        for sc, c in scored:
            if c["kind"] == "nota":
                if c["file"] in seen_notes:
                    continue
                seen_notes.add(c["file"])
            c["origen"] = "ruta"
            out.append(_result_from(ctx, c, [fold(stem)], sc))
            if len(out) >= limit:
                break
    log_query(root, "for-file", target_path, len(out), (time.perf_counter() - t0) * 1000.0, "rutas")
    return out


def format_search_output(results: list[dict]) -> str:
    if not results:
        return "Sin resultados."
    lines = []
    for r in results:
        flags = []
        if r.get("stale_git"):
            flags.append("[REVISAR: código modificado]")
        if r.get("stale_days", 0) > DIAS_CADUCA:
            flags.append(f"[REVISAR: {r['stale_days']}d sin confirmar]")
        if not flags and r.get("stale"):
            flags.append("[REVISAR]")
        if r.get("cita_anulada"):
            flags.append("[REVISAR: cita una decisión anulada]")
        if r["status"] == "overturned":
            flags.append(f"[ANULADA->{r['superseded_by']}]")
        flag_str = (" " + " ".join(flags)) if flags else ""
        sec_str = f" ({r['section']})" if r["section"] and r["section"] != r["title"] else ""
        lines.append(f"{r['id']} | {r['kind']} | {r['title']}{sec_str}{flag_str}: {r['snippet']}")
    return "\n".join(lines)


# =====================================================================
# REGISTRO DE CONSULTAS (privado: sin texto literal salvo opt-in)
# =====================================================================
LOG_MAX_BYTES = 1024 * 1024


def _query_hash(query: str) -> str:
    return hashlib.sha256(" ".join(fold(query).split()).encode("utf-8")).hexdigest()[:12]


def log_query(root: Path, cmd: str, query: str, hits: int, elapsed_ms: float, capa: str = "") -> None:
    if os.environ.get("MEM_NO_LOG") == "1":
        return
    try:
        log_path = mem_dir(root) / "query.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        cfg = load_config(root)
        _migrate_query_log(log_path, cfg)
        text = ""
        if cfg.get("log_consultas_texto") is True:
            text = re.sub(r"[\t\r\n]+", " ", query).strip()[:200]
        ts = time.strftime("%Y-%m-%d %H:%M:%S")
        line = f"v2\t{ts}\t{cmd}\t{hits}\t{elapsed_ms:.1f}\t{capa}\t{len(query)}\t{_query_hash(query)}\t{text}\n"
        with open(log_path, "a", encoding="utf-8", newline="\n") as f:
            f.write(line)
    except OSError:
        pass


def _migrate_query_log(log_path: Path, cfg: dict) -> None:
    """Rota el log si crece y quita el texto literal de lineas antiguas (formato v1)."""
    if not log_path.exists():
        return
    size = log_path.stat().st_size
    with open(log_path, "r", encoding="utf-8", errors="replace") as fh:
        first = fh.readline()
    if first.startswith("v2\t") and size <= LOG_MAX_BYTES:
        return
    keep_text = cfg.get("log_consultas_texto") is True
    out = []
    for line in read_text(log_path).splitlines():
        parts = line.split("\t")
        if parts and parts[0] == "v2":
            out.append(line)
        elif len(parts) >= 5:
            q = parts[4]
            out.append("\t".join(["v2", parts[0], parts[1], parts[2], parts[3], "", str(len(q)), _query_hash(q),
                                  q if keep_text else ""]))
    write_atomic(log_path, "\n".join(out[-5000:]) + ("\n" if out else ""))


def stats_report(root: Path) -> str:
    log_path = mem_dir(root) / "query.log"
    if not log_path.exists():
        return "Sin consultas registradas todavia en memoria/.mem/query.log."
    _migrate_query_log(log_path, load_config(root))
    by_cmd: dict[str, dict] = {}
    zero: dict[str, list] = {}
    capas: dict[str, int] = {}
    total = 0
    total_ms = 0.0
    for l in read_text(log_path).splitlines():
        parts = l.split("\t")
        if len(parts) < 9 or parts[0] != "v2":
            continue
        cmd = parts[2]
        try:
            hits, ms = int(parts[3]), float(parts[4])
        except ValueError:
            continue
        total += 1
        total_ms += ms
        st = by_cmd.setdefault(cmd, {"total": 0, "zeros": 0, "ms": 0.0})
        st["total"] += 1
        st["ms"] += ms
        if parts[5]:
            capas[parts[5]] = capas.get(parts[5], 0) + 1
        if hits == 0:
            st["zeros"] += 1
            if cmd in ("search", "ask"):
                z = zero.setdefault(parts[7], [0, parts[8]])
                z[0] += 1
    if total == 0:
        return "Sin consultas validas registradas."
    out = [f"Consultas registradas: {total} | Latencia media global: {total_ms / total:.1f} ms"]
    for cmd in ("ask", "search", "for-file"):
        if cmd in by_cmd:
            st = by_cmd[cmd]
            pct_z = 100.0 * st["zeros"] / max(1, st["total"])
            out.append(
                f"  - {cmd:8s}: {st['total']} consultas | con resultados: {100.0 - pct_z:.1f}% "
                f"| sin resultados: {st['zeros']} ({pct_z:.1f}%) | latencia: {st['ms'] / max(1, st['total']):.1f} ms"
            )
    if capas:
        out.append("  Capa que respondio: " + ", ".join(f"{k}={v}" for k, v in sorted(capas.items())))
    if zero:
        out.append("Consultas sin resultados (huella; el texto solo se guarda con log_consultas_texto=true):")
        for h, (n, txt) in sorted(zero.items(), key=lambda x: -x[1][0])[:10]:
            out.append(f"  - ({n}x) {txt or '#' + h}")
    return "\n".join(out)


# =====================================================================
# CONFIRMAR NOTAS, BUZON, ARRANQUE Y LINT
# =====================================================================
def confirm_note(root: Path, note_ref: str, autor: str = "") -> str:
    """Renueva `confirmada:` solo en notas de memoria/notas o de extra_dirs. Si la nota estaba en cuarentena, la saca
    (`confianza: verificada`) y anota quien la confirma en `confirmada_por:` (`autor` o, si falta, user.name de Git).
    Con `autor` explicito lo anota siempre. Una nota sin cuarentena ni `autor` queda como siempre."""
    partes_ref = [x for x in str(note_ref).replace("\\", "/").split("/") if x not in ("", ".")]
    if any(_es_nombre_reservado_win(x) for x in partes_ref):
        raise PermissionError(f"Nombre de archivo reservado en Windows no permitido: {note_ref}")
    root_r = root.resolve()
    cfg = load_config(root_r)
    allowed = [root_r / "memoria" / "notas"] + [p for _, p in resolve_extra_dirs(root_r, cfg)[0]]
    p = Path(note_ref)
    cands = [p] if p.is_absolute() else [root_r / "memoria" / "notas" / note_ref, root_r / note_ref]
    target = next((c.resolve() for c in cands if c.exists()), None)
    if target is None:
        raise FileNotFoundError(f"No existe la nota: {note_ref}")
    if target.suffix.lower() != ".md" or not any(is_within(target, a) for a in allowed):
        raise PermissionError(f"Solo se confirman notas .md de memoria/notas o de extra_dirs: {note_ref}")
    hoy = time.strftime("%Y-%m-%d")
    head = git_cmd(get_code_repo(root_r, cfg), "rev-parse", "--short", "HEAD")
    with lock_for(root_r, "datos"):
        raw, bom = read_text_strict(target)
        fm = re.match(r"\A---[ \t]*\r?\n(.*?)^---[ \t]*\r?$", raw, re.S | re.M)
        if fm and re.search(r"(?m)^fuente_sha:", fm.group(1)):
            # Confirmar a mano es revisar contra la fuente: su huella pasa a la actual y deja de salir [REVISAR].
            raw = raw[:fm.start(1)] + _refrescar_fuente_sha(root_r, fm.group(1)) + raw[fm.end(1):]
            fm = re.match(r"\A---[ \t]*\r?\n(.*?)^---[ \t]*\r?$", raw, re.S | re.M)
        m_conf = re.search(r"(?m)^confianza:[ \t]*([^\r\n]*?)[ \t]*\r?$", fm.group(1)) if fm else None
        en_cuarentena = bool(m_conf) and procedencia_confianza(m_conf.group(1)) == "cuarentena"
        quien = re.sub(r"\s+", " ", autor or "").strip()
        if en_cuarentena and not quien:
            quien = procedencia_confirmador(root_r, cfg)
        if en_cuarentena or quien:
            nl = "\r\n" if "\r\n" in raw else "\n"
            cab = fm.group(1) if fm else ""
            if en_cuarentena:
                cab = re.sub(r"(?m)^confianza:[^\r\n]*", "confianza: verificada", cab, count=1)
            if quien:
                linea = f"confirmada_por: {quien}"
                if re.search(r"(?m)^confirmada_por:", cab):
                    cab = re.sub(r"(?m)^confirmada_por:[^\r\n]*", lambda _m: linea, cab, count=1)
                else:
                    cab = cab + ("" if not cab or cab.endswith("\n") else nl) + linea + nl
            raw = (raw[:fm.start(1)] + cab + raw[fm.end(1):]) if fm else f"---{nl}{cab}---{nl}{nl}" + raw
        if re.search(r"(?m)^confirmada:\s*.*$", raw):
            raw = re.sub(r"(?m)^confirmada:\s*.*$", f"confirmada: {hoy}", raw, count=1)
        elif raw.startswith("---"):
            raw = re.sub(r"(?m)^---\s*$", f"---\nconfirmada: {hoy}", raw, count=1)
        else:
            raw = f"---\nconfirmada: {hoy}\n---\n\n" + raw
        if head and re.search(r"(?m)^verified_commit:\s*.*$", raw):
            raw = re.sub(r"(?m)^verified_commit:\s*.*$", f"verified_commit: {head}", raw, count=1)
        write_atomic(target, (b"\xef\xbb\xbf" if bom else b"") + raw.encode("utf-8"))
    build_index(root_r)
    return (f"Confirmada {target.name} ({hoy}" + (f", commit {head}" if head else "") + (f", por {quien}" if quien else "")
            + ")" + (": sale de la cuarentena." if en_cuarentena else "."))


def inbox_add(root: Path, agent: str, section: str, text: str) -> Path:
    inbox_dir = mem_dir(root) / "inbox"
    safe_agent = re.sub(r"[^a-zA-Z0-9_-]", "", agent) or "agente"
    safe_section = re.sub(r"[\r\n]+", " ", section).strip() or "General"
    fname = f"{time.strftime('%Y%m%d-%H%M%S')}-{safe_agent}-{os.getpid()}-{secrets.token_hex(3)}.md"
    content = f"---\nagent: {safe_agent}\nsection: {safe_section}\ndate: {time.strftime('%Y-%m-%d')}\n---\n{text.strip()}\n"
    p = inbox_dir / fname
    write_atomic(p, content)  # el temporal no acaba en .md, asi que flush nunca lee medio archivo
    return p


def inbox_flush(root: Path) -> int:
    """Integra los avisos en estado.md. Idempotente: si se corta a medias, no duplica."""
    inbox_dir = mem_dir(root) / "inbox"
    if not inbox_dir.exists():
        return 0
    with lock_for(root, "datos"):
        files = sorted(inbox_dir.glob("*.md"))
        if not files:
            return 0
        estado_path = root / "memoria" / "estado.md"
        # Lectura estricta: si estado.md o un aviso no estan en UTF-8 se aborta sin tocar nada.
        estado = read_text_strict(estado_path)[0] if estado_path.exists() else "# Estado\n"
        present = {l.strip() for l in estado.splitlines()}
        nuevas = []
        for f in files:
            meta, body = parse_frontmatter(read_text_strict(f)[0])
            line = f"- [{meta.get('date', time.strftime('%Y-%m-%d'))} · {meta.get('agent', 'agente')} · {meta.get('section', 'General')}] {' '.join(body.split())}"
            if line.strip() not in present and line not in nuevas:
                nuevas.append(line)
        if nuevas:
            marker = "## Avisos de chats paralelos"
            sep = "\n" if marker in estado else f"\n\n{marker}\n"
            write_atomic(estado_path, estado.rstrip() + sep + "\n".join(nuevas) + "\n")
        for f in files:
            f.unlink(missing_ok=True)
    return len(files)


def boot_check(root: Path) -> dict:
    """Peso exacto de lo que se carga al arrancar (sigue los @imports de CLAUDE.md)."""
    seen: set[Path] = set()
    files: dict[str, int] = {}
    claude_md = root / "CLAUDE.md"
    if claude_md.exists():
        pending = [claude_md]
    else:
        pending = [p for p in [root / "AGENTS.md", *sorted((root / "memoria").glob("estado*.md")),
                               root / "memoria" / "lecciones.md"] if p.exists()]
    if (root / "memoria" / "pendientes.md").exists():
        pending.append(root / "memoria" / "pendientes.md")
    while pending:
        f = pending.pop()
        if f in seen or not f.exists():
            continue
        seen.add(f)
        txt = read_text(f)
        try:
            rel_key = f.resolve().relative_to(root.resolve()).as_posix()
        except ValueError:
            rel_key = str(f)
        files[rel_key] = len(txt.encode("utf-8"))
        for imp in re.findall(r"^@(\S+)", txt, re.M):
            pending.append(Path(os.path.expanduser(imp)) if imp.startswith("~") else (f.parent / imp))
    cfg = load_config(root)
    hard_cap = int(cfg.get("boot_hard_cap_kb", BOOT_TARGET_KB)) * KB
    target = int(cfg.get("boot_target_kb", BOOT_TARGET_KB)) * KB
    total = sum(files.values())
    return {
        "total_bytes": total, "total_kb": round(total / KB, 2), "target_ok": total <= target,
        "hard_cap_ok": total <= hard_cap, "hard_cap_kb": hard_cap // KB, "files": files,
        "code_drift": check_code_drift(root),
    }


def check_code_drift(root: Path, max_commits: int = 5) -> list[str]:
    cfg = load_config(root)
    code_repo = get_code_repo(root, cfg)
    if not (code_repo / ".git").exists():
        return []
    estados = list((root / "memoria").glob("estado*.md"))
    if not estados:
        return []
    since_ts = max(int(f.stat().st_mtime) for f in estados) + 120
    out = git_cmd(code_repo, "log", f"--since=@{since_ts}", f"-n{max_commits}", "--pretty=format:%h %ad %s",
                  "--date=short", "--", ".", ":(exclude)memoria")
    return [line.strip() for line in out.splitlines() if line.strip()] if out else []


def _porcelain_paths(line: str) -> list[str]:
    """Rutas de una linea de `git status --porcelain` (git_cmd quita el espacio inicial de la primera)."""
    m = re.match(r"^\s*\S{1,2}\s+(.+)$", line)
    if not m:
        return []
    return [p.strip().strip('"') for p in m.group(1).split(" -> ") if p.strip()]


def check_uncommitted_changes(root: Path, max_files: int = 5) -> dict:
    cfg = load_config(root)
    code_repo = get_code_repo(root, cfg)
    if not (code_repo / ".git").exists():
        return {"total": 0, "archivos": []}
    archivos = []
    for line in git_cmd(code_repo, "status", "--porcelain").splitlines():
        paths = [p[2:] if p.startswith("./") else p for p in _porcelain_paths(line)]
        if paths and not all(p.startswith("memoria/") for p in paths):
            archivos.append(paths[-1])
    return {"total": len(archivos), "archivos": archivos[:max_files]}


def _run_startup(root: Path) -> dict:
    """Arranque comun (hook session-start y `mem.py arranque`): nube, inbox, drift, cambios y conflictos."""
    avisos: list[str] = []
    sync_msg = trigger_cloud_sync(root, "pull")
    if sync_msg:
        avisos.append(sync_msg)
    flushed = inbox_flush(root)
    if flushed:
        trigger_cloud_sync(root, "push")  # estado.md cambio aqui: que suba como cualquier otra edicion
        avisos.append(f"Integrados {flushed} avisos pendientes de chats paralelos en memoria/estado.md.")
    drift = check_code_drift(root, max_commits=4)
    if drift:
        avisos.append("Commits de codigo posteriores a memoria/estado.md (revisar si el estado se quedo atras):\n"
                      + "\n".join(f"  - {c}" for c in drift))
    unc = check_uncommitted_changes(root, max_files=5)
    if unc["total"]:
        resto = unc["total"] - len(unc["archivos"])
        lista = ", ".join(unc["archivos"]) + (f" +{resto} mas" if resto else "")
        avisos.append(f"Cambios sin commit fuera de memoria/: {unc['total']} archivo(s) ({lista})")
    conf = conflict_files(root)
    if conf:
        avisos.append(f"{len(conf)} archivo(s) en conflicto con la nube en memoria/.mem/conflictos "
                      "(resuelve con: certeza.py nube resolver)")
    return {"avisos": avisos, "sync": sync_msg, "inbox": flushed, "drift_commits": drift,
            "uncommitted": unc, "conflictos": conf}


def _lesson_tokens(line: str) -> set[str]:
    clean = re.sub(r"\d{4}-\d{2}-\d{2}", " ", fold(line))
    clean = re.sub(r"[^\w\s]", " ", clean)
    stop = {
        "para", "como", "pero", "este", "esta", "esto", "todo", "cada", "solo",
        "antes", "nunca", "siempre", "motivo", "usuario", "cuando", "sobre",
        "hacer", "usar", "debe", "deben", "puede", "pueden", "entre", "desde", "hasta",
    }
    return {w for w in clean.split() if len(w) >= 4 and w not in stop}


def find_duplicate_lessons(root: Path) -> list[str]:
    agents, lecc = root / "AGENTS.md", root / "memoria" / "lecciones.md"
    if not agents.exists() or not lecc.exists():
        return []
    ag_sets = [_lesson_tokens(l) for l in read_text(agents).splitlines() if len(l.strip()) > 25]
    dups = []
    for l in read_text(lecc).splitlines():
        ls = l.strip()
        if not ls.startswith("- "):
            continue
        toks = _lesson_tokens(ls)
        if len(toks) < 5:
            continue
        for s_ag in ag_sets:
            inter = len(toks & s_ag)
            if s_ag and inter >= 5 and inter / min(len(toks), len(s_ag)) >= 0.65:
                dups.append(ls[:95])
                break
    return dups


def find_repeated_lessons(root: Path) -> list[dict]:
    lecc = root / "memoria" / "lecciones.md"
    if not lecc.exists():
        return []
    items = [(l.strip(), _lesson_tokens(l)) for l in read_text(lecc).splitlines()
             if l.strip().startswith("- ") and len(l.strip()) > 15]
    used: set[int] = set()
    groups: list[dict] = []
    for i, (line_i, toks_i) in enumerate(items):
        if i in used:
            continue
        explicit = bool(re.search(r"(\[\d+x\]|\(\d+x\)|\brepetid[ao]\b)", line_i, re.I))
        cluster = [line_i]
        used.add(i)
        if len(toks_i) >= 4:
            for j in range(i + 1, len(items)):
                line_j, toks_j = items[j]
                if j in used or len(toks_j) < 4:
                    continue
                inter = len(toks_i & toks_j)
                if inter >= 3 and inter / min(len(toks_i), len(toks_j)) >= 0.45:
                    cluster.append(line_j)
                    used.add(j)
        if len(cluster) >= 2 or explicit:
            groups.append({"count": max(2, len(cluster)), "lines": cluster})
    return groups


def conflict_files(root: Path) -> list[str]:
    d = mem_dir(root) / "conflictos"
    if not d.is_dir():
        return []
    return sorted(p.relative_to(d).as_posix() for p in d.rglob("*") if p.is_file())


def code_repo_bases(root_r: Path, cfg: dict) -> list[Path]:
    """code_repo, la raiz, extra_code_repos de config.json y los worktrees git activos de todos ellos.
    Una ruta que solo existe en la rama de otro worktree (copia hermana) no es una ruta borrada."""
    repos = [get_code_repo(root_r, cfg), root_r]
    extra = cfg.get("extra_code_repos") or []
    for raw in [extra] if isinstance(extra, str) else extra if isinstance(extra, list) else []:
        if isinstance(raw, str) and raw.strip():
            p = Path(raw.strip())
            repos.append(p if p.is_absolute() else (root_r / p).resolve())
    bases: list[Path] = []
    for repo in repos:
        bases.append(repo)
        for line in git_cmd(repo, "worktree", "list", "--porcelain").splitlines():
            if line.startswith("worktree "):
                bases.append(Path(line[len("worktree "):].strip()))
    unicas: dict[str, Path] = {}
    for b in bases:
        unicas.setdefault(os.path.normcase(str(b)), b)
    return list(unicas.values())


def find_missing_referenced_paths(root: Path, cfg: dict) -> list[str]:
    """Decisiones vigentes y notas (no historico) que citan rutas que ya no existen en disco."""
    root_r = root.resolve()
    bases = code_repo_bases(root_r, cfg) + [p for _, p in resolve_extra_dirs(root_r, cfg)[0]]

    def existe(rp: str) -> bool:
        try:
            p = Path(rp)
            if p.is_absolute():
                return p.exists()
            return any((b / p).exists() for b in bases)
        except (OSError, ValueError):
            return False

    docs: list[tuple[str, list[str]]] = []
    recs, _ = resolve_decisions(read_decisions_raw(root)[0])
    for rec in recs:
        if rec["status"] == "active":
            docs.append((rec["id"], [str(p) for p in rec.get("referenced_paths") or []]))
    notas = root / "memoria" / "notas"
    if notas.is_dir():
        for n in sorted(notas.glob("*.md")):
            if n.name == "MEMORY.md" or "historico" in n.name.lower():
                continue
            meta, _ = parse_frontmatter(read_text(n))
            ref_raw = meta.get("referenced_paths") or meta.get("code_paths") or ""
            docs.append((f"la nota {n.name}", re.split(r"[,;]", ref_raw)))
    avisos = []
    for label, paths in docs:
        faltan = []
        for rp in (p.strip() for p in paths):
            if not rp or rp.lower().startswith(("http://", "https://")) or any(c in rp for c in "*?["):
                continue
            if rp not in faltan and not existe(rp):
                faltan.append(rp)
        if faltan:
            mas = f" (+{len(faltan) - 1} mas)" if len(faltan) > 1 else ""
            avisos.append(f"[REVISAR] {label} cita ruta(s) que ya no existen en disco: {faltan[0]}{mas}")
    if len(avisos) > 15:
        avisos = avisos[:15] + [f"[REVISAR] y {len(avisos) - 15} documento(s) mas citan rutas que ya no existen"]
    return avisos


# Consolidacion verificada (F45): la cabecera `fuente_sha:` de una nota generada guarda, por fuente,
# "<fuente>:<bytes>:<sha256>" del archivo del que salio. Si el archivo ya no empieza por esos mismos bytes (se edito
# o se borro algo), la nota sale [REVISAR]; nunca se reescribe. Que solo crezca por el final (chat o sesion con
# mensajes nuevos) no cuenta como cambio.
_FUENTE_SHA_ITEM_RE = re.compile(r"""^[ \t]*-[ \t]*["']?([a-z0-9][a-z0-9-]*):(\d+):([0-9a-f]{64})["']?[ \t]*\r?$""")


def fuente_sha_items(raw: str) -> list[tuple[str, int, str]]:
    """(fuente, bytes, sha256) de la lista `fuente_sha:` del encabezado; [] si no la hay."""
    fm = re.match(r"\A﻿?---[ \t]*\r?\n(.*?)^---[ \t]*\r?$", raw, re.S | re.M)
    if not fm:
        return []
    out, dentro = [], False
    for linea in fm.group(1).splitlines():
        if re.match(r"^fuente_sha:[ \t]*$", linea):
            dentro = True
            continue
        if dentro:
            m = _FUENTE_SHA_ITEM_RE.match(linea)
            if not m:
                break
            out.append((m.group(1), int(m.group(2)), m.group(3)))
    return out


def huella_prefijo(ruta: Path, n: int | None = None) -> str:
    """sha256 de los `n` primeros bytes del archivo (o de todo si n es None), leyendo por bloques."""
    h, falta = hashlib.sha256(), n
    with open(ruta, "rb") as fh:
        while falta is None or falta > 0:
            bloque = fh.read(1 << 20 if falta is None else min(1 << 20, falta))
            if not bloque:
                break
            h.update(bloque)
            if falta is not None:
                falta -= len(bloque)
    return h.hexdigest()


def ruta_fuente_ingesta(root: Path, fuente: str) -> Path | None:
    """Archivo de origen de una fuente de `certeza ingerir` (estado local, no se sube); None si no se sabe."""
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", fuente or ""):
        return None
    p = mem_dir(root) / "ingesta" / "fuentes" / fuente / "fuente.json"
    try:
        ruta = json.loads(p.read_text(encoding="utf-8")).get("ruta") if p.is_file() else ""
    except (OSError, ValueError, AttributeError):
        return None
    return Path(ruta) if ruta else None


def estado_fuente(ruta: Path | None, tam: int, sha: str) -> str:
    """igual | crecio | cambiada | desconocida (sin ruta conocida o el archivo ya no esta: no se puede comprobar)."""
    try:
        if ruta is None or not ruta.is_file():
            return "desconocida"
        actual = ruta.stat().st_size
        if actual < tam:
            return "cambiada"
        if huella_prefijo(ruta, tam) != sha:
            return "cambiada"
        return "igual" if actual == tam else "crecio"
    except OSError:
        return "desconocida"


def notas_fuente_cambiada(root: Path) -> list[dict]:
    """Notas de memoria/notas cuya fuente cambio desde que se consolidaron. Solo lee: no toca ninguna nota."""
    notas = root / "memoria" / "notas"
    if not notas.is_dir():
        return []
    out, cache = [], {}
    for n in sorted(notas.glob("*.md")):
        try:
            items = fuente_sha_items(read_text(n))
        except OSError:
            continue
        for fuente, tam, sha in items:
            clave = (fuente, tam, sha)
            if clave not in cache:
                cache[clave] = estado_fuente(ruta_fuente_ingesta(root, fuente), tam, sha)
            if cache[clave] == "cambiada":
                out.append({"nota": n.name, "fuente": fuente,
                            "aviso": f"[REVISAR] la nota {n.name} sale de la fuente '{fuente}', que ha cambiado desde "
                                     "que se consolido: revisala contra la fuente y confirmala (mem.py confirm)"})
                break
    return out


def _refrescar_fuente_sha(root: Path, cab: str) -> str:
    """Al confirmar una nota a mano: la huella de cada fuente pasa a la de su archivo actual (si se puede leer)."""
    def nueva(m: re.Match) -> str:
        ruta = ruta_fuente_ingesta(root, m.group(2))
        try:
            if ruta is None or not ruta.is_file():
                return m.group(0)
            return f'{m.group(1)}"{m.group(2)}:{ruta.stat().st_size}:{huella_prefijo(ruta)}"'
        except OSError:
            return m.group(0)
    return re.sub(r"""(?m)^([ \t]*-[ \t]*)["']?([a-z0-9][a-z0-9-]*):\d+:[0-9a-f]{64}["']?[ \t]*(?=\r?$)""", nueva, cab)


def lint_project(root: Path, fast: bool = False) -> list[str]:
    avisos: list[str] = []
    mem = root / "memoria"
    cfg = load_config(root)
    if cfg.get("_error"):
        avisos.append(cfg["_error"])
    for patron, maximo in LIMITES.items():
        for f in root.glob(patron):
            n = f.stat().st_size
            if n > maximo:
                avisos.append(f"{f.relative_to(root).as_posix()} pesa {n / KB:.1f} KB; maximo {maximo // KB} KB")
    b = boot_check(root)
    if not b["hard_cap_ok"]:
        avisos.append(f"arranque pesa {b['total_kb']} KB; tope duro {b['hard_cap_kb']} KB")
    dups = find_duplicate_lessons(root)
    if dups:
        avisos.append(f"{len(dups)} leccion(es) duplicada(s) en AGENTS.md (ej: {dups[0][:65]}...)")
    agents_p = root / "AGENTS.md"
    if agents_p.exists() and (mem / "decisiones.jsonl").exists() and "decisiones.md" in read_text(agents_p):
        avisos.append("AGENTS.md aun menciona 'decisiones.md' (el proyecto usa decisiones.jsonl)")
    for f in mem.glob("estado*.md"):
        largas = [i for i, l in enumerate(read_text(f).splitlines(), 1) if len(l) > LINEA_LARGA]
        if largas:
            avisos.append(f"{f.relative_to(root).as_posix()} tiene linea larga ({largas[0]})")

    files, problems = data_files(root, cfg)
    avisos.extend(problems)
    targets = [(n, root / n) for n in ("AGENTS.md", "CLAUDE.md") if (root / n).is_file()] + files
    avisos.extend(scan_secrets(targets))
    avisos.extend(privacidad_avisos(targets, cfg))
    raw, bad = read_decisions_raw(root)
    if bad:
        avisos.append(f"decisiones.jsonl tiene {len(bad)} linea(s) corrupta(s) que se ignoran (lineas {', '.join(map(str, bad[:5]))})")
    _, info = resolve_decisions(raw)
    for old, news in info["forks"].items():
        avisos.append(f"la decision {old} esta sustituida por varias a la vez (bifurcacion): {', '.join(news)}")
    conf = conflict_files(root)
    if conf:
        avisos.append(f"{len(conf)} archivo(s) en conflicto con la nube en memoria/.mem/conflictos (resuelve con: certeza.py nube resolver)")

    notas_con_hoy = []
    for rel, f in files:
        if not rel.endswith(".md"):
            continue
        if rel == "memoria/lecciones.md" or re.fullmatch(r"memoria/estado[^/]*\.md", rel):
            n = len(relative_time_hits(read_text(f)))
            if n:
                avisos.append(f"{rel} usa {n} veces palabras relativas ('hoy'/'ayer'/'mañana')")
        elif rel.startswith("memoria/notas/") and relative_time_hits(read_text(f)):
            notas_con_hoy.append(f.name)
    if notas_con_hoy and not fast:
        avisos.append(f"{len(notas_con_hoy)} notas usan palabras relativas: {', '.join(notas_con_hoy[:4])}")

    indice = mem / "notas" / "MEMORY.md"
    texto_indice = read_text(indice) if indice.exists() else ""
    notas = [p for p in (mem / "notas").glob("*.md") if p.name != "MEMORY.md"] if (mem / "notas").exists() else []
    for n in notas:
        t = read_text(n)
        if indice.exists() and n.name not in texto_indice and "buscador" not in texto_indice.lower():
            avisos.append(f"la nota {n.name} no esta en MEMORY.md")
        m = re.search(r"confirmada:\s*(\d{4}-\d{2}-\d{2})", t) or re.search(r"modified:\s*(\d{4}-\d{2}-\d{2})", t)
        if m and m.group(1) > FECHA_PLANTILLA and not re.search(r"^\s*fuente:", t, re.M):
            avisos.append(f"la nota {n.name} no tiene 'fuente:'")
        if not fast and "historico" not in n.name.lower():
            fecha = time.mktime(time.strptime(m.group(1), "%Y-%m-%d")) if m else n.stat().st_mtime
            dias = int((time.time() - fecha) / 86400)
            if dias > DIAS_CADUCA:
                avisos.append(f"[REVISAR] la nota {n.name} lleva {dias} dias sin confirmarse (>{DIAS_CADUCA}d)")
    if not fast and find_repeated_lessons(root):
        avisos.append(
            f"{len(find_repeated_lessons(root))} grupo(s) de lecciones repetidas candidatas a candado automatico "
            "(ejecuta: python memoria/mem.py lecciones-repetidas)"
        )
    if not fast:
        avisos.extend(find_missing_referenced_paths(root, cfg))
        avisos.extend(r["aviso"] for r in notas_fuente_cambiada(root))
    return avisos


# =====================================================================
# NUBE: marca duradera de pendientes y llamada a certeza.py
# =====================================================================
def cloud_pending_path(root: Path) -> Path:
    return mem_dir(root) / "nube-pendiente"


def mark_cloud_pending(root: Path) -> None:
    write_atomic(cloud_pending_path(root), json.dumps({"ts": time.time(), "n": secrets.token_hex(4)}) + "\n")


def _cloud_configured() -> bool:
    return (Path.home() / ".certeza" / "nube.json").exists() or bool(
        os.environ.get("CERTEZA_GH_REPO") or os.environ.get("CERTEZA_R2_ENDPOINT")
    )


def _certeza_py() -> Path | None:
    cands = []
    if os.environ.get("CERTEZA_HOME"):
        cands.append(Path(os.environ["CERTEZA_HOME"]) / "certeza.py")
    cands.append(Path.home() / "certeza" / "certeza.py")
    return next((c for c in cands if c.exists()), None)


def trigger_cloud_sync(root: Path, direction: str) -> str:
    """push: deja marca duradera y lanza un proceso desacoplado que consolida ediciones.
    pull: sincrono con plazo; el plazo se comprueba antes de tocar archivos locales."""
    if os.environ.get("MEM_NO_AUTO_SYNC") == "1" or not _cloud_configured():
        return ""
    if load_config(root).get("nube") is False:  # interruptor por proyecto en .mem-config.json
        return ""
    if politica_activar(root) == "air-gapped":  # privacidad air-gapped: ni se sube ni se baja nada
        return ""
    certeza_py = _certeza_py()
    if certeza_py is None:
        return ""
    base = [sys.executable, str(certeza_py), "nube", "sync", "--carpeta", str(root), "--silencioso"]
    if direction == "pull":
        try:
            r = subprocess.run(base + ["--direccion", "pull", "--plazo", "5"], capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=20)
            return (r.stdout or "").strip()
        except subprocess.TimeoutExpired:
            return "[AVISO SYNC] La nube no respondio a tiempo; se reintentara en la siguiente sincronizacion."
        except OSError:
            return ""
    try:
        mark_cloud_pending(root)
        # Si ya hay un trabajador subiendo este proyecto, vera la marca: no se lanza otro proceso.
        worker = lock_for(root, "nube-trabajador")
        if not worker.acquire(timeout=0):
            return ""
        worker.release()
        kwargs: dict = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, "stdin": subprocess.DEVNULL}
        if os.name == "nt":
            kwargs["creationflags"] = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
        else:
            kwargs["start_new_session"] = True
        subprocess.Popen(base + ["--direccion", "push", "--consolidar", "8"], **kwargs)
    except OSError:
        pass
    return ""


def _read_sync_state(root: Path) -> dict:
    p = mem_dir(root) / "nube-sync.json"
    if not p.exists():
        return {}
    try:
        data = json.loads(read_text(p))
        return data if isinstance(data, dict) else {"_error": "estado de sincronizacion danado"}
    except (OSError, json.JSONDecodeError):
        return {"_error": "estado de sincronizacion danado"}


def status_report(root: Path) -> dict:
    root = root.resolve()
    cfg = load_config(root)
    info = build_index(root)
    with Ctx(root, index=False) as ctx:
        kinds = dict(ctx.conn.execute("SELECT kind, COUNT(*) FROM docs GROUP BY kind").fetchall())
        gen = _generation(ctx.conn)
    raw, bad = read_decisions_raw(root)
    _, dinfo = resolve_decisions(raw)
    sem_spec = _pick(cfg, "MEM_EMBEDDER", "embedder", SEM_MODELS, None)
    rer_spec = _pick(cfg, "MEM_RERANKER", "reranker", RERANK_MODELS, 6)
    # Que los archivos esten no basta: se cargan para saber si de verdad funcionan.
    # Si ya cargaron bien con estos mismos archivos y versiones no se repite la carga (~1 s cada uno).
    if sem_spec and not _carga_verificada(sem_spec) and get_semantic_ctx(cfg) is None and sem_spec[0] in _LOAD_ERRORS:
        sem_spec = None
    if rer_spec and not _carga_verificada(rer_spec) and get_reranker_ctx(cfg) is None and rer_spec[0] in _LOAD_ERRORS:
        rer_spec = None
    sync = _read_sync_state(root)
    return {
        "motor": MOTOR_VERSION,
        "indice": {"documentos": info["total_docs"], "por_tipo": kinds, "generacion": gen},
        "capa_semantica": {
            "desactivada": os.environ.get("MEM_NO_SEMANTIC") == "1",
            "embedder": sem_spec[0] if sem_spec else None,
            "reranker": rer_spec[0] if rer_spec else None,
            "licencia_reranker": rer_spec[5] if rer_spec else None,
            "errores_carga": dict(_LOAD_ERRORS),
        },
        "decisiones": {"lineas_corruptas": bad, "bifurcaciones": dinfo["forks"]},
        "extra_dirs_problemas": info.get("problemas", []),
        "nube": {
            "desactivada": cfg.get("nube") is False,
            # Con la nube apagada no se sube nada: no hay nada pendiente aunque quede la marca antigua.
            "pendiente_subir": cfg.get("nube") is not False and cloud_pending_path(root).exists(),
            "remote_id": cfg.get("remote_id"),
            "ultimo_ok": sync.get("ultimo_ok"),
            "ultimo_error": sync.get("ultimo_error"),
            "conflictos": conflict_files(root),
            "estado_danado": bool(sync.get("_error")),
        },
    }


# =====================================================================
# PROCEDENCIA DE LOS REGISTROS Y CUARENTENA
# =====================================================================
"""Procedencia {autor, agente, modelo, canal} y confianza (`verificada` | `cuarentena`) de decisiones y notas, segun
docs/esquema-registros.md. Un registro antiguo sin estos campos se lee como `verificada` y sin procedencia. Ninguno
de estos campos entra en el texto que se indexa ni cambia el id: viven en columnas propias del indice (v6).

Prefijo reservado: todo nombre de nivel superior de este modulo empieza por `procedencia_`, `_procedencia_` o
`PROCEDENCIA_`. Todo motor/ se ensambla en un solo archivo y ensamblar_mem.py rechaza los nombres repetidos
entre modulos. Las opciones de consola (--autor, --agente, --modelo, --canal, --confianza y `confirm dec-...`)
estan en motor/cli.py (L20 es el ultimo lote que lo toca); las de lotes posteriores van por _EXTENSIONES_CLI.
"""
PROCEDENCIA_CAMPOS = ("autor", "agente", "modelo", "canal")
PROCEDENCIA_CANALES = ("consola", "mcp", "ingesta", "importar", "servidor")
PROCEDENCIA_CONFIANZAS = ("verificada", "cuarentena")


def procedencia_normalizar(proc) -> dict | None:
    """Objeto {autor, agente, modelo, canal} limpio, o None si no trae nada. Un campo desconocido o un canal fuera
    de la lista lanza DecisionError: lo que no esta en el esquema no se guarda."""
    if proc is None:
        return None
    if not isinstance(proc, dict):
        raise DecisionError("La procedencia debe ser un objeto {autor, agente, modelo, canal}")
    sobran = sorted(str(k) for k in proc if k not in PROCEDENCIA_CAMPOS)
    if sobran:
        raise DecisionError(f"Campos de procedencia no validos: {', '.join(sobran)}")
    out = {k: re.sub(r"\s+", " ", str(proc.get(k) or "")).strip() for k in PROCEDENCIA_CAMPOS}
    if out["canal"] and out["canal"] not in PROCEDENCIA_CANALES:
        raise DecisionError(f"Canal de procedencia no valido: {out['canal']} (usa {' | '.join(PROCEDENCIA_CANALES)})")
    return out if any(out.values()) else None


def procedencia_confianza(valor) -> str:
    """Confianza leida de un registro o de una nota: solo `cuarentena` cuenta; si falta o es otra cosa, `verificada`."""
    return "cuarentena" if str(valor or "").strip().strip("\"'").lower() == "cuarentena" else "verificada"


def procedencia_validar_confianza(valor: str) -> str:
    """Confianza pedida al escribir: vacia (como hoy), `verificada` o `cuarentena`. Otra cosa lanza DecisionError."""
    v = str(valor or "").strip().lower()
    if v and v not in PROCEDENCIA_CONFIANZAS:
        raise DecisionError(f"Confianza no valida: {valor} (usa verificada | cuarentena)")
    return v


def procedencia_de(rec: dict) -> dict:
    """Procedencia de un registro de decisiones.jsonl con los cuatro campos (vacios si es antiguo o esta mal)."""
    proc = rec.get("procedencia") if isinstance(rec, dict) else None
    proc = proc if isinstance(proc, dict) else {}
    return {k: str(proc.get(k) or "") for k in PROCEDENCIA_CAMPOS}


def procedencia_confianza_agente(cfg: dict | None) -> str:
    """`confianza_agente` de .mem-config.json: con que confianza entra lo que escribe un agente. Vacio si falta."""
    v = str((cfg or {}).get("confianza_agente") or "").strip().lower()
    return v if v in PROCEDENCIA_CONFIANZAS else ""


def procedencia_confianza_entrada(cfg: dict | None, proc: dict | None, confianza: str = "") -> str:
    """Confianza con que se guarda un registro nuevo: la pedida o, si lo escribe un agente, `confianza_agente`."""
    confianza = procedencia_validar_confianza(confianza)
    if confianza:
        return confianza
    return procedencia_confianza_agente(cfg) if (proc or {}).get("agente") else ""


def procedencia_confirmador(root: Path, cfg: dict | None = None) -> str:
    """Quien confirma por defecto: user.name de Git del repo de codigo; si no hay, el usuario del sistema."""
    import getpass

    nombre = git_cmd(get_code_repo(root, cfg if cfg is not None else load_config(root)), "config", "user.name")
    if not nombre:
        try:
            nombre = getpass.getuser()
        except Exception:  # sin usuario resoluble (contenedores): se confirma sin autor
            nombre = ""
    return re.sub(r"\s+", " ", nombre or "").strip()


def procedencia_confirmar_decision(root: Path, ref: str, autor: str = "", reindex: bool = True) -> str:
    """Saca una decision de la cuarentena anadiendo una linea (la ultima aparicion gana; nunca se borra nada) con
    `confianza: verificada` y `confirmacion: {por, fecha}`. Si ya estaba verificada no escribe nada."""
    root = root.resolve()
    autor = re.sub(r"\s+", " ", autor or "").strip() or procedencia_confirmador(root)
    hoy = time.strftime("%Y-%m-%d")
    with lock_for(root, "datos"):
        raw, _ = read_decisions_raw(root)
        objetivo = _resolve_decision_ref(resolve_decisions(raw)[0], ref.strip())
        if objetivo is None:
            raise DecisionError(f"No existe la decision {ref}")
        rid = objetivo["id"]
        ultimo = next(r for r in reversed(raw) if r["id"] == rid)
        if procedencia_confianza(ultimo.get("confianza")) == "verificada":
            return f"La decision {rid} ya estaba verificada."
        limpia = ("superseded_by", "reutilizada", "indice_pendiente")
        rec = {k: v for k, v in ultimo.items() if k not in limpia}
        rec["confianza"] = "verificada"
        rec["confirmacion"] = {"por": autor, "fecha": hoy}
        _append_jsonl_atomic(decisions_path(root), [jsonl_line(rec)])
        write_decisions_index(root)
    if reindex:
        build_index(root)
    return f"Confirmada {rid} ({hoy}" + (f", por {autor}" if autor else "") + "): sale de la cuarentena."


def procedencia_de_args(args) -> dict | None:
    """Procedencia de las opciones --autor/--agente/--modelo/--canal de la consola (canal `consola` si falta)."""
    proc = {k: getattr(args, k, "") or "" for k in PROCEDENCIA_CAMPOS}
    if any(proc.values()) and not proc["canal"]:
        proc["canal"] = "consola"
    return procedencia_normalizar(proc)


def procedencia_es_id_decision(ref: str) -> bool:
    return bool(re.fullmatch(r"dec-[0-9a-fA-F]+", str(ref or "").strip()))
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

# Perfiles con datos de clientes o de terceros: ahi un dato personal en la memoria retiene la subida a la nube.
PRIVACIDAD_PERFILES_REGULADOS = frozenset({"despacho", "consultoria"})
PRIVACIDAD_LETRAS_DNI = "TRWAGMYFPDXBNJZSQVHLCKE"
# Dominios de ejemplo (RFC 2606): no son personas reales, no cuentan como correo personal en el lint.
PRIVACIDAD_DOMINIOS_RESERVADOS = ("example.com", "example.org", "example.net")
PRIVACIDAD_TLD_RESERVADOS = frozenset({"example", "test", "invalid", "localhost"})

PRIVACIDAD_TARJETA = _privacidad_re.compile(r"(?<![\w\[-])(?:\d[ -]?){12,18}\d(?![\w-])")
PRIVACIDAD_IBAN = _privacidad_re.compile(
    r"(?<![\w\[])[A-Z]{2}\d{2}(?:[ -]?[A-Z0-9]{4}){2,7}(?:[ -]?[A-Z0-9]{1,3})?(?![\w])", _privacidad_re.I)
PRIVACIDAD_DNI = _privacidad_re.compile(r"(?<![\w\[])(\d{8})[ -]?([A-Za-z])(?![\w])")
PRIVACIDAD_NIE = _privacidad_re.compile(r"(?<![\w\[])([XYZxyz])[ -]?(\d{7})[ -]?([A-Za-z])(?![\w])")
PRIVACIDAD_CIF = _privacidad_re.compile(r"(?<![\w\[])([ABCDEFGHJNPQRSUVW])[ -]?(\d{7})[ -]?([0-9A-J])(?![\w])")
PRIVACIDAD_EMAIL = _privacidad_re.compile(
    r"(?<![\w.+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
PRIVACIDAD_TELEFONO = _privacidad_re.compile(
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
# =====================================================================
# POLITICA DE RED: air-gapped | privado | equipo (F29)
# =====================================================================
"""Guarda de red de privacidad: air-gapped|privado|equipo.

Prefijo reservado: todo nombre de nivel superior de este modulo empieza por `politica_`, `_politica_` o
`POLITICA_`. Todo motor/ se ensambla en un solo archivo y ensamblar_mem.py rechaza los nombres repetidos
entre modulos. Los subcomandos y opciones nuevos se registran en _EXTENSIONES_CLI y los avisos de arranque
en _AL_ARRANCAR (motor/_cabecera.py), sin tocar motor/cli.py.

Modo: clave `privacidad` de memoria/.mem-config.json (docs/esquema-registros.md). Si falta, `privado`, que no
cambia nada de hoy: solo veta el backend `servidor` (centralizado, sin E2EE). Un valor desconocido o un config
danado valen `air-gapped` (falla cerrado). La variable CERTEZA_PRIVACIDAD solo puede endurecer el modo: manda el
mas estricto de los dos. `air-gapped` la exporta para que los procesos hijos (mem.py, mcp_tools.py, certeza.py
nube sync) instalen la misma guarda al cargar el motor.

Guarda de `air-gapped` (por codigo, en este proceso): socket.connect/connect_ex/sendto/bind, create_connection y
getaddrinfo solo aceptan el propio equipo (127.0.0.0/8, ::1, localhost) y sockets Unix; subprocess.Popen y
os.system rechazan los verbos de red de git (fetch, pull, push, clone, ls-remote, remote update...) y gh, curl,
wget, ssh, scp, sftp, claude y codex. El worker semantico local (127.0.0.1) sigue funcionando.
"""

POLITICA_MODOS = ("air-gapped", "privado", "equipo")
POLITICA_POR_DEFECTO = "privado"
POLITICA_ENV = "CERTEZA_PRIVACIDAD"
_POLITICA_RIGOR = {"equipo": 0, "privado": 1, "air-gapped": 2}
# Backends de nube que acepta cada modo. Todos menos `servidor` suben paquetes cifrados de extremo a extremo.
POLITICA_BACKENDS = {
    "air-gapped": frozenset(),
    "privado": frozenset({"github", "gdrive", "carpeta", "s3"}),
    "equipo": frozenset({"github", "gdrive", "carpeta", "s3", "servidor"}),
}
POLITICA_GIT_RED = frozenset({"fetch", "pull", "push", "clone", "ls-remote", "fetch-pack", "send-pack"})
POLITICA_GIT_RED_SUB = {"remote": frozenset({"update", "show", "prune"}), "submodule": frozenset({"update"})}
POLITICA_PROGRAMAS_RED = frozenset({"gh", "curl", "wget", "ssh", "scp", "sftp", "claude", "codex"})
_POLITICA_ENVOLTORIOS = frozenset({"env", "sudo", "nohup", "nice", "time", "start", "call", "exec", "command"})
_POLITICA_SHELLS = frozenset({"cmd", "sh", "bash", "zsh", "dash", "powershell", "pwsh"})
_POLITICA_SHELL_C = frozenset({"-c", "/c", "/k", "-command", "-encodedcommand"})
_POLITICA_GIT_OPC_ARG = frozenset({"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--exec-path",
                                   "--config-env", "--super-prefix"})
_POLITICA_ESTADO: dict = {"modo": None, "originales": None, "env_previo": None, "env_tocado": False}


class politica_ErrorRed(PermissionError):
    """La politica de privacidad del proyecto bloquea esta salida a la red. Es OSError: el codigo que ya trata
    'sin conexion' lo trata igual, sin abrir nada."""
    __qualname__ = "ErrorPoliticaRed"


politica_ErrorRed.__name__ = "ErrorPoliticaRed"


def politica_mas_estricto(*modos) -> str:
    """El modo mas estricto de los dados (vacios fuera). Un valor desconocido cuenta como air-gapped."""
    vistos = [str(m).strip().lower() for m in modos if m is not None and str(m).strip()]
    if not vistos:
        return POLITICA_POR_DEFECTO
    if any(m not in _POLITICA_RIGOR for m in vistos):
        return "air-gapped"
    return max(vistos, key=_POLITICA_RIGOR.__getitem__)


def politica_modo_proyecto(root) -> tuple[str, str]:
    """(modo, origen) del proyecto: `proyecto`, `por defecto`, `config danado` o `valor desconocido`."""
    cfg = load_config(find_project_root(Path(root)))
    if cfg.get("_error"):
        return "air-gapped", "config danado"
    valor = cfg.get("privacidad")
    if valor is None or (isinstance(valor, str) and not valor.strip()):
        return POLITICA_POR_DEFECTO, "por defecto"
    if isinstance(valor, str) and valor.strip().lower() in POLITICA_MODOS:
        return valor.strip().lower(), "proyecto"
    return "air-gapped", "valor desconocido"


def politica_modo_proceso() -> str:
    """Modo en vigor en este proceso: el activado y la variable de entorno, el mas estricto."""
    return politica_mas_estricto(_POLITICA_ESTADO["modo"], os.environ.get(POLITICA_ENV))


def politica_modo(*roots) -> str:
    """Modo que tocaria a estos proyectos en este proceso, sin activar nada."""
    return politica_mas_estricto(_POLITICA_ESTADO["modo"], os.environ.get(POLITICA_ENV),
                                 *(politica_modo_proyecto(r)[0] for r in roots if r))


def politica_activar(*roots) -> str:
    """Fija el modo de este proceso (el mas estricto de proyecto, variable y lo ya activo) y, en air-gapped,
    instala la guarda y exporta la variable para los hijos. Idempotente; nunca relaja un modo ya activo."""
    modo = politica_modo(*roots)
    _POLITICA_ESTADO["modo"] = modo
    if modo == "air-gapped":
        _politica_instalar_guarda()
        if os.environ.get(POLITICA_ENV) != "air-gapped":
            if not _POLITICA_ESTADO["env_tocado"]:
                _POLITICA_ESTADO["env_previo"] = os.environ.get(POLITICA_ENV)
                _POLITICA_ESTADO["env_tocado"] = True
            os.environ[POLITICA_ENV] = "air-gapped"
    return modo


def politica_desactivar() -> None:
    """Quita la guarda y deja el proceso como estaba (para pruebas y para quien incrusta el motor)."""
    import socket

    orig = _POLITICA_ESTADO["originales"]
    if orig is not None:
        for nombre in ("connect", "connect_ex", "sendto", "bind"):
            setattr(socket.socket, nombre, orig[nombre])
        socket.create_connection = orig["create_connection"]
        socket.getaddrinfo = orig["getaddrinfo"]
        subprocess.Popen = orig["Popen"]
        os.system = orig["system"]
    if _POLITICA_ESTADO["env_tocado"]:
        if _POLITICA_ESTADO["env_previo"] is None:
            os.environ.pop(POLITICA_ENV, None)
        else:
            os.environ[POLITICA_ENV] = _POLITICA_ESTADO["env_previo"]
    _POLITICA_ESTADO.update(modo=None, originales=None, env_previo=None, env_tocado=False)


def politica_guarda_activa() -> bool:
    import socket

    orig = _POLITICA_ESTADO["originales"]
    return bool(orig) and getattr(socket.socket.connect, "_politica", False) \
        and getattr(socket.getaddrinfo, "_politica", False) and getattr(subprocess.Popen, "_politica", False)


def politica_direccion_local(host) -> bool:
    """True si `host` es el propio equipo: 127.0.0.0/8, ::1 (tambien ::ffff:127.x) o localhost."""
    import ipaddress

    if host is None:
        return True
    if isinstance(host, (bytes, bytearray)):
        host = bytes(host).decode("ascii", "replace")
    h = str(host).strip().strip("[]").lower().split("%", 1)[0]
    if h in ("localhost", "localhost.", "ip6-localhost", "ip6-loopback"):
        return True
    try:
        ip = ipaddress.ip_address(h)
    except ValueError:
        return False
    if ip.is_loopback:
        return True
    mapeada = getattr(ip, "ipv4_mapped", None)
    return bool(mapeada and mapeada.is_loopback)


def _politica_error(que: str) -> politica_ErrorRed:
    return politica_ErrorRed(f"Politica de privacidad air-gapped: no se permite {que}. Solo se admite el propio equipo "
                             "(127.0.0.1, ::1, localhost). Para cambiarla: certeza politica fijar privado")


def _politica_comprobar_destino(family, address, que: str) -> None:
    import socket

    if family == getattr(socket, "AF_UNIX", object()):
        return
    if family not in (socket.AF_INET, socket.AF_INET6):
        raise _politica_error(f"{que} por una familia de red no local ({family!r})")
    host = address[0] if isinstance(address, tuple) and address else address
    if not politica_direccion_local(host):
        raise _politica_error(f"{que} a {host!r}")


def _politica_programa(tok: str) -> str:
    nombre = re.split(r"[\\/]", str(tok).strip().strip("\"'"))[-1].lower()
    for ext in (".exe", ".cmd", ".bat", ".com", ".ps1"):
        if nombre.endswith(ext):
            return nombre[: -len(ext)]
    return nombre


def _politica_motivo_tokens(toks: list) -> str:
    toks = [str(t).strip().strip("\"'") for t in toks if str(t).strip()]
    i = 0
    while i < len(toks) and (_politica_programa(toks[i]) in _POLITICA_ENVOLTORIOS
                             or re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", toks[i])):
        i += 1
    if i >= len(toks):
        return ""
    prog = _politica_programa(toks[i])
    if prog in POLITICA_PROGRAMAS_RED:
        return prog
    if prog in _POLITICA_SHELLS:
        for j in range(i + 1, len(toks)):
            if toks[j].lower() in _POLITICA_SHELL_C:
                return politica_comando_de_red(" ".join(toks[j + 1:]))
        return ""
    if prog != "git":
        return ""
    j = i + 1
    while j < len(toks) and toks[j].startswith("-"):
        j += 2 if toks[j] in _POLITICA_GIT_OPC_ARG else 1
    verbo = toks[j].lower() if j < len(toks) else ""
    resto = [t.lower() for t in toks[j + 1:] if not t.startswith("-")]
    if verbo in POLITICA_GIT_RED:
        return f"git {verbo}"
    if resto and resto[0] in POLITICA_GIT_RED_SUB.get(verbo, ()):
        return f"git {verbo} {resto[0]}"
    return ""


def politica_comando_de_red(args) -> str:
    """Motivo si la orden saldria a la red (git fetch/push..., gh, curl...); "" si es local."""
    import shlex

    if isinstance(args, (str, bytes, os.PathLike)):
        listas = []
        for trozo in re.split(r"&&|\|\||[;|&\n]", os.fsdecode(args)):
            try:
                listas.append(shlex.split(trozo, posix=os.name != "nt"))
            except ValueError:
                listas.append(trozo.split())
    else:
        try:
            listas = [[os.fsdecode(a) if isinstance(a, (bytes, os.PathLike)) else str(a) for a in args]]
        except TypeError:
            return ""
    for toks in listas:
        motivo = _politica_motivo_tokens(toks)
        if motivo:
            return motivo
    return ""


def politica_comprobar_subproceso(args, executable=None) -> None:
    if politica_modo_proceso() != "air-gapped":
        return
    motivo = politica_comando_de_red(args)
    if not motivo and executable and _politica_programa(os.fsdecode(executable)) in POLITICA_PROGRAMAS_RED:
        motivo = _politica_programa(os.fsdecode(executable))
    if motivo:
        raise _politica_error(f"el comando de red `{motivo}`")


def _politica_instalar_guarda() -> None:
    import socket

    if _POLITICA_ESTADO["originales"] is not None:
        return
    orig = {"connect": socket.socket.connect, "connect_ex": socket.socket.connect_ex, "sendto": socket.socket.sendto,
            "bind": socket.socket.bind, "create_connection": socket.create_connection,
            "getaddrinfo": socket.getaddrinfo, "Popen": subprocess.Popen, "system": os.system}

    def connect(self, address):
        _politica_comprobar_destino(self.family, address, "la conexion")
        return orig["connect"](self, address)

    def connect_ex(self, address):
        _politica_comprobar_destino(self.family, address, "la conexion")
        return orig["connect_ex"](self, address)

    def sendto(self, data, *args):
        if args:
            _politica_comprobar_destino(self.family, args[-1], "el envio")
        return orig["sendto"](self, data, *args)

    def bind(self, address):
        _politica_comprobar_destino(self.family, address, "escuchar en")
        return orig["bind"](self, address)

    def create_connection(address, *args, **kwargs):
        if not politica_direccion_local(address[0] if isinstance(address, tuple) and address else address):
            raise _politica_error(f"la conexion a {address[0]!r}")
        return orig["create_connection"](address, *args, **kwargs)

    def getaddrinfo(host, *args, **kwargs):
        if not politica_direccion_local(host):
            raise _politica_error(f"la resolucion DNS de {host!r}")
        return orig["getaddrinfo"](host, *args, **kwargs)

    class Popen(orig["Popen"]):
        _politica = True

        def __init__(self, args, *a, **kw):
            politica_comprobar_subproceso(args, kw.get("executable"))
            super().__init__(args, *a, **kw)

    def system(command):
        politica_comprobar_subproceso(command)
        return orig["system"](command)

    for fn in (connect, connect_ex, sendto, bind, create_connection, getaddrinfo, system):
        fn._politica = True
    socket.socket.connect, socket.socket.connect_ex = connect, connect_ex
    socket.socket.sendto, socket.socket.bind = sendto, bind
    socket.create_connection, socket.getaddrinfo = create_connection, getaddrinfo
    subprocess.Popen, os.system = Popen, system
    _POLITICA_ESTADO["originales"] = orig


def politica_exigir_red(accion: str) -> None:
    """Para las ordenes que solo sirven con red (descargar modelos, dar de alta Google, llamar a un modelo):
    en air-gapped fallan antes de empezar, con un mensaje claro."""
    if politica_modo_proceso() == "air-gapped":
        raise _politica_error(accion)


def politica_comprobar_backend(tipo: str) -> None:
    modo = politica_modo_proceso()
    tipo = str(tipo or "github")
    if modo == "air-gapped":
        raise _politica_error(f"la nube ({tipo})")
    if tipo in POLITICA_BACKENDS["equipo"] and tipo not in POLITICA_BACKENDS.get(modo, frozenset()):
        raise politica_ErrorRed(f"Politica de privacidad {modo}: el backend '{tipo}' no esta permitido (solo "
                                f"{', '.join(sorted(POLITICA_BACKENDS.get(modo, ())))}). 'servidor' guarda los "
                                "datos sin cifrado de extremo a extremo; solo se acepta en modo equipo.")


def politica_entorno_hijo(env: dict, root=None) -> dict:
    """Prepara el entorno de un proceso hijo que trabaja en `root`: si le toca air-gapped, lo hereda."""
    if politica_modo(*([root] if root else [])) == "air-gapped":
        env[POLITICA_ENV] = "air-gapped"
    return env


def politica_variable_externa():
    """CERTEZA_PRIVACIDAD tal como llego a este proceso, sin la que exporta la propia guarda."""
    return _POLITICA_ESTADO["env_previo"] if _POLITICA_ESTADO["env_tocado"] else os.environ.get(POLITICA_ENV)


def politica_informe(root=None) -> dict:
    modo_p, origen = politica_modo_proyecto(root) if root else (None, "sin proyecto")
    modo = politica_modo(*([root] if root else []))
    return {
        "modo": modo,
        "modo_proyecto": modo_p,
        "origen": origen if modo_p is None or modo == modo_p else (POLITICA_ENV if politica_variable_externa()
                                                                    else "proceso"),
        "variable": politica_variable_externa() or None,
        "backends_permitidos": sorted(POLITICA_BACKENDS.get(modo, ())),
        "guarda_activa": politica_guarda_activa(),
        "guarda_necesaria": modo == "air-gapped",
    }


def _politica_al_arrancar(root: Path) -> list:
    politica_activar(root)
    return []


_AL_ARRANCAR.append(_politica_al_arrancar)
if os.environ.get(POLITICA_ENV, "").strip():  # hijo de un proceso con politica: la guarda llega con el motor
    politica_activar()
# =====================================================================
# CONSULTA A FECHA (F18 + F42: --a-fecha y a_fecha del MCP)
# =====================================================================
"""Consulta a una fecha: que decia la memoria el dia AAAA-MM-DD.

- Decisiones: se reconstruye la cadena de sustituciones tal como se escribio (primera aparicion de cada id en
  decisiones.jsonl). En la fecha manda el ultimo eslabon creado ese dia o antes; una decision sustituida despues
  si estaba vigente, y una creada despues aun no existia. Una anulada o superada sin fecha da "no consta".
- Notas y documentos: la version del ultimo commit de Git con fecha (de commit) igual o anterior. Sin Git o sin
  commits de esa fecha o anteriores, "no consta": nunca se ensena el texto de hoy como si fuera el de entonces.
- Sin `a_fecha` nada cambia: el manejador de la CLI devuelve False y `ask` sigue su flujo de siempre.

Prefijo reservado: todo nombre de nivel superior de este modulo empieza por `temporal_`, `_temporal_` o
`TEMPORAL_`. Todo motor/ se ensambla en un solo archivo y ensamblar_mem.py rechaza los nombres repetidos
entre modulos. Los subcomandos y opciones nuevos se registran en _EXTENSIONES_CLI y los avisos de arranque
en _AL_ARRANCAR (motor/_cabecera.py), sin tocar motor/cli.py.
"""
TEMPORAL_FECHA_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
TEMPORAL_COMMIT_RE = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
TEMPORAL_TEXTO = frozenset({".md", ".txt", ".csv", ".tsv"})
TEMPORAL_MAX_BYTES = 5 * 1024 * 1024
TEMPORAL_CANDIDATOS = 5
TEMPORAL_GIT_PLAZO = 5
TEMPORAL_CORTES_RE = re.compile(r"\s*(?:\[…\]|…|\.\.\.)\s*")
TEMPORAL_SIN_VERSION = {
    "sin_git": "el proyecto no tiene historial de Git",
    "sin_historial": "Git no guarda ninguna versión de esa fecha o anterior",
    "binario": "Git no guarda su texto legible",
    "grande": "la versión de Git es demasiado grande",
}


def temporal_validar_fecha(valor) -> str:
    """AAAA-MM-DD de calendario real o ValueError. Es lo unico que llega a los argumentos de git."""
    if not isinstance(valor, str) or not TEMPORAL_FECHA_RE.fullmatch(valor):
        raise ValueError("la fecha debe tener el formato AAAA-MM-DD")
    try:
        time.strptime(valor, "%Y-%m-%d")
    except ValueError:
        raise ValueError(f"la fecha {valor} no existe") from None
    return valor


def _temporal_fecha_de(rec: dict) -> str:
    m = TEMPORAL_FECHA_RE.match(str(rec.get("date") or ""))
    return m.group(0) if m else ""


# ---------------------------------------------------------------------
# Decisiones
# ---------------------------------------------------------------------
def temporal_cadenas(raw: list[dict]) -> dict:
    """Historia de decisiones.jsonl: primera y ultima aparicion de cada id, el predecesor con que nacio cada una y
    sus sucesoras en orden de archivo. La ultima aparicion solo cuenta para saber si se anulo."""
    primero: dict[str, dict] = {}
    ultimo: dict[str, dict] = {}
    for rec in raw:
        primero.setdefault(rec["id"], rec)
        ultimo[rec["id"]] = rec
    pred = {rid: str(rec.get("supersedes") or "") for rid, rec in primero.items()}
    suc: dict[str, list[str]] = {}
    for rid, old in pred.items():
        if old:
            suc.setdefault(old, []).append(rid)
    estado = {r["id"]: r["status"] for r in resolve_decisions(raw)[0]}
    return {"primero": primero, "ultimo": ultimo, "pred": pred, "suc": suc, "estado": estado}


def _temporal_anulada(cad: dict, rid: str) -> bool:
    return str(cad["ultimo"][rid].get("status", "")).lower() == "anulada"


def temporal_decision_a_fecha(cad: dict, did: str, fecha: str) -> dict:
    """Que decision de la cadena de `did` estaba vigente en `fecha`. Devuelve {"estado": ...} con estado:
    vigente (id, rec, despues), no_existia (id, fecha), no_consta (id, motivo) o desconocida."""
    if did not in cad["primero"]:
        return {"estado": "desconocida", "id": did}
    vistos: set[str] = set()
    cur = did
    while True:  # hacia atras: la primera de la cadena que ya existia en la fecha
        f = _temporal_fecha_de(cad["primero"][cur])
        if not f:
            return {"estado": "no_consta", "id": cur, "motivo": "no consta la fecha de la decisión"}
        if f <= fecha:
            break
        vistos.add(cur)
        ant = cad["pred"].get(cur, "")
        if not ant or ant not in cad["primero"] or ant in vistos:
            return {"estado": "no_existia", "id": cur, "fecha": f}  # la mas antigua de la cadena
        cur = ant
    vistos = set()  # atras solo pasa por las posteriores a la fecha y delante solo por las anteriores
    while True:  # hacia delante: la ultima sustituta creada ese dia o antes
        vistos.add(cur)
        sig = [s for s in cad["suc"].get(cur, []) if s not in vistos
               and _temporal_fecha_de(cad["primero"][s]) and _temporal_fecha_de(cad["primero"][s]) <= fecha]
        if not sig:
            break
        cur = sig[-1]
    if _temporal_anulada(cad, cur):
        return {"estado": "no_consta", "id": cur,
                "motivo": "se anuló después y no consta si seguía vigente en esa fecha"}
    luego = sorted((_temporal_fecha_de(cad["primero"][s]), s) for s in cad["suc"].get(cur, [])
                   if _temporal_fecha_de(cad["primero"][s]) > fecha and not _temporal_anulada(cad, s))
    if not luego and cad["estado"].get(cur) == "overturned":
        return {"estado": "no_consta", "id": cur,
                "motivo": "se marcó como superada sin fecha y no consta si seguía vigente en esa fecha"}
    despues = f"sustituida el {luego[0][0]} por {luego[0][1]}" if luego else "sigue vigente"
    return {"estado": "vigente", "id": cur, "rec": cad["primero"][cur], "despues": despues}


# ---------------------------------------------------------------------
# Notas con historial de Git
# ---------------------------------------------------------------------
def _temporal_git(root: Path, *args: str) -> bytes | None:
    """git sin shell, sin firmas (gpg.program de un repo ajeno no se ejecuta), sin prompts y con rutas literales."""
    git = exe_sin_cwd("git")  # motor/util.py: en Windows, nunca un git.exe de la carpeta actual
    if git is None:
        return None
    cmd = [git, "--literal-pathspecs", "-c", "log.showSignature=false", "-c", "core.quotepath=off",
           "-C", str(root), *args]
    try:
        r = subprocess.run(cmd, capture_output=True, stdin=subprocess.DEVNULL, timeout=TEMPORAL_GIT_PLAZO,
                           env=dict(os.environ, GIT_TERMINAL_PROMPT="0", GIT_OPTIONAL_LOCKS="0"))
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout if r.returncode == 0 else None


def temporal_version_git(root: Path, rel: str, fecha: str) -> dict:
    """Texto de `rel` (relativa a `root`) en el ultimo commit con fecha <= `fecha`. {"estado": "ok", "commit",
    "fecha", "texto"} o {"estado": sin_git | sin_historial | binario | grande}."""
    fecha = temporal_validar_fecha(fecha)
    rel = str(rel or "").replace("\\", "/")
    partes = rel.split("/")
    if (not rel or rel.startswith(("-", "/", ":")) or ".." in partes or any(ord(c) < 32 for c in rel)
            or re.match(r"^[A-Za-z]:", rel)):
        return {"estado": "sin_historial"}
    if Path(rel).suffix.lower() not in TEMPORAL_TEXTO:
        return {"estado": "binario"}
    dentro = _temporal_git(root, "rev-parse", "--is-inside-work-tree")
    if dentro is None or dentro.strip() != b"true":
        return {"estado": "sin_git"}
    log = _temporal_git(root, "log", "--format=%H %cs", "--", rel)
    commit, fcommit = "", ""
    for linea in (log or b"").decode("ascii", "replace").splitlines():
        h, _, f = linea.strip().partition(" ")
        if TEMPORAL_COMMIT_RE.fullmatch(h) and TEMPORAL_FECHA_RE.fullmatch(f) and f <= fecha:
            commit, fcommit = h, f
            break
    if not commit:
        return {"estado": "sin_historial"}
    obj = f"{commit}:./{rel}"
    tam = _temporal_git(root, "cat-file", "-s", obj)
    if tam is None or not tam.strip().isdigit():
        return {"estado": "sin_historial"}
    if int(tam.strip()) > TEMPORAL_MAX_BYTES:
        return {"estado": "grande"}
    data = _temporal_git(root, "cat-file", "blob", obj)
    if data is None:
        return {"estado": "sin_historial"}
    return {"estado": "ok", "commit": commit, "fecha": fcommit, "texto": decode_text(data)}


def _temporal_normal(texto: str) -> str:
    return " ".join((texto or "").split())


def _temporal_mismo_pasaje(pasaje: str, texto: str) -> bool:
    """El pasaje que dio `ask` hoy esta tal cual en la version antigua (cada trozo, quitando la seccion delante)."""
    hist = _temporal_normal(texto)
    trozos = [t for t in (_temporal_normal(x) for x in TEMPORAL_CORTES_RE.split(pasaje or "")) if len(t) >= 8]
    if not trozos:
        return False
    return all(t in hist or (": " in t and len(t.split(": ", 1)[1]) >= 8 and t.split(": ", 1)[1] in hist)
               for t in trozos)


# ---------------------------------------------------------------------
# ask a fecha
# ---------------------------------------------------------------------
def _temporal_candidatos(ctx: Ctx, base: dict, query: str) -> list[tuple[str, str, str]]:
    """(id, banda, pasaje de hoy) en el orden de `ask`. Si `ask` no ve nada, las decisiones ya sustituidas que
    encaja la busqueda (ask no las mira, y en la fecha pedida pudieron estar vigentes)."""
    if base["estado"] == "respuesta":
        return [(i, base["banda"] if k == 0 else "VERIFICA", base["pasaje"] if k == 0 else "")
                for k, i in enumerate(base["ids"])]
    if base["estado"] == "premisa_desmentida":
        return [(base["desmiente"]["id"], "VERIFICA", base["desmiente"]["pasaje"])]
    if base.get("candidatos"):
        return [(c["id"], "VERIFICA", c.get("pasaje") or "") for c in base["candidatos"]]
    res = search_ctx(ctx, query, limit=TEMPORAL_CANDIDATOS, include_overturned=True)
    return [(r["id"], "VERIFICA", "") for r in res["results"]
            if r["kind"] == "decision" and r["status"] == "overturned"]


def temporal_ask_ctx(ctx: Ctx, query: str, a_fecha: str, limit: int = 3, max_chars: int = ASK_MAX_CHARS,
                     alts: list[str] | None = None, decisiones: list[dict] | None = None,
                     permitidos: set | None = None, cache: bool = False) -> dict:
    """`ask` a la fecha `a_fecha`. `decisiones` (registros crudos) y `permitidos` (rutas que se pueden leer de Git)
    los pasa el MCP desde su proyeccion verificada; la CLI lee decisiones.jsonl."""
    fecha = temporal_validar_fecha(a_fecha)
    base = ask_ctx(ctx, query, limit, max_chars, alts, cache=cache)
    cad = temporal_cadenas(read_decisions_raw(ctx.root)[0] if decisiones is None else decisiones)
    terms = _query_terms(tokenize_query(query), ctx.syn)
    motivos: list[str] = []
    citados: list[str] = []
    out = {"a_fecha": fecha, "estado": "no_consta", "banda": "NO CONSTA", "top": None, "ids": [], "pasaje": "",
           "motivos": motivos, "estado_hoy": base["estado"], "meta": base["meta"]}
    for did, banda, pasaje_hoy in _temporal_candidatos(ctx, base, query)[:TEMPORAL_CANDIDATOS]:
        row = ctx.conn.execute("SELECT kind, file, title FROM docs WHERE id = ?", (did,)).fetchone()
        if row is None:
            continue
        kind, rel, titulo = row
        if kind == "decision":
            r = temporal_decision_a_fecha(cad, did, fecha)
            if r["estado"] == "desconocida":
                continue
            fila = ctx.conn.execute("SELECT title FROM docs WHERE id = ?", (r["id"],)).fetchone()
            tit = fila[0] if fila else str(cad["primero"][r["id"]].get("title", ""))
            citados.append(r["id"])
            if r["estado"] == "no_existia":
                motivos.append(f"[{r['id']}] {tit} aún no existía (es del {r['fecha']})")
                continue
            if r["estado"] == "no_consta":
                motivos.append(f"[{r['id']}] {tit} {r['motivo']}")
                break
            rec = r["rec"]
            detalle = f"decisión del {_temporal_fecha_de(rec)}, vigente en esa fecha; {r['despues']}"
            out.update(estado="respuesta", banda=banda, pasaje=str(rec.get("decision") or ""), origen="decision",
                       top={"id": r["id"], "kind": kind, "file": rel, "title": tit, "detalle": detalle})
            break
        if permitidos is not None and rel not in permitidos:
            continue
        v = temporal_version_git(ctx.root, rel, fecha)
        citados.append(did)
        if v["estado"] != "ok":
            motivos.append(f"no consta qué decía [{did}] {titulo} ({rel}) en esa fecha: "
                           f"{TEMPORAL_SIN_VERSION[v['estado']]}")
            break
        _, cuerpo = parse_frontmatter(v["texto"])
        if pasaje_hoy and _temporal_mismo_pasaje(pasaje_hoy, cuerpo):
            pasaje = pasaje_hoy
        else:
            banda = "VERIFICA"
            pasaje = extract_passage(cuerpo, "", terms, max_chars, head=titulo) or ""
            if not pasaje.strip() or not _unit_hits(pasaje, terms):
                motivos.append(f"[{did}] {titulo}: la versión del {v['fecha']} no habla de esto")
                continue
        detalle = f"versión del commit {v['commit'][:10]} del {v['fecha']}"
        out.update(estado="respuesta", banda=banda, pasaje=pasaje, origen="git", commit=v["commit"],
                   top={"id": did, "kind": kind, "file": rel, "title": titulo, "detalle": detalle})
        break
    if out["top"] is not None:
        t = out["top"]
        citados = [t["id"]]
        out["texto"] = (f"[A FECHA {fecha}] " + ("[VERIFICA] " if out["banda"] != "FIRME" else "")
                        + f"[{t['id']}] {t['title']} ({t['detalle']}): {out['pasaje']}")
    else:
        out["texto"] = f"[A FECHA {fecha}] No consta: " + ("; ".join(motivos) if motivos else "sin resultados") + "."
    out["ids"] = list(dict.fromkeys(citados))
    return out


def temporal_ask(root: Path, query: str, a_fecha: str, limit: int = 3, max_chars: int = ASK_MAX_CHARS,
                 alts: list[str] | None = None) -> dict:
    fecha = temporal_validar_fecha(a_fecha)
    return _ejecutar_con_indice_sano(root, lambda ctx: temporal_ask_ctx(ctx, query, fecha, limit, max_chars, alts))


def _temporal_tipo_fecha(valor: str) -> str:
    try:
        return temporal_validar_fecha(valor)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from None


def _temporal_registrar_cli(sub, parsers):
    parsers["ask"].add_argument("--a-fecha", dest="a_fecha", type=_temporal_tipo_fecha, default=None,
                                metavar="AAAA-MM-DD",
                                help="Responde con lo que decia la memoria ese dia (decisiones y versiones de Git)")
    return {"ask": _temporal_manejar_ask}


def _temporal_manejar_ask(root: Path, args) -> bool:
    """`ask --a-fecha`: la respuesta de esa fecha. Sin la opcion no hace nada y `ask` sale como siempre."""
    if getattr(args, "a_fecha", None) is None:
        return False
    out = temporal_ask(root, args.query, args.a_fecha, limit=args.limit, max_chars=args.max_chars, alts=args.alt)
    print(json.dumps(out, ensure_ascii=False, indent=2) if args.json else out["texto"])
    return True


_EXTENSIONES_CLI.append(_temporal_registrar_cli)
# =====================================================================
# CAPAS DE MEMORIA: proyecto | privada | equipo (F16)
# =====================================================================
"""Capas de memoria: proyecto (la de siempre), privada (local, opcional) y equipo (certeza-server remoto).

Prefijo reservado: todo nombre de nivel superior de este modulo empieza por `capa_`, `_capa_` o
`CAPA_`. Todo motor/ se ensambla en un solo archivo y ensamblar_mem.py rechaza los nombres repetidos
entre modulos. Los subcomandos y opciones nuevos se registran en _EXTENSIONES_CLI y los avisos de arranque
en _AL_ARRANCAR (motor/_cabecera.py), sin tocar motor/cli.py.

Configuracion (clave `capas` de memoria/.mem-config.json; si falta o esta vacia, todo sale igual que siempre):
    "capas": {
      "privada": {"carpeta": "../notas-privadas"},
      "equipo": {"url": "https://memoria.ejemplo.org", "clave_archivo": "~/.certeza/equipo.txt", "timeout": 3}
    }
- `privada`: otra raiz de memoria (con su propio `memoria/`), relativa al proyecto o absoluta. Nunca dentro del
  `memoria/` del proyecto (lo indexaria la capa proyecto y lo subiria la nube) ni en ~/.certeza. Solo se lee en
  local: nunca va al servidor, a la nube, al federado (ask-todos) ni a otro proyecto.
- `equipo`: `POST /v1/ask` y `/v1/expand` de certeza-server con urllib (sin dependencias). Solo con
  `privacidad: equipo`; en `privado` y `air-gapped` queda bloqueada por codigo antes de abrir ninguna conexion.
  `https://` salvo en el propio equipo. La credencial se lee de `clave_archivo` (nunca va en el config), que solo
  puede ser un archivo dentro de ~/.certeza/ (ruta real, sin escapes por enlaces) y nunca la clave maestra de la
  nube: un config ajeno no puede mandar como credencial `~/.git-credentials` ni otro archivo cualquiera. Sin
  redirecciones (la credencial no viaja a otro host). Si tarda o falla, la capa queda "no disponible" y la
  respuesta local sale igual.
- Cada capa se busca con su propio indice: nunca se comparan puntuaciones BM25 entre capas. Se ordenan por banda
  (FIRME o premisa desmentida, VERIFICA, zona gris, sin resultados, no disponible) y, a igual banda, por capa
  (proyecto, privada, equipo). Cada bloque lleva `[capa: ...]` en texto y el campo `capa` en JSON.
- `expand privada:<id>` y `expand equipo:<id>` amplian una cita de esas capas (CLI y MCP).
"""

CAPA_NOMBRES = ("proyecto", "privada", "equipo")  # orden = prioridad a igual banda
CAPA_TIMEOUT = 3.0
CAPA_TIMEOUT_MAX = 10.0
CAPA_RESPUESTA_MAX = 256 * 1024
CAPA_TEXTO_MAX = 8 * 1024
_CAPA_CONTROL_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


def capa_config(root, cfg: dict | None = None) -> dict:
    """Capas extra configuradas y validadas: {"privada": {"carpeta", "error"}, "equipo": {...}}. Vacio = solo la
    capa proyecto (comportamiento de siempre). `cfg` permite pasar un config ya leido (el MCP lo lee seguro)."""
    root = Path(root)
    if cfg is None:
        cfg = load_config(root)
    if not isinstance(cfg, dict) or cfg.get("_error") or cfg.get("_corrupto"):
        return {}
    capas = cfg.get("capas")
    if not isinstance(capas, dict):
        return {}
    out: dict = {}
    priv = capas.get("privada")
    if isinstance(priv, dict) and priv.get("activa", True) is not False and priv.get("carpeta"):
        out["privada"] = _capa_validar_privada(root, priv.get("carpeta"))
    eq = capas.get("equipo")
    if isinstance(eq, dict) and eq.get("activa", True) is not False and eq.get("url"):
        out["equipo"] = _capa_validar_equipo(root, eq)
    return out


def _capa_dentro(p: Path, base: Path) -> bool:
    a, b = os.path.normcase(str(p)), os.path.normcase(str(base))
    return a == b or a.startswith(b.rstrip("\\/") + os.sep)


def _capa_validar_privada(root: Path, carpeta) -> dict:
    if not isinstance(carpeta, str) or not carpeta.strip():
        return {"carpeta": None, "error": "la carpeta debe ser una ruta"}
    p = Path(carpeta.strip()).expanduser()
    try:
        p = (p if p.is_absolute() else root / p).resolve()
        raiz = root.resolve()
    except OSError:
        return {"carpeta": None, "error": "la carpeta no se puede resolver"}
    if p == raiz or _capa_dentro(p, raiz / "memoria"):
        return {"carpeta": None, "error": "la carpeta privada no puede ser el proyecto ni estar dentro de memoria/"}
    if _capa_dentro(p, Path.home() / ".certeza"):
        return {"carpeta": None, "error": "la carpeta de credenciales de certeza no es una capa"}
    if not (p / "memoria").is_dir():
        return {"carpeta": None, "error": "la carpeta privada necesita su propia carpeta memoria/"}
    return {"carpeta": p, "error": ""}


def _capa_clave_no_permitida(ruta: Path) -> str:
    """Motivo si `ruta` no es un archivo de ~/.certeza/ apto como credencial; vacio si vale."""
    try:
        base = Path(os.path.realpath(Path.home() / ".certeza"))
        real = Path(os.path.realpath(ruta))
    except (OSError, ValueError):
        return "clave_archivo no se puede resolver"
    if not _capa_dentro(real, base) or os.path.normcase(str(real)) == os.path.normcase(str(base)):
        return "clave_archivo debe ser un archivo dentro de ~/.certeza/"
    if _capa_dentro(real, base / "llaveros") or real.name.lower() in ("nube.json", "rotacion-clave.json"):
        return "clave_archivo no puede ser la clave maestra ni el llavero de la nube"
    return ""


def _capa_validar_equipo(root: Path, eq: dict) -> dict:
    url = str(eq.get("url") or "").strip().rstrip("/")
    parte = urllib.parse.urlsplit(url)
    error = ""
    if parte.scheme not in ("https", "http") or not parte.hostname or parte.username or parte.password:
        error = "url no valida"
    elif parte.scheme == "http" and not politica_direccion_local(parte.hostname):
        error = "exige https:// salvo en el propio equipo"
    try:
        timeout = float(eq.get("timeout", CAPA_TIMEOUT))
    except (TypeError, ValueError):
        timeout = CAPA_TIMEOUT
    timeout = min(max(timeout, 0.2), CAPA_TIMEOUT_MAX) if timeout == timeout else CAPA_TIMEOUT
    clave = eq.get("clave_archivo")
    ruta = None
    if isinstance(clave, str) and clave.strip():
        ruta = Path(clave.strip()).expanduser()
        ruta = ruta if ruta.is_absolute() else root / ruta
        motivo = _capa_clave_no_permitida(ruta)
        if motivo:
            ruta, error = None, error or motivo
    elif not error:
        error = "falta clave_archivo"
    return {"url": url, "clave_archivo": ruta, "timeout": timeout, "error": error}


class capa_NoDisponible(Exception):
    """La capa de equipo no responde o no esta permitida. `motivo` es corto y nunca lleva la credencial."""

    def __init__(self, motivo: str):
        super().__init__(motivo)
        self.motivo = motivo


def _capa_opener():
    import urllib.request

    class SinRedirecciones(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *a, **k):  # una redireccion no se sigue: la credencial no sale a otro host
            return None

    return urllib.request.build_opener(SinRedirecciones)


def capa_equipo_peticion(root, eq: dict, ruta: str, cuerpo: dict) -> dict:
    """POST JSON a certeza-server. Comprueba la politica ANTES de abrir nada: solo `privacidad: equipo`."""
    import urllib.error
    import urllib.request

    modo = politica_modo(root)
    if modo != "equipo":
        raise capa_NoDisponible(f"bloqueada por la privacidad {modo}; solo funciona con privacidad: equipo")
    if eq.get("error"):
        raise capa_NoDisponible(f"mal configurada: {eq['error']}")
    if not isinstance(eq.get("clave_archivo"), Path) or _capa_clave_no_permitida(eq["clave_archivo"]):
        raise capa_NoDisponible("mal configurada: clave_archivo debe ser un archivo dentro de ~/.certeza/")
    try:
        clave = eq["clave_archivo"].read_text(encoding="utf-8-sig").strip()
    except (OSError, UnicodeError):
        raise capa_NoDisponible("no se puede leer clave_archivo") from None
    if not clave or len(clave) > 8192 or any(c.isspace() for c in clave):
        raise capa_NoDisponible("clave_archivo no tiene una credencial valida")
    req = urllib.request.Request(eq["url"] + ruta, data=json.dumps(cuerpo, ensure_ascii=False).encode("utf-8"),
                                 method="POST", headers={"Authorization": f"Bearer {clave}",
                                                         "Content-Type": "application/json",
                                                         "Accept": "application/json",
                                                         "User-Agent": f"certeza/{MOTOR_VERSION}"})
    try:
        with _capa_opener().open(req, timeout=eq["timeout"]) as r:
            raw = r.read(CAPA_RESPUESTA_MAX + 1)
    except urllib.error.HTTPError as exc:
        motivo = {401: "credencial rechazada", 403: "acceso denegado", 429: "cuota agotada"}.get(exc.code)
        raise capa_NoDisponible(motivo or f"el servidor respondio {exc.code}") from None
    except (TimeoutError, OSError) as exc:  # URLError, socket.timeout y ErrorPoliticaRed son OSError
        lento = isinstance(exc, TimeoutError) or "timed out" in str(exc).lower()
        raise capa_NoDisponible("tiempo agotado" if lento else "sin conexion") from None
    if len(raw) > CAPA_RESPUESTA_MAX:
        raise capa_NoDisponible("respuesta demasiado grande")
    try:
        datos = json.loads(raw.decode("utf-8"))
    except (UnicodeError, ValueError):
        raise capa_NoDisponible("respuesta no valida") from None
    if not isinstance(datos, dict):
        raise capa_NoDisponible("respuesta no valida")
    return datos


def _capa_texto_remoto(texto) -> str:
    """Texto del servidor (no confiable): sin controles, acotado y nunca algo que parezca una clave."""
    if not isinstance(texto, str):
        raise capa_NoDisponible("respuesta no valida")
    t = _CAPA_CONTROL_RE.sub(" ", texto.replace("\r\n", "\n").replace("\r", "\n")).strip()
    if len(t) > CAPA_TEXTO_MAX:
        t = t[:CAPA_TEXTO_MAX].rstrip() + " […]"
    if secret_lines(t):
        raise capa_NoDisponible("respuesta retenida: parece contener una clave")
    return t


def capa_no_disponible(capa: str, motivo: str) -> dict:
    return {"capa": capa, "estado": "no_disponible", "banda": "NO CONSTA", "ids": [],
            "texto": f"No disponible ({motivo}).", "error": motivo}


def capa_equipo_ask(root, eq: dict, query: str, alts=None) -> dict:
    """Respuesta de la capa de equipo: {capa, estado, banda, ids, texto} o la de "no disponible". Nunca lanza."""
    cuerpo: dict = {"q": query}
    alts = [a for a in (alts or []) if isinstance(a, str) and a.strip()][:ASK_MAX_ALTS]
    if alts:
        cuerpo["alt"] = alts
    try:
        d = capa_equipo_peticion(root, eq, "/v1/ask", cuerpo)
        estado, banda, ids = d.get("estado"), d.get("banda"), d.get("ids")
        if not isinstance(estado, str) or not isinstance(banda, str) or not isinstance(ids, list):
            raise capa_NoDisponible("respuesta no valida")
        return {"capa": "equipo", "estado": estado, "banda": banda, "ids": [str(i)[:64] for i in ids[:20]],
                "texto": _capa_texto_remoto(d.get("texto"))}
    except capa_NoDisponible as exc:
        return capa_no_disponible("equipo", exc.motivo)
    except Exception as exc:  # la capa remota nunca tumba la respuesta local
        return capa_no_disponible("equipo", f"error {type(exc).__name__}")


def capa_equipo_expand(root, eq: dict, ident: str, query: str = "") -> str:
    """Texto de `expand` de una cita de la capa de equipo. Lanza capa_NoDisponible si no se puede."""
    cuerpo = {"id": ident[:64]}
    if query.strip():
        cuerpo["q"] = query[:500]
    return _capa_texto_remoto(capa_equipo_peticion(root, eq, "/v1/expand", cuerpo).get("texto"))


def capa_en_hilo(fn, timeout: float):
    """Lanza fn() en un hilo y devuelve esperar() -> resultado o None si no acabo a tiempo (nunca bloquea mas)."""
    caja: dict = {}
    hilo = threading.Thread(target=lambda: caja.update(r=fn()), daemon=True)
    hilo.start()

    def esperar():
        hilo.join(timeout)
        return caja.get("r")

    return esperar


def capa_rango(r: dict) -> int:
    est, banda = r.get("estado"), r.get("banda")
    if est == "premisa_desmentida" or (est == "respuesta" and banda == "FIRME"):
        return 0
    return {"respuesta": 1, "zona_gris": 2, "sin_resultados": 3}.get(est, 4)


def capa_ordenar(resultados: list[dict]) -> list[dict]:
    """Por banda y, a igual banda, por prioridad de capa. Nunca por puntuacion: cada capa tiene su propio BM25."""
    return sorted(resultados, key=lambda r: (capa_rango(r), CAPA_NOMBRES.index(r["capa"])))


def capa_etiquetar(capa: str, texto: str) -> str:
    return f"[capa: {capa}] {texto}"


def capa_texto(resultados: list[dict]) -> str:
    return "\n".join(capa_etiquetar(r["capa"], r["texto"]) for r in resultados)


def _capa_texto_cli(out: dict) -> str:
    return out["texto"] + (f"\n{out['texto_zona_gris']}" if out.get("texto_zona_gris") else "")


def capa_ask(root, query: str, limit: int = 3, max_chars: int = ASK_MAX_CHARS, alts=None,
             conf: dict | None = None) -> dict:
    """`ask` en todas las capas configuradas. Cada una con su indice; la remota en paralelo y con plazo."""
    root = Path(root)
    conf = capa_config(root) if conf is None else conf
    eq = conf.get("equipo")
    esperar = capa_en_hilo(lambda: capa_equipo_ask(root, eq, query, alts), eq["timeout"] + 1.0) if eq else None
    out = ask(root, query, limit=limit, max_chars=max_chars, alts=alts)
    resultados = [dict(out, capa="proyecto", texto=_capa_texto_cli(out))]
    priv = conf.get("privada")
    if priv:
        if priv["error"]:
            resultados.append(capa_no_disponible("privada", priv["error"]))
        else:
            try:
                o = ask(priv["carpeta"], query, limit=limit, max_chars=max_chars, alts=alts)
                resultados.append(dict(o, capa="privada", texto=_capa_texto_cli(o)))
            except Exception as exc:
                resultados.append(capa_no_disponible("privada", f"error {type(exc).__name__}"))
    if esperar is not None:
        resultados.append(esperar() or capa_no_disponible("equipo", "tiempo agotado"))
    orden = capa_ordenar(resultados)
    g = orden[0]
    return {"texto": capa_texto(orden), "capa": g["capa"], "estado": g["estado"], "banda": g.get("banda", ""),
            "ids": list(g.get("ids") or []), "capas": orden}


def _capa_sin_capas(args) -> bool:
    """El federado (ask-todos) y los otros proyectos nunca ven las capas privada ni de equipo de este."""
    return os.environ.get("MEM_SOLO_LECTURA") == "1"


def _capa_manejar_ask(root: Path, args) -> bool:
    if _capa_sin_capas(args) or getattr(args, "recibo", False) or getattr(args, "a_fecha", None) is not None:
        return False
    conf = capa_config(root)
    if not conf:
        return False
    res = capa_ask(root, args.query, limit=args.limit, max_chars=args.max_chars, alts=args.alt, conf=conf)
    print(json.dumps(res, ensure_ascii=False, indent=2, default=str) if args.json else res["texto"])
    return True


def _capa_manejar_search(root: Path, args) -> bool:
    """Con capa privada: resultados del proyecto y de la privada, cada lista con su propio BM25 y su capa."""
    if _capa_sin_capas(args):
        return False
    priv = capa_config(root).get("privada")
    if not priv:
        return False
    bloques = [("proyecto", search_docs(root, args.query, limit=args.limit,
                                        include_overturned=args.include_overturned), "")]
    if priv["error"]:
        bloques.append(("privada", [], f"No disponible ({priv['error']})."))
    else:
        bloques.append(("privada", search_docs(priv["carpeta"], args.query, limit=args.limit,
                                               include_overturned=args.include_overturned), ""))
    if args.json:
        print(json.dumps([dict(r, capa=c) for c, rs, _ in bloques for r in rs], ensure_ascii=False, indent=2))
    else:
        print("\n".join(f"[capa: {c}]\n{aviso or format_search_output(rs)}" for c, rs, aviso in bloques))
    return True


def capa_separar_id(ident: str) -> tuple[str, str]:
    """("privada" | "equipo", id) si el id lleva el prefijo de una capa; si no, ("", id)."""
    capa, sep, resto = str(ident).partition(":")
    return (capa, resto) if sep and capa in ("privada", "equipo") and resto else ("", str(ident))


def _capa_manejar_expand(root: Path, args) -> bool:
    capa, ident = capa_separar_id(args.id)
    if not capa:
        return False
    conf = capa_config(root).get(capa)
    if not conf:
        raise FileNotFoundError(f"la capa {capa} no esta configurada en memoria/.mem-config.json")
    if capa == "privada":
        if conf["error"]:
            raise FileNotFoundError(f"capa privada no disponible: {conf['error']}")
        texto = expand_doc(conf["carpeta"], ident, query=args.query, max_chars=args.max_chars)
    else:
        try:
            texto = capa_equipo_expand(root, conf, ident, args.query)
        except capa_NoDisponible as exc:
            texto = f"No disponible ({exc.motivo})."
    print(capa_etiquetar(capa, texto))
    return True


def _capa_registrar_cli(sub, parsers):
    return {"ask": _capa_manejar_ask, "search": _capa_manejar_search, "expand": _capa_manejar_expand}


def _capa_git_no_ignora(root: Path, carpeta: Path) -> bool:
    if not _capa_dentro(carpeta, root.resolve()) or not (root / ".git").exists():
        return False
    git = exe_sin_cwd("git")  # motor/util.py: en Windows, nunca un git.exe de la carpeta actual
    if git is None:
        return False
    try:
        r = subprocess.run([git, "-C", str(root), "check-ignore", "-q", str(carpeta)], capture_output=True,
                           timeout=5)
    except (OSError, subprocess.SubprocessError):
        return False
    return r.returncode == 1


def _capa_al_arrancar(root: Path) -> list:
    conf = capa_config(root)
    avisos = []
    priv = conf.get("privada")
    if priv and priv["error"]:
        avisos.append(f"[AVISO CAPAS] Capa privada desactivada: {priv['error']}.")
    elif priv and _capa_git_no_ignora(root, priv["carpeta"]):
        avisos.append("[AVISO CAPAS] La carpeta de la capa privada esta dentro del repositorio y Git no la ignora: "
                      "anadela a .gitignore.")
    eq = conf.get("equipo")
    if eq:
        modo = politica_modo(root)
        if eq["error"]:
            avisos.append(f"[AVISO CAPAS] Capa de equipo mal configurada: {eq['error']}.")
        elif modo != "equipo":
            avisos.append(f"[AVISO CAPAS] Capa de equipo bloqueada por la privacidad {modo} (solo con "
                          "privacidad: equipo).")
    return avisos


_EXTENSIONES_CLI.append(_capa_registrar_cli)
_AL_ARRANCAR.append(_capa_al_arrancar)
# =====================================================================
# RECIBO DE RESPUESTA (F39)
# =====================================================================
"""Recibo corto y verificable de una respuesta de `ask`: archivo, linea, huella SHA-256 corta del archivo en disco y
la frase citada copiada byte a byte de ese archivo, todo en una linea de como mucho RECIBO_MAX_BYTES (UTF-8).

`mem.py ask --recibo` lo anade al final; sin la opcion la salida es la de siempre. El MCP (`ask` con `recibo: true`)
usa recibo_de_bytes con los bytes que ya leyo por su apertura segura.

Prefijo reservado: todo nombre de nivel superior de este modulo empieza por `recibo_`, `_recibo_` o
`RECIBO_`. Todo motor/ se ensambla en un solo archivo y ensamblar_mem.py rechaza los nombres repetidos
entre modulos. Los subcomandos y opciones nuevos se registran en _EXTENSIONES_CLI y los avisos de arranque
en _AL_ARRANCAR (motor/_cabecera.py), sin tocar motor/cli.py.
"""
RECIBO_MAX_BYTES = 400
RECIBO_HUELLA_HEX = 16
RECIBO_FRASE_MAX = 300
RECIBO_CORTES_RE = re.compile(r"\s*(?:\[…\]|…|\.\.\.|\r?\n)\s*")
RECIBO_PALABRA_RE = re.compile(r"\w{3,}")


def _recibo_frase_entera(texto: str, i: int, j: int) -> tuple[int, int]:
    """Amplia el trozo [i, j) a la frase de su linea que lo contiene (de fin de frase a fin de frase). Si la frase
    entera pasa de RECIBO_FRASE_MAX caracteres, se queda el trozo tal cual."""
    ini = texto.rfind("\n", 0, i) + 1
    for s in (". ", "? ", "! "):
        k = texto.rfind(s, ini, i)
        if k >= 0:
            ini = max(ini, k + len(s))
    fin = texto.find("\n", j)
    fin = len(texto) if fin < 0 else fin
    for s in (". ", "? ", "! "):
        k = texto.find(s, j, fin)
        if k >= 0:
            fin = min(fin, k + 1)
    while ini < i and texto[ini].isspace():
        ini += 1
    while fin > j and texto[fin - 1].isspace():
        fin -= 1
    return (ini, fin) if fin - ini <= RECIBO_FRASE_MAX else (i, j)


def _recibo_tramo(texto: str, pasaje: str) -> tuple[int, int] | None:
    """Tramo [inicio, fin) del texto del archivo con la frase citada. Primero un trozo literal del pasaje (el mas
    largo); si el pasaje se normalizo al extraerlo, la linea del archivo que mas palabras comparte con el."""
    trozos = []
    for t in RECIBO_CORTES_RE.split(pasaje or ""):
        t = t.strip()
        trozos.append(t)
        if ": " in t:
            trozos.append(t.split(": ", 1)[1].strip())  # el pasaje puede llevar la seccion delante
    for t in sorted({t for t in trozos if len(t) >= 8}, key=len, reverse=True):
        i = texto.find(t)
        if i >= 0:
            return _recibo_frase_entera(texto, i, i + len(t))
    buscadas = {w.lower() for w in RECIBO_PALABRA_RE.findall(pasaje or "")}
    mejor, tramo, pos = 0, None, 0
    for linea in texto.split("\n"):
        limpia = linea.rstrip("\r")
        n = len(buscadas & {w.lower() for w in RECIBO_PALABRA_RE.findall(limpia)})
        if n > mejor:
            ini = pos + (len(limpia) - len(limpia.lstrip()))
            mejor, tramo = n, (ini, pos + len(limpia.rstrip()))
        pos += len(linea) + 1
    return tramo


def recibo_de_bytes(rel: str, data: bytes, pasaje: str) -> str:
    """Linea `[RECIBO] archivo:Ln sha256:<16 hex> "frase"` de como mucho RECIBO_MAX_BYTES. La frase es un tramo
    contiguo de `data` (recortado por el final si no cabe); sin frase localizable o con un archivo que no es UTF-8
    (p. ej. .docx) el recibo dice `sin frase verificable` y conserva archivo y huella."""
    huella = hashlib.sha256(data).hexdigest()[:RECIBO_HUELLA_HEX]
    rel = re.sub(r"[\x00-\x1f\x7f]", "", str(rel).replace("\\", "/"))
    if len(rel.encode("utf-8")) > 200:
        rel = "…" + rel.encode("utf-8")[-190:].decode("utf-8", errors="ignore")
    try:
        texto = data.decode("utf-8")
    except UnicodeDecodeError:
        texto = None
    tramo = _recibo_tramo(texto, pasaje) if texto is not None else None
    if tramo is None:
        return f"[RECIBO] {rel} sha256:{huella} sin frase verificable"
    ini, fin = tramo
    linea_ini = texto.count("\n", 0, ini) + 1
    base = f"[RECIBO] {rel}:L{linea_ini}-{linea_ini + 999999} sha256:{huella} \"\""  # tope con el rango mas largo
    cabe = RECIBO_MAX_BYTES - len(base.encode("utf-8"))
    frase = texto[ini:fin].encode("utf-8")[:max(0, cabe)].decode("utf-8", errors="ignore").rstrip("\r")
    if not frase.strip():
        return f"[RECIBO] {rel} sha256:{huella} sin frase verificable"
    linea_fin = linea_ini + frase.count("\n")
    rango = f"L{linea_ini}" + (f"-{linea_fin}" if linea_fin != linea_ini else "")
    return f"[RECIBO] {rel}:{rango} sha256:{huella} \"{frase}\""


def recibo_de_ask(root: Path, out: dict) -> str:
    """Recibo de la salida de ask(): la cita principal (o la que desmiente la premisa), leida ahora del disco.
    Vacio si `ask` no dio una cita unica (zona gris o sin resultados)."""
    cita = out.get("desmiente") if out.get("estado") == "premisa_desmentida" else out.get("top")
    if not cita or not cita.get("file"):
        return ""
    pasaje = out.get("pasaje") or cita.get("pasaje") or ""
    try:
        data = (root.resolve() / cita["file"]).read_bytes()
    except OSError:
        return ""
    return recibo_de_bytes(cita["file"], data, pasaje)


def _recibo_registrar_cli(sub, parsers):
    parsers["ask"].add_argument("--recibo", action="store_true",
                                help="Anade un recibo verificable: archivo, linea, huella SHA-256 y la frase exacta")
    return {"ask": _recibo_manejar_ask}


def _recibo_manejar_ask(root: Path, args) -> bool:
    """`ask --recibo`: la salida de siempre y, debajo, la linea del recibo (o la clave `recibo` con --json)."""
    if not getattr(args, "recibo", False):
        return False
    out = ask(root, args.query, limit=args.limit, max_chars=args.max_chars, alts=args.alt)
    recibo = recibo_de_ask(root, out)
    if args.json:
        print(json.dumps(dict(out, recibo=recibo), ensure_ascii=False, indent=2))
    else:
        print(out["texto"] + (f"\n{out['texto_zona_gris']}" if out.get("texto_zona_gris") else "")
              + (f"\n{recibo}" if recibo else ""))
    return True


_EXTENSIONES_CLI.append(_recibo_registrar_cli)
# =====================================================================
# CANDADOS PreToolUse (F41)
# =====================================================================
"""Candados deterministas que bloquean una llamada de herramienta del agente antes de que ocurra.

Las reglas viven en `.automejora/candados.json`, en la lista `herramientas` (las demas claves de ese archivo son
los candados de texto de automejora y no se tocan). Cada regla: `id`, `herramienta` ("Bash", "Edit|Write" o "*"),
`patron` (regex), `motivo`, y opcionales `campo` (campo de tool_input; por defecto el natural de cada herramienta)
y `activo` (false la apaga). `desactivado: true` en el archivo o CERTEZA_SIN_CANDADOS=1 apagan todos.

Fallo abierto: un archivo roto, una regla invalida o un error inesperado nunca bloquean; el hook deja pasar.

Proteccion fija (H11): Edit, Write, MultiEdit y NotebookEdit sobre `.automejora/candados.json`, `memoria/_mem_motor.py`
o los `.claude/settings*.json` del proyecto, y Bash o PowerShell que los nombren (o nombren CERTEZA_SIN_CANDADOS o
`candado desactivar`), se bloquean siempre. No se apaga desde candados.json (ni `desactivado` ni `activo: false`): una
sola edicion de ese archivo, del motor o del hook apagaria todos los candados. Solo CERTEZA_SIN_CANDADOS, que pone la
persona en el entorno del hook, la quita.

Proteccion ReDoS: el patron tiene tope de longitud; se rechazan los cuantificadores anidados en una repeticion
larga, las alternativas dentro de ella, las referencias hacia atras y mas de CANDADO_REPETICIONES_MAX repeticiones
largas (*, + o {n,m} con m > CANDADO_REPETICION_LARGA). El texto se mira en ventanas cuyo tamano baja con cada
repeticion larga (el coste de la regex crece como una potencia del tamano) y toda la evaluacion tiene un presupuesto de tiempo: si se agota, deja pasar
(salvo un texto largo, ver abajo).
Las ventanas cubren el texto entero, tambien su centro. Un texto de mas de CANDADO_TEXTO_MAX que no da tiempo a
revisar entero se bloquea (si no, bastaria con rellenar para esconder un comando prohibido en el medio).

La parte entre las dos marcas de abajo no usa nada del resto del motor (solo json, os, re, sys y time): el hook
ligero de certeza la lee de memoria/_mem_motor.py y la ejecuta sola, sin cargar el motor entero (<= 150 ms).

Prefijo reservado: todo nombre de nivel superior de este modulo empieza por `candado_`, `_candado_` o
`CANDADO_`. Todo motor/ se ensambla en un solo archivo y ensamblar_mem.py rechaza los nombres repetidos
entre modulos. Los subcomandos y opciones nuevos se registran en _EXTENSIONES_CLI y los avisos de arranque
en _AL_ARRANCAR (motor/_cabecera.py), sin tocar motor/cli.py.
"""
#@candado-ligero@#
CANDADO_ARCHIVO = (".automejora", "candados.json")
CANDADO_ENV_APAGADO = "CERTEZA_SIN_CANDADOS"
CANDADO_PATRON_MAX = 300
CANDADO_TEXTO_MAX = 20000
CANDADO_REPETICIONES_MAX = 3
CANDADO_REPETICION_LARGA = 10
# Ventana de texto segun las repeticiones largas del patron: con k repeticiones el peor caso crece como n^(k+1).
CANDADO_VENTANAS = (3000, 3000, 200, 80)
# Presupuesto de toda la evaluacion: arranque (~55 ms) + presupuesto + la ultima ventana (< 30 ms) <= 150 ms.
CANDADO_PRESUPUESTO_S = 0.06
CANDADO_CAMPOS = {
    "Bash": ("command",), "PowerShell": ("command",), "Edit": ("file_path",), "Write": ("file_path",),
    "MultiEdit": ("file_path",), "NotebookEdit": ("notebook_path",), "Read": ("file_path",),
}
CANDADO_CAMPOS_RUTA = ("file_path", "notebook_path", "path")
CANDADO_FIJO_ID = "proteccion-fija"
CANDADO_PROTEGIDOS = ((".automejora", "candados.json"), ("memoria", "_mem_motor.py"))
CANDADO_PROTEGIDOS_PROYECTO = ((".claude", "settings.json"), (".claude", "settings.local.json"))
CANDADO_PROTEGIDO_SHELL = re.compile(r"(?i)candados\.json|_mem_motor\.py|\.claude[/\\]+settings(?:\.local)?\.json"
                                     r"|certeza_sin_candados|\b(?:candado|lock)\s+desactivar\b")
CANDADO_FIJO_MOTIVO = ("los candados, el motor de memoria y los hooks de Claude no los cambia un agente. Puedes leerlos "
                       "con Read; si hay que cambiarlos, que lo haga la persona.")
CANDADO_LARGO_MOTIVO = "el texto es demasiado largo para revisarlo entero a tiempo; divide la orden en partes mas cortas."


def _candado_parser():
    try:
        import re._parser as p  # Python 3.11+
    except ImportError:  # Python 3.10
        import sre_parse as p
    return p


def _candado_recorrer(sub, p, larga: bool, cuenta: list) -> str:
    """Recorre el arbol de la regex. `larga`: dentro de una repeticion sin tope o de mas de
    CANDADO_REPETICION_LARGA. Devuelve el motivo de rechazo o ''."""
    repeticiones = tuple(x for x in (getattr(p, "MAX_REPEAT", None), getattr(p, "MIN_REPEAT", None),
                                     getattr(p, "POSSESSIVE_REPEAT", None)) if x is not None)
    for op, av in getattr(sub, "data", sub):
        motivo = ""
        if op in repeticiones:
            _lo, hi, item = av
            if hi > 1 and larga:
                return "cuantificador anidado dentro de una repeticion larga (riesgo de bloqueo)"
            es_larga = hi == p.MAXREPEAT or hi > CANDADO_REPETICION_LARGA
            cuenta[0] += 1 if es_larga else 0
            motivo = _candado_recorrer(item, p, larga or es_larga, cuenta)
        elif op is p.BRANCH:
            if larga:
                return "alternativa (|) dentro de una repeticion larga (riesgo de bloqueo)"
            for rama in av[1]:
                motivo = motivo or _candado_recorrer(rama, p, larga, cuenta)
        elif op is p.SUBPATTERN:
            motivo = _candado_recorrer(av[-1], p, larga, cuenta)
        elif op in (p.ASSERT, p.ASSERT_NOT):
            motivo = _candado_recorrer(av[1], p, larga, cuenta)
        elif op is getattr(p, "ATOMIC_GROUP", object()):
            motivo = _candado_recorrer(av, p, larga, cuenta)
        elif op in (p.GROUPREF, getattr(p, "GROUPREF_IGNORE", None), getattr(p, "GROUPREF_LOC_IGNORE", None),
                    getattr(p, "GROUPREF_UNI_IGNORE", None), p.GROUPREF_EXISTS):
            return "referencias hacia atras (\\1, (?P=...)) no permitidas"
        if motivo:
            return motivo
    return ""


def candado_validar_patron(patron) -> tuple[str, int]:
    """(motivo de rechazo o '', repeticiones largas). Solo analiza el patron: nunca lo ejecuta."""
    if not isinstance(patron, str) or not patron.strip():
        return "patron vacio", 0
    if len(patron) > CANDADO_PATRON_MAX:
        return f"patron de mas de {CANDADO_PATRON_MAX} caracteres", 0
    p = _candado_parser()
    try:
        arbol = p.parse(patron)
    except Exception as exc:
        return f"regex no valida ({exc})", 0
    cuenta = [0]
    motivo = _candado_recorrer(arbol, p, False, cuenta)
    if not motivo and cuenta[0] > CANDADO_REPETICIONES_MAX:
        motivo = (f"{cuenta[0]} repeticiones largas (*, + o topes de mas de {CANDADO_REPETICION_LARGA}); "
                  f"el maximo es {CANDADO_REPETICIONES_MAX}")
    return motivo, cuenta[0]


def candado_reglas(datos) -> tuple[list, list]:
    """([(regla, regex compilada, ventana)], [errores]) de las reglas activas de `herramientas`."""
    activas, errores = [], []
    reglas = datos.get("herramientas") if isinstance(datos, dict) else None
    if not isinstance(reglas, list):
        return activas, errores
    for i, regla in enumerate(reglas):
        if not isinstance(regla, dict):
            errores.append(f"regla {i + 1}: no es un objeto")
            continue
        rid = str(regla.get("id") or f"regla-{i + 1}")
        if regla.get("activo") is False:
            continue
        motivo, repes = candado_validar_patron(regla.get("patron"))
        if not motivo and not str(regla.get("motivo") or "").strip():
            motivo = "falta el motivo"
        if motivo:
            errores.append(f"{rid}: {motivo}")
            continue
        try:
            rx = re.compile(regla["patron"])
        except Exception as exc:
            errores.append(f"{rid}: regex no valida ({exc})")
            continue
        activas.append((dict(regla, id=rid), rx, CANDADO_VENTANAS[min(repes, len(CANDADO_VENTANAS) - 1)]))
    return activas, errores


def _candado_ruta_es(ruta: str, partes: tuple, raiz, sufijo: bool = True) -> bool:
    """`ruta` es `partes`: por final de ruta (con `sufijo`) o, con `raiz`, por ruta real dentro del proyecto."""
    r = ruta.replace("\\", "/").rstrip("/").lower()
    fin = "/".join(partes).lower()
    if sufijo and (r == fin or r.endswith("/" + fin)):
        return True
    if not raiz:
        return False
    try:
        objetivo = os.path.normcase(os.path.realpath(os.path.join(str(raiz), ruta)))
        return objetivo == os.path.normcase(os.path.realpath(os.path.join(str(raiz), *partes)))
    except (OSError, ValueError):
        return False


def candado_protegido(nombre: str, entrada, raiz="") -> bool:
    """True si la llamada toca un archivo de la proteccion fija (ver la cabecera del modulo)."""
    if not isinstance(entrada, dict):
        return False
    if nombre in ("Bash", "PowerShell"):
        cmd = entrada.get("command")
        return isinstance(cmd, str) and bool(CANDADO_PROTEGIDO_SHELL.search(cmd))
    if nombre not in ("Edit", "Write", "MultiEdit", "NotebookEdit"):
        return False
    ruta = entrada.get("file_path") or entrada.get("notebook_path")
    if not isinstance(ruta, str) or not ruta.strip():
        return False
    if any(_candado_ruta_es(ruta, partes, raiz) for partes in CANDADO_PROTEGIDOS):
        return True
    # Los ajustes de Claude, solo los del proyecto (con raiz): los globales del usuario no llevan este hook.
    return any(_candado_ruta_es(ruta, partes, raiz, sufijo=not raiz) for partes in CANDADO_PROTEGIDOS_PROYECTO)


def _candado_aplica(herramienta: str, nombre: str) -> bool:
    for h in str(herramienta or "").split("|"):
        h = h.strip()
        if h == "*" or h == nombre or (h.endswith("*") and nombre.startswith(h[:-1])):
            return True
    return False


def _candado_texto(nombre: str, entrada, campo: str) -> str:
    if not isinstance(entrada, dict):
        return ""
    campos = (campo,) if campo and campo != "*" else (() if campo == "*" else CANDADO_CAMPOS.get(nombre, ()))
    if campos:
        partes = []
        for c in campos:
            v = entrada.get(c)
            if isinstance(v, str):
                partes.append(v.replace("\\", "/") if c in CANDADO_CAMPOS_RUTA else v)
    else:
        partes = [v for v in entrada.values() if isinstance(v, str)]
    return "\n".join(partes)  # entero: _candado_busca lo recorre en ventanas, centro incluido


def _candado_busca(rx, texto: str, ventana: int, limite: float) -> bool | None:
    """True si casa, False si no, None si se agota el presupuesto. Ventanas solapadas a la mitad: encuentra
    todo lo que mida hasta media ventana."""
    if len(texto) <= ventana:
        return bool(rx.search(texto))
    paso = max(1, ventana // 2)
    for ini in range(0, max(1, len(texto) - paso), paso):
        if rx.search(texto, ini, min(len(texto), ini + ventana)):
            return True
        if time.perf_counter() > limite:
            return None
    return False


def candado_evaluar(payload, datos, presupuesto: float = CANDADO_PRESUPUESTO_S, raiz=""):
    """Primera regla que bloquea la llamada ({id, motivo, herramienta}) o None. Nunca lanza excepciones por
    datos raros: lo que no entiende lo deja pasar. La proteccion fija va antes que el archivo y no depende de el."""
    if not isinstance(payload, dict) or payload.get("hook_event_name") not in (None, "PreToolUse"):
        return None
    nombre = str(payload.get("tool_name") or "")
    if candado_protegido(nombre, payload.get("tool_input"), raiz):
        return {"id": CANDADO_FIJO_ID, "motivo": CANDADO_FIJO_MOTIVO, "herramienta": nombre}
    if not isinstance(datos, dict) or datos.get("desactivado") is True:
        return None
    limite = time.perf_counter() + presupuesto
    for regla, rx, ventana in candado_reglas(datos)[0]:
        if not _candado_aplica(regla.get("herramienta"), nombre):
            continue
        texto = _candado_texto(nombre, payload.get("tool_input"), str(regla.get("campo") or ""))
        largo = {"id": regla["id"], "motivo": CANDADO_LARGO_MOTIVO, "herramienta": nombre}
        if time.perf_counter() > limite:
            # Sin presupuesto: una regla con texto normal se salta (fallo abierto); con texto largo se bloquea, para
            # que el relleno no sirva para esconder nada, sea cual sea el orden de las reglas.
            if len(texto) > CANDADO_TEXTO_MAX:
                return largo
            continue
        casa = _candado_busca(rx, texto, ventana, limite) if texto else False
        if casa:
            return {"id": regla["id"], "motivo": str(regla["motivo"]).strip(), "herramienta": nombre}
        if casa is None and len(texto) > CANDADO_TEXTO_MAX:
            return largo
    return None


def candado_respuesta(bloqueo: dict) -> dict:
    """JSON de PreToolUse de Claude Code que deniega la llamada con el motivo."""
    if bloqueo["id"] == CANDADO_FIJO_ID:
        motivo = f"Bloqueado por la proteccion fija de certeza: {bloqueo['motivo']}"
    else:
        motivo = (f"Bloqueado por el candado '{bloqueo['id']}' de certeza: {bloqueo['motivo']} "
                  f"Si de verdad hace falta, pide a la persona que lo revise (certeza candado desactivar {bloqueo['id']}).")
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                   "permissionDecisionReason": motivo}}


def candado_apagado_por_entorno() -> bool:
    return os.environ.get(CANDADO_ENV_APAGADO, "").strip().lower() not in ("", "0", "false", "no")


def candado_leer(raiz) -> dict:
    """Contenido de .automejora/candados.json ({} si falta o esta roto: fallo abierto)."""
    try:
        with open(os.path.join(str(raiz), *CANDADO_ARCHIVO), encoding="utf-8-sig") as f:
            datos = json.load(f)
        return datos if isinstance(datos, dict) else {}
    except (OSError, ValueError):
        return {}


def candado_hook(raw, raiz) -> str:
    """Entrada del hook (bytes o texto JSON) -> salida para stdout ('' = dejar pasar)."""
    try:
        if candado_apagado_por_entorno():
            return ""
        texto = raw.decode("utf-8-sig", errors="replace") if isinstance(raw, (bytes, bytearray)) else str(raw or "")
        payload = json.loads(texto) if texto.strip() else {}
        bloqueo = candado_evaluar(payload, candado_leer(raiz), raiz=raiz)
        return json.dumps(candado_respuesta(bloqueo)) if bloqueo else ""
    except Exception:  # fallo abierto: un error del hook nunca bloquea al usuario
        return ""


def candado_hook_main(raiz="") -> None:
    """Hook PreToolUse: lee el JSON de stdin y, si una regla dispara, escribe la denegacion en stdout."""
    try:
        if candado_apagado_por_entorno():
            return
        raw = sys.stdin.buffer.read() if not sys.stdin.isatty() else b""
        salida = candado_hook(raw, raiz or os.getcwd())
        if salida:
            sys.stdout.write(salida + "\n")
            sys.stdout.flush()
    except Exception:
        return
#@candado-ligero@#


def _candado_registrar_cli(sub, parsers):
    """`mem.py pre-tool`: el mismo hook desde el motor entero (mas lento que el ligero, mismo resultado)."""
    sub.add_parser("pre-tool", help="Hook PreToolUse: aplica los candados de .automejora/candados.json")
    return {"pre-tool": _candado_manejar}


def _candado_manejar(root: Path, args) -> bool:
    candado_hook_main(str(root))
    return True


_EXTENSIONES_CLI.append(_candado_registrar_cli)
# =====================================================================
# CLI
# =====================================================================
def _hook_path_is_memory(root: Path, fp: str) -> bool:
    """True si el archivo editado es de memoria (acepta rutas absolutas y relativas)."""
    if not fp:
        return True
    p = Path(fp.replace("\\", "/"))
    if not p.is_absolute():
        p = root / p
    try:
        p = p.resolve()
    except OSError:
        return False
    root_r = root.resolve()
    if p in (root_r / "AGENTS.md", root_r / "CLAUDE.md"):
        return True
    if is_within(p, root_r / "memoria"):
        return True
    return any(is_within(p, d) for _, d in resolve_extra_dirs(root_r, load_config(root_r))[0])


def _arranque_con_extensiones(root: Path) -> dict:
    """_run_startup mas los avisos de los modulos registrados en _AL_ARRANCAR (vacio: identico)."""
    res = _run_startup(root)
    for fn in _AL_ARRANCAR:
        try:
            res["avisos"].extend(fn(root) or [])
        except Exception as exc:  # una extension nunca rompe el arranque
            res["avisos"].append(f"Aviso: la extension de arranque {getattr(fn, '__name__', fn)} fallo "
                                 f"({type(exc).__name__}: {exc}).")
    return res


def _cmd_hook(root: Path, cmd: str) -> None:
    if cmd == "session-start":
        avisos = _arranque_con_extensiones(root)["avisos"]
        if avisos:
            print("AVISO MEMORIA:\n" + "\n".join(avisos))
    elif cmd == "pre-compact":
        trigger_cloud_sync(root, "push")
        print(
            "AVISO MEMORIA (antes de compactar): si tomaste una decision guardala con "
            "`python memoria/mem.py decide ...`, y si cambio el estado actualiza `memoria/estado.md` "
            "(o `inbox-add` si trabajas en paralelo)."
        )
    elif cmd == "hook-check":
        try:
            # El agente manda JSON en UTF-8; la codificacion local de Windows romperia rutas con tildes.
            raw = sys.stdin.buffer.read().decode("utf-8-sig", errors="replace") if not sys.stdin.isatty() else ""
            payload = json.loads(raw) if raw.strip() else {}
        except (OSError, ValueError, AttributeError):
            payload = {}
        ti = payload.get("tool_input") or {} if isinstance(payload, dict) else {}
        fp = ti.get("file_path") or ti.get("path") or "" if isinstance(ti, dict) else ""
        if not _hook_path_is_memory(root, str(fp)):
            return
        avisos = lint_project(root, fast=True)
        trigger_cloud_sync(root, "push")
        if avisos:  # se imprime al final: stdout debe llevar un unico objeto JSON
            _print_post_tool_context(
                "AVISO MEMORIA: el vigilante de memoria/ ha encontrado esto tras la ultima edicion:\n"
                + "\n".join(f"- {a}" for a in avisos[:6])
            )


def _print_post_tool_context(text: str) -> None:
    """PostToolUse solo hace llegar al agente el campo additionalContext de un JSON en stdout."""
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": text}}))


def main() -> None:
    parser = argparse.ArgumentParser(description=f"Motor de memoria certeza {MOTOR_VERSION}")
    parser.add_argument("--root", type=Path, default=None)
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_idx = sub.add_parser("index")
    p_idx.add_argument("--force", action="store_true")
    p_idx.add_argument("--vectores", action="store_true", help="Precalcula los vectores de la capa semantica")
    p_idx.add_argument("--calibracion-conformal", action="store_true",
                       help="Calibra umbrales del reranker con Split Conformal sintetico del proyecto")
    p_s = sub.add_parser("search")
    p_s.add_argument("query")
    p_s.add_argument("--limit", type=int, default=5)
    p_s.add_argument("--include-overturned", action="store_true")
    p_s.add_argument("--json", action="store_true")
    p_e = sub.add_parser("expand")
    p_e.add_argument("id")
    p_e.add_argument("--query", default="", help="Devuelve solo el pasaje relevante a esta consulta")
    p_e.add_argument("--max-chars", type=int, default=0)
    p_ask = sub.add_parser("ask")
    p_ask.add_argument("query")
    p_ask.add_argument("--limit", type=int, default=3)
    p_ask.add_argument("--max-chars", type=int, default=ASK_MAX_CHARS)
    p_ask.add_argument("--json", action="store_true")
    p_ask.add_argument("--alt", action="append", default=[],
                       help="Reformulacion de la misma pregunta (repetible): solo se usa si la original no encuentra nada")
    p_rel = sub.add_parser("relacionados")
    p_rel.add_argument("id")
    p_rel.add_argument("--saltos", type=int, choices=(1, 2), default=1)
    p_rel.add_argument("--limit", type=int, default=8)
    p_rel.add_argument("--include-overturned", action="store_true")
    p_rel.add_argument("--json", action="store_true")
    p_conf = sub.add_parser("confirm")
    p_conf.add_argument("nota", help="Nota de memoria/notas o de extra_dirs a confirmar, o id de decision (dec-...)")
    p_conf.add_argument("--autor", default="",
                        help="Quien confirma (si saca algo de la cuarentena y falta: user.name de Git)")
    sub.add_parser("migrate-decisions")
    p_d = sub.add_parser("decide")
    p_d.add_argument("--title", required=True)
    p_d.add_argument("--decision", required=True)
    p_d.add_argument("--discarded", default="")
    p_d.add_argument("--why", default="")
    p_d.add_argument("--paths", nargs="*", default=[])
    p_sup = sub.add_parser("supersede")
    p_sup.add_argument("old_id")
    p_sup.add_argument("--title", required=True)
    p_sup.add_argument("--decision", required=True)
    p_sup.add_argument("--discarded", default="")
    p_sup.add_argument("--why", default="")
    p_sup.add_argument("--paths", nargs="*", default=[])
    for p_dec in (p_d, p_sup):
        p_dec.add_argument("--responde-a", default="",
                           help="Preguntas o alias con que se buscara (separados por |): ayudan a encontrarla con otras palabras")
        p_dec.add_argument("--autor", default="", help="Quien la toma (procedencia; no se indexa)")
        p_dec.add_argument("--agente", default="", help="Agente que la escribe, si es un agente (procedencia)")
        p_dec.add_argument("--modelo", default="", help="Modelo del agente (procedencia)")
        p_dec.add_argument("--canal", default="", choices=("",) + PROCEDENCIA_CANALES,
                           help="Canal por el que entra (consola si hay procedencia y falta)")
        p_dec.add_argument("--confianza", default="", choices=("",) + PROCEDENCIA_CONFIANZAS,
                           help="verificada | cuarentena (si falta y hay --agente: confianza_agente; si no, verificada)")
    p_in = sub.add_parser("inbox-add")
    p_in.add_argument("--agent", required=True)
    p_in.add_argument("--section", default="General")
    p_in.add_argument("--text", required=True)
    sub.add_parser("inbox-flush")
    sub.add_parser("boot")
    p_l = sub.add_parser("lint")
    p_l.add_argument("--fast", action="store_true")
    p_l.add_argument("--json", action="store_true")
    p_ff = sub.add_parser("for-file")
    p_ff.add_argument("path")
    p_ff.add_argument("--limit", type=int, default=5)
    p_ff.add_argument("--include-overturned", action="store_true")
    p_ff.add_argument("--json", action="store_true")
    sub.add_parser("stats")
    sub.add_parser("estado").add_argument("--json", action="store_true")
    sub.add_parser("lecciones-repetidas")
    p_arr = sub.add_parser("arranque", help="Sincroniza, avisa y muestra estado y lecciones al empezar")
    p_arr.add_argument("--solo-avisos", action="store_true")
    p_arr.add_argument("--json", action="store_true")
    for hook in ("session-start", "pre-compact", "hook-check"):
        sub.add_parser(hook)
    p_wk = sub.add_parser("_semantic-worker")
    p_wk.add_argument("--idle", type=float, default=_WORKER_IDLE_DEFAULT)
    p_wk.add_argument("--stop", action="store_true")
    manejadores: dict = {}
    for registrar in _EXTENSIONES_CLI:  # subcomandos y opciones de otros modulos de motor/ (ver _cabecera.py)
        for cmd, fn in (registrar(sub, sub.choices) or {}).items():
            manejadores.setdefault(cmd, []).append(fn)

    args = parser.parse_args()
    _fijar_raiz_worker(find_project_root(args.root) if args.root else None)
    if args.cmd == "_semantic-worker":
        if args.stop:
            stopped = _stop_semantic_worker()
            print("Worker semantico detenido." if stopped else "No habia worker semantico activo.")
        else:
            _run_semantic_worker(idle_s=args.idle)
        return
    root = find_project_root(args.root)

    if args.cmd in ("session-start", "pre-compact", "hook-check"):
        try:
            _cmd_hook(root, args.cmd)
        except Exception as exc:  # un hook nunca debe romper la sesion del agente
            msg = f"AVISO MEMORIA: el hook {args.cmd} fallo ({type(exc).__name__}: {exc})."
            if args.cmd == "hook-check":
                _print_post_tool_context(msg)
            else:
                print(msg)
        sys.exit(0)

    try:
        if not any(fn(root, args) for fn in manejadores.get(args.cmd, ())):
            _dispatch(root, args)
    except (DecisionError, CodificacionError, FileNotFoundError, PermissionError, TimeoutError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(2)


def _dispatch(root: Path, args) -> None:
    if args.cmd == "index":
        info = build_index(root, force=args.force, vectores=args.vectores,
                           calibrar_conformal=True if args.calibracion_conformal else None)
        if args.vectores and not info["vectores"]["modelo"]:
            info["vectores"] = "capa semantica no instalada"
        print(json.dumps(info, ensure_ascii=False))
    elif args.cmd in ("search", "for-file"):
        if args.cmd == "search":
            res = search_docs(root, args.query, limit=args.limit, include_overturned=args.include_overturned)
        else:
            res = for_file_docs(root, args.path, limit=args.limit, include_overturned=args.include_overturned)
        print(json.dumps(res, ensure_ascii=False, indent=2) if args.json else format_search_output(res))
    elif args.cmd == "ask":
        out = ask(root, args.query, limit=args.limit, max_chars=args.max_chars, alts=args.alt)
        if args.json:
            print(json.dumps(out, ensure_ascii=False, indent=2))
        else:
            print(out["texto"] + (f"\n{out['texto_zona_gris']}" if out.get("texto_zona_gris") else ""))
    elif args.cmd == "expand":
        print(expand_doc(root, args.id, query=args.query, max_chars=args.max_chars))
    elif args.cmd == "relacionados":
        with Ctx(root) as ctx:
            c, err = get_doc(ctx, args.id)
            rel = _related_ctx(ctx, args.id, args.saltos, args.limit, args.include_overturned) if c else []
        if c is None:
            print(f"ERROR: {err}", file=sys.stderr)
            sys.exit(2)
        if args.json:
            print(json.dumps(rel, ensure_ascii=False, indent=2))
        elif not rel:
            print(f"Sin relacionados para {c['id']}.")
        else:
            for r in rel:
                via = f" vía {r['via']}" if r["via"] else ""
                anulada = " [ANULADA]" if r["estado"] in OVERTURNED_STATUSES else ""
                print(f"{'  ' * (r['salto'] - 1)}{r['dir']} [{r['id']}] {r['titulo']}{anulada}{via}")
    elif args.cmd == "stats":
        print(stats_report(root))
    elif args.cmd == "estado":
        rep = status_report(root)
        if args.json:
            print(json.dumps(rep, ensure_ascii=False, indent=2))
        else:
            n = rep["nube"]
            cs = rep["capa_semantica"]
            print(f"Motor {rep['motor']} | {rep['indice']['documentos']} documentos indexados")
            print(f"Capa semantica: {cs['embedder'] or 'no instalada'} + {cs['reranker'] or 'sin reranker'}"
                  + (f" (licencia {cs['licencia_reranker']})" if cs["licencia_reranker"] else ""))
            for modelo, err in cs["errores_carga"].items():
                print(f"ERROR: el modelo {modelo} esta instalado pero no carga: {err}")
            if n["desactivada"]:
                print('Nube: DESACTIVADA en este proyecto ("nube": false en memoria/.mem-config.json); no se sube ni se baja nada')
            else:
                print(f"Nube: id {n['remote_id'] or 'sin vincular'} | pendiente de subir: {'si' if n['pendiente_subir'] else 'no'}"
                      f" | ultimo ok: {n['ultimo_ok'] or '-'} | conflictos: {len(n['conflictos'])}")
                if n["ultimo_error"]:
                    print(f"Ultimo error de nube: {n['ultimo_error']}")
            for p in rep["extra_dirs_problemas"]:
                print(f"Aviso: {p}")
    elif args.cmd == "arranque":
        res = _arranque_con_extensiones(root)  # primero: pull e inbox pueden cambiar estado.md antes de leerlo
        avisos = res["avisos"]
        if args.solo_avisos and not args.json:
            print("AVISO MEMORIA:\n" + "\n".join(avisos) if avisos else "OK: memoria al dia.")
            return
        textos = {}
        for nombre in ("estado", "lecciones"):
            f = root / "memoria" / f"{nombre}.md"
            textos[nombre] = read_text(f) if f.exists() else ""
        if args.json:
            print(json.dumps({"avisos": avisos, "drift_commits": res["drift_commits"],
                              "uncommitted": res["uncommitted"], "conflictos": res["conflictos"], **textos},
                             ensure_ascii=False, indent=2))
            return
        print("AVISO MEMORIA:\n" + "\n".join(avisos) if avisos else "OK: memoria al dia (sin conflictos ni avisos).")
        for nombre, txt in textos.items():
            print(f"\n===== memoria/{nombre}.md =====\n{txt.rstrip()}")
    elif args.cmd == "lecciones-repetidas":
        reps = find_repeated_lessons(root)
        if not reps:
            print("Sin lecciones repetidas detectadas en memoria/lecciones.md.")
            return
        print(f"Detectado(s) {len(reps)} grupo(s) de lecciones repetidas (candidatas a candado o .automejora/):")
        for idx, g in enumerate(reps, 1):
            print(f"\n  [{idx}] ({g['count']}x)")
            for l in g["lines"]:
                print(f"      {l}")
        print("\nSiguiente paso (candado antes que texto):")
        print("  - Proyecto de codigo: anade test/linter/hook que lo bloquee.")
        print("  - Texto o regla general: python ~/certeza/automejora/automejora.py desde-leccion . "
              "--texto \"<leccion>\" --prohibir \"...\" --entrada \"...\" --criterio \"...\"")
    elif args.cmd == "confirm":
        if procedencia_es_id_decision(args.nota):
            print(procedencia_confirmar_decision(root, args.nota, autor=args.autor))
        else:
            print(confirm_note(root, args.nota, autor=args.autor))
        trigger_cloud_sync(root, "push")
    elif args.cmd == "migrate-decisions":
        st = migrate_decisions_md(root)
        print(f"Migracion: {st['nuevas']} nuevas, {st['ya_existian']} ya existian, "
              f"{st['marcadas_superadas']} marcadas como superadas (de {st['total_md']} en decisiones.md).")
        for d in st["descartadas"]:
            print(f"Descartada por id repetido (revisala a mano): {d}")
        if st["nuevas"] or st["marcadas_superadas"]:
            trigger_cloud_sync(root, "push")
    elif args.cmd in ("decide", "supersede"):
        rec = add_decision(root, args.title, args.decision, args.discarded, args.why, args.paths,
                           supersedes=getattr(args, "old_id", ""), responde_a=args.responde_a,
                           procedencia=procedencia_de_args(args), confianza=args.confianza)
        verb = f"Sustituida {rec['supersedes']} ->" if rec["supersedes"] else "Guardada"
        cuarentena = " [cuarentena: confirma con `mem.py confirm <id>`]" if rec.get("confianza") == "cuarentena" else ""
        print(f"{verb} {rec['id']}: {rec['title']}{cuarentena}")
        trigger_cloud_sync(root, "push")
    elif args.cmd == "inbox-add":
        print(f"Aviso guardado en {inbox_add(root, args.agent, args.section, args.text).name}")
    elif args.cmd == "inbox-flush":
        n = inbox_flush(root)
        print(f"Integrados {n} avisos en estado.md")
        if n:
            trigger_cloud_sync(root, "push")
    elif args.cmd == "boot":
        print(json.dumps(boot_check(root), ensure_ascii=False, indent=2))
    elif args.cmd == "lint":
        avisos = lint_project(root, fast=args.fast)
        if args.json:
            print(json.dumps({"ok": not avisos, "avisos": avisos}, ensure_ascii=False, indent=2))
        elif not avisos:
            print("OK: 0 avisos")
        else:
            for a in avisos:
                print(f"- {a}")
        sys.exit(1 if avisos else 0)


if __name__ == "__main__":
    main()
