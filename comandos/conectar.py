"""`certeza conectar`: conecta el servidor MCP de certeza a 11 clientes (Claude Code, Claude Desktop, Codex, ...).

Por defecto solo ensena el cambio exacto (vista previa). Con `--aplicar` escribe con respaldo previo en
`~/.certeza/respaldos/conectar/<id>/`, escritura atomica (temporal en la misma carpeta + `os.replace`) y
comprobacion de que el archivo no cambio entre la lectura y la escritura. `--restaurar <id>` deja los bytes
originales. Rutas, claves y fuentes oficiales de cada cliente: docs/clientes-mcp.md.

Nunca escribe a ciegas: si el cliente no tiene ruta oficial para ese alcance, si no parece instalado, si el
JSON lleva comentarios o esta roto, si el archivo es de solo lectura o si el bloque de Codex esta roto,
solo imprime el fragmento para pegarlo a mano.
"""
from __future__ import annotations

import difflib
import glob
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from comandos import i18n
from comandos.doctor_arreglos import fuera_del_proyecto

INICIO_TOML = "# certeza:mcp-inicio"
FIN_TOML = "# certeza:mcp-fin"
NOMBRE = "certeza"
CFG_DESKTOP = "claude_desktop_config.json"

# cliente -> nombre visible, formato, clave raiz, campos extra de la entrada y alcance por defecto
CLIENTES: dict[str, dict] = {
    "claude-code": {"nombre": "Claude Code", "clave": "mcpServers", "extra": {"type": "stdio"}, "alcance": "proyecto"},
    "claude-desktop": {"nombre": "Claude Desktop", "clave": "mcpServers", "alcance": "usuario"},
    "codex": {"nombre": "Codex", "formato": "toml", "clave": "mcp_servers", "alcance": "usuario"},
    "cursor": {"nombre": "Cursor", "clave": "mcpServers", "extra": {"type": "stdio"}, "alcance": "usuario"},
    "windsurf": {"nombre": "Windsurf", "clave": "mcpServers", "alcance": "usuario"},
    "vscode": {"nombre": "VS Code / Copilot", "clave": "mcpServers", "extra": {"type": "stdio", "tools": ["*"]},
               "alcance": "usuario"},
    "cline": {"nombre": "Cline", "clave": "mcpServers", "alcance": "usuario"},
    "roo": {"nombre": "Roo Code", "clave": "mcpServers", "alcance": "proyecto"},
    "continue": {"nombre": "Continue", "clave": "mcpServers", "alcance": "usuario"},
    "zed": {"nombre": "Zed", "clave": "context_servers", "alcance": "usuario"},
    "antigravity": {"nombre": "Antigravity / Gemini CLI", "clave": "mcpServers", "alcance": "usuario"},
}
ALIAS = {"copilot": "vscode", "gemini": "antigravity", "roo-code": "roo"}
ALCANCES = ("usuario", "proyecto")

