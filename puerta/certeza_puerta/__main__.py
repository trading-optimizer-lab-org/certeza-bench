"""`certeza-puerta`: puerta Git sin LLM ni red que compara un cambio con las decisiones vigentes.

    certeza-puerta                      # lo preparado para el commit (pre-commit)
    certeza-puerta --rango BASE...HEAD  # un rango de commits (pull request)
    certeza-puerta --diff cambio.diff --decisiones memoria/decisiones.jsonl

Las decisiones se leen de la revision base (HEAD para lo preparado, BASE para un rango), nunca del propio cambio: un
pull request no puede retirar la decision que incumple. Si el cambio toca decisiones vigentes de la base, lo avisa
y pide revision humana. En GitHub Actions se lanza con `python -I` y la ruta de este archivo (action.yml): ni la
carpeta del pull request ni PYTHONPATH entran en la ruta de busqueda de Python.

Salida 0 siempre, salvo `--estricto` con un conflicto inequivoco (salida 1). "No esta claro" nunca bloquea,
y un error de la propia puerta tampoco: avisa y sale con 0.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

if not __package__:
    # Lanzado como archivo (`python -I .../certeza_puerta/__main__.py`, action.yml): el paquete se busca solo junto a
    # este archivo. Con -I, ni la carpeta actual (la copia del pull request) ni PYTHONPATH estan en sys.path.
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from certeza_puerta import nucleo  # noqa: E402

DECISIONES = "memoria/decisiones.jsonl"

MENSAJES = {
    "es": {
        "conflicto": "certeza puerta: CONFLICTO con decisiones vigentes ({n}).",
        "duda": "certeza puerta: no esta claro ({n} avisos). No bloquea.",
        "linea": "  - {archivo}:{linea}: {detalle} [{decision}: {titulo}]",
        "token": "anade '{termino}', que la decision prohibe",
        "literal": "usa '{termino}', que la decision prohibe",
        "mencion": "usa '{termino}', que la decision descarto",
        "descartado": "alternativa descartada",
        "ambigua": "la clausula tiene excepciones o frases",
        "cuarentena": "decision en cuarentena",
        "prueba": "en una prueba",
        "fuera_de_rutas": "fuera de las rutas de la decision",
        "indicio": "no se ha podido confirmar que sea codigo",
        "lenguaje": "lenguaje sin analisis fino",
        "decision_cambiada": "el cambio modifica o anula la decision {termino} de la base; necesita revision humana",
        "sin_clausula": "sin clausula que la puerta compruebe",
        "aviso": "Modo aviso: no bloquea. Con --estricto, un conflicto inequivoco bloquea el commit.",
        "bloquea": "Bloqueado (--estricto). Si la decision ya no vale, sustituyela en un cambio aparte que revise "
                   "una persona: python memoria/mem.py supersede <id> ...",
        "error": "certeza puerta: no se ha podido analizar el cambio ({detalle}). No bloquea.",
    },
    "en": {
        "conflicto": "certeza gate: CONFLICT with active decisions ({n}).",
        "duda": "certeza gate: unclear ({n} warnings). Not blocking.",
        "linea": "  - {archivo}:{linea}: {detalle} [{decision}: {titulo}]",
        "token": "adds '{termino}', which the decision forbids",
        "literal": "uses '{termino}', which the decision forbids",
        "mencion": "uses '{termino}', which the decision discarded",
        "descartado": "discarded alternative",
        "ambigua": "the clause has exceptions or prose",
        "cuarentena": "decision in quarantine",
        "prueba": "in a test",
        "fuera_de_rutas": "outside the decision's paths",
        "indicio": "could not confirm it is code",
        "lenguaje": "language without fine analysis",
        "decision_cambiada": "the change modifies or overturns base decision {termino}; needs human review",
        "sin_clausula": "no clause the gate checks",
        "aviso": "Warning mode: not blocking. With --estricto, an unambiguous conflict blocks the commit.",
        "bloquea": "Blocked (--estricto). If the decision no longer applies, supersede it in a separate change "
                   "reviewed by a person: python memoria/mem.py supersede <id> ...",
        "error": "certeza gate: could not analyse the change ({detalle}). Not blocking.",
    },
}


class ErrorPuerta(RuntimeError):
    pass


def _idioma(lang: str) -> str:
    for valor in (lang, os.environ.get("CERTEZA_LANG", ""), os.environ.get("LANG", "")):
        codigo = (valor or "").strip().lower()[:2]
        if codigo in MENSAJES:
            return codigo
    return "es"


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(["git", "-c", "core.quotepath=off", "-C", str(repo), *args],
                              capture_output=True, timeout=120, shell=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ErrorPuerta(f"git: {exc}") from None


def _texto(datos: bytes) -> str:
    return datos.decode("utf-8", "replace")


def diff_git(repo: Path, rango: str | None) -> str:
    args = ["diff", "--no-color", "--no-ext-diff", "--no-textconv", "--unified=0", "--find-renames",
            "--diff-filter=d", "--src-prefix=a/", "--dst-prefix=b/"]
    args += [rango] if rango else ["--cached"]
    r = _git(repo, *args)
    if r.returncode != 0:
        raise ErrorPuerta(_texto(r.stderr).strip() or f"git diff {r.returncode}")
    return _texto(r.stdout)


def revision_de_base(rango: str | None) -> str:
    """Revision de la que salen las decisiones: HEAD para lo preparado, la base para un rango."""
    if not rango:
        return "HEAD"
    for sep in ("...", ".."):
        if sep in rango:
            return rango.split(sep, 1)[0] or "HEAD"
    return rango


def revision_de_cabeza(rango: str | None) -> str:
    """Revision cuyo contenido se lee: el indice (':') para lo preparado, la cabeza para un rango."""
    if not rango:
        return ""
    for sep in ("...", ".."):
        if sep in rango:
            return rango.split(sep, 1)[1] or "HEAD"
    return "HEAD"


def leer_de_git(repo: Path, rev: str):
    def leer(ruta: str) -> str | None:
        r = _git(repo, "show", f"{rev}:{ruta}")
        return _texto(r.stdout) if r.returncode == 0 else None
    return leer


def leer_de_disco(repo: Path):
    def leer(ruta: str) -> str | None:
        p = repo / ruta
        try:
            return p.read_text(encoding="utf-8", errors="replace") if p.is_file() else None
        except OSError:
            return None
    return leer


def ejecutar(args) -> dict:
    repo = Path(args.repo).resolve()
    if args.diff:
        diff = sys.stdin.read() if args.diff == "-" else Path(args.diff).read_text(encoding="utf-8", errors="replace")
        leer = base = leer_de_disco(repo)
    else:
        diff = diff_git(repo, args.rango)
        leer = leer_de_git(repo, revision_de_cabeza(args.rango))
        # Nunca del disco ni de la cabeza: en CI el disco es la copia del pull request.
        base = leer_de_git(repo, revision_de_base(args.rango))
    if args.decisiones:
        texto = Path(args.decisiones).read_text(encoding="utf-8", errors="replace")
    else:
        texto = base(DECISIONES) or ""
    cambiadas = [] if args.diff or args.decisiones else nucleo.decisiones_cambiadas(texto, leer(DECISIONES))
    return nucleo.analizar(diff, nucleo.decisiones_vigentes(texto), leer, cambiadas)


def _detalle(h: dict, lang: str) -> str:
    m = MENSAJES[lang]
    base = m[h["tipo"]].format(termino=h["termino"])
    notas = [m[n] for n in h["notas"] if n in m and n != "descartado"]
    return base + (f" ({'; '.join(notas)})" if notas else "")


def texto_humano(res: dict, estricto: bool, lang: str) -> list[str]:
    m = MENSAJES[lang]
    if res.get("error"):
        return [m["error"].format(detalle=res["error"])]
    if res["estado"] == nucleo.OK:
        return []
    n = sum(1 for h in res["hallazgos"] if h["estado"] == res["estado"])
    lineas = [m[res["estado"]].format(n=n)]
    for h in res["hallazgos"]:
        lineas.append(m["linea"].format(archivo=h["archivo"], linea=h["linea"], detalle=_detalle(h, lang),
                                        decision=h["decision"], titulo=h["titulo"]))
    if res["estado"] == nucleo.CONFLICTO:
        lineas.append(m["bloquea"] if estricto else m["aviso"])
    return lineas


def _escapar(s: str, propiedad: bool = False) -> str:
    s = s.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
    return s.replace(":", "%3A").replace(",", "%2C") if propiedad else s


def anotaciones_github(res: dict, estricto: bool, lang: str) -> list[str]:
    out = []
    for h in res.get("hallazgos", []):
        nivel = "error" if h["estado"] == nucleo.CONFLICTO and estricto else "warning"
        msg = f"{h['decision']}: {h['titulo']} - {_detalle(h, lang)}"
        out.append(f"::{nivel} file={_escapar(h['archivo'], True)},line={h['linea']},"
                   f"title={_escapar('certeza ' + h['estado'], True)}::{_escapar(msg)}")
    return out


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="certeza-puerta",
                                description="Compara un cambio con las decisiones vigentes (sin LLM ni red).")
    origen = p.add_mutually_exclusive_group()
    origen.add_argument("--rango", help="Rango de commits, por ejemplo origin/main...HEAD (por defecto, lo preparado)")
    origen.add_argument("--diff", help="Diff unificado ya hecho ('-' para la entrada estandar)")
    p.add_argument("--decisiones", help=f"decisiones.jsonl a usar (por defecto, {DECISIONES} del cambio)")
    p.add_argument("--repo", default=".", help="Repositorio (por defecto, la carpeta actual)")
    p.add_argument("--estricto", action="store_true", help="Un conflicto inequivoco sale con 1 (bloquea)")
    p.add_argument("--json", action="store_true", help="Resultado en JSON")
    p.add_argument("--github", action="store_true", help="Anotaciones de GitHub Actions y salida 'estado'")
    p.add_argument("--lang", default="", help="es o en")
    args = p.parse_args(argv)
    lang = _idioma(args.lang)
    try:
        sys.stdout.reconfigure(errors="replace")
    except (AttributeError, ValueError):
        pass
    try:
        res = ejecutar(args)
    except (ErrorPuerta, OSError, UnicodeError) as exc:
        res = {"estado": nucleo.OK, "hallazgos": [], "relacionadas": [], "error": str(exc)}
    if args.json:
        print(json.dumps({**res, "estricto": args.estricto}, ensure_ascii=False, indent=1))
    else:
        for linea in texto_humano(res, args.estricto, lang):
            print(linea)
    if args.github:
        for linea in anotaciones_github(res, args.estricto, lang):
            print(linea)
        salida = os.environ.get("GITHUB_OUTPUT")
        if salida:
            with open(salida, "a", encoding="utf-8") as f:
                f.write(f"estado={res['estado']}\n")
    return 1 if args.estricto and res["estado"] == nucleo.CONFLICTO else 0


if __name__ == "__main__":
    sys.exit(main())
