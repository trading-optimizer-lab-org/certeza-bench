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

Formatos (docs/politica-cripto.md): se leen MEM1, MEM2 y MEM3. Mientras la boveda no tenga llavero se
escribe MEM2; `nube migrar` crea el llavero (espacio `_llavero`) y desde entonces solo se escribe MEM3.
Cada proyecto guarda un corte (`corte-mem3.mem.key`, cifrado con la clave de datos) con las revisiones
MEM2 que existian al pasar a MEM3: cualquier otra MEM2 se rechaza (proteccion contra el retroceso).
Las carpetas de cliente van en su propio bloque MEM3 con su propia clave (nube/claves_cliente.py): al
borrar un cliente se destruye su clave y sus bloques se omiten al leer cualquier revision.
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
from comandos import i18n

for _lang, _msgs in {
    "es": {"nube.lib.rotacion_llaveros_pendientes": "Clave maestra rotada (llavero epoca {epoca}), pero no se pudieron "
           "borrar {n} llaveros antiguos: {nombres}. Quien tenga la clave anterior aun los abre. Repite nube "
           "rotar-clave o borralos a mano en esos destinos. La clave maestra ya ha cambiado: imprime un kit nuevo (clave kit) "
           "y lleva la clave nueva a tus otros equipos"},
    "en": {"nube.lib.rotacion_llaveros_pendientes": "Master key rotated (keyring epoch {epoca}), but {n} old keyrings "
           "could not be deleted: {nombres}. Whoever has the previous key can still open them. Run nube rotar-clave "
           "again or delete them by hand in those destinations. The master key has already changed: print a new kit (clave "
           "kit) and take the new key to your other machines"},
}.items():
    i18n.MENSAJES.setdefault(_lang, {}).update(_msgs)

REV_ID = r"\d{8}T\d{9}Z-[0-9a-f]{8}"
REV_NAME_RE = re.compile(rf"^r-(?P<rev>{REV_ID})(?:--p-(?P<parents>{REV_ID}(?:_{REV_ID})*))?\.mem\.enc$")
LEGACY_SNAP_RE = re.compile(r"^snap-(?P<stamp>\d{8}-\d{6}(?:-local)?)\.mem\.enc$")
LEGACY_HEAD = "legado"
# Espacio de la boveda para el llavero: empieza por "_", que ningun id de proyecto puede llevar (registro.py).
LLAVERO_RID = "_llavero"
LLAVERO_RE = re.compile(r"^llavero-e(?P<epoca>\d{6})\.mem\.key$")
CORTE_NAME = "corte-mem3.mem.key"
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
RETENCIONES = frozenset({"retenido_secretos", "retenido_privacidad", "boveda_no_privada", "archivo_grande", "politica", "integridad",
                         "archivo_bloqueado", "cliente_borrado"})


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
    corte: bool = False  # el proyecto ya paso a MEM3
    corte_mem2: set[str] | None = None  # revisiones MEM2 legitimas (se lee del corte al necesitarlas)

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
        elif obj.name == CORTE_NAME:
            remote.corte = True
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
        raise paquete.PaqueteError(i18n.t("nube.lib.rev_supera_maximo", rev=head, size=size))
    extra, confiar = local_policy(root)
    if head == LEGACY_HEAD or head.startswith("snap-"):
        name = "latest.mem.enc" if head == LEGACY_HEAD else head
        legitimas = _mem2_legitimas(backend, cfg, rid, remote)
        if legitimas is not None and head not in legitimas:
            raise cripto.Retroceso(i18n.t("nube.lib.rev_copia_antigua", rev=head))
        blob = backend.get(rid, name)
        try:
            data = cripto.decrypt_legacy_v1(blob, cfg["key"])
        except cripto.IntegrityError:
            heredada = _clave_heredada(backend, cfg)  # tras rotar, el historico se abre con la clave MEM2
            if not heredada:
                raise
            data = cripto.decrypt_legacy_v1(blob, heredada)
        files, man, _ = paquete.unpack_legacy(data, extra, confiar)
        return files, man
    hdr, data = _abrir_rev(backend, cfg, rid, remote, head)
    if list(hdr.get("parents") or []) != remote.revs[head][:MAX_PARENTS]:
        raise cripto.IntegrityError(i18n.t("nube.lib.rev_padres", rev=head))
    files, man = paquete.unpack_verified(data, extra, confiar)
    # Con bloques de cliente destruidos (borrado por cliente) el manifiesto ya no puede cuadrar: cada bloque
    # que queda se autentico con la cabecera y se comprobo contra su propio manifiesto.
    if paquete.manifest_hash(man) != hdr.get("manifest_sha") and not hdr.get("_omitidos"):
        raise cripto.IntegrityError(i18n.t("nube.lib.rev_manifiesto", rev=head))
    return files, man


def _clave_abre_otra(backend, cfg: dict, rid: str, remote: Remote, mala: str, pruebas: int = 3) -> bool:
    """Distingue una revision manipulada (otra si abre: la clave es buena) de una clave equivocada."""
    otras = sorted((r for r in remote.revs if r != mala and remote.sizes.get(r, 0) <= paquete.MAX_BLOB_BYTES),
                   reverse=True)
    for r in otras[:pruebas]:
        try:
            _abrir_rev(backend, cfg, rid, remote, r)
            return True
        except cripto.IntegrityError:
            continue
    return False


def _abrir_rev(backend, cfg: dict, rid: str, remote: Remote, head: str) -> tuple[dict, bytes]:
    """(cabecera autenticada, tar.gz) de una revision MEM2 o MEM3, con la proteccion contra el retroceso."""
    blob = backend.get(rid, remote.names[head])
    if len(blob) > paquete.MAX_BLOB_BYTES:
        raise paquete.PaqueteError(i18n.t("nube.lib.rev_supera_maximo_corto", rev=head))
    expect = {"proj": rid, "rev": head}
    fmt = cripto.formato(blob)
    if fmt == 3:
        hdr, bloques = _descifrar_v3(backend, cfg, blob, expect)
        return hdr, paquete.tar_de_bloques(bloques)
    if fmt != 2:
        raise cripto.IntegrityError(i18n.t("nube.lib.rev_no_mem", rev=head))
    legitimas = _mem2_legitimas(backend, cfg, rid, remote)
    if legitimas is not None and head not in legitimas:
        raise cripto.Retroceso(i18n.t("nube.lib.rev_mem2_posterior", rev=head))
    try:
        return cripto.decrypt_v2(blob, cfg["key"], expect)
    except cripto.ClaveIncorrecta:
        heredada = _clave_heredada(backend, cfg)
        if not heredada:
            raise
        return cripto.decrypt_v2(blob, heredada, expect)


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
            raise ValueError(i18n.t("nube.lib.no_es_objeto"))
    except (OSError, ValueError) as exc:
        dest = p.with_name(f"nube-sync.danado-{time.strftime('%Y%m%d-%H%M%S')}.json")
        try:
            os.replace(p, dest)
        except OSError:
            pass
        return {}, i18n.t("nube.lib.estado_danado", exc=exc, nombre=dest.name)
    if data.get("version") != STATE_VERSION:
        return {"legacy": data}, i18n.t("nube.lib.estado_formato_antiguo")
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
        # Una vez visto el corte MEM3 no se vuelve atras: si desaparece de la nube, se para (retroceso).
        "fmt_min": keep.get("fmt_min"),
    }


