# =====================================================================
# CLI
# =====================================================================
def _hook_path_is_memory(root: Path, fp: str) -> bool:
    """True si el archivo editado es de memoria (acepta rutas absolutas y relativas)."""
    if not fp:
        return True
    p = Path(fp.replace("\\", "/"))
    if not p.is_absolute():
        p = root / p
    try:
        p = p.resolve()
    except OSError:
        return False
    root_r = root.resolve()
    if p in (root_r / "AGENTS.md", root_r / "CLAUDE.md"):
        return True
    if is_within(p, root_r / "memoria"):
        return True
    return any(is_within(p, d) for _, d in resolve_extra_dirs(root_r, load_config(root_r))[0])


def _arranque_con_extensiones(root: Path) -> dict:
    """_run_startup mas los avisos de los modulos registrados en _AL_ARRANCAR (vacio: identico)."""
    res = _run_startup(root)
    for fn in _AL_ARRANCAR:
        try:
            res["avisos"].extend(fn(root) or [])
        except Exception as exc:  # una extension nunca rompe el arranque
            res["avisos"].append(f"Aviso: la extension de arranque {getattr(fn, '__name__', fn)} fallo "
                                 f"({type(exc).__name__}: {exc}).")
    return res


def _cmd_hook(root: Path, cmd: str) -> None:
    if cmd == "session-start":
        avisos = _arranque_con_extensiones(root)["avisos"]
        if avisos:
            print("AVISO MEMORIA:\n" + "\n".join(avisos))
    elif cmd == "pre-compact":
        trigger_cloud_sync(root, "push")
        print(
            "AVISO MEMORIA (antes de compactar): si tomaste una decision guardala con "
            "`python memoria/mem.py decide ...`, y si cambio el estado actualiza `memoria/estado.md` "
            "(o `inbox-add` si trabajas en paralelo)."
        )
    elif cmd == "hook-check":
        try:
            # El agente manda JSON en UTF-8; la codificacion local de Windows romperia rutas con tildes.
            raw = sys.stdin.buffer.read().decode("utf-8-sig", errors="replace") if not sys.stdin.isatty() else ""
            payload = json.loads(raw) if raw.strip() else {}
        except (OSError, ValueError, AttributeError):
            payload = {}
        ti = payload.get("tool_input") or {} if isinstance(payload, dict) else {}
        fp = ti.get("file_path") or ti.get("path") or "" if isinstance(ti, dict) else ""
        if not _hook_path_is_memory(root, str(fp)):
            return
        avisos = lint_project(root, fast=True)
        trigger_cloud_sync(root, "push")
        if avisos:  # se imprime al final: stdout debe llevar un unico objeto JSON
            _print_post_tool_context(
                "AVISO MEMORIA: el vigilante de memoria/ ha encontrado esto tras la ultima edicion:\n"
                + "\n".join(f"- {a}" for a in avisos[:6])
            )


def _print_post_tool_context(text: str) -> None:
    """PostToolUse solo hace llegar al agente el campo additionalContext de un JSON en stdout."""
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": text}}))


class _FastArgs:
    __slots__ = ("root", "cmd", "query", "id", "path", "limit", "max_chars", "json", "alt",
                 "include_overturned", "idle", "stop", "solo_avisos",
                 "title", "decision", "discarded", "why", "paths", "old_id", "responde_a",
                 "autor", "agente", "modelo", "canal", "confianza")

    def __init__(self, **kw):
        for k in self.__slots__:
            setattr(self, k, kw.get(k))


