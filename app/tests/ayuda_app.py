"""Ayudas de las pruebas de certeza-app: llamada por el bucle JSON-RPC real, validador del contrato y un proyecto
de ejemplo montado con el motor de verdad (decisiones por add_decision, nunca escritas a mano)."""
from __future__ import annotations

import io
import json
import re
from pathlib import Path

from certeza_app import rpc
from certeza_app.metodos import Contexto

APP = Path(__file__).resolve().parents[1]
ESQUEMA = json.loads((APP / "contrato" / "app-rpc.schema.json").read_text(encoding="utf-8"))
SECRETO = "sk-ant-" + "a1B2" * 8  # parece una clave de API (se monta en tiempo de ejecucion)


# ---------------------------------------------------------------------
# Llamadas por el bucle real (JSON de ida y vuelta, como por el tubo)
# ---------------------------------------------------------------------
def hablar(ctx: Contexto, metodo: str, params: dict | None = None, rid=1) -> dict:
    pet = {"jsonrpc": "2.0", "id": rid, "method": metodo}
    if params is not None:
        pet["params"] = params
    salida: list[bytes] = []
    rpc.bucle(io.BytesIO(json.dumps(pet, ensure_ascii=False).encode("utf-8") + b"\n"), salida.append, ctx)
    assert len(salida) == 1 and salida[0].endswith(b"\n") and salida[0].count(b"\n") == 1
    return json.loads(salida[0])


def llamar(ctx: Contexto, metodo: str, **params) -> dict:
    r = hablar(ctx, metodo, params)
    assert "result" in r, r
    return r["result"]


def fallo(ctx: Contexto, metodo: str, **params) -> tuple[int, str, dict]:
    r = hablar(ctx, metodo, params)
    assert "error" in r and "result" not in r, r
    return r["error"]["code"], r["error"]["data"]["codigo"], r["error"]["data"]


# ---------------------------------------------------------------------
# Validador minimo de JSON Schema (lo que usa app-rpc.schema.json)
# ---------------------------------------------------------------------
_TIPOS = {
    "object": lambda v: isinstance(v, dict),
    "array": lambda v: isinstance(v, list),
    "string": lambda v: isinstance(v, str),
    "boolean": lambda v: isinstance(v, bool),
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
    "null": lambda v: v is None,
}


def errores(schema, valor, ruta: str = "$") -> list[str]:
    if schema is True:
        return []
    if "$ref" in schema:
        nombre = schema["$ref"].rsplit("/", 1)[-1]
        return errores(ESQUEMA["$defs"][nombre], valor, ruta)
    if "oneOf" in schema:
        validos = [s for s in schema["oneOf"] if not errores(s, valor, ruta)]
        return [] if len(validos) == 1 else [f"{ruta}: oneOf con {len(validos)} validos"]
    out = []
    if "type" in schema:
        tipos = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
        if not any(_TIPOS[t](valor) for t in tipos):
            return [f"{ruta}: tipo {type(valor).__name__}, se esperaba {tipos}"]
    if "const" in schema and valor != schema["const"]:
        out.append(f"{ruta}: no es {schema['const']!r}")
    if "enum" in schema and valor not in schema["enum"]:
        out.append(f"{ruta}: {valor!r} fuera de {schema['enum']}")
    if isinstance(valor, str):
        if "pattern" in schema and not re.search(schema["pattern"], valor):
            out.append(f"{ruta}: no casa con {schema['pattern']}")
        if len(valor) < schema.get("minLength", 0) or len(valor) > schema.get("maxLength", float("inf")):
            out.append(f"{ruta}: longitud {len(valor)}")
    if _TIPOS["number"](valor):
        if valor < schema.get("minimum", float("-inf")) or valor > schema.get("maximum", float("inf")):
            out.append(f"{ruta}: {valor} fuera de rango")
    if isinstance(valor, dict):
        for k in schema.get("required", []):
            if k not in valor:
                out.append(f"{ruta}: falta {k}")
        props = schema.get("properties", {})
        extra = schema.get("additionalProperties", True)
        for k, v in valor.items():
            if k in props:
                out += errores(props[k], v, f"{ruta}.{k}")
            elif extra is False:
                out.append(f"{ruta}: sobra {k}")
            elif isinstance(extra, dict):
                out += errores(extra, v, f"{ruta}.{k}")
    if isinstance(valor, list):
        if len(valor) < schema.get("minItems", 0) or len(valor) > schema.get("maxItems", float("inf")):
            out.append(f"{ruta}: {len(valor)} elementos")
        if "items" in schema:
            for i, v in enumerate(valor):
                out += errores(schema["items"], v, f"{ruta}[{i}]")
    return out


