# ---------------------------------------------------------------------
# ask: pasaje completo del mejor resultado
# ---------------------------------------------------------------------
_SENT_SPLIT = _lre(r"(?<=[.!?;])\s+(?=[\"'(¿¡A-ZÁÉÍÓÚÑ0-9])")
_UNIT_AFTER_NUM = _lre(r"^[%€$]|^(eur|euros?|usd|kg|g|km|m|h|horas?|min|dias?|días|meses|años|anos|kb|mb|gb|ms|s)\b", re.I)


def _query_terms(tokens: list[str], syn: dict[str, set[str]]) -> set[str]:
    terms: set[str] = set()
    for t in tokens:
        tn = fold(t)
        terms.add(tn)
        terms.update(x for x in syn.get(tn, set()) if " " not in x)
        if (tn in NUM_PALABRAS or tn in _NUM_CIFRAS or tn in MES_NUM or tn in DIA_NUM or tn in NUM_INGLES
                or tn in ORDINALES or _ORDINAL_CIFRA_RE.fullmatch(tn)):
            terms.update(fold(v) for v in word_variants(t) if "." not in v)
        for part in re.findall(r"[^\W\d_]+|\d+", tn):
            if len(part) >= 2:
                terms.add(part)
    return terms


def _stem(w: str) -> str:
    """Raiz ligera (plural y genero) para comparar palabras; no depende de ningun dominio."""
    if len(w) > 5 and w.endswith("es"):
        return w[:-2]
    if len(w) > 4 and w[-1] in "sao":
        return w[:-1]
    return w


def _unit_hits(text: str, terms: set[str]) -> int:
    ws = word_set(text)
    stems = {_stem(w) for w in ws}
    hits = 0
    for t in terms:
        if t in ws or _stem(t) in stems or (len(t) >= 5 and any(w.startswith(t[:-1]) for w in ws)):
            hits += 1
    return hits


def _cut_words(text: str, cap: int) -> str:
    """Corta por palabra completa; nunca separa un numero de su unidad."""
    if len(text) <= cap:
        return text
    words = text.split()
    out = []
    size = 0
    for i, w in enumerate(words):
        if size + len(w) + (1 if out else 0) > cap and out:
            prev = out[-1]
            if re.search(r"\d[\d.,]*$", prev) and _UNIT_AFTER_NUM.match(w):
                out.append(w)
            break
        out.append(w)
        size += len(w) + (1 if len(out) > 1 else 0)
    return " ".join(out).rstrip(",;:") + "…"


def _weighted_hits(text: str, terms: set[str], head: set[str], weights: dict[str, float] | None = None) -> float:
    """Como _unit_hits, pero cada termino pesa segun lo raro que es en la memoria (`weights`), y uno que ya
    esta en el titulo o la seccion vale poco: no distingue lineas."""
    ws = word_set(text)
    stems = {_stem(w) for w in ws}
    total = 0.0
    for t in terms:
        if t in ws or _stem(t) in stems or (len(t) >= 5 and any(w.startswith(t[:-1]) for w in ws)):
            w = (weights or {}).get(t, 1.0)
            total += w * (0.35 if (t in head or _stem(t) in head) else 1.0)
    return total


def term_weights(ctx: Ctx, terms: set[str]) -> dict[str, float]:
    """Peso por rareza (IDF normalizado a 0,15-1) de cada termino en la memoria: "cada" o "que" pesan poco
    y "zapatillas" mucho. Es general: sale del propio indice, sin listas por proyecto."""
    n = ctx.conn.execute("SELECT COUNT(*) FROM docs").fetchone()[0]
    if n < 2:
        return {}
    out = {}
    for t in sorted(terms)[:40]:  # orden fijo: mismo resultado en cada proceso
        q = fts_phrase(t)
        if not q:
            continue
        try:
            df = ctx.conn.execute("SELECT COUNT(*) FROM (SELECT 1 FROM docs_fts WHERE docs_fts MATCH ? LIMIT ?)",
                                  (q, n)).fetchone()[0]
            raiz = _stem(t)
            if df == 0 and raiz != t and len(raiz) >= 4:
                # Palabra que no sale nunca, pero si su familia ("llego" -> "llega", "llegada"): al elegir la linea
                # casa por la raiz, asi que pesa lo que pesa esa familia, no como la palabra mas rara de la memoria.
                df = ctx.conn.execute("SELECT COUNT(*) FROM (SELECT 1 FROM docs_fts WHERE docs_fts MATCH ? LIMIT ?)",
                                      (fts_phrase(raiz, prefix=True), n)).fetchone()[0]
        except sqlite3.OperationalError:
            continue
        out[t] = max(0.15, math.log((n + 1) / (df + 1)) / math.log(n + 1))
    return out


_DEC_LINE_BONUS = (("decision:", 0.5), ("descartado:", -0.5))  # la decision es la respuesta; lo descartado, no
_PIDE_PORQUE_RE = _lre(r"\b(?:por que|porque|motivo|razon(?:es)?|why|reason|cause)\b")
_SUSTITUYE_DEC_RE = _lre(r"(?i)\.\s*(?:sustituye|reemplaza|replaces|supersedes)\s+(?:a\b|the\b).*$")
_PIDE_HISTORICO_RE = _lre(r"\b(?:antes|anterior\w*|sustituy\w*|reemplaz\w*|previo\w*|antigu\w*|before|previous|former|replaced|old)\b")


def pares_numero(query: str) -> list[tuple[str, set[str]]]:
    """Pares palabra + numero de la consulta ("paso 4", "dia 4", "lote de 12"): el numero solo vale junto a su
    palabra. Devuelve la raiz de la palabra y las formas del numero (cifra y letra)."""
    # Las piezas de un identificador ("restaurar_500_pestanas", "BRZ-1423") no forman pares.
    words = [w for tok in fold(query).split() if not re.search(r"[_/]|[^\W\d_]-?\d|\d-?[^\W\d_]|\d[.,]\d", tok)
             for w in re.findall(r"[^\W_]+", tok)]
    out = []
    for i, w in enumerate(words[:-1]):
        j = i + 2 if words[i + 1] in ("de", "del", "n", "no", "num", "numero") and i + 2 < len(words) else i + 1
        n = words[j]
        if (w.isalpha() and len(w) >= 3 and w not in QUERY_STOPWORDS
                and ((n.isdigit() and len(n) <= 3) or n in NUM_PALABRAS)):
            out.append((_stem(w), {n, NUM_PALABRAS.get(n) or _NUM_CIFRAS.get(n, n)}))
    return out


def regex_pares(pares: list[tuple[str, set[str]]]) -> list:
    return [re.compile(rf"\b{re.escape(raiz)}\w*\s+(?:(?:de|del|n|no|numero)\s+)?(?:{'|'.join(map(re.escape, sorted(nums)))})\b")
            for raiz, nums in pares]


def _tiene_par(texto_fold: str, pares: list[tuple[str, set[str]]]) -> bool:
    return any(rx.search(texto_fold) for rx in regex_pares(pares))


# Titulo de seccion con un dato propio: version, fecha o codigo ("2.6.3 · 25 de septiembre", "BRZ-1423").
_DATO_TITULO = _lre(r"\d+\.\d+(?:\.\d+)*|\d{4}-\d{2}-\d{2}|\b\d{1,2} de [a-z]+(?: de \d{4})?|[^\W\d_]+[-_]?\d+")


_QV_CACHE: dict = {}


def _vector_consulta(sem: dict, query: str):
    """Vector de la consulta para desempatar pasajes: uno por consulta, no uno por candidato."""
    key = (sem["key"], query)
    v = _QV_CACHE.get(key)  # una sola lectura: otro hilo puede vaciar la cache entre comprobar y leer
    if v is None:
        v = embed_texts(sem, [sem["q_prefix"] + query])[0]
        _QV_CACHE.clear()
        _QV_CACHE[key] = v
    return v


_CELDA_VACIA = frozenset({"", "-", "--", "—", "–", "n/a", "na", "?", "s/d", "sin dato", "sin datos"})


def _celdas(fila: str) -> list[str]:
    return [x.strip() for x in fila.strip().strip("|").split("|")]


def _celda_pedida_vacia(cabecera: str, fila: str, terms: set[str]) -> bool:
    """La consulta nombra una columna de la tabla y esa celda de la fila esta vacia ("-")."""
    cols, vals = _celdas(cabecera), _celdas(fila)
    pedidas = [i for i, col in enumerate(cols) if i < len(vals) and _unit_hits(col, terms)]
    return bool(pedidas) and all(fold(vals[i]) in _CELDA_VACIA for i in pedidas)


def _md_fila(celdas: list[str]) -> str:
    return "| " + " | ".join(celdas) + " |"


def _partir_fila(cabecera: str, fila: str, max_chars: int) -> list[tuple[str, str]]:
    """Fila Markdown que no cabe en el pasaje: se parte por grupos de columnas y cada trozo lleva su parte de la
    cabecera y la primera columna (la que nombra la fila). Asi ningun trozo pierde los nombres de sus columnas."""
    cols, vals = _celdas(cabecera), _celdas(fila)
    n = max(len(cols), len(vals))
    cols, vals = cols + [""] * (n - len(cols)), vals + [""] * (n - len(vals))
    grupos: list[list[int]] = [[]]
    for i in range(1, n):
        idx = [0] + grupos[-1] + [i]
        if grupos[-1] and len(_md_fila([cols[k] for k in idx])) + 1 + len(_md_fila([vals[k] for k in idx])) > max_chars:
            grupos.append([i])
        else:
            grupos[-1].append(i)
    return [(_md_fila([cols[k] for k in [0] + g]), _md_fila([vals[k] for k in [0] + g])) for g in grupos]


_PAR_RE = _lre(r"^\s*([^:;|]{1,40}):\s*(.*?)\s*$")


def _pares(linea: str) -> list[tuple[str, str]] | None:
    """Fila de tabla de un documento ("nombre: X; ciudad: Y; telefono: -"), o None si la linea no lo es."""
    trozos = linea.split("; ")
    if len(trozos) < 2:
        return None
    pares = [_PAR_RE.match(t) for t in trozos]
    return [(m.group(1), m.group(2)) for m in pares] if all(pares) else None


def _partir_pares(pares: list[tuple[str, str]], max_chars: int) -> list[str]:
    """Fila "columna: valor" que no cabe: trozos con el primer par (el que nombra la fila) delante."""
    clave = f"{pares[0][0]}: {pares[0][1]}"
    out: list[str] = []
    cur = clave
    for col, val in pares[1:]:
        par = f"{col}: {val}"
        if cur != clave and len(cur) + 2 + len(par) > max_chars:
            out.append(cur)
            cur = clave
        cur = f"{cur}; {par}"
    out.append(cur)
    return out


def _par_pedido_vacio(linea: str, terms: set[str]) -> bool:
    """Como _celda_pedida_vacia, para filas "columna: valor": la columna que se pregunta esta vacia ("-")."""
    pares = _pares(linea)
    if not pares:
        return False
    pedidos = [v for col, v in pares if _unit_hits(col, terms)]
    return bool(pedidos) and all(fold(v) in _CELDA_VACIA for v in pedidos)


# Preguntas que piden varios hechos de una tabla: lista, todos, cuantos, cuales o "que" + plural.
_LISTADO_RE = _lre(r"\b(?:lista\w*|enumera\w*|relacion de|tod[oa]s|cuant[oa]s|cuales|list|all|every|how many|"
                         r"which \w+s|what \w+s|que [^\W\d_]{3,}s)\b")


def pide_listado(query: str) -> bool:
    return bool(_LISTADO_RE.search(fold(query or "")))


# Condicion numerica de un listado: "superan los 1.200 TEU", "por debajo de 10 metros", "more than 50".
_COND_RE = _lre(r"\b(?P<op>superan?|supera|mas de|por encima de|mayor(?:es)? (?:de|que)|exceed\w*|over|more than|"
                      r"above|greater than|por debajo de|menos de|inferior(?:es)? a|below|under|less than)\s+"
                      r"(?:(?:los|las|el|la|a|de|the)\s+)?(?P<n>\d{1,3}(?:\.\d{3})+|\d+(?:,\d+)?)\s*(?P<u>[^\W\d_]+)?")
_MENOR = ("por debajo", "menos", "inferior", "below", "under", "less")
_NUM_CELDA = _lre(r"(?<![\d.,-])(\d{1,3}(?:\.\d{3})+|\d+(?:,\d+)?)(?![\d-])")
_SI = frozenset({"si", "yes", "x", "✓", "✔"})
_NO = frozenset({"no", "-", "", "—", "–"})


def _numero(texto: str) -> float:
    return float(texto.replace(".", "").replace(",", "."))


def condicion_listado(query: str) -> tuple[bool, float, str] | None:
    """(pide menor que, umbral, unidad) de "superan los 1.200 TEU" o "por debajo de 10 metros"; None si no hay."""
    m = _COND_RE.search(fold(query or ""))
    if not m:
        return None
    return m.group("op").startswith(_MENOR), _numero(m.group("n")), m.group("u") or ""


def _cumple_condicion(texto: str, cond: tuple[bool, float, str]) -> bool:
    """El primer numero del texto (que no sea parte de una fecha o un codigo) cumple la condicion."""
    m = _NUM_CELDA.search(texto)
    if not m:
        return False
    v = _numero(m.group(1))
    return v < cond[1] if cond[0] else v > cond[1]


def tabla_filtrable(body: str, query: str, terms: set[str]) -> bool:
    """La seccion tiene una tabla con una columna que cumple la condicion del listado (ver _filtro_tabla)."""
    lines = (body or "").splitlines()
    cab_of: dict[int, str] = {}
    units: list[str] = []
    for li, line in enumerate(lines):
        cab = _cabecera_tabla(lines, li)
        if cab:
            cab_of[len(units)] = cab
            units.append(line.strip())
    return bool(cab_of) and bool(_filtro_tabla(query, terms, cab_of, units)[1])


def _filtro_tabla(query: str, terms: set[str], cab_of: dict[int, str], units: list[str]) -> tuple[str, list[int]]:
    """Listado sobre una columna de una tabla: filas cuya columna nombrada en la consulta cumple la condicion
    numerica ("superan los 1.200 TEU") o vale si en una columna de si/no ("con clausula reefer")."""
    cond = condicion_listado(query)
    for cab in dict.fromkeys(cab_of.values()):
        cols = [fold(x) for x in _celdas(cab)]
        filas = [i for i, c in cab_of.items() if c == cab]
        vals = [[fold(x) for x in _celdas(units[i])] for i in filas]
        if cond:
            unidad = {cond[2]} if cond[2] else set()
            js = [j for j, col in enumerate(cols) if unidad and _unit_hits(col, unidad)] or \
                 [j for j, col in enumerate(cols) if _unit_hits(col, terms)]
            for j in js:
                if sum(bool(_NUM_CELDA.fullmatch(v[j])) for v in vals if j < len(v)) >= 2:
                    sel = [i for i, v in zip(filas, vals) if j < len(v) and _NUM_CELDA.fullmatch(v[j])
                           and _cumple_condicion(v[j], cond)]
                    if sel:
                        return cab, sel
        else:
            for j, col in enumerate(cols):
                col_vals = {v[j] for v in vals if j < len(v)}
                if (_unit_hits(col, terms) and col_vals <= _SI | _NO and col_vals & _SI and col_vals & _NO):
                    return cab, [i for i, v in zip(filas, vals) if j < len(v) and v[j] in _SI]
    return "", []


