"""Integracion de las herramientas del lote (L01): puerta_lote, subir_version e instantanea_bench.

Todo corre sobre repositorios y copias temporales. Ninguna prueba hace push ni toca el repositorio real.
"""
from __future__ import annotations

import fnmatch
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]
HERR = RAIZ / "herramientas"
PUERTA = HERR / "puerta_lote.py"
SUBIR = HERR / "subir_version.py"
INSTANTANEA = HERR / "instantanea_bench.py"
LOTES = HERR / "lotes.json"
HIGIENE = RAIZ / "tests" / "test_higiene_oss.py"
LOTES_DEL_PLAN = [
    "L00", "L01", "L02", "L10", "L11", "L12", "L13", "L14", "L20", "L21", "L22", "L30", "L31", "L32", "L33",
    "L40", "L41", "L42", "L50", "L51", "L52", "L53", "L54", "L55", "L60", "L61", "L62", "L63", "L64",
    "R1", "R2", "R3",
]
PROTEGIDOS = ["plantilla/seccion-memoria.md", "tests/conftest.py", "memoria/estado.md",
              "plantilla/mem.py", "memoria/_mem_motor.py"]
ARCHIVOS_VERSION = ["pyproject.toml", "ensamblar_mem.py", "mcp_tools.py", "mcp_server.py",
                    "servidor/pyproject.toml", "plantilla/mem.py", "plantilla/mem_lanzador.py",
                    "memoria/_mem_motor.py", "memoria/mem.py", "herramientas/subir_version.py",
                    "distribucion/mcpb/manifest.json", "distribucion/registro-mcp/server.json",
                    "distribucion/claude-plugin/.claude-plugin/plugin.json"]
# Se arma en tiempo de ejecucion para que este archivo no contenga la ruta personal que vigila la higiene.
RUTA_PERSONAL = "C:" + "\\Users\\" + "HP\\certeza"


def _correr(argv: list[str], cwd: Path | None = None) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONUTF8"] = "1"
    return subprocess.run([sys.executable, *argv], cwd=str(cwd) if cwd else None, env=env,
                          capture_output=True, text=True, encoding="utf-8")


def _git(repo: Path, *args: str) -> str:
    cmd = ["git", "-c", "core.autocrlf=false", "-c", "commit.gpgsign=false",
           "-c", "user.name=prueba", "-c", "user.email=prueba@example.invalid", "-C", str(repo), *args]
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", check=True).stdout.strip()


def _escribir(repo: Path, archivos: dict[str, str]) -> None:
    for rel, texto in archivos.items():
        ruta = repo / rel
        ruta.parent.mkdir(parents=True, exist_ok=True)
        ruta.write_bytes(texto.encode("utf-8"))


def _repo_con_base(tmp: Path) -> Path:
    repo = tmp / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    _escribir(repo, {"certeza.py": "# base\n"})
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "base")
    _git(repo, "tag", "base-prueba")
    return repo


def _commit(repo: Path, archivos: dict[str, str]) -> None:
    _escribir(repo, archivos)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "cambio")


def _puerta(repo: Path, lote: str) -> subprocess.CompletedProcess:
    return _correr([str(PUERTA), "--lote", lote, "--base", "base-prueba", "--repo", str(repo)])


# puerta_lote

def test_lote_con_solo_sus_archivos_pasa(tmp_path):
    repo = _repo_con_base(tmp_path)
    _commit(repo, {"tests/test_golden_salida.py": "# x\n", "herramientas/lotes.json": "{}\n"})
    r = _puerta(repo, "L01")
    assert r.returncode == 0, r.stdout + r.stderr


def test_archivo_fuera_del_lote_se_rechaza(tmp_path):
    repo = _repo_con_base(tmp_path)
    _commit(repo, {"certeza.py": "# cambiado\n"})
    r = _puerta(repo, "L01")
    assert r.returncode == 1
    assert "FUERA DEL LOTE L01: certeza.py" in r.stdout


