"""Borrado criptografico por cliente sobre MEM3 (F33 + F46). Contrato: docs/politica-cripto.md.

- Cada carpeta de cliente (`memoria/clientes/<id>/` o `memoria/notas/clientes/<id>/`) va en su propio bloque
  MEM3 con una clave de datos propia, guardada en el llavero de la boveda bajo `<proyecto>/<id>`.
- Borrar un cliente: se sube un llavero nuevo sin su clave (con su key_id en `borradas`), se borran TODAS las
  versiones anteriores del llavero en el principal y en cada espejo, se borran sus archivos locales (y sus
  copias en respaldos y conflictos) y se emite un certificado local sin datos personales.
- Lo que la clave del cliente no protege se declara, no se promete: revisiones MEM2/MEM1 y MEM3 antiguas
  con el cliente en el bloque comun (legibles con la clave maestra o la comun) y el historial de Git.
"""
from __future__ import annotations

import base64
import hashlib
import json
import re
import secrets
import shutil
import subprocess
from datetime import datetime
from pathlib import Path

from . import backends as bk
from . import config as cf
from . import cripto, paquete
from . import sincro as ns
from comandos import i18n

CERTIFICADOS = "certificados-borrado"
CERT_VERSION = 1
OK, ERROR, CONFIG, SIN_RED, OCUPADO = 0, 1, 4, 3, 6


class ClienteBorrado(ValueError):
    """Una carpeta de cliente que ya se borro vuelve a aparecer en una subida."""


def huella(rid: str, slug: str) -> str:
    return hashlib.sha256(f"certeza-cliente\0{rid}/{slug}".encode("utf-8")).hexdigest()[:32]


# Windows: estos nombres (con o sin extension) no son carpetas normales, y un punto o espacio final se quita al
# abrir la ruta ("cliente-a." seria la carpeta "cliente-a" sin destruir su clave).
_RESERVADOS_WIN = frozenset({"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)),
                             *(f"lpt{i}" for i in range(1, 10))})


def slug_valido(slug: str) -> bool:
    return (bool(slug) and len(slug) <= 128 and not slug.startswith(".") and slug == slug.rstrip(" .")
            and not any(c in '/\\:<>"|?*' or ord(c) < 32 for c in slug)
            and slug.split(".")[0].lower() not in _RESERVADOS_WIN)


def claves_de(llavero: dict, rid: str) -> dict[str, str]:
    """Carpeta de cliente -> key_id, solo de este proyecto."""
    pre = f"{rid}/"
    return {k[len(pre):]: v for k, v in (llavero.get("clientes") or {}).items() if k.startswith(pre)}


def _copia(llavero: dict) -> dict:
    return json.loads(json.dumps(llavero))


def con_clientes(llavero: dict, rid: str, slugs) -> dict:
    """Llavero de la epoca siguiente con una clave de datos nueva para cada carpeta de cliente."""
    nuevo = _copia(llavero)
    nuevo.setdefault("clientes", {})
    for slug in sorted(slugs):
        dek = secrets.token_bytes(32)
        kid = cripto.key_id(dek)
        nuevo["deks"][kid] = base64.b64encode(dek).decode("ascii")
        nuevo["clientes"][f"{rid}/{slug}"] = kid
    nuevo["epoca"] += 1
    return nuevo


def sin_cliente(llavero: dict, rid: str, slug: str) -> tuple[dict, str]:
    """(llavero de la epoca siguiente sin la clave del cliente, key_id destruido)."""
    nuevo = _copia(llavero)
    kid = nuevo["clientes"].pop(f"{rid}/{slug}")
    nuevo["deks"].pop(kid, None)
    nuevo.setdefault("borradas", []).append(kid)
    nuevo.setdefault("clientes_borrados", [])
    if huella(rid, slug) not in nuevo["clientes_borrados"]:
        nuevo["clientes_borrados"].append(huella(rid, slug))
    nuevo["epoca"] += 1
    return nuevo, kid


def _sin_rotacion(vid: str) -> None:
    diario = cf.cargar_rotacion()
    if diario and diario.get("vault") == vid:
        raise cf.ConfigError(i18n.t("nube.lib.rotacion_a_medias"))


