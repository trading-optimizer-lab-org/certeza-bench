"""Red ligera de enlaces entre notas y decisiones (doc_links, related_docs, expand, ask y CLI)."""
from __future__ import annotations

import json
import sqlite3
import subprocess
import sys

from conftest import crear_proyecto, nota


def _id(motor, root, nombre: str) -> str:
    motor.build_index(root)
    con = sqlite3.connect(motor.index_path(root))
    row = con.execute("SELECT id FROM docs WHERE file LIKE ? ORDER BY ord LIMIT 1", (f"%/{nombre}",)).fetchone()
    con.close()
    assert row, nombre
    return row[0]


def _links(motor, root) -> list[tuple]:
    motor.build_index(root)
    con = sqlite3.connect(motor.index_path(root))
    rows = con.execute("SELECT src_id, dst_target, kind FROM doc_links ORDER BY dst_target").fetchall()
    con.close()
    return rows


def test_extraccion_de_enlaces(motor):
    texto = ("ver [[Precios Envío]], [[tarifas|las tarifas]] y [[clientes#vip]]; guia en [g](notas/Guia.md#paso-2), "
             "nada de [w](https://x.com/a.md), [a](#seccion) ni [m](mailto:a@b.c) ni [c](codigo.py). "
             "Cita dec-ABCDEF123456 y not-0123456789ab. Repite [[tarifas]].")
    got = motor.extract_doc_links(texto)
    assert set(got) == {("precios-envio", "wiki"), ("tarifas", "wiki"), ("clientes", "wiki"), ("guia", "md"),
                        ("dec-abcdef123456", "id"), ("not-0123456789ab", "id")}
    assert len(got) == len(set(got)), "pares unicos"
    assert motor.extract_doc_links("texto sin enlaces de ningun tipo", "ni aqui") == []
    assert motor.extract_doc_links("", "resumen con [[nota]]") == [("nota", "wiki")]


def test_wikilinks_salientes_y_backlinks(proyecto, motor):
    nota(proyecto, "a.md", "## Uno\nVer [[b]], [[c|la ce]] y [[d#Detalle]].\n", name="a")
    nota(proyecto, "b.md", "## B\nbeta\n", name="b")
    nota(proyecto, "c.md", "## C\ngamma\n", name="c")
    nota(proyecto, "d.md", "## Intro\ndelta\n## Detalle\nmas delta\n", name="d")
    a, b, c, d = (_id(motor, proyecto, f"{x}.md") for x in "abcd")
    rel = motor.related_docs(proyecto, a)
    assert [(r["id"], r["dir"], r["salto"]) for r in rel] == [(b, "->", 1), (c, "->", 1), (d, "->", 1)]
    back = motor.related_docs(proyecto, b)
    assert [(r["id"], r["dir"]) for r in back] == [(a, "<-")]
    assert motor.related_docs(proyecto, "not-000000000000") == []


def test_enlace_markdown_y_cita_de_decision(proyecto, motor):
    nota(proyecto, "guia.md", "## Guia\nPasos del cierre mensual.\n", name="guia")
    rec = motor.add_decision(proyecto, "Cierre", "Cerrar el dia 5", why="Ver [la guia](notas/guia.md#pasos)")
    nota(proyecto, "resumen.md", f"## Resumen\nSe aplica {rec['id']} cada mes.\n", name="resumen")
    guia, resumen = _id(motor, proyecto, "guia.md"), _id(motor, proyecto, "resumen.md")
    rel = motor.related_docs(proyecto, rec["id"])
    assert (guia, "->") in [(r["id"], r["dir"]) for r in rel]
    assert (resumen, "<-") in [(r["id"], r["dir"]) for r in rel]
    assert [r["id"] for r in motor.related_docs(proyecto, resumen)] == [rec["id"]]
    # La cita por prefijo (6 hex) tambien resuelve
    nota(proyecto, "corta.md", f"## Corta\nver {rec['id'][:10]}\n", name="corta")
    corta = _id(motor, proyecto, "corta.md")
    assert [r["id"] for r in motor.related_docs(proyecto, corta)] == [rec["id"]]


