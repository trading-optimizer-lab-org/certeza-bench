"""Prepara el runtime de Python y la configuración de recursos para Tauri."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import shutil
import stat
import subprocess
import tarfile
import tempfile
import urllib.request
import zipfile
from pathlib import Path

NUCLEO = Path(__file__).resolve().parents[1] / "nucleo"
DESTINO = NUCLEO / "build" / "python-embebido"
PYTHON = "3.13.18"
RELEASE = "20261026"
ORIGEN = f"https://github.com/astral-sh/python-build-standalone/releases/download/{RELEASE}"
# Digests de los assets publicados en la release de Astral.
PLATAFORMAS = {
    "windows-x64": (
        "x86_64-pc-windows-msvc",
        "7369f7a35f261222a6ac8b3a87c1c88eeebee8af945d85346202591a64038dd3",
    ),
    "linux-x64": (
        "x86_64-unknown-linux-gnu",
        "df15fe60d3ff55bf9dcf25824b5572756bb8816ff93865a273d3301d7066a8b7",
    ),
    "macos-arm64": (
        "aarch64-apple-darwin",
        "8392b6ea51d94391befb2c31ebe75463f045d0b69dfcf5e1bb3234e1f5fa3405",
    ),
    "macos-x64": (
        "x86_64-apple-darwin",
        "7412c19d896c99431b74a18a5643e110449a7f9590fbab179c3e5ab27b9aa9e3",
    ),
}


def plataforma_local() -> str:
    sistema = platform.system().lower().replace("darwin", "macos")
    maquina = platform.machine().lower()
    arquitectura = {"amd64": "x64", "x86_64": "x64", "aarch64": "arm64"}.get(maquina, maquina)
    return f"{sistema}-{arquitectura}"


def planificar(plataforma: str, desde: Path | None, sha256: str | None, destino: Path) -> dict:
    triple, fijado = PLATAFORMAS[plataforma]
    nombre = f"cpython-{PYTHON}+{RELEASE}-{triple}-install_only_stripped.tar.gz"
    ejecutable = "python.exe" if plataforma == "windows-x64" else "bin/python3"
    if desde and desde.suffix.lower() == ".zip" and not sha256:
        raise ValueError("un ZIP local requiere --sha256 con la huella obtenida por un canal de confianza")
    huella = sha256.lower() if sha256 else fijado
    if not re.fullmatch(r"[a-f0-9]{64}", huella):
        raise ValueError("SHA-256 inválido: debe tener 64 dígitos hexadecimales")
    return {
        "plataforma": plataforma,
        "origen": str(desde) if desde else f"{ORIGEN}/{nombre}",
        "sha256": huella,
        "destino": str(destino),
        "ejecutable": f"python/{ejecutable}",
        "config_tauri": str(destino / "tauri.bundle.json"),
    }


def verificar_sha256(archivo, esperado: str) -> None:
    hash_archivo = hashlib.sha256()
    for bloque in iter(lambda: archivo.read(1024 * 1024), b""):
        hash_archivo.update(bloque)
    actual = hash_archivo.hexdigest()
    if actual != esperado:
        raise ValueError(f"SHA-256 incorrecto: esperado {esperado}, obtenido {actual}")
    archivo.seek(0)


def extraer(archivo, destino: Path, es_zip: bool) -> None:
    if not es_zip:
        with tarfile.open(fileobj=archivo, mode="r:gz") as tar:
            tar.extractall(destino, filter="data")
        return

    with zipfile.ZipFile(archivo) as zip_runtime:
        for entrada in zip_runtime.infolist():
            nombre = entrada.filename.rstrip("/")
            partes = nombre.split("/")
            modo = entrada.external_attr >> 16
            if (
                partes[0] != "python"
                or any(p in {"", ".", ".."} for p in partes)
                or "\\" in nombre
                or ":" in nombre
                or stat.S_IFMT(modo) not in (0, stat.S_IFREG, stat.S_IFDIR)
            ):
                raise ValueError(f"entrada ZIP inválida: {entrada.filename}")
            extraida = Path(zip_runtime.extract(entrada, destino))
            if modo and not entrada.is_dir():
                extraida.chmod(modo & 0o777)


def ruedas(carpeta: Path) -> list[Path]:
    resultado = []
    for nombre in ("certeza", "certeza_app_motor"):
        candidatas = list(carpeta.glob(f"{nombre}-*.whl"))
        if len(candidatas) != 1:
            raise ValueError(f"{carpeta} debe contener exactamente un wheel de {nombre}")
        resultado.append(candidatas[0].resolve())
    return resultado


def preparar(plan: dict, desde: Path | None, wheels: list[Path]) -> None:
    destino = Path(plan["destino"])
    if destino.exists() or destino.is_symlink():
        raise ValueError(f"el destino ya existe: {destino}; usa un directorio nuevo")
    destino.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".python-embebido-", dir=destino.parent) as temporal:
        temporal = Path(temporal)
        archivo = desde
        if archivo is None:
            archivo = temporal / "runtime.tar.gz"
            with urllib.request.urlopen(plan["origen"], timeout=60) as respuesta, archivo.open("wb") as salida:
                shutil.copyfileobj(respuesta, salida)
        recursos = temporal / "recursos"
        recursos.mkdir()
        with archivo.open("rb") as entrada:
            verificar_sha256(entrada, plan["sha256"])
            extraer(entrada, recursos, archivo.suffix.lower() == ".zip")

        python = recursos / plan["ejecutable"]
        if not python.is_file() or not python.resolve().is_relative_to((recursos / "python").resolve()):
            raise ValueError(f"el runtime no contiene {plan['ejecutable']}")
        subprocess.run(
            [str(python), "-I", "-B", "-m", "pip", "--isolated", "--disable-pip-version-check",
             "install", "--no-index", "--no-deps", "--no-compile", *map(str, wheels)],
            env={**os.environ, "PIP_CONFIG_FILE": os.devnull},
            check=True,
        )
        # La configuración base también se usa para pruebas sin el runtime descargado.
        ruta_recurso = (destino / "python").as_posix()
        config = {"bundle": {"resources": {ruta_recurso: "python"}}}
        (recursos / "tauri.bundle.json").write_text(json.dumps(config) + "\n", encoding="utf-8")
        recursos.rename(destino)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    modos = parser.add_mutually_exclusive_group()
    modos.add_argument("--plan", action="store_true", help="muestra el plan JSON sin tocar disco ni red")
    modos.add_argument("--check", action="store_true", help="valida los planes y, si se indica, el archivo local")
    parser.add_argument("--plataforma", choices=PLATAFORMAS, help="por defecto, la del equipo")
    parser.add_argument("--desde", type=Path, help="runtime local .tar.gz o .zip, sin acceder a la red")
    parser.add_argument("--sha256", help="huella de confianza para un archivo local; obligatoria para ZIP")
    parser.add_argument("--wheels", type=Path, help="directorio con los wheels locales de certeza y certeza-app-motor")
    parser.add_argument("--destino", type=Path, default=DESTINO, help="directorio nuevo para los recursos de Tauri")
    args = parser.parse_args(argv)
    try:
        if args.sha256 and not args.desde:
            raise ValueError("--sha256 solo se admite con --desde; las descargas tienen una huella fijada")
        if args.desde and not args.desde.name.lower().endswith((".tar.gz", ".zip")):
            raise ValueError("--desde requiere un archivo .tar.gz o .zip")
        if args.check and not args.plataforma and not args.desde:
            for plataforma in PLATAFORMAS:
                planificar(plataforma, None, None, args.destino)
            print(f"OK: {len(PLATAFORMAS)} plataformas verificadas")
            return 0

        plataforma = args.plataforma or plataforma_local()
        if plataforma not in PLATAFORMAS:
            raise ValueError(f"plataforma no soportada: {plataforma}")
        plan = planificar(plataforma, args.desde, args.sha256, args.destino.absolute())
        if args.plan:
            print(json.dumps(plan, ensure_ascii=False))
            return 0
        if args.check:
            if args.desde:
                with args.desde.open("rb") as archivo:
                    verificar_sha256(archivo, plan["sha256"])
            print(f"OK: {plataforma}")
            return 0

        if not args.wheels:
            raise ValueError("la preparación requiere --wheels")
        if plataforma != plataforma_local():
            raise ValueError("instala los wheels en un equipo de la plataforma indicada")
        preparar(plan, args.desde, ruedas(args.wheels))
        print(plan["config_tauri"])
    except (OSError, ValueError, tarfile.TarError, zipfile.BadZipFile, subprocess.CalledProcessError) as error:
        parser.exit(1, f"Error: {error}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
