# Guía para despachos, consultorías y equipos no técnicos

certeza guarda la memoria de un proyecto en archivos de texto normales, dentro de una carpeta `memoria/`. Ahí quedan lo que falta por hacer, las decisiones tomadas, las correcciones y las notas. Un asistente de inteligencia artificial la consulta antes de contestar, y tú puedes abrirla y leerla en cualquier momento.

No hace falta saber programar ni usar GitHub. Todo se hace con órdenes cortas en una ventana de comandos. Esta guía explica las que más se usan fuera del mundo del software.

## 1. Probar sin riesgo

```
certeza demo
```

Crea un proyecto de ejemplo en una carpeta temporal y le hace una pregunta. Funciona sin internet y tarda unos segundos. Sirve para ver cómo responde antes de usarlo con datos reales.

## 2. Montar la memoria con un perfil

```
certeza montar "C:\Trabajo\Mi despacho" --perfil despacho --vocabulario usuario --privacidad privado
```

El perfil prepara las plantillas y las palabras de tu sector. Para ver todos: `certeza montar . --listar-perfiles`.

| Perfil | Para quién |
|---|---|
| `despacho` | despacho legal, asesoría o gestoría fiscal: expedientes, plazos y acuerdos con clientes |
| `consultoria` | consultoría o agencia: clientes, entregables, alcance acordado y revisiones |
| `investigacion` | investigación o academia: preguntas, hipótesis, fuentes y resultados |
| `operaciones` | operaciones o logística: pedidos, proveedores, incidencias y procedimientos |
| `personal` | gestión personal: compromisos, tareas y decisiones a largo plazo |
| `desarrollo` | equipos de software |

`--vocabulario usuario` usa palabras corrientes en los textos que genera. En los perfiles `despacho` y `consultoria`, certeza avisa si encuentra datos personales en las notas, como un DNI, un IBAN, un teléfono o un correo. También retiene la subida a la nube hasta que lo revises.

## 3. Elegir cuánta privacidad quieres

```
certeza politica ver
certeza politica fijar air-gapped
certeza politica comprobar
```

| Modo | Qué permite |
|---|---|
| `air-gapped` | nada sale del ordenador: ni nube, ni descargas, ni sincronización |
| `privado` | nube solo con cifrado de extremo a extremo: el almacén guarda datos que no puede leer |
| `equipo` | como `privado`, y además un servidor compartido del equipo |

`comprobar` prueba en el momento que el bloqueo de red está puesto. Si el archivo de configuración se estropea, certeza se pone en `air-gapped` por seguridad.

## 4. Ver la memoria

```
certeza ver
```

Crea una página que se abre en el navegador y solo sirve para leer. No ejecuta código ni se conecta a internet. Se guarda en `memoria/.mem/visor.html`.

## 5. Expedientes de cliente

```
certeza expediente crear ana-gomez --nombre "Ana Gómez"
certeza expediente listar
certeza expediente estado ana-gomez
```

Cada expediente es una carpeta `memoria/notas/clientes/<identificador>/` con tres archivos: `ficha.md` con los datos del cliente, `actuaciones.md` con lo hecho y su fecha y `vencimientos.md` con los plazos. El identificador solo admite minúsculas, números y guiones. `estado` te dice cuántas actuaciones hay y cuál es el próximo plazo abierto.

Si usas la nube, cada expediente se cifra con su propia clave. Así se puede borrar un cliente sin tocar a los demás.

## 6. Borrar un cliente

Primero mira qué se borraría, sin tocar nada:

```
certeza cliente borrar ana-gomez --simular
```

Después bórralo:

```
certeza cliente borrar ana-gomez
```

certeza destruye la clave de ese cliente en la nube, borra sus archivos del ordenador y deja un certificado en `memoria/.mem/certificados-borrado/`. El certificado no guarda nombres de archivo ni contenidos.

El certificado dice la verdad sobre lo que queda:

- **Garantía total:** no queda ninguna copia legible conocida.
- **Garantía parcial:** queda algo, y se dice qué. Puede ser una copia antigua en la nube de antes de las claves por cliente, el historial de Git, otro ordenador que ya tenía el expediente o una nube que no se ha podido consultar. Las copias antiguas de la nube se pueden borrar con `--purgar-historico --confirmar ana-gomez`.

En modo `air-gapped`, el borrado se hace solo en el ordenador y la garantía queda como parcial si el proyecto ya se había subido a la nube.

## 7. Informe de apoyo para protección de datos

```
certeza informe aepd --salida informe-aepd.md
```

Reúne hechos comprobados del proyecto: el modo de privacidad, cuántos expedientes hay, las decisiones y las que están en cuarentena, los accesos registrados, el cifrado de la nube, los secretos y datos personales detectados y los certificados de borrado. Lo que no consta aparece como "sin registro aún", nunca como un dato inventado. Incluye los enlaces a las guías de la Agencia Española de Protección de Datos.

Es un informe técnico de apoyo. No es asesoramiento jurídico ni certifica que se cumpla el RGPD.

## 8. Guardar la clave de la nube

```
certeza clave kit --salida kit.txt
certeza clave repartir -k 2 -n 3 --dir partes
```

`kit` escribe la clave maestra como 24 palabras para imprimir y guardar en papel. `repartir` la divide en partes: con `-k 2 -n 3` se crean 3 partes y bastan 2 cualesquiera para recuperarla. Puedes dárselas a socios distintos. Para recuperar la clave en un ordenador nuevo se usa `certeza clave restaurar`.

Sin la clave, nadie puede leer la copia de la nube, tampoco certeza. Guarda el kit fuera del ordenador.

## Si algo falla

```
certeza doctor
certeza doctor --arreglar --simular
```

`doctor` revisa la instalación. Con `--arreglar` corrige solo una lista cerrada de problemas y antes guarda una copia de seguridad. Nunca cambia tus notas ni tus decisiones.
