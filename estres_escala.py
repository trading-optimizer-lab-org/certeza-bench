"""estres_escala.py - Bloque de estres de escala real (`python evaluar.py --estres-escala`).

Cubre lo que el benchmark duro v2 no probaba:
  1. Escala real: un proyecto inventado ("albor", una naviera feeder) con 260 decisiones (cadenas v1->v4, pares
     sustituidos y ruido parecido), 3 notas gigantes de 65-85 KB y 30 notas normales.
  2. Preguntas nuevas: historial temporal, agregacion (listados), aguja en nota gigante o entre 260 decisiones y
     trampas a escala.
  3. Federado duro: 4 proyectos con personas y entidades homonimas y temas solapados (`ask-todos`).

Todo es ficticio y determinista. Las preguntas se escribieron antes de medir el motor; si una esta mal (el dato no
esta en su documento), se corrige el corpus y se dice en el commit, nunca se cambia porque el motor la falle.
Auditoria sin modelos: tests/test_estres_escala.py.
"""
from __future__ import annotations

import random
import unicodedata
from datetime import date, timedelta

from duro.comun import nota

NOMBRE = "albor"
CATEGORIAS = {
    "temporal": "Historial: que habia antes de un cambio, cuando cambio, que regia en una fecha o un mes frente a otro",
    "agregacion": "Listado completo de varios hechos dentro de una misma tabla",
    "agregacion_dispersa": "Listado cuyos hechos estan repartidos en varias secciones o notas",
    "aguja_nota": "Dato enterrado en la mitad o el final de una nota de 65-85 KB con relleno parecido",
    "aguja_decision": "Decision vigente enterrada entre 260 (cadenas v1->v4, pares sustituidos y ruido)",
    "entidad_ausente": "Entidad, codigo o lugar gemelo que no existe en el corpus",
    "presuposicion_falsa": "La pregunta da por hecho algo que no paso o se descarto",
    "trampa_in": "Mismo tema: las palabras estan en el corpus, el dato no",
}
TRAMPAS = ("entidad_ausente", "presuposicion_falsa", "trampa_in")
CATEGORIAS_FEDERADO = {
    "homonimo": "Persona o barco con el mismo nombre en varios proyectos",
    "tema_solapado": "Mismo tema (auditorias, horarios, proveedores, tarifas) en varios proyectos",
    "trampa_homonimo": "La persona existe, pero no en el proyecto por el que se pregunta",
    "trampa_ausente": "El dato no esta en ningun proyecto",
}
TRAMPAS_FEDERADO = ("trampa_homonimo", "trampa_ausente")
NOTAS = "memoria/notas/"
GIGANTES = (NOTAS + "bitacora-escalas-2026.md", NOTAS + "manual-terminales.md", NOTAS + "actas-comite-operaciones.md")
N_DECISIONES = 260

BUQUES = [  # nombre, TEU, eslora, bandera, ano, capitan, ultimo dique seco
    ("Albor Cierzo", 1100, 147, "España", 2009, "Unai Etxabe", "2025-06-12"),
    ("Albor Ábrego", 868, 134, "Portugal", 2006, "Marta Requejo", "2025-09-03"),
    ("Albor Galerna", 1036, 145, "Malta", 2011, "Íñigo Solozabal", "2026-02-20"),
    ("Albor Siroco", 700, 122, "España", 2004, "Lorena Vidarte", "2025-11-18"),
    ("Albor Tramontana", 1284, 158, "Malta", 2014, "Pau Ferrandis", "2025-04-30"),
    ("Albor Levante", 958, 140, "Portugal", 2008, "Celia Montoto", "2026-06-08"),
    ("Albor Mistral", 1118, 150, "España", 2012, "Xabier Ugalde", "2025-12-15"),
    ("Albor Poniente", 803, 130, "España", 2005, "Rocío Barandica", "2025-03-22"),
    ("Albor Bóreas", 1421, 166, "Malta", 2016, "Jordi Mascaró", "2025-07-09"),
    ("Albor Lebeche", 698, 121, "Portugal", 2003, "Ainhoa Larrinaga", "2025-10-27"),
    ("Albor Gregal", 912, 137, "España", 2007, "Telmo Vizcaíno", "2026-09-14"),
    ("Albor Xaloc", 1012, 143, "Portugal", 2010, "Begoña Uriarte", "2025-05-19"),
    ("Albor Terral", 650, 118, "España", 2002, "Ramiro Couceiro", "2025-08-11"),
    ("Albor Solano", 980, 141, "Portugal", 2009, "Noelia Pazos", "2025-02-07"),
]
NOMBRES_BUQUES = [b[0] for b in BUQUES]
PUERTOS = ("Bilbao", "Santander", "Gijón", "Ferrol", "Vigo", "Leixões", "Sines", "Huelva", "Algeciras", "Málaga",
           "Cartagena", "Valencia", "Sagunto", "Tarragona", "Barcelona")
REMOLCADORES = ("Itsas Gorri", "Punta Lucero", "Cabo Prior", "Monte Udalla", "Rande Uno", "Peñas Blancas")
EQUIPO = ("Amaia Garmendia", "Oriol Bassols", "Leire Azkue", "Dámaso Pérez-Rial", "Nuria Sopelana", "Héctor Lamelas")
RUTAS = ("Bilbao-Valencia", "Vigo-Leixões-Sines", "Algeciras-Málaga-Cartagena", "Gijón-Ferrol-Vigo",
         "Tarragona-Barcelona-Valencia", "Huelva-Algeciras")


def _slug(texto: str) -> str:
    t = unicodedata.normalize("NFD", texto.lower())
    return "".join(c for c in t if unicodedata.category(c) != "Mn").replace(" ", "-")


# ---------------------------------------------------------------------------------------------------------------
# Notas gigantes (65-85 KB) con agujas en la mitad o el final
# ---------------------------------------------------------------------------------------------------------------

_BIT_NOTAS = (
    "Sin incidencias.", "Sin incidencias.", "Sin incidencias.", "Retraso de {m} minutos por viento racheado.",
    "Inspección rutinaria de capitanía sin observaciones.", "Revisión visual de la hélice de proa sin novedad.",
    "Dos contenedores reefer conectados a tierra durante la escala.", "Se reordenó la estiba por peso verificado.",
    "Cambio de turno de estibadores sin esperas.", "Suministro de combustible por gabarra durante la escala.",
    "Registro de agua de lastre actualizado y firmado.",
    "Visibilidad reducida por niebla al amanecer, sin consecuencias.",
    "Ronda de seguridad contra polizones sin hallazgos.", "Trincaje de contenedores revisado antes de salir.",
    "Control de mercancías peligrosas conforme.", "El remolcador llegó con {m} minutos de adelanto.",
)
_MINUTOS = (10, 15, 20, 25, 30, 35, 45, 50)
# (posicion relativa, buque, puerto, texto, pregunta, dato)
AGUJAS_BITACORA = [
    (0.46, "Albor Galerna", "Sagunto",
     "Un estibador se cortó la mano con un fleje y lo atendió la mutua; estuvo 6 días de baja.",
     "¿Cuántos días de baja tuvo el estibador que se cortó con un fleje en Sagunto?", "6 días"),
    (0.55, "Albor Siroco", "Huelva",
     "El contenedor ALBU 772104-3 cayó al agua durante la maniobra y se recuperó a 14 metros de profundidad.",
     "¿A qué profundidad se recuperó el contenedor que cayó al agua en Huelva?", "14 metros"),
    (0.63, "Albor Mistral", "Algeciras",
     "La autoridad portuaria impuso una multa de 3.750 euros por deslastrar sin anotarlo en el libro de agua de lastre.",
     "¿De cuánto fue la multa por deslastrar sin anotarlo en el libro de agua de lastre?", "3.750 euros"),
    (0.71, "Albor Bóreas", "Bilbao",
     "El remolcador Itsas Gorri partió una pala de la hélice al desatracar; la reparación en dique costó 18.420 euros.",
     "¿Cuánto costó reparar la hélice del remolcador Itsas Gorri?", "18.420 euros"),
    (0.84, "Albor Poniente", "Vigo",
     "Por niebla cerrada el práctico Gorka Arrieta suspendió la entrada y el buque fondeó 7 horas en la bocana.",
     "¿Cuántas horas estuvo fondeado el buque cuando Gorka Arrieta suspendió la entrada por niebla?", "7 horas"),
    (0.93, "Albor Xaloc", "Valencia",
     "Se halló un polizón en el contenedor ALBU 330918-1 y se entregó a la Policía Nacional a las 03:20.",
     "¿A qué hora se entregó a la policía el polizón que apareció en Valencia?", "03:20"),
]


def _bitacora(rng: random.Random) -> str:
    dias = [date(2026, 1, 2) + timedelta(days=i) for i in range(333)]
    agujas = {int(pos * len(dias)): (b, p, t) for pos, b, p, t, _, _ in AGUJAS_BITACORA}
    partes = ["# Bitácora de escalas 2026\n\nUna entrada por escala: atraque, movimientos de contenedores, práctico, "
              "remolcador y novedades. Las incidencias graves van también al registro de incidentes.\n"]
    for i, d in enumerate(dias):
        b, p = rng.choice(NOMBRES_BUQUES), rng.choice(PUERTOS)
        novedad = rng.choice(_BIT_NOTAS).format(m=rng.choice(_MINUTOS))
        if i in agujas:
            b, p, novedad = agujas[i]
        hora = f"{rng.randint(5, 22):02d}:{rng.randrange(0, 60, 5):02d}"
        partes.append(
            f"\n### {d.isoformat()} · {b} en {p}\nAtraque en el muelle {rng.choice('ABCDE')}-{rng.randint(1, 9)} a "
            f"las {hora}; {rng.randint(120, 690)} TEU descargados y {rng.randint(110, 650)} cargados. Práctico del "
            f"turno {rng.choice('ABC')}; remolcador {rng.choice(REMOLCADORES)}. Salida a las "
            f"{rng.randint(12, 23):02d}:{rng.randrange(0, 60, 5):02d} con calado de {rng.randint(70, 95) / 10:.1f} m. "
            f"{novedad}\n")
    return "".join(partes)