def test_dos_saltos_sin_bucles(proyecto, motor):
    nota(proyecto, "a.md", "## A\nhacia [[b]]\n", name="a")
    nota(proyecto, "b.md", "## B\nhacia [[c]] y vuelta a [[a]]\n", name="b")
    nota(proyecto, "c.md", "## C\nhacia [[b]] y [[d]]\n", name="c")
    nota(proyecto, "d.md", "## D\nfinal\n", name="d")
    a, b, c = (_id(motor, proyecto, f"{x}.md") for x in "abc")
    uno = motor.related_docs(proyecto, a, hops=1)
    assert [r["id"] for r in uno] == [b]
    dos = motor.related_docs(proyecto, a, hops=2)
    ids = [r["id"] for r in dos]
    assert ids == [b, c], "d esta a 3 saltos y a no vuelve como vecino"
    assert len(ids) == len(set(ids))
    assert dos[1]["salto"] == 2 and dos[1]["via"] == b and dos[0]["via"] == ""


def test_ignora_decisiones_anuladas(proyecto, motor):
    vieja = motor.add_decision(proyecto, "Proveedor", "Usar proveedor A")
    nota(proyecto, "n.md", f"## N\nSegun {vieja['id']} usamos A.\n", name="n")
    nueva = motor.add_decision(proyecto, "Proveedor", "Usar proveedor B", supersedes=vieja["id"])
    n = _id(motor, proyecto, "n.md")
    assert motor.related_docs(proyecto, n) == []
    con_anuladas = motor.related_docs(proyecto, n, include_overturned=True)
    assert [r["id"] for r in con_anuladas] == [vieja["id"]] and nueva["id"] != vieja["id"]


def test_migracion_3_a_5_en_caliente(proyecto, motor):
    nota(proyecto, "a.md", "## A\nver [[b]]\n", name="a")
    nota(proyecto, "b.md", "## B\nbeta\n", name="b")
    a = _id(motor, proyecto, "a.md")
    db = motor.index_path(proyecto)
    con = sqlite3.connect(db)
    con.execute("DROP TABLE docs_vec")
    con.execute("CREATE TABLE docs_vec (id TEXT PRIMARY KEY, text_hash TEXT NOT NULL, vec BLOB NOT NULL)")
    con.execute("INSERT INTO docs_vec VALUES (?, ?, ?)", (a, "modelo:hash", b"\x00\x01"))
    con.execute("DROP TABLE doc_links")
    con.execute("PRAGMA user_version=3")
    con.commit()
    con.close()
    (proyecto / "memoria" / "notas" / "b.md").unlink()
    motor.build_index(proyecto)
    con = sqlite3.connect(db)
    assert con.execute("PRAGMA user_version").fetchone()[0] == motor.SCHEMA_VERSION == 6
    cols = [r[1] for r in con.execute("PRAGMA table_info(docs_vec)")]
    assert cols == ["id", "ord", "text_hash", "vec"], "un vector por trozo"
    assert con.execute("SELECT COUNT(*) FROM docs_vec").fetchone()[0] == 0, "los vectores de seccion entera se recalculan por trozos"
    assert con.execute("SELECT dst_target, kind FROM doc_links WHERE src_id = ?", (a,)).fetchall() == [("b", "wiki")]
    assert con.execute("SELECT COUNT(*) FROM docs WHERE file LIKE '%/b.md'").fetchone()[0] == 0, "detecta borrados"
    con.close()


def test_migracion_4_a_5_conserva_indice_y_reindexa(proyecto, motor):
    nota(proyecto, "a.md", "## A\nalfa con contenido suficiente para la capa semantica\n", name="a")
    a = _id(motor, proyecto, "a.md")
    db = motor.index_path(proyecto)
    con = sqlite3.connect(db)
    con.execute("DROP TABLE docs_vec")
    con.execute("CREATE TABLE docs_vec (id TEXT PRIMARY KEY, text_hash TEXT NOT NULL, vec BLOB NOT NULL)")
    con.execute("INSERT INTO docs_vec VALUES (?, ?, ?)", (a, "modelo:hash", b"\x00\x01"))
    con.execute("UPDATE docs SET sem_hash = 'viejo'")
    con.execute("PRAGMA user_version=4")
    con.commit()
    con.close()
    motor.build_index(proyecto)
    con = sqlite3.connect(db)
    assert con.execute("PRAGMA user_version").fetchone()[0] == 6
    assert con.execute("SELECT COUNT(*) FROM docs_vec").fetchone()[0] == 0
    assert con.execute("SELECT sem_hash FROM docs WHERE id = ?", (a,)).fetchone()[0] != "viejo", "huella nueva"
    con.close()
    assert motor.search_docs(proyecto, "alfa")[0]["id"] == a


