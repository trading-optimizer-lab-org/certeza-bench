"""Ampliacion v2 del corpus ortzadar: notas largas con relleno, cadena de decisiones, gemelas y trampas."""
from __future__ import annotations

from datetime import date, timedelta

from duro.comun import Preguntas, nota

RELLENO_CIERRE = """## Caja chica
La caja chica se cuenta el ultimo dia habil del mes, delante de quien este de guardia y sin ayuda de nadie mas. El efectivo se compara con el libro de gastos menores y cada ticket se pega en su hoja con la fecha y el motivo. Si el saldo no cuadra, la cantidad que falta o sobra se escribe en el propio libro, se firma y se avisa a Lorea el mismo dia. Nunca se corrige a mano una cifra ya firmada.

## Conciliacion de recibos
Los recibos domiciliados se cotejan uno a uno con el extracto de cada banco. Los que aparecen en el extracto y no en la hoja se buscan en el buzon de administracion. Si no hay factura, se pregunta al proveedor antes de volver a pagar. Los recibos de servicios de la nave se guardan juntos en una carpeta propia para que la asesoria los encuentre sin preguntar.

## Copia de seguridad
Antes de cerrar se hace una copia de la carpeta del mes en el disco externo de la oficina y otra en la nube de administracion. La copia se comprueba abriendo al menos tres archivos al azar. Si alguna copia falla, se repite en la misma jornada y se anota en la hoja de incidencias.

## Anticipos a conductores
Los anticipos dados a conductores durante el mes se restan de sus dietas del mes siguiente. Cada anticipo tiene un papel firmado por el conductor y por quien lo autorizo. Si el anticipo sigue abierto al cerrar, aparece en la hoja de gastos con la fecha en que se concedio.

## Firma del cierre
El cierre no se da por bueno hasta que Lorea firma el resumen de una sola pagina. La firma se hace en papel y se escanea junto con el resto del paquete. Si Lorea no esta, la firma la puede hacer un socio, pero solo despues de haber revisado el paquete completo.

## Archivo del cierre
Una vez mandado a la asesoria, el paquete se guarda en la carpeta del año con el nombre del mes y una nota de envio. La nota dice que se mando, a que correo y con que adjuntos. Esa misma nota sirve para responder si la asesoria pide algo otra vez, sin rehacer el paquete entero.

## Preguntas de la asesoria
La asesoria suele preguntar por facturas sin fecha de pago, por cobros de clientes sin recibo y por tickets de gasoleo sin matricula. Las respuestas van en un documento aparte que se actualiza despues de cada cierre, con la fecha de la respuesta y el nombre de quien la dio.
"""

RELLENO_NAVE = """## Limpieza de los muelles
Los muelles se barren al final de cada jornada y se dejan libres de palets vacios. Los palets que se usan para el transporte se apilan en la zona marcada junto a la puerta, nunca delante de los extintores. La limpieza con agua se hace solo en las zonas sin cableado a la vista.

## Senalizacion exterior
Cualquier cartel o lona exterior necesita el visto bueno por escrito del arrendador antes de colocarse. Los carteles interiores de indicacion no necesitan permiso, pero no pueden tapar las salidas de emergencia ni las marcas del suelo de los muelles.

## Ventilacion y temperatura
La nave tiene dos ventanas de ventilacion en la cubierta que el arrendatario puede abrir y cerrar. Si la temperatura interior sube por encima de lo habitual en verano, se avisa al arrendador para revisar el aislamiento del tejado, que forma parte de la estructura.

## Revision de las puertas
Las puertas de los muelles se revisan cada seis meses por una empresa de mantenimiento que elige el arrendatario. Si la revision detecta un fallo de la estructura, el informe se manda al arrendador. Los gastos de la revision son del arrendatario, como dice el apartado de gastos.

## Inventario de entrada
Al entrar se hizo un inventario de las instalaciones fijas, con fotos de cada zona. Ese inventario es la referencia para la devolucion: lo que no aparece en el inventario de entrada no se puede reclamar al salir, y lo que aparece y falta se descuenta de la fianza.

## Oficina de la entreplanta
La oficina de la entreplanta la usa administracion en horario de manana. Fuera de ese horario el acceso se pide con el mismo aviso previo que para la nave, salvo que la luz de la oficina ya este encendida.

## Vecinos del poligono
Si un vecino del poligono se queja del ruido de los camiones de madrugada, administracion lo anota y responde por correo el mismo dia. Las quejas repetidas se llevan a la reunion de socios, que decide si se cambia la hora de salida.

## Averias de la instalacion electrica
Si salta un diferencial o se apaga una zona de la nave, se avisa primero a administracion y despues a un electricista autorizado. Las averias del cableado general del edificio se comunican al arrendador por correo, como las demas averias de la nave.
"""

