"""Inventario de textos de la CLI: claves `t(...)`, catalogos ES/EN y frases sin traducir.

Uso:
    python herramientas/extraer_mensajes.py           informe (sale con 0)
    python herramientas/extraer_mensajes.py --check   sale con 1 si falta alguna traduccion del lote

Escanea certeza.py, comandos/ y nube/. La puerta (--check) mira solo los archivos del lote L63:
cada clave que usan o definen debe existir en ES y en EN, las marcas `{...}` de ambos idiomas
deben coincidir y ninguna frase de interfaz puede ir escrita directamente en print(), help=,
description=, epilog=, raise o sys.exit(). Lo de fuera del lote se informa, pero no bloquea.

Limites: no sigue variables. Un texto guardado en una variable y luego impreso no se detecta.
"""
from __future__ import annotations

import argparse
import ast
import re
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
LOTE = ("certeza.py", "comandos/montar.py", "comandos/doctor.py", "comandos/nube.py")
PALABRAS = re.compile(r"[^\W\d_]+\s+[^\W\d_]+")
MARCA = re.compile(r"\{([^{}:!\[]+)")
AYUDA = ("help", "description", "epilog")


def archivos() -> list[Path]:
    return [RAIZ / "certeza.py", *sorted((RAIZ / "comandos").glob("*.py")), *sorted((RAIZ / "nube").glob("*.py"))]


def en_lote(ruta: Path) -> bool:
    rel = ruta.relative_to(RAIZ).as_posix()
    return rel in LOTE or rel.startswith("nube/")


def _es_t(func: ast.expr) -> bool:
    if isinstance(func, ast.Name):
        return func.id == "t"
    return isinstance(func, ast.Attribute) and func.attr == "t" and isinstance(func.value, ast.Name) \
        and func.value.id in ("i18n", "arreglos")


def _texto(nodo: ast.expr) -> str | None:
    return nodo.value if isinstance(nodo, ast.Constant) and isinstance(nodo.value, str) else None


def _claves(dic: ast.Dict) -> dict[str, str | None]:
    out: dict[str, str | None] = {}
    for k, v in zip(dic.keys, dic.values):
        if isinstance(k, ast.Constant) and isinstance(k.value, str):
            out[k.value] = _texto(v)
    return out


def _idioma_de_update(nodo: ast.AST) -> str | None:
    """`i18n.MENSAJES["es"].update({...})`, como en comandos/conectar.py."""
    if not (isinstance(nodo, ast.Call) and isinstance(nodo.func, ast.Attribute) and nodo.func.attr == "update"
            and isinstance(nodo.func.value, ast.Subscript) and nodo.args and isinstance(nodo.args[0], ast.Dict)):
        return None
    lang = _texto(nodo.func.value.slice)
    return lang if lang in ("es", "en") else None


def catalogo(arbol: ast.AST) -> dict[str, dict[str, str | None]]:
    """Textos por idioma: diccionarios `{"es": {...}, "en": {...}}` y `MENSAJES[...].update({...})`."""
    cat: dict[str, dict[str, str | None]] = {"es": {}, "en": {}}
    for nodo in ast.walk(arbol):
        if isinstance(nodo, ast.Dict):
            for k, v in zip(nodo.keys, nodo.values):
                if isinstance(k, ast.Constant) and k.value in cat and isinstance(v, ast.Dict):
                    cat[k.value].update(_claves(v))
        elif (lang := _idioma_de_update(nodo)):
            cat[lang].update(_claves(nodo.args[0]))
    return cat


def usos_t(arbol: ast.AST) -> tuple[list[tuple[str, int]], list[tuple[str, int]]]:
    """Claves fijas usadas en t(...) y prefijos de claves dinamicas (`t("x." + algo)`)."""
    fijas, prefijos = [], []
    for nodo in ast.walk(arbol):
        if not (isinstance(nodo, ast.Call) and _es_t(nodo.func) and nodo.args):
            continue
        arg = nodo.args[0]
        if _texto(arg) is not None:
            fijas.append((_texto(arg), nodo.lineno))
        elif isinstance(arg, ast.BinOp) and isinstance(arg.op, ast.Add) and _texto(arg.left):
            prefijos.append((_texto(arg.left), nodo.lineno))
    return fijas, prefijos


