"""benchmark_duro.py - Corpus del benchmark duro v2 (`python evaluar.py --duro`).

Cinco proyectos 100 % inventados con la dificultad de los proyectos reales:
  - "brezo": extension de navegador con demonio local (aqui + duro/brezo_v2.py).
  - "ortzadar": administracion de una empresa de reparto (aqui + duro/ortzadar_v2.py).
  - "klinik": clinica (duro/klinik.py), "solaris": ingenieria y DevOps multientorno (duro/solaris.py) y
    "academia": investigacion, legal y estudios (duro/academia.py).

Las preguntas se escribieron antes de medir el motor y no se ajustan a sus resultados. Si una pregunta resulta
estar mal (el dato no esta en su documento, por ejemplo), se corrige el corpus y se dice en el commit; nunca se
cambia una pregunta porque el motor la falle. Este archivo esta a la vista de quien ajusta el motor: no es un
examen ciego. El examen ciego sigue siendo CERTEZA_EXAMEN_EXTERNO.

Formato de cada corpus y de las preguntas: duro/comun.py. Categorias: CATEGORIAS.
"""
from __future__ import annotations

import random
from pathlib import Path
from datetime import date, timedelta

from duro.comun import CATEGORIAS, TRAMPAS  # noqa: E402,F401


def _nota(nombre: str, desc: str, cuerpo: str, confirmada: str, fuente: str) -> str:
    return f"---\nname: {nombre}\ndescription: {desc}\nconfirmada: {confirmada}\nfuente: {fuente}\n---\n{cuerpo}"


def _eur(x: float) -> str:
    """1284.6 -> '1.284,60'"""
    return f"{x:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


# ---------------------------------------------------------------------------------------------------------------
# Corpus 1: brezo (software)
# ---------------------------------------------------------------------------------------------------------------

AGENTS_BREZO = """# Brezo

Extension de navegador para guardar y restaurar sesiones de pestañas, con un demonio local escrito en Rust (`brezod`) y un panel web de cuentas.

## Reglas del proyecto
- Trabaja siempre en un worktree bajo `../brezo-wt/<rama>`; nunca edites `main` directamente.
- Antes de abrir un PR: `npm run check` y `cargo test -p brezod` en verde.
- Navegador soportado: Firefox desde la 128 ESR. Las versiones anteriores no se prueban.
- El demonio escucha solo en 127.0.0.1, puerto 47613; nunca lo expongas fuera del equipo.
- Mensajes de commit en ingles; documentacion y notas en español.
- Nunca subas `brezod.toml`: lleva el token de sincronizacion.
- Para fusionar en `main` hacen falta dos aprobaciones, una de ellas de Telmo Arriaga.
"""

ARQUITECTURA = """# Arquitectura de brezod

## Vision general
Brezo tiene tres piezas: la extension de Firefox, el demonio local brezod y el panel web de cuentas. La extension observa las pestañas abiertas, agrupa los cambios y se los manda a brezod por mensajeria nativa. brezod guarda cada sesion, calcula diferencias entre instantaneas y, si el usuario tiene cuenta, sincroniza con el panel cifrando de extremo a extremo. El panel nunca ve las direcciones de las pestañas en claro.

## Procesos
brezod arranca con la sesion del sistema y abre un unico proceso con tres hilos: el de mensajeria, el de escritura y el de sincronizacion. El hilo de escritura es el unico que toca la base de datos; los demas le pasan trabajos por una cola acotada a 512 elementos. Si la cola se llena, la extension recibe un aviso de presion y deja de mandar instantaneas completas hasta que baje del 50 %. El hilo de sincronizacion duerme mientras no haya cuenta configurada y, con cuenta, despierta cuando hay cambios o cada cinco minutos.

## Protocolo de mensajeria nativa
Cada mensaje es un objeto JSON con un campo de version y un tipo. La tabla resume los tipos actuales:

| Tipo | Direccion | Tamaño tipico | Notas |
|---|---|---|---|
| hola | extension -> brezod | 120 B | negocia la version del protocolo |
| instantanea | extension -> brezod | 40-300 KB | sesion completa, solo al arrancar |
| delta | extension -> brezod | 1-8 KB | cambios desde la ultima instantanea |
| restaurar | extension -> brezod | 200 B | pide una sesion guardada |
| sesion | brezod -> extension | hasta varios MB | respuesta a restaurar |
| presion | brezod -> extension | 60 B | la cola de escritura va llena |
| salud | ambos | 80 B | latido cada 30 segundos |
| error | ambos | 300 B | codigo y texto del error |
| sync_estado | brezod -> extension | 150 B | estado de la sincronizacion |
| adios | extension -> brezod | 60 B | cierre ordenado |

Los tipos desconocidos se ignoran y se anotan en el registro con nivel de aviso; asi una extension nueva puede hablar con un demonio algo mas viejo sin romper nada.

## Restauracion por lotes
Restaurar cientos de pestañas de golpe congelaba la interfaz de Firefox. Desde la 2.6.1 la extension abre las pestañas por lotes: cada lote de doce pestañas se restaura en un ciclo de 250 ms y entre ciclo y ciclo se cede el hilo principal. Las pestañas fijadas van siempre en el primer lote y las que estaban descargadas se crean sin cargar la pagina hasta que el usuario las mira.

## Reconexion
La extension vigila el latido de salud. Si el puerto nativo falla tres veces seguidas, la extension lo marca como caido, muestra el icono en gris y espera 90 segundos antes de volver a intentarlo. Mientras tanto los cambios se acumulan en memoria y se mandan como una instantanea completa al reconectar. Si el usuario pulsa el icono gris, se intenta reconectar en el acto.

## Base de datos
brezod guarda las sesiones en SQLite, con una fila por pestaña y una tabla de grupos aparte. La base va en modo WAL y se compacta cada domingo de madrugada. Las sesiones borradas pasan a una papelera interna durante 14 dias antes de desaparecer.

## Registro de brezod
brezod escribe un registro de texto por dia en la carpeta de datos del usuario. Cada linea lleva la hora, el hilo, el nivel y el mensaje. Por defecto solo se apuntan avisos y errores; con la opcion de diagnostico de los ajustes se apuntan tambien los mensajes de la extension, sin las direcciones de las pestañas. El registro nunca incluye el token de sincronizacion ni el contenido de las paginas.

## Sincronizacion
La sincronizacion manda al panel paquetes cifrados con los cambios de cada sesion. El panel guarda la ultima version de cada sesion y las diferencias de los ultimos treinta cambios, para poder volver atras desde otro equipo. Si dos equipos cambian la misma sesion a la vez, gana el cambio con la marca de tiempo mas reciente y el otro se guarda como copia con el nombre del equipo. La clave de cifrado se deriva de la contraseña de la cuenta en el propio equipo y nunca sale de el.

## Arranque y actualizaciones
Al arrancar, brezod comprueba la version del esquema de la base y aplica las migraciones pendientes en una transaccion; si una migracion falla, deja la base como estaba y avisa a la extension con un error de tipo migracion. Las actualizaciones de brezod llegan con el instalador de cada sistema; la extension avisa si el demonio es mas viejo de lo que admite el protocolo y enseña el enlace de descarga.

## Ideas de diseño descartadas
- Un servidor HTTP local en vez de mensajeria nativa: obligaba a abrir otro canal de red y a gestionar permisos de origen.
- Guardar capturas de cada pestaña: la base crecia demasiado y no aportaba casi nada al restaurar.
- Un hilo por ventana: complicaba el orden de escritura sin ganar velocidad apreciable.

## Limites conocidos
- La extension no ve las ventanas privadas salvo que el usuario lo permita en los ajustes de Firefox.
- Los contenedores de Firefox se guardan como etiqueta, pero no se recrean si el contenedor ya no existe.
- Firefox corta los mensajes nativos de mas de 1 MB. Por eso brezod trocea las respuestas grandes, como la de restaurar, en bloques de 768 KB con un numero de secuencia, y la extension los vuelve a montar antes de abrir ninguna pestaña.
"""

POSTMORTEM = """# Postmortem: perdida de sesiones al cerrar Firefox (septiembre de 2026)

## Resumen
Entre el 21 y el 23 de septiembre de 2026, unos 340 usuarios de la 2.6.2 perdieron la ultima sesion al cerrar Firefox con muchas pestañas abiertas. La sesion anterior seguia en la base, asi que nadie lo perdio todo, pero si el trabajo de ese dia. El fallo no afectaba a quien cerraba ventana por ventana, solo a quien cerraba el navegador entero con el atajo de salir.

## Cronologia
| Hora (23-09) | Que paso |
|---|---|
| 07:42 | Primer aviso en el foro: al abrir Firefox no esta la sesion de ayer |
| 08:10 | Segundo y tercer aviso con el mismo patron; todos en la 2.6.2 |
| 08:35 | Se reproduce en un portatil de pruebas con 400 pestañas y cierre con el atajo de salir |
| 09:05 | Se abre la incidencia y se avisa en el canal del equipo |
| 09:40 | Se descarta la sincronizacion: el fallo pasa tambien sin cuenta |
| 10:15 | Se ve en el registro de brezod que llega el mensaje adios con deltas aun en cola |
| 11:30 | Primera hipotesis: la extension cierra el puerto antes de recibir confirmacion |
| 12:20 | Se confirma la carrera entre el cierre del puerto y el vaciado de la cola |
| 13:00 | Se retira la 2.6.2 del canal estable de AMO y se deja la 2.6.1 |
| 15:45 | Primer parche en la rama fix/cierre-cola |
| 17:10 | El parche pasa la bateria de cierre manual en tres equipos |
| 19:30 | Se sube la candidata a revision |
| 25-09 10:05 | AMO aprueba la 2.6.3 y se publica en el canal estable |
| 26-09 18:00 | Cero avisos nuevos en 24 horas; se cierra la incidencia |

## Causa raiz
Al cerrar el navegador entero, la extension mandaba el mensaje adios y cerraba el puerto nativo sin esperar respuesta. brezod, al ver el puerto cerrado, terminaba el hilo de mensajeria y el hilo de escritura descartaba los deltas que aun estaban en la cola. Con pocas pestañas la cola solia estar vacia y no pasaba nada; con varios cientos de pestañas, y sobre todo en equipos con disco lento, quedaban deltas pendientes durante uno o dos segundos y se perdian. La 2.6.2 empeoro el problema porque agrupaba mas cambios antes de escribir para ahorrar disco.

## Arreglo
La 2.6.3, publicada el 25 de septiembre, hace que brezod vacie la cola antes de responder al mensaje adios y que la extension espere esa respuesta hasta 2 segundos antes de dejar cerrar el puerto. Ademas brezod escribe una marca de cierre limpio; si al arrancar no la encuentra, avisa al usuario y ofrece recuperar la ultima instantanea completa.

## Que salio bien
- La sesion anterior seguia intacta, gracias a que nunca se sobrescribe una sesion hasta tener la nueva entera.
- Retirar la 2.6.2 del canal estable llevo menos de una hora.
- Los avisos del foro traian la version y el numero de pestañas, lo que acorto mucho el diagnostico.

## Que salio mal
- No habia ninguna prueba automatica que cerrara el navegador de golpe con la cola llena.
- El registro de brezod no decia cuantos deltas se descartaban al cerrar; se añadio en la 2.6.3.
- La revision de AMO tardo mas de lo habitual y hubo que explicar el parche dos veces.

## Comunicacion a usuarios
A las 13:30 del 23 de septiembre se publico un aviso fijo en el foro explicando el fallo, como evitarlo (cerrar las ventanas una a una hasta tener el arreglo) y como recuperar la sesion anterior desde la papelera interna. El 25 de septiembre se actualizo el aviso con el enlace a la 2.6.3. Se contestaron uno por uno los 61 mensajes del foro y los 27 correos de ayuda que llegaron esos dias. Nadie pidio la devolucion de la suscripcion, pero tres clientes del plan Equipo pidieron un informe escrito, que se les mando el 30 de septiembre.

## Detalle tecnico
La cola de escritura agrupaba deltas durante un tiempo fijo antes de escribir. En la 2.6.1 ese tiempo era corto y la cola casi nunca tenia mas de un par de deltas al cerrar. La 2.6.2 alargo ese tiempo para escribir menos veces en disco, y con varios cientos de pestañas abiertas la cola podia tener decenas de deltas en el momento de cerrar. El hilo de mensajeria, al ver el puerto cerrado, pedia al proceso que terminara sin esperar al hilo de escritura. En Linux el proceso tardaba lo bastante en morir como para que la cola se vaciara casi siempre, lo que explica que el fallo apenas se viera alli; en Windows y macOS el cierre era inmediato.

Para reproducirlo se uso un perfil de Firefox con 400 pestañas repartidas en seis ventanas, se movieron pestañas entre ventanas durante un minuto y se cerro el navegador con el atajo de salir. Con la 2.6.2 se perdia la ultima sesion en siete de cada diez intentos; con la 2.6.3, en ninguno de cincuenta intentos.

## Lo que no fue la causa
- La sincronizacion con el panel: el fallo pasaba igual sin cuenta.
- La compactacion de la base de los domingos: no coincidia en el tiempo con ningun aviso.
- Una actualizacion de Firefox de esa semana: el fallo se reproducia con la version anterior.

## Acciones pendientes
| Accion | Responsable | Fecha limite |
|---|---|---|
| Documentar la recuperacion manual de una sesion | Ainhoa Lizarraga | 2026-12-12 |
| Test de cierre brusco del navegador con la cola llena | Olaia Berrondo | 2026-12-17 |
| Alarma si la cola de escritura tarda mas de 2 s en vaciarse | Iker Sagasta | 2027-01-15 |
| Revisar el tamaño maximo de la cola de escritura | Telmo Arriaga | 2027-01-31 |
"""

