"""Fase B, tanda 1 (reglas generales, fijadas solo con las baterias de desarrollo):
1. subtipos estrictos: "a que hora" pide una hora de reloj y "cuanto cuesta" un importe, tambien en respuestas firmes;
2. cita seguida: si el pasaje remite a otra decision o nota, se anade la linea que contesta (y el destino pasa a ser
   la fuente si solo el trae el tipo de dato pedido);
3. premisas: "no sale" (mismo verbo que la consulta) y un numero distinto para la misma palabra ("paquete de ocho");
4. tres bandas (FIRME / VERIFICA / NO CONSTA) y respuesta firme sin ids alternativas;
5. vigencia explicita entre notas: `sustituye: [[nota-vieja]]`."""
from __future__ import annotations

import json

from conftest import nota
from test_motor_v6 import _modelos_falsos


def test_subtipos_hora_e_importe(motor):
    assert motor.subtipo_pedido("a que hora llego el primer aviso") == "hora"
    assert motor.subtipo_pedido("cuanto cobra el proveedor por caja") == "importe"
    assert motor.subtipo_pedido("cuantos bultos lleva la ruta") == ""
    assert motor.cumple_subtipo("A las 07:42 llego el aviso", "hora")
    assert motor.cumple_subtipo("Abre a las nueve", "hora")
    assert not motor.cumple_subtipo("Se contestaron 61 mensajes del foro", "hora")
    assert motor.cumple_subtipo("Sesion individual: 48 EUR", "importe")
    assert motor.cumple_subtipo("importe: 1.318,25; fecha_pago: 2026-11-20", "importe")
    assert not motor.cumple_subtipo("Cada caja de guantes trae 24 pares", "importe")
    assert motor.cumple_subtipo("cualquier cosa", "")


def test_premisa_no_sale_solo_con_el_mismo_verbo(motor):
    assert motor.premisa_desmentida("a que hora sale la ruta de montana los sabados",
                                    "Desde octubre la ruta de montana no sale los sabados.")
    # Otro verbo en la misma frase no niega lo que se pregunta.
    assert motor.premisa_desmentida("a que hora abre la nave en un festivo",
                                    "En un festivo abre de 8:00 a 12:00 y no sale ninguna ruta.") == ""


def test_premisa_numero_distinto_para_la_misma_palabra(motor):
    assert "cuatro" in motor.premisa_desmentida("cuanto cuesta el paquete de ocho sesiones",
                                                "El paquete de cuatro sesiones se cobra por adelantado.")
    assert motor.premisa_desmentida("cuanto vale el paquete de 4 sesiones", "Paquete de cuatro sesiones: 200 EUR.") == ""
    assert motor.premisa_desmentida("que se hace en el paso 4", "Paso cuatro: subir el archivo firmado.") == ""


def _tarifas(proyecto, motor):
    dec = motor.add_decision(proyecto, "Primera visita vigente", "Primera visita: 58 EUR con 60 minutos", reindex=False)
    nota(proyecto, "tarifas.md", f"## Fisioterapia\nPrimera visita: la tarifa vigente es la de la decision {dec['id']}.\n",
         name="tarifas")
    return dec


def test_cita_lleva_a_la_decision_que_tiene_el_importe(proyecto, motor, monkeypatch):
    dec = _tarifas(proyecto, motor)
    _modelos_falsos(motor, monkeypatch, lambda q, p: 2.0 if "tarifa vigente" in p else -3.0)
    r = motor.ask(proyecto, "cuanto cuesta la primera visita de fisioterapia")
    assert r["top"] is not None and r["top"]["id"] == dec["id"], r["texto"]
    assert "58 EUR" in r["pasaje"] and "tarifa vigente" in r["pasaje"] and "(vía not-" in r["texto"]
    assert r["meta"].get("traza") is None or r["meta"]["traza"]["ruta"] == "cita"
    json.dumps(r)