def _fast_parse_cli(argv: list[str]) -> _FastArgs | None:
    """Camino rapido sin importar argparse ni _colorize para los subcomandos mas frecuentes."""
    if not argv or "-h" in argv or "--help" in argv:
        return None
    i = 0
    root_arg = None
    if argv[0] == "--root" and len(argv) >= 3:
        root_arg = Path(argv[1])
        i = 2
    elif argv[0].startswith("--root="):
        root_arg = Path(argv[0][7:])
        i = 1
    if i >= len(argv):
        return None
    cmd = argv[i]
    rest = argv[i + 1:]
    if cmd == "_semantic-worker":
        idle = _WORKER_IDLE_DEFAULT
        stop = False
        j = 0
        while j < len(rest):
            tok = rest[j]
            if tok == "--stop":
                stop = True
                j += 1
            elif tok == "--idle" and j + 1 < len(rest):
                try:
                    idle = float(rest[j + 1])
                except ValueError:
                    return None
                j += 2
            else:
                return None
        return _FastArgs(root=root_arg, cmd=cmd, idle=idle, stop=stop)
    if cmd == "arranque":
        solo_avisos = False
        as_json = False
        for tok in rest:
            if tok == "--solo-avisos":
                solo_avisos = True
            elif tok == "--json":
                as_json = True
            else:
                return None
        return _FastArgs(root=root_arg, cmd=cmd, solo_avisos=solo_avisos, json=as_json)
    if cmd == "session-start":
        if rest:
            return None
        return _FastArgs(root=root_arg, cmd=cmd)
    if cmd in ("decide", "supersede"):
        old_id = ""
        j = 0
        if cmd == "supersede":
            if not rest or rest[0].startswith("-"):
                return None
            old_id = rest[0]
            j = 1
        vals = {"title": "", "decision": "", "discarded": "", "why": "", "responde_a": "",
                "autor": "", "agente": "", "modelo": "", "canal": "", "confianza": ""}
        paths: list[str] = []
        opt_map = {"--title": "title", "--decision": "decision", "--discarded": "discarded",
                   "--why": "why", "--responde-a": "responde_a", "--autor": "autor",
                   "--agente": "agente", "--modelo": "modelo", "--canal": "canal", "--confianza": "confianza"}
        while j < len(rest):
            tok = rest[j]
            if tok in opt_map and j + 1 < len(rest):
                vals[opt_map[tok]] = rest[j + 1]
                j += 2
            elif tok == "--paths":
                j += 1
                while j < len(rest) and not rest[j].startswith("-"):
                    paths.append(rest[j])
                    j += 1
            else:
                return None
        if not vals["title"] or not vals["decision"]:
            return None
        if vals["canal"] and vals["canal"] not in PROCEDENCIA_CANALES:
            return None
        if vals["confianza"] and vals["confianza"] not in PROCEDENCIA_CONFIANZAS:
            return None
        return _FastArgs(root=root_arg, cmd=cmd, old_id=old_id, paths=paths, **vals)
    if cmd not in ("ask", "search", "for-file", "expand"):
        return None
    pos: list[str] = []
    limit = 3 if cmd == "ask" else 5
    max_chars = ASK_MAX_CHARS if cmd == "ask" else 0
    as_json = False
    inc_over = False
    alts: list[str] = []
    q_opt = ""
    j = 0
    while j < len(rest):
        tok = rest[j]
        if tok == "--json" and cmd != "expand":
            as_json = True
            j += 1
        elif tok == "--include-overturned" and cmd in ("search", "for-file"):
            inc_over = True
            j += 1
        elif tok == "--limit" and cmd != "expand" and j + 1 < len(rest):
            try:
                limit = int(rest[j + 1])
            except ValueError:
                return None
            j += 2
        elif tok == "--max-chars" and cmd in ("ask", "expand") and j + 1 < len(rest):
            try:
                max_chars = int(rest[j + 1])
            except ValueError:
                return None
            j += 2
        elif tok == "--alt" and cmd == "ask" and j + 1 < len(rest):
            alts.append(rest[j + 1])
            j += 2
        elif tok == "--query" and cmd == "expand" and j + 1 < len(rest):
            q_opt = rest[j + 1]
            j += 2
        elif tok.startswith("-"):
            return None
        else:
            pos.append(tok)
            j += 1
    if len(pos) != 1:
        return None
    if cmd in ("ask", "search"):
        return _FastArgs(root=root_arg, cmd=cmd, query=pos[0], limit=limit, max_chars=max_chars,
                         json=as_json, alt=alts, include_overturned=inc_over)
    if cmd == "for-file":
        return _FastArgs(root=root_arg, cmd=cmd, path=pos[0], limit=limit, json=as_json,
                         include_overturned=inc_over)
    return _FastArgs(root=root_arg, cmd=cmd, id=pos[0], query=q_opt, max_chars=max_chars)


