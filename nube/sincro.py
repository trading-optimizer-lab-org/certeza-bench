"""Sincronizacion E2EE sin pisar trabajo: revisiones inmutables, fusion por archivo y aplicacion atomica.

Modelo remoto (igual en GitHub y S3):
- Cada subida crea un objeto nuevo e inmutable `r-<rev>--p-<padres>.mem.enc` (rev = sello UTC con
  milisegundos + 8 hex aleatorios). No hay puntero mutable: la "cabeza" son las revisiones que no son
  padre de ninguna otra. Dos subidas simultaneas dejan dos cabezas: divergencia declarada, nada se borra.
- La rotacion solo borra revisiones viejas que no son cabeza, ni de los ultimos 30 dias (salvo que la
  release se acerque al tope del servicio: GitHub admite 1000 archivos por release).

Modelo local:
- `memoria/.mem/nube-sync.json` guarda la base (cabezas integradas y su manifiesto) ligada a la boveda,
  al id remoto y a la ruta. Si falta, esta danado o pertenece a otra vinculacion, no hay base.
- Fusion por archivo: con base comun se aplica lo que cambio solo en un lado; sin base se anade lo que
  falta y nunca se sobrescribe. Si ambos cambiaron, se conserva lo local y la version remota se guarda en
  memoria/.mem/conflictos/<rev>/ (no se publica nada hasta resolver). Los .jsonl se unen por lineas.
- Si la rotacion borro la base comun (equipo muy atrasado), se usa el manifiesto guardado de la base.
- Una revision que no autentica se aparta en cuarentena (con fecha y motivo) y se reintenta a las 24 h.
  Si la clave no abre ninguna revision del proyecto, es un error de integridad: no se toca nada.
- Los cambios locales se preparan, se respaldan y se aplican con diario: si el proceso muere a medias,
  la siguiente ejecucion deshace la operacion.
"""
from __future__ import annotations

import calendar
import json
import os
import re
import secrets
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import backends as bk
from . import config as cf
from . import cripto, paquete

REV_ID = r"\d{8}T\d{9}Z-[0-9a-f]{8}"
REV_NAME_RE = re.compile(rf"^r-(?P<rev>{REV_ID})(?:--p-(?P<parents>{REV_ID}(?:_{REV_ID})*))?\.mem\.enc$")
LEGACY_SNAP_RE = re.compile(r"^snap-(?P<stamp>\d{8}-\d{6}(?:-local)?)\.mem\.enc$")
LEGACY_HEAD = "legado"
MAX_REVS = 30
RETENCION_S = 30 * 86400  # la rotacion nunca borra revisiones de los ultimos 30 dias...
MAX_OBJETOS = 900  # ...salvo para no pasar del tope del servicio (GitHub: 1000 archivos por release)
CUARENTENA_S = 24 * 3600  # una revision apartada se vuelve a comprobar pasado este tiempo
DATOS_TIMEOUT = 10.0  # espera maxima del candado de datos compartido con el motor
MAX_PARENTS = 6
MAX_KNOWN = 4
STATE_VERSION = 2

OK, ERROR, CONFLICTO, SIN_RED, CONFIG, SECRETOS, PLAZO = 0, 1, 2, 3, 4, 5, 6
# Errores de subida que no se arreglan solos: hasta que el usuario actue, la nube no recibe nada.
RETENCIONES = frozenset({"retenido_secretos", "boveda_no_privada", "archivo_grande", "politica", "integridad",
                         "archivo_bloqueado"})


def _motor():
    from registro import cargar_motor

    return cargar_motor()


def _registro():
    import registro

    return registro


def _res(accion: str, codigo: int, mensaje: str = "", **extra) -> dict:
    return {"accion": accion, "codigo": codigo, "mensaje": mensaje, **extra}


def _now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime())


# =====================================================================
# Revisiones remotas
# =====================================================================
def new_rev_id(now: float | None = None) -> str:
    t = time.time() if now is None else now
    return f"{time.strftime('%Y%m%dT%H%M%S', time.gmtime(t))}{int((t % 1) * 1000):03d}Z-{secrets.token_hex(4)}"


def rev_name(rev: str, parents: list[str]) -> str:
    return f"r-{rev}" + (f"--p-{'_'.join(parents)}" if parents else "") + ".mem.enc"


def parse_rev_name(name: str) -> tuple[str, list[str]] | None:
    m = REV_NAME_RE.match(name)
    if not m:
        return None
    return m.group("rev"), (m.group("parents").split("_") if m.group("parents") else [])


def rev_time(rev: str) -> float:
    """Sello UTC (segundos) que lleva el id de una revision."""
    return calendar.timegm(time.strptime(rev[:15], "%Y%m%dT%H%M%S"))


@dataclass
class Remote:
    revs: dict[str, list[str]] = field(default_factory=dict)
    names: dict[str, str] = field(default_factory=dict)
    sizes: dict[str, int] = field(default_factory=dict)
    legacy_latest: bool = False
    legacy_snaps: list[str] = field(default_factory=list)
    ignoradas: list[str] = field(default_factory=list)

    @property
    def leaves(self) -> list[str]:
        parents = {p for ps in self.revs.values() for p in ps}
        return sorted(r for r in self.revs if r not in parents)

    def ancestors_first(self, rev: str):
        """Recorre rev y sus antecesores (anchura primero)."""
        queue, seen = [rev], set()
        while queue:
            cur = queue.pop(0)
            if cur in seen:
                continue
            seen.add(cur)
            yield cur
            queue.extend(self.revs.get(cur, []))


def read_remote(backend, rid: str, ignore: set[str] | None = None) -> Remote:
    """Lista el proyecto. Las revisiones en cuarentena (no autentican) no cuentan como cabezas."""
    remote = Remote()
    for obj in backend.list_project(rid):
        parsed = parse_rev_name(obj.name)
        if parsed:
            if ignore and parsed[0] in ignore:
                remote.ignoradas.append(parsed[0])
                continue
            remote.revs[parsed[0]] = parsed[1]
            remote.names[parsed[0]] = obj.name
            remote.sizes[parsed[0]] = obj.size
        elif obj.name == "latest.mem.enc":
            remote.legacy_latest = True
            remote.sizes[LEGACY_HEAD] = obj.size
        elif LEGACY_SNAP_RE.match(obj.name):
            remote.legacy_snaps.append(obj.name)
            remote.sizes[obj.name] = obj.size
    remote.legacy_snaps.sort()
    return remote


def local_policy(root: Path | None) -> tuple[list[str], bool]:
    """(carpetas extra locales, confiar en las del paquete). Solo una carpeta recien vinculada, sin
    configuracion propia, acepta las carpetas extra que declara la nube."""
    if root is None:
        return [], True
    m = _motor()
    cfg_path = root / "memoria" / ".mem-config.json"
    cfg = m.load_config(root)
    establecida = cfg_path.exists() and bool(set(cfg) - {"remote_id", "_error"})
    if not establecida:
        return [], True
    return [rel for rel, _ in m.resolve_extra_dirs(root, cfg)[0]], False