i18n.MENSAJES["es"].update({
    "conectar.ayuda": "Conecta certeza a tus clientes MCP (vista previa; escribe solo con --aplicar)",
    "conectar.vista_previa": "Vista previa: no se ha escrito nada. Repite con --aplicar para escribir.",
    "conectar.crear": "crear el archivo",
    "conectar.actualizar": "actualizar",
    "conectar.igual": "ya esta conectado, sin cambios",
    "conectar.imprimir": "solo fragmento para pegar a mano",
    "conectar.rechazado": "rechazado, no se ha tocado",
    "conectar.escrito": "escrito. Respaldo: {id} (deshacer: certeza conectar --restaurar {id})",
    "conectar.reinicia": "Reinicia {cliente} para que cargue el cambio.",
    "conectar.restaurado": "Restaurado {ruta} con los bytes de antes (respaldo {id}).",
    "conectar.sin_memoria": "[ERROR] {carpeta} no tiene memoria/. Usa --carpeta con la ruta del proyecto.",
    "conectar.falta_cliente": "[ERROR] Indica --cliente NOMBRE o --todos. Clientes: {lista}",
    "conectar.jsonc": "el archivo lleva comentarios (JSONC); no lo toco para no perderlos. Pega el fragmento a mano.",
    "conectar.corrupto": "el archivo no es {formato} valido ({error}); no lo toco.",
    "conectar.estructura": "la clave {nombre} no es un objeto; no lo toco.",
    "conectar.solo_lectura": "el archivo es de solo lectura; no lo toco.",
    "conectar.fuera_proyecto": "la ruta pasa por un enlace que sale del proyecto; no escribo a traves de el.",
    "conectar.marcas": "las marcas {inicio} / {fin} estan rotas o repetidas; arreglalas a mano.",
    "conectar.tabla_ajena": "ya hay una tabla [mcp_servers.certeza] fuera del bloque de certeza; no la toco.",
    "conectar.sin_ruta": "{cliente} no tiene una ruta oficial para el alcance {alcance}.",
    "conectar.no_instalado": "no encuentro {cliente} instalado en este equipo ({ancla}).",
    "conectar.varios": "hay varios archivos de configuracion; uso {ruta}. Los otros: {otros}",
    "conectar.carrera": "{ruta} cambio mientras lo preparaba; no lo toco. Vuelve a lanzar el comando.",
    "conectar.respaldo_cambiado": "{ruta} cambio despues de conectar; no lo restauro para no perder esos cambios.",
    "conectar.respaldo_no": "no encuentro el respaldo {id}.",
})
i18n.MENSAJES["en"].update({
    "conectar.ayuda": "Connect certeza to your MCP clients (preview; writes only with --apply)",
    "conectar.vista_previa": "Preview: nothing was written. Run again with --apply to write.",
    "conectar.crear": "create the file",
    "conectar.actualizar": "update",
    "conectar.igual": "already connected, no changes",
    "conectar.imprimir": "snippet only, paste it by hand",
    "conectar.rechazado": "rejected, left untouched",
    "conectar.escrito": "written. Backup: {id} (undo: certeza conectar --restaurar {id})",
    "conectar.reinicia": "Restart {cliente} so it loads the change.",
    "conectar.restaurado": "Restored {ruta} to its previous bytes (backup {id}).",
    "conectar.sin_memoria": "[ERROR] {carpeta} has no memoria/. Use --carpeta with the project path.",
    "conectar.falta_cliente": "[ERROR] Pass --cliente NAME or --todos. Clients: {lista}",
    "conectar.jsonc": "the file has comments (JSONC); left untouched so they are not lost. Paste the snippet by hand.",
    "conectar.corrupto": "the file is not valid {formato} ({error}); left untouched.",
    "conectar.estructura": "the {nombre} key is not an object; left untouched.",
    "conectar.solo_lectura": "the file is read-only; left untouched.",
    "conectar.fuera_proyecto": "the path goes through a link that leaves the project; not writing through it.",
    "conectar.marcas": "the {inicio} / {fin} markers are broken or repeated; fix them by hand.",
    "conectar.tabla_ajena": "there is already a [mcp_servers.certeza] table outside the certeza block; left untouched.",
    "conectar.sin_ruta": "{cliente} has no official path for the {alcance} scope.",
    "conectar.no_instalado": "{cliente} does not seem to be installed on this machine ({ancla}).",
    "conectar.varios": "several config files exist; using {ruta}. The others: {otros}",
    "conectar.carrera": "{ruta} changed while it was being prepared; left untouched. Run the command again.",
    "conectar.respaldo_cambiado": "{ruta} changed after connecting; not restored so those changes are not lost.",
    "conectar.respaldo_no": "backup {id} not found.",
})
t = i18n.t


class ErrorConectar(Exception):
    pass


