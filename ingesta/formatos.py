"""Lectores de formatos: todo se normaliza a una lista de Mensaje en orden.

- WhatsApp .txt o .zip (iPhone `[05/03/2024, 14:02:11] Ana: texto` y Android `05/03/2024, 14:02 - Ana: texto`),
  con deteccion segura del orden dia/mes.
- Sesiones JSONL de Claude Code (registros user/assistant, sin sidechains ni salidas de herramientas) y de Codex
  (response_item/message), y JSONL generico con rol/autor y texto.
- Correo .eml y .mbox, con hilos por References/In-Reply-To y sin citas, "El ... escribio:" ni firmas.
- Texto o Markdown con lineas `Autor:` y `Fecha:` (o titulos con fecha).
"""
from __future__ import annotations

import email
import email.policy
import email.utils
import csv
import html
import io
import json
import mailbox
import re
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path

from . import IngestaError


@dataclass
class Mensaje:
    fecha: str  # "AAAA-MM-DD HH:MM" o "AAAA-MM-DD HH:MM:SS"
    autor: str
    texto: str
    hilo: str = ""
    asunto: str = ""
    origen: str = ""  # id nativo estable (uuid, Message-ID, sesion:ordinal); vacio en WhatsApp y texto
    clave: str = ""  # la asigna registro_msgs
    extra: dict = field(default_factory=dict)

    @property
    def dia(self) -> str:
        return self.fecha[:10]


@dataclass
class Lectura:
    formato: str
    mensajes: list[Mensaje]
    meta: dict = field(default_factory=dict)


_INVISIBLES = dict.fromkeys(map(ord, "‎‏﻿‪‫‬‭‮"), None)
_ESPACIOS = {0x202F: " ", 0x00A0: " "}
_HORA = r"(?P<H>\d{1,2}):(?P<M>\d{2})(?::(?P<S>\d{2}))?(?:\s*(?P<ap>[AaPp])\.?\s*[Mm]\.?)?"
_FECHA = r"(?P<a>\d{1,2})[/.-](?P<b>\d{1,2})[/.-](?P<y>\d{2,4})"
WA_IOS = re.compile(rf"^\[{_FECHA},?\s+{_HORA}\]\s+(?:(?P<autor>[^:\n]{{1,80}}?):\s?)?(?P<texto>.*)$")
WA_ANDROID = re.compile(rf"^{_FECHA},?\s+{_HORA}\s+[-–]\s+(?:(?P<autor>[^:\n]{{1,80}}?):\s)?(?P<texto>.*)$")
_EDITADO = re.compile(r"\s*<(?:Se edit[oó] este mensaje|This message was edited)\.?>\s*$", re.I)
# Avisos del sistema de WhatsApp que en iPhone llevan el nombre del chat como autor.
_AVISO_WA = re.compile(r"(?i)^(?:los mensajes y las llamadas est[aá]n cifrados|messages and calls are end-to-end"
                       r"|(?:\S+\s){0,4}?(?:cre[oó] el grupo|cre[oó] este grupo|a[nñ]adi[oó] a|sali[oó] del grupo"
                       r"|cambi[oó] (?:el asunto|la descripci[oó]n|el icono|la foto)|created group|changed the subject)\b)")


def _limpia_linea(linea: str) -> str:
    return linea.translate(_INVISIBLES).translate(_ESPACIOS).rstrip("\r")


def _hora_24(m: re.Match) -> tuple[int, int, int]:
    h, mi, s = int(m.group("H")), int(m.group("M")), int(m.group("S") or 0)
    ap = (m.group("ap") or "").lower()
    if ap == "p" and h < 12:
        h += 12
    elif ap == "a" and h == 12:
        h = 0
    return h, mi, s


def _anio(y: str) -> int:
    n = int(y)
    return 2000 + n if n < 100 else n


