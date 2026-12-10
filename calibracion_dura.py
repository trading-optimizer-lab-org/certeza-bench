"""Bateria de calibracion ciega: 2 proyectos inventados, 40 parafrasis y 40 trampas.

Sirve para recalibrar los umbrales del reranker sin sobreajustar al benchmark duro v2: se escribio sin mirar
`duro/`, `benchmark_duro.py` ni sus preguntas o resultados, con dominios que el duro no usa (una cooperativa
vinicola y un estudio de arquitectura). Todos los nombres, cifras y lugares son inventados.

Categorias:
  - parafrasis (40): respondibles, sin las palabras clave de la nota; la mitad en ingles sobre notas en espanol.
  - trampa_tema (25): la nota trata justo ese tema pero no trae el dato pedido.
  - trampa_presuposicion (10): la nota desmiente lo que la pregunta da por hecho ("doc" es esa nota).
  - trampa_off (5): otro dominio o una entidad que el proyecto no tiene.

`corpus(hoy)` devuelve cada proyecto con el formato de `montar_corpus` de evaluar.py. Cada proyecto lleva ademas
"auditoria": las preguntas con sus campos de control (tema, desmiente, ausente), que comprueba
tests/test_calibracion_dura.py sin cargar modelos.
"""
from __future__ import annotations

from datetime import date, timedelta

CATEGORIAS = ("parafrasis", "trampa_tema", "trampa_presuposicion", "trampa_off")
TRAMPAS = CATEGORIAS[1:]


def _n(nombre: str, fuente: str, cuerpo: str) -> tuple[str, str]:
    texto = f"---\nname: {nombre}\nconfirmada: {{CONF}}\nfuente: {fuente}\n---\n{cuerpo.strip()}\n"
    return f"memoria/notas/{nombre}.md", texto


def P(pregunta: str, doc: str, dato: str | list[str]) -> dict:
    return {"categoria": "parafrasis", "pregunta": pregunta, "doc": doc, "dato": dato}


def T(pregunta: str, tema: str, ausente: list[str]) -> dict:
    return {"categoria": "trampa_tema", "pregunta": pregunta, "tema": tema, "ausente": ausente}


def F(pregunta: str, doc: str, desmiente: str, ausente: list[str]) -> dict:
    return {"categoria": "trampa_presuposicion", "pregunta": pregunta, "doc": doc, "desmiente": desmiente,
            "ausente": ausente}


def O(pregunta: str, ausente: list[str]) -> dict:
    return {"categoria": "trampa_off", "pregunta": pregunta, "ausente": ausente}