def _subir(backend, cfg: dict, vid: str, nuevo: dict) -> bytes:
    """Sube el llavero nuevo (AlreadyExists si otro equipo subio esa epoca a la vez) y guarda la copia local."""
    blob = cripto.sellar_llavero(nuevo, cfg["key"])
    backend.put_new(ns.LLAVERO_RID, ns.llavero_name(nuevo["epoca"]), blob)
    cf.secure_write(cf.llavero_local(vid), blob)
    return blob


def _mas_reciente(backend, cfg: dict, vid: str) -> dict | None:
    """El llavero de mayor epoca de la nube, sin escribir nada en local."""
    remotos = ns._llaveros_remotos(backend)
    if not remotos:
        return None
    epoca = max(remotos)
    ns.comprobar_epoca(epoca, ns.llavero_visto(cfg, vid))
    ll = cripto.abrir_llavero(backend.get(ns.LLAVERO_RID, remotos[epoca]), cf.claves_maestras(cfg, vid))
    if ll["epoca"] != epoca:
        raise cripto.IntegrityError(i18n.t("nube.lib.llavero_otra_epoca", nombre=remotos[epoca], epoca=ll['epoca']))
    return ll


def preparar(backend, cfg: dict, vid: str, llavero: dict, rid: str, slugs) -> dict:
    """Llavero al dia con una clave para cada carpeta de cliente que se va a subir. Un cliente ya borrado no
    se vuelve a subir (ClienteBorrado). Con varios equipos a la vez, reintenta sobre el llavero nuevo."""
    for _ in range(4):
        remotos = ns._llaveros_remotos(backend)
        if remotos and max(remotos) != llavero["epoca"]:
            llavero = ns.cargar_llavero(backend, cfg, vid, refrescar=True) or llavero
        borrados = set(llavero.get("clientes_borrados") or [])
        vetados = sorted(s for s in slugs if huella(rid, s) in borrados)
        if vetados:
            raise ClienteBorrado(
                i18n.t("nube.lib.cliente_borrado_aqui", cliente=vetados[0]))
        faltan = sorted(s for s in slugs if s not in claves_de(llavero, rid))
        if not faltan:
            return llavero
        _sin_rotacion(vid)
        nuevo = con_clientes(llavero, rid, faltan)
        try:
            _subir(backend, cfg, vid, nuevo)
            return nuevo
        except bk.AlreadyExists:
            llavero = ns.cargar_llavero(backend, cfg, vid, refrescar=True) or llavero
    raise bk.BackendError(i18n.t("nube.lib.llavero_en_uso"))


# ---------------------------------------------------------------------
# Inventario (solo lectura)
# ---------------------------------------------------------------------
def carpetas(root: Path, slug: str) -> list[Path]:
    return [root / Path(pre) / slug for pre in paquete.PREFIJOS_CLIENTE]


def _archivos_locales(root: Path, slug: str) -> list[str]:
    out = []
    for d in carpetas(root, slug):
        if d.is_dir():
            out += [p.relative_to(root).as_posix() for p in d.rglob("*") if p.is_file()]
    return sorted(out)


def _restos_locales(root: Path, slug: str) -> list[str]:
    """Copias del cliente en memoria/.mem (respaldos de aplicacion y copias de conflictos)."""
    mem = root / "memoria" / ".mem"
    if not mem.is_dir():
        return []
    marcas = [f"/{pre}{slug}/" for pre in paquete.PREFIJOS_CLIENTE]
    out = []
    for p in mem.rglob("*"):
        rel = "/" + p.relative_to(mem).as_posix()
        if p.is_file() and not rel.startswith(f"/{CERTIFICADOS}/") and any(m in rel for m in marcas):
            out.append(p.relative_to(root).as_posix())
    return sorted(out)


DOC_TEXTO_MAX = 2 * 1024 * 1024
DOC_SUFIJOS_TEXTO = (".md", ".txt", ".csv", ".json", ".jsonl", ".html", ".htm", ".xml", ".yaml", ".yml")


