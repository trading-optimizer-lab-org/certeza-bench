"""Anotador automatico y 100 % ciego de encabezados `Responde a:` para el experimento de parafrasis.

Reglas de ceguera y honestidad:
  - Nunca lee ni depende de `data["preguntas"]` (se comprueba en tests).
  - No contiene vocabulario, entidades ni sinonimos tomados de ningun corpus del benchmark.
  - Aplica reglas puramente estructurales y de faceta factual universal en espanol (costes, horarios,
    plazos, limites, responsables, fallos, privacidad/baja, ubicacion, procedimientos y contratos)
    a todas las notas `memoria/notas/*.md` (seccion por seccion) y a todas las decisiones.
  - Respeta el tope `RESPONDE_A_CHARS = 200` de `plantilla/mem.py`.
"""
from __future__ import annotations

import re
import unicodedata

MAX_CHARS = 96
_FM_RE = re.compile(r"^---\r?\n(.*?)\r?\n---\r?\n?", re.S)
_HEADING_RE = re.compile(r"^(#{1,3})\s+(.+?)\s*$", re.M)
_RESPONDE_RE = re.compile(r"^\s*(?:[-*+]\s*)?\**\s*(?:responde a|answers to)\s*\**\s*:", re.I | re.M)
_TABLE_HDR_RE = re.compile(r"^\s*\|([^\n]+)\|\s*\n\s*\|[\s:|-]+\|\s*$", re.M)
_BULLET_KEY_RE = re.compile(r"^\s*[-*+]\s+\*{0,2}([^:\n*]{3,42}?)\*{0,2}\s*:\s*\S", re.M)

_SECCIONES_GENERICAS = {
    "resumen", "vision general", "general", "notas", "introduccion", "detalle", "detalle tecnico",
    "contexto", "lectura", "hecho", "bloqueos", "metricas", "seguimiento", "acuerdos",
    "puntos tratados", "en curso", "siguiente", "pendiente", "pendientes", "otros", "varios",
}
_COLS_GENERICAS = {
    "tipo", "notas", "nota", "estado", "fecha", "hora", "quien", "cuando", "que paso",
    "descripcion", "detalle", "comentario", "comentarios", "id", "codigo", "nombre", "valor",
}

# Facetas factuales universales (independientes de dominio): (nombre, regex, alias nominales cortos).
# Sin pronombres interrogativos ("cuanto", "cuando", "donde", "quien", "como", "cual") para no activar
# el filtro de calificadores de mem.py contra lineas `Responde a:` recortadas del cuerpo, y acotados
# a <= 96 caracteres para no desplazar el texto util en el `rer_text` del reranker.
_FACETAS: tuple[tuple[str, re.Pattern[str], str], ...] = (
    (
        "coste",
        re.compile(
            r"(?:(?:\d[\d.,]*\s*(?:€|\beur\b|\beuros?\b|\busd\b|\$))"
            r"|\b(?:precio|coste|tarifa|cuota|importe|presupuesto|facturad[oa]|factura|abono|mensuales?|anuales?)\b.{0,30}\d"
            r"|\d.{0,20}\b(?:precio|coste|tarifa|cuota|importe|presupuesto|por asiento|al mes|al ano|al año)\b)",
            re.I,
        ),
        "precio, coste, tarifa, importe",
    ),
    (
        "horario",
        re.compile(
            r"(?:\b\d{1,2}:\d{2}\b|\b(?:utc|cet|gmt)\b|\blunes a viernes\b|\bcada \d+\s*(?:horas?|minutos?|segundos?|dias?|semanas?)\b"
            r"|\b(?:horario|frecuencia|se dispara|se ejecuta|se renueva|fecha limite|calendario|madrugada|diari[oa]|semanal)\b)",
            re.I,
        ),
        "horario, frecuencia, calendario",
    ),
    (
        "plazo",
        re.compile(
            r"(?:\b(?:\d+|dos|tres|cuatro|cinco|seis|siete|diez|quince|treinta)\s+"
            r"(?:dias?|horas?|minutos?|segundos?|semanas?|meses?|anos?|años?)\b.{0,40}"
            r"\b(?:tarda|espera|plazo|durante|borra|conserva|guarda|caduca|vence|retencion|hasta|antes|despues|media)\b"
            r"|\b(?:tarda|espera|plazo|duracion|retencion|caduca|vence|vigencia|antelacion)\b.{0,40}"
            r"\b(?:\d+|dos|tres|cuatro|cinco|seis|siete|diez|quince|treinta)\b)",
            re.I,
        ),
        "plazo, duracion, retencion",
    ),
    (
        "limite",
        re.compile(
            r"(?:\b(?:maximo|minimo|limite|tope|capacidad|aforo|cupo)\b"
            r"|\b(?:admite|soporta|hasta)\s+\d+)",
            re.I,
        ),
        "limite, maximo, capacidad",
    ),
    (
        "responsable",
        re.compile(
            r"\b(?:responsable|encargad[oa]|atiende|revisa|aprueba|autoriza|visto bueno|lider|"
            r"coordinador[a]?|director[a]?|gerente|contacto|quien atiende|quien publica|qa)\b",
            re.I,
        ),
        "responsable, encargado, aprobacion, contacto",
    ),
    (
        "fallo",
        re.compile(
            r"\b(?:no responde|si falla|fallo|error(?:es)?|caid[oa]|averia|incidencia|reinici\w*|"
            r"recuperar|solucion|remedio|bloqueo|descart\w*|reset|si no aparece)\b",
            re.I,
        ),
        "solucion, remedio, fallo, incidencia",
    ),
    (
        "privacidad_baja",
        re.compile(
            r"\b(?:quitar|desinstal\w*|dar de baja|cancelar|borra\w*|elimina\w*|privacidad|"
            r"consentimiento|cifrad[oa]|datos guardados|anonim\w*)\b",
            re.I,
        ),
        "privacidad, borrado, baja, desinstalacion",
    ),
    (
        "ubicacion",
        re.compile(
            r"\b(?:se aloja|alojamiento|servidor|vps|puerto\s+\d+|carpeta|ruta|direccion|"
            r"sede|oficina|almacen|nave|ubicacion|dominio|hosting|url)\b",
            re.I,
        ),
        "ubicacion, alojamiento, acceso",
    ),
    (
        "procedimiento",
        re.compile(
            r"(?:\bpaso\s+(?:uno|dos|tres|cuatro|1|2|3)\b|\b(?:antes de empezar|requisitos?|"
            r"lista de comprobacion|protocolo|procedimiento|instrucciones|guia de)\b)",
            re.I,
        ),
        "pasos, procedimiento, requisitos",
    ),
    (
        "contrato",
        re.compile(
            r"\b(?:suscripcion|planes? de pago|licencia|contrato|proveedor|poliza|seguro|garantia|condiciones)\b",
            re.I,
        ),
        "condiciones, licencia, plan, contrato",
    ),
)


