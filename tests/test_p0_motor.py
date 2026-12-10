"""Arreglos P0 del motor, generales y deterministas (sin modelos: MEM_NO_SEMANTIC=1 en conftest):
1. reservas de seccion: si la seccion que representa a una nota no pasa la validacion, se prueba otra de la misma nota;
2. tablas y codigos exactos: cabecera en filas largas, celdas vacias de CSV/XLSX/Word y codigos sin corte de 200;
3. meses frente a fechas numericas (2026-04-15) en la busqueda y en el pasaje;
4. listados sobre tablas: varias filas si la pregunta pide una lista, sin cambiar las consultas puntuales."""
from __future__ import annotations

import io
import sqlite3
import zipfile
from pathlib import Path

import pytest

from conftest import nota


def _secciones(motor, root: Path, rel: str) -> dict[str, str]:
    con = sqlite3.connect(motor.index_path(root))
    try:
        return dict(con.execute("SELECT section, body FROM docs WHERE file = ? ORDER BY ord", (rel,)).fetchall())
    finally:
        con.close()


# ---------------------------------------------------------------------
# 1. Reservas de seccion
# ---------------------------------------------------------------------
# La primera seccion (la tabla) gana en la busqueda, pero su celda de telefono esta vacia: no contesta.
CONTACTOS = ("## Telefono de proveedores\n| Proveedor | Telefono | Correo |\n|---|---|---|\n"
             "| Zurbelan | - | pedidos@zurbelan.example |\n| Etxe Garbi | 943 000 222 | etxe@garbi.example |\n\n"
             "## Cambios recientes\nDesde marzo Zurbelan atiende en un telefono nuevo, el 944 000 111.\n")


def test_reserva_de_la_misma_nota_contesta_si_la_primera_seccion_falla(proyecto, motor):
    nota(proyecto, "contactos.md", CONTACTOS, name="contactos")
    r = motor.ask(proyecto, "telefono de Zurbelan")
    assert r["top"] is not None and "944 000 111" in r["pasaje"], r["texto"]
    assert r["seccion"] == "Cambios recientes"
    assert r["ids"][0] == r["top"]["id"] and r["meta"].get("reserva")


def test_sin_reservas_la_misma_consulta_se_abstiene(proyecto, motor, monkeypatch):
    nota(proyecto, "contactos.md", CONTACTOS, name="contactos")
    monkeypatch.setattr(motor, "SECCION_RESERVAS", 0)
    assert motor.ask(proyecto, "telefono de Zurbelan")["top"] is None


def test_reservas_no_cambian_la_lista_de_busqueda(proyecto, motor):
    nota(proyecto, "contactos.md", CONTACTOS, name="contactos")
    with motor.Ctx(proyecto) as ctx:
        res = motor.search_ctx(ctx, "telefono de Zurbelan", 5)
    assert len({c["file"] for c in res["cands"]}) == len(res["cands"]), "una nota sale una sola vez"
    assert res["cands"][0]["section"] == "Telefono de proveedores"
    assert [c["section"] for c in res["cands"][0]["reservas"]] == ["Cambios recientes"]


def test_consulta_que_contesta_la_primera_seccion_no_usa_reservas(proyecto, motor):
    nota(proyecto, "contactos.md", CONTACTOS, name="contactos")
    r = motor.ask(proyecto, "telefono de Etxe Garbi")
    assert r["top"] is not None and "943 000 222" in r["pasaje"] and not r["meta"].get("reserva"), r["texto"]


# ---------------------------------------------------------------------
# 2a. Fila Markdown larga: cada trozo conserva su cabecera
# ---------------------------------------------------------------------
def test_partir_fila_larga_lleva_su_parte_de_cabecera(motor):
    cab = "| Buque | Puerto base | Observaciones de mantenimiento | Seguro |"
    fila = f"| Albor Cierzo | Bilbao | {'revision de motores y casco ' * 8}| Poliza PX-4410 con Naval Orbe |"
    trozos = motor._partir_fila(cab, fila, 200)
    assert len(trozos) >= 2
    for sub_cab, sub_fila in trozos:
        cols, vals = motor._celdas(sub_cab), motor._celdas(sub_fila)
        assert cols[0] == "Buque" and vals[0] == "Albor Cierzo" and len(cols) == len(vals)
    ultimo_cab, ultima_fila = trozos[-1]
    assert motor._celdas(ultimo_cab)[-1] == "Seguro" and "PX-4410" in ultima_fila