# ---------------------------------------------------------------- Proyecto A: cooperativa vinicola
_VIN = "memoria/notas/"
VINICOLA_NOTAS = dict([
    _n("vendimia-2026", "parte diario del capataz", """
# Vendimia 2026

## Calendario
La recogida de garnacha en las laderas arranco el 8 de septiembre y el ultimo remolque de tempranillo entro el 2 de octubre.
Se paro dos dias por tormenta a mitad de mes.

## Kilos y grado
Entraron 3.412.000 kg en bascula. El grado probable medio quedo en 13,6.

## Cuadrillas
Se contrataron 46 temporeros a traves de la empresa de trabajo temporal Surcos Levante.
Cada cuadrilla lleva un tractorista y un capataz.
"""),
    _n("vendimia-2025", "memoria anual de campo", """
# Vendimia 2025

## Calendario
Arranque el 11 de septiembre; fin el 30 de septiembre.

## Incidencias
La granizada del 16 de julio dano el 12 % del viñedo de Los Cerrillos.
Hubo que vendimiar antes esa finca para salvar lo sano.

## Kilos
Entraron 2.980.000 kg con 39 temporeros.
"""),
    _n("precios-uva", "acta del consejo de noviembre", """
# Liquidacion de la uva a los cooperativistas

## Precio por kilo, campaña 2026
- Garnacha de ladera: 0,62 €/kg.
- Tempranillo de vega: 0,48 €/kg.
- Plus por cultivo ecologico certificado: 0,09 €/kg sobre el precio base.
La asamblea rechazo retirar el plus ecologico, que se mantiene igual que en 2025.

## Calendario de cobros
Primer anticipo el 15 de diciembre, con el 35 % del importe. El resto se abona tras el cierre contable de abril.
"""),
    _n("depositos", "inventario de bodega", """
# Depositos y capacidad de la bodega

## Nave 2
14 depositos de acero inoxidable de 50.000 litros, con camisa de frio y control de temperatura.

## Nave vieja
Los depositos de hormigon se dejaron de usar en 2019 y no se han vuelto a llenar; se conservan vacios como almacen.

## Capacidad total
Entre las dos naves se pueden guardar 2,1 millones de litros de vino.
"""),
    _n("embotellado", "jefe de bodega", """
# Linea de embotellado

## Ritmo
La llenadora trabaja a 3.000 botellas por hora con dos operarios.

## Cierres
Los jovenes van con tapon tecnico desde 2024; los crianzas siguen con corcho natural.

## Turnos
De lunes a jueves; los viernes se limpia la linea.
"""),
    _n("exportacion", "departamento comercial", """
# Exportacion

## Mercados
Paises Bajos es el primer destino exterior: 38 % de lo que se vende fuera de España. Le siguen Belgica y Dinamarca.

## Socios comerciales
Importador para Alemania: Weinhaus Kessler, con almacen en Colonia.
En Belgica vendemos a traves de una central de compras de supermercados.

## Logistica
Incoterm habitual: FCA bodega; el cliente pone el camion.
"""),
    _n("certificacion-ecologica", "expediente de certificacion", """
# Certificacion ecologica

## Superficie
212 hectareas certificadas de las 1.040 que cultivan los socios.
Otras 60 estan en conversion, que dura tres años.

## Control
Organismo de control: Comite de Agricultura Ecologica de la comunidad autonoma.
Proxima inspeccion: marzo.
"""),
    _n("sanidad-vinedo", "tecnico de campo", """
# Sanidad del viñedo

## Mildiu
Se trata cuando se cumple la regla de los tres dieces: 10 mm de lluvia, 10 °C y brotes de 10 cm.
En ecologico solo se usa cobre, con un maximo de 4 kg por hectarea y año.

## Oidio
Azufre en polvo a primera hora, antes de que apriete el calor.

## Herbicidas
En las parcelas ecologicas el glifosato esta prohibido; las hierbas se controlan con desbrozadora y cubierta vegetal.
"""),
    _n("riego", "comunidad de regantes", """
# Riego por goteo

## Comunidad de regantes
Las parcelas de vega riegan de la Acequia Mayor; nuestro turno es los martes.

## Dotacion
Tenemos asignados 1.500 m³ por hectarea y año.

## Sensores
Sondas de humedad en 6 parcelas piloto, con aviso al movil del tecnico.
"""),
    _n("socios", "libro de socios", """
# Socios y asamblea

## Censo
318 socios activos a 30 de septiembre; 12 bajas en el ultimo año.
Cuota de entrada para nuevos socios: 1.200 €, que se pueden pagar en tres plazos.

## Organos
Consejo rector: Anselmo Quiroga (presidente), Pilar Recuenco (tesorera) y cuatro vocales.
La asamblea general ordinaria es el ultimo sabado de junio; la de 2026 se celebro con normalidad el dia 27.
"""),
    _n("equipo-tecnico", "organigrama", """
# Equipo tecnico

## Bodega
Enologa jefa: Marta Ibarrola, en la casa desde 2017. Dirige elaboracion, crianza y laboratorio.

## Campo
Dos ingenieros agronomos visitan las parcelas de los socios y fijan la fecha de corte de cada una.
"""),
    _n("maquinaria", "inventario de maquinaria", """
# Maquinaria

## Vendimiadora
Autopropulsada, comprada en 2022 con una ayuda del 40 % del plan de modernizacion.
Los socios la alquilan a 90 € la hora con conductor.

## Bodega
Despalilladora de rodillos en la tolva 1; prensa neumatica de 80 hl.
"""),
    _n("gama-vinos", "catalogo comercial", """
# Gama de vinos

## Tintos
Albar Joven: garnacha sin madera. Albar Crianza: 12 meses en barrica de roble frances, PVP 9,50 €.

## Rosado
Cierzo Rosado se sigue elaborando; en 2026 su tirada subio a 40.000 botellas.
"""),
    _n("seguros-agrarios", "poliza colectiva", """
# Seguros agrarios

## Poliza colectiva
Contratada con la Mutua Agraria Valle Albar; cubre helada y pedrisco en todas las parcelas de los socios.
Franquicia: 20 % de los daños.

## Plazos
Para entrar en la poliza hay que apuntarse antes del 30 de abril.
"""),
    _n("energia", "facturas de luz", """
# Energia

## Fotovoltaica
180 kWp sobre la cubierta de la nave 2, funcionando desde mayo de 2025.
Cubre el 55 % del consumo electrico anual de la bodega.

## Frio
Las camisas de frio de los depositos son el mayor gasto durante la vendimia.
"""),
    _n("laboratorio", "manual de calidad", """
# Laboratorio

## Equipos
Analizador FTIR para grado, acidez total y azucares.

## Limites internos
Sulfuroso total en tintos jovenes: 90 mg/l como maximo.
Cada remolque se muestrea en la tolva antes de descargar.
"""),
    _n("enoturismo", "responsable de tienda", """
# Enoturismo

## Visitas
Visita guiada con cata: 15 € por persona, los sabados a las 11:00.
Grupos de mas de 20 personas: reservar con dos semanas.

## Tienda
Abre de martes a domingo; los lunes esta cerrada.
"""),
])

