"""Comprobaciones de los recursos de distribución sin conexión."""
from __future__ import annotations

import configparser
import hashlib
import io
import json
import plistlib
import re
import subprocess
import sys
import tarfile
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

import pytest

from empaquetado import python_embebido

EMPAQUETADO = Path(python_embebido.__file__).parent
SCRIPT = EMPAQUETADO / "python_embebido.py"


def ejecutar(*args):
    return subprocess.run(
        [sys.executable, str(SCRIPT), *map(str, args)], capture_output=True, text=True, encoding="utf-8"
    )


def test_check_sin_seleccionar_plataforma():
    comprobacion = ejecutar("--check")
    assert comprobacion.returncode == 0, comprobacion.stderr
    assert "4 plataformas" in comprobacion.stdout


@pytest.mark.parametrize(
    "plataforma,triple,ejecutable",
    [
        ("windows-x64", "x86_64-pc-windows-msvc", "python/python.exe"),
        ("linux-x64", "x86_64-unknown-linux-gnu", "python/bin/python3"),
        ("macos-arm64", "aarch64-apple-darwin", "python/bin/python3"),
        ("macos-x64", "x86_64-apple-darwin", "python/bin/python3"),
    ],
)
def test_plan_y_check_de_cada_plataforma(plataforma, triple, ejecutable, tmp_path):
    destino = tmp_path / "recursos"
    opciones = ("--plataforma", plataforma, "--destino", destino)
    resultado = ejecutar("--plan", *opciones)
    assert resultado.returncode == 0, resultado.stderr
    plan = json.loads(resultado.stdout)
    assert plan["plataforma"] == plataforma
    assert plan["origen"].startswith("https://github.com/astral-sh/python-build-standalone/releases/download/")
    assert plan["origen"].endswith(f"-{triple}-install_only_stripped.tar.gz")
    assert re.fullmatch(r"[a-f0-9]{64}", plan["sha256"])
    assert plan["ejecutable"] == ejecutable
    assert Path(plan["config_tauri"]) == destino / "tauri.bundle.json"
    comprobacion = ejecutar("--check", *opciones)
    assert comprobacion.returncode == 0, comprobacion.stderr
    assert not destino.exists()


def test_check_verifica_sha256_local(tmp_path):
    archivo = tmp_path / "runtime.zip"
    with zipfile.ZipFile(archivo, "w") as runtime:
        runtime.writestr("python/python.exe", b"runtime de prueba")
    opciones = ("--check", "--plataforma", "windows-x64", "--desde", archivo)
    sin_huella = ejecutar(*opciones)
    assert sin_huella.returncode != 0
    assert "requiere --sha256" in sin_huella.stderr
    sha = hashlib.sha256(archivo.read_bytes()).hexdigest()
    correcto = ejecutar(*opciones, "--sha256", sha)
    assert correcto.returncode == 0, correcto.stderr

    with archivo.open("ab") as salida:
        salida.write(b"alterado")
    corrupto = ejecutar(*opciones, "--sha256", sha)
    assert corrupto.returncode != 0
    assert "SHA-256 incorrecto" in corrupto.stderr


@pytest.mark.parametrize("extension", [".tar.gz", ".zip"])
def test_preparar_desde_archivo_instala_los_wheels_sin_red(extension, tmp_path, monkeypatch):
    archivo = tmp_path / f"python{extension}"
    ejecutable = "python/python.exe"
    if extension == ".zip":
        with zipfile.ZipFile(archivo, "w") as runtime:
            runtime.writestr(ejecutable, b"runtime")
    else:
        with tarfile.open(archivo, "w:gz") as runtime:
            entrada = tarfile.TarInfo(ejecutable)
            entrada.size = len(b"runtime")
            runtime.addfile(entrada, io.BytesIO(b"runtime"))

    def sin_red(*args, **kwargs):
        pytest.fail("un archivo local no requiere red")

    certeza = tmp_path / "certeza-1.0.0-py3-none-any.whl"
    motor = tmp_path / "certeza_app_motor-1.0.0-py3-none-any.whl"
    certeza.touch()
    motor.touch()

    def instalar(comando, *, check, env):
        assert check and env["PIP_CONFIG_FILE"]
        assert Path(comando[0]).read_bytes() == b"runtime"
        assert "-I" in comando and "--no-index" in comando and "--no-deps" in comando
        assert list(map(Path, comando[-2:])) == [certeza, motor]

    monkeypatch.setattr(python_embebido, "plataforma_local", lambda: "windows-x64")
    monkeypatch.setattr(python_embebido.subprocess, "run", instalar)
    monkeypatch.setattr(python_embebido.urllib.request, "urlopen", sin_red)
    destino = tmp_path / "recursos"
    assert python_embebido.main([
        "--desde", str(archivo), "--sha256", hashlib.sha256(archivo.read_bytes()).hexdigest(),
        "--wheels", str(tmp_path), "--destino", str(destino),
    ]) == 0
    assert (destino / ejecutable).is_file()
    config = json.loads((destino / "tauri.bundle.json").read_text(encoding="utf-8"))
    assert config["bundle"]["resources"] == {(destino / "python").as_posix(): "python"}


def test_msix_declara_exclusiones_de_virtualizacion():
    ruta = EMPAQUETADO / "msix" / "AppxManifest.xml.tmpl"
    assert "gomez5757" in ruta.read_text(encoding="utf-8")
    ns = {
        "p": "http://schemas.microsoft.com/appx/manifest/foundation/windows10",
        "v": "http://schemas.microsoft.com/appx/manifest/virtualization/windows10",
        "r": "http://schemas.microsoft.com/appx/manifest/foundation/windows10/restrictedcapabilities",
    }
    paquete = ET.parse(ruta).getroot()
    assert paquete.tag == f"{{{ns['p']}}}Package"
    assert paquete.find("p:Identity", ns).get("Publisher") == "CN=gomez5757"
    dirs = paquete.findall("p:Properties/v:FileSystemWriteVirtualization/v:ExcludedDirectories/v:ExcludedDirectory", ns)
    assert {
        r"$(KnownFolder:RoamingAppData)\Claude",
        r"$(KnownFolder:RoamingAppData)\devin",
        r"$(KnownFolder:RoamingAppData)\Zed",
        r"$(KnownFolder:LocalAppData)\Claude-Data",
    }.issubset({d.text for d in dirs})
    assert paquete.find("p:Capabilities/r:Capability[@Name='unvirtualizedResources']", ns) is not None
    assert paquete.find("p:Applications/p:Application", ns).get("Executable") == "certeza.exe"


def test_entitlements_macos_es_un_plist():
    datos = (EMPAQUETADO / "macos" / "entitlements.plist").read_bytes()
    assert b"gomez5757" in datos
    assert plistlib.loads(datos) == {}


def test_desktop_linux_es_una_entrada_de_aplicacion():
    contenido = (EMPAQUETADO / "linux" / "certeza.desktop").read_text(encoding="utf-8")
    assert "gomez5757" in contenido
    desktop = configparser.ConfigParser(interpolation=None)
    desktop.optionxform = str
    desktop.read_string(contenido)
    aplicacion = desktop["Desktop Entry"]
    assert aplicacion["Type"] == "Application"
    assert aplicacion["Name"] == aplicacion["Exec"] == aplicacion["Icon"] == "certeza"
    assert not aplicacion.getboolean("Terminal")
    assert aplicacion["Categories"].endswith(";")
