# =====================================================================
# DECISIONES (decisiones.jsonl, solo se anaden lineas)
# =====================================================================
class DecisionError(ValueError):
    pass


class ClaveEnConflicto(DecisionError):
    """La clave idempotente ya se uso con otro contenido."""


class DatosInvalidos(DecisionError):
    """decisiones.jsonl tiene lineas corruptas: una escritura idempotente no puede fiarse de el."""


# Un id de decision llega de archivos compartidos (nube, Git, OAMF, servidor) y acaba en nombres de archivo y en
# comandos: nunca separadores de ruta, `..`, `:`, caracteres reservados de Windows ni de control.
_ID_DECISION_PELIGROSO = _lre(r'[/\\:<>"|?*\x00-\x1f\x7f-\x9f\u2028\u2029]|\.\.')
ID_DECISION_MAX = 200


def id_decision_seguro(rid) -> bool:
    """True si `rid` es un id de decision que se puede usar sin riesgo como nombre de archivo o argumento."""
    return (isinstance(rid, str) and 0 < len(rid) <= ID_DECISION_MAX and rid.strip() == rid
            and not _ID_DECISION_PELIGROSO.search(rid))


def huella_decision(title: str, decision: str, why: str, discarded: str = "", supersedes: str = "") -> str:
    import hashlib

    campos = [re.sub(r"\s+", " ", x or "").strip() for x in (title, decision, why, discarded, supersedes)]
    return hashlib.sha256(json.dumps(campos, ensure_ascii=False).encode("utf-8")).hexdigest()[:32]


def decisions_path(root: Path) -> Path:
    return root / "memoria" / "decisiones.jsonl"


def read_decisions_raw(root: Path) -> tuple[list[dict], list[int]]:
    """Devuelve (registros en orden, numeros de linea corruptos)."""
    path = decisions_path(root)
    if not path.exists():
        return [], []
    records: list[dict] = []
    bad: list[int] = []
    # Solo "\n" separa registros: splitlines tambien corta en U+2028/U+2029, que son texto valido.
    for i, line in enumerate(read_text(path).split("\n"), 1):
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            bad.append(i)
            continue
        if not isinstance(rec, dict) or not id_decision_seguro(rec.get("id")):
            bad.append(i)  # un id peligroso cuenta como linea corrupta: se aplica al leer, no solo al escribir
            continue
        records.append(rec)
    return records, bad


def resolve_decisions(raw: list[dict]) -> tuple[list[dict], dict]:
    """Aplica 'ultima aparicion gana' por id y resuelve cadenas supersedes."""
    by_id: dict[str, dict] = {}
    order: list[str] = []
    for rec in raw:
        rid = rec["id"]
        if rid not in by_id:
            order.append(rid)
        by_id[rid] = dict(rec)
    successors: dict[str, list[str]] = {}
    for rid in order:
        old = by_id[rid].get("supersedes")
        if isinstance(old, str) and old:
            lst = successors.setdefault(old, [])
            if rid not in lst:
                lst.append(rid)
    out = []
    for rid in order:
        rec = by_id[rid]
        if rid in successors:
            rec["status"] = "overturned"
            rec["superseded_by"] = successors[rid][-1]
        elif str(rec.get("status", "active")).lower() in OVERTURNED_STATUSES:
            rec["status"] = "overturned"
            rec.setdefault("superseded_by", "")
        else:
            rec["status"] = "active"
            rec["superseded_by"] = ""
        out.append(rec)
    info = {
        "forks": {old: news for old, news in successors.items() if len(news) > 1},
        "missing": sorted(old for old in successors if old not in by_id),
    }
    return out, info


def load_decisions(root: Path) -> list[dict]:
    return resolve_decisions(read_decisions_raw(root)[0])[0]


def _resolve_decision_ref(records: list[dict], ref: str) -> dict | None:
    exact = [r for r in records if r["id"] == ref]
    if exact:
        return exact[0]
    pref = [r for r in records if r["id"].startswith(ref)] if len(ref) >= 10 else []
    if len(pref) > 1:
        raise DecisionError(f"El id {ref} es ambiguo: {', '.join(r['id'] for r in pref)}")
    return pref[0] if pref else None