GUIA_PUBLICACION = """# Guia de publicacion

Esta guia sigue los pasos para sacar una version de Brezo al canal estable de AMO. Ya no publicamos en la Chrome Web Store (ver decisiones de distribucion); las betas tienen su propio canal.

## Antes de empezar
- La rama de la version esta congelada y solo admite arreglos aprobados.
- QA ha pasado la lista de comprobacion completa sobre la candidata.
- El registro de cambios esta escrito en español y en ingles.

## Pasos
Paso uno: subir el numero de version en manifest.json, en Cargo.toml de brezod y en el registro de cambios, en un unico commit.

Paso dos: etiquetar el commit con la version (por ejemplo v2.7.2) y empujar la etiqueta; el CI compila la extension y los binarios de brezod para Windows, macOS y Linux.

Paso tres: descargar los artefactos del CI y comprobar que el tamaño del paquete no ha crecido mas de un 10 % frente a la version anterior; si crece mas, hay que explicarlo en la descripcion del PR de version.

Paso cuatro: subir el XPI firmado a AMO desde la cuenta del equipo y adjuntar el codigo fuente comprimido, porque el paquete lleva codigo minificado.

Paso cinco: publicar los binarios de brezod en la pagina de descargas y actualizar el archivo de sumas de comprobacion.

Paso seis: anunciar la version en el foro y en el boletin, con el enlace al registro de cambios.

Paso siete: vigilar los avisos del foro y el registro de errores durante las 48 horas siguientes; si aparece un fallo grave, se retira la version del canal estable y se vuelve a la anterior.

## Tabla de comprobaciones
| Comprobacion | Quien | Cuando |
|---|---|---|
| Lista de comprobacion de QA | QA | antes del paso uno |
| Tamaño del paquete | quien publica | paso tres |
| Sumas de comprobacion | quien publica | paso cinco |
| Avisos del foro | soporte | 48 horas tras publicar |

## Revision de AMO
AMO revisa automaticamente cada envio en minutos, pero los paquetes con codigo minificado pasan tambien por una revision humana. La revision humana de AMO tarda de media cuatro dias habiles; si pasa de diez, se escribe al canal de revisores con el numero de envio. Durante la revision no se puede subir otra version al mismo canal, asi que conviene no publicar con prisas un viernes.
"""

RENDIMIENTO = """# Rendimiento por version

Medimos cada version estable en el mismo portatil de pruebas (16 GB de RAM, disco SSD, Firefox 128 ESR) con dos sesiones fijas: una de 100 pestañas y otra de 500. El tiempo es desde que se pulsa restaurar hasta que la ultima pestaña existe (no hasta que carga). La memoria es la residente de brezod con la sesion de 500 pestañas abierta y sin cuenta.

| Version | Restaurar 100 pestañas | Restaurar 500 pestañas | Memoria de brezod |
|---|---|---|---|
| 2.5.0 | 2,9 s | 19,4 s | 212 MB |
| 2.5.1 | 2,8 s | 18,7 s | 205 MB |
| 2.6.0 | 2,6 s | 16,2 s | 188 MB |
| 2.6.1 | 1,9 s | 9,8 s | 176 MB |
| 2.6.3 | 1,9 s | 9,9 s | 179 MB |
| 2.7.0 | 1,7 s | 8,6 s | 141 MB |
| 2.7.2 | 1,6 s | 8,4 s | 138 MB |

## Lectura
El salto grande de la 2.6.1 viene de restaurar por lotes en vez de abrir todas las pestañas de golpe. La bajada de memoria de la 2.7.0 viene de no guardar en memoria la instantanea completa una vez escrita: ahora brezod se queda solo con el indice de la sesion. La 2.6.3 sube un poco porque mantiene la cola de escritura mas tiempo antes de cerrar.

## Como repetir la medida
Se usa el script de medidas del repositorio con la sesion fija de 500 pestañas. Hay que cerrar el resto de programas, esperar dos minutos tras arrancar el portatil y repetir cada medida tres veces; se apunta la mediana. Las medidas con cuenta y sincronizacion activa se guardan aparte porque dependen de la red.

## Medidas con cuenta
Con la sincronizacion activa, restaurar la sesion de 500 pestañas tarda entre uno y tres segundos mas, segun la red, porque brezod comprueba antes si hay una version mas nueva en el panel. En la 2.7.0 esa comprobacion se hace en paralelo con la restauracion y la diferencia bajo a menos de un segundo con buena conexion.

## Arranque de brezod
El arranque en frio de brezod, con la base de 10.000 sesiones del portatil de pruebas, ronda los 300 ms desde la 2.6.0. Con el demonio antiguo, anterior a la 2.5.0, pasaba de los dos segundos. El arranque no incluye la compactacion, que se hace los domingos.

## Objetivos para la 3.0
- Restaurar 500 pestañas en menos de 8 segundos.
- Bajar la memoria de brezod por debajo de 130 MB con la sesion de 500 pestañas.
- Que la busqueda dentro de las sesiones guardadas responda en menos de 100 ms con 10.000 sesiones.
"""

HISTORIAL = """# Historial de versiones

Solo versiones estables desde la 2.5.0; las anteriores estan en el wiki antiguo.

### 2.7.2 · 28 de noviembre de 2026
- Arregla BRZ-1495: el contador del icono no se actualizaba al cerrar un grupo.
- Mejora la velocidad de restauracion con sesiones de mas de 500 pestañas.
- El menu del icono enseña cuantas sesiones hay en la papelera.

### 2.7.1 · 10 de noviembre de 2026
- Arregla BRZ-1488: iconos borrosos en pantallas HiDPI.
- Textos revisados en euskera.
- Los mensajes de error de la extension dicen que hacer en vez de solo el codigo.

### 2.7.0 · 14 de octubre de 2026
- Nueva busqueda dentro de las sesiones guardadas, por titulo y por direccion.
- brezod ya no guarda en memoria la instantanea completa una vez escrita.
- Importacion de sesiones desde ficheros HTML de marcadores.
- Atajo de teclado para guardar la sesion actual con un nombre.

### 2.6.3 · 25 de septiembre de 2026
- Arregla la perdida de la ultima sesion al cerrar Firefox con muchas pestañas (ver postmortem).
- El registro de brezod cuenta los deltas descartados al cerrar.
- Aviso al arrancar si el ultimo cierre no fue limpio, con opcion de recuperar.

### 2.6.2 · 15 de septiembre de 2026
- Arregla BRZ-1477: las pestañas fijadas perdian el orden al restaurar.
- Agrupa mas cambios antes de escribir para ahorrar disco (retirada por el fallo de cierre).

### 2.6.1 · 28 de agosto de 2026
- Arregla BRZ-1423: congelacion de la interfaz al restaurar mas de 300 pestañas.
- Restauracion por lotes.
- Las pestañas descargadas se restauran sin cargar la pagina.

### 2.6.0 · 4 de agosto de 2026
- Grupos de pestañas con color.
- Exportar una sesion a un archivo para compartirla.
- Ajuste para elegir cuantas sesiones antiguas se conservan.

### 2.5.1 · 2 de julio de 2026
- Arregla un cierre inesperado de brezod en macOS al despertar el equipo.
- El instalador de Windows ya no pide permisos de administrador.

### 2.5.0 · 16 de junio de 2026
- Primera version con brezod escrito en Rust.
- Papelera de sesiones borradas.
- Primera version con sincronizacion cifrada para el plan Equipo.
"""

BUGS_CERRADOS = """# Bugs cerrados relevantes

## BRZ-1423
Al restaurar mas de 300 pestañas, Firefox congelaba la interfaz durante varios segundos. Causa: la extension abria todas las pestañas en el mismo ciclo del hilo principal. Arreglado en la 2.6.1 con restauracion por lotes. El commit 4f9a2c1 revirtio un primer intento con lotes de tamaño variable porque desordenaba las pestañas fijadas; el arreglo definitivo usa lotes fijos.

## BRZ-1477
Las pestañas fijadas perdian el orden al restaurar si estaban en varias ventanas. Arreglado en la 2.6.2 guardando el indice de cada pestaña fijada por ventana.

## BRZ-1488
Iconos borrosos en pantallas HiDPI porque se servia siempre el PNG de 16 px. Arreglado en la 2.7.1 con iconos SVG.

## BRZ-1495
El contador del icono no se actualizaba al cerrar un grupo entero. Arreglado en la 2.7.2.
"""

WORKTREES = """# Worktrees activos

| Rama | Ruta | Responsable | Estado |
|---|---|---|---|
| fix/brz-1499 | ../brezo-wt/fix-brz-1499 | Iker Sagasta | en revision |
| feat/grupos-anidados | ../brezo-wt/grupos-anidados | Ainhoa Lizarraga | parado |
| release/3.0 | ../brezo-wt/release-3.0 | Telmo Arriaga | abierto |
| exp/sin-demonio | ../brezo-wt/sin-demonio | Olaia Berrondo | experimento |
| fix/brz-1517 | ../brezo-wt/fix-brz-1517 | Olaia Berrondo | sin empezar |

Cuando una rama se fusiona, se borra su worktree con `git worktree remove` y se quita la fila de esta tabla.
"""

SOPORTE = """# Soporte a usuarios

## Quien atiende
El soporte a usuarios lo atiende Maider Etxabe, que responde en el foro y en el correo de ayuda de lunes a viernes.

## Respuestas habituales
- Si brezod no responde, pide al usuario que ejecute `brezod --reset-socket` y reinicie Firefox.
- Si no aparece una sesion, mira primero la papelera interna antes de pedir el registro.
- Para pedir el registro, el usuario lo exporta desde los ajustes de la extension; nunca pidas el archivo brezod.toml.
"""

INFRAESTRUCTURA = """# Infraestructura

## Panel web
El panel web se aloja en una VPS de Nubaria (plan N2), facturada a 6,90 EUR mensuales; la base de cuentas vive en la misma maquina y se copia cada 6 horas a un almacenamiento externo.

## CI
La build nightly se dispara a las 03:40 UTC y deja los artefactos 7 dias. Las ramas de PR compilan solo para Linux; las etiquetas de version compilan para los tres sistemas.

## Dominios
El dominio del panel se renueva en marzo; la renovacion esta domiciliada.
"""

PRIVACIDAD = """# Privacidad

## Datos guardados
brezod guarda direcciones, titulos y grupos de pestañas en el equipo del usuario. Si el usuario tiene cuenta, se sincronizan cifrados de extremo a extremo.

## Al quitar Brezo
Al quitar Brezo del navegador, brezod borra la base local a los 30 dias salvo que el usuario marque la casilla de conservar.

## Informes de fallo
Los informes de fallo solo se mandan con consentimiento expreso, uno por uno.
"""

