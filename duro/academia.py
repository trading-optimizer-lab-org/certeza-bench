"""Corpus academia del benchmark duro v2 (`python evaluar.py --duro`).

Grupo Lurralde (inventado): geografia rural y derecho agrario. Lleva una tesis doctoral, un proyecto financiado,
articulos y un convenio legal. Formato de cada corpus y de las preguntas: duro/comun.py.
"""
from __future__ import annotations

import random
from datetime import date, timedelta

from duro.comun import Preguntas, eur, nota

AGENTS = """# Grupo Lurralde · reglas del grupo

Grupo de investigacion en geografia rural y derecho agrario. Llevamos la tesis doctoral de Ainhoa Gorriti, el proyecto
PID-2025-1180, los articulos del grupo y el convenio con la Mancomunidad de Zelaieta.

## Reglas
- Un borrador de convenio no se firma nunca: solo vale la version aprobada en comite.
- Las citas llevan DOI siempre que exista. El listado completo esta en memoria/documentos/citas.csv.
- Las fechas de deposito y de defensa se confirman por escrito con la secretaria de la facultad.
- Los importes se escriben en euros, con punto de miles y coma decimal (1.234,56 EUR).
- Las actas de comite se guardan en memoria/documentos/ con la fecha en el nombre.
- Las entrevistas se identifican con codigos de participante. Ningun nombre real va a las notas.
"""


def _estado(hoy: date) -> str:
    return f"""# Grupo Lurralde · estado

Ultima revision: {hoy.isoformat()}.

## En curso
- Tesis de Ainhoa Gorriti: deposito previsto el 2027-07-09, segun la decision vigente de deposito. El tribunal
  propuesto no cambia.
- Articulo principal: revista objetivo Iberian Land Governance Review, con respuesta en un plazo maximo de 90 dias.
- Convenio con la Mancomunidad de Zelaieta: version aprobada, aportacion anual de 38.250 EUR durante 36 meses.
  Ver [[convenio-aprobado]].
- Proyecto PID-2025-1180 en su anualidad 2. Presupuesto detallado en [[presupuesto-pid-1180]].
- Pendiente de decidir: si la memoria cientifica del PID-2025-1181 se entrega en papel o solo por la sede electronica.

## Siguiente
- 2027-01-15: informe de seguimiento de la tesis para el tutor, Xabier Olaizola.
- 2027-09-30: hito H7 del PID-2025-1180.
"""


LECCIONES = """# Grupo Lurralde · lecciones activas

Tope 3 KB. Una linea por correccion con fecha y motivo.
- 2026-11-18: Un borrador de convenio se cito como si fuera la version firmada. Motivo: los borradores viejos siguen en
  la carpeta de notas. Solo vale la version aprobada.
- 2026-11-25: La fecha de deposito cambio dos veces en el chat y no en el calendario. Motivo: cada cambio se apunta como
  decision nueva, con su sustituida.
- 2026-12-02: Dos investigadoras con el mismo nombre de pila se mezclaron en el directorio. Motivo: citar siempre los
  dos apellidos completos.
- 2026-12-05: Una revista de nombre casi igual se tomo por la objetivo. Motivo: comprobar el nombre completo antes de
  enviar nada.
"""

FRASES_TESIS = [
    "En este apartado la comision academica revisa el criterio del programa. La referencia es el punto {n} de las normas de la facultad, en su version {p}.",
    "La comision pide que cada apartado tenga una frase de cierre y que los numeros se escriban con cifras cuando superen el diez.",
    "Las figuras llevan titulo debajo y fuente indicada, y se numeran dentro de cada capitulo, como en el capitulo {p}.",
    "Si una parte del texto ya se publico, se indica en nota al pie con el DOI del articulo y la pagina {n}.",
    "El tutor revisa este punto en la sesion de seguimiento y deja constancia en el acta de la reunion {p}.",
    "La version de entrega se genera en PDF/A y se comprueba con el verificador de la biblioteca antes de subirla.",
]
FRASES_PROYECTO = [
    "El paquete de trabajo se mide con {n} entregables internos y una revision del equipo en el mes {p} de la anualidad.",
    "La metodologia combina entrevistas, cartografia y lectura de expedientes, con los criterios fijados en el apartado {n}.",
    "Los riesgos se registran en la hoja de control, con su responsable y una medida de mitigacion revisada cada {p} semanas.",
    "La difusion prevista incluye jornadas y un informe tecnico, sin cambios de alcance respecto a la memoria aprobada en {n}.",
    "Los datos del paquete se guardan con codigos de sesion y se archivan segun el plan de gestion de datos, punto {p}.",
]
FRASES_CONVENIO = [
    "Las partes acuerdan lo dispuesto en la clausula {n} y lo revisan en la comision mixta prevista en el anexo {p}.",
    "La comision mixta se reune al menos una vez al semestre y levanta acta de cada sesion con las decisiones tomadas.",
    "Cualquier modificacion requiere adenda firmada por ambas partes, con el visto bueno de la asesoria juridica del grupo.",
    "Los datos intercambiados se usan solo para las finalidades del convenio y se tratan segun la normativa vigente.",
    "La clausula {n} remite al calendario de aportaciones del anexo {p}, sin cambios respecto a la version aprobada.",
]
FRASES_ETICA = [
    "El protocolo se aplica a todas las entrevistas del apartado {n} y a las sesiones de grupo previstas en la fase {p}.",
    "Cada participante firma el consentimiento antes de la entrevista y puede retirarse en cualquier momento sin justificarlo.",
    "La anonimizacion sustituye nombres, parajes y cargos por codigos, segun la lista de correspondencias del punto {n}.",
    "El acceso al material se limita al equipo del proyecto, que firma el compromiso de confidencialidad de la version {p}.",
    "Las incidencias se comunican al comite de etica en un plazo de siete dias desde que se conocen.",
]


