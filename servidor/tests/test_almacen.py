"""Almacen por espacio: aislamiento, conexiones blindadas, transacciones y exportar/importar sin perdida."""
from __future__ import annotations

import sqlite3
import uuid

import pytest
from conftest import SECRETO, nota

from certeza_server import almacen
from certeza_server.almacen import Espacio, ErrorAlmacen


def _nuevo(datos) -> Espacio:
    eid = str(uuid.uuid4())
    almacen.crear_espacio(datos, eid)
    return Espacio(datos, eid)


def test_dos_espacios_estan_aislados_en_indice_cache_y_exportacion(datos):
    from certeza_server.motor_ref import motor

    a, b = _nuevo(datos), _nuevo(datos)
    a.guardar({"memoria/notas/proveedor.md": nota("proveedor", "El proveedor de fibra es Zarzaluz desde 2026.")})
    b.guardar({"memoria/notas/otra.md": nota("otra", "En este espacio solo hablamos de jardineria y riego.")})
    out_a = motor.ask_ctx(a.contexto(), "proveedor de fibra")
    out_b = motor.ask_ctx(b.contexto(), "proveedor de fibra")
    assert out_a["estado"] == "respuesta" and "Zarzaluz" in out_a["pasaje"]
    assert "Zarzaluz" not in str(out_b), "un espacio nunca ve datos de otro"
    assert not b.citas_vigentes([out_a["top"]["id"]])
    assert a.db != b.db and a.db.parent.name == a.id
    assert set(a.fuentes()) == {"memoria/notas/proveedor.md"} and set(b.fuentes()) == {"memoria/notas/otra.md"}
    assert a.contexto().db_path != b.contexto().db_path


def test_id_de_espacio_no_valido_o_inexistente_no_crea_nada(datos):
    with pytest.raises(ErrorAlmacen):
        Espacio(datos, "../otro")
    with pytest.raises(ErrorAlmacen):
        Espacio(datos, str(uuid.uuid4()))
    assert not (datos / "tenants").exists() or not any((datos / "tenants").iterdir())


def test_autorizador_bloquea_attach_y_extensiones_y_mode_rw_no_crea(datos, tmp_path):
    a, b = _nuevo(datos), _nuevo(datos)
    conn = almacen.abrir(a.db)
    with pytest.raises(sqlite3.DatabaseError):
        conn.execute(f"ATTACH DATABASE '{b.db.as_posix()}' AS otro")
    with pytest.raises(sqlite3.DatabaseError):
        conn.execute("SELECT load_extension('cualquiera')")
    assert conn.execute("PRAGMA trusted_schema").fetchone()[0] == 0
    with pytest.raises(sqlite3.OperationalError):
        almacen.abrir(tmp_path / "no-existe.sqlite")
    assert not (tmp_path / "no-existe.sqlite").exists()
    conn.close()


def test_rutas_y_secretos_se_bloquean_al_escribir(datos):
    a = _nuevo(datos)
    for mala in ("../fuera.md", "memoria/../x.md", "memoria/.oculto/x.md", "memoria/notas/CON.md", "otro/x.md",
                 "memoria/script.py"):
        with pytest.raises(ErrorAlmacen) as e:
            a.guardar({mala: b"hola"})
        assert e.value.code == "UNSAFE_PATH", mala
    with pytest.raises(ErrorAlmacen) as e:
        a.guardar({"memoria/notas/clave.md": nota("clave", f"token = {SECRETO}")})
    assert e.value.code == "SECRET_BLOCKED"
    with pytest.raises(ErrorAlmacen) as e:
        a.decidir("Acceso", f"usar {SECRETO}", "porque si")
    assert e.value.code == "SECRET_BLOCKED"
    assert a.fuentes() == {}


