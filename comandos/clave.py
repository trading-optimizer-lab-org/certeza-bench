"""`certeza clave`: kit de recuperacion (24 palabras), reparto Shamir k-de-n y restauracion.

Regla de seguridad: la clave maestra, las 24 palabras y las partes nunca salen por la salida estandar
ni por la de errores, tampoco con --json. Siempre van a archivos privados (0600 en Unix; en Windows,
solo el usuario actual) y se leen de archivos o con `getpass`. Por pantalla solo sale la ruta y una
huella corta de la clave para comprobar que es la misma.
"""
from __future__ import annotations

import datetime
import getpass
import hashlib
import json
import os
import re
import secrets
import sys
from pathlib import Path

from comandos import i18n
from comandos.i18n import t

MENSAJES_CLAVE = {
    "es": {
        "clave.ayuda": "Kit de recuperacion de la clave maestra (24 palabras) y reparto en partes k-de-n",
        "clave.ayuda.kit": "Escribe el kit de 24 palabras en un archivo privado",
        "clave.ayuda.repartir": "Reparte la clave en n partes; cualesquiera k la recuperan (por defecto, 2 de 3)",
        "clave.ayuda.restaurar": "Recupera la clave desde las 24 palabras o desde k partes",
        "clave.ayuda.salida": "Archivo de destino",
        "clave.ayuda.dir": "Carpeta donde se escribe un archivo por parte",
        "clave.ayuda.clave_archivo": "Toma la clave de este archivo en vez de la configurada en la nube",
        "clave.ayuda.forzar": "Sobrescribe archivos existentes o una clave distinta ya configurada",
        "clave.ayuda.palabras": "Archivo con las 24 palabras (el kit sirve tal cual)",
        "clave.ayuda.partes": "Archivos de las partes, uno por parte",
        "clave.ayuda.aplicar": "Ademas, guarda la clave recuperada en la configuracion de la nube",
        "clave.ayuda.k": "Partes necesarias para recuperar la clave",
        "clave.ayuda.n": "Partes que se crean",
        "clave.sin_clave": "No hay clave de la nube configurada. Configurala con: certeza nube configurar",
        "clave.frase": "La clave configurada es una frase de paso y no una clave de 32 bytes: el kit y el reparto "
                       "solo codifican claves de 32 bytes. Guarda la frase en un lugar seguro.",
        "clave.existe": "{ruta} ya existe. Usa --forzar para sobrescribirlo.",
        "clave.sin_proteger": "No se pudo dejar {ruta} privado; no se escribe nada.",
        "clave.kit_ok": "Kit de recuperacion escrito en {ruta} (huella de la clave: {huella}).",
        "clave.kit_consejo": "Imprimelo o copialo a un sitio sin conexion y borra el archivo despues. "
                             "Quien tenga esas palabras puede leer tu memoria en la nube.",
        "clave.repartir_ok": "{n} partes escritas en {dir} (hacen falta {k}; huella de la clave: {huella}).",
        "clave.repartir_consejo": "Guarda cada parte en un sitio o con una persona distinta y borra las copias de aqui.",
        "clave.restaurar_ok": "Clave recuperada en {ruta} (huella: {huella}). Comprueba que coincide con la del kit.",
        "clave.restaurar_siguiente": "Para usarla: certeza nube configurar --clave-archivo \"{ruta}\"",
        "clave.aplicada": "Clave guardada en la configuracion de la nube.",
        "clave.distinta": "La configuracion de la nube ya tiene otra clave (huella {huella}). Usa --forzar para cambiarla.",
        "clave.pedir_palabras": "Escribe las 24 palabras separadas por espacios (no se veran): ",
        "clave.error": "[ERROR] {mensaje}",
        "kit.titulo": "KIT DE RECUPERACION DE CERTEZA",
        "kit.fecha": "Fecha: {fecha}",
        "kit.huella": "Huella de la clave: {huella}",
        "kit.aviso": "Estas 24 palabras son tu clave maestra. Quien las tenga puede leer tu memoria en la nube.\n"
                     "Guardalas en papel o en un sitio sin conexion. No las fotografies ni las mandes por correo.",
        "kit.restaurar": "Para recuperar la clave: certeza clave restaurar --palabras <este archivo>",
        "parte.titulo": "PARTE {x} DE {n} DE LA CLAVE DE CERTEZA (hacen falta {k})",
        "parte.aviso": "Sola no sirve para nada. Con {k} partes distintas se recupera la clave maestra.\n"
                       "Para recuperarla: certeza clave restaurar --partes <archivo1> <archivo2> ...",
    },
    "en": {
        "clave.ayuda": "Recovery kit for the master key (24 words) and k-of-n key splitting",
        "clave.ayuda.kit": "Write the 24-word kit to a private file",
        "clave.ayuda.repartir": "Split the key into n parts; any k recover it (default: 2 of 3)",
        "clave.ayuda.restaurar": "Recover the key from the 24 words or from k parts",
        "clave.ayuda.salida": "Destination file",
        "clave.ayuda.dir": "Folder that gets one file per part",
        "clave.ayuda.clave_archivo": "Read the key from this file instead of the cloud configuration",
        "clave.ayuda.forzar": "Overwrite existing files or a different key already configured",
        "clave.ayuda.palabras": "File with the 24 words (the kit works as is)",
        "clave.ayuda.partes": "Part files, one per part",
        "clave.ayuda.aplicar": "Also save the recovered key in the cloud configuration",
        "clave.ayuda.k": "Parts needed to recover the key",
        "clave.ayuda.n": "Parts to create",
        "clave.sin_clave": "No cloud key is configured. Set it up with: certeza nube configurar",
        "clave.frase": "The configured key is a passphrase, not a 32-byte key: the kit and the split only "
                       "encode 32-byte keys. Keep the passphrase somewhere safe.",
        "clave.existe": "{ruta} already exists. Use --forzar to overwrite it.",
        "clave.sin_proteger": "Could not make {ruta} private; nothing was written.",
        "clave.kit_ok": "Recovery kit written to {ruta} (key fingerprint: {huella}).",
        "clave.kit_consejo": "Print it or copy it somewhere offline, then delete the file. "
                             "Anyone with those words can read your cloud memory.",
        "clave.repartir_ok": "{n} parts written to {dir} ({k} needed; key fingerprint: {huella}).",
        "clave.repartir_consejo": "Keep each part in a different place or with a different person and delete the copies here.",
        "clave.restaurar_ok": "Key recovered to {ruta} (fingerprint: {huella}). Check it matches the kit.",
        "clave.restaurar_siguiente": "To use it: certeza nube configurar --clave-archivo \"{ruta}\"",
        "clave.aplicada": "Key saved in the cloud configuration.",
        "clave.distinta": "The cloud configuration already has another key (fingerprint {huella}). Use --forzar to replace it.",
        "clave.pedir_palabras": "Type the 24 words separated by spaces (hidden): ",
        "clave.error": "[ERROR] {mensaje}",
        "kit.titulo": "CERTEZA RECOVERY KIT",
        "kit.fecha": "Date: {fecha}",
        "kit.huella": "Key fingerprint: {huella}",
        "kit.aviso": "These 24 words are your master key. Anyone who has them can read your cloud memory.\n"
                     "Keep them on paper or somewhere offline. Do not photograph or email them.",
        "kit.restaurar": "To recover the key: certeza clave restaurar --palabras <this file>",
        "parte.titulo": "PART {x} OF {n} OF THE CERTEZA KEY ({k} needed)",
        "parte.aviso": "On its own it is useless. Any {k} different parts recover the master key.\n"
                       "To recover it: certeza clave restaurar --partes <file1> <file2> ...",
    },
}
for _lang, _msgs in MENSAJES_CLAVE.items():
    i18n.MENSAJES.setdefault(_lang, {}).update(_msgs)


