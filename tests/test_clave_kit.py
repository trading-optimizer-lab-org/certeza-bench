"""`certeza clave kit | repartir | restaurar` con HOME aislado (conftest).

Lo que mas importa: ni las 24 palabras, ni la clave (hex, base64, base64url), ni ninguna parte salen
jamas por la salida estandar ni por la de errores, tampoco con --json ni cuando algo falla.
"""
from __future__ import annotations

import argparse
import base64
import itertools
import json
import os
import re
import secrets
import subprocess
import sys
from pathlib import Path

import pytest

from comandos import clave as cmd
from nube import config as nb
from nube import recuperacion as rec
from nube import reparto as rp

RAIZ = Path(__file__).resolve().parents[1]
CERTEZA = RAIZ / "certeza.py"


def _cli(*args: str, clave: str = "") -> subprocess.CompletedProcess:
    env = dict(os.environ, CERTEZA_LANG="es", PYTHONIOENCODING="utf-8")
    env.pop("CERTEZA_KEY", None)
    if clave:
        env["CERTEZA_KEY"] = clave
    return subprocess.run([sys.executable, str(CERTEZA), "clave", *args], capture_output=True, text=True,
                          encoding="utf-8", env=env, cwd=str(RAIZ))


def _tokens(texto: str) -> set[str]:
    return set(re.findall(r"[a-z]+", texto.lower()))


def _formas(clave: bytes) -> list[str]:
    return [clave.hex(), clave.hex().upper(), base64.b64encode(clave).decode(),
            base64.urlsafe_b64encode(clave).decode(), base64.urlsafe_b64encode(clave).decode().rstrip("=")]


def _sin_fugas(r: subprocess.CompletedProcess, clave: bytes, base: subprocess.CompletedProcess,
               partes: list[str] = ()) -> None:
    """Ninguna forma de la clave ni ninguna parte en stdout/stderr. Una palabra del kit solo puede salir
    si tambien sale con otra clave o esta en los textos fijos del comando (como "error"): eso son
    palabras corrientes de los mensajes o de la ruta, no fugas. Una fuga sacaria las 24."""
    salida = r.stdout + r.stderr
    for forma in _formas(clave):
        assert forma not in salida
    for parte in partes:
        assert parte not in salida
        assert rp.leer_parte(parte)["datos"].hex() not in salida
    assert rp.PREFIJO not in salida
    palabras = set(rec.a_palabras(clave))
    fijas = _tokens(" ".join(m for msgs in cmd.MENSAJES_CLAVE.values() for m in msgs.values()))
    colados = (palabras & _tokens(salida)) - _tokens(base.stdout + base.stderr) - fijas
    assert not colados, f"palabras del kit en la salida: {len(colados)}"


def _privado(ruta: Path) -> None:
    if os.name == "nt":
        assert nb.describe_permissions(ruta) == "privado"
    else:
        assert ruta.stat().st_mode & 0o777 == 0o600


def _clave_nueva() -> tuple[bytes, str]:
    clave = secrets.token_bytes(32)
    return clave, base64.urlsafe_b64encode(clave).decode()


def test_kit_escribe_archivo_privado_y_nunca_imprime_la_clave(tmp_path):
    clave, texto = _clave_nueva()
    _, otro = _clave_nueva()
    r = _cli("kit", clave=texto)
    base = _cli("kit", "--salida", str(Path.home() / ".certeza" / "kit-recuperacion.txt"), "--forzar", clave=otro)
    assert r.returncode == 0, r.stderr
    kit = Path.home() / ".certeza" / "kit-recuperacion.txt"
    assert str(kit) in r.stdout and cmd.huella(clave) in r.stdout
    # la base ha pisado el kit con la otra clave: se vuelve a escribir el bueno
    r2 = _cli("kit", "--forzar", clave=texto)
    assert r2.returncode == 0
    _sin_fugas(r, clave, base)
    _sin_fugas(r2, clave, base)
    _privado(kit)
    contenido = kit.read_text(encoding="utf-8")
    assert cmd.huella(clave) in contenido
    assert rec.de_palabras(cmd._palabras_de_texto(contenido)) == clave


