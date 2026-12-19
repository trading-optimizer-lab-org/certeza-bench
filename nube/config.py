"""Configuracion de la nube y custodia de secretos.

- `nube.json` solo guarda lo persistente (backend, repo/bucket y la clave E2EE). Los tokens de
  entorno (GITHUB_TOKEN, GH_TOKEN, `gh auth token`, AWS_SESSION_TOKEN...) se usan en memoria y
  nunca se escriben.
- El archivo se crea con permisos privados: 0600 en POSIX y ACL solo para el usuario en Windows.
- La clave E2EE debe ser de 32 bytes aleatorios (base64/base64url/hex) o una frase de paso larga,
  que se deriva con scrypt y sal por paquete (ver cripto.py). Se recomienda la aleatoria (la genera
  `nube configurar`): es mas fuerte y no paga ~0,5 s de scrypt por paquete.
- `gh auth token` solo se consulta si hace falta (backend GitHub sin token de entorno) y una vez por proceso.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import json
import os
import re
import secrets
import subprocess
import urllib.parse
from pathlib import Path
from comandos import i18n

TIPOS = ("github", "s3", "carpeta", "gdrive")
# Datos de un destino (principal o espejo). La clave E2EE es una sola para todos: el blob se cifra una vez.
DESTINO_KEYS = frozenset({
    "backend", "repo", "api_base", "upload_base", "endpoint", "bucket", "region", "access_key", "secret_key",
    "ruta", "client_id", "client_secret", "refresh_token", "root_mode", "folder_id", "folder_name", "cuenta_drive",
})
PERSISTENT_KEYS = DESTINO_KEYS | {"key", "auto_sync", "permitir_visibilidad_desconocida", "espejos"}
ESPEJO_KEYS = DESTINO_KEYS | {"nombre"}
REQUERIDOS = {
    "github": ["repo", "token"],
    "s3": ["endpoint", "bucket", "access_key", "secret_key"],
    "carpeta": ["ruta"],
    "gdrive": ["client_id", "refresh_token"],
}
ENV_MAP = {
    "backend": "CERTEZA_CLOUD_BACKEND",
    "repo": "CERTEZA_GH_REPO",
    "endpoint": "CERTEZA_R2_ENDPOINT",
    "bucket": "CERTEZA_R2_BUCKET",
    "access_key": "CERTEZA_R2_ACCESS_KEY",
    "secret_key": "CERTEZA_R2_SECRET_KEY",
    "region": "CERTEZA_R2_REGION",
    "key": "CERTEZA_KEY",
}
MIN_PASSPHRASE = 24


class ConfigError(RuntimeError):
    pass


def config_dir() -> Path:
    return Path.home() / ".certeza"


def config_file() -> Path:
    return config_dir() / "nube.json"


# ---------------------------------------------------------------------
# Claves
# ---------------------------------------------------------------------
def generate_key_b64() -> str:
    return base64.urlsafe_b64encode(secrets.token_bytes(32)).decode("ascii")


def parse_key(key_str: str) -> tuple[str, bytes | str]:
    """('raw', 32 bytes) o ('passphrase', texto). Rechaza claves cortas o mal formadas."""
    raw = (key_str or "").strip()
    if not raw:
        raise ConfigError(i18n.t("nube.lib.falta_clave_e2ee"))
    # Clave aleatoria solo con formato exacto (base64url, base64 o hex de 32 bytes): una frase nunca
    # se confunde con una clave y se salta scrypt.
    candidates = []
    if re.fullmatch(r"[A-Za-z0-9_-]{43}=?", raw):
        candidates.append(base64.urlsafe_b64decode(raw.rstrip("=") + "="))
    if re.fullmatch(r"[A-Za-z0-9+/]{43}=?", raw):
        try:
            candidates.append(base64.b64decode(raw.rstrip("=") + "=", validate=True))
        except (binascii.Error, ValueError):
            pass
    if re.fullmatch(r"[0-9a-fA-F]{64}", raw):
        candidates.append(bytes.fromhex(raw))
    for c in candidates:
        if len(c) == 32:
            return "raw", c
    if len(raw) >= MIN_PASSPHRASE and len(set(raw)) >= 12:
        return "passphrase", raw
    raise ConfigError(
        i18n.t("nube.lib.clave_e2ee_no_valida", minimo=MIN_PASSPHRASE)
    )


# ---------------------------------------------------------------------
# Archivo privado
# ---------------------------------------------------------------------
_EXE_CACHE: dict = {}


def exe_sin_cwd(nombre: str) -> str | None:
    """Ruta absoluta de un ejecutable sin mirar la carpeta actual (M5). En Windows, CreateProcess y shutil.which de
    Python < 3.12 buscan primero en la carpeta actual: un git.exe dentro de un repositorio ajeno se ejecutaria. Se
    busca, en el orden de CreateProcess, en System32, en Windows y en las carpetas absolutas del PATH (nunca en la
    actual), y solo .exe o .com. None si no esta (la llamada falla como si no hubiera la herramienta). Fuera de
    Windows, el nombre tal cual."""
    if os.name != "nt":
        return nombre
    cwd = os.path.normcase(os.path.abspath(os.getcwd()))
    clave = (nombre, cwd, os.environ.get("PATH", ""))
    if clave in _EXE_CACHE:
        return _EXE_CACHE[clave]
    raiz_win = os.environ.get("SystemRoot") or "C:\\Windows"
    carpetas = [os.path.join(raiz_win, "System32"), raiz_win, *(d.strip().strip('"') for d in clave[2].split(os.pathsep))]
    hallado = None
    for d in carpetas:
        if not d or not os.path.isabs(d) or os.path.normcase(os.path.abspath(d)) == cwd:
            continue
        for ext in (".exe", ".com"):
            ruta = os.path.join(d, nombre + ext)
            if os.path.isfile(ruta):
                hallado = ruta
                break
        if hallado:
            break
    _EXE_CACHE[clave] = hallado
    return hallado


def _windows_user() -> str:
    dom, user = os.environ.get("USERDOMAIN", ""), os.environ.get("USERNAME", "")
    if user:
        return f"{dom}\\{user}" if dom else user
    whoami = exe_sin_cwd("whoami")
    if whoami is None:
        return ""
    try:
        return subprocess.run([whoami], capture_output=True, text=True, timeout=5).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def protect_path(path: Path) -> bool:
    """Deja el archivo o carpeta accesible solo para el usuario actual."""
    if os.name != "nt":
        try:
            os.chmod(path, 0o700 if path.is_dir() else 0o600)
            return True
        except OSError:
            return False
    user = _windows_user()
    if not user:
        return False
    carpeta = path.is_dir()
    grant = f"{user}:(OI)(CI)F" if carpeta else f"{user}:F"
    icacls = exe_sin_cwd("icacls")
    if icacls is None:
        return False
    try:
        args = [icacls, str(path), "/inheritance:r"]
        if not carpeta:
            # La herencia desactivada conserva concesiones explícitas de SYSTEM,
            # Administradores y OWNER RIGHTS. Mantener las denegaciones.
            args.extend(["/remove:g", "*S-1-5-18", "*S-1-5-32-544", "*S-1-3-4"])
        r = subprocess.run([*args, "/grant:r", grant],
                           capture_output=True, text=True, timeout=15)
        return r.returncode == 0 and (carpeta or describe_permissions(path) == i18n.t("nube.lib.perm_privado"))
    except (OSError, subprocess.SubprocessError):
        return False


def describe_permissions(path: Path) -> str:
    if not path.exists():
        return i18n.t("nube.lib.perm_no_existe")
    if os.name != "nt":
        mode = path.stat().st_mode & 0o777
        return i18n.t("nube.lib.perm_privado") if mode & 0o077 == 0 else i18n.t("nube.lib.perm_abierto_modo", bits=oct(mode))
    icacls = exe_sin_cwd("icacls")
    if icacls is None:
        return i18n.t("nube.lib.perm_desconocido")
    try:
        out = subprocess.run([icacls, str(path)], capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return i18n.t("nube.lib.perm_desconocido")
    user = _windows_user().lower()
    lines = [ln.strip() for ln in out.splitlines()[0:-2] if ":" in ln]
    principals = set()
    for ln in lines:
        body = ln.split(str(path), 1)[-1].strip() if str(path) in ln else ln
        principals.add(body.split(":", 1)[0].strip().lower())
    principals.discard("")
    return i18n.t("nube.lib.perm_privado") if principals and principals <= {user} else i18n.t("nube.lib.perm_abierto_lista") + ", ".join(sorted(principals)) + ")"


def secure_write(path: Path, text: str | bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    protect_path(path.parent)
    tmp = path.with_name(f".{path.name}.{secrets.token_hex(4)}.tmp")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
    os.close(fd)
    try:
        protect_path(tmp)
        with open(tmp, "wb") as fh:
            fh.write(text.encode("utf-8") if isinstance(text, str) else text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
        protect_path(path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


# ---------------------------------------------------------------------
# Carga y guardado
# ---------------------------------------------------------------------
def _normalizar(entrada: dict) -> dict:
    """Acepta `tipo` como sinonimo de `backend` (se guarda siempre como `backend`)."""
    if "tipo" in entrada:
        tipo = entrada.pop("tipo")
        entrada.setdefault("backend", tipo)
    return entrada


def load_persisted() -> dict:
    p = config_file()
    if not p.exists():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8-sig"))
    except ValueError as exc:  # JSON roto o bytes que no son UTF-8
        raise ConfigError(i18n.t("nube.lib.config_danado", ruta=p, exc=exc)) from exc
    if not isinstance(data, dict):
        raise ConfigError(i18n.t("nube.lib.config_no_objeto", ruta=p))
    _normalizar(data)
    if isinstance(data.get("espejos"), list):
        data["espejos"] = [_normalizar(dict(e)) if isinstance(e, dict) else e for e in data["espejos"]]
    return data


def _validar_espejos(espejos) -> None:
    if not isinstance(espejos, list) or not all(isinstance(e, dict) for e in espejos):
        raise ConfigError(i18n.t("nube.lib.config_espejos_lista"))
    for i, e in enumerate(espejos, 1):
        extra = set(e) - ESPEJO_KEYS
        if "token" in extra or "key" in extra:
            raise ConfigError(i18n.t("nube.lib.config_espejo_token", n=i))
        if extra:
            raise ConfigError(i18n.t("nube.lib.config_espejo_claves", n=i, claves=', '.join(sorted(extra))))
        if e.get("backend") not in TIPOS:
            raise ConfigError(i18n.t("nube.lib.config_espejo_tipo", n=i, tipo=e.get('backend')))


def save_persisted(cfg: dict) -> Path:
    cfg = _normalizar(dict(cfg))
    extra = set(cfg) - PERSISTENT_KEYS
    if "token" in extra:
        raise ConfigError(i18n.t("nube.lib.config_token_guardado"))
    if extra:
        raise ConfigError(i18n.t("nube.lib.config_claves_nube", claves=', '.join(sorted(extra))))
    if "espejos" in cfg:
        _validar_espejos(cfg["espejos"])
        if not cfg["espejos"]:
            cfg.pop("espejos")
    if cfg.get("key"):
        parse_key(cfg["key"])
    secure_write(config_file(), json.dumps(cfg, indent=2, ensure_ascii=False) + "\n")
    return config_file()


def persist_refresh_token(viejo: str, nuevo: str) -> bool:
    """Google puede rotar el refresh_token: se cambia en el principal y en los espejos que lo usaban."""
    cfg = load_persisted()
    cambiado = False
    for entrada in [cfg, *(cfg.get("espejos") or [])]:
        if isinstance(entrada, dict) and entrada.get("refresh_token") == viejo:
            entrada["refresh_token"] = nuevo
            cambiado = True
    if cambiado:
        save_persisted(cfg)
    return cambiado


# ---------------------------------------------------------------------
# MEM3: copia local del llavero y diario de la rotacion de la clave maestra
# ---------------------------------------------------------------------
def llavero_local(vid: str) -> Path:
    """Ultimo llavero (cifrado) visto en este equipo. Si existe, la boveda ya es MEM3 para este equipo."""
    return config_dir() / "llaveros" / f"{vid}.mem.key"


def rotacion_path() -> Path:
    return config_dir() / "rotacion-clave.json"


def cargar_rotacion() -> dict | None:
    """Rotacion a medias (lleva la clave nueva y la anterior: es tan privado como nube.json)."""
    p = rotacion_path()
    if not p.exists():
        return None
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise ConfigError(i18n.t("nube.lib.config_danado_revisar", ruta=p, exc=exc)) from exc
    if not isinstance(data, dict) or not all(data.get(k) for k in ("vault", "epoca", "nueva", "vieja")):
        raise ConfigError(i18n.t("nube.lib.config_incompleto", ruta=p))
    return data


def guardar_rotacion(diario: dict) -> None:
    secure_write(rotacion_path(), json.dumps(diario, indent=1) + "\n")


def borrar_rotacion() -> None:
    rotacion_path().unlink(missing_ok=True)


def claves_maestras(cfg: dict, vid: str) -> list[str]:
    """La clave configurada y, si hay una rotacion a medias de esta boveda, la nueva y la anterior: asi
    nada queda ilegible en ningun punto de la rotacion."""
    claves = [cfg.get("key", "")]
    try:
        diario = cargar_rotacion()
    except ConfigError:
        diario = None
    if diario and diario.get("vault") == vid:
        claves += [diario["nueva"], diario["vieja"]]
    return [c for c in dict.fromkeys(claves) if c]


_GH_TOKEN: str | None = None  # resultado de `gh auth token` en este proceso (tambien si fallo)


def gh_cli_token() -> str:
    global _GH_TOKEN
    if _GH_TOKEN is None:
        gh = exe_sin_cwd("gh")
        try:
            r = subprocess.run([gh, "auth", "token"], capture_output=True, text=True, timeout=5) if gh else None
            _GH_TOKEN = r.stdout.strip() if r is not None and r.returncode == 0 else ""
        except (OSError, subprocess.SubprocessError):
            _GH_TOKEN = ""
    return _GH_TOKEN


def effective_config(use_gh: bool = True) -> dict:
    """Config persistente + entorno (en memoria). El token nunca sale de aqui hacia disco."""
    cfg = dict(load_persisted())
    for k, env in ENV_MAP.items():
        val = os.environ.get(env)
        if val:
            cfg[k] = val.strip()
    if os.environ.get("AWS_SESSION_TOKEN"):
        cfg["session_token"] = os.environ["AWS_SESSION_TOKEN"].strip()
    for env in ("GITHUB_TOKEN", "GH_TOKEN"):
        if os.environ.get(env):
            cfg["token"] = os.environ[env].strip()
            break
    cfg.setdefault("backend", "github" if (cfg.get("repo") or not cfg.get("endpoint")) else "s3")
    cfg.setdefault("region", "auto")
    espejos = [dict(e) for e in cfg.get("espejos") or [] if isinstance(e, dict)]
    if espejos:
        cfg["espejos"] = espejos
    # El token de GitHub nunca esta en disco: el de entorno o el de `gh` sirve al principal y a los espejos.
    if not cfg.get("token") and use_gh and any(d.get("backend", "github") == "github" for d in [cfg, *espejos]):
        tok = gh_cli_token()
        if tok:
            cfg["token"] = tok
    for e in espejos:
        if e.get("backend") == "github" and cfg.get("token"):
            e["token"] = cfg["token"]
        if e.get("backend") == "s3":
            e.setdefault("region", "auto")
    return cfg


def is_configured() -> bool:
    return config_file().exists() or bool(os.environ.get("CERTEZA_GH_REPO") or os.environ.get("CERTEZA_R2_ENDPOINT"))


HINTS = {
    "github": "nube.lib.hint_github",
    "s3": "nube.lib.hint_s3",
    "carpeta": "nube.lib.hint_carpeta",
    "gdrive": "nube.lib.hint_gdrive",
}


def _faltan(destino: dict) -> list[str]:
    return [k for k in REQUERIDOS[destino["backend"]] if not destino.get(k)]


def _urls_seguras(destino: dict) -> None:
    for k in ("endpoint", "api_base", "upload_base"):
        if destino.get(k) and not _https_or_local(destino[k]):
            raise ConfigError(i18n.t("nube.lib.config_debe_https", campo=k, valor=destino[k]))
    ruta = destino.get("ruta")
    if destino.get("backend") == "carpeta" and ruta and not os.path.isabs(os.path.expandvars(os.path.expanduser(ruta))):
        raise ConfigError(i18n.t("nube.lib.config_ruta_absoluta", ruta=ruta))


def require(cfg: dict, need_key: bool = True) -> dict:
    tipo = cfg.get("backend")
    if tipo not in TIPOS:
        raise ConfigError(i18n.t("nube.lib.backend_desconocido", tipo=tipo))
    required = list(REQUERIDOS[tipo]) + (["key"] if need_key else [])
    missing = [k for k in required if not cfg.get(k)]
    if missing:
        raise ConfigError(i18n.t("nube.lib.config_falta_nube", faltan=', '.join(missing), ayuda=i18n.t(HINTS[tipo])))
    if need_key:
        parse_key(cfg["key"])
    _urls_seguras(cfg)
    if cfg.get("espejos"):
        # Un espejo mal configurado no frena al principal: se omite y se avisa.
        buenos, avisos = [], list(cfg.get("avisos_espejos") or [])
        for i, e in enumerate(cfg["espejos"], 1):
            nombre = e.get("nombre") or f"{i} ({e.get('backend')})"
            try:
                if e.get("backend") not in TIPOS:
                    raise ConfigError(i18n.t("nube.lib.config_espejo_tipo_corto", tipo=e.get('backend')))
                falta = _faltan(e)
                if falta:
                    raise ConfigError(i18n.t("nube.lib.config_falta_campos", faltan=', '.join(falta)))
                _urls_seguras(e)
            except ConfigError as exc:
                avisos.append(f"espejo {nombre}: {exc}; se omite")
                continue
            buenos.append(e)
        cfg["espejos"], cfg["avisos_espejos"] = buenos, avisos
    return cfg


def _https_or_local(url: str) -> bool:
    p = urllib.parse.urlparse(url)
    return p.scheme == "https" or (p.scheme == "http" and p.hostname in ("localhost", "127.0.0.1", "::1"))


def ident_destino(d: dict) -> str:
    tipo = d.get("backend", "github")
    if tipo == "github":
        return f"github:{d.get('repo', '').strip().lower()}"
    if tipo == "carpeta":
        return f"carpeta:{os.path.normcase(os.path.abspath(os.path.expanduser(str(d.get('ruta', '')))))}"
    if tipo == "gdrive":
        lugar = "appDataFolder" if d.get("root_mode", "appDataFolder") != "folder" else \
            (d.get("folder_id") or d.get("folder_name") or "certeza-vault")
        return f"gdrive:{d.get('cuenta_drive') or d.get('client_id', '')}:{lugar}"
    return f"s3:{d.get('endpoint', '').rstrip('/').lower()}/{d.get('bucket', '').strip('/')}"


def vault_id(cfg: dict) -> str:
    """Identidad del destino principal (los espejos no la cambian: anadir uno no rehace la vinculacion)."""
    return hashlib.sha256(ident_destino(cfg).encode("utf-8")).hexdigest()[:16]


def visibility_id(cfg: dict, vid: str) -> str:
    """Clave de la cache de privacidad: cambia al anadir o quitar espejos, que se vuelven a comprobar."""
    espejos = sorted(ident_destino(e) for e in cfg.get("espejos") or [])
    if not espejos:
        return vid
    return hashlib.sha256("|".join([vid, *espejos]).encode("utf-8")).hexdigest()[:16]


def describir_destino(d: dict) -> str:
    """Descripcion sin secretos (nunca tokens ni claves)."""
    tipo = d.get("backend", "github")
    if tipo == "github":
        return i18n.t("nube.lib.dest_github", repo=d.get('repo') or i18n.t("nube.lib.falta_repo"))
    if tipo == "s3":
        return i18n.t("nube.lib.dest_s3", endpoint=d.get('endpoint') or i18n.t("nube.lib.falta_endpoint"), bucket=d.get('bucket') or i18n.t("nube.lib.falta_bucket"))
    if tipo == "carpeta":
        return i18n.t("nube.lib.dest_carpeta_ruta", ruta=d.get('ruta') or i18n.t("nube.lib.falta_ruta"))
    if tipo == "gdrive":
        if d.get("root_mode", "appDataFolder") == "folder":
            lugar = i18n.t("nube.lib.dest_carpeta", carpeta=d.get('folder_id') or d.get('folder_name') or 'certeza-vault')
        else:
            lugar = i18n.t("nube.lib.dest_carpeta_oculta")
        return i18n.t("nube.lib.dest_gdrive", lugar=lugar)
    return str(tipo)


# ---------------------------------------------------------------------
# Cache de visibilidad de la boveda (sin secretos)
# ---------------------------------------------------------------------
VIS_TTL_S = 15 * 60


def _vis_cache_path() -> Path:
    return config_dir() / "boveda-visibilidad.json"


def cached_visibility(vid: str, now: float) -> str | None:
    try:
        data = json.loads(_vis_cache_path().read_text(encoding="utf-8"))
        item = data.get(vid) if isinstance(data, dict) else None
        edad = now - float(item.get("ts", 0)) if isinstance(item, dict) else -1.0
    except (OSError, ValueError, TypeError):
        return None
    # Un sello en el futuro (reloj corregido hacia atras) no alarga la cache: se vuelve a comprobar.
    if 0 <= edad < VIS_TTL_S and item.get("v") == "privado":
        return "privado"
    return None


def store_visibility(vid: str, value: str, now: float) -> None:
    p = _vis_cache_path()
    try:
        data = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    data[vid] = {"v": value, "ts": now}
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(data) + "\n", encoding="utf-8")
    except OSError:
        pass
