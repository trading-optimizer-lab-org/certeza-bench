"""Lectura de la memoria y visor HTML de solo lectura.

Lo usan `certeza ver` (pagina completa) y `certeza relevo` (bloque corto). Todo texto de la memoria
sale escapado con html.escape. La plantilla lleva una Content-Security-Policy que bloquea scripts y
recursos externos, por si algun dato se escapa mal. El visor no lleva JavaScript: la busqueda es el
Ctrl+F del navegador.
"""
from __future__ import annotations

import datetime
import html
import re
from pathlib import Path

from registro import cargar_motor
from visor.linea import linea_svg

PLANTILLA = Path(__file__).with_name("plantilla.html")
MARCA = re.compile(r"\{\{(\w+)\}\}")


def leer_memoria(carpeta: Path) -> dict:
    """Estado, lecciones, decisiones (vigentes y sustituidas) y notas del proyecto, leidas con el motor."""
    m = cargar_motor()
    mem = carpeta / "memoria"
    base = mem.resolve()

    def dentro(ruta: Path) -> bool:
        """Archivo real dentro de memoria/, sin enlaces: un repositorio clonado puede traer un enlace (o una union
        de carpetas) a un archivo privado de fuera, y el visor o el relevo lo copiarian."""
        try:
            return ruta.is_file() and not ruta.is_symlink() and ruta.resolve().is_relative_to(base)
        except OSError:
            return False

    def texto(ruta: Path) -> str:
        return m.read_text(ruta) if dentro(ruta) else ""

    dir_notas = mem / "notas"
    notas = sorted(p for p in dir_notas.glob("*.md") if p.name != "MEMORY.md" and dentro(p)) if dir_notas.is_dir() else []
    return {
        "proyecto": carpeta.name,
        "estado": texto(mem / "estado.md"),
        "lecciones": texto(mem / "lecciones.md"),
        "decisiones": m.load_decisions(carpeta) if dentro(mem / "decisiones.jsonl") else [],
        "notas": [(p.name, texto(p)) for p in notas],
    }


def _e(valor: object) -> str:
    return html.escape(str(valor), quote=True)


def _decision_html(n: int, d: dict, ancla: dict[str, str], titulos: dict[str, str]) -> str:
    partes = [f"<strong>{_e(d.get('date', ''))} {_e(d.get('title', ''))}</strong>",
              f"<p>{_e(d.get('decision', ''))}</p>"]
    if d.get("discarded"):
        partes.append(f"<p>Descartado: {_e(d['discarded'])}</p>")
    if d.get("why"):
        partes.append(f"<p>Por qué: {_e(d['why'])}</p>")
    partes.append(f"<p><code>{_e(d.get('id', ''))}</code></p>")
    sucesora = str(d.get("superseded_by") or "")
    if sucesora in ancla:
        partes.append(f'<p class="sust">Sustituida por <a href="#{ancla[sucesora]}">{_e(titulos[sucesora])}</a></p>')
    elif sucesora:
        partes.append(f'<p class="sust">Sustituida por {_e(sucesora)}</p>')
    return f'<li id="d{n}">' + "".join(partes) + "</li>"


def _decisiones_html(decisiones: list[dict]) -> str:
    ancla = {d["id"]: f"d{n}" for n, d in enumerate(decisiones, 1)}
    titulos = {d["id"]: d.get("title", "") for d in decisiones}
    vigentes, sustituidas = [], []
    for n, d in enumerate(decisiones, 1):
        bloque = _decision_html(n, d, ancla, titulos)
        (vigentes if d.get("status") == "active" else sustituidas).append(bloque)
    return ("<section id=\"decisiones\"><h2>Decisiones</h2>"
            f"<h3>Vigentes ({len(vigentes)})</h3><ol>{''.join(vigentes) or '<li>Ninguna.</li>'}</ol>"
            f"<h3>Sustituidas ({len(sustituidas)})</h3><ol>{''.join(sustituidas) or '<li>Ninguna.</li>'}</ol>"
            "</section>")


def _cuerpo(datos: dict) -> str:
    notas = datos["notas"]
    indice = "".join(f'<li><a href="#n{k}">{_e(nombre)}</a></li>' for k, (nombre, _) in enumerate(notas, 1))
    detalles = "".join(f'<details id="n{k}"><summary>{_e(nombre)}</summary><pre>{_e(texto)}</pre></details>'
                       for k, (nombre, texto) in enumerate(notas, 1))
    estado = _e(datos["estado"]) or "Sin estado."
    lecciones = _e(datos["lecciones"]) or "Sin lecciones."
    linea = linea_svg(datos["decisiones"]) or "<p>Sin decisiones.</p>"
    return "".join([
        '<nav><a href="#estado">Estado</a> <a href="#lecciones">Lecciones</a> '
        '<a href="#decisiones">Decisiones</a> <a href="#linea">Línea temporal</a> <a href="#notas">Notas</a></nav>',
        f'<section id="estado"><h2>Estado</h2><pre>{estado}</pre></section>',
        f'<section id="lecciones"><h2>Lecciones</h2><pre>{lecciones}</pre></section>',
        _decisiones_html(datos["decisiones"]),
        f'<section id="linea"><h2>Línea temporal</h2>{linea}</section>',
        f'<section id="notas"><h2>Notas ({len(notas)})</h2><ul>{indice or "<li>Ninguna.</li>"}</ul>{detalles}</section>',
    ])


def html_memoria(carpeta: Path) -> str:
    datos = leer_memoria(carpeta)
    valores = {"PROYECTO": _e(datos["proyecto"]), "FECHA": datetime.date.today().isoformat(),
               "CUERPO": _cuerpo(datos)}
    # Una sola pasada: lo ya insertado nunca se vuelve a escanear en busca de marcas.
    return MARCA.sub(lambda m: valores[m.group(1)], PLANTILLA.read_text(encoding="utf-8"))


def escribir(carpeta: Path, salida: Path) -> Path:
    salida.parent.mkdir(parents=True, exist_ok=True)
    # errors="replace": un caracter suelto (surrogate) en una decision no debe dejar el visor vacio.
    salida.write_text(html_memoria(carpeta), encoding="utf-8", errors="replace", newline="\n")
    return salida
