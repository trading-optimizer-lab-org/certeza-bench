"""`certeza nube`: copia cifrada E2EE de la memoria en tu boveda privada (usa la red)."""
from __future__ import annotations

import argparse
import getpass
import os
import sys
from pathlib import Path

from comandos import i18n, raiz

# Textos visibles de `nube`. Van aqui y no en comandos/i18n.py porque ese archivo queda fuera de este lote.
MENSAJES_NUBE_CLI = {
    "es": {
        "nube.cli.ayuda_comando": "Copia cifrada E2EE en tu boveda privada (red)",
        "nube.cli.ayuda_subaccion": "Con espejo: listar | anadir (o añadir) | quitar | sincronizar",
        "nube.cli.ayuda_objetivo": "Con espejo quitar: indice o nombre del espejo",
        "nube.cli.ayuda_proyecto": "Id remoto o nombre de un proyecto registrado",
        "nube.cli.ayuda_id": "Id remoto explicito (vincular, bajar, bootstrap, historial)",
        "nube.cli.ayuda_nuevo_id": "Con vincular: asigna un id nuevo",
        "nube.cli.ayuda_todos": "Con subir: todos los proyectos registrados",
        "nube.cli.ayuda_silencioso": "Modo hook: solo imprime lo relevante",
        "nube.cli.ayuda_plazo": "Segundos maximos de red antes de tocar archivos",
        "nube.cli.ayuda_consolidar": "Modo trabajador: espera N s sin ediciones",
        "nube.cli.ayuda_usar": "Con resolver",
        "nube.cli.ayuda_forzar": "Con restaurar o bajar-modelos: sobrescribe; con subir --todos: incluye proyectos con 'nube': false",
        "nube.cli.ayuda_tipo": "Con configurar o espejo anadir: tipo de destino",
        "nube.cli.ayuda_ruta": "Con --tipo carpeta: carpeta sincronizada o unidad (ruta absoluta)",
        "nube.cli.ayuda_client_id": "Con --tipo gdrive: id de cliente OAuth de escritorio",
        "nube.cli.ayuda_credenciales_gdrive": "Pide el client secret de Google sin eco",
        "nube.cli.ayuda_drive_modo": "appDataFolder (oculta, por defecto) o folder (carpeta visible en tu Drive)",
        "nube.cli.ayuda_drive_carpeta": "Con --tipo gdrive: nombre de la carpeta visible",
        "nube.cli.ayuda_drive_carpeta_id": "Con --tipo gdrive: id de una carpeta creada por certeza",
        "nube.cli.ayuda_sin_navegador": "Con --tipo gdrive: pegar el codigo a mano",
        "nube.cli.ayuda_nombre": "Con espejo anadir: nombre corto del espejo",
        "nube.cli.ayuda_clave_archivo": "Importa la clave E2EE desde un archivo",
        "nube.cli.ayuda_clave_stdin": "Lee la clave E2EE de la entrada estandar",
        "nube.cli.ayuda_credenciales_s3": "Pide las credenciales S3 sin eco",
        "nube.cli.ayuda_olvidar_token": "Quita un token guardado en nube.json",
        "nube.cli.falta_ruta": "Indica --ruta con la carpeta sincronizada (Google Drive para escritorio, OneDrive, Dropbox, NAS...)",
        "nube.cli.falta_client_id": "Indica --client-id con el id de cliente OAuth de escritorio (ver docs/nube-backends.md)",
        "nube.cli.permiso_gdrive": "No se completo el permiso de Google Drive: {exc}",
        "nube.cli.gdrive_autorizado": "[OK] Google Drive autorizado (el token se guarda con permisos privados y no se muestra).",
        "nube.cli.pide_access_key": "Access key S3/R2: ",
        "nube.cli.pide_secret_key": "Secret key S3/R2: ",
        "nube.cli.pide_client_secret": "Client secret de Google (Enter si no hay): ",
        "nube.cli.secreto_argumento": "[ERROR] Por seguridad ya no se aceptan secretos como argumento (--{opcion}). Usa --clave-archivo/--clave-stdin para la clave E2EE, --credenciales-s3 para S3 y `gh auth login` o GITHUB_TOKEN para GitHub.",
        "nube.cli.clave_generada": "[OK] Generada una clave E2EE AES-256 nueva. Guarda una copia segura de ~/.certeza/nube.json: sin esa clave no se puede descifrar la boveda.",
        "nube.cli.configuracion_guardada": "[OK] Configuracion ({tipo}) guardada con permisos privados en {ruta} ({permisos}). Los tokens de entorno no se guardan.",
        "nube.cli.cred_token_ok": "token disponible (entorno o gh)",
        "nube.cli.cred_token_falta": "FALTA token (gh auth login o GITHUB_TOKEN)",
        "nube.cli.cred_s3_ok": "credenciales disponibles",
        "nube.cli.cred_s3_falta": "FALTAN credenciales",
        "nube.cli.cred_gdrive_ok": "autorizado",
        "nube.cli.cred_gdrive_falta": "FALTA autorizar (nube configurar --tipo gdrive)",
        "nube.cli.cred_carpeta": "sin credenciales (carpeta local)",
        "nube.cli.falta": "FALTA",
        "nube.cli.faltan": "FALTAN",
        "nube.cli.disponibles": "disponibles",
        "nube.cli.token_disponible": "disponible (entorno o gh)",
        "nube.cli.token_aviso": " | AVISO: hay un token guardado en nube.json (quitalo con: nube configurar --olvidar-token)",
        "nube.cli.si": "si",
        "nube.cli.no": "no",
        "nube.cli.sin_configurar": "sin configurar",
        "nube.cli.principal": "Principal: {destino}",
        "nube.cli.espejos_vacio": "Sin espejos. Anade uno con: python certeza.py nube espejo anadir --tipo carpeta --ruta <carpeta>",
        "nube.cli.espejo_tipo_falta": "[ERROR] Indica --tipo github|s3|carpeta|gdrive",
        "nube.cli.espejo_sin_principal": "[ERROR] Configura antes el destino principal: python certeza.py nube configurar ...",
        "nube.cli.espejo_duplicado": "[ERROR] Ese destino ya esta configurado (como principal o como espejo)",
        "nube.cli.espejo_anadido": "[OK] Espejo {n} anadido: {destino}. Copia lo ya subido con: python certeza.py nube espejo sincronizar --todos",
        "nube.cli.espejo_no_existe": "[ERROR] No hay ningun espejo '{ref}'. Mira la lista con: python certeza.py nube espejo listar",
        "nube.cli.espejo_quitado": "[OK] Espejo quitado: {destino} (sus datos cifrados no se borran)",
        "nube.cli.espejo_uso": "[ERROR] Usa: nube espejo listar | anadir --tipo ... | quitar <indice-o-nombre> | sincronizar",
        "nube.cli.sin_espejos": "[ERROR] No hay espejos configurados (nube espejo anadir --tipo ...)",
        "nube.cli.sync_falta_id": "[ERROR] Indica --carpeta o --proyecto de un proyecto vinculado, --id o --todos",
        "nube.cli.espejo_sync_linea": "- {nombre} ({rid}): {total} objeto(s) cifrado(s) | copiados {copias}",
        "nube.cli.estado_cabecera": "=== NUBE E2EE (backend {backend}) ===",
        "nube.cli.json_existe": "existe",
        "nube.cli.json_no_creado": "no creado",
        "nube.cli.estado_json": "nube.json: {existencia} | permisos: {permisos}",
        "nube.cli.estado_espejo": "  espejo {n}: {destino} | {cred}",
        "nube.cli.estado_destino": "  destino: {destino} | {cred}",
        "nube.cli.estado_credenciales": "  credenciales   : {valor}",
        "nube.cli.estado_clave": "  clave E2EE: {valor}",
        "nube.cli.clave_aleatoria": "aleatoria de 32 bytes",
        "nube.cli.clave_frase": "frase de paso (scrypt; mas lenta, se recomienda la aleatoria)",
        "nube.cli.estado_proyecto": "  - {nombre} id={remoto} ok={ok} pendiente={pendiente} conflictos={conflictos}",
        "nube.cli.estado_cuarentena": " cuarentena={n}",
        "nube.cli.estado_error": " | ultimo error: {accion}: {mensaje}",
        "nube.cli.estado_cuarentena_detalle": "      cuarentena {rev} desde {fecha}: {motivo}",
        "nube.cli.estado_reintento": "      (se reintenta sola a las 24 h; ya: python certeza.py nube liberar-cuarentena --carpeta \"{ruta}\")",
        "nube.cli.rotar_clave_aviso": "[AVISO] La clave maestra ha cambiado y el kit anterior ya no abre la boveda. Imprime ya un kit nuevo (python certeza.py clave kit) y lleva la clave nueva a tus otros equipos (nube configurar --clave-archivo).",
        "nube.cli.proteger": "[{estado}] Permisos de {ruta}: {permisos}",
        "nube.cli.manifiesto_cabecera": "Se subirian {n} archivo(s) de datos (nunca mem.py ni scripts):",
        "nube.cli.vinculada": "[OK] {carpeta} vinculada al id remoto {rid}",
        "nube.cli.subir_falta_destino": "[ERROR] Indica --carpeta RUTA, --proyecto ID o, para subir todos, --todos.",
        "nube.cli.skip_nube_desactivada": "[SKIP] {nombre}: nube desactivada en .mem-config.json",
        "nube.cli.skip_air_gapped": "[SKIP] {nombre}: privacidad air-gapped, no sale nada a la red",
        "nube.cli.simulacion": "[SIMULACION] Se subirian {n} archivo(s) de {carpeta}; secretos: {secretos}",
        "nube.cli.restaurar_falta_revision": "[ERROR] Indica --revision ID (mira: nube historial)",
        "nube.cli.historial_falta": "[ERROR] Indica --carpeta de un proyecto vinculado o --id",
        "nube.cli.historial_cabecera": "Revisiones de {rid} ({n}):",
        "nube.cli.historial_linea": "  {marca} {rev}  padres: {padres}",
        "nube.cli.historial_legado": "Copias del formato antiguo (restaurables con --revision legado o el sello): {lista}",
        "nube.cli.subidos_modelos": "[OK] Subidos {n} archivo(s) de modelos verificados ({perfil}).",
        "nube.cli.modelos_bajados": "[OK] Modelos ({perfil}): {n} descargado(s) y verificados por hash.",
        "nube.cli.bootstrap_falta_id": "[ERROR] Indica --id (o --proyecto) del proyecto a bajar",
        "nube.cli.sin_proyecto": "No hay ningun proyecto registrado con id o nombre '{proyecto}'",
        "nube.cli.secreto_linea": "  [SECRETO] {s}",
        "nube.cli.llavero_boveda": "llavero de la boveda",
    },
    "en": {
        "nube.cli.ayuda_comando": "Encrypted E2EE copy in your private vault (network)",
        "nube.cli.ayuda_subaccion": "With espejo: listar | anadir | quitar | sincronizar",
        "nube.cli.ayuda_objetivo": "With espejo quitar: mirror number or name",
        "nube.cli.ayuda_proyecto": "Remote id or name of a registered project",
        "nube.cli.ayuda_id": "Explicit remote id (vincular, bajar, bootstrap, historial)",
        "nube.cli.ayuda_nuevo_id": "With vincular: assigns a new id",
        "nube.cli.ayuda_todos": "With subir: all registered projects",
        "nube.cli.ayuda_silencioso": "Hook mode: prints only what matters",
        "nube.cli.ayuda_plazo": "Maximum seconds of network before touching files",
        "nube.cli.ayuda_consolidar": "Worker mode: waits N s without edits",
        "nube.cli.ayuda_usar": "With resolver",
        "nube.cli.ayuda_forzar": "With restaurar or bajar-modelos: overwrites. With subir --todos: includes projects with 'nube': false",
        "nube.cli.ayuda_tipo": "With configurar or espejo anadir: target type",
        "nube.cli.ayuda_ruta": "With --tipo carpeta: synced folder or drive (absolute path)",
        "nube.cli.ayuda_client_id": "With --tipo gdrive: desktop OAuth client id",
        "nube.cli.ayuda_credenciales_gdrive": "Asks for the Google client secret without echo",
        "nube.cli.ayuda_drive_modo": "appDataFolder (hidden, default) or folder (visible folder in your Drive)",
        "nube.cli.ayuda_drive_carpeta": "With --tipo gdrive: name of the visible folder",
        "nube.cli.ayuda_drive_carpeta_id": "With --tipo gdrive: id of a folder created by certeza",
        "nube.cli.ayuda_sin_navegador": "With --tipo gdrive: paste the code by hand",
        "nube.cli.ayuda_nombre": "With espejo anadir: short name of the mirror",
        "nube.cli.ayuda_clave_archivo": "Imports the E2EE key from a file",
        "nube.cli.ayuda_clave_stdin": "Reads the E2EE key from standard input",
        "nube.cli.ayuda_credenciales_s3": "Asks for the S3 credentials without echo",
        "nube.cli.ayuda_olvidar_token": "Removes a token saved in nube.json",
        "nube.cli.falta_ruta": "Pass --ruta with the synced folder (Google Drive for desktop, OneDrive, Dropbox, NAS...)",
        "nube.cli.falta_client_id": "Pass --client-id with the desktop OAuth client id (see docs/nube-backends.md)",
        "nube.cli.permiso_gdrive": "Google Drive permission was not completed: {exc}",
        "nube.cli.gdrive_autorizado": "[OK] Google Drive authorized (the token is saved with private permissions and is not shown).",
        "nube.cli.pide_access_key": "S3/R2 access key: ",
        "nube.cli.pide_secret_key": "S3/R2 secret key: ",
        "nube.cli.pide_client_secret": "Google client secret (Enter if none): ",
        "nube.cli.secreto_argumento": "[ERROR] For security, secrets are no longer accepted as arguments (--{opcion}). Use --clave-archivo/--clave-stdin for the E2EE key, --credenciales-s3 for S3 and `gh auth login` or GITHUB_TOKEN for GitHub.",
        "nube.cli.clave_generada": "[OK] A new AES-256 E2EE key was generated. Keep a safe copy of ~/.certeza/nube.json: without that key the vault cannot be decrypted.",
        "nube.cli.configuracion_guardada": "[OK] Configuration ({tipo}) saved with private permissions in {ruta} ({permisos}). Environment tokens are not saved.",
        "nube.cli.cred_token_ok": "token available (environment or gh)",
        "nube.cli.cred_token_falta": "MISSING token (gh auth login or GITHUB_TOKEN)",
        "nube.cli.cred_s3_ok": "credentials available",
        "nube.cli.cred_s3_falta": "MISSING credentials",
        "nube.cli.cred_gdrive_ok": "authorized",
        "nube.cli.cred_gdrive_falta": "MISSING authorization (nube configurar --tipo gdrive)",
        "nube.cli.cred_carpeta": "no credentials (local folder)",
        "nube.cli.falta": "MISSING",
        "nube.cli.faltan": "MISSING",
        "nube.cli.disponibles": "available",
        "nube.cli.token_disponible": "available (environment or gh)",
        "nube.cli.token_aviso": " | AVISO: a token is saved in nube.json (remove it with: nube configurar --olvidar-token)",
        "nube.cli.si": "yes",
        "nube.cli.no": "no",
        "nube.cli.sin_configurar": "not configured",
        "nube.cli.principal": "Primary: {destino}",
        "nube.cli.espejos_vacio": "No mirrors. Add one with: python certeza.py nube espejo anadir --tipo carpeta --ruta <folder>",
        "nube.cli.espejo_tipo_falta": "[ERROR] Pass --tipo github|s3|carpeta|gdrive",
        "nube.cli.espejo_sin_principal": "[ERROR] Set up the primary target first: python certeza.py nube configurar ...",
        "nube.cli.espejo_duplicado": "[ERROR] That target is already set up (as primary or as a mirror)",
        "nube.cli.espejo_anadido": "[OK] Mirror {n} added: {destino}. Copy what is already uploaded with: python certeza.py nube espejo sincronizar --todos",
        "nube.cli.espejo_no_existe": "[ERROR] There is no mirror '{ref}'. See the list with: python certeza.py nube espejo listar",
        "nube.cli.espejo_quitado": "[OK] Mirror removed: {destino} (its encrypted data is not deleted)",
        "nube.cli.espejo_uso": "[ERROR] Use: nube espejo listar | anadir --tipo ... | quitar <index-or-name> | sincronizar",
        "nube.cli.sin_espejos": "[ERROR] No mirrors configured (nube espejo anadir --tipo ...)",
        "nube.cli.sync_falta_id": "[ERROR] Pass --carpeta or --proyecto of a linked project, --id or --todos",
        "nube.cli.espejo_sync_linea": "- {nombre} ({rid}): {total} encrypted object(s) | copied {copias}",
        "nube.cli.estado_cabecera": "=== E2EE CLOUD (backend {backend}) ===",
        "nube.cli.json_existe": "exists",
        "nube.cli.json_no_creado": "not created",
        "nube.cli.estado_json": "nube.json: {existencia} | permissions: {permisos}",
        "nube.cli.estado_espejo": "  mirror {n}: {destino} | {cred}",
        "nube.cli.estado_destino": "  target: {destino} | {cred}",
        "nube.cli.estado_credenciales": "  credentials    : {valor}",
        "nube.cli.estado_clave": "  E2EE key: {valor}",
        "nube.cli.clave_aleatoria": "random, 32 bytes",
        "nube.cli.clave_frase": "passphrase (scrypt; slower, the random key is recommended)",
        "nube.cli.estado_proyecto": "  - {nombre} id={remoto} ok={ok} pending={pendiente} conflicts={conflictos}",
        "nube.cli.estado_cuarentena": " quarantine={n}",
        "nube.cli.estado_error": " | last error: {accion}: {mensaje}",
        "nube.cli.estado_cuarentena_detalle": "      quarantine {rev} since {fecha}: {motivo}",
        "nube.cli.estado_reintento": "      (retried automatically after 24 h; now: python certeza.py nube liberar-cuarentena --carpeta \"{ruta}\")",
        "nube.cli.rotar_clave_aviso": "[AVISO] The master key has changed and the previous kit can no longer open the vault. Print a new kit now (python certeza.py clave kit) and take the new key to your other machines (nube configurar --clave-archivo).",
        "nube.cli.proteger": "[{estado}] Permissions of {ruta}: {permisos}",
        "nube.cli.manifiesto_cabecera": "Would upload {n} data file(s) (never mem.py or scripts):",
        "nube.cli.vinculada": "[OK] {carpeta} linked to remote id {rid}",
        "nube.cli.subir_falta_destino": "[ERROR] Pass --carpeta PATH, --proyecto ID or, to upload all, --todos.",
        "nube.cli.skip_nube_desactivada": "[SKIP] {nombre}: sync disabled in .mem-config.json",
        "nube.cli.skip_air_gapped": "[SKIP] {nombre}: air-gapped privacy, nothing leaves the network",
        "nube.cli.simulacion": "[SIMULACION] Would upload {n} file(s) from {carpeta}; secrets: {secretos}",
        "nube.cli.restaurar_falta_revision": "[ERROR] Pass --revision ID (see: nube historial)",
        "nube.cli.historial_falta": "[ERROR] Pass --carpeta of a linked project or --id",
        "nube.cli.historial_cabecera": "Revisions of {rid} ({n}):",
        "nube.cli.historial_linea": "  {marca} {rev}  parents: {padres}",
        "nube.cli.historial_legado": "Copies in the old format (restorable with --revision legado or the seal): {lista}",
        "nube.cli.subidos_modelos": "[OK] Uploaded {n} verified model file(s) ({perfil}).",
        "nube.cli.modelos_bajados": "[OK] Models ({perfil}): {n} downloaded and verified by hash.",
        "nube.cli.bootstrap_falta_id": "[ERROR] Pass --id (or --proyecto) of the project to download",
        "nube.cli.sin_proyecto": "No registered project has the id or name '{proyecto}'",
        "nube.cli.secreto_linea": "  [SECRETO] {s}",
        "nube.cli.llavero_boveda": "vault keyring",
    },
}
for _lang, _msgs in MENSAJES_NUBE_CLI.items():
    i18n.MENSAJES.setdefault(_lang, {}).update(_msgs)


