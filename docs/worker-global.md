# Trabajador semantico global por usuario

Fecha: 2026-12-10. Codigo: `motor/worker.py` (ensamblado en `plantilla/mem.py`). Pruebas: `tests/test_worker_global.py`.

## Que es

Los modelos ONNX (embedder y reranker) ocupan unos 1,3-1,5 GB de RAM. Los carga un unico proceso
`_semantic-worker` por usuario, que escucha solo en `127.0.0.1` y atiende a todos los proyectos. Un cliente que
abre otro proyecto encuentra el trabajador ya caliente: no hay arranque en frio al cambiar de proyecto.

RAM: `1,3-1,5 GB x N proyectos abiertos` pasa a `1,3-1,5 GB fijos`.

Ya era compartido desde `b82d3f6` (estado en `~/.certeza/semantic-worker.json`). Este cambio lo ordena en una
carpeta propia, anade una huella de compatibilidad y permite aislarlo por proyecto.

## Donde vive el estado

| Caso | Carpeta |
|---|---|
| Por defecto | `~/.certeza/worker/` |
| `MEM_WORKER_DIR=<ruta>` | `<ruta>` |
| `MEM_WORKER_LOCAL=1` | `<proyecto>/memoria/.mem/worker/` (fuera de git y de la nube) |
| `MEM_WORKER_STATE=<archivo>` | ese archivo exacto (pruebas; el hijo lanzado lo hereda) |

Archivo de estado: `semantic-worker-p<protocolo>-<huella>.json`, con sus candados `...-boot.lock` (arranque) y
`...-alive.lock` (vida) al lado. En POSIX el estado se escribe con permisos `0600`.

## Huella de compatibilidad

`huella = sha256(protocolo | carpeta de modelos | MEM_EMBEDDER | MEM_RERANKER)[:12]`.

- Sin variables forzadas, todos los proyectos dan la misma huella y comparten un proceso.
- Una prueba con otra variante (p. ej. `MEM_RERANKER=<modelo fp16>`) tiene su propio trabajador y no mete ese
  modelo en la RAM del compartido.
- `WORKER_PROTOCOLO` (hoy 2: reto HMAC) se sube si cambia el formato de peticion o respuesta. Un estado de otro
  protocolo se ignora: el cliente no le manda nada.
- La version del motor no entra: cambiarla no obliga a recargar los modelos.

## Seguridad (sin cambios)

El trabajador no guarda ni lee datos de proyectos: recibe textos y devuelve vectores o notas del reranker. Antes de
hablar hay un reto HMAC mutuo: el token nunca viaja y un impostor en un puerto huerfano no recibe ni el token ni la
consulta. En Windows usa `SO_EXCLUSIVEADDRUSE`. Se cierra solo tras `--idle` (300 s por defecto, contados desde la
ultima inferencia). La cola de `listen` es 16.

## Consultas sin esperar al indexado (2026-12-10)

Antes el trabajador atendia una conexion detras de otra: un `embed` de indexado de 200+ textos dejaba a las
consultas de otros proyectos esperando hasta agotar su plazo de 30 s, y el cliente acababa cargando su propio ONNX
(+1,4 GB). Ahora:

- Cada conexion se atiende en un hilo ligero de E/S (como mucho 32 a la vez). El `ping` se contesta ahi mismo, sin
  pasar por el modelo: un cliente nunca cree muerto a un trabajador ocupado.
- Un solo hilo de inferencia saca trabajos de una cola de prioridad. Prioridad alta: `rerank` y `embed` de hasta 8
  textos (consultas). Prioridad baja: `embed` de mas de 8 textos (indexado).
- Un `embed` largo se hace en micro-lotes de 16 textos (multiplo de `batch_size`, asi los lotes internos y los
  vectores no cambian) y vuelve a la cola entre uno y otro: una consulta espera como mucho un micro-lote.
- El TTL cuenta desde el ultimo micro-lote o inferencia terminada y nunca cierra con una conexion en curso.
- `shutdown` borra el archivo de estado antes de contestar.

El protocolo no cambia (sigue en 2): clientes y trabajadores anteriores se entienden con los nuevos. Prueba:
`tests/test_worker_cola.py`, con un backend falso de 30 ms por micro-lote: una consulta lanzada en medio de un
indexado de 200 textos responde en menos de 100 ms (unos 31 ms medidos) y el indexado termina integro y en orden.

## Arranque sin carreras

1. El cliente prueba el estado (ping firmado).
2. Si no hay nadie, toma el candado de arranque, vuelve a probar y solo entonces lanza el hijo.
3. El hijo toma el candado de vida antes de cargar nada; si otro lo tiene, sale al momento.

Dos proyectos que arrancan a la vez acaban con el mismo PID y puerto (`test_arranque_simultaneo_...`).

## Transicion e higiene

- Los proyectos aun sin propagar siguen usando `~/.certeza/semantic-worker.json`. Conviven sin romperse: durante la
  transicion puede haber dos trabajadores (viejo y nuevo); el viejo se cierra solo a los 5 min sin uso.
- `mem.py _semantic-worker --stop` para el trabajador actual y, sin rutas forzadas, tambien el antiguo.
- Rollback: volver al motor anterior basta; la carpeta `~/.certeza/worker/` queda sin uso y se puede borrar.
