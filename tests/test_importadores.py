"""Importadores F08 y F09: todo entra en cuarentena, zips seguros, sin duplicados, memoria de Codex una sola vez."""
from __future__ import annotations

import json
import stat
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

from conftest import RAIZ
from importadores import importar
from importadores.seguridad import ImportacionError
from ingesta import dir_ingesta

FIX = RAIZ / "tests" / "fixtures" / "importadores"
NOTAS = Path("memoria") / "notas" / "importados"
FORMATOS = [
    ("chatgpt", "chatgpt/conversations.json"),
    ("claude", "claude/conversations.json"),
    ("notion", "notion"),
    ("mem0", "mem0/memorias.json"),
    ("reglas", "reglas"),
    ("codex", "codex/memoria.md"),
]


def _notas(root: Path) -> list[Path]:
    d = root / NOTAS
    return sorted(d.glob("*.md")) if d.is_dir() else []


def _estado(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}


def _zip(tmp: Path, entradas) -> Path:
    ruta = tmp / "origen.zip"
    with zipfile.ZipFile(ruta, "w", zipfile.ZIP_DEFLATED) as zf:
        for nombre, dato in entradas:
            zf.writestr(nombre, dato)
    return ruta


@pytest.mark.parametrize("tipo, rel", FORMATOS)
def test_todo_entra_en_cuarentena(proyecto, tipo, rel):
    res = importar(proyecto, tipo, FIX / rel)
    notas = _notas(proyecto)
    assert len(notas) == len(res["creadas"]) and notas
    for p in notas:
        texto = p.read_text(encoding="utf-8")
        assert texto.startswith("---\nconfianza: cuarentena\n"), p.name
        assert "confianza: verificada" not in texto


def test_notion_cuenta_paginas_y_filas(proyecto):
    res = importar(proyecto, "notion", FIX / "notion")
    assert len(res["creadas"]) == 3  # una pagina .md y dos filas del CSV


def test_reglas_cuenta_los_tres_archivos_y_marca_el_agente(proyecto):
    res = importar(proyecto, "reglas", FIX / "reglas")
    assert len(res["creadas"]) == 3
    texto = "".join(p.read_text(encoding="utf-8") for p in _notas(proyecto))
    assert "agente: cursor" in texto and "agente: claude" in texto


def test_chatgpt_recorre_la_rama_sin_el_mensaje_de_sistema(proyecto):
    importar(proyecto, "chatgpt", FIX / "chatgpt/conversations.json")
    texto = next(p for p in _notas(proyecto) if "plan-de-viaje" in p.name).read_text(encoding="utf-8")
    assert "Quiero organizar un viaje a Lisboa" in texto
    assert "Puedo ayudarte" in texto


def test_zip_de_chatgpt_se_lee_como_el_json(proyecto, tmp_path):
    datos = (FIX / "chatgpt/conversations.json").read_bytes()
    origen = _zip(tmp_path, [("export/conversations.json", datos)])
    res = importar(proyecto, "chatgpt", origen)
    assert len(res["creadas"]) == 2


@pytest.mark.parametrize("nombre", ["../../evil.md", "..\\..\\evil.md", "/abs/evil.md", "C:/evil.md", "C:\\evil.md"])
def test_zip_slip_se_rechaza(proyecto, tmp_path, nombre):
    origen = _zip(tmp_path, [(nombre, "# malo\n")])
    with pytest.raises(ImportacionError):
        importar(proyecto, "reglas", origen)
    assert not _notas(proyecto)
    assert not (tmp_path / "evil.md").exists()


def test_enlace_simbolico_dentro_del_zip_se_rechaza(proyecto, tmp_path):
    info = zipfile.ZipInfo("enlace.md")
    info.external_attr = (stat.S_IFLNK | 0o777) << 16
    origen = _zip(tmp_path, [(info, "/etc/passwd")])
    with pytest.raises(ImportacionError, match="Enlace"):
        importar(proyecto, "reglas", origen)


