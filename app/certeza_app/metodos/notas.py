"""Metodos `notas.*`: arbol de memoria/, lectura exacta y escritura atomica condicionada a la huella base.

- Toda ruta pasa por rutas.resolver (relativa a memoria/, sin enlaces) y se abre comprobando que lo abierto es el
  mismo archivo regular que se comprobo (fstat == lstat): un enlace puesto entre medias no se sigue.
- Escribir nunca reformatea: los bytes son `contenido` en UTF-8 tal cual (BOM, CRLF y LF incluidos). Si no cambia
  nada no se toca el archivo; si cambia, temporal en la misma carpeta + fsync + os.replace, con la huella
  comprobada otra vez justo antes de sustituir.
- Barrera de secretos antes de escribir y candado `datos` del motor (el mismo de decide y confirm).
"""
from __future__ import annotations

import datetime
import hashlib
import os
import re
import stat
import tempfile
import time
from pathlib import Path

from certeza_app import motor_ref
from certeza_app.metodos import (
    Contexto,
    ErrorMetodo,
    ErrorParametros,
    etag,
    permitir,
    sin_parametros,
    texto,
)
from certeza_app.rutas import RutaInvalida, _es_enlace, nombre_valido, resolver

MAX_CONTENIDO = 5 * 1024 * 1024  # caracteres, como maxLength del contrato
MAX_LECTURA = 5 * 1024 * 1024  # bytes: una nota mas grande no se abre en el editor
ESPERA_DATOS_S = 10.0
_WIKILINK = re.compile(r"\[\[([^\]\|#\r\n]+)(?:[#|][^\]\r\n]*)?\]\]")
_RAIZ_TIPOS = {"decisiones.jsonl": "decision", "lecciones.md": "leccion", "pendientes.md": "pendiente"}


def etag_de(datos: bytes) -> str:
    return "sha256:" + hashlib.sha256(datos).hexdigest()


def iso(ts: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts))


def tipo_de(rel: str) -> str:
    """Tipo de un archivo de memoria/ (mismas reglas que el MCP y certeza-server)."""
    partes = rel.split("/")
    nombre = partes[-1]
    if len(partes) == 1:
        if nombre in _RAIZ_TIPOS:
            return _RAIZ_TIPOS[nombre]
        return "estado" if nombre.startswith("estado") and nombre.endswith(".md") else "dato"
    if partes[0] == "notas" and nombre.lower().endswith(".md"):
        return "memory" if rel == "notas/MEMORY.md" else "nota"
    return "doc" if partes[0] == "documentos" else "dato"


# ---------------------------------------------------------------------
# Lectura segura
# ---------------------------------------------------------------------
def leer_bytes(destino: Path, maximo: int | None = MAX_LECTURA) -> bytes:
    """Bytes de un archivo regular ya validado, sin seguir enlaces. NO_EXISTE si falta."""
    try:
        st = os.lstat(destino)
    except (FileNotFoundError, NotADirectoryError):
        raise ErrorMetodo("NO_EXISTE") from None
    if _es_enlace(st):
        raise RutaInvalida("RUTA_ENLACE")
    if not stat.S_ISREG(st.st_mode):
        raise RutaInvalida("RUTA_ESPECIAL")
    if maximo is not None and st.st_size > maximo:
        raise ErrorMetodo("NO_ES_TEXTO")
    fd = os.open(destino, os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0))
    try:
        fst = os.fstat(fd)
        if not stat.S_ISREG(fst.st_mode) or (fst.st_dev, fst.st_ino) != (st.st_dev, st.st_ino):
            raise RutaInvalida("RUTA_ENLACE")
        trozos = []
        while True:
            trozo = os.read(fd, 1 << 20)
            if not trozo:
                break
            trozos.append(trozo)
    finally:
        os.close(fd)
    return b"".join(trozos)


def a_texto(datos: bytes) -> str:
    try:
        return datos.decode("utf-8")  # el BOM queda como U+FEFF: se devuelve y se vuelve a escribir igual
    except UnicodeDecodeError:
        raise ErrorMetodo("NO_ES_TEXTO") from None


