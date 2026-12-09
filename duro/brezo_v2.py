"""Ampliacion v2 del corpus brezo (`python evaluar.py --duro`): relleno de dos notas largas, una cadena de decisiones
nueva, gemelas, negaciones, enlaces entre notas, una decision retirada y preguntas nuevas. Formato: duro/comun.py."""
from __future__ import annotations

from datetime import date, timedelta

from duro.comun import Preguntas, nota

RELLENO_GUIA = """## Plantilla del registro de cambios
Cada entrada del registro tiene tres partes: lo que cambia para el usuario, el numero de error si lo hay y la persona que lo reviso. Las entradas se escriben en español y en ingles, en ese orden, y se ordenan de la mas reciente a la mas antigua. No se pone el nombre de quien programo el cambio, solo el de quien lo reviso, porque el registro lo lee el usuario y no el equipo.

## Pruebas en Firefox nightly
Antes de etiquetar, la candidata se abre en Firefox nightly y se comprueban tres cosas: que el icono aparece en la barra, que el menu del icono abre sin errores y que la restauracion de una sesion grande termina sin avisos en el registro de brezod. Si una falla, se corrige en la misma rama y se repite la prueba entera, no solo la parte que fallo.

## Enlaces de descarga
La pagina de descargas apunta a la version nueva en cuanto AMO la publica. El enlace anterior se redirige durante seis meses, para que nadie se quede con un enlace roto en el foro o en un articulo viejo. La redireccion la mantiene quien publica y se revisa cada trimestre.

## Sumas de comprobacion
El archivo de sumas se genera en el CI junto con los binarios. Quien publica lo compara con las sumas calculadas en su propio equipo antes de subir nada. Si no coinciden, no se publica y se vuelve al paso tres para revisar el tamaño del paquete.

## Hora de publicacion
La version sale por la manana, con tiempo para vigilar los avisos del foro antes de que acabe la jornada. Por la tarde solo se publican arreglos de seguridad que el equipo haya aprobado por escrito, y se anotan en el registro con la hora exacta.

## Canal de pruebas internas
Las pruebas internas usan una copia de la candidata firmada solo para el equipo. Esa copia no se anuncia en el foro y se borra al publicar la version final, para que nadie confunda una prueba con una version estable.

## Paquete anterior
Antes de subir la version nueva a AMO se guarda el paquete de la version anterior en la carpeta de archivo del equipo, con su suma de comprobacion y su registro de cambios. Si hay que volver atras, ese paquete es el que se vuelve a subir, sin recompilar nada. Quien retira una version comprueba que el paquete anterior sigue firmado antes de tocar el canal estable.

## Documentacion que se actualiza
Cada publicacion actualiza tres cosas: la pagina de descargas, el texto de instalacion del panel y la nota de privacidad si la version cambia algun dato que la extension guarda. El cambio de la nota se revisa antes de la publicacion y no despues, para que no haya un dia en que la nota diga una cosa y la version otra.
"""

RELLENO_RENDIMIENTO = """## Equipo secundario de medidas
Ademas del portatil de pruebas, las mismas sesiones se midieron en un equipo de sobremesa con 8 GB de RAM y disco mecanico. Todos los tiempos salen mas altos porque el disco tarda mas en leer. Por eso esta tabla no se compara con la principal: solo sirve para ver si una version empeora en equipos antiguos.

| Prueba | Tiempo | Memoria de brezod |
|---|---|---|
| Restaurar 50 pestañas | 3,4 s | 96 MB |
| Restaurar 200 pestañas | 6,1 s | 131 MB |
| Arranque en frio | 540 ms | 40 MB |

## Lectura con disco mecanico
En disco mecanico la primera restauracion tarda mas que las siguientes, porque el sistema todavia esta cargando archivos. Quien mida en un equipo asi descarta la primera vuelta y apunta la mediana de las restantes, igual que en el portatil.

## Ruido en las medidas
Las medidas se hacen con el navegador recien abierto. Un aviso de actualizacion en pantalla o una descarga en segundo plano suma entre cien y trescientos milisegundos al tiempo de restaurar. Si el ruido supera ese margen, la medida se repite en otro momento del dia.

## Registro de cada medida
Cada medida se apunta con la fecha completa (AAAA-MM-DD), la version, el equipo y la sesion usada. Sin esos cuatro datos la medida no entra en la tabla de versiones, aunque el tiempo sea bueno, porque no se puede repetir.

## Como se elige la sesion de prueba
La sesion de prueba se guarda como archivo fijo en la carpeta del equipo de pruebas y no se toca entre medidas. Si alguien la modifica, se crea una sesion nueva con otro nombre y se mide de cero, porque mezclar sesiones cambia el numero de pestañas y el resultado deja de ser comparable. Las pestañas fijadas de la sesion de prueba se dejan siempre en el primer lote, igual que en la restauracion normal.

## Equipo de medidas que se retiro
El sobremesa de 8 GB se uso durante dos meses y luego se retiro, porque su disco empezo a dar errores de lectura y las medidas dejaron de repetirse. Sus tablas se conservan solo como referencia y no entran en ninguna comparacion nueva. Los datos que quedan de ese equipo se apuntaron antes de la retirada, con la fecha de cada prueba.

## Medidas de la sincronizacion en redes lentas
Con una red lenta la restauracion con cuenta puede tardar mas de tres segundos adicionales. En ese caso la medida se marca como medida de red y no se compara con las medidas sin cuenta. Quien publica el informe escribe la velocidad de la red junto a la medida, en megabits por segundo, para que el dato tenga sentido despues.
"""

