"""API REST completa: credenciales, permisos, Origin, cuotas, barrera de secretos y exportar/importar."""
from __future__ import annotations

import hashlib

import pytest
from conftest import SECRETO, auth, nota


def test_salud_sin_credencial(servidor):
    cli, *_ = servidor
    r = cli.get("/salud")
    assert r.status_code == 200 and r.json()["ok"] is True


def test_salud_da_la_version_real_del_paquete(servidor):
    """/salud lee la version de motor/_version.py, la misma que pyproject.toml (nada fijo a mano)."""
    import re
    from pathlib import Path

    from motor._version import VERSION
    cli, *_ = servidor
    pyproject = (Path(__file__).resolve().parents[2] / "pyproject.toml").read_text(encoding="utf-8")
    esperada = re.search(r'(?ms)^\[project\]\s.*?^version\s*=\s*"([^"]+)"', pyproject).group(1)
    assert cli.get("/salud").json()["version"] == VERSION == esperada


def test_flujo_rest_completo(servidor):
    cli, _, esp, k = servidor
    h = auth(k["a_escritura"])
    r = cli.put("/v1/notas/notas/proveedor.md", content=nota("proveedor", "El proveedor de fibra es Zarzaluz."),
                headers=h)
    assert r.status_code == 200, r.text
    r = cli.post("/v1/ask", json={"q": "proveedor de fibra"}, headers=h)
    assert r.status_code == 200 and r.json()["estado"] == "respuesta" and "Zarzaluz" in r.json()["texto"]
    doc_id = r.json()["ids"][0]
    r = cli.post("/v1/expand", json={"id": doc_id}, headers=h)
    assert r.status_code == 200 and "Zarzaluz" in r.json()["texto"]
    r = cli.post("/v1/decide", json={"titulo": "Fibra", "decision": "Seguimos con Zarzaluz", "motivo": "precio",
                                     "clave": "op-1"}, headers=h)
    assert r.status_code == 200 and r.json()["reutilizada"] is False and r.json()["confianza"] == "cuarentena"
    dec = r.json()["id"]
    r = cli.post("/v1/decide", json={"titulo": "Fibra", "decision": "Seguimos con Zarzaluz", "motivo": "precio",
                                     "clave": "op-1"}, headers=h)
    assert r.json() == {"id": dec, "reutilizada": True, "confianza": "cuarentena"}
    r = cli.post("/v1/decide", json={"titulo": "Fibra", "decision": "Otra", "motivo": "x", "clave": "op-1"}, headers=h)
    assert r.status_code == 409 and r.json()["error"] == "KEY_CONFLICT"
    assert cli.post("/v1/expand", json={"id": dec}, headers=h).status_code == 200
    assert cli.post("/v1/expand", json={"id": "not-0000000000"}, headers=h).status_code == 404
    r = cli.delete("/v1/notas/notas/proveedor.md", headers=h)
    assert r.status_code == 200
    assert cli.delete("/v1/notas/notas/proveedor.md", headers=h).status_code == 404
    r = cli.post("/v1/ask", json={"q": "proveedor de fibra"}, headers=h)
    assert "Zarzaluz" not in r.json()["texto"] or r.json()["ids"] == [dec]


def test_credenciales_y_permisos(servidor):
    cli, control, esp, k = servidor
    assert cli.post("/v1/ask", json={"q": "x"}).status_code == 401
    r = cli.post("/v1/ask", json={"q": "x"}, headers=auth("cz_000000000000_falsa"))
    assert r.status_code == 401 and r.headers["www-authenticate"].startswith("Bearer")
    lectura = auth(k["a_lectura"])
    assert cli.post("/v1/ask", json={"q": "x"}, headers=lectura).status_code == 200
    assert cli.put("/v1/notas/notas/x.md", content=nota("x", "texto de prueba"), headers=lectura).status_code == 403
    assert cli.post("/v1/decide", json={"titulo": "t", "decision": "d"}, headers=lectura).status_code == 403
    assert cli.post("/v1/importar", content=b"x", headers=lectura).status_code == 403
    assert cli.get("/v1/exportar", headers=lectura).status_code == 200
    kid = k["a_lectura"].split("_")[1]
    assert control.revocar(kid)
    assert cli.post("/v1/ask", json={"q": "x"}, headers=lectura).status_code == 401


def test_claves_guardadas_solo_como_hash_scrypt(servidor, datos):
    _, control, esp, k = servidor
    crudo = (datos / "control.sqlite").read_bytes()
    for clave in k.values():
        secreto = clave.split("_", 2)[2]
        assert secreto.encode() not in crudo and clave.encode() not in crudo
    import sqlite3

    conn = sqlite3.connect(str(datos / "control.sqlite"))
    sal, h = conn.execute("SELECT sal, hash FROM claves WHERE id = ?", (k["a_escritura"].split("_")[1],)).fetchone()
    conn.close()
    esperado = hashlib.scrypt(k["a_escritura"].split("_", 2)[2].encode(), salt=sal, n=2 ** 14, r=8, p=1,
                              dklen=32, maxmem=64 * 1024 * 1024).hex()
    assert h == esperado