def registrar(sub) -> None:
    p = sub.add_parser("nube", help=i18n.t("nube.cli.ayuda_comando"))
    p.add_argument("accion", choices=["estado", "configurar", "proteger", "vincular", "manifiesto", "subir", "sync",
                                        "bajar", "resolver", "liberar-cuarentena", "historial", "restaurar",
                                        "subir-modelos",
                                        "bajar-modelos", "bootstrap", "espejo", "migrar", "rotar-clave"])
    p.add_argument("subaccion", nargs="?", default="",
                     help=i18n.t("nube.cli.ayuda_subaccion"))
    p.add_argument("objetivo", nargs="?", default="", help=i18n.t("nube.cli.ayuda_objetivo"))
    p.add_argument("--carpeta", default="")
    p.add_argument("--proyecto", default="", help=i18n.t("nube.cli.ayuda_proyecto"))
    p.add_argument("--id", default="", help=i18n.t("nube.cli.ayuda_id"))
    p.add_argument("--nuevo-id", action="store_true", help=i18n.t("nube.cli.ayuda_nuevo_id"))
    p.add_argument("--todos", action="store_true", help=i18n.t("nube.cli.ayuda_todos"))
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--direccion", choices=["auto", "pull", "push"], default="auto")
    p.add_argument("--silencioso", action="store_true", help=i18n.t("nube.cli.ayuda_silencioso"))
    p.add_argument("--plazo", type=float, default=0.0, help=i18n.t("nube.cli.ayuda_plazo"))
    p.add_argument("--consolidar", type=float, default=0.0, help=i18n.t("nube.cli.ayuda_consolidar"))
    p.add_argument("--usar", choices=["local", "remoto"], default="local", help=i18n.t("nube.cli.ayuda_usar"))
    p.add_argument("--revision", default="")
    p.add_argument("--snapshot", default="", help=argparse.SUPPRESS)
    p.add_argument("--perfil", choices=["completo", "ligero", "jina-nc"], default="completo")
    p.add_argument("--forzar", action="store_true",
                     help=i18n.t("nube.cli.ayuda_forzar"))
    p.add_argument("--backend", choices=["github", "s3", "carpeta", "gdrive"], default="", help=argparse.SUPPRESS)
    p.add_argument("--tipo", choices=["github", "s3", "carpeta", "gdrive"], default="",
                     help=i18n.t("nube.cli.ayuda_tipo"))
    p.add_argument("--ruta", default="", help=i18n.t("nube.cli.ayuda_ruta"))
    p.add_argument("--client-id", default="", help=i18n.t("nube.cli.ayuda_client_id"))
    p.add_argument("--credenciales-gdrive", action="store_true", help=i18n.t("nube.cli.ayuda_credenciales_gdrive"))
    p.add_argument("--drive-modo", choices=["appDataFolder", "folder"], default="",
                     help=i18n.t("nube.cli.ayuda_drive_modo"))
    p.add_argument("--drive-carpeta", default="", help=i18n.t("nube.cli.ayuda_drive_carpeta"))
    p.add_argument("--drive-carpeta-id", default="", help=i18n.t("nube.cli.ayuda_drive_carpeta_id"))
    p.add_argument("--sin-navegador", action="store_true", help=i18n.t("nube.cli.ayuda_sin_navegador"))
    p.add_argument("--nombre", default="", help=i18n.t("nube.cli.ayuda_nombre"))
    p.add_argument("--repo", default="")
    p.add_argument("--endpoint", default="")
    p.add_argument("--bucket", default="")
    p.add_argument("--region", default="")
    p.add_argument("--clave-archivo", default="", help=i18n.t("nube.cli.ayuda_clave_archivo"))
    p.add_argument("--clave-stdin", action="store_true", help=i18n.t("nube.cli.ayuda_clave_stdin"))
    p.add_argument("--credenciales-s3", action="store_true", help=i18n.t("nube.cli.ayuda_credenciales_s3"))
    p.add_argument("--olvidar-token", action="store_true", help=i18n.t("nube.cli.ayuda_olvidar_token"))
    p.add_argument("--permitir-visibilidad-desconocida", action="store_true")
    for viejo in ("--token", "--key", "--access-key", "--secret-key"):
        p.add_argument(viejo, default="", help=argparse.SUPPRESS)