def test_kit_json_y_errores_tampoco_filtran(tmp_path):
    # Este kit sintético incluye «false», que también aparece en el JSON de error.
    clave = bytes([37]) * 32
    assert "false" in rec.a_palabras(clave)
    texto = base64.urlsafe_b64encode(clave).decode()
    _, otro = _clave_nueva()
    destino = tmp_path / "kit.txt"
    r = _cli("kit", "--salida", str(destino), "--json", clave=texto)
    base = _cli("kit", "--salida", str(tmp_path / "otro.txt"), "--json", clave=otro)
    assert r.returncode == 0, r.stdout
    datos = json.loads(r.stdout)
    assert datos == {"ok": True, "archivo": str(destino.resolve()), "huella": cmd.huella(clave), "palabras": 24}
    _sin_fugas(r, clave, base)
    # Ya existe: falla sin pisar y sin filtrar
    r = _cli("kit", "--salida", str(destino), clave=texto)
    assert r.returncode == 2 and "--forzar" in r.stderr
    _sin_fugas(r, clave, base)
    r = _cli("kit", "--salida", str(destino), "--json", clave=texto)
    assert r.returncode == 2 and json.loads(r.stdout)["ok"] is False
    base_error = _cli("kit", "--salida", str(destino), "--json", clave=otro)
    assert base_error.returncode == 2
    assert (r.stdout, r.stderr) == (base_error.stdout, base_error.stderr)
    _sin_fugas(r, clave, base_error)


def test_kit_desde_archivo_de_clave_y_desde_nube_json(tmp_path):
    clave, texto = _clave_nueva()
    archivo = tmp_path / "clave.txt"
    archivo.write_text(texto + "\n", encoding="utf-8")
    r = _cli("kit", "--clave-archivo", str(archivo), "--salida", str(tmp_path / "a.txt"))
    assert r.returncode == 0, r.stderr
    nb.save_persisted({"backend": "carpeta", "repo": str(tmp_path / "boveda"), "key": texto})
    r = _cli("kit", "--salida", str(tmp_path / "b.txt"))
    assert r.returncode == 0, r.stderr
    for nombre in ("a.txt", "b.txt"):
        assert rec.de_palabras(cmd._palabras_de_texto((tmp_path / nombre).read_text(encoding="utf-8"))) == clave


def test_kit_sin_clave_o_con_frase_falla_claro(tmp_path):
    r = _cli("kit", "--salida", str(tmp_path / "k.txt"))
    assert r.returncode == 2 and "certeza nube configurar" in r.stderr
    frase = "una frase de paso larga y muy variada 2026"
    r = _cli("kit", "--salida", str(tmp_path / "k.txt"), clave=frase)
    assert r.returncode == 2 and "frase de paso" in r.stderr and frase not in r.stderr + r.stdout
    assert not (tmp_path / "k.txt").exists()


def test_repartir_y_restaurar_con_cada_pareja(tmp_path):
    clave, texto = _clave_nueva()
    _, otro = _clave_nueva()
    r = _cli("repartir", clave=texto)
    base = _cli("repartir", "--dir", str(tmp_path / "base"), clave=otro)
    assert r.returncode == 0, r.stderr
    carpeta = Path.home() / ".certeza" / "partes"
    archivos = [carpeta / f"parte-{x}-de-3.txt" for x in (1, 2, 3)]
    partes = []
    for a in archivos:
        _privado(a)
        lineas = [ln for ln in a.read_text(encoding="utf-8").splitlines() if ln.startswith(rp.PREFIJO)]
        partes.extend(lineas)
    assert len(partes) == 3
    _sin_fugas(r, clave, base, partes)
    for n, pareja in enumerate(itertools.combinations(archivos, 2)):
        salida = tmp_path / f"restaurada-{n}.txt"
        r = _cli("restaurar", "--partes", *map(str, pareja), "--salida", str(salida))
        assert r.returncode == 0, r.stderr
        assert cmd.huella(clave) in r.stdout
        _sin_fugas(r, clave, base, partes)
        _privado(salida)
        assert nb.parse_key(salida.read_text(encoding="utf-8")) == ("raw", clave)
    r = _cli("restaurar", "--partes", str(archivos[0]), "--salida", str(tmp_path / "x.txt"))
    assert r.returncode == 2 and "Faltan partes" in r.stderr
    _sin_fugas(r, clave, base, partes)
    assert not (tmp_path / "x.txt").exists()
    r = _cli("restaurar", "--partes", str(archivos[0]), str(archivos[0]), "--salida", str(tmp_path / "x.txt"))
    assert r.returncode == 2 and "repetida" in r.stderr


def test_repartir_3_de_5_en_carpeta_y_json(tmp_path):
    clave, texto = _clave_nueva()
    _, otro = _clave_nueva()
    r = _cli("repartir", "-k", "3", "-n", "5", "--dir", str(tmp_path / "p"), "--json", clave=texto)
    base = _cli("repartir", "-k", "3", "-n", "5", "--dir", str(tmp_path / "q"), "--json", clave=otro)
    assert r.returncode == 0, r.stdout
    datos = json.loads(r.stdout)
    assert datos["k"] == 3 and datos["n"] == 5 and len(datos["archivos"]) == 5
    partes = [rp.leer_parte(Path(a).read_text(encoding="utf-8")) for a in datos["archivos"]]
    assert sorted(p["x"] for p in partes) == [1, 2, 3, 4, 5]
    textos = [Path(a).read_text(encoding="utf-8") for a in datos["archivos"]]
    _sin_fugas(r, clave, base, [ln for t in textos for ln in t.splitlines() if ln.startswith(rp.PREFIJO)])
    r = _cli("restaurar", "--partes", *datos["archivos"][2:], "--salida", str(tmp_path / "c.txt"), "--json")
    assert r.returncode == 0 and json.loads(r.stdout)["huella"] == cmd.huella(clave)
    # Repetir sin --forzar no pisa partes
    r = _cli("repartir", "-k", "3", "-n", "5", "--dir", str(tmp_path / "p"), clave=texto)
    assert r.returncode == 2 and "--forzar" in r.stderr


