"""Contrato de herramientas del servidor MCP de certeza y proceso hijo que las ejecuta.

La parte de arriba (catalogo y validador) es biblioteca estandar pura y la importa el transporte sin cargar el
motor. `main_hijo` es el proceso hijo privado: recibe peticiones por su stdin, responde por un canal privado
heredado (nunca por stdout, que va a DEVNULL) y es el unico que importa el motor, numpy o el trabajador ONNX.
"""
from __future__ import annotations

import hashlib
import json
import os
import queue
import sys
import threading
import time
from pathlib import Path

RAIZ = Path(__file__).resolve().parent
if str(RAIZ) not in sys.path:  # con -I la carpeta del script no esta en sys.path
    sys.path.insert(0, str(RAIZ))
SALIDA_MAX = 8 * 1024
EXPAND_MAX = 1200
from motor._version import VERSION  # noqa: E402  (fuente unica sincronizada con pyproject.toml)


def _s(n: int) -> dict:
    return {"type": "string", "minLength": 1, "maxLength": n}


def _i(a: int, b: int) -> dict:
    return {"type": "integer", "minimum": a, "maximum": b}


def _schema(props: dict, required: list[str]) -> dict:
    return {"type": "object", "properties": props, "required": required, "additionalProperties": False}


_LECTURA = {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False}
_ESCRITURA = {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False}
# Orden fijo: el listado es determinista (lo pide la especificacion y ayuda a la cache de prompts del cliente).
HERRAMIENTAS = {
    "ask": ("Busca una respuesta citada en la memoria del proyecto. Con [VERIFICA], [ALTERNATIVA] o [ZONA GRIS], "
            "comprueba si algún pasaje responde exactamente; si ninguno, indica que no consta.",
            _schema({"q": _s(500), "alt": {"type": "array", "items": _s(500), "maxItems": 2},
                     "recibo": {"type": "boolean"}, "a_fecha": {"type": "string", "format": "date"}}, ["q"]),
            _LECTURA),
    "expand": ("Amplía una cita por su id.",
               _schema({"id": _s(64), "proyecto": _s(32), "q": _s(500)}, ["id"]), _LECTURA),
    "decide": ("Añade una decisión local. Reutiliza clave al reintentar.",
               _schema({"titulo": _s(120), "decision": _s(800), "motivo": _s(400), "clave": _s(64)},
                       ["titulo", "decision", "motivo", "clave"]), _ESCRITURA),
    "ask_todos": ("Busca en los proyectos autorizados.", _schema({"q": _s(500), "limit": _i(1, 5)}, ["q"]), _LECTURA),
    "pulso": ("Resume el estado de los proyectos autorizados.", _schema({"limit": _i(1, 8)}, []), _LECTURA),
    "buscar_skill": ("Busca skills especializadas en el catálogo bajo demanda por tarea o concepto.",
                     _schema({"q": _s(500), "limit": _i(1, 10)}, ["q"]), _LECTURA),
}


def nombres_activos(escritura: bool, federada: bool, skills: bool = False) -> list[str]:
    return [n for n in HERRAMIENTAS
            if n in ("ask", "expand")
            or (n == "decide" and escritura)
            or (n in ("ask_todos", "pulso") and federada)
            or (n == "buscar_skill" and skills)]


def catalogo(escritura: bool, federada: bool, anotaciones: bool = True, skills: bool = False) -> list[dict]:
    out = []
    for nombre in nombres_activos(escritura, federada, skills=skills):
        desc, schema, ann = HERRAMIENTAS[nombre]
        tool = {"name": nombre, "description": desc, "inputSchema": schema}
        if anotaciones:
            tool["annotations"] = dict(ann)
        out.append(tool)
    return out