def _fold(texto: str) -> str:
    n = unicodedata.normalize("NFD", (texto or "").lower())
    return "".join(c for c in n if unicodedata.category(c) != "Mn")


def _limpiar(texto: str) -> str:
    t = re.sub(r"[`*_#\[\]|]+", " ", texto or "")
    return re.sub(r"\s+", " ", t).strip(" .,:;-")


def _parse_frontmatter(raw: str) -> tuple[dict[str, str], str, str]:
    m = _FM_RE.match(raw)
    if not m:
        return {}, "", raw
    meta: dict[str, str] = {}
    for line in m.group(1).splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            meta[k.strip().lower()] = v.strip().strip("'\"")
    return meta, m.group(0), raw[m.end():]


def _recortar(texto: str, limite: int = MAX_CHARS) -> str:
    t = re.sub(r"\s+", " ", texto).strip(" |")
    if len(t) <= limite:
        return t
    corte = t[:limite].rsplit(" ", 1)[0].rstrip(" |,.;:-")
    return corte


def _claves_estructurales(sec_body: str, tema_fold: str) -> list[str]:
    claves: list[str] = []
    vistos: set[str] = set()
    for m in _TABLE_HDR_RE.finditer(sec_body):
        for celda in m.group(1).split("|"):
            c = _limpiar(celda)
            cf = _fold(c)
            if 3 <= len(c) <= 36 and cf not in _COLS_GENERICAS and cf not in tema_fold and cf not in vistos:
                vistos.add(cf)
                claves.append(c)
    for m in _BULLET_KEY_RE.finditer(sec_body):
        k = _limpiar(m.group(1))
        kf = _fold(k)
        palabras = kf.split()
        if 1 <= len(palabras) <= 4 and 3 <= len(k) <= 32 and kf not in _COLS_GENERICAS and kf not in tema_fold and kf not in vistos:
            vistos.add(kf)
            claves.append(k)
    return claves[:4]


