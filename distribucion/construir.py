"""Construye el paquete .mcpb de certeza y valida los manifiestos de distribucion/.

Uso:
    python distribucion/construir.py [--salida DIR]

El zip no comprime y lleva fechas y permisos fijos: con los mismos archivos sale siempre el mismo
SHA-256. Ese hash va en distribucion/registro-mcp/server.json (fileSha256). Si no coincide, el
script dice cual poner.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import zipfile
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
DISTRIBUCION = RAIZ / "distribucion"
ORIGEN = DISTRIBUCION / "mcpb"
VERSION_RE = re.compile(r'(?ms)^\[project\]\s.*?^version\s*=\s*"([^"]+)"')
PIN_RE = re.compile(r'certeza==([^"\s,]+)')
FECHA_FIJA = (1980, 1, 1, 0, 0, 0)
TIPOS_SERVIDOR = {"uv", "python", "node", "binary"}


def version_proyecto() -> str:
    return VERSION_RE.search((RAIZ / "pyproject.toml").read_text(encoding="utf-8")).group(1)


def construir_mcpb(salida: Path) -> Path:
    destino = salida / f"certeza-{version_proyecto()}.mcpb"
    salida.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(destino, "w", compression=zipfile.ZIP_STORED) as zf:
        for ruta in sorted(p for p in ORIGEN.rglob("*") if p.is_file() and "__pycache__" not in p.parts):
            info = zipfile.ZipInfo(ruta.relative_to(ORIGEN).as_posix(), date_time=FECHA_FIJA)
            info.create_system = 3
            info.external_attr = 0o644 << 16
            zf.writestr(info, ruta.read_bytes())
    return destino


def _json(ruta: Path) -> dict:
    return json.loads(ruta.read_text(encoding="utf-8"))


def validar(mcpb: Path) -> list[str]:
    version = version_proyecto()
    sha = hashlib.sha256(mcpb.read_bytes()).hexdigest()
    problemas = []

    manifiesto = _json(ORIGEN / "manifest.json")
    for clave in ("manifest_version", "name", "version", "description", "author", "server"):
        if clave not in manifiesto:
            problemas.append(f"mcpb/manifest.json: falta {clave}")
    if manifiesto.get("manifest_version") != "0.4":
        problemas.append("mcpb/manifest.json: manifest_version debe ser 0.4")
    servidor = manifiesto.get("server", {})
    if servidor.get("type") not in TIPOS_SERVIDOR:
        problemas.append("mcpb/manifest.json: server.type no es valido")
    if not (ORIGEN / servidor.get("entry_point", "")).is_file():
        problemas.append("mcpb/manifest.json: server.entry_point no existe en el paquete")
    if "command" not in servidor.get("mcp_config", {}):
        problemas.append("mcpb/manifest.json: falta server.mcp_config.command")

    servidor_json = _json(DISTRIBUCION / "registro-mcp" / "server.json")
    plugin = _json(DISTRIBUCION / "claude-plugin" / ".claude-plugin" / "plugin.json")
    pyproject_bundle = VERSION_RE.search((ORIGEN / "pyproject.toml").read_text(encoding="utf-8"))
    versiones = {
        "mcpb/manifest.json": manifiesto.get("version"),
        "mcpb/pyproject.toml": pyproject_bundle and pyproject_bundle.group(1),
        "registro-mcp/server.json": servidor_json.get("version"),
        "claude-plugin/plugin.json": plugin.get("version"),
    }
    for paquete in servidor_json.get("packages", []):
        versiones["registro-mcp/server.json packages"] = paquete.get("version")
        if paquete.get("registryType") == "mcpb":
            if paquete.get("fileSha256") != sha:
                problemas.append(f"registro-mcp/server.json: fileSha256 debe ser {sha}")
            if not paquete.get("identifier", "").endswith(f"/certeza-{version}.mcpb"):
                problemas.append(f"registro-mcp/server.json: identifier no apunta a certeza-{version}.mcpb")
    for ruta, valor in versiones.items():
        if valor != version:
            problemas.append(f"{ruta}: version {valor} (se espera {version})")

    for ruta in sorted(DISTRIBUCION.rglob("*")):
        if ruta.suffix not in {".json", ".toml"} or not ruta.is_file():
            continue
        texto = ruta.read_text(encoding="utf-8")
        if ruta.suffix == ".json":
            try:
                json.loads(texto)
            except ValueError as exc:
                problemas.append(f"{ruta.relative_to(RAIZ).as_posix()}: JSON no valido ({exc})")
        for pin in PIN_RE.findall(texto):
            if pin != version:
                problemas.append(f"{ruta.relative_to(RAIZ).as_posix()}: certeza=={pin} (se espera {version})")
    return problemas


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Construye el .mcpb de certeza y valida distribucion/.")
    parser.add_argument("--salida", type=Path, default=RAIZ / "dist", help="Carpeta de salida del .mcpb")
    args = parser.parse_args(argv)

    mcpb = construir_mcpb(args.salida)
    problemas = validar(mcpb)
    for texto in problemas:
        print(f"ERROR: {texto}", file=sys.stderr)
    if problemas:
        return 1
    print(f"{mcpb} sha256={hashlib.sha256(mcpb.read_bytes()).hexdigest()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
