"""Empaquetado de la memoria: manifiesto exacto, tar.gz determinista y extraccion verificada.

- Solo entran rutas de datos (politica unica `is_data_rel` del motor): nunca mem.py ni scripts.
- El manifiesto (ruta -> sha256 y tamano) se calcula sobre los mismos bytes que se empaquetan.
- La extraccion no escribe en disco: valida tipo de miembro, ruta, tamano, numero de miembros,
  bytes descomprimidos y hash de cada archivo contra el manifiesto.
"""
from __future__ import annotations

import gzip
import hashlib
import io
import json
import tarfile
from pathlib import Path

MANIFEST_NAME = ".memori-manifest.json"
MAX_MEMBERS = 20000
MAX_TOTAL_BYTES = 256 * 1024 * 1024
MAX_BLOB_BYTES = 128 * 1024 * 1024


class PaqueteError(ValueError):
    pass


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
            problems.append(f"{rel} no se pudo leer: {exc}")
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
        raise PaqueteError("Paquete demasiado grande")
    count = 0
    total = 0
    with tarfile.open(fileobj=io.BytesIO(tar_bytes), mode="r:gz") as tf:
        for member in tf:
            count += 1
            if count > MAX_MEMBERS:
                raise PaqueteError(f"El paquete tiene mas de {MAX_MEMBERS} miembros")
            if not member.isfile():
                raise PaqueteError(f"Miembro no permitido (no es archivo normal): {member.name}")
            if not _safe_name(member.name):
                raise PaqueteError(f"Ruta no permitida en el paquete: {member.name}")
            total += member.size
            if total > MAX_TOTAL_BYTES:
                raise PaqueteError("El paquete supera el limite de bytes descomprimidos")
            src = tf.extractfile(member)
            data = src.read(member.size + 1) if src else b""
            if len(data) != member.size:
                raise PaqueteError(f"Tamano incoherente en {member.name}")
            yield member.name, data


class PoliticaError(PaqueteError):
    """El paquete trae datos en carpetas que este proyecto no tiene declaradas como extra_dirs."""


def unpack_verified(tar_bytes: bytes, extra_rels: list[str] | None = None,
                    confiar_config_del_paquete: bool = False) -> tuple[dict[str, bytes], dict[str, str]]:
    """Extrae en memoria un paquete MEM2 y lo valida contra su manifiesto.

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
                raise PaqueteError("Manifiesto duplicado")
            try:
                manifest = json.loads(data.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise PaqueteError("Manifiesto ilegible") from exc
            continue
        if name in files:
            raise PaqueteError(f"Miembro duplicado: {name}")
        # En Windows y macOS serian el mismo archivo: uno pisaria al otro al aplicarlo.
        if name.casefold() in plegados:
            raise PaqueteError(f"Miembros que solo difieren en mayusculas: {plegados[name.casefold()]} y {name}")
        plegados[name.casefold()] = name
        if len(data) > m.MAX_DATA_FILE_BYTES:
            raise PaqueteError(f"{name} supera el tamano maximo de dato")
        files[name] = data
    if not isinstance(manifest, dict):
        raise PaqueteError("Falta el manifiesto del paquete")
    allowed_extra = list(extra_rels or []) + (extra_rels_for(files) if confiar_config_del_paquete else [])
    fuera = sorted(name for name in manifest if not m.is_data_rel(name, allowed_extra))
    if fuera:
        declaradas = extra_rels_for(files)
        nuevas = sorted({d for d in declaradas for n in fuera if n.startswith(d + "/") and m.is_data_rel(n, [d])})
        if nuevas:
            raise PoliticaError(
                f"La nube trae datos en carpetas que este proyecto no declara en extra_dirs ({', '.join(nuevas)}). "
                "Si son tuyas, anadelas a memoria/.mem-config.json y vuelve a sincronizar.")
        raise PaqueteError(f"Ruta fuera de la politica de datos: {fuera[0]}")
    if set(manifest) != set(files):
        raise PaqueteError("El contenido del paquete no coincide con su manifiesto")
    shas = {}
    for name, data in files.items():
        sha = hashlib.sha256(data).hexdigest()
        if sha != (manifest[name] or {}).get("sha256") or len(data) != (manifest[name] or {}).get("size"):
            raise PaqueteError(f"Hash incorrecto en {name}")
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
        raise PaqueteError("Paquete demasiado grande")
    count = total = 0
    with tarfile.open(fileobj=io.BytesIO(tar_bytes), mode="r:gz") as tf:
        for member in tf:
            count += 1
            if count > MAX_MEMBERS:
                raise PaqueteError(f"El paquete tiene mas de {MAX_MEMBERS} miembros")
            if not member.isfile() or not _safe_name(member.name):
                continue
            total += member.size
            if total > MAX_TOTAL_BYTES:
                raise PaqueteError("El paquete supera el limite de bytes descomprimidos")
            src = tf.extractfile(member)
            data = src.read(member.size + 1) if src else b""
            if len(data) == member.size:
                yield member.name, data