def test_espacios_aislados_por_credencial(servidor):
    cli, _, esp, k = servidor
    cli.put("/v1/notas/notas/a.md", content=nota("a", "El codigo de la caja fuerte es azul marino."),
            headers=auth(k["a_escritura"]))
    r = cli.post("/v1/ask", json={"q": "codigo de la caja fuerte"}, headers=auth(k["a_escritura"]))
    doc = r.json()["ids"][0]
    rb = cli.post("/v1/ask", json={"q": "codigo de la caja fuerte"}, headers=auth(k["b_escritura"]))
    assert "azul" not in rb.json()["texto"]
    assert cli.post("/v1/expand", json={"id": doc}, headers=auth(k["b_escritura"])).status_code == 404
    paquete_b = cli.get("/v1/exportar", headers=auth(k["b_escritura"])).content
    assert b"azul marino" not in paquete_b
    # Ninguna peticion puede elegir espacio ni ruta fuera de memoria/.
    r = cli.put("/v1/notas/../../tenants/x.md", content=b"x", headers=auth(k["a_escritura"]))
    assert r.status_code in (400, 404)


def test_origin_no_permitido_da_403(servidor):
    cli, _, esp, k = servidor
    r = cli.post("/v1/ask", json={"q": "x"}, headers={**auth(k["a_lectura"]), "Origin": "https://malo.test"})
    assert r.status_code == 403 and r.json()["error"] == "ORIGIN_FORBIDDEN"
    r = cli.post("/v1/ask", json={"q": "x"}, headers={**auth(k["a_lectura"]), "Origin": "https://app.ejemplo.test"})
    assert r.status_code == 200


def test_barrera_de_secretos_al_escribir_y_al_responder(servidor, datos):
    cli, _, esp, k = servidor
    h = auth(k["a_escritura"])
    r = cli.put("/v1/notas/notas/clave.md", content=nota("clave", f"la clave es {SECRETO}"), headers=h)
    assert r.status_code == 422 and r.json()["error"] == "SECRET_BLOCKED"
    r = cli.post("/v1/decide", json={"titulo": "Acceso", "decision": f"usar {SECRETO}"}, headers=h)
    assert r.status_code == 422
    # Un dato que entro por otra via (base manipulada) tampoco sale en una respuesta.
    from certeza_server.almacen import Espacio

    e = Espacio(datos, esp["a"])
    e.guardar({"memoria/notas/acceso.md": nota("acceso", "Acceso al panel de facturas de la empresa.")})
    e.conn.execute("UPDATE docs SET body = ? WHERE file = 'memoria/notas/acceso.md'", (f"panel facturas {SECRETO}",))
    e.conn.execute("INSERT INTO docs_fts(docs_fts) VALUES ('rebuild')")
    e.cerrar()
    r = cli.post("/v1/ask", json={"q": "panel de facturas"}, headers=h)
    assert SECRETO not in r.text
    assert r.status_code == 422 or "SECRET" in r.text or r.json()["estado"] != "respuesta"


def test_cuotas_por_espacio_y_tope_de_reformulaciones(servidor):
    cli, control, esp, k = servidor
    conn = control._conn()
    conn.execute("UPDATE espacios SET pares_minuto = 30, max_alts = 1 WHERE id = ?", (esp["a"],))
    conn.close()
    h = auth(k["a_lectura"])
    r = cli.post("/v1/ask", json={"q": "uno", "alt": ["dos", "tres"]}, headers=h)
    assert r.status_code == 400 and r.json()["error"] == "ALTS_LIMIT"
    assert cli.post("/v1/ask", json={"q": "uno"}, headers=h).status_code == 200  # 15 pares
    assert cli.post("/v1/ask", json={"q": "dos"}, headers=h).status_code == 200  # 30 pares
    r = cli.post("/v1/ask", json={"q": "tres"}, headers=h)
    assert r.status_code == 429 and r.json()["error"] == "QUOTA_MINUTE" and int(r.headers["retry-after"]) >= 1
    # Otro espacio tiene su propia cuota.
    assert cli.post("/v1/ask", json={"q": "uno"}, headers=auth(k["b_escritura"])).status_code == 200


def test_cuotas_cuentan_pares_y_se_renuevan_por_ventana():
    from certeza_server.cuotas import CuotaExcedida, Cuotas, coste_ask

    t = [1_000_000.0]
    c = Cuotas(reloj=lambda: t[0])
    lim = {"max_alts": 5, "pares_dia": 100, "pares_minuto": 1000}
    assert coste_ask(0) == 15 and coste_ask(2) == 45
    c.reservar("e", 90, lim)
    with pytest.raises(CuotaExcedida) as e:
        c.reservar("e", 15, lim)
    assert e.value.code == "QUOTA_DAY"
    t[0] += 86400
    c.reservar("e", 15, lim)
    assert c.uso("e")["pares_dia"] == 15
    with pytest.raises(CuotaExcedida):
        c.comprobar_alts(["a"] * 6, {"max_alts": 9})  # nunca mas que ASK_MAX_ALTS del motor