def _final_successor(by_id: dict[str, dict], rid: str) -> str:
    seen = set()
    cur = rid
    while cur in by_id and by_id[cur].get("status") == "overturned" and by_id[cur].get("superseded_by"):
        if cur in seen:
            break
        seen.add(cur)
        cur = by_id[cur]["superseded_by"]
    return cur


def jsonl_line(rec: dict) -> str:
    """Una linea JSON sin U+2028/U+2029 literales (otros lectores cortan lineas en ellos)."""
    return json.dumps(rec, ensure_ascii=False).replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")


def _append_jsonl_atomic(path: Path, lines: list[str]) -> None:
    old = path.read_bytes() if path.exists() else b""
    try:
        if old.startswith((b"\xff\xfe", b"\xfe\xff")) or b"\x00" in old:
            raise UnicodeDecodeError("utf-8", old, 0, 1, "parece UTF-16")
        old.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        # Anadir UTF-8 a un archivo en otra codificacion lo dejaria mezclado e ilegible.
        raise CodificacionError(f"{path} no esta en UTF-8 ({exc.reason}); no se ha tocado. "
                                "Guardalo como UTF-8 y repite.") from None
    if old and not old.endswith(b"\n"):
        old += b"\n"
    write_atomic(path, old + "".join(l + "\n" for l in lines).encode("utf-8"))


def construir_decision(raw: list[dict], bad: list, title: str, decision: str, discarded: str = "", why: str = "",
                       paths: list[str] | None = None, supersedes: str = "", responde_a: str = "", clave: str = "",
                       head: str = "", date_iso: str = "", semilla: str = "", procedencia: dict | None = None,
                       confianza: str = "") -> dict:
    """Parte pura de add_decision: valida y construye el registro a partir de las lineas ya leidas (`raw`, `bad`) sin
    tocar disco. Resuelve `supersedes` (solo la vigente) y la idempotencia de `clave`: un reintento con la misma clave y
    contenido devuelve el registro original con `reutilizada`. La usan decisiones.jsonl en local y la transaccion
    SQLite de certeza-server. `procedencia` ({autor, agente, modelo, canal}) y `confianza` (verificada | cuarentena)
    van al final y por nombre: con None y "" el registro sale igual que siempre. No entran en el id, ni en la huella
    de la clave, ni en `body` (el texto que se indexa)."""
    if not title.strip() or not decision.strip():
        raise DecisionError("El titulo y la decision no pueden estar vacios")
    procedencia = procedencia_normalizar(procedencia)
    confianza = procedencia_validar_confianza(confianza)
    date_iso = date_iso or time.strftime("%Y-%m-%d")
    huella = huella_decision(title, decision, why, discarded, supersedes) if clave else ""
    if clave:
        if bad:
            raise DatosInvalidos(f"decisiones.jsonl tiene {len(bad)} linea(s) corrupta(s)")
        previa = next((r for r in raw if r.get("op_key") == clave), None)
        if previa is not None:
            if previa.get("op_hash") != huella:
                raise ClaveEnConflicto("La clave ya se uso con otro contenido")
            return dict(previa, reutilizada=True)
    records, _ = resolve_decisions(raw)
    old_id = ""
    if supersedes:
        old = _resolve_decision_ref(records, supersedes.strip())
        if old is None:
            raise DecisionError(f"No existe la decision {supersedes}; no se puede sustituir")
        if old["status"] == "overturned":
            by_id = {r["id"]: r for r in records}
            succ = _final_successor(by_id, old["id"])
            hint = f"; la vigente es {succ}" if succ != old["id"] else ""
            raise DecisionError(f"La decision {old['id']} ya no esta vigente{hint}. Sustituye la vigente.")
        old_id = old["id"]
    taken = {r["id"] for r in records}
    import secrets

    if semilla:
        new_id = make_id("dec", f"{semilla}|{title.strip()}|{decision.strip()}")
    else:
        new_id = make_id("dec", f"{date_iso}|{title}|{time.time_ns()}|{secrets.token_hex(4)}")
    while new_id in taken:
        new_id = make_id("dec", f"{new_id}|{'x' if semilla else secrets.token_hex(4)}")
    rec = {
        "id": new_id,
        "date": date_iso,
        "title": title.strip(),
        "decision": decision.strip(),
        "discarded": discarded.strip(),
        "why": why.strip(),
        "body": f"- Decisión: {decision.strip()}\n- Descartado: {discarded.strip()}\n- Por qué: {why.strip()}",
        "status": "active",
        "supersedes": old_id,
        "verified_commit": head,
        "referenced_paths": list(paths or []),
    }
    if responde_a.strip():
        # Preguntas o alias con que se buscara la decision (doc2query): sin ellos el jsonl queda como siempre.
        rec["responde_a"] = re.sub(r"\s+", " ", responde_a).strip()
        rec["body"] += f"\n- Responde a: {rec['responde_a']}"
    if clave:
        rec["op_key"] = clave
        rec["op_hash"] = huella
    if procedencia:
        rec["procedencia"] = procedencia
    if confianza:
        rec["confianza"] = confianza
    return rec


