"""`certeza salud`: panel de salud de la memoria del proyecto.

Solo lee: no escribe ni cambia nada. Cuenta lo que hay en memoria/ y da cada numero con su formula, para
poder comprobarlo a mano. Las reglas (nota vieja, cuarentena, limites) son las del motor: DIAS_CADUCA,
LIMITES y procedencia_confianza de `mem.py`.
"""
from __future__ import annotations

import datetime
import json
import sys
from pathlib import Path

from registro import cargar_motor

FORMULA_SALUD = ("media simple, en %, de los indicadores con dato: notas sin [REVISAR], notas con fuente, "
                 "notas con fecha confirmada, elementos sin cuarentena (decisiones + notas), y estado.md y "
                 "lecciones.md dentro de su límite (100 o 0). Un indicador sin dato no entra en la media")


def registrar(sub) -> None:
    p = sub.add_parser("salud", help="Panel de salud de la memoria: cada métrica con su fórmula")
    p.add_argument("--carpeta", default=".")
    p.add_argument("--json", action="store_true")


def ejecutar(args) -> None:
    carpeta = Path(args.carpeta).resolve()
    if not (carpeta / "memoria").is_dir():
        print(f"No hay memoria/ en {carpeta}", file=sys.stderr)
        sys.exit(2)
    res = calcular(carpeta)
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        print(_texto(res), end="")


def _pct(parte: int, total: int):
    return round(100 * parte / total, 1) if total else None


def _met(titulo: str, valor, formula: str, unidad: str = "", **extra) -> dict:
    return {"titulo": titulo, "valor": valor, "formula": formula, "unidad": unidad, **extra}


def _fecha(valor: str):
    try:
        return datetime.date.fromisoformat(valor)
    except ValueError:
        return None


def _notas(mem: Path, m, hoy: datetime.date) -> list[dict]:
    dir_notas = mem / "notas"
    if not dir_notas.is_dir():
        return []
    out = []
    for p in sorted(dir_notas.glob("*.md")):
        if p.name == "MEMORY.md" or p.is_symlink() or not p.is_file():
            continue
        meta, _ = m.parse_frontmatter(m.read_text(p))
        confirmada = _fecha(str(meta.get("confirmada") or "").strip())
        fecha = confirmada or datetime.date.fromtimestamp(p.stat().st_mtime)
        out.append({
            "revisar": (hoy - fecha).days > m.DIAS_CADUCA,
            "con_fuente": bool(str(meta.get("fuente") or "").strip()),
            "confirmada": confirmada is not None,
            "cuarentena": m.procedencia_confianza(meta.get("confianza")) == "cuarentena",
        })
    return out


def _tamano(ruta: Path, limite: int) -> dict:
    bytes_ = ruta.stat().st_size if ruta.is_file() else None
    dentro = None if bytes_ is None else bytes_ <= limite
    return _met(f"{ruta.name} (tamaño)", bytes_, "valor = bytes del archivo; porcentaje = bytes / límite * 100",
                "bytes",
                limite=limite, porcentaje=None if bytes_ is None else _pct(bytes_, limite), dentro_limite=dentro)