def main() -> None:
    fast = _fast_parse_cli(sys.argv[1:])
    if fast is not None:
        _fijar_raiz_worker(find_project_root(fast.root) if fast.root else None)
        if fast.cmd == "_semantic-worker":
            if fast.stop:
                stopped = _stop_semantic_worker()
                print("Worker semantico detenido." if stopped else "No habia worker semantico activo.")
            else:
                _run_semantic_worker(idle_s=fast.idle)
            return
        root = find_project_root(fast.root)
        if fast.cmd == "session-start":
            try:
                _cmd_hook(root, fast.cmd)
            except Exception as exc:
                print(f"AVISO MEMORIA: el hook {fast.cmd} fallo ({type(exc).__name__}: {exc}).")
            sys.exit(0)
        try:
            handled = False
            if fast.cmd in ("ask", "search", "expand") and capa_config(root):
                fn = {"ask": _capa_manejar_ask, "search": _capa_manejar_search, "expand": _capa_manejar_expand}[fast.cmd]
                handled = bool(fn(root, fast))
            if not handled:
                _dispatch(root, fast)
        except (DecisionError, CodificacionError, FileNotFoundError, PermissionError, TimeoutError) as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            sys.exit(2)
        return
    import argparse

    kw_ap = {"color": False} if sys.version_info >= (3, 14) else {}
    parser = argparse.ArgumentParser(description=f"Motor de memoria certeza {MOTOR_VERSION}", **kw_ap)
    parser.add_argument("--root", type=Path, default=None)
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_idx = sub.add_parser("index")
    p_idx.add_argument("--force", action="store_true")
    p_idx.add_argument("--vectores", action="store_true", help="Precalcula los vectores de la capa semantica")
    p_idx.add_argument("--calibracion-conformal", action="store_true",
                       help="Calibra umbrales del reranker con Split Conformal sintetico del proyecto")
    p_s = sub.add_parser("search")
    p_s.add_argument("query")
    p_s.add_argument("--limit", type=int, default=5)
    p_s.add_argument("--include-overturned", action="store_true")
    p_s.add_argument("--json", action="store_true")
    p_e = sub.add_parser("expand")
    p_e.add_argument("id")
    p_e.add_argument("--query", default="", help="Devuelve solo el pasaje relevante a esta consulta")
    p_e.add_argument("--max-chars", type=int, default=0)
    p_ask = sub.add_parser("ask")
    p_ask.add_argument("query")
    p_ask.add_argument("--limit", type=int, default=3)
    p_ask.add_argument("--max-chars", type=int, default=ASK_MAX_CHARS)
    p_ask.add_argument("--json", action="store_true")
    p_ask.add_argument("--alt", action="append", default=[],
                       help="Reformulacion de la misma pregunta (repetible): solo se usa si la original no encuentra nada")
    p_rel = sub.add_parser("relacionados")
    p_rel.add_argument("id")
    p_rel.add_argument("--saltos", type=int, choices=(1, 2), default=1)
    p_rel.add_argument("--limit", type=int, default=8)
    p_rel.add_argument("--include-overturned", action="store_true")
    p_rel.add_argument("--json", action="store_true")
    p_conf = sub.add_parser("confirm")
    p_conf.add_argument("nota", help="Nota de memoria/notas o de extra_dirs a confirmar, o id de decision (dec-...)")
    p_conf.add_argument("--autor", default="",
                        help="Quien confirma (si saca algo de la cuarentena y falta: user.name de Git)")
    sub.add_parser("migrate-decisions")
    p_d = sub.add_parser("decide")
    p_d.add_argument("--title", required=True)
    p_d.add_argument("--decision", required=True)
    p_d.add_argument("--discarded", default="")
    p_d.add_argument("--why", default="")
    p_d.add_argument("--paths", nargs="*", default=[])
    p_sup = sub.add_parser("supersede")
    p_sup.add_argument("old_id")
    p_sup.add_argument("--title", required=True)
    p_sup.add_argument("--decision", required=True)
    p_sup.add_argument("--discarded", default="")
    p_sup.add_argument("--why", default="")
    p_sup.add_argument("--paths", nargs="*", default=[])
    for p_dec in (p_d, p_sup):
        p_dec.add_argument("--responde-a", default="",
                           help="Preguntas o alias con que se buscara (separados por |): ayudan a encontrarla con otras palabras")
        p_dec.add_argument("--autor", default="", help="Quien la toma (procedencia; no se indexa)")
        p_dec.add_argument("--agente", default="", help="Agente que la escribe, si es un agente (procedencia)")
        p_dec.add_argument("--modelo", default="", help="Modelo del agente (procedencia)")
        p_dec.add_argument("--canal", default="", choices=("",) + PROCEDENCIA_CANALES,
                           help="Canal por el que entra (consola si hay procedencia y falta)")
        p_dec.add_argument("--confianza", default="", choices=("",) + PROCEDENCIA_CONFIANZAS,
                           help="verificada | cuarentena (si falta y hay --agente: confianza_agente; si no, verificada)")
    p_in = sub.add_parser("inbox-add")
    p_in.add_argument("--agent", required=True)
    p_in.add_argument("--section", default="General")
    p_in.add_argument("--text", required=True)
    sub.add_parser("inbox-flush")
    sub.add_parser("boot")
    p_l = sub.add_parser("lint")
    p_l.add_argument("--fast", action="store_true")
    p_l.add_argument("--json", action="store_true")
    p_ff = sub.add_parser("for-file")
    p_ff.add_argument("path")
    p_ff.add_argument("--limit", type=int, default=5)
    p_ff.add_argument("--include-overturned", action="store_true")
    p_ff.add_argument("--json", action="store_true")
    sub.add_parser("stats")
    sub.add_parser("estado").add_argument("--json", action="store_true")
    sub.add_parser("lecciones-repetidas")
    p_arr = sub.add_parser("arranque", help="Sincroniza, avisa y muestra estado y lecciones al empezar")
    p_arr.add_argument("--solo-avisos", action="store_true")
    p_arr.add_argument("--json", action="store_true")
    for hook in ("session-start", "pre-compact", "hook-check"):
        sub.add_parser(hook)
    p_wk = sub.add_parser("_semantic-worker")
    p_wk.add_argument("--idle", type=float, default=_WORKER_IDLE_DEFAULT)
    p_wk.add_argument("--stop", action="store_true")
    manejadores: dict = {}
    for registrar in _EXTENSIONES_CLI:  # subcomandos y opciones de otros modulos de motor/ (ver _cabecera.py)
        for cmd, fn in (registrar(sub, sub.choices) or {}).items():
            manejadores.setdefault(cmd, []).append(fn)

    args = parser.parse_args()
    _fijar_raiz_worker(find_project_root(args.root) if args.root else None)
    if args.cmd == "_semantic-worker":
        if args.stop:
            stopped = _stop_semantic_worker()
            print("Worker semantico detenido." if stopped else "No habia worker semantico activo.")
        else:
            _run_semantic_worker(idle_s=args.idle)
        return
    root = find_project_root(args.root)

    if args.cmd in ("session-start", "pre-compact", "hook-check"):
        try:
            _cmd_hook(root, args.cmd)
        except Exception as exc:  # un hook nunca debe romper la sesion del agente
            msg = f"AVISO MEMORIA: el hook {args.cmd} fallo ({type(exc).__name__}: {exc})."
            if args.cmd == "hook-check":
                _print_post_tool_context(msg)
            else:
                print(msg)
        sys.exit(0)

    try:
        if not any(fn(root, args) for fn in manejadores.get(args.cmd, ())):
            _dispatch(root, args)
    except (DecisionError, CodificacionError, FileNotFoundError, PermissionError, TimeoutError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(2)


def _dispatch(root: Path, args) -> None:
    if args.cmd == "index":
        info = build_index(root, force=args.force, vectores=args.vectores,
                           calibrar_conformal=True if args.calibracion_conformal else None)
        if args.vectores and not info["vectores"]["modelo"]:
            info["vectores"] = "capa semantica no instalada"
        print(json.dumps(info, ensure_ascii=False))
    elif args.cmd in ("search", "for-file"):
        if args.cmd == "search":
            res = search_docs(root, args.query, limit=args.limit, include_overturned=args.include_overturned)
        else:
            res = for_file_docs(root, args.path, limit=args.limit, include_overturned=args.include_overturned)
        print(json.dumps(res, ensure_ascii=False, indent=2) if args.json else format_search_output(res))
    elif args.cmd == "ask":
        out = ask(root, args.query, limit=args.limit, max_chars=args.max_chars, alts=args.alt)
        if args.json:
            print(json.dumps(out, ensure_ascii=False, indent=2))
        else:
            print(out["texto"] + (f"\n{out['texto_zona_gris']}" if out.get("texto_zona_gris") else ""))
    elif args.cmd == "expand":
        print(expand_doc(root, args.id, query=args.query, max_chars=args.max_chars))
    elif args.cmd == "relacionados":
        with Ctx(root) as ctx:
            c, err = get_doc(ctx, args.id)
            rel = _related_ctx(ctx, args.id, args.saltos, args.limit, args.include_overturned) if c else []
        if c is None:
            print(f"ERROR: {err}", file=sys.stderr)
            sys.exit(2)
        if args.json:
            print(json.dumps(rel, ensure_ascii=False, indent=2))
        elif not rel:
            print(f"Sin relacionados para {c['id']}.")
        else:
            for r in rel:
                via = f" vía {r['via']}" if r["via"] else ""
                anulada = " [ANULADA]" if r["estado"] in OVERTURNED_STATUSES else ""
                print(f"{'  ' * (r['salto'] - 1)}{r['dir']} [{r['id']}] {r['titulo']}{anulada}{via}")
    elif args.cmd == "stats":
        print(stats_report(root))
    elif args.cmd == "estado":
        rep = status_report(root)
        if args.json:
            print(json.dumps(rep, ensure_ascii=False, indent=2))
        else:
            n = rep["nube"]
            cs = rep["capa_semantica"]
            print(f"Motor {rep['motor']} | {rep['indice']['documentos']} documentos indexados")
            print(f"Capa semantica: {cs['embedder'] or 'no instalada'} + {cs['reranker'] or 'sin reranker'}"
                  + (f" (licencia {cs['licencia_reranker']})" if cs["licencia_reranker"] else ""))
            for modelo, err in cs["errores_carga"].items():
                print(f"ERROR: el modelo {modelo} esta instalado pero no carga: {err}")
            if n["desactivada"]:
                print('Nube: DESACTIVADA en este proyecto ("nube": false en memoria/.mem-config.json); no se sube ni se baja nada')
            else:
                print(f"Nube: id {n['remote_id'] or 'sin vincular'} | pendiente de subir: {'si' if n['pendiente_subir'] else 'no'}"
                      f" | ultimo ok: {n['ultimo_ok'] or '-'} | conflictos: {len(n['conflictos'])}")
                if n["ultimo_error"]:
                    print(f"Ultimo error de nube: {n['ultimo_error']}")
            for p in rep["extra_dirs_problemas"]:
                print(f"Aviso: {p}")
    elif args.cmd == "arranque":
        res = _arranque_con_extensiones(root)  # primero: pull e inbox pueden cambiar estado.md antes de leerlo
        avisos = res["avisos"]
        if args.solo_avisos and not args.json:
            print("AVISO MEMORIA:\n" + "\n".join(avisos) if avisos else "OK: memoria al dia.")
            return
        textos = {}
        for nombre in ("estado", "lecciones"):
            f = root / "memoria" / f"{nombre}.md"
            textos[nombre] = read_text(f) if f.exists() else ""
        if args.json:
            print(json.dumps({"avisos": avisos, "drift_commits": res["drift_commits"],
                              "uncommitted": res["uncommitted"], "conflictos": res["conflictos"], **textos},
                             ensure_ascii=False, indent=2))
            return
        print("AVISO MEMORIA:\n" + "\n".join(avisos) if avisos else "OK: memoria al dia (sin conflictos ni avisos).")
        for nombre, txt in textos.items():
            print(f"\n===== memoria/{nombre}.md =====\n{txt.rstrip()}")
    elif args.cmd == "lecciones-repetidas":
        reps = find_repeated_lessons(root)
        if not reps:
            print("Sin lecciones repetidas detectadas en memoria/lecciones.md.")
            return
        print(f"Detectado(s) {len(reps)} grupo(s) de lecciones repetidas (candidatas a candado o .automejora/):")
        for idx, g in enumerate(reps, 1):
            print(f"\n  [{idx}] ({g['count']}x)")
            for l in g["lines"]:
                print(f"      {l}")
        print("\nSiguiente paso (candado antes que texto):")
        print("  - Proyecto de codigo: anade test/linter/hook que lo bloquee.")
        print("  - Texto o regla general: python ~/certeza/automejora/automejora.py desde-leccion . "
              "--texto \"<leccion>\" --prohibir \"...\" --entrada \"...\" --criterio \"...\"")
    elif args.cmd == "confirm":
        if procedencia_es_id_decision(args.nota):
            print(procedencia_confirmar_decision(root, args.nota, autor=args.autor))
        else:
            print(confirm_note(root, args.nota, autor=args.autor))
        trigger_cloud_sync(root, "push")
    elif args.cmd == "migrate-decisions":
        st = migrate_decisions_md(root)
        print(f"Migracion: {st['nuevas']} nuevas, {st['ya_existian']} ya existian, "
              f"{st['marcadas_superadas']} marcadas como superadas (de {st['total_md']} en decisiones.md).")
        for d in st["descartadas"]:
            print(f"Descartada por id repetido (revisala a mano): {d}")
        if st["nuevas"] or st["marcadas_superadas"]:
            trigger_cloud_sync(root, "push")
    elif args.cmd in ("decide", "supersede"):
        rec = add_decision(root, args.title, args.decision, args.discarded, args.why, args.paths,
                           supersedes=getattr(args, "old_id", ""), responde_a=args.responde_a,
                           procedencia=procedencia_de_args(args), confianza=args.confianza)
        verb = f"Sustituida {rec['supersedes']} ->" if rec["supersedes"] else "Guardada"
        cuarentena = " [cuarentena: confirma con `mem.py confirm <id>`]" if rec.get("confianza") == "cuarentena" else ""
        print(f"{verb} {rec['id']}: {rec['title']}{cuarentena}")
        trigger_cloud_sync(root, "push")
    elif args.cmd == "inbox-add":
        print(f"Aviso guardado en {inbox_add(root, args.agent, args.section, args.text).name}")
    elif args.cmd == "inbox-flush":
        n = inbox_flush(root)
        print(f"Integrados {n} avisos en estado.md")
        if n:
            trigger_cloud_sync(root, "push")
    elif args.cmd == "boot":
        print(json.dumps(boot_check(root), ensure_ascii=False, indent=2))
    elif args.cmd == "lint":
        avisos = lint_project(root, fast=args.fast)
        if args.json:
            print(json.dumps({"ok": not avisos, "avisos": avisos}, ensure_ascii=False, indent=2))
        elif not avisos:
            print("OK: 0 avisos")
        else:
            for a in avisos:
                print(f"- {a}")
        sys.exit(1 if avisos else 0)


if __name__ == "__main__":
    main()