def detectar_orden(pares: list[tuple[int, int, int]], fijado: str = "") -> tuple[str, bool]:
    """Orden de las fechas de WhatsApp ('dmy' o 'mdy') y si fue ambiguo. `pares` = (a, b, anio) en orden del
    export. Un primer numero > 12 fija dmy; un segundo > 12 fija mdy; los dos a la vez es incoherente. Si nada lo
    fija, gana el orden con menos fechas que retroceden; empate: dmy (movil en espanol)."""
    hay_a = any(a > 12 for a, _, _ in pares)
    hay_b = any(b > 12 for _, b, _ in pares)
    if hay_a and hay_b:
        raise IngestaError("Las fechas del export mezclan dia/mes y mes/dia: no se puede leer sin riesgo")
    detectado = "dmy" if hay_a else "mdy" if hay_b else ""
    if fijado:
        if detectado and detectado != fijado:
            raise IngestaError(f"Esta fuente se leyo antes como {fijado} y este export es {detectado}: "
                               "revisa que sea el mismo chat (no se ha tocado nada)")
        return fijado, False
    if detectado:
        return detectado, False

    def retrocesos(orden: str) -> int:
        prev, n = None, 0
        for a, b, y in pares:
            d, m = (a, b) if orden == "dmy" else (b, a)
            cur = (y, m, d)
            if prev and cur < prev:
                n += 1
            prev = cur
        return n

    rd, rm = retrocesos("dmy"), retrocesos("mdy")
    return ("mdy" if rm < rd else "dmy"), True


def _leer_whatsapp_texto(texto: str, orden_fijado: str = "") -> Lectura:
    crudos: list[tuple[tuple, str, str]] = []  # ((a, b, y, h, mi, s), autor, texto)
    actual = None
    for linea in texto.split("\n"):
        linea = _limpia_linea(linea)
        m = WA_IOS.match(linea) or WA_ANDROID.match(linea)
        if m:
            h, mi, s = _hora_24(m)
            s = s if m.group("S") is not None else None
            autor = (m.group("autor") or "").strip()
            actual = [(int(m.group("a")), int(m.group("b")), _anio(m.group("y")), h, mi, s), autor, m.group("texto")]
            crudos.append(actual)
        elif actual is not None:
            actual[2] += "\n" + linea
    if not crudos:
        raise IngestaError("No parece un export de WhatsApp (no hay lineas con fecha y autor)")
    orden, ambiguo = detectar_orden([(c[0][0], c[0][1], c[0][2]) for c in crudos], orden_fijado)
    out: list[Mensaje] = []
    for (a, b, y, h, mi, s), autor, cuerpo in crudos:
        d, mes = (a, b) if orden == "dmy" else (b, a)
        try:
            dt = datetime(y, mes, d, h, mi, s or 0)
        except ValueError as exc:
            raise IngestaError(f"Fecha imposible en el export ({d}/{mes}/{y}): {exc}") from None
        cuerpo = _EDITADO.sub("", cuerpo).strip()
        if not autor or (len(cuerpo) < 160 and _AVISO_WA.match(cuerpo)):
            continue  # avisos del sistema (Android sin autor; iPhone con el nombre del chat)
        formato = "%Y-%m-%d %H:%M:%S" if s is not None else "%Y-%m-%d %H:%M"
        out.append(Mensaje(fecha=dt.strftime(formato), autor=autor, texto=cuerpo))
    return Lectura("whatsapp", out, {"orden_fecha": orden, "orden_ambiguo": ambiguo})


def _decodificar(data: bytes) -> str:
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


def _leer_whatsapp_zip(ruta: Path, orden_fijado: str = "") -> Lectura:
    with zipfile.ZipFile(ruta) as zf:
        txts = [n for n in zf.namelist() if n.lower().endswith(".txt") and not n.startswith("__MACOSX")]
        if not txts:
            raise IngestaError(f"{ruta.name} no contiene ningun .txt de WhatsApp")
        nombre = next((n for n in txts if Path(n).name.lower() == "_chat.txt"), sorted(txts)[0])
        info = zf.getinfo(nombre)
        if info.file_size > 200 * 1024 * 1024:
            raise IngestaError(f"{nombre} dentro del zip pesa mas de 200 MB")
        lec = _leer_whatsapp_texto(_decodificar(zf.read(nombre)), orden_fijado)
    lec.meta["archivo_en_zip"] = nombre
    return lec


# --------------------------------------------------------------------------- sesiones de agentes (JSONL)
_ETIQUETAS_RUIDO = re.compile(
    r"<(system-reminder|local-command-stdout|local-command-stderr|local-command-caveat|environment_context"
    r"|user_instructions|command-name|command-message|command-args|ide_selection|ide_opened_file)\b[^>]*>.*?</\1>",
    re.S | re.I)
