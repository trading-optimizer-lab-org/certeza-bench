"""F24 y F25 (datos): procedencia {autor, agente, modelo, canal} y confianza (verificada | cuarentena) de decisiones y
notas segun docs/esquema-registros.md. Registros antiguos = verificada; la procedencia nunca entra en el texto
indexado; `confirm` saca de la cuarentena y anota quien y cuando."""
from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import time

import pytest

from conftest import RAIZ, nota

PROC = {"autor": "zqxautor", "agente": "zqxagente", "modelo": "zqxmodelo", "canal": "mcp"}


def _jsonl(root):
    return root / "memoria" / "decisiones.jsonl"


def _filas(motor, root, where: str = "", args: tuple = ()):
    con = sqlite3.connect(motor.index_path(root))
    try:
        return con.execute(f"SELECT id, kind, confianza, canal, capa FROM docs {where}", args).fetchall()
    finally:
        con.close()


def _mem(root, *args):
    return subprocess.run([sys.executable, str(root / "memoria" / "mem.py"), *args], capture_output=True, text=True,
                          encoding="utf-8", cwd=root, env=dict(os.environ))


# ---------------------------------------------------------------------
# Retrocompatibilidad: lo antiguo se lee como verificada y sin procedencia
# ---------------------------------------------------------------------
def test_registros_antiguos_y_raros_se_leen_como_verificada(proyecto, motor):
    lineas = [
        {"id": "dec-aaaaaaaaaaaa", "date": "2026-01-01", "title": "Antigua", "decision": "Usar SQLite",
         "discarded": "", "why": "", "status": "active", "supersedes": ""},
        {"id": "dec-bbbbbbbbbbbb", "date": "2026-01-02", "title": "Rara", "decision": "Usar Git",
         "procedencia": "texto suelto", "confianza": "rechazada"},
        {"id": "dec-cccccccccccc", "date": "2026-01-03", "title": "Nueva", "decision": "Usar Python",
         "procedencia": PROC, "confianza": "cuarentena"},
    ]
    _jsonl(proyecto).write_text("".join(json.dumps(l) + "\n" for l in lineas), encoding="utf-8")
    recs = {r["id"]: r for r in motor.load_decisions(proyecto)}
    assert motor.procedencia_confianza(recs["dec-aaaaaaaaaaaa"].get("confianza")) == "verificada"
    assert motor.procedencia_de(recs["dec-aaaaaaaaaaaa"]) == {"autor": "", "agente": "", "modelo": "", "canal": ""}
    assert motor.procedencia_de(recs["dec-bbbbbbbbbbbb"])["canal"] == ""
    assert motor.procedencia_confianza(recs["dec-bbbbbbbbbbbb"].get("confianza")) == "verificada"
    assert motor.procedencia_de(recs["dec-cccccccccccc"]) == PROC
    nota(proyecto, "vieja.md", "## Vieja\nnota de siempre sin campos nuevos\n")
    motor.build_index(proyecto)
    conf = {fila[0]: fila[2] for fila in _filas(motor, proyecto)}
    assert conf["dec-aaaaaaaaaaaa"] == conf["dec-bbbbbbbbbbbb"] == "verificada"
    assert conf["dec-cccccccccccc"] == "cuarentena"
    assert {c for i, c in conf.items() if not i.startswith("dec-")} == {"verificada"}


def test_construir_decision_sin_procedencia_sale_igual_que_hoy(motor):
    # El servidor pasa 10 posicionales y head= por nombre: la firma de siempre sigue valiendo.
    base = motor.construir_decision([], [], "Titulo", "Decision", "nada", "porque", ["a.py"], "", "", "",
                                    head="abc1234", date_iso="2026-12-11", semilla="s")
    igual = motor.construir_decision([], [], "Titulo", "Decision", "nada", "porque", ["a.py"], "", "", "",
                                     head="abc1234", date_iso="2026-12-11", semilla="s", procedencia=None,
                                     confianza="")
    assert igual == base and "procedencia" not in base and "confianza" not in base
    con = motor.construir_decision([], [], "Titulo", "Decision", "nada", "porque", ["a.py"], "", "", "",
                                   head="abc1234", date_iso="2026-12-11", semilla="s", procedencia=PROC,
                                   confianza="cuarentena")
    assert con["id"] == base["id"], "la procedencia no cambia el id"
    assert con["body"] == base["body"], "ni el texto que se indexa"
    assert {k: v for k, v in con.items() if k not in ("procedencia", "confianza")} == base
    assert con["procedencia"] == PROC and con["confianza"] == "cuarentena"
    assert motor.jsonl_line(con).count("\n") == 0