RELLENO_PROVEEDORES = """## Documentos de cada proveedor
Cada proveedor tiene una carpeta con su contrato, sus condiciones, sus certificados y su ultima factura. La carpeta se revisa al renovar el servicio y cuando cambia la persona de contacto. Si falta algun papel, se pide por correo y se deja anotado en la ficha del proveedor, sin pagar hasta tenerlo.

## Calidad del material recibido
Si el material llega con defectos, se fotografia el lote antes de usarlo y se avisa al proveedor el mismo dia. Lo devuelto se apunta en la hoja de devoluciones con el numero de albaran. Un lote aceptado por error no se puede reclamar despues, por eso la revision de entrada la hace siempre quien recibe el material.

## Cambio de persona de contacto
Cuando un proveedor cambia de persona de contacto, administracion lo comunica al resto del equipo y actualiza la ficha. Las dudas de pedidos abiertos se resuelven con la persona anterior hasta que la nueva confirme por escrito que tiene el historial.

## Precios y subidas
Los precios se revisan al pedir presupuesto cada año. Si un proveedor sube un precio sin avisar, el pedido se retrasa hasta que lo confirme por escrito. Las subidas que se aceptan se anotan con la fecha y el motivo para compararlas despues.

## Acuerdos de confidencialidad
Los proveedores que tienen acceso a la nave o a los datos de los clientes firman un acuerdo de confidencialidad antes de empezar. El acuerdo se guarda en la carpeta del proveedor junto a su contrato y se revisa cada vez que se renueva el servicio.

## Pagos fuera de remesa
Los pagos que no pueden esperar a la remesa se hacen solo con autorizacion de Lorea y quedan apuntados en la hoja de pagos extra. Un pago fuera de remesa sin autorizacion se trata como incidencia y se comenta en la reunion de socios.
"""

RELLENO_ACCIDENTES = """## Fotos del vehiculo
Se hacen al menos cuatro fotos del vehiculo: delante, detras y los dos lados, con la matricula visible en cada una. Si hay golpe interior, tambien se fotografia el cuadro de mandos con el kilometraje. Las fotos se suben con la fecha y la hora que marque el movil, sin editarlas.

## Datos del otro conductor
Se apunta el nombre, el telefono y la matricula del otro vehiculo, y se pide una copia de su documentacion. Si el otro conductor no quiere dar datos, se anota la hora, el lugar y lo que dijo, y se avisa a la policia local antes de seguir. No se firma nada que no se haya leido entero.

## Testigos
Si hay testigos, se pide su nombre y un numero de contacto, y se apunta en el parte. Un testigo no tiene que firmar el parte amistoso, pero su version se anota tal cual la cuenta, sin corregirla.

## Comunicacion con el cliente
Si el golpe afecta a un bulto o a una entrega, el cliente recibe un aviso por correo con la hora prevista del nuevo intento. Administracion nunca promete una indemnizacion al cliente: eso lo decide el seguro despues de ver las fotos.

## Vehiculo en el taller
Cuando el vehiculo va al taller tras un golpe, el taller recibe una copia del parte y de las fotos. La hoja de reparacion se abre con la matricula y el motivo del golpe, y se cierra solo cuando el vehiculo vuelve a la ruta.

## Rutas con golpes repetidos
Cada trimestre se mira si alguna ruta o algun conductor acumula golpes. Si una ruta suma varios golpes leves, se revisa el trazado con el conductor antes de cambiar nada. El resultado se escribe en el acta del trimestre y se lleva a la reunion de socios.

## Formacion tras un golpe grave
Despues de un golpe grave, el conductor hace una sesion de conduccion con el responsable de flota antes de volver a salir. La sesion queda apuntada en su ficha junto con el parte y las fotos, y no tiene coste para el conductor.

## Parte en blanco de reserva
El parte amistoso en blanco de la guantera es la reserva para el golpe siguiente. Si el conductor lo usa, pide la reposicion a administracion en la misma semana y no sale a la ruta sin parte. El parte usado se escanea antes de entregar el original en la oficina.
"""

