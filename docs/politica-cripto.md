# Política de cifrado (contrato congelado)

Congelado en la oleada 0 del plan maestro (2026-12-11). Fija qué formatos de paquete se leen y se escriben, cómo se migra y qué garantiza el borrado por cliente. Cambiarlo exige cambiar antes este documento.

## Formatos

| Formato | Lectura | Escritura | Hoy |
|---|---|---|---|
| `MEM1` | sí | nunca | solo se lee (`nube/cripto.py`) |
| `MEM2` | siempre | nunca después de migrar | formato actual |
| `MEM3` | sí | sí | lo crea la migración |

### `MEM1`
Solo se lee.

### `MEM2`
- Se lee siempre y nunca se reescribe.
- Al migrar, su clave pasa a ser la **clave maestra** que protege las demás.
- Por tanto, **el histórico `MEM2` sigue legible con la clave maestra heredada**.

### `MEM3`
- Usa una **clave de datos por bóveda**, guardada en un **llavero** cifrado con la clave maestra.
- La cabecera lleva `fmt:3` y el identificador de la clave.
- Rotar la clave maestra vuelve a cifrar solo el llavero.
- Después de rotar es obligatorio imprimir un kit nuevo.
- **Protección contra el retroceso:** una bóveda con `fmt_min:3` rechaza que se escriba en `MEM2`.
- Un cliente antiguo que no conoce `MEM3` falla cerrado: no escribe ni pisa nada.
- La época del llavero nunca baja: si la nube ofrece una menor que la que el equipo ya vio, se para con `Retroceso`. Un equipo sin copia local del llavero no tiene con qué comparar: límite conocido.

## Borrado por cliente

- Un paquete `MEM3` tiene un **bloque común** y **un bloque por cliente**, cada uno con su propia clave de datos. No es un parche sobre el `tar.gz` de una pieza.
- Borrar significa destruir la clave de ese cliente y eliminar las versiones anteriores del llavero, tanto en el almacén remoto como en local.
- **La garantía de que nada se pueda leer cubre solo las revisiones `MEM3` con clave de cliente separable.**
- Las revisiones `MEM2` con datos de ese cliente se listan como "legibles con la clave maestra". El comando ofrece borrarlas, con doble confirmación, donde el almacén lo permita.
- La purga local es opcional.
- Lo que queda en Git se informa, pero no se reescribe.
- Carpetas de cliente con bloque propio: `memoria/clientes/<id>/` y `memoria/notas/clientes/<slug>/` (expedientes). El id no puede empezar ni acabar en punto, acabar en espacio, llevar caracteres que Windows no admite en un nombre de carpeta, ni ser un nombre reservado de Windows (`con`, `nul`, `com1`...).
- Cada borrado deja un certificado local en `memoria/.mem/certificados-borrado/borrado-<id>-<fecha>.json`: clave destruida, época del llavero, llaveros purgados y pendientes, restos declarados (`MEM2`, bloque común, Git) y `garantia` `total` o `parcial`. No guarda nombres de archivo ni contenidos y no se sube a la nube. `certeza informe aepd` solo cuenta cuántos hay.
- La garantía es `parcial` si queda algo sin comprobar: un espejo omitido por su configuración o la nube de un proyecto ya sincronizado que no se ha podido consultar (por ejemplo, en `air-gapped`, donde el borrado se hace solo en local y no se leen credenciales).
- Una carpeta de cliente borrada que reaparece no se vuelve a subir: su huella queda en `clientes_borrados` del llavero.

## Kit de recuperación y Shamir

- Codifican la **clave maestra de 32 B**.
- Si la bóveda usa frase, codifican la clave derivada y lo avisan.
- El kit va a un archivo protegido y nunca sale por la salida estándar ni por la de errores.