_ETIQUETA_SUELTA = re.compile(r"<(paseo-message|system-reminder)\b[^>]*/>", re.I)


def _texto_agente(texto: str) -> str:
    texto = _ETIQUETA_SUELTA.sub("", _ETIQUETAS_RUIDO.sub("", texto or ""))
    texto = texto.strip()
    if texto.startswith(("# AGENTS.md instructions", "<INSTRUCTIONS>", "[Request interrupted")):
        return ""
    return texto


def _iso_ts(valor) -> str:
    """Marca de tiempo ISO, epoch en s o ms -> 'AAAA-MM-DD HH:MM:SS' en UTC."""
    if valor in (None, ""):
        return ""
    try:
        if isinstance(valor, (int, float)):
            seg = valor / 1000.0 if valor > 1e11 else float(valor)
            return datetime.fromtimestamp(seg, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        s = str(valor).strip().replace("Z", "+00:00")
        dt = datetime.fromisoformat(s)
        if dt.tzinfo:
            dt = dt.astimezone(timezone.utc)
        return dt.strftime("%Y-%m-%d %H:%M:%S")
    except (ValueError, OSError, OverflowError):
        m = re.match(r"(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2}(?::\d{2})?)", str(valor))
        return f"{m.group(1)} {m.group(2)}" if m else ""


def _bloques_texto(contenido, tipos=("text", "input_text", "output_text")) -> str:
    if isinstance(contenido, str):
        return contenido
    if isinstance(contenido, list):
        return "\n".join(str(b.get("text", "")) for b in contenido
                         if isinstance(b, dict) and b.get("type") in tipos and b.get("text"))
    return ""


def _registros_jsonl(texto: str) -> list[dict]:
    out = []
    for linea in texto.split("\n"):
        linea = linea.strip()
        if not linea:
            continue
        try:
            rec = json.loads(linea)
        except json.JSONDecodeError:
            continue
        if isinstance(rec, dict):
            out.append(rec)
    return out


def tipo_jsonl(regs: list[dict]) -> str:
    for r in regs[:400]:
        if r.get("type") in ("session_meta", "response_item", "turn_context"):
            return "codex"
        if r.get("type") in ("user", "assistant") and "sessionId" in r and isinstance(r.get("message"), dict):
            return "claude"
    return "jsonl"


def _leer_claude(regs: list[dict]) -> Lectura:
    out = []
    sesion, cwd = "", ""
    for r in regs:
        if r.get("type") not in ("user", "assistant") or r.get("isSidechain"):
            continue
        msg = r.get("message") if isinstance(r.get("message"), dict) else {}
        texto = _texto_agente(_bloques_texto(msg.get("content"), ("text",)))
        fecha = _iso_ts(r.get("timestamp"))
        if not texto or not fecha:
            continue
        sesion = sesion or str(r.get("sessionId") or "")
        cwd = cwd or str(r.get("cwd") or "")
        out.append(Mensaje(fecha=fecha, autor="usuario" if r["type"] == "user" else "asistente", texto=texto,
                           hilo=str(r.get("sessionId") or ""), origen=str(r.get("uuid") or "")))
    return Lectura("claude", out, {"sesion": sesion, "cwd": cwd})


def _leer_codex(regs: list[dict]) -> Lectura:
    out = []
    sesion, cwd = "", ""
    for i, r in enumerate(regs):
        p = r.get("payload") if isinstance(r.get("payload"), dict) else None
        if r.get("type") == "session_meta" and p:
            sesion = str(p.get("id") or p.get("session_id") or sesion)
            cwd = str(p.get("cwd") or cwd)
            continue
        item = p if (r.get("type") == "response_item" and p) else (r if r.get("type") == "message" else None)
        if not item or item.get("type") != "message" or item.get("role") not in ("user", "assistant"):
            continue
        texto = _texto_agente(_bloques_texto(item.get("content")))
        fecha = _iso_ts(r.get("timestamp"))
        if not texto or not fecha:
            continue
        ordinal = r.get("ordinal", i)
        out.append(Mensaje(fecha=fecha, autor="usuario" if item["role"] == "user" else "asistente", texto=texto,
                           hilo=sesion, origen=f"{sesion}:{ordinal}"))
    return Lectura("codex", out, {"sesion": sesion, "cwd": cwd})


def _leer_jsonl_generico(regs: list[dict]) -> Lectura:
    out = []
    for i, r in enumerate(regs):
        autor = r.get("autor") or r.get("author") or r.get("role") or r.get("from") or r.get("sender")
        texto = r.get("texto") or r.get("text") or _bloques_texto(r.get("content"))
        fecha = _iso_ts(r.get("fecha") or r.get("timestamp") or r.get("date") or r.get("time"))
        if not autor or not isinstance(texto, str) or not texto.strip() or not fecha:
            continue
        if str(autor).lower() in ("system", "tool", "developer"):
            continue
        out.append(Mensaje(fecha=fecha, autor=str(autor), texto=_texto_agente(texto) or texto.strip(),
                           hilo=str(r.get("session") or r.get("conversation") or r.get("hilo") or ""),
                           origen=str(r.get("id") or r.get("uuid") or i)))
    if not out:
        raise IngestaError("El JSONL no tiene mensajes reconocibles (hacen falta autor/rol, texto y fecha)")
    return Lectura("jsonl", out, {})


# --------------------------------------------------------------------------- correo
class _SinHtml(HTMLParser):
    def __init__(self):
        super().__init__()
        self.partes: list[str] = []

    def handle_data(self, data):
        self.partes.append(data)

    def handle_starttag(self, tag, attrs):
        if tag in ("br", "p", "div", "li", "tr"):
            self.partes.append("\n")


_CITA_INICIO = re.compile(r"(?i)^\s*(?:(?:el|on)\s.{0,200}\s(?:escribi[oó]|wrote)\s*:|-{2,}\s*(?:mensaje original"
                          r"|original message)\s*-{0,}|_{5,})\s*$")
_CABECERA_REENVIO = re.compile(r"(?i)^\s*(?:de|from)\s*:\s.+$")
_CABECERA_SIGUE = re.compile(r"(?i)^\s*(?:enviado|sent|para|to|fecha|date|asunto|subject)\s*:")


def limpiar_cuerpo_correo(texto: str) -> str:
    lineas = texto.replace("\r\n", "\n").split("\n")
    out = []
    for i, l in enumerate(lineas):
        if l.rstrip() in ("--", "-- ") or _CITA_INICIO.match(l):
            break
        if _CABECERA_REENVIO.match(l) and any(_CABECERA_SIGUE.match(x) for x in lineas[i + 1:i + 4]):
            break
        if l.lstrip().startswith(">"):
            continue
        out.append(l.rstrip())
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()


def _id_correo(valor) -> str:
    return str(valor or "").strip().strip("<>").strip()


def _asunto_base(asunto: str) -> str:
    return re.sub(r"(?i)^\s*((re|rv|fw|fwd|reenv|res)\s*:\s*)+", "", asunto or "").strip()


def _mensaje_correo(msg) -> Mensaje | None:
    try:
        dt = email.utils.parsedate_to_datetime(str(msg.get("Date", "")))
    except (TypeError, ValueError, IndexError):
        dt = None
    if dt is None:
        return None
    nombre, direccion = email.utils.parseaddr(str(msg.get("From", "")))
    cuerpo = ""
    try:
        parte = msg.get_body(preferencelist=("plain", "html"))
        if parte is not None:
            cuerpo = parte.get_content()
            if parte.get_content_subtype() == "html":
                p = _SinHtml()
                p.feed(cuerpo)
                cuerpo = html.unescape("".join(p.partes))
    except (KeyError, LookupError, AttributeError):
        cuerpo = ""
    cuerpo = limpiar_cuerpo_correo(cuerpo)
    mid = _id_correo(msg.get("Message-ID"))
    refs = [_id_correo(x) for x in str(msg.get("References", "") or "").split() if x.strip()]
    irt = _id_correo(msg.get("In-Reply-To"))
    hilo = refs[0] if refs else (irt or mid)
    asunto = str(msg.get("Subject", "") or "").strip()
    if not mid:
        mid = f"sin-id:{dt.isoformat()}:{direccion}:{asunto}"
    return Mensaje(fecha=dt.strftime("%Y-%m-%d %H:%M:%S"), autor=(nombre or direccion or "desconocido").strip(),
                   texto=cuerpo, hilo=hilo or _asunto_base(asunto), asunto=_asunto_base(asunto), origen=mid,
                   extra={"responde_a": irt})


def _leer_eml(ruta: Path) -> Lectura:
    msg = email.message_from_bytes(ruta.read_bytes(), policy=email.policy.default)
    m = _mensaje_correo(msg)
    return Lectura("correo", [m] if m and m.texto else [], {})


def _leer_mbox(ruta: Path) -> Lectura:
    out = []
    mb = mailbox.mbox(str(ruta), create=False)
    try:
        for clave in mb.iterkeys():
            msg = email.message_from_bytes(mb.get_bytes(clave), policy=email.policy.default)
            m = _mensaje_correo(msg)
            if m and m.texto:
                out.append(m)
    finally:
        mb.close()
    out.sort(key=lambda m: m.fecha)
    return Lectura("correo", out, {})


# --------------------------------------------------------------------------- texto o Markdown con Autor:
_AUTOR = re.compile(r"(?i)^\s*\**autor\**\s*:\s*\**\s*(?P<autor>[^(\n*]+?)\s*\**\s*(?:\((?P<fecha>[^)]*)\))?\s*$")
_FECHA_LINEA = re.compile(r"(?i)^\s*\**fecha\**\s*:\s*\**\s*(?P<fecha>.+?)\s*\**\s*$")
_TITULO_FECHA = re.compile(r"^\s*#{1,6}\s.*?(?P<fecha>\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}/\d{4})")


def fecha_texto(valor: str) -> str:
    """'2026-01-05', '2026-01-05 10:30' o '05/01/2026 10:30' (dia/mes) -> 'AAAA-MM-DD[ HH:MM]'; '' si no es fecha."""
    v = (valor or "").strip()
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})(?:[ T](\d{1,2}):(\d{2}))?", v)
    if not m:
        m2 = re.match(r"^(\d{1,2})/(\d{1,2})/(\d{4})(?:[ ,]+(\d{1,2}):(\d{2}))?", v)
        if not m2:
            return ""
        d, mes, y, h, mi = m2.groups()
        m_parts = (y, f"{int(mes):02d}", f"{int(d):02d}", h, mi)
    else:
        m_parts = m.groups()
    y, mes, d, h, mi = m_parts
    try:
        datetime(int(y), int(mes), int(d))
    except ValueError:
        return ""
    base = f"{y}-{mes}-{d}"
    return f"{base} {int(h):02d}:{mi}" if h else f"{base} 00:00"