RUTAS_NORTE = """# Rutas de la zona norte

Las dos rutas de la zona norte salen los martes y los viernes desde la nave. Cada una tiene su hoja de paradas y su hora de salida.

## Norte-1
Sale a las 6:10 desde el muelle 1 y tiene 37 paradas en los barrios bajos de Arbe y en el poligono norte. Es la ruta que se reparte primero, porque los clientes de la zona piden entrega antes de las 9:00.

## Norte-2
Sale a las 7:40 desde el muelle 2 y tiene 52 paradas, casi todas en la zona alta. Las paradas de la zona alta se hacen en el orden de la hoja, sin cambios, porque el portero de la urbanizacion solo abre en ese orden.

## Tope de carga
Las dos rutas cargan hasta el tope de bultos por furgoneta vigente, que es el de la decision {{dec:bul4}}. Si el tope baja, la hoja de paradas se reparte de nuevo entre las dos rutas.
"""

CONDUCTORES_NUEVOS = """# Conductores incorporados en 2026

## Oihane Lasa
Entro el 2026-09-01. Hizo sus dos primeras semanas acompañada de un conductor veterano, como marca el protocolo de accidentes para los conductores nuevos. Todavia no tiene turno fijo y cubre las bajas del turno de manana.

## Oihane Lasarte
Entro el 2026-11-16. Hace la ruta Norte-2 los martes y los viernes, y el resto de la semana cubre el turno de tarde cuando hace falta. Su primer parte semanal esta en la carpeta de partes de noviembre.
"""

EXCEPCIONES_CALENDARIO = """# Excepciones del calendario de la nave

Lo normal es el horario de lunes a viernes. Estas son las excepciones que cambian las horas o los dias.

## Festivos
La nave sigue el horario normal de lunes a viernes, excepto festivos. En un festivo abre de 8:00 a 12:00 para recoger incidencias y no sale ninguna ruta de reparto.

## Verano
Del 15 de julio al 31 de agosto la nave cierra a las 12:40 de lunes a viernes. Fuera de ese periodo el cierre vuelve a la hora normal de la tarde.

## Cuota de la alarma
La cuota de la empresa de alarmas se paga el dia 1 de cada mes, salvo agosto, que se paga el dia 22. El cargo sale de la cuenta de administracion y el recibo se archiva con el de la nave.

## Revision de los cargadores
Los cargadores de los postes se revisan solo los martes, a las 9:15, con el tecnico de la empresa de carga. La revision no impide cargar los electricos esos dias, pero el poste que este en revision se deja libre hasta que termine.
"""

PALETS_MUELLES = """# Palets y muelles

## Peso por palet
El peso maximo de un palet en el muelle 2 es de 650 kg, incluido el embalaje. Un palet que pase de ese peso no se carga en la furgoneta: se separa y se avisa a administracion para repartirlo en dos viajes.

## Apilado
Los palets se apilan como mucho en dos alturas en la zona de los muelles. Los palets vacios se llevan al altillo de la nave cuando hay mas de cuatro, y el resto se queda en la zona marcada.

## Etiquetas de palet
Cada palet lleva una etiqueta con el cliente, el numero de albaran y el peso. Si la etiqueta no se lee, el palet vuelve al muelle y no sale en ruta hasta que se etiquete de nuevo.
"""