# ---------------------------------------------------------------------
# Escritura atomica
# ---------------------------------------------------------------------
def _sha_actual(destino: Path) -> str | None:
    try:
        return etag_de(leer_bytes(destino, None))
    except ErrorMetodo:
        return None


def _reemplazar(tmp: str, destino: Path) -> None:
    for intento in range(40):  # Windows: un lector con el archivo abierto bloquea os.replace un momento
        try:
            os.replace(tmp, destino)
            return
        except PermissionError:
            if intento == 39:
                raise ErrorMetodo("OCUPADO") from None
            time.sleep(0.05)


def sustituir(destino: Path, datos: bytes, esperado: str) -> None:
    """Escribe `datos` en `destino` solo si su huella sigue siendo `esperado`."""
    fd, tmp = tempfile.mkstemp(prefix=f".{destino.name}.", suffix=".certeza-tmp", dir=str(destino.parent))
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(datos)
            f.flush()
            os.fsync(f.fileno())
        try:
            os.chmod(tmp, os.lstat(destino).st_mode & 0o7777)
        except OSError:
            pass
        actual = _sha_actual(destino)
        if actual != esperado:
            raise ErrorMetodo("CONFLICTO", etag_actual=actual or "", sha_actual=(actual or "")[7:])
        _reemplazar(tmp, destino)
    except BaseException:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass
        raise


def crear_exclusivo(destino: Path, datos: bytes) -> None:
    """Crea `destino` con `datos` sin pisar nunca un archivo que ya exista (enlace duro del temporal: atomico)."""
    fd, tmp = tempfile.mkstemp(prefix=f".{destino.name}.", suffix=".certeza-tmp", dir=str(destino.parent))
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(datos)
            f.flush()
            os.fsync(f.fileno())
        try:
            os.link(tmp, destino)
        except FileExistsError:
            raise ErrorMetodo("YA_EXISTE") from None
        except OSError:  # sistema de archivos sin enlaces duros: creacion exclusiva
            try:
                fd2 = os.open(destino, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o666)
            except FileExistsError:
                raise ErrorMetodo("YA_EXISTE") from None
            with os.fdopen(fd2, "wb") as f:
                f.write(datos)
                f.flush()
                os.fsync(f.fileno())
    finally:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass


def _editable(ruta) -> None:
    """Solo se escriben notas `.md`. Nunca el motor (mem.py, _mem_motor.py), la configuracion (.mem-config.json),
    los registros de solo anadir (decisiones.jsonl, firmas.jsonl...) ni el indice que se deriva de las decisiones:
    las decisiones solo cambian por el motor (decide, supersede, confirm)."""
    if not isinstance(ruta, str) or not ruta.lower().endswith(".md") or ruta.lower() == "decisiones-indice.md":
        raise ErrorParametros("PARAMETRO_INVALIDO")


def _mismo_archivo(memoria: Path, ruta: str, destino: Path) -> None:
    """El archivo que ya existe tiene que ser exactamente el pedido: un alias corto de Windows (DECISI~1.JSO) o
    cualquier otro nombre que lleve a otro archivo se rechaza comparando las rutas canonicas (en minusculas en
    Windows, donde no importan las mayusculas)."""
    if not os.path.lexists(destino):
        return
    real = os.path.relpath(os.path.realpath(destino), os.path.realpath(memoria))
    if os.path.normcase(real) != os.path.normcase(os.path.join(*ruta.split("/"))):
        raise ErrorParametros("PARAMETRO_INVALIDO")
    _editable(real.replace(os.sep, "/"))


def _contenido(params: dict) -> bytes:
    contenido = texto(params, "contenido", MAX_CONTENIDO, minimo=0)
    return contenido.encode("utf-8")


def _sin_secretos(m, datos: bytes) -> None:
    if m.secret_lines(datos.decode("utf-8").replace("\x00", "")):
        raise ErrorMetodo("SECRETO_BLOQUEADO")