EQUIPO = """# Equipo

- Telmo Arriaga: lider tecnico; revisa la arquitectura y las ramas de version.
- Ainhoa Lizarraga: QA; prueba cada version candidata con la lista de comprobacion de 42 puntos.
- Olaia Berrondo: brezod y base de datos.
- Iker Sagasta: extension y atencion a usuarios.

## Planes de pago
La suscripcion Equipo admite hasta 25 asientos, a 4 EUR por asiento al mes. La suscripcion Personal es gratuita con un solo equipo sincronizado.
"""

ESTADO_VIEJO_BREZO = """# Estado de publicaciones (verano)

- Version estable actual: 2.5.4.
- Proxima: 2.6.0 con grupos de pestañas, prevista para agosto.
- Pendiente: decidir si las betas siguen en la tienda de Chrome.
"""

MATRIZ_PRUEBAS = """modulo;prueba;tiempo_ms;responsable
extension;restaurar_100_pestanas;1640;Ainhoa Lizarraga
extension;restaurar_500_pestanas;8420;Ainhoa Lizarraga
extension;cerrar_grupo_contador;95;Iker Sagasta
extension;importar_marcadores_html;780;Iker Sagasta
brezod;escribir_delta;4;Olaia Berrondo
brezod;compactar_base_10000_sesiones;5210;Olaia Berrondo
brezod;arranque_en_frio;310;Olaia Berrondo
panel;login_cuenta;420;Telmo Arriaga
panel;sincronizar_1000_pestanas;2730;Telmo Arriaga
"""

REGISTRO_PUBLICACION = """2026-06-16 version 2.5.0 build 2804 publicada en AMO (canal estable)
2026-07-02 version 2.5.1 build 2861 publicada en AMO (canal estable)
2026-08-04 version 2.6.0 build 2990 publicada en AMO (canal estable)
2026-08-28 version 2.6.1 build 3047 publicada en AMO (canal estable)
2026-09-15 version 2.6.2 build 3102 publicada en AMO (canal estable), retirada el 2026-09-23
2026-09-25 version 2.6.3 build 3110 publicada en AMO (canal estable)
2026-10-14 version 2.7.0 build 3219 publicada en AMO (canal estable)
2026-11-10 version 2.7.1 build 3270 publicada en AMO (canal estable)
2026-11-28 version 2.7.2 build 3318 publicada en AMO (canal estable)
"""

LECCIONES_BREZO = """# Brezo · lecciones activas

- 2026-09-26: Probar siempre el cierre del navegador entero, no solo el de una ventana. Motivo: perdida de sesiones en la 2.6.2.
- 2026-10-20: No publicar un viernes: la revision de AMO bloquea el canal. Motivo: fin de semana sin poder retirar.
- 2026-11-12: Los textos en euskera los revisa alguien nativo antes de etiquetar. Motivo: erratas en la 2.7.0.
"""


def _estado_brezo(hoy: date) -> str:
    return f"""# Brezo · estado

Ultima revision: {hoy.isoformat()}.

## En curso
- Version estable actual: 2.7.2 (publicada el 28 de noviembre de 2026).
- Rama release/3.0 abierta; bugs abiertos de la 3.0: BRZ-1501 (la sincronizacion duplica grupos) y BRZ-1517 (icono sin contador).
- Atencion a usuarios: la lleva Iker Sagasta desde el 2026-11-03.
- Pendiente de decidir: Telmo quiere valorar firmar los XPI en local para ir mas rapido (no aprobado).
- Rama 2.7.x: han pedido meter una funcion nueva de exportar a CSV; sin decidir.
- Experimento en exp/sin-demonio: modo sin brezod que guarda en el almacenamiento de la extension (sin decidir).

## Siguiente
- 19 de diciembre: congelar la rama release/3.0.
- Revisar el consumo de memoria con 1.000 pestañas.
"""


def _decisiones_brezo() -> list[dict]:
    return [
        {"id": "ses1", "title": "Almacenamiento de sesiones",
         "decision": "Guardar las sesiones en IndexedDB del propio navegador", "why": "Sin instalar nada aparte"},
        {"id": "ses2", "title": "Almacenamiento de sesiones (revision)",
         "decision": "Guardar las sesiones en un unico JSON comprimido gestionado por brezod",
         "why": "IndexedDB se borraba al limpiar datos del navegador", "sustituye": "ses1"},
        {"id": "ses3", "title": "Almacenamiento de sesiones vigente",
         "decision": "Guardar las sesiones en SQLite dentro de brezod, con una fila por pestaña",
         "why": "El JSON entero se reescribia en cada cambio", "sustituye": "ses2"},
        {"id": "auto1", "title": "Frecuencia de autoguardado", "decision": "Autoguardar la sesion cada 60 segundos"},
        {"id": "auto2", "title": "Frecuencia de autoguardado (revision)",
         "decision": "Autoguardar la sesion cada 15 segundos", "why": "Se perdia demasiado", "sustituye": "auto1"},
        {"id": "auto3", "title": "Frecuencia de autoguardado vigente",
         "decision": "Autoguardar al cerrar o mover una pestaña, con un maximo de una escritura cada 5 segundos",
         "why": "Guardar por eventos y no por reloj", "sustituye": "auto2"},
        {"id": "len1", "title": "Lenguaje del demonio", "decision": "Escribir el demonio en Node.js"},
        {"id": "len2", "title": "Lenguaje del demonio vigente", "decision": "Escribir el demonio brezod en Rust",
         "why": "Un solo binario sin runtime y menos memoria", "sustituye": "len1"},
        {"id": "beta1", "title": "Canal de betas", "decision": "Publicar las betas en la Chrome Web Store como extension no listada"},
        {"id": "beta2", "title": "Canal de betas (revision)",
         "decision": "Publicar las betas solo como XPI autoalojado en la pagina de descargas",
         "why": "Dejamos de dar soporte a Chrome", "sustituye": "beta1"},
        {"id": "beta3", "title": "Canal de betas vigente",
         "decision": "Publicar las betas en el canal brezo-beta de AMO con actualizacion automatica",
         "why": "Los XPI autoalojados no se actualizaban solos", "sustituye": "beta2"},
        {"id": "e2e1", "title": "Pruebas de extremo a extremo", "decision": "Automatizar el navegador con Selenium"},
        {"id": "e2e2", "title": "Pruebas de extremo a extremo vigente",
         "decision": "Automatizar las pruebas con Playwright sobre Firefox nightly", "why": "Menos pruebas intermitentes",
         "sustituye": "e2e1"},
        {"id": "tel1", "title": "Telemetria", "decision": "Telemetria anonima activada por defecto"},
        {"id": "tel2", "title": "Telemetria vigente",
         "decision": "Telemetria desactivada por defecto; solo informes de fallo con consentimiento expreso",
         "why": "Quejas en las reseñas", "sustituye": "tel1"},
        {"id": "firma", "title": "Firma de los XPI",
         "decision": "Firmar los XPI solo en CI con la clave de AMO guardada como secreto del repositorio; nunca en un equipo personal",
         "why": "La clave no sale del CI"},
        {"id": "rama27", "title": "Soporte de la rama 2.7.x",
         "decision": "La 2.7.x recibe solo parches de seguridad hasta el 2027-03-31; las funciones nuevas van a la 3.0"},
        {"id": "aprob", "title": "Aprobacion de lanzamientos",
         "decision": "El boton de publicar en AMO solo lo pulsa Telmo Arriaga, despues de la revision de QA"},
        {"id": "fmt", "title": "Formato de los mensajes nativos", "decision": "JSON con un campo de version v y un tipo"},
        {"id": "iconos", "title": "Iconos de la barra", "decision": "Iconos SVG monocromos que siguen el tema del navegador"},
        {"id": "idiomas", "title": "Idiomas de la interfaz", "decision": "Español, ingles y euskera"},
        {"id": "licencia", "title": "Licencia del codigo", "decision": "Publicar el codigo con licencia MPL-2.0"},
        {"id": "logs", "title": "Registro de errores de brezod", "decision": "Guardar los registros de brezod 7 dias y rotarlos a diario"},
        {"id": "cifrado", "title": "Cifrado de la sincronizacion", "decision": "Cifrar de extremo a extremo con libsodium"},
    ]


def _sprints_brezo(rng: random.Random, conf: str) -> dict[str, str]:
    modulos = ["la extension", "brezod", "el panel web", "la sincronizacion", "los grupos de pestañas",
               "el importador", "el icono de la barra", "los ajustes", "la papelera", "los contenedores"]
    hechos = ["se refactoriza {m} para separar la logica de la vista", "se añaden pruebas unitarias a {m}",
              "se revisan los textos en euskera de {m}", "se mide el arranque de {m} con 300 pestañas",
              "se limpia codigo muerto en {m}", "se documenta {m} en el wiki",
              "se migra {m} al nuevo sistema de registros", "se corrige un aviso del linter en {m}",
              "se revisa el consumo de memoria de {m}", "se simplifica la configuracion de {m}"]
    bloqueos = ["la revision de {m} espera a {p}", "falta decidir el formato de exportacion de {m}",
                "la build nocturna fallo dos noches por una prueba intermitente de {m}",
                "el portatil de pruebas de {m} se quedo sin disco", "{p} esta de vacaciones y {m} queda parado",
                "hay que repetir las medidas de {m} con la sesion fija"]
    personas = ["Telmo", "Ainhoa", "Olaia", "Iker"]
    out = {}
    for n in range(1, 37):
        bug = [f"BRZ-{rng.randint(1300, 1399)}" for _ in range(2)]
        ms = rng.randint(31, 99) * 10
        hecho = [h.format(m=rng.choice(modulos)) for h in rng.sample(hechos, 3)]
        bloq = rng.choice(bloqueos).format(m=rng.choice(modulos), p=rng.choice(personas))
        cuerpo = (f"# Sprint {n}\n\n## Hecho\n- " + "\n- ".join(hecho)
                  + f"\n- Cerrados {bug[0]} y {bug[1]}, ambos menores.\n\n## Bloqueos\n- {bloq}.\n\n"
                  f"## Metricas\n- Pruebas en verde: {rng.randint(880, 990)} de {rng.randint(991, 1010)}.\n"
                  f"- Tiempo medio de la bateria de extremo a extremo: {ms} s.\n"
                  f"- Avisos nuevos en el foro: {rng.randint(2, 30)}.\n")
        out[f"memoria/notas/sprint-{n:02d}.md"] = _nota(f"sprint-{n:02d}", f"Resumen del sprint {n} de Brezo",
                                                         cuerpo, conf, "tablero del equipo")
    return out