def _leer_texto_autor(texto: str, fecha_defecto: str = "") -> Lectura:
    fecha = fecha_texto(fecha_defecto) if fecha_defecto else ""
    if fecha_defecto and not fecha:
        raise IngestaError(f"--fecha no valida: {fecha_defecto} (usa AAAA-MM-DD)")
    out: list[Mensaje] = []
    actual: Mensaje | None = None
    sueltas: list[str] = []
    for linea in texto.replace("\r\n", "\n").split("\n"):
        mt = _TITULO_FECHA.match(linea)
        mf = _FECHA_LINEA.match(linea)
        ma = _AUTOR.match(linea)
        if mt or mf:
            nueva = fecha_texto((mt or mf).group("fecha"))
            if nueva:
                fecha, actual = nueva, None
                continue
        if ma:
            propia = fecha_texto(ma.group("fecha") or "") if ma.group("fecha") else ""
            if not (propia or fecha):
                raise IngestaError("Hay un 'Autor:' sin fecha: pon 'Fecha: AAAA-MM-DD' antes o usa --fecha")
            actual = Mensaje(fecha=propia or fecha, autor=ma.group("autor").strip(), texto="")
            out.append(actual)
            continue
        if actual is not None:
            actual.texto += linea + "\n"
        elif linea.strip():
            sueltas.append(linea)
    for m in out:
        m.texto = m.texto.strip()
    out = [m for m in out if m.texto]
    if not out:
        if not fecha:
            raise IngestaError("El texto no tiene fecha: anade 'Fecha: AAAA-MM-DD' o usa --fecha AAAA-MM-DD")
        cuerpo = "\n".join(sueltas).strip()
        out = [Mensaje(fecha=fecha, autor="desconocido", texto=cuerpo)] if cuerpo else []
    return Lectura("texto", out, {})