def ejecutar(args) -> None:
    raiz().cmd_nube(args)


SILENCIABLES = {"al_dia", "subido", "pendiente_subida", "deshabilitado", "sin_configurar", "ocupado", "sin_conflictos"}


def _imprimir_res(res: dict, silencioso: bool) -> None:
    # Un resultado "tranquilo" con avisos (subida retenida, revision apartada...) si se muestra.
    c = raiz()
    if silencioso and res["accion"] in c.SILENCIABLES and not res.get("avisos"):
        return
    if silencioso and res["accion"] == "sin_red":
        return
    etiqueta = "[SYNC]" if res["codigo"] == 0 and not res.get("avisos") else "[AVISO SYNC]"
    print(f"{etiqueta} {res['mensaje'] or res['accion']}")
    for extra in ("aviso_estado", "recuperado"):
        if res.get(extra):
            print(f"  ({res[extra]})")


def _carpeta_de(args, obligatoria: bool = True) -> Path | None:
    c = raiz()
    if args.carpeta:
        return Path(args.carpeta).resolve()
    if args.proyecto:
        p = c.registro.buscar_proyecto(args.proyecto)
        if p is None:
            raise SystemExit(i18n.t("nube.cli.sin_proyecto", proyecto=args.proyecto))
        return Path(p["ruta"]).resolve()
    if obligatoria:
        return Path.cwd().resolve()
    return None