def _cuarentena(state: dict) -> dict:
    """Revisiones apartadas: rev -> {fecha, ts, motivo}. Una lista (formato anterior) se reintenta ya."""
    q = state.get("cuarentena") or {}
    if isinstance(q, list):
        q = {r: {"fecha": "", "ts": 0, "motivo": i18n.t("nube.lib.apartada_version_anterior")} for r in q if isinstance(r, str)}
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
        raise paquete.PaqueteError(i18n.t("nube.lib.ruta_fuera_proyecto", ruta=rel))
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
            raise EdicionConcurrente(i18n.t("nube.lib.memoria_editando"))
        if expected is not None:
            for rel in targets:
                if _sha_file(_target(root, rel)) != expected.get(rel):
                    raise EdicionConcurrente(i18n.t("nube.lib.rel_cambio_sincro", rel=rel))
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
    if not all(isinstance(ln, list) and all(isinstance(x, str) for x in ln) for ln in listas):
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
        return i18n.t("nube.lib.diario_ilegible")
    if not _journal_ok(root, journal):
        p.unlink(missing_ok=True)
        return i18n.t("nube.lib.diario_no_valido")
    conservados = _rollback(root, journal)
    msg = i18n.t("nube.lib.diario_deshecho", op=journal.get('op'))
    if conservados:
        msg += (i18n.t("nube.lib.diario_conflicto", conservados=', '.join(conservados)))
    return msg


# =====================================================================
# Fusion
# =====================================================================
def _jsonl_lines(data: bytes) -> list[str]:
    # Solo "\n" separa registros: splitlines() tambien parte en U+2028 y similares dentro de un texto.
    return [ln.rstrip("\r") for ln in data.decode("utf-8-sig", errors="replace").split("\n") if ln.strip()]


def _jsonl_id(line: str):
    try:
        rec = json.loads(line)
    except json.JSONDecodeError:
        return None
    i = rec.get("id") if isinstance(rec, dict) else None
    return i if isinstance(i, str) else None


def union_jsonl(local: bytes, remote: bytes, avisos: list[str] | None = None, rel: str = "",
                base: bytes | None = None) -> bytes:
    """Union por lineas: primero las locales en su orden y luego las remotas que faltan. Si un mismo id
    llega con dos versiones distintas se conservan ambas (local primero) y se avisa.
    Con `base` (la version comun, si se pudo leer) es una fusion a 3 bandas: una linea de la base que un lado
    borro no vuelve, ni la local que borro la nube ni la remota que se borro aqui.
    Si el resultado son las mismas lineas que lo local, se devuelven los bytes locales tal cual; si no, se
    conservan su BOM y su fin de linea (CRLF o LF)."""
    lines_local = _jsonl_lines(local)
    lines_remote = _jsonl_lines(remote)
    en_base = {ln.strip() for ln in _jsonl_lines(base)} if base is not None else set()
    en_remota = {ln.strip() for ln in lines_remote}
    # Borrado en la nube: estaba en la base y ya no esta en la remota.
    lines = [ln for ln in lines_local if not (ln.strip() in en_base and ln.strip() not in en_remota)]
    seen = {ln.strip() for ln in lines_local}
    ids = {i for i in map(_jsonl_id, lines) if i is not None}
    for ln in lines_remote:
        if ln.strip() in seen or ln.strip() in en_base:
            continue  # ya esta aqui, o estaba en la base y aqui se borro
        seen.add(ln.strip())
        i = _jsonl_id(ln)
        if i is not None and i in ids and avisos is not None:
            avisos.append(i18n.t("nube.lib.id_dos_versiones", archivo=rel or 'jsonl', ident=i))
        lines.append(ln)
    if lines == lines_local:
        return local
    if not lines:
        return b""
    eol = "\r\n" if b"\r\n" in local else "\n"
    bom = b"\xef\xbb\xbf" if local.startswith(b"\xef\xbb\xbf") else b""
    return bom + (eol.join(lines) + eol).encode("utf-8")


CONFIG_REL = "memoria/.mem-config.json"


POLICY_KEYS = frozenset({"extra_dirs", "code_repo", "privacidad", "capas", "confianza_agente"})
# Politica local de cada equipo: la nube nunca la relaja ni la amplia, tampoco en la primera vinculacion. Solo
# puede endurecerla (privacidad mas estricta o confianza_agente cuarentena); `capas` nunca llega de fuera.
LOCAL_POLICY_KEYS = frozenset({"privacidad", "capas", "confianza_agente"})
_RIGOR_PRIVACIDAD = {"equipo": 0, "privado": 1, "air-gapped": 2}


def _norm(v) -> str:
    return str(v or "").strip().lower()


def _politica_local(lo: dict, re_: dict) -> tuple[dict, bool]:
    """Valores de privacidad, capas y confianza_agente que quedan tras ver una config remota: los locales, salvo
    que la remota los endurezca. Devuelve (valores, la remota proponia relajarlos o cambiarlos)."""
    out = {k: lo[k] for k in LOCAL_POLICY_KEYS if k in lo}
    propone = False
    for k in sorted(LOCAL_POLICY_KEYS):
        if k not in re_ or re_[k] == lo.get(k):
            continue
        r = re_[k]
        if k == "privacidad":
            actual = _RIGOR_PRIVACIDAD.get(_norm(lo.get(k)) or "privado", 2)
            remoto = _RIGOR_PRIVACIDAD.get(_norm(r) or "privado") if isinstance(r, str) or r is None else None
            if remoto is not None and remoto > actual:
                out[k] = r
            elif remoto != actual:
                propone = True
        elif k == "confianza_agente":
            actual, remoto = _norm(lo.get(k)) or "verificada", _norm(r) or "verificada"
            if remoto == "cuarentena" and actual != "cuarentena":
                out[k] = r
            elif remoto != actual:
                propone = True
        else:
            propone = True
    return out, propone