def _preguntas_brezo() -> list[dict]:
    P = []

    def q(cat, pregunta, doc=None, dato=None, prohibido=None, nota=None):
        p = {"categoria": cat, "pregunta": pregunta, "dominio": "brezo"}
        if cat in TRAMPAS:
            p["tipo"] = "sin_respuesta"
        else:
            p["tipo"] = "cambio" if cat == "cadena" else ("otras_palabras" if cat == "parafrasis" else "directa")
            p["doc"], p["dato"] = doc, dato
        if prohibido:
            p["prohibido"] = prohibido
        if nota:
            p["nota"] = nota
        P.append(p)

    # Notas largas
    q("nota_larga", "en bloques de que tamaño trocea brezod las respuestas grandes", "arquitectura-brezod.md", "768 KB")
    q("nota_larga", "cuanto espera la extension antes de reintentar la conexion cuando el puerto nativo falla",
      "arquitectura-brezod.md", "90 segundos")
    q("nota_larga", "quien tiene que hacer el test de cierre brusco del navegador", "postmortem-perdida-sesiones.md",
      "Olaia Berrondo")
    q("nota_larga", "a que hora llego el primer aviso de la perdida de sesiones", "postmortem-perdida-sesiones.md", "07:42")
    q("nota_larga", "en que version se arreglo la perdida de sesiones al cerrar Firefox",
      ["postmortem-perdida-sesiones.md", "historial-versiones.md"], "2.6.3")
    q("nota_larga", "cuanto tarda de media la revision humana de AMO", "guia-publicacion.md", "cuatro dias habiles")
    q("nota_larga", "cuanta memoria usaba brezod en la 2.5.0", "rendimiento.md", "212 MB")
    # Decisiones en cadena
    q("cadena", "donde guardamos las sesiones de pestañas", ["@ses3", "arquitectura-brezod.md"], "SQLite",
      ["@ses1", "@ses2", "IndexedDB", "JSON comprimido"])
    q("cadena", "cada cuanto se autoguarda la sesion", "@auto3", "5 segundos",
      ["@auto1", "@auto2", "60 segundos", "15 segundos"])
    q("cadena", "en que lenguaje esta escrito el demonio", ["@len2", "AGENTS.md", "historial-versiones.md"], "Rust", ["@len1", "Node.js"])
    q("cadena", "como distribuimos las versiones beta", "@beta3", "brezo-beta",
      ["@beta1", "@beta2", "no listada", "autoalojado"])
    q("cadena", "con que herramienta hacemos las pruebas de extremo a extremo", "@e2e2", "Playwright",
      ["@e2e1", "Selenium"])
    q("cadena", "la telemetria viene activada por defecto", "@tel2", "desactivada por defecto",
      ["@tel1", "anonima activada"])
    # Parafraseo sin palabras clave compartidas
    q("parafrasis", "remedio cuando el servicio de fondo se cuelga y no contesta", "soporte-usuarios.md", "--reset-socket")
    q("parafrasis", "coste del hosting del tablero", "infraestructura.md", "6,90")
    q("parafrasis", "cuando se generan las compilaciones de cada noche", "infraestructura.md", "03:40")
    q("parafrasis", "que ocurre con la informacion guardada si alguien desinstala el complemento", "privacidad.md",
      "30 dias")
    q("parafrasis", "que compañera revisa la calidad antes de cada lanzamiento", "equipo.md", "Ainhoa Lizarraga")
    q("parafrasis", "cuantas personas caben como maximo en la licencia para empresas", "equipo.md", "25 asientos")
    q("parafrasis", "quien da el visto bueno final para sacar una release", "@aprob", "Telmo Arriaga")
    # Numeros en letra y abreviaturas
    q("numeros_abrev", "que se hace en el paso 4 de la publicacion", "guia-publicacion.md", "XPI firmado")
    q("numeros_abrev", "que trajo la v2.6", "historial-versiones.md", "Grupos de pestañas con color")
    q("numeros_abrev", "que version salio en oct", ["historial-versiones.md", "registro-publicacion.txt"], "2.7.0")
    q("numeros_abrev", "bugs abiertos de la v3", "estado.md", "BRZ-1501")
    q("numeros_abrev", "que toca hacer el 19 dic", "estado.md", "release/3.0")
    q("numeros_abrev", "cuanto dura el ciclo de un lote de 12 pestañas", "arquitectura-brezod.md", "250 ms")
    # estado.md frente a lo antiguo (y al reves)
    q("estado_vs_antiguo", "cual es la version estable actual", "estado.md", "2.7.2", ["2.5.4"])
    q("estado_vs_antiguo", "quien atiende ahora el soporte a usuarios", ["estado.md", "equipo.md"], "Iker Sagasta", ["Etxabe"])
    q("estado_vs_antiguo", "donde se firman los XPI", "@firma", "solo en CI")
    q("estado_vs_antiguo", "hasta cuando recibe parches la rama 2.7", "@rama27", "2027-03-31")
    # Codigos exactos
    q("codigo_exacto", "BRZ-1423", ["bugs-cerrados.md", "historial-versiones.md"], "2.6.1")
    q("codigo_exacto", "brz1477", ["bugs-cerrados.md", "historial-versiones.md"], "2.6.2")
    q("codigo_exacto", "commit 4f9a2c1", "bugs-cerrados.md", "revirtio")
    q("codigo_exacto", "quien lleva el worktree fix/brz-1499", "worktrees.md", "Iker Sagasta")
    q("codigo_exacto", "que arreglo la 2.7.1", ["historial-versiones.md", "bugs-cerrados.md"], "BRZ-1488")
    # AGENTS.md y documentos
    q("tablas_documentos", "en que puerto escucha el demonio local", "AGENTS.md", "47613")
    q("tablas_documentos", "donde se crean los worktrees", "AGENTS.md", "../brezo-wt/")
    q("tablas_documentos", "cuanto tarda la prueba restaurar_500_pestanas", "matriz-pruebas.csv", "8420")
    q("tablas_documentos", "numero de build con el que se subio la 2.7.2", "registro-publicacion.txt", "3318")
    # Trampas del mismo tema
    q("trampa_in", "version minima de Chrome soportada")
    q("trampa_in", "en que puerto escucha el panel web")
    q("trampa_in", "cuanto tarda la revision de la Chrome Web Store")
    q("trampa_in", "quien arreglo el BRZ-1423")
    q("trampa_in", "cuanta memoria usaba brezod en la 2.3.0")
    q("trampa_in", "que dia se publico la 2.4.0")
    # Entidades ausentes
    q("entidad_ausente", "que hace el modulo brezo-sync", nota="ausente: brezo-sync")
    q("entidad_ausente", "correo de Unai Zubieta", nota="ausente: Zubieta")
    q("entidad_ausente", "estado del bug BRZ-1999", nota="ausente: BRZ-1999")
    q("entidad_ausente", "quien lleva el worktree feat/modo-oscuro", nota="ausente: modo-oscuro")
    # Otro dominio
    q("trampa_off", "matricula de la furgoneta de reparto")
    q("trampa_off", "horario del almacen los sabados")
    q("trampa_off", "receta del bizcocho de yogur")
    return P


def corpus_brezo(hoy: date) -> dict:
    conf, viejo = (hoy - timedelta(days=6)).isoformat(), (hoy - timedelta(days=170)).isoformat()
    notas = {
        "arquitectura-brezod.md": ("Arquitectura del demonio, protocolo nativo, reconexion y limites", ARQUITECTURA),
        "postmortem-perdida-sesiones.md": ("Postmortem de la perdida de sesiones de septiembre", POSTMORTEM),
        "guia-publicacion.md": ("Pasos para publicar una version en AMO", GUIA_PUBLICACION),
        "rendimiento.md": ("Tiempos de restauracion y memoria por version", RENDIMIENTO),
        "historial-versiones.md": ("Cambios de cada version estable", HISTORIAL),
        "bugs-cerrados.md": ("Bugs cerrados con su causa y version", BUGS_CERRADOS),
        "worktrees.md": ("Worktrees activos y responsables", WORKTREES),
        "infraestructura.md": ("Panel web, CI y dominios", INFRAESTRUCTURA),
        "privacidad.md": ("Datos que guarda Brezo y que pasa al quitarlo", PRIVACIDAD),
        "equipo.md": ("Personas del equipo y planes de pago", EQUIPO),
    }
    archivos = {f"memoria/notas/{n}": _nota(n[:-3], d, c, conf, "repositorio y wiki") for n, (d, c) in notas.items()}
    archivos["memoria/notas/soporte-usuarios.md"] = _nota("soporte-usuarios", "Quien atiende el soporte y respuestas tipo",
                                                          SOPORTE, viejo, "wiki antiguo")
    archivos["memoria/notas/estado-verano.md"] = _nota("estado-verano", "Estado de publicaciones del verano",
                                                       ESTADO_VIEJO_BREZO, viejo, "wiki antiguo")
    archivos.update(_sprints_brezo(random.Random(20261209), conf))
    archivos["AGENTS.md"] = AGENTS_BREZO
    archivos["memoria/estado.md"] = _estado_brezo(hoy)
    archivos["memoria/lecciones.md"] = LECCIONES_BREZO
    archivos["memoria/documentos/matriz-pruebas.csv"] = MATRIZ_PRUEBAS
    archivos["memoria/documentos/registro-publicacion.txt"] = REGISTRO_PUBLICACION
    from duro import brezo_v2

    return _ampliar({"nombre": "brezo", "archivos": archivos, "decisiones": _decisiones_brezo(),
                     "preguntas": _preguntas_brezo(),
                     "antiguos": ["memoria/notas/soporte-usuarios.md", "memoria/notas/estado-verano.md"]},
                    brezo_v2.extra(hoy))


# ---------------------------------------------------------------------------------------------------------------
# Corpus 2: ortzadar (administracion de una empresa de reparto)
# ---------------------------------------------------------------------------------------------------------------

AGENTS_ORTZADAR = """# Repartos Ortzadar · administracion

Memoria de la administracion de una empresa de reparto: proveedores, facturas, flota, turnos y nominas.

## Reglas
- Ninguna factura sale hacia un cliente sin el visto bueno de Lorea Agirre.
- Los albaranes escaneados se guardan en ESCANEOS/2026 con el nombre AAAAMMDD-proveedor.pdf.
- Los importes se escriben con coma decimal y punto de miles (1.234,56 EUR).
- No borres filas de documentos/facturas-2026.csv: las anuladas se marcan como anulada.
- Los datos personales de nominas no se copian en notas: solo totales.
"""

# Matricula, modelo, conductor habitual, ITV, poliza
FLOTA = [
    ("3021 MXR", "Furgon Kalda 35 electrico", "Joseba Ugalde", "2027-02-14", "RC-77120"),
    ("7788 KZT", "Furgon Kalda 35 electrico", "Leire Mintegi", "2026-12-30", "RC-77121"),
    ("5190 LHP", "Camion Turzo 7,5 t", "Aritz Olano", "2027-05-02", "RC-77122"),
    ("2264 JFD", "Furgoneta Pelta diesel", "Nerea Ibarguren", "2027-03-19", "RC-77123"),
    ("8130 KBR", "Furgoneta Pelta diesel", "Unax Zabala", "2027-01-08", "RC-77124"),
    ("4475 LCM", "Furgon Kalda 35 electrico", "Garazi Etxeberria", "2027-06-21", "RC-77125"),
    ("6609 JWS", "Furgoneta Pelta diesel", "Beñat Arrieta", "2027-04-11", "RC-77126"),
    ("1952 KPF", "Camion Turzo 7,5 t", "Irati Zubiri", "2027-07-30", "RC-77127"),
    ("3388 LDX", "Furgoneta Pelta diesel", "Mikel Azpiazu", "2027-02-27", "RC-77128"),
    ("9041 JHN", "Furgon Kalda 35 electrico", "Amaia Larrañaga", "2027-08-05", "RC-77129"),
    ("5823 KLV", "Furgoneta Pelta diesel", "Xabier Goñi", "2027-09-16", "RC-77130"),
    ("7106 LBT", "Turismo de direccion Arbe", "Lorea Agirre", "2027-10-02", "RC-77131"),
]


HISTORIA_FLOTA = [
    "Comprado nuevo en 2024. Hace la zona centro casi siempre; en marzo se cambio el cargador de a bordo en garantia.",
    "Comprado nuevo en 2024. Tuvo un golpe leve en la puerta trasera en junio, reparado por el seguro sin coste.",
    "Comprado de segunda mano en 2022 con 140.000 km. Hace la ruta de montaña; en octubre se le cambio el embrague.",
    "Comprada nueva en 2021. Consume algo mas que las otras Pelta; el taller cree que es por el uso en ciudad.",
    "Comprada nueva en 2021. Lleva enganche de remolque para el carro de palets de la feria de primavera.",
    "Comprado nuevo en 2025. Es el que mejor autonomia da en invierno; se usa para la zona costa.",
    "Comprada de segunda mano en 2023. Tiene la caja de carga forrada de madera por dentro desde agosto.",
    "Comprado nuevo en 2023. Hace los repartos a polígonos; lleva plataforma elevadora trasera.",
    "Comprada nueva en 2022. Sustituye los martes y viernes a la furgoneta de la zona norte cuando esta en el taller.",
    "Comprado nuevo en 2025. Es la reserva de los electricos; si no hace falta, se queda cargado en la nave.",
    "Comprada de segunda mano en 2024. Tuvo un cambio de pastillas de freno en primavera y otro en otoño.",
    "Turismo de direccion. Lo usan Lorea y los socios para visitas a clientes; no hace reparto.",
]