def _destino_desde_args(nb, args, d: dict, tipo: str) -> str:
    """Rellena `d` con los datos del destino `tipo` sacados de los argumentos. Devuelve un error o ''."""
    from nube import gdrive_auth

    d["backend"] = tipo
    for k in ("repo", "endpoint", "bucket", "region"):
        if getattr(args, k):
            d[k] = getattr(args, k).strip()
    if tipo == "carpeta":
        ruta = args.ruta or d.get("ruta", "")
        if not ruta:
            return i18n.t("nube.cli.falta_ruta")
        d["ruta"] = str(Path(os.path.expandvars(os.path.expanduser(ruta))).resolve())
        Path(d["ruta"]).mkdir(parents=True, exist_ok=True)
    if tipo == "s3" and args.credenciales_s3:
        d["access_key"] = getpass.getpass(i18n.t("nube.cli.pide_access_key")).strip()
        d["secret_key"] = getpass.getpass(i18n.t("nube.cli.pide_secret_key")).strip()
    if tipo == "gdrive":
        if args.client_id:
            d["client_id"] = args.client_id.strip()
        if not d.get("client_id"):
            return i18n.t("nube.cli.falta_client_id")
        if args.credenciales_gdrive:
            d["client_secret"] = getpass.getpass(i18n.t("nube.cli.pide_client_secret")).strip()
        if not d.get("client_secret"):
            d.pop("client_secret", None)
        if args.drive_carpeta or args.drive_carpeta_id:
            d["root_mode"] = "folder"
        elif args.drive_modo:
            d["root_mode"] = args.drive_modo
        d.setdefault("root_mode", "appDataFolder")
        if args.drive_carpeta:
            d["folder_name"] = args.drive_carpeta.strip()
        if args.drive_carpeta_id:
            d["folder_id"] = args.drive_carpeta_id.strip()
        try:
            alta = gdrive_auth.alta_interactiva(d["client_id"], d.get("client_secret", ""), d["root_mode"],
                                                abrir_navegador=not args.sin_navegador)
        except nb.BackendError as exc:
            return i18n.t("nube.cli.permiso_gdrive", exc=exc)
        d["refresh_token"] = alta["refresh_token"]
        if alta.get("cuenta_drive"):
            d["cuenta_drive"] = alta["cuenta_drive"]
        print(i18n.t("nube.cli.gdrive_autorizado"))
    return ""