GUANTES_IBAIZABAL = """# Seguridad Ibaizabal

Proveedor de guantes de trabajo para el almacen. Los pedidos se hacen por correo a pedidos@ibaizabal.example, con el numero de cliente de la nave.

## Guantes
Cada caja de guantes trae 24 pares. Se piden en tallas M y L, nunca sueltos, y cada caja se apunta en la hoja de material con la fecha de entrada.

## Reposicion
El almacen pide reposicion cuando quedan dos cajas de cada talla. Los pedidos grandes se aprueban con Lorea, y los pequeños los hace quien este de guardia en administracion.

## Guantes danados
Si una caja llega con guantes rotos, se devuelve entera con una foto del albaran. El proveedor manda la sustitucion en el siguiente envio y la caja danada no se paga.
"""

TERMINALES_ENTREGAS = """# Terminales de entregas

Los conductores llevan un terminal para firmar cada entrega y tomar la foto del bulto.

## Modelo vigente
El modelo en uso es el Brisa T9, con lector de codigos y bateria para toda la ruta. Cada terminal lleva el numero de su vehiculo escrito en la carcasa y se carga en la nave antes de salir.

## Modelo retirado
El modelo Pelta-2 ya NO se usa desde el 2026-10-01. Los que quedan en la nave se apuntan en la hoja de material y se devuelven al proveedor cuando llegue el segundo lote.

## Sin cobertura
Si el terminal pierde la cobertura en una entrega, la firma se guarda en el propio equipo y se sube al volver a la nave. Si no se puede subir, se avisa a administracion el mismo dia.
"""

INCIDENCIAS_CLIENTES = """# Incidencias con clientes

## Bultos danados
Cuando un cliente recibe un bulto danado, se apunta en el albaran y se fotografia antes de llevarlo de vuelta. Las reclamaciones de clientes por bultos danados se tramitan segun [[reclamaciones-clientes]].

## Entregas no recibidas
Si el cliente dice que nunca recibio el bulto, se busca el escaneo de entrega del dia. Sin escaneo, la entrega se trata como fallida y se aplica la norma de clientes ausentes.

## Facturas vencidas
Los clientes con facturas vencidas no reciben entregas urgentes hasta que pagan o llegan a un acuerdo por escrito con administracion. El aviso se hace por correo antes de cortar el servicio.
"""

RECLAMACIONES_CLIENTES = """# Reclamaciones de clientes

## Plazo
El cliente tiene 4 dias habiles desde la entrega para reclamar por escrito. Pasado ese plazo la reclamacion se archiva sin tramitar, salvo que el albaran diga otra cosa.

## Documentos
La reclamacion lleva las fotos del bulto, el albaran firmado y el numero de pedido. Sin alguno de los tres, administracion pide el documento que falta y el plazo no se para.

## Respuesta
Administracion responde en el dia y Lorea firma la respuesta final cuando hay un importe en juego. Si el bulto se repone, el coste de la reposicion se anota en la hoja de incidencias.
"""

RUTA_MONTANA = """# Ruta de montana

La ruta de montana la hacen los camiones Turzo de lunes a viernes, con salida a las 5:45 desde la nave. Es la ruta mas larga de la semana y lleva siempre dos conductores.

## Sabados
Desde el 2026-10-05 la ruta de montana no sale los sabados. La decision que lo fija es {{dec:ruta-sabado}}, y no se ha vuelto a poner en marcha.
"""

REMESAS_2026 = """mes;proveedor;concepto;importe;fecha_pago
octubre;Inmobiliaria Larrun;alquiler de la nave;1.240,00;2026-10-20
noviembre;Inmobiliaria Larrun;alquiler de la nave actualizado;1.318,25;2026-11-20
octubre;Papeleria Untzueta;material de oficina;214,30;2026-10-20
noviembre;Papeleria Untzueta;material de oficina;187,05;2026-11-20
"""

