"""Modelos ONNX opcionales: perfiles con revision y SHA-256 fijados, descarga verificada y prueba minima.

Licencias (comprobadas en Hugging Face el 2026-12-08):
- snowflake-arctic-embed-m-v2.0: Apache-2.0      - gte-multilingual-reranker-base: Apache-2.0
- multilingual-e5-small: MIT                       - mmarco-mMiniLMv2-L12-H384-v1: Apache-2.0
- jina-reranker-v2-base-multilingual: CC-BY-NC-4.0 (NO comercial). Solo con el perfil explicito `jina-nc`.
"""
from __future__ import annotations

import hashlib
import json
import os
import secrets
import shutil
from pathlib import Path
from comandos import i18n

ARCTIC = {
    "rol": "Bi-encoder (capa 2a)", "carpeta": "snowflake-arctic-embed-m-v2.0",
    "repo": "Snowflake/snowflake-arctic-embed-m-v2.0", "revision": "95c2741480856aa9666782eb4afe11959938017f",
    "licencia": "Apache-2.0", "tamano": "~328 MB",
    "archivos": {
        "tokenizer.json": "f1cc44ad7faaeec47241864835473fd5403f2da94673f3f764a77ebcb0a803ec",
        "onnx/model_int8.onnx": "03d923bb1850ebdccb068e2f3abd8aa43fe81c50d07d037ef103fe3d0fb78e3b",
    },
}
GTE = {
    "rol": "Reranker (capa 2b)", "carpeta": "gte-multilingual-reranker-base",
    "repo": "onnx-community/gte-multilingual-reranker-base", "revision": "ee64367e35a2db0da46bb6497e13a18f8bd585cb",
    "licencia": "Apache-2.0", "tamano": "~358 MB",
    "archivos": {
        "tokenizer.json": "3ffb37461c391f096759f4a9bbbc329da0f36952f88bab061fcf84940c022e98",
        "onnx/model_int8.onnx": "ccf51dba7f8aa9205753761cfaa68c55f741792501463a3bf25d7e5bcdac7c35",
    },
}
E5 = {
    "rol": "Bi-encoder ligero (capa 2a)", "carpeta": "multilingual-e5-small",
    "repo": "Xenova/multilingual-e5-small", "revision": "761b726dd34fb83930e26aab4e9ac3899aa1fa78",
    "licencia": "MIT", "tamano": "~135 MB",
    "archivos": {
        "tokenizer.json": "0b44a9d7b51c3c62626640cda0e2c2f70fdacdc25bbbd68038369d14ebdf4c39",
        "onnx/model_quantized.onnx": "f80102d3f2a1229f387d3c81909990d8945513e347b0eab049f7de3c6f98c193",
    },
}
MMARCO = {
    "rol": "Reranker ligero (capa 2b)", "carpeta": "mmarco-mMiniLMv2-L12-H384-v1",
    "repo": "cross-encoder/mmarco-mMiniLMv2-L12-H384-v1", "revision": "1427fd652930e4ba29e8149678df786c240d8825",
    "licencia": "Apache-2.0", "tamano": "~136 MB",
    "archivos": {
        "tokenizer.json": "62c24cdc13d4c9952d63718d6c9fa4c287974249e16b7ade6d5a85e7bbb75626",
        "onnx/model_quint8_avx2.onnx": "6c2513767fb63d008a4377bef7a7a3555433d9436342bb53e35a3a72ffc52d4b",
    },
}
JINA = {
    "rol": "Reranker NO comercial (capa 2b)", "carpeta": "jina-reranker-v2-base-multilingual",
    "repo": "jinaai/jina-reranker-v2-base-multilingual", "revision": "9cfeff2df7d40d1b78e75e5e9cebec92a99813c9",
    "licencia": "CC-BY-NC-4.0", "tamano": "~297 MB",
    "archivos": {
        "tokenizer.json": "3a56def25aa40facc030ea8b0b87f3688e4b3c39eb8b45d5702b3a1300fe2a20",
        "onnx/model_int8.onnx": "c5220cf8fe023f8aa0ed2a3eb787d4451a7f17cf53f6b787e35718dd4b8815c3",
    },
}
PROFILES = {"completo": [ARCTIC, GTE], "ligero": [E5, MMARCO], "jina-nc": [ARCTIC, JINA]}
MANIFEST = "certeza-modelo.json"