DECISIONES = [
    {"id": "inv1", "title": "Caducidad de las invitaciones al plan Equipo",
     "decision": "Cada invitacion al plan Equipo caduca a los 10 dias",
     "why": "Plazo habitual en las empresas pequenas"},
    {"id": "inv2", "title": "Caducidad de las invitaciones (revision)",
     "decision": "Cada invitacion caduca a los 3 dias; se mantiene el limite de 4 invitaciones pendientes por cuenta",
     "why": "Muchas invitaciones quedaban abiertas durante meses", "sustituye": "inv1"},
    {"id": "inv3", "title": "Caducidad de las invitaciones (segunda revision)",
     "decision": "Cada invitacion caduca a las 72 horas; se mantiene el limite de 4 invitaciones pendientes por cuenta",
     "why": "Los plazos en dias no cuadraban con los fines de semana", "sustituye": "inv2"},
    {"id": "inv4", "title": "Caducidad de las invitaciones vigente",
     "decision": "Cada invitacion caduca a las 72 horas y se puede reenviar una vez; se mantiene el limite de 4 invitaciones pendientes por cuenta",
     "why": "Reenviar evita perder a quien tarda un fin de semana en contestar", "sustituye": "inv3"},
    {"id": "guardia-dom", "title": "Guardia de soporte en domingo",
     "decision": "No hay guardia de soporte en domingo: el fin de semana solo se cubre el sabado",
     "why": "Casi no hubo avisos los domingos en tres meses"},
    {"id": "sinconex", "title": "Modo sin conexion del icono",
     "decision": "Se retira el modo sin conexion del icono; la extension ya no guarda sesiones sin red",
     "why": "Casi nadie lo usaba y daba fallos de sincronizacion"},
]

INVITACIONES = """# Invitaciones al plan Equipo

Las invitaciones son la unica forma de sumar personas a una cuenta Equipo. La regla de caducidad vigente es {{dec:inv4}}. Esta nota explica el resto del proceso.

## Como se envia
El administrador de la cuenta escribe el correo del invitado en el panel y pulsa enviar. El correo sale con la plantilla de [[correo-plantillas]], asi que el texto cambia segun el idioma del invitado.

## Que pasa al caducar
El administrador ve el aviso en el panel y puede enviar otra invitacion al mismo correo. La invitacion caducada deja de funcionar aunque el invitado la abra mas tarde.

## Reenvio
Si el invitado no contesta a tiempo, el administrador puede reenviar la invitacion una sola vez. Un segundo reenvio obliga a cancelar la anterior y crear otra nueva.

## Lo que no hacemos
No existen invitaciones por enlace publico. Se estudio en primavera y se descarto: cualquiera con el enlace podia entrar en la cuenta sin que el administrador lo viera.
"""

