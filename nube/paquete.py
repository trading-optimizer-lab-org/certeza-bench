"""Empaquetado de la memoria: manifiesto exacto, tar.gz determinista y extraccion verificada.

- Solo entran rutas de datos (politica unica `is_data_rel` del motor): nunca mem.py ni scripts.
- El manifiesto (ruta -> sha256 y tamano) se calcula sobre los mismos bytes que se empaquetan.
- La extraccion no escribe en disco: valida tipo de miembro, ruta, tamano, numero de miembros,
  bytes descomprimidos y hash de cada archivo contra el manifiesto.
- MEM2 cifra un solo tar.gz. MEM3 cifra bloques (cripto.encrypt_v3): el bloque comun y un bloque por
  cliente (`cliente-<key_id>`), cada uno con su tar.gz, su manifiesto y su clave de datos.
- Carpetas de cliente (docs/esquema-registros.md): `memoria/clientes/<id>/` y `memoria/notas/clientes/<id>/`.
"""
from __future__ import annotations

import gzip
import hashlib
import io
import json
import re
import tarfile
from pathlib import Path
from comandos import i18n

MANIFEST_NAME = ".certeza-manifest.json"
MAX_MEMBERS = 20000
MAX_TOTAL_BYTES = 256 * 1024 * 1024
MAX_BLOB_BYTES = 128 * 1024 * 1024
BLOQUE_COMUN = "comun"
PREFIJOS_CLIENTE = ("memoria/clientes/", "memoria/notas/clientes/")
BLOQUE_CLIENTE_RE = re.compile(r"^cliente-[0-9a-f]{16}$")


class PaqueteError(ValueError):
    pass


def cliente_de(rel: str) -> str | None:
    """Carpeta de cliente de una ruta (`memoria/clientes/<id>/...`), o None si es del bloque comun."""
    for pre in PREFIJOS_CLIENTE:
        if rel.startswith(pre) and "/" in rel[len(pre):]:
            return rel[len(pre):].split("/", 1)[0]
    return None


def clientes_en(rels) -> set[str]:
    return {c for c in (cliente_de(r) for r in rels) if c}


def bloques_de(tar_bytes: bytes) -> dict[str, bytes]:
    """Bloques de un paquete MEM3 sin carpetas de cliente: todo va al bloque comun."""
    return {BLOQUE_COMUN: tar_bytes}


def bloques_por_cliente(files: dict[str, bytes], clientes: dict[str, str]) -> tuple[dict[str, bytes], dict[str, str]]:
    """(bloque -> tar.gz, bloque -> key_id). Cada carpeta de cliente va en su bloque `cliente-<key_id>` con
    la clave que le da `clientes` (carpeta -> key_id del llavero); el resto, en el comun. Sin clientes, el
    paquete es identico al de antes (un solo bloque comun)."""
    grupos: dict[str, dict[str, bytes]] = {BLOQUE_COMUN: {}}
    claves: dict[str, str] = {}
    for rel, data in files.items():
        slug = cliente_de(rel)
        if slug is None:
            grupos[BLOQUE_COMUN][rel] = data
            continue
        if slug not in clientes:
            raise PaqueteError(i18n.t("nube.lib.paq_cliente_sin_clave", slug=slug))
        bid = f"cliente-{clientes[slug]}"
        claves[bid] = clientes[slug]
        grupos.setdefault(bid, {})[rel] = data
    return {bid: pack(g) for bid, g in grupos.items()}, claves