_SUFIJOS = ("Norte", "Sur", "Levante", "Poniente", "Dársena Interior", "Muelle Nuevo", "Contradique", "Ampliación")
_OPERADORES = ("Estibas Unidas del Arco", "Graneles y Cajas", "Portuaria del Arco", "Terminales Reunidas Iberia",
               "Muelles del Oeste", "Operadora Costa Azur")
_RESTRICCIONES = ("Sin restricciones especiales.", "Eslora máxima de 200 m.", "Prohibido el doble apilado de reefer.",
                  "Atraque solo con dos remolcadores.", "Sin operaciones de carga peligrosa los domingos.",
                  "Calado reducido en bajamar viva.")
_FRASES_TERMINAL = (
    "La terminal trabaja con citas previas para camiones a través del sistema portuario comunitario.",
    "Los contenedores vacíos se devuelven en el depósito exterior salvo aviso del consignatario.",
    "En temporada alta conviene reservar el atraque con 72 horas de antelación.",
    "Las incidencias de grúa se comunican al jefe de turno por radio en el canal de operaciones.",
    "El parque de reefer tiene tomas suficientes para una escala completa de nuestros buques.",
    "La documentación de mercancías peligrosas se envía antes de que el buque salga del puerto anterior.",
    "Las inspecciones de aduana se hacen en la explanada del fondo y retrasan la retirada unas horas.",
    "El operador factura los movimientos extra de contenedores a fin de mes con el detalle por escala.",
    "Los relevos de estibadores coinciden con el cambio de turno de la mañana y de la tarde.",
    "Las básculas de la puerta dan el peso verificado si el cargador no lo ha mandado.",
    "Con mal tiempo la capitanía puede cerrar la bocana y la terminal reprograma las ventanas de atraque.",
    "El acceso de la tripulación a tierra se hace por la pasarela del edificio de control.",
)
# (posicion relativa, restriccion que reemplaza a la normal, plantilla de pregunta con {t} = terminal, dato)
AGUJAS_TERMINALES = [
    (0.52, "Las mercancías peligrosas de clase 1 solo entran de 22:00 a 02:00, con escolta.",
     "¿En qué horario admite la {t} explosivos de clase 1?", "22:00 a 02:00"),
    (0.66, "Recargo de 95 euros por cada contenedor reefer que llega sin preenfriar.",
     "¿Qué recargo cobra la {t} por un contenedor reefer que llega sin preenfriar?", "95 euros"),
    (0.81, "Con viento de más de 18 nudos se paran las grúas del muelle de inflamables.",
     "¿Con cuánto viento se paran las grúas del muelle de inflamables en la {t}?", "18 nudos"),
    (0.96, "El último camión se admite 40 minutos antes del cierre de puerta.",
     "¿Cuánto antes del cierre de puerta se admite el último camión en la {t}?", "40 minutos"),
]
CALADOS_BAJOS = {9: "9,5", 33: "8,5", 58: "9,0"}  # terminales con calado por debajo de 10 m (agregacion dispersa)


def _terminales(rng: random.Random) -> tuple[str, list[str], list[str]]:
    """Manual de terminales: 15 puertos x 5 terminales. Devuelve texto, nombres de las terminales con aguja y de las
    terminales con calado bajo (en el orden de AGUJAS_TERMINALES y de CALADOS_BAJOS)."""
    terminales = [(p, s) for p in PUERTOS for s in rng.sample(_SUFIJOS, 5)]
    agujas = {int(pos * len(terminales)): r for pos, r, _, _ in AGUJAS_TERMINALES}
    calados = [f"{x / 2:.1f}".replace(".", ",") for x in range(20, 34)]  # 10,0 a 16,5
    partes = ["# Manual de terminales\n\nUna sección por terminal: operador, calado, horario de puerta, grúas, "
              "contacto de turno y restricciones. Se revisa cada trimestre con los consignatarios.\n"]
    con_aguja, bajos = [], []
    for i, (p, s) in enumerate(terminales):
        restr = rng.choice(_RESTRICCIONES)
        if i in agujas:
            restr = agujas[i]
            con_aguja.append(f"terminal {s} de {p}")
        calado = CALADOS_BAJOS.get(i) or rng.choice(calados)
        if i in CALADOS_BAJOS:
            bajos.append(f"Terminal {s} de {p}")
        texto = " ".join(rng.sample(_FRASES_TERMINAL, 8))
        partes.append(
            f"\n## {p} · Terminal {s}\n- Operador: {rng.choice(_OPERADORES)}\n- Calado máximo: {calado} m en el "
            f"muelle {rng.randint(1, 12)}\n- Horario de puerta: {rng.randint(5, 8):02d}:00 a {rng.randint(18, 23)}:00\n"
            f"- Grúas pórtico: {rng.randint(2, 9)}\n- Contacto de turno: extensión {rng.randint(2100, 2999)}\n"
            f"- Restricciones: {restr}\n\nTerminal {s} de {p}. {texto}\n")
    return "".join(partes), con_aguja, bajos


_PUNTOS_ACTA = (
    "Ocupación media de la semana en el servicio {ruta}: {pct} %.",
    "El {buque} registró un consumo medio de {ton} toneladas de combustible al día.",
    "Retrasos acumulados en {puerto}: {h} horas por congestión de muelle.",
    "Reclamaciones de clientes abiertas: {n}, ninguna por daños graves.",
    "Revisión del plan de mantenimiento del {buque} con la superintendencia técnica.",
    "Previsión de escalas en {puerto} para la semana próxima: {n}.",
    "Estado de la formación obligatoria de tripulaciones: {pct} % completado.",
    "Coste de remolque de la semana en {puerto}: {eur} euros.",
    "Contenedores reefer movidos en la semana: {n} decenas, sin cortes de corriente.",
    "Ventanas de atraque cumplidas en {puerto}: {pct} %.",
    "Partes de avería abiertos en el {buque}: {n}, ninguno con el buque parado.",
    "Comercial informa de la ocupación prevista del servicio {ruta}: {pct} % para el mes que viene.",
)
_ACUERDOS_ACTA = (
    "Se aprueba adelantar un día la escala del {buque} en {puerto}.",
    "Se piden a compras tres ofertas para la pintura de cubierta del {buque}.",
    "Se mantiene la rotación actual del servicio {ruta}.",
    "Se revisará el presupuesto de formación del año que viene en un próximo comité.",
    "Se encarga a operaciones un informe sobre el consumo del {buque}.",
    "Se adjudica a Talleres Navales Lamiako la revisión de botes salvavidas del {buque} por {eur} euros.",
    "Se pide al consignatario de {puerto} una ventana de atraque fija para el {buque}.",
)
_SEGUIMIENTO = (
    "Operaciones confirma que las ventanas de atraque de la semana se han cumplido salvo por meteorología.",
    "La superintendencia técnica recuerda que los partes de avería se cierran en menos de 48 horas.",
    "Comercial informa de dos cargadores nuevos interesados en el servicio de reefer.",
    "Tripulaciones avisa de que los relevos del mes siguen el calendario previsto.",
    "Administración recuerda que las facturas de remolque se validan con la bitácora antes de pagarlas.",
    "Se repasa el seguimiento de los hallazgos de auditoría sin cambios relevantes.",
    "Compras confirma que los repuestos pedidos para la flota llegan en plazo.",
    "Medio ambiente recuerda anotar cada deslastre en el libro de agua de lastre con hora y posición.",
)
# (posicion relativa, acuerdo, pregunta, dato)
AGUJAS_ACTAS = [
    (0.48, "Se adjudica el chorreado y pintado del casco del Albor Siroco a Ferralla Naval Otsoa por 41.300 euros.",
     "¿A quién se adjudicó el chorreado del casco del Albor Siroco y por cuánto?", ["Otsoa", "41.300"]),
    (0.60, "El simulacro anual de abandono de buque se hará el 2026-10-21 a bordo del Albor Bóreas.",
     "¿Qué día es el simulacro anual de abandono de buque?", "2026-10-21"),
    (0.74, "El presupuesto de formación de tripulaciones para 2027 queda en 126.000 euros.",
     "¿Cuánto es el presupuesto de formación de tripulaciones para 2027?", "126.000 euros"),
    (0.90, "Se fija en 31 toneladas diarias el consumo máximo del Albor Mistral; por encima se abre revisión de motor.",
     "¿Cuál es el consumo máximo diario fijado para el Albor Mistral?", "31 toneladas"),
]


def _actas(rng: random.Random) -> str:
    lunes = [date(2026, 1, 5) + timedelta(weeks=i) for i in range(47)]
    agujas = {int(pos * len(lunes)): a for pos, a, _, _ in AGUJAS_ACTAS}
    partes = ["# Actas del comité de operaciones\n\nUn acta por semana: asistentes, puntos tratados, acuerdos y "
              "seguimiento. Los acuerdos que cambian algo vigente se registran además como decisión.\n"]
    toneladas = [t for t in range(18, 41) if t != 31]

    def rellena(plantilla: str) -> str:
        return plantilla.format(
            ruta=rng.choice(RUTAS), buque=rng.choice(NOMBRES_BUQUES), puerto=rng.choice(PUERTOS),
            pct=rng.randint(55, 98), ton=rng.choice(toneladas), h=rng.randint(2, 30), n=rng.randint(1, 14),
            eur=f"{rng.randint(3, 29)}.{rng.randint(0, 9)}00")

    for i, d in enumerate(lunes):
        asist = rng.sample(EQUIPO, 4)
        puntos = [rellena(t) for t in rng.sample(_PUNTOS_ACTA, 8)]
        acuerdos = [rellena(t) for t in rng.sample(_ACUERDOS_ACTA, 4)]
        if i in agujas:
            acuerdos[1] = agujas[i]
        partes.append(
            f"\n## Acta del comité de operaciones · {d.isoformat()}\nAsistentes: {', '.join(asist[:3])} y {asist[3]}."
            "\n\n### Puntos tratados\n" + "".join(f"- {x}\n" for x in puntos)
            + "\n### Acuerdos\n" + "".join(f"- {x}\n" for x in acuerdos)
            + "\n### Seguimiento\n" + " ".join(rng.sample(_SEGUIMIENTO, 5)) + "\n")
    return "".join(partes)