CORREO_PLANTILLAS = """# Plantillas de correo

Las plantillas de correo de Brezo viven en un unico documento y se revisan antes de cada cambio de precio.

## Idiomas
El asunto y el cuerpo de cada plantilla se escriben en tres idiomas: español, ingles y euskera. El texto en euskera lo revisa una persona nativa antes de usarse, igual que la interfaz.

## Remitente
Los correos salen desde la direccion de soporte del proyecto. Las pruebas usan dominios .example y nunca llegan a clientes reales.

## Plantilla de invitacion
Lleva el nombre de la cuenta, el enlace para aceptar y la fecha de caducidad. La fecha se calcula en el momento del envio y nunca se escribe a mano.
"""

GUARDIA_FIN_DE_SEMANA = """# Guardia de fin de semana

La guardia de soporte fuera de horario solo existe los fines de semana, y solo los sabados. Quien la hace y en que turno figura en el plan de [[plan-guardias-enero]].

## Reglas
- La guardia de sabado la cubre una empresa externa, no el equipo interno.
- El telefono de guardia lo lleva la persona del turno y nunca se comparte en el foro.
- Los domingos no hay guardia. La regla completa esta en {{dec:guardia-dom}}.

## Que cubre
Cuentas bloqueadas, fallos de sincronizacion que afecten a mas de una cuenta y peticiones urgentes de restaurar sesiones. Lo demas espera al lunes.

## Escalado
Si la persona de guardia no contesta en media hora, el aviso pasa a Telmo Arriaga por el canal del equipo.
"""

PLAN_GUARDIAS_ENERO = """# Plan de guardias de enero

Plan de guardias de la primera quincena de 2027. Falta confirmarlo con la empresa externa, Ostadar Guardias.

## Formato
Cada guardia de sabado dura 12 horas y se parte en dos turnos de seis horas: manana y tarde. Las dos personas tienen el telefono de guardia y acceso de solo lectura al panel.

## Turnos asignados
- Ekaitz Mendizabal: turno de manana, de 07:30 a 13:30, los sabados 9 y 23 de enero.
- Ekaitz Mendiola: turno de tarde, de 13:30 a 19:30, los sabados 16 y 30 de enero.
- Reserva: Olaia Berrondo, solo si falla la persona asignada.

## Cambios
Un cambio de turno se pide con tres dias de antelacion y lo aprueba Telmo Arriaga. Un cambio de ultima hora sin aprobar no cuenta para el pago de la empresa externa.
"""

HORARIO_SOPORTE = """# Horario del soporte

El soporte por correo y en el foro sigue un horario fijo. Las excepciones estan escritas aqui y mandan sobre la norma general.

## Norma general
El foro se revisa a diario y el correo de ayuda se contesta de lunes a viernes.

## Cuentas Equipo
Los avisos de cuentas Equipo, como cambios de asientos o facturas, se contestan solo los martes. El resto de la semana solo se atiende lo urgente, que ya tiene guardia.

## Verano de 2027
Del 15 de julio al 31 de agosto de 2027 el correo de ayuda atiende dos dias por semana. Fuera de ese periodo sigue la norma general.
"""

VENTANAS_PUBLICACION = """# Ventanas de publicacion en AMO

Las versiones se publican en AMO de lunes a jueves. No se sube nada los viernes, porque la revision bloquea el canal durante el fin de semana.

## Festivos
Los festivos no son dia de publicacion, aunque caigan de lunes a jueves. Si el dia siguiente es festivo, la version sale a las 08:30 del dia de antes, con el equipo disponible para vigilar los avisos.

## Excepciones
Un arreglo de seguridad aprobado por Telmo Arriaga puede salir cualquier dia de la semana, sin esperar a la ventana.
"""

REUNIONES_EQUIPO = """# Reuniones del equipo

## Reunion semanal de QA
La reunion de QA es los jueves a las 09:15. Se hace en la sala Ibaizabal, con la lista de comprobacion abierta y la candidata que toque probar esa semana.

## Sala
La sala Ametsa ya NO se usa para reuniones desde el otono. Si alguien reserva Ametsa en el calendario, se le pide que cambie la reserva.

## Reunion de cierre
Cada dos semanas, al terminar el sprint, el equipo revisa los bugs que quedaron abiertos. La reunion dura media hora y no tiene orden del dia fijo.
"""

