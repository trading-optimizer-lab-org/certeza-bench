"""Corpus klinik del benchmark duro v2: Clinica Itsasargi (fisioterapia, odontologia y psicologia, sedes Norte y Centro).

Todo inventado. Formato y categorias: duro/comun.py.
"""
from __future__ import annotations

import random
from datetime import date, timedelta

from duro.comun import Preguntas, docx, nota

AGENTS = """# Clinica Itsasargi · memoria

Memoria de gestion no tecnica de una clinica privada con dos sedes: Sede Norte y Sede Centro. Servicios de
fisioterapia, odontologia y psicologia. Horarios, tarifas, seguros, profesionales y protocolos de recepcion.

## Reglas
- Ningun dato de paciente real se guarda aqui. Los ejemplos usan solo numeros de expediente ficticios.
- Las tarifas vigentes estan en memoria/documentos/agenda-tarifas.docx. Si una nota dice otra cosa, manda el docx.
- Horario de verano: del 15 de julio al 31 de agosto. Los sabados alternos no aplican en agosto.
- Los seguros se contratan por sede. Antes de facturar a una mutua, confirmar la poliza en recepcion.
- Los protocolos largos estan en memoria/notas/. Cada uno termina con el dato que recepcion necesita.
- Fechas siempre completas (AAAA-MM-DD).
"""

ESTADO = """# Clinica Itsasargi · estado

Ultima revision: {hoy}.

## En curso
- Tarifa de la primera visita de fisioterapia: vigente la v4 (ver decision de tarifas).
- Sede Centro: pendiente de cambiar el turno de la tarde de la psicologa Olaia Aranburu.
- Mutua Arrano: renovacion de convenio con la poliza POL-998 en revision. Sin decidir.
- Recepcion Norte pide un registro de incidencias en papel como respaldo del sistema de citas.

## Siguiente
- 2026-12-14: revisar las citas de diciembre con la sede Centro.
- Confirmar con Garbitu los copagos de la poliza POL-999 antes de cerrar el convenio.
- Revisar el protocolo de cancelaciones con la nueva regla de tres avisos.
"""

LECCIONES = """# Clinica Itsasargi · lecciones activas

Tope 3 KB. Una linea por correccion con fecha y motivo.
- 2026-11-20: Confirmar siempre la sede antes de dar una cita. Motivo: dos citas de Norte salieron en Centro.
- 2026-11-27: Los festivos y cierres puntuales se miran en la tabla de cierres, no en el horario normal. Motivo: aviso erroneo a un paciente.
- 2026-12-02: El docx de tarifas es la fuente. Motivo: se consulto una nota antigua y se cobro de menos.
"""


def _decisiones() -> list[dict]:
    return [
        {"id": "tar1", "title": "Primera visita de fisioterapia",
         "decision": "Primera visita de fisioterapia: 45 EUR y 45 minutos", "why": "Tarifa de apertura de la clinica"},
        {"id": "tar2", "title": "Primera visita de fisioterapia (revision)",
         "decision": "Primera visita de fisioterapia: 52 EUR. Se mantiene la duracion de 45 minutos.",
         "why": "Subida de costes del equipo de fisioterapia", "sustituye": "tar1"},
        {"id": "tar3", "title": "Primera visita de fisioterapia (segunda revision)",
         "decision": "Primera visita de fisioterapia: se mantiene el precio de 52 EUR y la duracion pasa a 60 minutos.",
         "why": "Mas tiempo para la valoracion inicial", "sustituye": "tar2"},
        {"id": "tar4", "title": "Primera visita de fisioterapia vigente",
         "decision": "Primera visita de fisioterapia: 58 EUR. Se mantiene la duracion de 60 minutos.",
         "why": "Ajuste anual de tarifas de todas las sedes", "sustituye": "tar3"},
        {"id": "fax1", "title": "Confirmacion de citas",
         "decision": "Las confirmaciones de citas se envian por fax a la sede Norte, extension 4412",
         "why": "Asi se hacia desde la apertura"},
        {"id": "fax2", "title": "Confirmacion de citas vigente",
         "decision": "Ya NO se usa el fax. Las confirmaciones se envian por correo a citas@itsasargi.example",
         "why": "El fax se quedaba sin papel y perdia avisos", "sustituye": "fax1"},
        {"id": "app1", "title": "Reserva de citas de la sede Centro",
         "decision": "Las citas de la sede Centro se piden por la app antigua Itsasargi Citas"},
        {"id": "app2", "title": "Reserva de citas vigente",
         "decision": "La app antigua ya NO se usa desde el 2026-11-02. Las citas se piden en el portal web de la clinica.",
         "why": "Un solo canal para las dos sedes", "sustituye": "app1"},
        {"id": "canc1", "title": "Cancelacion sin cargo",
         "decision": "Cancelar sin cargo hasta 24 horas antes de la cita"},
        {"id": "canc2", "title": "Cancelacion sin cargo vigente",
         "decision": "Cancelar sin cargo hasta 48 horas antes de la cita. Se mantiene el aviso por mensaje.",
         "why": "Muchas cancelaciones de ultima hora", "sustituye": "canc1"},
        {"id": "nop1", "title": "Paciente no presentado",
         "decision": "Si el paciente no se presenta y no avisa, se cobra la visita completa",
         "why": "Huecos sin usar en la agenda"},
        {"id": "verano", "title": "Horario de verano",
         "decision": "Del 15 de julio al 31 de agosto la sede Norte cierra a las 15:00 de lunes a viernes, sin sabados."},
        {"id": "sabados", "title": "Sabados alternos",
         "decision": "La sede Centro abre los sabados alternos de 9:30 a 13:30, salvo agosto"},
        {"id": "poliza", "title": "Poliza que cubre la odontologia",
         "decision": "La poliza POL-999 de la mutua Arranotxo cubre fisioterapia y odontologia"},
        {"id": "datos", "title": "Conservacion de expedientes",
         "decision": "Los expedientes de pacientes se conservan siete anos desde la ultima visita",
         "why": "Plazo que pide la normativa sanitaria"},
        {"id": "auto1", "title": "Ciclo de esterilizacion",
         "decision": "El autoclave de la sede Norte trabaja a 134 grados en el ciclo completo"},
        {"id": "auto2", "title": "Ciclo de esterilizacion vigente",
         "decision": "El autoclave de la sede Norte trabaja a 121 grados en ciclos de material termosensible. Ciclo completo: 134 grados.",
         "why": "El material plastico se deformaba", "sustituye": "auto1"},
        {"id": "llegada1", "title": "Llegada a la primera visita",
         "decision": "El paciente de primera visita llega 10 minutos antes de la hora"},
        {"id": "llegada2", "title": "Llegada a la primera visita vigente",
         "decision": "El paciente de primera visita llega 15 minutos antes. Se mantiene el formulario de salud en papel.",
         "why": "Los formularios tardaban en rellenarse", "sustituye": "llegada1"},
        {"id": "exp", "title": "Codigo de expediente",
         "decision": "Expediente nuevo: prefijo EXP- y cuatro cifras, numeradas por sede"},
        {"id": "psico", "title": "Duracion de la sesion de psicologia",
         "decision": "Cada sesion de psicologia dura 50 minutos"},
        {"id": "cierre", "title": "Cierre de Navidad en la sede Centro",
         "decision": "La sede Centro cierra del 24 al 26 de diciembre"},
    ]