def _archivos_de_bloque(tar_bytes: bytes) -> dict[str, bytes]:
    """Archivos de un bloque, comprobados contra su propio manifiesto."""
    manifest, files = None, {}
    for name, data in _iter_members(tar_bytes):
        if name == MANIFEST_NAME:
            try:
                manifest = json.loads(data.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise PaqueteError(i18n.t("nube.lib.paq_manifiesto_bloque_ilegible")) from exc
        elif name in files:
            raise PaqueteError(i18n.t("nube.lib.paq_miembro_duplicado", name=name))
        else:
            files[name] = data
    if not isinstance(manifest, dict) or set(manifest) != set(files):
        raise PaqueteError(i18n.t("nube.lib.paq_bloque_no_coincide"))
    for name, data in files.items():
        if hashlib.sha256(data).hexdigest() != (manifest[name] or {}).get("sha256"):
            raise PaqueteError(i18n.t("nube.lib.paq_hash_incorrecto", name=name))
    return files


def tar_de_bloques(bloques: dict[str, bytes]) -> bytes:
    """tar.gz de un MEM3 ya descifrado (une el comun y los de cliente). Un bloque que esta version no sabe
    unir falla cerrado. Los bloques de cliente con la clave destruida ya no llegan aqui (cripto los omite)."""
    extra = sorted(b for b in bloques if b != BLOQUE_COMUN and not BLOQUE_CLIENTE_RE.match(b))
    if extra or BLOQUE_COMUN not in bloques:
        raise PaqueteError(i18n.t("nube.lib.paq_bloques_desconocidos", bloques=', '.join(extra) or i18n.t("nube.lib.paq_falta_bloque_comun")))
    if len(bloques) == 1:
        return bloques[BLOQUE_COMUN]
    files: dict[str, bytes] = {}
    for bid in sorted(bloques):
        for name, data in _archivos_de_bloque(bloques[bid]).items():
            if name in files:
                raise PaqueteError(i18n.t("nube.lib.paq_nombre_repetido", name=name))
            if bid != BLOQUE_COMUN and cliente_de(name) is None:
                raise PaqueteError(i18n.t("nube.lib.paq_bloque_cliente_fuera", name=name))
            files[name] = data
    return pack(files)


def nombres_de(tar_bytes: bytes, legado: bool = False) -> list[str]:
    """Rutas de un tar.gz (sin el manifiesto), para inventarios que no extraen nada."""
    it = _iter_members_legacy(tar_bytes) if legado else _iter_members(tar_bytes)
    return sorted(n for n, _ in it if n != MANIFEST_NAME)


def _motor():
    from registro import cargar_motor

    return cargar_motor()


def read_local(root: Path, omitidos: dict[str, str] | None = None) -> tuple[dict[str, bytes], list[str]]:
    """Lee una sola vez todos los archivos de datos. Devuelve (ruta -> bytes, problemas).
    En `omitidos` (si se pasa) quedan los archivos que existen pero no entran: ruta -> "grande" o "ilegible",
    y las carpetas que no se pudieron listar: ruta -> "carpeta"."""
    grandes: list[str] = []
    carpetas: list[str] = []
    files, problems = _motor().data_files(root, grandes=grandes, carpetas_ilegibles=carpetas)
    out: dict[str, bytes] = {}
    for rel, p in files:
        try:
            out[rel] = p.read_bytes()
        except OSError as exc:
            problems.append(i18n.t("nube.lib.paq_no_se_pudo_leer", rel=rel, exc=exc))
            if omitidos is not None:
                omitidos[rel] = "ilegible"
    if omitidos is not None:
        omitidos.update({rel: "grande" for rel in grandes})
        omitidos.update({rel: "carpeta" for rel in carpetas})
    return out, problems


def manifest_of(files: dict[str, bytes]) -> dict[str, str]:
    return {rel: hashlib.sha256(data).hexdigest() for rel, data in sorted(files.items())}


def manifest_hash(manifest: dict[str, str]) -> str:
    canon = json.dumps(sorted(manifest.items()), separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canon.encode("utf-8")).hexdigest()


def pack(files: dict[str, bytes]) -> bytes:
    manifest = {rel: {"sha256": hashlib.sha256(d).hexdigest(), "size": len(d)} for rel, d in sorted(files.items())}
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w", format=tarfile.PAX_FORMAT) as tf:
        entries = [(MANIFEST_NAME, json.dumps(manifest, sort_keys=True, ensure_ascii=False).encode("utf-8"))]
        entries += sorted(files.items())
        for name, data in entries:
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mtime = 0
            info.mode = 0o644
            info.uid = info.gid = 0
            info.uname = info.gname = ""
            tf.addfile(info, io.BytesIO(data))
    out = io.BytesIO()
    with gzip.GzipFile(fileobj=out, mode="wb", mtime=0) as gz:
        gz.write(raw.getvalue())
    return out.getvalue()


def _safe_name(name: str) -> bool:
    if not name or name.startswith(("/", "\\")) or "\\" in name or ":" in name:
        return False
    return all(p not in ("", ".", "..") for p in name.split("/"))


def _iter_members(tar_bytes: bytes):
    if len(tar_bytes) > MAX_BLOB_BYTES:
        raise PaqueteError(i18n.t("nube.lib.paq_demasiado_grande"))
    count = 0
    total = 0
    with tarfile.open(fileobj=io.BytesIO(tar_bytes), mode="r:gz") as tf:
        for member in tf:
            count += 1
            if count > MAX_MEMBERS:
                raise PaqueteError(i18n.t("nube.lib.paq_mas_miembros", maximo=MAX_MEMBERS))
            if not member.isfile():
                raise PaqueteError(i18n.t("nube.lib.paq_miembro_no_permitido", nombre=member.name))
            if not _safe_name(member.name):
                raise PaqueteError(i18n.t("nube.lib.paq_ruta_no_permitida", nombre=member.name))
            total += member.size
            if total > MAX_TOTAL_BYTES:
                raise PaqueteError(i18n.t("nube.lib.paq_limite_bytes"))
            src = tf.extractfile(member)
            data = src.read(member.size + 1) if src else b""
            if len(data) != member.size:
                raise PaqueteError(i18n.t("nube.lib.paq_tamano_incoherente", nombre=member.name))
            yield member.name, data


class PoliticaError(PaqueteError):
    """El paquete trae datos en carpetas que este proyecto no tiene declaradas como extra_dirs."""


def unpack_verified(tar_bytes: bytes, extra_rels: list[str] | None = None,
                    confiar_config_del_paquete: bool = False) -> tuple[dict[str, bytes], dict[str, str]]:
    """Extrae en memoria el tar.gz de un paquete MEM2 o MEM3 y lo valida contra su manifiesto.

    Las carpetas extra permitidas son las de la configuracion LOCAL. Solo en una carpeta recien
    vinculada (sin configuracion propia) se aceptan las que declara el paquete; aun asi, nunca
    carpetas ocultas como .claude o .git (ver is_data_rel)."""
    m = _motor()
    manifest = None
    files: dict[str, bytes] = {}
    plegados: dict[str, str] = {}
    for name, data in _iter_members(tar_bytes):
        if name == MANIFEST_NAME:
            if manifest is not None:
                raise PaqueteError(i18n.t("nube.lib.paq_manifiesto_duplicado"))
            try:
                manifest = json.loads(data.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise PaqueteError(i18n.t("nube.lib.paq_manifiesto_ilegible")) from exc
            continue
        if name in files:
            raise PaqueteError(i18n.t("nube.lib.paq_miembro_duplicado", name=name))
        # En Windows y macOS serian el mismo archivo: uno pisaria al otro al aplicarlo.
        if name.casefold() in plegados:
            raise PaqueteError(i18n.t("nube.lib.paq_mayusculas", primero=plegados[name.casefold()], segundo=name))
        plegados[name.casefold()] = name
        if len(data) > m.MAX_DATA_FILE_BYTES:
            raise PaqueteError(i18n.t("nube.lib.paq_tamano_maximo_dato", name=name))
        files[name] = data
    if not isinstance(manifest, dict):
        raise PaqueteError(i18n.t("nube.lib.paq_falta_manifiesto"))
    allowed_extra = list(extra_rels or []) + (extra_rels_for(files) if confiar_config_del_paquete else [])
    fuera = sorted(name for name in manifest if not m.is_data_rel(name, allowed_extra))
    if fuera:
        declaradas = extra_rels_for(files)
        nuevas = sorted({d for d in declaradas for n in fuera if n.startswith(d + "/") and m.is_data_rel(n, [d])})
        if nuevas:
            raise PoliticaError(
                i18n.t("nube.lib.paq_carpetas_no_declaradas", carpetas=', '.join(nuevas)))
        raise PaqueteError(i18n.t("nube.lib.paq_ruta_fuera_politica", ruta=fuera[0]))
    if set(manifest) != set(files):
        raise PaqueteError(i18n.t("nube.lib.paq_contenido_no_coincide"))
    shas = {}
    for name, data in files.items():
        sha = hashlib.sha256(data).hexdigest()
        if sha != (manifest[name] or {}).get("sha256") or len(data) != (manifest[name] or {}).get("size"):
            raise PaqueteError(i18n.t("nube.lib.paq_hash_incorrecto", name=name))
        shas[name] = sha
    return files, dict(sorted(shas.items()))


def extra_rels_for(files: dict[str, bytes]) -> list[str]:
    """Carpetas extra que declara la .mem-config.json incluida en un paquete (validadas)."""
    raw = files.get("memoria/.mem-config.json")
    if raw is None:
        return []
    try:
        cfg = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return []
    out = []
    for e in cfg.get("extra_dirs") or [] if isinstance(cfg, dict) else []:
        if isinstance(e, str):
            rel = e.strip().replace("\\", "/").strip("/")
            if _safe_name(rel) and rel.split("/")[0] != "memoria":
                out.append(rel)
    return out


def unpack_legacy(tar_bytes: bytes, extra_rels: list[str] | None = None,
                  confiar_config_del_paquete: bool = False) -> tuple[dict[str, bytes], dict[str, str], list[str]]:
    """Paquete antiguo (sin manifiesto): se filtra a la politica de datos y se descartan ejecutables."""
    m = _motor()
    files: dict[str, bytes] = {}
    skipped: list[str] = []
    members = list(_iter_members_legacy(tar_bytes))
    by_name = dict(members)
    extra = list(extra_rels or []) + (extra_rels_for(by_name) if confiar_config_del_paquete else [])
    plegados: set[str] = set()
    for name, data in members:
        if not m.is_data_rel(name, extra) or len(data) > m.MAX_DATA_FILE_BYTES or name.casefold() in plegados:
            skipped.append(name)
            continue
        plegados.add(name.casefold())
        files[name] = data
    return files, manifest_of(files), skipped


def _iter_members_legacy(tar_bytes: bytes):
    """Como _iter_members, pero en el formato antiguo se ignoran (no se aceptan) miembros raros."""
    if len(tar_bytes) > MAX_BLOB_BYTES:
        raise PaqueteError(i18n.t("nube.lib.paq_demasiado_grande"))
    count = total = 0
    with tarfile.open(fileobj=io.BytesIO(tar_bytes), mode="r:gz") as tf:
        for member in tf:
            count += 1
            if count > MAX_MEMBERS:
                raise PaqueteError(i18n.t("nube.lib.paq_mas_miembros", maximo=MAX_MEMBERS))
            if not member.isfile() or not _safe_name(member.name):
                continue
            total += member.size
            if total > MAX_TOTAL_BYTES:
                raise PaqueteError(i18n.t("nube.lib.paq_limite_bytes"))
            src = tf.extractfile(member)
            data = src.read(member.size + 1) if src else b""
            if len(data) == member.size:
                yield member.name, data
