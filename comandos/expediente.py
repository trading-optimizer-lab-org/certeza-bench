"""`certeza expediente`: expedientes de cliente en memoria/notas/clientes/<slug>/ (crear, listar, estado).

Cada expediente tiene tres notas: ficha (datos principales), actuaciones (historial) y vencimientos (plazos).
Solo escribe dentro de la carpeta indicada y no usa enlaces ni puntos de reanálisis.
"""
from __future__ import annotations

import json
import os
import re
import stat
import sys
import unicodedata
from datetime import date
from pathlib import Path

from comandos import i18n, raiz

SLUG_RE = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
SLUG_MAX = 64
NOMBRE_MAX = 80
RESERVADOS = frozenset({"con", "prn", "aux", "nul"} | {f"com{i}" for i in range(1, 10)} | {f"lpt{i}" for i in range(1, 10)})
# (archivo, titulo, descripcion) de cada nota; {nombre} se rellena al crear.
NOTAS = (
    ("ficha.md", "Ficha de {nombre}", "Datos principales del expediente de {nombre}."),
    ("actuaciones.md", "Actuaciones de {nombre}", "Historial de actuaciones del expediente de {nombre}."),
    ("vencimientos.md", "Vencimientos de {nombre}", "Plazos y fechas límite del expediente de {nombre}."),
)
RE_CAMPO = re.compile(r"\{(\w+)\}")
RE_ACTUACION = re.compile(r"- \d{4}-\d{2}-\d{2}")
RE_ABIERTO = re.compile(r"- \[ \] (\d{4}-\d{2}-\d{2})")

MENSAJES_EXPEDIENTE = {
    "es": {
        "expediente.ayuda": "Expedientes de cliente: crear, listar o ver el estado (local)",
        "expediente.accion": "crear, listar o estado",
        "expediente.slug": "identificador del cliente: minúsculas, dígitos y guiones",
        "expediente.nombre": "nombre visible del cliente: una línea, hasta 80 caracteres",
        "expediente.carpeta": "proyecto con memoria/ (por defecto, la carpeta actual)",
        "expediente.json": "salida en JSON",
        "expediente.slug_invalido": "[ERROR] \"{slug}\" no vale como identificador: usa solo minúsculas, dígitos y "
                                    "guiones, hasta 64 caracteres, sin nombres reservados de Windows.",
        "expediente.nombre_invalido": "[ERROR] El nombre debe ser una sola línea de hasta 80 caracteres, sin caracteres "
                                      "de control, corchetes ni paréntesis.",
        "expediente.sin_memoria": "[ERROR] {carpeta} no tiene memoria/. Móntala con: certeza montar \"{carpeta}\"",
        "expediente.enlace": "[ERROR] {ruta} es un enlace o un punto de reanálisis: no se usa.",
        "expediente.existe": "[ERROR] Ya existe el expediente {slug}. No se ha tocado.",
        "expediente.falta": "[ERROR] No existe el expediente {slug}. Créalo con: certeza expediente crear {slug}",
        "expediente.creado": "[OK] Expediente {slug} creado en {ruta}.",
        "expediente.indice": "Índice de notas actualizado: {nuevas} línea(s) nueva(s).",
        "expediente.lista_vacia": "No hay expedientes.",
        "expediente.estado_actuaciones": "Actuaciones: {n}.",
        "expediente.estado_abiertos": "Vencimientos abiertos: {n}.",
        "expediente.estado_proximo": "Próximo vencimiento: {fecha}.",
        "expediente.estado_sin_proximo": "Próximo vencimiento: ninguno.",
    },
    "en": {
        "expediente.ayuda": "Client files: create, list or show the status (local)",
        "expediente.accion": "create, list or estado",
        "expediente.slug": "client identifier: lowercase letters, digits and hyphens",
        "expediente.nombre": "visible client name: one line, up to 80 characters",
        "expediente.carpeta": "project with memoria/ (default: the current folder)",
        "expediente.json": "output as JSON",
        "expediente.slug_invalido": "[ERROR] \"{slug}\" is not a valid identifier: use only lowercase letters, digits "
                                    "and hyphens, up to 64 characters, no Windows reserved names.",
        "expediente.nombre_invalido": "[ERROR] The name must be one line of up to 80 characters, with no control "
                                      "characters, square brackets or parentheses.",
        "expediente.sin_memoria": "[ERROR] {carpeta} has no memoria/. Set it up with: certeza init \"{carpeta}\"",
        "expediente.enlace": "[ERROR] {ruta} is a link or a reparse point: not used.",
        "expediente.existe": "[ERROR] The file {slug} already exists. Nothing was changed.",
        "expediente.falta": "[ERROR] The file {slug} does not exist. Create it with: certeza expediente crear {slug}",
        "expediente.creado": "[OK] File {slug} created in {ruta}.",
        "expediente.indice": "Notes index updated: {nuevas} new line(s).",
        "expediente.lista_vacia": "There are no files.",
        "expediente.estado_actuaciones": "Actions: {n}.",
        "expediente.estado_abiertos": "Open deadlines: {n}.",
        "expediente.estado_proximo": "Next deadline: {fecha}.",
        "expediente.estado_sin_proximo": "Next deadline: none.",
    },
}
for _lang, _msgs in MENSAJES_EXPEDIENTE.items():
    i18n.MENSAJES.setdefault(_lang, {}).update(_msgs)