def add_decision(
    root: Path,
    title: str,
    decision: str,
    discarded: str = "",
    why: str = "",
    paths: list[str] | None = None,
    supersedes: str = "",
    reindex: bool = True,
    responde_a: str = "",
    clave: str = "",
    git: bool = True,
    lock_timeout: float = 10.0,
    semilla: str = "",
    fecha: str = "",
    procedencia: dict | None = None,
    confianza: str = "",
) -> dict:
    """Anade una decision. Con `semilla` la id sale de un hash fijo (semilla, titulo, decision): la usa el benchmark
    para que dos montajes del mismo corpus den las mismas ids. Con `clave` (idempotente, la usa el MCP): la clave y la huella del contenido viajan en
    el mismo registro; un reintento con la misma clave y contenido devuelve el registro original (`reutilizada`),
    y con otro contenido lanza ClaveEnConflicto. Si falla el indice Markdown derivado tras guardar, se devuelve
    el registro con `indice_pendiente` en vez de lanzar (lanzar haria que el cliente reintentara y duplicara).
    La validacion y el registro salen de construir_decision; aqui solo van el candado, Git y la escritura.
    `fecha` (AAAA-MM-DD) es el dia real del acuerdo cuando no es el de hoy (la usa `certeza ingerir`).
    `procedencia` y `confianza` (docs/esquema-registros.md): si lo escribe un agente y no se pide confianza, entra
    con la `confianza_agente` de .mem-config.json."""
    if not title.strip() or not decision.strip():
        raise DecisionError("El titulo y la decision no pueden estar vacios")
    if fecha and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", fecha.strip()):
        raise DecisionError(f"Fecha no valida (usa AAAA-MM-DD): {fecha}")
    cfg = load_config(root)
    procedencia = procedencia_normalizar(procedencia)
    confianza = procedencia_confianza_entrada(cfg, procedencia, confianza)
    if git:
        _code_repo = get_code_repo(root, cfg)
        _sha = _git_head_sha(_code_repo)
        head = _sha[:7] if _sha else git_cmd(_code_repo, "rev-parse", "--short", "HEAD")
    else:
        head = ""
    date_iso = fecha.strip() or time.strftime("%Y-%m-%d")
    with lock_for(root, "datos", timeout=lock_timeout):
        raw, bad = read_decisions_raw(root)
        rec = construir_decision(raw, bad, title, decision, discarded, why, paths, supersedes, responde_a, clave,
                                 head, date_iso, semilla, procedencia=procedencia, confianza=confianza)
        if rec.get("reutilizada"):
            return rec
        _append_jsonl_atomic(decisions_path(root), [jsonl_line(rec)])
        raw.append(rec)
        res_recs, _ = resolve_decisions(raw)
        if clave:
            try:
                write_decisions_index(root, records=res_recs)
            except OSError:
                rec = dict(rec, indice_pendiente=True)
        else:
            write_decisions_index(root, records=res_recs)
    if reindex:
        build_index(root)
    return rec


