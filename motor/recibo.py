# =====================================================================
# RECIBO DE RESPUESTA (F39)
# =====================================================================
"""Recibo corto y verificable de una respuesta de `ask`: archivo, linea, huella SHA-256 corta del archivo en disco y
la frase citada copiada byte a byte de ese archivo, todo en una linea de como mucho RECIBO_MAX_BYTES (UTF-8).

`mem.py ask --recibo` lo anade al final; sin la opcion la salida es la de siempre. El MCP (`ask` con `recibo: true`)
usa recibo_de_bytes con los bytes que ya leyo por su apertura segura.

Prefijo reservado: todo nombre de nivel superior de este modulo empieza por `recibo_`, `_recibo_` o
`RECIBO_`. Todo motor/ se ensambla en un solo archivo y ensamblar_mem.py rechaza los nombres repetidos
entre modulos. Los subcomandos y opciones nuevos se registran en _EXTENSIONES_CLI y los avisos de arranque
en _AL_ARRANCAR (motor/_cabecera.py), sin tocar motor/cli.py.
"""
RECIBO_MAX_BYTES = 400
RECIBO_HUELLA_HEX = 16
RECIBO_FRASE_MAX = 300
RECIBO_CORTES_RE = _lre(r"\s*(?:\[…\]|…|\.\.\.|\r?\n)\s*")
RECIBO_PALABRA_RE = _lre(r"\w{3,}")


def _recibo_frase_entera(texto: str, i: int, j: int) -> tuple[int, int]:
    """Amplia el trozo [i, j) a la frase de su linea que lo contiene (de fin de frase a fin de frase). Si la frase
    entera pasa de RECIBO_FRASE_MAX caracteres, se queda el trozo tal cual."""
    ini = texto.rfind("\n", 0, i) + 1
    for s in (". ", "? ", "! "):
        k = texto.rfind(s, ini, i)
        if k >= 0:
            ini = max(ini, k + len(s))
    fin = texto.find("\n", j)
    fin = len(texto) if fin < 0 else fin
    for s in (". ", "? ", "! "):
        k = texto.find(s, j, fin)
        if k >= 0:
            fin = min(fin, k + 1)
    while ini < i and texto[ini].isspace():
        ini += 1
    while fin > j and texto[fin - 1].isspace():
        fin -= 1
    return (ini, fin) if fin - ini <= RECIBO_FRASE_MAX else (i, j)


def _recibo_tramo(texto: str, pasaje: str) -> tuple[int, int] | None:
    """Tramo [inicio, fin) del texto del archivo con la frase citada. Primero un trozo literal del pasaje (el mas
    largo); si el pasaje se normalizo al extraerlo, la linea del archivo que mas palabras comparte con el."""
    trozos = []
    for t in RECIBO_CORTES_RE.split(pasaje or ""):
        t = t.strip()
        trozos.append(t)
        if ": " in t:
            trozos.append(t.split(": ", 1)[1].strip())  # el pasaje puede llevar la seccion delante
    for t in sorted({t for t in trozos if len(t) >= 8}, key=len, reverse=True):
        i = texto.find(t)
        if i >= 0:
            return _recibo_frase_entera(texto, i, i + len(t))
    buscadas = {w.lower() for w in RECIBO_PALABRA_RE.findall(pasaje or "")}
    mejor, tramo, pos = 0, None, 0
    for linea in texto.split("\n"):
        limpia = linea.rstrip("\r")
        n = len(buscadas & {w.lower() for w in RECIBO_PALABRA_RE.findall(limpia)})
        if n > mejor:
            ini = pos + (len(limpia) - len(limpia.lstrip()))
            mejor, tramo = n, (ini, pos + len(limpia.rstrip()))
        pos += len(linea) + 1
    return tramo


def recibo_de_bytes(rel: str, data: bytes, pasaje: str) -> str:
    """Linea `[RECIBO] archivo:Ln sha256:<16 hex> "frase"` de como mucho RECIBO_MAX_BYTES. La frase es un tramo
    contiguo de `data` (recortado por el final si no cabe); sin frase localizable o con un archivo que no es UTF-8
    (p. ej. .docx) el recibo dice `sin frase verificable` y conserva archivo y huella."""
    import hashlib

    huella = hashlib.sha256(data).hexdigest()[:RECIBO_HUELLA_HEX]
    rel = re.sub(r"[\x00-\x1f\x7f]", "", str(rel).replace("\\", "/"))
    if len(rel.encode("utf-8")) > 200:
        rel = "…" + rel.encode("utf-8")[-190:].decode("utf-8", errors="ignore")
    try:
        texto = data.decode("utf-8")
    except UnicodeDecodeError:
        texto = None
    tramo = _recibo_tramo(texto, pasaje) if texto is not None else None
    if tramo is None:
        return f"[RECIBO] {rel} sha256:{huella} sin frase verificable"
    ini, fin = tramo
    linea_ini = texto.count("\n", 0, ini) + 1
    base = f"[RECIBO] {rel}:L{linea_ini}-{linea_ini + 999999} sha256:{huella} \"\""  # tope con el rango mas largo
    cabe = RECIBO_MAX_BYTES - len(base.encode("utf-8"))
    frase = texto[ini:fin].encode("utf-8")[:max(0, cabe)].decode("utf-8", errors="ignore").rstrip("\r")
    if not frase.strip():
        return f"[RECIBO] {rel} sha256:{huella} sin frase verificable"
    linea_fin = linea_ini + frase.count("\n")
    rango = f"L{linea_ini}" + (f"-{linea_fin}" if linea_fin != linea_ini else "")
    return f"[RECIBO] {rel}:{rango} sha256:{huella} \"{frase}\""


def recibo_de_ask(root: Path, out: dict) -> str:
    """Recibo de la salida de ask(): la cita principal (o la que desmiente la premisa), leida ahora del disco.
    Vacio si `ask` no dio una cita unica (zona gris o sin resultados)."""
    cita = out.get("desmiente") if out.get("estado") == "premisa_desmentida" else out.get("top")
    if not cita or not cita.get("file"):
        return ""
    pasaje = out.get("pasaje") or cita.get("pasaje") or ""
    try:
        data = (root.resolve() / cita["file"]).read_bytes()
    except OSError:
        return ""
    return recibo_de_bytes(cita["file"], data, pasaje)


def _recibo_registrar_cli(sub, parsers):
    parsers["ask"].add_argument("--recibo", action="store_true",
                                help="Anade un recibo verificable: archivo, linea, huella SHA-256 y la frase exacta")
    return {"ask": _recibo_manejar_ask}


def _recibo_manejar_ask(root: Path, args) -> bool:
    """`ask --recibo`: la salida de siempre y, debajo, la linea del recibo (o la clave `recibo` con --json)."""
    if not getattr(args, "recibo", False):
        return False
    out = ask(root, args.query, limit=args.limit, max_chars=args.max_chars, alts=args.alt)
    recibo = recibo_de_ask(root, out)
    if args.json:
        print(json.dumps(dict(out, recibo=recibo), ensure_ascii=False, indent=2))
    else:
        print(out["texto"] + (f"\n{out['texto_zona_gris']}" if out.get("texto_zona_gris") else "")
              + (f"\n{recibo}" if recibo else ""))
    return True


_EXTENSIONES_CLI.append(_recibo_registrar_cli)