def _documentos_con_cliente(root: Path, slug: str) -> list[str]:
    """Archivos de memoria/documentos/ que nombran al cliente (en la ruta o en el texto). No se borran solos: esa
    carpeta no tiene estructura por cliente, pero lo que quede ahi lo sigue sirviendo el indice y el MCP."""
    docs = root / "memoria" / "documentos"
    if not docs.is_dir():
        return []
    rx = re.compile(rf"(?<![0-9a-z]){re.escape(slug.lower())}(?![0-9a-z])")
    out = []
    for p in docs.rglob("*"):
        if not p.is_file() or p.is_symlink():
            continue
        rel = p.relative_to(root).as_posix()
        hit = bool(rx.search(p.relative_to(docs).as_posix().lower()))
        if not hit and p.suffix.lower() in DOC_SUFIJOS_TEXTO:
            try:
                if p.stat().st_size <= DOC_TEXTO_MAX:
                    hit = bool(rx.search(p.read_text(encoding="utf-8", errors="replace").lower()))
            except OSError:
                hit = True  # no se ha podido mirar: cuenta como posible resto
        if hit:
            out.append(rel)
    return sorted(out)


# Carpetas que un servicio de sincronizacion copia con historial de versiones: borrar alli no borra esas versiones.
CARPETAS_SINCRONIZADAS = ("dropbox", "onedrive", "google drive", "googledrive", "my drive", "mi unidad", "icloud",
                          "nextcloud", "owncloud", "pcloud", "box", "mega", "syncthing", "seafile", "sync")


def _historial_externo(backend) -> list[str]:
    """Destinos donde un borrado puede dejar versiones antiguas fuera de nuestro alcance: S3 (el versionado del bucket
    no se comprueba) y carpetas dentro de un servicio de sincronizacion."""
    out = []
    for nombre, b in _destinos(backend):
        if isinstance(b, bk.S3Backend):
            out.append(f"{nombre}:s3-versionado-sin-comprobar")
        elif isinstance(b, bk.FolderBackend) and any(
                parte.lower().startswith(CARPETAS_SINCRONIZADAS) for parte in Path(b.raiz).parts[1:]):
            out.append(f"{nombre}:carpeta-sincronizada")
    return out


def locales_de_clientes(root: Path) -> list[str]:
    out = set()
    for pre in paquete.PREFIJOS_CLIENTE:
        d = root / Path(pre)
        if d.is_dir():
            out |= {p.name for p in d.iterdir() if p.is_dir() and slug_valido(p.name)}
    return sorted(out)


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess | None:
    git = cf.exe_sin_cwd("git")
    if git is None:
        return None
    try:
        return subprocess.run([git, "-C", str(cwd), *args], capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=120)
    except (OSError, subprocess.SubprocessError):
        return None


def inventario_git(root: Path, slug: str) -> dict:
    r = _git(root, "rev-parse", "--show-toplevel")
    if r is None or r.returncode != 0:
        return {"repo": False, "commits": [], "seguidos": 0, "rutas": []}
    top = Path(r.stdout.strip()).resolve()
    rutas = []
    for d in carpetas(root.resolve(), slug):
        try:
            rutas.append(d.relative_to(top).as_posix())
        except ValueError:
            continue
    if not rutas:
        return {"repo": True, "commits": [], "seguidos": 0, "rutas": []}
    log = _git(top, "log", "--all", "--format=%H", "--", *rutas)
    seguidos = _git(top, "ls-files", "--", *rutas)
    commits = [c for c in (log.stdout.split() if log and log.returncode == 0 else [])]
    return {"repo": True, "commits": commits, "rutas": rutas,
            "seguidos": len([x for x in (seguidos.stdout.splitlines() if seguidos and seguidos.returncode == 0
                                         else []) if x.strip()])}


def _destinos(backend) -> list[tuple[str, object]]:
    if hasattr(backend, "primario") and hasattr(backend, "espejos"):
        nombres = list(getattr(backend, "nombres", []) or [i18n.t("nube.lib.espejo_nombre", n=i + 1) for i in range(len(backend.espejos))])
        return [("principal", backend.primario), *zip(nombres, backend.espejos)]
    return [("principal", backend)]


def _llaveros_por_destino(backend) -> dict[str, list[str]]:
    out = {}
    for nombre, b in _destinos(backend):
        try:
            out[nombre] = sorted(o.name for o in b.list_project(ns.LLAVERO_RID) if ns.LLAVERO_RE.match(o.name))
        except (bk.BackendError, OSError) as exc:
            out[nombre] = [f"?{type(exc).__name__}"]
    return out