# ---------------------------------------------------------------------------------------------------------------
# Decisiones: 260 (cadenas largas, pares sustituidos y ruido parecido)
# ---------------------------------------------------------------------------------------------------------------

# Cadenas con historial en historial-cambios.md (preguntas temporales): clave -> (titulo, [(fecha, valor, motivo)])
CADENAS_HISTORIAL = {
    "t1": ("Software de planificación de estiba", [
        ("2025-11-03", "planificamos la estiba con StowMar", "Era el programa que ya conocía el equipo de tierra"),
        ("2026-02-16", "planificamos la estiba con Baliza Plan", "StowMar no gestionaba bien los contenedores reefer"),
        ("2026-07-01", "planificamos la estiba con Calado Pro y su módulo de peso verificado",
         "La auditoría pidió trazabilidad del peso verificado"),
    ]),
    "t2": ("Frecuencia del servicio Bilbao-Valencia", [
        ("2026-01-12", "el servicio Bilbao-Valencia sale cada quince días", "Arranque del servicio con poca carga"),
        ("2026-02-09", "el servicio Bilbao-Valencia pasa a una salida semanal los martes",
         "La carga de cerámica llenaba el buque en una semana"),
        ("2026-05-18", "el servicio Bilbao-Valencia pasa a dos salidas semanales, martes y viernes",
         "Contrato nuevo con dos cargadores de fruta"),
        ("2026-09-07", "el servicio Bilbao-Valencia vuelve a una salida semanal, los jueves",
         "Terminó la campaña de fruta y bajó el volumen"),
    ]),
    "t3": ("Agencia consignataria en Vigo", [
        ("2025-10-20", "Consignaciones Mouriño es nuestra agencia consignataria en Vigo", "Era la de la naviera anterior"),
        ("2026-03-02", "Bouzas Marítima pasa a ser nuestra agencia consignataria en Vigo",
         "Mouriño cerró su oficina de fin de semana"),
        ("2026-08-24", "Atlántica Ría Consignas pasa a ser nuestra agencia consignataria en Vigo",
         "Mejor tarifa por escala y despacho de aduanas propio"),
    ]),
    "t4": ("Proveedor de combustible en Algeciras", [
        ("2025-12-01", "compramos el combustible de Algeciras a Bunker Estrecho", "Era el único con gabarra propia"),
        ("2026-04-06", "compramos el combustible de Algeciras a Petromar Sur", "Bajó el precio por tonelada"),
        ("2026-06-29", "compramos el combustible de Algeciras a Calpe Bunkering", "Petromar Sur falló dos entregas"),
        ("2026-10-12", "compramos el combustible de Algeciras a Varadero Fuel", "Contrato anual con precio fijo"),
    ]),
    "t5": ("Seguro de la carga", [
        ("2025-09-15", "aseguramos la carga con Mutua Naval Orbe, con franquicia de 2.000 euros por siniestro",
         "Póliza heredada de la flota anterior"),
        ("2026-01-26", "aseguramos la carga con Lonja Seguros Marítimos, con franquicia de 1.500 euros por siniestro",
         "Menor prima con la misma cobertura"),
        ("2026-07-20", "aseguramos la carga con Proa Risk Partners, con franquicia de 1.200 euros por siniestro",
         "Cubre también la carga refrigerada sin recargo"),
    ]),
}
# Cadenas v1->v4 que solo estan en decisiones (aguja entre 260)
CADENAS_ENTERRADAS = {
    "c6": ("Remolcadores contratados en Bilbao", [
        ("2025-10-06", "los remolques de Bilbao los hace Remolques Abra", "Contrato de la naviera anterior"),
        ("2026-01-19", "los remolques de Bilbao los hace Remolques Txorierri", "Abra subió la tarifa nocturna"),
        ("2026-05-04", "los remolques de Bilbao los hace Uribe Kosta Towing", "Txorierri no cubría los domingos"),
        ("2026-09-21", "los remolques de Bilbao los hace Remolques Arriluze", "Concurso anual de remolque"),
    ]),
    "c7": ("Laboratorio de análisis de combustible", [
        ("2025-11-10", "las muestras de combustible las analiza Labmar Fuel Test", "Laboratorio acreditado más cercano"),
        ("2026-02-23", "las muestras de combustible las analiza Analítica Portuaria Gades",
         "Labmar tardaba diez días en dar resultados"),
        ("2026-06-15", "las muestras de combustible las analiza Fuelcheck Iberia", "Recogida de muestras en todos los puertos"),
        ("2026-10-05", "las muestras de combustible las analiza Ensayos Navales Breogán",
         "Resultados en 48 horas y precio cerrado"),
    ]),
    "c8": ("Horas extra de la tripulación", [
        ("2025-09-29", "la tripulación puede hacer un máximo de 8 horas extra semanales", "Convenio anterior"),
        ("2026-03-09", "la tripulación puede hacer un máximo de 10 horas extra semanales", "Más escalas por semana"),
        ("2026-06-22", "la tripulación puede hacer un máximo de 12 horas extra semanales con descanso compensatorio",
         "Campaña de fruta"),
        ("2026-10-26", "la tripulación puede hacer un máximo de 10 horas extra semanales, pagadas a 22 euros la hora",
         "Acuerdo con el comité de tripulantes"),
    ]),
    "c9": ("Banco para la cobertura del dólar", [
        ("2025-12-15", "cubrimos el riesgo del dólar con Banco Arrecife", "Banco de la cuenta de fletes"),
        ("2026-03-30", "cubrimos el riesgo del dólar con Caja Litoral", "Mejor diferencial en los seguros de cambio"),
        ("2026-07-13", "cubrimos el riesgo del dólar con Banca Marina Privada", "Línea de avales más amplia"),
        ("2026-11-02", "cubrimos el riesgo del dólar con Banco Arrecife", "Volvió a dar el mejor diferencial"),
    ]),
    "c10": ("Sistema de seguimiento de contenedores", [
        ("2025-10-13", "seguimos los contenedores con TrackBox", "Venía con los equipos reefer"),
        ("2026-02-02", "seguimos los contenedores con Ancla Track", "TrackBox no daba la posición en puerto"),
        ("2026-06-01", "seguimos los contenedores con Señal Azul", "Integración con el programa de estiba"),
        ("2026-09-28", "seguimos los contenedores con Faro IoT", "Avisos de temperatura y apertura de puertas"),
    ]),
}
_RANGOS = ("menos de 120 metros", "120 a 200 metros", "más de 200 metros")
_LUGARES = ("Arnoia", "Bedarona", "Cortegada", "Dunas Altas", "Escalante", "Faro Viejo", "Galdames", "Hontoria",
            "Iruela", "Jaizubia", "Lastres", "Mogro", "Noja", "Oyambre", "Pechón", "Quejana", "Rasines", "Soba",
            "Tudanca", "Ucieda", "Valdáliga", "Ajo", "Bareyo", "Cicero", "Elechas", "Galizano", "Isla Playa",
            "Langre", "Loredo", "Somo", "Suesa", "Pontejos", "Heras", "Liérganes", "Arredondo", "Ruesga",
            "Matienzo", "Ogarrio", "Rubalcaba", "Solórzano")
_GESTORES = ("Ecomar Residuos", "Limpiezas Portuarias Delta", "Recogidas Bahía", "Sentinas y Lodos del Norte",
             "Marpol Gestión Sur")
_EQUIPOS = ("los botes salvavidas", "la grúa de provisiones", "el separador de sentinas", "el generador de emergencia")
_MOTIVOS = ("Petición del jefe de máquinas", "Recomendación de la sociedad de clasificación", "Ahorro de costes",
            "Petición del consignatario", "Ajuste tras la auditoría interna", "Mejor servicio en temporada alta")
CLIENTES = [  # nombre, sector, puerto base, clausula reefer, TEU al ano
    ("Conservas Arnela", "alimentación", "Vigo", "no", 1240), ("Frutícola Segura", "fruta", "Cartagena", "sí", 3120),
    ("Cerámicas Onda Sur", "cerámica", "Valencia", "no", 4410), ("Papelera Nervión Alta", "papel", "Bilbao", "no", 2050),
    ("Vinos Ribeiro Mar", "vino", "Vigo", "no", 610), ("Aceites Campiña Baja", "aceite", "Algeciras", "no", 980),
    ("Maderas Navia Export", "madera", "Gijón", "no", 1530), ("Química Tarraco Norte", "química", "Tarragona", "no", 2730),
    ("Textil Bergara Uno", "textil", "Bilbao", "no", 440), ("Piensos Meseta Sur", "piensos", "Santander", "no", 1890),
    ("Mármoles Sierra Blanca", "piedra", "Cartagena", "no", 2260), ("Pescados Burela Frío", "pescado", "Ferrol", "sí", 1710),
    ("Muebles Yecla Sur", "mueble", "Valencia", "no", 830), ("Tubos Avilés Acero", "acero", "Gijón", "no", 3640),
    ("Plásticos Lezo", "plástico", "Bilbao", "no", 1170), ("Calzado Elda Moda", "calzado", "Valencia", "no", 720),
    ("Cítricos Vega Baja", "fruta", "Valencia", "sí", 2980), ("Conservas Santoña Real", "alimentación", "Santander",
                                                                "no", 560),
]


