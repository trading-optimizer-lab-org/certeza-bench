"""`certeza mcp-config`: imprime en stdout solo el JSON de configuracion MCP para un cliente.

No lee la configuracion existente del cliente (podria tener credenciales). El destino va por stderr. El comando
es la ruta absoluta del interprete actual (sin resolver el enlace de un venv) y los argumentos viajan como
elementos sueltos, sin shell ni comillas, con `-I -S -B` para que nada escriba en stdout al arrancar.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parent
CLIENTES = ("claude-desktop", "cursor", "windsurf", "claude-code", "zed")


def destino(cliente: str, carpeta: str) -> str:
    if cliente == "claude-desktop":
        if os.name == "nt":
            ruta = (os.path.join(os.environ.get("APPDATA", "%APPDATA%"), "Claude", "claude_desktop_config.json")
                    + r" (si lo instalaste desde Microsoft Store: %LOCALAPPDATA%\Packages\Claude_*\LocalCache"
                    r"\Roaming\Claude\claude_desktop_config.json; `certeza conectar` lo detecta solo)")
        elif sys.platform == "darwin":
            ruta = "~/Library/Application Support/Claude/claude_desktop_config.json"
        else:
            ruta = "~/.config/Claude/claude_desktop_config.json"
        return f"Pégalo en {ruta} (clave mcpServers) y reinicia Claude Desktop."
    if cliente == "cursor":
        return (f"Pégalo en {os.path.join(carpeta, '.cursor', 'mcp.json')} (este proyecto) "
                "o en ~/.cursor/mcp.json (todos tus proyectos).")
    if cliente == "windsurf":
        return ("Windsurf: pégalo en el editor de configuración MCP de la app (mcp_config.json). "
                f"Devin Local: {os.path.join(carpeta, '.devin', 'mcp_config.local.json')}.")
    if cliente == "claude-code":
        return f"Pégalo en {os.path.join(carpeta, '.mcp.json')} (la ruta del intérprete es de esta máquina)."
    return "Pégalo en los ajustes de Zed (comando 'zed: open settings file'), dentro de context_servers."


def servidor(carpeta: str, escritura: bool = False, lectura: list[tuple[str, str]] | None = None,
             idle: int | None = None, interprete: str | None = None) -> dict:
    """Entrada comun a todos los clientes: `command` (interprete absoluto) y `args` sueltos, sin shell."""
    comando = interprete or os.path.abspath(sys.executable)
    certeza_py = str(RAIZ / "certeza.py")
    args = ["-I", "-S", "-B", certeza_py, "mcp", "--carpeta", carpeta, "--write" if escritura else "--read-only"]
    for alias, ruta in lectura or []:
        args += ["--lectura", f"{alias}={ruta}"]
    if idle:
        args += ["--idle-models", str(idle)]
    return {"command": comando, "args": args}


def generar(cliente: str, carpeta: str, escritura: bool = False, lectura: list[tuple[str, str]] | None = None,
            idle: int | None = None, interprete: str | None = None) -> dict:
    servidor_: dict = servidor(carpeta, escritura, lectura, idle, interprete)
    if cliente in ("cursor", "claude-code"):
        servidor_ = {"type": "stdio", **servidor_}
    if cliente == "zed":
        return {"context_servers": {"certeza": servidor_}}
    return {"mcpServers": {"certeza": servidor_}}


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="certeza mcp-config", description="Configuración MCP de certeza para un cliente")
    p.add_argument("--client", required=True, choices=CLIENTES)
    p.add_argument("--carpeta", help="Proyecto con memoria/ (por defecto, la carpeta actual si la tiene)")
    p.add_argument("--write", action="store_true", help="Permite al cliente añadir decisiones (decide)")
    p.add_argument("--lectura", action="append", default=[], metavar="ALIAS=RUTA",
                   help="Proyecto de solo lectura para búsquedas federadas (repetible)")
    p.add_argument("--idle-models", type=int, default=None, metavar="SEGUNDOS")
    a = p.parse_args(argv)
    carpeta = os.path.abspath(a.carpeta) if a.carpeta else os.getcwd()
    if not os.path.isdir(os.path.join(carpeta, "memoria")):
        sys.stderr.write(f"certeza mcp-config: {carpeta} no tiene memoria/. Usa --carpeta con la ruta del proyecto.\n")
        return 2
    lectura = []
    for valor in a.lectura:
        alias, sep, ruta = valor.partition("=")
        import mcp_workspace

        if (not sep or not mcp_workspace.ALIAS_RE.match(alias) or alias == "local"
                or not os.path.isdir(os.path.join(os.path.abspath(ruta), "memoria"))):
            sys.stderr.write(f"certeza mcp-config: --lectura {valor!r} debe ser alias=ruta de un proyecto con memoria/.\n")
            return 2
        lectura.append((alias, os.path.abspath(ruta)))
    if a.idle_models is not None and not 5 <= a.idle_models <= 3600:
        sys.stderr.write("certeza mcp-config: --idle-models va de 5 a 3600 segundos.\n")
        return 2
    interprete = os.path.abspath(sys.executable)
    if not (os.path.isfile(interprete) and (RAIZ / "certeza.py").is_file()):
        sys.stderr.write("certeza mcp-config: no encuentro el intérprete o certeza.py.\n")
        return 2
    cfg = generar(a.client, carpeta, a.write, lectura, a.idle_models, interprete)
    sys.stdout.buffer.write((json.dumps(cfg, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
    sys.stdout.buffer.flush()
    sys.stderr.write(destino(a.client, carpeta) + "\n")
    return 0