def anular_decisiones(root: Path, ids: list[str], motivo: str, reindex: bool = True, revertir: bool = False) -> list[str]:
    """Anula decisiones anadiendo lineas (la ultima aparicion gana; nunca se borra nada). La anulada deja de sustituir
    a nadie: si estaba vigente, la anterior vuelve a quedar vigente; si estaba en medio de una cadena, su sucesora se
    reengancha a la anterior. Con `revertir` se deshace una anulacion (llamar en orden inverso al de anular): vuelve el
    ultimo registro no anulado y la sucesora reenganchada vuelve a apuntar a ella. Devuelve las ids tocadas."""
    hechas: list[str] = []
    limpia = ("superseded_by", "reutilizada", "indice_pendiente")
    with lock_for(root, "datos"):
        raw, _ = read_decisions_raw(root)
        nuevas: list[dict] = []

        def ultimo(rid: str) -> dict | None:
            return next((r for r in reversed(raw) if r["id"] == rid), None)

        def anade(rec: dict) -> None:
            rec = {k: v for k, v in rec.items() if k not in limpia}
            raw.append(rec)
            nuevas.append(rec)

        for rid in dict.fromkeys(ids):
            rec = ultimo(rid)
            if rec is None:
                continue
            anulada = str(rec.get("status", "")).lower() == "anulada"
            if revertir:
                previo = next((r for r in reversed(raw) if r["id"] == rid
                               and str(r.get("status", "")).lower() != "anulada"), None)
                if not anulada or previo is None:
                    continue
                anade(dict(previo, reactivada=motivo))
                suc = ultimo(rec.get("religada", "")) if rec.get("religada") else None
                if suc is not None and suc.get("supersedes", "") == rec.get("supersedes_original", ""):
                    anade(dict(suc, supersedes=rid))
                hechas.append(rid)
                continue
            if anulada:
                continue
            resuelto = {r["id"]: r for r in resolve_decisions(raw)[0]}
            anterior = rec.get("supersedes", "") or ""
            upd = dict(rec, status="anulada", anulada=motivo, supersedes="")
            if anterior:
                upd["supersedes_original"] = anterior
            sucesora = resuelto.get(rid, {}).get("superseded_by", "")
            if sucesora and ultimo(sucesora) is not None:
                anade(dict(ultimo(sucesora), supersedes=anterior))
                upd["religada"] = sucesora
            anade(upd)
            hechas.append(rid)
        if nuevas:
            _append_jsonl_atomic(decisions_path(root), [jsonl_line(r) for r in nuevas])
            write_decisions_index(root)
    if hechas and reindex:
        build_index(root)
    return hechas


def _iso_from_dmy(raw_date: str) -> str:
    dm = re.match(r"^(\d{1,2})/(\d{1,2})/(\d{4})$", raw_date)
    return f"{dm.group(3)}-{int(dm.group(2)):02d}-{int(dm.group(1)):02d}" if dm else raw_date


def parse_decisions_md(text: str) -> list[dict]:
    """Convierte decisiones.md antiguo en registros con id estable (misma semilla siempre).

    Ids de ID_HEX: la n-esima repeticion de la misma semilla lleva un contador, asi dos bloques con
    la misma fecha y titulo ya no chocan. La primera conserva como prefijo el id antiguo de 6 hex."""
    records: list[dict] = []
    counts: dict[str, int] = {}

    def stable_id(seed: str) -> str:
        counts[seed] = counts.get(seed, 0) + 1
        return make_id("dec", seed if counts[seed] == 1 else f"{seed}|{counts[seed]}")

    blocks = re.split(r"(?m)^##\s+", text)
    if len(blocks) <= 1:
        for line in text.splitlines():
            m = re.match(
                r"^\s*-\s*(\d{1,2}/\d{1,2}/\d{4}|\d{4}-\d{2}-\d{2})\s*(?:,\s*([^:]{2,80}))?\s*:\s*(.+)$", line
            )
            if not m:
                continue
            date_iso = _iso_from_dmy(m.group(1))
            topic, rest = (m.group(2) or "").strip(), m.group(3).strip()
            title = topic or rest[:75].rstrip("., ")
            superada = bool(re.search(r"\b(superada|cambia lo decidido)\b", rest, re.I))
            records.append({
                "id": stable_id(f"{date_iso}|{title}|{rest[:40]}"),
                "date": date_iso, "title": title, "decision": rest, "discarded": "", "why": "",
                "body": rest, "status": "overturned" if superada else "active",
                "verified_commit": "", "referenced_paths": [],
            })
        return records
    for block in blocks[1:]:
        lines = block.splitlines()
        if not lines:
            continue
        header, body_lines = lines[0].strip(), lines[1:]
        m = re.match(r"^(\d{1,2}/\d{1,2}/\d{4}|\d{4}-\d{2}-\d{2})\s*[·\-–:]\s*(.+)$", header)
        date_iso, title = (_iso_from_dmy(m.group(1).strip()), m.group(2).strip()) if m else ("", header)
        decision_parts, discarded_parts, why_parts, extra_parts = [], [], [], []
        for l in body_lines:
            ls = l.strip()
            if not ls:
                continue
            low = ls.lower()
            if low.startswith(("- decisión:", "- decision:")):
                decision_parts.append(ls.split(":", 1)[1].strip())
            elif low.startswith("- descartado"):
                discarded_parts.append(ls.split(":", 1)[1].strip() if ":" in ls else ls)
            elif low.startswith(("- por qué:", "- por que:")):
                why_parts.append(ls.split(":", 1)[1].strip())
            else:
                extra_parts.append(ls)
        full_body = "\n".join(body_lines).strip()
        superada = bool(re.search(r"\bsuperada\b", full_body, re.I))
        records.append({
            "id": stable_id(f"{date_iso}|{title}"),
            "date": date_iso, "title": title,
            "decision": " ".join(decision_parts) or " ".join(extra_parts[:2]),
            "discarded": " ".join(discarded_parts), "why": " ".join(why_parts), "body": full_body,
            "status": "overturned" if superada else "active",
            "verified_commit": "", "referenced_paths": [],
        })
    return records