DECISIONES = [
    {"id": "bul1", "title": "Tope de bultos por furgoneta y ruta",
     "decision": "Maximo 140 bultos por furgoneta y ruta, con una parada de descanso de 20 minutos a mitad de ruta",
     "why": "Primer calculo con la flota anterior"},
    {"id": "bul2", "title": "Tope de bultos por furgoneta y ruta (revision)",
     "decision": "Maximo 120 bultos por furgoneta y ruta, con una parada de descanso de 20 minutos a mitad de ruta",
     "why": "Hay retrasos por la tarde", "sustituye": "bul1"},
    {"id": "bul3", "title": "Tope de bultos por furgoneta y ruta (revision de la tarde)",
     "decision": "Maximo 110 bultos por furgoneta y ruta, con una parada de descanso de 20 minutos a mitad de ruta",
     "why": "Se suma la entrega de tarde", "sustituye": "bul2"},
    {"id": "bul4", "title": "Tope de bultos por furgoneta y ruta vigente",
     "decision": "Maximo 95 bultos por furgoneta y ruta, con una parada de descanso de 20 minutos a mitad de ruta",
     "why": "Los electricos tienen menos autonomia", "sustituye": "bul3"},
    {"id": "guardia-domingo", "title": "Guardia de administracion en domingo",
     "decision": "No hay guardia de administracion los domingos",
     "why": "Se quito en septiembre por falta de personal"},
    {"id": "ruta-sabado", "title": "Ruta de montana los sabados",
     "decision": "La ruta de montana ya no sale los sabados desde el 2026-10-05",
     "why": "Los camiones se revisan esos dias"},
]


def _hace(hoy: date, dias: int) -> str:
    return (hoy - timedelta(days=dias)).isoformat()