@dataclass
class Plan:
    cliente: str
    alcance: str
    ruta: Path | None
    accion: str  # crear | actualizar | igual | imprimir | rechazado
    fragmento: str
    antes: bytes | None = None
    despues: bytes | None = None
    motivo: str = ""
    avisos: list[str] = field(default_factory=list)

    def diff(self) -> str:
        if self.despues is None or self.ruta is None:
            return ""
        a = (self.antes or b"").decode("utf-8-sig", "replace").splitlines(keepends=True)
        b = self.despues.decode("utf-8-sig", "replace").splitlines(keepends=True)
        return "".join(difflib.unified_diff(a, b, f"{self.ruta} (antes)", f"{self.ruta} (despues)"))

    def como_dict(self) -> dict:
        return {"cliente": self.cliente, "nombre": CLIENTES[self.cliente]["nombre"], "alcance": self.alcance,
                "ruta": str(self.ruta) if self.ruta else None, "accion": self.accion, "motivo": self.motivo,
                "avisos": self.avisos, "diff": self.diff(), "fragmento": self.fragmento}


# ---------------------------------------------------------------------------
# Rutas por sistema operativo
# ---------------------------------------------------------------------------
def sistema_actual() -> str:
    if os.name == "nt":
        return "windows"
    return "macos" if sys.platform == "darwin" else "linux"


def _home(entorno: dict, sistema: str) -> Path:
    if sistema == "windows":
        valor = entorno.get("USERPROFILE") or entorno.get("HOME")
    else:
        valor = entorno.get("HOME")
    return Path(valor) if valor else Path.home()


def _xdg(entorno: dict, sistema: str) -> Path:
    return Path(entorno.get("XDG_CONFIG_HOME") or _home(entorno, sistema) / ".config")


def _var(entorno: dict, nombre: str, defecto: Path) -> Path:
    return Path(entorno[nombre]) if entorno.get(nombre) else defecto


def candidatos(cliente: str, alcance: str, carpeta: str | Path, entorno: dict | None = None,
               sistema: str | None = None) -> list[tuple[Path, Path]]:
    """(archivo, ancla) por orden de preferencia. El ancla es la carpeta que existe si el cliente esta instalado;
    en alcance proyecto es el propio proyecto. Lista vacia: no hay ruta oficial para ese alcance."""
    entorno = dict(os.environ) if entorno is None else entorno
    sistema = sistema or sistema_actual()
    home = _home(entorno, sistema)
    carpeta = Path(carpeta)
    if alcance == "proyecto":
        rel = {"claude-code": ".mcp.json", "codex": ".codex/config.toml", "cursor": ".cursor/mcp.json",
               "roo": ".roo/mcp.json", "continue": ".continue/mcpServers/certeza.json",
               "antigravity": ".agents/mcp_config.json"}.get(cliente)
        return [(carpeta / rel, carpeta)] if rel else []
    appdata = _var(entorno, "APPDATA", home / "AppData" / "Roaming")
    local = _var(entorno, "LOCALAPPDATA", home / "AppData" / "Local")
    soporte_mac = home / "Library" / "Application Support"
    if cliente == "claude-desktop":
        if sistema == "windows":
            base = Path(glob.escape(str(local)))
            msix = sorted(glob.glob(str(base / "Packages" / "Claude_*" / "LocalCache" / "Roaming" / "Claude")))
            msix += sorted(glob.glob(str(base / "Claude-Data" / "*")))
            dirs = [Path(d) for d in msix] + [appdata / "Claude"]
        elif sistema == "macos":
            dirs = [soporte_mac / "Claude"]
        else:
            dirs = [_xdg(entorno, sistema) / "Claude"]
        return [(d / CFG_DESKTOP, d) for d in dirs]
    if cliente == "codex":
        base = _var(entorno, "CODEX_HOME", home / ".codex")
        return [(base / "config.toml", base)]
    if cliente == "cursor":
        return [(home / ".cursor" / "mcp.json", home / ".cursor")]
    if cliente == "windsurf":
        devin = (appdata if sistema == "windows" else _xdg(entorno, sistema)) / "devin"
        codeium = home / ".codeium" / "windsurf"
        return [(devin / "mcp_config.json", devin), (codeium / "mcp_config.json", codeium)]
    if cliente == "vscode":
        base = _var(entorno, "COPILOT_HOME", home / ".copilot")
        return [(base / "mcp-config.json", base)]
    if cliente == "cline":
        if entorno.get("CLINE_MCP_SETTINGS_PATH"):
            ruta = Path(entorno["CLINE_MCP_SETTINGS_PATH"])
            return [(ruta, ruta.parent)]
        datos = _var(entorno, "CLINE_DATA_DIR", home / ".cline" / "data")
        return [(datos / "settings" / "cline_mcp_settings.json", datos.parent)]
    if cliente == "continue":
        return [(home / ".continue" / "mcpServers" / "certeza.json", home / ".continue")]
    if cliente == "zed":
        base = appdata / "Zed" if sistema == "windows" else _xdg(entorno, sistema) / "zed"
        return [(base / "settings.json", base)]
    if cliente == "antigravity":
        return [(home / ".gemini" / "config" / "mcp_config.json", home / ".gemini")]
    return []  # claude-code y roo: su configuracion de usuario no tiene ruta oficial que se pueda editar a mano


