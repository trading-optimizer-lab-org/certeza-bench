"""Perfiles sectoriales y vocabulario de `certeza montar` (F22 y F36, lote L14)."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]
PERFILES = ("desarrollo", "despacho", "consultoria", "investigacion", "operaciones", "personal")
TOPE_ARRANQUE = 12 * 1024
PALABRAS_RELATIVAS = re.compile(r"(?i)\b(hoy|ayer|mañana|anteayer|esta semana|este mes|ahora mismo|today|yesterday|tomorrow)\b")
VOCABULARIO = json.loads((RAIZ / "plantilla" / "vocabulario.json").read_text(encoding="utf-8"))


@pytest.fixture(autouse=True)
def entorno_windows_aislado(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "localappdata"))


def _cli(*args: str) -> subprocess.CompletedProcess:
    env = {k: v for k, v in os.environ.items() if k not in ("LANG", "LC_ALL")}
    env["CERTEZA_LANG"] = "es"
    return subprocess.run([sys.executable, str(RAIZ / "certeza.py"), *args], cwd=RAIZ, env=env,
                          capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)


def _perfil(nombre: str) -> dict:
    return json.loads((RAIZ / "plantilla" / "perfiles" / f"{nombre}.json").read_text(encoding="utf-8"))


def _forma(termino: str, modo: str) -> str:
    return VOCABULARIO["es"][termino][modo]


def _config(carpeta: Path) -> dict:
    return json.loads((carpeta / "memoria" / ".mem-config.json").read_text(encoding="utf-8"))


def _archivos(carpeta: Path) -> dict[str, bytes]:
    """Archivos del proyecto con su contenido, sin la base de datos local ni la configuracion."""
    return {p.relative_to(carpeta).as_posix(): p.read_bytes() for p in carpeta.rglob("*") if p.is_file()
            and ".mem" not in p.parts and "__pycache__" not in p.parts and p.name != ".mem-config.json"}


def test_seis_perfiles_con_metadatos_y_sin_fechas_relativas():
    assert sorted(p.stem for p in (RAIZ / "plantilla" / "perfiles").glob("*.json")) == sorted(PERFILES)
    for nombre in PERFILES:
        p = _perfil(nombre)
        assert p["nombre"] == nombre
        assert p["vocabulario"] in ("tecnico", "usuario")
        assert p["titulo"] and p["descripcion"]
        assert p["reglas"] and p["estado"] and p["lecciones"] and p["notas"]
        for n in p["notas"]:
            assert {"archivo", "titulo", "descripcion", "cuerpo"} <= set(n), nombre
        assert not PALABRAS_RELATIVAS.search(json.dumps(p, ensure_ascii=False)), nombre


@pytest.mark.parametrize("nombre", PERFILES)
def test_perfil_monta_pasa_doctor_y_cabe_en_el_arranque(tmp_path, nombre):
    carpeta = tmp_path / "proyecto"
    r = _cli("montar", str(carpeta), "--perfil", nombre)
    assert r.returncode == 0, r.stdout + r.stderr
    assert _config(carpeta)["perfil"] == nombre

    doc = _cli("doctor", str(carpeta), "--json")
    res = json.loads(doc.stdout)
    assert res["estado"] == "correcto", res["avisos"]
    assert doc.returncode == 0

    arranque = sum((carpeta / rel).stat().st_size for rel in ("AGENTS.md", "memoria/estado.md", "memoria/lecciones.md"))
    assert arranque <= TOPE_ARRANQUE, arranque
    indice = (carpeta / "memoria" / "notas" / "MEMORY.md").read_text(encoding="utf-8")
    for n in _perfil(nombre)["notas"]:
        texto = (carpeta / "memoria" / "notas" / n["archivo"]).read_text(encoding="utf-8")
        assert re.search(r"^confirmada: \d{4}-\d{2}-\d{2}$", texto, re.M), n["archivo"]
        assert re.search(r"^fuente: ", texto, re.M), n["archivo"]
        assert n["archivo"] in indice, n["archivo"]


def test_vocabulario_cambia_los_textos_de_montar(tmp_path):
    usuario = _cli("montar", str(tmp_path / "a"), "--perfil", "despacho")
    tecnico = _cli("montar", str(tmp_path / "b"), "--perfil", "despacho", "--vocabulario", "tecnico")
    assert usuario.returncode == tecnico.returncode == 0, usuario.stdout + tecnico.stdout

    linea_u = (f"Estructura: {_forma('estado', 'usuario')}, {_forma('decisiones', 'usuario')}, "
               f"{_forma('lecciones', 'usuario')} y {_forma('notas', 'usuario')}.")
    linea_t = (f"Estructura: {_forma('estado', 'tecnico')}, {_forma('decisiones', 'tecnico')}, "
               f"{_forma('lecciones', 'tecnico')} y {_forma('notas', 'tecnico')}.")
    assert linea_u in usuario.stdout and linea_t not in usuario.stdout
    assert linea_t in tecnico.stdout and linea_u not in tecnico.stdout

    estado_u = (tmp_path / "a" / "memoria" / "estado.md").read_text(encoding="utf-8")
    estado_t = (tmp_path / "b" / "memoria" / "estado.md").read_text(encoding="utf-8")
    assert f"## {_forma('estado', 'usuario')}\n" in estado_u
    assert f"## {_forma('estado', 'tecnico')}\n" in estado_t


def test_sin_flags_nuevos_montar_sigue_como_antes(tmp_path):
    carpeta = tmp_path / "clasico"
    r = _cli("montar", str(carpeta), "--tipo", "general")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "[OK] Memoria estándar montada en" in r.stdout
    assert "Perfil:" not in r.stdout and "Estructura:" not in r.stdout
    estado = (carpeta / "memoria" / "estado.md").read_text(encoding="utf-8")
    assert "## En curso" in estado and "## Siguiente" in estado
    assert set(_config(carpeta)) == {"code_repo", "tipo", "boot_hard_cap_kb", "extra_dirs", "remote_id"}
    assert not (carpeta / "memoria" / "notas" / "entorno.md").exists()


@pytest.mark.parametrize("valor", ["air-gapped", "privado", "equipo"])
def test_privacidad_solo_escribe_su_clave_de_configuracion(tmp_path, valor):
    base = tmp_path / "base" / "proyecto"
    con = tmp_path / "con" / "proyecto"
    assert _cli("montar", str(base), "--tipo", "general").returncode == 0
    r = _cli("montar", str(con), "--tipo", "general", "--privacidad", valor)
    assert r.returncode == 0, r.stdout + r.stderr
    assert f"Privacidad guardada: {valor}." in r.stdout
    assert "certeza politica" in r.stdout, "el bloqueo de red ya esta activo (F29): el aviso remite a la politica"

    cfg_con = _config(con)
    assert cfg_con.pop("privacidad") == valor
    cfg_base = _config(base)
    cfg_base.pop("remote_id")
    cfg_con.pop("remote_id")
    assert cfg_con == cfg_base
    assert _archivos(con) == _archivos(base)


def test_privacidad_rechaza_valores_no_validos(tmp_path):
    carpeta = tmp_path / "x"
    r = _cli("montar", str(carpeta), "--privacidad", "nube")
    assert r.returncode == 2
    assert not carpeta.exists()


def test_perfil_desconocido_no_crea_nada(tmp_path):
    carpeta = tmp_path / "x"
    r = _cli("montar", str(carpeta), "--perfil", "cocina")
    assert r.returncode == 2
    assert "Perfil desconocido: cocina" in r.stderr
    assert not carpeta.exists()


def test_configuracion_ilegible_no_se_reescribe(tmp_path):
    carpeta = tmp_path / "proyecto"
    assert _cli("montar", str(carpeta), "--tipo", "general").returncode == 0
    config = carpeta / "memoria" / ".mem-config.json"
    config.write_text("{ no es json", encoding="utf-8")
    r = _cli("montar", str(carpeta), "--tipo", "general", "--privacidad", "privado")
    assert r.returncode == 1
    assert "configuracion:" in r.stdout
    assert config.read_text(encoding="utf-8") == "{ no es json"


def test_listar_perfiles_no_necesita_carpeta(tmp_path):
    r = _cli("montar", "--listar-perfiles")
    assert r.returncode == 0, r.stderr
    for nombre in PERFILES:
        assert f"  {nombre}: " in r.stdout


def test_montar_sin_carpeta_da_error():
    r = _cli("montar")
    assert r.returncode == 2
    assert "Falta la carpeta del proyecto" in r.stderr