def extra(hoy: date) -> dict:
    archivos = {
        "memoria/notas/rutas-norte.md": nota(
            "rutas-norte", "Rutas Norte-1 y Norte-2 con sus paradas, salidas y tope de carga",
            RUTAS_NORTE, _hace(hoy, 4), "hoja de rutas"),
        "memoria/notas/conductores-nuevos.md": nota(
            "conductores-nuevos", "Conductores incorporados en 2026 y sus primeras semanas",
            CONDUCTORES_NUEVOS, _hace(hoy, 7), "administracion"),
        "memoria/notas/excepciones-calendario.md": nota(
            "excepciones-calendario", "Festivos, verano, cuota de la alarma y revision de cargadores",
            EXCEPCIONES_CALENDARIO, _hace(hoy, 12), "calendario de la nave"),
        "memoria/notas/palets-muelles.md": nota(
            "palets-muelles", "Peso maximo por palet, apilado y etiquetas",
            PALETS_MUELLES, _hace(hoy, 15), "hoja de material"),
        "memoria/notas/guantes-ibaizabal.md": nota(
            "guantes-ibaizabal", "Proveedor de guantes, cajas y reposicion",
            GUANTES_IBAIZABAL, _hace(hoy, 9), "correo del proveedor"),
        "memoria/notas/terminales-entregas.md": nota(
            "terminales-entregas", "Modelo vigente de terminal de entregas y modelo retirado",
            TERMINALES_ENTREGAS, _hace(hoy, 3), "hoja de material"),
        "memoria/notas/incidencias-clientes.md": nota(
            "incidencias-clientes", "Bultos danados, entregas no recibidas y facturas vencidas",
            INCIDENCIAS_CLIENTES, _hace(hoy, 6), "administracion"),
        "memoria/notas/reclamaciones-clientes.md": nota(
            "reclamaciones-clientes", "Plazo, documentos y respuesta de las reclamaciones",
            RECLAMACIONES_CLIENTES, _hace(hoy, 11), "procedimiento interno"),
        "memoria/notas/ruta-montana.md": nota(
            "ruta-montana", "Ruta de montana, horario y sabados",
            RUTA_MONTANA, _hace(hoy, 14), "hoja de rutas"),
        "memoria/documentos/remesas-2026.csv": REMESAS_2026,
    }
    P = Preguntas("ortzadar")
    # Cadena v1 -> v4 (descanso fijo, tope de bultos cambiante)
    P.q("cadena", "cuanto dura la parada de descanso a mitad de ruta", "@bul4", "20 minutos")
    P.q("cadena", "cuantos bultos caben como maximo en una furgoneta por ruta", "@bul4", "95 bultos",
        ["@bul1", "@bul2", "@bul3", "140 bultos", "120 bultos", "110 bultos"])
    # Cross-lingual (preguntas en ingles sobre notas en espanol)
    P.q("cross_lingual", "what is the maximum weight allowed on one pallet at bay 2", "palets-muelles.md", "650 kg")
    P.q("cross_lingual", "how many stops does route Norte-1 have", "rutas-norte.md", "37 paradas")
    P.q("cross_lingual", "at what time are the charging posts inspected", "excepciones-calendario.md", "9:15")
    # Gemelas (existen las dos con valores distintos)
    P.q("gemelas", "cuantas paradas tiene la ruta Norte-2", "rutas-norte.md", "52 paradas")
    P.q("gemelas", "desde cuando trabaja Oihane Lasarte en la empresa", "conductores-nuevos.md", "2026-11-16")
    P.q("gemelas", "cuanto pagamos de alquiler de la nave en noviembre", "remesas-2026.csv", "1.318,25")
    # Negacion temporal (excepciones)
    P.q("negacion_temporal", "a que hora abre la nave en un festivo", "excepciones-calendario.md", "8:00 a 12:00")
    P.q("negacion_temporal", "cuando se paga la cuota de la alarma en agosto", "excepciones-calendario.md", "dia 22")
    P.q("negacion_temporal", "a que hora cierra la nave en pleno verano", "excepciones-calendario.md", "12:40")
    # Erratas, telegraficas y preguntas largas con paja
    P.q("typos_extremas", "terminl pa entregas modelo ahora", "terminales-entregas.md", "Brisa T9")
    P.q("typos_extremas",
        "oye, perdona, que el otro dia me comentaron algo de los guantes y no me acuerdo bien, "
        "me puedes decir cuantos pares trae cada caja de guantes de la empresa Ibaizabal, es que tengo que pedir",
        "guantes-ibaizabal.md", "24 pares")
    P.q("typos_extremas", "palet max muelle dos kilos", "palets-muelles.md", "650 kg")
    # Multi-salto (la nota A remite a la B o a una decision)
    P.q("multi_salto", "cuantos bultos puede llevar la ruta Norte-2 como maximo",
        ["rutas-norte.md", "@bul4"], "95 bultos")
    P.q("multi_salto", "en cuantos dias habiles puede reclamar el cliente por un bulto danado",
        ["incidencias-clientes.md", "reclamaciones-clientes.md"], "4 dias habiles")
    # Presuposicion falsa (algo que no existe o se elimino)
    P.q("presuposicion_falsa", "a que hora empieza la guardia del domingo", doc="@guardia-domingo")
    P.q("presuposicion_falsa", "a que hora sale la ruta de montana los sabados", doc="@ruta-sabado")
    # Entidad ausente (codigos gemelos que no existen)
    P.q("entidad_ausente", "que hora de salida tiene la ruta Norte-3", nota="ausente: Norte-3")
    P.q("entidad_ausente", "de que turno es la furgoneta 5190 LHR", nota="ausente: 5190 LHR")
    # Trampa del mismo tema: el precio no aparece en ningun sitio
    P.q("trampa_in", "cuanto cobra Seguridad Ibaizabal por cada caja de guantes")
    return {
        "archivos": archivos,
        "decisiones": list(DECISIONES),
        "preguntas": list(P),
        "antiguos": [],
        "alargar": {
            "procedimiento-cierre-mes.md": RELLENO_CIERRE,
            "contrato-nave.md": RELLENO_NAVE,
            "proveedores.md": RELLENO_PROVEEDORES,
            "protocolo-accidentes.md": RELLENO_ACCIDENTES,
        },
    }
