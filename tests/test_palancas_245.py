"""Palancas 4 y 5: multisalto en 2 pasos y modo listado / temporal (la 2, RRF en --alt, se descarto)."""
from __future__ import annotations

import pytest

from conftest import nota


# --- Palanca 5: temporal sobre cronologias -------------------------------------------------------------------------
HISTORIAL = ("## Proveedor de cajas\n"
             "- 2025-10-01: compramos las cajas a Cartonajes Norte. Era el de siempre.\n"
             "- 2026-03-02: compramos las cajas a Cartonajes Sur. Mejor precio.\n"
             "- 2026-08-24: compramos las cajas a Embalajes Ria. Entrega en 24 horas.\n")


def test_cronologia_antes_de_mes_y_dejar(motor):
    def pas(q):
        terms = motor._query_terms(motor.tokenize_query(q), {})
        return motor.pasaje_cronologia(HISTORIAL, "historial de cambios", q, terms, None, motor.calificadores(q),
                                       motor.tipo_pedido(q))

    assert "Cartonajes Norte" in pas("a quien comprabamos las cajas antes de Cartonajes Sur")
    junio = pas("a quien comprabamos las cajas en junio de 2026")
    assert "Cartonajes Sur" in junio and "Embalajes" not in junio and "Norte" not in junio
    assert "2026-03-02" in pas("cuando dejamos de comprar las cajas a Cartonajes Norte")
    assert pas("a quien compramos las cajas") is None  # sin intencion temporal, la via de siempre


def test_un_registro_de_sucesos_no_es_una_cronologia(motor):
    # Lecciones o cierres con fecha: no dicen que estaba vigente entre una entrada y la siguiente.
    assert motor.cronologia(HISTORIAL, "lecciones activas") == []
    assert len(motor.cronologia(HISTORIAL, "Historial de proveedores")) == 3


def test_ask_contesta_el_mes_con_la_entrada_vigente(proyecto, motor):
    nota(proyecto, "historial-cambios.md", "# Historial de cambios\n\n" + HISTORIAL, name="historial-cambios",
         description="Cronologia de cambios de proveedor")
    r = motor.ask(proyecto, "a quien comprabamos las cajas en junio de 2026")
    assert r["top"] is not None and "Cartonajes Sur" in r["pasaje"], r["texto"]


# --- Palanca 5: listados -------------------------------------------------------------------------------------------
TABLA = ("## Flota\n| Buque | TEU | Clausula reefer |\n|---|---|---|\n| Alba | 1100 | no |\n| Brisa | 1284 | si |\n"
         "| Cierzo | 1421 | no |\n| Duna | 900 | si |\n")


def test_listado_con_condicion_numerica_y_columna_si_no(motor):
    q = "que buques superan los 1.200 TEU"
    t = motor.extract_passage(TABLA, "", motor._query_terms(motor.tokenize_query(q), {}), 600, query=q)
    assert "Brisa" in t and "Cierzo" in t and "Alba" not in t and "Duna" not in t
    q = "que buques tienen clausula reefer"
    t = motor.extract_passage(TABLA, "", motor._query_terms(motor.tokenize_query(q), {}), 600, query=q)
    assert "Brisa" in t and "Duna" in t and "Alba" not in t and "Cierzo" not in t
    assert motor.condicion_listado("terminales por debajo de 10 metros") == (True, 10.0, "metros")


def test_listado_repartido_agrega_la_misma_etiqueta(proyecto, motor):
    for nombre, fecha in (("ficha-alba", "2026-02-20"), ("ficha-brisa", "2025-06-12"), ("ficha-duna", "2026-09-14")):
        nota(proyecto, f"{nombre}.md", f"- Capacidad: 900 TEU\n- Ultimo dique seco: {fecha}\n", name=nombre,
             description=f"Ficha tecnica del buque {nombre[6:].capitalize()}")
    q = "que buques han pasado por dique seco en 2026"
    with motor.Ctx(proyecto) as ctx:
        top = next(c for c in (motor.get_doc(ctx, r[0])[0] for r in ctx.conn.execute("SELECT id FROM docs"))
                   if "ficha-alba" in c["file"])
        t = motor.agregar_bloques(ctx, top, "Ultimo dique seco: 2026-02-20", q)
    assert "Alba" in t and "Duna" in t and "Brisa" not in t, t
    assert motor.pide_bloques(q, []) and not motor.pide_bloques("cuantos puntos tiene BRZ-1531", [])
    assert not motor.pide_bloques("cuantos dias de vacaciones hay", [])


# --- Palanca 4: multisalto ------------------------------------------------------------------------------------------
def test_salto_por_enlace_elige_la_seccion_con_el_dato_pedido(proyecto, motor):
    nota(proyecto, "invitaciones.md", "## Envio\nEl correo sale con la plantilla de [[plantillas]].\n", name="invitaciones")
    nota(proyecto, "plantillas.md", "## Plantilla de invitacion\nLleva el enlace de la invitacion y la caducidad.\n"
         "## Idiomas\nCada plantilla se escribe en tres idiomas.\n", name="plantillas")
    q = "en cuantos idiomas se envia la invitacion"
    with motor.Ctx(proyecto) as ctx:
        c = next(d for d in (motor.get_doc(ctx, r[0])[0] for r in ctx.conn.execute("SELECT id FROM docs"))
                 if d["section"] == "Envio")
        terms = motor._query_terms(motor.tokenize_query(q), ctx.syn)
        p, d = motor.seguir_cita(ctx, c, c["body"], q, terms, None, motor.tipo_pedido(q), motor.subtipo_pedido(q))
    assert d is not None and d["section"] == "Idiomas" and "tres idiomas" in p