def test_bomba_de_compresion_se_rechaza(proyecto, tmp_path):
    origen = _zip(tmp_path, [("bomba.md", b"\0" * (2 * 1024 * 1024))])
    with pytest.raises(ImportacionError, match="bomba"):
        importar(proyecto, "reglas", origen)


def test_zip_que_supera_el_tope_descomprimido_se_rechaza(proyecto, tmp_path):
    origen = _zip(tmp_path, [(f"parte{i}.txt", b"\0" * (20 * 1024 * 1024)) for i in range(3)])
    with pytest.raises(ImportacionError, match="tope"):
        importar(proyecto, "reglas", origen)


def test_repetir_la_importacion_no_duplica(proyecto):
    origen = FIX / "chatgpt/conversations.json"
    primera = importar(proyecto, "chatgpt", origen)
    estado = _estado(proyecto)
    segunda = importar(proyecto, "chatgpt", origen)
    assert segunda["creadas"] == []
    assert sorted(segunda["duplicadas"]) == sorted(primera["creadas"])
    assert _estado(proyecto) == estado


def test_no_sobrescribe_una_nota_existente(proyecto):
    origen = FIX / "mem0/memorias.json"
    sim = importar(proyecto, "mem0", origen, simular=True)
    ruta = proyecto / sim["creadas"][0]
    ruta.parent.mkdir(parents=True)
    ruta.write_text("nota propia\n", encoding="utf-8")
    res = importar(proyecto, "mem0", origen)
    assert ruta.read_text(encoding="utf-8") == "nota propia\n"
    assert sim["creadas"][0] in res["duplicadas"]


def test_memoria_de_codex_se_importa_una_sola_vez(proyecto):
    origen = FIX / "codex/memoria.md"
    primera = importar(proyecto, "codex", origen)
    assert primera["creadas"] and not primera["ya_importada"]
    estado = _estado(proyecto)
    segunda = importar(proyecto, "codex", origen)
    assert segunda["ya_importada"] is True
    assert segunda["creadas"] == [] and segunda["fecha_previa"]
    assert _estado(proyecto) == estado
    assert (dir_ingesta(proyecto) / "importados-codex.json").is_file()


@pytest.mark.parametrize("tipo, rel", [("chatgpt", "chatgpt/conversations.json"), ("codex", "codex/memoria.md")])
def test_simular_no_escribe_nada(proyecto, tipo, rel):
    antes = _estado(proyecto)
    res = importar(proyecto, tipo, FIX / rel, simular=True)
    assert res["creadas"]
    assert _estado(proyecto) == antes
    assert not (proyecto / NOTAS).exists()
    assert not dir_ingesta(proyecto).exists()


def test_los_secretos_se_tapan_antes_de_escribir(proyecto):
    importar(proyecto, "mem0", FIX / "mem0/memorias.json")
    texto = "".join(p.read_text(encoding="utf-8") for p in _notas(proyecto))
    assert "sintetica123456" not in texto


def _cli(proyecto, *extra) -> subprocess.CompletedProcess:
    cmd = [sys.executable, str(RAIZ / "certeza.py"), "importar", *extra, "--carpeta", str(proyecto)]
    return subprocess.run(cmd, capture_output=True, text=True, timeout=120, cwd=str(RAIZ))


def test_cli_simular_en_json_no_escribe(proyecto):
    antes = _estado(proyecto)
    r = _cli(proyecto, str(FIX / "mem0/memorias.json"), "--tipo", "mem0", "--simular", "--json")
    assert r.returncode == 0, r.stderr
    datos = json.loads(r.stdout)
    assert datos["simulacion"] is True and len(datos["creadas"]) == 2
    assert _estado(proyecto) == antes


def test_cli_avisa_si_la_memoria_de_codex_ya_se_importo(proyecto):
    args = [str(FIX / "codex/memoria.md"), "--tipo", "codex"]
    assert _cli(proyecto, *args).returncode == 0
    r = _cli(proyecto, *args)
    assert r.returncode == 0, r.stderr
    assert "ya se importo" in r.stdout