def registrar(sub) -> None:
    p = sub.add_parser("expediente", help=i18n.t("expediente.ayuda"))
    p.add_argument("accion", choices=["crear", "listar", "estado"], help=i18n.t("expediente.accion"))
    p.add_argument("slug", nargs="?", default="", help=i18n.t("expediente.slug"))
    p.add_argument("--nombre", default="", help=i18n.t("expediente.nombre"))
    p.add_argument("--carpeta", default=".", help=i18n.t("expediente.carpeta"))
    p.add_argument("--json", action="store_true", help=i18n.t("expediente.json"))


def ejecutar(args) -> None:
    root = Path(args.carpeta).resolve()
    if args.accion == "listar":
        _listar(root, args.json)
    elif args.accion == "estado":
        _estado(root, args.slug, args.json)
    else:
        _crear(root, args.slug, args.nombre, args.json)


def validar_slug(slug: str) -> bool:
    return len(slug) <= SLUG_MAX and SLUG_RE.fullmatch(slug) is not None and slug not in RESERVADOS


def validar_nombre(nombre: str) -> bool:
    return (len(nombre) <= NOMBRE_MAX and not any(ch in nombre for ch in "[]()")
            and not any(unicodedata.category(ch).startswith("C") for ch in nombre))


def es_enlace(p: Path) -> bool:
    """Enlace simbólico o punto de reanálisis (Windows): nunca se sigue ni se escribe a través de ellos."""
    try:
        st = os.lstat(p)
    except FileNotFoundError:
        return False
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & 0x400)


def slugs_con_ficha(root: Path) -> list[str]:
    """Expedientes de root: carpetas con slug válido, sin enlaces y con ficha.md."""
    base = root / "memoria" / "notas" / "clientes"
    if not base.is_dir() or es_enlace(base):
        return []
    return sorted(p.name for p in base.iterdir()
                  if validar_slug(p.name) and p.is_dir() and not es_enlace(p) and (p / "ficha.md").is_file())


def _rellenar(texto: str, valores: dict) -> str:
    """Sustituye {campo} en una sola pasada: el valor de un campo nunca se vuelve a leer como campo."""
    return RE_CAMPO.sub(lambda m: str(valores.get(m.group(1), m.group(0))), texto)


def _fallo(clave: str, como_json: bool, **kw) -> None:
    texto = i18n.t(clave, **kw)
    if como_json:
        print(json.dumps({"ok": False, "error": texto}, ensure_ascii=False, indent=1))
    else:
        print(texto, file=sys.stderr)
    sys.exit(1)


