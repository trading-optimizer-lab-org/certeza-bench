"""Arreglos criticos 2026-12-08: worker unico, Word sin librerias, AGENTS.md indexado,
cabeceras de tabla en pasajes y pulso privado/local."""
from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import time
import zipfile
from pathlib import Path

import pytest

import federacion
from conftest import RAIZ, crear_proyecto

MEM_PY = RAIZ / "plantilla" / "mem.py"
W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'


def docx_minimo(path: Path) -> None:
    """Word valido hecho a mano: estilo con id espanol ("Ttulo1") y una tabla."""
    run = lambda t: f"<w:r><w:t xml:space=\"preserve\">{t}</w:t></w:r>"  # noqa: E731
    celda = lambda t: f"<w:tc><w:p>{run(t)}</w:p></w:tc>"  # noqa: E731
    doc = (f'<?xml version="1.0" encoding="UTF-8"?><w:document {W}><w:body>'
           f'<w:p><w:pPr><w:pStyle w:val="Ttulo1"/></w:pPr>{run("Garantias")}</w:p>'
           f'<w:p>{run("La garantia de las bombas hidraulicas dura ")}{run("treinta meses.")}</w:p>'
           f'<w:tbl><w:tr>{celda("pieza")}{celda("proveedor")}</w:tr>'
           f'<w:tr>{celda("valvula")}{celda("Hidraulicas Tormes")}</w:tr></w:tbl>'
           '</w:body></w:document>')
    styles = (f'<w:styles {W}><w:style w:type="paragraph" w:styleId="Ttulo1">'
              '<w:name w:val="heading 1"/></w:style></w:styles>')
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("word/document.xml", doc)
        z.writestr("word/styles.xml", styles)


# --- a) un solo worker semantico por maquina -------------------------------------------------
def _env_worker(state_p: Path) -> dict:
    env = dict(os.environ)
    for v in ("MEM_NO_WORKER", "MEM_NO_SEMANTIC", "MEM_IS_WORKER"):
        env.pop(v, None)
    env["MEM_WORKER_STATE"] = str(state_p)
    env["MEM_WORKER_IDLE_S"] = "20"
    return env


def test_worker_sale_sin_cargar_onnx_si_otro_tiene_el_candado(tmp_path, motor, monkeypatch):
    state_p = tmp_path / "w" / "semantic-worker.json"
    monkeypatch.setenv("MEM_WORKER_STATE", str(state_p))
    monkeypatch.setattr(motor, "_load_onnx", lambda *a: pytest.fail("no debe cargar ONNX"))
    vivo = motor._worker_alive_lock()
    assert vivo.acquire()
    try:
        t0 = time.monotonic()
        assert motor._run_semantic_worker(idle_s=30) is False
        assert time.monotonic() - t0 < 1.0 and not state_p.exists()
        # Igual como proceso aparte (lo que lanza _ensure_worker): sale con 0 al momento.
        r = subprocess.run([sys.executable, str(MEM_PY), "_semantic-worker", "--idle", "30"],
                           env=_env_worker(state_p), timeout=30)
        assert r.returncode == 0 and not state_p.exists()
    finally:
        vivo.release()


def test_arranque_en_frio_concurrente_crea_un_solo_worker(tmp_path):
    state_p = tmp_path / "w" / "semantic-worker.json"
    env = _env_worker(state_p)
    codigo = ("import importlib.util,json,sys;"
              "s=importlib.util.spec_from_file_location('m',sys.argv[1]);m=importlib.util.module_from_spec(s);"
              "s.loader.exec_module(m);st=m._ensure_worker(timeout_start=10);print(json.dumps(st and st['pid']))")
    procs = [subprocess.Popen([sys.executable, "-c", codigo, str(MEM_PY)], env=env, stdout=subprocess.PIPE,
                              text=True) for _ in range(6)]
    try:
        pids = {json.loads(p.communicate(timeout=60)[0].strip() or "null") for p in procs}
        assert len(pids) == 1 and None not in pids, pids
    finally:
        subprocess.run([sys.executable, str(MEM_PY), "_semantic-worker", "--stop"], env=env, timeout=30)


# --- b) Word sin python-docx -----------------------------------------------------------------
def test_docx_nativo_sin_python_docx(motor, tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "docx", None)
    p = tmp_path / "garantias.docx"
    docx_minimo(p)
    secciones, aviso = motor._extract_doc_sections(p, p.read_bytes())
    assert aviso is None
    d = dict(secciones)
    assert d["Garantias"] == "La garantia de las bombas hidraulicas dura treinta meses."
    assert "Hidraulicas Tormes" in d["Tabla 1"]


# --- c) AGENTS.md del proyecto en el indice, sin el bloque gestionado ------------------------
def test_agents_md_indexado_sin_bloque_certeza(proyecto, motor):
    (proyecto / "AGENTS.md").write_text(
        "# Proyecto\n\n## Reglas\n- Las facturas se emiten siempre con serie ZQ y numeracion anual.\n\n"
        "<!-- certeza:seccion-memoria -->\n## Memoria\n- Usa mem.py ask antes de nada, ornitorrinco.\n"
        "<!-- /certeza:seccion-memoria -->\n", encoding="utf-8")
    out = motor.ask(proyecto, "serie de las facturas")
    assert out["top"] is not None and out["top"]["file"] == "AGENTS.md" and out["ids"][0].startswith("reg")
    con = sqlite3.connect(motor.index_path(proyecto))
    try:
        cuerpos = " ".join(b for (b,) in con.execute("SELECT body FROM docs WHERE file = 'AGENTS.md'"))
    finally:
        con.close()
    assert "serie ZQ" in cuerpos and "ornitorrinco" not in cuerpos and "certeza:seccion" not in cuerpos


