"""Hooks del plugin de certeza: ejecutan el motor del proyecto, salvo que ya haya hooks de certeza.

Uso (lo llama hooks/hooks.json): python hooks/lanzador.py <evento>

No hace nada si CERTEZA_PLUGIN_HOOKS=0, si el proyecto no tiene memoria/mem.py, si el proyecto no esta registrado
en esta maquina (proyectos.json de ~/.certeza o CERTEZA_PROYECTOS), o si un ajuste de Claude (del proyecto o del
usuario) ya lanza los hooks de certeza. Asi no se disparan dos veces y nunca se ejecuta el memoria/mem.py de un
repositorio descargado que el usuario no ha montado ni registrado con certeza.

El proyecto es solo CLAUDE_PROJECT_DIR o, si falta, la carpeta actual: nunca se busca en carpetas superiores.
"""
import json
import os
import re
import runpy
import sys
from pathlib import Path

# Mismo marcador que pone `certeza montar` en los hooks del proyecto (HOOK_MARCA de certeza.py).
MARCA_HOOK = re.compile(r"'[a-z][a-z0-9]*-hook';import os,sys,runpy;")
AJUSTES_PROYECTO = (".claude/settings.json", ".claude/settings.local.json")


def raiz_proyecto():
    candidato = Path(os.environ.get("CLAUDE_PROJECT_DIR") or Path.cwd())
    return candidato if (candidato / "memoria" / "mem.py").is_file() else None


def ruta_registro():
    if os.environ.get("CERTEZA_PROYECTOS"):
        return Path(os.environ["CERTEZA_PROYECTOS"])
    return Path.home() / ".certeza" / "proyectos.json"


def _misma(a, b):
    try:
        return os.path.normcase(str(Path(a).resolve())) == os.path.normcase(str(Path(b).resolve()))
    except (OSError, TypeError, ValueError):
        return False


def registrado(raiz):
    """Solo los proyectos que el usuario monto o registro con certeza en esta maquina."""
    try:
        lista = json.loads(ruta_registro().read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return False
    if not isinstance(lista, list):
        return False
    return any(isinstance(p, dict) and isinstance(p.get("ruta"), str) and _misma(p["ruta"], raiz) for p in lista)


def hooks_ya_locales(raiz):
    ajustes = [raiz / a for a in AJUSTES_PROYECTO] + [Path.home() / ".claude" / "settings.json"]
    return any(a.is_file() and MARCA_HOOK.search(a.read_text(encoding="utf-8", errors="replace")) for a in ajustes)


def main(argv):
    if os.environ.get("CERTEZA_PLUGIN_HOOKS") == "0":
        return 0
    raiz = raiz_proyecto()
    if raiz is None or not registrado(raiz) or hooks_ya_locales(raiz):
        return 0
    os.chdir(raiz)
    sys.argv = [str(raiz / "memoria" / "mem.py"), *argv]
    runpy.run_path(sys.argv[0], run_name="__main__")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