def _tiene_cliente(nombres, slug: str) -> bool:
    return any(paquete.cliente_de(n) == slug for n in nombres)


def _descifrar_mem2(blob: bytes, claves: list[str], expect: dict) -> bytes:
    ultimo: Exception | None = None
    for k in dict.fromkeys(c for c in claves if c):
        try:
            return cripto.decrypt_v2(blob, k, expect)[1]
        except cripto.IntegrityError as exc:
            ultimo = exc
    raise ultimo or cripto.ClaveIncorrecta(i18n.t("nube.lib.sin_clave"))


def _descifrar_mem1(blob: bytes, claves: list[str]) -> bytes:
    ultimo: Exception | None = None
    for k in dict.fromkeys(c for c in claves if c):
        try:
            return cripto.decrypt_legacy_v1(blob, k)
        except cripto.IntegrityError as exc:
            ultimo = exc
    raise ultimo or cripto.ClaveIncorrecta(i18n.t("nube.lib.sin_clave"))


def inventario_nube(backend, cfg: dict, vid: str, rid: str, slug: str) -> dict:
    """Que hay del cliente en la nube, sin escribir nada (ni la copia local del llavero)."""
    llavero = _mas_reciente(backend, cfg, vid)
    kid = claves_de(llavero, rid).get(slug) if llavero else None
    inv = {"configurada": True, "llavero_epoca": (llavero or {}).get("epoca"), "mem3": llavero is not None,
           "clave_cliente": kid, "ya_borrado": bool(llavero) and huella(rid, slug) in (llavero.get(
               "clientes_borrados") or []),
           "llaveros": _llaveros_por_destino(backend), "mem3_bloque": [], "mem3_comun": [], "mem2": [],
           "no_comprobadas": [], "cabezas": [], "historial_externo": _historial_externo(backend)}
    remote = ns.read_remote(backend, rid)
    inv["cabezas"] = remote.leaves
    claves = [cfg.get("key", ""), (llavero or {}).get("mem2") or ""]
    for rev in sorted(remote.revs):
        try:
            blob = backend.get(rid, remote.names[rev])
            fmt = cripto.formato(blob)
            expect = {"proj": rid, "rev": rev}
            if fmt == 3:
                hdr = cripto.peek_header(blob)
                if kid and any(isinstance(b, dict) and b.get("key_id") == kid for b in hdr.get("bloques") or []):
                    inv["mem3_bloque"].append(rev)
                if llavero is None:
                    raise cripto.IntegrityError(i18n.t("nube.lib.mem3_sin_llavero"))
                comun = cripto.decrypt_v3(blob, llavero, expect)[1].get(paquete.BLOQUE_COMUN, b"")
                if comun and _tiene_cliente(paquete.nombres_de(comun), slug):
                    inv["mem3_comun"].append(rev)
            elif fmt == 2:
                if _tiene_cliente(paquete.nombres_de(_descifrar_mem2(blob, claves, expect)), slug):
                    inv["mem2"].append(rev)
        except (cripto.IntegrityError, paquete.PaqueteError, bk.BackendError, OSError):
            inv["no_comprobadas"].append(rev)
    antiguas = (["latest.mem.enc"] if remote.legacy_latest else []) + list(remote.legacy_snaps)
    for name in antiguas:
        try:
            tar = _descifrar_mem1(backend.get(rid, name), claves)
            if _tiene_cliente(paquete.nombres_de(tar, legado=True), slug):
                inv["mem2"].append(name)
        except (cripto.IntegrityError, paquete.PaqueteError, bk.BackendError, OSError, ValueError):
            inv["no_comprobadas"].append(name)
    return inv


def _cargar_nube(cfg: dict | None, backend, root: Path | None = None):
    """(cfg, backend, motivo). Sin nube configurada, o con el proyecto en air-gapped, se trabaja solo en local
    (motivo dice por que). En air-gapped no se leen credenciales ni se abre ningun backend."""
    if root is not None and ns._motor().politica_modo(root) == "air-gapped":
        return None, None, i18n.t("nube.lib.air_gapped")
    if cfg is None:
        try:
            cfg = cf.require(cf.effective_config(), need_key=True)
        except cf.ConfigError as exc:
            return None, None, str(exc)
    if backend is None:
        backend = bk.backend_from_config(cfg)
    return cfg, backend, ""


