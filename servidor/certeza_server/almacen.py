"""Almacen de un espacio: una base SQLite por espacio (`tenants/<uuid>/memoria.sqlite`) con sus archivos fuente.

- La tabla `srv_fuentes` guarda ruta y bytes de cada archivo, igual que el paquete de la nube (`nube/paquete.py`):
  exportar e importar dan el mismo formato y nadie queda atado al servidor.
- El indice es el del motor (`index_verified`, mismo FTS5 y mismo BM25 que en local). Cada escritura guarda fuentes,
  indice y generacion en una sola transaccion; las decisiones usan `construir_decision`, la parte pura de
  `add_decision`, dentro de esa misma transaccion.
- Los vectores se calculan en el paso de escritura, fuera de la transaccion: las consultas no los calculan en caliente.
- Conexiones blindadas: `mode=rw`, `trusted_schema=OFF` y un autorizador que prohibe ATTACH, DETACH y la carga de
  extensiones. Una conexion no puede abrir el archivo de otro espacio.
- Revisiones: el ETag de un archivo es `"sha256:<hex>"` de sus bytes y el del espacio, el hash del manifiesto
  (`paquete.manifest_hash`). Las condiciones `If-Match` se comprueban dentro de la transaccion de escritura.
- Archivos de control (`decisiones.jsonl`, `firmas.jsonl`, `.mem-config.json`): nunca se escriben ni se borran
  sueltos. Las decisiones entran por `decidir` y `confirmar_decision`; un paquete que los cambie solo lo importa
  una clave `admin`. Las notas que cambia una clave de escritura entran siempre en cuarentena.
- Importar guarda antes una copia de la base (`anterior-importacion.bak`, una generacion) y, si algo falla a mitad o
  el resultado no queda integro, deja el espacio exactamente como estaba.
"""
from __future__ import annotations

import gzip
import hashlib
import io
import json
import os
import re
import sqlite3
import tarfile
import time
import zlib
from pathlib import Path, PurePosixPath

from .motor_ref import motor, paquete, ws

MAX_TEXTO = ws.MAX_TEXTO
MAX_BINARIO = ws.MAX_BINARIO
MAX_ARCHIVOS = ws.MAX_ARCHIVOS
MAX_TOTAL = ws.MAX_TOTAL
MAX_CONFIG = ws.MAX_CONFIG
UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
INDEXABLES = ("nota", "decision", "leccion", "pendiente", "estado", "doc", "regla")

_SQL_FUENTES = ("CREATE TABLE IF NOT EXISTS srv_fuentes (ruta TEXT PRIMARY KEY, datos BLOB NOT NULL, "
                "sha256 TEXT NOT NULL, actualizado INTEGER NOT NULL)")
ANTERIOR = "anterior-importacion.bak"  # fuera del patron *.sqlite de Litestream: no se replica
DECISIONES = "memoria/decisiones.jsonl"
CONTROL = frozenset({DECISIONES, "memoria/firmas.jsonl", "memoria/.mem-config.json"})
_FM = re.compile(r"\A﻿?---[ \t]*\r?\n(.*?)^---[ \t]*\r?$", re.S | re.M)
_CONFIANZA = re.compile(r"(?m)^confianza:[ \t]*([^\r\n]*?)[ \t]*\r?$")


def etag_de(sha_hex: str) -> str:
    return f'"sha256:{sha_hex}"'


def exigir(condicion: list[str] | None, actual: str | None) -> None:
    """If-Match: None = sin condicion; `*` vale si existe; si no, el ETag actual tiene que estar en la lista."""
    if condicion is None:
        return
    if actual is None or not ("*" in condicion or actual in condicion):
        raise ErrorAlmacen("REVISION_CONFLICT")


def es_control(rel: str) -> bool:
    """Archivo de control, sin distinguir mayusculas: en Windows y macOS `Decisiones.jsonl` es el mismo archivo."""
    return rel.casefold() in CONTROL


_CAMPO_CONFIANZA = re.compile(r"(?i)^\s*(?:confianza|confirmada_por)\s*:")