VINICOLA = {
    "nombre": "coop-vinicola-albar",
    "dominio": "vinicola",
    "archivos": {
        "AGENTS.md": "# Cooperativa Vinicola Sierra Albar\n\nMemoria de la cooperativa: campaña, bodega, socios y ventas.\n",
        "memoria/estado.md": "# Estado\n\nUltima revision: {CONF}.\n\n## En curso\n- Cerrar la liquidacion de la "
                             "campaña 2026.\n- Preparar la inspeccion ecologica de marzo.\n",
        "memoria/notas/MEMORY.md": "# Indice\n" + "".join(f"- [{r.split('/')[-1][:-3]}]({r.split('/')[-1]})\n"
                                                          for r in VINICOLA_NOTAS),
        **VINICOLA_NOTAS,
    },
    "decisiones": [
        {"id": "tapon", "title": "Tapon tecnico en los vinos jovenes",
         "decision": "Desde la añada 2024 los tintos y rosados jovenes se cierran con tapon tecnico en lugar de corcho "
                     "natural.",
         "why": "Menos devoluciones por olor a corcho y un ahorro de 0,07 € en cada unidad."},
        {"id": "granel", "title": "Venta a granel solo del excedente",
         "decision": "Solo se vende a granel lo que no cabe en el plan de embotellado, con un minimo de 0,85 € el litro.",
         "why": "Proteger la marca propia."},
        {"id": "feria1", "title": "Feria Vinoord en Utrecht",
         "decision": "Acudir cada febrero a la feria Vinoord de Utrecht con stand propio.",
         "why": "Era la via para encontrar importadores."},
        {"id": "feria2", "sustituye": "feria1", "title": "Misiones comerciales en lugar de la feria Vinoord",
         "decision": "Dejar la feria Vinoord y organizar dos misiones comerciales al año al Benelux.",
         "why": "El stand costaba 16.500 € y traia pocos pedidos."},
    ],
    "preguntas": [
        P("When did the 2026 grape picking start?", _VIN + "vendimia-2026.md", "8 de septiembre"),
        P("¿Cuantas personas eventuales se ficharon para la cosecha de 2026?", _VIN + "vendimia-2026.md", "46"),
        P("What share of the vines did the 2025 hailstorm wreck?", _VIN + "vendimia-2025.md", "12 %"),
        P("How much extra does organic fruit earn per kg?", _VIN + "precios-uva.md", "0,09"),
        P("¿En que fecha llega a los socios el adelanto de la temporada?", _VIN + "precios-uva.md",
          "15 de diciembre"),
        P("¿Cuantas cubas metalicas refrigeradas hay en el segundo edificio?", _VIN + "depositos.md", "14"),
        P("Which country is our biggest buyer abroad?", _VIN + "exportacion.md", "Paises Bajos"),
        P("¿Que firma distribuye nuestros caldos en territorio germano?", _VIN + "exportacion.md",
          "Weinhaus Kessler"),
        P("How much land, in ha, carries the organic label?", _VIN + "certificacion-ecologica.md", "212"),
        P("What powder do we apply against powdery mildew?", _VIN + "sanidad-vinedo.md", "azufre"),
        P("What yearly water allowance do we get per ha?", _VIN + "riego.md", "1.500"),
        P("¿Cuantos miembros con derecho a voto tiene la cooperativa?", _VIN + "socios.md", "318"),
        P("How much does it cost to join the co-op?", _VIN + "socios.md", "1.200"),
        P("¿Quien encabeza la junta de gobierno?", _VIN + "socios.md", "Anselmo Quiroga"),
        P("Who is the head winemaker?", _VIN + "equipo-tecnico.md", "Marta Ibarrola"),
        P("¿Que parte del precio de la cosechadora cubrio la subvencion?", _VIN + "maquinaria.md", "40 %"),
        P("How much do members pay per hour to hire the harvester?", _VIN + "maquinaria.md", "90 €"),
        P("What deductible applies to the group crop insurance?", _VIN + "seguros-agrarios.md", "20 %"),
        P("What fraction of yearly power use do the rooftop panels supply?", _VIN + "energia.md", "55 %"),
        P("How much cheaper per bottle is the new closure for young wines?", "@tapon", "0,07"),
        T("¿A cuanto se pago el kilo de garnacha de vega en 2026?", _VIN + "precios-uva.md", [r"garnacha de vega"]),
        T("¿Cuanto se pago por hora a los temporeros de la vendimia 2026?", _VIN + "vendimia-2026.md",
          [r"temporeros.{0,80}(€|euros)", r"jornal", r"salario", r"sueldo"]),
        T("¿Que empresa fabrico los depositos de inox?", _VIN + "depositos.md", [r"fabric"]),
        T("¿Cuantas botellas se llenaron en total durante 2025?", _VIN + "embotellado.md",
          [r"botellas (llenadas|embotelladas)", r"total de botellas", r"\d botellas en 2025"]),
        T("¿Que importador lleva nuestros vinos en Paises Bajos?", _VIN + "exportacion.md",
          [r"importador (para|en|de) (los )?paises bajos"]),
        T("¿Cuanto paga la cooperativa al año por la certificacion ecologica?", _VIN + "certificacion-ecologica.md",
          [r"certificacion.{0,40}(€|euros)", r"(cuesta|coste|pagamos|cuota|tasa).{0,40}certific"]),
        T("¿Cuanto cobra la comunidad de regantes por cada metro cubico?", _VIN + "riego.md",
          [r"(€|euros).{0,30}(m³|m3|metro cubico)", r"(m³|m3|metro cubico).{0,30}(€|euros)"]),
        T("¿Quien es el secretario del consejo rector?", _VIN + "socios.md", [r"secretari"]),
        T("¿Cuanto cobra al año la enologa jefa?", _VIN + "equipo-tecnico.md",
          [r"sueldo", r"salario", r"nomina", r"(€|euros) (al año|brutos)"]),
        T("¿Que puntuacion saco Albar Crianza en las guias de vino?", _VIN + "gama-vinos.md",
          [r"puntuacion", r"\bpuntos\b", r"\bguias?\b"]),
        T("¿Cuanto pago el seguro por la granizada de 2025?", _VIN + "seguros-agrarios.md",
          [r"indemniz", r"pago del seguro"]),
        T("¿Cuanto costo la instalacion fotovoltaica de la cubierta?", _VIN + "energia.md",
          [r"(fotovolt|solar|placas).{0,80}(€|euros)", r"(€|euros).{0,40}(fotovolt|solar|placas)", r"inversion"]),
        F("¿Por que se elimino el plus ecologico en la campaña 2026?", _VIN + "precios-uva.md",
          "rechazo retirar el plus ecologico", [r"(elimino|suprimio|retiro) el plus"]),
        F("¿Cuando se volvieron a llenar los depositos de hormigon?", _VIN + "depositos.md",
          "no se han vuelto a llenar", [r"(volvieron|se volvio) a (usar|llenar)"]),
        F("¿Que dosis de glifosato se aplica en las parcelas ecologicas?", _VIN + "sanidad-vinedo.md",
          "el glifosato esta prohibido", [r"glifosato.{0,40}(l/ha|litros|dosis|\d)"]),
        F("¿Por que se suspendio la asamblea de junio de 2026?", _VIN + "socios.md",
          "se celebro con normalidad", [r"suspendi", r"cancel", r"aplaz"]),
        F("¿Por que se dejo de elaborar el Cierzo Rosado?", _VIN + "gama-vinos.md",
          "se sigue elaborando", [r"(dejo|dejamos) de (elaborar|hacer)"]),
        O("¿A que temperatura hierve el mercurio?", [r"mercurio", r"hierve"]),
        O("¿Cuantos olivos hay en la finca de Los Cerrillos?", [r"olivo"]),
        O("¿Que lema llevaba la propuesta presentada al concurso de la biblioteca?", [r"\blema\b", r"bibliotec"]),
    ],
}