def _trozos(expr: ast.expr):
    """Textos literales de una expresion, sin entrar en las llamadas t(...)."""
    pila = [expr]
    while pila:
        n = pila.pop()
        if isinstance(n, ast.Call) and _es_t(n.func):
            continue
        if isinstance(n, ast.JoinedStr):
            partes = [v.value if _texto(v) is not None else " " for v in n.values]
            yield "".join(partes), n.lineno
            continue
        if _texto(n) is not None:
            yield n.value, n.lineno
            continue
        pila.extend(ast.iter_child_nodes(n))


def sin_traducir(arbol: ast.AST) -> list[tuple[str, int]]:
    """Frases (dos palabras o mas) escritas directamente en la interfaz, sin t()."""
    hallazgos = []
    for nodo in ast.walk(arbol):
        exprs: list[ast.expr] = []
        if isinstance(nodo, ast.Call):
            if isinstance(nodo.func, ast.Name) and nodo.func.id == "print":
                exprs += nodo.args
            if isinstance(nodo.func, ast.Attribute) and nodo.func.attr == "exit":
                exprs += nodo.args
            exprs += [kw.value for kw in nodo.keywords if kw.arg in AYUDA]
        elif isinstance(nodo, ast.Raise) and isinstance(nodo.exc, ast.Call):
            exprs += nodo.exc.args
        for expr in exprs:
            for texto, linea in _trozos(expr):
                if PALABRAS.search(texto):
                    hallazgos.append((texto.strip(), linea))
    return hallazgos


def marcas(texto: str) -> set[str]:
    return set(MARCA.findall(texto))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Inventario de textos i18n y puerta de traducciones del lote L63.")
    ap.add_argument("--check", action="store_true", help="sale con 1 si falta alguna traduccion del lote")
    args = ap.parse_args(argv)

    arboles = {r: ast.parse(r.read_text(encoding="utf-8"), filename=str(r)) for r in archivos()}
    defs: dict[str, set[str]] = {"es": set(), "en": set()}
    for arbol in arboles.values():
        cat = catalogo(arbol)
        for lang in defs:
            defs[lang] |= set(cat[lang])

    problemas: list[str] = []
    fuera = 0
    for ruta, arbol in arboles.items():
        rel = ruta.relative_to(RAIZ).as_posix()
        cat = catalogo(arbol)
        if not en_lote(ruta):
            fuera += sum(1 for k in defs["es"] if k in cat["es"] and k not in cat["en"])
            continue
        for k in sorted(set(cat["es"]) | set(cat["en"])):
            for lang in ("es", "en"):
                if k not in defs[lang]:
                    problemas.append(f"{rel}: la clave '{k}' no existe en {lang.upper()}")
            es, en = cat["es"].get(k), cat["en"].get(k)
            if es is not None and en is not None and marcas(es) != marcas(en):
                problemas.append(f"{rel}: '{k}' tiene marcas distintas en ES y EN")
        fijas, prefijos = usos_t(arbol)
        for k, linea in fijas:
            if k not in defs["es"] or k not in defs["en"]:
                problemas.append(f"{rel}:{linea}: clave '{k}' sin traduccion completa")
        for pre, linea in prefijos:
            for lang in ("es", "en"):
                if not any(k.startswith(pre) for k in defs[lang]):
                    problemas.append(f"{rel}:{linea}: ninguna clave '{pre}*' en {lang.upper()}")
        for texto, linea in sin_traducir(arbol):
            problemas.append(f"{rel}:{linea}: texto sin traducir: {texto[:70]!r}")

    lote = [r for r in arboles if en_lote(r)]
    print(f"Claves: {len(defs['es'])} en ES, {len(defs['en'])} en EN. Archivos del lote: {len(lote)}.")
    for p in problemas:
        print(f"  {p}")
    if fuera:
        print(f"Fuera del lote (no bloquea): {fuera} clave(s) sin EN.")
    if problemas:
        print(f"Pendientes: {len(problemas)}.")
    else:
        print("Todo cubierto.")
    return 1 if args.check and problemas else 0


if __name__ == "__main__":
    sys.exit(main())