def _flota_md() -> str:
    filas = "\n".join(f"| {m} | {mod} | {c} | {itv} | {pol} |" for m, mod, c, itv, pol in FLOTA)
    historia = "\n\n".join(f"### {v[0]}\n{h}" for v, h in zip(FLOTA, HISTORIA_FLOTA))
    return f"""# Flota de Repartos Ortzadar

## Vehiculos
| Matricula | Modelo | Conductor habitual | ITV | Poliza |
|---|---|---|---|---|
{filas}

## Historial por vehiculo
{historia}

## Revisiones de 2026
| Mes | Vehiculo | Revision | Taller |
|---|---|---|---|
| enero | 2264 JFD | aceite y filtros | Talleres Irati |
| febrero | 5190 LHP | frenos semestral | Talleres Irati |
| marzo | 3021 MXR | cargador de a bordo | concesionario Kalda |
| abril | 6609 JWS | aceite y filtros | Talleres Irati |
| mayo | 1952 KPF | frenos semestral | Talleres Irati |
| junio | 7788 KZT | chapa puerta trasera | Talleres Irati |
| julio | 3388 LDX | aceite y filtros | Talleres Irati |
| agosto | 5190 LHP | frenos semestral | concesionario Turzo |
| septiembre | 2264 JFD | pastillas de freno | Talleres Irati |
| octubre | 5190 LHP | embrague | Talleres Irati |
| noviembre | 8130 KBR | aceite y filtros | Talleres Irati |
| noviembre | 1952 KPF | frenos semestral | Talleres Irati |

## Mantenimiento
El cambio de aceite de las furgonetas diesel se hace cada 20.000 km o una vez al año, lo que llegue antes. Los camiones Turzo pasan revision de frenos cada seis meses en Talleres Irati, que guarda las ordenes de trabajo con numero OT. Los furgones electricos no llevan aceite de motor, pero se revisan los frenos y la bateria auxiliar cada 30.000 km. Cada conductor apunta en el parte semanal los kilometros y cualquier aviso del cuadro.

## Neumaticos
Los neumaticos se compran segun la decision vigente de proveedor de neumaticos. Se cambian cuando el dibujo baja de 3 mm o cuando el taller lo indica en la revision. Las ruedas de invierno se montan en noviembre solo en los dos camiones, porque hacen la ruta de montaña.

## Limpieza y orden
Los vehiculos se limpian por dentro cada viernes al acabar la ruta y por fuera cada dos semanas en el tunel de lavado del poligono. Las cajas de carga se dejan vacias por la noche; lo que no se ha entregado vuelve al muelle y se apunta en el registro de devoluciones.

## Documentacion a bordo
Cada vehiculo lleva en la guantera el permiso de circulacion, la ficha tecnica, el justificante del seguro, el parte amistoso en blanco y la tarjeta de asistencia. Si falta algo, el conductor avisa en el parte semanal y administracion lo repone antes del lunes.

## Carga de los electricos
Las furgonetas electricas se cargan por la noche en la nave. Las furgonetas electricas se cargan en el poste 3 de la nave; el poste 1 esta averiado desde el 2026-11-20 y el poste 2 queda para visitas. La carga lenta nocturna basta para la ruta normal; si una ruta pasa de 180 km, se carga tambien al mediodia.
"""


PROVEEDORES = """# Proveedores

## Tabla de proveedores
| Proveedor | Servicio | Contacto | Pago |
|---|---|---|---|
| Neumaticos Basoa | neumaticos y montaje | pedidos@basoa.example | segun decision vigente |
| Talleres Irati | mantenimiento y reparaciones | taller@irati.example | 30 dias |
| Garbitu S.L. | limpieza de nave y oficinas | garbitu@garbitu.example | - |
| Petrolera Tramuntana | gasoleo y tarjeta de flota | flotas@tramuntana.example | domiciliado el dia 10 |
| Papeleria Untzueta | material de oficina | ventas@untzueta.example | 15 dias |
| Gruas Larre | grua y rescate | servicio@larre.example | al contado |
| Graficas Mendaur | etiquetas y albaranes impresos | pedidos@mendaur.example | 30 dias |
| Inmobiliaria Larrun | alquiler de la nave | administracion@larrun.example | recibo mensual |
| Aseguradora Itsaso | seguro de flota | flotas@itsaso.example | anual fraccionado |
| Kontua | programa de facturacion | soporte@kontua.example | cuota mensual |

## Alta de un proveedor nuevo
Antes de pagar la primera factura de un proveedor nuevo hay que tener su certificado de titularidad bancaria, el certificado de estar al corriente con Hacienda y, si va a entrar en la nave, la documentacion de prevencion de riesgos. Lorea revisa los documentos y da de alta al proveedor en Kontua. Sin esos papeles no se programa ningun pago, aunque la factura sea pequeña.

## Evaluacion anual
Cada proveedor habitual se evalua una vez al año, en el mes de noviembre, con tres preguntas: si cumplio plazos, si hubo errores de facturacion y si el trato fue correcto. Los que suspenden dos años seguidos pasan a revision y se piden presupuestos a otros.

## Pedidos y albaranes
Todo pedido de mas de 200 EUR se pide por correo para que quede rastro. El albaran firmado se escanea el mismo dia y se guarda segun la regla de nombres del proyecto. Si un albaran no cuadra con lo recibido, se anota en el propio albaran antes de firmar y se avisa al proveedor ese mismo dia.

## Incidencias por proveedor
- Graficas Mendaur: en julio mando dos facturas sin numero de pedido; desde entonces se le pide siempre.
- Talleres Irati: en septiembre cobro horas de mas en dos reparaciones; se devolvieron las facturas y se rehicieron.
- Gruas Larre: tardo dos horas en un rescate nocturno en la ruta de montaña; se le pidio explicacion por escrito.
- Papeleria Untzueta: sin incidencias este año.
- Neumaticos Basoa: en noviembre no tenia medidas de invierno para los camiones; se pidieron a otro almacen suyo.
- Garbitu S.L.: cambio de encargado en verano; la limpieza de los muelles bajo de calidad dos semanas.
- Petrolera Tramuntana: la tarjeta de flota tardo una semana en llegar; se reposto con tickets sueltos mientras tanto.

## Facturas recibidas
Las facturas llegan al buzon de administracion. Se comprueba que el CIF, el importe y el numero de pedido coinciden, se registran en Kontua y se apuntan en documentos/facturas-2026.csv. Las que tienen algun error se devuelven al proveedor con una frase que diga que falta o que sobra.
"""

PROCEDIMIENTO_CIERRE = """# Procedimiento de cierre de mes

El cierre de mes junta todo lo que la asesoria necesita para la contabilidad y los impuestos. Lo prepara administracion entre el ultimo dia del mes y los primeros dias del siguiente. Si algun paso no se puede completar, se apunta en la hoja de incidencias del cierre y se sigue con los demas.

Paso uno: descargar los extractos de todas las cuentas del banco del mes completo, en PDF y en hoja de calculo.

Paso dos: comprobar que todas las facturas recibidas del mes estan registradas en Kontua y en documentos/facturas-2026.csv, con su numero, importe y estado.

Paso tres: revisar las facturas emitidas a clientes, que esten todas con el visto bueno y que los abonos esten enlazados con su factura original.

Paso cuatro: cuadrar los tickets de gasoleo con el extracto de la tarjeta de flota y anotar las diferencias en la pestaña DIFERENCIAS de la hoja del cierre, con la matricula y el conductor de cada ticket.

Paso cinco: juntar los partes semanales de kilometros de todos los vehiculos y pasarlos a la hoja de kilometraje del mes.

Paso seis: revisar las dietas y los gastos de los conductores, con sus tickets, y comprobar que ninguno pasa del limite de gasto sin aprobacion.

Paso siete: preparar el resumen de nominas con los totales que manda la asesoria, sin datos personales.

Paso ocho: comprimir todo en una carpeta con el nombre del mes y mandarla a la asesoria.

## Plazos
El paquete del cierre se manda a la asesoria como muy tarde el dia 4 del mes siguiente. Si el dia 4 cae en fin de semana, se manda el viernes anterior. En diciembre, por las vacaciones, se adelanta al dia 30 si la asesoria lo pide.

## Errores frecuentes
- Olvidar los abonos de clientes, que restan de las ventas del mes.
- Mandar extractos de un solo banco cuando el mes tuvo pagos desde dos.
- No avisar de los tickets de gasoleo sin matricula: la asesoria no los puede deducir.
- Mezclar en la misma carpeta facturas de dos meses distintos.
- Dejar sin justificar un pago a un proveedor que aun no estaba dado de alta.

## Hoja del cierre
| Pestaña | Que lleva | Quien la rellena |
|---|---|---|
| BANCOS | saldos de inicio y fin de cada cuenta | guardia de administracion |
| RECIBIDAS | facturas de proveedores del mes | guardia de administracion |
| EMITIDAS | facturas y abonos a clientes | Lorea |
| KILOMETROS | kilometros por vehiculo | guardia de administracion |
| GASTOS | dietas y tickets de conductores | guardia de administracion |
| NOMINAS | totales del mes | Lorea |
| INCIDENCIAS | lo que no se pudo cerrar | quien lo detecte |

## Quien hace cada parte
Lorea revisa los pasos tres, siete y ocho. Los demas los hace quien este de guardia en administracion esa semana, siguiendo esta lista en orden.
"""

CONTRATO_NAVE = """# Contrato de alquiler de la nave

## Partes y objeto
El arrendador es Inmobiliaria Larrun y el arrendatario es Repartos Ortzadar. Se alquila la nave 7 del poligono de Arbe, de 1.200 m² de planta, con dos muelles de carga, una oficina en la entreplanta y doce plazas de aparcamiento delante de la fachada.

## Duracion
El contrato empezo el 2025-03-01 y dura cinco años. Se prorroga por años sueltos salvo que una de las partes avise. El arrendatario puede marcharse antes de los cinco años con un preaviso de cuatro meses por escrito, sin penalizacion a partir del tercer año.

## Uso
La nave solo se puede usar para almacenaje y reparto de mercancia general. No se pueden guardar productos inflamables fuera del armario homologado ni hacer obras que toquen la estructura sin permiso escrito del arrendador.

## Gastos
Son del arrendatario la luz, el agua, la limpieza y el mantenimiento de las puertas de los muelles. Son del arrendador el seguro del edificio y las reparaciones de la cubierta y de la estructura.

## Averias
Las averias que son del arrendador se le comunican por correo con fotos; tiene diez dias para empezar a repararlas, salvo urgencias de agua o electricidad, que se atienden en el dia.

## Devolucion
Al terminar el contrato la nave se devuelve vacia, limpia y con las paredes en el mismo estado. Las estanterias atornilladas al suelo se pueden dejar si el arrendador lo acepta por escrito.

## Seguros
El arrendatario tiene que tener un seguro de contenido y de responsabilidad civil por la actividad, y mandar cada año al arrendador el recibo pagado. El seguro del edificio lo paga el arrendador.

## Acceso y llaves
El arrendador conserva una copia de las llaves de la puerta de la oficina, pero no de los muelles. Para entrar en la nave tiene que avisar con dos dias de antelacion, salvo urgencia.

## Comunicaciones
Todas las comunicaciones del contrato se hacen por correo electronico a las direcciones de administracion de cada parte, con acuse de recibo. Los avisos de marcharse se mandan ademas por burofax.

## Garantias
Al firmar se entrego una fianza de 7.250 EUR, que se devuelve al terminar el contrato si la nave esta en buen estado, descontando lo que haya que reparar.
"""