class ErrorClave(RuntimeError):
    pass


def registrar(sub) -> None:
    p = sub.add_parser("clave", help=t("clave.ayuda"))
    acc = p.add_subparsers(dest="accion_clave", required=True)

    k = acc.add_parser("kit", help=t("clave.ayuda.kit"))
    k.add_argument("--salida", default="", help=t("clave.ayuda.salida"))
    k.add_argument("--clave-archivo", default="", help=t("clave.ayuda.clave_archivo"))
    k.add_argument("--forzar", action="store_true", help=t("clave.ayuda.forzar"))
    k.add_argument("--json", action="store_true")

    r = acc.add_parser("repartir", help=t("clave.ayuda.repartir"))
    r.add_argument("-k", type=int, default=2, help=t("clave.ayuda.k"))
    r.add_argument("-n", type=int, default=3, help=t("clave.ayuda.n"))
    r.add_argument("--dir", default="", help=t("clave.ayuda.dir"))
    r.add_argument("--clave-archivo", default="", help=t("clave.ayuda.clave_archivo"))
    r.add_argument("--forzar", action="store_true", help=t("clave.ayuda.forzar"))
    r.add_argument("--json", action="store_true")

    s = acc.add_parser("restaurar", help=t("clave.ayuda.restaurar"))
    origen = s.add_mutually_exclusive_group()
    origen.add_argument("--palabras", default="", help=t("clave.ayuda.palabras"))
    origen.add_argument("--partes", nargs="+", default=[], help=t("clave.ayuda.partes"))
    s.add_argument("--salida", default="", help=t("clave.ayuda.salida"))
    s.add_argument("--aplicar", action="store_true", help=t("clave.ayuda.aplicar"))
    s.add_argument("--forzar", action="store_true", help=t("clave.ayuda.forzar"))
    s.add_argument("--json", action="store_true")


