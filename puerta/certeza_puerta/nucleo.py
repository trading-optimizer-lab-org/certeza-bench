"""Nucleo de la puerta Git de certeza: compara las lineas anadidas de un diff con las decisiones vigentes.

Sin LLM, sin red y solo con la biblioteca estandar. Tres estados:
- ok: nada que decir.
- duda ("no esta claro"): un indicio que conviene mirar. Nunca bloquea.
- conflicto: una clausula explicita de una decision vigente y verificada se incumple en codigo real
  (no en comentarios, documentacion, pruebas ni textos) dentro de las rutas de la decision.

Clausulas que se leen del titulo y del campo `decision` (el esquema de registros no cambia):
    PROHIBIDO: requests, httpx      -> dependencias o importaciones prohibidas
    PROHIBIDO: `shell=True`         -> texto literal prohibido en el codigo
Valen tambien "Prohibida(s)", "Prohibidos", "No usar", "Nunca usar", "Forbidden", "Do not use" y "Never use".
Una clausula con excepciones ("salvo", "excepto", "solo en", "except", "unless"...) o con frases en vez de
nombres es ambigua: solo da `duda`. Las alternativas de `discarded` con forma tecnica solo dan `duda`.

Las decisiones que valen son las de la revision BASE del cambio: un cambio no puede retirar la decision que incumple.
Si el propio cambio modifica, anula o sustituye (`supersedes`) una decision vigente de la base, sale un hallazgo
`decision_cambiada` que pide revision humana: `conflicto` si la decision tiene una clausula firme y verificada
(bloquea en --estricto), `duda` si no.
"""
from __future__ import annotations

import ast
import fnmatch
import io
import json
import re
import tokenize
from pathlib import PurePosixPath
from typing import Callable

OK, DUDA, CONFLICTO = "ok", "duda", "conflicto"
_ORDEN = {OK: 0, DUDA: 1, CONFLICTO: 2}
ANULADAS = frozenset({"overturned", "superseded", "anulada", "superada", "caducada", "expired"})

_MARCA = re.compile(r"(?i)(?<![\w-])(?:prohibid[oa]s?|no\s+usar|nunca\s+usar|forbidden|do\s+not\s+use|never\s+use)"
                    r"\s*:\s*")
_EXCEPCION = re.compile(r"(?i)(?<!\w)(?:salvo|excepto|except|unless|menos\s+en|s[oó]lo\s+en|only\s+in|cuando|when|"
                        r"si\s+no|if)(?!\w)")
_VERBO = re.compile(r"(?i)^(?:usar|use|using|importar|import|a[nñ]adir|add|meter|instalar|install)\s+")
_TOKEN = re.compile(r"^[A-Za-z0-9@][A-Za-z0-9_.\-/@]*$")
_LITERAL = re.compile(r"`([^`\n]+)`")
_SEP = re.compile(r"(?i)\s*,\s*|\s+(?:y|and|o|or)\s+")
_FIN = re.compile(r"[;\n]|\.(?:\s|$)")

_PY = {".py", ".pyw", ".pyi"}
_JS = {".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx", ".mts", ".cts"}
_DOC = {".md", ".markdown", ".rst", ".adoc", ".org", ".txt"}
_CARPETAS_TEST = {"tests", "test", "__tests__", "spec", "specs", "testing"}
_MANIFIESTOS = {"pyproject.toml": "toml", "pipfile": "toml", "cargo.toml": "toml", "setup.cfg": "req",
                "package.json": "json", "go.mod": "gomod"}
_CLAVES_DEP = {"dependencies", "requires", "dev-dependencies", "build-dependencies"}