def nota_en_cuarentena(data: bytes) -> bytes:
    """Deja una nota con `confianza: cuarentena` y sin `confirmada_por:` en su cabecera, leida como la lee el motor
    (`parse_frontmatter`: la ultima clave gana y una clave sin valor abre una lista con las lineas siguientes)."""
    try:
        texto = data.decode("utf-8")
    except UnicodeDecodeError:
        raise ErrorAlmacen("DATA_INVALID", "la nota no es UTF-8") from None
    bom = "\ufeff" if texto.startswith("\ufeff") else ""
    cuerpo = texto.lstrip("\ufeff")
    nl = "\r\n" if "\r\n" in cuerpo else "\n"
    marcas = list(re.finditer(r"^---\s*$", cuerpo, re.M))[:2] if cuerpo.startswith("---") else []
    if len(marcas) == 2:
        cab, fuera = [], False
        for linea in cuerpo[marcas[0].end():marcas[1].start()].splitlines(keepends=True):
            if fuera and (not linea.strip() or linea[:1] in " \t" or linea.lstrip().startswith("-")):
                continue  # lineas hijas de un `confianza:` o `confirmada_por:` sin valor
            m = _CAMPO_CONFIANZA.match(linea)
            fuera = bool(m) and re.fullmatch(r"\s*(?:[|>][+-]?)?\s*", linea[m.end():]) is not None
            if not m:
                cab.append(linea)
        cabecera = "".join(cab)
        if not cabecera.endswith(("\n", "\r")):
            cabecera += nl
        nuevo = cuerpo[:marcas[0].end()] + cabecera + "confianza: cuarentena" + nl + cuerpo[marcas[1].start():]
    else:
        nuevo = f"---{nl}confianza: cuarentena{nl}---{nl}{nl}" + cuerpo
    meta, _ = motor.parse_frontmatter(nuevo)
    if meta.get("confianza") != "cuarentena" or "confirmada_por" in meta:
        raise ErrorAlmacen("DATA_INVALID", "cabecera de nota no admitida")
    return (bom + nuevo).encode("utf-8")


def confianza_nota(texto: str) -> str:
    fm = _FM.match(texto)
    m = _CONFIANZA.search(fm.group(1)) if fm else None
    return motor.procedencia_confianza(m.group(1) if m else "")


def confirmar_texto_nota(raw: str, quien: str, hoy: str) -> tuple[str, bool]:
    """Como `confirm_note` sobre el texto: saca la nota de la cuarentena, anota `confirmada_por:` y renueva
    `confirmada:`. Devuelve (texto nuevo, estaba en cuarentena)."""
    fm = _FM.match(raw)
    m_conf = _CONFIANZA.search(fm.group(1)) if fm else None
    en_cuarentena = bool(m_conf) and motor.procedencia_confianza(m_conf.group(1)) == "cuarentena"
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
    else:
        raw = re.sub(r"(?m)^---\s*$", f"---\nconfirmada: {hoy}", raw, count=1)
    return raw, en_cuarentena


class ErrorAlmacen(Exception):
    """Error con codigo estable (los de mcp_tools.ACCIONES y unos pocos propios del servidor)."""

    def __init__(self, code: str, detalle: str = ""):
        super().__init__(code)
        self.code = code
        self.detalle = detalle


# ---------------------------------------------------------------------
# Conexiones blindadas
# ---------------------------------------------------------------------
_PROHIBIDAS = {getattr(sqlite3, "SQLITE_ATTACH", 24), getattr(sqlite3, "SQLITE_DETACH", 25)}
_FUNCION = getattr(sqlite3, "SQLITE_FUNCTION", 31)


def _autorizador(accion, arg1, arg2, _db, _origen):
    if accion in _PROHIBIDAS:
        return sqlite3.SQLITE_DENY
    if accion == _FUNCION and str(arg2 or "").lower() == "load_extension":
        return sqlite3.SQLITE_DENY
    return sqlite3.SQLITE_OK


def abrir(ruta: Path, crear: bool = False) -> sqlite3.Connection:
    """Abre la base de un espacio. `mode=rw` no crea archivos: un id mal formado nunca deja una base nueva."""
    if crear and not ruta.exists():
        ruta.parent.mkdir(parents=True, exist_ok=True)
        sqlite3.connect(ruta.resolve().as_uri() + "?mode=rwc", uri=True).close()
    conn = sqlite3.connect(ruta.resolve().as_uri() + "?mode=rw", uri=True, timeout=15, isolation_level=None)
    try:
        if hasattr(conn, "enable_load_extension"):
            conn.enable_load_extension(False)
        conn.execute("PRAGMA trusted_schema=OFF")
        conn.execute("PRAGMA busy_timeout=15000")
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.set_authorizer(_autorizador)
    except BaseException:
        conn.close()
        raise
    return conn


# ---------------------------------------------------------------------
# Politica de rutas
# ---------------------------------------------------------------------
def tipo_de(rel: str) -> str | None:
    """Tipo de indice de una ruta (las mismas reglas que el MCP y `index_sources`); None si se guarda sin indexar."""
    if rel == "AGENTS.md":
        return "regla"
    partes = rel.split("/")
    if partes[0] != "memoria" or len(partes) < 2:
        return None
    nombre = partes[-1]
    if len(partes) == 2:
        if nombre == ".mem-config.json":
            return "config"
        return ws._tipo_raiz_memoria(nombre)
    if partes[1] == "notas" and len(partes) == 3 and nombre.lower().endswith(".md"):
        return "memory" if nombre == "MEMORY.md" else "nota"
    if partes[1] == "documentos" and PurePosixPath(nombre).suffix.lower() in ws.DOC_TEXTO | ws.DOC_BINARIO:
        return "doc"
    return None