def test_ask_en_fila_larga_devuelve_columna_y_fila(proyecto, motor):
    obs = "revision anual de motores, casco, helices y equipos de cubierta en dique seco " * 3
    tabla = ("## Flota\n| Buque | Puerto base | Observaciones | Aseguradora |\n|---|---|---|---|\n"
             f"| Albor Cierzo | Bilbao | {obs}| Naval Orbe |\n| Albor Xaloc | Valencia | sin incidencias | Lonja Mar |\n")
    nota(proyecto, "flota.md", tabla, name="flota")
    r = motor.ask(proyecto, "aseguradora del Albor Cierzo")
    assert r["top"] is not None and "Naval Orbe" in r["pasaje"], r["texto"]
    assert "Aseguradora" in r["pasaje"] and "Albor Cierzo" in r["pasaje"] and "Lonja" not in r["pasaje"]


def test_fila_larga_con_la_columna_pedida_vacia_no_contesta(motor):
    cab = "| Buque | Observaciones | Aseguradora |"
    fila = f"| Albor Cierzo | {'revision de motores y casco ' * 15}| - |"
    body = f"{cab}\n|---|---|---|\n{fila}\n"
    terms = motor._query_terms(["aseguradora", "albor", "cierzo"], {})
    assert motor.extract_passage(body, "", terms, 200, query="aseguradora del Albor Cierzo") is None


# ---------------------------------------------------------------------
# 2b. Celdas vacias en CSV, XLSX y Word
# ---------------------------------------------------------------------
def test_tabla_de_documento_conserva_las_celdas_vacias(motor):
    filas = [["nombre", "telefono", "ciudad"], ["Ana Urkiri", "", "Cuenca"], ["Bea Laso", "600111222"]]
    (_, cuerpo), = motor._table_sections(filas, lambda a, b, unico: "Filas")
    lineas = cuerpo.splitlines()
    assert lineas[1] == "nombre: Ana Urkiri; telefono: -; ciudad: Cuenca"
    assert lineas[2] == "nombre: Bea Laso; telefono: 600111222; ciudad: -"


def test_csv_con_celda_pedida_vacia_no_contesta_con_otra_columna(proyecto, motor):
    d = proyecto / "memoria" / "documentos"
    d.mkdir()
    (d / "contactos.csv").write_text("nombre;telefono;ciudad\nAna Urkiri;;Cuenca\nBea Laso;600111222;Teruel\n",
                                     encoding="utf-8")
    r = motor.ask(proyecto, "telefono de Ana Urkiri")
    assert r["top"] is None, r["texto"]
    r = motor.ask(proyecto, "telefono de Bea Laso")
    assert r["top"] is not None and "600111222" in r["pasaje"], r["texto"]
    r = motor.ask(proyecto, "ciudad de Ana Urkiri")
    assert r["top"] is not None and "Cuenca" in r["pasaje"], r["texto"]


def test_xlsx_con_huecos_no_desplaza_columnas(proyecto, motor):
    openpyxl = pytest.importorskip("openpyxl")
    d = proyecto / "memoria" / "documentos"
    d.mkdir()
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Contactos"
    ws.append(["nombre", "telefono", "ciudad"])
    ws.append(["Ana Urkiri", None, "Cuenca"])
    wb.save(d / "contactos.xlsx")
    motor.ask(proyecto, "telefono de Ana Urkiri")  # indexa
    cuerpo = _secciones(motor, proyecto, "memoria/documentos/contactos.xlsx")["Hoja: Contactos"]
    assert "nombre: Ana Urkiri; telefono: -; ciudad: Cuenca" in cuerpo


def _docx_tabla(filas_xml: str) -> bytes:
    w = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
    doc = f'<w:document {w}><w:body><w:tbl>{filas_xml}</w:tbl></w:body></w:document>'
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("word/document.xml", doc)
    return buf.getvalue()


def _tc(texto: str, span: int = 1) -> str:
    pr = f'<w:tcPr><w:gridSpan w:val="{span}"/></w:tcPr>' if span > 1 else ""
    return f"<w:tc>{pr}<w:p><w:r><w:t>{texto}</w:t></w:r></w:p></w:tc>"


def test_word_sin_librerias_alinea_celdas_combinadas_y_saltadas(motor):
    filas = ("<w:tr>" + _tc("Zona") + _tc("Lunes") + _tc("Martes") + _tc("Precio") + "</w:tr>"
             "<w:tr>" + _tc("Norte") + _tc("Cerrado", 2) + _tc("120") + "</w:tr>"
             '<w:tr><w:trPr><w:gridBefore w:val="1"/></w:trPr>' + _tc("9-14") + _tc("9-14") + _tc("95") + "</w:tr>")
    _, tablas = motor._docx_parts_stdlib(_docx_tabla(filas))
    assert tablas == [[["Zona", "Lunes", "Martes", "Precio"], ["Norte", "Cerrado", "Cerrado", "120"],
                       ["", "9-14", "9-14", "95"]]]