def elegir_ruta(cands: list[tuple[Path, Path]]) -> tuple[Path | None, list[str], str]:
    """Primer archivo que ya existe; si no hay ninguno, el primero cuya ancla existe. Devuelve (ruta, avisos, motivo)."""
    existentes = [r for r, _ in cands if r.is_file()]
    if existentes:
        avisos = []
        if len(existentes) > 1:
            avisos.append(t("conectar.varios", ruta=existentes[0], otros=", ".join(str(r) for r in existentes[1:])))
        return existentes[0], avisos, ""
    for ruta, ancla in cands:
        if ancla.is_dir():
            return ruta, [], ""
    return None, [], (str(cands[-1][1]) if cands else "")


# ---------------------------------------------------------------------------
# Contenido
# ---------------------------------------------------------------------------
def entrada(cliente: str, servidor: dict) -> dict:
    return {**CLIENTES[cliente].get("extra", {}), **servidor}


def _cadena_toml(valor: str) -> str:
    return json.dumps(valor, ensure_ascii=False).replace("\x7f", "\\u007f")


def bloque_toml(servidor: dict, nl: str = "\n") -> str:
    lineas = [INICIO_TOML, f"[mcp_servers.{NOMBRE}]", f"command = {_cadena_toml(servidor['command'])}",
              "args = [" + ", ".join(_cadena_toml(a) for a in servidor["args"]) + "]", FIN_TOML]
    return nl.join(lineas) + nl


def fragmento(cliente: str, servidor: dict) -> str:
    if CLIENTES[cliente].get("formato") == "toml":
        return bloque_toml(servidor)
    return json.dumps({CLIENTES[cliente]["clave"]: {NOMBRE: entrada(cliente, servidor)}}, ensure_ascii=False, indent=2) + "\n"


def tiene_comentarios(texto: str) -> bool:
    """`//` o `/*` fuera de una cadena JSON."""
    en_cadena = escape = False
    for i, c in enumerate(texto):
        if en_cadena:
            if escape:
                escape = False
            elif c == "\\":
                escape = True
            elif c == '"':
                en_cadena = False
        elif c == '"':
            en_cadena = True
        elif c == "/" and texto[i + 1:i + 2] in ("/", "*"):
            return True
    return False


def _decodificar(datos: bytes) -> tuple[str, bool]:
    bom = datos.startswith(b"\xef\xbb\xbf")
    return datos.decode("utf-8-sig"), bom


def _codificar(texto: str, bom: bool) -> bytes:
    return (b"\xef\xbb\xbf" if bom else b"") + texto.encode("utf-8")


def _sin_repetidas(pares: list[tuple[str, object]]) -> dict:
    claves = [k for k, _ in pares]
    repetidas = sorted({k for k in claves if claves.count(k) > 1})
    if repetidas:
        raise ErrorConectar(t("conectar.corrupto", formato="JSON", error=f"clave repetida {repetidas[0]!r}"))
    return dict(pares)


