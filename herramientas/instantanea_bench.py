"""Crea una instantanea saneada del repositorio como etiqueta local snap-<sha12>. Nunca hace push.

Uso:
    python herramientas/instantanea_bench.py [--repo RUTA] [--ref REF]

Pasos:
1. Parte de REF (por defecto HEAD) y quita memoria/, CLAUDE.md y .claude/ en un indice temporal.
2. Crea un commit huerfano con autor anonimo y fechas fijas (mismo contenido, mismo sha).
3. Extrae ese commit en una carpeta temporal y corre tests/test_higiene_oss.py alli.
4. Solo si la higiene pasa, crea la etiqueta local snap-<sha12>. Si falla, no deja nada.
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
EXCLUIDOS = ["memoria", "CLAUDE.md", ".claude"]
AUTOR = "certeza-bench"
CORREO = "bench@example.invalid"
FECHA = "1970-01-01T00:00:00+0000"


def _git(repo: Path, args: list[str], extra: dict | None = None) -> str:
    env = os.environ.copy()
    env.update(extra or {})
    r = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, encoding="utf-8", env=env)
    if r.returncode != 0:
        raise RuntimeError(f"git {args[0]} fallo: {r.stderr.strip()}")
    return r.stdout.strip()


def _higiene(commit: str, repo: Path, tmp: Path) -> None:
    archivo = tmp / "instantanea.tar"
    with open(archivo, "wb") as salida:
        r = subprocess.run(["git", "-C", str(repo), "archive", "--format=tar", commit], stdout=salida,
                           stderr=subprocess.PIPE)
    if r.returncode != 0:
        raise RuntimeError(f"git archive fallo: {r.stderr.decode('utf-8', 'replace').strip()}")
    arbol = tmp / "arbol"
    arbol.mkdir()
    with tarfile.open(archivo) as tar:
        tar.extractall(arbol)
    if not (arbol / "tests" / "test_higiene_oss.py").is_file():
        raise RuntimeError("la instantanea no trae tests/test_higiene_oss.py")
    env = os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
                        "tests/test_higiene_oss.py"], cwd=str(arbol), capture_output=True, text=True,
                       encoding="utf-8", env=env)
    if r.returncode != 0:
        cola = "\n".join((r.stdout + r.stderr).strip().splitlines()[-15:])
        raise RuntimeError(f"la higiene no pasa, no se etiqueta nada:\n{cola}")


def crear(repo: Path, ref: str) -> tuple[str, str]:
    origen = _git(repo, ["rev-parse", "--verify", f"{ref}^{{commit}}"])
    identidad = {"GIT_AUTHOR_NAME": AUTOR, "GIT_AUTHOR_EMAIL": CORREO, "GIT_AUTHOR_DATE": FECHA,
                 "GIT_COMMITTER_NAME": AUTOR, "GIT_COMMITTER_EMAIL": CORREO, "GIT_COMMITTER_DATE": FECHA}
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        indice = {"GIT_INDEX_FILE": str(tmp / "indice")}
        _git(repo, ["read-tree", origen], indice)
        _git(repo, ["rm", "-r", "--cached", "-q", "--ignore-unmatch", "--", *EXCLUIDOS], indice)
        arbol = _git(repo, ["write-tree"], indice)
        commit = _git(repo, ["-c", "commit.gpgsign=false", "commit-tree", arbol, "-m", "instantanea saneada"],
                      {**indice, **identidad})
        _higiene(commit, repo, tmp)
    etiqueta = f"snap-{commit[:12]}"
    previa = _ref(repo, f"refs/tags/{etiqueta}")
    if previa and previa != commit:
        raise RuntimeError(f"la etiqueta {etiqueta} ya existe y apunta a otro commit")
    if not previa:
        _git(repo, ["update-ref", f"refs/tags/{etiqueta}", commit])
    return etiqueta, commit


def _ref(repo: Path, nombre: str) -> str:
    r = subprocess.run(["git", "-C", str(repo), "rev-parse", "-q", "--verify", nombre],
                       capture_output=True, text=True, encoding="utf-8")
    return r.stdout.strip() if r.returncode == 0 else ""


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Crea la etiqueta snap-<sha12> de una instantanea saneada.")
    parser.add_argument("--repo", type=Path, default=RAIZ, help="Repositorio de origen (por defecto, este)")
    parser.add_argument("--ref", default="HEAD", help="Commit de origen (por defecto HEAD)")
    args = parser.parse_args(argv)
    try:
        etiqueta, commit = crear(args.repo, args.ref)
    except RuntimeError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    print(f"Etiqueta local {etiqueta} -> {commit}. No se ha subido nada.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
