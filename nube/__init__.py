"""Nube privada E2EE de certeza (GitHub Releases, S3/R2, carpeta sincronizada, Google Drive y espejos). Ver sync.py para el modelo de datos."""
from . import mensajes  # noqa: F401
from .backends import (AlreadyExists, BackendError, FolderBackend, GoogleDriveBackend, MirrorBackend, NotFound,
                       OfflineError, backend_from_config)
from .config import (ConfigError, config_file, describe_permissions, describir_destino, effective_config,
                     generate_key_b64, ident_destino, is_configured, load_persisted, parse_key, protect_path, require,
                     save_persisted, vault_id)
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
    "aviso_r2", "liberar_cuarentena", "FolderBackend", "GoogleDriveBackend", "MirrorBackend", "describir_destino",
    "ident_destino",
]