@pytest.mark.parametrize("protegido", PROTEGIDOS)
def test_archivos_protegidos_se_rechazan(tmp_path, protegido):
    repo = _repo_con_base(tmp_path)
    _commit(repo, {protegido: "x\n"})
    r = _puerta(repo, "R1")
    assert r.returncode == 1
    assert f"PROTEGIDO (nunca lo toca un lote): {protegido}" in r.stdout


def test_lote_desconocido_da_error(tmp_path):
    repo = _repo_con_base(tmp_path)
    _commit(repo, {"certeza.py": "x\n"})
    r = _puerta(repo, "L99")
    assert r.returncode == 2 and "lote desconocido" in r.stderr


def test_base_inexistente_da_error(tmp_path):
    repo = _repo_con_base(tmp_path)
    r = _correr([str(PUERTA), "--lote", "L01", "--base", "no-existe", "--repo", str(repo)])
    assert r.returncode == 2


def test_lotes_json_lista_todos_los_lotes_del_plan():
    datos = json.loads(LOTES.read_text(encoding="utf-8"))
    assert sorted(datos["lotes"]) == sorted(LOTES_DEL_PLAN)


def test_ningun_lote_lista_un_archivo_protegido():
    datos = json.loads(LOTES.read_text(encoding="utf-8"))
    for lote, patrones in datos["lotes"].items():
        assert patrones, f"{lote} no lista ningun archivo"
        for patron in patrones:
            for ruta in PROTEGIDOS:
                assert not fnmatch.fnmatchcase(ruta, patron), f"{lote} lista un protegido: {patron}"


# subir_version

def _copia_de_version(tmp: Path) -> Path:
    dst = tmp / "copia"
    for rel in ARCHIVOS_VERSION:
        if not (RAIZ / rel).is_file():  # memoria/ no va en la instantanea saneada de certeza-bench
            continue
        (dst / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(RAIZ / rel, dst / rel)
    shutil.copytree(RAIZ / "motor", dst / "motor", ignore=shutil.ignore_patterns("__pycache__"))
    return dst


def test_check_del_repositorio_real_da_cero():
    r = _correr([str(SUBIR), "--check"], cwd=RAIZ)
    assert r.returncode == 0, r.stdout + r.stderr


def test_subir_version_reescribe_los_puntos_en_una_copia(tmp_path):
    copia = _copia_de_version(tmp_path)
    r = _correr([str(copia / "herramientas" / "subir_version.py"), "--version", "0.2.0"])
    assert r.returncode == 0, r.stdout + r.stderr
    assert 'version = "0.2.0"' in (copia / "pyproject.toml").read_text(encoding="utf-8")
    servidor = (copia / "servidor" / "pyproject.toml").read_text(encoding="utf-8")
    assert "certeza==0.2.0" in servidor and "certeza[semantic]==0.2.0" in servidor
    assert 'VERSION = "0.2.0"' in (copia / "motor" / "_version.py").read_text(encoding="utf-8")
    assert 'MOTOR_VERSION = "0.2.0"' in (copia / "motor" / "_cabecera.py").read_text(encoding="utf-8")
    assert 'MOTOR_VERSION = "0.2.0"' in (copia / "plantilla" / "mem.py").read_text(encoding="utf-8")
    r = _correr([str(copia / "herramientas" / "subir_version.py"), "--check"])
    assert r.returncode == 0, r.stdout + r.stderr


def test_subir_version_detecta_un_punto_desincronizado(tmp_path):
    copia = _copia_de_version(tmp_path)
    ruta = copia / "motor" / "_version.py"
    texto = ruta.read_text(encoding="utf-8")
    nuevo = re.sub(r'(?m)^VERSION = "[^"]+"', 'VERSION = "9.9.9"', texto)  # sea cual sea la version actual
    assert nuevo != texto
    ruta.write_text(nuevo, encoding="utf-8")
    r = _correr([str(copia / "herramientas" / "subir_version.py"), "--check"])
    assert r.returncode == 1
    assert "motor/_version.py" in r.stderr


def test_subir_version_rechaza_una_version_mal_formada(tmp_path):
    copia = _copia_de_version(tmp_path)
    antes = (copia / "pyproject.toml").read_bytes()
    r = _correr([str(copia / "herramientas" / "subir_version.py"), "--version", "1.2"])
    assert r.returncode == 2
    assert (copia / "pyproject.toml").read_bytes() == antes


def test_subir_version_restaura_todo_si_el_ensamblado_falla(tmp_path):
    copia = _copia_de_version(tmp_path)
    tocados = ["pyproject.toml", "motor/_version.py", "motor/_cabecera.py", "servidor/pyproject.toml",
               "plantilla/mem.py", "memoria/_mem_motor.py"]
    tocados = [rel for rel in tocados if (copia / rel).is_file()]
    antes = {rel: (copia / rel).read_bytes() for rel in tocados}
    (copia / "motor" / "huerfano.py").write_text("X = 1\n", encoding="utf-8")  # modulo no registrado
    r = _correr([str(copia / "herramientas" / "subir_version.py"), "--version", "0.2.0"])
    assert r.returncode == 1 and "ERROR" in r.stderr
    assert {rel: (copia / rel).read_bytes() for rel in tocados} == antes


# instantanea_bench

def _repo_para_instantanea(tmp: Path, extra: dict[str, str]) -> Path:
    repo = tmp / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    (repo / "tests").mkdir()
    shutil.copy2(HIGIENE, repo / "tests" / "test_higiene_oss.py")
    _escribir(repo, {"AGENTS.md": "# Proyecto\n", **extra})
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "origen")
    return repo