def _config_con_politica_local(local: bytes | None, nuevo: bytes) -> tuple[bytes, bool]:
    """Aplica `_politica_local` a una config que llega de la nube entera (restaurar, carpeta sin config, config
    local sin cambios). Devuelve (bytes a escribir, la nube proponia relajar la politica de una config establecida)."""
    try:
        nu = json.loads(nuevo.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return nuevo, False  # una config danada vale air-gapped y no lleva capas legibles
    if not isinstance(nu, dict):
        return nuevo, False
    try:
        lo = json.loads(local.decode("utf-8-sig")) if local else {}
    except (UnicodeDecodeError, json.JSONDecodeError):
        lo = {}
    lo = lo if isinstance(lo, dict) else {}
    loc, propone = _politica_local(lo, nu)
    fijo = {k: v for k, v in nu.items() if k not in LOCAL_POLICY_KEYS}
    fijo.update(loc)
    if fijo == nu:
        return nuevo, False
    return (json.dumps(fijo, ensure_ascii=False, indent=2) + "\n").encode("utf-8"), propone and bool(set(lo) - {"remote_id"})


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
    loc, propone = _politica_local(lo, re_)
    re_sin = {k: v for k, v in re_.items() if k not in LOCAL_POLICY_KEYS}
    lo_sin = {k: v for k, v in lo.items() if k not in LOCAL_POLICY_KEYS}
    choque = any(k in re_sin and re_sin[k] != v for k, v in lo_sin.items())
    if set(lo) - {"remote_id"}:
        # Config ya establecida: la nube no puede ampliar donde se escribe ni que repo de codigo se usa.
        politica = {k for k in POLICY_KEYS - LOCAL_POLICY_KEYS if k in re_sin and k not in lo}
        choque = choque or bool(politica) or propone
        re_view = {k: v for k, v in re_sin.items() if k not in politica}
    else:
        re_view = re_sin
    merged = {**re_view, **lo_sin, **loc}
    if merged == re_:
        return remote, choque
    return (json.dumps(merged, ensure_ascii=False, indent=2) + "\n").encode("utf-8"), choque


def plan_merge(local_files: dict[str, bytes], local_man: dict[str, str], remote_files: dict[str, bytes],
               remote_man: dict[str, str], base_man: dict[str, str] | None, avisos: list[str] | None = None,
               solo_si_igual: bool = False, base_files=None):
    """Devuelve (escrituras, borrados, conflictos). Nunca sobrescribe un cambio local.
    `solo_si_igual`: la base solo se usa donde lo local coincide con ella; en el resto se actua como sin base
    (equipo sin estado propio: su copia local no tiene por que venir de esa base).
    `base_files`: funcion sin argumentos que da los archivos de la base (o None); solo se llama si un .jsonl
    cambio en los dos lados, para respetar los borrados."""
    writes: dict[str, bytes] = {}
    deletes: list[str] = []
    conflicts: list[tuple[str, bytes]] = []
    for rel in sorted(set(local_man) | set(remote_man)):
        ln, r = local_man.get(rel), remote_man.get(rel)
        if ln == r:
            continue
        if base_man is not None:
            b = base_man.get(rel)
            if ln == b:
                if r is None:
                    deletes.append(rel)
                else:
                    writes[rel] = remote_files[rel]
                continue
            if r == b and not solo_si_igual:
                continue
        if base_man is None or solo_si_igual:
            if ln is None:
                writes[rel] = remote_files[rel]
                continue
            if r is None:
                continue
        if ln is not None and r is not None and rel.endswith(".jsonl"):
            base_b = None
            if base_man is not None and base_man.get(rel) and not solo_si_igual and base_files is not None:
                bf = base_files() or {}
                if rel in bf and paquete.manifest_of({rel: bf[rel]})[rel] == base_man[rel]:
                    base_b = bf[rel]
            merged = union_jsonl(local_files[rel], remote_files[rel], avisos, rel, base=base_b)
            if merged != local_files[rel]:
                writes[rel] = merged
            continue
        if ln is not None and r is not None and rel == CONFIG_REL:
            merged, choque = merge_config(local_files[rel], remote_files[rel])
            if merged is not None:
                if merged != local_files[rel]:
                    writes[rel] = merged
                if choque:
                    conflicts.append((rel, remote_files[rel]))
                continue
        if ln is None:
            writes[rel] = remote_files[rel]  # borrado aqui y editado alli: se conserva lo editado
            continue
        if r is None:
            continue  # editado aqui y borrado alli: se conserva lo editado
        conflicts.append((rel, remote_files[rel]))
    if CONFIG_REL in writes:
        writes[CONFIG_REL], propone = _config_con_politica_local(local_files.get(CONFIG_REL), writes[CONFIG_REL])
        if propone and CONFIG_REL in remote_files and all(rel != CONFIG_REL for rel, _ in conflicts):
            conflicts.append((CONFIG_REL, remote_files[CONFIG_REL]))
        if writes[CONFIG_REL] == local_files.get(CONFIG_REL):
            del writes[CONFIG_REL]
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


def _lector_base(backend, cfg: dict, rid: str, remote: Remote, head: str, known: dict, root: Path):
    """Funcion perezosa con los archivos de la revision conocida mas cercana a `head` (la de su base de fusion),
    o None si no hay o ya no se puede leer. Solo descarga si se llama; plan_merge comprueba su huella."""
    cache: dict = {}

    def leer() -> dict | None:
        if "v" not in cache:
            cache["v"] = None
            if head != LEGACY_HEAD:
                r = next((x for x in remote.ancestors_first(head) if x in known), None)
                if r is not None and r in remote.revs:
                    try:
                        cache["v"] = download(backend, cfg, rid, remote, r, root)[0]
                    except Exception:  # rotada, sin red o ilegible: se une como siempre, sin base
                        cache["v"] = None
        return cache["v"]
    return leer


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
    vis_id = cf.visibility_id(cfg, vid)  # con espejos, la cache cubre a todos los destinos juntos
    if cf.cached_visibility(vis_id, now) == "privado":
        return True, "privado"
    v = backend.visibility()
    # Un espejo sin verificar (caido o de privacidad desconocida) no entra en la cache: se mira en cada subida.
    cf.store_visibility(vis_id, "parcial" if getattr(backend, "sin_verificar", False) else v, now)
    if v == "privado":
        return True, v
    if v == "desconocido" and cfg.get("permitir_visibilidad_desconocida") is True:
        return True, v
    if v in ("publico", "interno"):
        return False, i18n.t("nube.lib.boveda_no_privada", valor=v)
    return False, (i18n.t("nube.lib.boveda_no_comprobable"))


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
        raise ArchivoBloqueado(i18n.t("nube.lib.carpeta_no_listable", carpeta=carpetas[0]))
    ilegibles = {r for r, k in omitidos.items() if k == "ilegible"}
    if ilegibles and not tolerar_ilegibles:
        raise ArchivoBloqueado(i18n.t("nube.lib.archivo_no_leible", archivo=sorted(ilegibles)[0]))
    return files, paquete.manifest_of(files), {r for r, k in omitidos.items() if k == "grande"}, ilegibles


def _grandes_en_nube(grandes: set[str], mans) -> dict | None:
    """Un archivo que la nube conoce y que aqui ya no entra por tamano no se puede publicar ni fusionar:
    la revision nueva lo daria por borrado en los otros equipos."""
    pegas = sorted(r for r in grandes if any(r in (man or {}) for man in mans))
    if not pegas:
        return None
    return _res("archivo_grande", CONFIG,
                i18n.t("nube.lib.archivo_tamano_nube", archivo=pegas[0]),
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
                    i18n.t("nube.lib.no_se_sube_secretos", n=len(hits), ejemplo=hits[0]),
                    secretos=hits)
    # Perfiles regulados (despacho, consultoria): un dato personal retiene la subida. Solo se dice el tipo y la linea.
    pii = _motor().privacidad_avisos(sorted(files.items()), _motor().load_config(root))
    if pii:
        return _res("retenido_privacidad", SECRETOS,
                    i18n.t("nube.lib.no_se_sube_personales", n=len(pii), ejemplo=pii[0]),
                    privacidad=pii)
    ok, detail = check_vault(backend, cfg, vid)
    if not ok:
        return _res("boveda_no_privada", CONFIG, detail)
    rev = new_rev_id()
    parents = sorted(parents)[:MAX_PARENTS]
    header = {"proj": rid, "rev": rev, "parents": parents, "manifest_sha": paquete.manifest_hash(man),
              "created": _now_iso(), "files": len(files)}
    llavero = cargar_llavero(backend, cfg, vid)
    if llavero is None:
        if state.get("fmt_min") == cripto.FORMAT_V3:
            raise cripto.Retroceso(i18n.t("nube.lib.mem3_sin_llavero_boveda"))
        blob = cripto.encrypt_v2(paquete.pack(files), cfg["key"], header)
    else:
        if state.get("fmt_min") != cripto.FORMAT_V3:
            _crear_corte(backend, rid, read_remote(backend, rid), llavero)  # antes de la primera MEM3
            state["fmt_min"] = cripto.FORMAT_V3
        bloques, claves = paquete.bloques_de(paquete.pack(files)), {}
        slugs = paquete.clientes_en(files)
        if slugs:
            from . import claves_cliente

            try:
                llavero = claves_cliente.preparar(backend, cfg, vid, llavero, rid, slugs)
            except claves_cliente.ClienteBorrado as exc:
                return _res("cliente_borrado", CONFIG, str(exc))
            bloques, claves = paquete.bloques_por_cliente(files, claves_cliente.claves_de(llavero, rid))
        blob = cripto.encrypt_v3(bloques, llavero, header, claves)
    backend.put_new(rid, rev_name(rev, parents), blob)
    after = read_remote(backend, rid, _cuarentena_activa(state))
    if rev not in after.revs:
        return _res("error", ERROR, i18n.t("nube.lib.revision_no_aparece", rev=rev))
    _remember(state, [rev], man)
    _rotate(backend, rid, after, keep={rev, *parents})
    leaves = after.leaves
    if leaves != [rev]:
        others = [ln for ln in leaves if ln != rev]
        return _res("divergente", CONFLICTO,
                    i18n.t("nube.lib.subida_simultanea", rev=rev, otros=', '.join(others)),
                    revision=rev, archivos=len(files), bytes=len(blob))
    return _res("subido", OK, i18n.t("nube.lib.subida_cifrada", rev=rev, n=len(files)), revision=rev, archivos=len(files),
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
# MEM3: llavero de la boveda, corte por proyecto, migracion y rotacion de la clave maestra
# =====================================================================
def llavero_name(epoca: int) -> str:
    return f"llavero-e{epoca:06d}.mem.key"


def _llaveros_remotos(backend) -> dict[int, str]:
    out = {}
    for obj in backend.list_project(LLAVERO_RID):
        m = LLAVERO_RE.match(obj.name)
        if m:
            out[int(m.group("epoca"))] = obj.name
    return out


def comprobar_epoca(epoca_nube: int, visto: dict | None) -> None:
    """La epoca del llavero nunca baja: si la nube ofrece una menor que la que este equipo ya vio (copia
    restaurada o devuelta por el almacen), podria traer de vuelta la clave de un cliente borrado."""
    if visto is not None and epoca_nube < visto["epoca"]:
        raise cripto.Retroceso(i18n.t("nube.lib.llavero_retroceso", epoca_nube=epoca_nube, vista=visto['epoca']))


def llavero_visto(cfg: dict, vid: str) -> dict | None:
    """Copia local del llavero si abre con las claves maestras de este equipo; si no, None."""
    local = cf.llavero_local(vid)
    try:
        return cripto.abrir_llavero(local.read_bytes(), cf.claves_maestras(cfg, vid)) if local.exists() else None
    except (OSError, cripto.IntegrityError):
        return None


def cargar_llavero(backend, cfg: dict, vid: str, refrescar: bool = False) -> dict | None:
    """Llavero de la boveda, o None si la boveda sigue en MEM2. Usa la copia local si abre (sin red); si no,
    el de mayor epoca de la nube. Si este equipo ya vio un llavero y en la nube no hay ninguno, se para."""
    claves = cf.claves_maestras(cfg, vid)
    local = cf.llavero_local(vid)
    visto = llavero_visto(cfg, vid)  # None si es de otra epoca (rotada) o esta danada: manda la de la nube
    if not refrescar and visto is not None:
        return visto
    remotos = _llaveros_remotos(backend)
    if not remotos:
        if local.exists():
            raise cripto.Retroceso(i18n.t("nube.lib.llavero_falta_retroceso"))
        return None
    epoca = max(remotos)
    comprobar_epoca(epoca, visto)
    blob = backend.get(LLAVERO_RID, remotos[epoca])
    llavero = cripto.abrir_llavero(blob, claves)
    if llavero["epoca"] != epoca:
        raise cripto.IntegrityError(i18n.t("nube.lib.llavero_otra_epoca", nombre=remotos[epoca], epoca=llavero['epoca']))
    cf.secure_write(local, blob)
    return llavero


def _clave_heredada(backend, cfg: dict) -> str | None:
    """Clave MEM2 heredada del llavero, si es distinta de la configurada (tras rotar la clave maestra)."""
    llavero = cargar_llavero(backend, cfg, cf.vault_id(cfg))
    heredada = (llavero or {}).get("mem2")
    return heredada if heredada and heredada != cfg.get("key") else None


def _descifrar_v3(backend, cfg: dict, blob: bytes, expect: dict) -> tuple[dict, dict[str, bytes]]:
    vid = cf.vault_id(cfg)
    llavero = cargar_llavero(backend, cfg, vid)
    for intento in (0, 1):
        if llavero is None:
            raise cripto.IntegrityError(i18n.t("nube.lib.mem3_boveda_sin_llavero"))
        try:
            return cripto.decrypt_v3(blob, llavero, expect)
        except cripto.ClaveDesconocida:
            if intento:
                raise
            llavero = cargar_llavero(backend, cfg, vid, refrescar=True)  # clave de datos nueva de otro equipo
    raise AssertionError("inalcanzable")


def _comprobar_corte(state: dict, remote: Remote) -> None:
    if remote.corte:
        state["fmt_min"] = cripto.FORMAT_V3
    elif state.get("fmt_min") == cripto.FORMAT_V3:
        raise cripto.Retroceso(i18n.t("nube.lib.corte_falta_retroceso"))


def _mem2_legitimas(backend, cfg: dict, rid: str, remote: Remote) -> set[str] | None:
    """Revisiones y copias antiguas que existian al pasar el proyecto a MEM3; None si aun no paso."""
    if not remote.corte:
        return None
    if remote.corte_mem2 is None:
        _, bloques = _descifrar_v3(backend, cfg, backend.get(rid, CORTE_NAME), {"proj": rid, "tipo": "corte"})
        try:
            lista = json.loads(bloques.get("corte", b"").decode("utf-8"))["mem2"]
        except (UnicodeDecodeError, ValueError, KeyError, TypeError) as exc:
            raise cripto.IntegrityError(i18n.t("nube.lib.corte_ilegible")) from exc
        if not isinstance(lista, list) or not all(isinstance(r, str) for r in lista):
            raise cripto.IntegrityError(i18n.t("nube.lib.corte_invalido"))
        remote.corte_mem2 = set(lista)
    return remote.corte_mem2


def _crear_corte(backend, rid: str, remote: Remote, llavero: dict) -> None:
    """Registra las MEM2 legitimas del proyecto antes de su primera MEM3 (idempotente)."""
    if remote.corte:
        return
    legitimas = set(remote.revs) | set(remote.ignoradas) | set(remote.legacy_snaps)
    if remote.legacy_latest:
        legitimas.add(LEGACY_HEAD)
    datos = json.dumps({"mem2": sorted(legitimas), "creado": _now_iso()}).encode("utf-8")
    blob = cripto.encrypt_v3({"corte": datos}, llavero, {"proj": rid, "tipo": "corte"})
    try:
        backend.put_new(rid, CORTE_NAME, blob)
    except bk.AlreadyExists:
        pass  # otro equipo lo creo a la vez: vale el suyo
    remote.corte = True


def _paso(nombre: str) -> None:
    """Punto de control de migrar y rotar: las pruebas inyectan aqui un fallo en cada paso."""


def _migrar(cfg: dict, vid: str, backend, rids: list[str]) -> tuple[dict, bool]:
    llavero = cargar_llavero(backend, cfg, vid)
    nuevo = llavero is None
    if nuevo:
        _paso("migrar:llavero")
        try:
            backend.put_new(LLAVERO_RID, llavero_name(1),
                            cripto.sellar_llavero(cripto.nuevo_llavero(cfg["key"]), cfg["key"]))
        except bk.AlreadyExists:
            pass  # otro equipo migro a la vez: manda el suyo
        _paso("migrar:subido")
        llavero = cargar_llavero(backend, cfg, vid, refrescar=True)
    for rid in rids:
        _paso("migrar:corte")
        remote = read_remote(backend, rid)
        if remote.revs or remote.legacy_latest or remote.legacy_snaps:
            _crear_corte(backend, rid, remote, llavero)
    return llavero, nuevo


def _rotar(cfg: dict, vid: str, backend, rids: list[str]) -> tuple[dict, bool]:
    """Rotacion transaccional. El diario (clave nueva y anterior, privado) se escribe antes de subir nada
    cifrado con la nueva; cada paso es idempotente y reintentar termina la rotacion."""
    if os.environ.get(cf.ENV_MAP["key"]):
        raise cf.ConfigError(i18n.t("nube.lib.clave_de_entorno"))
    diario = cf.cargar_rotacion()
    if diario and diario.get("vault") != vid:
        raise cf.ConfigError(i18n.t("nube.lib.rotacion_otra_boveda", ruta=cf.rotacion_path()))
    persistido = cf.load_persisted()
    reanudada = diario is not None
    if diario is None:
        if persistido.get("key") != cfg.get("key"):
            raise cf.ConfigError(i18n.t("nube.lib.clave_no_es_nube_json"))
        llavero, _ = _migrar(cfg, vid, backend, rids)
        _paso("rotar:diario")
        diario = {"version": 1, "vault": vid, "epoca": llavero["epoca"] + 1, "vieja": cfg["key"],
                  "nueva": cf.generate_key_b64(), "inicio": _now_iso()}
        cf.guardar_rotacion(diario)
    _paso("rotar:leer")
    remotos = _llaveros_remotos(backend)
    ultima = max(remotos) if remotos else 0
    if ultima > diario["epoca"]:
        raise cripto.IntegrityError(i18n.t("nube.lib.rotacion_epoca_ya_existe", epoca=ultima))
    if ultima < diario["epoca"]:
        if ultima != diario["epoca"] - 1:
            raise cripto.IntegrityError(i18n.t("nube.lib.rotacion_falta_partida"))
        actual = cripto.abrir_llavero(backend.get(LLAVERO_RID, remotos[ultima]), [diario["vieja"], diario["nueva"]])
        _paso("rotar:subir")
        try:
            backend.put_new(LLAVERO_RID, llavero_name(diario["epoca"]),
                            cripto.sellar_llavero(dict(actual, epoca=diario["epoca"]), diario["nueva"]))
        except bk.AlreadyExists:
            pass  # subida cortada tras guardarse: se comprueba abajo que abre con la clave nueva
        _paso("rotar:subido")
    blob = backend.get(LLAVERO_RID, llavero_name(diario["epoca"]))
    llavero = cripto.abrir_llavero(blob, [diario["nueva"]])
    _paso("rotar:clave")
    if persistido.get("key") != diario["nueva"]:
        persistido["key"] = diario["nueva"]
        cf.save_persisted(persistido)
    cf.secure_write(cf.llavero_local(vid), blob)
    _paso("rotar:limpiar")
    # Los llaveros anteriores van cifrados con claves maestras retiradas: se borran (el historico sigue
    # legible porque el llavero nuevo conserva las claves de datos y la clave MEM2 heredada). Rotar no corta a
    # quien ya copio un llavero antiguo: sus claves de datos siguen siendo las mismas. Se comprueba destino a
    # destino (un espejo aparta sus fallos sin error) y lo que quede se devuelve, nunca se calla.
    pendientes = []
    for nombre, b in _destinos(backend):
        try:
            for epoca, name in sorted(_llaveros_remotos(b).items()):
                if epoca < diario["epoca"]:
                    try:
                        b.delete(LLAVERO_RID, name)
                    except bk.BackendError:
                        pass  # se comprueba abajo si sigue ahi
            quedan = [n for e, n in sorted(_llaveros_remotos(b).items()) if e < diario["epoca"]]
        except (bk.BackendError, OSError) as exc:
            quedan = [i18n.t("nube.lib.no_comprobado", tipo=type(exc).__name__)]
        pendientes += [f"{nombre}:{n}" for n in quedan]
    _paso("rotar:fin")
    cf.borrar_rotacion()
    return llavero, reanudada, pendientes


def _destinos(backend) -> list[tuple[str, object]]:
    """(nombre, backend) del principal y de cada espejo; un backend simple es solo el principal."""
    if hasattr(backend, "primario") and hasattr(backend, "espejos"):
        nombres = list(getattr(backend, "nombres", []) or
                       [i18n.t("nube.lib.espejo_nombre", n=i + 1) for i in range(len(backend.espejos))])
        return [("principal", backend.primario), *zip(nombres, backend.espejos)]
    return [("principal", backend)]


def _en_boveda(fn, cfg: dict | None, backend, **kw) -> dict:
    """Ejecuta una operacion de toda la boveda y la traduce a un resultado (nunca una traza)."""
    own = backend is None
    try:
        try:
            cfg = cfg or cf.require(cf.effective_config(), need_key=True)
            backend = backend or bk.backend_from_config(cfg)
            return fn(cfg, cf.vault_id(cfg), backend, **kw)
        except cf.ConfigError as exc:
            return _res("configuracion", CONFIG, str(exc))
        except bk.OfflineError as exc:
            return _res("sin_red", SIN_RED, i18n.t("nube.lib.nada_perdido", exc=exc))
        except (cripto.IntegrityError, paquete.PaqueteError) as exc:
            return _res("integridad", ERROR, i18n.t("nube.lib.no_se_sigue", exc=exc))
        except bk.BackendError as exc:
            return _res("error", ERROR, i18n.t("nube.lib.nada_perdido", exc=exc))
        except Exception as exc:
            return _res("error", ERROR, i18n.t("nube.lib.error_inesperado_reanudable", tipo=type(exc).__name__, exc=exc))
    finally:
        if own and backend is not None and hasattr(backend, "close"):
            backend.close()


def migrar(rids: list[str] | None = None, *, cfg: dict | None = None, backend=None) -> dict:
    """Pasa la boveda a MEM3: crea el llavero (la clave actual pasa a ser la maestra) y el corte de cada
    proyecto con historia. Idempotente."""
    def accion(cfg, vid, backend):
        llavero, nuevo = _migrar(cfg, vid, backend, list(rids or []))
        msg = (i18n.t("nube.lib.migrada_mem3") if nuevo else i18n.t("nube.lib.ya_en_mem3")) + \
            i18n.t("nube.lib.mem2_legible_epoca", epoca=llavero['epoca'])
        return _res("migrado" if nuevo else "ya_migrado", OK, msg, epoca=llavero["epoca"])
    return _en_boveda(accion, cfg, backend)


def rotar_clave(rids: list[str] | None = None, *, cfg: dict | None = None, backend=None) -> dict:
    """Genera una clave maestra nueva y vuelve a cifrar solo el llavero (migra antes si hace falta)."""
    def accion(cfg, vid, backend):
        llavero, reanudada, pendientes = _rotar(cfg, vid, backend, list(rids or []))
        if pendientes:
            return _res("rotacion_parcial", ERROR, i18n.t("nube.lib.rotacion_llaveros_pendientes", epoca=llavero["epoca"],
                                                          n=len(pendientes), nombres=", ".join(pendientes)),
                        epoca=llavero["epoca"], pendientes=pendientes)
        return _res("clave_rotada", OK, (i18n.t("nube.lib.rotacion_reanudada") if reanudada else i18n.t("nube.lib.clave_rotada"))
                    + i18n.t("nube.lib.rotacion_guardada_epoca", epoca=llavero['epoca']),
                    epoca=llavero["epoca"])
    return _en_boveda(accion, cfg, backend)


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
                    i18n.t("nube.lib.id_remoto_copia", rid=rid, ruta=ruta, raiz=root))
    else:
        rid = reg.asignar_remote_id(root, legado="auto")
    return cfg, rid, cf.vault_id(cfg), backend or bk.backend_from_config(cfg)


def run(root: Path, accion, *, cfg: dict | None = None, backend=None, lock_timeout: float = 30.0, **kw) -> dict:
    """Ejecuta `accion(root, cfg, rid, vid, backend, state, **kw)` bajo el candado de nube del proyecto."""
    m = _motor()
    root = Path(root).resolve()
    if not (root / "memoria").is_dir():
        return _res("error", ERROR, i18n.t("nube.lib.sin_carpeta_memoria", raiz=root))
    lock = m.lock_for(root, "nube", timeout=lock_timeout)
    if not lock.acquire():
        return _res("ocupado", PLAZO, i18n.t("nube.lib.otra_sincronizacion"))
    own = backend is None
    try:
        try:
            cfg, rid, vid, backend = _context(root, cfg, backend)
        except (cf.ConfigError, _registro().RegistroError) as exc:
            return _res("configuracion", CONFIG, str(exc))
        old, problem = load_state(root)
        state = _new_state(vid, rid, root, old)
        state["_legado_snap"] = (old.get("legacy") or {}).get("last_remote_snap")
        recovered = None
        try:
            # Dentro del bloque que registra ultimo_error: si deshacer una aplicacion cortada falla (archivo
            # bloqueado), queda como error_local y no se sincroniza encima de una aplicacion a medias.
            recovered = recover(root)
            if recovered and "CONFLICTO" in recovered:
                state.setdefault("_avisos", []).append(recovered)
            res = accion(root, cfg, rid, vid, backend, state, **kw)
        except bk.OfflineError as exc:
            res = _res("sin_red", SIN_RED, str(exc))
        except (cripto.IntegrityError, paquete.PaqueteError) as exc:
            res = _res("integridad", ERROR, i18n.t("nube.lib.paquete_remoto_rechazado", exc=exc))
        except bk.BackendError as exc:
            res = _res("error", ERROR, str(exc))
        except ArchivoBloqueado as exc:
            mark_pending(root)
            res = _res("archivo_bloqueado", PLAZO, str(exc))
        except EdicionConcurrente as exc:
            mark_pending(root)
            res = _res("reintentar", PLAZO, str(exc))
        except OSError as exc:
            res = _res("error_local", ERROR, i18n.t("nube.lib.no_aplicado_local", exc=exc))
        except Exception as exc:  # nunca dejar un hook sin respuesta ni perder la marca de pendiente
            mark_pending(root)
            res = _res("error", ERROR, i18n.t("nube.lib.error_inesperado", tipo=type(exc).__name__, exc=exc))
        # Avisos de los espejos (caidos, sin verificar o leidos en lugar del principal): no cambian el codigo.
        for aviso in getattr(backend, "avisos", None) or []:
            if aviso not in state.setdefault("_avisos", []):
                state["_avisos"].append(aviso)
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
                    i18n.t("nube.lib.conflictos_sin_resolver", n=len(state['conflictos'])),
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
    return _res("error", ERROR, i18n.t("nube.lib.demasiadas_rechazadas"))


def _avisar_retencion(state: dict) -> None:
    """Las subidas van en segundo plano y sin pantalla: la bajada del arranque cuenta si la ultima se retuvo."""
    err = state.get("ultimo_error") or {}
    if err.get("accion") in RETENCIONES:
        state.setdefault("_avisos", []).append(i18n.t("nube.lib.subida_retenida", mensaje=str(err.get('mensaje', ''))[:200]))


def _sync_ronda(root, cfg, rid, vid, backend, state, direction, deadline, local_files, local_man, base, cuarentena,
                grandes=frozenset(), ilegibles=frozenset()):
    """Una ronda de sincronizacion. Devuelve None si hubo que poner revisiones en cuarentena."""
    remote = read_remote(backend, rid, cuarentena)
    _comprobar_corte(state, remote)
    heads = remote.leaves
    legacy = not remote.revs and remote.legacy_latest and not remote.corte
    q = state["cuarentena"]
    conocidas = state.get("conocidas") or {}
    for r in list(q):
        # Fuera si ya no existe en la nube, o si caduco y es una revision que este equipo ya verifico.
        if (r not in remote.revs and r not in remote.ignoradas) or (r in conocidas and r not in cuarentena):
            q.pop(r)

    if not heads and not legacy:
        if not local_files:
            return _res("al_dia", OK, i18n.t("nube.lib.nada_que_sincronizar"))
        if direction == "pull":
            mark_pending(root)
            _avisar_retencion(state)
            return _res("pendiente_subida", OK, i18n.t("nube.lib.memoria_local_sin_subir"))
        res = publish(root, backend, cfg, rid, vid, [], state)
        _after_publish(root, res)
        return res

    if base is not None and sorted(base.get("revs") or []) == heads:
        if local_man == base.get("manifest") and not ilegibles:
            # Sin clear_pending: una marca creada durante esta ronda es una edicion nueva que aun no ha subido.
            # La marca tomada al empezar (.tomado) la limpia finish_pending.
            return _res("al_dia", OK, i18n.t("nube.lib.memoria_al_dia"))
        if direction == "pull":
            mark_pending(root)
            _avisar_retencion(state)
            return _res("pendiente_subida", OK, i18n.t("nube.lib.cambios_sin_subir"))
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
            if h == LEGACY_HEAD or isinstance(exc, cripto.LlaveroIlegible):
                raise  # el llavero es de toda la boveda: no se aparta una revision por el
            if isinstance(exc, cripto.ClaveIncorrecta) and not state.get("_clave_ok"):
                if not _clave_abre_otra(backend, cfg, rid, remote, h):
                    raise cripto.ClaveIncorrecta(
                        i18n.t("nube.lib.clave_no_abre_revision", rid=rid, exc=exc)) from exc
                state["_clave_ok"] = True
            malas.append(f"{h} ({exc})")
            cuarentena.add(h)
            q[h] = {"fecha": _now_iso(), "ts": time.time(), "motivo": str(exc)[:200]}
            continue
        state["_clave_ok"] = True
        if q.pop(h, None) is not None:
            state.setdefault("_avisos", []).append(i18n.t("nube.lib.revision_vuelve_autenticar", h=h))
        sources.append((h, files, man))
        if deadline and time.perf_counter() > deadline:
            return _res("plazo_agotado", PLAZO, i18n.t("nube.lib.nube_lenta"))
    if malas:
        # Una revision que no autentica no bloquea a nadie: se aparta (con fecha y motivo), se avisa y se
        # vuelve a calcular. Se reintenta pasadas 24 h; `nube liberar-cuarentena` la reintenta ya.
        state.setdefault("_avisos", []).extend(i18n.t("nube.lib.revision_rechazada", motivo=m_) for m_ in malas)
        return None
    if deadline and time.perf_counter() > deadline:
        return _res("plazo_agotado", PLAZO, i18n.t("nube.lib.nube_lenta"))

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
                    raise ArchivoBloqueado(i18n.t("nube.lib.archivo_bloqueado_cambio", archivo=tocados[0]))
                return _res("archivo_grande", CONFIG,
                            i18n.t("nube.lib.archivo_tamano_cambio", archivo=tocados[0]),
                            archivos=tocados)
            rfiles = {k: v for k, v in rfiles.items() if k not in apartados}
            rman = {k: v for k, v in rman.items() if k not in apartados}
        w, d, c = plan_merge(cur_files, cur_man, rfiles, rman, merge_base, avisos, solo_si_igual=seguro,
                             base_files=_lector_base(backend, cfg, rid, remote, h, known, root))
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
    changed = i18n.t("nube.lib.actualizados_borrados", actualizados=len(writes), borrados=len(deletes))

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
                    i18n.t("nube.lib.conflicto_cambios", n=len(items), raiz=root, cambios=changed), conflictos=items)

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
        return _res(accion, OK, i18n.t("nube.lib.memoria_actualizada", cambios=changed), cabezas=heads)

    # Las ramas recien integradas pueden traer un archivo que aqui no entra por tamano: no se publica sin el.
    pega = _grandes_en_nube(grandes, [man for _, _, man in sources])
    if pega:
        mark_pending(root)
        return pega
    res = publish(root, backend, cfg, rid, vid, head_revs, state)
    _after_publish(root, res)
    if res["codigo"] == OK:
        res["accion"] = "fusionado_y_subido" if (writes or deletes or len(sources) > 1 or legacy) else res["accion"]
        res["mensaje"] += i18n.t("nube.lib.tras_integrar", cambios=changed)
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
        return _res("ocupado", OK, i18n.t("nube.lib.proceso_subiendo"))
    last = _res("al_dia", OK, i18n.t("nube.lib.nada_pendiente"))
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
        return _res("sin_conflictos", OK, i18n.t("nube.lib.sin_conflictos"))
    m = _motor()
    cdir = (m.mem_dir(root) / "conflictos").resolve()
    if usar == "remoto":
        writes = {}
        for it in sorted(items, key=lambda x: x["cabeza"]):
            copia = (root / it["copia"]).resolve()
            if not m.is_within(copia, cdir) or not m.is_data_rel(it["archivo"], [it["archivo"].split("/")[0]]):
                return _res("error", ERROR, i18n.t("nube.lib.entrada_conflicto_invalida", item=it))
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
        res["mensaje"] = i18n.t("nube.lib.conflictos_resueltos", version=usar) + res["mensaje"]
    return res