# ---------------------------------------------------------------- decisiones
def decisiones_vigentes(texto: str) -> list[dict]:
    """Decisiones vigentes de un decisiones.jsonl: ultima aparicion gana, sin sustituidas ni anuladas.
    Las lineas rotas se saltan: la puerta nunca falla por ellas."""
    por_id: dict[str, dict] = {}
    orden: list[str] = []
    for linea in (texto or "").lstrip("﻿").split("\n"):
        linea = linea.strip()
        if not linea:
            continue
        try:
            rec = json.loads(linea)
        except ValueError:
            continue
        if not isinstance(rec, dict) or not isinstance(rec.get("id"), str) or not rec["id"]:
            continue
        if rec["id"] not in por_id:
            orden.append(rec["id"])
        por_id[rec["id"]] = rec
    sustituidas = {r.get("supersedes") for r in por_id.values() if isinstance(r.get("supersedes"), str)}
    return [por_id[i] for i in orden
            if i not in sustituidas and str(por_id[i].get("status") or "active").lower() not in ANULADAS]


def clausulas(texto: str) -> list[tuple[str, str, bool]]:
    """(tipo, valor, ambigua) de las clausulas PROHIBIDO del texto. tipo: `token` o `literal`."""
    out: list[tuple[str, str, bool]] = []
    for m in _MARCA.finditer(texto or ""):
        resto = texto[m.end():]
        fin = _FIN.search(_LITERAL.sub(lambda x: "x" * len(x.group(0)), resto))
        cuerpo = resto[:fin.start()] if fin else resto
        items = [_VERBO.sub("", i.strip().strip(".:")).strip() for i in _SEP.split(_LITERAL.sub(" , ", cuerpo))]
        items = [i for i in items if i]
        # Una excepcion o una frase ("requests en el nucleo") hace ambigua toda la clausula.
        ambigua = bool(_EXCEPCION.search(_LITERAL.sub(" ", cuerpo))) or any(len(i.split()) > 1 for i in items)
        for lit in _LITERAL.findall(cuerpo):
            out.append(("literal", lit, ambigua))
        for item in items:
            primera = item.split()[0]
            if _TOKEN.match(primera) and (len(primera) >= 3 or len(item.split()) == 1):
                out.append(("token", primera, ambigua))
    return out


def descartados(texto: str) -> list[str]:
    """Alternativas descartadas con forma tecnica (guion, punto, cifra, barra o entre comillas invertidas)."""
    texto = re.sub(r"\([^)]*\)", " ", texto or "")
    out: list[str] = list(_LITERAL.findall(texto))
    for parte in re.split(r"[;,\n]", _LITERAL.sub(" ", texto)):
        palabras = parte.split()
        if not palabras:
            continue
        primero = palabras[0].strip("'\".:")
        if (len(primero) >= 4 and _TOKEN.match(primero) and re.search(r"[A-Za-z]", primero)
                and re.search(r"[-_.\d/]", primero)):
            out.append(primero)
    return list(dict.fromkeys(out))


def rutas_de(rec: dict) -> list[str]:
    out = []
    for r in rec.get("referenced_paths") or rec.get("paths") or []:
        if isinstance(r, str) and r.strip():
            r = r.strip().replace("\\", "/")
            out.append(r[2:] if r.startswith("./") else r)
    return out


def en_rutas(ruta: str, rutas: list[str]) -> bool:
    for r in rutas:
        base = r.rstrip("/")
        if ruta == base or ruta.startswith(base + "/") or fnmatch.fnmatchcase(ruta, r):
            return True
    return False


class Regla:
    def __init__(self, rec: dict, tipo: str, valor: str, firme: bool, origen: str):
        self.decision = rec["id"]
        self.titulo = str(rec.get("title") or "")
        self.rutas = rutas_de(rec)
        self.tipo, self.valor, self.firme, self.origen = tipo, valor, firme, origen
        self.cuarentena = str(rec.get("confianza") or "verificada").lower() == "cuarentena"

    def en_ambito(self, ruta: str) -> bool:
        return not self.rutas or en_rutas(ruta, self.rutas)


