"""`certeza examen`: prueba el motor local con preguntas sacadas de la propia memoria.

Trabaja siempre sobre una copia temporal de memoria/ (shutil.copytree dentro de un TemporaryDirectory). La
memoria real no cambia ni un byte. Preguntas: decisiones vigentes (tienen que salir), decisiones sustituidas
(la vieja no tiene que salir) y una pregunta inventada que la memoria no puede contestar (tiene que
abstenerse). Modo lexico: sin red, sin modelos y con la casa del usuario apartada.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

from comandos.demo import _consulta
from registro import cargar_motor

MAX_VIGENTES = 5
MAX_SUSTITUIDAS = 3
PREGUNTA_INVENTADA = "xqzv tlnw brmk 4417 jufo"
NOMBRES = {"vigente": "Decisión vigente", "sustituida": "Decisión sustituida", "inventada": "Pregunta inventada"}
ESTADOS = {"respuesta": "contestó", "sin_resultados": "se abstuvo, no inventó nada", "error": "error del motor"}


def registrar(sub) -> None:
    p = sub.add_parser("examen", help="Prueba el motor local con preguntas de la memoria, sobre una copia")
    p.add_argument("--carpeta", default=".")
    p.add_argument("--json", action="store_true")


def ejecutar(args) -> None:
    carpeta = Path(args.carpeta).resolve()
    if not (carpeta / "memoria").is_dir():
        print(f"No hay memoria/ en {carpeta}", file=sys.stderr)
        sys.exit(2)
    with tempfile.TemporaryDirectory(prefix="certeza-examen-", ignore_cleanup_errors=True) as tmp:
        res = examinar(carpeta, Path(tmp))
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        print(_texto(res), end="")
    sys.exit(0 if res["ok"] else 1)


def _sin_enlaces(directorio: str, nombres: list[str]) -> list[str]:
    """Los enlaces de la memoria no se copian: podrian apuntar a un archivo privado de fuera."""
    return [n for n in nombres if os.path.islink(os.path.join(directorio, n))]


def _preguntas(decisiones: list[dict]) -> list[dict]:
    vigentes = [d for d in decisiones if d.get("status") == "active" and d.get("title")][:MAX_VIGENTES]
    sustituidas = [d for d in decisiones
                   if d.get("status") != "active" and d.get("superseded_by") and d.get("title")][:MAX_SUSTITUIDAS]
    out = [{"tipo": "vigente", "pregunta": d["title"], "id": d["id"], "sucesora": ""} for d in vigentes]
    out += [{"tipo": "sustituida", "pregunta": d["title"], "id": d["id"], "sucesora": d["superseded_by"]}
            for d in sustituidas]
    out.append({"tipo": "inventada", "pregunta": PREGUNTA_INVENTADA, "id": "", "sucesora": ""})
    return out


def _acierto(q: dict, consulta: dict) -> bool:
    ids = consulta["ids"]
    if q["tipo"] == "vigente":
        return consulta["estado"] == "respuesta" and q["id"] in ids
    if q["tipo"] == "sustituida":
        return q["id"] not in ids and q["sucesora"] in ids
    return consulta["estado"] == "sin_resultados"


def examinar(carpeta: Path, tmp: Path) -> dict:
    copia, casa = tmp / "proyecto", tmp / "casa"
    casa.mkdir()
    shutil.copytree(carpeta / "memoria", copia / "memoria", copy_function=shutil.copy, ignore=_sin_enlaces)
    preguntas = _preguntas(cargar_motor().load_decisions(copia))
    for q in preguntas:
        try:
            consulta = _consulta(copia, casa, q["pregunta"])
            q.update(estado=consulta["estado"], ok=_acierto(q, consulta))
        except RuntimeError:
            q.update(estado="error", ok=False)
    aciertos, total = sum(q["ok"] for q in preguntas), len(preguntas)
    return {"ok": aciertos == total, "aciertos": aciertos, "preguntas": total,
            "tasa": {"titulo": "Aciertos", "valor": round(100 * aciertos / total, 1), "unidad": "%",
                     "formula": "aciertos / preguntas * 100"},
            "modo": "lexico", "detalle": preguntas}


def _texto(res: dict) -> str:
    tasa = str(res["tasa"]["valor"]).replace(".", ",")
    lineas = [f"certeza examen: {res['aciertos']} de {res['preguntas']} preguntas bien ({tasa} %)",
              f"  Fórmula: {res['tasa']['formula']}",
              "Modo léxico, sin red ni modelos. Se contestó sobre una copia temporal: la memoria real no cambia.",
              ""]
    for n, q in enumerate(res["detalle"], 1):
        lineas += [f"{n}. {NOMBRES[q['tipo']]}: {'correcto' if q['ok'] else 'FALLO'}",
                   f"   Pregunta: {q['pregunta']}",
                   f"   Resultado: {ESTADOS.get(q['estado'], q['estado'])}"]
    return "\n".join(lineas) + "\n"
