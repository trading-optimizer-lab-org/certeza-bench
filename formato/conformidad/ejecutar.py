"""Suite de conformidad OAMF v0: los casos de validos/ deben pasar y los de invalidos/ deben rechazarse con el
codigo esperado de casos.json.

Uso: python formato/conformidad/ejecutar.py [--json]   (codigo de salida 0 si todo cumple)
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

CARPETA = Path(__file__).resolve().parent
if str(CARPETA.parents[1]) not in sys.path:
    sys.path.insert(0, str(CARPETA.parents[1]))

from formato.validar import validar_archivo  # noqa: E402


def ejecutar_conformidad(carpeta: Path = CARPETA) -> dict:
    """Pasa todos los casos. Devuelve {ok, total, fallos: [{caso, esperado, obtenido}]}."""
    casos = json.loads((carpeta / "casos.json").read_text(encoding="utf-8"))
    fallos = []
    for nombre in casos["validos"]:
        errores = validar_archivo(carpeta / "validos" / nombre)
        if errores:
            fallos.append({"caso": f"validos/{nombre}", "esperado": "valido",
                           "obtenido": sorted({e["codigo"] for e in errores})})
    for nombre, codigo in casos["invalidos"].items():
        obtenidos = sorted({e["codigo"] for e in validar_archivo(carpeta / "invalidos" / nombre)})
        if codigo not in obtenidos:
            fallos.append({"caso": f"invalidos/{nombre}", "esperado": codigo, "obtenido": obtenidos or ["valido"]})
    presentes = {p.name for p in (carpeta / "validos").glob("*.json")} | \
                {p.name for p in (carpeta / "invalidos").glob("*.json")}
    sin_manifiesto = sorted(presentes - set(casos["validos"]) - set(casos["invalidos"]))
    for nombre in sin_manifiesto:
        fallos.append({"caso": nombre, "esperado": "listado en casos.json", "obtenido": ["sin listar"]})
    return {"ok": not fallos, "total": len(casos["validos"]) + len(casos["invalidos"]), "fallos": fallos}


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    res = ejecutar_conformidad()
    if "--json" in argv:
        print(json.dumps(res, ensure_ascii=False, indent=1))
    else:
        for f in res["fallos"]:
            print(f"FALLA {f['caso']}: esperado {f['esperado']}, obtenido {', '.join(f['obtenido'])}")
        print(f"Conformidad OAMF v0: {res['total'] - len(res['fallos'])}/{res['total']} casos correctos.")
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
