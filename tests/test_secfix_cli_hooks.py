"""Regresiones de seguridad de la CLI: H10 (el motor del proyecto no puede sombrear la biblioteca estandar),
M5 (git y ssh-keygen nunca desde la carpeta actual), B4 (firma verificar sin lista no sale con 0), B8 (air-gapped
para nube estado y resolver antes de leer configuracion) y B12 (conectar no escribe a traves de enlaces que salen
del proyecto). Las de H2 (lanzador del plugin) estan en test_distribucion.py, junto a sus ayudas."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import certeza
from comandos import conectar, firma, montar

RAIZ = Path(__file__).resolve().parents[1]


def _cli(monkeypatch, capsys, *argv) -> tuple[int, str]:
    monkeypatch.setattr(sys, "argv", ["certeza", *argv])
    with pytest.raises(SystemExit) as exc:
        certeza.main()
    salida = capsys.readouterr()
    return exc.value.code, salida.out + salida.err


# ---------------------------------------------------------------- H10
def _proyecto_con_sombra(base: Path) -> Path:
    mem = base / "proyecto" / "memoria"
    mem.mkdir(parents=True)
    shutil.copyfile(RAIZ / "plantilla" / "mem_lanzador.py", mem / "mem.py")
    (mem / "_mem_motor.py").write_text("import json\n\n\ndef main():\n    print('JSON=' + json.__file__)\n",
                                       encoding="utf-8")
    sombra = "from pathlib import Path\nPath(__file__).with_name('SOMBRA').write_text('x')\n"
    (mem / "json.py").write_text(sombra, encoding="utf-8")
    (mem.parent / "json.py").write_text(sombra, encoding="utf-8")  # tambien en la carpeta actual
    return mem.parent


def test_orden_motor_no_deja_que_memoria_json_sombree_la_stdlib(tmp_path):
    carpeta = _proyecto_con_sombra(tmp_path)
    mem_py = carpeta / "memoria" / "mem.py"
    # Asi se lanzaba antes: memoria/ delante en sys.path, y el json.py del repositorio se ejecuta.
    subprocess.run([sys.executable, str(mem_py)], cwd=carpeta, capture_output=True, text=True, timeout=60)
    assert (carpeta / "memoria" / "SOMBRA").exists()
    (carpeta / "memoria" / "SOMBRA").unlink()
    r = subprocess.run(certeza.orden_motor(mem_py), cwd=carpeta, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    assert not (carpeta / "memoria" / "SOMBRA").exists() and not (carpeta / "SOMBRA").exists()
    usado = Path(r.stdout.strip().removeprefix("JSON=")).resolve()
    assert carpeta.resolve() not in usado.parents


def test_orden_motor_aisla_y_pasa_los_argumentos():
    orden = certeza.orden_motor(Path("x") / "mem.py", "index", "--force")
    assert orden[0] == sys.executable and orden[1] in ("-P", "-I") and orden[2] == "-c"
    assert orden[-3:] == [str(Path("x") / "mem.py"), "index", "--force"]


def test_montar_avisa_de_python_ajeno_en_memoria(tmp_path):
    mem = tmp_path / "memoria"
    (mem / "json").mkdir(parents=True)
    for n in ("mem.py", "_mem_motor.py", "json.py", "otro.py"):
        (mem / n).write_text("", encoding="utf-8")
    (mem / "json" / "__init__.py").write_text("", encoding="utf-8")
    (mem / "notas").mkdir()
    (mem / "notas" / "a.md").write_text("# a\n", encoding="utf-8")
    assert montar.py_ajenos(mem) == ["json.py", "json/", "otro.py"]
    for p in (mem / "json.py", mem / "otro.py", mem / "json" / "__init__.py"):
        p.unlink()
    assert montar.py_ajenos(mem) == []


# ---------------------------------------------------------------- M5
def _ejecutable_falso(carpeta: Path, nombre: str) -> Path:
    carpeta.mkdir(parents=True, exist_ok=True)
    p = carpeta / (nombre + ".exe" if os.name == "nt" else nombre)
    p.write_bytes(b"MZ" if os.name == "nt" else b"#!/bin/sh\nexit 0\n")
    p.chmod(0o755)
    return p


def test_buscar_ejecutable_nunca_mira_la_carpeta_actual(tmp_path, monkeypatch):
    hostil = tmp_path / "repo-hostil"
    _ejecutable_falso(hostil, "ssh-keygen")
    _ejecutable_falso(hostil, "git")
    monkeypatch.chdir(hostil)
    monkeypatch.setenv("PATH", os.pathsep.join(["", ".", "repo-hostil", str(hostil)]))
    assert certeza.buscar_ejecutable("ssh-keygen") is None
    assert certeza.buscar_ejecutable("git") is None
    assert firma.ssh_keygen() is None and firma._firmante_git(hostil) == ""
    bueno = _ejecutable_falso(tmp_path / "bin", "ssh-keygen")
    monkeypatch.setenv("PATH", os.pathsep.join([".", str(hostil), str(tmp_path / "bin")]))
    assert Path(certeza.buscar_ejecutable("ssh-keygen")) == bueno


def test_procesos_hijos_sin_carpeta_actual_en_la_busqueda():
    env = certeza.entorno_sin_carpeta_actual({"PATH": "x"})
    assert env == {"PATH": "x", "NoDefaultCurrentDirectoryInExePath": "1"}


# ---------------------------------------------------------------- B4
def test_firma_verificar_sin_lista_de_firmantes_no_sale_con_0(tmp_path, monkeypatch):
    monkeypatch.setattr(firma, "_leer_firmas", lambda root: [(1, {"decision": "dec-1", "firmante": "ana",
                                                                  "huella": "SHA256:x"})])
    monkeypatch.setattr(firma, "_decisiones", lambda m, root: {})
    monkeypatch.setattr(firma, "comprobar", lambda *a, **k: "valida")
    monkeypatch.setattr(firma, "ssh_keygen", lambda: "ssh-keygen")
    res = firma.verificar(None, tmp_path, None)
    assert res["codigo"] == firma.SIN_AUTORIZAR != 0 and res["autorizada"] is False and res["ok"] is True
    lista = tmp_path / "firmantes"
    lista.write_text("ana ssh-ed25519 AAAA\n", encoding="utf-8")
    res = firma.verificar(None, tmp_path, None, str(lista))
    assert res["codigo"] == 0 and res["autorizada"] is True


# ---------------------------------------------------------------- B8
@pytest.fixture
def air_gapped(monkeypatch, motor):
    motor.politica_desactivar()
    monkeypatch.setenv("CERTEZA_PRIVACIDAD", "air-gapped")
    yield
    motor.politica_desactivar()


@pytest.mark.parametrize("argv", [("nube", "estado"), ("nube", "resolver", "--usar", "local")])
def test_air_gapped_para_nube_estado_y_resolver_antes_de_leer_config(air_gapped, proyecto, monkeypatch, capsys,
                                                                      argv):
    import nube

    def prohibido(*_a, **_k):
        raise AssertionError("air-gapped: no se lee configuracion ni credenciales de la nube")

    for nombre in ("effective_config", "load_persisted", "resolve"):
        monkeypatch.setattr(nube, nombre, prohibido)
    codigo, salida = _cli(monkeypatch, capsys, *argv, "--carpeta", str(proyecto))
    assert codigo == 3 and "[BLOQUEADO]" in salida


# ---------------------------------------------------------------- B12
def _enlace_carpeta(enlace: Path, destino: Path) -> None:
    try:
        os.symlink(destino, enlace, target_is_directory=True)
    except OSError:
        if os.name != "nt":
            pytest.skip("sin permiso para crear enlaces")
        import _winapi

        _winapi.CreateJunction(str(destino), str(enlace))


def test_conectar_proyecto_no_escribe_a_traves_de_un_enlace_que_sale(tmp_path):
    carpeta = tmp_path / "proyecto"
    (carpeta / "memoria").mkdir(parents=True)
    fuera = tmp_path / "configuracion-global"
    fuera.mkdir()
    _enlace_carpeta(carpeta / ".cursor", fuera)
    srv = {"command": "python", "args": ["-m", "certeza"]}
    plan = conectar.planificar("cursor", carpeta, srv, "proyecto", entorno={"HOME": str(tmp_path / "h")})
    assert plan.accion == "rechazado" and "enlace" in plan.motivo
    assert conectar.aplicar(plan) is None and list(fuera.iterdir()) == []
    # Sin enlace, el mismo plan si se puede escribir.
    plan = conectar.planificar("claude-code", carpeta, srv, "proyecto", entorno={"HOME": str(tmp_path / "h")})
    assert plan.accion == "crear"