def _relleno(rng: random.Random, temas: list[str], frases: list[str]) -> str:
    """Secciones de relleno: la misma estructura en todas, con valores distintos. No llevan ningun dato de las preguntas."""
    partes = []
    for tema in temas:
        cuerpo = " ".join(rng.choice(frases).format(n=rng.randint(3, 480), p=rng.randint(2, 19)) for _ in range(4))
        partes.append(f"## {tema}\n\n{cuerpo}\n")
    return "\n".join(partes)


def _norma_tesis(rng: random.Random) -> str:
    temas = ["Formato de la portada", "Margenes e interlineado", "Tipografia del cuerpo", "Numeracion de capitulos",
             "Figuras y tablas", "Citas en el texto", "Bibliografia", "Anexos", "Indice y paginacion",
             "Revision del tutor"]
    return ("# Normas de la tesis doctoral\n\nEstas normas aplican a la tesis de Ainhoa Gorriti sobre gestion de pastos "
            "comunales. Las revisa la comision academica del programa de doctorado en derecho agrario y geografia rural.\n\n"
            + _relleno(rng, temas, FRASES_TESIS)
            + "\n## Extension maxima del cuerpo\n\nEl cuerpo de la tesis, desde la introduccion hasta las conclusiones, "
            "no supera las 340 paginas. La comision puede dar una prorroga solo con informe favorable del tutor. Los anexos "
            "no cuentan para ese limite.\n\n## Resumen en ingles\n\nEl resumen en ingles tiene una extension minima de 2 "
            "paginas y repite las palabras clave en el mismo orden que en el resumen en euskera.\n")


def _memoria_cientifica(rng: random.Random) -> str:
    temas = ["Objetivos del proyecto", "Paquete de trabajo 1", "Paquete de trabajo 2", "Paquete de trabajo 3",
             "Paquete de trabajo 4", "Paquete de trabajo 5", "Equipo de investigacion", "Metodologia",
             "Gestion de datos", "Riesgos y mitigacion"]
    return ("# Memoria cientifica del proyecto PID-2025-1180\n\nGobernanza de pastos comunales en tres comarcas. "
            "Investigadora principal: Maialen Etxarri Mendia. La memoria recoge lo entregado en la anualidad 1 y lo "
            "previsto para la anualidad 2.\n\n" + _relleno(rng, temas, FRASES_PROYECTO)
            + "\n## Hitos de la anualidad 2\n\nH6: entrega de la base de datos de pastos, el 2027-06-30. H7: borrador del "
            "informe de gobernanza, el 2027-09-30. H8: cierre de la anualidad y rendicion de cuentas, el 2027-12-15.\n")


def _convenio_aprobado(rng: random.Random) -> str:
    temas = ["Clausula 1. Partes", "Clausula 2. Objeto", "Clausula 3. Obligaciones del grupo",
             "Clausula 4. Obligaciones de la Mancomunidad", "Clausula 5. Comision mixta", "Clausula 6. Propiedad de los datos",
             "Clausula 7. Confidencialidad", "Clausula 8. Publicaciones", "Clausula 9. Resolucion de conflictos"]
    return ("# Convenio marco de colaboracion · version aprobada en comite\n\nConvenio entre el Grupo Lurralde y la "
            "Mancomunidad de Zelaieta para el estudio de la gobernanza de pastos comunales. Codigo de registro LUR-CV-07. "
            "Texto aprobado en el comite del grupo y vigente desde su firma.\n\n" + _relleno(rng, temas, FRASES_CONVENIO)
            + "\n## Clausula 10. Aportacion economica\n\nLa Mancomunidad aporta 38.250 EUR al ano, pagaderos en dos plazos "
            "de 19.125 EUR. La cuantia se revisa solo por adenda firmada.\n\n## Clausula 11. Vigencia\n\nEl convenio dura "
            "36 meses desde la fecha de firma. Puede prorrogarse por escrito antes de su vencimiento.\n\n## Clausula 12. "
            "Retrasos en el pago\n\nSi la Mancomunidad retrasa un pago mas de 30 dias, el importe pendiente devenga un "
            "recargo del 1,8 % mensual hasta su abono completo.\n")


def _protocolo_etico(rng: random.Random) -> str:
    temas = ["Objeto del protocolo", "Consentimiento informado", "Participantes", "Anonimizacion",
             "Almacenamiento", "Acceso al material", "Incidencias", "Comite de etica", "Revision anual"]
    return ("# Protocolo etico de las entrevistas y sesiones de grupo\n\nProtocolo del proyecto PID-2025-1180 y de la tesis "
            "de Ainhoa Gorriti. Lo aprueba el comite de etica de la universidad antes de cada fase de campo.\n\n"
            + _relleno(rng, temas, FRASES_ETICA)
            + "\n## Conservacion de las grabaciones\n\nLas grabaciones se guardan cifradas en el servidor del grupo y se "
            "destruyen 9 anos despues de la ultima publicacion que las use. Las transcripciones anonimas se conservan "
            "sin limite de tiempo.\n")

TRIBUNAL = ("presidencia Pello Aranburu Sarasola, secretaria Garazi Lekuona Ibarra, vocal Teresa Quintana Brea")


