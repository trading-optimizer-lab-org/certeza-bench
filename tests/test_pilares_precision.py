"""Cinco pilares generales de precision del buscador (sin reglas de ningun proyecto):
1. codigos y versiones exactos (pegados, inexistentes, con o sin "v"),
2. pasaje en tablas, pares palabra + numero y titulo de seccion con dato,
3. estado vigente frente a notas caducadas,
4. meses abreviados y numeros escritos,
5. calificadores explicitos (dia, mes, codigo) y nombres propios en trampas del mismo tema."""
from pathlib import Path

import pytest

from conftest import nota

TABLA = ("## Vehiculos\n| Matricula | Modelo | Conductor | ITV | Poliza |\n|---|---|---|---|---|\n"
         "| 1111 AAA | Furgon azul | Olatzbe Urkiri | 2027-02-14 | PL-50120 |\n"
         "| 2222 BBB | Furgon rojo | Zurbelan Etxe | 2026-12-30 | PL-50121 |\n"
         "| 3333 CCC | Camion gris | Mirentxu Laso | 2027-05-02 | PL-50122 |\n")


def _estado(root: Path, texto: str) -> None:
    (root / "memoria" / "estado.md").write_text(texto, encoding="utf-8")


# ---------------------------------------------------------------------
# 1. Codigos y versiones exactos
# ---------------------------------------------------------------------
@pytest.mark.parametrize("consulta,textos,estrictos", [
    ("ITV 7788KZT", ["7788KZT"], [True]),
    ("poliza RC-77199", ["RC-77199"], [True]),
    ("que trajo la v2.6", ["v2.6"], [True]),
    ("que dia se publico la 2.4.0", ["2.4.0"], [True]),
    ("parches de la rama 2.7", ["2.7"], [True]),
    ("quien conduce la 5190 LHP", ["5190 LHP"], [False]),
    ("despacho 2.14 contraseña", [], []),
    ("cuantos metros 1.200", [], []),
    ("ruta de 150km", [], []),
    ("informe de 2026", [], []),
])
def test_identificadores_de_la_consulta(motor, consulta, textos, estrictos):
    ids = motor.identificadores(consulta)
    assert [i["texto"] for i in ids] == textos
    assert [i["estricto"] for i in ids] == estrictos


def test_patron_admite_otra_separacion_y_version_sin_v(motor):
    rx = {i["texto"]: i["rx"] for i in motor.identificadores("7788KZT brz1477 v2.6 fix/brz-1499")}
    assert rx["7788KZT"].search("la 7788 kzt pasa la itv")
    assert rx["brz1477"].search("arreglado brz-1477 en julio")
    assert rx["v2.6"].search("### 2.6.0 · 4 de agosto") and rx["v2.6"].search("la v2.6 trae")
    assert not rx["v2.6"].search("2.6.1 arregla") and not rx["v2.6"].search("12.6")
    assert rx["fix/brz-1499"].search("rama fix/brz-1499 en ../wt")


def test_codigo_inexistente_se_abstiene_sin_colar_otra_fila(proyecto, motor):
    nota(proyecto, "flota.md", TABLA, name="flota")
    r = motor.ask(proyecto, "a que vehiculo corresponde la poliza PL-50199")
    assert r["top"] is None and "PL-50199" in r["meta"]["abstencion"], r["texto"]


def test_version_inexistente_se_abstiene(proyecto, motor):
    nota(proyecto, "versiones.md", "### 2.5.0 · 16 de junio\n- Primera con demonio.\n### 2.6.0 · 4 de agosto\n- Grupos.\n",
         name="versiones")
    assert motor.ask(proyecto, "que dia se publico la 2.4.0")["top"] is None
    assert motor.ask(proyecto, "que dia se publico la 2.5.0")["top"] is not None


def test_codigo_pegado_encuentra_la_fila_con_su_cabecera(proyecto, motor):
    nota(proyecto, "flota.md", TABLA.replace("2222 BBB", "7788 KZT"), name="flota")
    r = motor.ask(proyecto, "ITV 7788KZT")
    assert r["top"] and "2026-12-30" in r["pasaje"], r["texto"]
    assert "| Matricula |" in r["pasaje"] and "1111 AAA" not in r["pasaje"]


