"""`certeza exportar`: exporta la memoria a OAMF v0 (formato abierto), la valida y la importa sin perdida.

    certeza exportar [--carpeta P] [--salida F] [--incluir-cuarentena] [--sin-secretos] [--json]
    certeza exportar validar <paquete.oamf.json> [--json]
    certeza exportar importar <paquete.oamf.json> --destino <carpeta> [--json]

Por defecto deja fuera lo que esta en cuarentena y se niega a exportar si ve una clave o contrasena (dice donde,
nunca el valor). Con --sin-secretos las tapa con [SECRETO-REDACTADO]. Rechaza enlaces simbolicos y rutas que
salgan de memoria/. El esquema esta en formato/esquema-v0.json y la suite de conformidad en formato/conformidad/.
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
from pathlib import Path

from comandos import i18n, raiz
from comandos.i18n import t
from formato.importar import importar_paquete
from formato.validar import (
    CLAVES_CONFIGURACION, MAX_ARTEFACTO_BYTES, MAX_NOTAS, OAMF_VERSION, OamfError, confianza_de, leer_jsonl,
    leer_propiedades, problema_ruta, serializar_decisiones, sha256_texto, validar, validar_archivo,
)

MARCA_SECRETO = "[SECRETO-REDACTADO]"
_PEM = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)", re.S)

MENSAJES_EXPORTAR = {
    "es": {
        "exportar.ayuda": "Exporta la memoria a OAMF (formato abierto), o valida o importa un paquete",
        "exportar.ayuda.accion": "validar o importar un paquete (sin accion: exportar)",
        "exportar.ayuda.archivo": "Paquete .oamf.json para validar o importar",
        "exportar.ayuda.formato": "Formato de salida (hoy solo oamf)",
        "exportar.ayuda.carpeta": "Proyecto con memoria/ (por defecto, la carpeta actual)",
        "exportar.ayuda.salida": "Archivo de salida (por defecto <proyecto>.oamf.json en la carpeta actual)",
        "exportar.ayuda.cuarentena": "Incluye tambien lo que esta en cuarentena",
        "exportar.ayuda.sin_secretos": "Tapa las claves y contrasenas en vez de negarse a exportar",
        "exportar.ayuda.destino": "Carpeta vacia donde se importa el paquete",
        "exportar.ayuda.json": "Salida en JSON",
        "exportar.sin_memoria": "[ERROR] {carpeta} no tiene memoria/.",
        "exportar.secretos": "[BLOQUEADO] Hay {n} linea(s) que parecen una clave o contrasena; no se ha exportado "
                             "nada. Quitalas o repite con --sin-secretos para taparlas:",
        "exportar.hecho": "Exportado a {salida}: {decisiones} registros de decisiones y {notas} notas (OAMF {version}).",
        "exportar.cuarentena": "Fuera por estar en cuarentena: {dec} decisiones y {notas} notas "
                               "(--incluir-cuarentena para llevarlas).",
        "exportar.redactados": "Se han tapado {n} secreto(s) con " + MARCA_SECRETO + ".",
        "exportar.omitidos": "Se omiten {n} archivo(s) de notas/ que no son .md.",
        "exportar.valido": "Paquete OAMF valido.",
        "exportar.no_valido": "Paquete no valido: {n} error(es).",
        "exportar.importado": "Importado en {destino}: {n} archivos ({notas} notas). Para usarla: certeza montar "
                              "\"{destino}\"",
        "exportar.falta_archivo": "[ERROR] Indica el paquete: certeza exportar {accion} <paquete.oamf.json>",
        "exportar.falta_destino": "[ERROR] Indica la carpeta: certeza exportar importar <paquete> --destino <carpeta>",
        "exportar.error": "[ERROR] {mensaje}",
    },
    "en": {
        "exportar.ayuda": "Export memory to OAMF (open format), or validate or import a package",
        "exportar.ayuda.accion": "validar or importar a package (no action: export)",
        "exportar.ayuda.archivo": ".oamf.json package to validate or import",
        "exportar.ayuda.formato": "Output format (only oamf today)",
        "exportar.ayuda.carpeta": "Project with memoria/ (default: the current folder)",
        "exportar.ayuda.salida": "Output file (default <project>.oamf.json in the current folder)",
        "exportar.ayuda.cuarentena": "Also include what is in quarantine",
        "exportar.ayuda.sin_secretos": "Mask keys and passwords instead of refusing to export",
        "exportar.ayuda.destino": "Empty folder to import the package into",
        "exportar.ayuda.json": "Output as JSON",
        "exportar.sin_memoria": "[ERROR] {carpeta} has no memoria/.",
        "exportar.secretos": "[BLOCKED] {n} line(s) look like a key or password; nothing was exported. Remove them "
                             "or repeat with --sin-secretos to mask them:",
        "exportar.hecho": "Exported to {salida}: {decisiones} decision records and {notas} notes (OAMF {version}).",
        "exportar.cuarentena": "Left out for being in quarantine: {dec} decisions and {notas} notes "
                               "(--incluir-cuarentena to include them).",
        "exportar.redactados": "{n} secret(s) masked with " + MARCA_SECRETO + ".",
        "exportar.omitidos": "{n} file(s) in notas/ are skipped (not .md).",
        "exportar.valido": "Valid OAMF package.",
        "exportar.no_valido": "Invalid package: {n} error(s).",
        "exportar.importado": "Imported into {destino}: {n} files ({notas} notes). To use it: certeza init "
                              "\"{destino}\"",
        "exportar.falta_archivo": "[ERROR] Give the package: certeza exportar {accion} <package.oamf.json>",
        "exportar.falta_destino": "[ERROR] Give the folder: certeza exportar importar <package> --destino <folder>",
        "exportar.error": "[ERROR] {mensaje}",
    },
}

for _lang, _msgs in MENSAJES_EXPORTAR.items():
    i18n.MENSAJES.setdefault(_lang, {}).update(_msgs)


class SecretosEncontrados(OamfError):
    def __init__(self, lugares: list[str]):
        super().__init__(f"{len(lugares)} linea(s) parecen una clave o contrasena")
        self.lugares = lugares


# ---------------------------------------------------------------------------------------------------------------
# Lectura segura
# ---------------------------------------------------------------------------------------------------------------

def _leer(ruta: Path, rel: str) -> str:
    if ruta.is_symlink():
        raise OamfError(f"Enlace simbolico en la memoria: {rel}; no se exporta")
    if ruta.stat().st_size > MAX_ARTEFACTO_BYTES:
        raise OamfError(f"{rel} supera {MAX_ARTEFACTO_BYTES // (1024 * 1024)} MB")
    try:
        return ruta.read_bytes().decode("utf-8")  # estricto: el BOM y los \r\n se conservan tal cual
    except UnicodeDecodeError:
        raise OamfError(f"{rel} no esta en UTF-8; guardalo como UTF-8 y repite") from None


def _notas(memoria: Path) -> tuple[list[tuple[str, str]], list[str]]:
    base = memoria / "notas"
    if base.is_symlink():
        raise OamfError("memoria/notas es un enlace simbolico; no se exporta")
    if not base.is_dir():
        return [], []
    real_base = Path(os.path.realpath(base))
    notas, omitidos = [], []
    for dirpath, dirnames, filenames in os.walk(base, followlinks=False):
        for d in dirnames:
            p = Path(dirpath) / d
            real = Path(os.path.realpath(p))
            if p.is_symlink() or (real != real_base and real_base not in real.parents):
                raise OamfError(f"Enlace o union en notas/: {p.relative_to(memoria).as_posix()}; no se exporta")
        dirnames.sort()
        for nombre in sorted(filenames):
            p = Path(dirpath) / nombre
            rel = p.relative_to(base).as_posix()
            if p.is_symlink():
                raise OamfError(f"Enlace simbolico en notas/: {rel}; no se exporta")
            if not nombre.lower().endswith(".md"):
                omitidos.append("notas/" + rel)
                continue
            motivo = problema_ruta(rel)
            if motivo:
                raise OamfError(f"Ruta de nota no exportable ({motivo}): notas/{rel}")
            notas.append((rel, _leer(p, "notas/" + rel)))
            if len(notas) > MAX_NOTAS:
                raise OamfError(f"Mas de {MAX_NOTAS} notas")
    return notas, omitidos


# ---------------------------------------------------------------------------------------------------------------
# Secretos (mismas reglas que la barrera de la nube del motor)
# ---------------------------------------------------------------------------------------------------------------

def _redactar(m, texto: str) -> tuple[str, int]:
    n = 0

    def tapa(_):
        nonlocal n
        n += 1
        return MARCA_SECRETO

    texto = _PEM.sub(tapa, texto)
    texto = m.SECRETOS.sub(tapa, texto)
    salida = []
    for linea in texto.split("\n"):
        trozos, fin = [], 0
        for a in m.ASIGNACION.finditer(linea):
            if m.parece_clave(a.group(2)):
                trozos += [linea[fin:a.start(2)], MARCA_SECRETO]
                fin = a.end(2)
                n += 1
        salida.append("".join(trozos) + linea[fin:])
    return "\n".join(salida), n


def _redactar_valor(m, valor):
    if isinstance(valor, str):
        return _redactar(m, valor)
    if isinstance(valor, list):
        pares = [_redactar_valor(m, v) for v in valor]
        return [p[0] for p in pares], sum(p[1] for p in pares)
    if isinstance(valor, dict):
        out, n = {}, 0
        for k, v in valor.items():
            out[k], c = _redactar_valor(m, v)
            n += c
        return out, n
    return valor, 0


# ---------------------------------------------------------------------------------------------------------------
# Exportacion
# ---------------------------------------------------------------------------------------------------------------

def _filtrar_decisiones(registros: list[dict]) -> tuple[list[dict], int, list[str]]:
    """Quita las ids cuya ultima linea esta en cuarentena. Conserva las que una decision exportada sustituye (ya no
    mandan y sin ellas `supersedes` quedaria colgando). Devuelve (registros, ids quitadas, ids retenidas)."""
    ultimo = {r["id"]: r for r in registros}
    fuera = {rid for rid, r in ultimo.items() if confianza_de(r.get("confianza")) == "cuarentena"}
    retenidas: list[str] = []
    cambio = True
    while cambio:
        cambio = False
        for rid, r in ultimo.items():
            old = r.get("supersedes")
            if rid not in fuera and isinstance(old, str) and old in fuera:
                fuera.discard(old)
                retenidas.append(old)
                cambio = True
    return [r for r in registros if r["id"] not in fuera], len(fuera), retenidas


def construir_paquete(root: Path, incluir_cuarentena: bool = False, sin_secretos: bool = False) -> tuple[dict, dict]:
    """Paquete OAMF de la memoria de `root` y un informe. Lanza SecretosEncontrados si hay claves y no se piden
    tapar, y OamfError ante enlaces, rutas peligrosas, archivos no UTF-8 o demasiado grandes."""
    root = Path(root).expanduser().resolve()
    memoria = root / "memoria"
    if memoria.is_symlink() or not memoria.is_dir():
        raise OamfError(f"{root.name} no tiene memoria/")
    m = raiz().motor()
    textos = {}
    for clave in ("estado", "lecciones", "pendientes"):
        p = memoria / f"{clave}.md"
        textos[clave] = _leer(p, f"{clave}.md") if (p.exists() or p.is_symlink()) else None
    p_dec = memoria / "decisiones.jsonl"
    texto_dec = _leer(p_dec, "decisiones.jsonl") if (p_dec.exists() or p_dec.is_symlink()) else None
    notas, omitidos = _notas(memoria)

    lugares = []
    for nombre, texto in [(f"{k}.md", v) for k, v in textos.items()] + [("decisiones.jsonl", texto_dec)] + \
            [("notas/" + r, c) for r, c in notas]:
        if texto is not None:
            lugares += [f"{nombre}:{n}" for n in m.secret_lines(texto)]
    if lugares and not sin_secretos:
        raise SecretosEncontrados(lugares)

    redactados = 0
    informe = {"decisiones_fuera": 0, "notas_fuera": 0, "retenidas": [], "omitidos": omitidos}
    arts: dict = {}
    for clave, texto in textos.items():
        if texto is not None and lugares:
            texto, n = _redactar(m, texto)
            redactados += n
        arts[clave] = None if texto is None else {"contenido": texto, "sha256": sha256_texto(texto)}

    if texto_dec is None:
        arts["decisiones"] = None
    else:
        registros, malas = leer_jsonl(texto_dec)
        original = texto_dec
        if not incluir_cuarentena:
            registros, informe["decisiones_fuera"], informe["retenidas"] = _filtrar_decisiones(registros)
            if informe["decisiones_fuera"]:
                original = None
        if lugares:
            registros, n = _redactar_valor(m, registros)
            redactados += n
            original = None
        dec = {"registros": registros}
        if original is not None and original != serializar_decisiones(registros):
            dec["texto_original"] = original  # lineas no canonicas, en blanco o corruptas: se guardan tal cual
        dec["sha256"] = sha256_texto(dec.get("texto_original", serializar_decisiones(registros)))
        informe["lineas_no_validas"] = malas if "texto_original" in dec else []
        arts["decisiones"] = dec

    lista = []
    for rel, contenido in notas:
        if lugares:
            contenido, n = _redactar(m, contenido)
            redactados += n
        props = leer_propiedades(contenido)
        confianza = confianza_de(props.get("confianza"))
        if confianza == "cuarentena" and not incluir_cuarentena:
            informe["notas_fuera"] += 1
            continue
        lista.append({"ruta": rel, "propiedades": props, "confianza": confianza, "contenido": contenido,
                      "sha256": sha256_texto(contenido)})
    arts["notas"] = lista

    cfg = m.load_config(root)
    paquete = {
        "$schema": "urn:oamf:esquema:v0.1",
        "oamf_version": OAMF_VERSION,
        "generador": {"nombre": "certeza", "version": str(getattr(m, "MOTOR_VERSION", ""))},
        "creado": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "proyecto": {"nombre": root.name,
                     "configuracion": {k: cfg[k] for k in CLAVES_CONFIGURACION if k in cfg}},
        "filtros": {"cuarentena": "incluida" if incluir_cuarentena else "excluida",
                    "secretos": "redactados" if redactados else "ninguno"},
        "artefactos": arts,
    }
    if lugares:  # comprobacion final: tras tapar no puede quedar nada detectable
        finales = [a["contenido"] for a in (arts["estado"], arts["lecciones"], arts["pendientes"]) if a]
        finales += [n["contenido"] for n in lista]
        if arts["decisiones"] is not None:
            finales.append(serializar_decisiones(arts["decisiones"]["registros"]))
        if any(m.secret_lines(x) for x in finales):
            raise OamfError("Quedan secretos que no se pueden tapar automaticamente; quitalos a mano")
    errores = validar(paquete)
    if errores:
        raise OamfError(f"El paquete generado no es valido: {errores[0]['ruta']}: {errores[0]['mensaje']}")
    informe["redactados"] = redactados
    return paquete, informe


def exportar(root: Path, salida: Path, incluir_cuarentena: bool = False, sin_secretos: bool = False) -> dict:
    paquete, informe = construir_paquete(root, incluir_cuarentena, sin_secretos)
    salida = Path(salida).expanduser().resolve()
    if salida.exists() or salida.is_symlink():
        raise OamfError(f"{salida.name} ya existe; elige otro --salida (no se sobrescribe)")
    salida.parent.mkdir(parents=True, exist_ok=True)
    with open(salida, "xb") as f:
        f.write((json.dumps(paquete, ensure_ascii=False, indent=1) + "\n").encode("utf-8"))
    arts = paquete["artefactos"]
    return dict(informe, salida=str(salida), notas=len(arts["notas"]),
                decisiones=len((arts["decisiones"] or {}).get("registros", [])))


# ---------------------------------------------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------------------------------------------

def registrar(sub) -> None:
    p = sub.add_parser("exportar", help=t("exportar.ayuda"))
    p.add_argument("accion", nargs="?", choices=["validar", "importar"], help=t("exportar.ayuda.accion"))
    p.add_argument("archivo", nargs="?", help=t("exportar.ayuda.archivo"))
    p.add_argument("--formato", choices=["oamf"], default="oamf", help=t("exportar.ayuda.formato"))
    p.add_argument("--carpeta", default=".", help=t("exportar.ayuda.carpeta"))
    p.add_argument("--salida", default="", help=t("exportar.ayuda.salida"))
    p.add_argument("--incluir-cuarentena", action="store_true", help=t("exportar.ayuda.cuarentena"))
    p.add_argument("--sin-secretos", action="store_true", help=t("exportar.ayuda.sin_secretos"))
    p.add_argument("--destino", default="", help=t("exportar.ayuda.destino"))
    p.add_argument("--json", action="store_true", help=t("exportar.ayuda.json"))


def _salir(mensaje: str, codigo: int = 1) -> None:
    print(mensaje, file=sys.stderr)
    raise SystemExit(codigo)


def _json(datos: dict) -> None:
    print(json.dumps(datos, ensure_ascii=False, indent=1))


def ejecutar(args) -> None:
    if args.accion and not args.archivo:
        _salir(t("exportar.falta_archivo", accion=args.accion), 2)
    if args.accion == "validar":
        errores = validar_archivo(Path(args.archivo).expanduser())
        if args.json:
            _json({"valido": not errores, "errores": errores})
        else:
            for e in errores:
                print(f"{e['ruta']}: [{e['codigo']}] {e['mensaje']}")
            print(t("exportar.valido") if not errores else t("exportar.no_valido", n=len(errores)))
        raise SystemExit(0 if not errores else 1)
    if args.accion == "importar":
        if not args.destino:
            _salir(t("exportar.falta_destino"), 2)
        try:
            res = importar_paquete(Path(args.archivo).expanduser(), Path(args.destino))
        except OamfError as exc:
            _salir(t("exportar.error", mensaje=exc))
        if args.json:
            _json(dict(res, ok=True))
        else:
            print(t("exportar.importado", destino=res["destino"], n=len(res["escritos"]), notas=res["notas"]))
        return

    root = Path(args.carpeta).expanduser().resolve()
    if not (root / "memoria").is_dir():
        _salir(t("exportar.sin_memoria", carpeta=root))
    salida = Path(args.salida) if args.salida else Path.cwd() / f"{root.name}.oamf.json"
    try:
        res = exportar(root, salida, args.incluir_cuarentena, args.sin_secretos)
    except SecretosEncontrados as exc:
        if args.json:
            _json({"ok": False, "motivo": "secretos", "lugares": exc.lugares})
            raise SystemExit(1) from None
        _salir("\n".join([t("exportar.secretos", n=len(exc.lugares))] + [f"  {x}" for x in exc.lugares]))
    except OamfError as exc:
        if args.json:
            _json({"ok": False, "motivo": "error", "mensaje": str(exc)})
            raise SystemExit(1) from None
        _salir(t("exportar.error", mensaje=exc))
    if args.json:
        _json(dict(res, ok=True))
        return
    print(t("exportar.hecho", salida=res["salida"], decisiones=res["decisiones"], notas=res["notas"],
            version=OAMF_VERSION))
    if res["decisiones_fuera"] or res["notas_fuera"]:
        print(t("exportar.cuarentena", dec=res["decisiones_fuera"], notas=res["notas_fuera"]))
    if res["redactados"]:
        print(t("exportar.redactados", n=res["redactados"]))
    if res["omitidos"]:
        print(t("exportar.omitidos", n=len(res["omitidos"])))