def _decisiones() -> list[dict]:
    return [
        {"id": "rev1", "title": "Revista del articulo principal (primera propuesta)",
         "decision": "Enviar el articulo principal a los Cuadernos Ekialde de Geografia Rural, con respuesta en un plazo maximo de 90 dias",
         "why": "Era la revista habitual del grupo desde 2019"},
        {"id": "rev2", "title": "Revista del articulo principal (revision 1)",
         "decision": "Enviar el articulo principal a los Anales Mendebal de Estudios Territoriales, con respuesta en un plazo maximo de 90 dias",
         "why": "Los Cuadernos Ekialde tardan mas de seis meses en responder", "sustituye": "rev1"},
        {"id": "rev3", "title": "Revista del articulo principal (revision 2)",
         "decision": "Enviar el articulo principal al Journal of Rural Tenure Studies, con respuesta en un plazo maximo de 90 dias",
         "why": "Los Anales Mendebal no estan en el listado Q1 del grupo", "sustituye": "rev2"},
        {"id": "rev4", "title": "Revista del articulo principal vigente",
         "decision": "Enviar el articulo principal a la Iberian Land Governance Review, con respuesta en un plazo maximo de 90 dias",
         "why": "Mejor cuartil; el plazo de 90 dias se mantiene", "sustituye": "rev3"},
        {"id": "dep1", "title": "Fecha de deposito de la tesis",
         "decision": f"Depositar la tesis el 2027-02-26; tribunal propuesto: {TRIBUNAL}",
         "why": "Calendario inicial de la beca"},
        {"id": "dep2", "title": "Fecha de deposito de la tesis (revision 1)",
         "decision": f"Depositar la tesis el 2027-04-16; se mantiene el tribunal propuesto: {TRIBUNAL}",
         "why": "La beca se amplia tres meses", "sustituye": "dep1"},
        {"id": "dep3", "title": "Fecha de deposito de la tesis (revision 2)",
         "decision": f"Depositar la tesis el 2027-05-28; se mantiene el tribunal propuesto: {TRIBUNAL}",
         "why": "Falta el informe de la segunda lectora", "sustituye": "dep2"},
        {"id": "dep4", "title": "Fecha de deposito de la tesis vigente",
         "decision": f"Depositar la tesis el 2027-07-09; se mantiene el tribunal propuesto: {TRIBUNAL}",
         "why": "La estancia de investigacion se alarga tres meses", "sustituye": "dep3"},
        {"id": "res1", "title": "Extension del resumen de la tesis",
         "decision": "El resumen de la tesis tiene 250 palabras como maximo"},
        {"id": "res2", "title": "Extension del resumen de la tesis vigente",
         "decision": "El resumen de la tesis tiene 180 palabras como maximo",
         "why": "Asi lo piden las normas de la facultad", "sustituye": "res1"},
        {"id": "soria", "title": "Trabajo de campo en Soria",
         "decision": "Se descarta el trabajo de campo en Soria. Las entrevistas se hacen en Navarra y en el valle de Urbeltza",
         "why": "El ayuntamiento no firmo la autorizacion"},
        {"id": "cap6", "title": "Capitulo 6 de la tesis",
         "decision": "Se elimina el capitulo 6 de la tesis, sobre fiscalidad de los pastos. Su contenido pasa a un anexo digital",
         "why": "Repetia el capitulo 4"},
        {"id": "trad", "title": "Traduccion del convenio",
         "decision": "Se descarta traducir el convenio al ingles. Solo existe la version en euskera y castellano",
         "why": "La Mancomunidad no lo pidio"},
        {"id": "seminario-2026", "title": "Seminario de otono 2026",
         "decision": "Se cancela el seminario de otono de 2026 por falta de ponentes",
         "why": "Coincidia con el congreso de octubre"},
        {"id": "sem", "title": "Seminario de doctorandos",
         "decision": "El seminario de doctorandos se hace los jueves a las 12:30, excepto festivos; si cae en festivo, pasa al viernes"},
        {"id": "citas", "title": "Formato de citas",
         "decision": "Todas las citas llevan DOI cuando exista. El listado completo se guarda en memoria/documentos/citas.csv",
         "why": "Lo pidio la editorial del libro colectivo"},
        {"id": "embargo", "title": "Embargo de la tesis",
         "decision": "La tesis queda en embargo dos anos desde el deposito, salvo peticion expresa del tribunal",
         "why": "Dos articulos siguen en revision"},
        {"id": "cuartil", "title": "Cuartil minimo del articulo",
         "decision": "El articulo principal va a una revista Q1 o Q2 del listado del grupo",
         "why": "Requisito del tramo de investigacion"},
        {"id": "conv-firma", "title": "Firma del convenio",
         "decision": "El convenio con la Mancomunidad lo firma la directora del grupo, Maialen Etxarri Mendia, tras el comite"},
        {"id": "pid-1181", "title": "Investigador principal del PID-2025-1181",
         "decision": "El PID-2025-1181 lo dirige Xabier Olaizola Garmendia"},
        {"id": "actas", "title": "Archivo de actas",
         "decision": "Las actas de comite se guardan en memoria/documentos/ con la fecha en el nombre"},
        {"id": "datos", "title": "Tratamiento de datos de entrevistas",
         "decision": "Las entrevistas se identifican con codigos de participante; la lista de correspondencias la guarda solo la investigadora principal"},
    ]

REVISTAS = [
    ("Revista Ibaia de Geografia Rural", "Q2", "120 dias", "0", "castellano y euskera"),
    ("Revista Ibaia de Geografia Rural Aplicada", "Q3", "210 dias", "300", "castellano e ingles"),
    ("Boletin Oihan de Derecho Agrario", "Q2", "95 dias", "0", "castellano"),
    ("Revista Hegoalde de Estudios Rurales", "Q1", "150 dias", "1.200", "ingles"),
    ("Anuario Mendialdea de Historia Agraria", "Q4", "60 dias", "0", "castellano"),
    ("Lurralde Papers in Land Studies", "Q1", "175 dias", "1.450", "ingles"),
    ("Cuadernos de Derecho Rural Harrimendi", "Q3", "80 dias", "250", "castellano"),
    ("Estudios Sagarzabal de Gobernanza Territorial", "Q2", "110 dias", "0", "castellano"),
    ("Land Tenure Notes Belaskoa", "Q1", "230 dias", "980", "ingles"),
    ("Revista Gorbeialde de Geografia Humana", "Q3", "65 dias", "0", "castellano"),
    ("Journal of Commons and Pastures", "Q2", "140 dias", "600", "ingles"),
    ("Cuadernos Elorregi de Politica Agraria", "Q4", "45 dias", "0", "castellano"),
    ("Revista Lurbaltza de Economia Rural", "Q2", "160 dias", "150", "castellano"),
    ("Agrarian Law Review Atlantica", "Q1", "260 dias", "1.800", "ingles"),
    ("Boletin de Geografia Agraria Iparralde", "Q3", "88 dias", "0", "castellano"),
    ("Anales Ametza de Estudios Territoriales", "Q4", "52 dias", "0", "castellano"),
]