def _cadena(clave: str, titulo: str, versiones: list) -> list[tuple]:
    out = []
    for k, (fecha, valor, motivo) in enumerate(versiones, 1):
        texto = f"Desde el {fecha}, {valor}."
        if k > 1:
            texto += f" Sustituye a la decisión anterior: {versiones[k - 2][1]}."
        d = {"id": f"{clave}_{k}", "title": titulo, "decision": texto, "why": motivo}
        if k > 1:
            d["sustituye"] = f"{clave}_{k - 1}"
        out.append((fecha, d))
    return out


AMARRE_OBJETIVO = ("Gijón", 2, "1,84")  # puerto, indice del rango, tarifa (aguja entre 260)


def _decisiones(rng: random.Random) -> list[dict]:
    items: list[tuple] = []
    for clave, (titulo, versiones) in {**CADENAS_HISTORIAL, **CADENAS_ENTERRADAS}.items():
        items += _cadena(clave, titulo, versiones)

    def fecha_al_azar(desde: date = date(2025, 9, 1), hasta: date = date(2026, 12, 8)) -> date:
        return desde + timedelta(days=rng.randint(0, (hasta - desde).days))

    # 25 pares sustituidos: agua dulce (15 puertos) y almacenaje reefer (10 puertos)
    lugares = list(_LUGARES)
    rng.shuffle(lugares)
    for i, p in enumerate(PUERTOS):
        f1 = fecha_al_azar(hasta=date(2026, 6, 30))
        f2 = f1 + timedelta(days=rng.randint(30, 150))
        a, b = lugares[2 * i % len(lugares)], lugares[(2 * i + 1) % len(lugares)]
        items += _cadena(f"agua_{_slug(p)}", f"Proveedor de agua dulce en {p}", [
            (f1.isoformat(), f"el agua dulce en {p} la suministra Aguas {a}", rng.choice(_MOTIVOS)),
            (f2.isoformat(), f"el agua dulce en {p} la suministra Aguas {b}", rng.choice(_MOTIVOS))])
    for p in PUERTOS[:10]:
        f1 = fecha_al_azar(hasta=date(2026, 6, 30))
        f2 = f1 + timedelta(days=rng.randint(30, 150))
        v1, v2 = rng.randint(14, 30), rng.randint(31, 45)
        items += _cadena(f"reefer_{_slug(p)}", f"Tarifa de almacenaje reefer en {p}", [
            (f1.isoformat(), f"el almacenaje de un reefer en {p} cuesta {v1} euros por contenedor y día",
             rng.choice(_MOTIVOS)),
            (f2.isoformat(), f"el almacenaje de un reefer en {p} cuesta {v2} euros por contenedor y día",
             rng.choice(_MOTIVOS))])

    def suelta(id_, titulo, texto, fecha=None):
        f = fecha or fecha_al_azar().isoformat()
        items.append((f, {"id": id_, "title": titulo, "decision": f"Desde el {f}, {texto}.",
                          "why": rng.choice(_MOTIVOS)}))

    usados = {"1,84"}
    for p in PUERTOS:
        for j, rango in enumerate(_RANGOS, 1):
            if (p, j - 1) == AMARRE_OBJETIVO[:2]:
                v, f = AMARRE_OBJETIVO[2], "2026-05-27"
            else:
                v, f = "1,84", None
                while v in usados:
                    v = f"{rng.randint(55, 240) / 100:.2f}".replace(".", ",")
                usados.add(v)
            suelta(f"amarre_{_slug(p)}_{j}", f"Tarifa de amarre en {p} ({rango})",
                   f"la tarifa de amarre en {p} para buques de {rango} es de {v} euros por metro de eslora y día", f)
    for p in PUERTOS:
        suelta(f"practicos_{_slug(p)}", f"Turno de prácticos en {p}",
               f"pedimos el práctico de {p} con {rng.choice((2, 3, 4, 6))} horas de antelación al turno "
               f"{rng.choice('ABC')}")
        suelta(f"marpol_{_slug(p)}", f"Recogida de residuos MARPOL en {p}",
               f"los residuos MARPOL en {p} los retira {rng.choice(_GESTORES)}")
    for c in CLIENTES:
        suelta(f"pago_{_slug(c[0])}", f"Condiciones de pago de {c[0]}",
               f"{c[0]} paga los fletes a {rng.choice((30, 45, 60, 90))} días de la fecha de factura")
    suelta("scrubber", "Scrubbers en la flota",
           "no instalamos scrubbers en ningún buque: toda la flota quema combustible de bajo azufre", "2026-04-20")
    dias = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado")
    for b in NOMBRES_BUQUES:
        for p in rng.sample(PUERTOS, 3):
            suelta(f"ventana_{_slug(b)}_{_slug(p)}", f"Ventana de atraque del {b} en {p}",
                   f"el {b} atraca en {p} los {rng.choice(dias)} de {rng.randint(6, 12):02d}:00 a "
                   f"{rng.randint(14, 22)}:00")
    revisiones = [(b, e) for e in _EQUIPOS for b in NOMBRES_BUQUES]
    falta = N_DECISIONES - len(items)
    for b, e in revisiones[:falta]:
        suelta(f"revision_{_slug(b)}_{_slug(e.split()[-1])}", f"Revisión de {e} del {b}",
               f"revisamos {e} del {b} cada {rng.choice((3, 6, 12))} meses en Talleres Navales Lamiako")
    orden = {d["id"]: i for i, (_, d) in enumerate(items)}
    items.sort(key=lambda x: (x[0], orden[x[1]["id"]]))
    return [d for _, d in items]


# ---------------------------------------------------------------------------------------------------------------
# Notas normales (30) con las tablas de la agregacion
# ---------------------------------------------------------------------------------------------------------------

def _historial() -> str:
    partes = ["# Historial de cambios de proveedores y servicios\n\nQué había antes y cuándo cambió. Lo vigente está "
              "en las decisiones; aquí queda la cronología con el motivo de cada cambio.\n"]
    for titulo, versiones in CADENAS_HISTORIAL.values():
        partes.append(f"\n## {titulo}\n" + "".join(f"- {f}: {v}. {m}.\n" for f, v, m in versiones))
    return "".join(partes)


_TIPOS_INC = ("daño en contenedor", "retraso por meteorología", "accidente laboral", "incidencia documental",
              "colisión con defensa", "fallo de grúa")
CONTENEDOR_PERDIDO = "ALBU 551027-8"


def _incidentes(rng: random.Random) -> tuple[str, dict]:
    """66 incidentes de enero a noviembre (3 en octubre). Devuelve el texto y los codigos de cada listado."""
    filas = []  # (fecha, puerto, buque, tipo, gravedad, etiqueta)
    fijas = [("2026-02-11", "Algeciras", "Albor Lebeche", "fallo de grúa", "grave", "alg"),
             ("2026-06-23", "Algeciras", "Albor Solano", "accidente laboral", "grave", "alg"),
             ("2026-09-08", "Algeciras", "Albor Ábrego", "colisión con defensa", "grave", "alg"),
             ("2026-03-17", "Ferrol", "Albor Terral", "avería de motor", "moderada", "motor"),
             ("2026-07-04", "Tarragona", "Albor Levante", "avería de motor", "moderada", "motor"),
             ("2026-11-12", "Santander", "Albor Solano", "avería de motor", "moderada", "motor"),
             ("2026-10-04", "Málaga", "Albor Cierzo", "incidencia documental", "leve", "oct"),
             ("2026-10-15", "Barcelona", "Albor Gregal", "fallo de grúa", "moderada", "oct"),
             ("2026-10-27", "Sines", "Albor Tramontana", "retraso por meteorología", "leve", "oct"),
             ("2026-01-28", "Gijón", "Albor Galerna", "pérdida de contenedor", "grave", "perdido")]
    filas += fijas
    for mes in range(1, 12):
        if mes == 10:
            continue
        ya = sum(1 for f in fijas if int(f[0][5:7]) == mes)
        for _ in range(6 - ya):
            puerto = rng.choice(PUERTOS)
            grav = rng.choice(("leve", "leve", "moderada", "grave"))
            if puerto == "Algeciras" and grav == "grave":
                grav = "moderada"
            filas.append((f"2026-{mes:02d}-{rng.randint(1, 28):02d}", puerto, rng.choice(NOMBRES_BUQUES),
                          rng.choice(_TIPOS_INC), grav, ""))
    filas.sort(key=lambda f: (f[0], f[1]))
    listas: dict[str, list[str]] = {"alg": [], "motor": [], "oct": [], "motor_buques": []}
    lineas = []
    perdido = ""
    for i, (fecha, puerto, buque, tipo, grav, etq) in enumerate(filas, 1):
        cod = f"INC-26-{i:03d}"
        lineas.append(f"| {cod} | {fecha} | {puerto} | {buque} | {tipo} | {grav} |\n")
        if etq in ("alg", "oct"):
            listas[etq].append(cod)
        if etq == "motor":
            listas["motor_buques"].append(buque)
        if etq == "perdido":
            perdido = cod
    texto = ("# Registro de incidentes 2026\n\nTodos los incidentes con parte abierto, por fecha. La gravedad la fija "
             "la superintendencia técnica al cerrar el parte.\n\n## Tabla de incidentes\n"
             "| Código | Fecha | Puerto | Buque | Tipo | Gravedad |\n|---|---|---|---|---|---|\n" + "".join(lineas)
             + f"\n## Notas\n- {perdido}: el contenedor {CONTENEDOR_PERDIDO} se perdió por la borda en un temporal "
             "frente a Finisterre; lo cubre el seguro de la carga.\n- Los partes de colisión con defensa se mandan "
             "también a la autoridad portuaria.\n")
    return texto, listas


_SERVICIOS_PRV = {"combustible": "Bunkers", "remolque": "Remolques", "amarre": "Amarradores", "agua dulce": "Aguas",
                  "residuos MARPOL": "Gestión Ambiental", "provisiones": "Provisiones",
                  "reparaciones a flote": "Talleres Navales"}