def inventario(root: Path, slug: str, cfg: dict | None, backend, motivo: str = "") -> dict:
    """Inventario completo del cliente. Sin `cfg` (nube no configurada) solo mira lo local y Git."""
    from registro import remote_id_de

    root = Path(root).resolve()
    rid = remote_id_de(root)
    inv = {"cliente": slug, "proyecto": rid, "local": _archivos_locales(root, slug),
           "restos_locales": _restos_locales(root, slug), "git": inventario_git(root, slug),
           "documentos": _documentos_con_cliente(root, slug)}
    if cfg is None or not rid:
        # Si el proyecto ya se sincronizo alguna vez, la nube puede guardar copias del cliente que no se han
        # podido comprobar ni destruir: el certificado no puede prometer una garantia total.
        inv["nube"] = {"configurada": False, "motivo": motivo or i18n.t("nube.lib.proyecto_sin_vincular"),
                       "sin_comprobar": ns.state_path(root).is_file()}
        return inv
    inv["nube"] = inventario_nube(backend, cfg, cf.vault_id(cfg), rid, slug)
    return inv


# ---------------------------------------------------------------------
# Borrado
# ---------------------------------------------------------------------
def _purgar_llaveros(backend, epoca: int, blob: bytes) -> tuple[dict[str, list[str]], dict[str, list[str]]]:
    """Borra en cada destino todo llavero de epoca < `epoca` y deja en cada uno el nuevo. (purgados, pendientes)."""
    nombre_nuevo = ns.llavero_name(epoca)
    purgados: dict[str, list[str]] = {}
    pendientes: dict[str, list[str]] = {}
    for nombre, b in _destinos(backend):
        purgados[nombre] = []
        try:
            nombres = {o.name for o in b.list_project(ns.LLAVERO_RID)}
            if nombre_nuevo not in nombres:
                try:
                    b.put_new(ns.LLAVERO_RID, nombre_nuevo, blob)
                except bk.AlreadyExists:
                    pass
            for n in sorted(nombres):
                m = ns.LLAVERO_RE.match(n)
                if m and int(m.group("epoca")) < epoca:
                    try:
                        b.delete(ns.LLAVERO_RID, n)
                    except bk.NotFound:
                        pass
                    purgados[nombre].append(n)
            quedan = sorted(o.name for o in b.list_project(ns.LLAVERO_RID)
                            if (m := ns.LLAVERO_RE.match(o.name)) and int(m.group("epoca")) < epoca)
        except (bk.BackendError, OSError) as exc:
            quedan = [i18n.t("nube.lib.no_comprobado", tipo=type(exc).__name__)]
        if quedan:
            pendientes[nombre] = quedan
    return purgados, pendientes


def _purgar_historico(backend, rid: str, revs: list[str], cabezas: list[str]) -> tuple[list[str], list[str]]:
    remote = ns.read_remote(backend, rid)
    borradas, saltadas = [], []
    for r in revs:
        if r in cabezas:
            saltadas.append(r)
            continue
        name = remote.names.get(r, r)
        ok = True
        for _, b in _destinos(backend):
            try:
                b.delete(rid, name)
            except bk.NotFound:
                pass
            except (bk.BackendError, OSError):
                ok = False
        (borradas if ok else saltadas).append(r)
    return borradas, saltadas


def _borrar_locales(root: Path, slug: str, restos: list[str]) -> int:
    n = 0
    for d in carpetas(root, slug):
        if d.is_dir():
            n += sum(1 for p in d.rglob("*") if p.is_file())
            shutil.rmtree(d)
    for rel in restos:
        try:
            (root / rel).unlink()
        except FileNotFoundError:
            pass
    return n


def _reindexar(root: Path) -> bool:
    m = ns._motor()
    if not m.index_path(root).exists():
        return False
    ns._reindex(root)
    return True