PARTIDAS = [
    ("Personal investigador (contrato predoctoral)", 24300, 25100),
    ("Personal tecnico de campo", 6200, 6450),
    ("Viajes y estancias", 3150, 4875),
    ("Trabajo de campo en Navarra", 2480, 2960),
    ("Transcripcion de entrevistas", 1320, 1180),
    ("Material fungible", 610, 540),
    ("Programas y licencias de analisis", 980, 980),
    ("Traduccion de resumenes", 0, 760),
    ("Publicacion en acceso abierto", 0, 1800),
    ("Congresos", 1450, 1210),
    ("Cartografia y SIG", 2300, 1640),
    ("Gastos de gestion", 1340, 1310),
    ("Equipamiento informatico", 900, 0),
    ("Formacion de la investigadora", 420, 380),
    ("Difusion y jornadas", 0, 1050),
    ("Costes indirectos", 3080, 3145),
]
PRESUPUESTO_TOTAL = sum(a1 + a2 for _, a1, a2 in PARTIDAS)

EQUIPO = [
    ("Maialen Etxarri Mendia", "catedratica, investigadora principal del PID-2025-1180", "1.01", "derecho agrario"),
    ("Xabier Olaizola Garmendia", "catedratico, tutor de la tesis, IP del PID-2025-1181", "1.02", "geografia rural"),
    ("Ainhoa Gorriti", "doctoranda", "1.15", "gobernanza de pastos comunales"),
    ("Nerea Lasa Ugarte", "investigadora postdoctoral", "2.14", "catastro y registros"),
    ("Nerea Lasa Urkiola", "profesora titular", "3.07", "geografia rural"),
    ("Garazi Lekuona Ibarra", "profesora titular", "3.11", "derecho de sucesiones rustico"),
    ("Iker Mendizabal Sarasua", "tecnico de campo", "sede de Navarra", "encuestas y cartografia"),
    ("Iker Mendiola Arrieta", "colaborador externo", "sin despacho", "derecho registral"),
    ("Irati Zubeldia Aizpuru", "becaria predoctoral", "1.18", "cartografia y SIG"),
    ("Jon Arbelaitz Goikoetxea", "investigador postdoctoral", "2.09", "politica agraria"),
    ("Teresa Quintana Brea", "profesora externa", "sin despacho", "derecho agrario comparado"),
    ("Pello Aranburu Sarasola", "profesor externo", "sin despacho", "historia agraria"),
    ("Garazi Ugalde Gorrotxategi", "tecnica de gestion del grupo", "1.21", "administracion de proyectos"),
]

CALENDARIO = [
    ("Congreso de Geografia Agraria", "14 y 15 de octubre de 2027", "Harrimendi"),
    ("Jornadas de Derecho Agrario", "18 y 19 de noviembre de 2027", "Belaskoa"),
    ("Entrega del informe de seguimiento de la tesis", "2027-01-15", "secretaria de la facultad"),
    ("Hito H6 del PID-2025-1180", "2027-06-30", "entrega telematica"),
    ("Hito H7 del PID-2025-1180", "2027-09-30", "entrega telematica"),
    ("Cierre de la anualidad 2 del PID-2025-1180", "2027-12-15", "rendicion de cuentas"),
]

AUTORES_CITA = ["Ainhoa Gorriti", "Nerea Lasa Ugarte", "Nerea Lasa Urkiola", "Iker Mendizabal", "Maialen Etxarri",
                "Xabier Olaizola", "Irati Zubeldia", "Jon Arbelaitz"]
REVISTAS_CITA = ["Revista Ibaia de Geografia Rural", "Boletin Oihan de Derecho Agrario",
                 "Revista Hegoalde de Estudios Rurales", "Anuario Mendialdea de Historia Agraria"]
TEMAS_CITA = ["derechos de uso en pastos comunales", "concentracion parcelaria y conflictos",
              "gobernanza de montes vecinales", "arrendamiento rustico", "mercado de tierras en zonas despobladas",
              "participacion vecinal en el catastro"]
COMARCAS_CITA = ["Lurbaltza", "Gorbeialde", "Harrimendi", "Belaskoa", "Sagarzabal", "Elorregi"]


def _revistas() -> str:
    filas = "\n".join(f"| {r} | {c} | {p} | {apc} | {idi} |" for r, c, p, apc, idi in REVISTAS)
    return ("# Revistas candidatas para los articulos del grupo\n\n"
            "Cuartil segun el ranking del grupo, revisado en octubre. El plazo es la primera respuesta del editor. El coste "
            "APC es lo que cobra la revista por publicar en acceso abierto.\n\n"
            "| Revista | Cuartil | Primera respuesta | Coste APC (EUR) | Idiomas |\n|---|---|---|---|---|\n" + filas + "\n\n"
            "## Criterios de seleccion\n\nPara el articulo principal solo se consideran revistas Q1 o Q2. Las Q3 y Q4 "
            "sirven para resenas y articulos cortos.\n")


