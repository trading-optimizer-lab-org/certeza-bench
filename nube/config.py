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

PERSISTENT_KEYS = frozenset({
    "backend", "repo", "endpoint", "bucket", "region", "key", "access_key", "secret_key",
    "auto_sync", "permitir_visibilidad_desconocida", "api_base", "upload_base",
})
ENV_MAP = {
    "backend": "MEMORI_CLOUD_BACKEND",
    "repo": "MEMORI_GH_REPO",
    "endpoint": "MEMORI_R2_ENDPOINT",
    "bucket": "MEMORI_R2_BUCKET",
    "access_key": "MEMORI_R2_ACCESS_KEY",
    "secret_key": "MEMORI_R2_SECRET_KEY",
    "region": "MEMORI_R2_REGION",
    "key": "MEMORI_KEY",
}
MIN_PASSPHRASE = 24


class ConfigError(RuntimeError):
    pass


def config_dir() -> Path:
    return Path.home() / ".memori"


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
        raise ConfigError("Falta la clave E2EE")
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
        "Clave E2EE no valida: usa 32 bytes aleatorios en base64/hex (memori la genera sola) "
        f"o una frase de paso de al menos {MIN_PASSPHRASE} caracteres variados."
    )


# ---------------------------------------------------------------------
# Archivo privado
# ---------------------------------------------------------------------
def _windows_user() -> str:
    dom, user = os.environ.get("USERDOMAIN", ""), os.environ.get("USERNAME", "")
    if user:
        return f"{dom}\\{user}" if dom else user
    try:
        return subprocess.run(["whoami"], capture_output=True, text=True, timeout=5).stdout.strip()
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
    grant = f"{user}:(OI)(CI)F" if path.is_dir() else f"{user}:F"
    try:
        r = subprocess.run(["icacls", str(path), "/inheritance:r", "/grant:r", grant],
                           capture_output=True, text=True, timeout=15)
        return r.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def describe_permissions(path: Path) -> str:
    if not path.exists():
        return "no existe"
    if os.name != "nt":
        mode = path.stat().st_mode & 0o777
        return "privado" if mode & 0o077 == 0 else f"abierto ({oct(mode)})"
    try:
        out = subprocess.run(["icacls", str(path)], capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return "desconocido"
    user = _windows_user().lower()
    lines = [l.strip() for l in out.splitlines()[0:-2] if ":" in l]
    principals = set()
    for l in lines:
        body = l.split(str(path), 1)[-1].strip() if str(path) in l else l
        principals.add(body.split(":", 1)[0].strip().lower())
    principals.discard("")
    return "privado" if principals and principals <= {user} else "abierto (" + ", ".join(sorted(principals)) + ")"


def secure_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    protect_path(path.parent)
    tmp = path.with_name(f".{path.name}.{secrets.token_hex(4)}.tmp")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
    os.close(fd)
    try:
        protect_path(tmp)
        with open(tmp, "wb") as fh:
            fh.write(text.encode("utf-8"))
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
def load_persisted() -> dict:
    p = config_file()
    if not p.exists():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8-sig"))
    except ValueError as exc:  # JSON roto o bytes que no son UTF-8
        raise ConfigError(f"{p} esta danado ({exc}); no se toca") from exc
    if not isinstance(data, dict):
        raise ConfigError(f"{p} debe ser un objeto JSON")
    return data


def save_persisted(cfg: dict) -> Path:
    extra = set(cfg) - PERSISTENT_KEYS
    if "token" in extra:
        raise ConfigError("nube.json tiene un token de GitHub guardado y ya no se admite en disco: quitalo con "
                          "`python memori.py nube configurar --olvidar-token` (usa `gh auth login` o GITHUB_TOKEN)")
    if extra:
        raise ConfigError(f"Claves no permitidas en nube.json: {', '.join(sorted(extra))}")
    if cfg.get("key"):
        parse_key(cfg["key"])
    secure_write(config_file(), json.dumps(cfg, indent=2, ensure_ascii=False) + "\n")
    return config_file()


_GH_TOKEN: str | None = None  # resultado de `gh auth token` en este proceso (tambien si fallo)


def gh_cli_token() -> str:
    global _GH_TOKEN
    if _GH_TOKEN is None:
        try:
            r = subprocess.run(["gh", "auth", "token"], capture_output=True, text=True, timeout=5)
            _GH_TOKEN = r.stdout.strip() if r.returncode == 0 else ""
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
    if cfg["backend"] == "github" and not cfg.get("token") and use_gh:
        tok = gh_cli_token()
        if tok:
            cfg["token"] = tok
    return cfg


def is_configured() -> bool:
    return config_file().exists() or bool(os.environ.get("MEMORI_GH_REPO") or os.environ.get("MEMORI_R2_ENDPOINT"))


def require(cfg: dict, need_key: bool = True) -> dict:
    if cfg.get("backend") == "github":
        required = ["repo", "token"]
        hint = "python memori.py nube configurar --repo usuario/memori-vault (y `gh auth login` o GITHUB_TOKEN)"
    elif cfg.get("backend") == "s3":
        required = ["endpoint", "bucket", "access_key", "secret_key"]
        hint = "python memori.py nube configurar --backend s3 --endpoint ... --bucket ... --credenciales-s3"
    else:
        raise ConfigError(f"Backend desconocido: {cfg.get('backend')}")
    if need_key:
        required.append("key")
    missing = [k for k in required if not cfg.get(k)]
    if missing:
        raise ConfigError(f"Falta configurar la nube ({', '.join(missing)}). Ejecuta: {hint}")
    if need_key:
        parse_key(cfg["key"])
    for k in ("endpoint", "api_base", "upload_base"):
        if cfg.get(k) and not _https_or_local(cfg[k]):
            raise ConfigError(f"{k} debe usar https (las credenciales viajan en las cabeceras): {cfg[k]}")
    return cfg


def _https_or_local(url: str) -> bool:
    p = urllib.parse.urlparse(url)
    return p.scheme == "https" or (p.scheme == "http" and p.hostname in ("localhost", "127.0.0.1", "::1"))


def vault_id(cfg: dict) -> str:
    if cfg.get("backend") == "github":
        ident = f"github:{cfg.get('repo', '').strip().lower()}"
    else:
        ident = f"s3:{cfg.get('endpoint', '').rstrip('/').lower()}/{cfg.get('bucket', '').strip('/')}"
    return hashlib.sha256(ident.encode("utf-8")).hexdigest()[:16]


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