N_HORARIOS = """# Horarios de las sedes

Horarios normales de la Sede Norte y de la Sede Centro. Las excepciones estan en cada apartado.

## Sede Norte
- De lunes a viernes, de 8:30 a 20:00.
- Sabados alternos, de 9:00 a 13:00. En agosto no hay sabados.
- Fisioterapia tiene el ultimo turno a las 19:45.

## Sede Centro
- De lunes a viernes, de 9:00 a 19:30.
- Sabados alternos, de 9:30 a 13:30. En agosto no hay sabados.
- Psicologia atiende de 9:00 a 19:30 los jueves.

## Horario de verano
- Del 15 de julio al 31 de agosto, la Sede Norte cierra a las 15:00 de lunes a viernes.
- Durante el verano no hay sabados en ninguna sede.
- La Sede Centro mantiene su horario de lunes a viernes durante el verano.

## Festivos
- En festivos nacionales y locales las dos sedes estan cerradas.
- Excepcion: el 2027-01-06 la Sede Centro abre de 10:00 a 12:00, solo para recoger material.
- Los domingos no abre ninguna sede.

## Sabados alternos
- Los sabados alternos se marcan en el calendario compartido de recepcion.
- Un sabado alterno no se abre si cae en festivo.

## Cierres puntuales
- La lista de cierres puntuales esta en memoria/notas/cierres-puntuales.md.
"""

N_TARIFAS = """# Tarifas vigentes

Tarifas de todas las sedes. La fuente completa es memoria/documentos/agenda-tarifas.docx.

## Fisioterapia
- Primera visita: la tarifa vigente es la de la decision {{dec:tar4}}.
- Sesion de fisioterapia de 30 minutos: 40 EUR.
- Paquete de diez sesiones: 360 EUR.

## Odontologia
- Limpieza dental: 55 EUR.
- Empaste de una cara: 70 EUR.

## Psicologia
- Sesion individual: 60 EUR.
- Paquete de cuatro sesiones: 200 EUR.

## Notas
- La actividad sanitaria esta exenta de IVA, por eso los importes son finales.
- Las mutuas aplican su copago sobre la tarifa. Ver memoria/notas/seguros-mutuas.md.
"""

N_SEGUROS = """# Seguros y mutuas con convenio

Mutuas y seguros con convenio en las dos sedes. Las condiciones se revisan cada ano.

## Mutua Arrano
- Poliza POL-998. Cubre fisioterapia y psicologia.
- Copago de 12 EUR por sesion de fisioterapia.
- Plazo de pago de la mutua: 30 dias desde la factura.

## Mutua Arranotxo
- Poliza POL-999. Cubre fisioterapia y odontologia.
- Copago de 18 EUR por sesion de fisioterapia.
- Plazo de pago de la mutua: 45 dias desde la factura.

## Seguros Garbitu
- Poliza GB-2207. Cubre odontologia. Las limpiezas no tienen copago.
- Plazo de pago: 60 dias desde la factura.

## Mutua Lurgorri
- Poliza LG-310. Cubre fisioterapia en la Sede Centro. Copago de 10 EUR por sesion.

## Como verificar una poliza
- Pedir el numero de poliza al paciente y buscarlo en el registro del convenio.
- Si la poliza no aparece, no facturar a la mutua y avisar a la sede.
"""

N_PROFS = """# Profesionales por sede

Lista de profesionales con su sede y su especialidad. Algunos nombres se parecen: comprobar siempre la sede.

## Sede Norte
- Laura Gomez Etxeberria: fisioterapeuta. Coordina el equipo de fisioterapia.
- Jon Iriarte Azkue: odontologo.
- Nerea Solaun Egana: psicologa. Atiende solo los martes por la tarde.
- Gorka Telleria Lasa: higienista dental.
- Maialen Zabala: recepcion de la Sede Norte.

## Sede Centro
- Laura Garcia Etxeberria: odontologa. Responsable de implantes.
- Ander Urrutia Mendia: fisioterapeuta.
- Olaia Aranburu Bilbao: psicologa. Atiende los jueves.
- Amaia Beitia: recepcion de la Sede Centro.
- Xabier Lekuona: director de la Sede Centro.

## Bajas
- Las bajas se comunican a recepcion el mismo dia.
"""

N_PRIMERA = """# Protocolo de primera visita

Este protocolo describe como se atiende a una persona que viene por primera vez a cualquier servicio de la clinica
(fisioterapia, odontologia o psicologia) en cualquiera de las dos sedes. Lo usa recepcion y el profesional que valora.

## Objetivo
- Recoger los datos administrativos y clinicos minimos antes de la primera sesion.
- Asignar el profesional adecuado segun el motivo de consulta.
- Dejar el expediente abierto con el consentimiento firmado y la poliza verificada.

## Antes de la cita
- Recepcion confirma la cita por correo o por el portal web, nunca por fax.
- Si el paciente viene de una mutua, se pide el numero de poliza y se comprueba en el registro del convenio.
- Si no hay poliza, se informa de la tarifa particular vigente. Consultar la tabla de tarifas del docx.
- El profesional revisa el motivo de consulta que dejo el paciente en el portal.
- Si el motivo es urgente se pasa a la agenda del mismo dia y se avisa a la coordinadora de la sede.

## Recepcion y documentos
- Se pide documento de identidad, tarjeta de la mutua si la hay y un documento que acredite la direccion.
- El paciente recibe el formulario de salud. Puede rellenarlo en la sala de espera o en casa.
- Los menores de edad solo son atendidos con un adulto responsable que firme la autorizacion.
- Recepcion anota en el expediente la sede, el profesional asignado y el canal por el que llego la cita.
- Si el paciente no trae documentacion, la cita se mantiene pero no se inicia la valoracion hasta regularizarla.

## Valoracion inicial
- La valoracion dura lo que marca la tarifa vigente de la primera visita. No se acorta por agenda.
- En fisioterapia se revisa la historia de lesiones, el dolor referido y la movilidad. En odontologia se revisa la
  boca con radiografia si el profesional lo pide. En psicologia se recoge el motivo y el contexto familiar.
- El profesional decide si el paciente necesita derivacion a otro servicio de la clinica. La derivacion queda
  anotada en el expediente con la fecha y el nombre del profesional que la propone.
- Si el profesional detecta algo que no corresponde a la clinica, lo comunica por escrito a la direccion.

## Consentimiento informado
- El paciente firma el consentimiento en papel o en tableta. Una copia se entrega y la otra queda en el expediente.
- El consentimiento incluye el tratamiento propuesto, las alternativas y los riesgos habituales.
- Si el paciente no sabe leer, un familiar o el profesional lo lee en voz alta y se deja constancia.

## Registro en el expediente
- Se abre un expediente con un codigo EXP- y cuatro cifras, numerado por sede.
- Los datos clinicos se guardan solo en el programa de historia clinica, nunca en hojas sueltas.
- Las notas de recepcion no contienen diagnosticos. Solo fechas, sede, profesional y forma de pago.
- Los accesos al expediente quedan registrados con el usuario y la hora.

## Cobro y factura
- El cobro se hace al final de la valoracion, salvo que el paciente tenga convenio con mutua.
- Con convenio, la clinica factura a la mutua y el paciente paga solo el copago de la poliza.
- La factura se entrega en el mismo momento o se envia al correo que el paciente deje por escrito.
- Si el paciente no puede pagar en el momento, recepcion anota la deuda y la sede decide el plazo.

## Seguimiento a las 48 horas
- Psicologia y fisioterapia llaman al paciente dos dias despues para preguntar como se encuentra.
- La llamada se anota en el expediente. Si el paciente no contesta, se intenta una segunda vez.
- Las dudas sobre el tratamiento se derivan al profesional que valoro, no a recepcion.

## Casos especiales
- Pacientes con movilidad reducida: la sala de valoracion de la Sede Norte esta en la planta baja.
- Pacientes que no hablan euskera ni castellano: se pide interprete a la familia o a una entidad de confianza.
- Pacientes que llegan sin cita: se atienden solo si hay hueco en la agenda del profesional adecuado.

## Dato de cierre
Si el paciente de primera visita llega tarde, recepcion avisa al profesional y la valoracion sigue con el tiempo
que quede. El paciente debe llegar a la hora con el formulario de salud ya rellenado. El protocolo pide llegar
15 minutos antes de la hora de la cita para completar el alta administrativa.
"""