def _presupuesto() -> str:
    filas = "\n".join(f"| {n} | {eur(a1)} | {eur(a2)} | {eur(a1 + a2)} |" for n, a1, a2 in PARTIDAS)
    total1 = sum(a1 for _, a1, _ in PARTIDAS)
    total2 = sum(a2 for _, _, a2 in PARTIDAS)
    return ("# Presupuesto del PID-2025-1180\n\nImportes en euros, aprobados por la agencia en la resolucion de concesion. "
            "La anualidad 1 se cerro en junio de 2026.\n\n"
            "| Partida | Anualidad 1 | Anualidad 2 | Total |\n|---|---|---|---|\n" + filas
            + f"\n| Total | {eur(total1)} | {eur(total2)} | {eur(total1 + total2)} |\n\n"
            "## Notas\n\nLos costes indirectos se calculan sobre el resto de partidas. Cualquier cambio de partida requiere "
            "comunicacion previa a la agencia.\n")


def _proyectos() -> str:
    return ("# Proyectos financiados del grupo\n\n| Codigo | Titulo | IP | Periodo | Importe total (EUR) |\n"
            "|---|---|---|---|---|\n"
            f"| PID-2025-1180 | Gobernanza de pastos comunales | Maialen Etxarri Mendia | 2025-2028 | {eur(PRESUPUESTO_TOTAL)} |\n"
            "| PID-2025-1181 | Reparto de tierras tras la concentracion parcelaria | Xabier Olaizola Garmendia "
            "| 2025-2028 | 148.600,00 |\n\n"
            "## Pendiente\n\nSi la memoria cientifica del PID-2025-1181 se entrega en papel o solo por la sede electronica.\n")


def _equipo() -> str:
    filas = "\n".join(f"| {n} | {f} | {d} | {l} |" for n, f, d, l in EQUIPO)
    return ("# Equipo del grupo Lurralde\n\nPersonas con acceso al servidor del grupo y a las actas de comite. Los codigos "
            "de despacho son los del edificio de ciencias sociales.\n\n"
            "| Nombre | Figura | Despacho | Linea |\n|---|---|---|---|\n" + filas + "\n")


def _calendario() -> str:
    filas = "\n".join(f"| {e} | {f} | {l} |" for e, f, l in CALENDARIO)
    return ("# Calendario del grupo, 2027\n\n| Evento | Fecha | Lugar |\n|---|---|---|\n" + filas + "\n")


def _citas(rng: random.Random) -> str:
    lineas = ["codigo,autor,anio,revista,titulo,doi"]
    for i in range(1, 45):
        lineas.append(",".join([f"CIT-{i:03d}", rng.choice(AUTORES_CITA), str(rng.randint(2019, 2026)),
                                rng.choice(REVISTAS_CITA),
                                f"Estudio {i:02d} sobre {rng.choice(TEMAS_CITA)} en {rng.choice(COMARCAS_CITA)}",
                                f"10.5555/lurr.2026.{i:03d}"]))
    return "\n".join(lineas) + "\n"

TUTORIA_TESIS = """# Tutoria de la tesis

El tutor de la tesis de Ainhoa Gorriti es Xabier Olaizola Garmendia. Su despacho y su linea de trabajo estan en [[equipo]].

Las sesiones de seguimiento son los martes, salvo agosto. En agosto se pasan a la primera semana de septiembre.

El acta de cada sesion se guarda en memoria/documentos/ con la fecha en el nombre.
"""

INDICE_TESIS = """# Indice de la tesis

1. Introduccion
2. Marco juridico de los pastos comunales
3. Metodologia y fuentes
4. Gobernanza de pastos en tres valles
5. Derechos de uso y conflictos
6. Fiscalidad de los pastos (suprimido: su contenido pasa a anexo digital, ver {{dec:cap6}})
7. Conclusiones

La fecha de deposito vigente es la de {{dec:dep4}}.
"""

ESTANCIA = """# Estancia de investigacion

Ainhoa Gorriti hace una estancia de investigacion en la universidad de Hego-Ibar. La estancia se alarga tres meses por la beca y termina con el informe del tutor.
"""

FICHA_PID_1181 = """# Ficha del PID-2025-1181

Proyecto de reparto de tierras tras la concentracion parcelaria. Investigador principal: Xabier Olaizola Garmendia. La memoria de la anualidad 1 esta entregada. Pendiente: la version en papel de la memoria cientifica, ver estado.
"""

ARTICULO = """# Articulo principal

El articulo trata la gobernanza de pastos comunales en tres comarcas. Esta en fase de borrador de los autores. La revista objetivo sale de las decisiones vigentes del grupo, no de esta nota.
"""

ENTREVISTAS_NAVARRA = """# Entrevistas en Navarra

Hay 31 entrevistas previstas en Navarra, con los codigos PN-01 a PN-31. La lista de correspondencias la guarda solo la investigadora principal.

Del 15 de julio al 31 de agosto no se hacen entrevistas. El registro se cierra y se retoma en septiembre.

Ya no se usa el cuaderno de campo en papel. Desde el 2026-09-01 las notas de campo se registran en la app Lakua, con el codigo del participante y la fecha.
"""

BORRADOR_CONVENIO_V2 = """# Borrador de convenio, version 2 (descartado)

Borrador anterior al convenio aprobado. No se firmo.

## Clausula 10. Aportacion economica

La Mancomunidad aporta 41.800 EUR al ano, en tres plazos.

## Clausula 11. Vigencia

El convenio dura 24 meses desde la firma, sin prorroga automatica.

## Clausula 12. Auditoria de cuentas

Las cuentas del convenio las audita Auditores Ibarrondo cada ano natural.
"""

PLAN_CAMPO_SORIA = """# Plan de trabajo de campo 2025-2026 (version de primavera)

Plan anterior a la decision de descartar Soria. Se conserva como referencia.

## Fase 1: Soria

Hasta 24 entrevistas con productores de la sierra, en abril de 2026, con dos desplazamientos de cinco dias.

## Fase 2: Navarra

Entrevistas en las comarcas del valle de Urbeltza, con el protocolo etico vigente en ese momento.
"""