def reglas(decisiones: list[dict]) -> list[Regla]:
    out: list[Regla] = []
    for rec in decisiones:
        texto = f"{rec.get('title') or ''}\n{rec.get('decision') or ''}"
        vistos = set()
        for tipo, valor, ambigua in clausulas(texto):
            if (tipo, valor) not in vistos:
                vistos.add((tipo, valor))
                out.append(Regla(rec, tipo, valor, not ambigua, "clausula"))
        for valor in descartados(str(rec.get("discarded") or "")):
            if ("token", valor) not in vistos and ("literal", valor) not in vistos:
                out.append(Regla(rec, "mencion", valor, False, "descartado"))
    return out


# ---------------------------------------------------------------- diff
def _ruta_diff(s: str) -> str | None:
    s = s.rstrip("\r").split("\t")[0]
    if s == "/dev/null":
        return None
    if len(s) > 1 and s.startswith('"') and s.endswith('"'):
        s = s[1:-1].encode("utf-8").decode("unicode_escape").encode("latin-1").decode("utf-8", "replace")
    return s[2:] if s.startswith(("b/", "a/")) else s


def parsear_diff(texto: str) -> list[dict]:
    """Archivos del diff unificado con sus lineas anadidas: [{"ruta", "anadidas": [(n, texto)], "borrado"}]."""
    archivos: list[dict] = []
    actual: dict | None = None
    nuevo = quedan_viejo = quedan_nuevo = 0
    for linea in texto.split("\n"):
        if quedan_viejo > 0 or quedan_nuevo > 0:
            c = linea[:1]
            if c == "+":
                if actual is not None and actual["ruta"]:
                    actual["anadidas"].append((nuevo, linea[1:].rstrip("\r")))
                nuevo += 1
                quedan_nuevo -= 1
            elif c == "-":
                quedan_viejo -= 1
            elif c == "\\":
                pass
            else:
                nuevo += 1
                quedan_viejo -= 1
                quedan_nuevo -= 1
            continue
        if linea.startswith("diff --git ") or (linea.startswith("--- ") and (actual is None or actual["cerrado"])):
            actual = {"ruta": None, "anadidas": [], "borrado": False, "cerrado": False}
            archivos.append(actual)
            continue
        if actual is None:
            continue
        if linea.startswith("+++ "):
            ruta = _ruta_diff(linea[4:])
            actual["ruta"], actual["borrado"] = ruta, ruta is None
            actual["cerrado"] = True
        elif linea.startswith("@@"):
            m = re.match(r"@@ -\d+(?:,(\d+))? \+(\d+)(?:,(\d+))? @@", linea)
            if m:
                quedan_viejo = int(m.group(1)) if m.group(1) is not None else 1
                nuevo = int(m.group(2))
                quedan_nuevo = int(m.group(3)) if m.group(3) is not None else 1
    for a in archivos:
        a.pop("cerrado", None)
    return [a for a in archivos if a["ruta"] or a["borrado"]]


# ---------------------------------------------------------------- archivos
def rol(ruta: str) -> str:
    p = PurePosixPath(ruta)
    nombre = p.name.lower()
    carpetas = [x.lower() for x in p.parts[:-1]]
    if carpetas and carpetas[0] == "memoria":
        return "memoria"
    if (any(c in _CARPETAS_TEST for c in carpetas) or nombre.startswith("test_") or nombre == "conftest.py"
            or re.search(r"(?:_test|\.test|\.spec|_spec)\.[^.]+$", nombre)):
        return "test"
    if lenguaje(ruta).startswith("manifiesto"):
        return "normal"
    if p.suffix.lower() in _DOC or (carpetas and carpetas[0] in ("docs", "doc")):
        return "doc"
    return "normal"


def lenguaje(ruta: str) -> str:
    p = PurePosixPath(ruta)
    nombre = p.name.lower()
    if nombre in _MANIFIESTOS:
        return "manifiesto-" + _MANIFIESTOS[nombre]
    if re.match(r"requirements.*\.(?:txt|in)$", nombre):
        return "manifiesto-req"
    if p.suffix.lower() in _PY:
        return "python"
    if p.suffix.lower() in _JS:
        return "js"
    return "otro"