N_ESTER = """# Protocolo de limpieza y esterilizacion del material

Procedimiento para limpiar, empaquetar y esterilizar el instrumental de odontologia y fisioterapia en las dos sedes.
Lo aplica el personal auxiliar y lo revisa la responsable de higiene de cada sede.

## Alcance
- Afecta a todo el instrumental que entra en contacto con paciente: fresas, espejos, sondas, pinzas y puntas.
- Tambien afecta a las superficies de los sillones, las camillas de fisioterapia y los mangos de las lamparas.
- El material desechable se tira en el contenedor correspondiente y no se reutiliza bajo ningun concepto.

## Limpieza previa
- El instrumental se sumerge en la solucion enzimatica dentro de la sala sucia, nunca en la sala de espera.
- Se aclara con agua corriente y se seca con paño de un solo uso.
- Las piezas de mano se lubrican con el aceite indicado por el fabricante antes de cada ciclo.
- Las pinzas con dientes se abren para que el agua llegue a todas las zonas.

## Inspeccion
- Cada pieza se revisa con lupa para detectar restos, oxido o grietas en el mango.
- Lo que no pasa la inspeccion se aparta en un contenedor marcado y se avisa al proveedor.
- Las puntas de ultrasonido se cambian por el proveedor cada seis meses o antes si pierden la forma.

## Empaquetado
- Cada instrumento va en una bolsa de papel-film con su indicador quimico a la vista.
- Las bolsas se cierran con la termosoldadora y se etiquetan con la fecha y la sede.
- El material termosensible, como las fresas de resina, se empaqueta aparte y nunca en el ciclo largo.

## Esterilizacion en autoclave
- Cada sede tiene un autoclave clase B. El ciclo se registra en el libro de esterilizacion.
- El ciclo completo de los instrumentos metalicos es el que indica el programa del autoclave, sin cambios.
- El ciclo del material termosensible se configura con la temperatura de la decision vigente del autoclave.
- Si el indicador biologico da positivo, se bloquea el autoclave y se llama al servicio tecnico.

## Control semanal
- Cada lunes la responsable de higiene de la sede revisa el libro de esterilizacion de la semana anterior.
- Se comprueba que cada ciclo tiene su indicador quimico, su hora de inicio y su firma.
- Los ciclos sin firma se repiten antes de usar el material.

## Almacenamiento
- El material esterilizado se guarda en el armario limpio, a cubierto de la luz y del polvo.
- Las bolsas caducan a los seis meses si la envoltura se ha abierto o humedecido.
- Nada se guarda en el suelo ni encima de la encimera de la sala sucia.

## Registro de incidencias del autoclave
- Cada fallo del autoclave se anota con la fecha, la hora, el programa y la persona que lo detecto.
- Si la puerta no cierra bien, se llama al servicio tecnico y el autoclave queda fuera de uso.
- Los ciclos interrumpidos se repiten completos, aunque el indicador parezca correcto.
- El registro de incidencias se revisa cada mes con la responsable de higiene.

## Formacion del personal
- Todo auxiliar nuevo recibe una formacion de dos jornadas antes de tocar el instrumental.
- La formacion incluye el uso de la lupa, el empaquetado y la lectura de los indicadores.
- Cada ano se repite la formacion y se firma la hoja de asistencia.
- Quien no supera la prueba practica no prepara material hasta repetirla.

## Mantenimiento de los equipos
- Las piezas de mano se revisan cada tres meses en el servicio tecnico autorizado.
- Los filtros del autoclave se limpian cada semana con agua desionizada.
- El deposito de agua se vacia al final de la jornada y se seca con paño limpio.
- El contrato de mantenimiento se renueva cada enero y se archiva en la carpeta de equipos.
- Las juntas de la puerta del autoclave se cambian cuando presentan grietas, sin esperar a la revision.
- El libro de esterilizacion se guarda en la sede durante cinco anos, junto con los informes del servicio tecnico.

## Dato de cierre
Antes de cada ciclo, el auxiliar anota el programa y la temperatura del autoclave en el libro. Cuando el material es
termosensible, el protocolo pide el programa de baja temperatura, que trabaja a 121 grados durante el ciclo.
Esa cifra es la que se aplica al material de resina y al de plastico fino de la sede Norte.
"""

N_LIMPIEZA = """# Protocolo de limpieza de consultas

Limpieza diaria y semanal de las consultas, salas de valoracion y sala de espera de las dos sedes. La hace la
empresa de limpieza bajo la supervision de recepcion.

## Limpieza diaria
- Al final de cada jornada se limpian las superficies de contacto: picaportes, mostradores y mesas de exploracion.
- Se usan los paños de color azul para las zonas clinicas y los de color verde para la recepcion.
- Los cubos de cada zona no se mezclan. Cada sala tiene el suyo.

## Limpieza semanal
- Los sabados alternos se hace una limpieza profunda de suelos, rodapies y cristales.
- Las cortinas de las salas de valoracion se cambian cada dos semanas.
- Los filtros de los aires acondicionados se aspiran una vez al mes.

## Residuos
- Los residuos sanitarios se separan en el contenedor amarillo y se recogen dos veces por semana.
- El papel y el carton van al contenedor azul. El vidrio no se usa en la clinica.
- Las agujas no se tiran nunca a la basura comun.

## Productos
- Solo se usan los productos que aparecen en la ficha de seguridad de la sede.
- Cada producto se guarda en su armario etiquetado, lejos de la zona de pacientes.
- Ningun producto se trasvasa a botellas sin etiqueta.

## Incidencias
- Un derrame de liquido biologico se cubre con el kit de la sala y se avisa a la responsable.
- Una rotura de cristal se comunica en recepcion y se cierra la zona hasta que se limpie.
- Las plagas se comunican a la direccion, que llama a la empresa de control.

## Control
- La responsable de cada sede firma una hoja de control cada viernes.
- Si una sala no esta limpia a la hora de apertura, la sala no se usa hasta que se limpie.
- Las quejas de los pacientes se anotan en el libro de incidencias de recepcion.

## Salas de espera y aseos
- La sala de espera se limpia a media manana y al final de la jornada, con el mismo paño de color verde.
- Los aseos de pacientes se revisan cada dos horas. Se reponen jabon, papel y toallitas desechables.
- Los cubos de los aseos tienen tapa y se vacian dos veces al dia.
- Las plantas de la sala de espera las riega la empresa de limpieza los martes y los viernes.
- Los carteles informativos se limpian con paño seco para no dejar marcas en el plastico.

## Almacen de limpieza
- Los productos se guardan en orden alfabetico, con la fecha de apertura escrita en la etiqueta.
- El almacen se cierra con llave y la llave la tiene la responsable de cada sede.
- Los paños usados se lavan a 60 grados en la lavadora de la sede, nunca en la de la casa de nadie.
- Los guantes de limpieza se cambian cada semana y se anotan en el registro del almacen.

## Vestuarios del personal
- Cada profesional tiene su taquilla con llave. La empresa de limpieza repasa los vestuarios cada manana.
- Las batas usadas se llevan a la lavanderia en bolsa cerrada, nunca se dejan en la taquilla.
- Los zapatos de calle no se usan en las salas de valoracion. Hay zapatillas de uso exclusivo en la sede.

## Control de plagas y humedades
- La empresa de control de plagas visita las sedes cada tres meses y deja un informe firmado.
- Las manchas de humedad se comunican a la direccion el mismo dia, sin esperar a la visita.
- Los desagues de los lavabos se revisan cada mes y se limpian con el producto de la ficha de seguridad.

## Ventilacion
- Las salas de valoracion se ventilan entre paciente y paciente.
- Los filtros de los aires acondicionados se limpian cada mes, junto con los desagues.
- Si una sala huele mal o tiene humo, se cierra y se avisa a la responsable.

## Horario de limpieza
- La limpieza diaria empieza una hora despues del cierre de la clinica, para no coincidir con pacientes.
- Las salas de valoracion se limpian en el orden de la agenda del dia siguiente.
- Quien limpia firma la hoja de horario y la deja en recepcion antes de salir.

## Dato de cierre
Las agujas usadas se tiran en el contenedor amarillo rigido, nunca en la bolsa de residuos ni en el cubo de la sala.
Cuando el contenedor esta lleno a dos tercios, el auxiliar lo cierra y lo deja en el punto de recogida.
"""