FOCO_BONUS = 1.5  # una linea con terminos de la consulta dentro del trozo que prefiere el reranker
FOCO_BUDGET = 4  # trozos de la seccion ganadora que el reranker compara como mucho (incluido el ya puntuado)
FOCO_MIN_TROZOS = 3  # solo en secciones largas: en una corta la linea se elige bien por sus palabras


def _palabras(texto: str) -> str:
    """Texto plegado reducido a sus palabras separadas por un espacio (para comparar sin formato)."""
    return " ".join(WORD_RE.findall(fold(texto)))


def _en_foco(unidad: str, foco_f: str) -> bool:
    u = _palabras(unidad)
    return bool(u) and (u in foco_f or (len(u) > 40 and (u[:40] in foco_f or u[-40:] in foco_f)))


def _foco_reranker(ctx: Ctx, c: dict, query: str, terms: set[str]) -> str:
    """Trozo de la seccion que el reranker prefiere para la consulta ("" si cabe en un trozo o no hay reranker).
    Compara el trozo ya puntuado con los de mayor similitud y el de mas terminos, hasta FOCO_BUDGET."""
    if "rer_text" not in c or c.get("kind") == "decision":
        return ""
    rer = get_reranker_ctx(ctx.cfg)
    if rer is None:
        return ""
    ra, body = responde_a(c["body"] or "")
    trozos = chunk_body(_sin_markdown(body))
    if len(trozos) < FOCO_MIN_TROZOS:
        return ""
    pre = _prefijo(c["title"], c["description"], c["section"], ra)
    textos = [f"{pre}. {t}" if pre else t for t in trozos]
    sims = c.get("chunk_sims") or []
    if len(textos) <= FOCO_BUDGET:
        elegidos = list(range(len(textos)))
    else:
        lex = max(range(len(textos)), key=lambda k: _unit_hits(textos[k], terms))
        por_sim = sorted(range(len(sims)), key=lambda k: -sims[k])[:FOCO_BUDGET - 1] if len(sims) == len(textos) else []
        elegidos = list(dict.fromkeys(por_sim + [lex]))
    notas: dict[int, float] = {}
    k0 = textos.index(c["rer_text"]) if c["rer_text"] in textos else -1
    if k0 >= 0:
        notas[k0] = c["score_sem"]
        # Si el trozo ya puntuado lidera en similitud densa y en terminos lexicos, no hace falta re-puntuar
        # el resto de trozos con el cross-encoder (ahorra ~2 llamadas ONNX por consulta ganadora).
        if len(sims) == len(textos) and c["score_sem"] >= rer["mid"]:
            hits_t = [_unit_hits(t, terms) for t in textos]
            h0, s0 = hits_t[k0], sims[k0]
            elegidos = [k for k in elegidos if k == k0 or hits_t[k] > h0 or sims[k] >= s0 - 0.03]
    pend = [k for k in elegidos if k not in notas]
    if pend:
        try:
            for k, s in zip(pend, rerank_pairs(rer, [(consulta_modelo(query), textos[k]) for k in pend])):
                notas[k] = s
        except Exception:
            return ""
    return trozos[max(notas, key=lambda k: notas[k])] if notas else ""


def extract_passage(body: str, desc: str, terms: set[str], max_chars: int = ASK_MAX_CHARS,
                    query: str = "", sem: dict | None = None, head: str = "", must: set[str] | None = None,
                    weights: dict[str, float] | None = None, exactos: list | None = None, seccion: str = "",
                    foco: str = "", solo_foco: bool = False, ventana: int = 0) -> str | None:
    """Elige la frase o linea completa con mas terminos (y su continuacion si es corta).
    Los terminos que ya estan en `head` (titulo y seccion) pesan menos; en decisiones gana la linea
    "Decisión:" y pierde "Descartado:"; si hay `must` (una entidad de la consulta) o `exactos` (patrones de un
    codigo o version), el pasaje sale de alrededor de su mencion real. En tablas Markdown cada fila puntua con su
    cabecera y sale "cabecera + fila". Un numero de la consulta cuenta junto a su palabra ("paso 4" no es "dia 4").
    Si la consulta es solo el titulo (un codigo), sale el principio de la seccion; si el titulo de la seccion lleva
    un dato propio (version, fecha) que el pasaje no repite, va delante. Si hay empate y la capa semantica ya esta
    cargada, decide por similitud. `foco` es el trozo de la seccion que el reranker prefiere: sus lineas con algun
    termino de la consulta llevan FOCO_BONUS (en una seccion larga, el dato vive donde el reranker lo vio). Con
    `solo_foco`, la frase sale solo de las lineas del foco (si alguna lo esta): la zona gris ensena lo que el reranker
    puntuo, no una linea de otra parte de la nota que comparte una palabra suelta con la consulta. Con `ventana`
    (tope en caracteres), micro-ventana: la frase elegida mas la mejor otra linea del foco (sin foco, una vecina),
    en el orden del documento; una fila de tabla solo se junta con otra de su misma tabla."""
    foco_f = _palabras(foco) if foco else ""
    units: list[str] = []
    headers: set[int] = set()  # unidades que son cabecera de tabla Markdown (la siguiente linea es | --- |)
    cab_of: dict[int, str] = {}  # fila de datos -> cabecera de su tabla
    num_of: dict[int, str] = {}  # elemento de lista numerada -> su numero
    lines = (body or "").splitlines()
    for li, line in enumerate(lines):
        if _RESPONDE_A_RE.match(line):
            continue  # "Responde a:" sirve para encontrar la seccion, no es la respuesta
        is_header = (line.lstrip().startswith("|") and li + 1 < len(lines) and _TABLA_SEP.match(lines[li + 1]) is not None)
        cab = "" if is_header else _cabecera_tabla(lines, li)
        mnum = re.match(r"^\s*(\d+)[.)]\s+", line)
        line = re.sub(r"^\s*(?:[-*+]|\d+[.)])\s+", "", line).strip()
        line = re.sub(r"^#+\s*", "", line)
        if not line or not WORD_RE.search(re.sub(r"^[^:]{1,30}:", "", line)):
            continue  # vacia o solo una etiqueta ("Descartado:")
        if (DEC_SIN_SUSTITUIDO_ON and fold(line).startswith("decision:")
                and not (query and _PIDE_HISTORICO_RE.search(fold(query)))):
            line = _SUSTITUYE_DEC_RE.sub(".", line)
        if cab and len(cab) + 1 + len(line) > max_chars:
            # Fila de tabla que no cabe junto a su cabecera: por grupos de columnas, cada uno con su parte de la
            # cabecera (sin los nombres de columna la fila no se entiende).
            for sub_cab, sub_fila in _partir_fila(cab, line, max_chars):
                cab_of[len(units)] = sub_cab
                units.append(sub_fila)
        elif len(line) > max_chars and _pares(line):
            units.extend(_partir_pares(_pares(line), max_chars))  # fila "columna: valor" de un documento
        elif len(line) > max_chars:
            units.extend(s.strip() for s in _SENT_SPLIT.split(line) if s.strip())
        else:
            if is_header:
                headers.add(len(units))
            elif cab:
                cab_of[len(units)] = cab
            if mnum:
                num_of[len(units)] = mnum.group(1)
            units.append(line)
    if not units:
        return _cut_words((desc or "").strip(), max(max_chars, 1))
    head_ws = word_set(head)
    head_ws |= {_stem(w) for w in head_ws}
    pares = pares_numero(query)
    cal_q = calificadores(query) if query else {"meses": set(), "dias": set()}
    meses, dias = sorted(cal_q["meses"]), sorted(cal_q["dias"])
    nucleo = [fold(t) for t in tokenize_query(query)] if query else []
    solo_titulo = bool(nucleo) and all(t in head_ws or _stem(t) in head_ws for t in nucleo)
    ficha_exacta = bool(exactos) and any(rx.search(fold(head)) for rx in exactos)
    hits = []
    rel: list[float] = []  # nota de cada unidad sin el plus del foco del reranker (para listados)
    dentro = [_en_foco(u, foco_f) for u in units] if solo_foco and foco_f else []
    if not any(dentro):
        dentro = []
    for i, u in enumerate(units):
        if dentro and not dentro[i]:
            hits.append(-1e9)
            rel.append(-1e9)
            continue
        h = base = _weighted_hits(u, terms, head_ws, weights)
        if i in cab_of:
            h += 0.35 * _weighted_hits(cab_of[i], terms, head_ws, weights)  # la fila lleva el nombre de sus columnas
        fu = fold(u)
        h += next((b for pre, b in _DEC_LINE_BONUS if fu.startswith(pre)), 0.0)
        if must and must & word_set(u):
            h += 10.0  # el nombre tal cual: "las dos sedes" no es la "Sede Centro", ni "Arranotxo" es "Arrano"
        if exactos:
            h += 10.0 * sum(bool(rx.search(fu)) for rx in exactos) / len(exactos)
        if pares and (_tiene_par(fu, pares) or any(num_of.get(i) in nums for _, nums in pares)):
            h += 2.0
        if meses or dias:
            # Mes o dia que pide la pregunta ("en octubre", "los sabados"): el pasaje debe cubrirlo (si no, `ask` lo
            # descarta), asi que pesa como una entidad. "octubre" cubre tambien 2026-10-15 y 15/10/2026.
            fc = fold(f"{cab_of.get(i, '')} {u}")
            cub = sum(_cubre_mes(fc, n) for n in meses) + sum(_cubre_dia(fc, d) for d in dias)
            h += 10.0 * cub / (len(meses) + len(dias))
        rel.append(round(h, 6))
        if foco_f and base > 0 and _en_foco(u, foco_f):
            h += FOCO_BONUS
        hits.append(round(h, 6))
    best_hits = max(hits)
    tied = [i for i, h in enumerate(hits) if h == best_hits]
    # En parafrasis/bilingue sin solape lexico (best_hits <= 0.25, cubre el +0.2 de "Decision:"),
    # priorizar las lineas que realmente traen el tipo/subtipo de dato pedido.
    if CONSENSO_PARAFRASIS_ON and query and best_hits <= 0.25 and len(units) > 1:
        sub_q = subtipo_pedido(query)
        tipo_q = tipo_pedido(query)
        qf_p = fold(query)
        if not tipo_q and any(k in qf_p for k in ("fraction", "share", "percent", "porcentaje", "deductible", "franquicia")):
            tipo_q = "cifra"
        if sub_q:
            con_sub = [i for i, u in enumerate(units) if hits[i] > -1e9 and cumple_subtipo(u, sub_q)]
            if con_sub:
                tied = con_sub
        elif tipo_q:
            con_t = [i for i, u in enumerate(units) if hits[i] > -1e9 and cumple_tipo(u, tipo_q)]
            if con_t:
                tied = con_t
    best = tied[0]
    if (len(tied) > 1 and sem is not None and query
            and not ((solo_titulo or ficha_exacta) and len(tied) == len(units))):
        try:
            # Dentro del trozo del reranker (unos 450 caracteres) se comparan todas sus lineas empatadas.
            tied = tied[:2 * PASSAGE_TIE_BUDGET if dentro else PASSAGE_TIE_BUDGET]
            vecs = embed_texts(sem, [sem["p_prefix"] + units[i] for i in tied])
            best = tied[int((vecs @ _vector_consulta(sem, query)).argmax())]
        except Exception:
            best = tied[0]
    tabla = cab_of.get(best) or (units[best] if best in headers else "")
    filas: list[int] = []
    filtradas: list[int] = []
    if LISTADO_FILTRO_ON and query and not solo_foco and pide_listado(query):
        # Listado con condicion sobre una columna (numero o si/no): esas filas, aunque la mejor linea sea otra.
        cab_f, filtradas = _filtro_tabla(query, terms, cab_of, units)
        if filtradas:
            tabla = cab_f
    if filtradas:
        filas = filtradas
    elif tabla and query and not solo_foco and pide_listado(query):
        # Listado sobre una tabla: las filas que casan igual de bien que la mejor (en su orden), no solo una.
        cand = [i for i, cab in cab_of.items() if cab == tabla and rel[i] > -1e9
                and _weighted_hits(units[i], terms, head_ws, weights) > 0
                and not _celda_pedida_vacia(cab, units[i], terms)]
        # Sin el plus del foco: el trozo que puntuo el reranker no hace mejor a una fila que a otra igual.
        tope = max((rel[i] for i in cand), default=0.0)
        filas = sorted(i for i in cand if rel[i] >= tope - 1e-6)[:LISTADO_FILAS]
    if len(filas) < (1 if filtradas else 2):
        filas = []
        if best in cab_of and _celda_pedida_vacia(cab_of[best], units[best], terms):
            return None  # la fila tiene la columna que se pregunta, pero vacia: la tabla no tiene ese dato
        if best not in cab_of and _par_pedido_vacio(units[best], terms):
            return None  # igual en una fila "columna: valor" de un documento
    if ficha_exacta and len(set(hits)) == 1:
        solo_titulo = True  # ficha del codigo sin ninguna linea que destaque: desde el principio
    text = units[best]
    if filas:
        text = tabla
        for i in filas:
            if len(text) + 1 + len(units[i]) > LISTADO_MAX_CHARS:
                break
            text = f"{text} {units[i]}"
    elif best in headers:
        # Una cabecera de tabla sola no dice nada: se anaden las filas de datos que quepan.
        j = best + 1
        while j < len(units) and units[j].startswith("|") and len(text) + 1 + len(units[j]) <= max_chars:
            text = f"{text} {units[j]}"
            j += 1
    elif best in cab_of:
        # Fila ganadora con su cabecera: sin los nombres de columna la fila no se entiende. Nunca otra fila.
        if len(cab_of[best]) + 1 + len(text) <= max_chars:
            text = f"{cab_of[best]} {text}"
    elif solo_titulo:
        # La consulta es solo el titulo ("BRZ-1423"): la ficha entera, desde el principio, hasta donde quepa.
        j = best + 1
        while j < len(units) and len(text) + 1 + len(units[j]) <= max_chars:
            text = f"{text} {units[j]}"
            j += 1
    elif ((len(text) < 70 or (CONSENSO_PARAFRASIS_ON and best_hits <= 0.25 and not solo_foco and not ventana))
          and best + 1 < len(units) and len(text) + 1 + len(units[best + 1]) <= max_chars):
        text = f"{text} {units[best + 1]}"
    if (DEC_PORQUE_ON and query and not solo_foco and not ventana
            and fold(text).startswith("decision:") and _PIDE_PORQUE_RE.search(fold(query))):
        pq = next((u for u in units if fold(u).startswith(("por que:", "motivo:", "razon:"))), "")
        if pq and pq not in text:
            if len(text) + 1 + len(pq) <= max(max_chars, ASK_HARD_CAP if max_chars > CITA_MAX_CHARS else max_chars):
                text = f"{text} {pq}"
            elif max_chars <= CITA_MAX_CHARS:
                text = pq
    if ventana and not filas and not solo_titulo and best not in headers:
        cab = cab_of.get(best, "")
        cerca = [j for j in (range(len(units)) if dentro else (best - 1, best + 1))
                 if 0 <= j < len(units) and j != best and (not dentro or dentro[j]) and j not in headers
                 and cab_of.get(j, "") == cab and units[j] not in text]
        if cerca:
            # La mejor otra linea; a igualdad, la mas cercana (un dato partido en dos lineas seguidas).
            j = max(cerca, key=lambda k: (hits[k], -abs(k - best)))
            pre = f"{cab} " if cab and text.startswith(f"{cab} ") else ""
            nucleo = text[len(pre):]
            junto = pre + (f"{units[j]} {nucleo}" if j < best else f"{nucleo} {units[j]}")
            if len(junto) <= ventana:
                text = junto
    if len(meses) >= 2 and not solo_foco:
        # Comparacion entre meses ("en febrero frente a mayo"): si el pasaje solo cubre uno, se anade la mejor linea
        # que cubre cada mes que falta.
        for n in meses:
            if _cubre_mes(fold(text), n):
                continue
            otras = [i for i in range(len(units)) if i != best and hits[i] > -1e9 and _cubre_mes(fold(units[i]), n)]
            if otras:
                i = max(otras, key=lambda k: hits[k])
                extra = f"{cab_of[i]} {units[i]}" if i in cab_of and cab_of[i] not in text else units[i]
                if len(text) + 1 + len(extra) <= ASK_HARD_CAP:
                    text = f"{text} {extra}"
    cap = max_chars if len(text) <= max_chars else min(ASK_HARD_CAP, max(max_chars, len(text)))
    sec = (seccion or "").strip()
    fq, ft = fold(query), fold(text)
    if sec and any(d not in ft and d not in fq for d in _DATO_TITULO.findall(fold(sec))):
        return f"{sec}: {_cut_words(text, cap)}"
    return _cut_words(text, cap)


