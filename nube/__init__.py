"""Nube privada E2EE de memori (GitHub Releases o S3/R2). Ver sync.py para el modelo de datos."""
from .backends import AlreadyExists, BackendError, NotFound, OfflineError, backend_from_config
from .config import (ConfigError, config_file, describe_permissions, effective_config, generate_key_b64,
                     is_configured, load_persisted, parse_key, protect_path, require, save_persisted, vault_id)
from .cripto import IntegrityError, decrypt_legacy_v1, decrypt_v2, encrypt_v2
from .modelos import PROFILES
from .backends import aviso_r2
from .sincro import (CONFIG, CONFLICTO, ERROR, OK, PLAZO, SECRETOS, SIN_RED, history, liberar_cuarentena, load_state,
                     manifest_report, resolve, restore, sync, sync_worker)

__all__ = [
    "AlreadyExists", "BackendError", "NotFound", "OfflineError", "backend_from_config", "ConfigError",
    "config_file", "describe_permissions", "effective_config", "generate_key_b64", "is_configured",
    "load_persisted", "parse_key", "protect_path", "require", "save_persisted", "vault_id", "IntegrityError",
    "decrypt_legacy_v1", "decrypt_v2", "encrypt_v2", "PROFILES", "CONFIG", "CONFLICTO", "ERROR", "OK", "PLAZO",
    "SECRETOS", "SIN_RED", "history", "load_state", "manifest_report", "resolve", "restore", "sync", "sync_worker",
    "aviso_r2", "liberar_cuarentena",
]
