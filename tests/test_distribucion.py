"""Distribucion de certeza: wheel y sdist limpios, instalacion en un venv, uvx, .mcpb, registro y plugin."""
import email
import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import venv
import zipfile
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]
DISTRIBUCION = RAIZ / "distribucion"
PLUGIN = DISTRIBUCION / "claude-plugin"
VERSION = re.search(r'(?ms)^\[project\]\s.*?^version\s*=\s*"([^"]+)"', (RAIZ / "pyproject.toml").read_text(encoding="utf-8")).group(1)
PROHIBIDOS_EN_PAQUETE = {"tests", "memoria", "distribucion", "herramientas", "docs", ".github"}


def _json(ruta):
    return json.loads(ruta.read_text(encoding="utf-8"))


def _cargar(nombre, ruta):
    spec = importlib.util.spec_from_file_location(nombre, ruta)
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


def _entorno(hogar, **extra):
    env = dict(os.environ)
    env.pop("CERTEZA_HOME", None)
    env.update(HOME=str(hogar), USERPROFILE=str(hogar), UV_CACHE_DIR=str(hogar / "uv-cache"), PYTHONIOENCODING="utf-8")
    env.update(extra)
    return env


@pytest.fixture(scope="module")
def paquetes(tmp_path_factory):
    pytest.importorskip("build")
    salida = tmp_path_factory.mktemp("paquetes")
    r = subprocess.run([sys.executable, "-m", "build", "--outdir", str(salida), str(RAIZ)],
                       capture_output=True, text=True, encoding="utf-8", timeout=900)
    assert r.returncode == 0, r.stderr[-3000:]
    return next(salida.glob("*.whl")), next(salida.glob("*.tar.gz"))


def _metadatos(wheel):
    with zipfile.ZipFile(wheel) as zf:
        nombre = next(n for n in zf.namelist() if n.endswith(".dist-info/METADATA"))
        return email.message_from_bytes(zf.read(nombre))


def test_wheel_sin_tests_ni_memoria(paquetes):
    wheel, _ = paquetes
    raices = {n.split("/")[0] for n in zipfile.ZipFile(wheel).namelist()}
    assert not raices & PROHIBIDOS_EN_PAQUETE


def test_sdist_sin_memoria_y_sin_tests(paquetes):
    _, sdist = paquetes
    manifest = (RAIZ / "MANIFEST.in").read_text(encoding="utf-8").splitlines()
    assert "prune tests" in manifest and "prune memoria" in manifest
    partes = {n.split("/")[1] for n in tarfile.open(sdist).getnames() if n.count("/") >= 1}
    assert "memoria" not in partes
    assert "tests" not in partes


def test_metadatos_del_wheel(paquetes):
    wheel, _ = paquetes
    meta = _metadatos(wheel)
    assert meta["Name"] == "certeza" and meta["Version"] == VERSION
    obligatorias = [r for r in meta.get_all("Requires-Dist", []) if "extra ==" not in r]
    assert obligatorias == []
    assert any(u.startswith("Homepage,") for u in meta.get_all("Project-URL", []))
    assert "Development Status :: 5 - Production/Stable" in meta.get_all("Classifier", [])
    assert meta["License-Expression"] == "MIT"
    assert "mcp" in meta["Keywords"]
    assert len(meta.get_payload().strip()) > 200


def test_metadatos_aptos_para_pypi(paquetes):
    wheel, sdist = paquetes
    twine = shutil.which("twine")
    if twine:
        r = subprocess.run([twine, "check", str(wheel), str(sdist)], capture_output=True, text=True, timeout=300)
        assert r.returncode == 0, r.stdout + r.stderr
    meta = _metadatos(wheel)
    assert meta["Summary"] and meta.get_payload().strip()


def test_instalacion_limpia_y_comandos(tmp_path, paquetes):
    wheel, _ = paquetes
    hogar = tmp_path / "hogar"
    hogar.mkdir()
    venv.EnvBuilder(with_pip=True).create(tmp_path / "venv")
    bin_ = tmp_path / "venv" / ("Scripts" if os.name == "nt" else "bin")
    env = _entorno(hogar)
    python = shutil.which("python", path=str(bin_)) or str(bin_ / "python")
    r = subprocess.run([python, "-m", "pip", "install", "--no-index", "--no-deps", str(wheel)],
                       capture_output=True, text=True, env=env, timeout=600)
    assert r.returncode == 0, r.stderr[-2000:]
    for comando in ("certeza", "certeza-mcp"):
        exe = shutil.which(comando, path=str(bin_))
        assert exe, f"{comando} no se instalo"
        r = subprocess.run([exe, "--version"], capture_output=True, text=True, env=env, timeout=120)
        assert r.returncode == 0 and VERSION in r.stdout, r.stderr[-2000:]
    proyecto = tmp_path / "proyecto"
    proyecto.mkdir()
    r = subprocess.run([shutil.which("certeza", path=str(bin_)), "montar", str(proyecto)], cwd=proyecto, env=env,
                       capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=600)
    assert r.returncode == 0, r.stderr[-2000:]
    assert (proyecto / "memoria" / "mem.py").is_file()


