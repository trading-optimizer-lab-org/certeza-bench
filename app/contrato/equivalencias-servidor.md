# Equivalencias entre el contrato de la app y certeza-server

La misma interfaz habla con dos transportes. En escritorio llama a los métodos de `app-rpc.schema.json` por
stdin/stdout del proceso `certeza_app.rpc`. En modo equipo llama a las rutas `/v1/*` de `certeza-server` con
`Authorization: Bearer`. Esta tabla dice qué ruta sustituye a cada método. Las pruebas de `app/tests` comprueban que
coincide con el campo `servidor` del esquema: si cambias una, cambia la otra.

"Solo escritorio" significa que hoy no hay ruta en el servidor. Las que hagan falta en modo equipo las añade el
lote A33, que es dueño de `servidor/` junto con el L51.

| Método | Fase | Ruta en certeza-server | Notas |
|---|---|---|---|
| `sistema.info` | 0 | GET /salud (parcial) | `/salud` solo da `version` y `procesos`. En equipo, los métodos disponibles son las rutas de esta tabla. |
| `sistema.ping` | 0 | GET /salud | |
| `notas.listar` | 1 | GET /v1/notas | Mismos campos por nota: `ruta`, `tipo`, `tamano`, `etag`, `actualizado`, `confianza`. |
| `notas.leer` | 1 | GET /v1/notas/{ruta} | El servidor da los bytes y la cabecera `ETag`; la app da `contenido` y `etag` en JSON. |
| `notas.escribir` | 1 | PUT /v1/notas/{ruta} con If-Match | `etag_base` va en la cabecera `If-Match`. Conflicto: 412 `REVISION_CONFLICT` en el servidor y `CONFLICTO` en la app. |
| `notas.crear` | 1 | PUT /v1/notas/{ruta} sin If-Match (el servidor no impide pisar una nota existente) | La app responde `YA_EXISTE`. El servidor no tiene `If-None-Match`: falta en A33. |
| `buscar.ask` | 1 | POST /v1/ask (solo estado, banda, ids y texto) | El servidor no devuelve `pasaje`, `candidatos`, `recibo` ni `abstencion`, y no admite `recibo` ni `a_fecha`. |
| `buscar.search` | 1 | Solo escritorio | |
| `buscar.expand` | 1 | POST /v1/expand | Mismos campos: `id` y `q`. |
| `decisiones.listar` | 1 | GET /v1/decisiones | Mismos campos por decisión. |
| `decisiones.decidir` | 1 | POST /v1/decide | En el servidor entra siempre en cuarentena. |
| `decisiones.sustituir` | 1 | POST /v1/decide con sustituye | |
| `bandeja.listar` | 1 | GET /v1/cuarentena | Mismos campos: `decisiones` y `notas`. |
| `bandeja.aprobar` | 1 | POST /v1/confirmar | Exactamente uno de `id` o `ruta`, como en el servidor. |
| `bandeja.rechazar` | 2 | Solo escritorio | La papelera de la bandeja la define el A20. |
| `ingesta.analizar` | 1 | Solo escritorio | Lee un archivo del equipo del usuario. |
| `ingesta.preparar` | 1 | Solo escritorio | |
| `ingesta.aplicar` | 1 | Solo escritorio | |
| `ingesta.deshacer` | 1 | Solo escritorio | |
| `privacidad.estado` | 2 | Solo escritorio | El servidor tiene su propia política de equipo. |
| `privacidad.fijar` | 2 | Solo escritorio | |
| `accesos.listar` | 2 | Solo escritorio | El servidor guarda su propia auditoría. |
| `informe.aepd` | 2 | Solo escritorio | |
| `conectar.detectar` | 1 | Solo escritorio | Configura clientes de IA del equipo del usuario. |
| `conectar.aplicar` | 1 | Solo escritorio | |
| `conectar.restaurar` | 1 | Solo escritorio | |
| `salud.resumen` | 2 | Solo escritorio | `GET /salud` es la salud del proceso del servidor, no la de la memoria. |
| `examen.ejecutar` | 2 | Solo escritorio | |
| `cliente.borrar` | 2 | Solo escritorio | |

Rutas del servidor sin método en la app: `DELETE /v1/notas/{ruta}`, `GET /v1/exportar`, `POST /v1/importar` y
`POST /mcp`.
