"""Tests unitarios del hardening menor (cabos sueltos Red Team):
1. Nombres reservados de Windows con doble extension (CON.txt.md, NUL.foo.md, etc.).
2. Reconstruccion automatica de index.sqlite ante sqlite3.DatabaseError.
3. Socket del worker semantico sin SO_REUSEADDR en Windows (usando SO_EXCLUSIVEADDRUSE).
"""
from __future__ import annotations

import os
import socket
import sqlite3

import pytest

from conftest import crear_proyecto, nota
from nube import paquete


# ---------------------------------------------------------------------
# 1. Nombres reservados de Windows con doble extension
# ---------------------------------------------------------------------
@pytest.mark.parametrize("rel", [
    "memoria/notas/CON.md",
    "memoria/notas/CON.txt.md",
    "memoria/notas/NUL.foo.md",
    "memoria/notas/nul.a.b.md",
    "memoria/notas/PRN.backup.md",
    "memoria/notas/AUX.tar.md",
    "memoria/notas/COM1.v2.md",
    "memoria/notas/lpt9.old.jsonl",
    "memoria/notas/CONIN$.md",
    "memoria/notas/CONOUT$.txt.md",
    "memoria/notas/CON .md",
    "memoria/AUX.dir/normal.md",
])
def test_is_data_rel_bloquea_nombres_reservados_windows_con_doble_extension(motor, rel):
    assert not motor.is_data_rel(rel, []), f"Deberia bloquear {rel}"


@pytest.mark.parametrize("rel", [
    "memoria/notas/CONSEJO.md",
    "memoria/notas/contrato.v2.md",
    "memoria/notas/consulta.txt.md",
    "memoria/notas/auxiliar.md",
    "memoria/notas/comunicacion.md",
    "memoria/notas/nulo.txt.md",
])
def test_is_data_rel_permite_nombres_normales_parecidos(motor, rel):
    assert motor.is_data_rel(rel, []), f"No deberia bloquear {rel}"


def test_confirm_note_rechaza_nombre_reservado_con_doble_extension(tmp_path, motor):
    root = crear_proyecto(tmp_path)
    with pytest.raises(PermissionError, match="reservado"):
        motor.confirm_note(root, "CON.txt.md")
    with pytest.raises(PermissionError, match="reservado"):
        motor.confirm_note(root, "sub/NUL.foo.md")


def test_nube_paquete_rechaza_reservado_con_doble_extension():
    blob = paquete.pack({"memoria/notas/CON.txt.md": b"# intento\n"})
    with pytest.raises(paquete.PaqueteError, match="politica de datos"):
        paquete.unpack_verified(blob)


# ---------------------------------------------------------------------
# 2. Reconstruccion automatica de index.sqlite corrupto
# ---------------------------------------------------------------------
def test_build_index_y_ask_reconstruyen_index_sqlite_corrupto(tmp_path, motor):
    root = crear_proyecto(tmp_path)
    nota(root, "puerto.md", "## Puerto\nEl servicio escucha en el puerto 7432.", name="puerto")
    motor.build_index(root)

    db_p = motor.index_path(root)
    assert db_p.is_file()
    # Corromper cabecera y ficheros WAL/SHM con bytes basura
    db_p.write_bytes(b"NO_ES_UNA_BASE_SQLITE_CORRUPTA\x00" * 200)
    db_p.with_name(db_p.name + "-wal").write_bytes(b"WAL_ROTO\x00" * 50)

    info = motor.build_index(root)
    assert info.get("reconstruido") is True
    assert info["total_docs"] >= 1

    out = motor.ask(root, "en que puerto escucha el servicio")
    assert "7432" in out["texto"]


def test_ctx_sin_index_y_search_docs_reconstruyen_db_corrupta(tmp_path, motor):
    root = crear_proyecto(tmp_path)
    nota(root, "clave.md", "## Codigo\nEl codigo de acceso del almacen es ALM-9081.", name="clave")
    motor.build_index(root)

    db_p = motor.index_path(root)
    db_p.write_bytes(b"\xff\x00BASURA_SQLITE" * 128)

    with motor.Ctx(root, index=False) as ctx:
        count = ctx.conn.execute("SELECT COUNT(*) FROM docs").fetchone()[0]
    assert count >= 1

    # Corromper de nuevo y verificar que search_docs recupera automaticamente
    db_p.write_bytes(b"\x00CORRUPTO_DE_NUEVO" * 128)
    hits = motor.search_docs(root, "ALM-9081")
    assert hits and any("ALM-9081" in (h.get("snippet") or h.get("body") or "") for h in hits)


def test_corrupcion_interior_en_lectura_reintenta_una_vez_y_recupera(tmp_path, motor, monkeypatch):
    root = crear_proyecto(tmp_path)
    nota(root, "cuota.md", "## Cuota\nLa cuota mensual vigente es 49 euros.", name="cuota")
    motor.build_index(root)

    orig_ask_ctx = motor.ask_ctx
    llamadas = {"n": 0}

    def flaky_ask_ctx(ctx, *a, **kw):
        llamadas["n"] += 1
        if llamadas["n"] == 1:
            raise sqlite3.DatabaseError("database disk image is malformed")
        return orig_ask_ctx(ctx, *a, **kw)

    monkeypatch.setattr(motor, "ask_ctx", flaky_ask_ctx)
    out = motor.ask(root, "cual es la cuota mensual")
    assert llamadas["n"] == 2
    assert "49" in out["texto"]


# ---------------------------------------------------------------------
# 3. Socket del worker semantico en Windows (sin SO_REUSEADDR)
# ---------------------------------------------------------------------
def test_socket_worker_en_windows_no_activa_so_reuseaddr(motor, monkeypatch):
    opciones = []

    class FakeSocket:
        def __init__(self, family, kind):
            self.family = family
            self.kind = kind
            self.bound = None

        def setsockopt(self, level, optname, value):
            opciones.append((level, optname, value))

        def bind(self, addr):
            self.bound = addr

    monkeypatch.setattr(socket, "socket", FakeSocket)
    monkeypatch.setattr(motor.os, "name", "nt")
    srv = motor._crear_socket_worker()
    assert srv.bound == ("127.0.0.1", 0)
    optnames = [opt for _, opt, _ in opciones]
    assert socket.SO_REUSEADDR not in optnames
    if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
        assert socket.SO_EXCLUSIVEADDRUSE in optnames


def test_socket_worker_en_posix_activa_so_reuseaddr(motor, monkeypatch):
    opciones = []

    class FakeSocket:
        def __init__(self, family, kind):
            self.bound = None

        def setsockopt(self, level, optname, value):
            opciones.append((level, optname, value))

        def bind(self, addr):
            self.bound = addr

    monkeypatch.setattr(socket, "socket", FakeSocket)
    monkeypatch.setattr(motor.os, "name", "posix")
    srv = motor._crear_socket_worker()
    assert srv.bound == ("127.0.0.1", 0)
    assert (socket.SOL_SOCKET, socket.SO_REUSEADDR, 1) in opciones


@pytest.mark.skipif(os.name != "nt", reason="Verificacion real de socket Win32")
def test_socket_worker_real_windows_tiene_reuseaddr_desactivado(motor):
    srv = motor._crear_socket_worker()
    try:
        assert srv.getsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR) == 0
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            assert srv.getsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE) != 0
    finally:
        srv.close()