ACCESOS_CUENTA = """# Accesos a la cuenta del equipo

Cada persona del equipo entra en el panel con su propia contrasenya. Nunca se comparte una contrasenya entre dos personas ni se escribe en una nota.

## Caducidad
Cada contrasenya caduca a los 45 dias y el panel avisa cinco dias antes. Quien recibe el aviso la cambia desde su perfil.

## Recuperacion
Quien pierde el acceso pide el cambio a Telmo Arriaga, que lo hace desde el panel de administracion. Nunca se envia la contrasenya por correo ni por el foro.

## Dos factores
El acceso al panel exige un segundo factor en el movil. Si la persona cambia de telefono, el administrador desactiva el factor antiguo y lo vuelve a activar con el nuevo.
"""

BUGS_ABIERTOS_30 = """# Bugs abiertos de la 3.0

Bugs que bloquean la candidata 3.0-rc1 o que entran en la 3.0-rc2. Las estimaciones son del tablero del equipo.

## BRZ-1530
Iconos de la papelera desalineados en pantallas pequenas. Estimacion: 5 puntos. Entra en la 3.0-rc1.

## BRZ-1531
El importador de marcadores HTML se para con archivos de mas de 20 MB. Estimacion: 8 puntos. Entra en la 3.0-rc2.

## Criterio de entrada
Un bug entra en una candidata solo si tiene una prueba automatica que falla antes del arreglo y pasa despues. Sin esa prueba, el bug se queda para la version siguiente.
"""

CANDIDATAS_30 = """# Candidatas de la 3.0

## 3.0-rc1
Primera candidata, prevista para el 2027-01-11. Sale de la rama release/3.0 ya congelada e incluye el arreglo de BRZ-1530.

## 3.0-rc2
Segunda candidata, prevista para el 2027-01-25. El paquete de la extension pesa 3,8 MB y recoge los arreglos de BRZ-1530 y BRZ-1531.

## Regla
Cada candidata pasa la lista de comprobacion de QA antes de subirla a AMO. Si falla un punto, la candidata no sale y se espera a la siguiente.
"""

DECISIONES_NO_TOMADAS = """# Cosas retiradas y cosas que no hacemos

Lista corta de lo que se quito o se decidio no hacer. Cada punto enlaza la decision que lo fija.

## Retirado
- El modo sin conexion del icono. Ver {{dec:sinconex}}.

## No hacemos
- Guardia de soporte en domingo. Ver {{dec:guardia-dom}}.
- Invitaciones por enlace publico. Se descarto; el detalle esta en [[invitaciones-equipo]].
"""

NOTAS = [
    # nombre, descripcion, dias de antigüedad, fuente, cuerpo
    ("invitaciones-equipo", "Como se invita a personas al plan Equipo y como caduca cada invitacion", 3,
     "wiki del equipo", INVITACIONES),
    ("correo-plantillas", "Idiomas y remitente de las plantillas de correo de Brezo", 7,
     "wiki del equipo", CORREO_PLANTILLAS),
    ("guardia-fin-de-semana", "Quien cubre la guardia de fin de semana y que incluye", 5,
     "wiki del equipo", GUARDIA_FIN_DE_SEMANA),
    ("plan-guardias-enero", "Turnos de guardia de enero de 2027 y cambios", 9,
     "correo de la empresa externa", PLAN_GUARDIAS_ENERO),
    ("horario-soporte", "Horario del correo de ayuda y del foro, con excepciones", 11,
     "wiki del equipo", HORARIO_SOPORTE),
    ("ventanas-publicacion", "Dias y horas en que se publica en AMO, festivos incluidos", 6,
     "notas de reunion", VENTANAS_PUBLICACION),
    ("reuniones-equipo", "Reuniones del equipo, dia, hora y sala", 4,
     "calendario del equipo", REUNIONES_EQUIPO),
    ("accesos-cuenta", "Como entra cada persona en el panel y cada cuanto cambia la clave", 13,
     "wiki del equipo", ACCESOS_CUENTA),
    ("bugs-abiertos-3.0", "Bugs que bloquean o entran en las candidatas de la 3.0", 8,
     "tablero del equipo", BUGS_ABIERTOS_30),
    ("candidatas-3.0", "Fechas y paquetes de las candidatas de la 3.0", 2,
     "tablero del equipo", CANDIDATAS_30),
    ("decisiones-no-tomadas", "Lo retirado y lo que no hacemos, con su decision", 10,
     "wiki del equipo", DECISIONES_NO_TOMADAS),
]