def ruta_valida(rel: str) -> bool:
    """Datos de memoria/ (politica de la nube), AGENTS.md y documentos de memoria/documentos/ que lee el MCP local
    (.md, .txt, .csv, .tsv y .docx; .docx es el unico binario con tope de descompresion en el motor)."""
    if rel in ("AGENTS.md", "memoria/.mem-config.json"):
        return True
    if not all(ws.nombre_valido(p) for p in rel.split("/")):
        return False
    return tipo_de(rel) == "doc" or motor.is_data_rel(rel, [])


def orden_local(rel: str) -> tuple:
    """Mismo orden en que `index_sources` indexa en local: notas, decisiones, lecciones, pendientes, estado, AGENTS.md
    y documentos (os.walk ordenado: archivos de una carpeta antes que sus subcarpetas). En un empate de puntuacion el
    motor desempata por orden de insercion: con el mismo orden, las mismas respuestas que en local."""
    tipo = tipo_de(rel)
    nombre = rel.rsplit("/", 1)[-1]
    if tipo == "doc":
        partes = rel.split("/")[2:]
        return (6, tuple((1, p) for p in partes[:-1]) + ((0, partes[-1]),))
    rango = {"nota": 0, "decision": 1, "leccion": 2, "pendiente": 3, "estado": 4, "regla": 5}.get(tipo, 7)
    return (rango, ((0, nombre),))


def _limite(rel: str) -> int:
    if rel == "memoria/.mem-config.json":
        return MAX_CONFIG
    return MAX_BINARIO if PurePosixPath(rel).suffix.lower() in ws.DOC_BINARIO else MAX_TEXTO


def _texto(rel: str, data: bytes) -> str:
    if PurePosixPath(rel).suffix.lower() in ws.DOC_BINARIO:
        try:
            secciones, _ = motor._extract_doc_sections(Path(rel), data)
        except Exception:
            return ""
        return "\n".join(f"{t}\n{c}" for t, c in secciones)
    return motor.decode_text(data)


def comprobar_archivo(rel: str, data: bytes) -> None:
    """Ruta permitida, tamano dentro del limite y sin nada que parezca una clave (barrera al escribir)."""
    if not ruta_valida(rel):
        raise ErrorAlmacen("UNSAFE_PATH", f"ruta no admitida: {rel[:200]}")
    if len(data) > _limite(rel):
        raise ErrorAlmacen("INDEX_LIMIT")
    if motor.secret_lines(_texto(rel, data).replace("\x00", "")):
        raise ErrorAlmacen("SECRET_BLOCKED")


def _lineas_decisiones(data: bytes) -> tuple[list[dict], list[int]]:
    """Como read_decisions_raw, pero desde bytes: (registros en orden, lineas corruptas)."""
    registros, malas = [], []
    for i, linea in enumerate(motor.decode_text(data).split("\n"), 1):
        linea = linea.strip()
        if not linea:
            continue
        try:
            rec = json.loads(linea)
        except json.JSONDecodeError:
            malas.append(i)
            continue
        if not isinstance(rec, dict) or not isinstance(rec.get("id"), str) or not rec["id"]:
            malas.append(i)
            continue
        registros.append(rec)
    return registros, malas