def _nube_configurar(nb, args) -> int:
    c = raiz()
    for viejo in ("token", "key", "access_key", "secret_key"):
        if getattr(args, viejo):
            print(i18n.t("nube.cli.secreto_argumento", opcion=viejo.replace('_', '-')))
            return nb.CONFIG
    try:
        cfg = nb.load_persisted()
    except nb.ConfigError as exc:
        print(f"[ERROR] {exc}")
        return nb.CONFIG
    tipo = args.tipo or args.backend
    if not tipo and args.repo:
        tipo = "github"
    elif not tipo and args.endpoint:
        tipo = "s3"
    elif not tipo and args.ruta:
        tipo = "carpeta"
    elif not tipo and args.client_id:
        tipo = "gdrive"
    if tipo:
        error = c._destino_desde_args(nb, args, cfg, tipo)
        if error:
            print(f"[ERROR] {error}")
            return nb.CONFIG
    elif args.credenciales_s3:
        cfg["access_key"] = getpass.getpass(i18n.t("nube.cli.pide_access_key")).strip()
        cfg["secret_key"] = getpass.getpass(i18n.t("nube.cli.pide_secret_key")).strip()
    if args.olvidar_token:
        cfg.pop("token", None)
    if args.permitir_visibilidad_desconocida:
        cfg["permitir_visibilidad_desconocida"] = True
    if args.clave_archivo:
        cfg["key"] = Path(args.clave_archivo).read_text(encoding="utf-8").strip()
    elif args.clave_stdin:
        cfg["key"] = sys.stdin.readline().strip()
    nueva = False
    if not cfg.get("key"):
        cfg["key"] = nb.generate_key_b64()
        nueva = True
    try:
        nb.parse_key(cfg["key"])
        path = nb.save_persisted(cfg)
    except nb.ConfigError as exc:
        print(f"[ERROR] {exc}")
        return nb.CONFIG
    if nueva:
        print(i18n.t("nube.cli.clave_generada"))
    print(i18n.t("nube.cli.configuracion_guardada", tipo=cfg.get('backend', 'github'), ruta=path,
                 permisos=nb.describe_permissions(path)))
    return nb.OK