def _certificado(root: Path, inv: dict, hecho: dict, ahora: datetime) -> tuple[Path, dict]:
    nube = inv["nube"]
    git = inv["git"]
    cert = {
        "version": CERT_VERSION, "tipo": "borrado-cliente", "fecha": ahora.isoformat(timespec="seconds"),
        "cliente": inv["cliente"], "proyecto": inv["proyecto"] or None,
        "clave_destruida": hecho.get("clave_destruida"), "llavero_epoca": hecho.get("llavero_epoca"),
        "mem3_irrecuperables": list(nube.get("mem3_bloque") or []),
        "llaveros_purgados": hecho.get("llaveros_purgados") or {},
        "llaveros_pendientes": hecho.get("llaveros_pendientes") or {},
        "locales_borrados": hecho.get("locales_borrados", 0), "restos_locales_borrados": len(inv["restos_locales"]),
        "reindexado": hecho.get("reindexado", False),
        "historico_purgado": hecho.get("historico_purgado") or [],
        "restos": {
            "mem2": [r for r in nube.get("mem2") or [] if r not in (hecho.get("historico_purgado") or [])],
            "mem3_bloque_comun": [r for r in nube.get("mem3_comun") or []
                                  if r not in (hecho.get("historico_purgado") or [])],
            "no_comprobadas": list(nube.get("no_comprobadas") or []),
            "git_commits": list(git.get("commits") or []), "git_seguidos": git.get("seguidos", 0),
            "git_rutas": list(git.get("rutas") or []),
            "otros_equipos": bool(nube.get("configurada")),
            "nube_sin_comprobar": bool(nube.get("sin_comprobar")),
            "historial_externo": list(nube.get("historial_externo") or []),
            "documentos": list(inv.get("documentos") or []),
        },
        "nube": bool(nube.get("configurada")),
        "nube_motivo": "" if nube.get("configurada") else nube.get("motivo", ""),
    }
    r = cert["restos"]
    # Otros equipos vinculados conservan su copia del llavero anterior (con la clave del cliente) y la clave maestra
    # no cambia; S3 versionado o una carpeta sincronizada guardan versiones que no se pueden borrar desde aqui.
    cert["garantia"] = ("total" if not (r["mem2"] or r["mem3_bloque_comun"] or r["no_comprobadas"] or r["git_commits"]
                                         or r["nube_sin_comprobar"] or cert["llaveros_pendientes"] or r["otros_equipos"]
                                         or r["historial_externo"] or r["documentos"]) else "parcial")
    return root / "memoria" / ".mem" / CERTIFICADOS / f"borrado-{inv['cliente']}-{ahora.strftime('%Y-%m-%dT%H%M%S')}.json", cert