def resolve(root: Path, usar: str = "local", **kw) -> dict:
    if usar not in ("local", "remoto"):
        return _res("error", ERROR, i18n.t("nube.lib.usar_valor"))
    return run(root, _resolve, usar=usar, **kw)


def liberar_cuarentena(root: Path, lock_timeout: float = 30.0) -> dict:
    """Saca de la cuarentena todas las revisiones apartadas: la proxima sincronizacion las comprueba de nuevo.
    Solo toca el estado local (sin red ni configuracion)."""
    root = Path(root).resolve()
    if not (root / "memoria").is_dir():
        return _res("error", ERROR, i18n.t("nube.lib.sin_carpeta_memoria", raiz=root))
    lock = _motor().lock_for(root, "nube", timeout=lock_timeout)
    if not lock.acquire():
        return _res("ocupado", PLAZO, i18n.t("nube.lib.otra_sincronizacion"))
    try:
        state, _ = load_state(root)
        q = _cuarentena(state)
        if not q:
            return _res("sin_cuarentena", OK, i18n.t("nube.lib.sin_cuarentena"))
        state["cuarentena"] = {}
        save_state(root, state)
        return _res("liberado", OK, i18n.t("nube.lib.fuera_cuarentena", n=len(q)), revisiones=sorted(q))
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
    _comprobar_corte(state, remote)
    target = _find_rev(remote, ref)
    if target is None:
        return _res("error", ERROR, i18n.t("nube.lib.revision_no_existe", ref=ref))
    local_files, _ = paquete.read_local(root)
    local_man = paquete.manifest_of(local_files)
    base_man = (state.get("base") or {}).get("manifest")
    if not forzar and local_files and local_man != base_man:
        return _res("cambios_sin_publicar", CONFLICTO,
                    i18n.t("nube.lib.restaurar_cambios_locales"))
    files, man = download(backend, cfg, rid, remote, target, root)
    writes = {rel: files[rel] for rel in man if local_man.get(rel) != man[rel]}
    if CONFIG_REL in writes:  # restaurar tampoco trae privacidad, capas ni confianza_agente mas laxas
        writes[CONFIG_REL] = _config_con_politica_local(local_files.get(CONFIG_REL), writes[CONFIG_REL])[0]
        if writes[CONFIG_REL] == local_files.get(CONFIG_REL):
            del writes[CONFIG_REL]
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
                    i18n.t("nube.lib.no_restaurado", exc=exc))
    _reindex(root)
    state["conflictos"] = []
    heads = remote.leaves
    hman = None
    if len(heads) == 1:
        try:
            hman = man if heads[0] == target else download(backend, cfg, rid, remote, heads[0], root)[1]
        except (cripto.IntegrityError, paquete.PaqueteError) as exc:
            # Lo restaurado ya esta en disco: una cabeza ilegible (p. ej. una MEM2 rechazada por retroceso)
            # solo deja sin base; la proxima sincronizacion la aparta.
            state.setdefault("_avisos", []).append(i18n.t("nube.lib.cabeza_no_leible", cabeza=heads[0], exc=exc))
    if hman is not None:
        _remember(state, heads, hman)
        if hman != man:
            mark_pending(root)
    else:
        state["base"] = None
        mark_pending(root)
    return _res("restaurado", OK, i18n.t("nube.lib.restaurada", destino=target, escritos=len(writes), retirados=len(deletes)), revision=target)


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
