"""`aplicar` y `deshacer`: escritura determinista e idempotente de los hechos validados.

- Registro de hechos: memoria/ingesta/hechos.jsonl (git y nube cifrada; no se indexa). Cada afirmacion lleva
  dos fechas: `desde` (cuando empieza a valer) y la de sus mensajes (cuando se dijo).
- Vista: una nota por tema en memoria/notas/<tema>.md con lo vigente (una seccion por dato, con su `Responde a:`)
  y, si el dato cambio, su historial en <tema>-historico.md (no caduca y deja el valor viejo fuera de la nota
  vigente). Las notas se regeneran enteras desde el registro: repetir da los mismos bytes.
- La sustitucion la decide la fecha, no el orden de llegada: un export antiguo ingerido despues no resucita el
  valor viejo. Dos valores distintos con la misma fecha se conservan los dos con [VERIFICA].
- Decisiones reales (tipo "decision"): `add_decision` con clave idempotente, fecha real y `supersedes` de la
  anterior; `deshacer` las anula con una linea `status: anulada` (nunca se edita decisiones.jsonl a mano).
- Cada lote aplicado guarda manifiesto y snapshot en memoria/.mem/ingesta/lotes/<lote>/ para deshacerlo entero.
- Una nota escrita a mano nunca se pisa: si una nota generada se edito a mano, la propuesta va a
  memoria/.mem/ingesta/conflictos/.
- Cada nota generada lleva en el encabezado `fuente_sha:` la huella de sus fuentes (ver verificacion.py): si una
  fuente cambia despues, `consolidar` y `lint` la avisan con [REVISAR] sin tocarla.
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
from datetime import date
from pathlib import Path

from . import IngestaError, dir_ingesta, escribir_bytes, escribir_json, huella, leer_json, slug
from .lotes import cargar_entrada, dir_lotes
from .validar import norm_valor, preguntas_del_chat, responde_a, validar_hecho, RESPONDE_A_MAX
from .verificacion import con_fuente_sha, items_fuentes

GENERADA = "certeza-ingerir"
# Donde va el historial de un dato que cambio: True = seccion de la misma nota; False = nota aparte
# <tema>-historico.md. A/B en benchmark_ingesta (2026-12-10, lexico, oraculo): en la misma nota el acierto vigente
# pasa de 52 % a 74 % (dev) y de 54 % a 65 % (test), y el valor prohibido de 13 a 2 y de 5 a 0. La nota aparte no
# caduca y ganaba a la vigente, que sale [REVISAR] cuando el chat es antiguo.
HISTORIAL_EN_NOTA = True
REGISTRO_REL = "memoria/ingesta/hechos.jsonl"
MEMORY_REL = "memoria/notas/MEMORY.md"


def _motor():
    import registro

    return registro.cargar_motor()


def _sha(data: bytes | None) -> str | None:
    return None if data is None else hashlib.sha256(data).hexdigest()


def _leer(root: Path, rel: str) -> bytes | None:
    p = root / rel
    return p.read_bytes() if p.is_file() else None


# --------------------------------------------------------------------------- registro de hechos
def clave_hecho(h: dict) -> str:
    sub = f"{h.get('entidad', '')} {h.get('atributo', '')}".strip()
    return f"{slug(h['tema'])}/{slug(sub) if sub else slug(h['tema'])}"


def id_hecho(h: dict) -> str:
    return "h-" + huella(f"{clave_hecho(h)}|{norm_valor(h['valor'])}|{h['desde']}|{bool(h.get('retirada'))}")


def cargar_registro(root: Path) -> list[dict]:
    p = root / REGISTRO_REL
    if not p.is_file():
        return []
    out = []
    for linea in p.read_text(encoding="utf-8-sig").split("\n"):
        if linea.strip():
            out.append(json.loads(linea))
    return out


def bytes_registro(hechos: list[dict]) -> bytes | None:
    if not hechos:
        return None
    orden = sorted(hechos, key=lambda c: (c["clave"], c["desde"], c["id"]))
    return "".join(json.dumps(c, ensure_ascii=False, sort_keys=True) + "\n" for c in orden).encode("utf-8")


# --------------------------------------------------------------------------- resolucion temporal
def resolver(afirmaciones: list[dict]) -> dict:
    """Vigencia por fecha. Devuelve {vigentes, historial, conflicto, retirado}."""
    retiradas = [c for c in afirmaciones if c.get("retirada")]
    activos = [c for c in afirmaciones if not c.get("retirada")]
    anuladas: dict[str, str] = {}
    for r in retiradas:
        nv = norm_valor(r["valor"])
        for c in activos:
            if norm_valor(c["valor"]) == nv and c["desde"] <= r["desde"]:
                anuladas[c["id"]] = r["desde"]
    vivos = sorted((c for c in activos if c["id"] not in anuladas), key=lambda c: (c["desde"], c["id"]))
    historial = []
    for c in sorted(activos, key=lambda c: (c["desde"], c["id"])):
        if historial and norm_valor(historial[-1][0]["valor"]) == norm_valor(c["valor"]) \
                and historial[-1][1] == anuladas.get(c["id"], ""):
            continue
        historial.append((c, anuladas.get(c["id"], "")))
    if not vivos:
        return {"vigentes": [], "historial": historial, "conflicto": False,
                "retirado": max((r["desde"] for r in retiradas), default="")}
    ultimo = vivos[-1]["desde"]
    vigentes, vistos = [], set()
    for c in vivos:
        if c["desde"] == ultimo and norm_valor(c["valor"]) not in vistos:
            vistos.add(norm_valor(c["valor"]))
            vigentes.append(c)
    return {"vigentes": vigentes, "historial": historial, "conflicto": len(vigentes) > 1, "retirado": ""}


# --------------------------------------------------------------------------- vista en notas
def _titulo(c: dict) -> str:
    if c.get("entidad") and c.get("atributo"):
        t = f"{c['entidad']}: {c['atributo']}"
    else:
        t = c.get("entidad") or c.get("atributo") or c["tema"]
    return t[:1].upper() + t[1:]


def _linea(t: str) -> str:
    return re.sub(r"^#+\s*", "", re.sub(r"\s+", " ", t or "")).strip()


_MESES = ("enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre",
          "noviembre", "diciembre")


def _meses(desde: str, hasta: str) -> str:
    """Meses del tramo en palabras ("enero, febrero, marzo de 2026"): el motor exige que el pasaje nombre el mes
    por el que se pregunta ("que tarifa habia en marzo"). Tramos largos o abiertos: solo los extremos."""
    y0, m0 = int(desde[:4]), int(desde[5:7])
    if not hasta:
        return f"desde {_MESES[m0 - 1]} de {y0}"
    y1, m1 = int(hasta[:4]), int(hasta[5:7])
    n = (y1 - y0) * 12 + (m1 - m0) + 1
    if n > 12:
        return f"de {_MESES[m0 - 1]} de {y0} a {_MESES[m1 - 1]} de {y1}"
    partes, y, m = [], y0, m0
    for _ in range(n):
        partes.append(_MESES[m - 1] if y == y1 else f"{_MESES[m - 1]} de {y}")
        m += 1
        if m > 12:
            y, m = y + 1, 1
    return ", ".join(partes) + f" de {y1}"


def _cabecera(claims: list[dict]) -> str:
    fuentes = sorted({c["fuente"] for c in claims})
    conf = max(c["fecha_msgs"] for c in claims)
    return f"---\nconfirmada: {conf}\nfuente: ingesta {', '.join(fuentes)}\ngenerada: {GENERADA}\n---\n"


def render_tema(claims: list[dict]) -> tuple[str | None, str | None]:
    """(nota vigente, nota historica o None) de un tema; None si no queda nada."""
    if not claims:
        return None, None
    por_clave: dict[str, list[dict]] = {}
    for c in claims:
        por_clave.setdefault(c["clave"], []).append(c)
    tema = sorted(claims, key=lambda c: (c["desde"], c["id"]))[0]["tema"]
    secciones, hist_secciones = [], []
    for clave in sorted(por_clave, key=lambda k: (_titulo(por_clave[k][0]).lower(), k)):
        grupo = por_clave[clave]
        r = resolver(grupo)
        titulo = _titulo(sorted(grupo, key=lambda c: (c["desde"], c["id"]))[-1])
        lineas = [f"## {titulo}"]
        if r["conflicto"]:
            lineas.append(f"[VERIFICA] Hay {len(r['vigentes'])} valores distintos con la misma fecha "
                          f"({r['vigentes'][0]['desde']}):")
            lineas += [f"- {_linea(c['texto'])}" for c in r["vigentes"]]
        elif r["vigentes"]:
            c = r["vigentes"][0]
            lineas.append(_linea(c["texto"]))
            lineas.append(f"- Vigente desde {c['desde']}.")
        else:
            lineas.append(f"Sin valor vigente: se anulo el {r['retirado']}.")
        ras = []
        for c in r["vigentes"]:
            if c.get("responde_a"):
                ras += c["responde_a"].split(" | ")
        ra = responde_a(ras, [], RESPONDE_A_MAX)
        if ra:
            lineas.append(f"Responde a: {ra}")
        refs = r["vigentes"] or [h for h, _ in r["historial"][-1:]]
        if refs:
            fechas = sorted({c["fecha_msgs"] for c in refs})
            lineas.append(f"- Fuente: {', '.join(sorted({c['fuente'] for c in refs}))} ({', '.join(fechas)}).")
        secciones.append("\n".join(lineas))
        if len(r["historial"]) > 1 or any(a for _, a in r["historial"]):
            # Solo fecha y valor: la frase completa ya esta en la seccion vigente, y repetirla aqui hacia que el
            # historial ganara a lo vigente en preguntas normales (valor antiguo en la respuesta).
            hl = [f"## Historial de cambios: {titulo}"]
            hist = r["historial"]
            for i, (c, anulada) in enumerate(hist):
                hasta = anulada or next((h["desde"] for h, a in hist[i + 1:] if h["desde"] > c["desde"]), "")
                extra = f" (anulado el {anulada})" if anulada else ""
                hl.append(f"- {c['desde']}{' a ' + hasta if hasta else ' en adelante'} ({_meses(c['desde'], hasta)}): "
                          f"{_linea(c['valor'])}{extra}.")
            hist_secciones.append("\n".join(hl))
    titulo_nota = f"{_linea(tema)[:1].upper()}{_linea(tema)[1:]}"
    if HISTORIAL_EN_NOTA:
        nota = f"{_cabecera(claims)}# {titulo_nota}\n\n" + "\n\n".join(secciones + hist_secciones) + "\n"
        return nota, None
    nota = f"{_cabecera(claims)}# {titulo_nota}\n\n" + "\n\n".join(secciones) + "\n"
    hist = None
    if hist_secciones:
        hist = (f"{_cabecera(claims)}# Historial de {_linea(tema)}\n\n" + "\n\n".join(hist_secciones) + "\n")
    return nota, hist


def _es_generada(data: bytes | None) -> bool:
    return data is not None and f"\ngenerada: {GENERADA}\n".encode("utf-8") in data[:600]


class _Vista:
    """Estado de las notas generadas: memoria/.mem/ingesta/notas.json = {temas: slug -> archivo, huellas: rel -> sha}."""

    def __init__(self, root: Path):
        self.root = root
        self.path = dir_ingesta(root) / "notas.json"
        d = leer_json(self.path, {}) or {}
        self.temas: dict[str, str] = d.get("temas", {})
        self.huellas: dict[str, str] = d.get("huellas", {})

    def guardar(self) -> None:
        escribir_json(self.path, {"temas": self.temas, "huellas": self.huellas})

    def archivo(self, tema_slug: str) -> str:
        if tema_slug in self.temas:
            return self.temas[tema_slug]
        nombre = f"{tema_slug}.md"
        actual = _leer(self.root, f"memoria/notas/{nombre}")
        if (actual is not None and not _es_generada(actual)) or nombre == "MEMORY.md":
            nombre = f"{tema_slug}-ingesta.md"
        self.temas[tema_slug] = nombre
        return nombre

    @staticmethod
    def historico(nombre: str) -> str:
        return nombre[:-3] + "-historico.md"


def confianza_ingesta(confianza: str = "") -> str:
    """Con que confianza entra lo que escribe la ingesta: contenido externo (correos, chats, sesiones), asi que
    `cuarentena` por defecto (M3), sin depender de `confianza_agente`, que un config compartido podria quitar. Solo
    `confianza="verificada"`, pedido expresamente en un contexto de confianza, lo deja como verificado: vacio,
    como siempre ha guardado el motor lo verificado."""
    return "" if str(confianza or "").strip().lower() == "verificada" else "cuarentena"


def _con_confianza(texto: str | None, confianza: str) -> str | None:
    """Anade `confianza:` al encabezado de una nota generada (solo si es cuarentena: si falta, es verificada)."""
    if not texto or confianza != "cuarentena" or not texto.startswith("---\n"):
        return texto
    return f"---\nconfianza: {confianza}\n" + texto[4:]


def planificar_temas(root: Path, registro: list[dict], temas: set[str], vista: _Vista,
                     confianza: str = "") -> dict[str, bytes | None]:
    plan: dict[str, bytes | None] = {}
    confianza = confianza_ingesta(confianza)
    for t in sorted(temas):
        claims = [c for c in registro if slug(c["tema"]) == t]
        nombre = vista.archivo(t)
        items = items_fuentes(root, {c["fuente"] for c in claims})
        nota, hist = (con_fuente_sha(_con_confianza(x, confianza), items) for x in render_tema(claims))
        for rel, texto in ((f"memoria/notas/{nombre}", nota), (f"memoria/notas/{vista.historico(nombre)}", hist)):
            actual = _leer(root, rel)
            if actual is not None and not _es_generada(actual) and rel not in vista.huellas:
                continue  # escrita a mano con ese nombre: nunca se pisa ni se borra
            plan[rel] = texto.encode("utf-8") if texto else None
    return plan


def _memory_lineas(root: Path, plan: dict[str, bytes | None], registro: list[dict]) -> list[str]:
    actual = (_leer(root, MEMORY_REL) or b"").decode("utf-8", "replace")
    out = []
    for rel, data in sorted(plan.items()):
        if data is None or not rel.startswith("memoria/notas/") or rel == MEMORY_REL or not _es_generada(data):
            continue
        nombre = rel.rsplit("/", 1)[1]
        if f"({nombre})" in actual:
            continue
        titulo = data.decode("utf-8").split("\n# ", 1)[1].split("\n", 1)[0].strip()
        out.append(f"- [{titulo}]({nombre}) — generada por certeza ingerir")
    return out


# --------------------------------------------------------------------------- aplicar
def _cargar_resultado(root: Path, objetivo: str) -> tuple[dict, str]:
    p = Path(objetivo)
    try:
        if p.suffix.lower() == ".json" and p.is_file():
            datos = json.loads(p.read_text(encoding="utf-8-sig"))
        else:
            datos = leer_json(dir_lotes(root) / objetivo / "resultado.json")
            if datos is None:
                raise IngestaError(f"No hay resultado para {objetivo}: el agente debe escribir "
                                   f"memoria/.mem/ingesta/lotes/{objetivo}/resultado.json o pasa la ruta del JSON")
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise IngestaError(f"El resultado de {objetivo} no es JSON valido: {exc}") from None
    if not isinstance(datos, dict) or not isinstance(datos.get("lote"), str):
        raise IngestaError("El resultado debe ser un objeto JSON con 'lote' y 'hechos'")
    if not isinstance(datos.get("hechos", []), list):
        raise IngestaError("'hechos' debe ser una lista")
    confirmar, fusionar = datos.get("confirmar", []), datos.get("fusionar", [])
    if not isinstance(confirmar, list) or not all(isinstance(x, str) for x in confirmar):
        raise IngestaError("'confirmar' debe ser una lista de nombres de nota")
    if not isinstance(fusionar, list) or not all(
            isinstance(f, dict) and isinstance(f.get("conservar"), str) and isinstance(f.get("sustituye"), list)
            and all(isinstance(x, str) for x in f["sustituye"]) for f in fusionar):
        raise IngestaError("'fusionar' debe ser una lista de {\"conservar\": nota, \"sustituye\": [notas]}")
    return datos, datos["lote"]


def _huella_resultado(res: dict) -> str:
    return huella(json.dumps(res, ensure_ascii=False, sort_keys=True), 32)


def _confirmada(data: bytes, hoy: str) -> bytes:
    t = data.decode("utf-8-sig")
    if re.search(r"(?m)^confirmada:\s*.*$", t):
        t = re.sub(r"(?m)^confirmada:\s*.*$", f"confirmada: {hoy}", t, count=1)
    elif t.startswith("---"):
        t = t.replace("---", f"---\nconfirmada: {hoy}", 1)
    else:
        t = f"---\nconfirmada: {hoy}\n---\n\n" + t
    return t.encode("utf-8")


def _sustituye(data: bytes, viejas: list[str]) -> bytes:
    t = data.decode("utf-8-sig")
    lineas = "".join(f"sustituye: [[{v[:-3] if v.endswith('.md') else v}]]\n" for v in viejas
                     if f"[[{v[:-3] if v.endswith('.md') else v}]]" not in t)
    if not lineas:
        return data
    if t.startswith("---\n"):
        t = "---\n" + lineas + t[4:]
    else:
        t = "---\n" + lineas + "---\n\n" + t
    return t.encode("utf-8")


def _consolidar_extras(root: Path, res: dict, entrada: dict, hoy: str, rechazos: list,
                       base: dict[str, bytes | None]) -> dict[str, bytes]:
    """confirmar/fusionar sobre lo que el lote ya va a escribir (`base`) o, si no, sobre el disco."""
    plan: dict[str, bytes] = {k: v for k, v in base.items() if v is not None}
    if entrada.get("tipo") != "consolidar":
        if res.get("confirmar") or res.get("fusionar"):
            rechazos.append({"indice": -1, "motivo": "confirmar/fusionar solo valen en lotes de consolidar"})
        return plan
    citables = {m["id"][5:] for m in entrada.get("mensajes", []) if m["id"].startswith("nota:")}
    pares = {frozenset((d["a"], d["b"])) for d in entrada.get("duplicados", [])}
    for n in res.get("confirmar") or []:
        rel = f"memoria/notas/{n}"
        data = _leer(root, rel)
        if n not in citables or data is None:
            rechazos.append({"indice": -1, "motivo": f"confirmar: {n} no esta en el lote"})
            continue
        plan[rel] = _confirmada(plan.get(rel, data), hoy)
    for f in res.get("fusionar") or []:
        conservar = f["conservar"]
        viejas = list(f["sustituye"])
        if not viejas or any(frozenset((conservar, v)) not in pares for v in viejas):
            rechazos.append({"indice": -1, "motivo": f"fusionar: {conservar} con {viejas} no es un duplicado del lote"})
            continue
        rel = f"memoria/notas/{conservar}"
        data = _leer(root, rel)
        if data is None:
            rechazos.append({"indice": -1, "motivo": f"fusionar: no existe {conservar}"})
            continue
        plan[rel] = _sustituye(plan.get(rel, data), viejas)
    return {k: v for k, v in plan.items() if base.get(k) != v}


def aplicar(root: Path, objetivo: str, dry_run: bool = False, hoy: str = "", confianza: str = "") -> dict:
    """Valida y escribe el resultado de un lote. Un candado comun evita que dos `aplicar` o `deshacer` a la vez
    (subagentes en paralelo) pierdan cambios del registro de hechos. Lo escrito entra en cuarentena salvo
    `confianza="verificada"` (ver confianza_ingesta)."""
    root = Path(root).resolve()
    with _motor().lock_for(root, "ingesta", timeout=120.0):
        return _aplicar(root, objetivo, dry_run, hoy, confianza)


def _aplicar(root: Path, objetivo: str, dry_run: bool, hoy: str, confianza: str = "") -> dict:
    hoy = hoy or date.today().isoformat()
    res, lote_id = _cargar_resultado(root, objetivo)
    entrada = cargar_entrada(root, lote_id)
    dlote = dir_lotes(root) / lote_id
    h_res = _huella_resultado(res)
    man_previo = leer_json(dlote / "manifiesto.json")
    if man_previo:
        if man_previo.get("huella_resultado") == h_res:
            return {"lote": lote_id, "ya_aplicado": True, "archivos": [], "decisiones": [], "nuevos": 0,
                    "rechazos": man_previo.get("rechazos", []), "conflictos": []}
        raise IngestaError(f"El lote {lote_id} ya se aplico con otro resultado: deshazlo antes "
                           f"(certeza ingerir deshacer {lote_id})")

    orden = sorted(entrada.get("contexto", []) + entrada.get("mensajes", []), key=lambda m: (m["fecha"], m["id"]))
    msgs = {m["id"]: m for m in orden}
    validos, rechazos = [], []
    for i, h in enumerate(res.get("hechos") or []):
        v, motivo = validar_hecho(h, msgs, entrada.get("politica"))
        if v is None:
            rechazos.append({"indice": i, "motivo": motivo, "tema": str((h or {}).get("tema", ""))[:80]
                             if isinstance(h, dict) else ""})
            continue
        v["responde_a"] = responde_a(preguntas_del_chat(v["msgs"], orden), v["preguntas"])
        validos.append(v)

    registro = cargar_registro(root)
    por_id = {c["id"]: c for c in registro}
    temas: set[str] = set()
    nuevos, tocados = 0, []
    for v in validos:
        c = {k: v[k] for k in ("tema", "entidad", "atributo", "valor", "texto", "tipo", "desde", "retirada", "msgs",
                               "fecha_msgs", "responde_a")}
        c["clave"] = clave_hecho(c)
        c["id"] = id_hecho(c)
        c["fuente"] = entrada.get("fuente", "")
        if c["id"] in por_id:
            previo = por_id[c["id"]]
            if lote_id not in previo["lotes"]:
                previo["lotes"] = sorted(previo["lotes"] + [lote_id])
                tocados.append(c["id"])
            continue
        c["lotes"] = [lote_id]
        c["decision"] = ""
        por_id[c["id"]] = c
        registro.append(c)
        temas.add(slug(c["tema"]))
        nuevos += 1
        tocados.append(c["id"])

    vista = _Vista(root)
    plan: dict[str, bytes | None] = planificar_temas(root, registro, temas, vista, confianza)
    plan.update(_consolidar_extras(root, res, entrada, hoy, rechazos, plan))

    # Decisiones (solo datos tipo "decision"): una cadena por fecha. Cada valor nuevo posterior a la ultima decision
    # la sustituye; lo que llega con fecha anterior solo va al historial; un valor retirado anula su decision (y la
    # anterior vuelve a quedar vigente).
    dec_plan = []
    nuevas_ids = {i for i in tocados if por_id[i]["lotes"] == [lote_id]}
    claves = sorted({por_id[i]["clave"] for i in nuevas_ids})
    estado_dec = {}
    if claves:
        estado_dec = {d["id"]: str(d.get("status", "")).lower() for d in _motor().read_decisions_raw(root)[0]}
    for clave in claves:
        grupo = [c for c in registro if c["clave"] == clave]
        r = resolver(grupo)
        for c, anulada in r["historial"]:
            if anulada and c.get("decision") and estado_dec.get(c["decision"]) != "anulada":
                dec_plan.append(("anular", c, None))
        anuladas_ids = {c["id"] for c, anulada in r["historial"] if anulada}
        cadena = [c for c, anulada in r["historial"] if not anulada and c["tipo"] == "decision"]
        if r["conflicto"]:
            cadena = [c for c in cadena if c["desde"] < r["vigentes"][0]["desde"]]
        hechas = [c for c in grupo if c.get("decision") and c["id"] not in anuladas_ids
                  and estado_dec.get(c["decision"]) != "anulada"]
        corte = max((c["desde"] for c in hechas), default="")
        previo = max(hechas, key=lambda c: (c["desde"], c["id"])) if hechas else None
        for c in cadena:
            if c["desde"] <= corte or c["id"] not in nuevas_ids or c.get("decision"):
                continue
            dec_plan.append(("crear", c, previo))
            previo = c

    # Notas generadas editadas a mano: no se pisan.
    conflictos = []
    for rel in list(plan):
        actual = _leer(root, rel)
        if actual is not None and rel in vista.huellas and _sha(actual) != vista.huellas[rel]:
            conflictos.append(rel)
            if not dry_run and plan[rel] is not None:
                escribir_bytes(dir_ingesta(root) / "conflictos" / rel.rsplit("/", 1)[1], plan[rel])
            del plan[rel]
    lineas_memory = _memory_lineas(root, plan, registro)
    if lineas_memory and (root / MEMORY_REL).is_file():
        base = _leer(root, MEMORY_REL).decode("utf-8")
        plan[MEMORY_REL] = (base.rstrip("\n") + "\n" + "\n".join(lineas_memory) + "\n").encode("utf-8")
    else:
        lineas_memory = []
    plan = {rel: data for rel, data in plan.items() if data != _leer(root, rel)}

    informe = {"lote": lote_id, "ya_aplicado": False, "validos": len(validos), "nuevos": nuevos,
               "rechazos": rechazos, "archivos": sorted(plan), "conflictos": conflictos,
               "decisiones": [f"{op}: {c['tema']} -> {c['valor']}" for op, c, _ in dec_plan], "dry_run": dry_run}
    if dry_run:
        return informe

    m = _motor()
    snap = dlote / "snapshot"
    estado_snap = leer_json(dlote / "snapshot.json", {}) or {}
    rels_registro = [REGISTRO_REL]
    for rel in sorted(set(plan) | set(rels_registro)):
        if rel in estado_snap:
            continue  # reanudacion: se conserva la imagen previa original
        data = _leer(root, rel)
        estado_snap[rel] = data is not None
        if data is not None:
            escribir_bytes(snap / rel, data)
    escribir_json(dlote / "snapshot.json", estado_snap)

    with m.lock_for(root, "datos"):
        for rel, data in sorted(plan.items()):
            p = root / rel
            if data is None:
                if p.is_file():
                    p.unlink()
                vista.huellas.pop(rel, None)
            else:
                escribir_bytes(p, data)
                if _es_generada(data):
                    vista.huellas[rel] = _sha(data)

    # Progreso de decisiones en disco: si el proceso se corta, el reintento sabe que ya las creo o anulo este lote.
    progreso_p = dlote / "progreso.json"
    progreso = leer_json(progreso_p, {}) or {}
    creadas, anuladas = list(progreso.get("creadas", [])), list(progreso.get("anuladas", []))

    def anota() -> None:
        escribir_json(progreso_p, {"creadas": creadas, "anuladas": anuladas})

    confianza_dec = confianza_ingesta(confianza)
    for op, c, previo in dec_plan:
        anterior = (previo or {}).get("decision", "") if op == "crear" else ""
        if op == "anular":
            anuladas += m.anular_decisiones(root, [c["decision"]], f"retirada en {c['fuente']} ({lote_id})",
                                            reindex=False)
            anota()
            continue
        titulo = f"{_linea(c['tema'])}: {_titulo(c)}" if (c.get("entidad") or c.get("atributo")) else _linea(c["tema"])
        why = f"Acordado en {c['fuente']} el {c['desde']} (mensajes del {c['fecha_msgs']})."
        clave = f"ingerir|{c['id']}"
        for intento in range(10):
            op_key = clave if intento == 0 else f"{clave}|r{intento}"
            try:
                rec = m.add_decision(root, titulo[:120], _linea(c["texto"]), why=why, responde_a=c.get("responde_a", ""),
                                     supersedes=anterior, clave=op_key, semilla=op_key, fecha=c["desde"],
                                     reindex=False, procedencia={"canal": "ingesta"}, confianza=confianza_dec)
            except m.ClaveEnConflicto:
                continue  # la clave ya se uso con otro contenido (p. ej. otra cadena tras deshacer): otra clave
            except m.DecisionError as exc:
                if anterior and "vigente" in str(exc):
                    # Alguien sustituyo la anterior a mano: se encadena a la vigente de esa cadena, nunca suelta.
                    por_id_dec = {d["id"]: d for d in m.load_decisions(root)}
                    cur, vistos = anterior, set()
                    while cur in por_id_dec and por_id_dec[cur]["status"] == "overturned" \
                            and por_id_dec[cur].get("superseded_by") and cur not in vistos:
                        vistos.add(cur)
                        cur = por_id_dec[cur]["superseded_by"]
                    nuevo = cur if por_id_dec.get(cur, {}).get("status") == "active" else ""
                    if nuevo == anterior:
                        raise
                    anterior = nuevo
                    continue
                raise
            estado = {d["id"]: d["status"] for d in m.load_decisions(root)}
            if estado.get(rec["id"]) == "active":
                break
        c["decision"] = rec["id"]
        if not rec.get("reutilizada") and rec["id"] not in creadas:
            creadas.append(rec["id"])
            anota()

    reg_bytes = bytes_registro(registro)
    if reg_bytes != _leer(root, REGISTRO_REL):
        escribir_bytes(root / REGISTRO_REL, reg_bytes or b"")
    despues = {rel: _sha(_leer(root, rel)) for rel in estado_snap}
    vista.guardar()
    escribir_json(dlote / "resultado.json", res)  # lo aplicado queda junto al lote
    manifiesto = {"lote": lote_id, "aplicado": hoy, "huella_resultado": h_res, "existian": estado_snap,
                  "despues": despues, "memory_lineas": lineas_memory, "decisiones_creadas": creadas,
                  "decisiones_anuladas": anuladas, "hechos": sorted(tocados), "rechazos": rechazos}
    escribir_json(dlote / "manifiesto.json", manifiesto)
    if progreso_p.is_file():
        progreso_p.unlink()
    if rechazos:
        with open(dir_ingesta(root) / "rechazos.jsonl", "a", encoding="utf-8") as fh:
            for r in rechazos:
                fh.write(json.dumps(dict(r, lote=lote_id, fecha=hoy), ensure_ascii=False) + "\n")
    m.build_index(root)
    informe["decisiones_creadas"] = creadas
    informe["decisiones_anuladas"] = anuladas
    return informe


# --------------------------------------------------------------------------- deshacer
def deshacer(root: Path, lote_id: str) -> dict:
    root = Path(root).resolve()
    with _motor().lock_for(root, "ingesta", timeout=120.0):
        return _deshacer(root, lote_id)


def _deshacer(root: Path, lote_id: str) -> dict:
    cargar_entrada(root, lote_id)  # valida el id (sin rutas) y que el lote exista
    dlote = dir_lotes(root) / lote_id
    man = leer_json(dlote / "manifiesto.json")
    if not man:
        raise IngestaError(f"El lote {lote_id} no esta aplicado (no hay manifiesto)")
    m = _motor()
    registro = cargar_registro(root)
    temas: set[str] = set()
    queda = []
    for c in registro:
        if lote_id in c.get("lotes", []):
            temas.add(slug(c["tema"]))
            c["lotes"] = [x for x in c["lotes"] if x != lote_id]
            if not c["lotes"]:
                continue
        queda.append(c)
    # Solo se anulan las decisiones de hechos que se quedan sin ningun lote (otro lote puede afirmar el mismo hecho),
    # y solo se reactivan las que este lote anulo si el hecho que las creo sigue en el registro (deshacer fuera de
    # orden no resucita la decision de un lote ya deshecho).
    vivas = {c["decision"] for c in queda if c.get("decision")}
    motivo = f"certeza ingerir deshacer {lote_id}"
    anuladas = m.anular_decisiones(root, [d for d in man.get("decisiones_creadas", []) if d not in vivas], motivo,
                                   reindex=False)
    reactivadas = m.anular_decisiones(root, [d for d in reversed(man.get("decisiones_anuladas", [])) if d in vivas],
                                      motivo, reindex=False, revertir=True)
    vista = _Vista(root)
    regenerado = planificar_temas(root, queda, temas, vista)
    restauradas, regeneradas, conflictos = [], [], []
    with m.lock_for(root, "datos"):
        for rel, existia in sorted(man.get("existian", {}).items()):
            if rel in (REGISTRO_REL, MEMORY_REL):
                continue
            p = root / rel
            actual = _leer(root, rel)
            intacta = _sha(actual) == man["despues"].get(rel)
            if rel in regenerado and (intacta or (actual is not None and vista.huellas.get(rel) == _sha(actual))):
                # Nota de un tema: se rehace desde el registro sin este lote (si otro lote sostiene el mismo hecho,
                # sigue; si no queda nada, vuelve a lo que habia: nada o la version generada anterior).
                data = regenerado[rel]
                if data is None:
                    if p.is_file():
                        p.unlink()
                    vista.huellas.pop(rel, None)
                else:
                    escribir_bytes(p, data)
                    vista.huellas[rel] = _sha(data)
                regeneradas.append(rel)
            elif intacta:
                if existia:
                    data = (dlote / "snapshot" / rel).read_bytes()
                    escribir_bytes(p, data)
                    if _es_generada(data):
                        vista.huellas[rel] = _sha(data)
                    else:
                        vista.huellas.pop(rel, None)
                elif p.is_file():
                    p.unlink()
                    vista.huellas.pop(rel, None)
                restauradas.append(rel)
            elif actual is not None or man["despues"].get(rel) is not None:
                conflictos.append(rel)
        actual = _leer(root, MEMORY_REL)
        if MEMORY_REL in man.get("existian", {}) and actual is not None:
            # Solo se quitan las lineas de notas que ya no existen; si se van todas y nadie toco el indice despues,
            # vuelve exactamente al de antes.
            quitar = [l for l in man.get("memory_lineas", [])
                      if not (root / "memoria" / "notas" / re.search(r"\]\(([^)]+)\)", l).group(1)).is_file()]
            if len(quitar) == len(man.get("memory_lineas", [])) and _sha(actual) == man["despues"].get(MEMORY_REL):
                data = (dlote / "snapshot" / MEMORY_REL).read_bytes()
                restauradas.append(MEMORY_REL)
            else:
                texto = actual.decode("utf-8")
                for linea in quitar:
                    texto = texto.replace(linea + "\n", "")
                data = texto.encode("utf-8")
                regeneradas.append(MEMORY_REL)
            if data != actual:
                escribir_bytes(root / MEMORY_REL, data)
    for t in temas:
        nombre = vista.temas.get(t)
        if nombre and not (root / "memoria" / "notas" / nombre).is_file() \
                and not any(slug(c["tema"]) == t for c in queda):
            del vista.temas[t]
    reg_bytes = bytes_registro(queda)
    if reg_bytes is None:
        if (root / REGISTRO_REL).is_file():
            (root / REGISTRO_REL).unlink()
    else:
        escribir_bytes(root / REGISTRO_REL, reg_bytes)
    vista.guardar()
    n = 1
    while (dlote / f"deshecho-{n}").exists():
        n += 1
    destino = dlote / f"deshecho-{n}"
    destino.mkdir(parents=True)
    for nombre in ("manifiesto.json", "snapshot.json", "snapshot"):
        if (dlote / nombre).exists():
            shutil.move(str(dlote / nombre), str(destino / nombre))
    m.build_index(root)
    return {"lote": lote_id, "restauradas": restauradas, "regeneradas": regeneradas, "conflictos": conflictos,
            "decisiones_anuladas": anuladas, "decisiones_reactivadas": reactivadas}