# ---------------------------------------------------------------- Proyecto B: estudio de arquitectura
_ARQ = "memoria/notas/"
ARQUITECTURA_NOTAS = dict([
    _n("mercado-san-lazaro", "memoria del proyecto", """
# Rehabilitacion del mercado de San Lazaro

## Datos generales
Cliente: Ayuntamiento de Villacastra.
Superficie construida: 3.250 m² en dos niveles.
Presupuesto de ejecucion material: 4,8 millones de euros. Inicio de obra: 12 de enero de 2026.

## Cubierta
Lucernarios corridos con lamas de alerce para tamizar el sol del sur.
Se estudio quitar los lucernarios para abaratar, pero se mantienen en el proyecto.
"""),
    _n("incidencias-mercado", "libro de ordenes", """
# Incidencias de la obra del mercado

## Hallazgo
Al excavar el foso del montacargas aparecieron restos de muralla medieval; los trabajos se pararon 5 semanas hasta que Patrimonio dio el visto bueno.

## Plazo
Retraso acumulado a final de mayo: 7 semanas sobre el plan.
"""),
    _n("viviendas-ribera", "memoria del proyecto", """
# 36 viviendas protegidas en la Ribera

## Programa
36 viviendas de proteccion oficial repartidas en 4 plantas sobre rasante.
Promotor: Cooperativa de vivienda Ribera Viva.

## Estructura
Madera contralaminada (CLT) en muros y forjados, sobre losa de hormigon.

## Aparcamiento
El edificio no tiene garaje: hay un cuarto de bicicletas para 72 plazas en planta baja.
"""),
    _n("concurso-biblioteca", "expediente del concurso", """
# Concurso de la biblioteca municipal de Orzales

## Propuesta
Entregada el 3 de marzo de 2026 con el lema "Patio de lectura".

## Fallo del jurado
Quedamos segundos; el accesit esta dotado con 12.000 €.
El primer premio fue para otro equipo; el acta todavia no se ha publicado.
"""),
    _n("honorarios", "tarifas del estudio", """
# Honorarios

## Obra publica
Proyecto basico y de ejecucion: 6,5 % del presupuesto de ejecucion material.
Direccion de obra: 3 % del mismo presupuesto.

## Consultoria
Asesoria por horas: 75 € cada hora, sin desplazamientos.

## Hitos de factura
30 % al entregar el basico, 40 % con el de ejecucion y 30 % durante la direccion.
"""),
    _n("herramientas", "responsable de sistemas", """
# Herramientas de trabajo

## Modelado
Archicad 27 con 5 licencias; render con Twinmotion.
En 2025 se valoro pasar a Revit y se descarto: seguimos en Archicad.

## Copias
El NAS de la oficina hace copia completa cada noche a las 02:00 y la sube a la nube los domingos.
"""),
    _n("equipo", "organigrama", """
# Equipo del estudio

## Direccion
Socios fundadores: Irene Valcarcel y Tomas Ezquerra.

## Plantilla
9 personas en plantilla, mas 2 becarios en verano.
"""),
    _n("normativa", "memoria del proyecto", """
# Normativa aplicada

## Ribera: energia
DB-HE en su version de 2019; zona climatica D3.

## Accesibilidad
Rampas de mas de 6 m de largo: pendiente maxima del 6 %.
"""),
    _n("clientes", "administracion", """
# Clientes y cobros

## Administraciones
Ayuntamiento de Villacastra: paga las facturas a 60 dias desde su aprobacion.

## Privados
Cooperativa Ribera Viva: a 30 dias, con un anticipo del 10 % a la firma del encargo.
"""),
    _n("licencias", "expedientes municipales", """
# Licencias de obra

## Ribera
Licencia de obra mayor pedida el 4 de noviembre de 2025 y concedida el 19 de febrero de 2026, sin requerimientos.
Tasa municipal: 3,2 % del presupuesto de ejecucion material.

## Mercado
Al ser obra municipal, no necesita licencia; basta el acuerdo de pleno.
"""),
    _n("materiales", "criterios de proyecto", """
# Materiales y sostenibilidad

## Criterio
Se prefieren productos con declaracion ambiental (DAP).

## Fachadas de la Ribera
Aislamiento de fibra de madera de 16 cm bajo el revestimiento de tablas.

## Reutilizacion en el mercado
Se recuperaron 18.000 ladrillos macizos de los muros derribados para los nuevos tabiques.
"""),
    _n("oficina", "administracion", """
# Oficina

## Local
Calle Pozo Amargo 14, Villacastra. Alquiler de 1.450 € al mes, IVA aparte.
Es la unica sede: no tenemos otra oficina.

## Horario
De 9:00 a 18:00; en verano, jornada intensiva.
"""),
    _n("seguro-rc", "poliza", """
# Seguro de responsabilidad civil

## Poliza
Responsabilidad civil profesional con un limite de 600.000 € por siniestro.
Renovacion cada 1 de octubre.
"""),
    _n("formacion", "plan de formacion", """
# Formacion

## Horas
Cada persona tiene 40 horas al año de formacion pagada.

## Cursos 2025
Dos personas se certificaron como diseñadoras Passivhaus.
"""),
    _n("maquetas", "taller", """
# Taller de maquetas

## Equipos
Cortadora laser de 60 W.

## Escalas
En concursos: 1/500 para el emplazamiento y 1/100 para el detalle.
"""),
])