def _preguntas() -> list[dict]:
    P = Preguntas("brezo")
    # Cadena: la caducidad cambia tres veces; el limite de invitaciones pendientes se repite y se mantiene.
    P.q("cadena", "cuanto dura una invitacion al plan Equipo antes de caducar", "@inv4", "72 horas",
        ["10 dias", "3 dias", "@inv1", "@inv2", "@inv3"])
    P.q("cadena", "cuantas invitaciones pueden estar pendientes a la vez en una cuenta", "@inv4",
        "4 invitaciones pendientes")
    # Pregunta en ingles sobre notas en espanol
    P.q("cross_lingual", "How many days does the internal recycle bin keep a deleted session before it disappears?",
        "arquitectura-brezod.md", "14 dias")
    P.q("cross_lingual", "Which room is used for the weekly QA meeting these days?",
        "reuniones-equipo.md", "sala Ibaizabal")
    P.q("cross_lingual", "How much does each seat of the team plan cost per month?", "equipo.md", "4 EUR")
    # Gemelas: personas, versiones y codigos casi iguales que existen a la vez
    P.q("gemelas", "a que hora empieza la guardia de Ekaitz Mendizabal", "plan-guardias-enero.md", "07:30")
    P.q("gemelas", "cuando esta prevista la candidata 3.0-rc2", "candidatas-3.0.md", "2027-01-25")
    P.q("gemelas", "cuantos puntos tiene BRZ-1531 en la estimacion", "bugs-abiertos-3.0.md", "8 puntos")
    # Negaciones y excepciones
    P.q("negacion_temporal", "cuando se publica una version si el dia siguiente es festivo",
        "ventanas-publicacion.md", "08:30")
    P.q("negacion_temporal", "cuando se contestan los avisos de cuentas Equipo", "horario-soporte.md", "solo los martes")
    P.q("negacion_temporal", "cuantas jornadas a la semana atiende el correo de ayuda en pleno agosto de 2027",
        "horario-soporte.md", "dos dias por semana")
    # Erratas, sin tildes, telegrafico y pregunta larga con paja
    P.q("typos_extremas", "reunon qa", "reuniones-equipo.md", "09:15")
    P.q("typos_extremas", "cada cuanto caduca la contrasenya de cuenta de equipo", "accesos-cuenta.md", "45 dias")
    P.q("typos_extremas", "oye perdona que el otro dia me comentaron algo de la segunda candidata de la 3.0 y no me "
        "acuerdo bien, creo que alguien dijo que el paquete pesaba bastante mas que el de la primera, pero no se si "
        "es verdad, cuanto pesa el paquete de la candidata 3.0-rc2", "candidatas-3.0.md", "3,8 MB")
    # Multi-salto: la pregunta nombra la nota A y el dato esta en la nota B
    P.q("multi_salto", "cuantas horas dura cada guardia de fin de semana",
        ["guardia-fin-de-semana.md", "plan-guardias-enero.md"], "12 horas")
    P.q("multi_salto", "en cuantos idiomas se envia la invitacion al plan Equipo",
        ["invitaciones-equipo.md", "correo-plantillas.md"], "tres idiomas")
    # Presuposicion falsa: pregunta por algo que se decidio no tener o se retiro
    P.q("presuposicion_falsa", "a que hora empieza la guardia del domingo", "@guardia-dom")
    P.q("presuposicion_falsa", "cuanto tarda en sincronizar el modo sin conexion del icono", "@sinconex")
    # Entidades ausentes: codigos gemelos que no existen en el corpus
    P.q("entidad_ausente", "que cambia en la version 2.7.3 de la extension", nota="ausente: 2.7.3")
    P.q("entidad_ausente", "estado del bug BRZ-1532", nota="ausente: BRZ-1532")
    # Trampa del mismo tema: la papelera existe para brezod, el dato del panel no
    P.q("trampa_in", "cuantos dias guarda el panel web la papelera de sesiones")
    return list(P)


def extra(hoy: date) -> dict:
    archivos = {}
    for nombre, desc, dias, fuente, cuerpo in NOTAS:
        confirmada = (hoy - timedelta(days=dias)).isoformat()
        archivos[f"memoria/notas/{nombre}.md"] = nota(nombre, desc, cuerpo, confirmada, fuente)
    return {
        "archivos": archivos,
        "decisiones": list(DECISIONES),
        "preguntas": _preguntas(),
        "antiguos": [],
        "alargar": {"guia-publicacion.md": RELLENO_GUIA, "rendimiento.md": RELLENO_RENDIMIENTO},
    }