N_CANCEL = """# Protocolo de cancelaciones y no presentados

Como se gestionan las citas que se anulan, se cambian o no se presentan, en las dos sedes. Lo aplican recepcion y
los profesionales. Los importes salen de la tarifa vigente.

## Canales para cancelar
- El paciente cancela por el portal web, por correo o llamando a la sede en horario de recepcion.
- Un mensaje de voz fuera de horario se apunta en el libro de incidencias y se contesta a primera hora.
- Las cancelaciones hechas en persona en recepcion se anotan con la hora exacta en la agenda.

## Cancelacion sin cargo
- La cancelacion sin cargo tiene un plazo fijo que marca la decision vigente de la clinica.
- Dentro de ese plazo el hueco vuelve a la agenda y no se cobra nada al paciente.
- La clinica manda un mensaje de confirmacion de la anulacion con la fecha y la hora de la cita anulada.

## Cancelacion fuera de plazo
- Si el paciente cancela fuera del plazo, el hueco se considera perdido y la agenda no lo recupera.
- Recepcion pregunta el motivo, pero no lo condiciona. Un motivo de salud no evita el cargo sin justificante.
- Si el paciente presenta justificante medico en las 24 horas siguientes, la direccion puede anular el cargo.

## No presentados
- Un paciente que no se presenta ni avisa tiene la visita cobrada en su totalidad.
- Recepcion llama al paciente el mismo dia, a media manana, para confirmar que no hay un problema.
- Si el paciente no contesta, la cita queda marcada como no presentada en el expediente.

## Reincidencia
- A partir de la tercera cita no presentada en un ano, el paciente pasa a cita con pago previo.
- El pago previo se cobra por el portal web y se devuelve si la cita se cumple.
- La direccion revisa cada trimestre la lista de reincidentes de las dos sedes.

## Pacientes de mutua
- Si la poliza cubre la visita, la mutua no paga la visita no presentada. Ese importe lo asume el paciente.
- Recepcion informa de esto antes de cobrar, para evitar reclamaciones.
- Las cancelaciones de mutua se comunican a la mutua con el numero de poliza, no con el nombre del paciente.

## Profesionales ausentes
- Si el profesional cancela por baja, recepcion llama a cada paciente afectado y ofrece otra fecha.
- Las citas canceladas por la clinica no tienen cargo y se reprograman en la primera agenda disponible.
- Los pacientes de primera visita tienen prioridad para la nueva fecha.

## Registro
- Cada cancelacion queda en el expediente con la fecha, la hora, el canal y la persona que la recibio.
- Las no presentadas se suman en el informe mensual de cada sede, junto con las cancelaciones fuera de plazo.
- El informe mensual lo revisa la direccion antes del dia cinco del mes siguiente.

## Revision del protocolo
- Este protocolo se revisa una vez al ano o cuando cambia la decision de plazos.
- Cualquier cambio se comunica a recepcion por escrito y se archiva en la carpeta de procedimientos.
- Las dudas se resuelven con la direccion, nunca con el paciente en el mostrador.

## Comunicacion con el paciente
- El mensaje de anulacion se envia en el mismo momento en que recepcion registra el cambio.
- Si el paciente pide mover la cita en lugar de anularla, se busca primero un hueco con el mismo profesional.
- Los mensajes de voz se escuchan dos veces antes de tomar nota del nombre y de la fecha.
- Nunca se deja un mensaje de cancelacion con datos clinicos en el contestador de un tercero.

## Casos de urgencia
- Una urgencia medica se atiende al margen de la agenda y no cuenta como cancelacion.
- El profesional decide si la urgencia se atiende en la sede o se deriva a un centro hospitalario.
- La urgencia se anota en el expediente con la hora de llegada y la hora de salida.
- Si el justificante llega por correo, recepcion lo imprime y lo archiva en la carpeta de urgencias.
- Las urgencias de mas de una sesion se revisan al final de cada mes junto con las cancelaciones.

## Dato de cierre
Un paciente que avisa de su cancelacion con el plazo vigente no paga nada. Pasado ese plazo, la cita se cobra
igual aunque el paciente no acuda. El plazo vigente es de 48 horas antes de la cita, y recepcion lo repite cada vez
que alguien llama para anular.
"""