# ---------------------------------------------------------------------
# Espacio
# ---------------------------------------------------------------------
class Espacio:
    """Un espacio abierto en un proceso. Lo usa siempre el mismo proceso (escrituras en orden y cache caliente)."""

    def __init__(self, raiz_datos: Path, espacio_id: str, crear: bool = False):
        if not UUID_RE.match(espacio_id):
            raise ErrorAlmacen("PROJECT_UNKNOWN")
        self.id = espacio_id
        self.dir = Path(raiz_datos) / "tenants" / espacio_id
        self.db = self.dir / "memoria.sqlite"
        if not crear and not self.db.is_file():
            raise ErrorAlmacen("PROJECT_UNKNOWN")
        self.motor = motor
        self.conn = abrir(self.db, crear=crear)
        motor.ensure_schema(self.conn)
        self.conn.execute(_SQL_FUENTES)
        self._ctx = None
        self._cfg_sha = None
        self.sincronizar_indice()

    # -- lectura de fuentes ----------------------------------------------
    def fuentes(self) -> dict[str, bytes]:
        return {r[0]: bytes(r[1]) for r in self.conn.execute("SELECT ruta, datos FROM srv_fuentes ORDER BY ruta")}

    def _fuente(self, rel: str) -> bytes | None:
        row = self.conn.execute("SELECT datos FROM srv_fuentes WHERE ruta = ?", (rel,)).fetchone()
        return bytes(row[0]) if row else None

    def _cfg(self) -> dict:
        """Solo `synonyms` de .mem-config.json: el modelo es del servidor, no de cada espacio (RAM compartida)."""
        raw = self._fuente("memoria/.mem-config.json")
        if not raw:
            return {}
        try:
            cfg = json.loads(motor.decode_text(raw))
        except (ValueError, RecursionError):
            return {}
        return {"synonyms": cfg["synonyms"]} if isinstance(cfg, dict) and isinstance(cfg.get("synonyms"), dict) else {}

    def _memory_desc(self) -> dict[str, str]:
        raw = self._fuente("memoria/notas/MEMORY.md")
        if not raw:
            return {}
        texto = motor.decode_text(raw)
        return {} if motor.secret_lines(texto) else motor.parse_memory_md(texto)

    # -- indice -------------------------------------------------------------
    def _cambios_indice(self, rels: list[str]) -> list[tuple]:
        out = []
        for rel in rels:
            data = self._fuente(rel)
            if data is None:
                continue
            out.append((rel, tipo_de(rel), data, hashlib.sha256(data).hexdigest(), time.time_ns(), len(data)))
        return out

    def _indexar(self, rels: list[str], borradas: list[str], memory_cambio: bool) -> int:
        """Dentro de la transaccion abierta: reindexa `rels` (y todas las notas si cambio MEMORY.md)."""
        indexables = {r[0] for r in self.conn.execute("SELECT ruta FROM srv_fuentes")}
        rels = {r for r in rels if tipo_de(r) in INDEXABLES}
        if memory_cambio:
            rels |= {r for r in indexables if tipo_de(r) == "nota"}
        rels = sorted(rels, key=orden_local)
        borradas = [r for r in borradas if self.conn.execute("SELECT 1 FROM files WHERE path = ?", (r,)).fetchone()]
        return motor.index_verified(self.conn, self.dir, self._cambios_indice(rels), borradas, self._memory_desc())

    def sincronizar_indice(self) -> int:
        """Al abrir: indexa lo que falte (base importada, o motor nuevo que rehizo su esquema)."""
        indexadas = {r[0]: r[1] for r in self.conn.execute("SELECT path, sha256 FROM files")}
        fuentes = {r[0]: r[1] for r in self.conn.execute("SELECT ruta, sha256 FROM srv_fuentes")}
        cambiar = [r for r, sha in fuentes.items() if tipo_de(r) in INDEXABLES and indexadas.get(r) != sha]
        borrar = [r for r in indexadas if r not in fuentes or tipo_de(r) not in INDEXABLES]
        if not cambiar and not borrar:
            return 0
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            n = self._indexar(cambiar, borrar, memory_cambio=False)
            self.conn.execute("COMMIT")
        except BaseException:
            self.conn.execute("ROLLBACK")
            raise
        self.calcular_vectores()
        return n

    def calcular_vectores(self) -> int:
        """Paso de escritura: vectores pendientes fuera de cualquier consulta. Sin modelos no hace nada."""
        sem = motor.get_semantic_ctx(self._cfg())
        if sem is None:
            return 0
        try:
            return motor._ensure_vectors(self.conn, sem)
        except motor.SemanticUnavailable:
            return 0  # el servicio de modelos no responde: se reintenta en la siguiente escritura

    # -- consulta -------------------------------------------------------------
    def contexto(self):
        cfg = self._cfg()
        if self._ctx is None or self._ctx.cfg != cfg:
            self._ctx = motor.Ctx(self.dir, conn=self.conn, cfg=cfg, db_key=f"srv:{self.id}", indexar_vectores=False)
        return self._ctx

    def citas_vigentes(self, ids: list[str]) -> bool:
        """La base es la fuente de verdad: una cita vale si su documento sigue en el indice."""
        return all(self.conn.execute("SELECT 1 FROM docs WHERE id = ?", (i,)).fetchone() for i in ids)

    def refrescar(self) -> int:
        return 0

    # -- revisiones y lectura para la app ------------------------------------------
    def etag_archivo(self, rel: str) -> str | None:
        row = self.conn.execute("SELECT sha256 FROM srv_fuentes WHERE ruta = ?", (rel,)).fetchone()
        return etag_de(row[0]) if row else None

    def etag(self) -> str:
        """Revision del espacio: hash del manifiesto (ruta -> sha256), el mismo que usa el paquete de la nube."""
        return etag_de(paquete.manifest_hash({r[0]: r[1] for r in self.conn.execute(
            "SELECT ruta, sha256 FROM srv_fuentes")}))

    def leer(self, rel: str) -> tuple[bytes, str]:
        """Bytes y ETag de un archivo. Nada que parezca una clave sale (ultima barrera, como en el MCP)."""
        if not ruta_valida(rel):
            raise ErrorAlmacen("UNSAFE_PATH")
        row = self.conn.execute("SELECT datos, sha256 FROM srv_fuentes WHERE ruta = ?", (rel,)).fetchone()
        if row is None:
            raise ErrorAlmacen("NOT_FOUND")
        data = bytes(row[0])
        if motor.secret_lines(_texto(rel, data).replace("\x00", "")):
            raise ErrorAlmacen("SECRET_BLOCKED")
        return data, etag_de(row[1])

    def listar(self) -> list[dict]:
        """Archivos de memoria/ con metadatos (ruta relativa a memoria/, como en PUT /v1/notas/{ruta})."""
        out = []
        for rel, data, sha, ns in self.conn.execute(
                "SELECT ruta, datos, sha256, actualizado FROM srv_fuentes WHERE ruta LIKE 'memoria/%' ORDER BY ruta"):
            tipo = tipo_de(rel) or "dato"
            item = {"ruta": rel[len("memoria/"):], "tipo": tipo, "tamano": len(data), "etag": etag_de(sha),
                    "actualizado": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ns / 1e9))}
            if tipo == "nota":
                item["confianza"] = confianza_nota(motor.decode_text(bytes(data)))
            out.append(item)
        return out

    def decisiones(self) -> list[dict]:
        """Decisiones resueltas (la ultima aparicion gana) con estado `vigente`, `sustituida` o `cuarentena`."""
        raw, _ = _lineas_decisiones(self._fuente(DECISIONES) or b"")
        out = []
        for rec in motor.resolve_decisions(raw)[0]:
            confianza = motor.procedencia_confianza(rec.get("confianza"))
            if rec.get("status") == "overturned":
                estado = "sustituida"
            else:
                estado = "cuarentena" if confianza == "cuarentena" else "vigente"
            proc = rec.get("procedencia")
            out.append({"id": rec["id"], "fecha": str(rec.get("date") or ""), "titulo": str(rec.get("title") or ""),
                        "decision": str(rec.get("decision") or ""), "motivo": str(rec.get("why") or ""),
                        "descartado": str(rec.get("discarded") or ""), "estado": estado, "confianza": confianza,
                        "sustituye": str(rec.get("supersedes") or ""),
                        "sustituida_por": str(rec.get("superseded_by") or ""),
                        "procedencia": proc if isinstance(proc, dict) else None,
                        "confirmacion": rec.get("confirmacion") if isinstance(rec.get("confirmacion"), dict) else None})
        return out

    def cuarentena(self) -> dict:
        """Bandeja: decisiones vigentes en cuarentena y notas con `confianza: cuarentena`."""
        notas = [{"ruta": n["ruta"], "etag": n["etag"], "actualizado": n["actualizado"]}
                 for n in self.listar() if n.get("confianza") == "cuarentena"]
        return {"decisiones": [d for d in self.decisiones() if d["estado"] == "cuarentena"], "notas": notas}

    # -- escritura --------------------------------------------------------------
    def guardar(self, cambios: dict[str, bytes | None], condiciones: dict[str, list[str]] | None = None) -> dict:
        """Escribe (bytes) o borra (None) archivos en una transaccion junto con su indice. `condiciones` (ruta ->
        ETags admitidos, If-Match) se comprueban dentro de la transaccion: si el archivo cambio, REVISION_CONFLICT."""
        for rel, data in cambios.items():
            if data is not None:
                comprobar_archivo(rel, data)
            elif not ruta_valida(rel):
                raise ErrorAlmacen("UNSAFE_PATH")
        ahora = time.time_ns()
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            for rel, condicion in (condiciones or {}).items():
                exigir(condicion, self.etag_archivo(rel))
            escritas, borradas = [], []
            for rel, data in sorted(cambios.items()):
                if data is None:
                    if self.conn.execute("DELETE FROM srv_fuentes WHERE ruta = ?", (rel,)).rowcount:
                        borradas.append(rel)
                    continue
                self.conn.execute("INSERT OR REPLACE INTO srv_fuentes VALUES (?,?,?,?)",
                                  (rel, data, hashlib.sha256(data).hexdigest(), ahora))
                escritas.append(rel)
            self._comprobar_limites()
            n = self._indexar(escritas, borradas, "memoria/notas/MEMORY.md" in cambios)
            self.conn.execute("COMMIT")
        except BaseException:
            self.conn.execute("ROLLBACK")
            raise
        self.calcular_vectores()
        etags = {rel: etag_de(hashlib.sha256(data).hexdigest()) for rel, data in cambios.items() if data is not None}
        return {"escritos": len(escritas), "borrados": len(borradas), "indexados": n, "etags": etags}

    def en_cuarentena(self, cambios: dict[str, bytes | None]) -> dict[str, bytes | None]:
        """Para una clave de escritura: cada nota nueva o cambiada entra en cuarentena. Las que llegan igual que
        estan guardadas no se tocan (una sincronizacion no devuelve a la cuarentena lo ya confirmado)."""
        out = dict(cambios)
        for rel, data in cambios.items():
            if data is not None and tipo_de(rel) == "nota" and data != self._fuente(rel):
                out[rel] = nota_en_cuarentena(data)
        return out

    def _comprobar_limites(self) -> None:
        n, total = self.conn.execute("SELECT COUNT(*), COALESCE(SUM(LENGTH(datos)), 0) FROM srv_fuentes").fetchone()
        if n > MAX_ARCHIVOS or total > MAX_TOTAL:
            raise ErrorAlmacen("INDEX_LIMIT")

    def _decisiones_en_transaccion(self) -> tuple[bytes, list[dict], list[int]]:
        viejo = self._fuente(DECISIONES) or b""
        try:
            if viejo.startswith((b"\xff\xfe", b"\xfe\xff")) or b"\x00" in viejo:
                raise UnicodeDecodeError("utf-8", viejo, 0, 1, "parece UTF-16")
            viejo.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise ErrorAlmacen("DATA_INVALID") from None
        raw, malas = _lineas_decisiones(viejo)
        return viejo, raw, malas

    def _anadir_decision(self, viejo: bytes, rec: dict) -> None:
        if viejo and not viejo.endswith(b"\n"):
            viejo += b"\n"
        nuevo = viejo + (motor.jsonl_line(rec) + "\n").encode("utf-8")
        if len(nuevo) > MAX_TEXTO:
            raise ErrorAlmacen("INDEX_LIMIT")
        self.conn.execute("INSERT OR REPLACE INTO srv_fuentes VALUES (?,?,?,?)",
                          (DECISIONES, nuevo, hashlib.sha256(nuevo).hexdigest(), time.time_ns()))
        self._indexar([DECISIONES], [], False)

    def decidir(self, titulo: str, decision: str, motivo: str = "", clave: str = "", descartado: str = "",
                sustituye: str = "", responde_a: str = "", rutas: list[str] | None = None,
                procedencia: dict | None = None, confianza: str = "") -> dict:
        """Decision en la misma transaccion que su indice. Mismo registro que `mem.py decide` (construir_decision),
        con `procedencia` y `confianza` por nombre (lo que llega por HTTP entra en cuarentena)."""
        if motor.secret_lines("\n".join((titulo, decision, motivo, clave, descartado, responde_a))):
            raise ErrorAlmacen("SECRET_BLOCKED")
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            viejo, raw, malas = self._decisiones_en_transaccion()
            try:
                rec = motor.construir_decision(raw, malas, titulo, decision, descartado, motivo, rutas, sustituye,
                                               responde_a, clave, head="", procedencia=procedencia,
                                               confianza=confianza)
            except motor.ClaveEnConflicto:
                raise ErrorAlmacen("KEY_CONFLICT") from None
            except motor.DatosInvalidos:
                raise ErrorAlmacen("DATA_INVALID") from None
            except motor.DecisionError as exc:
                raise ErrorAlmacen("INVALID_ARGUMENT", str(exc)) from None
            if rec.get("reutilizada"):
                self.conn.execute("ROLLBACK")
                return rec
            self._anadir_decision(viejo, rec)
            self.conn.execute("COMMIT")
        except BaseException:
            if self.conn.in_transaction:
                self.conn.execute("ROLLBACK")
            raise
        self.calcular_vectores()
        return rec

    def confirmar_decision(self, rid: str, por: str, autor_prohibido: str = "") -> dict:
        """Saca una decision de la cuarentena con una linea nueva (`confianza: verificada` y `confirmacion: {por,
        fecha}`), como `mem.py confirm`: nunca se borra nada y manda la ultima aparicion. Con `autor_prohibido`,
        quien la escribio (`procedencia.autor`) no puede confirmarla."""
        hoy = time.strftime("%Y-%m-%d")
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            viejo, raw, _ = self._decisiones_en_transaccion()
            ultimo = next((r for r in reversed(raw) if r["id"] == rid), None)
            if ultimo is None:
                raise ErrorAlmacen("NOT_FOUND")
            if motor.procedencia_confianza(ultimo.get("confianza")) == "verificada":
                self.conn.execute("ROLLBACK")
                return {"id": rid, "confirmada": False}
            proc = ultimo.get("procedencia") if isinstance(ultimo.get("procedencia"), dict) else {}
            if autor_prohibido and str(proc.get("autor") or "") == autor_prohibido:
                raise ErrorAlmacen("FORBIDDEN", "quien escribio la decision no puede confirmarla")
            rec = {k: v for k, v in ultimo.items() if k not in ("superseded_by", "reutilizada", "indice_pendiente")}
            rec["confianza"] = "verificada"
            rec["confirmacion"] = {"por": por, "fecha": hoy}
            self._anadir_decision(viejo, rec)
            self.conn.execute("COMMIT")
        except BaseException:
            if self.conn.in_transaction:
                self.conn.execute("ROLLBACK")
            raise
        self.calcular_vectores()
        return {"id": rid, "confirmada": True}

    def confirmar_nota(self, rel: str, por: str) -> dict:
        """Confirma una nota de memoria/notas: sale de la cuarentena y anota `confirmada_por: <por>`."""
        if tipo_de(rel) != "nota":
            raise ErrorAlmacen("INVALID_ARGUMENT", "solo se confirman notas de memoria/notas")
        data = self._fuente(rel)
        if data is None:
            raise ErrorAlmacen("NOT_FOUND")
        bom = data.startswith(b"\xef\xbb\xbf")
        try:
            texto = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise ErrorAlmacen("DATA_INVALID") from None
        nuevo, estaba = confirmar_texto_nota(texto, por, time.strftime("%Y-%m-%d"))
        datos = (b"\xef\xbb\xbf" if bom else b"") + nuevo.encode("utf-8")
        res = self.guardar({rel: datos}, {rel: [etag_de(hashlib.sha256(data).hexdigest())]})
        return {"ruta": rel[len("memoria/"):], "confirmada": estaba, "etag": res["etags"][rel]}

    # -- exportar e importar ---------------------------------------------------------
    def exportar(self) -> bytes:
        """Paquete con el formato de la nube (tar.gz determinista con manifiesto)."""
        return paquete.pack(self.fuentes())

    def _copiar_a(self, destino: Path) -> None:
        """Copia consistente de la base entera (API de copia de SQLite) en un archivo nuevo, y luego se renombra."""
        tmp = destino.with_name(destino.name + ".tmp")
        tmp.unlink(missing_ok=True)
        dst = sqlite3.connect(tmp)
        try:
            self.conn.backup(dst)
            dst.execute("PRAGMA journal_mode=DELETE")  # un solo archivo: se reabre sin -wal ni -shm
        finally:
            dst.close()
        os.replace(tmp, destino)

    def _restaurar_de(self, origen: Path) -> None:
        src = sqlite3.connect(origen)
        try:
            src.backup(self.conn)
        finally:
            src.close()
        self.conn.execute("PRAGMA journal_mode=WAL")
        self._ctx = None

    def _verificar_importacion(self, archivos: dict[str, bytes]) -> None:
        """Tras el COMMIT: las fuentes son exactamente las del paquete y la base esta sana."""
        actual = {r[0]: r[1] for r in self.conn.execute("SELECT ruta, sha256 FROM srv_fuentes")}
        if actual != paquete.manifest_of(archivos) or self.conn.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise ErrorAlmacen("INTERNAL", "la importacion no quedo integra; se restauro la version anterior")

    def importar(self, blob: bytes, condicion: list[str] | None = None, admin: bool = True,
                 cuarentena: bool = False) -> dict:
        """Sustituye todo el espacio por el contenido de un paquete verificado (manifiesto y hashes).

        `condicion` (If-Match) se comprueba antes y dentro de la transaccion. Antes de tocar nada se copia la base a
        `anterior-importacion.bak`: si la importacion falla a mitad o no queda integra, el espacio vuelve a esa copia
        (la ROLLBACK cubre los fallos dentro de la transaccion; la copia, los de despues del COMMIT).
        Sin `admin`, el paquete no puede cambiar, anadir ni quitar archivos de control (403). Con `cuarentena`, las
        notas nuevas o cambiadas entran en cuarentena."""
        archivos = desempaquetar(blob)
        if not admin:
            antes_control = {r.casefold(): d for r, d in self.fuentes().items() if es_control(r)}
            if {r.casefold(): d for r, d in archivos.items() if es_control(r)} != antes_control:
                raise ErrorAlmacen("FORBIDDEN", "solo una clave admin importa cambios en decisiones.jsonl, "
                                                "firmas.jsonl o .mem-config.json; las decisiones van por decide")
        if cuarentena:
            archivos = self.en_cuarentena(archivos)
        for rel, data in archivos.items():
            comprobar_archivo(rel, data)
        if len(archivos) > MAX_ARCHIVOS or sum(len(d) for d in archivos.values()) > MAX_TOTAL:
            raise ErrorAlmacen("INDEX_LIMIT")
        antes = self.etag()
        exigir(condicion, antes)
        anterior = self.dir / ANTERIOR
        self._copiar_a(anterior)
        ahora = time.time_ns()
        confirmado = False
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            exigir(condicion, self.etag())
            previas = [r[0] for r in self.conn.execute("SELECT ruta FROM srv_fuentes")]
            self.conn.execute("DELETE FROM srv_fuentes")
            for rel, data in sorted(archivos.items()):
                self.conn.execute("INSERT INTO srv_fuentes VALUES (?,?,?,?)",
                                  (rel, data, hashlib.sha256(data).hexdigest(), ahora))
            self._indexar(sorted(archivos), [r for r in previas if r not in archivos], True)
            self.conn.execute("COMMIT")
            confirmado = True
            self._verificar_importacion(archivos)
        except BaseException:
            if self.conn.in_transaction:
                self.conn.execute("ROLLBACK")
            if confirmado or self.etag() != antes:
                self._restaurar_de(anterior)
            raise
        self._ctx = None
        self.calcular_vectores()
        return {"archivos": len(archivos), "etag": self.etag()}

    def cerrar(self) -> None:
        self.conn.close()