def _norm_paquete(x: str) -> str:
    return re.sub(r"[-_.]+", "-", x).lower()


def _normalizar_espacios(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"\s*([^\w\s])\s*", r"\1", s)).strip()


def _partes(linea: str, comentarios: tuple[str, ...]) -> tuple[str, str]:
    """(solo codigo, sin comentarios) de una linea: los textos entre comillas se tapan en el primero."""
    codigo, sin_com = [], []
    comilla = None
    i = 0
    while i < len(linea):
        ch = linea[i]
        if comilla:
            codigo.append(" ")
            sin_com.append(ch)
            if ch == "\\" and i + 1 < len(linea):
                codigo.append(" ")
                sin_com.append(linea[i + 1])
                i += 2
                continue
            if ch == comilla:
                comilla = None
        elif any(linea.startswith(c, i) for c in comentarios):
            break
        else:
            if ch in "'\"`":
                comilla = ch
                codigo.append(" ")
            else:
                codigo.append(ch)
            sin_com.append(ch)
        i += 1
    return "".join(codigo), "".join(sin_com)


class Archivo:
    """Lineas anadidas de un archivo y, si se puede leer, su contenido nuevo para confirmar lo que es codigo."""

    def __init__(self, ruta: str, anadidas: list[tuple[int, str]], contenido: str | None):
        self.ruta, self.anadidas, self.contenido = ruta, anadidas, contenido
        self.leng = lenguaje(ruta)
        self.lineas = contenido.split("\n") if contenido is not None else None
        self._py: tuple | None = None

    # -- python: ast para importaciones reales, tokenize para separar codigo, textos y comentarios
    def _python(self):
        if self._py is None:
            imports: dict[int, list[str]] | None = None
            tapado: dict[int, tuple[str, str]] | None = None
            if self.contenido is not None:
                try:
                    imports = {}
                    for nodo in ast.walk(ast.parse(self.contenido)):
                        if isinstance(nodo, ast.Import):
                            mods = [a.name for a in nodo.names]
                        elif isinstance(nodo, ast.ImportFrom) and nodo.level == 0 and nodo.module:
                            mods = [nodo.module]
                        else:
                            continue
                        for n in range(nodo.lineno, (getattr(nodo, "end_lineno", None) or nodo.lineno) + 1):
                            imports.setdefault(n, []).extend(mods)
                except (SyntaxError, ValueError):
                    imports = None
                tapado = self._tokenizar()
            self._py = (imports, tapado)
        return self._py

    def _tokenizar(self) -> dict[int, tuple[str, str]] | None:
        lineas = [x.rstrip("\r") for x in self.lineas or []]
        codigo = [list(x) for x in lineas]
        sin_com = [list(x) for x in lineas]
        try:
            for tok in tokenize.generate_tokens(io.StringIO(self.contenido).readline):
                nombre = tokenize.tok_name.get(tok.type, "")
                es_com = nombre == "COMMENT"
                if not (es_com or nombre == "STRING" or nombre.startswith(("FSTRING", "TSTRING"))):
                    continue
                (fi, ci), (ff, cf) = tok.start, tok.end
                for n in range(fi, ff + 1):
                    if n - 1 >= len(lineas):
                        break
                    a = ci if n == fi else 0
                    b = cf if n == ff else len(lineas[n - 1])
                    for k in range(a, min(b, len(lineas[n - 1]))):
                        codigo[n - 1][k] = " "
                        if es_com:
                            sin_com[n - 1][k] = " "
        except (tokenize.TokenError, IndentationError, SyntaxError, ValueError):
            return None
        return {i + 1: ("".join(codigo[i]), "".join(sin_com[i])) for i in range(len(lineas))}

    def partes(self, n: int, texto: str) -> tuple[str, str, bool]:
        """(solo codigo, sin comentarios, confirmado): confirmado si el contenido real lo respalda."""
        if self.leng == "python":
            _, tapado = self._python()
            if tapado is not None and n in tapado:
                return tapado[n][0], tapado[n][1], True
            return (*_partes(texto, ("#",)), False)
        if self.leng == "js":
            if re.match(r"\s*(?://|/\*|\*)", texto):
                return "", "", True
            return (*_partes(texto, ("//",)), True)
        if self.leng == "manifiesto-json":
            return (*_partes(texto, ()), True)
        return (*_partes(texto, ("#",)), True)

    # -- busquedas: devuelven [(linea, confirmado)]; nada en comentarios
    def buscar(self, regla: Regla) -> list[tuple[int, bool]]:
        if regla.tipo == "token":
            return self._token(regla.valor)
        if regla.tipo == "literal":
            return self._literal(regla.valor)
        return self._mencion(regla.valor)

    def _literal(self, valor: str) -> list[tuple[int, bool]]:
        objetivo = _normalizar_espacios(valor)
        out = []
        for n, texto in self.anadidas:
            if valor not in texto and objetivo not in _normalizar_espacios(texto):
                continue
            codigo, sin_com, confirmado = self.partes(n, texto)
            if objetivo in _normalizar_espacios(codigo):
                out.append((n, confirmado))
            elif objetivo in _normalizar_espacios(sin_com):
                out.append((n, False))  # dentro de un texto entre comillas
        return out

    def _mencion(self, valor: str) -> list[tuple[int, bool]]:
        patron = re.compile(r"(?<![\w-])" + re.escape(valor) + r"(?![\w-])", re.I)
        out = []
        for n, texto in self.anadidas:
            if patron.search(texto) and patron.search(self.partes(n, texto)[1]):
                out.append((n, False))
        return out

    def _token(self, valor: str) -> list[tuple[int, bool]]:
        if self.leng == "python":
            return self._token_python(valor)
        if self.leng == "js":
            return self._token_js(valor)
        if self.leng.startswith("manifiesto"):
            return self._token_manifiesto(valor)
        return []

    def _token_python(self, valor: str) -> list[tuple[int, bool]]:
        mod = valor.replace("-", "_")
        imports, _ = self._python()
        regex = re.compile(r"^\s*(?:import\s+(?:[\w.]+\s*(?:as\s+\w+)?\s*,\s*)*|from\s+)" + re.escape(mod)
                           + r"(?:[.\s,]|$)")
        dinamico = re.compile(r"(?:import_module|__import__)\(\s*['\"]" + re.escape(mod) + r"(?:\.[\w.]*)?['\"]")
        out = []
        for n, texto in self.anadidas:
            if imports is not None:
                if any(m == mod or m.startswith(mod + ".") for m in imports.get(n, [])):
                    out.append((n, True))
                    continue
            elif regex.search(texto):
                out.append((n, False))  # sin contenido o sin poder analizarlo: indicio
                continue
            if dinamico.search(texto):
                out.append((n, False))
            elif "." in valor and re.search(r"(?<![\w.])" + re.escape(valor) + r"(?!\w)", self.partes(n, texto)[0]):
                out.append((n, self.partes(n, texto)[2]))  # llamada prohibida (os.system)
        return out

    def _token_js(self, valor: str) -> list[tuple[int, bool]]:
        regex = re.compile(r"(?:\bfrom\s*|\bimport\s*\(?\s*|\brequire\s*\(\s*)(['\"`])" + re.escape(valor)
                           + r"(?:/[^'\"`]*)?\1")
        out = []
        for n, texto in self.anadidas:
            if re.match(r"\s*(?://|/\*|\*)", texto):
                continue
            if regex.search(texto.split("//")[0] if "//" in texto and "://" not in texto else texto):
                out.append((n, True))
            elif "." in valor and re.search(r"(?<![\w.])" + re.escape(valor) + r"(?!\w)", self.partes(n, texto)[0]):
                out.append((n, True))
        return out

    def _token_manifiesto(self, valor: str) -> list[tuple[int, bool]]:
        objetivo = _norm_paquete(valor)
        out = []
        for n, texto in self.anadidas:
            hit = self._dep_en_linea(n, texto, objetivo, valor)
            if hit is not None:
                out.append((n, hit))
        return out

    def _dep_en_linea(self, n: int, texto: str, objetivo: str, valor: str) -> bool | None:
        tipo = self.leng.split("-", 1)[1]
        if tipo == "req":
            linea = texto.split(" #")[0] if not texto.lstrip().startswith("#") else ""
            m = re.match(r"\s*([A-Za-z0-9][A-Za-z0-9._-]*)\s*(?:\[[^\]]*\])?\s*(?:[<>=!~;@]|$)", linea)
            return True if m and _norm_paquete(m.group(1)) == objetivo else None
        if tipo == "gomod":
            if texto.lstrip().startswith("//"):
                return None
            m = re.match(r"\s*(?:require\s+)?(\S+)\s+v\d", texto)
            return True if m and m.group(1) == valor else None
        if tipo == "json":
            m = re.match(r'\s*"([^"]+)"\s*:\s*"', texto)
            if not m or m.group(1) != valor:
                return None
            seccion = self._seccion_json(n)
            if seccion is None:
                return False
            return True if seccion.lower().endswith("dependencies") else None
        # toml: pyproject, Pipfile, Cargo
        if texto.lstrip().startswith("#"):
            return None
        linea = texto.split(" #")[0]
        clave = re.match(r'\s*"?([A-Za-z0-9][A-Za-z0-9._-]*)"?\s*=', linea)
        citados = [m.group(1) for m in re.finditer(
            r"[\"']([A-Za-z0-9][A-Za-z0-9._-]*)\s*(?:\[[^\]]*\])?\s*(?:[<>=!~;@][^\"']*)?[\"']", linea)]
        candidatos = {_norm_paquete(c) for c in citados}
        es_clave = bool(clave) and _norm_paquete(clave.group(1)) == objetivo
        if objetivo not in candidatos and not es_clave:
            return None
        ctx = self._contexto_toml(n)
        if ctx is None:
            return False
        tabla, clave_gob = ctx
        tabla_dep = ("dependencies" in tabla or tabla in ("packages", "dev-packages")
                     or tabla.startswith("dependency-groups"))
        if es_clave and tabla_dep:
            return True  # paquete = "^2" en [tool.poetry.dependencies], [packages] o [dependencies]
        if objetivo in candidatos and (clave_gob in _CLAVES_DEP or (tabla_dep and clave_gob != "-")):
            return True
        return None

    def _contexto_toml(self, n: int) -> tuple[str, str] | None:
        """(tabla, clave que gobierna la linea n). Sin contenido no se sabe: None."""
        if self.lineas is None or n < 1 or n > len(self.lineas):
            return None
        clave = ""
        for i in range(n - 1, -1, -1):
            linea = self.lineas[i].strip()
            m = re.match(r"\[\[?\s*([^\]]+?)\s*\]\]?$", linea)
            if m:
                return m.group(1).strip().lower(), clave
            k = re.match(r'"?([A-Za-z0-9_.-]+)"?\s*=\s*(.*)$', linea)
            if k and not clave:
                valor = k.group(2)
                if i == n - 1 or valor.count("[") > valor.count("]"):
                    clave = k.group(1).lower()  # la propia linea o la lista abierta que la contiene
                else:
                    clave = "-"  # hay otra clave ya cerrada entre medias: la linea no esta en su lista
        return "", clave

    def _seccion_json(self, n: int) -> str | None:
        if self.lineas is None or n < 1 or n > len(self.lineas):
            return None
        nivel = 0
        for i in range(n - 2, -1, -1):
            linea = self.lineas[i]
            nivel += linea.count("}") - linea.count("{")
            if nivel < 0:
                m = re.search(r'"([^"]+)"\s*:\s*\{\s*$', linea)
                return m.group(1) if m else ""
        return ""