def huella(clave: bytes) -> str:
    """8 caracteres para comparar dos claves sin mostrarlas."""
    return hashlib.sha256(b"certeza-huella-clave:" + clave).hexdigest()[:8]


def _dir_certeza() -> Path:
    from nube import config as nb

    d = nb.config_dir()
    d.mkdir(parents=True, exist_ok=True)
    nb.protect_path(d)
    return d


def escribir_protegido(ruta: Path, texto: str, forzar: bool = False) -> None:
    """Escribe `texto` en un archivo que solo puede leer el usuario actual. Falla cerrado: si no se puede
    proteger, no se escribe. No cambia los permisos de la carpeta (puede ser el Escritorio del usuario)."""
    from nube.config import protect_path

    if ruta.exists() and not forzar:
        raise ErrorClave(t("clave.existe", ruta=ruta))
    ruta.parent.mkdir(parents=True, exist_ok=True)
    tmp = ruta.with_name(f".{ruta.name}.{secrets.token_hex(4)}.tmp")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
    try:
        if not protect_path(tmp):
            raise ErrorClave(t("clave.sin_proteger", ruta=ruta))
        with os.fdopen(fd, "wb") as fh:
            fd = -1
            fh.write(texto.encode("utf-8"))
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, ruta)
        protect_path(ruta)
    except BaseException:
        if fd >= 0:
            os.close(fd)
        tmp.unlink(missing_ok=True)
        raise


def _clave_maestra(clave_archivo: str) -> bytes:
    from nube import config as nb

    if clave_archivo:
        texto = Path(clave_archivo).read_text(encoding="utf-8-sig").strip()
    else:
        texto = nb.effective_config(use_gh=False).get("key", "")
    if not texto:
        raise ErrorClave(t("clave.sin_clave"))
    tipo, material = nb.parse_key(texto)
    if tipo != "raw":
        raise ErrorClave(t("clave.frase"))
    return material  # type: ignore[return-value]


def _texto_kit(palabras: list[str], clave: bytes) -> str:
    filas = [f"{i:2d}. {p}" for i, p in enumerate(palabras, 1)]
    return "\n".join([
        t("kit.titulo"), "",
        t("kit.fecha", fecha=datetime.date.today().isoformat()),
        t("kit.huella", huella=huella(clave)), "",
        t("kit.aviso"), "",
        *filas, "",
        t("kit.restaurar"), "",
    ])


def _palabras_de_texto(texto: str) -> list[str]:
    """Del kit toma solo las lineas numeradas ' 1. palabra'; si no hay, el texto entero son las palabras."""
    numeradas = re.findall(r"(?m)^\s*\d{1,2}\.\s+([A-Za-z]+)\s*$", texto)
    return numeradas if numeradas else texto.split()


def _salida(args, datos: dict, lineas: list[str]) -> None:
    if args.json:
        print(json.dumps({"ok": True, **datos}, ensure_ascii=False, indent=2))
    else:
        for linea in lineas:
            print(linea)