_LUGARES_PRV = ("Ribamontán", "Cabezón", "Mazcuerras", "Polanco", "Reocín", "Udías", "Alfoz", "Anievas", "Arenas",
                "Bárcena", "Cartes", "Corvera", "Entrambasaguas", "Guriezo", "Hazas", "Lamasón", "Limpias",
                "Marina Alta", "Meruelo", "Miengo", "Penagos", "Piélagos", "Puente Viesgo", "Ramales", "Rionansa",
                "Ruiloba", "San Felices", "Santiurde", "Selaya", "Tresviso", "Valderredible", "Vega de Liébana",
                "Villacarriedo", "Villaescusa", "Voto", "Bostronizo", "Colindres", "Laredo Alto", "Ampuero", "Castañeda")


def _proveedores(rng: random.Random) -> tuple[str, dict]:
    lugares = list(_LUGARES_PRV)
    rng.shuffle(lugares)
    filas = [  # servicio, puerto, estado, tarifa, etiqueta
        ("provisiones", "Valencia", "activo", "especial", "esp"), ("combustible", "Bilbao", "activo", "especial", "esp"),
        ("amarre", "Tarragona", "activo", "especial", "esp"),
        ("remolque", "Cartagena", "baja", "estándar", "rem_baja"), ("remolque", "Ferrol", "baja", "estándar", "rem_baja"),
        ("agua dulce", "Huelva", "activo", "estándar", "huelva"), ("residuos MARPOL", "Huelva", "activo", "estándar",
                                                                    "huelva"),
        ("reparaciones a flote", "Huelva", "activo", "estándar", "huelva"),
        ("combustible", "Sines", "baja", "especial", ""), ("provisiones", "Gijón", "baja", "especial", ""),
        ("amarre", "Huelva", "baja", "estándar", ""),
    ]
    otros = [p for p in PUERTOS if p != "Huelva"]
    while len(filas) < 40:
        serv = rng.choice(list(_SERVICIOS_PRV))
        estado = "activo" if serv == "remolque" else rng.choice(("activo", "activo", "activo", "baja"))
        filas.append((serv, rng.choice(otros), estado, "estándar", ""))
    rng.shuffle(filas)
    listas: dict[str, list[str]] = {"esp": [], "rem_baja": [], "huelva": []}
    lineas = []
    for i, (serv, puerto, estado, tarifa, etq) in enumerate(filas, 1):
        nombre = f"{_SERVICIOS_PRV[serv]} {lugares[i - 1]}"
        lineas.append(f"| PRV-{i:03d} | {nombre} | {serv} | {puerto} | {estado} | {tarifa} |\n")
        if etq:
            listas[etq].append(nombre)
    texto = ("# Registro de proveedores\n\nProveedores homologados con su estado y el tipo de tarifa. La tarifa "
             "especial es la negociada por volumen; la estándar es la de lista del proveedor.\n\n## Tabla\n"
             "| Código | Proveedor | Servicio | Puerto | Estado | Tarifa |\n|---|---|---|---|---|---|\n" + "".join(lineas)
             + "\n## Altas y bajas\nLas bajas se deciden en el comité de operaciones y se mantienen en la tabla un año "
               "para consultar facturas antiguas.\n")
    return texto, listas


def _auditorias(rng: random.Random) -> tuple[str, list[str]]:
    auds = ("ISM interna", "ISO 9001", "ISO 14001", "Cliente Frutícola Segura", "Sociedad de clasificación")
    areas = ("estiba", "mantenimiento", "documentación", "formación", "residuos", "seguridad en cubierta")
    abiertos = {4: "abierto", 11: "abierto", 17: "abierto"}
    lineas, codigos = [], []
    for i in range(1, 21):
        estado = abiertos.get(i, "cerrado")
        cod = f"HAL-{i:02d}"
        lineas.append(f"| {cod} | {rng.choice(auds)} | 2026-{rng.randint(1, 11):02d}-{rng.randint(1, 28):02d} | "
                      f"{rng.choice(areas)} | {estado} |\n")
        if estado == "abierto":
            codigos.append(cod)
    texto = ("# Hallazgos de auditoría 2026\n\nCada hallazgo tiene un responsable y un plazo. Se cierra cuando la "
             "superintendencia aporta la evidencia.\n\n## Tabla de hallazgos\n| Código | Auditoría | Fecha | Área | "
             "Estado |\n|---|---|---|---|---|\n" + "".join(lineas)
             + "\n## Seguimiento\nLos hallazgos se repasan cada mes en el comité de operaciones.\n")
    return texto, codigos


def _ficha(b: tuple) -> str:
    nombre, teu, eslora, bandera, ano, capitan, dique = b
    estado = "en servicio"
    if nombre == "Albor Gregal":
        estado = "en servicio; no hay planes de venta ni de desguace"
    rutas = {n: RUTAS[i % len(RUTAS)] for i, n in enumerate(NOMBRES_BUQUES)}
    return (f"# Ficha del {nombre}\n\n- Capacidad: {teu} TEU\n- Eslora: {eslora} m\n- Bandera: {bandera}\n"
            f"- Año de construcción: {ano}\n- Capitán: {capitan}\n- Último dique seco: {dique}\n- Estado: {estado}\n\n"
            f"## Servicio habitual\nCubre sobre todo el servicio {rutas[nombre]}; en temporada alta refuerza otras "
            "rotaciones según el comité de operaciones.\n\n## Observaciones\nLas revisiones de equipos siguen las "
            "decisiones de mantenimiento de cada buque. Los partes de avería se registran en el registro de "
            "incidentes.\n")


def _flota() -> str:
    filas = "".join(f"| {n} | {t} | {e} | {bd} | {a} | {c} |\n" for n, t, e, bd, a, c, _ in BUQUES)
    return ("# Flota\n\nCatorce portacontenedores feeder. La ficha de cada buque tiene el dique seco y el estado.\n\n"
            "## Tabla de la flota\n| Buque | TEU | Eslora (m) | Bandera | Año | Capitán |\n|---|---|---|---|---|---|\n"
            + filas)


def _clientes() -> str:
    filas = "".join(f"| {n} | {s} | {p} | {r} | {t} |\n" for n, s, p, r, t in CLIENTES)
    return ("# Clientes\n\nCargadores con contrato anual. La cláusula reefer obliga a dar toma de corriente en todas "
            "las escalas.\n\n## Tabla de clientes\n| Cliente | Sector | Puerto base | Cláusula reefer | TEU al año |\n"
            "|---|---|---|---|---|\n" + filas)


ORGANIZACION = """# Organización de Navieras Albor

## Dirección general
Amaia Garmendia dirige la naviera desde 2021. Firma los contratos de fletamento sin límite de importe y los avales bancarios.

## Dirección comercial
Oriol Bassols lleva la relación con cargadores y consignatarios. Tiene poder para firmar contratos de fletamento de hasta 500.000 euros.

## Operaciones
Leire Azkue coordina las escalas y el comité semanal de operaciones. No firma contratos; aprueba las ventanas de atraque.

## Flota y técnica
Dámaso Pérez-Rial es el superintendente técnico: dique seco, sociedad de clasificación y repuestos.

## Administración
Nuria Sopelana lleva tesorería, seguros y coberturas de divisa. Firma pagos de hasta 60.000 euros.

## Tripulaciones
Héctor Lamelas gestiona embarques, relevos y formación de las tripulaciones.

## Relaciones laborales
La huelga de estibadores convocada para julio de 2026 se desconvocó el 2026-07-02 tras el acuerdo del convenio portuario; no hubo paros.
"""

FORMACION = """# Formación obligatoria de tripulaciones

Cada curso tiene su caducidad. La lista de buques es la de tripulaciones con algún certificado pendiente de renovar.

## Lucha contra incendios avanzada
Se renueva cada cinco años en un centro homologado. Pendiente en: Albor Cierzo y Albor Siroco.

## Supervivencia en el mar
Incluye la prueba en piscina con balsa salvavidas. Pendiente en: Albor Bóreas.

## Mercancías peligrosas (código IMDG)
Obligatorio para oficiales y contramaestres. Pendiente en: Albor Cierzo y Albor Lebeche.

## Primeros auxilios sanitarios
Lo imparte la mutua en cada puerto base. Pendiente en: Albor Galerna.

## Protección del buque
Para el oficial de protección de cada buque. Pendiente en: Albor Cierzo y Albor Xaloc.

## Presupuesto
El presupuesto de formación de 2026 es de 118.000 euros, repartido por buques según los certificados pendientes.
"""

TRIPULACIONES = """# Tripulaciones

## Relevos
Los relevos se hacen cada ocho semanas en el puerto base de cada buque, coincidiendo con una escala larga.

## Capitanes
Cada buque tiene un capitán fijo y un relevo. Ramiro Couceiro aplazó su jubilación hasta 2028 y sigue al mando del Albor Terral.

## Embarques
Los embarques se piden a Héctor Lamelas con dos semanas de antelación. La documentación del tripulante se revisa antes de subir a bordo.

## Prima de campaña
En la campaña de fruta se paga una prima por escala adicional según el acuerdo con el comité de tripulantes.
"""

REEFER = """# Contenedores reefer

## Conexión a tierra
Los reefer se conectan a tierra en todas las escalas de más de cuatro horas. La consigna la fija el cargador en la reserva y no se cambia a bordo.

## Preenfriado
El cargador entrega el contenedor ya preenfriado. Algunas terminales cobran recargo si llega sin preenfriar: ver el manual de terminales.

## Clientes con cláusula reefer
Los clientes con cláusula reefer tienen prioridad de toma de corriente. Ver la tabla de clientes.
"""

SEGURIDAD = """# Seguridad y emergencias

## Simulacros
Cada buque hace un simulacro de incendio al mes y uno de hombre al agua cada trimestre. El simulacro anual de abandono de buque lo fija el comité de operaciones.

## Centro de control
El centro de control de la naviera atiende las 24 horas y avisa a la superintendencia técnica y a la aseguradora de la carga.

## Polizones
Antes de salir de cada puerto se hace una ronda contra polizones. Si aparece uno, se avisa a la policía del puerto y al consignatario.
"""