PROTOCOLO_ACCIDENTES = """# Protocolo de accidentes y averias en ruta

## Si hay un golpe
1. Poner el vehiculo en lugar seguro, chaleco y triangulos.
2. Si hay heridos, llamar al 112 antes que a nadie.
3. Rellenar el parte amistoso con el otro conductor; si no quiere firmar, hacer fotos de las matriculas y llamar a la policia local.
4. Hacer fotos de los daños, de la posicion de los vehiculos y de la zona, y subirlas a la carpeta SINIESTROS del dia.
5. Avisar a administracion por telefono antes de seguir la ruta.

## Plazos con el seguro
El parte amistoso se manda a Aseguradora Itsaso en un plazo de siete dias desde el golpe. Administracion lo escanea y lo manda; el conductor entrega el original en la oficina al volver.

## Averias en ruta
Asistencia en carretera de Itsaso: 900 41 22 87, de dia y de noche. Hay que dar la matricula y el numero de poliza que esta en la tarjeta de la guantera. Si la grua tarda mas de una hora, se avisa a administracion para pedir Gruas Larre por nuestra cuenta.

## Franquicias
La franquicia de los turismos de direccion es de 350 EUR por siniestro con culpa.

## Robos y daños en la nave
Si al llegar por la mañana falta algo o hay daños, no se toca nada, se llama a la policia y luego a Lorea. Se hacen fotos antes de mover cualquier bulto.

## Golpes sin otro vehiculo
Si el golpe es contra un bolardo, una pared o una puerta de muelle, no hace falta parte amistoso: basta con las fotos y una linea en el parte semanal. Si el daño es en una propiedad de un cliente, se avisa al cliente ese mismo dia y se le pide que mande fotos tambien.

## Botiquin y extintor
Cada vehiculo lleva botiquin y extintor revisados. Si se usa el extintor, aunque sea poco, se cambia por uno nuevo antes de volver a salir y se apunta en el parte semanal.

## Conductores nuevos
Los conductores nuevos hacen sus dos primeras semanas acompañados y leen este protocolo el primer dia; firman la hoja de lectura que guarda administracion.

## Despues
Todo golpe, aunque sea leve y sin parte, se apunta en el parte semanal del conductor con la fecha y una linea que diga que paso. A final de año se revisan los golpes por conductor y por ruta.
"""

NOMINAS = """# Nominas

Las nominas las prepara la Gestoria Lauburu con los datos que mandamos el dia 20 de cada mes: altas, bajas, horas extra y dietas. Las nominas se transfieren el penultimo dia habil del mes. Los recibos firmados se archivan en la carpeta de personal.
"""

COMBUSTIBLE = """# Combustible

La tarjeta de gasoleo de la flota es de Carburantes Ebrosur (contrato EB-2210), con un limite de 400 EUR por repostaje. Cada conductor guarda el ticket y apunta la matricula en el.
"""

ENTREGAS = """# Entregas

## Cliente ausente
Si el cliente esta ausente: dejar aviso de paso con QR y reintentar al dia siguiente; al tercer intento el bulto vuelve a la nave y se avisa al remitente.

## Rutas largas
Las rutas de mas de ciento cincuenta kilometros llevan un plus de distancia de 18 EUR por dia para el conductor.

## Bultos dañados
Si un bulto llega dañado, se fotografia antes de entregar y el cliente puede rechazarlo; se anota en el albaran.
"""

TURNOS = """# Turnos de conductores

| Turno | Lunes a viernes | Conductores |
|---|---|---|
| Mañana | 06:00 a 14:00 | Joseba, Leire, Aritz, Nerea, Unax, Garazi |
| Tarde | 14:00 a 22:00 | Beñat, Irati, Mikel, Amaia, Xabier |

Los cambios de turno se piden con una semana de antelacion y los aprueba Lorea.
"""

DIETAS = """# Dietas y gastos de viaje

- Dieta sin pernocta: 13,30 EUR por dia.
- Dieta con pernocta: 26,67 EUR por dia.
- Kilometraje con vehiculo propio: 0,26 EUR por km.
Los tickets se entregan con el parte semanal; sin ticket no se paga.
"""

TALLERES = """# Ordenes de trabajo del taller

| OT | Vehiculo | Trabajo | Importe | Fecha |
|---|---|---|---|---|
| OT-3377 | 2264 JFD | cambio de pastillas de freno | 286,40 EUR | 2026-09-14 |
| OT-3391 | 5190 LHP | cambio de embrague | 1.180,00 EUR | 2026-10-22 |
| OT-3402 | 8130 KBR | cambio de aceite y filtros | 164,90 EUR | 2026-11-05 |
| OT-3415 | 1952 KPF | revision de frenos semestral | 212,00 EUR | 2026-11-19 |
"""

FACTURAS_PENDIENTES = """# Facturas pendientes de pago por mes

## Agosto
| Proveedor | Numero | Importe |
|---|---|---|
| Graficas Mendaur | M-0871 | 412,30 EUR |
| Papeleria Untzueta | U-2290 | 96,15 EUR |

## Septiembre
| Proveedor | Numero | Importe |
|---|---|---|
| Neumaticos Basoa | B-1166 | 1.744,00 EUR |
| Graficas Mendaur | M-0902 | 388,70 EUR |

## Octubre
| Proveedor | Numero | Importe |
|---|---|---|
| Talleres Irati | I-2026-0412 | 2.315,40 EUR |
| Neumaticos Basoa | B-1180 | 932,00 EUR |
| Gruas Larre | L-0077 | 145,00 EUR |

## Noviembre
| Proveedor | Numero | Importe |
|---|---|---|
| Papeleria Untzueta | U-2341 | 118,60 EUR |
| Graficas Mendaur | M-0955 | 402,10 EUR |
"""

SEGURIDAD_NAVE = """# Seguridad de la nave

Las llaves de los vehiculos se guardan en el cajetin del despacho de trafico al acabar la jornada. La alarma la conecta el ultimo que sale y la empresa de alarmas llama a Lorea si salta fuera de horario.
"""

ACTA_JUNTA = """ACTA DE LA JUNTA DE SOCIOS DE REPARTOS ORTZADAR - 2026-06-18

Asistentes: los tres socios y Lorea Agirre como secretaria.

1. Cuentas del primer semestre: se aprueban sin cambios.
2. Renovacion de flota: se aprueba comprar dos furgones electricos Kalda 35 por 41.900 EUR cada uno, con entrega prevista en octubre.
3. Seguro: se mantiene la aseguradora actual hasta la renovacion de 2027.
4. Nave: se aprueba poner estanterias nuevas en el muelle 2 con un presupuesto maximo de 6.800 EUR.
5. Ruegos y preguntas: se pide estudiar un segundo turno de tarde los sabados; queda para otra junta sin fecha.
"""

LECCIONES_ORTZADAR = """# Repartos Ortzadar · lecciones activas

- 2026-06-03: Escanear el albaran el mismo dia; al dia siguiente ya no aparece. Motivo: dos albaranes perdidos en mayo.
- 2026-06-17: Mirar la carpeta de enviados antes de decir que una factura no salio. Motivo: se reenvio una factura repetida.
- 2026-07-01: No mandar el cierre sin los abonos de clientes. Motivo: la asesoria lo devolvio en junio.
- 2026-07-15: Pedir siempre el numero de pedido a Graficas Mendaur. Motivo: facturas sin referencia.
- 2026-07-29: Los tickets de gasoleo sin matricula se devuelven al conductor. Motivo: no se pueden deducir.
- 2026-08-12: Avisar a Lorea antes de pagar algo de mas de 1.000 EUR. Motivo: pago doble en agosto.
- 2026-08-26: Las fotos de un golpe se suben el mismo dia a SINIESTROS. Motivo: el seguro pidio fotos que no estaban.
- 2026-09-09: Comprobar el CIF de cada factura nueva. Motivo: una factura con el CIF de otra empresa.
- 2026-09-23: Las ruedas de invierno se piden en octubre. Motivo: en noviembre no habia medidas.
- 2026-10-07: Antes de pagar a Talleres Irati, cuadrar la factura con la orden de trabajo; dos veces cobraron horas de mas. Motivo: sobrecoste en septiembre.
- 2026-10-21: Apuntar en el parte semanal los golpes leves aunque no haya parte. Motivo: un golpe sin registrar salio en la revision.
- 2026-11-04: Las facturas a clientes publicos van por el canal electronico vigente. Motivo: un ayuntamiento devolvio una en papel.
- 2026-11-18: No cargar los electricos en el poste averiado aunque parezca que funciona. Motivo: salto el diferencial.
- 2026-12-02: Mandar los datos de nominas el dia 20 aunque falten horas extra; se regularizan al mes siguiente. Motivo: retraso de nominas en noviembre.
"""


def _estado_ortzadar(hoy: date) -> str:
    return f"""# Repartos Ortzadar · estado

Ultima revision: {hoy.isoformat()}. Maximo 4 KB.

## En curso
- Tarjeta de gasoleo: desde el 2026-11-02 la flota reposta con la tarjeta de Petrolera Tramuntana (contrato TR-5581).
- Nominas: desde diciembre las prepara la Asesoria Zelaia; hay que mandarle los datos el dia 20.
- Lorea propone pasar las remesas a proveedores a fin de mes; pendiente de aprobar.
- Pedir presupuesto de seguro de flota a otra aseguradora para 2027; sin decidir.
- Llevar la 7788 KZT a la ITV; cita pedida.
- Furgones nuevos Kalda 35: entregados en octubre; falta rotularlos con Graficas Mendaur.
- Poste de carga 1 averiado: la reparacion la paga el arrendador; esperando fecha.
- Cliente Ferreteria Aldaba: reclama un bulto dañado del 2026-11-27; fotos enviadas.
- Cliente Bodegas Ostatu: pide ruta los jueves por la tarde; estudiar con turnos.
- Cliente Libreria Itzal: paga siempre a 45 dias; recordarle la factura de octubre.
- Factura B-1180 de Neumaticos Basoa: revisada y lista para la proxima remesa.
- Gruas Larre: confirmar si la factura L-0077 incluye el desplazamiento nocturno.
- Kontua: activar el modulo de remesas antes de enero.
- Estanterias del muelle 2: montadas; falta el certificado del instalador.
- Talleres Irati: pedir presupuesto de la revision anual de los camiones.
- Unax Zabala: de baja hasta el 2026-12-15; cubre Mikel Azpiazu en la mañana.
- Curso de conduccion eficiente para los conductores de los furgones electricos: pedir fechas.
- Revisar el contrato de limpieza con Garbitu antes de marzo.
- Cliente Construcciones Mugarri: quiere factura unica mensual en vez de una por entrega; consultar con Lorea.
- Cliente Farmacia Errota: entregas antes de las 9:30 por la mañana; avisado el turno de mañana.
- Cliente Viveros Lizardi: devolver dos palets vacios que quedaron en la nave en noviembre.
- Terminal de entregas de la 2264 JFD: pantalla rota; pedido uno nuevo, llega la semana que viene.
- Gestor de residuos: recoger los neumaticos usados acumulados en el muelle 2.
- Graficas Mendaur: pedir presupuesto de albaranes impresos con codigo QR para 2027.
- Leire Mintegi pide cambiar al turno de tarde desde enero; ver con los demas conductores.
- Revisar la tarifa de la ruta de montaña para 2027 con los socios.
- Alarma de la nave: salto dos noches seguidas por una ventana mal cerrada; avisada la empresa.

## Siguiente
- Cerrar noviembre y mandarlo a la asesoria.
- Preparar la evaluacion anual de proveedores que se quedo a medias.
- Calendario de vacaciones de Navidad de los conductores: cerrar con Lorea.
- Inventario del almacen a final de año: reservar dos tardes.
- Revisar las dietas de noviembre: hay tickets sin matricula.
- Renovar el certificado digital de la empresa antes de febrero.
- Pedir a Kontua la exportacion de facturas de 2026 para la asesoria.
- Comprobar que los partes semanales de noviembre estan todos.
- Revisar con Itsaso el golpe leve de la 6609 JWS del 2026-11-12.
- Pedir a Papeleria Untzueta el catalogo de 2027.
- Revisar el reparto de vacaciones de verano de 2027 antes de marzo; maximo dos conductores a la vez.
- Comprobar que el certificado del instalador de las estanterias llega antes de la visita del seguro.
- Mandar a la asesoria las facturas de octubre que faltaban de Gruas Larre y Graficas Mendaur.
- Preparar la carta a los clientes con el calendario de reparto de Navidad y Reyes.
- Revisar con los socios si se renueva la furgoneta 8130 KBR en 2027 o se espera a 2028.
- Preguntar a Kontua si el modulo de remesas admite dos bancos a la vez.
- Actualizar la hoja de turnos con la baja de Unax y la vuelta prevista.
- Archivar en el altillo las carpetas de papel de 2021.
"""