def _credenciales_ok(d: dict) -> str:
    tipo = d.get("backend", "github")
    if tipo == "github":
        return i18n.t("nube.cli.cred_token_ok") if d.get("token") else i18n.t("nube.cli.cred_token_falta")
    if tipo == "s3":
        return i18n.t("nube.cli.cred_s3_ok") if d.get("access_key") and d.get("secret_key") else i18n.t("nube.cli.cred_s3_falta")
    if tipo == "gdrive":
        return i18n.t("nube.cli.cred_gdrive_ok") if d.get("refresh_token") else i18n.t("nube.cli.cred_gdrive_falta")
    return i18n.t("nube.cli.cred_carpeta")


def _nube_espejo(nb, args) -> int:
    c = raiz()
    try:
        cfg = nb.load_persisted()
    except nb.ConfigError as exc:
        print(f"[ERROR] {exc}")
        return nb.CONFIG
    espejos = list(cfg.get("espejos") or [])
    sub_ = (args.subaccion or "listar").lower().replace("ñ", "n")
    if sub_ == "listar":
        efectivos = nb.effective_config(use_gh=True).get("espejos") or []
        print(i18n.t("nube.cli.principal",
                     destino=nb.describir_destino(cfg) if cfg else i18n.t("nube.cli.sin_configurar")))
        if not espejos:
            print(i18n.t("nube.cli.espejos_vacio"))
        for i, e in enumerate(espejos):
            ef = efectivos[i] if i < len(efectivos) else e
            print(f"  {i + 1}. {e.get('nombre') or '-':16s} {nb.describir_destino(e)} | {c._credenciales_ok(ef)}")
        return nb.OK
    if sub_ == "anadir":
        tipo = args.tipo or args.backend
        if not tipo:
            print(i18n.t("nube.cli.espejo_tipo_falta"))
            return nb.CONFIG
        if not cfg:
            print(i18n.t("nube.cli.espejo_sin_principal"))
            return nb.CONFIG
        e: dict = {}
        error = c._destino_desde_args(nb, args, e, tipo)
        if error:
            print(f"[ERROR] {error}")
            return nb.CONFIG
        if args.nombre:
            e["nombre"] = args.nombre.strip()
        ident = nb.ident_destino(e)
        if ident == nb.ident_destino(cfg) or any(nb.ident_destino(x) == ident for x in espejos):
            print(i18n.t("nube.cli.espejo_duplicado"))
            return nb.CONFIG
        cfg["espejos"] = espejos + [e]
        try:
            nb.save_persisted(cfg)
        except nb.ConfigError as exc:
            print(f"[ERROR] {exc}")
            return nb.CONFIG
        print(i18n.t("nube.cli.espejo_anadido", n=len(cfg['espejos']), destino=nb.describir_destino(e)))
        return nb.OK
    if sub_ == "quitar":
        ref = (args.objetivo or "").strip()
        idx = next((i for i, e in enumerate(espejos) if ref and ref == e.get("nombre")), None)
        if idx is None and ref.isdigit() and 1 <= int(ref) <= len(espejos):
            idx = int(ref) - 1
        if idx is None:
            print(i18n.t("nube.cli.espejo_no_existe", ref=ref))
            return nb.CONFIG
        quitado = espejos.pop(idx)
        cfg["espejos"] = espejos
        nb.save_persisted(cfg)
        print(i18n.t("nube.cli.espejo_quitado", destino=nb.describir_destino(quitado)))
        return nb.OK
    if sub_ == "sincronizar":
        return c._nube_espejo_sincronizar(nb, args)
    print(i18n.t("nube.cli.espejo_uso"))
    return nb.CONFIG


def _nube_espejo_sincronizar(nb, args) -> int:
    c = raiz()
    try:
        cfg = nb.require(nb.effective_config(), need_key=False)
    except nb.ConfigError as exc:
        print(f"[ERROR] {exc}")
        return nb.CONFIG
    if not cfg.get("espejos"):
        for a in cfg.get("avisos_espejos") or []:
            print(f"[AVISO] {a}")
        print(i18n.t("nube.cli.sin_espejos"))
        return nb.CONFIG
    if args.todos:
        from nube import sincro

        rids = [(p["nombre"], p["remote_id"]) for p in c.registro.cargar_proyectos() if p.get("remote_id")]
        rids.append((i18n.t("nube.cli.llavero_boveda"), sincro.LLAVERO_RID))  # sin el, el espejo no abre lo MEM3
    else:
        carpeta = c._carpeta_de(args, obligatoria=False)
        rid = args.id or (c.registro.remote_id_de(carpeta) if carpeta else "")
        if not rid:
            print(i18n.t("nube.cli.sync_falta_id"))
            return nb.CONFIG
        rids = [(carpeta.name if carpeta else rid, rid)]
    backend = nb.backend_from_config(cfg)
    peor = nb.OK
    try:
        for a in backend.avisos:
            print(f"[AVISO] {a}")
        for nombre, rid in rids:
            rep = backend.reconciliar(rid, permitir_desconocida=cfg.get("permitir_visibilidad_desconocida") is True)
            copias = ", ".join(f"{k}: +{v}" for k, v in rep["copiados"].items())
            print(i18n.t("nube.cli.espejo_sync_linea", nombre=nombre, rid=rid, total=rep['total'],
                         copias=copias or '-'))
            for destino, err in rep["errores"].items():
                print(f"    [AVISO] {destino}: {err}")
                peor = nb.ERROR
    finally:
        backend.close()
    return peor