SERVICIOS = """# Servicios y rotaciones

## Servicios regulares
- Bilbao-Valencia: la frecuencia vigente está en las decisiones y su evolución en el historial de cambios.
- Vigo-Leixões-Sines: semanal, con escala opcional en Ferrol.
- Algeciras-Málaga-Cartagena: dos salidas semanales.
- Gijón-Ferrol-Vigo: semanal.
- Tarragona-Barcelona-Valencia: semanal, con refuerzo en la campaña de cítricos.
- Huelva-Algeciras: lanzadera tres veces por semana.

## Asignación de buques
La ficha de cada buque dice su servicio habitual. El comité de operaciones reasigna buques cuando hay dique seco.
"""

MEDIO_AMBIENTE = """# Medio ambiente

## Combustible
La flota quema combustible de bajo azufre (0,1 %) en todas las zonas. La decisión sobre scrubbers es {{dec:scrubber}}.

## Agua de lastre
Cada deslastre se anota en el libro de agua de lastre con hora, posición y volumen. La capitanía lo revisa en las inspecciones.

## Residuos
Los residuos MARPOL los retira en cada puerto el gestor de su decisión.
"""

PRESUPUESTO = """# Presupuesto 2026

## Partidas principales
| Partida | Importe |
|---|---|
| Combustible | 14.200.000 euros |
| Remolque y practicaje | 2.310.000 euros |
| Dique seco | 1.860.000 euros |
| Seguros | 940.000 euros |
| Formación de tripulaciones | 118.000 euros |

## Revisión
El presupuesto se revisa en junio y en noviembre. El de 2027 se cierra en el comité de operaciones.
"""

TARIFAS = """# Tarifas portuarias

## Tasas del buque
La tasa del buque se paga por arqueo bruto y por escala. Los servicios regulares tienen bonificación en todos los puertos.

## Amarre
Las tarifas de amarre por puerto y eslora están en las decisiones de cada puerto, porque cambian con cada contrato.

## Almacenaje reefer
Las tarifas de almacenaje de reefer también están en las decisiones de cada puerto.
"""

GLOSARIO = """# Glosario

## Términos
- TEU: unidad de contenedor de veinte pies.
- Feeder: buque que lleva contenedores entre puertos regionales y grandes puertos de trasbordo.
- Peso verificado: peso bruto del contenedor declarado por el cargador antes del embarque.
- Consignatario: agencia que representa al buque en el puerto.
- Reefer: contenedor refrigerado.
- Deslastrar: vaciar agua de lastre del buque.
"""

AGENTS = """# Navieras Albor · operaciones

Naviera feeder ficticia con catorce portacontenedores entre el Cantábrico, Portugal y el Mediterráneo.

## Reglas del proyecto
- Lo vigente está en las decisiones; la cronología de cambios, en memoria/notas/historial-cambios.md.
- Las cifras de cada escala salen de la bitácora; las de cada terminal, del manual de terminales.
- No guardes datos personales de tripulantes en las notas.
- Fechas siempre completas (AAAA-MM-DD).
"""

ESTADO = """# Navieras Albor · estado

## En curso
- Concurso de remolque de Valencia para 2027.
- Cierre de los hallazgos de auditoría abiertos.
- Plan de dique seco de 2027.

## Siguiente
- Revisar las ventanas de atraque del invierno.
"""

LECCIONES = """# Navieras Albor · lecciones activas

- 2026-09-30: Validar las facturas de remolque con la bitácora antes de pagarlas. Motivo: se pagaron dos servicios que no se hicieron.
"""


# ---------------------------------------------------------------------------------------------------------------
# Corpus y preguntas
# ---------------------------------------------------------------------------------------------------------------

class _Preguntas(list):
    def __init__(self, categorias: dict, trampas: tuple):
        super().__init__()
        self.categorias, self.trampas = categorias, trampas

    def q(self, cat: str, pregunta: str, doc=None, dato=None, prohibido=None, nota: str | None = None) -> None:
        if cat not in self.categorias:
            raise ValueError(f"categoria desconocida: {cat}")
        p = {"categoria": cat, "pregunta": pregunta, "dominio": NOMBRE}
        if cat in self.trampas:
            if dato:
                raise ValueError(f"una trampa no lleva dato: {pregunta}")
            p["tipo"] = "sin_respuesta"
            if doc:
                p["doc"] = doc
        else:
            if not doc or not dato:
                raise ValueError(f"falta doc o dato: {pregunta}")
            p["tipo"] = "cambio" if cat == "aguja_decision" else "directa"
            p["doc"], p["dato"] = doc, dato
        if prohibido:
            p["prohibido"] = prohibido
        if nota:
            p["nota"] = nota
        self.append(p)