def migrate_decisions_md(root: Path) -> dict:
    """Importacion idempotente: anade solo lo nuevo y nunca borra decisiones existentes."""
    md_path = root / "memoria" / "decisiones.md"
    if not md_path.exists():
        return {"nuevas": 0, "ya_existian": 0, "marcadas_superadas": 0, "descartadas": [], "total_md": 0}
    parsed = parse_decisions_md(read_text(md_path))
    for rec in parsed:
        if not rec.get("title") or not isinstance(rec.get("decision"), str):
            raise DecisionError(f"Decision sin titulo o texto en decisiones.md: {rec.get('id')}")
    with lock_for(root, "datos"):
        raw, _ = read_decisions_raw(root)
        current = {r["id"]: r for r in resolve_decisions(raw)[0]}
        new_lines: list[str] = []
        stats = {"nuevas": 0, "ya_existian": 0, "marcadas_superadas": 0, "descartadas": [], "total_md": len(parsed)}
        seen: set[str] = set()
        for rec in parsed:
            if rec["id"] in seen:
                stats["descartadas"].append(f"{rec['date']} {rec['title']}")
                continue
            seen.add(rec["id"])
            # Migraciones anteriores usaban ids de 6 hex: el id nuevo los lleva como prefijo.
            legacy = rec["id"][:len("dec-") + 6]
            cur = current.get(rec["id"])
            if cur is None and legacy in current and legacy not in seen:
                seen.add(legacy)
                cur = current[legacy]
            if cur is None:
                new_lines.append(jsonl_line(rec))
                stats["nuevas"] += 1
                if rec["status"] == "overturned":
                    stats["marcadas_superadas"] += 1
            else:
                stats["ya_existian"] += 1
                if rec["status"] == "overturned" and cur.get("status") != "overturned":
                    upd = {k: v for k, v in cur.items() if k != "superseded_by"}
                    upd["status"] = "overturned"
                    new_lines.append(jsonl_line(upd))
                    stats["marcadas_superadas"] += 1
        if new_lines:
            _append_jsonl_atomic(decisions_path(root), new_lines)
        write_decisions_index(root)
    build_index(root)
    return stats


def write_decisions_index(root: Path, records: list[dict] | None = None) -> None:
    recs = records if records is not None else load_decisions(root)
    lines = [
        "# Indice de decisiones activas",
        "",
        "Generado desde `decisiones.jsonl`. Para buscar detalle usa `python memoria/mem.py search \"<tema>\"`.",
        "",
    ]
    for r in recs:
        if r.get("status") == "overturned":
            continue
        dec_short = (r.get("decision") or "").replace("\n", " ").strip()[:100]
        lines.append(f"- `{r['id']}` | {r.get('date', '')} | {r.get('title', '')} — {dec_short}")
    write_atomic(root / "memoria" / "decisiones-indice.md", "\n".join(lines) + "\n", sync=False)