def json_canonico(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def validar(schema: dict, valor, ruta: str = "argumentos") -> str | None:
    """Subconjunto de JSON Schema que usa el catalogo. Devuelve el primer error o None."""
    tipo = schema.get("type")
    if tipo == "object":
        if not isinstance(valor, dict):
            return f"{ruta} debe ser un objeto"
        props = schema.get("properties", {})
        for k in schema.get("required", []):
            if k not in valor:
                return f"falta {k}"
        if schema.get("additionalProperties") is False:
            sobran = sorted(set(valor) - set(props))
            if sobran:
                return f"propiedad no admitida: {sobran[0]}"
        for k, v in valor.items():
            err = validar(props[k], v, k) if k in props else None
            if err:
                return err
        return None
    if tipo == "string":
        if not isinstance(valor, str):
            return f"{ruta} debe ser texto"
        if len(valor) < schema.get("minLength", 0) or not valor.strip():
            return f"{ruta} no puede estar vacío"
        if len(valor) > schema.get("maxLength", 1 << 30):
            return f"{ruta} supera {schema['maxLength']} caracteres"
        if schema.get("format") == "date" and not fecha_valida(valor):
            return f"{ruta} debe ser una fecha real AAAA-MM-DD"
        return None
    if tipo == "boolean":
        return None if isinstance(valor, bool) else f"{ruta} debe ser true o false"
    if tipo == "integer":
        if isinstance(valor, bool) or not isinstance(valor, int):
            return f"{ruta} debe ser un entero"
        if not schema.get("minimum", valor) <= valor <= schema.get("maximum", valor):
            return f"{ruta} debe estar entre {schema['minimum']} y {schema['maximum']}"
        return None
    if tipo == "array":
        if not isinstance(valor, list):
            return f"{ruta} debe ser una lista"
        if len(valor) > schema.get("maxItems", 1 << 30):
            return f"{ruta} admite como mucho {schema['maxItems']} elementos"
        for x in valor:
            err = validar(schema["items"], x, ruta)
            if err:
                return err
        return None
    return f"{ruta}: tipo no admitido"


def fecha_valida(valor: str) -> bool:
    """AAAA-MM-DD de calendario real (format "date" de JSON Schema): nada mas llega a los argumentos de git."""
    if not (isinstance(valor, str) and len(valor) == 10 and valor[4] == valor[7] == "-"
            and (valor[:4] + valor[5:7] + valor[8:]).isascii() and (valor[:4] + valor[5:7] + valor[8:]).isdigit()):
        return False
    try:
        time.strptime(valor, "%Y-%m-%d")
    except ValueError:
        return False
    return True


ACCIONES = {
    "ROOT_REQUIRED": "arranca el servidor con --carpeta y la ruta absoluta del proyecto.",
    "ROOT_INVALID": "la carpeta configurada no es un proyecto con memoria/; revisa --carpeta.",
    "PROJECT_UNKNOWN": "usa el alias de un proyecto autorizado con --lectura.",
    "NOT_FOUND": "ese id no existe en el proyecto; usa ask para obtener uno vigente.",
    "UNSAFE_PATH": "memoria/ contiene enlaces o archivos especiales en ese camino; el servidor no los abre.",
    "SECRET_BLOCKED": "el texto parece contener una clave o contraseña; quítala y repite.",
    "KEY_CONFLICT": "esa clave ya guardó otra decisión; usa una clave nueva para un contenido distinto.",
    "DATA_INVALID": "decisiones.jsonl tiene líneas dañadas o no está en UTF-8; repáralo con mem.py lint antes de escribir.",
    "BUSY": "otro proceso está ocupando la memoria; reintenta con los mismos argumentos.",
    "TIMEOUT": "la operación superó su plazo; reintenta o acota la consulta.",
    "INDEX_LIMIT": "la memoria supera los límites del servidor (2.000 archivos, 64 MiB, 5 MiB por texto); reduce memoria/documentos.",
    "INDEX_NOT_READY": "el índice aún no está listo; reintenta en unos segundos.",
    "INVALID_ARGUMENT": "revisa los argumentos; a_fecha debe ser una fecha real AAAA-MM-DD.",
    "CANCELLED": "operación cancelada.",
    "INTERNAL": "error interno del servidor; reintenta.",
}


def texto_error(code: str, detalle: str = "") -> str:
    return f"{code}: {detalle or ACCIONES.get(code, ACCIONES['INTERNAL'])}"


def una_linea(texto: str) -> str:
    """Texto de una nota (no confiable) en una sola linea: sin saltos no puede abrir una linea propia con una
    marca del servidor ([PREMISA DESMENTIDA], [ZONA GRIS]...)."""
    return " ".join(str(texto or "").splitlines())


def neutro(texto: str) -> str:
    """Una linea y, si empieza por corchete, escapado: el pasaje nunca se lee como una marca del servidor."""
    t = una_linea(texto)
    return "\\" + t if t.lstrip().startswith("[") else t


CANDIDATOS_MAX = 5  # zona gris top-5, como la CLI (ZONA_GRIS_MAX del motor)
AVISO_ZONA_GRIS = "[ZONA GRIS] Verifica si algún pasaje responde. Si ninguno lo hace, indica que no consta."
AVISO_ALTERNATIVA = "[ALTERNATIVA] Si la respuesta no encaja exactamente, comprueba esta:"
# Ola 3 (idea 9): con la zona gris compacta del motor, avisos cortos (la instruccion va una vez en la descripcion de
# `ask`) y los candidatos de la misma nota bajo un solo titulo.
AVISO_ZONA_GRIS_CORTO = "[ZONA GRIS]"
AVISO_ALTERNATIVA_CORTO = "[ALTERNATIVA]"


def lineas_candidatos(cands: list[dict], compacta: bool) -> list[str]:
    if not compacta:
        return [linea_candidato(c) for c in cands]
    grupos: dict[tuple, list[dict]] = {}
    for c in cands:
        grupos.setdefault((c.get("file") or c["id"], c.get("title") or ""), []).append(c)
    out = []
    for (_, titulo), cs in grupos.items():
        if len(cs) == 1 or not titulo:
            out += [linea_candidato(c) for c in cs]
            continue
        out.append(neutro(titulo))
        for c in cs:
            sec = c.get("section") or ""
            cab = f" {una_linea(sec)}" if sec and sec != titulo else ""
            out.append(f"  [{c['id']}]{cab}{c.get('marcas') or ''}: {neutro(c['pasaje'])}")
    return out


def linea_candidato(c: dict) -> str:
    """`[id] Titulo › seccion[marcas]: pasaje` en una linea. Las marcas ([ANULADA->...], [REVISAR:...]) las pone el
    motor y van tal cual: un valor antiguo no se confunde con el vigente. Titulo y pasaje no son confiables."""
    sec = c.get("section") or ""
    cab = una_linea(c.get("title") or "") + (f" › {una_linea(sec)}" if sec and sec != c.get("title") else "")
    cab = f" {cab}{c.get('marcas') or ''}" if cab else ""
    return f"[{c['id']}]{cab}: {neutro(c['pasaje'])}"


def formatear_ask(out: dict) -> tuple[list[str], str]:
    """Salida compacta de `ask` para agentes MCP: el mismo contenido que la CLI (respuesta, [VERIFICA] con su
    alternativa y zona gris hasta top-5), sin `| +ids` ni `rel:`. Devuelve los ids citados y el texto."""
    solo_lexico = "\n[SOLO LÉXICO] Modelos semánticos no disponibles." if out["meta"].get("semantica") == "error" else ""
    cands = (out.get("candidatos") or [])[:CANDIDATOS_MAX]
    if out["estado"] == "respuesta":
        verifica = out.get("banda") == "VERIFICA"
        texto = ("[VERIFICA] " if verifica else "") + f"{una_linea(out['cabecera'])}: {neutro(out['pasaje'])}"
        alts = cands if verifica else []
        compacta = bool(out.get("compacta"))
        if alts:
            texto += "\n" + "\n".join([AVISO_ALTERNATIVA_CORTO if compacta else AVISO_ALTERNATIVA]
                                       + lineas_candidatos(alts, compacta))
        return [out["top"]["id"]] + [c["id"] for c in alts], texto + solo_lexico
    if out["estado"] == "premisa_desmentida":
        d = out["desmiente"]
        return [d["id"]], f"[PREMISA DESMENTIDA] [{d['id']}] {neutro(d['title'])}: {neutro(d['pasaje'])}{solo_lexico}"
    if out["estado"] == "zona_gris" and cands:
        compacta = bool(out.get("compacta"))
        lineas = [AVISO_ZONA_GRIS_CORTO if compacta else AVISO_ZONA_GRIS] + lineas_candidatos(cands, compacta)
        return [c["id"] for c in cands], "\n".join(lineas) + solo_lexico
    return [], "Sin resultados." + solo_lexico


def formatear_ask_a_fecha(out: dict) -> tuple[list[str], str]:
    """Salida de `ask` con `a_fecha` (motor/temporal.py): una linea; titulos, pasajes y motivos no son confiables."""
    fecha = out["a_fecha"]
    t = out.get("top")
    if t is not None:
        texto = (f"[A FECHA {fecha}] " + ("[VERIFICA] " if out.get("banda") != "FIRME" else "")
                 + f"[{t['id']}] {una_linea(t['title'])} ({una_linea(t['detalle'])}): {neutro(out['pasaje'])}")
    else:
        motivos = "; ".join(una_linea(m) for m in out.get("motivos") or []) or "sin resultados"
        texto = f"[A FECHA {fecha}] No consta: {motivos}."
    return list(out.get("ids") or []), texto


def recortar(texto: str, tope: int = SALIDA_MAX) -> str:
    raw = texto.encode("utf-8")
    if len(raw) <= tope:
        return texto
    return raw[:tope - 8].decode("utf-8", errors="ignore").rstrip() + "\n[…]"


# =====================================================================
# Proceso hijo
# =====================================================================
class Ejecutor:
    """Atiende operaciones de datos con proyecciones privadas por alias. Un solo hilo de trabajo."""

    def __init__(self, cfg: dict):
        import mcp_workspace as ws

        self.ws = ws
        self.cfg = cfg
        self.raices: dict[str, Path | None] = {"local": Path(cfg["carpeta"]) if cfg.get("carpeta") else None}
        for alias, ruta in (cfg.get("lectura") or {}).items():
            self.raices[alias] = Path(ruta)
        self.invalidas = list(cfg.get("lectura_invalidas") or [])
        self.escritura = bool(cfg.get("escritura"))
        self.proyecciones: dict = {}
        self._motor = None
        self._federacion = None
        self.cancelado = threading.Event()
        self.rid_actual = None
        self.diag: list[str] = []
        self.ttl_pedido = os.environ.get("MEM_WORKER_IDLE_S", "")
        self.ttl_informado = False

    # -- infraestructura --------------------------------------------------
    @property
    def motor(self):
        if self._motor is None:
            if str(RAIZ) not in sys.path:
                sys.path.insert(0, str(RAIZ))
            import registro

            self._motor = registro.cargar_motor()
        return self._motor

    @property
    def federacion(self):
        if self._federacion is None:
            import federacion

            self._federacion = federacion
        return self._federacion

    def _raiz(self, alias: str) -> Path:
        if alias not in self.raices:
            raise self.ws.Denegado("PROJECT_UNKNOWN")
        root = self.raices[alias]
        if root is None:
            raise self.ws.Denegado("ROOT_REQUIRED")
        return root

    def proyeccion(self, alias: str):
        root = self._raiz(alias)
        p = self.proyecciones.get(alias)
        if p is None:
            p = self.ws.Proyeccion(root, alias, self.motor)
            p.cancelar = self.cancelado.is_set
            p.conn.set_progress_handler(lambda: 1 if self.cancelado.is_set() else 0, 2000)
            self.proyecciones[alias] = p
        p.refrescar()
        return p

    # -- despacho ---------------------------------------------------------
    def atender(self, msg: dict) -> dict:
        rid = msg.get("rid")
        self.rid_actual = rid
        self.cancelado.clear()
        try:
            op = msg.get("op")
            if op == "tool":
                texto, es_error = self.herramienta(str(msg.get("name")), msg.get("args") or {},
                                                   float(msg.get("plazo") or 15.0), str(msg.get("cliente") or ""))
                return {"rid": rid, "ok": True, "text": texto, "isError": es_error}
            if op == "resources_list":
                root = self.raices.get("local")
                return {"rid": rid, "ok": True, "resources": self.ws.recursos_legibles(root, self.motor) if root else []}
            if op == "resources_read":
                root = self._raiz("local")
                texto = self.ws.leer_recurso(root, str(msg.get("uri")), self.motor)
                return {"rid": rid, "ok": True, "text": recortar(texto)}
            return {"rid": rid, "ok": False, "code": "INTERNAL"}
        except self.ws.Cancelado:
            return {"rid": rid, "ok": False, "code": "CANCELLED"}
        except self.ws.Denegado as exc:
            return {"rid": rid, "ok": False, "code": exc.code}
        except Exception as exc:  # nunca se filtra el mensaje (podria llevar texto de la consulta o del archivo)
            import sqlite3

            if isinstance(exc, sqlite3.OperationalError) and self.cancelado.is_set():
                return {"rid": rid, "ok": False, "code": "CANCELLED"}
            self.diag.append(f"INTERNAL:{type(exc).__name__}")
            return {"rid": rid, "ok": False, "code": "INTERNAL"}
        finally:
            self.rid_actual = None

    def herramienta(self, nombre: str, args: dict, plazo: float, cliente: str = "") -> tuple[str, bool]:
        inicio = time.monotonic()
        try:
            if nombre == "ask":
                texto = self.ask(args)
            elif nombre == "expand":
                texto = self.expand(args)
            elif nombre == "decide":
                texto = self.decide(args, plazo, cliente)
            elif nombre == "ask_todos":
                texto = self.ask_todos(args, inicio + plazo)
            elif nombre == "pulso":
                texto = self.pulso(args)
            elif nombre == "buscar_skill":
                texto = self.buscar_skill(args)
            else:
                return texto_error("INTERNAL"), True
        except self.ws.Denegado as exc:
            return texto_error(exc.code), True
        if self.motor.secret_lines(texto):
            return texto_error("SECRET_BLOCKED"), True  # ultima barrera: nada que parezca una clave sale
        return recortar(texto), False

    # -- herramientas -----------------------------------------------------
    def ask(self, args: dict) -> str:
        q = args["q"]
        if os.environ.get("CERTEZA_MCP_PRUEBA_BARRERA") == "1" and q == "__barrera__":
            self.cancelado.wait(30.0)  # barrera de las pruebas de cancelacion: espera sin consumir CPU
            raise self.ws.Cancelado()
        p = self.proyeccion("local")
        m = self.motor
        if args.get("a_fecha") is not None:
            return self._ask_a_fecha(p, args)
        conf = self._conf_capas(p)
        eq = conf.get("equipo")
        esperar = (m.capa_en_hilo(lambda: m.capa_equipo_ask(p.root, eq, q, args.get("alt") or []), eq["timeout"] + 1.0)
                   if eq else None)
        for _ in range(2):
            ctx = p.contexto()
            out = m.ask_ctx(ctx, q, alts=args.get("alt") or [], cache=True)
            self._avisar_ttl()
            ids, texto = self._formatear_ask(out)
            if p.citas_vigentes(ids):
                texto = texto + self._recibo(p, out) if args.get("recibo") else texto
                return self._ask_capas(p, args, out, texto, conf, esperar) if conf else texto
            p.refrescar()  # una fuente citada cambio durante la consulta: se reindexa y se repite una vez
        return "Sin resultados."

    def _conf_capas(self, p) -> dict:
        """Capas extra (motor/capas.py) leidas con la apertura segura. Vacio = salida de siempre. Solo el MCP local
        con carpeta propia: el de certeza-server (sin carpeta) nunca consulta capas privadas ni remotas."""
        if self.raices.get("local") is None or self.cfg.get("carpeta") is None:
            return {}
        cfg = self.ws.leer_config(p.root, ("capas",))
        return self.motor.capa_config(p.root, cfg) if cfg.get("capas") else {}

    def _proyeccion_privada(self, carpeta: Path):
        root = self.ws.validar_raiz(str(carpeta))
        clave = f"capa:privada:{root}"  # nunca choca con un alias (nombre_valido rechaza ":")
        p = self.proyecciones.get(clave)
        if p is None:
            p = self.ws.Proyeccion(root, "privada", self.motor)
            p.cancelar = self.cancelado.is_set
            p.conn.set_progress_handler(lambda: 1 if self.cancelado.is_set() else 0, 2000)
            self.proyecciones[clave] = p
        p.refrescar()
        return p

    def _ask_capas(self, p, args: dict, out: dict, texto: str, conf: dict, esperar) -> str:
        """Un bloque por capa, cada una con su indice, ordenados por banda y prioridad de capa ([capa: ...])."""
        m = self.motor
        resultados = [{"capa": "proyecto", "estado": out["estado"], "banda": out.get("banda") or "", "texto": texto}]
        priv = conf.get("privada")
        if priv:
            r = m.capa_no_disponible("privada", priv["error"]) if priv["error"] else None
            if r is None:
                try:
                    pp = self._proyeccion_privada(priv["carpeta"])
                    o = m.ask_ctx(pp.contexto(), args["q"], alts=args.get("alt") or [], cache=True)
                    ids, t = self._formatear_ask(o)
                    r = {"capa": "privada", "estado": o["estado"], "banda": o.get("banda") or "", "texto": t}
                    if not pp.citas_vigentes(ids):
                        r = m.capa_no_disponible("privada", "cambio durante la consulta; repite")
                except self.ws.Denegado as exc:
                    r = m.capa_no_disponible("privada", exc.code)
                except self.ws.Cancelado:
                    raise
                except Exception as exc:  # la capa privada nunca tumba la respuesta del proyecto
                    if self.cancelado.is_set():
                        raise
                    r = m.capa_no_disponible("privada", f"error {type(exc).__name__}")
            resultados.append(r)
        if esperar is not None:
            resultados.append(esperar() or m.capa_no_disponible("equipo", "tiempo agotado"))
        return m.capa_texto(m.capa_ordenar(resultados))

    def _ask_a_fecha(self, p, args: dict) -> str:
        """F18/F42: lo que decia la memoria en `a_fecha`. Fecha estricta antes de tocar git; decisiones de los bytes
        verificados de la proyeccion y versiones de Git solo de archivos que la proyeccion indexa."""
        if not fecha_valida(args["a_fecha"]):
            raise self.ws.Denegado("INVALID_ARGUMENT")
        for _ in range(2):
            ctx = p.contexto()
            out = self.motor.temporal_ask_ctx(ctx, args["q"], args["a_fecha"], alts=args.get("alt") or [],
                                              decisiones=p.decisiones_crudas(), permitidos=set(p.fuentes), cache=True)
            self._avisar_ttl()
            ids, texto = formatear_ask_a_fecha(out)
            if p.citas_vigentes(ids):
                return texto
            p.refrescar()
        return "Sin resultados."

    def _recibo(self, p, out: dict) -> str:
        """Linea `[RECIBO]` de la cita principal con los mismos bytes que la proyeccion indexo (apertura segura)."""
        cita = out.get("desmiente") if out.get("estado") == "premisa_desmentida" else out.get("top")
        rel = (cita or {}).get("file")
        if out.get("estado") not in ("respuesta", "premisa_desmentida") or rel not in p.fuentes:
            return ""
        try:
            data, _ = self.ws.leer_seguro(p.root, rel, self.ws.MAX_BINARIO)
        except (self.ws.Denegado, OSError):
            return ""  # sin recibo, pero la respuesta ya verificada sale igual
        if hashlib.sha256(data).hexdigest() != p.fuentes[rel][2]:
            return ""  # cambio tras citar: sin recibo antes que uno que no case con lo respondido
        return "\n" + self.motor.recibo_de_bytes(rel, data, out.get("pasaje") or cita.get("pasaje") or "")

    def _formatear_ask(self, out: dict) -> tuple[list[str], str]:
        return formatear_ask(out)

    def expand(self, args: dict) -> str:
        if ":" in args["id"] and not args.get("proyecto") and self.motor.capa_separar_id(args["id"])[0]:
            return self._expand_capa(args)
        alias = args.get("proyecto") or "local"
        return self._expand_en(self.proyeccion(alias), args)

    def _expand_capa(self, args: dict) -> str:
        """`privada:<id>` y `equipo:<id>`: amplia una cita de esas capas (motor/capas.py)."""
        m = self.motor
        capa, ident = m.capa_separar_id(args["id"])
        conf = self._conf_capas(self.proyeccion("local")).get(capa)
        if not conf or conf.get("error"):
            raise self.ws.Denegado("NOT_FOUND")
        if capa == "privada":
            texto = self._expand_en(self._proyeccion_privada(conf["carpeta"]), dict(args, id=ident))
        else:
            try:
                texto = m.capa_equipo_expand(self._raiz("local"), conf, ident, args.get("q") or "")
            except m.capa_NoDisponible as exc:
                texto = f"No disponible ({exc.motivo})."
        return m.capa_etiquetar(capa, texto)

    def _expand_en(self, p, args: dict) -> str:
        m = self.motor
        ctx = p.contexto()
        c, _ = m.get_doc(ctx, args["id"])
        if c is None:
            raise self.ws.Denegado("NOT_FOUND")
        sec = c["section"] if c["section"] and c["section"] != c["title"] else ""
        cab = f"[{c['id']}] {c['title']}" + (f" › {sec}" if sec else "") + m._flags(c, ctx)
        if args.get("q"):
            terms = m._query_terms(m.tokenize_query(args["q"]), ctx.syn)
            cuerpo = m.extract_passage(c["body"], c["description"], terms, EXPAND_MAX,
                                       head=f"{c['title']} {c['section']}") or ""
        else:
            cuerpo = "\n".join(x for x in (c["description"], c["body"]) if x)
        if len(cuerpo) > EXPAND_MAX:
            corte = cuerpo[:EXPAND_MAX].rsplit(" ", 1)[0]
            cuerpo = (corte if len(corte) > EXPAND_MAX // 2 else cuerpo[:EXPAND_MAX]).rstrip() + " […]"
        if not p.citas_vigentes([c["id"]]):
            raise self.ws.Denegado("NOT_FOUND")
        cuerpo = "\n".join("\\" + ln if ln.lstrip().startswith("[") else ln for ln in cuerpo.split("\n"))
        return f"{cab}\n{cuerpo}"

    def decide(self, args: dict, plazo: float, cliente: str = "") -> str:
        root = self._raiz("local")
        rec = self.ws.decidir(root, self.motor, args["titulo"], args["decision"], args["motivo"], args["clave"],
                              lock_timeout=max(0.1, min(4.0, plazo - 1.0)), agente=cliente)
        cuarentena = " en cuarentena" if rec.get("confianza") == "cuarentena" else ""
        aviso = " Aviso: el índice Markdown de decisiones quedó pendiente." if rec.get("indice_pendiente") else ""
        return f"Guardada [{rec['id']}]{cuarentena}.{aviso}"

    def ask_todos(self, args: dict, limite_t: float) -> str:
        q, limite = args["q"], int(args.get("limit") or 5)
        fed = self.federacion
        hits, sin_acierto, inaccesibles = [], [], []
        previo = os.environ.get("MEM_NO_SEMANTIC")
        os.environ["MEM_NO_SEMANTIC"] = "1"  # como `certeza ask-todos`: lexico entre proyectos, mismo plazo para todos
        try:
            for alias in [a for a, r in self.raices.items() if r is not None]:
                if time.monotonic() >= limite_t or self.cancelado.is_set():
                    inaccesibles.append(alias)
                    continue
                try:
                    p = self.proyeccion(alias)
                    out = self.motor.ask_ctx(p.contexto(), q)
                except self.ws.Denegado:
                    inaccesibles.append(alias)
                    continue
                hit = fed.hit_desde_ask(out, q) if out["estado"] == "respuesta" else None
                if hit and p.citas_vigentes([hit["id"]]):
                    hits.append(dict(hit, proyecto=alias))
                else:
                    sin_acierto.append(alias)
        finally:
            if previo is None:
                os.environ.pop("MEM_NO_SEMANTIC", None)
            else:
                os.environ["MEM_NO_SEMANTIC"] = previo
        if self.cancelado.is_set():
            raise self.ws.Cancelado()
        inaccesibles += self.invalidas
        qt = fed.tokens_contenido(q)
        hits.sort(key=lambda h: fed._clave_ranking_federado(h, qt), reverse=True)
        lineas = [f"[{h['proyecto']}/{h['id']}] {neutro(h['respuesta'])}" for h in hits[:limite]]
        if not hits:
            lineas.append(f"Sin resultados en {len(sin_acierto)} proyecto(s).")
        if inaccesibles:
            lineas.append(f"Inaccesibles: {', '.join(inaccesibles)}.")
        return "\n".join(lineas)

    def pulso(self, args: dict) -> str:
        limite = int(args.get("limit") or 8)
        lineas = []
        for alias in [a for a, r in self.raices.items() if r is not None][:limite]:
            try:
                linea = self.ws.pulso_alias(self.raices[alias], alias, self.motor, self.federacion)
            except self.ws.Denegado:
                linea = f"{alias}: inaccesible"
            lineas.append(linea if not self.motor.secret_lines(linea) else f"{alias}: retenido (posible clave)")
        lineas += [f"{alias}: inaccesible" for alias in self.invalidas]
        return "\n".join(lineas) or "Sin proyectos autorizados."

    def buscar_skill(self, args: dict) -> str:
        import skills_catalogo as sc

        res = sc.buscar_skills(args["q"], limit=int(args.get("limit") or 5))
        return sc.formatear_busqueda(res)

    def _avisar_ttl(self) -> None:
        """Si --idle-models pidio un TTL y el trabajador ya estaba vivo con otro, se informa sin reiniciarlo."""
        if self.ttl_informado or not self.ttl_pedido or self._motor is None:
            return
        for c in list(self._motor._SEM_CACHE.values()):
            efectivo = ((c or {}).get("worker") or {}).get("idle_s")
            if efectivo is not None:
                self.ttl_informado = True
                if float(efectivo) != float(self.ttl_pedido):
                    self.diag.append(f"trabajador semantico ya activo: TTL efectivo {float(efectivo):g} s")
                return

    def liberar(self) -> None:
        """Tras un rato sin peticiones suelta proyecciones y matrices; la siguiente consulta las reconstruye."""
        for p in self.proyecciones.values():
            p.cerrar()
        self.proyecciones.clear()
        if self._motor is not None:
            self._motor._VEC_CACHE.clear()
            getattr(self._motor, "_QV_CACHE", {}).clear()
        import gc

        gc.collect()


def _abrir_canal(valor: str) -> int:
    if os.name == "nt":
        import msvcrt

        return msvcrt.open_osfhandle(int(valor), os.O_WRONLY)
    return int(valor)


def main_hijo(argv: list[str]) -> int:
    cfg = json.loads(argv[argv.index("--config") + 1])
    fd = _abrir_canal(argv[argv.index("--canal") + 1])
    if os.name == "nt":
        import msvcrt

        msvcrt.setmode(fd, os.O_BINARY)
    candado = threading.Lock()

    def emitir(obj: dict) -> None:
        data = (json.dumps(obj, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
        with candado:
            vista = memoryview(data)
            while vista:
                n = os.write(fd, vista)
                vista = vista[n:]

    if os.environ.get("CERTEZA_MCP_PRUEBA_RUIDO") == "1":
        print("ruido: hijo")
        os.write(1, b"ruido: hijo fd 1\n")
    ej = Ejecutor(cfg)
    cola: queue.Queue = queue.Queue()

    def lector() -> None:
        for linea in sys.stdin.buffer:
            try:
                msg = json.loads(linea)
            except ValueError:
                continue
            if not isinstance(msg, dict):
                continue
            if msg.get("op") == "cancel":
                if msg.get("rid") == ej.rid_actual:
                    ej.cancelado.set()
                continue
            cola.put(msg)
        cola.put(None)
        ej.cancelado.set()  # el transporte se fue: lo que este en curso deja de importar

    threading.Thread(target=lector, daemon=True).start()
    ocio = float(os.environ.get("MEM_WORKER_IDLE_S") or 300.0)
    try:
        while True:
            try:
                msg = cola.get(timeout=ocio)
            except queue.Empty:
                ej.liberar()
                continue
            if msg is None:
                return 0
            resp = ej.atender(msg)
            if ej.diag:
                resp["diag"] = ej.diag[:]
                ej.diag.clear()
            emitir(resp)
    except OSError:
        return 0  # el canal privado se cerro: el transporte termino


if __name__ == "__main__":
    sys.exit(main_hijo(sys.argv[1:]))