def test_clave_idempotente_ignora_la_procedencia(proyecto, motor):
    a = motor.add_decision(proyecto, "T", "D", clave="k1", reindex=False, procedencia=PROC)
    b = motor.add_decision(proyecto, "T", "D", clave="k1", reindex=False, procedencia={"autor": "otro"})
    assert b.get("reutilizada") and b["id"] == a["id"]


@pytest.mark.parametrize("proc, conf", [
    ({"canal": "fax"}, ""),
    ({"autor": "a", "email": "x"}, ""),
    ("autor", ""),
    (None, "rechazada"),
])
def test_procedencia_o_confianza_fuera_del_esquema_se_rechaza(motor, proc, conf):
    with pytest.raises(motor.DecisionError):
        motor.construir_decision([], [], "T", "D", procedencia=proc, confianza=conf)


# ---------------------------------------------------------------------
# La procedencia nunca entra en el texto indexado (FTS5/BM25 ni vectores)
# ---------------------------------------------------------------------
def test_procedencia_fuera_del_texto_indexado(proyecto, motor):
    rec = motor.add_decision(proyecto, "Base de datos", "Usar SQLite local", why="cero servidores",
                             procedencia=PROC, confianza="cuarentena")
    nota(proyecto, "equipo.md", "## Reparto\nla factura la lleva Marta\n", autor="zqxnotautor",
         agente="zqxnotagente", confianza="cuarentena", capa="zqxcapa", cliente="zqxcliente", fuente_sha="zqxsha")
    motor.build_index(proyecto)
    con = sqlite3.connect(motor.index_path(proyecto))
    try:
        for palabra in ("zqxautor", "zqxagente", "zqxmodelo", "zqxnotautor", "zqxnotagente", "zqxcapa",
                        "zqxcliente", "zqxsha", "cuarentena", "procedencia"):
            assert con.execute("SELECT COUNT(*) FROM docs_fts WHERE docs_fts MATCH ?",
                               (f'"{palabra}"',)).fetchone()[0] == 0, palabra
            fila = con.execute("SELECT COUNT(*) FROM docs WHERE title || description || section || body LIKE ?",
                               (f"%{palabra}%",)).fetchone()[0]
            assert fila == 0, palabra
    finally:
        con.close()
    filas = {f[0]: f for f in _filas(motor, proyecto)}
    assert filas[rec["id"]][2:] == ("cuarentena", "mcp", "")
    notas = [f for f in filas.values() if f[1] == "nota"]
    assert notas and all(f[2:] == ("cuarentena", "", "zqxcapa") for f in notas)
    assert not motor.search_docs(proyecto, "zqxautor")
    assert motor.search_docs(proyecto, "factura Marta")


def test_texto_semantico_no_lleva_procedencia(proyecto, motor, monkeypatch):
    vistos: list[str] = []
    original = motor._sem_fields

    def espia(kind, title, description, section, body):
        vistos.append(" ".join(str(x) for x in (title, description, section, body)))
        return original(kind, title, description, section, body)

    monkeypatch.setattr(motor, "_sem_fields", espia)
    motor.add_decision(proyecto, "Navegador", "Usar Chrome", procedencia=PROC, confianza="cuarentena")
    nota(proyecto, "n.md", "## N\ncontenido\n", autor="zqxnotautor", confianza="cuarentena")
    motor.build_index(proyecto, force=True)
    assert vistos and not [v for v in vistos if "zqx" in v or "cuarentena" in v]


# ---------------------------------------------------------------------
# confianza_agente: lo que escribe un agente entra en cuarentena si asi se configura
# ---------------------------------------------------------------------
def test_confianza_agente_pone_en_cuarentena_lo_que_escribe_un_agente(proyecto, motor):
    cfg_p = proyecto / "memoria" / ".mem-config.json"
    cfg = json.loads(cfg_p.read_text(encoding="utf-8"))
    cfg["confianza_agente"] = "cuarentena"
    cfg_p.write_text(json.dumps(cfg), encoding="utf-8")
    de_agente = motor.add_decision(proyecto, "A", "Agente", procedencia={"agente": "bot"}, reindex=False)
    de_persona = motor.add_decision(proyecto, "B", "Persona", procedencia={"autor": "Revisora"}, reindex=False)
    pedida = motor.add_decision(proyecto, "C", "Pedida", procedencia={"agente": "bot"}, confianza="verificada",
                                reindex=False)
    assert de_agente["confianza"] == "cuarentena"
    assert "confianza" not in de_persona
    assert pedida["confianza"] == "verificada"