def decisiones_cambiadas(texto_base: str, texto_cabeza: str | None) -> list[dict]:
    """Hallazgos por cada decision vigente en la base que el cambio modifica, anula, sustituye o borra."""
    if texto_cabeza is None:
        texto_cabeza = ""
    despues = {r["id"]: r for r in decisiones_vigentes(texto_cabeza)}
    lineas = texto_cabeza.split("\n")
    out: list[dict] = []
    for rec in decisiones_vigentes(texto_base):
        if despues.get(rec["id"]) == rec:
            continue
        cuarentena = str(rec.get("confianza") or "verificada").lower() == "cuarentena"
        firme = not cuarentena and any(r.firme and r.origen == "clausula" for r in reglas([rec]))
        marca = json.dumps(rec["id"])
        n = next((i for i in range(len(lineas), 0, -1) if marca in lineas[i - 1]), 1)
        notas = [] if firme else (["cuarentena"] if cuarentena else ["sin_clausula"])
        out.append({"estado": CONFLICTO if firme else DUDA, "decision": rec["id"], "titulo": str(rec.get("title") or ""),
                    "archivo": "memoria/decisiones.jsonl", "linea": n, "termino": rec["id"],
                    "tipo": "decision_cambiada", "notas": notas})
    return out


# ---------------------------------------------------------------- analisis
def analizar(diff: str, decisiones: list[dict], leer: Callable[[str], str | None] | None = None,
             cambiadas: list[dict] | None = None) -> dict:
    """Compara el diff con las decisiones vigentes (las de la base). `leer(ruta)` da el contenido nuevo de un archivo
    o None. `cambiadas` son los hallazgos de `decisiones_cambiadas` (el cambio toca decisiones de la base)."""
    todas = reglas(decisiones)
    hallazgos: list[dict] = list(cambiadas or [])
    relacionadas: list[str] = []
    vistos: set = set()
    archivos = parsear_diff(diff)
    for a in archivos:
        ruta = a["ruta"]
        if not ruta:
            continue
        for rec in decisiones:
            if en_rutas(ruta, rutas_de(rec)) and rec["id"] not in relacionadas:
                relacionadas.append(rec["id"])
        papel = rol(ruta)
        if papel in ("memoria", "doc") or not a["anadidas"] or not todas:
            continue
        contenido = leer(ruta) if leer else None
        arch = Archivo(ruta, a["anadidas"], contenido)
        for regla in todas:
            for n, confirmado in arch.buscar(regla):
                notas = []
                if regla.origen == "descartado":
                    notas.append("descartado")
                if not regla.firme and regla.origen == "clausula":
                    notas.append("ambigua")
                if regla.cuarentena:
                    notas.append("cuarentena")
                if papel == "test":
                    notas.append("prueba")
                if not regla.en_ambito(ruta):
                    notas.append("fuera_de_rutas")
                if not confirmado:
                    notas.append("indicio")
                if arch.leng == "otro" and regla.origen == "clausula":
                    notas.append("lenguaje")
                estado = DUDA if notas else CONFLICTO
                clave = (estado, regla.decision, ruta, regla.valor)
                if clave in vistos:
                    continue
                vistos.add(clave)
                hallazgos.append({"estado": estado, "decision": regla.decision, "titulo": regla.titulo,
                                  "archivo": ruta, "linea": n, "termino": regla.valor, "tipo": regla.tipo,
                                  "notas": notas})
    estado = max((h["estado"] for h in hallazgos), key=_ORDEN.get, default=OK)
    hallazgos.sort(key=lambda h: (-_ORDEN[h["estado"]], h["archivo"], h["linea"]))
    return {"estado": estado, "hallazgos": hallazgos, "relacionadas": relacionadas,
            "decisiones_vigentes": len(decisiones), "archivos": len(archivos)}
