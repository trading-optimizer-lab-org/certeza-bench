"""Validador de paquetes OAMF v0 (Open Agent Memory Format) solo con la biblioteca estandar.

Comprueba un paquete contra las reglas de `formato/esquema-v0.json`: version, campos obligatorios, tipos, fechas
ISO, enumeraciones (`confianza`, `procedencia.canal`, `status`), huellas SHA-256 de cada artefacto, integridad y
ciclos de `supersedes`, coherencia de `texto_original` y `propiedades`, y seguridad de las rutas de nota. Devuelve
una lista de errores `{"ruta": "$.artefactos...", "codigo": "...", "mensaje": "..."}`; vacia si el paquete es valido.

Uso: python formato/validar.py paquete.oamf.json [--json]
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
from datetime import date, datetime
from pathlib import Path

OAMF_VERSION = "0.1"
ESQUEMA = Path(__file__).resolve().parent / "esquema-v0.json"
MAX_PAQUETE_BYTES = 64 * 1024 * 1024
MAX_ARTEFACTO_BYTES = 8 * 1024 * 1024
MAX_NOTAS = 20000
MAX_RUTA = 240
MAX_PROFUNDIDAD = 8

CONFIANZAS = ("verificada", "cuarentena")
CANALES = ("consola", "mcp", "ingesta", "importar", "servidor")
CAMPOS_PROCEDENCIA = ("autor", "agente", "modelo", "canal")
ESTADOS = ("active", "overturned", "superseded", "anulada", "superada")
CLAVES_CONFIGURACION = ("privacidad", "perfil", "capas", "confianza_agente")
# Politica local del equipo que importa: un paquete no la relaja ni la amplia (capas puede mandar el contenido de un
# archivo local a un servidor ajeno). Al importar solo pasan valores que la endurecen, salvo `confiar_config`.
CLAVES_POLITICA_LOCAL = ("privacidad", "capas", "confianza_agente")
# Mismo patron que el motor: un id acaba en nombres de archivo y comandos.
_ID_PELIGROSO = re.compile(r'[/\\:<>"|?*\x00-\x1f\x7f-\x9f\u2028\u2029]|\.\.')
PRIVACIDADES = ("air-gapped", "privado", "equipo")
TEXTOS = ("estado", "lecciones", "pendientes")
_RESERVADOS = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10)),
               "CONIN$", "CONOUT$"}
_CAMPOS_TEXTO_DECISION = ("title", "decision", "discarded", "why", "body", "supersedes", "responde_a",
                          "verified_commit", "op_key", "op_hash", "anulada", "reactivada", "supersedes_original",
                          "religada")


class OamfError(ValueError):
    """Paquete o destino rechazado. El mensaje se ensena al usuario tal cual."""


# ---------------------------------------------------------------------------------------------------------------
# Piezas compartidas por exportar, validar e importar
# ---------------------------------------------------------------------------------------------------------------

def sha256_texto(texto: str) -> str:
    return hashlib.sha256(texto.encode("utf-8")).hexdigest()


def leer_jsonl(texto: str) -> tuple[list[dict], list[int]]:
    """Registros de decisiones.jsonl con la misma regla que el motor: solo "\\n" separa lineas y una linea vale si es
    un objeto JSON con `id` de texto no vacio. Devuelve (registros en orden, numeros de linea no validos)."""
    registros, malas = [], []
    for i, linea in enumerate(texto.lstrip("\ufeff").split("\n"), 1):
        linea = linea.strip()
        if not linea:
            continue
        try:
            rec = json.loads(linea)
        except json.JSONDecodeError:
            malas.append(i)
            continue
        if not isinstance(rec, dict) or not isinstance(rec.get("id"), str) or not rec["id"]:
            malas.append(i)
            continue
        registros.append(rec)
    return registros, malas


def linea_jsonl(rec: dict) -> str:
    """Serializacion canonica de un registro (la del motor): JSON sin escapar el texto y con U+2028/U+2029 escapados."""
    return json.dumps(rec, ensure_ascii=False).replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")


def serializar_decisiones(registros: list[dict]) -> str:
    return "".join(linea_jsonl(r) + "\n" for r in registros)


def texto_decisiones(art: dict) -> str:
    """Bytes exactos de decisiones.jsonl: `texto_original` si viene; si no, la serializacion canonica."""
    original = art.get("texto_original")
    return original if isinstance(original, str) else serializar_decisiones(art.get("registros") or [])


def leer_propiedades(texto: str) -> dict:
    """Propiedades del encabezado YAML de una nota (subconjunto compatible con Obsidian, docs/esquema-registros.md):
    `clave: valor` en una linea (comillas exteriores fuera), listas en bloque (`- a`) como lista de textos y textos en
    bloque (`>` o `|`) unidos por espacios. Sin encabezado devuelve {}. Es una vista derivada: el contenido literal
    de la nota manda siempre."""
    cuerpo = texto.lstrip("\ufeff")
    if not cuerpo.startswith("---"):
        return {}
    partes = re.split(r"^---[ \t]*\r?$", cuerpo, maxsplit=2, flags=re.M)
    if len(partes) != 3 or partes[0] != "":
        return {}
    props: dict = {}
    clave, modo, hijas = "", "", []

    def cerrar() -> None:
        if not clave:
            return
        if modo == "texto":
            props[clave] = " ".join(hijas)
        elif modo == "lista":
            items = [h[1:].strip().strip("\"'") for h in hijas if h.startswith("-")]
            if items:
                props[clave] = items

    for linea in partes[1].splitlines():
        s = linea.strip()
        if modo and (not s or linea[:1] in " \t" or (modo == "lista" and s.startswith("-"))):
            if s:
                hijas.append(s)
            continue
        cerrar()
        clave, modo, hijas = "", "", []
        m = re.match(r"^([A-Za-z0-9_-]+)\s*:\s*(.*?)\s*$", linea)
        if not m:
            continue
        k, v = m.group(1), m.group(2)
        if v in (">", "|", ">-", "|-", ">+", "|+"):
            clave, modo = k, "texto"
        elif v == "":
            clave, modo = k, "lista"
            props[k] = ""
        else:
            if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
                v = v[1:-1]
            props[k] = v
    cerrar()
    return props


def confianza_de(valor) -> str:
    """Igual que el motor: solo `cuarentena` cuenta; si falta o es otra cosa, `verificada`."""
    return "cuarentena" if str(valor or "").strip().strip("\"'").lower() == "cuarentena" else "verificada"


def problema_ruta(ruta) -> str:
    """Motivo por el que una ruta de nota no es segura, o "" si lo es. Relativa a memoria/notas/, con `/`."""
    if not isinstance(ruta, str) or not ruta:
        return "vacia o no es texto"
    if len(ruta) > MAX_RUTA:
        return f"supera {MAX_RUTA} caracteres"
    if any(ord(c) < 32 or c == "\x7f" for c in ruta):
        return "lleva caracteres de control"
    if "\\" in ruta:
        return "usa barra invertida"
    if ruta.startswith("/") or re.match(r"^[A-Za-z]:", ruta) or ":" in ruta:
        return "es absoluta o lleva unidad o ':'"
    partes = ruta.split("/")
    if len(partes) > MAX_PROFUNDIDAD:
        return f"tiene mas de {MAX_PROFUNDIDAD} niveles"
    for p in partes:
        if p in ("", ".", ".."):
            return "lleva un tramo vacio, '.' o '..'"
        if p != p.rstrip(" .") or re.search(r'[<>"|?*]', p):
            return f"tramo no valido en Windows: {p!r}"
        if p.split(".")[0].upper() in _RESERVADOS:
            return f"nombre reservado de Windows: {p!r}"
    if not ruta.lower().endswith(".md"):
        return "no termina en .md"
    return ""


def es_fecha(valor) -> bool:
    if not isinstance(valor, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", valor):
        return False
    try:
        date.fromisoformat(valor)
    except ValueError:
        return False
    return True


def es_instante(valor) -> bool:
    if not isinstance(valor, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", valor):
        return False
    try:
        datetime.strptime(valor, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        return False
    return True


# ---------------------------------------------------------------------------------------------------------------
# Validacion
# ---------------------------------------------------------------------------------------------------------------

class _Errores(list):
    def add(self, ruta: str, codigo: str, mensaje: str) -> None:
        self.append({"ruta": ruta, "codigo": codigo, "mensaje": mensaje})


def _sobran(err: _Errores, obj: dict, permitidas: tuple, ruta: str) -> None:
    for k in obj:
        if k not in permitidas:
            err.add(f"{ruta}.{k}", "campo_desconocido", f"Campo no previsto: {k}")


def _objeto(err: _Errores, padre: dict, clave: str, ruta: str, obligatorio: bool = True):
    if clave not in padre:
        if obligatorio:
            err.add(ruta, "falta_campo", f"Falta el campo obligatorio `{clave}`")
        return None
    if not isinstance(padre[clave], dict):
        err.add(f"{ruta}.{clave}", "tipo", "Debe ser un objeto")
        return None
    return padre[clave]


def _texto_con_huella(err: _Errores, art: dict, ruta: str, extra: tuple = ()) -> str | None:
    _sobran(err, art, ("contenido", "sha256", *extra), ruta)
    contenido = art.get("contenido")
    if not isinstance(contenido, str):
        err.add(f"{ruta}.contenido", "falta_campo" if "contenido" not in art else "tipo", "Falta el texto literal")
        return None
    if len(contenido.encode("utf-8")) > MAX_ARTEFACTO_BYTES:
        err.add(f"{ruta}.contenido", "tamano", f"Supera {MAX_ARTEFACTO_BYTES // (1024 * 1024)} MB")
    if not isinstance(art.get("sha256"), str):
        err.add(f"{ruta}.sha256", "falta_campo", "Falta la huella sha256")
    elif art["sha256"] != sha256_texto(contenido):
        err.add(f"{ruta}.sha256", "huella", "La huella no coincide con el contenido")
    return contenido


def _validar_procedencia(err: _Errores, proc, ruta: str) -> None:
    if not isinstance(proc, dict):
        err.add(ruta, "tipo", "La procedencia debe ser un objeto {autor, agente, modelo, canal}")
        return
    for k, v in proc.items():
        if k not in CAMPOS_PROCEDENCIA:
            err.add(f"{ruta}.{k}", "campo_desconocido", f"Campo de procedencia no valido: {k}")
        elif not isinstance(v, str):
            err.add(f"{ruta}.{k}", "tipo", "Debe ser texto")
    canal = proc.get("canal")
    if isinstance(canal, str) and canal and canal not in CANALES:
        err.add(f"{ruta}.canal", "canal_desconocido", f"Canal no valido: {canal} (usa {' | '.join(CANALES)})")


def _validar_registro(err: _Errores, rec, ruta: str) -> None:
    if not isinstance(rec, dict):
        err.add(ruta, "tipo", "Cada registro debe ser un objeto")
        return
    for k in ("id", "title", "decision"):
        if k not in rec:
            err.add(ruta, "falta_campo", f"Falta el campo obligatorio `{k}`")
    rid = rec.get("id")
    if "id" in rec and (not isinstance(rid, str) or not rid or re.search(r"\s", rid)):
        err.add(f"{ruta}.id", "tipo", "El id debe ser texto sin espacios")
    elif "id" in rec and (len(rid) > 200 or _ID_PELIGROSO.search(rid)):
        err.add(f"{ruta}.id", "id_peligroso", "El id no puede llevar / \\ .. : ni caracteres reservados o de control")
    for k in _CAMPOS_TEXTO_DECISION:
        if k in rec and not isinstance(rec[k], str):
            err.add(f"{ruta}.{k}", "tipo", "Debe ser texto")
    if "date" in rec and rec["date"] != "" and not es_fecha(rec["date"]):
        err.add(f"{ruta}.date", "fecha_invalida", f"Fecha no valida (usa AAAA-MM-DD): {rec['date']!r}")
    if "status" in rec and rec["status"] not in ESTADOS:
        err.add(f"{ruta}.status", "estado_desconocido", f"Estado no valido: {rec['status']!r}")
    paths = rec.get("referenced_paths", [])
    if not isinstance(paths, list) or not all(isinstance(p, str) for p in paths):
        err.add(f"{ruta}.referenced_paths", "tipo", "Debe ser una lista de textos")
    if "confianza" in rec and rec["confianza"] not in CONFIANZAS:
        err.add(f"{ruta}.confianza", "confianza_desconocida",
                f"Confianza no valida: {rec['confianza']!r} (usa verificada | cuarentena)")
    if "procedencia" in rec:
        _validar_procedencia(err, rec["procedencia"], f"{ruta}.procedencia")
    if "confirmacion" in rec:
        conf = rec["confirmacion"]
        if not isinstance(conf, dict):
            err.add(f"{ruta}.confirmacion", "tipo", "Debe ser un objeto {por, fecha}")
        else:
            if not isinstance(conf.get("por", ""), str):
                err.add(f"{ruta}.confirmacion.por", "tipo", "Debe ser texto")
            if not es_fecha(conf.get("fecha")):
                err.add(f"{ruta}.confirmacion.fecha", "fecha_invalida", "Fecha no valida (usa AAAA-MM-DD)")


def _validar_supersedes(err: _Errores, registros: list[dict], ruta: str) -> None:
    """Sobre la ultima aparicion de cada id (la que manda): el destino existe y no hay ciclos."""
    ultimo: dict[str, dict] = {}
    for rec in registros:
        if isinstance(rec, dict) and isinstance(rec.get("id"), str):
            ultimo[rec["id"]] = rec
    destino = {rid: r.get("supersedes") for rid, r in ultimo.items() if isinstance(r.get("supersedes"), str)
               and r.get("supersedes")}
    for rid, old in destino.items():
        if old not in ultimo:
            err.add(f"{ruta}[id={rid}].supersedes", "supersedes_inexistente", f"{rid} sustituye a {old}, que no esta")
    vistos: set[str] = set()
    for inicio in destino:
        camino, cur = [], inicio
        while cur in destino and cur not in vistos:
            if cur in camino:
                ciclo = camino[camino.index(cur):] + [cur]
                err.add(f"{ruta}[id={cur}].supersedes", "ciclo_supersedes", "Ciclo: " + " -> ".join(ciclo))
                break
            camino.append(cur)
            cur = destino[cur]
        vistos.update(camino)


def _validar_decisiones(err: _Errores, art, ruta: str) -> None:
    if not isinstance(art, dict):
        err.add(ruta, "tipo", "Debe ser un objeto o null")
        return
    _sobran(err, art, ("registros", "texto_original", "sha256"), ruta)
    registros = art.get("registros")
    if not isinstance(registros, list):
        err.add(f"{ruta}.registros", "falta_campo" if "registros" not in art else "tipo", "Falta la lista de registros")
        return
    for i, rec in enumerate(registros):
        _validar_registro(err, rec, f"{ruta}.registros[{i}]")
    _validar_supersedes(err, registros, f"{ruta}.registros")
    original = art.get("texto_original")
    if original is not None:
        if not isinstance(original, str):
            err.add(f"{ruta}.texto_original", "tipo", "Debe ser texto")
            return
        if leer_jsonl(original)[0] != registros:
            err.add(f"{ruta}.texto_original", "texto_original", "El texto original no da los mismos registros")
    texto = texto_decisiones(art)
    if len(texto.encode("utf-8")) > MAX_ARTEFACTO_BYTES:
        err.add(ruta, "tamano", f"Supera {MAX_ARTEFACTO_BYTES // (1024 * 1024)} MB")
    if not isinstance(art.get("sha256"), str):
        err.add(f"{ruta}.sha256", "falta_campo", "Falta la huella sha256")
    elif art["sha256"] != sha256_texto(texto):
        err.add(f"{ruta}.sha256", "huella", "La huella no coincide con decisiones.jsonl")


def _validar_notas(err: _Errores, notas, ruta: str) -> None:
    if not isinstance(notas, list):
        err.add(ruta, "tipo", "Debe ser una lista")
        return
    if len(notas) > MAX_NOTAS:
        err.add(ruta, "tamano", f"Mas de {MAX_NOTAS} notas")
    vistas: set[str] = set()
    for i, nota in enumerate(notas):
        r = f"{ruta}[{i}]"
        if not isinstance(nota, dict):
            err.add(r, "tipo", "Cada nota debe ser un objeto")
            continue
        if "ruta" not in nota:
            err.add(r, "falta_campo", "Falta el campo obligatorio `ruta`")
        else:
            motivo = problema_ruta(nota["ruta"])
            if motivo:
                err.add(f"{r}.ruta", "ruta_peligrosa", f"Ruta de nota no segura ({motivo}): {nota['ruta']!r}")
            elif nota["ruta"].lower() in vistas:
                err.add(f"{r}.ruta", "ruta_repetida", f"Ruta repetida: {nota['ruta']!r}")
            else:
                vistas.add(nota["ruta"].lower())
        contenido = _texto_con_huella(err, nota, r, ("ruta", "propiedades", "confianza"))
        if contenido is None:
            continue
        props = nota.get("propiedades")
        if not isinstance(props, dict):
            err.add(f"{r}.propiedades", "falta_campo" if "propiedades" not in nota else "tipo",
                    "Faltan las propiedades del encabezado")
        elif props != leer_propiedades(contenido):
            err.add(f"{r}.propiedades", "propiedades", "Las propiedades no coinciden con el encabezado de la nota")
        if nota.get("confianza") not in CONFIANZAS:
            err.add(f"{r}.confianza", "confianza_desconocida", f"Confianza no valida: {nota.get('confianza')!r}")
        elif nota["confianza"] != confianza_de(leer_propiedades(contenido).get("confianza")):
            err.add(f"{r}.confianza", "confianza_desconocida", "La confianza no coincide con el encabezado")


def validar(paquete) -> list[dict]:
    """Errores del paquete OAMF (lista vacia si es valido). Cada error lleva `ruta` JSON, `codigo` y `mensaje`."""
    err = _Errores()
    if not isinstance(paquete, dict):
        err.add("$", "tipo", "El paquete debe ser un objeto JSON")
        return err
    if "oamf_version" not in paquete:
        err.add("$", "falta_campo", "Falta el campo obligatorio `oamf_version`")
        return err
    if paquete["oamf_version"] != OAMF_VERSION:
        err.add("$.oamf_version", "version_incompatible",
                f"Version {paquete['oamf_version']!r} no compatible; este lector entiende {OAMF_VERSION}")
        return err
    gen = _objeto(err, paquete, "generador", "$")
    if gen is not None and not isinstance(gen.get("nombre"), str):
        err.add("$.generador.nombre", "falta_campo", "Falta el nombre del generador")
    if "creado" not in paquete:
        err.add("$", "falta_campo", "Falta el campo obligatorio `creado`")
    elif not es_instante(paquete["creado"]):
        err.add("$.creado", "fecha_invalida", "Instante no valido (usa AAAA-MM-DDTHH:MM:SSZ en UTC)")
    proy = _objeto(err, paquete, "proyecto", "$")
    if proy is not None:
        _sobran(err, proy, ("nombre", "configuracion"), "$.proyecto")
        if not isinstance(proy.get("nombre"), str):
            err.add("$.proyecto.nombre", "falta_campo", "Falta el nombre del proyecto")
        elif re.search(r"[\\/]|^[A-Za-z]:", proy["nombre"]):
            err.add("$.proyecto.nombre", "ruta_peligrosa", "El nombre no puede ser una ruta")
        cfg = proy.get("configuracion", {})
        if not isinstance(cfg, dict):
            err.add("$.proyecto.configuracion", "tipo", "Debe ser un objeto")
        else:
            for k in cfg:
                if k not in CLAVES_CONFIGURACION:
                    err.add(f"$.proyecto.configuracion.{k}", "campo_desconocido", f"Clave de configuracion no valida: {k}")
            if "privacidad" in cfg and cfg["privacidad"] not in PRIVACIDADES:
                err.add("$.proyecto.configuracion.privacidad", "enumeracion", f"Privacidad no valida: {cfg['privacidad']!r}")
            if "confianza_agente" in cfg and cfg["confianza_agente"] not in ("", *CONFIANZAS):
                err.add("$.proyecto.configuracion.confianza_agente", "enumeracion",
                        f"Confianza no valida: {cfg['confianza_agente']!r}")
            if "capas" in cfg and not isinstance(cfg["capas"], dict):
                err.add("$.proyecto.configuracion.capas", "tipo", "Debe ser un objeto")
    filtros = paquete.get("filtros", {})
    if not isinstance(filtros, dict):
        err.add("$.filtros", "tipo", "Debe ser un objeto")
    arts = _objeto(err, paquete, "artefactos", "$")
    if arts is None:
        return err
    for nombre in TEXTOS:
        art = arts.get(nombre)
        if art is None:
            continue
        if not isinstance(art, dict):
            err.add(f"$.artefactos.{nombre}", "tipo", "Debe ser un objeto o null")
        else:
            _texto_con_huella(err, art, f"$.artefactos.{nombre}")
    if arts.get("decisiones") is not None:
        _validar_decisiones(err, arts["decisiones"], "$.artefactos.decisiones")
    _validar_notas(err, arts.get("notas", []), "$.artefactos.notas")
    for k in arts:
        if k not in (*TEXTOS, "decisiones", "notas"):
            err.add(f"$.artefactos.{k}", "campo_desconocido", f"Artefacto desconocido: {k}")
    return err


def cargar(ruta: Path):
    """Lee un paquete .oamf.json con tope de tamano. Lanza OamfError si no se puede leer o no es JSON."""
    ruta = Path(ruta)
    if ruta.is_symlink() or not ruta.is_file():
        raise OamfError(f"No es un archivo normal: {ruta.name}")
    if ruta.stat().st_size > MAX_PAQUETE_BYTES:
        raise OamfError(f"El paquete supera el tope de {MAX_PAQUETE_BYTES // (1024 * 1024)} MB")
    try:
        return json.loads(ruta.read_bytes().decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise OamfError(f"El paquete no es JSON UTF-8 valido: {exc}") from None


def validar_archivo(ruta: Path) -> list[dict]:
    try:
        return validar(cargar(ruta))
    except OamfError as exc:
        return [{"ruta": "$", "codigo": "lectura", "mensaje": str(exc)}]


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if not argv:
        print("Uso: python formato/validar.py paquete.oamf.json [--json]", file=sys.stderr)
        return 2
    errores = validar_archivo(Path(argv[0]))
    if "--json" in argv:
        print(json.dumps({"valido": not errores, "errores": errores}, ensure_ascii=False, indent=1))
    else:
        for e in errores:
            print(f"{e['ruta']}: [{e['codigo']}] {e['mensaje']}")
        print("Paquete OAMF valido." if not errores else f"Paquete no valido: {len(errores)} error(es).")
    return 0 if not errores else 1


if __name__ == "__main__":
    raise SystemExit(main())