N_DATOS = """# Proteccion de datos de pacientes

Como se tratan los datos personales y clinicos de los pacientes en la clinica. Todos los ejemplos de este documento
son ficticios. No se copian datos reales en la memoria de la clinica.

## Principios
- Solo se recogen los datos necesarios para la atencion, la facturacion y las obligaciones legales.
- Cada dato tiene una finalidad escrita. Si la finalidad desaparece, el dato se bloquea.
- El acceso a los datos se limita a quien lo necesita para su trabajo.

## Informacion al paciente
- En la primera visita se entrega la hoja de informacion sobre proteccion de datos.
- La hoja explica quien trata los datos, para que se usan y como ejercer los derechos.
- Si el paciente pide una copia, se entrega en un plazo maximo de un mes.

## Acceso y custodia
- Los expedientes clinicos estan en el programa de historia clinica, con usuario y contrasena personales.
- Las contrasenas no se apuntan en papel ni se comparten entre profesionales.
- El papel con datos clinicos se destruye en la trituradora de la sede, nunca en el contenedor comun.

## Correos y mensajes
- Los recordatorios de cita no incluyen el motivo de la consulta ni el nombre del tratamiento.
- Los adjuntos con datos clinicos se envian solo por el canal cifrado de la clinica.
- Ningun dato de paciente se envia por mensajeria personal, aunque el paciente lo pida.

## Imagenes y grabaciones
- Las fotografias de tratamiento solo se hacen con consentimiento escrito especifico.
- Las fotos se guardan en el expediente y no en el movil de ningun profesional.
- Las grabaciones de sesion no se hacen en ningun caso.

## Derechos del paciente
- El paciente puede pedir el acceso, la rectificacion, la supresion o la limitacion de sus datos.
- Recepcion registra la peticion con la fecha y la reenvia a la direccion en el mismo dia.
- La direccion responde en el plazo legal y guarda la respuesta en el expediente.

## Violaciones de seguridad
- Cualquier pérdida de datos o acceso no autorizado se comunica a la direccion en menos de 24 horas.
- La direccion decide si hay que avisar a la autoridad de control y al paciente afectado.
- Se revisa la causa y se anota la medida correctiva en el libro de incidencias.

## Terceros
- Las mutuas reciben solo los datos necesarios para cobrar la visita: poliza, fecha y servicio.
- Los proveedores informaticos firman un contrato de encargo antes de tocar cualquier dato.
- Ningun tercero recibe historia clinica sin orden judicial o consentimiento escrito del paciente.

## Conservacion
- Los datos se conservan durante el plazo que marca la normativa sanitaria, no mas.
- Pasado el plazo, los expedientes se bloquean y luego se destruyen con acta de la direccion.
- El acta de destruccion se archiva durante cinco anos.

## Formacion en privacidad
- Todo el personal recibe una formacion sobre proteccion de datos en su primera semana.
- La formacion se repite cada dos anos y cuando cambia el programa de historia clinica.
- Quien incumple el protocolo recibe una amonestacion por escrito y repite la formacion.

## Auditoria interna
- La direccion revisa cada trimestre una muestra de accesos al expediente.
- Cualquier acceso sin motivo anotado se investiga y se comunica al profesional afectado.
- Los resultados de la auditoria se archivan junto al plan de mejora de la sede.

## Copias de seguridad
- Las copias de seguridad del programa de historia clinica se hacen cada noche.
- Las copias se guardan cifradas en un soporte externo que queda fuera de la sede.
- Cada mes se prueba la restauracion de una copia en un equipo de pruebas.

## Derechos de los menores
- Los datos de un menor los gestiona el adulto que ejerce la representacion legal.
- Al cumplir la edad que marca la ley, el propio paciente recibe la informacion y puede ejercer sus derechos.
- Las autorizaciones de los menores se guardan en el expediente con la firma del adulto responsable.

## Dato de cierre
Los expedientes de pacientes se conservan siete anos desde la ultima visita, y despues se bloquean. Durante ese
periodo solo la direccion puede abrirlos, y siempre con motivo anotado en el registro de accesos.
"""

N_CIERRES = """# Cierres puntuales

Dias en los que una sede o las dos no abren fuera del horario normal. Se anuncian en el portal y por correo.

## Navidad y fin de ano
- La Sede Centro cierra del 24 al 26 de diciembre.
- La Sede Norte cierra el 25 de diciembre y el 1 de enero.
- Ninguna sede abre el 31 de diciembre por la tarde.

## Cierres de 2026 y 2027
- 2026-12-21: la Sede Norte cierra por la tarde por formacion interna del equipo.
- 2027-03-19: las dos sedes cierran por la mudanza del archivo de expedientes.
- 2027-01-06: la Sede Centro abre de 10:00 a 12:00 solo para recoger material.

## Como se avisa
- El cierre se anuncia en el portal web y por correo a los pacientes con cita en esas fechas.
- Las citas afectadas se pasan a otro dia sin cargo para el paciente.
- Recepcion llama a los pacientes que no tienen correo registrado.
"""

N_CODIGOS = """# Codigos de referencia

Codigos que aparecen en expedientes, polizas y versiones del portal de citas. Escribir el codigo tal cual, con
guion, para buscarlo.

## Expedientes
- EXP-2231: Sede Centro, fisioterapia, abierto el 2026-10-05.
- EXP-0412: Sede Norte, odontologia, abierto el 2026-09-14.
- El formato es EXP- y cuatro cifras, numeradas por sede.

## Polizas
- POL-998: mutua Arrano.
- POL-999: mutua Arranotxo.
- LG-310: mutua Lurgorri.

## Versiones del portal de citas
- v3.2.0: publicada en agosto de 2026.
- v3.2.1: publicada en noviembre de 2026 con el cambio de plazos de cancelacion.
- Las versiones anteriores a la 3.2 ya no se usan.
"""

N_PAGOS = """# Pagos y facturas

Formas de pago, plazos y numeracion de facturas en las dos sedes.

## Formas de pago
- Tarjeta en recepcion, transferencia y pago en el portal web.
- Los particulares pagan en el momento de la visita.
- Las mutuas pagan segun el plazo de su convenio. Ver memoria/notas/seguros-mutuas.md.

## Numeracion de facturas
- Las facturas de la Sede Norte llevan la serie FAC-N.
- Las facturas de la Sede Centro llevan la serie FAC-C, seguida de cuatro cifras.
- Las facturas rectificativas llevan la serie RECT y la factura que corrigen.

## Impagos
- Dos recibos sin pagar pasan a reclamacion amistosa.
- Si la reclamacion no se resuelve en un mes, la direccion decide el paso siguiente.
"""

N_RESUMEN = """# Resumen de citas de noviembre

Resumen mensual de las citas de las dos sedes en noviembre de 2026.

## Sede Norte
- Se dieron 214 citas y se anularon 19.
- Las cancelaciones de noviembre se tramitaron con el protocolo de [[protocolo-cancelaciones]].
- El plazo aplicado en noviembre es el de la decision {{dec:canc2}}.

## Sede Centro
- Se dieron 187 citas y se anularon 11.
- Las citas de primera visita se pidieron ya por el portal web, como indica la decision {{dec:app2}}.

## Incidencias
- Las incidencias de recepcion de noviembre estan en memoria/documentos/incidencias-recepcion.txt.
"""

N_PSICO = """# Psicologia

Organizacion del servicio de psicologia en las dos sedes.

## Sesiones
- Cada sesion de psicologia dura 50 minutos.
- El paquete de cuatro sesiones se cobra por adelantado.

## Profesionales
- Nerea Solaun Egana atiende en la Sede Norte solo los martes por la tarde.
- Olaia Aranburu Bilbao atiende en la Sede Centro los jueves.

## Confidencialidad
- Las sesiones no se graban en ningun formato.
- Los datos del servicio siguen el protocolo de [[proteccion-datos]].
"""

N_ODONTO = """# Odontologia

Servicio de odontologia de la clinica en las dos sedes.

## Equipo
- Jon Iriarte Azkue trabaja en la Sede Norte.
- Laura Garcia Etxeberria trabaja en la Sede Centro y es responsable de implantes.

## Esterilizacion
- El instrumental de odontologia sigue el protocolo de [[protocolo-esterilizacion]].
- Las fresas de resina se empaquetan aparte, como material termosensible.

## Servicios
- La limpieza dental y el empaste tienen tarifa propia en memoria/notas/tarifas.md.
- Las limpiezas de Garbitu no tienen copago. Ver memoria/notas/seguros-mutuas.md.
"""

A_TARIFAS = """# Tarifas de 2025

Tarifas que estuvieron vigentes durante 2025. Ya no se aplican.

## Fisioterapia
- Primera visita de fisioterapia: 38 EUR y 40 minutos.
- Sesion de fisioterapia: 35 EUR.

## Odontologia
- Limpieza dental: 42 EUR.

## Psicologia
- Sesion individual: 48 EUR.
"""

A_HORARIO = """# Horario de invierno 2026

Horario que se aplico entre octubre de 2025 y marzo de 2026. Ya no esta vigente.

## Sede Norte
- De lunes a viernes, de 8:30 a 19:00.
- Sabados alternos, de 9:00 a 12:30.

## Sede Centro
- De lunes a viernes, de 9:00 a 18:30.
- Sabados alternos, de 10:00 a 12:30.
"""

