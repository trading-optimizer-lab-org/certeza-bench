"""Pruebas unitarias para las mejoras generales de calidad y abstencion (Ola 5):
PREMISA_V3_ON, IMPORTE_V3_ON, puntuacion, PERSONA_V2_ON, UNIDAD_V2_ON y extraccion en parafrasis."""
from __future__ import annotations

import pytest


def test_premisa_v3_positiva_negada_por_no_tiene_y_prohibido(motor):
    assert motor.premisa_desmentida(
        "¿Que dosis de herbicida se aplica en las parcelas?",
        "En las parcelas el herbicida esta prohibido; las hierbas se controlan a mano.",
    )
    assert motor.premisa_desmentida(
        "¿En que planta esta el garaje del edificio?",
        "El edificio no tiene garaje: hay un cuarto de bicicletas en planta baja.",
    )
    # Si la propia consulta pide "sin <X>", "no tiene(n) <X>" la confirma en lugar de desmentirla
    assert not motor.premisa_desmentida(
        "¿Cuanto plazo tiene para pagar la mutua de las limpiezas sin copago?",
        "Las limpiezas no tienen copago. Plazo de pago: 60 dias desde la factura.",
    )


def test_premisa_v3_negativa_refutada_por_afirmacion(motor):
    assert motor.premisa_desmentida(
        "¿Por que se elimino el bono anual en 2026?",
        "La junta rechazo retirar el bono anual, que se mantiene igual que en 2025.",
    )
    assert motor.premisa_desmentida(
        "¿Por que se suspendio la reunion de junio?",
        "La reunion de junio se celebro con normalidad el dia 27.",
    )
    assert motor.premisa_desmentida(
        "¿Por que denegaron el permiso de obra?",
        "Permiso de obra pedido en noviembre y concedida en febrero sin requerimientos.",
    )
    assert motor.premisa_desmentida(
        "¿Por que se dejo de fabricar el modelo Alfa?",
        "El modelo Alfa se sigue fabricando con una tirada anual de 10.000 unidades.",
    )
    # Una afirmacion que no comparte palabra con la consulta no desmiente
    assert not motor.premisa_desmentida(
        "¿Por que se elimino el servicio de autobus?",
        "La cafeteria se mantiene abierta todo el verano.",
    )


def test_importe_v3_pasado_y_subtipo_puntuacion(motor):
    assert motor.subtipo_pedido("¿Cuanto se pago por hora a los tecnicos?") == "importe"
    assert motor.subtipo_pedido("¿Cuanto encarecio la obra el cambio de material?") == "importe"
    assert motor.subtipo_pedido("How much cheaper per unit is the new package?") == "importe"
    assert motor.subtipo_pedido("¿Que puntuacion obtuvo el informe en la auditoria?") == "puntuacion"
    assert motor.cumple_subtipo("Obtuvo 92 puntos en la auditoria.", "puntuacion") is True
    assert motor.cumple_subtipo("Nota final: 8/10 en la revision.", "puntuacion") is True
    assert motor.cumple_subtipo("12 meses de garantia, PVP 9,50 €.", "puntuacion") is False


def test_persona_v2_pide_empresa_u_organizacion(motor):
    assert motor.pide_persona("¿Que constructora ejecuta la obra?") is True
    assert motor.pide_persona("¿Que empresa distribuye el producto?") is True
    assert motor.pide_persona("¿Que herramienta usamos para diseno?") is False


def test_unidad_v2_tiempo_convertible_e_idioma_del_pasaje(motor):
    # Unidades de tiempo admiten conversiones entre si ("semanas" <-> "dias")
    u = motor.unidad_pedida(None, "¿Cuantas semanas duro el proyecto?")
    assert u == "semanas"
    assert motor.cumple_unidad("El proyecto duro 175 dias naturales.", u, "¿Cuantas semanas duro el proyecto?") is True
    # Pero rechazan cifras sin ninguna unidad de tiempo ("1/500")
    uh = motor.unidad_pedida(None, "¿Cuantas horas lleva hacer la maqueta?")
    assert uh == "horas"
    assert motor.cumple_unidad("En concursos: 1/500 para emplazamiento y 1/100 para detalle.", uh,
                               "¿Cuantas horas lleva hacer la maqueta?") is False
    # Idioma del pasaje distinto al de la consulta (corpus mezclado): no rechaza por traduccion
    um = motor.unidad_pedida(None, "¿Cuantos mensajes se procesaron en total?")
    assert um == "mensajes"
    assert motor.cumple_unidad("The system processed 184,000 messages during the pilot.", um,
                               "¿Cuantos mensajes se procesaron en total?") is True