# ---------------------------------------------------------------------
# 2c. Codigo exacto que esta en el corpus aunque la frase FTS case con mas de 200 secciones
# ---------------------------------------------------------------------
def test_version_exacta_no_se_pierde_por_el_corte_de_200(proyecto, motor):
    tramos = "\n\n".join(f"## Tramo {i}\nRecorrido de 2,6 km." for i in range(260))
    nota(proyecto, "tramos.md", f"# Tramos\n\n{tramos}", name="tramos")
    relleno = " ".join(f"La pantalla {i} muestra el inventario del almacen y sus movimientos." for i in range(40))
    nota(proyecto, "versiones.md", f"## Notas de la version\n{relleno}\nLa version 2.6 trae el modo oscuro.",
         name="versiones")
    consulta = "que trae la version 2.6"
    ident = motor.identificadores(consulta)[0]
    with motor.Ctx(proyecto) as ctx:
        viejo = [r for r in motor._run_fts(ctx, " OR ".join(ident["fts"]), 200, False, {})
                 if ident["rx"].search(motor.fold(r["body"]))]
        assert viejo == [], "el caso debe dejar la seccion buena fuera de las 200 primeras por BM25"
        assert [r["file"] for r in motor._docs_con_id(ctx, ident, False)] == ["memoria/notas/versiones.md"]
    r = motor.ask(proyecto, consulta)
    assert "no menciona nunca" not in (r["meta"].get("abstencion") or ""), r["texto"]
    assert r["top"] is not None and "modo oscuro" in r["pasaje"], r["texto"]


def test_codigo_que_no_existe_sigue_abstenido(proyecto, motor):
    nota(proyecto, "versiones.md", "## Versiones\nLa version 2.6 trae el modo oscuro.", name="versiones")
    r = motor.ask(proyecto, "que trae la version 2.9")
    assert r["top"] is None and "no menciona nunca" in r["meta"]["abstencion"], r["texto"]


# ---------------------------------------------------------------------
# 3. Meses frente a fechas ISO
# ---------------------------------------------------------------------
HISTORIAL = ("## Estiba\n- 2026-02-16: pasamos de StowMar a Baliza Plan para planificar la estiba.\n"
             "- 2026-04-20: la estiba de contenedores frigorificos la revisa Frio Norte.\n"
             "- 2026-10-05: la estiba de peligrosos exige doble firma del primer oficial.\n")


def test_fechas_mes_y_anos(proyecto, motor):
    assert motor.fechas_mes("abril", ["2026"]) == ["2026 04", "04 2026"]
    assert motor.fechas_mes("April", ["2025"]) == ["2025 04", "04 2025"]
    assert motor.fechas_mes("estiba", ["2026"]) == []
    nota(proyecto, "historial.md", HISTORIAL, name="historial")
    with motor.Ctx(proyecto) as ctx:
        assert motor.anos_busqueda(ctx, ["estiba", "abril"]) == ["2026"]
        assert motor.anos_busqueda(ctx, ["estiba", "abril", "2024"]) == ["2024"]
        assert motor.anos_busqueda(ctx, ["estiba"]) == []


@pytest.mark.parametrize("consulta,dato", [
    ("que cambio en la estiba en abril", "Frio Norte"),
    ("que se decidio sobre la estiba en octubre de 2026", "doble firma"),
])
def test_mes_de_la_consulta_casa_con_fecha_iso(proyecto, motor, consulta, dato):
    nota(proyecto, "historial.md", HISTORIAL, name="historial")
    nota(proyecto, "glosario.md", "## Stowage\nStowage es la estiba de la carga en el buque.", name="glosario")
    r = motor.ask(proyecto, consulta)
    assert r["top"] is not None and dato in r["pasaje"], r["texto"]


def test_mes_sin_fecha_de_ese_mes_sigue_abstenido(proyecto, motor):
    nota(proyecto, "historial.md", HISTORIAL, name="historial")
    r = motor.ask(proyecto, "que cambio en la estiba en julio")
    assert r["top"] is None, r["texto"]


def test_mes_no_se_corrige_como_errata(proyecto, motor):
    nota(proyecto, "historial.md", HISTORIAL + "- Abrir el almacen exige dos llaves.\n", name="historial")
    with motor.Ctx(proyecto) as ctx:
        assert "abril" not in motor.corregir_erratas(ctx, "que cambio en la estiba en abril")
        assert motor._nombres_ausentes(ctx, "what changed in April") == []
        assert motor._nombres_ausentes(ctx, "que dijo Abril sobre la estiba") == ["Abril"], "Abril puede ser un nombre"