@pytest.mark.skipif(shutil.which("uvx") is None, reason="uvx no esta instalado en este equipo")
def test_uvx_ejecuta_el_wheel(tmp_path, paquetes):
    wheel, _ = paquetes
    hogar = tmp_path / "hogar"
    hogar.mkdir()
    env = _entorno(hogar)
    for orden in (["certeza", "--version"], ["certeza-mcp", "--version"]):
        r = subprocess.run([shutil.which("uvx"), "--from", str(wheel), *orden],
                           capture_output=True, text=True, env=env, timeout=600)
        assert r.returncode == 0 and VERSION in r.stdout, r.stderr[-2000:]


def test_manifest_mcpb_cumple_el_esquema_04():
    jsonschema = pytest.importorskip("jsonschema")
    manifiesto = _json(DISTRIBUCION / "mcpb" / "manifest.json")
    jsonschema.validate(manifiesto, _json(DISTRIBUCION / "schemas" / "mcpb-manifest-v0.4.json"))
    assert manifiesto["server"]["type"] == "uv"
    assert manifiesto["version"] == VERSION
    assert f"certeza=={VERSION}" in manifiesto["server"]["mcp_config"]["args"]


def _construir(salida):
    return subprocess.run([sys.executable, str(DISTRIBUCION / "construir.py"), "--salida", str(salida)],
                          capture_output=True, text=True, encoding="utf-8", timeout=300)