CALENDARIO_V1 = """# Calendario 2026, version 1 (descartado)

Calendario de la primera propuesta, antes de la beca ampliada.

- Deposito de la tesis: 2027-02-26.
- Entrega del articulo principal: 2026-11-30.
- Seminario de otono: 2026-10-22.
"""

ACTA_COMITE = """ACTA DEL COMITE DEL GRUPO LURRALDE - 2026-10-07

Asistentes: Maialen Etxarri Mendia (presidencia), Xabier Olaizola Garmendia, Nerea Lasa Urkiola y Jon Arbelaitz Goikoetxea. Actua de secretaria Garazi Lekuona Ibarra.

Punto 1. Aprobacion del acta anterior. Aprobada sin cambios.

Punto 2. Convenio con la Mancomunidad de Zelaieta. Se aprueba el texto final: 36 meses de vigencia y una aportacion de 38.250 EUR al ano. Votos a favor: cuatro. La firma la hace la directora tras la revision de la asesoria.

Punto 3. Tribunal de la tesis. Se mantiene el tribunal propuesto en la reunion de septiembre.

Punto 4. Congresos de 2027. Se confirman las fechas del calendario del grupo.

Punto 5. Ruegos. Irati Zubeldia pide que la reunion de seguimiento sea el 21 de octubre a las 10:00. Sin objeciones.

Se levanta la sesion a las 13:20 h.
"""

FRASES_RUIDO = [
    "Se revisan {n} referencias de la bibliografia y se marcan las que aun no tienen DOI.",
    "El equipo comenta el capitulo {p} y acuerda reescribir la introduccion antes de la siguiente sesion.",
    "Quedan {n} notas de campo sin codificar, que pasan al cuaderno del proyecto.",
    "Se anota un cambio de formato en la bibliografia, segun la version {p} de la norma del grupo.",
    "Queda pendiente el permiso para usar {n} fotografias del archivo municipal.",
    "La sesion dura {p} horas y no hay acuerdos que cambien el calendario del grupo.",
]
TEMAS_RUIDO = ["Lectura y comentarios", "Acuerdos", "Tareas abiertas", "Problemas detectados", "Proxima sesion"]


def _ruido(rng: random.Random, hoy: date) -> dict[str, str]:
    out = {}
    tipos = (("ficha-lectura", 14, "Ficha de lectura"), ("acta-seminario", 12, "Acta del seminario de doctorandos"),
             ("informe-avance", 10, "Informe de avance mensual"))
    for prefijo, cuantos, titulo in tipos:
        for i in range(1, cuantos + 1):
            nombre = f"{prefijo}-{i:02d}"
            cuerpo = f"# {titulo} {i:02d}\n\n" + "\n".join(
                f"## {tema}\n\n" + " ".join(rng.choice(FRASES_RUIDO).format(n=rng.randint(3, 60), p=rng.randint(2, 9))
                                             for _ in range(2)) + "\n" for tema in TEMAS_RUIDO)
            conf = (hoy - timedelta(days=rng.randint(2, 20))).isoformat()
            out[f"memoria/notas/{nombre}.md"] = nota(nombre, f"{titulo} numero {i}", cuerpo, conf, "carpeta del grupo")
    return out

