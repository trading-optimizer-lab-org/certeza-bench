# Esquema de registros (contrato congelado)

Congelado en la oleada 0 del plan maestro (2026-12-11). Es la única fuente de los campos nuevos de decisiones, notas, configuración, índice y rutas. **Lo que no esté aquí no se inventa:** un campo o una ruta nueva exige cambiar antes este documento.

## Decisiones (`memoria/decisiones.jsonl`)

| Campo | Valores | Si falta |
|---|---|---|
| `procedencia` | objeto `{autor, agente, modelo, canal}` | sin procedencia |
| `procedencia.canal` | `consola` \| `mcp` \| `ingesta` \| `importar` \| `servidor` | - |
| `confianza` | `verificada` \| `cuarentena` | `verificada` |

| `confirmacion` | objeto `{por, fecha}` (`fecha` en `AAAA-MM-DD`) | sin confirmación |

- Un registro antiguo sin estos campos se lee como `verificada` y sin procedencia. Nunca falla al leerlo.
- `confirmacion` lo escribe la confirmación de una decisión en cuarentena: añade una línea nueva con `confianza: verificada`, quién la confirma (`por`: el autor dado o, si falta, `user.name` de Git) y cuándo. Nunca se borra la línea anterior; manda la última.
- `procedencia` y `confianza` **nunca entran en el texto que se indexa** ni cambian el id de la decisión.
- Los campos de hoy (`id`, `title`, `decision`, `discarded`, `why`, `paths`, `supersedes`, `responde_a`, etc.) no cambian.

## Notas (`memoria/notas/*.md`)

El encabezado gana estos campos, todos opcionales:

| Campo | Contenido |
|---|---|
| `autor:` | quién la escribió |
| `agente:` | agente que la escribió, si fue un agente |
| `confianza:` | `verificada` \| `cuarentena`; si falta, `verificada` |
| `capa:` | capa a la que pertenece |
| `cliente:` | id del cliente, para el borrado por cliente |
| `fuente_sha:` | huella de la fuente de la que sale la nota. En una nota consolidada (`ingesta`) es una lista en bloque de `"<fuente>:<bytes>:<sha256>"`, que `mem.py lint` compara con el archivo actual y `mem.py confirm` renueva; en una nota importada (`memoria/notas/importados/`) es una sola huella del contenido normalizado, que solo sirve para no duplicar |
| `confirmada_por:` | quién la confirmó: lo escribe `mem.py confirm` al sacar una nota de la cuarentena (el autor dado o, si falta, `user.name` de Git), o siempre que se pasa un autor explícito |

Siguen igual `confirmada: AAAA-MM-DD` y `fuente:`.

**Tipos de propiedad compatibles con Obsidian** (F11 y F12):
- Escalares: texto, número o `true`/`false`, en una sola línea.
- Listas: YAML en bloque, un elemento por línea con `- `. Nada de listas en línea `[a, b]`.
- Fechas: `AAAA-MM-DD`, sin hora.
- Enlaces: `[[enlace]]`, entre comillas cuando son el valor de una propiedad.

## Configuración (`memoria/.mem-config.json`)

| Clave | Valores |
|---|---|
| `privacidad` | `air-gapped` \| `privado` \| `equipo` |
| `perfil` | perfil del proyecto |
| `capas` | capas configuradas |
| `confianza_agente` | confianza con que entra lo que escribe un agente |

Si una clave falta, el comportamiento es el de hoy.

## Índice SQLite v6

- **Una sola migración para todo el plan**, de la versión 5 (`SCHEMA_VERSION` de hoy) a la 6.
- Columnas nuevas: `confianza`, `canal` y `capa`.
- Antes de migrar se copia el índice. Si la migración falla a mitad, se restaura el índice v5.
- El índice se puede reconstruir siempre desde los archivos: no guarda nada que no esté en ellos.

## Rutas

| Ruta | Para qué | Notas |
|---|---|---|
| `memoria/clientes/<id>/` | datos de un cliente | base del borrado por cliente |
| `memoria/notas/clientes/<slug>/` | expediente de un cliente (`certeza expediente`): `ficha.md`, `actuaciones.md`, `vencimientos.md` | slug `[a-z0-9-]`, máx. 64; va en su propio bloque `MEM3` como `memoria/clientes/<id>/` |
| `memoria/.mem/certificados-borrado/` | certificados de `certeza cliente borrar` (`borrado-<id>-<fecha>.json`, con `huella_sha256`) | local, no se sube; sin nombres de archivo ni contenidos; `certeza informe aepd` solo los cuenta |
| `memoria/firmas.jsonl` | firmas | `merge=union` en `.gitattributes` |
| `memoria/.mem/accesos.jsonl` | registro de accesos | local, no se sube |
| `memoria/.mem/papelera-bandeja/` | notas y copias de decisiones rechazadas en la bandeja | local, con 30 días de retención para los elementos rechazados |
| `memoria/notas/importados/` | notas traídas por `certeza importar` (`<tipo>-<slug>-<huella>.md`) | nacen con `confianza: cuarentena`, `autor:`, `agente:`, `confirmada:`, `fuente:` y `fuente_sha:` (huella del contenido normalizado); pasan por el limpiador de secretos y nunca sobrescriben: si el archivo ya existe, cuenta como duplicada |
| `memoria/.mem/ingesta/importados-codex.json` | marca de que la memoria de Codex ya se importó: `{fecha, origen, notas}` | local, no se sube; si existe, `certeza importar codex` no vuelve a importar |
| `.automejora/candados.json` | candados de automejora y candados `PreToolUse` | ver abajo |

## Candados `PreToolUse` (`.automejora/candados.json`)

Las claves de siempre del archivo son los candados de texto de automejora y no cambian. Se añaden dos, opcionales:

| Clave | Valores | Si falta |
|---|---|---|
| `herramientas` | lista de reglas | sin candados de herramienta |
| `desactivado` | `true` apaga todos los candados de herramienta | activos |

Cada regla de `herramientas`:

| Campo | Contenido |
|---|---|
| `id` | nombre de la regla; si falta, `regla-<n>` |
| `herramienta` | `Bash`, `Edit\|Write`, prefijo con `*` o `*` para todas |
| `patron` | expresión regular, máx. 300 caracteres, sin referencias hacia atrás ni repeticiones anidadas peligrosas |
| `motivo` | texto que ve el agente al ser frenado; obligatorio |
| `campo` | campo de la entrada de la herramienta que se mira; opcional, por defecto el natural de cada herramienta |
| `activo` | `false` apaga solo esa regla; opcional |

- Fallo abierto: un archivo roto, una regla no válida o un error inesperado nunca bloquean.
- La variable `CERTEZA_SIN_CANDADOS=1` también los apaga todos.
| capa privada | notas privadas | vive fuera de `memoria/` e ignorada por Git |
| `memoria/.mem/borrador/` | borrador | caduca a los 7 días |