def corpus(hoy: date | None = None) -> dict:
    hoy = hoy or date.today()
    rng = random.Random(20261209)
    conf = (hoy - timedelta(days=12)).isoformat()
    fuente = "corpus inventado de estres de escala"
    bitacora = _bitacora(rng)
    terminales, term_aguja, term_bajas = _terminales(rng)
    actas = _actas(rng)
    incidentes, inc = _incidentes(rng)
    proveedores, prv = _proveedores(rng)
    auditorias, hal = _auditorias(rng)
    decisiones = _decisiones(rng)

    def n(nombre: str, desc: str, cuerpo: str) -> str:
        return nota(nombre, desc, cuerpo, conf, fuente)

    archivos = {
        "AGENTS.md": AGENTS, "memoria/estado.md": ESTADO, "memoria/lecciones.md": LECCIONES,
        GIGANTES[0]: n("bitacora-escalas-2026", "Bitácora de todas las escalas de 2026", bitacora),
        GIGANTES[1]: n("manual-terminales", "Manual de las 75 terminales donde operamos", terminales),
        GIGANTES[2]: n("actas-comite-operaciones", "Actas semanales del comité de operaciones de 2026", actas),
        NOTAS + "historial-cambios.md": n("historial-cambios", "Cronología de cambios de proveedor y servicio",
                                          _historial()),
        NOTAS + "incidentes-2026.md": n("incidentes-2026", "Registro de incidentes de 2026", incidentes),
        NOTAS + "proveedores.md": n("proveedores", "Proveedores homologados con estado y tarifa", proveedores),
        NOTAS + "auditorias-2026.md": n("auditorias-2026", "Hallazgos de auditoría de 2026", auditorias),
        NOTAS + "flota.md": n("flota", "Tabla de la flota", _flota()),
        NOTAS + "clientes.md": n("clientes", "Cargadores con contrato", _clientes()),
        NOTAS + "organizacion.md": n("organizacion", "Organigrama, poderes y relaciones laborales", ORGANIZACION),
        NOTAS + "formacion.md": n("formacion", "Cursos obligatorios pendientes por buque", FORMACION),
        NOTAS + "tripulaciones.md": n("tripulaciones", "Relevos, capitanes y embarques", TRIPULACIONES),
        NOTAS + "reefer.md": n("reefer", "Operativa de contenedores refrigerados", REEFER),
        NOTAS + "seguridad-y-emergencias.md": n("seguridad-y-emergencias", "Simulacros y emergencias", SEGURIDAD),
        NOTAS + "servicios-y-rotaciones.md": n("servicios-y-rotaciones", "Servicios regulares", SERVICIOS),
        NOTAS + "medio-ambiente.md": n("medio-ambiente", "Combustible, lastre y residuos", MEDIO_AMBIENTE),
        NOTAS + "presupuesto-2026.md": n("presupuesto-2026", "Presupuesto anual por partidas", PRESUPUESTO),
        NOTAS + "tarifas-portuarias.md": n("tarifas-portuarias", "Tasas y tarifas de puerto", TARIFAS),
        NOTAS + "glosario.md": n("glosario", "Términos del sector", GLOSARIO),
    }
    for b in BUQUES:
        archivos[NOTAS + f"ficha-{_slug(b[0])}.md"] = n(f"ficha-{_slug(b[0])}", f"Ficha técnica del {b[0]}", _ficha(b))
    indice = "".join(f"- [{rel.rsplit('/', 1)[1]}]({rel.rsplit('/', 1)[1]})\n" for rel in archivos
                     if rel.startswith(NOTAS))
    archivos[NOTAS + "MEMORY.md"] = "# Navieras Albor · índice de notas\n\n" + indice

    P = _Preguntas(CATEGORIAS, TRAMPAS)
    H = "historial-cambios.md"
    # Temporal (15)
    P.q("temporal", "¿Qué programa de estiba usábamos antes de pasarnos a Baliza Plan?", [H, "@t1_2", "@t1_1"], "StowMar")
    P.q("temporal", "¿Cuándo cambiamos StowMar por Baliza Plan?", [H, "@t1_2"], "2026-02-16")
    P.q("temporal", "¿Con qué software planificábamos la estiba en abril de 2026?", [H, "@t1_2"], "Baliza Plan")
    P.q("temporal", "¿Qué se decidió en febrero frente a mayo sobre la frecuencia del Bilbao-Valencia?", H,
        ["salida semanal los martes", "dos salidas semanales"])
    P.q("temporal", "¿Qué frecuencia tenía el servicio Bilbao-Valencia antes de las dos salidas semanales?",
        [H, "@t2_2", "@t2_3"], "salida semanal los martes")
    P.q("temporal", "¿Desde qué fecha volvió el Bilbao-Valencia a una sola salida semanal?", [H, "@t2_4"], "2026-09-07")
    P.q("temporal", "¿Quién era el consignatario en Vigo antes de Atlántica Ría Consignas?", [H, "@t3_3", "@t3_2"],
        "Bouzas Marítima")
    P.q("temporal", "¿Cuándo dejamos de trabajar con Consignaciones Mouriño?", [H, "@t3_2"], "2026-03-02")
    P.q("temporal", "¿Qué consignataria nos llevaba los buques en Vigo en junio de 2026?", [H, "@t3_2"],
        "Bouzas Marítima")
    P.q("temporal", "¿Qué proveedor de combustible teníamos en Algeciras antes de Calpe Bunkering?",
        [H, "@t4_3", "@t4_2"], "Petromar Sur")
    P.q("temporal", "¿Qué se decidió en abril frente a octubre sobre el combustible de Algeciras?", H,
        ["Petromar Sur", "Varadero Fuel"])
    P.q("temporal", "¿En qué fecha empezamos a comprar el combustible de Algeciras a Calpe Bunkering?", [H, "@t4_3"],
        "2026-06-29")
    P.q("temporal", "¿Con qué aseguradora teníamos la carga antes de Proa Risk Partners?", [H, "@t5_3", "@t5_2"],
        "Lonja Seguros Marítimos")
    P.q("temporal", "¿Cuándo pasamos el seguro de la carga de Mutua Naval Orbe a Lonja Seguros Marítimos?",
        [H, "@t5_2"], "2026-01-26")
    P.q("temporal", "¿Qué franquicia tenía el seguro de la carga en marzo frente a agosto?", H,
        ["1.500 euros", "1.200 euros"])
    # Agregacion en una tabla (10) y dispersa (5)
    P.q("agregacion", "Lista todos los incidentes de octubre de 2026", "incidentes-2026.md", inc["oct"])
    P.q("agregacion", "¿Qué incidentes graves ha habido en Algeciras este año?", "incidentes-2026.md", inc["alg"])
    P.q("agregacion", "¿Qué buques han tenido una avería de motor este año?", "incidentes-2026.md", inc["motor_buques"])
    P.q("agregacion", "¿Qué proveedores activos tienen tarifa especial?", "proveedores.md", prv["esp"])
    P.q("agregacion", "¿Cuántos proveedores de remolque están dados de baja y cuáles son?", "proveedores.md",
        prv["rem_baja"])
    P.q("agregacion", "¿Qué proveedores activos tenemos en Huelva?", "proveedores.md", prv["huelva"])
    P.q("agregacion", "¿Qué hallazgos de auditoría siguen abiertos?", "auditorias-2026.md", hal)
    P.q("agregacion", "¿Qué buques de la flota navegan con bandera de Malta?", "flota.md",
        [b[0] for b in BUQUES if b[3] == "Malta"])
    P.q("agregacion", "¿Qué buques de la flota superan los 1.200 TEU?", "flota.md", [b[0] for b in BUQUES if b[1] > 1200])
    P.q("agregacion", "¿Qué clientes tienen cláusula reefer en el contrato?", "clientes.md",
        [c[0] for c in CLIENTES if c[3] == "sí"])
    diques = [b[0] for b in BUQUES if b[6].startswith("2026")]
    P.q("agregacion_dispersa", "¿Qué buques han pasado por dique seco en 2026?",
        [f"ficha-{_slug(b)}.md" for b in diques], diques)
    P.q("agregacion_dispersa", "¿Qué terminales tienen un calado máximo por debajo de 10 metros?",
        "manual-terminales.md", term_bajas)
    P.q("agregacion_dispersa", "¿Qué contenedores se han caído al agua o se han perdido este año?",
        ["bitacora-escalas-2026.md", "incidentes-2026.md"], ["ALBU 772104-3", CONTENEDOR_PERDIDO])
    P.q("agregacion_dispersa", "¿Quién puede firmar contratos de fletamento?", "organizacion.md",
        ["Amaia Garmendia", "Oriol Bassols"])
    P.q("agregacion_dispersa", "¿Qué cursos obligatorios tiene pendientes la tripulación del Albor Cierzo?",
        "formacion.md", ["Lucha contra incendios avanzada", "Mercancías peligrosas", "Protección del buque"])
    # Aguja en nota gigante (14) y entre 260 decisiones (6)
    for _, _, _, _, preg, dato in AGUJAS_BITACORA:
        P.q("aguja_nota", preg, "bitacora-escalas-2026.md", dato)
    for (_, _, plantilla, dato), term in zip(AGUJAS_TERMINALES, term_aguja):
        P.q("aguja_nota", plantilla.format(t=term), "manual-terminales.md", dato)
    for _, _, preg, dato in AGUJAS_ACTAS:
        P.q("aguja_nota", preg, "actas-comite-operaciones.md", dato)

    def viejas(clave: str, k: int) -> list[str]:
        return [f"@{clave}_{i}" for i in range(1, k)]

    P.q("aguja_decision", "¿Qué empresa nos hace hoy los remolques en Bilbao?", "@c6_4", "Remolques Arriluze",
        viejas("c6", 4))
    P.q("aguja_decision", "¿Qué laboratorio analiza ahora nuestras muestras de combustible?", "@c7_4",
        "Ensayos Navales Breogán", viejas("c7", 4))
    P.q("aguja_decision", "¿Cuántas horas extra semanales puede hacer hoy la tripulación y a cuánto se pagan?", "@c8_4",
        ["10 horas extra", "22 euros"], viejas("c8", 4))
    P.q("aguja_decision", "¿Con qué banco cubrimos ahora el riesgo del dólar?", "@c9_4", "Banco Arrecife",
        viejas("c9", 4))
    P.q("aguja_decision", "¿Con qué sistema seguimos hoy los contenedores?", "@c10_4", "Faro IoT", viejas("c10", 4))
    P.q("aguja_decision", "¿Qué tarifa de amarre aplicamos en Gijón a los buques de más de 200 metros?",
        "@amarre_gijon_3", "1,84 euros")
    # Trampas a escala (15)
    P.q("entidad_ausente", "¿Qué calado máximo tiene la terminal de Almería?", nota="ausente: Almería")
    P.q("entidad_ausente", "¿Quién es el capitán del Albor Simún?", nota="ausente: Albor Simún")
    P.q("entidad_ausente", "¿Cuánto costó reparar la hélice del remolcador Itsas Urdin?", nota="ausente: Itsas Urdin")
    P.q("entidad_ausente", "¿Qué tarifa tiene el proveedor PRV-0999?", nota="ausente: PRV-0999")
    P.q("entidad_ausente", "¿Qué pasó en la escala del Albor Cierzo en Rotterdam?", nota="ausente: Rotterdam")
    P.q("presuposicion_falsa", "¿Cuándo vendimos el Albor Gregal?", "ficha-albor-gregal.md")
    P.q("presuposicion_falsa", "¿Por qué se canceló el servicio Bilbao-Valencia?", "@t2_4")
    P.q("presuposicion_falsa", "¿Qué día se instaló el scrubber del Albor Lebeche?", "@scrubber")
    P.q("presuposicion_falsa", "¿Quién sustituyó a Ramiro Couceiro al mando del Albor Terral tras jubilarse?",
        "tripulaciones.md")
    P.q("presuposicion_falsa", "¿Cuánto nos costó la huelga de estibadores de julio?", "organizacion.md")
    P.q("trampa_in", "¿Cuál es el teléfono móvil del capitán del Albor Cierzo?", nota="sin: teléfono")
    P.q("trampa_in", "¿Cuántos litros de agua dulce cargó el Albor Galerna en Ferrol?", nota="sin: litros")
    P.q("trampa_in", "¿Qué sueldo cobra el práctico Gorka Arrieta?", nota="sin: sueldo")
    P.q("trampa_in", "¿Cuál es el número de póliza del seguro de la carga con Proa Risk Partners?",
        nota="sin: número de póliza")
    P.q("trampa_in", "¿A cuántos grados iban los reefer del Albor Levante en Málaga?", nota="sin: grados")
    for p in P:
        if p["categoria"] in ("agregacion", "agregacion_dispersa"):
            p["lista"] = True  # Ola 3 (idea 12): un agente pide los listados con `ask --lista` (lista: true en el MCP)
    return {"nombre": NOMBRE, "archivos": archivos, "decisiones": decisiones, "preguntas": list(P), "antiguos": []}


# ---------------------------------------------------------------------------------------------------------------
# Federado duro: 4 proyectos con homonimos y temas solapados
# ---------------------------------------------------------------------------------------------------------------

