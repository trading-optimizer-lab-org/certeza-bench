# =====================================================================
# PROCEDENCIA DE LOS REGISTROS Y CUARENTENA
# =====================================================================
"""Procedencia {autor, agente, modelo, canal} y confianza (`verificada` | `cuarentena`) de decisiones y notas, segun
docs/esquema-registros.md. Un registro antiguo sin estos campos se lee como `verificada` y sin procedencia. Ninguno
de estos campos entra en el texto que se indexa ni cambia el id: viven en columnas propias del indice (v6).

Prefijo reservado: todo nombre de nivel superior de este modulo empieza por `procedencia_`, `_procedencia_` o
`PROCEDENCIA_`. Todo motor/ se ensambla en un solo archivo y ensamblar_mem.py rechaza los nombres repetidos
entre modulos. Las opciones de consola (--autor, --agente, --modelo, --canal, --confianza y `confirm dec-...`)
estan en motor/cli.py (L20 es el ultimo lote que lo toca); las de lotes posteriores van por _EXTENSIONES_CLI.
"""
PROCEDENCIA_CAMPOS = ("autor", "agente", "modelo", "canal")
PROCEDENCIA_CANALES = ("consola", "mcp", "ingesta", "importar", "servidor")
PROCEDENCIA_CONFIANZAS = ("verificada", "cuarentena")


def procedencia_normalizar(proc) -> dict | None:
    """Objeto {autor, agente, modelo, canal} limpio, o None si no trae nada. Un campo desconocido o un canal fuera
    de la lista lanza DecisionError: lo que no esta en el esquema no se guarda."""
    if proc is None:
        return None
    if not isinstance(proc, dict):
        raise DecisionError("La procedencia debe ser un objeto {autor, agente, modelo, canal}")
    sobran = sorted(str(k) for k in proc if k not in PROCEDENCIA_CAMPOS)
    if sobran:
        raise DecisionError(f"Campos de procedencia no validos: {', '.join(sobran)}")
    out = {k: re.sub(r"\s+", " ", str(proc.get(k) or "")).strip() for k in PROCEDENCIA_CAMPOS}
    if out["canal"] and out["canal"] not in PROCEDENCIA_CANALES:
        raise DecisionError(f"Canal de procedencia no valido: {out['canal']} (usa {' | '.join(PROCEDENCIA_CANALES)})")
    return out if any(out.values()) else None


def procedencia_confianza(valor) -> str:
    """Confianza leida de un registro o de una nota: solo `cuarentena` cuenta; si falta o es otra cosa, `verificada`."""
    return "cuarentena" if str(valor or "").strip().strip("\"'").lower() == "cuarentena" else "verificada"


def procedencia_validar_confianza(valor: str) -> str:
    """Confianza pedida al escribir: vacia (como hoy), `verificada` o `cuarentena`. Otra cosa lanza DecisionError."""
    v = str(valor or "").strip().lower()
    if v and v not in PROCEDENCIA_CONFIANZAS:
        raise DecisionError(f"Confianza no valida: {valor} (usa verificada | cuarentena)")
    return v


def procedencia_de(rec: dict) -> dict:
    """Procedencia de un registro de decisiones.jsonl con los cuatro campos (vacios si es antiguo o esta mal)."""
    proc = rec.get("procedencia") if isinstance(rec, dict) else None
    proc = proc if isinstance(proc, dict) else {}
    return {k: str(proc.get(k) or "") for k in PROCEDENCIA_CAMPOS}


def procedencia_confianza_agente(cfg: dict | None) -> str:
    """`confianza_agente` de .mem-config.json: con que confianza entra lo que escribe un agente. Vacio si falta."""
    v = str((cfg or {}).get("confianza_agente") or "").strip().lower()
    return v if v in PROCEDENCIA_CONFIANZAS else ""


def procedencia_confianza_entrada(cfg: dict | None, proc: dict | None, confianza: str = "") -> str:
    """Confianza con que se guarda un registro nuevo: la pedida o, si lo escribe un agente, `confianza_agente`."""
    confianza = procedencia_validar_confianza(confianza)
    if confianza:
        return confianza
    return procedencia_confianza_agente(cfg) if (proc or {}).get("agente") else ""


def procedencia_confirmador(root: Path, cfg: dict | None = None) -> str:
    """Quien confirma por defecto: user.name de Git del repo de codigo; si no hay, el usuario del sistema."""
    import getpass

    nombre = git_cmd(get_code_repo(root, cfg if cfg is not None else load_config(root)), "config", "user.name")
    if not nombre:
        try:
            nombre = getpass.getuser()
        except Exception:  # sin usuario resoluble (contenedores): se confirma sin autor
            nombre = ""
    return re.sub(r"\s+", " ", nombre or "").strip()


def procedencia_confirmar_decision(root: Path, ref: str, autor: str = "", reindex: bool = True) -> str:
    """Saca una decision de la cuarentena anadiendo una linea (la ultima aparicion gana; nunca se borra nada) con
    `confianza: verificada` y `confirmacion: {por, fecha}`. Si ya estaba verificada no escribe nada."""
    root = root.resolve()
    autor = re.sub(r"\s+", " ", autor or "").strip() or procedencia_confirmador(root)
    hoy = time.strftime("%Y-%m-%d")
    with lock_for(root, "datos"):
        raw, _ = read_decisions_raw(root)
        objetivo = _resolve_decision_ref(resolve_decisions(raw)[0], ref.strip())
        if objetivo is None:
            raise DecisionError(f"No existe la decision {ref}")
        rid = objetivo["id"]
        ultimo = next(r for r in reversed(raw) if r["id"] == rid)
        if procedencia_confianza(ultimo.get("confianza")) == "verificada":
            return f"La decision {rid} ya estaba verificada."
        limpia = ("superseded_by", "reutilizada", "indice_pendiente")
        rec = {k: v for k, v in ultimo.items() if k not in limpia}
        rec["confianza"] = "verificada"
        rec["confirmacion"] = {"por": autor, "fecha": hoy}
        _append_jsonl_atomic(decisions_path(root), [jsonl_line(rec)])
        write_decisions_index(root)
    if reindex:
        build_index(root)
    return f"Confirmada {rid} ({hoy}" + (f", por {autor}" if autor else "") + "): sale de la cuarentena."


def procedencia_de_args(args) -> dict | None:
    """Procedencia de las opciones --autor/--agente/--modelo/--canal de la consola (canal `consola` si falta)."""
    proc = {k: getattr(args, k, "") or "" for k in PROCEDENCIA_CAMPOS}
    if any(proc.values()) and not proc["canal"]:
        proc["canal"] = "consola"
    return procedencia_normalizar(proc)


def procedencia_es_id_decision(ref: str) -> bool:
    return bool(re.fullmatch(r"dec-[0-9a-fA-F]+", str(ref or "").strip()))
