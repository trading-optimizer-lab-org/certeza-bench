"""Cobertura restante: sincronizar.sh (A4), codigos de salida (A6), reglas semanticas (A11),
licencia del reranker (A15), modelos verificados (M8) y registro concurrente (M11)."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

import registro
from conftest import RAIZ, buscar_bash, crear_proyecto


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True).stdout


@pytest.mark.skipif(buscar_bash() is None or shutil.which("git") is None, reason="requiere bash y git")
def test_a4_sincronizar_no_sube_texto_plano_a_remoto_no_verificado(tmp_path):
    bash_exe = buscar_bash() or "bash"
    remoto = tmp_path / "remoto.git"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(remoto))
    p = crear_proyecto(tmp_path, "p")
    _git(p, "init", "-q", "-b", "main")
    _git(p, "config", "user.email", "t@t")
    _git(p, "config", "user.name", "t")
    _git(p, "remote", "add", "origin", str(remoto))
    (p / "README.md").write_text("x\n", encoding="utf-8")
    _git(p, "add", "README.md")
    _git(p, "commit", "-q", "-m", "inicial")
    _git(p, "push", "-q", "origin", "main")
    shutil.copy2(RAIZ / "plantilla" / "sincronizar.sh", p / "memoria" / "sincronizar.sh")
    base = _git(remoto, "rev-parse", "main").strip()
    env = {k: v for k, v in os.environ.items() if k != "CERTEZA_GIT_PUSH_SIN_VERIFICAR"}
    subprocess.run([bash_exe, "memoria/sincronizar.sh"], cwd=p, env=env, check=True)
    assert "memoria:" in _git(p, "log", "-1", "--format=%s"), "el commit local si se hace"
    assert _git(remoto, "rev-parse", "main").strip() == base, "no se sube a un remoto que no es GitHub privado verificado"
    env["CERTEZA_GIT_PUSH_SIN_VERIFICAR"] = "1"
    (p / "memoria" / "estado.md").write_text("# Estado\n- cambio\n", encoding="utf-8")
    subprocess.run([bash_exe, "memoria/sincronizar.sh"], cwd=p, env=env, check=True)
    assert _git(remoto, "rev-parse", "main").strip() != base, "con la exencion explicita si se sube"


def _repo_sincronizar(tmp_path: Path) -> tuple[Path, Path]:
    remoto = tmp_path / "remoto.git"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(remoto))
    p = crear_proyecto(tmp_path, "p")
    _git(p, "init", "-q", "-b", "main")
    _git(p, "config", "user.email", "t@t")
    _git(p, "config", "user.name", "t")
    _git(p, "remote", "add", "origin", str(remoto))
    (p / "README.md").write_text("x\n", encoding="utf-8")
    shutil.copy2(RAIZ / "plantilla" / "sincronizar.sh", p / "memoria" / "sincronizar.sh")
    _git(p, "add", "-A")
    _git(p, "commit", "-q", "-m", "inicial")
    _git(p, "push", "-q", "origin", "main")
    return p, remoto


def _sincronizar(p: Path, **extra_env) -> None:
    env = dict(os.environ, **extra_env)
    subprocess.run([buscar_bash() or "bash", "memoria/sincronizar.sh"], cwd=p, env=env, check=True)


@pytest.mark.skipif(buscar_bash() is None or shutil.which("git") is None, reason="requiere bash y git")
def test_a5_sin_rutas_no_toca_el_resto_del_repo(tmp_path):
    p, _ = _repo_sincronizar(tmp_path)
    (p / ".gitignore").write_text("memoria/\nCLAUDE.md\nAGENTS.md\n", encoding="utf-8")
    _git(p, "rm", "-r", "-q", "--cached", "memoria", "CLAUDE.md", "AGENTS.md")
    _git(p, "add", ".gitignore")
    _git(p, "commit", "-q", "-m", "ignorar memoria")
    (p / "README.md").write_text("cambio del usuario sin guardar\n", encoding="utf-8")
    (p / "otro.txt").write_text("nuevo\n", encoding="utf-8")
    antes = _git(p, "rev-parse", "HEAD")
    _sincronizar(p)
    assert _git(p, "rev-parse", "HEAD") == antes, "sin rutas propias no se hace ningun commit"
    assert "README.md" in _git(p, "status", "--porcelain") and "otro.txt" in _git(p, "status", "--porcelain")


@pytest.mark.skipif(buscar_bash() is None or shutil.which("git") is None, reason="requiere bash y git")
@pytest.mark.parametrize("ruta,texto,bloquea", [
    ("memoria/estado.md", "- clave AIza" + "B" * 35 + "\n", True),
    ("memoria/estado.md", "- slack xoxb-1234567890-abcdefghij\n", True),
    ("memoria/estado.md", "- anthropic sk-ant-api03-" + "x" * 24 + "\n", True),
    ("memoria/estado.md", "- password: Sup3rS3cretValue9\n", True),
    ("memoria/notas/copia-mem.py", "T = 'ghp_" + "a" * 36 + "'\n", True),
    ("memoria/estado.md", "- token: pendiente de revisar con el proveedor\n", False),
    ("memoria/estado.md", "- password: VARIABLE_DE_ENTORNO_X\n", False),
])
def test_a5_barrera_de_secretos(tmp_path, ruta, texto, bloquea):
    p, _ = _repo_sincronizar(tmp_path)
    (p / ruta).write_text(texto, encoding="utf-8")
    antes = _git(p, "rev-parse", "HEAD")
    _sincronizar(p)
    assert (_git(p, "rev-parse", "HEAD") == antes) is bloquea


@pytest.mark.skipif(buscar_bash() is None or shutil.which("git") is None, reason="requiere bash y git")
def test_a5_no_rebasa_con_cambios_ajenos_sin_guardar(tmp_path):
    p, remoto = _repo_sincronizar(tmp_path)
    otro = tmp_path / "otro"
    _git(tmp_path, "clone", "-q", str(remoto), str(otro))
    _git(otro, "config", "user.email", "t@t")
    _git(otro, "config", "user.name", "t")
    (otro / "nuevo.txt").write_text("remoto\n", encoding="utf-8")
    _git(otro, "add", "nuevo.txt")
    _git(otro, "commit", "-q", "-m", "remoto")
    _git(otro, "push", "-q", "origin", "main")
    (p / "README.md").write_text("trabajo a medias del usuario\n", encoding="utf-8")
    (p / "memoria" / "estado.md").write_text("# Estado\n- cambio\n", encoding="utf-8")
    _sincronizar(p, CERTEZA_GIT_PUSH_SIN_VERIFICAR="1")
    assert "memoria:" in _git(p, "log", "-1", "--format=%s"), "lo de memoria si se guarda en local"
    assert (p / "README.md").read_text(encoding="utf-8") == "trabajo a medias del usuario\n"
    assert not (p / "nuevo.txt").exists(), "no se rebasa por encima de cambios ajenos sin guardar"
    assert _git(p, "stash", "list") == ""


def test_subprocesos_usan_gh_falso_y_no_hay_red():
    import socket

    gh = shutil.which("gh")
    assert gh and "gh_falso" in gh, gh
    r = subprocess.run(["gh", "auth", "token"], capture_output=True, text=True, timeout=10)
    assert r.returncode != 0 and r.stdout.strip() == ""
    with pytest.raises(OSError, match="bloqueada"):
        socket.create_connection(("192.0.2.1", 443), timeout=1)


def test_a6_cli_nube_sync_codigos_de_salida(tmp_path):
    p = crear_proyecto(tmp_path, "p")
    cmd = [sys.executable, str(RAIZ / "certeza.py"), "nube", "sync", "--carpeta", str(p)]
    # El subproceso hereda el PATH con el gh falso de conftest: nunca pide el token real.
    assert "gh_falso" in (shutil.which("gh") or "")
    r = subprocess.run(cmd, capture_output=True, text=True, env=dict(os.environ))
    assert r.returncode == 4 and "Falta configurar" in r.stdout
    r2 = subprocess.run(cmd + ["--silencioso"], capture_output=True, text=True, env=dict(os.environ))
    assert r2.returncode == 0 and r2.stdout == "", "en modo hook no molesta si no hay nube"


def test_a11_reglas_explicitas_de_la_capa_semantica(motor):
    assert motor._sem_fields("nota", "t", "", "s", "corto")[1] == 0
    assert motor._sem_fields("decision", "t", "", "s", "x")[1] == 1
    assert motor._sem_fields("estado", "estado", "", "En curso", "Migracion de la base de datos a la nube")[1] == 1


def test_a15_reranker_no_comercial_solo_con_peticion_expresa(tmp_path, motor, monkeypatch):
    d = tmp_path / "models" / "jina-reranker-v2-base-multilingual"
    (d / "onnx").mkdir(parents=True)
    (d / "tokenizer.json").write_text("{}", encoding="utf-8")
    (d / "onnx" / "model_int8.onnx").write_bytes(b"x")
    monkeypatch.setattr(motor, "MODELS_DIR", tmp_path / "models")
    assert motor._pick({}, "MEM_RERANKER", "reranker", motor.RERANK_MODELS, 6) is None
    spec = motor._pick({"reranker": "jina-reranker-v2-base-multilingual"}, "MEM_RERANKER", "reranker",
                       motor.RERANK_MODELS, 6)
    assert spec and spec[5] == "CC-BY-NC-4.0"
    from nube import modelos

    assert all(s["licencia"] != "CC-BY-NC-4.0" for s in modelos.PROFILES["completo"] + modelos.PROFILES["ligero"])


def test_m8_modelos_verificados_por_hash(tmp_path):
    from nube import modelos

    contenido = b"modelo de prueba"
    spec = {"carpeta": "m", "repo": "x/y", "revision": "abc", "licencia": "MIT",
            "archivos": {"onnx/model.onnx": hashlib.sha256(contenido).hexdigest()}}
    descargas = []

    def bajar(repo, rel, revision, local_dir):
        assert revision == "abc", "se pide la revision fijada"
        p = Path(local_dir) / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(contenido)
        descargas.append(p)
        return str(p)

    assert modelos.install_from_hf(spec, downloader=bajar) == ["onnx/model.onnx"]
    destino = modelos.models_dir() / "m" / "onnx" / "model.onnx"
    assert destino.read_bytes() == contenido
    assert json.loads((modelos.models_dir() / "m" / modelos.MANIFEST).read_text())["revision"] == "abc"
    assert modelos.install_from_hf(spec, downloader=bajar) == [], "ya instalado y verificado"
    malo = dict(spec, archivos={"onnx/otro.onnx": "0" * 64})
    with pytest.raises(modelos.ModeloError, match="Hash incorrecto"):
        modelos.install_from_hf(malo, downloader=bajar)
    assert not (modelos.models_dir() / "m" / "onnx" / "otro.onnx").exists()
    a, b = modelos.unique_tmp(destino), modelos.unique_tmp(destino)
    assert a != b and a.parent == destino.parent


def test_m11_registro_con_escrituras_concurrentes(tmp_path):
    carpetas = [crear_proyecto(tmp_path, f"p{i}") for i in range(12)]
    with ThreadPoolExecutor(max_workers=12) as ex:
        list(ex.map(lambda c: registro.asignar_remote_id(c), carpetas))
    lista = registro.cargar_proyectos()
    assert len(lista) == 12 and len({p["remote_id"] for p in lista}) == 12
    assert registro.colisiones_registro() == {}


def test_m11_registro_danado_no_se_trata_como_vacio(tmp_path):
    Path(os.environ["CERTEZA_PROYECTOS"]).write_text("[{roto", encoding="utf-8")
    with pytest.raises(registro.RegistroError):
        registro.cargar_proyectos()


@pytest.mark.skipif(buscar_bash() is None or shutil.which("git") is None, reason="requiere bash y git")
@pytest.mark.parametrize("texto,bloquea", [
    ("token: sk-ant-api03-" + "a" * 30 + "\n", True),
    ("Nota normal sin claves.\n", False),
])
def test_a5_barrera_de_secretos_ve_notas_utf16(tmp_path, texto, bloquea):
    """git trata UTF-16 (la redireccion `>` de Windows PowerShell 5) como binario: el filtro debe verlo igual."""
    p, _ = _repo_sincronizar(tmp_path)
    (p / "memoria" / "notas" / "ps.md").write_text(texto, encoding="utf-16")
    antes = _git(p, "rev-parse", "HEAD")
    _sincronizar(p)
    assert (_git(p, "rev-parse", "HEAD") == antes) is bloquea