def test_dec_porque_y_sin_sustituido(motor):
    body = (
        "- Decisión: Desde el 2026-01-01, la tarifa es de 31 euros por contenedor y día. "
        "Sustituye a la decisión anterior: la tarifa era de 20 euros por contenedor y día.\n"
        "- Descartado: \n"
        "- Por qué: Ajuste por costes portuarios\n"
    )
    # Consulta actual omite el valor sustituido
    p_actual = motor.extract_passage(body, "", {"tarifa", "contenedor"}, query="¿Cuanto cuesta guardar un contenedor?")
    assert "31 euros" in p_actual
    assert "20 euros" not in p_actual
    # Consulta historica conserva el valor sustituido
    p_hist = motor.extract_passage(body, "", {"tarifa", "anterior"}, query="¿Cual era la tarifa anterior que sustituyo?")
    assert "20 euros" in p_hist
    # Consulta causal incluye el "Por que:" de la decision
    p_por = motor.extract_passage(body, "", {"tarifa", "cambio"}, query="¿Por que cambio la tarifa?")
    assert "Ajuste por costes portuarios" in p_por


def test_identificadores_con_espacios_y_minusculas(motor):
    ids1 = motor.identificadores("¿Que profesional atendio el expediente exp 1062?")
    assert any(i["rx"].search("expediente: exp-1062; estado: ok") for i in ids1)
    ids2 = motor.identificadores("¿Que paso con el contenedor albu 551028 3?")
    assert any(i["rx"].search("contenedor albu 551028-3 perdido") for i in ids2)
    ids3 = motor.identificadores("¿Que tipo de parte es el inc 26 006?")
    assert any(i["rx"].search("inc-26-006: perdida") for i in ids3)
    # Un ano o cifra ordinaria no se confunde con un codigo con espacio
    ids_ano = motor.identificadores("¿Que paso en marzo 2026?")
    assert not ids_ano


def test_coherencia_periodo_tarifa_y_direccion_temporal(motor):
    assert motor.cumple_coherencia_temporal(
        "4 EUR por asiento al mes.", "¿Cuanto cuesta al ano cada asiento?", "cifra", "importe"
    ) is False
    assert motor.cumple_coherencia_temporal(
        "48 EUR por asiento al ano.", "¿Cuanto cuesta al ano cada asiento?", "cifra", "importe"
    ) is True
    assert motor.cumple_coherencia_temporal(
        "Ultimo mantenimiento: 2025-07-09.", "¿Cuando esta previsto el proximo mantenimiento?", "fecha", ""
    ) is False
    assert motor.cumple_coherencia_temporal(
        "Proximo mantenimiento previsto: 2027-01-15.", "¿Cuando esta previsto el proximo mantenimiento?", "fecha", ""
    ) is True


def test_premisa_v3_antonimos_wh_y_sin_exclusion(motor):
    # WH-question con presuposicion falsa refutada por antonimo des-
    assert motor.premisa_desmentida(
        "¿Por que la telemetria sigue activada por defecto?",
        "Decision: Telemetria desactivada por defecto.",
    )
    # Pregunta polar si/no NO es presuposicion falsa: es respuesta directa
    assert not motor.premisa_desmentida(
        "la telemetria viene activada por defecto",
        "Decision: Telemetria desactivada por defecto.",
    )
    # Exclusion explicita "sin <X>" refuta pregunta positiva sobre <X>
    assert motor.premisa_desmentida(
        "¿A que hora cierra la sede los sabados de agosto?",
        "Decision: En agosto cierra a las 15:00 de lunes a viernes, sin sabados.",
    )