# ---------------------------------------------------------------------
# Metodos
# ---------------------------------------------------------------------
def leer(ctx: Contexto, params: dict) -> dict:
    permitir(params, ("ruta",))
    ruta = params["ruta"]
    datos = leer_bytes(resolver(ctx.memoria, ruta))
    return {"ruta": ruta, "contenido": a_texto(datos), "etag": etag_de(datos)}


def escribir(ctx: Contexto, params: dict) -> dict:
    permitir(params, ("ruta", "contenido", "etag_base"))
    ruta = params["ruta"]
    _editable(ruta)
    datos = _contenido(params)
    base = etag(params, "etag_base")
    destino = resolver(ctx.memoria, ruta)
    _mismo_archivo(ctx.memoria, ruta, destino)
    m = motor_ref.para(ctx)
    _sin_secretos(m, datos)
    with motor_ref.traducir(m), m.lock_for(ctx.raiz, "datos", timeout=ESPERA_DATOS_S):
        actual = etag_de(leer_bytes(destino, None))
        if actual != base:
            raise ErrorMetodo("CONFLICTO", etag_actual=actual, sha_actual=actual[7:])
        if etag_de(datos) != actual:
            sustituir(destino, datos, actual)
    return {"ruta": ruta, "etag": etag_de(datos)}


def crear(ctx: Contexto, params: dict) -> dict:
    permitir(params, ("ruta", "contenido"))
    ruta = params["ruta"]
    _editable(ruta)
    datos = _contenido(params)
    destino = resolver(ctx.memoria, ruta)
    m = motor_ref.para(ctx)
    _sin_secretos(m, datos)
    with motor_ref.traducir(m), m.lock_for(ctx.raiz, "datos", timeout=ESPERA_DATOS_S):
        if os.path.lexists(destino):
            raise ErrorMetodo("YA_EXISTE")
        actual = ctx.memoria
        for parte in ruta.split("/")[:-1]:
            actual = actual / parte
            if not os.path.lexists(actual):
                os.mkdir(actual)
        resolver(ctx.memoria, ruta)  # otra vez, ya con las carpetas creadas: ningun enlace entre medias
        crear_exclusivo(destino, datos)
    return {"ruta": ruta, "etag": etag_de(datos)}


# ---------------------------------------------------------------------
# Arbol con propiedades, enlaces entrantes y decisiones que citan cada nota
# ---------------------------------------------------------------------
def recorrer(memoria: Path):
    """(ruta relativa, Path, lstat) de cada archivo regular de memoria/. No entra en ocultas (.mem, .obsidian,
    .git), no sigue enlaces y salta nombres que el validador de rutas no admitiria."""
    pila = [(memoria, "")]
    while pila:
        carpeta, prefijo = pila.pop()
        try:
            entradas = sorted(os.scandir(carpeta), key=lambda e: e.name)
        except OSError:
            continue
        for e in entradas:
            if not nombre_valido(e.name):
                continue
            try:
                st = e.stat(follow_symlinks=False)
            except OSError:
                continue
            if _es_enlace(st):
                continue
            rel = prefijo + e.name
            if stat.S_ISDIR(st.st_mode):
                pila.append((Path(e.path), rel + "/"))
            elif stat.S_ISREG(st.st_mode) and st.st_nlink <= 1:
                yield rel, Path(e.path), st


def propiedades(m, texto_nota: str, mtime: float, hoy: datetime.date) -> dict:
    """confirmada, fuente, confianza, revisar y procedencia de una nota (mismas reglas que `certeza salud`)."""
    meta, _ = m.parse_frontmatter(texto_nota)
    confirmada = str(meta.get("confirmada") or "").strip()
    try:
        fecha = datetime.date.fromisoformat(confirmada)
    except ValueError:
        fecha = None
    base = fecha or datetime.date.fromtimestamp(mtime)
    return {
        "confirmada": confirmada if fecha else "",
        "fuente": str(meta.get("fuente") or "").strip(),
        "confianza": m.procedencia_confianza(meta.get("confianza")),
        "revisar": (hoy - base).days > m.DIAS_CADUCA,
        "autor": str(meta.get("autor") or "").strip(),
        "agente": str(meta.get("agente") or "").strip(),
        "modelo": str(meta.get("modelo") or "").strip(),
        "confirmada_por": str(meta.get("confirmada_por") or "").strip(),
    }