def _decisiones_ortzadar() -> list[dict]:
    return [
        {"id": "neu1", "title": "Proveedor de neumaticos", "decision": "Comprar los neumaticos a Gomas del Bidasoa"},
        {"id": "neu2", "title": "Proveedor de neumaticos (revision)",
         "decision": "Comprar los neumaticos a Neumaticos Basoa con pago a 60 dias", "why": "Mejor precio",
         "sustituye": "neu1"},
        {"id": "neu3", "title": "Proveedor de neumaticos vigente",
         "decision": "Comprar los neumaticos a Neumaticos Basoa con pago a 90 dias y montaje incluido",
         "why": "Renegociado en octubre", "sustituye": "neu2"},
        {"id": "car1", "title": "Horario de carga del almacen", "decision": "Cargar los vehiculos de 7:00 a 15:00"},
        {"id": "car2", "title": "Horario de carga del almacen (revision)", "decision": "Cargar los vehiculos de 6:30 a 14:30",
         "why": "Salir antes a ruta", "sustituye": "car1"},
        {"id": "car3", "title": "Horario de carga del almacen vigente",
         "decision": "Cargar de 6:00 a 14:00 y por la tarde de 16:00 a 19:00 solo martes y jueves",
         "why": "Clientes con entrega de tarde", "sustituye": "car2"},
        {"id": "ban1", "title": "Banco para pagar nominas", "decision": "Pagar las nominas desde Caja Orbaiceta"},
        {"id": "ban2", "title": "Banco para pagar nominas vigente", "decision": "Pagar las nominas desde Banco Ardatz",
         "why": "Comisiones mas bajas", "sustituye": "ban1"},
        {"id": "fac1", "title": "Programa de facturacion", "decision": "Facturar con hojas de calculo compartidas"},
        {"id": "fac2", "title": "Programa de facturacion (revision)", "decision": "Facturar con Kontua sin envio electronico",
         "why": "Numeracion automatica", "sustituye": "fac1"},
        {"id": "fac3", "title": "Programa de facturacion vigente",
         "decision": "Facturar con Kontua y mandar las facturas a organismos publicos por Facturae",
         "why": "Obligatorio para ayuntamientos", "sustituye": "fac2"},
        {"id": "nor1", "title": "Dias de reparto en la zona norte", "decision": "Repartir en la zona norte lunes y miercoles"},
        {"id": "nor2", "title": "Dias de reparto en la zona norte vigente",
         "decision": "Repartir en la zona norte martes y viernes", "why": "Coincide con los pedidos grandes",
         "sustituye": "nor1"},
        {"id": "gas1", "title": "Limite de gasto sin aprobacion", "decision": "Hasta 300 EUR sin pedir aprobacion"},
        {"id": "gas2", "title": "Limite de gasto sin aprobacion (revision)", "decision": "Hasta 500 EUR sin pedir aprobacion",
         "why": "Reparaciones pequeñas en ruta", "sustituye": "gas1"},
        {"id": "gas3", "title": "Limite de gasto sin aprobacion vigente",
         "decision": "Hasta 750 EUR sin pedir aprobacion, con el ticket escaneado el mismo dia",
         "why": "Averias en ruta lejos de la nave", "sustituye": "gas2"},
        {"id": "remesas", "title": "Pago a proveedores", "decision": "Pagar a proveedores por remesa los dias 5 y 20 de cada mes"},
        {"id": "seguro", "title": "Seguro de la flota",
         "decision": "Asegurar toda la flota con Aseguradora Itsaso, poliza de flota 2026-FL-0091"},
        {"id": "rotulos", "title": "Rotulacion de vehiculos", "decision": "Rotular todos los vehiculos con el logo en las dos puertas"},
        {"id": "unif", "title": "Uniformes", "decision": "Dos polos y un chaleco por conductor y año"},
        {"id": "moviles", "title": "Moviles de empresa", "decision": "Un movil por vehiculo, no por conductor"},
        {"id": "vacac", "title": "Vacaciones de conductores", "decision": "Maximo dos conductores de vacaciones a la vez"},
        {"id": "devol", "title": "Devoluciones al remitente", "decision": "Devolver al remitente tras tres intentos de entrega"},
        {"id": "archivo", "title": "Archivo de papel", "decision": "Guardar el papel original cinco años en el altillo"},
    ]


def _facturas_csv(rng: random.Random) -> str:
    provs = [("Talleres Irati", "I"), ("Neumaticos Basoa", "B"), ("Garbitu S.L.", "G"),
             ("Papeleria Untzueta", "U"), ("Graficas Mendaur", "M"), ("Petrolera Tramuntana", "T")]
    filas = ["fecha;proveedor;numero;importe;estado"]
    n = 100
    for mes in range(1, 12):
        for prov, letra in provs:
            if (prov, mes) == ("Talleres Irati", 8):
                continue  # agosto cerrado: el taller no facturo (trampa del mismo tema)
            if (prov, mes) == ("Garbitu S.L.", 10):
                filas.append("2026-10-31;Garbitu S.L.;G-2026-0198;1.284,60;pagada")
                continue
            if (prov, mes) == ("Talleres Irati", 10):
                filas.append("2026-10-30;Talleres Irati;I-2026-0412;2.315,40;pendiente")
                continue
            n += 1
            importe = _eur(rng.randint(9000, 260000) / 100)
            filas.append(f"2026-{mes:02d}-{rng.randint(3, 28):02d};{prov};{letra}-2026-0{n};{importe};pagada")
    return "\n".join(filas) + "\n"


def _kilometraje_csv(rng: random.Random) -> str:
    filas = ["matricula;km_inicio;km_fin;conductor"]
    for m, _, c, _, _ in FLOTA:
        ini = 48212 - 3104 if m == "3021 MXR" else rng.randint(20000, 160000)
        fin = 48212 if m == "3021 MXR" else ini + rng.randint(1200, 4800)
        filas.append(f"{m};{ini};{fin};{c}")
    return "\n".join(filas) + "\n"


def _partes_ortzadar(rng: random.Random, conf: str) -> dict[str, str]:
    incid = ["pinchazo en una rueda trasera", "retraso por obras en la variante", "el cliente rechaza un bulto mojado",
             "aviso de luz de aceite en el cuadro", "golpe leve al aparcar, sin parte", "puerta lateral que cierra mal",
             "direccion equivocada en el albaran", "se queda sin cobertura el terminal de entregas"]
    rutas = ["zona centro", "zona sur", "poligono de Arbe", "ruta de montaña", "zona costa", "zona este"]
    out = {}
    for n in range(1, 37):
        v = rng.sample(FLOTA[:11], 3)
        cuerpo = (f"# Parte semanal {n}\n\n## Rutas\n"
                  f"- {rng.choice(FLOTA)[2]} hizo la {rng.choice(rutas)} con la {v[0][0]}: {rng.randint(38, 96)} entregas.\n"
                  f"- {rng.choice(FLOTA)[2]} hizo la {rng.choice(rutas)} con la {v[1][0]}: {rng.randint(38, 96)} entregas.\n\n"
                  f"## Incidencias\n- {v[2][0]}: {rng.choice(incid)}.\n"
                  f"- Talleres Irati revisa la {v[rng.randint(0, 2)][0]} por un ruido en la suspension.\n\n"
                  f"## Consumos\n- Gasoleo: {rng.randint(310, 690)} litros en la semana.\n"
                  f"- Electricos: {rng.randint(120, 420)} kWh cargados en la nave.\n"
                  f"- Kilometros de la flota: {rng.randint(5200, 9800)}.\n")
        out[f"memoria/notas/parte-semanal-{n:02d}.md"] = _nota(
            f"parte-semanal-{n:02d}", f"Parte semanal {n} de conductores", cuerpo, conf, "partes de conductores")
    return out


def _preguntas_ortzadar() -> list[dict]:
    P = []

    def q(cat, pregunta, doc=None, dato=None, prohibido=None, nota=None):
        p = {"categoria": cat, "pregunta": pregunta, "dominio": "ortzadar"}
        if cat in TRAMPAS:
            p["tipo"] = "sin_respuesta"
        else:
            p["tipo"] = "cambio" if cat == "cadena" else ("otras_palabras" if cat == "parafrasis" else "directa")
            p["doc"], p["dato"] = doc, dato
        if prohibido:
            p["prohibido"] = prohibido
        if nota:
            p["nota"] = nota
        P.append(p)

    # Notas largas
    q("nota_larga", "en que poste se cargan las furgonetas electricas", "flota.md", "poste 3")
    q("nota_larga", "quien conduce habitualmente la 5190 LHP", "flota.md", "Aritz Olano")
    q("nota_larga", "hasta que dia hay para mandar el cierre a la asesoria", "procedimiento-cierre-mes.md", "dia 4")
    q("nota_larga", "cuanto dejamos de fianza por la nave", "contrato-nave.md", "7.250")
    q("nota_larga", "cuantos metros cuadrados tiene la nave", "contrato-nave.md", "1.200")
    q("nota_larga", "en que mes se evalua a los proveedores", "proveedores.md", "noviembre")
    q("nota_larga", "donde se suben las fotos de un golpe con la furgoneta", "protocolo-accidentes.md", "SINIESTROS")
    # Decisiones en cadena
    q("cadena", "condiciones de pago de los neumaticos", "@neu3", "90 dias", ["@neu1", "@neu2", "60 dias", "Bidasoa"])
    q("cadena", "horario de carga del almacen", "@car3", "16:00 a 19:00", ["@car1", "@car2", "7:00 a 15:00", "6:30 a 14:30"])
    q("cadena", "desde que banco pagamos las nominas", "@ban2", "Ardatz", ["@ban1", "Orbaiceta"])
    q("cadena", "como mandamos las facturas a los ayuntamientos", "@fac3", "Facturae",
      ["@fac1", "@fac2", "sin envio electronico", "hojas de calculo"])
    q("cadena", "que dias se reparte en la zona norte", "@nor2", "martes y viernes", ["@nor1", "lunes y miercoles"])
    q("cadena", "cuanto puede gastar un conductor sin pedir permiso", "@gas3", "750 EUR",
      ["@gas1", "@gas2", "300 EUR", "500 EUR"])
    # Parafraseo sin palabras clave compartidas
    q("parafrasis", "que empresa friega el almacen", ["proveedores.md", "estado.md"], "Garbitu")
    q("parafrasis", "a quien llamo si me quedo tirado en mitad del reparto", "protocolo-accidentes.md", "900 41 22 87")
    q("parafrasis", "cuando reciben el sueldo los trabajadores", "nominas.md", "penultimo dia habil")
    q("parafrasis", "que hacemos si al llegar no hay nadie en el domicilio", "entregas.md", "aviso de paso")
    q("parafrasis", "cuanto se compensa el almuerzo en un viaje de un solo dia", "dietas.md", "13,30")
    q("parafrasis", "que comprobar antes de abonar las reparaciones mecanicas", "lecciones.md", "orden de trabajo")
    q("parafrasis", "quien nos suministra boligrafos y folios", "proveedores.md", "Untzueta")
    # Numeros en letra y abreviaturas
    q("numeros_abrev", "que se hace en el paso 4 del cierre", "procedimiento-cierre-mes.md", "DIFERENCIAS")
    q("numeros_abrev", "facturas pendientes de oct de Talleres Irati", ["facturas-pendientes.md", "facturas-2026.csv"],
      "2.315,40")
    q("numeros_abrev", "que plus se cobra en una ruta de mas de 150 km", "entregas.md", "18 EUR")
    q("numeros_abrev", "hay que avisar 4 meses antes para dejar la nave", "contrato-nave.md", "cuatro meses")
    q("numeros_abrev", "tengo 7 dias para mandar el parte amistoso", "protocolo-accidentes.md", "siete dias")
    # estado.md frente a lo antiguo (y al reves)
    q("estado_vs_antiguo", "con que empresa tenemos la tarjeta de gasoleo", ["estado.md", "proveedores.md"],
      "Tramuntana", ["Ebrosur"])
    q("estado_vs_antiguo", "quien nos hace las nominas ahora", "estado.md", "Zelaia", ["Lauburu"])
    q("estado_vs_antiguo", "que dias se pagan las remesas a proveedores", "@remesas", "5 y 20")
    q("estado_vs_antiguo", "con que aseguradora esta la flota", ["@seguro", "proveedores.md"], "Itsaso")
    # Codigos exactos
    q("codigo_exacto", "ITV 7788KZT", "flota.md", "2026-12-30")
    q("codigo_exacto", "poliza RC-77122", "flota.md", "5190 LHP")
    q("codigo_exacto", "G-2026-0198", "facturas-2026.csv", "1.284,60")
    q("codigo_exacto", "OT-3391", "talleres.md", "embrague")
    q("codigo_exacto", "contrato TR-5581", "estado.md", "Tramuntana")
    # AGENTS.md y documentos
    q("tablas_documentos", "como se nombran los albaranes escaneados", "AGENTS.md", "AAAAMMDD-proveedor.pdf")
    q("tablas_documentos", "quien tiene que dar el visto bueno a las facturas a clientes", "AGENTS.md", "Lorea Agirre")
    q("tablas_documentos", "kilometros al final de octubre de la 3021 MXR", "kilometraje-oct.csv", "48212")
    q("tablas_documentos", "precio por unidad de los furgones electricos aprobados en la junta",
      "acta-junta-2026-06.txt", "41.900")
    # Trampas del mismo tema
    q("trampa_in", "horario del almacen los sabados")
    q("trampa_in", "franquicia del seguro de la 3021 MXR")
    q("trampa_in", "plazo de pago de Garbitu")
    q("trampa_in", "telefono de Talleres Irati")
    q("trampa_in", "facturas de agosto de Talleres Irati")
    q("trampa_in", "quien es el gestor de cuentas de Banco Ardatz")
    # Entidades ausentes
    q("entidad_ausente", "matricula de la furgoneta de Ane Goikoetxea", nota="ausente: Goikoetxea")
    q("entidad_ausente", "facturas de Transportes Urbieta", nota="ausente: Urbieta")
    q("entidad_ausente", "a que vehiculo corresponde la poliza RC-77199", nota="ausente: RC-77199")
    q("entidad_ausente", "ITV de la 6402 NMS", nota="ausente: 6402 NMS")
    # Otro dominio
    q("trampa_off", "version minima de Firefox de la extension")
    q("trampa_off", "cuantos asientos tiene el plan Equipo de la licencia")
    q("trampa_off", "receta de lentejas con chorizo")
    return P


