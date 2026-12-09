"""Documentos .txt/.csv/.tsv/.pdf/.docx/.xlsx: indice local, avisos limpios y nunca en la nube."""
from __future__ import annotations

import importlib.util
import io
import sys
from pathlib import Path

import pytest

from conftest import crear_proyecto


def _pdf(paginas: list[str]) -> bytes:
    """PDF minimo valido (solo biblioteca estandar). Una pagina con texto vacio no lleva capa de texto."""
    n = len(paginas)
    objs = ["<< /Type /Catalog /Pages 2 0 R >>",
            "<< /Type /Pages /Kids [" + " ".join(f"{4 + 2 * i} 0 R" for i in range(n)) + f"] /Count {n} >>",
            "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    for i, texto in enumerate(paginas):
        stream = f"BT /F1 12 Tf 72 720 Td ({texto}) Tj ET" if texto else ""
        objs.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
                    f"/Resources << /Font << /F1 3 0 R >> >> /Contents {5 + 2 * i} 0 R >>")
        objs.append(f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream")
    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offsets = []
    for k, obj in enumerate(objs, 1):
        offsets.append(out.tell())
        out.write(f"{k} 0 obj\n{obj}\nendobj\n".encode("latin-1"))
    xref = out.tell()
    out.write(f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode())
    for off in offsets:
        out.write(f"{off:010d} 00000 n \n".encode())
    out.write(f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode())
    return out.getvalue()


@pytest.fixture
def docs_dir(proyecto) -> Path:
    d = proyecto / "memoria" / "documentos"
    d.mkdir()
    return d


def _secciones(motor, root: Path, rel: str) -> dict[str, str]:
    import sqlite3

    con = sqlite3.connect(motor.index_path(root))
    try:
        return dict(con.execute("SELECT section, body FROM docs WHERE file = ? ORDER BY ord", (rel,)).fetchall())
    finally:
        con.close()


def test_txt_largo_en_documentos_se_encuentra_con_ask(proyecto, docs_dir, motor):
    relleno = "\n\n".join(f"Parrafo {i} sobre logistica general y rutas habituales del reparto." for i in range(80))
    (docs_dir / "manual.txt").write_text(relleno + "\n\nEl codigo del almacen secundario es zanahoria azul.\n",
                                         encoding="utf-8")
    out = motor.ask(proyecto, "codigo almacen secundario zanahoria")
    assert out["top"] is not None and "zanahoria azul" in out["pasaje"]
    secs = _secciones(motor, proyecto, "memoria/documentos/manual.txt")
    assert len(secs) > 1 and all(s.startswith("Parte ") for s in secs)
    assert all(len(b) <= motor.DOC_CHUNK_CHARS for b in secs.values())


def test_csv_con_punto_y_coma_y_tsv_conservan_cabecera(proyecto, docs_dir, motor):
    filas = [f"Cliente{i};Madrid;{i},50" for i in range(1, 40)]
    filas[29] = "Ferreteria Quintanar;Cuenca;99,90"
    (docs_dir / "clientes.csv").write_text("nombre;ciudad;importe\n" + "\n".join(filas) + "\n", encoding="utf-8-sig")
    (docs_dir / "rutas.tsv").write_text("ruta\tconductor\nR7\tEustaquio Mendiola\n", encoding="utf-8")

    out = motor.ask(proyecto, "Ferreteria Quintanar")
    assert out["top"] is not None and out["seccion"] == "Filas 26-39"
    secs = _secciones(motor, proyecto, "memoria/documentos/clientes.csv")
    assert list(secs) == ["Filas 1-25", "Filas 26-39"]
    bloque2 = secs["Filas 26-39"]
    assert bloque2.startswith("Cabecera: nombre | ciudad | importe")
    assert "nombre: Ferreteria Quintanar; ciudad: Cuenca; importe: 99,90" in bloque2

    out = motor.ask(proyecto, "conductor Eustaquio Mendiola")
    assert out["top"] is not None and "conductor: Eustaquio Mendiola" in out["pasaje"]


def test_pdf_por_pagina_y_escaneado(proyecto, docs_dir, motor):
    if not (importlib.util.find_spec("pypdf") or importlib.util.find_spec("pymupdf")):
        pytest.skip("sin pypdf ni pymupdf")
    (docs_dir / "contrato.pdf").write_bytes(_pdf(["Portada del contrato", "Penalizacion por retraso: doscientos euros"]))
    (docs_dir / "escaneo.pdf").write_bytes(_pdf([""]))
    info = motor.build_index(proyecto)
    assert any("PDF sin capa de texto (posible escaneo): escaneo.pdf" in p for p in info["problemas"])
    out = motor.ask(proyecto, "penalizacion retraso")
    assert out["top"] is not None and out["seccion"] == "Pagina 2"
    # El aviso sigue visible aunque el archivo venga del cache.
    info = motor.build_index(proyecto)
    assert info["updated_files"] == 0
    assert any("escaneo.pdf" in p for p in info["problemas"])


def test_pdf_sin_librerias_avisa_y_se_reintenta_al_instalarlas(proyecto, docs_dir, motor, monkeypatch):
    (docs_dir / "contrato.pdf").write_bytes(_pdf(["Clausula de confidencialidad mercurial"]))
    with monkeypatch.context() as m:
        for mod in ("pypdf", "pymupdf", "fitz"):
            m.setitem(sys.modules, mod, None)  # import -> ImportError
        info = motor.build_index(proyecto)
        assert "PDF omitido (instala pypdf para indexar PDFs): contrato.pdf" in info["problemas"]
        assert _secciones(motor, proyecto, "memoria/documentos/contrato.pdf") == {}
    if not (importlib.util.find_spec("pypdf") or importlib.util.find_spec("pymupdf")):
        return
    info = motor.build_index(proyecto)
    assert info["updated_files"] == 1 and not any("contrato.pdf" in p for p in info["problemas"])
    assert motor.ask(proyecto, "clausula confidencialidad mercurial")["top"] is not None


def test_pdf_corrupto_no_rompe_el_indice(proyecto, docs_dir, motor):
    (docs_dir / "roto.pdf").write_bytes(b"%PDF-1.4 esto no es un pdf")
    (docs_dir / "nota.txt").write_text("Texto normal sobre girasoles.\n", encoding="utf-8")
    info = motor.build_index(proyecto)
    assert any("roto.pdf" in p for p in info["problemas"])
    assert motor.ask(proyecto, "girasoles")["top"] is not None


def test_xlsx_por_hoja_con_cabecera(proyecto, docs_dir, motor):
    openpyxl = pytest.importorskip("openpyxl")
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Tarifas"
    ws.append(["zona", "precio"])
    for i in range(1, 31):
        ws.append([f"Zona{i}", i * 10])
    ws["A29"] = "Lanzarote"
    wb.create_sheet("Notas").append(["El proveedor de cajas es Cartonajes Ibiza"])
    wb.save(docs_dir / "tarifas.xlsx")

    out = motor.ask(proyecto, "Lanzarote precio")
    assert out["top"] is not None and out["seccion"] == "Tarifas (filas 26-30)"
    secs = _secciones(motor, proyecto, "memoria/documentos/tarifas.xlsx")
    assert secs["Tarifas (filas 26-30)"].startswith("Cabecera: zona | precio")
    assert "zona: Lanzarote; precio: 280" in secs["Tarifas (filas 26-30)"]
    assert "Hoja: Notas" in secs


def test_docx_con_encabezados_y_tablas(proyecto, docs_dir, motor, monkeypatch):
    from test_arreglos_criticos import docx_minimo

    monkeypatch.setitem(sys.modules, "docx", None)  # sin python-docx: lector nativo de la biblioteca estandar
    docx_minimo(docs_dir / "garantias.docx")
    out = motor.ask(proyecto, "garantia bombas hidraulicas")
    assert out["top"] is not None and out["seccion"] == "Garantias"
    out = motor.ask(proyecto, "proveedor Hidraulicas Tormes")
    assert out["top"] is not None and out["seccion"] == "Tabla 1"


def test_docx_roto_y_xlsx_sin_libreria_avisan(proyecto, docs_dir, motor, monkeypatch):
    monkeypatch.setitem(sys.modules, "docx", None)
    monkeypatch.setitem(sys.modules, "openpyxl", None)
    (docs_dir / "a.docx").write_bytes(b"PK\x03\x04 falso")
    (docs_dir / "b.xlsx").write_bytes(b"PK\x03\x04 falso")
    info = motor.build_index(proyecto)
    assert any(x.startswith("No se pudo leer a.docx: BadZipFile") for x in info["problemas"])
    assert "XLSX omitido (instala openpyxl para indexar Excel): b.xlsx" in info["problemas"]


def test_binarios_nunca_en_data_files_y_extra_dirs(tmp_path, motor):
    root = crear_proyecto(tmp_path, extra_dirs=["docs"])
    docs = root / "memoria" / "documentos"
    docs.mkdir()
    for d in (docs, root / "docs"):
        (d / "x.pdf").write_bytes(_pdf(["Inventario de tornillos galvanizados"]))
        (d / "x.docx").write_bytes(b"PK\x03\x04")
        (d / "x.xlsx").write_bytes(b"PK\x03\x04")
        (d / "~$abierto.docx").write_bytes(b"bloqueo")
        (d / "x.txt").write_text("texto plano\n", encoding="utf-8")
    rels = [rel for rel, _ in motor.data_files(root)[0]]
    assert not any(r.endswith((".pdf", ".docx", ".xlsx")) for r in rels)
    assert "memoria/documentos/x.txt" in rels and "docs/x.txt" in rels
    fuentes = {rel for rel, _, kind in motor.index_sources(root.resolve(), motor.load_config(root))[0] if kind == "doc"}
    assert {"memoria/documentos/x.pdf", "docs/x.pdf", "docs/x.docx", "docs/x.xlsx"} <= fuentes
    assert not any("~$" in r for r in fuentes)
    motor.build_index(root)  # no debe romper aunque los .docx/.xlsx sean basura
    if importlib.util.find_spec("pypdf") or importlib.util.find_spec("pymupdf"):
        assert motor.ask(root, "tornillos galvanizados")["top"] is not None


def test_binario_demasiado_grande_se_omite_con_aviso(proyecto, docs_dir, motor, monkeypatch):
    monkeypatch.setattr(motor, "MAX_DOC_BIN_BYTES", 10)
    (docs_dir / "enorme.pdf").write_bytes(_pdf(["texto"]))
    info = motor.build_index(proyecto)
    assert any("memoria/documentos/enorme.pdf supera" in p for p in info["problemas"])
    assert _secciones(motor, proyecto, "memoria/documentos/enorme.pdf") == {}


def test_cache_incremental_no_reextrae(proyecto, docs_dir, motor, monkeypatch):
    (docs_dir / "a.csv").write_text("x,y\n1,2\n", encoding="utf-8")
    (docs_dir / "b.pdf").write_bytes(_pdf(["hola mundo"]))
    (docs_dir / "c.txt").write_text("texto\n", encoding="utf-8")
    assert motor.build_index(proyecto)["updated_files"] > 0
    llamadas = []
    monkeypatch.setattr(motor, "_extract_doc_sections", lambda p, data: llamadas.append(p) or ([], None))
    assert motor.build_index(proyecto)["updated_files"] == 0
    assert llamadas == []