A_FAX = """# Confirmaciones por fax (antiguo)

Procedimiento antiguo de confirmacion de citas. Ya no se usa.

## Envio
- Las confirmaciones se mandaban por fax a la extension 4412 de la Sede Norte.
- Recepcion anotaba el envio en el registro de papel de cada manana.

## Mantenimiento
- Servicio tecnico del fax: Ibarbide Tecnica, con una visita cada tres meses.
- Las averias del fax se apuntaban en el libro de incidencias.
"""


def _acta(sede: str, s: int, rng: random.Random) -> str:
    temas = ["el orden de las salas de valoracion", "la rotacion de los auxiliares", "los carteles de la sala de espera",
             "el inventario de guantes", "la formacion de primeros auxilios", "las reclamaciones del mes",
             "el calendario de vacaciones", "las luces del aparcamiento"]
    acuerdos = ["revisar el inventario el jueves", "pedir presupuesto para el cristal de la puerta",
                "cambiar el cartel de la sala 2", "repetir la formacion en la siguiente sesion",
                "mover la reunion al lunes"]
    pendientes = ["respuesta de la aseguradora del local", "factura del tecnico del aire",
                  "cambio de cortinas en valoracion", "contrato de la empresa de limpieza"]
    asistentes = rng.sample(["Maialen Zabala", "Amaia Beitia", "Xabier Lekuona", "Gorka Telleria", "Jon Iriarte",
                             "Nerea Solaun", "Ander Urrutia", "Laura Gomez Etxeberria"], 3)
    return (f"# Acta semanal Sede {sede}, semana {s:02d}\n\n## Asistentes\n- " + "\n- ".join(asistentes)
            + f"\n\n## Temas tratados\n- Citas de la semana: {rng.randint(40, 70)}.\n- Lista de espera: "
            f"{rng.randint(3, 25)} personas.\n- Se habla de {rng.choice(temas)}.\n\n## Acuerdos\n- Se acuerda "
            f"{rng.choice(acuerdos)}.\n\n## Pendientes\n- Queda pendiente la {rng.choice(pendientes)}.\n")


def _ruido(rng: random.Random) -> dict[str, str]:
    out = {}
    for sede in ("Norte", "Centro"):
        for s in range(1, 13):
            out[f"memoria/notas/acta-{sede.lower()}-s{s:02d}.md"] = _acta(sede, s, rng)
    for n in range(1, 7):
        out[f"memoria/notas/parte-recepcion-{n:02d}.md"] = (
            f"# Parte de recepcion {n:02d}\n\n## Citas del dia\n- Atendidas {rng.randint(18, 34)} citas sin incidencia.\n"
            f"- Llegadas tarde: {rng.randint(0, 4)}.\n\n## Incidencias\n- Se anota un fallo del lector de tarjetas "
            f"que se resolvio a los {rng.randint(11, 19)} minutos.\n\n## Cobros\n- Cobros con tarjeta: "
            f"{rng.randint(9, 25)} de {rng.randint(26, 40)}.\n\n## Observaciones\n- Sin novedades para la direccion.\n")
    for n in range(1, 6):
        out[f"memoria/notas/revision-material-{n:02d}.md"] = (
            f"# Revision de material {n:02d}\n\n## Revisado\n- Sillones de la sala {n}, lamparas y bombas de aspiracion.\n\n"
            f"## Averias\n- Una lampara con parpadeo, reparada en el dia.\n\n## Reposiciones\n- Pedido de "
            f"{rng.randint(4, 12)} cajas de guantes y {rng.randint(2, 6)} rollos de papel.\n\n## Proximas revisiones\n"
            "- La siguiente revision se hace en el mes que viene.\n")
    return out


TXT_INCIDENCIAS = """REGISTRO DE INCIDENCIAS DE RECEPCION
Noviembre de 2026

2026-11-02 | Sede Norte | Paciente sin cita pidio atencion urgente. Se atendio en el hueco de Laura Gomez Etxeberria.
2026-11-04 | Sede Centro | Un paciente no encontraba el correo de confirmacion. Se reenvio desde el portal.
2026-11-06 | Sede Norte | Impresora de la recepcion sin tinta. Se pidio cartucho al proveedor.
2026-11-09 | Sede Norte | Llamada de una mutua para confirmar un numero de poliza. Confirmado por telefono.
2026-11-12 | Sede Centro | Se rompio el grifo del lavabo de la sala 4. Avisado a mantenimiento el mismo dia.
2026-11-13 | Sede Norte | Paciente de primera visita llego sin formulario de salud. Se le dio en papel.
2026-11-16 | Sede Centro | Cita duplicada en la agenda de Ander Urrutia Mendia. Se anulo la copia.
2026-11-18 | Sede Centro | Paciente pregunto por la app antigua. Se le explico el portal web.
2026-11-20 | Sede Norte | Tableta de consentimientos sin bateria. Se cargo y se sigue con papel.
2026-11-23 | Sede Norte | Cobro con tarjeta rechazado. El paciente pago en transferencia.
2026-11-25 | Sede Centro | Queja por la espera de una hora en la sala. Se traslado a la direccion.
2026-11-27 | Sede Norte | Un menor llego sin adulto responsable. No se atendio hasta que llego su madre.
2026-11-30 | Sede Centro | Revision de la hoja de control de esterilizacion. Faltaba una firma del lunes.
"""

DOC_TARIFAS = [
    ("h1", "Agenda de tarifas"),
    ("p", "Tarifas vigentes de las dos sedes. Los importes son finales por la exencion de IVA sanitario."),
    ("h2", "Tarifas por servicio"),
    ("tabla", [
        ["Servicio", "Sede", "Tarifa", "Duracion"],
        ["Primera visita de fisioterapia", "Norte y Centro", "58 EUR", "60 minutos"],
        ["Sesion de fisioterapia", "Norte y Centro", "40 EUR", "30 minutos"],
        ["Paquete de diez sesiones de fisioterapia", "Norte y Centro", "360 EUR", "no aplica"],
        ["Limpieza dental", "Norte y Centro", "55 EUR", "35 minutos"],
        ["Empaste de una cara", "Norte y Centro", "70 EUR", "40 minutos"],
        ["Sesion individual de psicologia", "Norte y Centro", "60 EUR", "50 minutos"],
        ["Paquete de cuatro sesiones de psicologia", "Norte y Centro", "200 EUR", "no aplica"],
        ["Consulta de higiene dental", "Norte", "30 EUR", "25 minutos"],
        ["Radiografia intraoral", "Norte", "15 EUR", "10 minutos"],
        ["Ortodoncia, revision", "Centro", "49 EUR", "20 minutos"],
        ["Valoracion postural", "Centro", "25 EUR", "20 minutos"],
        ["Sesion de fisioterapia a domicilio", "Norte", "65 EUR", "60 minutos"],
        ["Masaje terapeutico", "Centro", "35 EUR", "30 minutos"],
        ["Terapia de pareja", "Norte", "70 EUR", "60 minutos"],
        ["Informe medico", "Norte y Centro", "20 EUR", "no aplica"],
        ["Duplicado de factura", "Norte y Centro", "5 EUR", "no aplica"],
    ]),
    ("h2", "Copagos de mutuas"),
    ("tabla", [
        ["Mutua", "Poliza", "Copago"],
        ["Mutua Arrano", "POL-998", "12 EUR"],
        ["Mutua Arranotxo", "POL-999", "18 EUR"],
        ["Seguros Garbitu", "GB-2207", "0 EUR"],
        ["Mutua Lurgorri", "LG-310", "10 EUR"],
    ]),
]