def test_sin_agents_md_no_falla(proyecto, motor):
    (proyecto / "AGENTS.md").unlink()
    assert all(rel != "AGENTS.md" for rel, _, _ in motor.index_sources(proyecto.resolve(), {})[0])


# --- d) una cabecera de tabla sola no es un pasaje -------------------------------------------
def test_ask_se_abstiene_si_el_nombre_propio_no_sale_nunca(proyecto, motor):
    (proyecto / "AGENTS.md").write_text(
        "# Proyecto\n\n## Compatibilidad\n- La extension funciona en Chrome y en Brave de escritorio.\n"
        "- El proxy reenvia el trafico seguro al puerto 8443.\n", encoding="utf-8")
    out = motor.ask(proyecto, "¿La extension funciona en Safari de escritorio?")
    assert out["top"] is None and "Safari" in out["meta"]["abstencion"]
    assert motor.ask(proyecto, "¿La extension funciona en Brave de escritorio?")["top"] is not None
    # Inicio de frase y siglas no cuentan como nombre propio.
    assert motor.ask(proyecto, "¿Funciona la extension en escritorio?")["top"] is not None
    assert motor.ask(proyecto, "puerto al que reenvia HTTPS el proxy")["top"] is not None


def test_pasaje_de_cabecera_incluye_filas(motor):
    body = ("| zona de reparto | precio por kilo del envio urgente peninsular |\n"
            "| --- | --- |\n| norte | 3 EUR |\n| sur | 4 EUR |\n")
    texto = motor.extract_passage(body, "", {"precio", "kilo"})
    assert "norte | 3 EUR" in texto and "sur | 4 EUR" in texto
    assert len(texto) <= motor.ASK_MAX_CHARS


# --- e) pulso: privado, encabezado de lista y nube local -------------------------------------
def _cfg(root: Path, **extra) -> None:
    p = root / "memoria" / ".mem-config.json"
    p.write_text(json.dumps({**json.loads(p.read_text(encoding="utf-8")), **extra}), encoding="utf-8")


def test_pulso_privado_no_copia_estado(tmp_path):
    root = crear_proyecto(tmp_path, "privado")
    (root / "memoria" / "estado.md").write_text(
        "# P · estado\n\n## En curso\n- Cliente ACME debe 12.300 EUR.\n\n## Siguiente\n- Reclamar a ACME.\n",
        encoding="utf-8")
    _cfg(root, pulso_privado=True)
    it = federacion.extraer_pulso_proyecto({"nombre": "privado", "ruta": str(root)})
    assert "ACME" not in it["resumen"] + it["siguiente"]
    assert it["resumen"].startswith("Proyecto privado (0 dec, 0 notas;")
    # Con `Resumen:` explicito el proyecto decide que se muestra.
    with (root / "memoria" / "estado.md").open("a", encoding="utf-8") as f:
        f.write("\nResumen: Cobros al dia.\n")
    it = federacion.extraer_pulso_proyecto({"nombre": "privado", "ruta": str(root)})
    assert it["resumen"] == "Cobros al dia."


def test_pulso_privado_con_resumen_nunca_saca_siguiente(tmp_path):
    root = crear_proyecto(tmp_path, "privado")
    (root / "memoria" / "estado.md").write_text(
        "# P · estado\n\nResumen: todo bien\n\n## Siguiente\n- Cobrar 12.300 EUR a Construcciones ACME.\n",
        encoding="utf-8")
    _cfg(root, pulso_privado=True)
    it = federacion.extraer_pulso_proyecto({"nombre": "privado", "ruta": str(root)})
    assert it["resumen"] == "todo bien"
    assert it["siguiente"] == ""
    texto = federacion.formatear_pulso([it])
    assert "ACME" not in texto and "12.300" not in texto


def test_docx_bomba_se_salta_sin_descomprimir(motor, tmp_path, monkeypatch):
    p = tmp_path / "bomba.docx"
    with zipfile.ZipFile(p, "w", compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr("word/document.xml", b" " * (motor.DOCX_MAX_XML + 1))
    monkeypatch.setattr(motor, "_docx_parts", lambda data: pytest.fail("no debe descomprimir"))
    secciones, aviso = motor._extract_doc_sections(p, p.read_bytes())
    assert secciones == [] and aviso.startswith("DOCX omitido") and "bomba.docx" in aviso


def test_pulso_une_encabezado_de_lista_con_su_primer_punto():
    texto = ("# B · estado\n\n## Estado actual\n- Tres repositorios, todos privados:\n"
             "  - `extension-web`: main en fcd7528.\n  - `extension-web-privado`: archivo.\n")
    _, resumen, _ = federacion._extraer_secciones_estado(texto)
    assert resumen.startswith("Tres repositorios, todos privados: `extension-web`: main en fcd7528")


def test_nube_false_es_local(tmp_path):
    root = crear_proyecto(tmp_path, "local")
    assert federacion._estado_nube_local(root) == "sin_sync"
    _cfg(root, nube=False)
    assert federacion._estado_nube_local(root) == "local"