def _descomprimir(blob: bytes, tope: int) -> bytes:
    """gzip -> tar con tope de bytes: una cabecera que declara un tamano enorme nunca reserva mas que `tope`."""
    d = zlib.decompressobj(16 + zlib.MAX_WBITS)
    try:
        raw = d.decompress(blob, tope + 1)
    except zlib.error:
        raise ErrorAlmacen("DATA_INVALID", "paquete ilegible") from None
    if len(raw) > tope or d.unconsumed_tail:
        raise ErrorAlmacen("INDEX_LIMIT")
    if not d.eof:
        raise ErrorAlmacen("DATA_INVALID", "paquete incompleto")
    return raw


def _miembros(blob: bytes):
    """Como `paquete._iter_members`, sobre el tar ya descomprimido con tope (cabeceras incluidas).

    Solo archivos normales (`REGTYPE`): un miembro disperso declara un tamano real que no esta en los datos y
    `extractfile` rellena los huecos con ceros en memoria (101 bytes de paquete -> 200 MiB). El tamano declarado
    se suma al total ANTES de leer nada."""
    raw = _descomprimir(blob, MAX_TOTAL + MAX_ARCHIVOS * 2048 + 65536)
    total = 0
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:") as tf:
        for miembro in tf:
            if (miembro.type != tarfile.REGTYPE or miembro.issparse() or getattr(miembro, "sparse", None)
                    or not paquete._safe_name(miembro.name)):
                raise ErrorAlmacen("UNSAFE_PATH", "miembro no permitido en el paquete")
            total += miembro.size
            if miembro.size > max(MAX_BINARIO, MAX_TEXTO, 1024 * 1024) or total > MAX_TOTAL + 1024 * 1024:
                raise ErrorAlmacen("INDEX_LIMIT")
            src = tf.extractfile(miembro)
            data = src.read(miembro.size + 1) if src else b""
            if len(data) != miembro.size:
                raise ErrorAlmacen("DATA_INVALID", "tamano incoherente")
            yield miembro.name, data