def _citas_decisiones(m, root: Path) -> list[tuple[str, set[str], set[str]]]:
    """(id, nombres citados con [[...]] o por nombre de archivo, rutas referenciadas) de cada decision."""
    try:
        registros = m.load_decisions(root)
    except Exception:  # decisiones.jsonl roto: el arbol sale igual, sin citas
        return []
    out = []
    for r in registros:
        cuerpo = "\n".join(str(r.get(k) or "") for k in ("title", "decision", "why", "discarded", "responde_a"))
        nombres = {x.strip().lower() for x in _WIKILINK.findall(cuerpo)}
        nombres |= {x.lower()[:-3] for x in re.findall(r"[\w.-]+\.md", cuerpo)}
        rutas = {str(p).replace("\\", "/").lower() for p in r.get("referenced_paths") or []}
        out.append((r["id"], nombres, rutas))
    return out


def arbol(ctx: Contexto, m) -> list[dict]:
    hoy = datetime.date.today()
    cambiadas = {r["nota"] for r in m.notas_fuente_cambiada(ctx.raiz)}
    notas, textos = [], {}
    for rel, p, st in recorrer(ctx.memoria):
        try:
            datos = leer_bytes(p, None)
        except (ErrorMetodo, RutaInvalida, OSError):
            continue
        item = {"ruta": rel, "tipo": tipo_de(rel), "tamano": len(datos), "etag": etag_de(datos),
                "sha256": hashlib.sha256(datos).hexdigest(), "actualizado": iso(st.st_mtime)}
        if rel.lower().endswith(".md"):
            try:
                t = datos.decode("utf-8")
            except UnicodeDecodeError:
                t = None
            if t is not None:
                textos[rel] = t
                if item["tipo"] == "nota":
                    item.update(propiedades(m, t, st.st_mtime, hoy))
                    if rel.count("/") == 1 and p.name in cambiadas:
                        item["revisar"] = True
        notas.append(item)
    # Enlaces [[...]] (estilo Obsidian: por nombre sin .md o por ruta) y decisiones que citan cada nota.
    por_nombre: dict[str, list[str]] = {}
    for rel in textos:
        por_nombre.setdefault(rel.rsplit("/", 1)[-1][:-3].lower(), []).append(rel)
        por_nombre.setdefault(rel[:-3].lower(), []).append(rel)
    entrantes: dict[str, set[str]] = {}
    for origen, t in textos.items():
        if origen == "decisiones-indice.md":  # derivado de decisiones.jsonl: ya cuenta en `decisiones`
            continue
        for destino in {x.strip().lower().removesuffix(".md") for x in _WIKILINK.findall(t)}:
            for rel in por_nombre.get(destino, []):
                if rel != origen:
                    entrantes.setdefault(rel, set()).add(origen)
    citas = _citas_decisiones(m, ctx.raiz)
    for item in notas:
        rel = item["ruta"]
        if rel not in textos:
            continue
        item["enlaces_entrantes"] = sorted(entrantes.get(rel, ()))
        nombre = rel.rsplit("/", 1)[-1][:-3].lower()
        ruta_completa = f"memoria/{rel}".lower()
        item["decisiones"] = [did for did, nombres, rutas in citas
                              if nombre in nombres or rel[:-3].lower() in nombres or ruta_completa in rutas]
    return notas


def listar(ctx: Contexto, params: dict) -> dict:
    sin_parametros(params)
    m = motor_ref.para(ctx)
    with motor_ref.traducir(m):
        notas = arbol(ctx, m)
    return {"notas": notas}