def _nube_estado(nb, args) -> int:
    c = raiz()
    try:
        persisted = nb.load_persisted()
        cfg = nb.effective_config(use_gh=True)
    except nb.ConfigError as exc:
        print(f"[ERROR] {exc}")
        return nb.CONFIG
    print(i18n.t("nube.cli.estado_cabecera", backend=cfg.get('backend')))
    path = nb.config_file()
    existencia = i18n.t("nube.cli.json_existe") if path.exists() else i18n.t("nube.cli.json_no_creado")
    print(i18n.t("nube.cli.estado_json", existencia=existencia, permisos=nb.describe_permissions(path)))
    for i, e in enumerate(cfg.get("espejos") or []):
        print(i18n.t("nube.cli.estado_espejo", n=i + 1, destino=nb.describir_destino(e), cred=c._credenciales_ok(e)))
    if cfg.get("backend") in ("carpeta", "gdrive"):
        print(i18n.t("nube.cli.estado_destino", destino=nb.describir_destino(cfg), cred=c._credenciales_ok(cfg)))
    elif cfg.get("backend") == "github":
        print(f"  repo  : {cfg.get('repo') or i18n.t('nube.cli.falta')}")
        print(f"  token : {i18n.t('nube.cli.token_disponible') if cfg.get('token') else i18n.t('nube.cli.falta')}"
              + (i18n.t("nube.cli.token_aviso") if persisted.get("token") else ""))
    else:
        print(f"  endpoint/bucket: {cfg.get('endpoint') or i18n.t('nube.cli.falta')} / "
              f"{cfg.get('bucket') or i18n.t('nube.cli.falta')}")
        print(i18n.t("nube.cli.estado_credenciales",
                     valor=i18n.t("nube.cli.disponibles") if cfg.get('access_key') and cfg.get('secret_key')
                     else i18n.t("nube.cli.faltan")))
        if nb.aviso_r2(cfg.get("endpoint", "")):
            print(f"  AVISO: {nb.aviso_r2(cfg.get('endpoint', ''))}")
    try:
        kind = nb.parse_key(cfg.get("key", ""))[0]
        print(i18n.t("nube.cli.estado_clave",
                     valor=i18n.t("nube.cli.clave_aleatoria") if kind == 'raw' else i18n.t("nube.cli.clave_frase")))
    except nb.ConfigError as exc:
        print(i18n.t("nube.cli.estado_clave", valor=exc))
    m = c.motor()
    for p in c.registro.cargar_proyectos():
        ruta = Path(p["ruta"])
        if not (ruta / "memoria").exists():
            continue
        st = m._read_sync_state(ruta)
        pend = m.cloud_pending_path(ruta).exists()
        err = st.get("ultimo_error") or {}
        q = st.get("cuarentena") or {}
        linea = i18n.t("nube.cli.estado_proyecto", nombre=f"{p['nombre']:22s}",
                       remoto=f"{p.get('remote_id') or '-':28s}", ok=st.get('ultimo_ok') or '-',
                       pendiente=i18n.t("nube.cli.si" if pend else "nube.cli.no"),
                       conflictos=len(st.get('conflictos') or []))
        print(linea
              + (i18n.t("nube.cli.estado_cuarentena", n=len(q)) if q else "")
              + (i18n.t("nube.cli.estado_error", accion=err.get('accion'), mensaje=str(err.get('mensaje'))[:80])
                 if err else ""))
        for rev in sorted(q):
            info = q[rev] if isinstance(q, dict) and isinstance(q[rev], dict) else {}
            print(i18n.t("nube.cli.estado_cuarentena_detalle", rev=rev, fecha=info.get('fecha') or '?',
                         motivo=str(info.get('motivo') or '?')[:100]))
        if q:
            print(i18n.t("nube.cli.estado_reintento", ruta=ruta))
    return nb.OK


def _nube_llavero(args) -> int:
    """`nube migrar` (MEM2 -> MEM3) y `nube rotar-clave`. Los proyectos air-gapped no se tocan."""
    from nube import sincro

    c = raiz()
    m = c.motor()
    rids = [p["remote_id"] for p in c.registro.cargar_proyectos()
            if p.get("remote_id") and p.get("ruta") and Path(p["ruta"]).exists()
            and m.politica_modo_proyecto(Path(p["ruta"]))[0] != "air-gapped"]
    res = (sincro.rotar_clave if args.accion == "rotar-clave" else sincro.migrar)(rids)
    c._imprimir_res(res, False)
    if args.accion == "rotar-clave" and res["codigo"] == 0:
        print(i18n.t("nube.cli.rotar_clave_aviso"))
    return res["codigo"]