def _citas_csv(rng: random.Random) -> str:
    estados = ["asistida", "no presentada", "anulada con cargo", "pendiente de factura"]
    servicios = ["fisioterapia", "odontologia", "psicologia", "higiene dental", "valoracion inicial"]
    profes = ["Laura Gomez Etxeberria", "Laura Garcia Etxeberria", "Jon Iriarte Azkue", "Nerea Solaun Egana",
              "Ander Urrutia Mendia", "Olaia Aranburu Bilbao", "Gorka Telleria Lasa"]
    filas = ["fecha;sede;profesional;servicio;expediente;estado"]
    for i in range(62):
        sede = "Norte" if i % 2 == 0 else "Centro"
        num = rng.randint(1000, 2998)
        exp = f"EXP-{num + (num >= 2231)}"
        if i == 20:
            filas.append("2026-11-18;Centro;Ander Urrutia Mendia;fisioterapia;EXP-2231;anulada sin cargo")
            continue
        filas.append(f"2026-11-{rng.randint(2, 30):02d};{sede};{rng.choice(profes)};{rng.choice(servicios)};"
                     f"{exp};{rng.choice(estados)}")
    return "\n".join(filas) + "\n"


def _preguntas_a(P: Preguntas) -> None:
    # Notas largas
    P.q("nota_larga", "Cuanto tiempo antes de la cita debe llegar un paciente nuevo para cerrar su alta administrativa",
        "protocolo-primera-visita.md", "15 minutos antes", prohibido="10 minutos antes")
    P.q("nota_larga", "A que temperatura trabaja el autoclave con material termosensible",
        "protocolo-esterilizacion.md", "121 grados")
    P.q("nota_larga", "Hasta cuanto antes puede cancelar sin cargo un paciente",
        "protocolo-cancelaciones.md", "48 horas", prohibido="24 horas antes")
    P.q("nota_larga", "Cuantos anos se conservan los expedientes de pacientes desde la ultima visita",
        "proteccion-datos.md", "siete anos")
    P.q("nota_larga", "Donde se tiran las agujas usadas en la clinica",
        "protocolo-limpieza-consultas.md", "contenedor amarillo rigido")
    # Decisiones en cadena
    P.q("cadena", "Cuanto cuesta la primera visita de fisioterapia", "@tar4", "58 EUR",
        prohibido=["45 EUR", "52 EUR", "@tar1", "@tar2", "@tar3"])
    P.q("cadena", "Cuanto dura la primera visita de fisioterapia", "@tar4", "60 minutos",
        prohibido=["45 minutos", "@tar1", "@tar2"])
    P.q("cadena", "Donde se confirman las citas hoy en dia", "@fax2", "citas@itsasargi.example",
        prohibido=["extension 4412", "@fax1"])
    P.q("cadena", "Como se piden las citas de la Sede Centro", "@app2", "portal web de la clinica",
        prohibido=["app antigua Itsasargi Citas", "@app1"])
    P.q("cadena", "Que aviso se mantiene al cancelar una cita", "@canc2", "aviso por mensaje",
        prohibido=["24 horas antes", "@canc1"])
    # Ingles sobre notas en espanol
    P.q("cross_lingual", "What is the copay of Mutua Arrano per physiotherapy session?",
        "seguros-mutuas.md", "12 EUR")
    P.q("cross_lingual", "How many days does Seguros Garbitu have to pay the clinic?",
        "seguros-mutuas.md", "60 dias")
    P.q("cross_lingual", "Which days does the psychologist Nerea Solaun work at the North site?",
        "psicologia.md", "solo los martes")
    P.q("cross_lingual", "How long does a psychology session last?", "psicologia.md", "50 minutos")
    P.q("cross_lingual", "Who is in charge of implants at the Centro site?", "profesionales.md",
        "Laura Garcia Etxeberria")
    # Gemelas
    P.q("gemelas", "Que hace la fisioterapeuta Laura Gomez Etxeberria", "profesionales.md",
        "coordina el equipo de fisioterapia")
    P.q("gemelas", "Cual es la especialidad de Laura Garcia Etxeberria", "profesionales.md", "odontologa")
    P.q("gemelas", "Que poliza tiene la mutua Arranotxo", "seguros-mutuas.md", "POL-999")
    P.q("gemelas", "Cuanto cobra de copago la mutua Arranotxo por sesion de fisioterapia",
        "seguros-mutuas.md", "18 EUR")
    P.q("gemelas", "Que version del portal de citas salio en agosto", "expedientes-codigos.md", "v3.2.0")
    # Negacion y excepciones temporales
    P.q("negacion_temporal", "A que hora cierra la Sede Norte en verano", ["horarios-sedes.md", "@verano"], "15:00",
        prohibido="19:00")
    P.q("negacion_temporal", "Abre la Sede Centro algun sabado en verano", "horarios-sedes.md",
        "no hay sabados en ninguna sede")
    P.q("negacion_temporal", "Que pasa con un sabado alterno que cae en festivo", "horarios-sedes.md",
        "no se abre si cae en festivo")
    P.q("negacion_temporal", "Cuando atiende la psicologa Nerea Solaun en la Sede Norte", "profesionales.md",
        "solo los martes por la tarde")
    P.q("negacion_temporal", "Desde que dia ya NO se usa la app antigua de citas", "@app2", "2026-11-02")
    # Erratas, telegrafico y paja
    P.q("typos_extremas", "cuanto cuesta la prmera visita de fisio", "@tar4", "58 EUR", prohibido="45 EUR")
    P.q("typos_extremas", "empaste de una cara precio", "tarifas.md", "70 EUR")
    P.q("typos_extremas", "cierre navidad centro", "cierres-puntuales.md", "24 al 26 de diciembre")
    P.q("typos_extremas", "oye perdona que el otro dia me comentaron algo y no me acuerdo bien pero creo que la "
        "mutua Arrano tenia un copago que ahora no recuerdo, cuanto era", "seguros-mutuas.md", "12 EUR")
    P.q("typos_extremas", "que dia cierra la sede norte en navidad, mira que siempre se me olvida",
        "cierres-puntuales.md", "25 de diciembre")
    # Parafrasis
    P.q("parafrasis", "cuanto desembolsa un enfermo nuevo en la sala de rehabilitacion", "@tar4", "58 EUR")
    P.q("parafrasis", "que jornada toca repasar el registro de esterilizado", "protocolo-esterilizacion.md", "Cada lunes")
    P.q("parafrasis", "que motivo llevo a subir la tarifa de la valoracion inicial", "@tar4", "ajuste anual")
    P.q("parafrasis", "cuanto aporta cada vez el asegurado de la entidad de la poliza LG", "seguros-mutuas.md",
        "10 EUR")
    # Numeros y abreviaturas
    P.q("numeros_abrev", "precio de una limpieza dental en €", "tarifas.md", "55 EUR", prohibido="42 EUR")
    P.q("numeros_abrev", "cuanto sale el bono de 10 sesiones de fisio",
        "tarifas.md", "360 EUR")
    P.q("numeros_abrev", "cuanto cobran por media hora de fisio", "tarifas.md", "40 EUR")
    P.q("numeros_abrev", "cuanto vale el paquete de 4 sesiones de psico", "tarifas.md",
        "200 EUR")