def calcular(carpeta: Path) -> dict:
    m = cargar_motor()
    mem = carpeta / "memoria"
    decisiones = m.load_decisions(carpeta)
    notas = _notas(mem, m, datetime.date.today())

    n, dec = len(notas), len(decisiones)
    vigentes = sum(d.get("status") == "active" for d in decisiones)
    sustituidas = sum(d.get("status") != "active" and bool(d.get("superseded_by")) for d in decisiones)
    anuladas = dec - vigentes - sustituidas
    q_dec = sum(m.procedencia_confianza(d.get("confianza")) == "cuarentena" for d in decisiones)
    q_notas = sum(x["cuarentena"] for x in notas)
    revisar = sum(x["revisar"] for x in notas)
    con_fuente = sum(x["con_fuente"] for x in notas)
    con_fecha = sum(x["confirmada"] for x in notas)
    elementos = dec + n
    q_total = q_dec + q_notas

    estado = _tamano(mem / "estado.md", m.LIMITES["memoria/estado*.md"])
    lecciones = _tamano(mem / "lecciones.md", m.LIMITES["memoria/lecciones.md"])
    metricas = {
        "notas": _met("Notas", n, "archivos .md de memoria/notas, sin MEMORY.md"),
        "decisiones": _met("Decisiones", dec, "registros de memoria/decisiones.jsonl"),
        "decisiones_vigentes": _met("Decisiones vigentes", vigentes,
                                    "decisiones con estado active (ni sustituidas ni anuladas)"),
        "decisiones_sustituidas": _met("Decisiones sustituidas", sustituidas,
                                       "decisiones con una decisión posterior que las sustituye"),
        "decisiones_anuladas": _met("Decisiones anuladas", anuladas,
                                    "decisiones anuladas sin decisión que las sustituya"),
        "proporcion_vigentes": _met("Proporción de vigentes", _pct(vigentes, dec),
                                    "vigentes / total_decisiones * 100", "%",
                                    numerador=vigentes, denominador=dec),
        "cuarentena": _met("Elementos en cuarentena", q_total,
                           "decisiones con confianza cuarentena + notas con confianza cuarentena"),
        "notas_revisar": _met("Notas [REVISAR]", revisar,
                              f"notas cuya fecha confirmada (o de modificación, si no la tienen) es de hace "
                              f"más de {m.DIAS_CADUCA} días"),
        "notas_con_fuente": _met("Notas con fuente", _pct(con_fuente, n),
                                 "notas con fuente: / notas * 100", "%", numerador=con_fuente, denominador=n),
        "notas_confirmadas": _met("Notas con fecha confirmada", _pct(con_fecha, n),
                                  "notas con confirmada: válida / notas * 100", "%",
                                  numerador=con_fecha, denominador=n),
        "estado": estado,
        "lecciones": lecciones,
    }
    indicadores = {
        "notas_sin_revisar": _pct(n - revisar, n),
        "notas_con_fuente": metricas["notas_con_fuente"]["valor"],
        "notas_confirmadas": metricas["notas_confirmadas"]["valor"],
        "sin_cuarentena": _pct(elementos - q_total, elementos),
        "estado_en_limite": None if estado["dentro_limite"] is None else (100.0 if estado["dentro_limite"] else 0.0),
        "lecciones_en_limite": (None if lecciones["dentro_limite"] is None
                                else (100.0 if lecciones["dentro_limite"] else 0.0)),
    }
    datos = [v for v in indicadores.values() if v is not None]
    salud = round(sum(datos) / len(datos), 1) if datos else None
    return {"proyecto": carpeta.name, "metricas": metricas,
            "salud": {"titulo": "Salud global", "valor": salud, "unidad": "%", "formula": FORMULA_SALUD,
                      "indicadores": indicadores}}


def _fmt(valor) -> str:
    if valor is None:
        return "sin dato"
    if isinstance(valor, float):
        return f"{valor:.1f}".replace(".", ",")
    return str(valor)


def _linea(met: dict) -> str:
    if "limite" in met:
        if met["valor"] is None:
            return f"{met['titulo']}: el archivo no existe"
        return (f"{met['titulo']}: {met['valor']} de {met['limite']} bytes ({_fmt(met['porcentaje'])} %), "
                f"{'dentro' if met['dentro_limite'] else 'fuera'} del límite")
    sufijo = f" {met['unidad']}" if met["unidad"] and met["valor"] is not None else ""
    return f"{met['titulo']}: {_fmt(met['valor'])}{sufijo}"


def _texto(res: dict) -> str:
    s = res["salud"]
    lineas = [f"Salud de la memoria de {res['proyecto']}", "",
              f"Salud global: {_fmt(s['valor'])}{' %' if s['valor'] is not None else ''}",
              f"  Fórmula: {s['formula']}", ""]
    for met in res["metricas"].values():
        lineas += [_linea(met), f"  Fórmula: {met['formula']}"]
    return "\n".join(lineas) + "\n"