def nuevo_json(cliente: str, datos: bytes | None, servidor: dict) -> bytes | None:
    """Bytes nuevos del archivo JSON, o None si ya esta igual. Lanza ErrorConectar si no se puede tocar."""
    clave = CLIENTES[cliente]["clave"]
    texto, bom = ("", False)
    if datos is not None:
        try:
            texto, bom = _decodificar(datos)
        except UnicodeDecodeError as exc:
            raise ErrorConectar(t("conectar.corrupto", formato="JSON", error=exc.reason)) from None
    if tiene_comentarios(texto):
        raise ErrorConectar(t("conectar.jsonc"))
    if texto.strip():
        try:
            cfg = json.loads(texto, object_pairs_hook=_sin_repetidas)
        except json.JSONDecodeError as exc:
            raise ErrorConectar(t("conectar.corrupto", formato="JSON", error=f"linea {exc.lineno}: {exc.msg}")) from None
    else:
        cfg = {}
    if not isinstance(cfg, dict) or not isinstance(cfg.get(clave, {}), dict):
        raise ErrorConectar(t("conectar.estructura", nombre=clave))
    valor = entrada(cliente, servidor)
    if cfg.get(clave, {}).get(NOMBRE) == valor:
        return None
    cfg.setdefault(clave, {})[NOMBRE] = valor
    sangria: str | int = 2
    m = re.search(r"(?m)^([ \t]+)\"", texto)
    if m:
        sangria = m.group(1) if "\t" in m.group(1) else len(m.group(1))
    nl = "\r\n" if "\r\n" in texto else "\n"
    salida = json.dumps(cfg, ensure_ascii=False, indent=sangria).replace("\n", nl) + nl
    return _codificar(salida, bom)


_TABLA_CERTEZA = re.compile(r'^\s*\[\s*mcp_servers\s*\.\s*["\']?' + NOMBRE + r'["\']?\s*[\].]')
_CABECERA = re.compile(r'^\s*\[\[?([^\[\]]+)\]')
_CLAVE_CERTEZA = re.compile(r'^\s*["\']?' + NOMBRE + r'["\']?\s*[.=]')
_RAIZ_CERTEZA = re.compile(r'^\s*mcp_servers\s*\.\s*["\']?' + NOMBRE + r'["\']?\s*[.=]')


def _certeza_fuera(lineas: list[str]) -> bool:
    """certeza ya declarado fuera del bloque: [mcp_servers.certeza], `certeza = {...}` dentro de [mcp_servers]
    o `mcp_servers.certeza... =` en la raiz. Sin tomllib (Python 3.10) es la unica defensa contra una clave
    duplicada que dejaria el config.toml de Codex sin poder leerse; ante la duda, mejor no tocar."""
    tabla = ""
    for linea in lineas:
        if _TABLA_CERTEZA.match(linea):
            return True
        m = _CABECERA.match(linea)
        if m:
            tabla = re.sub(r'[\s"\']', "", m.group(1))
        elif (tabla == "mcp_servers" and _CLAVE_CERTEZA.match(linea)) or (not tabla and _RAIZ_CERTEZA.match(linea)):
            return True
    return False


def _tomllib():
    try:
        import tomllib  # Python 3.11+
    except ImportError:
        return None
    return tomllib