# --------------------------------------------------------------------------- exportaciones (importadores/)
def _sin_espacios(valor) -> str:
    return re.sub(r"\s+", " ", str(valor or "")).strip()


def leer_chatgpt(datos) -> Lectura:
    """Export de ChatGPT (conversations.json). Cada conversacion tiene un arbol `mapping`: se recorre la rama de
    `current_node` hacia atras y se dejan los mensajes de usuario y asistente con texto."""
    if not isinstance(datos, list):
        raise IngestaError("conversations.json de ChatGPT debe ser una lista de conversaciones")
    out: list[Mensaje] = []
    for i, conv in enumerate(datos):
        if not isinstance(conv, dict) or not isinstance(conv.get("mapping"), dict):
            continue
        mapa = conv["mapping"]
        hilo = str(conv.get("conversation_id") or conv.get("id") or f"conv-{i}")
        titulo = _sin_espacios(conv.get("title"))
        ramas, vistos, nodo = [], set(), conv.get("current_node")
        while nodo in mapa and nodo not in vistos:
            vistos.add(nodo)
            ramas.append(mapa[nodo])
            nodo = mapa[nodo].get("parent") if isinstance(mapa[nodo], dict) else None
        for nd in reversed(ramas):
            msg = nd.get("message") if isinstance(nd, dict) else None
            if not isinstance(msg, dict):
                continue
            autor = msg.get("author") if isinstance(msg.get("author"), dict) else {}
            contenido = msg.get("content") if isinstance(msg.get("content"), dict) else {}
            partes = contenido.get("parts") if isinstance(contenido.get("parts"), list) else []
            texto = "\n".join(p for p in partes if isinstance(p, str)).strip()
            fecha = _iso_ts(msg.get("create_time"))
            if autor.get("role") in ("user", "assistant") and texto and fecha:
                out.append(Mensaje(fecha=fecha, autor="usuario" if autor["role"] == "user" else "asistente",
                                   texto=texto, hilo=hilo, asunto=titulo, origen=str(msg.get("id") or "")))
    return Lectura("chatgpt", out, {})