def download(backend, cfg: dict, rid: str, remote: Remote, head: str,
             root: Path | None = None) -> tuple[dict[str, bytes], dict[str, str]]:
    """Descarga, descifra y verifica una revision (o una copia antigua MEM1)."""
    size = remote.sizes.get(head if head in remote.revs or head == LEGACY_HEAD else head, 0)
    if size > paquete.MAX_BLOB_BYTES:
        raise paquete.PaqueteError(f"{head} ocupa {size} bytes; supera el maximo de paquete")
    extra, confiar = local_policy(root)
    if head == LEGACY_HEAD or head.startswith("snap-"):
        name = "latest.mem.enc" if head == LEGACY_HEAD else head
        data = cripto.decrypt_legacy_v1(backend.get(rid, name), cfg["key"])
        files, man, _ = paquete.unpack_legacy(data, extra, confiar)
        return files, man
    blob = backend.get(rid, remote.names[head])
    if len(blob) > paquete.MAX_BLOB_BYTES:
        raise paquete.PaqueteError(f"{head} supera el maximo de paquete")
    hdr, data = cripto.decrypt_v2(blob, cfg["key"], {"proj": rid, "rev": head})
    if list(hdr.get("parents") or []) != remote.revs[head][:MAX_PARENTS]:
        raise cripto.IntegrityError(f"Los padres declarados en {head} no coinciden con su nombre")
    files, man = paquete.unpack_verified(data, extra, confiar)
    if paquete.manifest_hash(man) != hdr.get("manifest_sha"):
        raise cripto.IntegrityError(f"El manifiesto de {head} no coincide con su cabecera")
    return files, man


def _clave_abre_otra(backend, cfg: dict, rid: str, remote: Remote, mala: str, pruebas: int = 3) -> bool:
    """Distingue una revision manipulada (otra si abre: la clave es buena) de una clave equivocada."""
    otras = sorted((r for r in remote.revs if r != mala and remote.sizes.get(r, 0) <= paquete.MAX_BLOB_BYTES),
                   reverse=True)
    for r in otras[:pruebas]:
        try:
            cripto.decrypt_v2(backend.get(rid, remote.names[r]), cfg["key"], {"proj": rid, "rev": r})
            return True
        except cripto.IntegrityError:
            continue
    return False


# =====================================================================
# Estado local
# =====================================================================
def state_path(root: Path) -> Path:
    return _motor().mem_dir(root) / "nube-sync.json"


def load_state(root: Path) -> tuple[dict, str | None]:
    p = state_path(root)
    if not p.exists():
        return {}, None
    try:
        data = json.loads(p.read_text(encoding="utf-8-sig"))
        if not isinstance(data, dict):
            raise ValueError("no es un objeto")
    except (OSError, ValueError) as exc:
        dest = p.with_name(f"nube-sync.danado-{time.strftime('%Y%m%d-%H%M%S')}.json")
        try:
            os.replace(p, dest)
        except OSError:
            pass
        return {}, f"estado de sincronizacion danado ({exc}); guardado en {dest.name} y tratado como primera vinculacion"
    if data.get("version") != STATE_VERSION:
        return {"legacy": data}, "estado de sincronizacion del formato antiguo; se trata como primera vinculacion"
    return data, None


def bound(state: dict, vid: str, rid: str, root: Path) -> bool:
    return (state.get("version") == STATE_VERSION and state.get("vault") == vid
            and state.get("remote_id") == rid and state.get("root") == str(root))


def save_state(root: Path, state: dict) -> None:
    clean = {k: v for k, v in state.items() if not k.startswith("_")}
    _motor().write_atomic(state_path(root), json.dumps(clean, ensure_ascii=False, indent=1) + "\n")


def _legacy_is_ours(backend, rid: str, remote: Remote, snap: str | None) -> bool:
    """Migracion: el estado antiguo prueba que la copia antigua de la nube la subio este equipo si su
    sello coincide con una copia `snap-` identica, byte a byte, a `latest`."""
    name = f"snap-{snap}.mem.enc" if snap else ""
    if not name or name not in remote.legacy_snaps or not remote.legacy_latest:
        return False
    return backend.get(rid, name) == backend.get(rid, "latest.mem.enc")


def _new_state(vid: str, rid: str, root: Path, old: dict) -> dict:
    keep = old if bound(old, vid, rid, root) else {}
    return {
        "version": STATE_VERSION, "vault": vid, "remote_id": rid, "root": str(root),
        "base": keep.get("base"), "conocidas": dict(keep.get("conocidas") or {}),
        "conflictos": list(keep.get("conflictos") or []), "cuarentena": _cuarentena(keep),
        "ultimo_ok": keep.get("ultimo_ok"),
        "ultimo_error": keep.get("ultimo_error"), "ultimo_resultado": keep.get("ultimo_resultado"),
    }


def _cuarentena(state: dict) -> dict:
    """Revisiones apartadas: rev -> {fecha, ts, motivo}. Una lista (formato anterior) se reintenta ya."""
    q = state.get("cuarentena") or {}
    if isinstance(q, list):
        q = {r: {"fecha": "", "ts": 0, "motivo": "apartada por una version anterior"} for r in q if isinstance(r, str)}
    return {r: dict(i) for r, i in q.items() if isinstance(i, dict)} if isinstance(q, dict) else {}


def _cuarentena_activa(state: dict, now: float | None = None) -> set[str]:
    now = time.time() if now is None else now
    return {r for r, i in _cuarentena(state).items() if now - float(i.get("ts") or 0) < CUARENTENA_S}


def _remember(state: dict, revs: list[str], manifest: dict[str, str]) -> None:
    state["base"] = {"revs": sorted(revs), "manifest": manifest}
    known = state.setdefault("conocidas", {})
    for r in revs:
        known[r] = manifest
    while len(known) > MAX_KNOWN:
        known.pop(sorted(known)[0])


# =====================================================================
# Marca de pendientes
# =====================================================================
def pending_path(root: Path) -> Path:
    return _motor().cloud_pending_path(root)


def mark_pending(root: Path) -> None:
    _motor().mark_cloud_pending(root)


def clear_pending(root: Path) -> None:
    pending_path(root).unlink(missing_ok=True)


def take_pending(root: Path) -> bool:
    p = pending_path(root)
    try:
        os.replace(p, p.with_name("nube-pendiente.tomado"))
        return True
    except FileNotFoundError:
        return False


def finish_pending(root: Path, success: bool) -> None:
    p = pending_path(root)
    taken = p.with_name("nube-pendiente.tomado")
    if not taken.exists():
        return
    if success or p.exists():
        taken.unlink(missing_ok=True)
    else:
        os.replace(taken, p)


# =====================================================================
# Aplicacion local con diario (A1)
# =====================================================================
def journal_path(root: Path) -> Path:
    return _motor().mem_dir(root) / "nube-diario.json"


def _target(root: Path, rel: str) -> Path:
    p = (root / rel).resolve()
    if not _motor().is_within(p, root.resolve()):
        raise paquete.PaqueteError(f"Ruta fuera del proyecto: {rel}")
    return p


class EdicionConcurrente(RuntimeError):
    """Un archivo cambio en disco entre la lectura y la aplicacion: no se pisa."""


class ArchivoBloqueado(EdicionConcurrente):
    """Un archivo o carpeta de datos no se puede leer (abierto en exclusiva, permisos): se reintenta, y si
    dura se avisa al arrancar sesion."""


WORK_RE = re.compile(r"^aplicando-\d{8}-\d{6}-[0-9a-f]{6}$")
MAX_RESPALDOS = 5