def nuevo_toml(datos: bytes | None, servidor: dict) -> bytes | None:
    """Inserta o actualiza el bloque entre marcas sin usar tomllib; si existe tomllib, valida antes y despues."""
    texto, bom = ("", False)
    if datos is not None:
        try:
            texto, bom = _decodificar(datos)
        except UnicodeDecodeError as exc:
            raise ErrorConectar(t("conectar.corrupto", formato="TOML", error=exc.reason)) from None
    toml = _tomllib()
    if toml and texto.strip():
        try:
            toml.loads(texto)
        except toml.TOMLDecodeError as exc:
            raise ErrorConectar(t("conectar.corrupto", formato="TOML", error=str(exc))) from None
    nl = "\r\n" if "\r\n" in texto else "\n"
    lineas = texto.splitlines(keepends=True)
    ini = [i for i, linea in enumerate(lineas) if linea.strip() == INICIO_TOML]
    fin = [i for i, linea in enumerate(lineas) if linea.strip() == FIN_TOML]
    if len(ini) > 1 or len(fin) > 1 or len(ini) != len(fin) or (ini and fin[0] < ini[0]):
        raise ErrorConectar(t("conectar.marcas", inicio=INICIO_TOML, fin=FIN_TOML))
    fuera = lineas[:ini[0]] + lineas[fin[0] + 1:] if ini else lineas
    if _certeza_fuera(fuera):
        raise ErrorConectar(t("conectar.tabla_ajena"))
    bloque = bloque_toml(servidor, nl)
    if ini:
        salida = "".join(lineas[:ini[0]]) + bloque + "".join(lineas[fin[0] + 1:])
    else:
        salida = texto
        if salida and not salida.endswith("\n"):
            salida += nl
        if salida.strip():
            salida += nl
        salida += bloque
    if salida == texto:
        return None
    if toml:
        try:
            datos_toml = toml.loads(salida)
        except toml.TOMLDecodeError as exc:
            raise ErrorConectar(t("conectar.corrupto", formato="TOML", error=str(exc))) from None
        if datos_toml.get("mcp_servers", {}).get(NOMBRE) != servidor:
            raise ErrorConectar(t("conectar.corrupto", formato="TOML", error="mcp_servers.certeza"))
    return _codificar(salida, bom)


# ---------------------------------------------------------------------------
# Plan, escritura atomica, respaldo y restauracion
# ---------------------------------------------------------------------------
def _leer(ruta: Path) -> bytes | None:
    try:
        return ruta.read_bytes()
    except FileNotFoundError:
        return None


def _sha(datos: bytes | None) -> str | None:
    return None if datos is None else hashlib.sha256(datos).hexdigest()


def planificar(cliente: str, carpeta: str | Path, servidor: dict, alcance: str | None = None,
               entorno: dict | None = None, sistema: str | None = None) -> Plan:
    cliente = ALIAS.get(cliente, cliente)
    info = CLIENTES[cliente]
    alcance = alcance or info["alcance"]
    frag = fragmento(cliente, servidor)
    cands = candidatos(cliente, alcance, carpeta, entorno, sistema)
    if not cands:
        return Plan(cliente, alcance, None, "imprimir", frag,
                    motivo=t("conectar.sin_ruta", cliente=info["nombre"], alcance=alcance))
    ruta, avisos, ancla = elegir_ruta(cands)
    if ruta is None:
        return Plan(cliente, alcance, None, "imprimir", frag,
                    motivo=t("conectar.no_instalado", cliente=info["nombre"], ancla=ancla))
    if alcance == "proyecto" and fuera_del_proyecto(Path(carpeta), ruta.relative_to(carpeta).as_posix()):
        return Plan(cliente, alcance, ruta, "rechazado", frag, avisos=avisos, motivo=t("conectar.fuera_proyecto"))
    try:
        antes = _leer(ruta)
    except OSError as exc:
        return Plan(cliente, alcance, ruta, "rechazado", frag, avisos=avisos, motivo=f"{type(exc).__name__}: {exc}")
    plan = Plan(cliente, alcance, ruta, "rechazado", frag, antes=antes, avisos=avisos)
    if antes is not None and not os.access(ruta, os.W_OK):
        plan.motivo = t("conectar.solo_lectura")
        return plan
    try:
        despues = nuevo_toml(antes, servidor) if info.get("formato") == "toml" else nuevo_json(cliente, antes, servidor)
    except (ErrorConectar, UnicodeError) as exc:
        plan.motivo = str(exc)
        return plan
    if despues is None:
        plan.accion = "igual"
    else:
        plan.accion = "crear" if antes is None else "actualizar"
        plan.despues = despues
    return plan


