"""Genera los tipos TypeScript del contrato de certeza-app desde app-rpc.schema.json (solo biblioteca estandar).

Uso:
    python app/contrato/generar_tipos.py [--esquema RUTA] [--salida RUTA | -] [--comprobar]

La salida es determinista: los mismos bytes para el mismo esquema (definiciones y metodos en orden alfabetico,
propiedades en el orden del esquema, finales de linea LF). `--comprobar` sale con 1 si el archivo no esta al dia.
Solo admite el subconjunto de JSON Schema que usa el contrato; cualquier otra palabra clave que cambie la forma
de los datos detiene la generacion en vez de producir un tipo falso.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

AQUI = Path(__file__).resolve().parent
ESQUEMA = AQUI / "app-rpc.schema.json"
SALIDA = AQUI.parent / "ui" / "src" / "api" / "contrato.gen.ts"
METODO_RE = re.compile(r"^[a-z]+\.[a-z]+$")
IDENT_RE = re.compile(r"^[A-Za-z_$][A-Za-z0-9_$]*$")
# Palabras clave que solo anotan o validan sin cambiar el tipo TypeScript.
NEUTRAS = frozenset({"description", "title", "minLength", "maxLength", "minimum", "maximum", "minItems", "maxItems",
                     "pattern", "format", "default", "examples", "uniqueItems", "$comment"})
FORMA = frozenset({"$ref", "const", "enum", "oneOf", "anyOf", "type", "items", "properties", "required",
                   "additionalProperties"})


class ErrorEsquema(ValueError):
    pass


def nombre_tipo(metodo: str) -> str:
    return "".join(p[:1].upper() + p[1:] for p in metodo.split("."))


def _literal(v) -> str:
    return json.dumps(v, ensure_ascii=False)


def _clave(k: str) -> str:
    return k if IDENT_RE.match(k) else _literal(k)


def _doc(texto: str | None, sangria: str) -> list[str]:
    if not texto:
        return []
    return [f"{sangria}/** {texto.replace('*/', '* /')} */"]


class Generador:
    def __init__(self, esquema: dict):
        self.esquema = esquema
        self.defs = esquema.get("$defs") or {}

    def tipo(self, s, sangria: str = "") -> str:
        if s is True or s == {}:
            return "unknown"
        if not isinstance(s, dict):
            raise ErrorEsquema(f"subesquema no admitido: {s!r}")
        raras = set(s) - NEUTRAS - FORMA
        if raras:
            raise ErrorEsquema(f"palabras clave no admitidas: {sorted(raras)}")
        if "$ref" in s:
            ref = s["$ref"]
            if not ref.startswith("#/$defs/") or ref[len("#/$defs/"):] not in self.defs:
                raise ErrorEsquema(f"referencia desconocida: {ref}")
            return ref[len("#/$defs/"):]
        if "const" in s:
            return _literal(s["const"])
        if "enum" in s:
            return " | ".join(_literal(v) for v in s["enum"])
        for union in ("oneOf", "anyOf"):
            if union in s:
                return " | ".join(self.tipo(x, sangria) for x in s[union])
        t = s.get("type")
        if isinstance(t, list):
            return " | ".join(self.tipo({**s, "type": x}, sangria) for x in t)
        if t == "string":
            return "string"
        if t in ("integer", "number"):
            return "number"
        if t == "boolean":
            return "boolean"
        if t == "null":
            return "null"
        if t == "array":
            return f"Array<{self.tipo(s.get('items', True), sangria)}>"
        if t == "object":
            return self.objeto(s, sangria)
        raise ErrorEsquema(f"tipo no admitido: {t!r}")

    def objeto(self, s: dict, sangria: str) -> str:
        props = s.get("properties") or {}
        requeridas = set(s.get("required") or [])
        faltan = requeridas - set(props)
        if faltan:
            raise ErrorEsquema(f"required sin propiedad: {sorted(faltan)}")
        extra = s.get("additionalProperties", True)
        if not props:
            if extra is False:
                return "Record<string, never>"
            return f"Record<string, {self.tipo(extra, sangria)}>"
        dentro = sangria + "  "
        lineas = ["{"]
        for k, v in props.items():
            lineas += _doc(v.get("description") if isinstance(v, dict) else None, dentro)
            opcional = "" if k in requeridas else "?"
            lineas.append(f"{dentro}{_clave(k)}{opcional}: {self.tipo(v, dentro)};")
        if extra is not False:
            lineas.append(f"{dentro}[clave: string]: unknown;")
        lineas.append(sangria + "}")
        return "\n".join(lineas)

    def declarar(self, nombre: str, s, doc: str | None = None) -> list[str]:
        out = _doc(doc if doc is not None else (s.get("description") if isinstance(s, dict) else None), "")
        t = self.tipo(s)
        objeto = (isinstance(s, dict) and s.get("type") == "object" and s.get("properties")
                  and not any(k in s for k in ("$ref", "const", "enum", "oneOf", "anyOf")))
        if objeto:
            return out + [f"export interface {nombre} {t}", ""]
        return out + [f"export type {nombre} = {t};", ""]

    def generar(self) -> str:
        metodos = self.esquema.get("x-metodos")
        if not isinstance(metodos, dict) or not metodos:
            raise ErrorEsquema("falta x-metodos")
        out = ["// Generado por app/contrato/generar_tipos.py desde app/contrato/app-rpc.schema.json.",
               "// No editar a mano: cambia el esquema y vuelve a generar.", ""]
        for nombre in sorted(self.defs):
            if not IDENT_RE.match(nombre):
                raise ErrorEsquema(f"nombre de definicion no valido: {nombre}")
            out += self.declarar(nombre, self.defs[nombre])
        mapa = []
        for metodo in sorted(metodos):
            m = metodos[metodo]
            if not METODO_RE.match(metodo) or not isinstance(m, dict) or "params" not in m or "result" not in m:
                raise ErrorEsquema(f"metodo mal declarado: {metodo}")
            base = nombre_tipo(metodo)
            doc = f"{metodo} (fase {m.get('fase')}, {m.get('estado')}): {m.get('descripcion', '')}".rstrip(": ")
            out += self.declarar(f"{base}Params", m["params"], doc)
            out += self.declarar(f"{base}Result", m["result"], doc)
            mapa.append(f"  {_literal(metodo)}: {{ params: {base}Params; result: {base}Result }};")
        out += ["/** Todos los metodos del contrato. Los que existen de verdad los anuncia sistema.info. */",
                "export interface MetodosRpc {", *mapa, "}", "",
                "export type MetodoRpc = keyof MetodosRpc;", ""]
        errores = self.esquema.get("x-errores") or {}
        codigos = sorted({c for e in errores.values() for c in e.get("codigos", [])})
        if codigos:
            out += ["/** Valores de error.data.codigo. */",
                    "export type CodigoError =", *(f"  | {_literal(c)}" for c in codigos[:-1]),
                    f"  | {_literal(codigos[-1])};", ""]
        out += ["export interface ErrorRpc {", "  code: number;", "  message: string;",
                "  data?: { codigo: CodigoError | string };", "}", ""]
        return "\n".join(out)


def generar(esquema: dict) -> str:
    return Generador(esquema).generar()


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Genera los tipos TypeScript del contrato de certeza-app.")
    p.add_argument("--esquema", default=str(ESQUEMA))
    p.add_argument("--salida", default=str(SALIDA), help="archivo .ts de salida, o - para la salida estandar")
    p.add_argument("--comprobar", action="store_true", help="no escribe: sale con 1 si la salida no esta al dia")
    args = p.parse_args(argv)
    try:
        texto = generar(json.loads(Path(args.esquema).read_text(encoding="utf-8")))
    except (OSError, ValueError) as e:
        print(f"[ERROR] {e}", file=sys.stderr)
        return 2
    datos = texto.encode("utf-8")
    if args.salida == "-":
        sys.stdout.buffer.write(datos)
        return 0
    salida = Path(args.salida)
    if args.comprobar:
        try:
            actual = salida.read_bytes()
        except OSError:
            actual = b""
        if actual != datos:
            print(f"[DESACTUALIZADO] {salida.name}: vuelve a generar con generar_tipos.py", file=sys.stderr)
            return 1
        return 0
    salida.parent.mkdir(parents=True, exist_ok=True)
    salida.write_bytes(datos)
    return 0


if __name__ == "__main__":
    sys.exit(main())