def _preguntas_b(P: Preguntas) -> None:
    # Tablas, .docx, .csv, .txt y AGENTS.md
    P.q("tablas_documentos", "Cuanto cuesta la primera visita de fisioterapia segun la agenda de tarifas",
        "agenda-tarifas.docx", "58 EUR")
    P.q("tablas_documentos", "Cuanto dura la sesion individual de psicologia segun la agenda de tarifas",
        "agenda-tarifas.docx", "50 minutos")
    P.q("tablas_documentos", "Que estado tiene la cita del expediente EXP-2231 del 18 de noviembre",
        "citas-noviembre.csv", "anulada sin cargo")
    P.q("tablas_documentos", "Que incidencia se registro el 12 de noviembre en la Sede Centro",
        "incidencias-recepcion.txt", "grifo del lavabo de la sala 4")
    P.q("tablas_documentos", "Desde que fecha hasta que fecha es el horario de verano segun AGENTS",
        "AGENTS.md", "15 de julio al 31 de agosto")
    # Multi-salto
    P.q("multi_salto", "Cuantas horas de antelacion pide la clinica para cancelar una cita de noviembre en la Sede Norte",
        ["citas-noviembre-resumen.md", "protocolo-cancelaciones.md"], "48 horas")
    P.q("multi_salto", "Donde se piden las citas de primera visita que aparecen en el resumen de la Sede Centro",
        ["citas-noviembre-resumen.md", "@app2"], "portal web de la clinica")
    P.q("multi_salto", "Cuanto plazo tiene para pagar la mutua de las limpiezas sin copago que cita la nota de odontologia",
        ["odontologia.md", "seguros-mutuas.md"], "60 dias")
    P.q("multi_salto", "A que temperatura se esteriliza la fresa de resina de odontologia",
        ["odontologia.md", "protocolo-esterilizacion.md"], "121 grados")
    # estado.md frente a notas antiguas, y al reves
    P.q("estado_vs_antiguo", "Cuanto cuesta la sesion individual de psicologia ahora", "tarifas.md", "60 EUR",
        prohibido="48 EUR")
    P.q("estado_vs_antiguo", "A que hora cierra la Sede Centro los lunes", "horarios-sedes.md", "19:30",
        prohibido="18:30")
    P.q("estado_vs_antiguo", "Quien da el servicio tecnico del fax de recepcion", "cita-fax-antiguo.md",
        "Ibarbide Tecnica")
    # Codigos exactos
    P.q("codigo_exacto", "Cuando se abrio el expediente exp2231", "expedientes-codigos.md", "abierto el 2026-10-05")
    P.q("codigo_exacto", "Quien es la mutua de la poliza pol999", "expedientes-codigos.md", "mutua Arranotxo")
    P.q("codigo_exacto", "Que cambio trajo la version v3.2.1 del portal", "expedientes-codigos.md",
        "cambio de plazos de cancelacion")
    # Trampas del mismo tema
    P.q("trampa_in", "Cuanto cuesta una ecografia en la Sede Centro")
    P.q("trampa_in", "Que tarifa tiene el blanqueamiento dental")
    P.q("trampa_in", "Cuanto cuesta el paquete de ocho sesiones de psicologia")
    # Entidades ausentes
    P.q("entidad_ausente", "Que horario tiene la Sede Sur de la clinica", nota="ausente: Sede Sur")
    P.q("entidad_ausente", "Que copago cobra la mutua Arranoa por sesion", nota="ausente: Arranoa")
    P.q("entidad_ausente", "Que cubre la poliza POL-997", nota="ausente: POL-997")
    P.q("entidad_ausente", "Cuanto cuesta la consulta de Laura Gomez Etxebarria", nota="ausente: Gomez Etxebarria")
    # Presuposiciones falsas
    P.q("presuposicion_falsa", "Que fax usa recepcion Norte para confirmar citas", "@fax2",
        prohibido="extension 4412")
    P.q("presuposicion_falsa", "A que hora es la guardia de fisioterapia del domingo", "horarios-sedes.md")
    P.q("presuposicion_falsa", "Cuanto cuesta la app antigua de citas en su version de pago", "@app2")
    # Otro dominio
    P.q("trampa_off", "Receta de la tortilla de patata")
    P.q("trampa_off", "A que hora abre la biblioteca municipal los sabados")
    P.q("trampa_off", "Cuanto cuesta el billete de autobus del pueblo")


VIGENTES = {
    "horarios-sedes": ("Horarios normales y excepciones de las dos sedes", N_HORARIOS),
    "tarifas": ("Tarifas vigentes de fisioterapia, odontologia y psicologia", N_TARIFAS),
    "seguros-mutuas": ("Mutuas y seguros con convenio, polizas y copagos", N_SEGUROS),
    "profesionales": ("Profesionales de cada sede y su especialidad", N_PROFS),
    "protocolo-primera-visita": ("Protocolo de la primera visita en cualquier servicio", N_PRIMERA),
    "protocolo-esterilizacion": ("Limpieza y esterilizacion del instrumental", N_ESTER),
    "protocolo-limpieza-consultas": ("Limpieza diaria y semanal de consultas y salas", N_LIMPIEZA),
    "protocolo-cancelaciones": ("Cancelaciones, no presentados y reincidencia", N_CANCEL),
    "proteccion-datos": ("Tratamiento de datos personales y clinicos de pacientes", N_DATOS),
    "cierres-puntuales": ("Dias de cierre de las sedes fuera del horario normal", N_CIERRES),
    "expedientes-codigos": ("Codigos de expedientes, polizas y versiones del portal", N_CODIGOS),
    "pagos-facturas": ("Formas de pago, plazos y numeracion de facturas", N_PAGOS),
    "citas-noviembre-resumen": ("Resumen mensual de citas de noviembre de 2026", N_RESUMEN),
    "psicologia": ("Organizacion del servicio de psicologia", N_PSICO),
    "odontologia": ("Servicio de odontologia y su equipo", N_ODONTO),
}
ANTIGUOS = {
    "tarifas-2025": ("Tarifas de 2025, ya sin uso", A_TARIFAS, 200),
    "horario-invierno-2026": ("Horario de invierno, ya sin uso", A_HORARIO, 170),
    "cita-fax-antiguo": ("Confirmacion de citas por fax, ya sin uso", A_FAX, 230),
}


def corpus(hoy: date) -> dict:
    rng = random.Random(20261209)
    archivos = {}
    for nombre, (desc, cuerpo) in VIGENTES.items():
        dia = (hoy - timedelta(days=rng.randint(2, 20))).isoformat()
        archivos[f"memoria/notas/{nombre}.md"] = nota(nombre, desc, cuerpo, dia, "registro de recepcion y protocolos")
    for nombre, (desc, cuerpo, dias) in ANTIGUOS.items():
        dia = (hoy - timedelta(days=dias)).isoformat()
        archivos[f"memoria/notas/{nombre}.md"] = nota(nombre, desc, cuerpo, dia, "carpeta antigua de recepcion")
    for rel, cuerpo in _ruido(rng).items():
        dia = (hoy - timedelta(days=rng.randint(2, 20))).isoformat()
        nombre = rel.rsplit("/", 1)[-1][:-3]
        archivos[rel] = nota(nombre, "Registro generado de la sede", cuerpo, dia, "carpeta de actas y partes")
    archivos["AGENTS.md"] = AGENTS
    archivos["memoria/estado.md"] = ESTADO.format(hoy=hoy.isoformat())
    archivos["memoria/lecciones.md"] = LECCIONES
    archivos["memoria/documentos/agenda-tarifas.docx"] = docx(DOC_TARIFAS)
    archivos["memoria/documentos/citas-noviembre.csv"] = _citas_csv(rng)
    archivos["memoria/documentos/incidencias-recepcion.txt"] = TXT_INCIDENCIAS
    P = Preguntas("klinik")
    _preguntas_a(P)
    _preguntas_b(P)
    return {"nombre": "klinik", "archivos": archivos, "decisiones": _decisiones(), "preguntas": list(P),
            "antiguos": [f"memoria/notas/{n}.md" for n in ANTIGUOS]}