def test_expand_con_y_sin_enlaces(proyecto, motor):
    nota(proyecto, "a.md", "## A\nver [[b]]\n", name="a")
    nota(proyecto, "b.md", "## B\nbeta\n", name="b")
    nota(proyecto, "solo.md", "## Solo\nsin enlaces\n", name="solo")
    a, b, solo = (_id(motor, proyecto, f"{x}.md") for x in ("a", "b", "solo"))
    assert "Relacionados" not in motor.expand_doc(proyecto, solo)
    assert motor.expand_doc(proyecto, a).endswith(f"\n\nRelacionados: -> [{b}] b")
    assert motor.expand_doc(proyecto, b).endswith(f"Relacionados: <- citado por: [{a}] a")
    assert "Relacionados" not in motor.expand_doc(proyecto, a, query="ver")


def _corpus(root, con_enlaces: bool):
    e = (lambda s: s) if con_enlaces else (lambda s: "")
    nota(root, "envios.md", "## Envios\nLa tarifa de envio urgente cuesta 12 euros por paquete."
         + e(" Ver [[horarios]] y [[aduanas]].") + "\n", name="envios")
    nota(root, "horarios.md", "## Horarios\nLa recogida es de lunes a viernes por la tarde.\n", name="horarios")
    nota(root, "aduanas.md", "## Aduanas\nLos envios a Canarias pagan despacho de aduanas.\n", name="aduanas")


def test_ask_conserva_abstencion(tmp_path, motor):
    con = crear_proyecto(tmp_path, "con")
    sin = crear_proyecto(tmp_path, "sin")
    _corpus(con, True)
    _corpus(sin, False)
    for q in ("zzqx kwyj blorft", "receta de paella valenciana"):
        a, b = motor.ask(con, q), motor.ask(sin, q)
        assert (a["texto"], a["ids"], a["top"]) == (b["texto"], b["ids"], b["top"])
        if a["top"] is None:
            assert a["relacionados"] == []


def test_ask_prioriza_vecino_con_termino_faltante(tmp_path, motor):
    root = crear_proyecto(tmp_path, "p")
    _corpus(root, True)
    envios, aduanas = _id(motor, root, "envios.md"), _id(motor, root, "aduanas.md")
    out = motor.ask(root, "tarifa envio urgente canarias")
    assert out["top"]["id"] == envios
    assert out["relacionados"][0]["id"] == aduanas
    assert f" | rel: {aduanas} (aduanas)" in out["texto"]
    sin = crear_proyecto(tmp_path, "s")
    _corpus(sin, False)
    plano = motor.ask(sin, "tarifa envio urgente")
    assert plano["relacionados"] == [] and "rel:" not in plano["texto"]
    assert _links(motor, sin) == []


def test_cli_relacionados_json(proyecto, motor):
    nota(proyecto, "a.md", "## A\nhacia [[b]]\n", name="a")
    nota(proyecto, "b.md", "## B\nhacia [[c]]\n", name="b")
    nota(proyecto, "c.md", "## C\nfin\n", name="c")
    a, b, c = (_id(motor, proyecto, f"{x}.md") for x in "abc")
    mem = str(proyecto / "memoria" / "mem.py")

    def run(*args):
        return subprocess.run([sys.executable, mem, *args], cwd=proyecto, capture_output=True, text=True,
                              encoding="utf-8", timeout=60)

    r = run("relacionados", a, "--saltos", "2", "--json")
    assert r.returncode == 0, r.stderr
    data = json.loads(r.stdout)
    assert [(x["id"], x["salto"], x["via"]) for x in data] == [(b, 1, ""), (c, 2, b)]
    r = run("relacionados", a)
    assert r.returncode == 0 and f"-> [{b}] b" in r.stdout
    r = run("relacionados", "not-ffffffffffff")
    assert r.returncode == 2 and "No existe" in r.stderr