def test_repartir_umbral_invalido(tmp_path):
    _, texto = _clave_nueva()
    r = _cli("repartir", "-k", "4", "-n", "3", "--dir", str(tmp_path / "p"), clave=texto)
    assert r.returncode == 2 and "Umbral no valido" in r.stderr
    assert not (tmp_path / "p").exists()


def test_restaurar_desde_kit_y_aplicar_en_la_nube(tmp_path):
    clave, texto = _clave_nueva()
    _, otro = _clave_nueva()
    kit = tmp_path / "kit.txt"
    assert _cli("kit", "--salida", str(kit), clave=texto).returncode == 0
    base = _cli("kit", "--salida", str(tmp_path / "otro.txt"), clave=otro)
    r = _cli("restaurar", "--palabras", str(kit), "--aplicar")
    assert r.returncode == 0, r.stderr
    _sin_fugas(r, clave, base)
    assert nb.parse_key(nb.load_persisted()["key"]) == ("raw", clave)
    restaurada = Path.home() / ".certeza" / "clave-restaurada.txt"
    _privado(restaurada)
    # Con otra clave ya configurada no la pisa sin --forzar
    nb.save_persisted({"key": otro})
    r = _cli("restaurar", "--palabras", str(kit), "--salida", str(tmp_path / "r2.txt"), "--aplicar")
    assert r.returncode == 2 and "--forzar" in r.stderr
    _sin_fugas(r, clave, base)
    r = _cli("restaurar", "--palabras", str(kit), "--salida", str(tmp_path / "r3.txt"), "--aplicar", "--forzar")
    assert r.returncode == 0
    assert nb.parse_key(nb.load_persisted()["key"]) == ("raw", clave)


def test_restaurar_palabras_malas_no_las_repite(tmp_path):
    salidas = []
    for nombre in ("a", "b"):
        clave, _ = _clave_nueva()
        palabras = rec.a_palabras(clave)
        archivo = tmp_path / f"{nombre}.txt"
        archivo.write_text(" ".join(palabras[:-1] + ["zzzz"]), encoding="utf-8")
        r = _cli("restaurar", "--palabras", str(archivo), "--salida", str(tmp_path / "r.txt"))
        assert r.returncode == 2 and "posicion 24" in r.stderr
        salidas.append((set(palabras), r))
    (palabras, r), (_, base) = salidas
    assert not ((palabras & _tokens(r.stdout + r.stderr)) - _tokens(base.stdout + base.stderr))
    assert r.stdout + r.stderr == base.stdout + base.stderr


def test_restaurar_con_getpass_en_proceso(tmp_path, monkeypatch, capsys):
    clave, _ = _clave_nueva()
    pedido = []
    monkeypatch.setattr(cmd.getpass, "getpass", lambda prompt="": pedido.append(prompt) or " ".join(rec.a_palabras(clave)))
    salida = tmp_path / "r.txt"
    args = argparse.Namespace(accion_clave="restaurar", partes=[], palabras="", salida=str(salida),
                              aplicar=False, forzar=False, json=False)
    cmd.ejecutar(args)
    out = capsys.readouterr()
    assert pedido and nb.parse_key(salida.read_text(encoding="utf-8")) == ("raw", clave)
    texto = out.out + out.err
    for forma in _formas(clave):
        assert forma not in texto
    assert " ".join(rec.a_palabras(clave)[:3]) not in texto


def test_ayuda_registra_clave():
    r = subprocess.run([sys.executable, str(CERTEZA), "clave", "--help"], capture_output=True, text=True,
                       encoding="utf-8", cwd=str(RAIZ))
    assert r.returncode == 0
    for accion in ("kit", "repartir", "restaurar"):
        assert accion in r.stdout


@pytest.mark.skipif(os.name == "nt", reason="modo 0600 solo en Unix")
def test_escribir_protegido_modo_0600(tmp_path):
    destino = tmp_path / "s.txt"
    cmd.escribir_protegido(destino, "x\n")
    assert destino.stat().st_mode & 0o777 == 0o600