def _sha_file(p: Path) -> str | None:
    return paquete.manifest_of({"x": p.read_bytes()})["x"] if p.exists() else None


def _podar(respaldos: Path, conflictos: bool) -> None:
    """Conserva los MAX_RESPALDOS mas recientes de cada tipo (respaldos de aplicacion o copias de conflictos)."""
    dirs = sorted(p for p in respaldos.iterdir() if p.is_dir() and p.name.endswith("-conflictos") == conflictos)
    for viejo in dirs[:-MAX_RESPALDOS]:
        shutil.rmtree(viejo, ignore_errors=True)


def apply_changes(root: Path, writes: dict[str, bytes], deletes: list[str],
                  expected: dict[str, str] | None = None) -> None:
    """Prepara todo en una carpeta de trabajo, respalda lo que se sustituye y lo coloca.
    Ante cualquier fallo (archivo bloqueado, disco lleno) se deshace por completo.
    `expected` (ruta -> sha leido al planificar): si un archivo cambio mientras tanto, se aborta."""
    m = _motor()
    if not writes and not deletes:
        return
    op = f"{time.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(3)}"
    work = m.mem_dir(root) / f"aplicando-{op}"
    staged, backup = work / "nuevo", work / "respaldo"
    targets = sorted(set(writes) | set(deletes))
    for rel in targets:
        _target(root, rel)
    for rel, data in writes.items():
        dst = staged / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        with open(dst, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
    existed = [rel for rel in targets if _target(root, rel).exists()]
    # "nuevo" es la huella de lo que se coloca: al deshacer, un archivo que ya no es ni eso ni falta lo edito
    # alguien despues y no se pisa con el respaldo.
    journal = {"op": op, "fase": "respaldando", "work": work.name, "targets": targets, "existian": existed,
               "escribe": sorted(writes), "nuevo": paquete.manifest_of(writes)}
    m.write_atomic(journal_path(root), json.dumps(journal))
    # Candado de datos compartido con el motor (decide, supersede, inbox, confirm): nadie escribe
    # entre la comprobacion de lo leido y la colocacion.
    datos = m.lock_for(root, "datos", timeout=DATOS_TIMEOUT)
    tengo = False
    try:
        tengo = datos.acquire()
        if not tengo:
            raise EdicionConcurrente("la memoria se esta editando ahora mismo; se reintentara")
        if expected is not None:
            for rel in targets:
                if _sha_file(_target(root, rel)) != expected.get(rel):
                    raise EdicionConcurrente(f"{rel} cambio mientras se sincronizaba; se reintentara")
        for rel in existed:
            b = backup / rel
            b.parent.mkdir(parents=True, exist_ok=True)
            m._replace_retry(_target(root, rel), b, tries=10)
        journal["fase"] = "colocando"
        m.write_atomic(journal_path(root), json.dumps(journal))
        for rel in sorted(writes):
            dst = _target(root, rel)
            dst.parent.mkdir(parents=True, exist_ok=True)
            m._replace_retry(staged / rel, dst, tries=10)
    except BaseException:
        _rollback(root, journal)
        raise
    finally:
        if tengo:
            datos.release()
    if backup.exists():
        respaldos = m.mem_dir(root) / "respaldos"
        respaldos.mkdir(parents=True, exist_ok=True)
        try:
            os.replace(backup, respaldos / op)
        except OSError:
            pass
        _podar(respaldos, conflictos=False)
    shutil.rmtree(work, ignore_errors=True)
    journal_path(root).unlink(missing_ok=True)


def _journal_ok(root: Path, journal) -> bool:
    """Un diario solo se usa si es exactamente lo que escribe apply_changes: nombre de carpeta de
    trabajo propio y rutas de datos dentro del proyecto. Si no, se descarta sin borrar nada."""
    m = _motor()
    if not isinstance(journal, dict) or not isinstance(journal.get("work"), str):
        return False
    if not WORK_RE.match(journal["work"]) or journal.get("fase") not in ("respaldando", "colocando"):
        return False
    listas = [journal.get(k) for k in ("targets", "existian", "escribe")]
    if not all(isinstance(l, list) and all(isinstance(x, str) for x in l) for l in listas):
        return False
    targets = set(journal["targets"])
    if not set(journal["existian"]) <= targets or not set(journal["escribe"]) <= targets:
        return False
    nuevo = journal.get("nuevo")
    if nuevo is not None and not (isinstance(nuevo, dict) and set(nuevo) <= set(journal["escribe"])
                                  and all(isinstance(v, str) for v in nuevo.values())):
        return False
    for rel in targets:
        if not m.is_data_rel(rel, [rel.split("/")[0]]):
            return False
        try:
            _target(root, rel)
        except paquete.PaqueteError:
            return False
    return True


def _rollback(root: Path, journal: dict) -> list[str]:
    """Deshace una aplicacion. Devuelve los archivos que alguien edito despues (ni faltan ni son lo que
    se coloco): esos se conservan y su version anterior queda en memoria/.mem/respaldos/."""
    m = _motor()
    work = m.mem_dir(root) / journal["work"]
    backup = work / "respaldo"
    nuevo = journal.get("nuevo")  # un diario antiguo no la trae: se deshace como antes
    conservados = []
    for rel in journal["targets"]:
        dst = _target(root, rel)
        b = backup / rel
        actual = _sha_file(dst) if nuevo is not None else None
        ajeno = actual is not None and actual != nuevo.get(rel)
        if rel in journal["existian"]:
            if b.exists():
                if ajeno:
                    conservados.append(rel)
                    continue
                dst.parent.mkdir(parents=True, exist_ok=True)
                m._replace_retry(b, dst, tries=40)
        elif journal["fase"] == "colocando" and rel in journal["escribe"] and dst.exists():
            if ajeno:
                conservados.append(rel)
            else:
                dst.unlink()
    if conservados and backup.exists():
        respaldos = m.mem_dir(root) / "respaldos"
        respaldos.mkdir(parents=True, exist_ok=True)
        os.replace(backup, respaldos / journal["work"].removeprefix("aplicando-"))
        _podar(respaldos, conflictos=False)
    shutil.rmtree(work, ignore_errors=True)
    journal_path(root).unlink(missing_ok=True)
    return conservados


def recover(root: Path) -> str | None:
    """Si una aplicacion anterior se corto (proceso muerto), la deshace."""
    p = journal_path(root)
    if not p.exists():
        return None
    try:
        journal = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        p.unlink(missing_ok=True)
        return "diario de aplicacion ilegible; descartado"
    if not _journal_ok(root, journal):
        p.unlink(missing_ok=True)
        return "diario de aplicacion no valido; descartado sin borrar nada"
    conservados = _rollback(root, journal)
    msg = f"se deshizo una aplicacion interrumpida ({journal.get('op')})"
    if conservados:
        msg += (f"; CONFLICTO: {', '.join(conservados)} se edito despues del corte y se conserva tal cual; "
                "la version anterior queda en memoria/.mem/respaldos/")
    return msg


# =====================================================================
# Fusion
# =====================================================================
def _jsonl_lines(data: bytes) -> list[str]:
    # Solo "\n" separa registros: splitlines() tambien parte en U+2028 y similares dentro de un texto.
    return [l.rstrip("\r") for l in data.decode("utf-8-sig", errors="replace").split("\n") if l.strip()]


def _jsonl_id(line: str):
    try:
        rec = json.loads(line)
    except json.JSONDecodeError:
        return None
    i = rec.get("id") if isinstance(rec, dict) else None
    return i if isinstance(i, str) else None


def union_jsonl(local: bytes, remote: bytes, avisos: list[str] | None = None, rel: str = "") -> bytes:
    """Union por lineas: primero las locales en su orden y luego las remotas que faltan. Si un mismo id
    llega con dos versiones distintas se conservan ambas (local primero) y se avisa."""
    lines = _jsonl_lines(local)
    seen = {l.strip() for l in lines}
    ids = {i for i in map(_jsonl_id, lines) if i is not None}
    for l in _jsonl_lines(remote):
        if l.strip() in seen:
            continue
        seen.add(l.strip())
        i = _jsonl_id(l)
        if i is not None and i in ids and avisos is not None:
            avisos.append(f"{rel or 'jsonl'}: el id {i} llega con dos versiones distintas; se conservan ambas "
                          "(la remota detras). Revisalo")
        lines.append(l)
    return ("\n".join(lines) + "\n").encode("utf-8") if lines else b""


CONFIG_REL = "memoria/.mem-config.json"


POLICY_KEYS = frozenset({"extra_dirs", "code_repo"})


def merge_config(local: bytes, remote: bytes) -> tuple[bytes | None, bool]:
    """Fusiona la config por claves: se anade lo que falta y en claves distintas gana lo local.
    Devuelve (bytes fusionados o None si no es JSON, hubo_choque)."""
    try:
        lo = json.loads(local.decode("utf-8-sig"))
        re_ = json.loads(remote.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None, True
    if not isinstance(lo, dict) or not isinstance(re_, dict):
        return None, True
    choque = any(k in re_ and re_[k] != v for k, v in lo.items())
    if set(lo) - {"remote_id"}:
        # Config ya establecida: la nube no puede ampliar donde se escribe ni que repo de codigo se usa.
        politica = {k for k in POLICY_KEYS if k in re_ and k not in lo}
        choque = choque or bool(politica)
        re_view = {k: v for k, v in re_.items() if k not in politica}
    else:
        re_view = re_
    merged = {**re_view, **lo}
    if merged == re_:
        return remote, choque
    return (json.dumps(merged, ensure_ascii=False, indent=2) + "\n").encode("utf-8"), choque


def plan_merge(local_files: dict[str, bytes], local_man: dict[str, str], remote_files: dict[str, bytes],
               remote_man: dict[str, str], base_man: dict[str, str] | None, avisos: list[str] | None = None,
               solo_si_igual: bool = False):
    """Devuelve (escrituras, borrados, conflictos). Nunca sobrescribe un cambio local.
    `solo_si_igual`: la base solo se usa donde lo local coincide con ella; en el resto se actua como sin base
    (equipo sin estado propio: su copia local no tiene por que venir de esa base)."""
    writes: dict[str, bytes] = {}
    deletes: list[str] = []
    conflicts: list[tuple[str, bytes]] = []
    for rel in sorted(set(local_man) | set(remote_man)):
        l, r = local_man.get(rel), remote_man.get(rel)
        if l == r:
            continue
        if base_man is not None:
            b = base_man.get(rel)
            if l == b:
                if r is None:
                    deletes.append(rel)
                else:
                    writes[rel] = remote_files[rel]
                continue
            if r == b and not solo_si_igual:
                continue
        if base_man is None or solo_si_igual:
            if l is None:
                writes[rel] = remote_files[rel]
                continue
            if r is None:
                continue
        if l is not None and r is not None and rel.endswith(".jsonl"):
            merged = union_jsonl(local_files[rel], remote_files[rel], avisos, rel)
            if merged != local_files[rel]:
                writes[rel] = merged
            continue
        if l is not None and r is not None and rel == CONFIG_REL:
            merged, choque = merge_config(local_files[rel], remote_files[rel])
            if merged is not None:
                if merged != local_files[rel]:
                    writes[rel] = merged
                if choque:
                    conflicts.append((rel, remote_files[rel]))
                continue
        if l is None:
            writes[rel] = remote_files[rel]  # borrado aqui y editado alli: se conserva lo editado
            continue
        if r is None:
            continue  # editado aqui y borrado alli: se conserva lo editado
        conflicts.append((rel, remote_files[rel]))
    return writes, deletes, conflicts


def _nearest_known(remote: Remote, head: str, known: dict) -> dict | None:
    for r in remote.ancestors_first(head):
        if r in known:
            return known[r]
    return None


def _merge_base(remote: Remote, head: str, known: dict, base: dict | None) -> dict | None:
    """Base de fusion para una cabeza. Si la rotacion borro la cadena hasta lo conocido (equipo atrasado),
    vale el manifiesto de la base guardada: la cabeza es posterior y su historia esta cortada."""
    man = _nearest_known(remote, head, known)
    if man is not None or not base or not base.get("revs") or base.get("manifest") is None:
        return man
    cortada = any(r not in remote.revs for r in remote.ancestors_first(head))
    if cortada and head > max(base["revs"]):
        return base["manifest"]
    return None


def _base_comun(backend, cfg: dict, rid: str, remote: Remote, head: str, otras: list[str], known: dict,
                root: Path) -> dict | None:
    """Manifiesto del antecesor comun mas reciente de `head` y de las ramas ya integradas en esta ronda.
    Es la base correcta para unir dos ramas cuando este equipo no conoce ninguna (equipo recien vinculado
    o estado perdido): sin ella, cada diferencia entre ramas ajenas saldria como conflicto."""
    mias = set(remote.ancestors_first(head))
    comunes = {r for o in otras for r in remote.ancestors_first(o) if r in mias and r in remote.revs}
    if not comunes:
        return None
    # El mas cercano por estructura (no es antecesor de otro comun), no por sello: con relojes desfasados un
    # hijo puede llevar un sello anterior al de su padre.
    antecesores = {c: set(remote.ancestors_first(c)) - {c} for c in comunes}
    cercanos = [c for c in comunes if not any(c in antecesores[o] for o in comunes if o != c)]
    r = max(cercanos)
    if r in known:
        return known[r]
    try:
        return download(backend, cfg, rid, remote, r, root)[1]
    except (cripto.IntegrityError, paquete.PaqueteError):
        return None  # sin base fiable se vuelve a lo seguro: conflicto, nada se pisa


# =====================================================================
# Publicacion
# =====================================================================
def check_vault(backend, cfg: dict, vid: str) -> tuple[bool, str]:
    now = time.time()
    if cf.cached_visibility(vid, now) == "privado":
        return True, "privado"
    v = backend.visibility()
    cf.store_visibility(vid, v, now)
    if v == "privado":
        return True, v
    if v == "desconocido" and cfg.get("permitir_visibilidad_desconocida") is True:
        return True, v
    if v in ("publico", "interno"):
        return False, f"la boveda no es privada ({v}); no se sube nada (hazla privada)"
    return False, ("no se pudo comprobar que la boveda sea privada; no se sube nada "
                   "(o pon \"permitir_visibilidad_desconocida\": true en nube.json bajo tu responsabilidad)")


def _leer_local(root: Path, tolerar_ilegibles: bool = False) -> tuple[dict[str, bytes], dict[str, str], set[str],
                                                                       set[str]]:
    """(archivos, manifiesto, rutas grandes, rutas ilegibles). Un archivo de datos que existe pero no se puede
    leer (abierto en exclusiva, p. ej. un .csv en Excel) para la subida: sin el, la revision anunciaria a los
    otros equipos que se ha borrado. Al bajar se tolera (`tolerar_ilegibles`): se deja aparte y lo demas llega."""
    omitidos: dict[str, str] = {}
    files, _ = paquete.read_local(root, omitidos)
    carpetas = sorted(r for r, k in omitidos.items() if k == "carpeta")
    if carpetas:
        # Su contenido es desconocido, no vacio: ni se sube (seria un borrado) ni se baja encima.
        raise ArchivoBloqueado(f"la carpeta {carpetas[0]} no se pudo listar (permisos); no se sincroniza hasta "
                               "poder leerla")
    ilegibles = {r for r, k in omitidos.items() if k == "ilegible"}
    if ilegibles and not tolerar_ilegibles:
        raise ArchivoBloqueado(f"{sorted(ilegibles)[0]} no se pudo leer (abierto o bloqueado por otro programa); "
                               "no se sube nada hasta poder leerlo y se reintentara")
    return files, paquete.manifest_of(files), {r for r, k in omitidos.items() if k == "grande"}, ilegibles


def _grandes_en_nube(grandes: set[str], mans) -> dict | None:
    """Un archivo que la nube conoce y que aqui ya no entra por tamano no se puede publicar ni fusionar:
    la revision nueva lo daria por borrado en los otros equipos."""
    pegas = sorted(r for r in grandes if any(r in (man or {}) for man in mans))
    if not pegas:
        return None
    return _res("archivo_grande", CONFIG,
                f"{pegas[0]} supera el tamano maximo de dato y la nube ya lo tiene: no se sincroniza para no "
                "borrarlo en los otros equipos. Reducelo o sacalo de la memoria (y borralo tu) y vuelve a sincronizar",
                archivos=pegas)


def publish(root: Path, backend, cfg: dict, rid: str, vid: str, parents: list[str], state: dict) -> dict:
    # Se lee una sola vez: se revisan y se suben exactamente los mismos bytes.
    files, man, grandes, _ = _leer_local(root)
    base = state.get("base") or {}
    conocidas = state.get("conocidas") or {}
    # Con varias cabezas la base guarda un manifiesto vacio y los de cada cabeza estan en `conocidas`.
    pega = _grandes_en_nube(grandes, [base.get("manifest"), *(conocidas.get(r) for r in base.get("revs") or [])])
    if pega:
        return pega
    hits = _motor().scan_secrets(sorted(files.items()))
    if hits:
        return _res("retenido_secretos", SECRETOS,
                    f"No se sube: {len(hits)} posible(s) secreto(s) en lo que se iba a subir (ej: {hits[0]})",
                    secretos=hits)
    ok, detail = check_vault(backend, cfg, vid)
    if not ok:
        return _res("boveda_no_privada", CONFIG, detail)
    rev = new_rev_id()
    parents = sorted(parents)[:MAX_PARENTS]
    header = {"proj": rid, "rev": rev, "parents": parents, "manifest_sha": paquete.manifest_hash(man),
              "created": _now_iso(), "files": len(files)}
    blob = cripto.encrypt_v2(paquete.pack(files), cfg["key"], header)
    backend.put_new(rid, rev_name(rev, parents), blob)
    after = read_remote(backend, rid, _cuarentena_activa(state))
    if rev not in after.revs:
        return _res("error", ERROR, f"La revision {rev} no aparece tras subirla")
    _remember(state, [rev], man)
    _rotate(backend, rid, after, keep={rev, *parents})
    leaves = after.leaves
    if leaves != [rev]:
        others = [l for l in leaves if l != rev]
        return _res("divergente", CONFLICTO,
                    f"Subida {rev}, pero otro equipo subio a la vez ({', '.join(others)}). "
                    "Se fusionara en la siguiente sincronizacion; no se ha borrado nada.",
                    revision=rev, archivos=len(files), bytes=len(blob))
    return _res("subido", OK, f"Subida cifrada {rev} ({len(files)} archivos)", revision=rev, archivos=len(files),
                bytes=len(blob), manifiesto=paquete.manifest_hash(man))


def _rotate(backend, rid: str, remote: Remote, keep: set[str]) -> None:
    now = time.time()
    recientes = {r for r in remote.revs if now - rev_time(r) < RETENCION_S}
    protect = set(remote.leaves) | keep | recientes
    newest = set(sorted(remote.revs)[-MAX_REVS:])
    borrar = [r for r in sorted(remote.revs) if r not in newest and r not in protect]
    # Con muchas subidas en 30 dias la release llegaria al tope del servicio y no se podria subir nada mas:
    # entonces la retencion cede, de la mas vieja a la mas nueva (un equipo atrasado usa su base guardada).
    sobran = len(remote.revs) - len(borrar) - MAX_OBJETOS
    if sobran > 0:
        intocables = set(remote.leaves) | keep | newest
        borrar += [r for r in sorted(remote.revs) if r not in intocables and r not in borrar][:sobran]
    for r in borrar:
        try:
            backend.delete(rid, remote.names[r])
        except bk.BackendError:
            pass


# =====================================================================
# Sincronizacion
# =====================================================================
def _context(root: Path, cfg: dict | None, backend):
    cfg = cfg or cf.require(cf.effective_config(), need_key=True)
    reg = _registro()
    rid = reg.remote_id_de(root)
    if rid:
        # Una carpeta copiada trae el remote_id de la original: no se sincroniza contra su proyecto.
        for p in reg.cargar_proyectos():
            ruta = p.get("ruta")
            if p.get("remote_id") == rid and ruta and Path(ruta).exists() and not reg._misma_ruta(ruta, root):
                raise reg.ColisionError(
                    f"El id remoto '{rid}' pertenece a otra carpeta registrada ({ruta}); esta parece una copia. "
                    f"Vinculala con su propio id: python memori.py nube vincular --carpeta \"{root}\" --nuevo-id")
    else:
        rid = reg.asignar_remote_id(root, legado="auto")
    return cfg, rid, cf.vault_id(cfg), backend or bk.backend_from_config(cfg)


def run(root: Path, accion, *, cfg: dict | None = None, backend=None, lock_timeout: float = 30.0, **kw) -> dict:
    """Ejecuta `accion(root, cfg, rid, vid, backend, state, **kw)` bajo el candado de nube del proyecto."""
    m = _motor()
    root = Path(root).resolve()
    if not (root / "memoria").is_dir():
        return _res("error", ERROR, f"{root} no tiene carpeta memoria/")
    lock = m.lock_for(root, "nube", timeout=lock_timeout)
    if not lock.acquire():
        return _res("ocupado", PLAZO, "Otra sincronizacion de este proyecto esta en curso")
    own = backend is None
    try:
        recovered = recover(root)
        try:
            cfg, rid, vid, backend = _context(root, cfg, backend)
        except (cf.ConfigError, _registro().RegistroError) as exc:
            return _res("configuracion", CONFIG, str(exc))
        old, problem = load_state(root)
        state = _new_state(vid, rid, root, old)
        state["_legado_snap"] = (old.get("legacy") or {}).get("last_remote_snap")
        if recovered and "CONFLICTO" in recovered:
            state.setdefault("_avisos", []).append(recovered)
        try:
            res = accion(root, cfg, rid, vid, backend, state, **kw)
        except bk.OfflineError as exc:
            res = _res("sin_red", SIN_RED, str(exc))
        except (cripto.IntegrityError, paquete.PaqueteError) as exc:
            res = _res("integridad", ERROR, f"Paquete remoto rechazado: {exc}")
        except bk.BackendError as exc:
            res = _res("error", ERROR, str(exc))
        except ArchivoBloqueado as exc:
            mark_pending(root)
            res = _res("archivo_bloqueado", PLAZO, str(exc))
        except EdicionConcurrente as exc:
            mark_pending(root)
            res = _res("reintentar", PLAZO, str(exc))
        except OSError as exc:
            res = _res("error_local", ERROR, f"No se pudo aplicar en local (archivo bloqueado o disco lleno); "
                       f"no se ha cambiado nada: {exc}")
        except Exception as exc:  # nunca dejar un hook sin respuesta ni perder la marca de pendiente
            mark_pending(root)
            res = _res("error", ERROR, f"Error inesperado ({type(exc).__name__}): {exc}")
        if state.get("_avisos"):
            res["avisos"] = state["_avisos"]
            res["mensaje"] = (res["mensaje"] + " | " if res["mensaje"] else "") + "; ".join(state["_avisos"])
        if problem:
            res["aviso_estado"] = problem
        if recovered:
            res["recuperado"] = recovered
        state["ultimo_resultado"] = res["accion"]
        if res["codigo"] == OK:
            state["ultimo_ok"] = _now_iso()
            # Mientras quede algo sin subir, una subida retenida sigue sin arreglar: el error se conserva.
            if not pending_path(root).exists():
                state["ultimo_error"] = None
        else:
            state["ultimo_error"] = {"cuando": _now_iso(), "accion": res["accion"], "mensaje": res["mensaje"]}
        if res["accion"] not in ("configuracion",):
            save_state(root, state)
        res["remote_id"] = rid
        return res
    finally:
        if own and backend is not None and hasattr(backend, "close"):
            backend.close()
        lock.release()


def _reindex(root: Path) -> None:
    try:
        _motor().build_index(root)
    except Exception:
        pass


def _sync(root: Path, cfg: dict, rid: str, vid: str, backend, state: dict, direction: str = "push",
          deadline: float | None = None) -> dict:
    if state.get("conflictos"):
        mark_pending(root)
        return _res("conflicto_pendiente", CONFLICTO,
                    f"Hay {len(state['conflictos'])} conflicto(s) sin resolver; no se sincroniza hasta resolverlos "
                    "(python memori.py nube resolver --carpeta <ruta> --usar local|remoto)",
                    conflictos=state["conflictos"])
    if deadline and hasattr(backend, "set_timeout"):
        backend.set_timeout(max(1.0, deadline - time.perf_counter()))
    local_files, local_man, grandes, ilegibles = _leer_local(root, tolerar_ilegibles=direction == "pull")
    base = state.get("base")
    state["cuarentena"] = _cuarentena(state)
    cuarentena = _cuarentena_activa(state)  # las caducadas (24 h) se vuelven a comprobar
    for _ in range(6):
        res = _sync_ronda(root, cfg, rid, vid, backend, state, direction, deadline, local_files, local_man, base,
                          cuarentena, grandes, ilegibles)
        if res is not None:
            return res
    return _res("error", ERROR, "Demasiadas revisiones remotas rechazadas seguidas")


def _avisar_retencion(state: dict) -> None:
    """Las subidas van en segundo plano y sin pantalla: la bajada del arranque cuenta si la ultima se retuvo."""
    err = state.get("ultimo_error") or {}
    if err.get("accion") in RETENCIONES:
        state.setdefault("_avisos", []).append(f"la ultima subida se retuvo y la nube no recibe cambios: "
                                               f"{str(err.get('mensaje', ''))[:200]}")


def _sync_ronda(root, cfg, rid, vid, backend, state, direction, deadline, local_files, local_man, base, cuarentena,
                grandes=frozenset(), ilegibles=frozenset()):
    """Una ronda de sincronizacion. Devuelve None si hubo que poner revisiones en cuarentena."""
    remote = read_remote(backend, rid, cuarentena)
    heads = remote.leaves
    legacy = not remote.revs and remote.legacy_latest
    q = state["cuarentena"]
    conocidas = state.get("conocidas") or {}
    for r in list(q):
        # Fuera si ya no existe en la nube, o si caduco y es una revision que este equipo ya verifico.
        if (r not in remote.revs and r not in remote.ignoradas) or (r in conocidas and r not in cuarentena):
            q.pop(r)

    if not heads and not legacy:
        if not local_files:
            return _res("al_dia", OK, "Nada que sincronizar")
        if direction == "pull":
            mark_pending(root)
            _avisar_retencion(state)
            return _res("pendiente_subida", OK, "Hay memoria local sin subir")
        res = publish(root, backend, cfg, rid, vid, [], state)
        _after_publish(root, res)
        return res

    if base is not None and sorted(base.get("revs") or []) == heads:
        if local_man == base.get("manifest") and not ilegibles:
            # Sin clear_pending: una marca creada durante esta ronda es una edicion nueva que aun no ha subido.
            # La marca tomada al empezar (.tomado) la limpia finish_pending.
            return _res("al_dia", OK, "Memoria al dia")
        if direction == "pull":
            mark_pending(root)
            _avisar_retencion(state)
            return _res("pendiente_subida", OK, "Hay cambios locales sin subir")
        res = publish(root, backend, cfg, rid, vid, heads, state)
        _after_publish(root, res)
        return res

    sources = []
    malas = []
    for h in (heads or [LEGACY_HEAD]):
        try:
            files, man = download(backend, cfg, rid, remote, h, root)
        except paquete.PoliticaError as exc:
            return _res("politica", CONFIG, str(exc))
        except (cripto.IntegrityError, paquete.PaqueteError) as exc:
            if h == LEGACY_HEAD:
                raise
            if isinstance(exc, cripto.ClaveIncorrecta) and not state.get("_clave_ok"):
                if not _clave_abre_otra(backend, cfg, rid, remote, h):
                    raise cripto.ClaveIncorrecta(
                        f"la clave E2EE de este equipo no abre ninguna revision de {rid} (clave distinta a la del "
                        "equipo que subio, o revisiones manipuladas). No se ha tocado nada local ni remoto") from exc
                state["_clave_ok"] = True
            malas.append(f"{h} ({exc})")
            cuarentena.add(h)
            q[h] = {"fecha": _now_iso(), "ts": time.time(), "motivo": str(exc)[:200]}
            continue
        state["_clave_ok"] = True
        if q.pop(h, None) is not None:
            state.setdefault("_avisos", []).append(f"la revision {h} vuelve a autenticar y sale de la cuarentena")
        sources.append((h, files, man))
        if deadline and time.perf_counter() > deadline:
            return _res("plazo_agotado", PLAZO, "La nube tardo demasiado; no se ha tocado nada local")
    if malas:
        # Una revision que no autentica no bloquea a nadie: se aparta (con fecha y motivo), se avisa y se
        # vuelve a calcular. Se reintenta pasadas 24 h; `nube liberar-cuarentena` la reintenta ya.
        state.setdefault("_avisos", []).extend(f"revision rechazada y apartada: {m_}" for m_ in malas)
        return None
    if deadline and time.perf_counter() > deadline:
        return _res("plazo_agotado", PLAZO, "La nube tardo demasiado; no se ha tocado nada local")

    known = dict(state.get("conocidas") or {})
    if base is not None:
        for r in base.get("revs") or []:
            known.setdefault(r, base.get("manifest") or {})
    cur_files, cur_man = dict(local_files), dict(local_man)
    writes: dict[str, bytes] = {}
    deletes: set[str] = set()
    conflicts = []
    avisos: list[str] = []
    integradas: list[str] = []
    # Lo que aqui no se puede leer (solo al bajar) o no entra por tamano ni se escribe ni se borra: la
    # fusion trae todo lo demas y es publish quien retiene la subida si la nube conoce ese archivo.
    apartados = set(ilegibles) | set(grandes)
    for h, rfiles, rman in sources:
        merge_base = None
        seguro = False
        if h == LEGACY_HEAD:
            if base is not None and not base.get("revs"):
                merge_base = base.get("manifest")
            elif _legacy_is_ours(backend, rid, remote, state.get("_legado_snap")):
                merge_base = rman  # la copia antigua es antecesora de lo local
            else:
                merge_base = None
        else:
            merge_base = _merge_base(remote, h, known, base)
            otras = [o for o in heads if o != h]
            if merge_base is None and otras:
                # Equipo sin base propia y varias ramas: la base es su antecesor comun. Para la primera rama
                # solo vale donde lo local coincide con ella (una copia local ajena nunca se da por buena).
                merge_base = _base_comun(backend, cfg, rid, remote, h, otras, known, root)
                seguro = merge_base is not None and not integradas
            integradas.append(h)
        if apartados:
            # Solo se pueden dejar aparte si la nube no los ha tocado: si no, la base nueva los daria por
            # integrados y el cambio remoto (o su borrado) se perderia al volver a leerlos.
            tocados = sorted(r for r in apartados
                             if (r in rman if merge_base is None else rman.get(r) != merge_base.get(r)))
            if tocados:
                if tocados[0] in ilegibles:
                    raise ArchivoBloqueado(f"{tocados[0]} esta bloqueado por otro programa y la nube trae un cambio "
                                             "suyo; se reintentara cuando se pueda leer")
                return _res("archivo_grande", CONFIG,
                            f"{tocados[0]} supera el tamano maximo de dato y la nube trae un cambio suyo: no se "
                            "sincroniza para no perder ninguna de las dos versiones. Reducelo y vuelve a sincronizar",
                            archivos=tocados)
            rfiles = {k: v for k, v in rfiles.items() if k not in apartados}
            rman = {k: v for k, v in rman.items() if k not in apartados}
        w, d, c = plan_merge(cur_files, cur_man, rfiles, rman, merge_base, avisos, solo_si_igual=seguro)
        for rel, data in w.items():
            cur_files[rel] = data
            cur_man[rel] = paquete.manifest_of({rel: data})[rel]
            writes[rel] = data
            deletes.discard(rel)
        for rel in d:
            cur_files.pop(rel, None)
            cur_man.pop(rel, None)
            writes.pop(rel, None)
            deletes.add(rel)
        conflicts += [(h, rel, data) for rel, data in c]

    apply_changes(root, writes, sorted(deletes), expected=local_man)
    if avisos:
        state.setdefault("_avisos", []).extend(dict.fromkeys(avisos))
    if writes or deletes:
        _reindex(root)
    head_revs = [h for h, _, _ in sources if h != LEGACY_HEAD]
    single_man = sources[0][2] if len(sources) == 1 else None
    changed = f"{len(writes)} actualizado(s), {len(deletes)} borrado(s)"

    if conflicts:
        cdir = _motor().mem_dir(root) / "conflictos"
        items = []
        for h, rel, data in conflicts:
            dest = cdir / h / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            _motor().write_atomic(dest, data)
            items.append({"archivo": rel, "cabeza": h, "copia": dest.relative_to(root).as_posix()})
        state["conflictos"] = items
        known_state = state.setdefault("conocidas", {})
        for h, _, man in sources:
            if h != LEGACY_HEAD:
                known_state[h] = man
        while len(known_state) > MAX_KNOWN + len(head_revs):
            known_state.pop(sorted(known_state)[0])
        state["base"] = {"revs": sorted(head_revs), "manifest": single_man if single_man is not None else {}}
        mark_pending(root)
        return _res("conflicto", CONFLICTO,
                    f"{len(items)} archivo(s) cambiaron aqui y en la nube. Se conserva lo local y la version remota "
                    "esta en memoria/.mem/conflictos/. Resuelve con: python memori.py nube resolver --carpeta "
                    f"\"{root}\" --usar local|remoto ({changed})", conflictos=items)

    if direction == "pull" or (single_man is not None and cur_man == single_man and head_revs):
        if single_man is not None:
            _remember(state, head_revs, single_man)
        else:
            # Varias ramas: se fusionan en disco y se publica la union en la proxima subida.
            known_state = state.setdefault("conocidas", {})
            for h, _, man in sources:
                known_state[h] = man
            while len(known_state) > MAX_KNOWN + len(head_revs):
                known_state.pop(sorted(known_state)[0])
        if single_man is None or cur_man != single_man or ilegibles:
            mark_pending(root)
            _avisar_retencion(state)
        # Si coincide no se borra la marca: pudo crearla una edicion hecha mientras se bajaba (la limpia finish_pending).
        accion = "bajado" if single_man is not None and cur_man == single_man else "fusionado"
        return _res(accion, OK, f"Memoria actualizada desde la nube ({changed})", cabezas=heads)

    # Las ramas recien integradas pueden traer un archivo que aqui no entra por tamano: no se publica sin el.
    pega = _grandes_en_nube(grandes, [man for _, _, man in sources])
    if pega:
        mark_pending(root)
        return pega
    res = publish(root, backend, cfg, rid, vid, head_revs, state)
    _after_publish(root, res)
    if res["codigo"] == OK:
        res["accion"] = "fusionado_y_subido" if (writes or deletes or len(sources) > 1 or legacy) else res["accion"]
        res["mensaje"] += f" tras integrar la nube ({changed})"
    return res


def _after_publish(root: Path, res: dict) -> None:
    """La marca solo se quita si lo que hay en disco es exactamente lo publicado: una edicion hecha
    durante la subida deja la marca y el trabajador hace otra ronda."""
    if res["codigo"] == OK:
        files, _ = paquete.read_local(root)
        if paquete.manifest_hash(paquete.manifest_of(files)) == res.pop("manifiesto", None):
            clear_pending(root)
        else:
            mark_pending(root)
    else:
        res.pop("manifiesto", None)
        mark_pending(root)


def sync(root: Path, direction: str = "push", *, plazo: float | None = None, **kw) -> dict:
    # perf_counter y no monotonic: en Windows con Python < 3.13 monotonic va a saltos de 15,6 ms y un plazo
    # corto no se veia agotado hasta despues de tocar archivos.
    deadline = time.perf_counter() + plazo if plazo else None
    return run(root, _sync, direction=direction, deadline=deadline, **kw)


def sync_worker(root: Path, consolidar: float = 8.0, max_rondas: int = 6, max_espera: float = 60.0, **kw) -> dict:
    """Proceso de fondo de los hooks: espera a que paren las ediciones y sube; repite si hubo mas.
    Si otro proceso ya esta subiendo este proyecto, sale: ese proceso vera la marca pendiente."""
    m = _motor()
    root = Path(root).resolve()
    lock = m.lock_for(root, "nube-trabajador", timeout=2.0)
    if not lock.acquire():
        return _res("ocupado", OK, "Ya hay un proceso subiendo este proyecto")
    last = _res("al_dia", OK, "Nada pendiente")
    try:
        for _ in range(max_rondas):
            p = pending_path(root)
            start = time.monotonic()
            while True:
                try:
                    age = time.time() - p.stat().st_mtime
                except FileNotFoundError:
                    return last
                if age >= consolidar or time.monotonic() - start >= max_espera:
                    break
                time.sleep(min(1.0, max(0.05, consolidar - age)))
            if not take_pending(root):
                return last
            last = sync(root, "push", **kw)
            finish_pending(root, last["codigo"] == OK)
            if last["codigo"] != OK:
                return last
        return last
    finally:
        lock.release()


# =====================================================================
# Resolver, restaurar e historial
# =====================================================================
def _resolve(root: Path, cfg: dict, rid: str, vid: str, backend, state: dict, usar: str = "local") -> dict:
    items = state.get("conflictos") or []
    if not items:
        return _res("sin_conflictos", OK, "No hay conflictos pendientes")
    m = _motor()
    cdir = (m.mem_dir(root) / "conflictos").resolve()
    if usar == "remoto":
        writes = {}
        for it in sorted(items, key=lambda x: x["cabeza"]):
            copia = (root / it["copia"]).resolve()
            if not m.is_within(copia, cdir) or not m.is_data_rel(it["archivo"], [it["archivo"].split("/")[0]]):
                return _res("error", ERROR, f"Entrada de conflicto no valida: {it}")
            writes[it["archivo"]] = copia.read_bytes()
        apply_changes(root, writes, [])
        _reindex(root)
    # Las copias remotas no se borran: pasan a respaldos/ por si la eleccion fue la equivocada.
    src = m.mem_dir(root) / "conflictos"
    if src.exists():
        respaldos = m.mem_dir(root) / "respaldos"
        respaldos.mkdir(parents=True, exist_ok=True)
        os.replace(src, respaldos / f"{time.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(3)}-conflictos")
        _podar(respaldos, conflictos=True)
    state["conflictos"] = []
    res = _sync(root, cfg, rid, vid, backend, state, "push")
    if res["codigo"] == OK:
        res["accion"] = "resuelto"
        res["mensaje"] = f"Conflictos resueltos con la version {usar}. " + res["mensaje"]
    return res


def resolve(root: Path, usar: str = "local", **kw) -> dict:
    if usar not in ("local", "remoto"):
        return _res("error", ERROR, "--usar debe ser local o remoto")
    return run(root, _resolve, usar=usar, **kw)


def liberar_cuarentena(root: Path, lock_timeout: float = 30.0) -> dict:
    """Saca de la cuarentena todas las revisiones apartadas: la proxima sincronizacion las comprueba de nuevo.
    Solo toca el estado local (sin red ni configuracion)."""
    root = Path(root).resolve()
    if not (root / "memoria").is_dir():
        return _res("error", ERROR, f"{root} no tiene carpeta memoria/")
    lock = _motor().lock_for(root, "nube", timeout=lock_timeout)
    if not lock.acquire():
        return _res("ocupado", PLAZO, "Otra sincronizacion de este proyecto esta en curso")
    try:
        state, _ = load_state(root)
        q = _cuarentena(state)
        if not q:
            return _res("sin_cuarentena", OK, "No hay revisiones en cuarentena")
        state["cuarentena"] = {}
        save_state(root, state)
        return _res("liberado", OK, f"{len(q)} revision(es) fuera de la cuarentena; se comprobaran en la "
                    "proxima sincronizacion", revisiones=sorted(q))
    finally:
        lock.release()


def _find_rev(remote: Remote, ref: str) -> str | None:
    if ref in remote.revs:
        return ref
    if ref in (LEGACY_HEAD, "latest") and remote.legacy_latest:
        return LEGACY_HEAD
    snap = ref if ref.startswith("snap-") else f"snap-{ref.removeprefix('legado:')}.mem.enc"
    if snap in remote.legacy_snaps:
        return snap
    pref = [r for r in remote.revs if r.startswith(ref)]
    return pref[0] if len(pref) == 1 else None


def _restore(root: Path, cfg: dict, rid: str, vid: str, backend, state: dict, ref: str = "",
             forzar: bool = False) -> dict:
    remote = read_remote(backend, rid, _cuarentena_activa(state))
    target = _find_rev(remote, ref)
    if target is None:
        return _res("error", ERROR, f"No existe la revision {ref} (mira: nube historial)")
    local_files, _ = paquete.read_local(root)
    local_man = paquete.manifest_of(local_files)
    base_man = (state.get("base") or {}).get("manifest")
    if not forzar and local_files and local_man != base_man:
        return _res("cambios_sin_publicar", CONFLICTO,
                    "Hay cambios locales sin publicar; restaurar los sustituiria. Sube primero (nube subir) "
                    "o repite con --forzar (lo sustituido queda en memoria/.mem/respaldos/).")
    files, man = download(backend, cfg, rid, remote, target, root)
    writes = {rel: files[rel] for rel in man if local_man.get(rel) != man[rel]}
    deletes = sorted(rel for rel in local_man if rel not in man)
    # Lo que habia al comprobar: si algo cambia durante la descarga, no se pisa.
    esperado = dict(local_man)
    for rel in [*writes, *deletes]:
        esperado.setdefault(rel, _sha_file(_target(root, rel)))
    try:
        apply_changes(root, writes, deletes, expected=esperado)
    except EdicionConcurrente as exc:
        mark_pending(root)
        return _res("edicion_durante_restauracion", CONFLICTO,
                    f"No se ha restaurado nada: {exc}. Tu edicion se conserva; repite la restauracion "
                    "cuando acabes de editar.")
    _reindex(root)
    state["conflictos"] = []
    heads = remote.leaves
    if len(heads) == 1:
        hman = man if heads[0] == target else download(backend, cfg, rid, remote, heads[0], root)[1]
        _remember(state, heads, hman)
        if hman != man:
            mark_pending(root)
    else:
        state["base"] = None
        mark_pending(root)
    return _res("restaurado", OK, f"Restaurada {target}: {len(writes)} archivo(s) escritos y {len(deletes)} retirados. "
                "Se publicara como revision nueva en la proxima subida.", revision=target)


def restore(root: Path, ref: str, forzar: bool = False, **kw) -> dict:
    return run(root, _restore, ref=ref, forzar=forzar, **kw)


def history(backend, rid: str) -> dict:
    remote = read_remote(backend, rid)
    leaves = set(remote.leaves)
    return {
        "revisiones": [{"rev": r, "padres": remote.revs[r], "cabeza": r in leaves} for r in sorted(remote.revs)],
        "legado": (["latest"] if remote.legacy_latest else []) + [s[5:-8] for s in remote.legacy_snaps],
    }


def manifest_report(root: Path) -> dict:
    m = _motor()
    files, problems = m.data_files(Path(root).resolve())
    return {"archivos": [rel for rel, _ in files], "problemas": problems, "secretos": m.scan_secrets(files)}