def test_construir_mcpb_limpio_y_reproducible(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    ra, rb = _construir(a), _construir(b)
    assert ra.returncode == 0, ra.stderr
    assert rb.returncode == 0, rb.stderr
    mcpb = a / f"certeza-{VERSION}.mcpb"
    assert zipfile.ZipFile(mcpb).namelist() == ["manifest.json", "pyproject.toml", "src/server.py"]
    assert mcpb.read_bytes() == (b / mcpb.name).read_bytes()
    sha = hashlib.sha256(mcpb.read_bytes()).hexdigest()
    assert _json(DISTRIBUCION / "registro-mcp" / "server.json")["packages"][0]["fileSha256"] == sha


def test_registro_mcp_apunta_al_mcpb():
    servidor = _json(DISTRIBUCION / "registro-mcp" / "server.json")
    assert re.fullmatch(r"io\.github\.[^/]+/certeza", servidor["name"])
    assert servidor["version"] == VERSION
    paquete = servidor["packages"][0]
    assert paquete["registryType"] == "mcpb" and paquete["version"] == VERSION
    assert paquete["identifier"].endswith(f"/certeza-{VERSION}.mcpb")
    assert len(servidor["description"]) <= 100


def test_plugin_estructura_y_version():
    plugin = _json(PLUGIN / ".claude-plugin" / "plugin.json")
    assert plugin["name"] == "certeza" and plugin["version"] == VERSION
    hooks = _json(PLUGIN / "hooks" / "hooks.json")["hooks"]
    assert set(hooks) == {"SessionStart", "PreCompact", "PostToolUse"}
    for bloques in hooks.values():
        for bloque in bloques:
            for hook in bloque["hooks"]:
                assert hook["args"][0] == "${CLAUDE_PLUGIN_ROOT}/hooks/lanzador.py"
    mcp = _json(PLUGIN / ".mcp.json")["mcpServers"]["certeza"]
    assert mcp["command"] == "uvx" and f"certeza=={VERSION}" in mcp["args"]


@pytest.mark.skipif(shutil.which("claude") is None, reason="la CLI de Claude Code no esta instalada")
def test_claude_plugin_validate_pasa():
    r = subprocess.run(["claude", "plugin", "validate", str(PLUGIN)], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=300)
    assert r.returncode == 0, r.stdout[-2000:] + r.stderr[-2000:]


def test_lanzador_reconoce_la_marca_de_los_hooks_de_certeza():
    lanzador = _cargar("lanzador", PLUGIN / "hooks" / "lanzador.py")
    plantilla = (RAIZ / "plantilla" / "hooks-claude.json").read_text(encoding="utf-8")
    assert lanzador.MARCA_HOOK.search(plantilla)


def _proyecto_con_motor(carpeta):
    (carpeta / "memoria").mkdir(parents=True)
    (carpeta / "memoria" / "mem.py").write_text(
        "import sys\nfrom pathlib import Path\n"
        "Path('ejecutado.txt').write_text(' '.join(sys.argv[1:]), encoding='utf-8')\n", encoding="utf-8")
    return carpeta


def _ajuste_con_hook_de_certeza(ruta):
    ruta.parent.mkdir(parents=True, exist_ok=True)
    orden = "python -c \"'certeza-hook';import os,sys,runpy;\" session-start"
    ruta.write_text(json.dumps({"hooks": {"SessionStart": [{"hooks": [{"type": "command", "command": orden}]}]}}),
                    encoding="utf-8")


def _lanza(carpeta, hogar, evento="session-start", registrar=True, **extra):
    registro = hogar.parent / "proyectos-plugin.json"
    registro.write_text(json.dumps([{"nombre": carpeta.name, "ruta": str(carpeta)}] if registrar else []),
                        encoding="utf-8")
    extra.setdefault("CLAUDE_PROJECT_DIR", str(carpeta))
    env = _entorno(hogar, CERTEZA_PROYECTOS=str(registro), **extra)
    subprocess.run([sys.executable, str(PLUGIN / "hooks" / "lanzador.py"), evento],
                   cwd=carpeta, env=env, capture_output=True, text=True, timeout=120, check=True)
    marca = carpeta / "ejecutado.txt"
    return marca.read_text(encoding="utf-8") if marca.exists() else None


@pytest.mark.parametrize("ajuste", [".claude/settings.json", ".claude/settings.local.json"])
def test_no_duplica_si_el_proyecto_ya_tiene_hooks(tmp_path, ajuste):
    proyecto = _proyecto_con_motor(tmp_path / "proyecto")
    _ajuste_con_hook_de_certeza(proyecto / ajuste)
    assert _lanza(proyecto, tmp_path / "hogar") is None


def test_no_duplica_si_el_usuario_ya_tiene_hooks(tmp_path):
    proyecto = _proyecto_con_motor(tmp_path / "proyecto")
    hogar = tmp_path / "hogar"
    _ajuste_con_hook_de_certeza(hogar / ".claude" / "settings.json")
    assert _lanza(proyecto, hogar) is None


def test_sin_hooks_locales_el_plugin_ejecuta_el_motor(tmp_path):
    proyecto = _proyecto_con_motor(tmp_path / "proyecto")
    assert _lanza(proyecto, tmp_path / "hogar", evento="pre-compact") == "pre-compact"


def test_variable_de_desactivado_impide_ejecutar(tmp_path):
    proyecto = _proyecto_con_motor(tmp_path / "proyecto")
    assert _lanza(proyecto, tmp_path / "hogar", CERTEZA_PLUGIN_HOOKS="0") is None


def test_proyecto_no_registrado_no_ejecuta_su_motor(tmp_path):
    proyecto = _proyecto_con_motor(tmp_path / "descargado")
    assert _lanza(proyecto, tmp_path / "hogar", registrar=False) is None


def test_no_busca_motor_en_carpetas_superiores(tmp_path):
    padre = _proyecto_con_motor(tmp_path / "padre")
    hija = padre / "sub" / "hija"
    hija.mkdir(parents=True)
    env = _entorno(tmp_path / "hogar", CERTEZA_PROYECTOS=str(tmp_path / "reg.json"))
    env.pop("CLAUDE_PROJECT_DIR", None)
    (tmp_path / "reg.json").write_text(json.dumps([{"ruta": str(padre)}]), encoding="utf-8")
    subprocess.run([sys.executable, str(PLUGIN / "hooks" / "lanzador.py"), "session-start"],
                   cwd=hija, env=env, capture_output=True, text=True, timeout=120, check=True)
    assert not (padre / "ejecutado.txt").exists() and not (hija / "ejecutado.txt").exists()


def test_sin_memoria_no_hace_nada(tmp_path):
    carpeta = tmp_path / "sin-memoria"
    carpeta.mkdir()
    assert _lanza(carpeta, tmp_path / "hogar") is None


def test_subir_version_cubre_los_11_puntos():
    sv = _cargar("subir_version", RAIZ / "herramientas" / "subir_version.py")
    assert len(sv.LITERALES) + len(sv.REFERENCIAS) == 11
    rutas = {ruta for ruta, _ in sv.LITERALES}
    assert {"distribucion/mcpb/manifest.json", "distribucion/registro-mcp/server.json",
            "distribucion/claude-plugin/.claude-plugin/plugin.json"} <= rutas
    assert sv.comprobar(RAIZ, con_generados=False) == []


def test_pyproject_sin_dependencias_nuevas():
    texto = (RAIZ / "pyproject.toml").read_text(encoding="utf-8")
    assert re.search(r"(?m)^dependencies = \[\]$", texto)
    assert "[project.urls]" in texto and 'authors = [{ name = "certeza contributors" }]' in texto


def test_mcpb_siempre_en_lf():
    """El SHA-256 del .mcpb va fijo en registro-mcp/server.json: un checkout con CRLF (core.autocrlf en Windows)
    daria otro hash. .gitattributes obliga a LF en distribucion/mcpb/."""
    crlf = [p.relative_to(RAIZ).as_posix() for p in (DISTRIBUCION / "mcpb").rglob("*")
            if p.is_file() and "__pycache__" not in p.parts and b"\r\n" in p.read_bytes()]
    assert not crlf, crlf