def test_poliza_exacta_saca_su_fila_y_no_otra(proyecto, motor):
    nota(proyecto, "flota.md", TABLA, name="flota")
    r = motor.ask(proyecto, "poliza PL-50122")
    assert r["top"] and "3333 CCC" in r["pasaje"] and "1111 AAA" not in r["pasaje"], r["texto"]


# ---------------------------------------------------------------------
# 2. Pasaje: tablas, pares palabra + numero, titulo de seccion
# ---------------------------------------------------------------------
def test_tabla_devuelve_cabecera_y_fila_ganadora(motor):
    body = TABLA.split("\n", 1)[1]
    p = motor.extract_passage(body, "", {"conductor", "3333", "ccc"}, query="conductor de la 3333 CCC")
    assert p.startswith("| Matricula |") and "Mirentxu Laso" in p and "Olatzbe" not in p


def test_fila_con_la_columna_pedida_vacia_no_contesta(motor):
    body = "| Proveedor | Servicio | Pago |\n|---|---|---|\n| Zurbelan S.L. | limpieza | - |\n| Olatzbe | papel | 15 dias |\n"
    assert motor.extract_passage(body, "", {"pago", "zurbelan"}, query="pago de Zurbelan") is None
    assert "15 dias" in motor.extract_passage(body, "", {"pago", "olatzbe"}, query="pago de Olatzbe")


def test_paso_4_no_es_dia_4(motor):
    body = ("El paquete se manda como muy tarde el dia 4 del mes siguiente.\n"
            "Paso tres: revisar las facturas emitidas.\n"
            "Paso cuatro: cuadrar los tickets y anotar las diferencias en la hoja.\n")
    p = motor.extract_passage(body, "", {"paso", "4", "cuatro"}, query="que se hace en el paso 4")
    assert p.startswith("Paso cuatro"), p
    assert motor.pares_numero("que se hace en el paso 4 del cierre") == [("paso", {"4", "cuatro"})]
    assert motor.pares_numero("cuanto tarda restaurar_500_pestanas") == []


def test_titulo_de_seccion_con_version_va_delante_del_pasaje(motor):
    p = motor.extract_passage("Arregla la perdida de la ultima sesion al cerrar.", "", {"perdida", "sesion"},
                              query="en que version se arreglo la perdida de sesion",
                              seccion="2.6.3 · 25 de septiembre de 2026")
    assert p.startswith("2.6.3 · 25 de septiembre de 2026: Arregla")
    p2 = motor.extract_passage("fecha: 2026-03-28; importe: 10", "", {"importe"}, query="importe", seccion="Filas 1-25")
    assert not p2.startswith("Filas")


def test_consulta_que_es_solo_el_codigo_devuelve_la_ficha(proyecto, motor):
    nota(proyecto, "bugs.md", "## ZK-1423\nAl restaurar muchas pestañas se congelaba la interfaz durante segundos. "
                              "Causa: se abrian todas en el mismo ciclo del hilo principal. Arreglado en la 2.6.1 con lotes.\n",
         name="bugs")
    r = motor.ask(proyecto, "ZK-1423")
    assert r["top"] and "2.6.1" in r["pasaje"], r["texto"]


# ---------------------------------------------------------------------
# 3. Estado vigente frente a notas caducadas
# ---------------------------------------------------------------------
def test_nota_caducada_no_gana_a_estado_vigente(proyecto, motor):
    nota(proyecto, "soporte.md", "## Soporte\nEl soporte a usuarios lo atiende Olatzbe por correo.", name="soporte",
         confirmada="2026-01-10")
    _estado(proyecto, "# Estado\n\n## Soporte a usuarios\n- El soporte a usuarios lo atiende Zurbelan desde noviembre.\n")
    with motor.Ctx(proyecto) as ctx:
        res = motor.search_ctx(ctx, "soporte a usuarios atiende", 3)
    assert res["cands"][0]["kind"] == "estado", [c["file"] for c in res["cands"]]


def test_pide_vigente(motor):
    assert motor.pide_vigente("quien atiende ahora el soporte")
    assert motor.pide_vigente("cual es la version estable actual")
    assert motor.pide_vigente("tareas en curso")
    assert not motor.pide_vigente("quien atendia el soporte en 2024")