def test_hora_estricta_prueba_otra_seccion_de_la_misma_nota(proyecto, motor, monkeypatch):
    nota(proyecto, "incidente.md", "## Comunicacion\nSe contestaron los 61 mensajes del primer aviso del foro.\n\n"
         "## Cronologia\n07:42 primer aviso en el foro de que faltaba la sesion.\n", name="incidente")
    _modelos_falsos(motor, monkeypatch, lambda q, p: 2.0 if "61 mensajes" in p else 1.5 if "07:42" in p else -3.0)
    r = motor.ask(proyecto, "a que hora llego el primer aviso")
    assert r["top"] is not None and "07:42" in r["pasaje"], r["texto"]
    # Sin ninguna seccion con hora, no contesta con otra cifra.
    nota(proyecto, "incidente.md", "## Comunicacion\nSe contestaron los 61 mensajes del primer aviso del foro.\n",
         name="incidente")
    r = motor.ask(proyecto, "a que hora llego el primer aviso")
    assert r["top"] is None and "hora" in r["meta"]["abstencion"], r["texto"]


def test_ids_citadas_no_cuentan_como_cifra(proyecto, motor, monkeypatch):
    nota(proyecto, "idiomas.md", "La invitacion usa la plantilla de not-5b9dbff43fdd segun el idioma.", name="idiomas")
    nota(proyecto, "otra.md", "El panel de la cuenta tiene un menu lateral.", name="otra")
    nota(proyecto, "tercera.md", "La cuenta se borra desde ajustes.", name="tercera")
    _modelos_falsos(motor, monkeypatch, lambda q, p: 0.5 if "plantilla" in p else -3.0)
    r = motor.ask(proyecto, "en cuantos idiomas se envia la invitacion")
    assert r["top"] is None and "cifra" in (r["meta"].get("abstencion") or ""), r["texto"]


def test_bandas_y_respuesta_firme_sin_ids_alternativas(proyecto, motor, monkeypatch):
    nota(proyecto, "nave.md", "La nave tiene 1.200 m2 de planta.", name="nave")
    nota(proyecto, "nave-vieja.md", "La nave anterior tenia 800 m2 de planta.", name="nave-vieja")
    _modelos_falsos(motor, monkeypatch, lambda q, p: -3.0 if "planta" not in q else
                    2.5 if "1.200" in p else 1.2 if "800" in p else -3.0)
    r = motor.ask(proyecto, "cuantos m2 de planta tiene la nave")
    assert r["banda"] == "FIRME" and " | +" not in r["texto"] and not r["texto"].startswith("[VERIFICA]"), r["texto"]
    assert len(r["ids"]) == 2, "las alternativas siguen en la salida estructurada"
    r = motor.ask(proyecto, "zzqx kwyj blorft")
    assert r["banda"] == "NO CONSTA" and r["texto"].startswith("Sin resultados")


def test_sustituye_anula_la_nota_vieja(proyecto, motor):
    vieja = nota(proyecto, "limpieza-2025.md", "La limpieza del almacen la hace Garbitu.", name="limpieza-2025")
    nota(proyecto, "limpieza.md", "La limpieza del almacen la hace Zelaia desde enero.", name="limpieza",
         sustituye="[[limpieza-2025]]")
    res = motor.search_docs(proyecto, "limpieza almacen")
    assert [r["title"] for r in res] == ["limpieza"]
    todas = motor.search_docs(proyecto, "limpieza almacen", include_overturned=True)
    anulada = next(r for r in todas if r["title"] == "limpieza-2025")
    assert anulada["status"] == "overturned" and anulada["superseded_by"] == res[0]["id"]
    # Reindexar solo la vieja no la resucita; quitar la cabecera, si.
    vieja.write_text(vieja.read_text(encoding="utf-8") + "Revisado.\n", encoding="utf-8")
    assert [r["title"] for r in motor.search_docs(proyecto, "limpieza almacen")] == ["limpieza"]
    nota(proyecto, "limpieza.md", "La limpieza del almacen la hace Zelaia desde enero.", name="limpieza")
    assert {r["title"] for r in motor.search_docs(proyecto, "limpieza almacen")} == {"limpieza", "limpieza-2025"}