def test_salto_por_seccion_hermana_que_cita_otro_documento(proyecto, motor):
    nota(proyecto, "rutas.md", "## Norte-2\nSale a las 7:40 y tiene 52 paradas.\n"
         "## Tope de carga\nLas rutas cargan hasta el tope de bultos de [[topes]].\n", name="rutas")
    nota(proyecto, "topes.md", "Maximo 95 bultos por furgoneta y ruta.\n", name="topes")
    q = "cuantos bultos lleva la ruta Norte-2 como maximo"
    with motor.Ctx(proyecto) as ctx:
        c = next(d for d in (motor.get_doc(ctx, r[0])[0] for r in ctx.conn.execute("SELECT id FROM docs"))
                 if d["section"] == "Norte-2")
        terms = motor._query_terms(motor.tokenize_query(q), ctx.syn)
        p, d = motor.salto_hermana(ctx, c, "Sale a las 7:40 y tiene 52 paradas.", q, terms, None,
                                   motor.tipo_pedido(q), motor.subtipo_pedido(q), [])
        assert d is not None and "topes" in d["file"] and "95 bultos" in p
        # Sin palabra de la consulta que falte en el pasaje, no se salta.
        p2, d2 = motor.salto_hermana(ctx, c, "Sale a las 7:40 y lleva 95 bultos como maximo.", q, terms, None,
                                     motor.tipo_pedido(q), motor.subtipo_pedido(q), [])
        assert d2 is None


def test_listado_prefiere_la_seccion_con_la_tabla_que_cumple(proyecto, motor):
    nota(proyecto, "clientes.md", "Que clientes tienen clausula reefer: los clientes con clausula reefer tienen "
         "prioridad de corriente.\n\n"
         "## Tabla de clientes\n| Cliente | Puerto | Clausula reefer |\n|---|---|---|\n| Conservas Arnela | Vigo | no |\n"
         "| Fruticola Segura | Cartagena | si |\n| Ceramicas Onda | Valencia | no |\n| Citricos Vega | Murcia | si |\n",
         name="clientes")
    q = "que clientes tienen clausula reefer"
    assert motor.tabla_filtrable("| A | Clausula reefer |\n|---|---|\n| x | si |\n| y | no |\n", q, {"clausula", "reefer"})
    assert not motor.tabla_filtrable("La clausula reefer obliga a dar corriente.", q, {"clausula", "reefer"})
    r = motor.ask(proyecto, q)
    assert r["top"] is not None and "Fruticola Segura" in r["pasaje"] and "Citricos Vega" in r["pasaje"], r["texto"]
    assert "Conservas Arnela" not in r["pasaje"]


def test_listado_de_filas_no_exige_el_tipo_de_una_palabra_suelta(proyecto, motor):
    nota(proyecto, "proveedores.md", "## Tabla\n| Codigo | Proveedor | Estado | Tarifa |\n|---|---|---|---|\n"
         "| PRV-1 | Amarres Udias | activo | especial |\n| PRV-2 | Remolques Abra | baja | especial |\n"
         "| PRV-3 | Bunkers Anievas | activo | especial |\n| PRV-4 | Aguas Ampuero | activo | estandar |\n",
         name="proveedores")
    r = motor.ask(proyecto, "que proveedores activos tienen tarifa especial")  # "tarifa" sugiere un importe
    assert r["top"] is not None and "Amarres Udias" in r["pasaje"] and "Bunkers Anievas" in r["pasaje"], r["texto"]


def test_ask_agrega_bloques_y_sigue_la_hermana(proyecto, motor):
    nota(proyecto, "formacion.md", "Cursos obligatorios por buque.\n\n## Incendios\nSe renueva cada cinco anos. "
         "Pendiente en: Albor Cierzo y Albor Siroco.\n\n## Supervivencia\nPrueba en piscina. Pendiente en: Albor Boreas.\n\n"
         "## Proteccion del buque\nPara el oficial. Pendiente en: Albor Cierzo y Albor Xaloc.\n", name="formacion")
    r = motor.ask(proyecto, "que cursos obligatorios tiene pendientes la tripulacion del Albor Cierzo")
    assert r["top"] is not None and "Incendios" in r["pasaje"] and "Proteccion del buque" in r["pasaje"], r["texto"]
    assert "Supervivencia" not in r["pasaje"]
    nota(proyecto, "rutas.md", "## Norte-2\nSale a las 7:40 y tiene 52 paradas.\n"
         "## Tope de carga\nLas rutas cargan hasta el tope de bultos de [[topes]].\n", name="rutas")
    nota(proyecto, "topes.md", "Maximo 95 bultos por furgoneta y ruta.\n", name="topes")
    r = motor.ask(proyecto, "cuantos bultos lleva la ruta Norte-2 como maximo")
    assert r["top"] is not None and "95 bultos" in r["pasaje"], r["texto"]