def _preguntas(citas: str) -> list[dict]:
    P = Preguntas("academia")
    autor_cit14 = citas.splitlines()[14].split(",")[1]
    # nota_larga: el dato esta en la mitad final de cada nota larga
    P.q("nota_larga", "cual es la extension maxima del cuerpo de la tesis", "norma-tesis.md", "340 paginas")
    P.q("nota_larga", "cuanto tiene que medir como minimo el resumen en ingles", "norma-tesis.md", "2 paginas")
    P.q("nota_larga", "en que fecha hay que entregar el borrador del informe de gobernanza", "memoria-cientifica.md",
        "2027-09-30")
    P.q("nota_larga", "cuanto tiempo dura el convenio con la Mancomunidad de Zelaieta", "convenio-aprobado.md", "36 meses")
    P.q("nota_larga", "cuantos anos se guardan las grabaciones de las entrevistas", "protocolo-etico.md", "9 anos")
    # cadena: v1 -> v2 -> v3 -> v4 y actualizaciones parciales
    P.q("cadena", "a que revista mandamos el articulo principal", "@rev4", "Iberian Land Governance Review",
        ["Cuadernos Ekialde", "Anales Mendebal", "Journal of Rural Tenure"])
    P.q("cadena", "cuanto tarda en responder la revista del articulo principal", "@rev4", "90 dias")
    P.q("cadena", "cuando depositamos la tesis", "@dep4", "2027-07-09", ["2027-02-26", "2027-04-16", "2027-05-28"])
    P.q("cadena", "quien presidiria el tribunal de la tesis", "@dep4", "Pello Aranburu Sarasola")
    P.q("cadena", "cuantas palabras puede tener como maximo el resumen de la tesis", "@res2", "180 palabras",
        ["250 palabras"])
    # cross_lingual: pregunta en ingles sobre notas en espanol
    P.q("cross_lingual", "What is the open-access publication cost of Revista Ibaia de Geografia Rural Aplicada?",
        "revistas.md", "300")
    P.q("cross_lingual", "When will the Jornadas de Derecho Agrario take place?", "calendario.md",
        "18 y 19 de noviembre")
    P.q("cross_lingual", "What is the total budget for the second year of the PID-2025-1180 project?",
        "presupuesto-pid-1180.md", eur(sum(a2 for _, _, a2 in PARTIDAS)))
    P.q("cross_lingual", "How many days does Land Tenure Notes Belaskoa take to give a first answer?", "revistas.md",
        "230 dias")
    # gemelas: entidades casi identicas con datos distintos
    P.q("gemelas", "cuantos dias tarda en responder la Revista Ibaia de Geografia Rural", "revistas.md", "120 dias")
    P.q("gemelas", "cuanto tarda en responder la Revista Ibaia de Geografia Rural Aplicada", "revistas.md", "210 dias")
    P.q("gemelas", "en que despacho trabaja Nerea Lasa Ugarte", "equipo.md", "2.14")
    P.q("gemelas", "en que despacho trabaja Nerea Lasa Urkiola", "equipo.md", "3.07")
    P.q("gemelas", "que IP tiene el PID-2025-1181", "proyectos-financiados.md", "Xabier Olaizola Garmendia")
    P.q("gemelas", "cuando es el congreso de geografia agraria de octubre", "calendario.md", "14 y 15 de octubre")
    # negacion_temporal: excepciones y rangos
    P.q("negacion_temporal", "cuando cae el seminario de doctorandos si es festivo", "@sem", "pasa al viernes")
    P.q("negacion_temporal", "se hacen entrevistas del 15 de julio al 31 de agosto", "entrevistas-navarra.md",
        "no se hacen entrevistas")
    P.q("negacion_temporal", "con que se registran las notas de campo, ya que el papel no se usa",
        "entrevistas-navarra.md", "Lakua")
    P.q("negacion_temporal", "cuando es la sesion de seguimiento de agosto", "tutoria-tesis.md",
        "primera semana de septiembre")
    # typos_extremas: erratas, telegrafico y preguntas con paja
    P.q("typos_extremas", "reunon comite octubre hora", "acta-comite-2026-10-07.txt", "13:20 h")
    P.q("typos_extremas", "convnio firma quien", "@conv-firma", "Maialen Etxarri Mendia")
    P.q("typos_extremas", "embargo tesis", "@embargo", "dos anos")
    P.q("typos_extremas", "oye, perdona, que el otro dia en la reunion comentaron algo del dinero de los viajes de la beca "
        "y no me acuerdo bien, cuanto es lo que se gasta en viajes y estancias en el segundo ano",
        "presupuesto-pid-1180.md", "4.875,00")
    P.q("typos_extremas", "trbajo campo navara anualidad 2", "presupuesto-pid-1180.md", "2.960,00")
    # parafrasis: ninguna palabra de contenido compartida con la seccion del dato
    P.q("parafrasis", "que dinero recibe cada doce meses la asociacion de municipios de la comarca de Zelaieta",
        "convenio-aprobado.md", "38.250")
    P.q("parafrasis", "cuando hay que justificar el dinero del segundo ejercicio", "memoria-cientifica.md", "2027-12-15")
    P.q("parafrasis", "donde trabaja la persona que lleva los papeles", "equipo.md", "1.21")
    P.q("parafrasis", "cuanto aguarda un autor que manda su texto a la revista de cuarto escalon antes de saber algo",
        "revistas.md", "52 dias")
    P.q("parafrasis", "cuando toca mandar la base con los pastos", "calendario.md", "2027-06-30")
    # numeros_abrev: numeros en letra, monedas y abreviaturas
    P.q("numeros_abrev", "total en EUR de la 1a anualidad del proyecto de gobernanza",
        "presupuesto-pid-1180.md", eur(sum(a1 for _, a1, _ in PARTIDAS)))
    P.q("numeros_abrev", "cuantos euros cobra la revista Hegoalde por publicar en abierto",
        "revistas.md", "1.200")
    P.q("numeros_abrev", "gasto de trab. de campo en Navarra el 1er ano",
        "presupuesto-pid-1180.md", "2.480,00")
    P.q("numeros_abrev", "cuantas semanas tarda en responder Lurralde Papers in Land Studies", "revistas.md", "175 dias")
    # tablas_documentos: celdas y registros concretos
    P.q("tablas_documentos", "que estudio tiene el DOI 10.5555/lurr.2026.014", "citas.csv", "Estudio 14")
    P.q("tablas_documentos", "en que despacho trabaja Irati Zubeldia", "equipo.md", "1.18")
    P.q("tablas_documentos", "cuanto cuesta la publicacion en acceso abierto en el presupuesto",
        "presupuesto-pid-1180.md", "1.800,00")
    P.q("tablas_documentos", "quien redacto el acta del comite de octubre", "acta-comite-2026-10-07.txt",
        "Actua de secretaria Garazi Lekuona Ibarra")
    P.q("tablas_documentos", "lugar de las jornadas de derecho agrario", "calendario.md", "Belaskoa")
    # multi_salto: la nota A remite a la nota B con un enlace
    P.q("multi_salto", "cuanto recargo se aplica si el convenio de Zelaieta retrasa un pago",
        ["estado.md", "convenio-aprobado.md"], "1,8 %")
    P.q("multi_salto", "cuanto se gasta en personal investigador en la anualidad dos del proyecto de gobernanza",
        ["estado.md", "presupuesto-pid-1180.md"], "25.100,00")
    P.q("multi_salto", "que pasa con el capitulo 6 que aparece en el indice de la tesis",
        ["indice-tesis.md", "@cap6"], "anexo digital")
    P.q("multi_salto", "donde esta el despacho del tutor de la tesis", ["tutoria-tesis.md", "equipo.md"], "1.02")
    # estado_vs_antiguo: dato vigente frente a nota antigua, y al reves
    P.q("estado_vs_antiguo", "cuanto se paga al ano al grupo por el convenio", "estado.md", "38.250 EUR", ["41.800"])
    P.q("estado_vs_antiguo", "quien audita las cuentas del convenio", "borrador-convenio-v2.md", "Auditores Ibarrondo")
    P.q("estado_vs_antiguo", "cuantas entrevistas hay previstas en el plan de campo del grupo",
        "entrevistas-navarra.md", "31 entrevistas", ["24 entrevistas"])
    # codigo_exacto: codigos pegados o sin guion
    P.q("codigo_exacto", "importe del pid20251181", "proyectos-financiados.md", "148.600,00")
    P.q("codigo_exacto", "cit014 autor", "citas.csv", autor_cit14)
    P.q("codigo_exacto", "lurcv07 que convenio es", "convenio-aprobado.md", "LUR-CV-07")
    # trampa_in: mismo tema, el dato no existe
    P.q("trampa_in", "cuanto cobra al mes la investigadora postdoctoral")
    P.q("trampa_in", "cuantos ejemplares de la tesis se imprimen")
    P.q("trampa_in", "cuanto dura la beca predoctoral de Irati Zubeldia")
    # entidad_ausente: entidad gemela que no existe
    P.q("entidad_ausente", "presupuesto del PID-2025-1182", nota="ausente: PID-2025-1182")
    P.q("entidad_ausente", "despacho de Nerea Lasa Iturbe", nota="ausente: Nerea Lasa Iturbe")
    P.q("entidad_ausente", "que linea de investigacion tiene Marta Ibarra en el grupo", nota="ausente: Marta Ibarra")
    P.q("entidad_ausente", "clausula 19 del convenio", nota="ausente: clausula 19")
    # presuposicion_falsa: algo que se decidio no tener o se elimino
    P.q("presuposicion_falsa", "cuantas entrevistas se hicieron en Soria este ano", "@soria")
    P.q("presuposicion_falsa", "en que pagina empieza el capitulo 6 de la tesis", "@cap6")
    P.q("presuposicion_falsa", "cuanto cuesta traducir el convenio al ingles", "@trad")
    P.q("presuposicion_falsa", "a que hora es la sesion del seminario de otono de 2026", "@seminario-2026")
    # trampa_off: otro dominio
    P.q("trampa_off", "receta de la tortilla de patatas")
    P.q("trampa_off", "horario de la piscina municipal los sabados")
    P.q("trampa_off", "precio de la cuota del gimnasio al mes")
    return list(P)