def test_comparacion_entre_dos_meses_trae_ambas_lineas(proyecto, motor):
    nota(proyecto, "historial.md", HISTORIAL, name="historial")
    r = motor.ask(proyecto, "que se decidio sobre la estiba en febrero frente a octubre")
    assert r["top"] is not None, r["texto"]
    assert "2026-02-16" in r["pasaje"] and "2026-10-05" in r["pasaje"], r["texto"]
    assert len(r["pasaje"]) <= motor.ASK_HARD_CAP


# ---------------------------------------------------------------------
# 4. Listados sobre tablas
# ---------------------------------------------------------------------
INCIDENTES = ("## Tabla de incidentes\n| Codigo | Fecha | Puerto | Tipo | Gravedad |\n|---|---|---|---|---|\n"
              "| INC-26-001 | 2026-01-12 | Vigo | averia de grua | leve |\n"
              "| INC-26-002 | 2026-03-03 | Bilbao | caida de carga | grave |\n"
              "| INC-26-003 | 2026-10-02 | Huelva | averia de motor | grave |\n"
              "| INC-26-004 | 2026-10-15 | Vigo | contenedor danado | leve |\n"
              "| INC-26-005 | 2026-10-28 | Malaga | averia de motor | grave |\n"
              "| INC-26-006 | 2026-11-04 | Huelva | caida de carga | leve |\n")


@pytest.mark.parametrize("consulta,dentro,fuera", [
    ("Lista todos los incidentes de octubre de 2026", ["INC-26-003", "INC-26-004", "INC-26-005"],
     ["INC-26-001", "INC-26-002", "INC-26-006"]),
    ("Que incidentes graves ha habido con averia de motor", ["INC-26-003", "INC-26-005"],
     ["INC-26-001", "INC-26-004"]),
])
def test_listado_devuelve_las_filas_que_casan(proyecto, motor, consulta, dentro, fuera):
    nota(proyecto, "incidentes.md", INCIDENTES, name="incidentes")
    r = motor.ask(proyecto, consulta)
    assert r["top"] is not None, r["texto"]
    assert "| Codigo |" in r["pasaje"] and len(r["pasaje"]) <= motor.LISTADO_MAX_CHARS
    assert all(c in r["pasaje"] for c in dentro) and not any(c in r["pasaje"] for c in fuera), r["pasaje"]


def _pasaje(motor, body: str, consulta: str, foco: str = "") -> str | None:
    terms = motor._query_terms(motor.tokenize_query(consulta), {})
    return motor.extract_passage(body, "", terms, 280, query=consulta, foco=foco)


def test_listado_no_lo_desempata_el_foco_del_reranker(motor):
    cuerpo = INCIDENTES.split("\n", 1)[1]
    foco = "INC-26-003 2026-10-02 Huelva averia de motor grave"  # el reranker solo vio una de las filas
    p = _pasaje(motor, cuerpo, "Que incidentes graves ha habido con averia de motor", foco)
    assert "INC-26-003" in p and "INC-26-005" in p, p


def test_mes_pedido_gana_a_la_linea_del_foco(motor):
    cuerpo = HISTORIAL.split("\n", 1)[1]
    foco = "2026-02-16: pasamos de StowMar a Baliza Plan para planificar la estiba."
    p = _pasaje(motor, cuerpo, "que paso con la estiba en octubre", foco)
    assert "2026-10-05" in p, p


def test_consulta_puntual_sobre_la_tabla_sigue_dando_una_fila(proyecto, motor):
    nota(proyecto, "incidentes.md", INCIDENTES, name="incidentes")
    r = motor.ask(proyecto, "gravedad del incidente INC-26-004")
    assert r["top"] is not None and "INC-26-004" in r["pasaje"], r["texto"]
    assert not any(c in r["pasaje"] for c in ("INC-26-003", "INC-26-005")), r["pasaje"]


def test_pide_listado(motor):
    for q in ("Lista todos los incidentes", "¿Cuántos proveedores hay?", "¿Cuáles son los clientes?",
              "¿Qué buques navegan con bandera de Malta?", "which ships fly the flag", "how many ports"):
        assert motor.pide_listado(q), q
    for q in ("¿Qué gravedad tuvo el incidente INC-26-004?", "telefono de Ana", "¿Cuándo cambió el proveedor?"):
        assert not motor.pide_listado(q), q