# ---------------------------------------------------------------------
# confirm: saca de la cuarentena y anota quien y cuando
# ---------------------------------------------------------------------
def test_confirmar_decision_saca_de_cuarentena_y_anota_autor(proyecto, motor):
    rec = motor.add_decision(proyecto, "Proveedor", "Usar Hetzner", procedencia=PROC, confianza="cuarentena")
    hoy = time.strftime("%Y-%m-%d")
    msg = motor.procedencia_confirmar_decision(proyecto, rec["id"], autor="Revisora")
    assert "sale de la cuarentena" in msg and "Revisora" in msg
    vigente = {r["id"]: r for r in motor.load_decisions(proyecto)}[rec["id"]]
    assert vigente["confianza"] == "verificada"
    assert vigente["confirmacion"] == {"por": "Revisora", "fecha": hoy}
    assert vigente["procedencia"] == PROC and vigente["status"] == "active"
    assert _filas(motor, proyecto, "WHERE id = ?", (rec["id"],))[0][2] == "verificada"
    antes = _jsonl(proyecto).read_bytes()
    assert "ya estaba verificada" in motor.procedencia_confirmar_decision(proyecto, rec["id"], autor="Revisora")
    assert _jsonl(proyecto).read_bytes() == antes, "confirmar dos veces no anade lineas"
    with pytest.raises(motor.DecisionError):
        motor.procedencia_confirmar_decision(proyecto, "dec-000000000000", autor="Revisora")


def test_confirmar_decision_sustituida_no_la_revive(proyecto, motor):
    vieja = motor.add_decision(proyecto, "Fibra", "Orange", confianza="cuarentena", reindex=False)
    nueva = motor.add_decision(proyecto, "Fibra", "Movistar", supersedes=vieja["id"], reindex=False)
    motor.procedencia_confirmar_decision(proyecto, vieja["id"], autor="Revisora", reindex=False)
    recs = {r["id"]: r for r in motor.load_decisions(proyecto)}
    assert recs[vieja["id"]]["status"] == "overturned" and recs[vieja["id"]]["superseded_by"] == nueva["id"]
    assert recs[nueva["id"]]["status"] == "active"


def test_confirmar_nota_saca_de_cuarentena_y_anota_autor(proyecto, motor):
    p = nota(proyecto, "dudosa.md", "## Dudosa\nla clave del wifi cambia cada mes\n", confianza="cuarentena",
             agente="bot", confirmada="2026-01-01")
    motor.build_index(proyecto)
    assert {f[2] for f in _filas(motor, proyecto, "WHERE kind = 'nota'")} == {"cuarentena"}
    msg = motor.confirm_note(proyecto, "dudosa.md", autor="Revisora")
    hoy = time.strftime("%Y-%m-%d")
    texto = p.read_text(encoding="utf-8")
    cabecera = texto.split("---")[1]
    assert "confianza: verificada" in cabecera and "cuarentena" not in cabecera
    assert "confirmada_por: Revisora" in cabecera and f"confirmada: {hoy}" in cabecera
    assert "agente: bot" in cabecera, "la procedencia original se conserva"
    assert "sale de la cuarentena" in msg
    assert {f[2] for f in _filas(motor, proyecto, "WHERE kind = 'nota'")} == {"verificada"}


def test_confirmar_nota_en_cuarentena_sin_autor_usa_el_de_git(proyecto, motor, monkeypatch):
    p = nota(proyecto, "dudosa.md", "## Dudosa\ntexto\n", confianza="cuarentena")
    monkeypatch.setattr(motor, "procedencia_confirmador", lambda root, cfg=None: "Persona Git")
    motor.confirm_note(proyecto, "dudosa.md")
    assert "confirmada_por: Persona Git" in p.read_text(encoding="utf-8")


def test_confirmar_nota_normal_sin_autor_queda_como_siempre(proyecto, motor, monkeypatch):
    p = nota(proyecto, "normal.md", "## Normal\ntexto\n", confirmada="2026-01-01")
    monkeypatch.setattr(motor, "procedencia_confirmador", lambda *a, **k: pytest.fail("no debe pedir autor"))
    msg = motor.confirm_note(proyecto, "normal.md")
    hoy = time.strftime("%Y-%m-%d")
    assert p.read_text(encoding="utf-8") == f"---\nconfirmada: {hoy}\nfuente: prueba\n---\n## Normal\ntexto\n\n"
    assert msg.endswith(").") and "cuarentena" not in msg