def generar_responde_a_seccion(nota_titulo: str, nota_desc: str, sec_titulo: str, sec_body: str) -> str:
    """Genera el texto de `Responde a:` para una seccion concreta a partir solo de su titulo y contenido."""
    cuerpo_limpio = _limpiar(sec_body)
    if len(cuerpo_limpio) < 30:
        return ""
    nt = _limpiar(nota_titulo.replace("-", " "))
    st = _limpiar(sec_titulo)
    st_fold = _fold(st)
    nt_fold = _fold(nt)
    if st and st_fold not in _SECCIONES_GENERICAS and st_fold != nt_fold:
        tema = f"{st} ({nt})" if nt and nt_fold not in st_fold else st
    else:
        tema = nt or st
    if not tema:
        return ""

    texto_eval = f"{st}\n{sec_body}"
    texto_fold = _fold(texto_eval)
    alias_nuevos: list[str] = []
    vistos: set[str] = set()
    for _, patron, alias_csv in _FACETAS:
        if patron.search(texto_eval):
            for term in alias_csv.split(","):
                t = term.strip()
                tf = _fold(t)
                if tf and tf not in texto_fold and tf not in vistos:
                    vistos.add(tf)
                    alias_nuevos.append(t)
            if len(alias_nuevos) >= 5:
                break

    if not alias_nuevos:
        return ""
    return _recortar(f"{', '.join(alias_nuevos[:5])} ({tema})")


def anotar_nota_markdown(rel: str, raw: str) -> str:
    """Inserta una linea `Responde a:` determinista en cada seccion sustantiva de una nota Markdown."""
    meta, fm_raw, body = _parse_frontmatter(raw)
    stem = rel.rsplit("/", 1)[-1].rsplit(".", 1)[0]
    nota_titulo = meta.get("name") or stem
    nota_desc = meta.get("description") or ""

    matches = list(_HEADING_RE.finditer(body))
    if not matches:
        if _RESPONDE_RE.search(body):
            return raw
        ra = generar_responde_a_seccion(nota_titulo, nota_desc, nota_titulo, body)
        if not ra:
            return raw
        sep = "" if body.endswith("\n") else "\n"
        return f"{fm_raw}{body}{sep}Responde a: {ra}\n"

    out_parts: list[str] = []
    # Preambulo antes del primer heading
    pre = body[:matches[0].start()]
    if pre.strip() and not _RESPONDE_RE.search(pre):
        ra_pre = generar_responde_a_seccion(nota_titulo, nota_desc, nota_titulo, pre)
        if ra_pre:
            pre = pre.rstrip() + f"\nResponde a: {ra_pre}\n\n"
    out_parts.append(pre)

    for i, m in enumerate(matches):
        inicio = m.start()
        fin = matches[i + 1].start() if i + 1 < len(matches) else len(body)
        bloque = body[inicio:fin]
        sec_titulo = m.group(2).strip()
        sec_cuerpo = body[m.end():fin]
        if not _RESPONDE_RE.search(sec_cuerpo):
            ra = generar_responde_a_seccion(nota_titulo, nota_desc, sec_titulo, sec_cuerpo)
            if ra:
                bloque = bloque.rstrip() + f"\nResponde a: {ra}\n\n"
        out_parts.append(bloque)

    return fm_raw + "".join(out_parts)


def generar_responde_a_decision(d: dict) -> str:
    """Genera `responde_a` nominal corto para una decision solo si aporta alias factuales nuevos."""
    if str(d.get("responde_a") or "").strip():
        return str(d["responde_a"]).strip()
    titulo = _limpiar(str(d.get("title") or ""))
    if not titulo:
        return ""
    cuerpo = f"{titulo} {d.get('decision', '')} {d.get('why', '')}"
    cuerpo_fold = _fold(cuerpo)
    alias_nuevos: list[str] = []
    vistos: set[str] = set()
    for _, patron, alias_csv in _FACETAS:
        if patron.search(cuerpo):
            for term in alias_csv.split(","):
                t = term.strip()
                tf = _fold(t)
                if tf and tf not in cuerpo_fold and tf not in vistos:
                    vistos.add(tf)
                    alias_nuevos.append(t)
            if len(alias_nuevos) >= 4:
                break
    if not alias_nuevos:
        return ""
    return _recortar(f"{', '.join(alias_nuevos[:4])} ({titulo})")


def anotar_corpus(data: dict) -> dict:
    """Devuelve una copia del corpus anotada a ciegas con `Responde a:` (sin leer ni tocar `preguntas`)."""
    archivos_in = data.get("archivos") or {}
    archivos_out = {}
    for rel, contenido in archivos_in.items():
        if (
            isinstance(contenido, str)
            and rel.startswith("memoria/notas/")
            and rel.endswith(".md")
            and not rel.endswith("/MEMORY.md")
        ):
            archivos_out[rel] = anotar_nota_markdown(rel, contenido)
        else:
            archivos_out[rel] = contenido

    decisiones_out = []
    for d in data.get("decisiones") or []:
        d2 = dict(d)
        ra = generar_responde_a_decision(d2)
        if ra:
            d2["responde_a"] = ra
        decisiones_out.append(d2)

    out = dict(data)
    out["archivos"] = archivos_out
    out["decisiones"] = decisiones_out
    return out