def _kit(args) -> None:
    from nube.recuperacion import a_palabras

    clave = _clave_maestra(args.clave_archivo)
    ruta = Path(args.salida).expanduser().resolve() if args.salida else _dir_certeza() / "kit-recuperacion.txt"
    escribir_protegido(ruta, _texto_kit(a_palabras(clave), clave), args.forzar)
    _salida(args, {"archivo": str(ruta), "huella": huella(clave), "palabras": 24},
            [t("clave.kit_ok", ruta=ruta, huella=huella(clave)), t("clave.kit_consejo")])


def _repartir(args) -> None:
    from nube.reparto import repartir

    clave = _clave_maestra(args.clave_archivo)
    partes = repartir(clave, args.k, args.n)
    carpeta = Path(args.dir).expanduser().resolve() if args.dir else _dir_certeza() / "partes"
    rutas = [carpeta / f"parte-{x}-de-{args.n}.txt" for x in range(1, args.n + 1)]
    if not args.forzar:
        for ruta in rutas:
            if ruta.exists():
                raise ErrorClave(t("clave.existe", ruta=ruta))
    for x, (ruta, parte) in enumerate(zip(rutas, partes), 1):
        texto = "\n".join([t("parte.titulo", x=x, n=args.n, k=args.k), "", t("parte.aviso", k=args.k), "", parte, ""])
        escribir_protegido(ruta, texto, forzar=True)
    _salida(args, {"dir": str(carpeta), "archivos": [str(r) for r in rutas], "k": args.k, "n": args.n,
                   "huella": huella(clave)},
            [t("clave.repartir_ok", n=args.n, dir=carpeta, k=args.k, huella=huella(clave)), t("clave.repartir_consejo")])


def _aplicar(clave: bytes, forzar: bool) -> None:
    import base64

    from nube import config as nb

    cfg = nb.load_persisted()
    if cfg.get("key") and not forzar:
        tipo, actual = nb.parse_key(cfg["key"])
        if tipo != "raw" or actual != clave:
            raise ErrorClave(t("clave.distinta", huella=huella(actual) if tipo == "raw" else "-"))
    cfg["key"] = base64.urlsafe_b64encode(clave).decode("ascii")
    nb.save_persisted(cfg)


def _restaurar(args) -> None:
    import base64

    from nube.recuperacion import de_palabras
    from nube.reparto import reconstruir

    if args.partes:
        clave = reconstruir([Path(p).read_text(encoding="utf-8-sig") for p in args.partes])
    elif args.palabras:
        clave = de_palabras(_palabras_de_texto(Path(args.palabras).read_text(encoding="utf-8-sig")))
    else:
        clave = de_palabras(getpass.getpass(t("clave.pedir_palabras")))
    ruta = Path(args.salida).expanduser().resolve() if args.salida else _dir_certeza() / "clave-restaurada.txt"
    escribir_protegido(ruta, base64.urlsafe_b64encode(clave).decode("ascii") + "\n", args.forzar)
    lineas = [t("clave.restaurar_ok", ruta=ruta, huella=huella(clave))]
    if args.aplicar:
        _aplicar(clave, args.forzar)
        lineas.append(t("clave.aplicada"))
    else:
        lineas.append(t("clave.restaurar_siguiente", ruta=ruta))
    _salida(args, {"archivo": str(ruta), "huella": huella(clave), "aplicada": bool(args.aplicar)}, lineas)


def ejecutar(args) -> None:
    from nube.config import ConfigError
    from nube.recuperacion import ErrorRecuperacion
    from nube.reparto import ErrorReparto

    try:
        {"kit": _kit, "repartir": _repartir, "restaurar": _restaurar}[args.accion_clave](args)
    except (ErrorClave, ErrorRecuperacion, ErrorReparto, ConfigError, OSError) as exc:
        # Los mensajes de estos errores nunca llevan la clave, las palabras ni los datos de una parte.
        mensaje = str(exc)
        if args.json:
            print(json.dumps({"ok": False, "error": mensaje}, ensure_ascii=False, indent=2))
        else:
            print(t("clave.error", mensaje=mensaje), file=sys.stderr)
        sys.exit(2)