def desempaquetar(blob: bytes) -> dict[str, bytes]:
    """Como `paquete.unpack_verified`, con la politica del servidor (datos de memoria/ mas AGENTS.md)."""
    manifiesto, archivos, plegados, total = None, {}, set(), 0
    try:
        for nombre, data in _miembros(blob):
            if nombre == paquete.MANIFEST_NAME:
                if manifiesto is not None:
                    raise ErrorAlmacen("DATA_INVALID", "manifiesto duplicado")
                manifiesto = json.loads(data.decode("utf-8"))
                continue
            if nombre.casefold() in plegados:
                raise ErrorAlmacen("DATA_INVALID", "miembro duplicado")
            total += len(data)
            if len(archivos) >= MAX_ARCHIVOS or total > MAX_TOTAL:
                raise ErrorAlmacen("INDEX_LIMIT")  # se corta en cuanto se pasa: no se descomprime el resto
            plegados.add(nombre.casefold())
            archivos[nombre] = data
    except (paquete.PaqueteError, tarfile.TarError, OSError, EOFError, gzip.BadGzipFile, ValueError) as exc:
        if isinstance(exc, ErrorAlmacen):
            raise
        raise ErrorAlmacen("DATA_INVALID", "paquete ilegible") from None
    if not isinstance(manifiesto, dict) or set(manifiesto) != set(archivos):
        raise ErrorAlmacen("DATA_INVALID", "el contenido no coincide con su manifiesto")
    for nombre, data in archivos.items():
        info = manifiesto[nombre] if isinstance(manifiesto[nombre], dict) else {}
        if hashlib.sha256(data).hexdigest() != info.get("sha256") or len(data) != info.get("size"):
            raise ErrorAlmacen("DATA_INVALID", "hash incorrecto")
        if not ruta_valida(nombre):
            raise ErrorAlmacen("UNSAFE_PATH", f"ruta no admitida: {nombre[:200]}")
    return archivos


def crear_espacio(raiz_datos: Path, espacio_id: str) -> None:
    Espacio(raiz_datos, espacio_id, crear=True).cerrar()
