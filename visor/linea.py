"""Linea temporal de decisiones en SVG puro, para la pagina de `certeza ver`.

Solo forma, texto y lineas: sin scripts, sin enlaces externos y sin atributos que ejecuten nada. Todo texto
sale escapado con html.escape(..., quote=True), tambien fechas, titulos y etiquetas.
"""
from __future__ import annotations

import html

ANCHO = 880
ALTO_FILA = 48
MARGEN = 24
X_EJE = 150
X_TEXTO = 200
MAX_TITULO = 90


def _e(valor: object) -> str:
    return html.escape(str(valor), quote=True)


def _estado(d: dict) -> str:
    if d.get("status") == "active":
        return "vigente"
    return "sustituida" if d.get("superseded_by") else "anulada"


def linea_svg(decisiones: list[dict]) -> str:
    """SVG con las decisiones por fecha (la mas antigua arriba). Cada sustitucion dibuja una curva hasta la
    decision que la sustituye. Devuelve "" si no hay decisiones."""
    if not decisiones:
        return ""
    orden = sorted(decisiones, key=lambda d: str(d.get("date") or ""))
    fila = {str(d.get("id", "")): n for n, d in enumerate(orden)}
    y = [MARGEN + ALTO_FILA * n + ALTO_FILA // 2 for n in range(len(orden))]
    alto = 2 * MARGEN + ALTO_FILA * len(orden)
    partes = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {ANCHO} {alto}" role="img" '
        'aria-label="Línea temporal de decisiones">',
        f'<line x1="{X_EJE}" y1="{MARGEN}" x2="{X_EJE}" y2="{alto - MARGEN}" stroke="#c7c7cc" stroke-width="2"/>',
    ]
    for n, d in enumerate(orden):
        suc = str(d.get("superseded_by") or "")
        if _estado(d) != "vigente" and suc in fila:
            y1, y2 = y[n], y[fila[suc]]
            partes.append(f'<path d="M{X_EJE},{y1} C{X_EJE + 40},{y1} {X_EJE + 40},{y2} {X_EJE},{y2}" '
                          'fill="none" stroke="#8a4b00" stroke-width="1.5" stroke-dasharray="4 3"/>')
    for n, d in enumerate(orden):
        activa = _estado(d) == "vigente"
        color = "#0b57d0" if activa else "#8a4b00"
        relleno = color if activa else "#fbfbfd"
        titulo = str(d.get("title") or "Sin título")
        if len(titulo) > MAX_TITULO:
            titulo = titulo[:MAX_TITULO - 3] + "..."
        fecha = str(d.get("date") or "sin fecha")[:20]
        partes += [
            f'<text x="12" y="{y[n] + 5}" font-size="13" fill="#555">{_e(fecha)}</text>',
            f'<circle cx="{X_EJE}" cy="{y[n]}" r="6" fill="{relleno}" stroke="{color}" stroke-width="2"/>',
            f'<text x="{X_TEXTO}" y="{y[n] + 5}" font-size="14" fill="#1d1d1f">'
            f'{_e(titulo)} ({_estado(d)})</text>',
        ]
    partes.append("</svg>")
    return "".join(partes)