def cumple(metodo: str, parte: str, valor) -> None:
    errs = errores(ESQUEMA["x-metodos"][metodo][parte], valor)
    assert not errs, (metodo, parte, errs[:5])


# ---------------------------------------------------------------------
# Proyecto de ejemplo
# ---------------------------------------------------------------------
def escribir_nota(raiz: Path, rel: str, texto: str, crlf: bool = False) -> Path:
    p = raiz / "memoria" / Path(rel)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(texto.replace("\n", "\r\n" if crlf else "\n").encode("utf-8"))
    return p


def montar_rico(raiz: Path) -> dict:
    """Notas con propiedades, enlaces y [REVISAR], y decisiones (vigente, sustituida y en cuarentena)."""
    import registro

    m = registro.cargar_motor()
    escribir_nota(raiz, "notas/cuota.md", "---\nconfirmada: 2099-01-01\nfuente: contrato marco\n---\n# Cuota\n\n"
                  "La cuota mensual de la API es 5000 euros. Ver [[precios]] y [[precios#tabla|la tabla]].\n")
    escribir_nota(raiz, "notas/precios.md", "---\nconfirmada: 2099-01-01\nfuente: tarifa 2026\n---\n# Precios\n\n"
                  "| plan | precio |\n|---|---|\n| base | 10 |\n\nRelacionada con [[cuota]].\n", crlf=True)
    escribir_nota(raiz, "notas/importada.md", "---\nconfianza: cuarentena\nautor: Ana\nagente: importador\n"
                  "modelo: modelo-x\nconfirmada: 2099-01-01\nfuente: chat de soporte\n---\n# Importada\n\n"
                  "El proveedor de mensajeria es Rapidex. Contacto: ana.lopez@empresa.es\n")
    escribir_nota(raiz, "notas/vieja.md", "---\nconfirmada: 2020-01-01\nfuente: acta antigua\n---\n# Vieja\n\n"
                  "La oficina abre a las 8.\n")
    escribir_nota(raiz, "notas/MEMORY.md", "# Indice\n- [Cuota](cuota.md)\n- [Precios](precios.md)\n"
                  "- [Importada](importada.md)\n- [Vieja](vieja.md)\n")
    (raiz / "memoria" / ".obsidian").mkdir(exist_ok=True)
    (raiz / "memoria" / ".obsidian" / "app.json").write_text("{}", encoding="utf-8")
    vieja = m.add_decision(raiz, "Plazo de devolucion", "El plazo de devolucion es 30 dias", why="inicial")
    nueva = m.add_decision(raiz, "Plazo de devolucion (cambio)", "El plazo de devolucion es 14 dias",
                           why="nueva politica", supersedes=vieja["id"])
    cita = m.add_decision(raiz, "Cuota de la API", "Se mantiene la cuota de [[cuota]] este ano", why="presupuesto",
                          paths=["memoria/notas/precios.md"])
    cuarentena = m.add_decision(raiz, "Proveedor de mensajeria", "El proveedor de mensajeria es Rapidex",
                                why="lo dijo el chat", procedencia={"agente": "bot/1.0", "modelo": "modelo-x",
                                                                    "canal": "mcp"}, confianza="cuarentena")
    return {"vieja": vieja["id"], "nueva": nueva["id"], "cita": cita["id"], "cuarentena": cuarentena["id"]}