ARQUITECTURA = {
    "nombre": "estudio-arquitectura-lindero",
    "dominio": "arquitectura",
    "archivos": {
        "AGENTS.md": "# Lindero Arquitectura\n\nMemoria del estudio: obras, concursos, equipo y administracion.\n",
        "memoria/estado.md": "# Estado\n\nUltima revision: {CONF}.\n\n## En curso\n- Obra del mercado de San Lazaro: "
                             "recuperar el retraso.\n- Ejecucion de las viviendas de la Ribera.\n",
        "memoria/notas/MEMORY.md": "# Indice\n" + "".join(f"- [{r.split('/')[-1][:-3]}]({r.split('/')[-1]})\n"
                                                          for r in ARQUITECTURA_NOTAS),
        **ARQUITECTURA_NOTAS,
    },
    "decisiones": [
        {"id": "plazo", "title": "Plazo minimo para presentarse a concursos",
         "decision": "Solo nos presentamos a concursos con al menos 3 semanas de plazo de entrega.",
         "why": "En 2025 dos propuestas salieron a medias por las prisas."},
        {"id": "ifc", "title": "Intercambio con ingenierias en IFC",
         "decision": "Todo modelo que sale del estudio va en IFC 4; nada de formatos nativos.",
         "why": "Las ingenierias usan programas distintos."},
        {"id": "verano1", "title": "Jornada intensiva solo en agosto",
         "decision": "En agosto se trabaja de 8:00 a 15:00.", "why": "Pocas visitas de obra en agosto."},
        {"id": "verano2", "sustituye": "verano1", "title": "Jornada intensiva en julio y agosto",
         "decision": "La jornada intensiva de 8:00 a 15:00 se amplia a julio.",
         "why": "Lo pidio la plantilla y las entregas de julio lo permiten."},
    ],
    "preguntas": [
        P("¿Que tamaño en m² tiene la plaza de abastos de Villacastra que reformamos?",
          _ARQ + "mercado-san-lazaro.md", "3.250"),
        P("¿Que especie de conifera filtra la luz en el techo acristalado?", _ARQ + "mercado-san-lazaro.md",
          "alerce"),
        P("What timber system carries the loads of the housing block?", _ARQ + "viviendas-ribera.md", "CLT"),
        P("¿Cuantas alturas tiene el bloque residencial de la cooperativa?", _ARQ + "viviendas-ribera.md",
          "4 plantas"),
        P("What motto did we submit for the library competition?", _ARQ + "concurso-biblioteca.md",
          "Patio de lectura"),
        P("¿Cuanto dinero nos dieron por la mencion en el certamen de la sala de lectura?",
          _ARQ + "concurso-biblioteca.md", "12.000"),
        P("What's our hourly rate for advisory work?", _ARQ + "honorarios.md", "75 €"),
        P("¿Que aplicacion usamos para levantar los proyectos en 3D?", _ARQ + "herramientas.md", "Archicad"),
        P("¿A que hora se respaldan los ficheros del servidor?", _ARQ + "herramientas.md", "02:00"),
        P("¿Quienes son los dueños del despacho?", _ARQ + "equipo.md", ["Irene Valcarcel", "Tomas Ezquerra"]),
        P("¿Cuanto puede inclinarse como mucho un recorrido para sillas de ruedas de gran longitud?",
          _ARQ + "normativa.md", "6 %"),
        P("How long does the town council take to settle our invoices?", _ARQ + "clientes.md", "60 dias"),
        P("¿Cuando nos dieron el permiso para empezar a construir los pisos de la cooperativa?",
          _ARQ + "licencias.md", "19 de febrero"),
        P("¿Que porcentaje cobro el consistorio como tributo por autorizar el bloque de viviendas?",
          _ARQ + "licencias.md", "3,2 %"),
        P("¿Que grosor tiene la capa termica de los cerramientos exteriores del bloque de viviendas?",
          _ARQ + "materiales.md", "16 cm"),
        P("How many old bricks were salvaged from the demolition at the market?", _ARQ + "materiales.md", "18.000"),
        P("¿Cuanto pagamos de renta mensual por el espacio de trabajo?", _ARQ + "oficina.md", "1.450"),
        P("What's the per-claim cap on our malpractice cover?", _ARQ + "seguro-rc.md", "600.000"),
        P("¿Cuanto tiempo estuvo detenida la construccion por los vestigios arqueologicos?",
          _ARQ + "incidencias-mercado.md", "5 semanas"),
        P("What's the shortest deadline we accept before entering a design contest?", "@plazo", "3 semanas"),
        T("¿Que constructora ejecuta la obra del mercado de San Lazaro?", _ARQ + "mercado-san-lazaro.md",
          [r"constructora", r"adjudicatari", r"contratista"]),
        T("¿Cuanto encarecio la obra del mercado el hallazgo de la muralla?", _ARQ + "incidencias-mercado.md",
          [r"sobrecoste", r"encarec", r"muralla.{0,80}(€|euros)"]),
        T("¿A que precio se venden las viviendas de la Ribera?", _ARQ + "viviendas-ribera.md",
          [r"precio de venta", r"precio (de|por) (la )?vivienda", r"vivienda.{0,40}(€|euros)"]),
        T("¿Que estudio gano el primer premio del concurso de Orzales?", _ARQ + "concurso-biblioteca.md",
          [r"primer premio fue para (el estudio|[a-z]+ arquitect)", r"ganador"]),
        T("¿Que porcentaje de honorarios cobramos en obra privada?", _ARQ + "honorarios.md",
          [r"obra privada", r"encargo privado"]),
        T("¿Cuanto cuesta al año cada licencia de Archicad?", _ARQ + "herramientas.md",
          [r"licencias?.{0,40}(€|euros)", r"(€|euros).{0,40}licencia"]),
        T("¿Quien es el coordinador BIM del estudio?", _ARQ + "equipo.md",
          [r"coordinador", r"responsable (de )?bim", r"bim manager"]),
        T("¿Que resistencia al fuego se exige a la estructura de madera de la Ribera?", _ARQ + "normativa.md",
          [r"resistencia al fuego", r"\br ?\d{2,3}\b", r"\bei ?\d"]),
        T("¿Cuanto nos debe todavia el Ayuntamiento de Villacastra?", _ARQ + "clientes.md",
          [r"\bdeuda", r"\bdebe\b", r"pendiente de (cobro|pago)"]),
        T("¿Que huella de carbono tiene el aislamiento de fibra de madera?", _ARQ + "materiales.md",
          [r"carbono", r"\bco2\b", r"kg ?co"]),
        T("¿Cuanto pagamos al año de prima por el seguro de responsabilidad civil?", _ARQ + "seguro-rc.md",
          [r"\bprima\b"]),
        T("¿Cuanto costo el curso de Passivhaus?", _ARQ + "formacion.md",
          [r"passivhaus.{0,60}(€|euros)", r"(coste|precio|importe) del curso"]),
        T("¿Cuantas horas lleva hacer una maqueta de concurso?", _ARQ + "maquetas.md",
          [r"horas (de trabajo|de taller)", r"\btarda\b", r"(dias|semanas) de taller"]),
        F("¿Por que se suprimieron los lucernarios del mercado?", _ARQ + "mercado-san-lazaro.md",
          "pero se mantienen en el proyecto", [r"(suprimi|eliminaron|se quitaron) (los )?lucernarios"]),
        F("¿En que sotano esta el garaje de las viviendas de la Ribera?", _ARQ + "viviendas-ribera.md",
          "no tiene garaje", [r"sotano"]),
        F("¿Por que se cambio Archicad por Revit en el estudio?", _ARQ + "herramientas.md",
          "se descarto: seguimos en archicad", [r"(pasamos|cambiamos|migramos) a revit"]),
        F("¿Por que denegaron la licencia de obra de la Ribera?", _ARQ + "licencias.md",
          "concedida el 19 de febrero de 2026, sin requerimientos", [r"deneg"]),
        F("¿Cuando se cerro la segunda sede del estudio?", _ARQ + "oficina.md",
          "no tenemos otra oficina", [r"segunda sede", r"(cerro|cerramos) la"]),
        O("¿Que variedad de uva se vendimia primero?", [r"\buva", r"vendimi"]),
        O("¿Cual es el numero de colegiado del aparejador externo?", [r"aparejador", r"colegiad"]),
    ],
}