def test_instantanea_etiqueta_sin_memoria_y_sin_push(tmp_path):
    repo = _repo_para_instantanea(tmp_path, {
        "memoria/estado.md": RUTA_PERSONAL + "\n",
        "CLAUDE.md": "privado\n",
        ".claude/settings.json": "{}\n",
        "notas.md": "Texto neutro.\n",
    })
    bare = tmp_path / "origen.git"
    subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True)
    _git(repo, "remote", "add", "origin", str(bare))

    r = _correr([str(INSTANTANEA), "--repo", str(repo)])
    assert r.returncode == 0, r.stdout + r.stderr

    etiquetas = _git(repo, "tag", "--list", "snap-*").split()
    assert len(etiquetas) == 1
    etiqueta = etiquetas[0]
    assert re.fullmatch(r"snap-[0-9a-f]{12}", etiqueta)
    commit = _git(repo, "rev-parse", f"{etiqueta}^{{commit}}")
    assert etiqueta == "snap-" + commit[:12]

    archivos = _git(repo, "ls-tree", "-r", "--name-only", etiqueta).splitlines()
    assert "AGENTS.md" in archivos and "tests/test_higiene_oss.py" in archivos
    assert not [a for a in archivos if a.startswith(("memoria/", ".claude/")) or a == "CLAUDE.md"]
    assert _git(repo, "log", "-1", "--format=%an <%ae>|%P", etiqueta) == "certeza-bench <bench@example.invalid>|"
    assert _git(bare, "for-each-ref") == ""


def test_instantanea_es_repetible(tmp_path):
    repo = _repo_para_instantanea(tmp_path, {"notas.md": "Texto neutro.\n"})
    primera = _correr([str(INSTANTANEA), "--repo", str(repo)])
    segunda = _correr([str(INSTANTANEA), "--repo", str(repo)])
    assert primera.returncode == 0 and segunda.returncode == 0, primera.stderr + segunda.stderr
    assert len(_git(repo, "tag", "--list", "snap-*").split()) == 1


def test_instantanea_no_etiqueta_si_la_higiene_falla(tmp_path):
    repo = _repo_para_instantanea(tmp_path, {"notas.md": "Ruta: " + RUTA_PERSONAL + "\n"})
    r = _correr([str(INSTANTANEA), "--repo", str(repo)])
    assert r.returncode == 1 and "higiene" in r.stderr
    assert _git(repo, "tag", "--list", "snap-*") == ""
