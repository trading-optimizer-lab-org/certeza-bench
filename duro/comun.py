"""Piezas comunes de los corpus del benchmark duro v2 (`python evaluar.py --duro`).

Cada corpus es un dict con el formato del examen externo de evaluar.py:
  {"nombre", "archivos": {ruta: str | bytes}, "decisiones": [...], "preguntas": [...], "antiguos": [rutas]}
Los valores bytes son binarios (por ejemplo .docx). En el texto de los archivos, "{{dec:ID}}" se cambia al montar
el corpus por el id real (dec-xxxx) de la decision con ese "id".
"""
from __future__ import annotations

import io
import re
import zipfile
from xml.sax.saxutils import escape, unescape

CATEGORIAS = {
    "nota_larga": "Notas kilometricas (4.000-10.000 caracteres) con el dato al final y relleno parecido",
    "cadena": "Decisiones en cadena v1 -> v4 y actualizaciones parciales",
    "cross_lingual": "Pregunta en ingles sobre nota en espanol y al reves",
    "gemelas": "Entidades gemelas o casi identicas (personas, versiones, rutas, meses, codigos)",
    "negacion_temporal": "Negaciones, excepciones y rangos temporales",
    "typos_extremas": "Erratas, sin tildes, consultas telegraficas y preguntas largas con paja",
    "parafrasis": "Parafrasis sin palabras clave compartidas",
    "numeros_abrev": "Numeros en letra, monedas y abreviaturas",
    "tablas_documentos": "Tablas Markdown densas, AGENTS.md y documentos .csv/.txt/.docx",
    "multi_salto": "Multi-salto con [[wikilinks]] y referencias dec-xxxx",
    "estado_vs_antiguo": "estado.md vigente frente a notas antiguas [REVISAR] (y al reves)",
    "codigo_exacto": "Codigos e identificadores exactos (pegados, con o sin guion, versiones)",
    "trampa_in": "Trampa del mismo tema: las palabras estan, el dato no",
    "entidad_ausente": "Entidad, codigo o version gemela que no existe",
    "presuposicion_falsa": "Presuposicion falsa: algo que se decidio no tener o se elimino",
    "trampa_off": "Trampa de otro dominio",
}
TRAMPAS = ("trampa_in", "entidad_ausente", "presuposicion_falsa", "trampa_off")
_TIPO = {"cadena": "cambio", "parafrasis": "otras_palabras", "cross_lingual": "otras_palabras"}


def nota(nombre: str, desc: str, cuerpo: str, confirmada: str, fuente: str) -> str:
    return f"---\nname: {nombre}\ndescription: {desc}\nconfirmada: {confirmada}\nfuente: {fuente}\n---\n{cuerpo}"


def eur(x: float) -> str:
    """1284.6 -> '1.284,60'"""
    return f"{x:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


class Preguntas(list):
    """Lista de preguntas de un corpus. Uso: P = Preguntas("klinik"); P.q("cadena", "...", "doc.md", "dato")."""

    def __init__(self, dominio: str):
        super().__init__()
        self.dominio = dominio

    def q(self, cat: str, pregunta: str, doc=None, dato=None, prohibido=None, nota: str | None = None) -> None:
        """Respondible: doc (archivo, nombre de nota o "@id" de decision; o lista) y dato (texto exacto que debe
        salir en el pasaje). Trampa: sin dato; entidad_ausente lleva nota="ausente: X" (X no existe en el corpus);
        presuposicion_falsa puede llevar doc = la nota que desmiente la premisa (solo informativo)."""
        if cat not in CATEGORIAS:
            raise ValueError(f"categoria desconocida: {cat}")
        p = {"categoria": cat, "pregunta": pregunta, "dominio": self.dominio}
        if cat in TRAMPAS:
            if dato:
                raise ValueError(f"una trampa no lleva dato: {pregunta}")
            p["tipo"] = "sin_respuesta"
            if doc:
                p["doc"] = doc
        else:
            if not doc or not dato:
                raise ValueError(f"falta doc o dato: {pregunta}")
            p["tipo"] = _TIPO.get(cat, "directa")
            p["doc"], p["dato"] = doc, dato
        if prohibido:
            p["prohibido"] = prohibido
        if nota:
            p["nota"] = nota
        self.append(p)


_W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_TIPOS_DOCX = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
               '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
               '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
               '<Default Extension="xml" ContentType="application/xml"/>'
               '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.'
               'wordprocessingml.document.main+xml"/></Types>')
_RELS_DOCX = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
              '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
              '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/'
              'officeDocument" Target="word/document.xml"/></Relationships>')


def _p(texto: str, estilo: str = "") -> str:
    ppr = f'<w:pPr><w:pStyle w:val="{estilo}"/></w:pPr>' if estilo else ""
    return f'<w:p>{ppr}<w:r><w:t xml:space="preserve">{escape(texto)}</w:t></w:r></w:p>'


def docx(bloques: list) -> bytes:
    """.docx minimo con la libreria estandar, determinista. bloques: ("h1", texto), ("h2", texto), ("p", texto)
    o ("tabla", [[celda, ...], ...])."""
    partes = []
    for tipo, valor in bloques:
        if tipo in ("h1", "h2"):
            partes.append(_p(valor, "Heading1" if tipo == "h1" else "Heading2"))
        elif tipo == "p":
            partes.append(_p(valor))
        elif tipo == "tabla":
            filas = "".join("<w:tr>" + "".join(f"<w:tc>{_p(str(c))}</w:tc>" for c in fila) + "</w:tr>"
                            for fila in valor)
            partes.append(f"<w:tbl>{filas}</w:tbl>")
        else:
            raise ValueError(f"bloque docx desconocido: {tipo}")
    xml = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:document xmlns:w="{_W}"><w:body>'
           + "".join(partes) + "</w:body></w:document>")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as z:
        for nombre, contenido in (("[Content_Types].xml", _TIPOS_DOCX), ("_rels/.rels", _RELS_DOCX),
                                  ("word/document.xml", xml)):
            z.writestr(zipfile.ZipInfo(nombre, date_time=(2026, 1, 1, 0, 0, 0)), contenido)
    return buf.getvalue()


def texto_docx(data: bytes) -> str:
    """Texto plano de un .docx (para las auditorias del corpus): un parrafo o celda por linea."""
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        xml = z.read("word/document.xml").decode("utf-8")
    xml = re.sub(r"</w:p>", "\n", xml)
    return unescape(re.sub(r"<[^>]+>", "", xml))


def texto(valor) -> str:
    """Texto de un archivo del corpus, sea str o .docx en bytes."""
    return texto_docx(valor) if isinstance(valor, bytes) else valor


def secciones(valor) -> int:
    """Secciones con titulo de nivel 1-3 (Markdown) o parrafos de titulo (.docx)."""
    if isinstance(valor, bytes):
        with zipfile.ZipFile(io.BytesIO(valor)) as z:
            return z.read("word/document.xml").decode("utf-8").count('w:val="Heading')
    return len(re.findall(r"^#{1,3} ", valor, re.M))