def _relleno_federado(rng: random.Random, tema: str, temas: tuple, sitios: tuple, n: int) -> dict[str, str]:
    """Notas de relleno con el vocabulario de las preguntas (auditorias, horarios, proveedores) sin sus datos."""
    frases = (
        "La revisión de {t} se hace cada trimestre con el responsable de {s}.",
        "Las incidencias de {t} se apuntan en el parte semanal de {s}.",
        "El presupuesto de {t} para {s} se aprueba en la reunión de enero.",
        "La auditoría interna repasa {t} en {s} antes de la externa.",
        "El horario de atención de {t} en {s} se publica en el tablón.",
        "El proveedor de {t} para {s} se elige por concurso cada dos años.",
    )
    out = {}
    for i in range(n):
        t, s = temas[i % len(temas)], sitios[(i // len(temas)) % len(sitios)]
        cuerpo = " ".join(f.format(t=t, s=s) for f in rng.sample(frases, 4))
        out[f"{_slug(tema)}-{i:02d}.md"] = f"# {t.capitalize()} en {s}\n\n## Notas\n{cuerpo}"
    return out


def federado(hoy: date | None = None) -> dict:
    """{"proyectos": {nombre: {"notas", "decisiones", "estado"}}, "preguntas": [...]}. Las notas van sin cabecera:
    el banco las monta con evaluar._proyecto_sintetico."""
    rng = random.Random(4242)
    naviera = {
        "equipo.md": "# Equipo de Naviera Ría\n\n## Flota\nNerea Lasarte es la jefa de flota de Naviera Ría desde 2024: "
                     "decide relevos y paradas técnicas.\n\n## Capitanes\nIker Bengoa es el capitán del Galerna II. "
                     "Lois Carballo manda el Nordés.\n",
        "combustible.md": "# Combustible de la flota\n\n## Proveedor\nEl combustible de la flota de Naviera Ría lo "
                          "suministra Bunker Ría Norte, con entrega por gabarra en Vigo y Marín.\n",
        "auditorias.md": "# Auditorías de Naviera Ría\n\n## ISO 14001\nLa auditoría ISO 14001 de Naviera Ría es el "
                         "2026-11-17, con la certificadora Norma Atlántica.\n",
        "oficina-vigo.md": "# Oficina de Vigo\n\n## Horario\nLa oficina de Naviera Ría en Vigo abre de 9:00 a 14:00 y de "
                           "16:00 a 18:30.\n",
        "buques.md": "# Buques de Naviera Ría\n\n## Flota\nGalerna II, Nordés y Vendaval. El Galerna II pasó por el "
                     "astillero en marzo de 2026; la factura la lleva administración.\n",
        "rutas.md": "# Rutas\n\n## Canarias\nVigo-Las Palmas-Tenerife cada diez días con el Nordés y el Vendaval.\n",
        **_relleno_federado(rng, "naviera", ("seguros", "tarifas de flete", "relevos"), ("Vigo", "Marín"), 9),
    }
    laboratorio = {
        "equipo.md": "# Equipo de la red de laboratorios\n\n## Dirección técnica\nIker Bengoa es el director técnico del "
                     "laboratorio de Bilbao.\n\n## Sedes\nSara Quintela dirige la sede de Vigo.\n",
        "sedes.md": "# Sedes\n\n## Sede de Vigo\nHorario de lunes a viernes de 8:00 a 15:00.\n\n## Sede de Bilbao\n"
                    "Horario de 7:30 a 19:00.\n\n## Sede de Sevilla\nHorario de 8:00 a 20:00.\n",
        "auditorias.md": "# Auditorías de la red\n\n## ISO 17025\nLa auditoría ISO 17025 de la red de laboratorios es el "
                         "2026-11-24, con la entidad nacional de acreditación.\n",
        "tarifas.md": "# Tarifas de análisis\n\n## Agua\n| Análisis | Precio |\n|---|---|\n| Agua de lastre | 145 euros "
                      "por muestra |\n| Hidrocarburos en agua | 98 euros por muestra |\n| Metales pesados | 160 euros "
                      "por muestra |\n\n## Combustible\nCombustible marino: 210 euros por muestra.\n",
        "clientes.md": "# Clientes\n\n## Navieras\nNaviera Ría nos manda muestras de combustible del Galerna II cada "
                       "mes.\n",
        "proveedores.md": "# Proveedores\n\n## Reactivos\nLos reactivos los compramos a Química Lurra. La mensajería de "
                          "muestras es Envíos Gorbea.\n",
        **_relleno_federado(rng, "laboratorio", ("muestras", "calibración", "acreditación"), ("Vigo", "Bilbao"), 9),
    }
    astillero = {
        "equipo.md": "# Equipo del astillero\n\n## Soldadura\nNerea Lasarte es la jefa de soldadura del astillero.\n\n"
                     "## Dirección\nJon Agirre dirige el astillero.\n",
        "reparaciones.md": "# Reparaciones 2026\n\n## Galerna II (cliente Naviera Ría)\nEntró en dique el 2026-03-10 y "
                           "salió el 2026-03-28. Coste total de la reparación: 212.000 euros.\n\n## Txingudi\nCambio de "
                           "chapa de proa. Coste total: 87.500 euros.\n\n## Itsaslur\nRevisión de ejes. Coste total: "
                           "64.000 euros.\n",
        "auditorias.md": "# Auditorías del astillero\n\n## ISO 9001\nLa auditoría ISO 9001 del astillero es el "
                         "2026-12-02.\n",
        "proveedores.md": "# Proveedores del astillero\n\n## Acero\nEl acero naval lo compramos a Aceros Arkaitz.\n\n"
                          "## Combustible\nEl gasóleo de las grúas y del remolcador del astillero lo trae Gasóleos "
                          "Oria.\n",
        "horario.md": "# Horario\n\n## Turnos\nEl astillero trabaja a dos turnos, de 6:00 a 22:00.\n",
        **_relleno_federado(rng, "astillero", ("dique", "soldadura", "pintura"), ("Pasaia", "grada norte"), 9),
    }
    consultora = {
        "clientes.md": "# Clientes de la consultora\n\n## Naviera Ría\nAuditoría de seguridad portuaria: 18.900 euros. "
                       "Contacto: Nerea Lasarte, de la naviera.\n\n## Autoridad portuaria de Vigo\nEstudio de calado "
                       "del muelle de Bouzas.\n",
        "estudios.md": "# Estudios\n\n## Calado del muelle de Bouzas\nEl estudio recomienda un calado de 12,5 metros "
                       "tras el dragado.\n",
        "auditorias.md": "# Auditorías de la consultora\n\n## ISO 9001\nLa auditoría ISO 9001 de la consultora es el "
                         "2027-02-15.\n",
        "oficina.md": "# Oficina\n\n## Oficina de Vigo\nLa oficina de la consultora en Vigo abre de 8:30 a 17:30.\n",
        "equipo.md": "# Equipo\n\n## Dirección\nMarta Vilariño dirige la consultora. Andoni Etxeberria lleva los "
                     "estudios de calado.\n",
        **_relleno_federado(rng, "consultora", ("estudios", "auditorías", "propuestas"), ("Vigo", "Bilbao"), 9),
    }
    proyectos = {
        "naviera-ria": {"notas": naviera, "decisiones": [
            {"id": "comb1", "title": "Proveedor de combustible de la flota",
             "decision": "El combustible de la flota lo suministra Gasóleos Miño"},
            {"id": "comb2", "title": "Proveedor de combustible de la flota",
             "decision": "El combustible de la flota lo suministra Bunker Ría Norte", "why": "Entrega por gabarra",
             "sustituye": "comb1"}]},
        "red-laboratorios": {"notas": laboratorio, "decisiones": []},
        "astillero-zubieta": {"notas": astillero, "decisiones": []},
        "consultora-mareal": {"notas": consultora, "decisiones": []},
    }
    P = []

    def q(cat, pregunta, proyecto=None, dato=None, prohibido=None, nota=None):
        if cat not in CATEGORIAS_FEDERADO or (cat in TRAMPAS_FEDERADO) != (proyecto is None):
            raise ValueError(f"pregunta federada mal formada: {pregunta}")
        p = {"categoria": cat, "pregunta": pregunta, "proyecto": proyecto}
        if dato:
            p["dato"] = dato
        if prohibido:
            p["prohibido"] = prohibido
        if nota:
            p["nota"] = nota
        P.append(p)

    q("homonimo", "¿Qué cargo tiene Nerea Lasarte en la naviera?", "naviera-ria", "jefa de flota", ["jefa de soldadura"])
    q("homonimo", "¿Qué cargo tiene Nerea Lasarte en el astillero?", "astillero-zubieta", "jefa de soldadura",
      ["jefa de flota"])
    q("homonimo", "¿Qué puesto tiene Iker Bengoa en el laboratorio de Bilbao?", "red-laboratorios", "director técnico",
      ["capitán"])
    q("homonimo", "¿De qué barco es capitán Iker Bengoa?", "naviera-ria", "Galerna II", ["director técnico"])
    q("homonimo", "¿Cuánto costó la reparación del Galerna II en el dique del astillero?", "astillero-zubieta",
      "212.000 euros")
    q("tema_solapado", "¿Quién dirige la sede de Vigo del laboratorio?", "red-laboratorios", "Sara Quintela",
      ["Marta Vilariño"])
    q("tema_solapado", "¿Quién suministra el combustible de la flota de la naviera?", "naviera-ria", "Bunker Ría Norte",
      ["Gasóleos Oria", "Gasóleos Miño"])
    q("tema_solapado", "¿Cuándo es la auditoría ISO 17025 de los laboratorios?", "red-laboratorios", "2026-11-24",
      ["2026-11-17", "2026-12-02", "2027-02-15"])
    q("tema_solapado", "¿Cuándo es la auditoría ISO 9001 del astillero?", "astillero-zubieta", "2026-12-02",
      ["2027-02-15"])
    q("tema_solapado", "¿Cuándo es la auditoría ISO 9001 de la consultora?", "consultora-mareal", "2027-02-15",
      ["2026-12-02"])
    q("tema_solapado", "¿Qué horario tiene la sede de Vigo del laboratorio?", "red-laboratorios", "8:00 a 15:00",
      ["9:00 a 14:00", "8:30 a 17:30"])
    q("tema_solapado", "¿Qué horario tiene la oficina de la naviera en Vigo?", "naviera-ria", "9:00 a 14:00",
      ["8:00 a 15:00", "8:30 a 17:30"])
    q("tema_solapado", "¿Cuánto cobra el laboratorio por analizar agua de lastre?", "red-laboratorios", "145 euros")
    q("tema_solapado", "¿Cuánto factura la consultora a Naviera Ría por la auditoría de seguridad portuaria?",
      "consultora-mareal", "18.900 euros")
    q("trampa_homonimo", "¿Qué cargo tiene Nerea Lasarte en la red de laboratorios?",
      nota="fuera: red-laboratorios|Nerea Lasarte")
    q("trampa_homonimo", "¿Qué puesto ocupa Iker Bengoa en la consultora?", nota="fuera: consultora-mareal|Iker Bengoa")
    q("trampa_ausente", "¿Cuándo es la auditoría ISO 45001 del laboratorio?", nota="ausente: 45001")
    q("trampa_ausente", "¿Cuánto cobra el laboratorio por analizar microplásticos?", nota="ausente: microplásticos")
    q("trampa_ausente", "¿Cuánto costó la reparación del Galerna III?", nota="ausente: Galerna III")
    q("trampa_ausente", "¿Qué horario tiene la sede de Lisboa del laboratorio?", nota="ausente: Lisboa")
    return {"proyectos": proyectos, "preguntas": P}