def test_validacion_de_entrada(servidor):
    cli, _, esp, k = servidor
    h = auth(k["a_escritura"])
    assert cli.post("/v1/ask", json={"q": ""}, headers=h).status_code == 400
    assert cli.post("/v1/ask", json={"q": "x", "otro": 1}, headers=h).status_code == 400
    assert cli.post("/v1/ask", content=b"{no json", headers=h).status_code == 400
    assert cli.post("/v1/ask", content=b"x" * (70 * 1024), headers=h).status_code == 413
    assert cli.post("/v1/expand", json={"id": "x", "proyecto": "otro"}, headers=h).status_code == 400


def test_exportar_importar_por_la_api_sin_perdida(servidor):
    cli, _, esp, k = servidor
    # Copiar un espacio entero (con su decisiones.jsonl) es cosa de una clave admin: con escritura, 403.
    ha, hb = auth(k["a_escritura"]), auth(k["b_admin"])
    cli.put("/v1/notas/notas/receta.md", content=nota("receta", "La paella lleva azafran y garrofon."), headers=ha)
    cli.put("/v1/notas/estado.md", content="# Estado\n\n## Hoy\n- Probar la exportación.\n".encode(), headers=ha)
    cli.post("/v1/decide", json={"titulo": "Menu", "decision": "Paella los domingos"}, headers=ha)
    pa = cli.get("/v1/exportar", headers=ha)
    assert pa.status_code == 200 and pa.headers["content-type"] == "application/gzip"
    etag_b = cli.get("/v1/exportar", headers=hb).headers["etag"]
    hbe = {**auth(k["b_escritura"]), "If-Match": etag_b}
    assert cli.post("/v1/importar", content=pa.content, headers=hbe).status_code == 403
    r = cli.post("/v1/importar", content=pa.content, headers={**hb, "If-Match": etag_b})
    assert r.status_code == 200 and r.json()["archivos"] == 3
    assert r.headers["etag"] == pa.headers["etag"], "misma revision que el espacio exportado"
    assert cli.get("/v1/exportar", headers=hb).content == pa.content
    qa = cli.post("/v1/ask", json={"q": "que lleva la paella"}, headers=ha).json()
    qb = cli.post("/v1/ask", json={"q": "que lleva la paella"}, headers=hb).json()
    assert qa == qb and "azafran" in qa["texto"]
    assert cli.post("/v1/importar", content=b"basura", headers={**hb, "If-Match": "*"}).status_code == 422


def test_fallos_de_credencial_limitados_por_ip_y_clave(servidor):
    """Las claves inventadas se cortan antes de scrypt, pero nunca dejan fuera a una clave valida (H4/M7)."""
    from certeza_server import cuotas as mod_cuotas

    cli, control, esp, k = servidor
    for _ in range(mod_cuotas.FALLOS_MINUTO):
        assert cli.post("/v1/ask", json={"q": "x"}, headers=auth("cz_000000000000_mal")).status_code == 401
    r = cli.post("/v1/ask", json={"q": "x"}, headers=auth("cz_000000000000_mal"))
    assert r.status_code == 429 and r.json()["error"] == "TOO_MANY_FAILURES"
    assert cli.post("/v1/ask", json={"q": "x"}, headers=auth(k["a_lectura"])).status_code == 200


def test_revocar_desde_otro_proceso_vale_al_momento(servidor, datos):
    from certeza_server.acceso import Control

    cli, control, esp, k = servidor
    h = auth(k["a_escritura"])
    assert cli.post("/v1/ask", json={"q": "x"}, headers=h).status_code == 200  # queda en la cache
    assert Control(datos).revocar(k["a_escritura"].split("_")[1])  # como la CLI: otra instancia
    assert cli.post("/v1/ask", json={"q": "x"}, headers=h).status_code == 401


def test_cuota_de_escrituras_por_minuto(servidor, monkeypatch):
    from certeza_server import cuotas as mod_cuotas

    monkeypatch.setattr(mod_cuotas, "ESCRITURAS_MINUTO", 2)
    cli, _, esp, k = servidor
    h = auth(k["a_escritura"])
    for i in range(2):
        assert cli.post("/v1/decide", json={"titulo": f"t{i}", "decision": "d"}, headers=h).status_code == 200
    r = cli.post("/v1/decide", json={"titulo": "t3", "decision": "d"}, headers=h)
    assert r.status_code == 429 and r.json()["error"] == "WRITE_QUOTA"


def test_importar_corta_una_bomba_de_descompresion(servidor):
    import gzip
    import io
    import tarfile

    cli, _, esp, k = servidor
    crudo = io.BytesIO()
    with tarfile.open(fileobj=crudo, mode="w") as tf:
        info = tarfile.TarInfo("memoria/notas/grande.md")
        info.size = 80 * 1024 * 1024
        tf.addfile(info, io.BytesIO(b"\x00" * info.size))
    blob = gzip.compress(crudo.getvalue())
    assert len(blob) < 1024 * 1024
    r = cli.post("/v1/importar", content=blob, headers={**auth(k["a_escritura"]), "If-Match": "*"})
    assert r.status_code == 413 and r.json()["error"] == "INDEX_LIMIT"