def _flags(c: dict, ctx: Ctx) -> str:
    flags = []
    if c["status"] == "overturned":
        flags.append(f"[ANULADA->{c['superseded_by']}]")
    refs = json.loads(c["referenced_paths"]) if c["referenced_paths"] else []
    if is_stale_in_git(ctx.code_repo, c["verified_commit"], refs, ctx.git_cache):
        flags.append("[REVISAR:código]")
    age = days_since_date(c["confirmada"]) if (c["kind"] == "nota" and "historico" not in c["file"].lower()) else 0
    if age > DIAS_CADUCA:
        flags.append(f"[REVISAR:{age}d]")
    if c.get("cita_anulada"):
        flags.append("[REVISAR:cita una decisión anulada]")
    if _en_cuarentena(ctx, c):
        flags.append(motivo_cuarentena(c))
    return (" " + " ".join(flags)) if flags else ""


def _en_cuarentena(ctx: Ctx, c: dict) -> bool:
    """F43: el documento esta en cuarentena (nunca sale FIRME)."""
    return c["id"] in ctx.cuarentena


def _mayusculas(query: str) -> set[str]:
    """Palabras que el usuario escribe con mayuscula en mitad de la frase (nombres propios), plegadas."""
    out = set()
    for mt in re.finditer(r"[^\W\d_]+", query or ""):
        w = mt.group(0)
        before = query[:mt.start()].rstrip(" \t\"'«(*-")
        if len(w) >= 3 and w[0].isupper() and not w.isupper() and before and before[-1] not in ".?!¿¡:\n":
            out.add(fold(w))
    return out


def calificadores(query: str) -> dict:
    """Meses y dias de la semana que la pregunta exige ("los sabados", "en oct")."""
    ws = WORD_RE.findall(fold(query))
    dias = {DIA_NUM[w[:-1] if w not in DIA_NUM and w[:-1] in DIA_NUM else w] for w in ws
            if w in DIA_NUM or w[:-1] in DIA_NUM}
    return {"meses": {MES_NUM[w] for w in ws if w in MES_NUM}, "dias": dias}


_DIA_ALT = "|".join(f for grupo in DIAS_SEMANA for f in grupo)


def _cubre_dia(tf: str, d: int) -> bool:
    ws = set(WORD_RE.findall(tf))
    if any(f in ws or f + "s" in ws for f in DIAS_SEMANA[d]):
        return True
    if re.search(r"todos los dias|a diario|cada dia|diariamente|\bdiario\b|every day|\bdaily\b", tf):
        return True
    if d >= 5 and re.search(r"fines? de semana|weekends?", tf):
        return True
    if d <= 4 and re.search(r"laborables|entre semana|weekdays", tf):
        return True
    for m in re.finditer(rf"\b({_DIA_ALT})s?\s*(?:a|al|-|–|hasta|to)\s*({_DIA_ALT})s?\b", tf):
        a, b = DIA_NUM[m.group(1)], DIA_NUM[m.group(2)]
        if (a <= d <= b) if a <= b else (d >= a or d <= b):
            return True
    return False


def _mes_numerico(tf: str, n: int) -> bool:
    """El texto plegado trae una fecha numerica del mes n (2026-04, 2026-04-15, 15/04/2026)."""
    mm = f"{n:02d}"
    return re.search(rf"\b\d{{4}}-{mm}(?:-\d{{2}})?\b|\b\d{{1,2}}/0?{n}/\d{{2,4}}\b", tf) is not None


def _cubre_mes(tf: str, n: int) -> bool:
    return bool(set(WORD_RE.findall(tf)) & set(MESES[n - 1])) or _mes_numerico(tf, n)


def falta_calificador(tf: str, cal: dict, ids: list[dict]) -> str:
    """Primer calificador explicito de la pregunta que el texto (plegado) no cubre; "" si los cubre todos."""
    for i in ids:
        if not i["rx"].search(tf):
            return i["texto"]
    for n in sorted(cal["meses"]):
        if not _cubre_mes(tf, n):
            return MESES[n - 1][0]
    for d in sorted(cal["dias"]):
        if not _cubre_dia(tf, d):
            return DIAS_SEMANA[d][0]
    return ""


_INTERROGATIVOS = frozenset({
    "cuanto", "cuanta", "cuantos", "cuantas", "cuando", "donde", "quien", "quienes",
    "como", "cual", "cuales", "que", "what", "when", "where", "who", "how", "which", "why", "whose", "whom",
})


_URL_MAIL_RE = _lre(r"\S+@\S+|https?://\S+|\bwww\.\S+")


def _es_entidad(ctx: Ctx, tok: str, minimo: int = 2) -> bool:
    """Nombre propio del corpus: escrito con mayuscula en mitad de frase al menos `minimo` veces y nunca en minuscula."""
    if len(tok) < 3 or any(ch.isdigit() for ch in tok) or fold(tok) in _INTERROGATIVOS:
        return False
    try:
        rows = ctx.conn.execute("SELECT d.body, d.title, d.section FROM docs_fts JOIN docs d ON d.id = docs_fts.id "
                                "WHERE docs_fts MATCH ? LIMIT 30", (fts_phrase(tok),)).fetchall()
    except sqlite3.OperationalError:
        return False
    rx = re.compile(r"(^|[^\w])(" + re.escape(fold(tok)) + r")(?!\w)", re.I | re.M)
    cap = ini = 0
    for row in rows:
        text = strip_accents(" ".join(x for x in row if x))  # sin acentos pero conservando mayusculas
        if "@" in text or "://" in text or "www." in text:
            text = _URL_MAIL_RE.sub(" ", text)  # correos y webs van siempre en minuscula
        for mt in rx.finditer(text):
            if mt.group(2)[0].islower():
                return False  # una sola aparicion en minuscula ya descarta que sea nombre propio
            pos = mt.start(2)
            j = pos - 1
            while j >= 0 and text[j] in " \t\"'«(*-":
                j -= 1
            if j < 0 or text[j] in ".:!?¿¡\n#" or (pos > 0 and text[pos - 1] == "\n"):
                ini += 1  # inicio de frase o de linea: ahi la mayuscula no dice nada por si sola
            else:
                cap += 1
    # minimo 1: el usuario ya la escribio con mayuscula; basta que el corpus nunca la escriba en minuscula.
    return cap >= minimo if minimo > 1 else cap + ini >= 1