def leer_claude_export(datos) -> Lectura:
    """Export de Claude (conversations.json): lista de conversaciones con `chat_messages` (sender human o assistant)."""
    if not isinstance(datos, list):
        raise IngestaError("conversations.json de Claude debe ser una lista de conversaciones")
    out: list[Mensaje] = []
    for i, conv in enumerate(datos):
        if not isinstance(conv, dict):
            continue
        hilo = str(conv.get("uuid") or f"conv-{i}")
        titulo = _sin_espacios(conv.get("name"))
        for msg in conv.get("chat_messages") or []:
            if not isinstance(msg, dict) or msg.get("sender") not in ("human", "assistant"):
                continue
            texto = (str(msg.get("text") or "") or _bloques_texto(msg.get("content"), ("text",))).strip()
            fecha = _iso_ts(msg.get("created_at") or conv.get("created_at"))
            if texto and fecha:
                out.append(Mensaje(fecha=fecha, autor="usuario" if msg["sender"] == "human" else "asistente",
                                   texto=texto, hilo=hilo, asunto=titulo, origen=str(msg.get("uuid") or "")))
    return Lectura("claude", out, {})


def leer_notion(archivos: list[tuple[str, str]], fecha_defecto: str) -> Lectura:
    """Exportacion de Notion en Markdown o CSV: cada pagina .md es un mensaje sin autor y cada fila de un CSV, otro.
    Notion no pone fecha en sus paginas: se usa `fecha_defecto` (AAAA-MM-DD)."""
    fecha = f"{fecha_defecto} 00:00"
    out: list[Mensaje] = []
    for nombre, texto in archivos:
        base = nombre.rsplit("/", 1)[-1]
        titulo = re.sub(r"\s[0-9a-f]{32}$", "", Path(base).stem).strip() or base
        if base.lower().endswith(".csv"):
            for n, fila in enumerate(csv.DictReader(io.StringIO(texto)), 1):
                cuerpo = "\n".join(f"{k}: {v}" for k, v in fila.items() if k and str(v or "").strip())
                if cuerpo:
                    out.append(Mensaje(fecha=fecha, autor="", texto=cuerpo, hilo=f"{nombre}#{n}",
                                       asunto=f"{titulo} (fila {n})"))
        elif base.lower().endswith(".md") and texto.strip():
            out.append(Mensaje(fecha=fecha, autor="", texto=texto.strip(), hilo=nombre, asunto=titulo))
    return Lectura("notion", out, {})