def dir_respaldos(entorno: dict | None = None, sistema: str | None = None) -> Path:
    entorno = dict(os.environ) if entorno is None else entorno
    return _home(entorno, sistema or sistema_actual()) / ".certeza" / "respaldos" / "conectar"


def escribir_atomico(ruta: Path, datos: bytes | None, esperado: str | None) -> None:
    """Escribe `datos` (o borra si es None) solo si el archivo sigue teniendo el hash `esperado`. Si la ruta es
    un enlace simbolico (dotfiles), escribe en su destino: os.replace sobre el enlace lo romperia."""
    ruta = Path(os.path.realpath(ruta))
    if _sha(_leer(ruta)) != esperado:
        raise ErrorConectar(t("conectar.carrera", ruta=ruta))
    if datos is None:
        ruta.unlink()
        return
    ruta.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{ruta.name}.", suffix=".certeza-tmp", dir=str(ruta.parent))
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(datos)
            f.flush()
            os.fsync(f.fileno())
        if ruta.exists():
            os.chmod(tmp, ruta.stat().st_mode & 0o7777)
        if _sha(_leer(ruta)) != esperado:  # ultima comprobacion justo antes de reemplazar
            raise ErrorConectar(t("conectar.carrera", ruta=ruta))
        os.replace(tmp, ruta)
    except BaseException:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass
        raise


def aplicar(plan: Plan, entorno: dict | None = None) -> str | None:
    """Escribe el plan con respaldo previo. Devuelve el id del respaldo (None si no habia nada que escribir)."""
    if plan.accion not in ("crear", "actualizar") or plan.ruta is None or plan.despues is None:
        return None
    ruta = plan.ruta
    if _leer(ruta) != plan.antes:
        raise ErrorConectar(t("conectar.carrera", ruta=ruta))
    base = dir_respaldos(entorno)
    sello = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    rid = f"{sello}-{plan.cliente}-{hashlib.sha256(str(ruta).encode('utf-8')).hexdigest()[:8]}"
    destino = base / rid
    destino.mkdir(parents=True, exist_ok=False, mode=0o700)
    if plan.antes is not None:
        (destino / "original").write_bytes(plan.antes)
    manifiesto = {"ruta": str(ruta), "cliente": plan.cliente, "existia": plan.antes is not None,
                  "sha256_original": _sha(plan.antes), "sha256_escrito": _sha(plan.despues),
                  "fecha": datetime.now().isoformat(timespec="seconds")}
    (destino / "manifiesto.json").write_text(json.dumps(manifiesto, ensure_ascii=False, indent=1), encoding="utf-8")
    try:
        escribir_atomico(ruta, plan.despues, _sha(plan.antes))
    except BaseException:
        shutil.rmtree(destino, ignore_errors=True)  # sin escritura no hay nada que restaurar
        raise
    return rid


def restaurar(ref: str, entorno: dict | None = None) -> Path:
    """Deja el archivo con sus bytes de antes de `conectar` (o lo borra si no existia)."""
    if not re.fullmatch(r"[\w.-]+", ref) or set(ref) == {"."}:  # solo un id de ~/.certeza/respaldos/conectar
        raise ErrorConectar(t("conectar.respaldo_no", id=ref))
    destino = dir_respaldos(entorno) / ref
    try:
        man = json.loads((destino / "manifiesto.json").read_text(encoding="utf-8"))
        ruta = Path(man["ruta"])
        actual = _sha(_leer(ruta))
        if actual == man["sha256_original"]:
            return ruta
        if actual != man["sha256_escrito"]:
            raise ErrorConectar(t("conectar.respaldo_cambiado", ruta=ruta))
        original = (destino / "original").read_bytes() if man["existia"] else None
    except (OSError, ValueError, KeyError, TypeError):
        raise ErrorConectar(t("conectar.respaldo_no", id=ref)) from None
    if original is not None and _sha(original) != man["sha256_original"]:
        raise ErrorConectar(t("conectar.respaldo_no", id=ref))
    escribir_atomico(ruta, original, actual)
    return ruta


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def registrar(sub) -> None:
    p = sub.add_parser("conectar", aliases=["connect"], help=t("conectar.ayuda"))
    p.add_argument("--cliente", "--client", choices=sorted([*CLIENTES, *ALIAS]), default="")
    p.add_argument("--todos", "--all", action="store_true", help="Todos los clientes")
    p.add_argument("--carpeta", default="", help="Proyecto con memoria/ (por defecto, la carpeta actual)")
    p.add_argument("--alcance", choices=ALCANCES, default="",
                   help="usuario (todos tus proyectos) o proyecto (solo esta carpeta); por defecto, el de cada cliente")
    p.add_argument("--aplicar", "--apply", action="store_true", help="Escribe de verdad (con respaldo)")
    p.add_argument("--restaurar", default="", metavar="ID", help="Deshace un --aplicar con su id de respaldo")
    p.add_argument("--write", action="store_true", help="Permite al cliente anadir decisiones (decide)")
    p.add_argument("--json", action="store_true")