def cmd_nube(args) -> None:
    c = raiz()
    import nube as nb
    from nube import modelos

    if args.accion == "configurar":
        sys.exit(c._nube_configurar(nb, args))
    if args.accion == "estado":
        sys.exit(c._nube_estado(nb, args))
    if args.accion == "espejo":
        sys.exit(c._nube_espejo(nb, args))
    if args.accion == "proteger":
        ok = all(nb.protect_path(p) for p in (nb.config_file().parent, nb.config_file()) if p.exists())
        print(i18n.t("nube.cli.proteger", estado='OK' if ok else 'ERROR', ruta=nb.config_file(),
                     permisos=nb.describe_permissions(nb.config_file())))
        sys.exit(0 if ok else 1)
    if args.accion == "manifiesto":
        rep = nb.manifest_report(c._carpeta_de(args))
        print(i18n.t("nube.cli.manifiesto_cabecera", n=len(rep['archivos'])))
        for a in rep["archivos"]:
            print(f"  {a}")
        for p in rep["problemas"]:
            print(f"  [!] {p}")
        for s in rep["secretos"]:
            print(i18n.t("nube.cli.secreto_linea", s=s))
        sys.exit(nb.SECRETOS if rep["secretos"] else 0)
    if args.accion == "vincular":
        carpeta = c._carpeta_de(args)
        try:
            rid = c.registro.asignar_remote_id(carpeta, preferido=args.id, nuevo=args.nuevo_id)
        except c.registro.RegistroError as exc:
            print(f"[ERROR] {exc}")
            sys.exit(nb.CONFIG)
        print(i18n.t("nube.cli.vinculada", carpeta=carpeta, rid=rid))
        return
    if args.accion in ("subir", "sync"):
        if args.silencioso and (os.environ.get("MEM_NO_AUTO_SYNC") == "1" or not nb.is_configured()):
            return
        if args.accion == "subir" and not (args.todos or args.carpeta or args.proyecto):
            print(i18n.t("nube.cli.subir_falta_destino"))
            sys.exit(nb.CONFIG)
        if args.accion == "subir" and args.todos:
            peor = 0
            m = c.motor()
            for p in c.registro.cargar_proyectos():
                ruta = Path(p["ruta"])
                if (ruta / "memoria").exists():
                    if m.load_config(ruta).get("nube") is False and not args.forzar:
                        print(i18n.t("nube.cli.skip_nube_desactivada", nombre=p['nombre']))
                        continue
                    if m.politica_modo_proyecto(ruta)[0] == "air-gapped":
                        print(i18n.t("nube.cli.skip_air_gapped", nombre=p['nombre']))
                        continue
                    try:
                        res = nb.sync(ruta, "push")
                    except m.politica_ErrorRed as exc:
                        print(f"[SKIP] {p['nombre']}: {exc}")
                        continue
                    print(f"- {p['nombre']}: ", end="")
                    c._imprimir_res(res, False)
                    peor = max(peor, res["codigo"])
            sys.exit(peor)
        carpeta = c._carpeta_de(args)
        if c.motor().load_config(carpeta).get("nube") is False and not args.forzar:
            if not args.silencioso:
                print(i18n.t("nube.cli.skip_nube_desactivada", nombre=carpeta.name))
            return
        if args.dry_run:
            rep = nb.manifest_report(carpeta)
            print(i18n.t("nube.cli.simulacion", n=len(rep['archivos']), carpeta=carpeta, secretos=len(rep['secretos'])))
            return
        if args.consolidar:
            res = nb.sync_worker(carpeta, consolidar=args.consolidar)
        else:
            direction = "push" if args.accion == "subir" else args.direccion
            res = nb.sync(carpeta, "push" if direction == "auto" else direction, plazo=args.plazo or None)
        c._imprimir_res(res, args.silencioso)
        sys.exit(0 if args.silencioso else res["codigo"])
    if args.accion == "bajar":
        carpeta = Path(args.carpeta).resolve() if args.carpeta else Path.cwd().resolve()
        rid = args.id or args.proyecto
        if rid:
            (carpeta / "memoria").mkdir(parents=True, exist_ok=True)
            try:
                c.registro.asignar_remote_id(carpeta, preferido=rid)
            except c.registro.RegistroError as exc:
                print(f"[ERROR] {exc}")
                sys.exit(nb.CONFIG)
        res = nb.sync(carpeta, "pull")
        c._asegurar_motor(carpeta)
        c._imprimir_res(res, False)
        sys.exit(res["codigo"])
    if args.accion == "liberar-cuarentena":
        res = nb.liberar_cuarentena(c._carpeta_de(args))
        c._imprimir_res(res, False)
        sys.exit(res["codigo"])
    if args.accion == "resolver":
        res = nb.resolve(c._carpeta_de(args), args.usar)
        c._imprimir_res(res, False)
        sys.exit(res["codigo"])
    if args.accion in ("migrar", "rotar-clave"):
        sys.exit(_nube_llavero(args))
    if args.accion == "restaurar":
        ref = args.revision or args.snapshot
        if not ref:
            print(i18n.t("nube.cli.restaurar_falta_revision"))
            sys.exit(nb.CONFIG)
        res = nb.restore(c._carpeta_de(args), ref, forzar=args.forzar)
        c._imprimir_res(res, False)
        sys.exit(res["codigo"])
    cfg = nb.require(nb.effective_config(), need_key=args.accion in ("historial", "bootstrap"))
    backend = nb.backend_from_config(cfg)
    try:
        if args.accion == "historial":
            carpeta = c._carpeta_de(args, obligatoria=False)
            rid = args.id or (c.registro.remote_id_de(carpeta) if carpeta else "")
            if not rid:
                print(i18n.t("nube.cli.historial_falta"))
                sys.exit(nb.CONFIG)
            h = nb.history(backend, rid)
            print(i18n.t("nube.cli.historial_cabecera", rid=rid, n=len(h['revisiones'])))
            for r in h["revisiones"]:
                print(i18n.t("nube.cli.historial_linea", marca='*' if r['cabeza'] else ' ', rev=r['rev'],
                             padres=', '.join(r['padres']) or '-'))
            if h["legado"]:
                print(i18n.t("nube.cli.historial_legado", lista=", ".join(h["legado"])))
        elif args.accion == "subir-modelos":
            up = modelos.push_models(backend, modelos.PROFILES[args.perfil])
            print(i18n.t("nube.cli.subidos_modelos", n=len(up), perfil=args.perfil))
        elif args.accion in ("bajar-modelos", "bootstrap"):
            dl = modelos.pull_models(backend, modelos.PROFILES[args.perfil], force=args.forzar)
            print(i18n.t("nube.cli.modelos_bajados", perfil=args.perfil, n=len(dl)))
            if args.accion == "bootstrap":
                if not (args.id or args.proyecto):
                    print(i18n.t("nube.cli.bootstrap_falta_id"))
                    sys.exit(nb.CONFIG)
                carpeta = Path(args.carpeta or ".").resolve()
                (carpeta / "memoria").mkdir(parents=True, exist_ok=True)
                c.registro.asignar_remote_id(carpeta, preferido=args.id or args.proyecto)
                res = nb.sync(carpeta, "pull", backend=backend, cfg=cfg)
                c._asegurar_motor(carpeta)
                c._imprimir_res(res, False)
                sys.exit(res["codigo"])
    finally:
        backend.close()