def _lineas(p: Path) -> list[str]:
    if not p.is_file() or es_enlace(p):
        return []
    return p.read_text(encoding="utf-8", errors="replace").splitlines()


def _crear(root: Path, slug: str, nombre: str, como_json: bool) -> None:
    if not validar_slug(slug):
        _fallo("expediente.slug_invalido", como_json, slug=slug)
    nombre = nombre.strip() or slug
    if not validar_nombre(nombre):
        _fallo("expediente.nombre_invalido", como_json)
    if not (root / "memoria").is_dir():
        _fallo("expediente.sin_memoria", como_json, carpeta=root)
    notas = root / "memoria" / "notas"
    base = notas / "clientes"
    if es_enlace(notas) or es_enlace(base):
        _fallo("expediente.enlace", como_json, ruta=base)
    dest = base / slug
    if dest.exists() or dest.is_symlink():
        _fallo("expediente.existe", como_json, slug=slug)

    c = raiz()
    dest.mkdir(parents=True)
    base_valores = {"nombre": nombre, "slug": slug, "hoy": date.today().isoformat()}
    plantillas = c.PLANTILLA / "perfiles" / "expediente"
    indice = notas / "MEMORY.md"
    texto_indice = indice.read_text(encoding="utf-8") if indice.is_file() else ""
    if texto_indice and not texto_indice.endswith("\n"):
        texto_indice += "\n"
    nuevas, archivos = [], []
    for archivo, titulo, descripcion in NOTAS:
        valores = {**base_valores, "titulo": _rellenar(titulo, base_valores),
                   "descripcion": _rellenar(descripcion, base_valores)}
        texto = _rellenar((plantillas / archivo).read_text(encoding="utf-8"), valores)
        c._escribir(dest / archivo, texto)
        archivos.append(archivo)
        enlace = f"clientes/{slug}/{archivo}"
        if f"({enlace})" not in texto_indice:
            nuevas.append(f"- [{valores['titulo']}]({enlace}) - {valores['descripcion']}")
    if nuevas:
        c._escribir(indice, texto_indice + "".join(linea + "\n" for linea in nuevas))
    res = {"ok": True, "slug": slug, "carpeta": str(dest), "archivos": archivos, "indice_nuevas": len(nuevas)}
    lineas = [i18n.t("expediente.creado", slug=slug, ruta=dest),
              i18n.t("expediente.indice", nuevas=len(nuevas))]
    _salida(res, como_json, lineas)


def _listar(root: Path, como_json: bool) -> None:
    slugs = slugs_con_ficha(root)
    _salida({"expedientes": slugs}, como_json, slugs or [i18n.t("expediente.lista_vacia")])


def _estado(root: Path, slug: str, como_json: bool) -> None:
    if not validar_slug(slug):
        _fallo("expediente.slug_invalido", como_json, slug=slug)
    if slug not in slugs_con_ficha(root):
        _fallo("expediente.falta", como_json, slug=slug)
    dest = root / "memoria" / "notas" / "clientes" / slug
    actuaciones = sum(1 for linea in _lineas(dest / "actuaciones.md") if RE_ACTUACION.match(linea))
    abiertos = sorted(m.group(1) for m in (RE_ABIERTO.match(linea) for linea in _lineas(dest / "vencimientos.md")) if m)
    proximo = abiertos[0] if abiertos else None
    res = {"slug": slug, "actuaciones": actuaciones, "vencimientos_abiertos": len(abiertos),
           "proximo_vencimiento": proximo}
    lineas = [f"{slug}", i18n.t("expediente.estado_actuaciones", n=actuaciones),
              i18n.t("expediente.estado_abiertos", n=len(abiertos)),
              i18n.t("expediente.estado_proximo", fecha=proximo) if proximo else i18n.t("expediente.estado_sin_proximo")]
    _salida(res, como_json, lineas)


def _salida(res: dict, como_json: bool, lineas: list[str]) -> None:
    if como_json:
        print(json.dumps(res, ensure_ascii=False, indent=1))
    else:
        for linea in lineas:
            print(linea)