def guardar_certificado(ruta: Path, cert: dict) -> None:
    cuerpo = json.dumps(cert, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    final = dict(cert, huella_sha256=hashlib.sha256(cuerpo).hexdigest())
    ruta.parent.mkdir(parents=True, exist_ok=True)
    ruta.write_text(json.dumps(final, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")


def borrar(root: Path, slug: str, *, simular: bool = False, purgar_historico: bool = False, confirmar: str = "",
           cfg: dict | None = None, backend=None, resumir=None, ahora: datetime | None = None) -> dict:
    """Borra un cliente. `simular` solo inventaria. `resumir(cert) -> list[str]` redacta el resumen legible
    que va dentro del certificado. Devuelve {"codigo", "accion", "inventario", ...}."""
    root = Path(root).resolve()
    if not slug_valido(slug):
        return {"codigo": CONFIG, "accion": "cliente_invalido", "cliente": slug}
    if not (root / "memoria").is_dir():
        return {"codigo": CONFIG, "accion": "sin_memoria", "cliente": slug}
    if purgar_historico and confirmar != slug:
        return {"codigo": CONFIG, "accion": "falta_confirmacion", "cliente": slug}
    own = backend is None
    lock = None
    try:
        try:
            cfg, backend, motivo = _cargar_nube(cfg, backend, root)
            if simular:
                inv = inventario(root, slug, cfg, backend, motivo)
                return {"codigo": OK, "accion": "simulado", "cliente": slug, "inventario": inv}
            m = ns._motor()
            lock = m.lock_for(root, "nube", timeout=30.0)
            if not lock.acquire():
                lock = None
                return {"codigo": OCUPADO, "accion": "ocupado", "cliente": slug}
            inv = inventario(root, slug, cfg, backend, motivo)
            hecho = _ejecutar(root, slug, inv, cfg, backend, purgar_historico)
        except cf.ConfigError as exc:
            return {"codigo": CONFIG, "accion": "configuracion", "cliente": slug, "detalle": str(exc)}
        except bk.OfflineError as exc:
            return {"codigo": SIN_RED, "accion": "sin_red", "cliente": slug, "detalle": str(exc)}
        except (cripto.IntegrityError, paquete.PaqueteError, bk.BackendError) as exc:
            return {"codigo": ERROR, "accion": "error", "cliente": slug, "detalle": str(exc)}
    finally:
        if lock is not None:
            lock.release()
        if own and backend is not None and hasattr(backend, "close"):
            backend.close()
    ahora = ahora or datetime.now().astimezone()
    ruta, cert = _certificado(root, inv, hecho, ahora)
    if resumir:
        cert["resumen"] = resumir(cert)
    guardar_certificado(ruta, cert)
    codigo = ERROR if cert["llaveros_pendientes"] else OK
    return {"codigo": codigo, "accion": "borrado", "cliente": slug, "inventario": inv, "certificado": str(ruta),
            "certificado_datos": cert}


def _ejecutar(root: Path, slug: str, inv: dict, cfg: dict | None, backend, purgar_historico: bool) -> dict:
    hecho: dict = {}
    nube = inv["nube"]
    if nube.get("configurada") and nube.get("mem3"):
        vid, rid = cf.vault_id(cfg), inv["proyecto"]
        _sin_rotacion(vid)
        for _ in range(4):
            actual = _mas_reciente(backend, cfg, vid)
            if actual is None:
                raise cripto.Retroceso(i18n.t("nube.lib.llavero_falta_nube"))
            if f"{rid}/{slug}" not in (actual.get("clientes") or {}):
                # Ya sin clave (borrado antes o nunca subido con bloque propio): se repasa la purga igualmente.
                blob = backend.get(ns.LLAVERO_RID, ns.llavero_name(actual["epoca"]))
                epoca = actual["epoca"]
                if huella(rid, slug) not in (actual.get("clientes_borrados") or []):
                    nuevo = _copia(actual)
                    nuevo.setdefault("clientes_borrados", []).append(huella(rid, slug))
                    nuevo["epoca"] += 1
                    try:
                        blob, epoca = _subir(backend, cfg, vid, nuevo), nuevo["epoca"]
                    except bk.AlreadyExists:
                        continue
                break
            nuevo, kid = sin_cliente(actual, rid, slug)
            try:
                blob = _subir(backend, cfg, vid, nuevo)
            except bk.AlreadyExists:
                continue
            hecho["clave_destruida"], epoca = kid, nuevo["epoca"]
            break
        else:
            raise bk.BackendError(i18n.t("nube.lib.llavero_en_uso"))
        cf.secure_write(cf.llavero_local(vid), blob)
        hecho["llavero_epoca"] = epoca
        hecho["llaveros_purgados"], hecho["llaveros_pendientes"] = _purgar_llaveros(backend, epoca, blob)
        # Un espejo omitido (configuracion incompleta o politica) no se ha podido purgar: queda pendiente.
        for aviso in getattr(backend, "avisos", None) or []:
            if aviso.endswith("se omite"):
                hecho["llaveros_pendientes"].setdefault(aviso.split(":", 1)[0], []).append(
                    i18n.t("nube.lib.espejo_omitido_sin_comprobar"))
    if nube.get("configurada") and purgar_historico:
        revs = list(nube.get("mem2") or []) + list(nube.get("mem3_comun") or [])
        hecho["historico_purgado"], _ = _purgar_historico(backend, inv["proyecto"], revs, nube.get("cabezas") or [])
    datos = ns._motor().lock_for(root, "datos", timeout=ns.DATOS_TIMEOUT)
    if not datos.acquire():
        raise bk.BackendError(i18n.t("nube.lib.memoria_editando_clave"))
    try:
        hecho["locales_borrados"] = _borrar_locales(root, slug, inv["restos_locales"])
    finally:
        datos.release()
    hecho["reindexado"] = _reindexar(root)
    return hecho