def corpus_ortzadar(hoy: date) -> dict:
    conf, viejo = (hoy - timedelta(days=5)).isoformat(), (hoy - timedelta(days=200)).isoformat()
    notas = {
        "flota.md": ("Vehiculos, mantenimiento y carga de los electricos", _flota_md()),
        "proveedores.md": ("Tabla de proveedores, altas, evaluacion y facturas recibidas", PROVEEDORES),
        "procedimiento-cierre-mes.md": ("Pasos y plazos del cierre de mes", PROCEDIMIENTO_CIERRE),
        "contrato-nave.md": ("Condiciones del alquiler de la nave", CONTRATO_NAVE),
        "protocolo-accidentes.md": ("Que hacer ante un golpe o una averia en ruta", PROTOCOLO_ACCIDENTES),
        "entregas.md": ("Normas de entrega, ausentes y rutas largas", ENTREGAS),
        "turnos.md": ("Turnos de conductores", TURNOS),
        "dietas.md": ("Dietas y kilometraje", DIETAS),
        "talleres.md": ("Ordenes de trabajo del taller", TALLERES),
        "facturas-pendientes.md": ("Facturas pendientes de pago por mes", FACTURAS_PENDIENTES),
        "seguridad-nave.md": ("Llaves y alarma de la nave", SEGURIDAD_NAVE),
    }
    archivos = {f"memoria/notas/{n}": _nota(n[:-3], d, c, conf, "administracion") for n, (d, c) in notas.items()}
    archivos["memoria/notas/nominas.md"] = _nota("nominas", "Quien prepara las nominas y cuando se pagan",
                                                 NOMINAS, viejo, "administracion")
    archivos["memoria/notas/combustible.md"] = _nota("combustible", "Tarjeta de gasoleo de la flota",
                                                     COMBUSTIBLE, viejo, "administracion")
    rng = random.Random(20261210)
    archivos.update(_partes_ortzadar(rng, conf))
    archivos["AGENTS.md"] = AGENTS_ORTZADAR
    archivos["memoria/estado.md"] = _estado_ortzadar(hoy)
    archivos["memoria/lecciones.md"] = LECCIONES_ORTZADAR
    archivos["memoria/documentos/facturas-2026.csv"] = _facturas_csv(rng)
    archivos["memoria/documentos/kilometraje-oct.csv"] = _kilometraje_csv(rng)
    archivos["memoria/documentos/acta-junta-2026-06.txt"] = ACTA_JUNTA
    from duro import ortzadar_v2

    return _ampliar({"nombre": "ortzadar", "archivos": archivos, "decisiones": _decisiones_ortzadar(),
                     "preguntas": _preguntas_ortzadar(),
                     "antiguos": ["memoria/notas/nominas.md", "memoria/notas/combustible.md"]},
                    ortzadar_v2.extra(hoy))


def _ampliar(base: dict, extra: dict) -> dict:
    """Suma al corpus base lo de su modulo v2: archivos nuevos (sin pisar ninguno), decisiones, preguntas,
    antiguos y "alargar" (relleno que se mete justo despues del titulo de una nota para alargarla)."""
    archivos = dict(base["archivos"])
    for nombre, relleno in (extra.get("alargar") or {}).items():
        rel = f"memoria/notas/{nombre}"
        cab, cuerpo = archivos[rel].split("\n---\n", 1)
        titulo, resto = cuerpo.split("\n", 1)
        archivos[rel] = f"{cab}\n---\n{titulo}\n{relleno.strip()}\n\n{resto.lstrip()}"
    pisados = set(archivos) & set(extra.get("archivos") or {})
    if pisados:
        raise ValueError(f"{base['nombre']}: la ampliacion pisa archivos existentes: {sorted(pisados)}")
    archivos.update(extra.get("archivos") or {})
    return {**base, "archivos": archivos, "decisiones": base["decisiones"] + list(extra.get("decisiones") or []),
            "preguntas": base["preguntas"] + list(extra.get("preguntas") or []),
            "antiguos": base["antiguos"] + list(extra.get("antiguos") or [])}


NOMBRES = ("brezo", "ortzadar", "klinik", "solaris", "academia")

# Otros documentos vigentes que dan EL MISMO hecho que el documento esperado (auditoria del 2026-12-09: se
# listaron los documentos no esperados que contienen el dato y se miro su contexto a mano). Sin esto, el motor
# perderia el punto por contestar bien desde otra nota. No se anade un documento que solo repite el nombre o la
# cifra en otro contexto, ni a las preguntas que piden un documento concreto ("segun la agenda", "segun AGENTS").
EQUIVALENTES = {
    "klinik": {
        "Cuanto tiempo antes de la cita debe llegar un paciente nuevo para cerrar su alta administrativa": ["@llegada2"],
        "A que temperatura trabaja el autoclave con material termosensible": ["@auto2"],
        "Hasta cuanto antes puede cancelar sin cargo un paciente": ["@canc2"],
        "Cuantos anos se conservan los expedientes de pacientes desde la ultima visita": ["@datos"],
        "Which days does the psychologist Nerea Solaun work at the North site?": ["profesionales.md"],
        "How long does a psychology session last?": ["@psico"],
        "Who is in charge of implants at the Centro site?": ["odontologia.md"],
        "Que poliza tiene la mutua Arranotxo": ["expedientes-codigos.md", "@poliza"],
        "Cuando atiende la psicologa Nerea Solaun en la Sede Norte": ["psicologia.md"],
        "cierre navidad centro": ["@cierre"],
        "Cuantas horas de antelacion pide la clinica para cancelar una cita de noviembre en la Sede Norte": ["@canc2"],
        "A que temperatura se esteriliza la fresa de resina de odontologia": ["@auto2"],
        "Quien es la mutua de la poliza pol999": ["seguros-mutuas.md", "@poliza"],
    },
    "solaris": {"vetnana despliegue prod": ["@ventana"]},
    "academia": {
        "en que fecha hay que entregar el borrador del informe de gobernanza": ["calendario.md", "estado.md"],
        "cuanto tiempo dura el convenio con la Mancomunidad de Zelaieta": ["estado.md", "acta-comite-2026-10-07.txt"],
        "a que revista mandamos el articulo principal": ["estado.md"],
        "cuanto tarda en responder la revista del articulo principal": ["estado.md"],
        "cuando depositamos la tesis": ["estado.md"],
        "que IP tiene el PID-2025-1181": ["ficha-pid-1181.md", "equipo.md", "@pid-1181"],
        "que dinero recibe cada doce meses la asociacion de municipios de la comarca de Zelaieta":
            ["estado.md", "acta-comite-2026-10-07.txt"],
        "cuando hay que justificar el dinero del segundo ejercicio": ["calendario.md"],
        "cuando toca mandar la base con los pastos": ["memoria-cientifica.md"],
        "cuanto se paga al ano al grupo por el convenio": ["convenio-aprobado.md", "acta-comite-2026-10-07.txt"],
    },
}
# La tabla de tarifas en Word repite cada tarifa vigente de klinik: vale como documento en esas preguntas.
TABLA_TARIFAS = ("klinik", "memoria/documentos/agenda-tarifas.docx")


def _con_equivalentes(c: dict) -> dict:
    from duro.comun import texto

    import evaluar

    eq = EQUIVALENTES.get(c["nombre"], {})
    tabla = evaluar.norm(texto(c["archivos"][TABLA_TARIFAS[1]])) if c["nombre"] == TABLA_TARIFAS[0] else ""
    faltan = set(eq) - {p["pregunta"] for p in c["preguntas"]}
    if faltan:
        raise ValueError(f"{c['nombre']}: EQUIVALENTES cita preguntas que no existen: {sorted(faltan)}")
    preguntas = []
    for p in c["preguntas"]:
        extra = list(eq.get(p["pregunta"], []))
        if (tabla and p["tipo"] != "sin_respuesta" and "agenda" not in p["pregunta"].lower()
                and all(evaluar.contiene(tabla, evaluar.norm(d)) for d in _lista_txt(p["dato"]))):
            extra.append(TABLA_TARIFAS[1].rsplit("/", 1)[1])
        if extra:
            docs = _lista_txt(p["doc"])
            # doc_original: solo informativo (aciertos_estrictos); la serie sigue puntuando con la lista ampliada.
            p = {**p, "doc": docs + [d for d in extra if d not in docs], "doc_original": docs}
        preguntas.append(p)
    return {**c, "preguntas": preguntas}


def _lista_txt(v) -> list[str]:
    return [v] if isinstance(v, str) else list(v or [])


def corpus_por_nombre(nombre: str, hoy: date | None = None) -> dict:
    hoy = hoy or date.today()
    if nombre.endswith("2") and nombre[:-1] in ("brezo", "ortzadar", "klinik", "estres"):
        # Ola 4: dev2 = mismos archivos que dev o el estres, con las preguntas escritas a ciegas de duro/dev2/.
        import json

        if nombre == "estres2":
            import estres_escala

            data = estres_escala.corpus(hoy)
        else:
            data = corpus_por_nombre(nombre[:-1], hoy)
        ruta = Path(__file__).resolve().parent / "duro" / "dev2" / f"{nombre[:-1]}.json"
        return {**data, "nombre": nombre, "preguntas": json.loads(ruta.read_text(encoding="utf-8"))}
    if nombre == "brezo":
        return corpus_brezo(hoy)
    if nombre == "ortzadar":
        return corpus_ortzadar(hoy)
    import importlib

    return _con_equivalentes(importlib.import_module(f"duro.{nombre}").corpus(hoy))


def corpus(hoy: date | None = None) -> list[dict]:
    hoy = hoy or date.today()
    return [corpus_por_nombre(n, hoy) for n in NOMBRES]