def leer_mem0(datos, fecha_defecto: str) -> Lectura:
    """Exportacion JSON de Mem0: una lista de memorias o {"results": [...]}. Cada memoria es un mensaje sin autor."""
    if isinstance(datos, dict):
        datos = datos.get("results") or datos.get("memories") or []
    if not isinstance(datos, list):
        raise IngestaError("La exportacion de Mem0 debe ser una lista de memorias")
    out: list[Mensaje] = []
    for i, mem in enumerate(datos):
        if not isinstance(mem, dict):
            continue
        texto = str(mem.get("memory") or mem.get("text") or "").strip()
        if not texto:
            continue
        fecha = _iso_ts(mem.get("created_at") or mem.get("updated_at")) or f"{fecha_defecto} 00:00"
        out.append(Mensaje(fecha=fecha, autor="", texto=texto, hilo=str(mem.get("id") or f"mem-{i}"),
                           asunto=texto.splitlines()[0][:60], origen=str(mem.get("id") or "")))
    return Lectura("mem0", out, {})


# --------------------------------------------------------------------------- deteccion
def _parece_whatsapp(texto: str) -> bool:
    lineas = [_limpia_linea(l) for l in texto.split("\n")[:60] if l.strip()]
    return sum(1 for l in lineas if WA_IOS.match(l) or WA_ANDROID.match(l)) >= max(1, min(3, len(lineas) // 2))


def detectar_formato(ruta: Path) -> str:
    suf = ruta.suffix.lower()
    if suf == ".zip":
        return "whatsapp-zip"
    if suf == ".eml":
        return "eml"
    if suf == ".mbox":
        return "mbox"
    data = ruta.read_bytes()[:65536]
    texto = _decodificar(data)
    if suf in (".jsonl", ".json"):
        return "jsonl"
    if texto.startswith("From ") and re.search(r"(?mi)^(message-id|date|from):", texto):
        return "mbox"
    if _parece_whatsapp(texto):
        return "whatsapp"
    return "texto"


def leer(ruta: Path, fecha_defecto: str = "", orden_fijado: str = "") -> Lectura:
    ruta = Path(ruta)
    if not ruta.is_file():
        raise IngestaError(f"No existe el archivo: {ruta}")
    fmt = detectar_formato(ruta)
    if fmt == "whatsapp-zip":
        lec = _leer_whatsapp_zip(ruta, orden_fijado)
    elif fmt == "eml":
        lec = _leer_eml(ruta)
    elif fmt == "mbox":
        lec = _leer_mbox(ruta)
    elif fmt == "jsonl":
        regs = _registros_jsonl(_decodificar(ruta.read_bytes()))
        tipo = tipo_jsonl(regs)
        lec = _leer_claude(regs) if tipo == "claude" else _leer_codex(regs) if tipo == "codex" else _leer_jsonl_generico(regs)
    elif fmt == "whatsapp":
        lec = _leer_whatsapp_texto(_decodificar(ruta.read_bytes()), orden_fijado)
    else:
        lec = _leer_texto_autor(_decodificar(ruta.read_bytes()), fecha_defecto)
    lec.meta.setdefault("archivo", ruta.name)
    return lec


def leer_texto_whatsapp(texto: str, orden_fijado: str = "") -> Lectura:
    """Atajo para pruebas y para el benchmark: lee un export de WhatsApp ya en memoria."""
    return _leer_whatsapp_texto(texto, orden_fijado)


__all__ = ["Mensaje", "Lectura", "leer", "detectar_formato", "detectar_orden", "fecha_texto",
           "limpiar_cuerpo_correo", "leer_texto_whatsapp", "leer_chatgpt", "leer_claude_export", "leer_notion",
           "leer_mem0"]