def _salida(args, datos: dict, lineas: list[str]) -> None:
    if args.json:
        sys.stdout.write(json.dumps(datos, ensure_ascii=False, indent=1) + "\n")
    else:
        sys.stdout.write("\n".join(lineas) + "\n")


def ejecutar(args) -> None:
    codigo = conectar(args)
    if codigo:
        sys.exit(codigo)


def conectar(args, entorno: dict | None = None, sistema: str | None = None) -> int:
    if args.restaurar:
        try:
            ruta = restaurar(args.restaurar, entorno)
        except ErrorConectar as exc:
            _salida(args, {"ok": False, "error": str(exc)}, [f"[ERROR] {exc}"])
            return 1
        _salida(args, {"ok": True, "ruta": str(ruta)}, [t("conectar.restaurado", ruta=ruta, id=args.restaurar)])
        return 0
    if not args.cliente and not args.todos:
        sys.stderr.write(t("conectar.falta_cliente", lista=", ".join(CLIENTES)) + "\n")
        return 2
    carpeta = os.path.abspath(args.carpeta) if args.carpeta else os.getcwd()
    if not os.path.isdir(os.path.join(carpeta, "memoria")):
        sys.stderr.write(t("conectar.sin_memoria", carpeta=carpeta) + "\n")
        return 2
    import mcp_config

    srv = mcp_config.servidor(carpeta, escritura=args.write)
    clientes = list(CLIENTES) if args.todos else [ALIAS.get(args.cliente, args.cliente)]
    planes, lineas, codigo = [], [], 0
    for cliente in clientes:
        plan = planificar(cliente, carpeta, srv, args.alcance or None, entorno, sistema)
        info = plan.como_dict()
        nombre = CLIENTES[cliente]["nombre"]
        lineas.append(f"[{nombre}] {plan.ruta or '-'} ({plan.alcance}): {t('conectar.' + plan.accion)}")
        lineas += [f"  AVISO: {a}" for a in plan.avisos]
        if plan.motivo:
            lineas.append(f"  {plan.motivo}")
        if plan.accion in ("imprimir", "rechazado"):
            lineas.append(plan.fragmento.rstrip("\n"))
        if plan.accion == "rechazado":
            codigo = 1
        if plan.accion in ("crear", "actualizar"):
            if args.aplicar:
                try:
                    info["respaldo"] = aplicar(plan, entorno)
                    lineas.append("  " + t("conectar.escrito", id=info["respaldo"]))
                    lineas.append("  " + t("conectar.reinicia", cliente=nombre))
                except (ErrorConectar, OSError) as exc:
                    info["accion"], info["motivo"] = "rechazado", str(exc)
                    lineas.append(f"  [ERROR] {exc}")
                    codigo = 1
            else:
                lineas.append(plan.diff().rstrip("\n"))
        planes.append(info)
    if not args.aplicar and any(p["accion"] in ("crear", "actualizar") for p in planes):
        lineas.append(t("conectar.vista_previa"))
    _salida(args, {"aplicado": bool(args.aplicar), "clientes": planes}, lineas)
    return codigo