def test_decision_en_la_misma_transaccion_que_su_indice(datos):
    from certeza_server.motor_ref import motor

    a = _nuevo(datos)
    d1 = a.decidir("Base de datos", "Usamos SQLite por espacio", "aislamiento fisico", clave="k1")
    assert a.decidir("Base de datos", "Usamos SQLite por espacio", "aislamiento fisico", clave="k1")["reutilizada"]
    with pytest.raises(ErrorAlmacen) as e:
        a.decidir("Base de datos", "Otra cosa", "x", clave="k1")
    assert e.value.code == "KEY_CONFLICT"
    d2 = a.decidir("Base de datos", "Usamos Postgres", "pruebas", sustituye=d1["id"])
    filas = dict(a.conn.execute("SELECT id, status FROM docs WHERE kind = 'decision'").fetchall())
    assert filas == {d1["id"]: "overturned", d2["id"]: "active"}
    lineas = a.fuentes()["memoria/decisiones.jsonl"].decode("utf-8").strip().split("\n")
    assert len(lineas) == 2
    # Si el indexado falla, la decision tampoco queda guardada.
    original = motor.index_verified

    def roto(*a_, **k):
        raise RuntimeError("fallo simulado")

    motor.index_verified = roto
    try:
        with pytest.raises(RuntimeError):
            a.decidir("Otra", "No debe quedar", "x")
    finally:
        motor.index_verified = original
    assert len(a.fuentes()["memoria/decisiones.jsonl"].decode("utf-8").strip().split("\n")) == 2
    assert not a.conn.in_transaction


def test_exportar_importar_sin_perdida_y_mismas_respuestas(datos):
    from certeza_server.motor_ref import motor, paquete

    a = _nuevo(datos)
    a.guardar({
        "memoria/notas/proveedor.md": nota("proveedor", "El proveedor de fibra es Zarzaluz desde 2026."),
        "memoria/notas/MEMORY.md": b"# Indice\n- [proveedor](proveedor.md) - quien da la fibra\n",
        "memoria/estado.md": "# Estado\n\n## En curso\n- Migrar el router (ñandú y acentos).\n".encode("utf-8"),
        "memoria/documentos/tarifas.csv": b"plan,precio\nbasico,30\n",
        "memoria/.mem-config.json": b'{"synonyms": {"fibra": ["internet"]}}',
    })
    a.decidir("Router", "Cambiar el router en enero", "el viejo falla")
    paquete_a = a.exportar()
    b = _nuevo(datos)
    b.guardar({"memoria/notas/vieja.md": nota("vieja", "Esto desaparece al importar porque se sustituye todo.")})
    assert b.importar(paquete_a)["archivos"] == 6
    assert b.fuentes() == a.fuentes()
    assert b.exportar() == paquete_a, "exportar es determinista: mismo paquete byte a byte"
    for q in ("quien da internet", "router", "precio del plan basico", "desaparece"):
        oa, ob = motor.ask_ctx(a.contexto(), q), motor.ask_ctx(b.contexto(), q)
        assert (oa["estado"], oa["ids"], oa.get("pasaje")) == (ob["estado"], ob["ids"], ob.get("pasaje")), q
    # El paquete es el de la nube: lo lee su extractor verificado.
    archivos, _ = paquete.unpack_verified(paquete_a)
    assert archivos == a.fuentes()


def test_importar_rechaza_paquetes_alterados(datos):
    from certeza_server.motor_ref import paquete

    a = _nuevo(datos)
    import gzip

    bueno = paquete.pack({"memoria/estado.md": b"# Estado original\n"})
    alterado = gzip.compress(gzip.decompress(bueno).replace(b"# Estado original", b"# Estado cambiado"))
    with pytest.raises(ErrorAlmacen) as e:
        a.importar(alterado)
    assert e.value.code == "DATA_INVALID"
    with pytest.raises(ErrorAlmacen):
        a.importar(bueno[: len(bueno) // 2])
    with pytest.raises(ErrorAlmacen):
        a.importar(b"no es un paquete")
    with pytest.raises(ErrorAlmacen) as e:
        a.importar(paquete.pack({"memoria/notas/x.md": nota("x", f"clave {SECRETO}")}))
    assert e.value.code == "SECRET_BLOCKED"
    assert a.fuentes() == {}


def test_reabrir_un_espacio_reconstruye_el_indice_si_falta(datos):
    a = _nuevo(datos)
    a.guardar({"memoria/notas/n.md": nota("n", "Dato que sobrevive a un esquema nuevo del motor.")})
    a.conn.execute("DELETE FROM files")
    a.conn.execute("DELETE FROM docs")
    a.cerrar()
    b = Espacio(datos, a.id)
    assert b.conn.execute("SELECT COUNT(*) FROM docs").fetchone()[0] > 0
