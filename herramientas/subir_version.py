"""Sube o comprueba la version de certeza en todos los puntos que deben ir juntos.

Uso:
    python herramientas/subir_version.py --check
    python herramientas/subir_version.py --version X.Y.Z [--sin-regenerar]

Reescribe los puntos literales: pyproject.toml, motor/_version.py, motor/_cabecera.py y, en
servidor/pyproject.toml, la version del proyecto y las dos dependencias de certeza.
mcp_tools.py y mcp_server.py no llevan numero: importan la version de motor/_version.py, asi que
solo se comprueba que siguen haciendo esa referencia.
plantilla/mem.py y memoria/ los regenera ensamblar_mem.py. Con --sin-regenerar no se tocan, porque
los regenera el integrador. Si algo falla, se restauran los archivos que se habian tocado.
Los puntos 9 a 11 son los manifiestos de distribucion/ (mcpb, registro MCP y plugin de Claude Code).
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
VERSION_RE = re.compile(r"\d+\.\d+\.\d+")
PROYECTO_RE = re.compile(r'(?ms)^\[project\]\s.*?^version\s*=\s*"([^"]+)"')

# Puntos literales: (archivo, patron con un grupo que captura la version).
LITERALES = [
    ("pyproject.toml", PROYECTO_RE),
    ("motor/_version.py", re.compile(r'(?m)^VERSION = "([^"]+)"')),
    ("motor/_cabecera.py", re.compile(r'(?m)^MOTOR_VERSION = "([^"]+)"')),
    ("servidor/pyproject.toml", re.compile(r'(?m)^version = "([^"]+)"')),
    ("servidor/pyproject.toml", re.compile(r'certeza==([^"\s,]+)')),
    ("servidor/pyproject.toml", re.compile(r'certeza\[semantic\]==([^"\s,]+)')),
    # Puntos 9 a 11: manifiestos de distribucion/ (version en el primer nivel del JSON).
    ("distribucion/mcpb/manifest.json", re.compile(r'(?m)^  "version": "([^"]+)"')),
    ("distribucion/registro-mcp/server.json", re.compile(r'(?m)^  "version": "([^"]+)"')),
    ("distribucion/claude-plugin/.claude-plugin/plugin.json", re.compile(r'(?m)^  "version": "([^"]+)"')),
]
# Referencias a la fuente unica: no llevan numero, solo se comprueba que siguen apuntando a ella.
REFERENCIAS = [
    ("mcp_tools.py", re.compile(r"(?m)^from motor\._version import VERSION\b")),
    ("mcp_server.py", re.compile(r'"version": mcp_tools\.VERSION\b')),
]
GENERADOS = ["plantilla/mem.py", "memoria/_mem_motor.py", "memoria/mem.py"]


def _leer(ruta: Path) -> str:
    return ruta.read_bytes().decode("utf-8")


def _valores(texto: str, patron: re.Pattern) -> list[str]:
    return [m.group(1) for m in patron.finditer(texto)]


def _sustituir(texto: str, patron: re.Pattern, version: str) -> str:
    def nuevo(m):
        ini = m.start(1) - m.start(0)
        fin = m.end(1) - m.start(0)
        return m.group(0)[:ini] + version + m.group(0)[fin:]
    return patron.sub(nuevo, texto)


def _version_proyecto(raiz: Path) -> str:
    return _valores(_leer(raiz / "pyproject.toml"), PROYECTO_RE)[0]


def _ensamblar(raiz: Path, extra: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(raiz / "ensamblar_mem.py"), *extra], cwd=str(raiz),
                          capture_output=True, text=True, encoding="utf-8")


def comprobar(raiz: Path, con_generados: bool = True) -> list[str]:
    esperada = _version_proyecto(raiz)
    problemas = []
    for ruta, patron in LITERALES:
        valores = _valores(_leer(raiz / ruta), patron)
        if valores != [esperada]:
            problemas.append(f"{ruta}: {valores or 'sin version'} (se espera {esperada})")
    for ruta, patron in REFERENCIAS:
        if not patron.search(_leer(raiz / ruta)):
            problemas.append(f"{ruta}: ya no usa la version unica de motor/_version.py")
    if con_generados:
        r = _ensamblar(raiz, ["--check"])
        if r.returncode != 0:
            problemas.append("plantilla/mem.py o memoria/: " + (r.stderr.strip() or r.stdout.strip()))
    return problemas


def subir(raiz: Path, version: str, regenerar: bool) -> None:
    tocados = [raiz / ruta for ruta, _ in LITERALES]
    if regenerar:
        tocados += [raiz / ruta for ruta in GENERADOS if (raiz / ruta).is_file()]
    originales = {p: p.read_bytes() for p in dict.fromkeys(tocados) if p.is_file()}
    try:
        for ruta, patron in LITERALES:
            p = raiz / ruta
            texto = _leer(p)
            if len(_valores(texto, patron)) != 1:
                raise ValueError(f"{ruta}: se esperaba exactamente un sitio para la version")
            p.write_bytes(_sustituir(texto, patron, version).encode("utf-8"))
        if regenerar:
            r = _ensamblar(raiz, [])
            if r.returncode != 0:
                raise RuntimeError(r.stderr.strip() or r.stdout.strip())
        problemas = comprobar(raiz, con_generados=regenerar)
        if problemas:
            raise RuntimeError("; ".join(problemas))
    except Exception:
        for p, datos in originales.items():
            p.write_bytes(datos)
        raise


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Comprueba o sube la version de certeza en todos sus puntos.")
    grupo = parser.add_mutually_exclusive_group(required=True)
    grupo.add_argument("--check", action="store_true", help="Comprueba que todos los puntos coinciden")
    grupo.add_argument("--version", metavar="X.Y.Z", help="Escribe esa version en todos los puntos")
    parser.add_argument("--sin-regenerar", action="store_true",
                        help="No regenera plantilla/mem.py ni memoria/ (lo hace el integrador)")
    args = parser.parse_args(argv)

    if args.check:
        problemas = comprobar(RAIZ)
        for texto in problemas:
            print(f"DESINCRONIZADO: {texto}", file=sys.stderr)
        if problemas:
            return 1
        print(f"OK: version {_version_proyecto(RAIZ)} en todos los puntos.")
        return 0

    if not VERSION_RE.fullmatch(args.version):
        print("ERROR: la version debe tener la forma X.Y.Z", file=sys.stderr)
        return 2
    try:
        subir(RAIZ, args.version, regenerar=not args.sin_regenerar)
    except (RuntimeError, ValueError, OSError) as exc:
        print(f"ERROR: no se ha subido la version y los archivos vuelven a su estado: {exc}", file=sys.stderr)
        return 1
    if args.sin_regenerar:
        print(f"Version {args.version} escrita. Falta regenerar: ejecuta ensamblar_mem.py (integrador).")
    else:
        print(f"Version {args.version} escrita en todos los puntos y regenerados.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