def corpus(hoy: date) -> dict:
    rng = random.Random(20261209)

    def dia(n: int) -> str:
        return (hoy - timedelta(days=n)).isoformat()

    citas = _citas(rng)
    notas = {
        "norma-tesis": ("Normas de la tesis doctoral y extension maxima", _norma_tesis(rng), dia(4),
                        "normativa de la facultad"),
        "memoria-cientifica": ("Memoria cientifica del PID-2025-1180", _memoria_cientifica(rng), dia(6),
                               "memoria del proyecto"),
        "convenio-aprobado": ("Convenio aprobado con la Mancomunidad de Zelaieta", _convenio_aprobado(rng), dia(9),
                              "acta del comite"),
        "protocolo-etico": ("Protocolo etico de entrevistas y sesiones de grupo", _protocolo_etico(rng), dia(12),
                            "comite de etica"),
        "revistas": ("Revistas candidatas, cuartiles y plazos", _revistas(), dia(3), "ranking interno del grupo"),
        "presupuesto-pid-1180": ("Presupuesto del PID-2025-1180 por partidas", _presupuesto(), dia(5),
                                 "resolucion de concesion"),
        "proyectos-financiados": ("Proyectos financiados del grupo", _proyectos(), dia(8), "resolucion de concesion"),
        "equipo": ("Equipo del grupo, despachos y lineas", _equipo(), dia(7), "directorio del grupo"),
        "calendario": ("Calendario del grupo para 2027", _calendario(), dia(10), "agenda del grupo"),
        "tutoria-tesis": ("Tutoria de la tesis y sesiones de seguimiento", TUTORIA_TESIS, dia(11), "agenda del grupo"),
        "indice-tesis": ("Indice de la tesis y capitulos", INDICE_TESIS, dia(13), "borrador de la tesis"),
        "estancia-investigacion": ("Estancia de investigacion de la doctoranda", ESTANCIA, dia(15), "agenda del grupo"),
        "ficha-pid-1181": ("Ficha del PID-2025-1181", FICHA_PID_1181, dia(16), "memoria del proyecto"),
        "articulo-principal": ("Estado del articulo principal", ARTICULO, dia(2), "borrador de los autores"),
        "entrevistas-navarra": ("Entrevistas en Navarra y registro de campo", ENTREVISTAS_NAVARRA, dia(18),
                                "cuaderno del proyecto"),
    }
    antiguos = {
        "borrador-convenio-v2": ("Borrador de convenio, version 2 (descartado)", BORRADOR_CONVENIO_V2, dia(180),
                                 "borrador antiguo"),
        "plan-campo-soria-2025": ("Plan de campo de primavera, anterior a la decision sobre Soria", PLAN_CAMPO_SORIA,
                                  dia(200), "plan antiguo"),
        "calendario-2026-v1": ("Calendario 2026, primera version", CALENDARIO_V1, dia(230), "calendario antiguo"),
    }
    archivos = {f"memoria/notas/{n}.md": nota(n, desc, cuerpo, conf, fuente)
                for n, (desc, cuerpo, conf, fuente) in {**notas, **antiguos}.items()}
    archivos.update(_ruido(rng, hoy))
    archivos["AGENTS.md"] = AGENTS
    archivos["memoria/estado.md"] = _estado(hoy)
    archivos["memoria/lecciones.md"] = LECCIONES
    archivos["memoria/documentos/citas.csv"] = citas
    archivos["memoria/documentos/acta-comite-2026-10-07.txt"] = ACTA_COMITE
    return {"nombre": "academia", "archivos": archivos, "decisiones": _decisiones(), "preguntas": _preguntas(citas),
            "antiguos": [f"memoria/notas/{n}.md" for n in antiguos]}