class ModeloError(RuntimeError):
    pass


def models_dir() -> Path:
    return Path.home() / ".cache" / "certeza" / "models"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def write_manifest(spec: dict) -> None:
    data = {"repo": spec["repo"], "revision": spec["revision"], "licencia": spec["licencia"], "sha256": spec["archivos"]}
    (models_dir() / spec["carpeta"] / MANIFEST).write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def installed(spec: dict, verify: bool = False) -> bool:
    base = models_dir() / spec["carpeta"]
    for rel, sha in spec["archivos"].items():
        p = base / rel
        if not p.exists():
            return False
        if verify and sha256_file(p) != sha:
            return False
    return True


def place_verified(tmp: Path, dest: Path, expected_sha: str) -> None:
    got = sha256_file(tmp)
    if got != expected_sha:
        tmp.unlink(missing_ok=True)
        raise ModeloError(i18n.t("nube.lib.modelo_hash", archivo=dest.name, obtenido=got[:12], esperado=expected_sha[:12]))
    dest.parent.mkdir(parents=True, exist_ok=True)
    os.replace(tmp, dest)


def unique_tmp(dest: Path) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    return dest.with_name(f".{dest.name}.{os.getpid()}-{secrets.token_hex(4)}.descarga")


def install_from_hf(spec: dict, force: bool = False, downloader=None) -> list[str]:
    """Descarga cada archivo en un temporal unico, verifica su SHA-256 y lo coloca de golpe."""
    from registro import cargar_motor

    cargar_motor().politica_exigir_red("la descarga de modelos de Hugging Face")  # air-gapped: falla antes
    if downloader is None:
        from huggingface_hub import hf_hub_download  # type: ignore

        downloader = hf_hub_download
    base = models_dir() / spec["carpeta"]
    done = []
    for rel, sha in spec["archivos"].items():
        dest = base / rel
        if dest.exists() and not force and sha256_file(dest) == sha:
            continue
        staging = base.parent / f".descarga-{spec['carpeta']}-{secrets.token_hex(4)}"
        try:
            got = Path(downloader(spec["repo"], rel, revision=spec["revision"], local_dir=str(staging)))
            tmp = unique_tmp(dest)
            shutil.move(str(got), str(tmp))
            place_verified(tmp, dest, sha)
        finally:
            shutil.rmtree(staging, ignore_errors=True)
        done.append(rel)
    write_manifest(spec)
    return done


def smoke_test(cfg: dict | None = None) -> dict:
    from registro import cargar_motor

    return cargar_motor().semantic_selftest(cfg or {})


def push_models(backend, specs: list[dict]) -> list[str]:
    up = []
    for s in specs:
        for rel, sha in s["archivos"].items():
            p = models_dir() / s["carpeta"] / rel
            if not p.exists():
                raise ModeloError(i18n.t("nube.lib.modelo_falta", ruta=p))
            if sha256_file(p) != sha:
                raise ModeloError(i18n.t("nube.lib.modelo_hash_no_coincide", ruta=p))
            backend.put_model_file(s["carpeta"], rel, p)
            up.append(f"{s['carpeta']}/{rel}")
    return up


def pull_models(backend, specs: list[dict], force: bool = False) -> list[str]:
    down = []
    for s in specs:
        for rel, sha in s["archivos"].items():
            dest = models_dir() / s["carpeta"] / rel
            if dest.exists() and not force and sha256_file(dest) == sha:
                continue
            tmp = unique_tmp(dest)
            try:
                backend.get_model_file(s["carpeta"], rel, tmp)
                place_verified(tmp, dest, sha)
            finally:
                tmp.unlink(missing_ok=True)
            down.append(f"{s['carpeta']}/{rel}")
        write_manifest(s)
    return down