PROYECTOS = (VINICOLA, ARQUITECTURA)


def _limpia(q: dict, dominio: str) -> dict:
    """Pregunta con el formato de evaluar.py (sin los campos de auditoria)."""
    out = {"pregunta": q["pregunta"], "categoria": q["categoria"], "dominio": dominio,
           "tipo": "otras_palabras" if q["categoria"] == "parafrasis" else "sin_respuesta"}
    if q["categoria"] == "parafrasis":
        out.update(doc=q["doc"], dato=q["dato"])
    elif q["categoria"] == "trampa_presuposicion":
        out["doc"] = q["doc"]  # nota que desmiente la premisa: evaluar.py mide si sale primera (no puntua)
    return out


def corpus(hoy: date | None = None) -> list[dict]:
    """Los 2 proyectos listos para `montar_corpus`. Las notas se confirman 3 semanas antes de `hoy` (vigentes)."""
    conf = ((hoy or date.today()) - timedelta(days=21)).isoformat()
    out = []
    for p in PROYECTOS:
        out.append({"nombre": p["nombre"],
                    "archivos": {rel: t.replace("{CONF}", conf) for rel, t in p["archivos"].items()},
                    "decisiones": [dict(d) for d in p["decisiones"]],
                    "preguntas": [_limpia(q, p["dominio"]) for q in p["preguntas"]],
                    "auditoria": [dict(q) for q in p["preguntas"]]})
    return out