def test_consola_decide_con_procedencia_y_confirm_de_decision(proyecto):
    r = _mem(proyecto, "decide", "--title", "Hosting", "--decision", "Usar Hetzner", "--agente", "bot",
             "--modelo", "m1", "--confianza", "cuarentena")
    assert r.returncode == 0, r.stderr
    assert "[cuarentena" in r.stdout
    rec = json.loads(_jsonl(proyecto).read_text(encoding="utf-8").strip().splitlines()[-1])
    assert rec["procedencia"] == {"autor": "", "agente": "bot", "modelo": "m1", "canal": "consola"}
    r = _mem(proyecto, "confirm", rec["id"], "--autor", "Revisora")
    assert r.returncode == 0, r.stderr
    assert "sale de la cuarentena" in r.stdout
    ultimo = json.loads(_jsonl(proyecto).read_text(encoding="utf-8").strip().splitlines()[-1])
    assert ultimo["id"] == rec["id"] and ultimo["confianza"] == "verificada"
    assert ultimo["confirmacion"]["por"] == "Revisora"
    r = _mem(proyecto, "decide", "--title", "Sin", "--decision", "Sin procedencia")
    assert r.returncode == 0 and "[cuarentena" not in r.stdout
    sin = json.loads(_jsonl(proyecto).read_text(encoding="utf-8").strip().splitlines()[-1])
    assert "procedencia" not in sin and "confianza" not in sin, "sin opciones, el registro de siempre"
    r = _mem(proyecto, "decide", "--title", "X", "--decision", "Y", "--canal", "fax")
    assert r.returncode != 0


def test_consola_confirm_de_nota_con_autor(proyecto):
    p = nota(proyecto, "dudosa.md", "## Dudosa\ntexto\n", confianza="cuarentena")
    r = _mem(proyecto, "confirm", "dudosa.md", "--autor", "Revisora")
    assert r.returncode == 0, r.stderr
    assert "confirmada_por: Revisora" in p.read_text(encoding="utf-8")


# ---------------------------------------------------------------------
# Ingesta: canal ingesta y confianza_agente en notas y decisiones
# ---------------------------------------------------------------------
def test_ingesta_marca_canal_y_respeta_confianza_agente(proyecto, tmp_path, motor):
    import test_ingesta as ti
    from ingesta import escribir

    cfg_p = proyecto / "memoria" / ".mem-config.json"
    cfg = json.loads(cfg_p.read_text(encoding="utf-8"))
    cfg["confianza_agente"] = "cuarentena"
    cfg_p.write_text(json.dumps(cfg), encoding="utf-8")
    lote, ids = ti.preparar_y_ids(proyecto, tmp_path)
    ti.resultado(proyecto, lote, [ti.hecho("65 €", "2026-05-15", ti.buscar_id(ids, "65 €"))])
    escribir.aplicar(proyecto, lote)
    texto = (proyecto / "memoria" / "notas" / "tarifas-de-envio.md").read_text(encoding="utf-8")
    assert texto.startswith("---\nconfianza: cuarentena\n")
    decs = motor.load_decisions(proyecto)
    assert decs and all(d["confianza"] == "cuarentena" and d["procedencia"]["canal"] == "ingesta" for d in decs)
    assert "cuarentena" not in texto.split("---", 2)[2], "la confianza va en el encabezado, no en el texto"


def test_ingesta_verificada_a_proposito_deja_las_notas_sin_cuarentena(proyecto, tmp_path, motor):
    # M3: por defecto la ingesta entra en cuarentena; solo una ingesta marcada como verificada queda como antes.
    import test_ingesta as ti
    from ingesta import escribir

    lote, ids = ti.preparar_y_ids(proyecto, tmp_path)
    ti.resultado(proyecto, lote, [ti.hecho("65 €", "2026-05-15", ti.buscar_id(ids, "65 €"))])
    escribir.aplicar(proyecto, lote, confianza="verificada")
    texto = (proyecto / "memoria" / "notas" / "tarifas-de-envio.md").read_text(encoding="utf-8")
    assert "confianza:" not in texto
    decs = motor.load_decisions(proyecto)
    assert decs and all("confianza" not in d and d["procedencia"] == {
        "autor": "", "agente": "", "modelo": "", "canal": "ingesta"} for d in decs)


def test_el_motor_ensamblado_trae_la_procedencia():
    texto = (RAIZ / "plantilla" / "mem.py").read_text(encoding="utf-8")
    assert "def procedencia_confirmar_decision(" in texto and "SCHEMA_VERSION = 6" in texto