# En ingles los meses y los dias van con mayuscula; en espanol no, y "Abril" o "Mayo" pueden ser un nombre.
_FECHA_EN = frozenset({"january", "february", "april", "june", "july", "august", "september", "october", "november",
                       "december", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"})


# Titulo contenedor: una entidad que sale en el titulo de muchas notas ("Conversation between A and B, session 3",
# "Cliente X - visita 4") no distingue ninguna; para ella el filtro de entidad mira la seccion y el cuerpo.
FILTRO_CONTENEDOR = True
CONTENEDOR_MIN = 0.30  # fraccion de notas (archivos) con la entidad en el titulo
CONTENEDOR_MIN_NOTAS = 3


def _entidades_contenedor(ctx: Ctx, ents: list[str]) -> set[str]:
    """Entidades de la consulta que salen en el titulo de mas del 30 % de las notas (y de 3 como minimo)."""
    if not FILTRO_CONTENEDOR or not ents:
        return set()
    rows = ctx.conn.execute("SELECT title, COUNT(DISTINCT file) FROM docs GROUP BY title").fetchall()
    total = ctx.conn.execute("SELECT COUNT(DISTINCT file) FROM docs").fetchone()[0] or 0
    out = set()
    for e in ents:
        terms, pre = _query_terms([e], ctx.syn), fold(e)[:4]
        n = sum(k for t, k in rows if pre in fold(t or "") and _unit_hits(t or "", terms))
        if n >= CONTENEDOR_MIN_NOTAS and n > CONTENEDOR_MIN * total:
            out.add(e)
    return out


def _nombres_ausentes(ctx: Ctx, query: str) -> list[str]:
    """Palabras con mayuscula en mitad de frase que no salen ni una vez en la memoria: entidades que faltan."""
    out = []
    for mt in re.finditer(r"[^\W\d_]+", query):
        w = mt.group(0)
        if len(w) < 3 or not w[0].isupper() or w.isupper() or fold(w) in _FECHA_EN:
            continue  # siglas (HTTPS, PDF) y meses o dias en ingles ("April") no son nombres propios
        before = query[:mt.start()].rstrip(" \t\"'«(*-")
        if not before or before[-1] in ".?!¿¡:\n":
            continue  # inicio de frase: ahi la mayuscula no dice nada
        q = " OR ".join(f for f in (fts_phrase(t) for t in _query_terms([w], ctx.syn)) if f)
        try:
            if q and ctx.conn.execute("SELECT 1 FROM docs_fts WHERE docs_fts MATCH ? LIMIT 1", (q,)).fetchone():
                continue
        except sqlite3.OperationalError:
            continue
        out.append(w)
    return out


# Palabras funcionales frecuentes (plegadas) para saber en que idioma va un texto. Sin las que comparten ambos.
_FUNC_ES = frozenset({"el", "la", "los", "las", "del", "que", "en", "por", "para", "con", "una", "es", "se", "al",
                      "lo", "como", "cual", "cuales", "donde", "cuando", "cuanto", "cuanta", "cuantos", "cuantas",
                      "quien", "quienes", "esta", "este", "hay", "son", "tiene", "tienen", "su", "sus", "y", "de",
                      "un", "le", "les", "pero", "mas", "muy", "sin", "sobre", "entre", "hasta", "desde"})
_FUNC_EN = frozenset({"the", "of", "and", "to", "in", "is", "are", "was", "were", "what", "which", "when", "where",
                      "who", "whom", "how", "does", "do", "did", "for", "with", "an", "on", "at", "by", "from", "this",
                      "that", "these", "those", "it", "its", "have", "our", "we", "my", "your", "be", "been", "there",
                      "their", "they", "into", "about", "after", "before", "than", "should", "would", "could", "will"})


def idioma(texto: str) -> str:
    """"es", "en" o "" (no se sabe) por sus palabras funcionales."""
    ws = WORD_RE.findall(fold(texto))
    es, en = sum(w in _FUNC_ES for w in ws), sum(w in _FUNC_EN for w in ws)
    return "es" if es > en else "en" if en > es else ""


def idioma_corpus(ctx: Ctx) -> str:
    """Idioma dominante de la memoria (documentos con palabras funcionales de cada idioma); "" si va mezclado."""
    if getattr(ctx, "_idioma", None) is None:
        ctx._idioma = ""
        if _vocab(ctx):
            todas = sorted(_FUNC_ES | _FUNC_EN)
            rows = ctx.conn.execute(f"SELECT term, doc FROM temp.docs_vocab WHERE term IN ({','.join('?' * len(todas))})",
                                    todas).fetchall()
            es = sum(d for t, d in rows if t in _FUNC_ES)
            en = sum(d for t, d in rows if t in _FUNC_EN)
            ctx._idioma = "es" if es > 0 and es >= 2 * en else "en" if en > 0 and en >= 2 * es else ""
    return ctx._idioma


def _cognado(ctx: Ctx, palabra: str) -> bool:
    """La memoria tiene una palabra con la misma raiz ("North" -> "norte", "Production" -> "produccion")."""
    f = fold(palabra)
    if len(f) < 5:
        return False
    raiz = f[:max(4, min(len(f) - 2, 6))]
    try:
        return ctx.conn.execute("SELECT 1 FROM docs_fts WHERE docs_fts MATCH ? LIMIT 1",
                                (fts_phrase(raiz, True),)).fetchone() is not None
    except sqlite3.OperationalError:
        return False


def _apellidos(query: str, ents: list[str]) -> set[str]:
    """Entidades que van justo detras de otra entidad en la consulta (el apellido de "Hugo Salcedo")."""
    folded = {fold(e): e for e in ents}
    words = list(re.finditer(r"[^\W\d_]+", query or ""))
    out = set()
    for a, b in zip(words, words[1:]):
        fa, fb = fold(a.group(0)), fold(b.group(0))
        if fa in folded and fb in folded and fa != fb and not query[a.end():b.start()].strip():
            out.add(folded[fb])
    return out


# Tipo de dato que la pregunta pide de forma explicita (espanol e ingles, sobre la consulta plegada). "cuando" y
# "when" solo al principio o tras desde/hasta/para: en mitad de la frase suelen ser conjuncion ("que hago cuando...").
# Primero las palabras interrogativas y despues los sustantivos: "desde cuando vale la tarifa" pide una fecha.
_PIDE_TIPO = (
    ("version", _lre(r"\b(?:que|cual|which|what)\s+(?:version|release)\b")),
    ("fecha", _lre(r"(?:^|[¿¡]|\b(?:desde|hasta|para|since|until)\s)\s*(?:cuando|when)\b|"
                         r"\b(?:que|what)\s+(?:dia|hora|mes|ano|day|time|month|year)\b")),
    ("cifra", _lre(r"\bcuant[oa]s?\b(?!\s+(?:a|antes|mas|menos)\b)|\bhow (?:much|many)\b")),
    ("fecha", _lre(r"\b(?:fecha|date)\b")),
    ("cifra", _lre(r"\b(?:importe|precio|coste|costo|cuesta|cuestan|tarifa|price|cost|costs|amount|fee)\b")),
)
_NUM_EN = {"one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve",
           "twenty", "hundred", "thousand", "dozen", "half"}
_PALABRAS_CIFRA = set(NUM_PALABRAS) | _NUM_EN | {"un", "una", "medio", "media", "cien", "mil", "millon", "millones"}
_PALABRAS_FECHA = (set(MES_NUM) | set(DIA_NUM) | {d + "s" for d in DIA_NUM} | {
    "hoy", "manana", "ayer", "semana", "semanas", "mes", "meses", "ano", "anos", "trimestre", "quincena", "dia",
    "dias", "diario", "today", "tomorrow", "yesterday", "week", "weeks", "month", "months", "year", "years", "day",
    "days", "daily", "weekly", "monthly"})


def tipo_pedido(query: str) -> str:
    """"version", "cifra", "fecha" o "" segun lo que la pregunta pide explicitamente."""
    f = fold(query).strip()
    return next((t for t, rx in _PIDE_TIPO if rx.search(f)), "")


# Premisa desmentida: la consulta da por hecho algo (sin negarlo ella misma) y la frase del pasaje que habla de eso
# dice que no existe, se quito o ya no se hace. Marcas fijadas el 2026-12-09 solo con las baterias de desarrollo:
# "nunca" se retiro porque alli limita reglas ("nunca mas de 48 h") y no niega que algo exista.
_DESMIENTE_RE = _lre(
    r"\b(?:no hay|ya no|no se (?:usa|hace|ofrece|imprime|traduce|cobra)|se elimin\w*|eliminad\w*|se quit\w*|"
    r"suprimid\w*|se suprim\w*|dej\w+ de|no existe\w*|cancelad\w*|se cancel\w*|no longer|removed|discontinued|"
    r"there is no|no (?:es|esta|son|estan) (?:disponible|vigente)\w*)\b")
# Fase B (2026-12-10, desarrollo): el servicio existe pero no funciona ("la ruta no sale los sabados"). Solo
# desmiente si la consulta usa ese mismo verbo: "a que hora abre ... y no sale ninguna ruta" no niega que abra.
_DESMIENTE_VERBO_RE = _lre(r"\b(?:no|(?:does|do) not)\s+(sale|salen|abre|abren|funciona|funcionan|circula|"
                                 r"circulan|opera|operan|atiende|atienden|run|runs|open|opens|operate|operates)\b")
_CONSULTA_NIEGA_RE = _lre(r"\b(?:no|ya no|nunca|sin|dej\w+ de|elimin\w*|quit\w*|not|no longer|never)\b")
# Ola 3 (idea 3): "sin" no niega ("el modo sin conexion" es un nombre), y "se retira" o "aplazado" desmienten.
_CONSULTA_NIEGA_V2_RE = _lre(r"\b(?:no|ya no|nunca|dej\w+ de|elimin\w*|quit\w*|retir\w*|aplaz\w*|not|no longer|"
                                   r"never)\b")
_DESMIENTE_V2_RE = _lre(r"\b(?:se retir\w*|retirad[oa]s?|se aplaz\w*|aplazad[oa]s?)\b")
# Ola 5 (PREMISA_V3_ON): "no tiene", "prohibido", "carece de" tambien desmienten una premisa positiva;
# y una pregunta con premisa negativa ("¿Por que se elimino/suspendio/dejo de/denego X?") queda desmentida
# si el pasaje afirma que X se mantiene, sigue, se celebro o fue concedida/aprobada.
_DESMIENTE_V3_RE = _lre(
    r"\b(?:no tiene\w*|prohibid[oa]s?|vetad[oa]s?|carece\w* de|no cuenta con|"
    r"prohibited|forbidden|banned|does not have|has no)\b")
_PREMISA_NEG_Q_RE = _lre(
    r"\b(?:por que|porque|cuando|why|when)\b.*\b(?:"
    r"elimin\w*|suprim\w*|suspend\w*|cancel\w*|retir\w*|dej\w+ de|deneg\w*|rechaz\w*|cerr\w*|prohib\w*|quit\w*|"
    r"removed|cancelled|canceled|stopped|denied|banned|closed|discontinued)\b")
_AFIRMA_V3_RE = _lre(
    r"\b(?:se mantiene\w*|sigue\w*|se sigue\w*|rechaz\w* (?:retirar|quitar|eliminar|suprimir|cancelar)|"
    r"se celebr\w* con normalidad|se celebr\w*|concedid[oa]s?|aprobad[oa]s?|continua\w*|permanece\w*|"
    r"remains|continues|was granted|was approved|was held|still (?:produces|runs|operates|makes|keeps))\b")
_ANTONIMOS_V3 = (("activad", "desactivad"), ("habilitad", "deshabilitad"))
_PREMISA_WH_RE = _lre(r"\b(?:por que|porque|como|cuando|donde|quien(?:es)?|cuant[oa]s?|que|cual(?:es)?|why|how|when|where|who|what|which)\b")
_SIN_EXCLUSION_RE = _lre(r"\bsin\s+([^\W\d_]{4,})")
_FRASE_RE = _lre(r"(?<=[.!?;:|])\s+")


def premisa_desmentida(query: str, passage: str) -> str:
    """Frase del pasaje que niega lo que la consulta da por hecho (comparte con ella una palabra), o ""."""
    if not passage:
        return ""
    qf = fold(query)
    pf = fold(passage)
    # Premisa negativa en la pregunta ("¿Por que se elimino/suspendio/denego X?") desmentida por afirmacion en el pasaje.
    if PREMISA_V3_ON and _PREMISA_NEG_Q_RE.search(qf):
        if _AFIRMA_V3_RE.search(pf):
            toks = tokenize_query(query)
            for frase in _FRASE_RE.split(pf):
                if _AFIRMA_V3_RE.search(frase) and any(_unit_hits(frase, _query_terms([t], {})) for t in toks):
                    return frase.strip()
        return ""
    if any(k in qf for k in ("no", "nunca", "sin", "dej", "elimin", "quit", "retir", "aplaz", "never")):
        if (_CONSULTA_NIEGA_V2_RE if PREMISA_V2_ON else _CONSULTA_NIEGA_RE).search(qf):
            return ""
    if any(k in pf for k in ("no ", "elimin", "quit", "suprim", "dej", "cancel", "remov", "discontin",
                             "retir", "aplaz", "prohib", "vetad", "carec", "forbid", "banned", "has no",
                             "desactiv", "deshabilit", "sin ")):
        toks = tokenize_query(query)
        raices_q = {_stem(w) for w in WORD_RE.findall(qf)}
        sin_q = {_stem(m.group(1)) for m in re.finditer(r"\bsin\s+([^\W\d_]{3,})", qf)}
        q_sin_alt = (" o " not in qf and not re.search(r"\bsi\s+(?:esta|sigue|es)\b", qf)
                     and bool(_PREMISA_WH_RE.search(qf)))
        toks_raices = {_stem(fold(t)) for t in toks if len(fold(t)) >= 4 and fold(t) not in _INTERROGATIVOS}
        for frase in _FRASE_RE.split(pf):
            m_v3 = _DESMIENTE_V3_RE.search(frase) if PREMISA_V3_ON else None
            if m_v3 and sin_q:
                # Si la consulta ya dice "sin <X>" ("limpiezas sin copago"), "no tiene(n) <X>" la confirma.
                cola_v3 = frase[m_v3.end():m_v3.end() + 40]
                if any(_stem(w) in sin_q for w in WORD_RE.findall(cola_v3)[:4]):
                    m_v3 = None
            ant_v3 = False
            if PREMISA_V3_ON and q_sin_alt:
                for pos_a, neg_b in _ANTONIMOS_V3:
                    if re.search(rf"\b{pos_a}\w*", qf) and re.search(rf"(?<!no )\b{neg_b}\w*", frase):
                        ant_v3 = True
                        break
            sin_excl_v3 = False
            if PREMISA_V3_ON and not sin_q and "sin " in frase:
                for ms in _SIN_EXCLUSION_RE.finditer(frase):
                    if _stem(ms.group(1)) in toks_raices:
                        sin_excl_v3 = True
                        break
            niega = (_DESMIENTE_RE.search(frase)
                     or (PREMISA_V2_ON and _DESMIENTE_V2_RE.search(frase))
                     or bool(m_v3) or ant_v3 or sin_excl_v3
                     or any(_stem(m.group(1)) in raices_q for m in _DESMIENTE_VERBO_RE.finditer(frase)))
            if niega and any(_unit_hits(frase, _query_terms([t], {})) for t in toks):
                return frase.strip()
    return _par_contradicho(query, passage)


def _par_contradicho(query: str, passage: str) -> str:
    """Frase del pasaje que da otro numero a la misma palabra que la consulta ("paquete de ocho" frente a "el paquete
    de cuatro sesiones"), sin que el pasaje tenga en ningun sitio el par pedido; o "". Fase B, 2026-12-10."""
    pares = pares_numero(query)
    f = fold(passage)
    if not pares or _tiene_par(f, pares):
        return ""
    num = "|".join(sorted(NUM_PALABRAS, key=len, reverse=True))
    for raiz, nums in pares:
        rx = re.compile(rf"\b{re.escape(raiz)}\w*\s+(?:(?:de|del)\s+)?(\d{{1,3}}|{num})\b")
        for frase in _FRASE_RE.split(f):
            m = rx.search(frase)
            if m and m.group(1) not in nums:
                return frase.strip()
    return ""


def cumple_tipo(texto: str, tipo: str) -> bool:
    """El texto contiene un dato del tipo pedido: version x.y, alguna cifra (o numero escrito) o algo de fecha."""
    if not tipo:
        return True
    f = fold(texto)
    if tipo == "version":
        return re.search(r"\d+\.\d+", f) is not None
    ws = set(WORD_RE.findall(f))
    if tipo == "cifra":
        return re.search(r"\d|[€$£%]", f) is not None or bool(ws & _PALABRAS_CIFRA)
    return re.search(r"\d", f) is not None or bool(ws & _PALABRAS_FECHA)


# Subtipos estrictos (Fase B, fijados el 2026-12-10 solo con las baterias de desarrollo): "a que hora" pide una
# hora de reloj y "cuanto cuesta" un importe. Un pasaje con otra cifra ("24 pares", "13:30 del 23") no contesta, ni
# siquiera con nota alta del reranker: se prueba otra seccion aceptada y, si ninguna lo trae, no se responde.
_PIDE_SUBTIPO = (
    ("hora", _lre(r"\bque hora\b|\bwhat time\b")),
    ("importe", _lre(r"\bcuant[oa]s? (?:cuesta\w*|cobra\w*|vale\w*|se paga\w*|paga\w*)\b|"
                           r"\b(?:precio|importe|tarifa|coste|costo|price|cost|fee)s?\b|\bhow much (?:does|do|is|are)\b")),
)
_IMPORTE_V3 = _lre(
    r"\bcuant[oa]s? (?:cost[oa]\w*|cobr[oa]\w*|val[io]\w*|se pag[ao]\w*|pag[ao]\w*|encarec\w*|gast[ao]\w*|abon[ao]\w*)\b"
    r"|\bhow much (?:cheaper|more|less|did|was|were)\b")
_PIDE_PUNTUACION = _lre(r"\b(?:puntuacion|calificacion|score|rating)\b")
_NUM_RELOJ = "una|dos|tres|cuatro|cinco|seis|siete|ocho|nueve|diez|once|doce"
_CUMPLE_SUBTIPO = {
    "hora": _lre(rf"\b\d{{1,2}}[:.h]\d{{2}}\b|\b\d{{1,2}} ?h\b|\b\d{{1,2}} ?(?:am|pm)\b|"
                       rf"\blas (?:\d{{1,2}}|{_NUM_RELOJ})\b|\bmediodia\b|\bmedianoche\b|\bnoon\b|\bmidnight\b"),
    "importe": _lre(r"\d[\d.,]*\s*(?:€|eur\b|euros?\b|\$|usd\b|£|centimos?\b)|(?:€|\$|£)\s?\d|"
                          r"\b(?:importe|precio|tarifa|coste|total|price|cost)\w*\s*:?\s*\d|"
                          r"\bgratis\b|\bgratuit\w*|\bsin coste\b|\bfree\b|\bno (?:se )?cobra\b"),
    "puntuacion": _lre(r"\b(?:puntos?|ptos?|pts|estrellas?|stars?|puntuacion|calificacion|score|rating)\b"
                       r"|\d\s*/\s*(?:5|10|100)\b|\bsobre\s+(?:5|10|100)\b"),
}


# Ola 3 (idea 2): otros nombres de un importe, solo los que siempre son dinero (nomina, alquiler, fianza o multa
# pueden ser un banco, una gestoria o "dos mensualidades": la ablacion v1 perdio 3 aciertos con ellos) y solo si la
# pregunta pide la cantidad ("cuanto", "que sueldo", "cual es la cuota").
_IMPORTE_V2_NOMBRES = r"(?:sueldo|salario|cuota|honorario)s?"
_IMPORTE_V2 = _lre(rf"\b(?:cuant[oa]s?|how much)\b.*\b{_IMPORTE_V2_NOMBRES}\b|"
                         rf"\b(?:que|cual(?:es)?(?: es| son)?(?: el| la| los| las)?)\s+{_IMPORTE_V2_NOMBRES}\b")


def subtipo_pedido(query: str) -> str:
    """"hora", "importe", "puntuacion" o "" (ver _PIDE_SUBTIPO)."""
    f = fold(query)
    if not any(k in f for k in ("hora", "time", "cuant", "precio", "importe", "tarifa", "cost", "price", "fee",
                                "how much", "sueldo", "salario", "cuota", "honorario",
                                "puntuacion", "calificacion", "score", "rating")):
        return ""
    sub = next((t for t, rx in _PIDE_SUBTIPO if rx.search(f)), "")
    if not sub and IMPORTE_V3_ON and _IMPORTE_V3.search(f):
        sub = "importe"
    if (not sub and IMPORTE_V2_ON and _IMPORTE_V2.search(f) and tipo_pedido(query) not in ("fecha", "version")
            and not (("quien" in f or "who" in f) and _QUIEN_RE.search(f))):
        sub = "importe"
    if not sub and IMPORTE_V3_ON and _PIDE_PUNTUACION.search(f):
        sub = "puntuacion"
    return sub


_PERIODO_TARIFA = (
    ("ano", _lre(r"\b(?:al ano|por ano|anual(?:es|mente)?|cada ano|per year|yearly|annual(?:ly)?)\b")),
    ("mes", _lre(r"\b(?:al mes|por mes|mensual(?:es|mente)?|cada mes|per month|monthly)\b")),
    ("dia", _lre(r"\b(?:al dia|por dia|diari[oa]s?|cada dia|per day|daily)\b")),
    ("hora", _lre(r"\b(?:por hora|a la hora|cada hora|per hour|hourly)\b")),
)
_PIDE_FUTURO_RE = _lre(r"\b(?:proxim[oa]|siguiente|previst[oa]|programad[oa]|next|upcoming|scheduled)\b")
_SOLO_PASADO_RE = _lre(r"\b(?:ultim[oa]|anterior|pasad[oa]|last|previous)\b")
_MARCA_FUTURO_RE = _lre(r"\b(?:proxim[oa]|siguiente|previst[oa]|programad[oa]|pendiente|planificad[oa]|next|upcoming|scheduled)\b")


def cumple_coherencia_temporal(texto: str, query: str, tipo: str, sub: str) -> bool:
    """Coherencia de periodo en tarifas ("al ano" vs "al mes") y de direccion temporal ("proximo" vs "ultimo")."""
    if not PERIODO_TARIFA_ON:
        return True
    qf, pf = fold(query), fold(texto)
    if sub == "importe":
        pq = next((k for k, rx in _PERIODO_TARIFA if rx.search(qf)), "")
        if pq:
            p_en_texto = {k for k, rx in _PERIODO_TARIFA if rx.search(pf)}
            if p_en_texto and pq not in p_en_texto:
                return False
    if tipo == "fecha" and _PIDE_FUTURO_RE.search(qf) and not _SOLO_PASADO_RE.search(qf):
        if _SOLO_PASADO_RE.search(pf) and not _MARCA_FUTURO_RE.search(pf):
            return False
    return True


def cumple_subtipo(texto: str, sub: str) -> bool:
    return not sub or _CUMPLE_SUBTIPO[sub].search(fold(texto)) is not None


# Ola 3 (idea 2), unidad contada: "cuantos/cuantas/how many <nombre>" pide un numero de ese nombre. El pasaje debe
# traer un numero a 3 palabras o menos del nombre (o de su unidad); en una tabla basta el nombre en la cabecera y un
# numero en la fila. Fijado con dev y el estres; no se aplica si la consulta va en otro idioma que la memoria.
_CONTADO_RE = _lre(r"\b(?:cuant[oa]s|how many)\s+([^\W\d_]{3,})")
_UNIDAD_FORMAS = {"dia": {"jornada", "d"}, "jornada": {"dia"}, "day": {"d"}, "hora": {"h"}, "hour": {"h"},
                  "minuto": {"min"}, "minute": {"min"}, "euro": {"eur"}, "metro": {"m2", "m"}, "kilometro": {"km"},
                  "kilo": {"kg"}}
_NUM_CONTADO = set(NUM_PALABRAS) | set(NUM_INGLES) | {"un", "una", "media", "medio", "dozen", "half", "a", "an",
                                                       "doble", "triple", "mil", "cien", "ciento"}


# Nombres genericos que el texto casi nunca repite ("cuantas personas" frente a "14 temporeros"): no se exigen.
_CONTADO_GENERICO = frozenset({"persona", "personas", "gente", "people", "person", "empleados", "trabajadores",
                               "miembros", "cosas", "elementos", "unidades", "veces", "times", "items"})
# Unidades de tiempo: admiten conversiones entre si ("cuantas semanas" <-> "175 dias"), pero siguen exigiendo
# una unidad de tiempo en el pasaje (asi "cuantas horas" no acepta escalas "1/500").
_TIEMPO_FORMAS = frozenset({"segundo", "segundos", "seg", "s", "minuto", "minutos", "min",
                            "hora", "horas", "h", "hrs", "dia", "dias", "d", "jornada", "jornadas",
                            "semana", "semanas", "mes", "meses", "ano", "anos",
                            "second", "seconds", "minute", "minutes", "hour", "hours",
                            "day", "days", "week", "weeks", "month", "months", "year", "years"})


def unidad_pedida(ctx: Ctx | None, query: str) -> str:
    """Nombre contado que pide la consulta ("cuantos dias" -> "dias"), o "" (sin ella, generico o en otro idioma)."""
    if not UNIDAD_ON:
        return ""
    f = fold(query)
    if "cuant" not in f and "how many" not in f:
        return ""
    m = _CONTADO_RE.search(f)
    if not m or m.group(1) in _CONTADO_GENERICO:
        return ""
    if not UNIDAD_V2_ON and ctx is not None:
        iq, ic = idioma(query), idioma_corpus(ctx)
        if iq and ic and iq != ic:
            return ""
    return m.group(1)


def cumple_unidad(texto: str, nombre: str, query: str = "") -> bool:
    if not nombre:
        return True
    if UNIDAD_V2_ON and query:
        iq, ip = idioma(query), idioma(texto)
        if iq and ip and iq != ip:
            return True
    def singular(w: str) -> str:
        return w[:-2] if len(w) > 5 and w.endswith("es") else w[:-1] if len(w) > 3 and w.endswith("s") else w

    raiz = singular(nombre)
    formas = {nombre, raiz, _stem(nombre)} | _UNIDAD_FORMAS.get(raiz, set())
    if UNIDAD_V2_ON and (nombre in _TIEMPO_FORMAS or raiz in _TIEMPO_FORMAS):
        formas |= _TIEMPO_FORMAS
    toks = WORD_RE.findall(fold(texto.replace("|", " | ")))

    def es_num(w: str) -> bool:
        return any(ch.isdigit() for ch in w) or w in _NUM_CONTADO

    for i, w in enumerate(toks):
        pegado = re.fullmatch(r"\d+(?:[.,]\d+)?([^\W\d_]+\d?)", w)
        if pegado:
            if pegado.group(1) in formas:
                return True  # "8h", "120m2"
        elif w in formas or singular(w) in formas or (len(nombre) >= 5 and w.startswith(nombre[:-1])):
            if any(es_num(x) for x in toks[max(0, i - 3):i] + toks[i + 1:i + 3]):
                return True
    if raiz in ("euro",) and _CUMPLE_SUBTIPO["importe"].search(fold(texto)):
        return True
    return "|" in texto and bool(formas & {singular(w) for w in toks}) and any(ch.isdigit() for ch in texto)


# Ola 3 (idea 2), persona: "quien/quienes/who" pide un nombre propio que no este en la consulta, o una organizacion o
# un cargo. Las palabras con mayuscula al principio de frase no cuentan.
_QUIEN_RE = _lre(r"(?:^|[¿\s])(?:quien(?:es)?|who|whom)\b")
_QUE_ORG_RE = _lre(
    r"\b(?:que|cual(?:es)?|which|what)\s+(?:constructora|empresa|firma|compania|proveedor\w*|distribuidor\w*|"
    r"aseguradora|banco|entidad|estudio|gestoria|asesoria|mutua|company|firm|supplier|vendor|contractor)\b")
_ORG_RE = _lre(r"\b(?:s\.?l\.?|s\.?a\.?|gestoria|empresa|equipo|asesoria|mutua|banco|proveedor|taller|clinica|"
                     r"departamento|servicio|responsable|coordinador\w*|direccion|director\w*|jefe|jefa|team|ltd|inc)\b")


def pide_persona(query: str) -> bool:
    if not PERSONA_ON:
        return False
    f = fold(query)
    if ("quien" in f or "who" in f) and _QUIEN_RE.search(f) is not None:
        return True
    if PERSONA_V2_ON and any(k in f for k in ("constructora", "empresa", "firma", "compania", "proveedor",
                                               "distribuidor", "aseguradora", "banco", "entidad", "estudio",
                                               "gestoria", "asesoria", "mutua", "company", "firm", "supplier",
                                               "vendor", "contractor")):
        return _QUE_ORG_RE.search(f) is not None
    return False


def cumple_persona(texto: str, query: str) -> bool:
    qf = set(WORD_RE.findall(fold(query)))
    for mt in re.finditer(r"[^\W\d_]{3,}", texto):
        w = mt.group(0)
        antes = texto[:mt.start()].rstrip(" \t\"'«(*-")
        if w[0].isupper() and not w.isupper() and antes and antes[-1] not in ".?!:;\n›|" and fold(w) not in qf:
            return True
    return bool(_ORG_RE.search(fold(texto)))


CITA_MAX_CHARS = 160  # linea del destino que se anade a un pasaje que remite a otra nota o decision


# Cronologia: seccion con al menos CRONO_MIN lineas "AAAA-MM-DD: que paso" (historial de cambios). Una pregunta
# temporal se contesta con la entrada que toca por fecha, no por palabras: "antes de X" (la anterior a X), "dejamos
# de X" (la siguiente), "en junio de 2026" (la vigente ese mes) o "cuando ..." (la del cambio y la anterior).
CRONO_MIN = 3
_CRONO_RE = _lre(r"^\s*(?:[-*+]\s+)?(\d{4})-(\d{2})-(\d{2})\s*:\s*(\S.*?)\s*$")
_CRONO_TITULO = _lre(r"historial|cronolog|history|changelog|evolucion|cambios")
_ANTES_RE = _lre(r"\b(?:antes de(?:l| la| las| los| que)?|before)\s+(.+)$")
_DESPUES_RE = _lre(r"\b(?:dej\w+ de|despues de(?:l| la| las| los| que)?|tras|after|stopp?ed)\s+(.+)$")


def cronologia(body: str, cabecera: str) -> list[tuple[str, str]]:
    """Entradas (fecha, linea) de una cronologia ordenadas por fecha, o [] si la seccion no lo es. La nota debe
    presentarse como historial de cambios (titulo, descripcion o seccion): un registro de sucesos con fecha
    (lecciones, cierres) no dice que estaba vigente entre una entrada y la siguiente."""
    if not _CRONO_TITULO.search(fold(cabecera)):
        return []
    ents = sorted((f"{m[1]}-{m[2]}-{m[3]}", f"{m[1]}-{m[2]}-{m[3]}: {m[4]}")
                  for m in map(_CRONO_RE.match, (body or "").splitlines()) if m)
    return ents if len(ents) >= CRONO_MIN else []


def pasaje_cronologia(body: str, cabecera: str, query: str, terms: set[str], weights: dict[str, float] | None,
                      cal: dict, tipo: str) -> str | None:
    """Pasaje de una pregunta temporal sobre una cronologia (None si no es cronologia o la pregunta no es temporal)."""
    crono = cronologia(body, cabecera)
    if not crono:
        return None
    fq = fold(query)
    antes, despues = _ANTES_RE.search(fq), _DESPUES_RE.search(fq)

    def mejor(ts: set[str]) -> int | None:
        notas = [_weighted_hits(linea, ts, set(), weights) for _, linea in crono]
        k = max(range(len(crono)), key=lambda i: (notas[i], i))  # a igualdad, la entrada mas reciente
        return k if notas[k] > 0 else None

    if antes or despues:
        k = mejor(_query_terms(tokenize_query((antes or despues).group(1)), {}))
        if k is None:
            return None
        sel = [k - 1, k] if antes else [k, k + 1]
    elif cal["meses"]:
        anos = [int(a) for a in re.findall(r"\b((?:19|20)\d{2})\b", fq)]
        sel = []
        for mes in sorted(cal["meses"]):
            # Sin ano en la pregunta: el ano mas reciente de la cronologia en que ese mes ya tiene una entrada vigente.
            for ano in anos[:1] or range(int(crono[-1][0][:4]), int(crono[0][0][:4]) - 1, -1):
                vig = [i for i, (f, _) in enumerate(crono) if f <= f"{ano}-{mes:02d}-31"]
                if vig:
                    sel.append(vig[-1])
                    break
            else:
                return None
    elif tipo == "fecha":
        k = mejor(terms)
        if k is None:
            return None
        sel = [k - 1, k]
    else:
        return None
    sel = sorted({i for i in sel if 0 <= i < len(crono)})
    if len(sel) < (2 if antes or despues else 1):
        return None
    return " ".join(crono[i][1] for i in sel)


def _destino_cita(ctx: Ctx, ref: str, kind: str, terms: set[str], src: dict, tipo: str = "",
                  sub: str = "") -> tuple[dict | None, bool]:
    """Documento al que remite una cita del pasaje y si es la sucesora de una decision anulada: una decision por id
    (si esta sustituida, su sucesora vigente) o la seccion de la nota [[enlazada]] con mas terminos de la consulta.
    Con `tipo` (al puente le falta el dato pedido), primero las secciones que traen ese tipo de dato. Nunca la misma
    nota del pasaje."""
    if kind == "id":
        d = get_doc(ctx, ref.lower())[0]
        sucesora = d is not None and d["status"] in OVERTURNED_STATUSES
        if sucesora:
            d = get_doc(ctx, _overturned_successors(ctx).get(d["id"], "") or "")[0]
        ok = d is not None and d["file"] != src["file"] and d["status"] not in OVERTURNED_STATUSES
        return (d, sucesora) if ok else (None, False)
    ids = [i for i, f, t in ctx.conn.execute("SELECT id, file, title FROM docs WHERE kind != 'decision' ORDER BY file, ord")
           if f != src["file"] and ref in {_link_key(f), _link_key(t, path=False)}]
    secs = [d for d in (get_doc(ctx, i)[0] for i in ids) if d is not None and d["status"] not in OVERTURNED_STATUSES]
    def trae_tipo(d: dict) -> bool:
        cuerpo = re.sub(r"(?i)\bun[ao]?\b", " ", d["body"] or "")
        return bool(CITA_TIPO_ON and (tipo or sub)) and cumple_tipo(cuerpo, tipo) and cumple_subtipo(cuerpo, sub)

    return max(secs, key=lambda d: (trae_tipo(d), _unit_hits(f"{d['section']} {d['body']}", terms)), default=None), False


def seguir_cita(ctx: Ctx, c: dict, passage: str, query: str, terms: set[str],
                weights: dict[str, float] | None = None, tipo: str = "", sub: str = "") -> tuple[str, dict | None]:
    """Si el pasaje remite a otra decision o nota ("la tarifa vigente es la de dec-1e10", "ver [[protocolo]]"), anade
    la linea del destino que contesta. Un solo salto, solo con la cita en el propio pasaje y solo si al pasaje le
    falta el tipo de dato pedido o palabras de la consulta que el destino si tiene ("el proveedor es
    [[talleres-ubago]]" ya contesta). Si el dato pedido (cifra, hora, importe...) solo esta en el destino, el destino
    pasa a ser la fuente, con la nota como via: "pasaje › linea". Si no, la nota sigue de fuente: "pasaje › [id] linea"
    (si citaba una decision anulada, la fuente es su sucesora vigente o, si no trae el dato pedido, la nota con su aviso
    [REVISAR] y "› vigente [id] linea")."""
    refs = [(m.group(0), "id") for m in _IDLINK_RE.finditer(passage)]
    refs += [(_link_key(m.group(1).split("|", 1)[0].split("#", 1)[0]), "wiki") for m in _WIKI_RE.finditer(passage)]
    if not refs:
        return passage, None
    propio = _WIKI_RE.sub(" ", _IDLINK_RE.sub(" ", passage))
    # "un"/"una" son casi siempre articulos ("una cuenta"): aqui no cuentan como la cifra pedida.
    sin_tipo = bool(tipo or sub) and not (cumple_tipo(re.sub(r"(?i)\bun[ao]?\b", " ", propio), tipo)
                                          and cumple_subtipo(propio, sub))
    toks = {fold(t) for t in tokenize_query(query)} - _FUNC_ES - _FUNC_EN
    faltan = {t for t in toks if len(t) >= 3 and t not in _MARCAS_VIGENTE and not _unit_hits(propio, {t})}
    busca_porque = DEC_PORQUE_ON and bool(_PIDE_PORQUE_RE.search(fold(query)))
    for ref, kind in refs:
        d, sucesora = _destino_cita(ctx, ref, kind, terms, c, tipo if sin_tipo else "", sub if sin_tipo else "")
        tiene_porque = (busca_porque and d is not None and d["kind"] == "decision"
                        and bool(re.search(r"(?im)^[-*\s]*(?:por\s+qu[eé]|motivo|raz[oó]n)\s*:\s*\S", d["body"] or "")))
        if d is None or not (sin_tipo or tiene_porque or (faltan and _unit_hits(
                f"{d['title']} {d['description']} {d['section']} {d['body']}", faltan))):
            continue
        linea = extract_passage(d["body"], d["description"], terms, CITA_MAX_CHARS, query=query,
                                head=f"{d['title']} {d['section']}", weights=weights)
        if not linea:
            continue
        linea = _cut_words(linea, CITA_MAX_CHARS)
        if sin_tipo and cumple_tipo(linea, tipo) and cumple_subtipo(linea, sub):
            return f"{passage} › {linea}", d
        return f"{passage} › {'vigente ' if sucesora else ''}[{d['id']}] {linea}", None
    return passage, None


def salto_hermana(ctx: Ctx, c: dict, passage: str, query: str, terms: set[str], weights: dict[str, float] | None,
                  tipo: str, sub: str, ents: list[str]) -> tuple[str, dict | None]:
    """Multisalto en 2 pasos: al pasaje de la seccion c le falta una palabra de la consulta (el atributo pedido:
    "bultos" de "cuantos bultos lleva la Norte-2") y una seccion hermana de la misma nota la tiene y remite a otro
    documento ("el tope de bultos es el de dec-0a7d"). Se sigue esa cita (un solo salto mas) y vale solo si la linea
    del destino trae esa palabra y el tipo de dato pedido. Devuelve (pasaje unido, destino) o (pasaje, None)."""
    if c["kind"] == "decision" or not (tipo or sub):
        return passage, None
    propio = f"{c['title']} {c['section']} {passage}"
    toks = {fold(t) for t in tokenize_query(query)} - _FUNC_ES - _FUNC_EN - _MARCAS_VIGENTE - _INTERROGATIVOS
    faltan = {t for t in toks if len(t) >= 4 and t not in ents and not _unit_hits(propio, {t})}
    if not faltan:
        return passage, None
    filas = ctx.conn.execute("SELECT id FROM docs WHERE file = ? AND id != ? ORDER BY ord", (c["file"], c["id"])).fetchall()
    for (hid,) in filas:
        h = get_doc(ctx, hid)[0]
        if h is None or not (_IDLINK_RE.search(h["body"] or "") or _WIKI_RE.search(h["body"] or "")):
            continue
        clave = {t for t in faltan if _unit_hits(f"{h['section']} {h['body']}", {t})}
        if not clave:
            continue
        p_h = extract_passage(h["body"], h["description"], terms, CITA_MAX_CHARS, query=query,
                              head=f"{h['title']} {h['section']}", weights=weights)
        if not p_h or not _unit_hits(p_h, clave):
            continue
        refs = [(m.group(0), "id") for m in _IDLINK_RE.finditer(p_h)]
        refs += [(_link_key(m.group(1).split("|", 1)[0].split("#", 1)[0]), "wiki") for m in _WIKI_RE.finditer(p_h)]
        for ref, kind in refs:
            d = _destino_cita(ctx, ref, kind, terms, h, tipo, sub)[0]
            if d is None or d["file"] == c["file"]:
                continue
            linea = extract_passage(d["body"], d["description"], terms, CITA_MAX_CHARS, query=query,
                                    head=f"{d['title']} {d['section']}", weights=weights)
            if (linea and _unit_hits(linea, clave) and cumple_tipo(_IDLINK_RE.sub(" ", linea), tipo)
                    and cumple_subtipo(linea, sub)):
                linea = _cut_words(linea, CITA_MAX_CHARS)
                return _cut_words(f"{passage} › {_cut_words(p_h, CITA_MAX_CHARS)} › {linea}", ASK_HARD_CAP), d
    return passage, None


LISTADO_BLOQUES = 8  # bloques de otras secciones o notas que anade un listado repartido como mucho


def pide_bloques(query: str, ids: list[dict]) -> bool:
    """Listado repartido: pide varios elementos y no nombra un codigo concreto ("cuantos puntos tiene BRZ-1531" pide
    una cifra de una ficha). "Cuantos" solo cuenta si tambien pide cuales son."""
    fq = fold(query or "")
    return (not ids and pide_listado(query)
            and (not re.search(r"\bcuant[oa]s\b|\bhow many\b", fq) or re.search(r"\bcuales\b|\bwhich\b", fq)))


def _cabecera_bloque(d: dict) -> str:
    """Nombre de la seccion o, en la inicial de una nota, su descripcion (el titulo es el nombre del archivo)."""
    return d["section"] if d["section"] and d["section"] != d["title"] else (d["description"] or d["title"])


def agregar_bloques(ctx: Ctx, top: dict, passage: str, query: str) -> str:
    """Listado repartido ("que buques pasaron por dique seco en 2026", "que cursos tiene pendientes X"): si el pasaje
    es una linea "etiqueta: valor", se anaden las lineas con la misma etiqueta y las mismas palabras de la consulta de
    otras secciones u otras notas del mismo tipo, cada una con el nombre de su seccion (y la condicion numerica de la
    consulta, si la hay). Sin una etiqueta comun o sin dos palabras de la consulta en la linea no se agrega nada."""
    if "|" in passage or top["kind"] != "nota":
        return passage  # solo notas: entre decisiones, una etiqueta comun ("Decision:") no dice que sea la misma lista
    # La frase "etiqueta: valor" del pasaje con al menos dos palabras de la consulta.
    cond = condicion_listado(query)
    for frase in _SENT_SPLIT.split(passage) + [passage]:
        m = _PAR_RE.match(frase)
        m = m if m and ". " not in m.group(1) else None  # una etiqueta no lleva dentro el final de otra frase
        # El numero de la condicion ("por debajo de 10") no es una palabra que deban repetir los demas bloques.
        toks = [t for t in tokenize_query(query) if _unit_hits(frase, _query_terms([t], ctx.syn))
                and not (cond and t.isdigit())] if m else []
        if len(toks) >= 2:
            break
    else:
        return passage
    etiqueta = fold(m.group(1)).strip()
    firma = [_query_terms([t], ctx.syn) for t in toks]
    bloques: list[str] = []
    vistos = {top["id"]}
    for d in _run_fts(ctx, build_fts_query(toks, "AND"), 120, False, {}):
        if d["id"] in vistos or d["kind"] != top["kind"]:
            continue
        vistos.add(d["id"])
        frases = [f.strip() for ln in (d["body"] or "").splitlines()
                  for f in _SENT_SPLIT.split(re.sub(r"^\s*(?:[-*+]|\d+[.)])\s+", "", ln))]
        for ln in frases:
            mm = _PAR_RE.match(ln)
            if (mm and fold(mm.group(1)).strip() == etiqueta and all(_unit_hits(ln, f) for f in firma)
                    and (cond is None or _cumple_condicion(mm.group(2), cond))):
                bloques.append(f"{_cabecera_bloque(d)}: {ln}")
                break
    if not bloques:
        return passage
    cab = _cabecera_bloque(top)
    text = passage if fold(cab) in fold(passage) else f"{cab}: {passage}"
    for b in sorted(bloques)[:LISTADO_BLOQUES]:
        if len(text) + 3 + len(b) > LISTADO_MAX_CHARS:
            break
        text = f"{text} · {b}"
    return text


LISTA_LIMIT = 10  # idea 12: documentos que mira el modo lista
LISTA_BLOQUES = 8
LISTA_MAX_CHARS = 1200


def _bloques_lista(top: dict, passage: str, pool: list[dict], pasaje_de) -> str:
    """Idea 12 (modo lista explicito): al pasaje del primero se anade un bloque por seccion del pool ancho (aceptados,
    reservas y zona gris, sin repetir seccion ni linea), cada uno con el nombre de su seccion o nota y su linea, si
    pasa los mismos filtros. Los elementos de un listado repartido viven en secciones de la misma nota o de otras."""
    vistos = {top.get("id")}
    text = passage
    n = 0
    for c in pool:
        if n >= LISTA_BLOQUES:
            break
        if c is top or c.get("id") in vistos:
            continue
        vistos.add(c.get("id"))
        p = pasaje_de(c)
        if not p or p in text:
            continue
        b = f"{_cabecera_bloque(c)}: {p}"
        if len(text) + 3 + len(b) > LISTA_MAX_CHARS:
            break
        text = f"{text} · {b}"
        n += 1
    return text


def _ask_pick(ctx: Ctx, query: str, limit: int, max_chars: int, guard: list[str] | None = None,
              lista: bool = False) -> dict:
    """Una consulta de `ask`: busqueda y pasaje del primer candidato valido. `guard` son las entidades de la
    pregunta original: una reformulacion no puede contestar con un pasaje que las pierda."""
    # Erratas: una palabra que no sale nunca en la memoria y esta a 1-2 letras de una que si sale. Solo cambia la
    # capa lexica y las palabras con que se elige el pasaje; los modelos leen la consulta original.
    erratas = corregir_erratas(ctx, query)
    # Antes de la busqueda: si la consulta nombra algo que la memoria no menciona nunca, se abstiene
    # en milisegundos sin cargar los modelos semanticos.
    ausentes = _nombres_ausentes(ctx, query)
    # Consulta en otro idioma que la memoria ("North" frente a "Norte"): una palabra con mayuscula que no sale puede
    # ser una traduccion. Si la memoria tiene su misma raiz, cuenta como presente; si no, no se abstiene de
    # entrada, pero solo vale una respuesta con nota alta del reranker. Sin reranker, se abstiene como siempre.
    blandos: list[str] = []
    if ausentes:
        iq, ic = idioma(query), idioma_corpus(ctx)
        if iq and ic and iq != ic:
            blandos = [w for w in ausentes if not _cognado(ctx, w)]
            ausentes = []
            if blandos and get_reranker_ctx(ctx.cfg) is None:
                ausentes, blandos = blandos, []
    toks = tokenize_query(query)
    mayus = _mayusculas(query)
    # Si la consulta nombra una entidad (nombre propio del corpus), el pasaje debe unirla con otra
    # palabra de la consulta: "furgoneta de Popescu" no se contesta con la furgoneta de otro. Si el usuario la
    # escribe con mayuscula, basta que el corpus la escriba asi una vez (y nunca en minuscula).
    ents = ([t for t in toks if _es_entidad(ctx, t, 1 if fold(t) in mayus else 2)]
            if len(toks) >= 2 and not ausentes else [])
    # Nombre y apellido seguidos ("Hugo Salcedo"): basta el nombre; el apellido no se exige.
    apellidos = _apellidos(query, ents)
    exigidas = [e for e in ents if e not in apellidos]
    if ausentes:
        res = {"results": [], "cands": [], "meta": {"capa": "ninguna", "tokens": len(toks),
                                                    "abstencion": f"la memoria no menciona nunca '{', '.join(ausentes)}'"}}
    else:
        res = search_ctx(ctx, query, limit, erratas=erratas)
    meta = res["meta"]
    if erratas:
        meta["erratas"] = erratas
    rer_alto = (get_reranker_ctx(ctx.cfg) or {}).get("high", float("inf")) if blandos else None
    top, passage = None, ""
    gris_cands = meta.get("_gris") or []
    gris: list[tuple[dict, str]] = []
    focos: dict[int, str] = {}  # solo con TRAZA: linea que eligio el reranker por candidato
    if res["cands"] or gris_cands:
        # Una "errata" con la misma raiz es una flexion ("llego" -> "llega"): la raiz ya casa con ella, y sumarla
        # aparte contaria dos veces el mismo verbo al elegir la linea.
        terms = _query_terms(toks + [v for k, v in erratas.items() if _stem(fold(k)) != _stem(fold(v))], ctx.syn)
        sem_on = str(meta.get("semantica") or "")
        sem = get_semantic_ctx(ctx.cfg) if sem_on and not sem_on.startswith(("no ", "sin ", "error")) else None
        # Las palabras del nombre ("Banco" de "Banco Ardatz") no cuentan como el resto de la consulta.
        resto = _query_terms([t for t in toks if t not in ents and fold(t) not in mayus], ctx.syn)
        must = _query_terms(exigidas, ctx.syn) if exigidas else None
        weights = term_weights(ctx, terms)
        ids = res.get("ids") or []
        cal = calificadores(query)
        tipo = tipo_pedido(query)
        sub = subtipo_pedido(query)
        uni = unidad_pedida(ctx, query)
        persona = pide_persona(query)
        contenedor = _entidades_contenedor(ctx, exigidas + list(guard or []))

        def tiene(e: str, con_titulo: str, sin_titulo: str) -> bool:
            return _unit_hits(sin_titulo if e in contenedor else con_titulo, _query_terms([e], ctx.syn)) > 0

        def pasaje(c: dict, chars: int, sem_c=sem, solo: str = "", ventana: int = 0,
                   laxo: bool = False) -> tuple[str | None, str, bool]:
            """(pasaje que pasa los filtros de entidad y calificadores, o None; calificador que falta; si falta en
            el pasaje y no ya en la seccion entera). `solo`: trozo del que debe salir la frase (zona gris). `laxo`
            (solo zona gris): basta que el pasaje nombre la entidad, aunque no repita otra palabra de la consulta."""
            # Descarte barato con el documento entero: si ni la seccion tiene el nombre o el calificador, su
            # pasaje tampoco (y no se gasta en extraerlo). Un destino de enlace cuenta con el texto de su puente.
            via = c.get("via_texto", "")
            sin_tit = f"{c['section']} {c['description']} {c['body']} {via}"
            entero = f"{c['title']} {sin_tit}"
            if not all(tiene(e, entero, sin_tit) for e in exigidas + list(guard or [])):
                return None, "", False
            # Pregunta temporal sobre una cronologia: el mes pedido lo cubre la entrada vigente ese mes.
            crono = (pasaje_cronologia(c["body"], f"{c['title']} {c['description']} {c['section']}", query, terms,
                                       weights, cal, tipo)
                     if CRONO_ON and not solo and c["kind"] != "decision" else None)
            cal_c = {**cal, "meses": set()} if crono else cal
            falta_c = falta_calificador(fold(f"{entero} {c['file']}"), cal_c, ids)
            if falta_c:
                return None, falta_c, False
            # Con entidad, el pasaje sale de su mencion real aunque este al final de una seccion larga.
            foco = solo or (_foco_reranker(ctx, c, query, terms) if sem_c is not None and not c.get("vigente_linea")
                            else "")
            must_c = must
            if ENTIDAD_TITULO_ON and must and exigidas:
                # Idea 7: si la entidad ya esta en el titulo de la seccion, toda la seccion trata de ella; la linea
                # que la repite ("Terminal X de Huelva...") no gana por eso a la que trae el dato.
                cab_ws = word_set(f"{c['title']} {c['section']}")
                cab_ws |= {_stem(w) for w in cab_ws}
                if all(fold(e) in cab_ws or _stem(fold(e)) in cab_ws for e in exigidas):
                    must_c = None
            p = extract_passage(c["body"], c["description"], terms, chars, query=query, sem=sem_c,
                                head=f"{c['title']} {c['section']}", must=must_c, weights=weights,
                                exactos=[i["rx"] for i in ids],
                                seccion=c["section"] if c["kind"] != "decision" and c["section"] != c["title"] else "",
                                foco=foco, solo_foco=bool(solo), ventana=ventana)
            if TRAZA:
                focos[id(c)] = foco
            if c.get("vigente_linea"):
                p = _cut_words(c["vigente_linea"], chars)  # la linea del estado que el reranker eligio
            if crono:
                p = _cut_words(crono, ASK_HARD_CAP)
            if p is None:
                return None, "", False  # la fila tiene la columna pedida vacia
            text_sin = f"{c['section']} {p} {via}"
            text = f"{c['title']} {text_sin}"
            if not ((not ents or (all(tiene(e, text, text_sin) for e in exigidas)
                                  and (laxo or not resto or crono or _unit_hits(text, resto) > 0)))
                    and all(tiene(e, text, text_sin) for e in guard or [])):
                return None, "", False
            # Calificadores explicitos de la pregunta (dia, mes, codigo, version): el pasaje debe cubrirlos.
            falta_c = falta_calificador(fold(f"{text} {c['file']}"), cal_c, ids)
            return (None, falta_c, True) if falta_c else (p, "", False)

        def ventanas(cs: list[dict], n: int, fuera: set[str], laxos: list[dict] = ()) -> list[tuple[dict, str]]:
            """Hasta `n` candidatos, en su orden, con su micro-ventana. La frase sale del trozo que puntuo el reranker
            (rer_text); un empate dentro de ese trozo (parafrasis sin palabras comunes) lo decide la similitud. Los de
            `laxos` (2C, aceptados por el reranker) solo tienen que nombrar la entidad."""
            out: list[tuple[dict, str]] = []
            vistos = set(fuera)
            for c in cs:
                if len(out) >= n:
                    break
                if c["id"] in vistos:
                    continue
                vistos.add(c["id"])
                p = pasaje(c, ZONA_GRIS_CHARS, solo=c.get("rer_text", ""), ventana=ZONA_GRIS_VENTANA,
                           laxo=any(c is a for a in laxos))[0]
                if p is not None and cumple_tipo(p, tipo) and cumple_subtipo(p, sub):
                    out.append((c, _cut_words(p, ZONA_GRIS_VENTANA)))  # tope estricto
            return out

        falta, sin_tipo = "", False
        for k, primera in enumerate(res["cands"]):
            # Si la seccion que representa a la nota no pasa la validacion, se prueban sus reservas (otras
            # secciones aceptadas de la misma nota) antes de pasar al siguiente documento.
            secciones = [primera] + primera.get("reservas", [])
            if LISTADO_RESERVA_ON and len(secciones) > 1 and pide_listado(query):
                # Listado con condicion sobre una columna: primero la seccion de la nota cuya tabla la cumple
                # (la tabla de clientes, no la introduccion que solo nombra la clausula).
                secciones.sort(key=lambda x: not tabla_filtrable(x["body"], query, terms))
            for c in secciones:
                if blandos and c.get("score_sem", float("-inf")) < rer_alto:
                    continue  # consulta en otro idioma con un nombre que la memoria no tiene: solo vale nota alta
                p, falta_c, tardio = pasaje(c, max_chars)
                if falta_c or tardio:
                    falta = falta_c if tardio else (falta or falta_c)
                if p is None:
                    continue
                propio = p
                p, destino = seguir_cita(ctx, c, p, query, terms, weights, tipo, sub)
                if SALTO_HERMANA_ON and destino is None and not c.get("vigente_linea"):
                    p, destino = salto_hermana(ctx, c, p, query, terms, weights, tipo, sub, exigidas)
                # Las ids citadas (dec-35a1, [not-5b9d]) no son una cifra del dato pedido.
                p_dato = _IDLINK_RE.sub(" ", p)
                if not c.get("firme") and "rer_text" not in c and exigidas:
                    c["firme"] = True  # sin reranker, la entidad nombrada esta en el pasaje: evidencia exacta
                # Aceptado solo por nota media + salto (zona gris) o sin evidencia: debe traer el tipo de dato.
                # Listado de varias filas de una tabla: lo pedido son las filas ("que proveedores tienen tarifa
                # especial"), no el tipo de dato que sugiere una palabra de la consulta (tarifa -> importe).
                filas_listado = LISTADO_TIPO_ON and pide_listado(query) and p.count("| |") >= 2
                # Idea 3: si el pasaje desmiente la premisa, vale aunque no traiga el tipo de dato (ask_ctx lo
                # convierte en [PREMISA DESMENTIDA]).
                desmiente = PREMISA_V2_ON and bool(premisa_desmentida(query, propio))
                if not desmiente and not c.get("firme") and not cumple_tipo(p_dato, tipo) and not filas_listado:
                    sin_tipo = True
                    continue
                # Zona gris con una fila que solo nombra al sujeto: el atributo pedido no esta en la tabla.
                # Hora o importe: ni con nota alta vale otra cifra (salvo que el pasaje desmienta la premisa).
                if (not desmiente and not cumple_subtipo(p_dato, sub) and not premisa_desmentida(query, propio)
                        and not filas_listado):
                    sin_tipo = True
                    continue
                # Idea 2: unidad contada y persona, igual de estrictos que el subtipo.
                if (not desmiente and not filas_listado
                        and not (cumple_unidad(p_dato, uni, query) and (not persona or cumple_persona(p_dato, query))
                                 and cumple_coherencia_temporal(p_dato, query, tipo, sub))):
                    sin_tipo = True
                    continue
                if HABLANTE_ON and not desmiente and otro_hablante(ctx, c, query, p_dato):
                    continue
                if FIRME_DOBLE_ON and c.get("atajo_firme"):
                    # Idea 6: un atajo (evidencia exacta o camino de codigo) da FIRME solo si el pasaje trae el tipo
                    # pedido y el reranker le da al menos nota media; la linea vigente, solo con nota alta.
                    if not (not c.get("vigente") and c.get("score_sem", float("-inf")) >= c.get("atajo_mid", float("inf"))
                            and cumple_tipo(p_dato, tipo) and cumple_subtipo(p_dato, sub)
                            and cumple_unidad(p_dato, uni, query) and (not persona or cumple_persona(p_dato, query))):
                        c["firme"] = False
                if LISTADO_BLOQUES_ON and destino is None and pide_bloques(query, ids):
                    p = agregar_bloques(ctx, c, p, query)
                top, passage = c, p
                if destino is not None:
                    # El dato esta en lo citado: pasa a ser la fuente, con la nota que lo cita como via.
                    top = {**destino, "via": c["id"], "cita": True, "pasaje_puente": propio,
                           **{x: c[x] for x in ("firme", "score_sem", "rer_text") if x in c}}
                break
            if top is not None:
                if top is not primera:
                    # La reserva (o lo citado) ocupa el puesto de su nota en la lista de resultados.
                    res["results"] = [r for j, r in enumerate(res["results"]) if j == k or r["id"] != top["id"]]
                    res["cands"] = [x for j, x in enumerate(res["cands"]) if j == k or x["id"] != top["id"]]
                    k = next(j for j, x in enumerate(res["cands"]) if x is primera)
                    res["cands"][k] = top
                    res["results"][k] = _result_from(ctx, top, [fold(t) for t in toks],
                                                     top.get("score_sem", top.get("_rank", 0.0)))
                    if not top.get("cita"):
                        meta["reserva"] = primera["id"]
                break
        pool_lista = ([x for q in res["cands"] for x in [q] + q.get("reservas", [])] + gris_cands) if lista else []
        if lista and top is None and not blandos:
            # Listado pedido de forma explicita y nada aceptado: si dos o mas candidatos del pool pasan los filtros,
            # la lista sale de ellos en banda VERIFICA (el agente comprueba cada elemento).
            elegidos = []
            for c in pool_lista:
                p_c = pasaje(c, ZONA_GRIS_CHARS)[0]
                if p_c:
                    elegidos.append((c, p_c))
                if len(elegidos) >= 2:
                    break
            if len(elegidos) >= 2:
                top, passage = elegidos[0]
                top["firme"] = False
                res["cands"] = [top] + [x for x in res["cands"] if x is not top]
                res["results"] = [_result_from(ctx, top, [fold(t) for t in toks], top.get("score_sem", 0.0))] + [
                    r for r in res["results"] if r["id"] != top["id"]]
                meta.pop("abstencion", None)
        if lista and top is not None:
            passage = _bloques_lista(top, passage, pool_lista, lambda c: pasaje(c, ZONA_GRIS_CHARS)[0])
        if top is not None and _en_cuarentena(ctx, top):
            # F43: lo que esta en cuarentena nunca sale FIRME (ni por codigo, evidencia exacta, linea vigente o nota
            # alta): pasa a VERIFICA, con sus alternativas y el motivo en las marcas.
            top["firme"] = False
            meta["cuarentena"] = top["id"]
        if top is None:
            if res["cands"] and blandos and not any(c.get("score_sem", float("-inf")) >= rer_alto for c in res["cands"]):
                meta["abstencion"] = f"la memoria no menciona '{', '.join(blandos)}' (consulta en otro idioma, sin nota alta)"
            elif res["cands"]:
                meta["abstencion"] = (f"ningun pasaje menciona '{falta}'" if falta else
                                      f"ningun pasaje trae el dato pedido ({sub or tipo})" if sin_tipo else
                                      f"ningun pasaje une '{', '.join(ents or guard or [])}' con el resto de la consulta")
            # Zona gris: los rechazados por poco que pasan los mismos filtros (y traen el tipo de dato pedido).
            # 2C: si la consulta nombra una entidad y el reranker acepto un pasaje que la nombra pero no repite otra
            # palabra de la consulta ("trabaja" frente a "entro"), ese pasaje va el primero a la zona gris. A los
            # rechazados por el reranker se les sigue exigiendo todo.
            laxo = GRIS_ENTIDAD and bool(ents) and not falta and not sin_tipo and not blandos
            aceptados = [x for q in res["cands"] for x in [q] + q.get("reservas", [])] if laxo else []
            gris = ventanas(aceptados + gris_cands, max(ZONA_GRIS_MAX, ZONA_GRIS_MEDIR), set(), aceptados)
        elif not top.get("firme"):
            # [VERIFICA]: las alternativas siguientes del reranker (aceptadas, reservas y rechazadas por poco), en su
            # orden, con su micro-ventana. La respuesta no cambia; solo se ensenan aparte.
            pool = [x for c in res["cands"] for x in [c] + c.get("reservas", [])] + gris_cands
            pool = sorted((c for c in pool if "score_sem" in c), key=lambda c: -c["score_sem"])
            gris = ventanas(pool, VERIFICA_ALTERNATIVAS, {top["id"], top.get("via") or ""})
    return {"query": query, "res": res, "meta": meta, "top": top, "passage": passage,
            "ausentes": ausentes, "exigidas": exigidas, "gris": gris, "focos": focos}


def _hablantes(ctx: Ctx, file: str) -> set[str]:
    """Hablantes de una nota de conversacion: la ultima palabra del titulo de casi todas sus secciones, de 2 a 4
    valores distintos y cada uno al menos 2 veces ("D3:5 Caroline"). Vacio si la nota no es una conversacion."""
    secs = [r[0] or "" for r in ctx.conn.execute("SELECT section FROM docs WHERE file = ?", (file,))]
    if len(secs) < CONVERSACION_MIN_TURNOS:
        return set()
    fin = [m.group(1) for m in (re.search(r"\s([A-Z][^\W\d_]+)$", s) for s in secs) if m]
    cuenta = collections.Counter(fin)
    if len(fin) < 0.8 * len(secs) or not 2 <= len(cuenta) <= 4 or min(cuenta.values()) < 2:
        return set()
    return set(cuenta)


def otro_hablante(ctx: Ctx, c: dict, query: str, texto: str) -> bool:
    """Idea 19: la consulta nombra a un solo hablante de la conversacion y el turno es de otro que no lo nombra."""
    if c.get("kind") != "nota":
        return False
    hab = _hablantes(ctx, c["file"])
    if not hab:
        return False
    qw = word_set(query)
    nombrados = [h for h in hab if fold(h) in qw]
    m = re.search(r"\s([A-Z][^\W\d_]+)$", c.get("section") or "")
    return (len(nombrados) == 1 and m is not None and m.group(1) in hab and m.group(1) != nombrados[0]
            and fold(nombrados[0]) not in word_set(texto))


def _alt_por_media(ctx: Ctx, picks: list[dict]) -> dict | None:
    """Respuesta de una reformulacion solo si su documento pasa el umbral de siempre con la nota media de todas
    las formulaciones, la original incluida: un intento suelto que roza el umbral por azar no basta."""
    rer = get_reranker_ctx(ctx.cfg)
    mejor, mejor_nota = None, float("-inf")
    for p in picks[1:]:
        top = p["top"]
        if top is None:
            continue
        if rer is None or "rer_text" not in top:
            # Sin reranker (o por la via de identificadores exactos) no hay nota que promediar: vale la cascada.
            return p
        notas, saltos = [], []
        for q in picks:
            r = q["meta"].get("_rer")
            if r is None:
                continue  # formulacion que se abstuvo antes de puntuar (nombra algo ausente)
            if top["id"] in r["notas"]:
                logit, salto = r["notas"][top["id"]]
            else:
                logit = rerank_pairs(rer, [(q["query"], top["rer_text"])])[0]
                salto = logit - r["med"]
            notas.append(logit)
            saltos.append(salto)
        nota, salto = sum(notas) / len(notas), sum(saltos) / len(saltos)
        if rerank_accepts(rer, nota, salto) and nota > mejor_nota:
            mejor, mejor_nota = p, nota
    return mejor


def _texto_zona_gris(cands: list[dict]) -> str:
    """Aviso y una linea por candidato ("" sin candidatos): lo que el agente verifica. Cada linea lleva las mismas
    marcas que una respuesta ([ANULADA->...], [REVISAR:...]): un valor antiguo no se confunde con el vigente."""
    if not cands:
        return ""
    if GRIS_COMPACTA_ON:
        # Idea 9: aviso corto (la instruccion va una vez en seccion-memoria.md y en la herramienta MCP) y los
        # candidatos de la misma nota bajo un solo titulo, en el orden del primero de cada nota.
        grupos: dict[tuple, list[dict]] = {}
        for z in cands:
            grupos.setdefault((z.get("file") or z["id"], z["title"]), []).append(z)
        lineas = [ZONA_GRIS_AVISO_CORTO]
        for i, ((_, titulo), zs) in enumerate(grupos.items(), 1):
            if len(zs) == 1:
                z = zs[0]
                sec = f" › {z['section']}" if z["section"] and z["section"] != z["title"] else ""
                lineas.append(f"{i}. [{z['id']}] {titulo}{sec}{z.get('marcas', '')}: {z['pasaje']}")
                continue
            lineas.append(f"{i}. {titulo}")
            for z in zs:
                sec = f" {z['section']}" if z["section"] and z["section"] != z["title"] else ""
                lineas.append(f"   [{z['id']}]{sec}{z.get('marcas', '')}: {z['pasaje']}")
        return "\n".join(lineas)
    return "\n".join([ZONA_GRIS_AVISO] + [
        f"{i}. [{z['id']}] {z['title']}" + (f" › {z['section']}" if z["section"] and z["section"] != z["title"]
                                           else "") + z.get("marcas", "") + f": {z['pasaje']}"
        for i, z in enumerate(cands, 1)])


def ask_solo_lectura_en_proceso(root: Path, query: str, limit: int = 3, max_chars: int = ASK_MAX_CHARS,
                                alts: list[str] | None = None) -> dict:
    """Consulta lexica estrictamente solo lectura en proceso (thread-safe, sin mutar os.environ ni escribir)."""
    with Ctx(root, index=False, solo_lectura=True, sin_semantico=True) as ctx:
        return ask_ctx(ctx, query, limit, max_chars, alts)


def ask(root: Path, query: str, limit: int = 3, max_chars: int = ASK_MAX_CHARS, alts: list[str] | None = None,
        lista: bool = False) -> dict:
    """Flujo real de `mem.py ask`: una busqueda y el pasaje del primer resultado. `alts` son reformulaciones de la
    misma pregunta (--alt): solo se prueban si la original se abstiene, con el mismo umbral y sin perder sus
    entidades; si la original nombra algo que la memoria no tiene, no se prueban. `lista` (--lista): listado
    repartido en varias notas, con un bloque por archivo."""
    t0 = time.perf_counter()
    if os.environ.get("MEM_SOLO_LECTURA") == "1" and index_path(root.resolve()).exists():
        # ask-todos: lee el indice tal cual, sin reindexar (ni escribir ni gastar el plazo del federado).
        with Ctx(root, index=False) as ctx:
            out = ask_ctx(ctx, query, limit, max_chars, alts, lista=lista)
    else:
        out = _ejecutar_con_indice_sano(root, lambda ctx: ask_ctx(ctx, query, limit, max_chars, alts, lista=lista))
    log_query(root, "ask", query, len(out["ids"]), (time.perf_counter() - t0) * 1000.0, out["meta"]["capa"])
    return out


def ask_ctx(ctx: Ctx, query: str, limit: int = 3, max_chars: int = ASK_MAX_CHARS, alts: list[str] | None = None,
            lista: bool = False, cache: bool = False) -> dict:
    """`ask` sobre un contexto ya abierto, sin registro de consultas (lo reutiliza el MCP). `cache` (procesos largos,
    como el MCP): la misma consulta sobre la misma memoria sale de la cache de respuestas."""
    lista = bool(lista) and LISTA_ON
    clave = _clave_respuesta(ctx, query, limit, max_chars, alts, lista) if cache else None
    if clave is not None and clave in _CACHE_RESPUESTAS:
        import copy

        t, guardada = _CACHE_RESPUESTAS[clave]
        if time.monotonic() - t <= CACHE_RESPUESTAS_TTL:
            _CACHE_RESPUESTAS.move_to_end(clave)
            return copy.deepcopy(guardada)
        del _CACHE_RESPUESTAS[clave]
    out = _ask_ctx(ctx, query, limit, max_chars, alts, lista)
    if clave is not None and not out["meta"].get("semantica_error") and out["meta"].get("semantica") != "error":
        import copy

        _CACHE_RESPUESTAS[clave] = (time.monotonic(), copy.deepcopy(out))
        while len(_CACHE_RESPUESTAS) > CACHE_RESPUESTAS_MAX:
            _CACHE_RESPUESTAS.popitem(last=False)
    return out


_CACHE_RESPUESTAS: "collections.OrderedDict" = collections.OrderedDict()


def _clave_respuesta(ctx: Ctx, query: str, limit: int, max_chars: int, alts, lista: bool):
    """Idea 14: la respuesta solo depende del contenido indexado (huella de los archivos y de meta), de la fecha
    (marcas de caducidad), de la configuracion y de los argumentos. Sin TRAZA (anade datos de medida a meta). Las
    marcas de git ([REVISAR] por commits nuevos) pueden cambiar sin tocar la memoria: por eso el plazo de
    CACHE_RESPUESTAS_TTL segundos."""
    if not CACHE_ON or TRAZA:
        return None
    try:
        filas = ctx.conn.execute("SELECT path, mtime_ns, size, sha256 FROM files ORDER BY path").fetchall()
        filas += ctx.conn.execute("SELECT key, value, '', '' FROM meta ORDER BY key").fetchall()
    except sqlite3.Error:
        return None
    import hashlib

    huella = hashlib.sha1("|".join(":".join(map(str, f)) for f in filas).encode("utf-8")).hexdigest()
    cfg = json.dumps(ctx.cfg, sort_keys=True, default=str) if isinstance(ctx.cfg, dict) else repr(ctx.cfg)
    entorno = tuple(os.environ.get(k, "") for k in ("MEM_NO_SEMANTIC", "MEM_CONFORMAL", "MEM_SEMANTIC_MODEL",
                                                    "MEM_RERANK_MODEL"))
    return (str(getattr(ctx, "db_path", "")), huella, time.strftime("%Y-%m-%d"), cfg, entorno, query, limit, max_chars,
            tuple(alts or ()), bool(lista))


def _ask_ctx(ctx: Ctx, query: str, limit: int, max_chars: int, alts: list[str] | None, lista: bool) -> dict:
    # Pregunta registrada como refutada (`Premisa falsa:` + `Corrección:`): manda en todas las vias (CLI, MCP,
    # federado, benchmarks) y no carga modelos.
    pre = premisa_registrada(ctx, query)
    if pre is not None and pre["id"] in ids_en_cuarentena(ctx):
        pre = None  # F43: una correccion en cuarentena no desmiente con autoridad; sigue el flujo normal (VERIFICA)
    if pre is not None:
        meta = {"capa": "premisa", "tokens": len(tokenize_query(query)),
                "abstencion": "la memoria desmiente la premisa de la pregunta (premisa registrada)"}
        if TRAZA:
            meta["traza"] = {"ruta": "premisa_registrada", "motivo": meta["abstencion"], "firme": None,
                             "top_id": pre["id"], "candidatos": []}
        return {"texto": f"[PREMISA DESMENTIDA] [{pre['id']}] {pre['correccion']}", "top": None, "ids": [],
                "resultados": [], "pasaje": "", "meta": meta, "relacionados": [], "sin_resultados": True,
                "estado": "premisa_desmentida", "banda": "NO CONSTA", "candidatos": [], "texto_zona_gris": "",
                "desmiente": {"id": pre["id"], "file": pre["file"], "title": pre["title"], "pasaje": pre["correccion"]}}
    alts = [a for a in dict.fromkeys((a or "").strip() for a in alts or []) if a and a != query.strip()][:ASK_MAX_ALTS]
    if TRAZA:
        _PERFIL.clear()
        t_ask = time.perf_counter()
    pick = _ask_pick(ctx, query, max(limit, LISTA_LIMIT) if lista else limit, max_chars, lista=lista)
    # Cascada: la original manda; las reformulaciones solo cuentan si se abstiene (0 ms extra si contesta).
    if alts and pick["top"] is None and not pick["ausentes"]:
        picks = [pick] + [dict(_ask_pick(ctx, a, limit, max_chars, guard=pick["exigidas"]), alt=i)
                          for i, a in enumerate(alts, 1)]
        mejor = _alt_por_media(ctx, picks)
        if mejor is not None:
            pick = mejor
        else:
            pick["meta"]["abstencion"] = f"{pick['meta'].get('abstencion') or 'sin resultados'} (y {len(alts)} reformulaciones)"
    pick["meta"].pop("_rer", None)
    pick["meta"].pop("_gris", None)
    if pick.get("alt"):
        pick["meta"]["alt"] = pick["alt"]
        pick["meta"]["consulta"] = pick["query"]
    original = query
    query, res, meta, top, passage = pick["query"], pick["res"], pick["meta"], pick["top"], pick["passage"]
    todos = [{"id": c["id"], "file": c["file"], "title": c["title"], "section": c["section"], "pasaje": p,
              "score": round(float(c.get("score_sem", 0.0)), 3), "marcas": _flags(c, ctx)}
             for c, p in pick.get("gris") or []]
    if top is not None and (VERIFICA_PASAJE_ON or VERIFICA_PASAJE_MEDIR) and "rer_text" in top and (
            VERIFICA_PASAJE_MEDIR or not top.get("firme")):
        # Idea 8: lo que se afirma es el pasaje, no el trozo que puntuo el reranker.
        rer_v = get_reranker_ctx(ctx.cfg)
        if rer_v is not None:
            sec_v = top["section"] if top["section"] and top["section"] != top["title"] else ""
            par_v = f"{top['title']}" + (f" › {sec_v}" if sec_v else "") + f": {passage}"
            meta["nota_pasaje"] = round(float(rerank_pairs(rer_v, [(query, par_v)])[0]), 4)
            if (VERIFICA_PASAJE_ON and not top.get("firme") and meta["nota_pasaje"] < VERIFICA_PASAJE_TAU
                    and not premisa_desmentida(original, top.get("pasaje_puente") or passage)):
                todos = [{"id": top["id"], "file": top["file"], "title": top["title"], "section": top["section"],
                          "pasaje": _cut_words(passage, ZONA_GRIS_VENTANA),
                          "score": round(float(top.get("score_sem", 0.0)), 3), "marcas": _flags(top, ctx)}] + [
                    z for z in todos if z["id"] != top["id"]]
                meta["abstencion"] = "candidatos por debajo del umbral (pasaje sin confirmar)"
                top = None
    if GRIS_ADAPTATIVA_ON and todos:
        # Idea 10: solo los candidatos cerca del primero (en abstencion, 2 como minimo) o de la respuesta.
        if top is None:
            todos = todos[:2] + [z for z in todos[2:] if z["score"] >= todos[0]["score"] - GRIS_MARGEN]
        elif "score_sem" in top:
            todos = [z for z in todos if z["score"] >= float(top["score_sem"]) - GRIS_MARGEN_ALT]
    if (top is not None and not _en_cuarentena(ctx, top)
            and premisa_desmentida(original, top.get("pasaje_puente") or passage)):
        # La memoria dice que lo que da por hecho la pregunta no existe: no es una respuesta al dato pedido
        # (cuenta como abstencion), pero se ensena la frase que lo desmiente con su id.
        meta["abstencion"] = "la memoria desmiente la premisa de la pregunta"
        out = {"texto": f"[PREMISA DESMENTIDA] [{top['id']}] {top['title']}: {passage}", "top": None, "ids": [],
               "resultados": [], "pasaje": "", "meta": meta, "relacionados": [], "sin_resultados": True,
               "estado": "premisa_desmentida", "banda": "NO CONSTA", "candidatos": [], "texto_zona_gris": "",
               "desmiente": {"id": top["id"], "file": top["file"], "title": top["title"], "pasaje": passage}}
    elif top is None:
        # La abstencion no cambia (top None, texto "Sin resultados."): la zona gris va aparte, para que el
        # agente la verifique y para que las medidas de precision sigan siendo las del motor solo.
        cands, extra = todos[:ZONA_GRIS_MAX], todos[ZONA_GRIS_MAX:]
        zona = _texto_zona_gris(cands)
        # El motivo generico (umbral, sin candidatos) no le dice nada al agente: queda en meta, no en el texto.
        motivo = meta.get("abstencion", "")
        motivo = "" if motivo.startswith(("candidatos por debajo del umbral", "sin candidatos")) else motivo
        out = {"texto": "Sin resultados." + (f" ({motivo})" if motivo else ""),
               "top": None, "ids": [], "resultados": [], "pasaje": "", "meta": meta, "relacionados": [],
               "sin_resultados": True, "estado": "zona_gris" if cands else "sin_resultados",
               "banda": "VERIFICA" if cands else "NO CONSTA",
               "candidatos": cands, "texto_zona_gris": zona if cands else ""}
        if extra:
            out["candidatos_medir"] = extra  # solo con ZONA_GRIS_MEDIR (evaluar.py): fuera del texto
    else:
        i = next(k for k, c in enumerate(res["cands"]) if c is top)
        order = [top] + res["cands"][:i] + res["cands"][i + 1:]
        results = [res["results"][i]] + res["results"][:i] + res["results"][i + 1:]
        sec = top["section"] if top["section"] and top["section"] != top["title"] else ""
        sec = "" if sec and passage.startswith(f"{sec}: ") else sec  # ya va delante del pasaje
        head = (f"[{top['id']}] {top['title']}" + (f" › {sec}" if sec else "") + _flags(top, ctx)
                + (f" (vía {top['via']})" if top.get("via") else ""))
        # Tres bandas: FIRME (nota alta o via exacta) va limpia, sin las ids alternativas; VERIFICA (nota media +
        # salto) lo dice delante y conserva las alternativas para que el agente compruebe.
        firme = bool(top.get("firme")) and not _en_cuarentena(ctx, top)  # F43: candado final
        others =[] if firme else [c["id"] for c in order[1:]]
        texto = ("" if firme else "[VERIFICA] ") + f"{head}: {passage}" + (f" | +{', '.join(others)}" if others else "")
        rel = _related_ctx(ctx, top["id"]) if _has_links(ctx.conn) else []
        if rel:
            # Primero el vecino que cubre terminos de la consulta que faltan en el resultado principal.
            top_text = f"{top['title']} {top['description']} {top['section']} {top['body']}"
            missing = {t for t in (fold(x) for x in tokenize_query(query)) if not _unit_hits(top_text, {t})}
            gain: dict[str, int] = {}
            if missing:
                for r in rel:
                    row = ctx.conn.execute("SELECT title, description, section, body FROM docs WHERE id = ?",
                                           (r["id"],)).fetchone()
                    gain[r["id"]] = _unit_hits(" ".join(row), missing) if row else 0
                rel.sort(key=lambda r: -gain[r["id"]])
            rel = rel[:3]
            # En FIRME solo si un vecino trae palabras de la consulta que faltan en la respuesta.
            ver = [r for r in rel[:2] if not firme or gain.get(r["id"], 0) > 0]
            if ver:
                texto += " | rel: " + ", ".join(f"{r['id']} ({r['titulo']})" for r in ver)
        # VERIFICA: las alternativas con su micro-ventana van aparte (el texto y su puntuacion no cambian).
        alternativas = [] if firme else todos[:VERIFICA_ALTERNATIVAS]
        out = {"texto": texto, "cabecera": head, "top": results[0], "ids": [c["id"] for c in order],
               "resultados": results, "pasaje": passage, "seccion": top["section"], "meta": meta,
               "relacionados": rel, "sin_resultados": False, "estado": "respuesta",
               "banda": "FIRME" if firme else "VERIFICA", "candidatos": alternativas,
               "texto_zona_gris": _texto_zona_gris(alternativas)}
    out["compacta"] = GRIS_COMPACTA_ON
    if TRAZA:
        meta["traza"] = _traza(pick, out)
        meta["traza"]["perfil"] = {**_PERFIL, "ask_ms": round((time.perf_counter() - t_ask) * 1000.0, 1)}
    return out


def _traza(pick: dict, out: dict) -> dict:
    """Solo para medir (TRAZA): por que via salio la respuesta y con que trozo y linea del reranker."""
    top, meta = pick["top"], pick["meta"]
    if out["estado"] == "premisa_desmentida":
        ruta = "premisa"
    elif top is None:
        ruta = "abstencion"
    elif meta.get("ruta") == "codigo":
        ruta = "codigo"
    elif pick.get("alt"):
        ruta = "alt"
    elif top.get("vigente"):
        ruta = "vigente"
    elif top.get("exacto"):
        ruta = "exacto"
    elif top.get("cita"):
        ruta = "cita"
    elif top.get("origen") in ("enlace", "ruta"):
        ruta = top["origen"]
    elif meta.get("reserva"):
        ruta = "reserva"
    else:
        ruta = "reranker" if "rer_text" in top else "lexica"
    foco = (pick.get("focos") or {}).get(id(top), "") if top is not None else ""
    return {"ruta": ruta, "motivo": meta.get("abstencion", ""),
            "firme": top.get("firme") if top is not None else None,
            "rer_text": (top or {}).get("rer_text", ""), "linea_elegida": foco or pick["passage"],
            "top_id": (top or {}).get("id"),
            "top_texto": f"{top.get('title', '')} {top.get('section', '')} {top.get('body', '')}" if top is not None else "",
            "umbrales": meta.get("traza_umbrales"), "candidatos": meta.get("traza_candidatos") or [],
            "nota_pasaje": meta.get("nota_pasaje")}


