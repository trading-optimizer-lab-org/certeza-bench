# =====================================================================
# NUBE: marca duradera de pendientes y llamada a certeza.py
# =====================================================================
def cloud_pending_path(root: Path) -> Path:
    return mem_dir(root) / "nube-pendiente"


def mark_cloud_pending(root: Path) -> None:
    import secrets

    write_atomic(cloud_pending_path(root), json.dumps({"ts": time.time(), "n": secrets.token_hex(4)}) + "\n")


def _cloud_configured() -> bool:
    return (Path.home() / ".certeza" / "nube.json").exists() or bool(
        os.environ.get("CERTEZA_GH_REPO") or os.environ.get("CERTEZA_R2_ENDPOINT")
    )


def _certeza_py() -> Path | None:
    cands = []
    if os.environ.get("CERTEZA_HOME"):
        cands.append(Path(os.environ["CERTEZA_HOME"]) / "certeza.py")
    cands.append(Path.home() / "certeza" / "certeza.py")
    return next((c for c in cands if c.exists()), None)


def trigger_cloud_sync(root: Path, direction: str) -> str:
    """push: deja marca duradera y lanza un proceso desacoplado que consolida ediciones.
    pull: sincrono con plazo; el plazo se comprueba antes de tocar archivos locales."""
    if os.environ.get("MEM_NO_AUTO_SYNC") == "1" or not _cloud_configured():
        return ""
    if load_config(root).get("nube") is False:  # interruptor por proyecto en .mem-config.json
        return ""
    if politica_activar(root) == "air-gapped":  # privacidad air-gapped: ni se sube ni se baja nada
        return ""
    certeza_py = _certeza_py()
    if certeza_py is None:
        return ""
    base = [sys.executable, str(certeza_py), "nube", "sync", "--carpeta", str(root), "--silencioso"]
    import subprocess

    if direction == "pull":
        try:
            r = subprocess.run(base + ["--direccion", "pull", "--plazo", "5"], capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=20)
            return (r.stdout or "").strip()
        except subprocess.TimeoutExpired:
            return "[AVISO SYNC] La nube no respondio a tiempo; se reintentara en la siguiente sincronizacion."
        except OSError:
            return ""
    try:
        mark_cloud_pending(root)
        # Si ya hay un trabajador subiendo este proyecto, vera la marca: no se lanza otro proceso.
        worker = lock_for(root, "nube-trabajador")
        if not worker.acquire(timeout=0):
            return ""
        worker.release()
        kwargs: dict = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, "stdin": subprocess.DEVNULL}
        if os.name == "nt":
            kwargs["creationflags"] = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
        else:
            kwargs["start_new_session"] = True
        subprocess.Popen(base + ["--direccion", "push", "--consolidar", "8"], **kwargs)
    except OSError:
        pass
    return ""


def _read_sync_state(root: Path) -> dict:
    p = mem_dir(root) / "nube-sync.json"
    if not p.exists():
        return {}
    try:
        data = json.loads(read_text(p))
        return data if isinstance(data, dict) else {"_error": "estado de sincronizacion danado"}
    except (OSError, json.JSONDecodeError):
        return {"_error": "estado de sincronizacion danado"}


def status_report(root: Path) -> dict:
    root = root.resolve()
    cfg = load_config(root)
    info = build_index(root)
    with Ctx(root, index=False) as ctx:
        kinds = dict(ctx.conn.execute("SELECT kind, COUNT(*) FROM docs GROUP BY kind").fetchall())
        gen = _generation(ctx.conn)
    raw, bad = read_decisions_raw(root)
    _, dinfo = resolve_decisions(raw)
    sem_spec = _pick(cfg, "MEM_EMBEDDER", "embedder", SEM_MODELS, None)
    rer_spec = _pick(cfg, "MEM_RERANKER", "reranker", RERANK_MODELS, 6)
    # Que los archivos esten no basta: se cargan para saber si de verdad funcionan.
    # Si ya cargaron bien con estos mismos archivos y versiones no se repite la carga (~1 s cada uno).
    if sem_spec and not _carga_verificada(sem_spec) and get_semantic_ctx(cfg) is None and sem_spec[0] in _LOAD_ERRORS:
        sem_spec = None
    if rer_spec and not _carga_verificada(rer_spec) and get_reranker_ctx(cfg) is None and rer_spec[0] in _LOAD_ERRORS:
        rer_spec = None
    sync = _read_sync_state(root)
    return {
        "motor": MOTOR_VERSION,
        "indice": {"documentos": info["total_docs"], "por_tipo": kinds, "generacion": gen},
        "capa_semantica": {
            "desactivada": os.environ.get("MEM_NO_SEMANTIC") == "1",
            "embedder": sem_spec[0] if sem_spec else None,
            "reranker": rer_spec[0] if rer_spec else None,
            "licencia_reranker": rer_spec[5] if rer_spec else None,
            "errores_carga": dict(_LOAD_ERRORS),
        },
        "decisiones": {"lineas_corruptas": bad, "bifurcaciones": dinfo["forks"]},
        "extra_dirs_problemas": info.get("problemas", []),
        "nube": {
            "desactivada": cfg.get("nube") is False,
            # Con la nube apagada no se sube nada: no hay nada pendiente aunque quede la marca antigua.
            "pendiente_subir": cfg.get("nube") is not False and cloud_pending_path(root).exists(),
            "remote_id": cfg.get("remote_id"),
            "ultimo_ok": sync.get("ultimo_ok"),
            "ultimo_error": sync.get("ultimo_error"),
            "conflictos": conflict_files(root),
            "estado_danado": bool(sync.get("_error")),
        },
    }