def test_linea_vigente_del_estado_y_marcas_que_no_eligen_linea(motor, monkeypatch):
    vistos = []

    def rerank(ctx, pares):
        vistos.extend(t for _, t in pares)
        return [0.4 if "Zurbelan" in t else -2.0 for _, t in pares]

    monkeypatch.setattr(motor, "rerank_pairs", rerank)
    c = {"id": "est-1", "kind": "estado", "title": "estado", "description": "", "section": "En curso",
         "body": "Actualizado el 2026-12-09.\n- Nominas: desde diciembre las prepara Zurbelan.\n- Inventario anual.",
         "score_sem": -1.5}
    terms = motor._query_terms(motor.tokenize_query("quien hace las nominas actualmente"), {})
    motor._lineas_vigentes(None, {"mid": -0.22}, "quien hace las nominas actualmente", [c], terms, -1.0)
    assert c.get("vigente") and "Zurbelan" in c["vigente_linea"]
    assert not any("Actualizado" in t for t in vistos), "'actualmente' no elige la linea 'Actualizado el...'"


# ---------------------------------------------------------------------
# 4. Meses abreviados y numeros escritos
# ---------------------------------------------------------------------
def test_variantes_de_meses_y_numeros(motor):
    assert {"octubre", "october"} <= set(motor.word_variants("oct"))
    assert "dic" in motor.word_variants("diciembre")
    assert motor.word_variants("15") == ["15", "quince"] and "20" in motor.word_variants("veinte")
    assert "marzo" not in motor.word_variants("mar"), "'mar' es ambiguo: no se toma por marzo"
    assert motor.consulta_modelo("que version salio en oct") == "que version salio en octubre"
    assert motor.consulta_modelo("que trajo la v2.6") == "que trajo la version 2.6"


def test_busqueda_con_mes_abreviado_y_numero_en_letra(proyecto, motor):
    nota(proyecto, "envios.md", "El envio grande sale en octubre y tarda quince dias.", name="envios")
    assert motor.search_docs(proyecto, "envio grande oct")[0]["file"].endswith("envios.md")
    assert motor.search_docs(proyecto, "envio que tarda 15 dias")[0]["file"].endswith("envios.md")


# ---------------------------------------------------------------------
# 5. Calificadores explicitos y nombres propios
# ---------------------------------------------------------------------
@pytest.mark.parametrize("texto,falta", [
    ("cargar de 6:00 a 14:00 solo martes y jueves", "sabado"),
    ("abre de lunes a sabado de 9 a 14", ""),
    ("abre los fines de semana por la manana", ""),
    ("abre todos los dias de 8 a 20", ""),
    ("abre de lunes a viernes", "sabado"),
])
def test_dia_de_la_semana(motor, texto, falta):
    assert motor.falta_calificador(texto, motor.calificadores("horario del almacen los sabados"), []) == falta


def test_mes_exigido(motor):
    cal = motor.calificadores("que version salio en oct")
    assert cal["meses"] == {10}
    assert motor.falta_calificador("2026-10-14 version 2.7.0 publicada", cal, []) == ""
    assert motor.falta_calificador("2.7.0 · 14 de octubre de 2026", cal, []) == ""
    assert motor.falta_calificador("2026-08-04 version 2.6.0 publicada", cal, []) == "octubre"


def test_trampa_del_dia_que_no_existe_se_abstiene(proyecto, motor):
    nota(proyecto, "almacen.md", "## Horario de carga del almacen\nSe carga de 6:00 a 14:00 los martes y jueves.",
         name="almacen")
    assert motor.ask(proyecto, "horario de carga del almacen los martes")["top"] is not None
    r = motor.ask(proyecto, "horario de carga del almacen los sabados")
    assert r["top"] is None and "sabado" in r["meta"]["abstencion"], r["texto"]


def test_nombre_con_mayuscula_exige_el_resto_de_la_pregunta(proyecto, motor):
    nota(proyecto, "proveedores.md", "## Contactos\n| Proveedor | Contacto |\n|---|---|\n"
                                     "| Zurbelan S.L. | zurbelan@zurbelan.example |\n", name="proveedores")
    nota(proyecto, "facturas.md", "## Facturas\nproveedor: Zurbelan S.L.; numero: Z-0115; estado: abonada", name="facturas")
    with motor.Ctx(proyecto) as ctx:
        assert motor._es_entidad(ctx, "zurbelan", 1), "el correo en minuscula no cuenta"
        assert not motor._es_entidad(ctx, "zurbelan", 2)
    assert motor._mayusculas("plazo de pago de Zurbelan") == {"zurbelan"}
    assert motor.ask(proyecto, "plazo de entrega de Zurbelan")["top"] is None
