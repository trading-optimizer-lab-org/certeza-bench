"""`certeza informe aepd`: informe técnico de apoyo con los hechos medidos del proyecto y las fuentes de la AEPD.

Solo rellena recuentos y hechos comprobables en los archivos del proyecto. Lo que no hay registrado aparece como
"sin registro aún". No es asesoramiento jurídico y no certifica el cumplimiento del RGPD.
"""
from __future__ import annotations

import json
import re
import sys
from datetime import date
from pathlib import Path

from comandos import expediente, i18n, raiz

RE_CAMPO = re.compile(r"\{(\w+)\}")
RE_FUENTE = re.compile(r"https://www\.aepd\.es/\S+")

MENSAJES_INFORME = {
    "es": {
        "informe.ayuda": "Informe técnico de apoyo sobre protección de datos (local)",
        "informe.tipo": "tipo de informe: aepd",
        "informe.carpeta": "proyecto con memoria/ (por defecto, la carpeta actual)",
        "informe.salida": "archivo .md donde guardar el informe (por defecto, se muestra en pantalla)",
        "informe.json": "salida en JSON: hechos y fuentes",
        "informe.sin_memoria": "[ERROR] {carpeta} no tiene memoria/. Móntala con: certeza montar \"{carpeta}\"",
        "informe.enlace": "[ERROR] {ruta} es un enlace o un punto de reanálisis: no se escribe ahí.",
        "informe.escrito": "[OK] Informe escrito en {ruta}.",
        "informe.sin_registro": "sin registro aún",
        "informe.no_evaluado": "no evaluado: el perfil no tiene regla de datos personales",
        "informe.si": "sí",
    },
    "en": {
        "informe.ayuda": "Technical support report on data protection (local)",
        "informe.tipo": "report type: aepd",
        "informe.carpeta": "project with memoria/ (default: the current folder)",
        "informe.salida": ".md file to save the report to (default: shown on screen)",
        "informe.json": "output as JSON: facts and sources",
        "informe.sin_memoria": "[ERROR] {carpeta} has no memoria/. Set it up with: certeza init \"{carpeta}\"",
        "informe.enlace": "[ERROR] {ruta} is a link or a reparse point: the report is not written there.",
        "informe.escrito": "[OK] Report written to {ruta}.",
        "informe.sin_registro": "no record yet",
        "informe.no_evaluado": "not assessed: the profile has no personal data rule",
        "informe.si": "yes",
    },
}
for _lang, _msgs in MENSAJES_INFORME.items():
    i18n.MENSAJES.setdefault(_lang, {}).update(_msgs)


def registrar(sub) -> None:
    p = sub.add_parser("informe", help=i18n.t("informe.ayuda"))
    p.add_argument("tipo", choices=["aepd"], help=i18n.t("informe.tipo"))
    p.add_argument("--carpeta", default=".", help=i18n.t("informe.carpeta"))
    p.add_argument("--salida", default="", help=i18n.t("informe.salida"))
    p.add_argument("--json", action="store_true", help=i18n.t("informe.json"))


def ejecutar(args) -> None:
    c = raiz()
    root = Path(args.carpeta).resolve()
    if not (root / "memoria").is_dir():
        print(i18n.t("informe.sin_memoria", carpeta=root), file=sys.stderr)
        sys.exit(1)
    plantilla = (c.PLANTILLA / "informe-aepd.md").read_text(encoding="utf-8")
    datos = hechos(root)
    fuentes = RE_FUENTE.findall(plantilla)
    texto = RE_CAMPO.sub(lambda m: str(datos.get(m.group(1), m.group(0))), plantilla)
    salida = None
    if args.salida:
        salida = Path(args.salida).resolve()
        if expediente.es_enlace(salida) or expediente.es_enlace(salida.parent):
            print(i18n.t("informe.enlace", ruta=salida), file=sys.stderr)
            sys.exit(1)
        salida.parent.mkdir(parents=True, exist_ok=True)
        c._escribir(salida, texto)
    if args.json:
        print(json.dumps({"ok": True, "tipo": "aepd", "hechos": datos, "fuentes": fuentes,
                          "salida": str(salida) if salida else None}, ensure_ascii=False, indent=1))
    elif salida:
        print(i18n.t("informe.escrito", ruta=salida))
    else:
        print(texto)


def hechos(root: Path) -> dict:
    """Hechos del proyecto ya listos para el informe: recuentos reales o "sin registro aún", nunca un valor inventado."""
    m = raiz().motor()
    faltan = i18n.t("informe.sin_registro")
    mem = root / "memoria"
    cfg = m.load_config(root)

    modo, origen = m.politica_modo_proyecto(root)
    privacidad = modo if origen == "proyecto" else faltan

    decisiones = cuarentena = faltan
    if (mem / "decisiones.jsonl").is_file():
        activas, _ = m.resolve_decisions(m.read_decisions_raw(root)[0])
        decisiones = len(activas)
        cuarentena = sum(1 for d in activas if d.get("confianza") == "cuarentena")

    accesos = faltan
    acc = mem / ".mem" / "accesos.jsonl"
    if acc.is_file() and not expediente.es_enlace(acc):
        # Solo se cuentan las lineas: el texto de cada acceso no sale del archivo.
        accesos = sum(1 for linea in acc.read_text(encoding="utf-8", errors="replace").splitlines() if linea.strip())

    # Estado de la nube: su archivo de sincronizacion. Sin el, no hay nube registrada en este proyecto.
    # Un archivo sin fmt_min es MEM2 (memoria/nube-sync antigua); la migracion lo sube a MEM3.
    cifrado = nube = faltan
    estado = _estado_nube(root)
    if estado is not None:
        from nube import cripto

        cifrado = "MEM3" if estado.get("fmt_min") == cripto.FORMAT_V3 else "MEM2"
        nube = i18n.t("informe.si")

    archivos, _ = m.data_files(root, cfg)
    objetivos = [(n, root / n) for n in ("AGENTS.md", "CLAUDE.md") if (root / n).is_file()] + archivos
    secretos = len(m.scan_secrets(objetivos))
    regulado = str(cfg.get("perfil", "")).strip().lower() in m.PRIVACIDAD_PERFILES_REGULADOS
    datos_personales = len(m.privacidad_avisos(objetivos, cfg)) if regulado else i18n.t("informe.no_evaluado")

    return {
        "proyecto": root.name,
        "fecha": date.today().isoformat(),
        "privacidad": privacidad,
        "expedientes": len(expediente.slugs_con_ficha(root)),
        "decisiones": decisiones,
        "cuarentena": cuarentena,
        "accesos": accesos,
        "cifrado": cifrado,
        "nube": nube,
        "secretos": secretos,
        "datos_personales": datos_personales,
        "certificados": _certificados(mem) or faltan,
    }


def _certificados(mem: Path) -> int:
    """Certificados de borrado de cliente (`certeza cliente borrar`). Solo se cuentan: su contenido no sale."""
    from nube.claves_cliente import CERTIFICADOS

    d = mem / ".mem" / CERTIFICADOS
    if not d.is_dir() or expediente.es_enlace(d):
        return 0
    return sum(1 for p in d.glob("borrado-*.json") if p.is_file() and not expediente.es_enlace(p))


def _estado_nube(root: Path) -> dict | None:
    from nube import sincro

    p = sincro.state_path(root)
    if not p.is_file() or expediente.es_enlace(p):
        return None
    try:
        datos = json.loads(p.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    return datos if isinstance(datos, dict) else None
