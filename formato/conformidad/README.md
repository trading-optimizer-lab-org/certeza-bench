# Suite de conformidad OAMF v0

OAMF (Open Agent Memory Format) es el formato abierto con el que `certeza` exporta e importa la memoria de un proyecto sin perder nada. El esquema está en `formato/esquema-v0.json` (JSON Schema 2020-12, `oamf_version: "0.1"`). El validador de referencia, `formato/validar.py`, solo usa la biblioteca estándar de Python.

## Qué cubre un paquete

- Metadatos del proyecto: nombre de la carpeta y las claves de configuración de `docs/esquema-registros.md`. Nunca rutas absolutas, credenciales ni ajustes de la nube.
- `estado.md`, `lecciones.md` y `pendientes.md`: texto literal con su huella SHA-256.
- `decisiones.jsonl`: todas las líneas en orden, con sus campos tal cual (`id`, `title`, `decision`, `discarded`, `why`, `date`, `status`, `supersedes`, `responde_a`, `procedencia`, `confianza`, `confirmacion` y cualquier campo desconocido). Si el archivo no es la serialización canónica, va también `texto_original`.
- `notas/**/*.md`: ruta relativa, contenido literal (encabezado y cuerpo), propiedades del encabezado y confianza.

Nombres neutrales del formato: tema = `title`, motivo = `why`, alternativas = `discarded`, fecha = `date`, estado = `status` (`x-oamf-alias` en el esquema).

## Cómo se ejecuta

```
python formato/conformidad/ejecutar.py
python formato/validar.py paquete.oamf.json
certeza exportar validar paquete.oamf.json
```

`casos.json` lista los casos válidos y, para cada inválido, el código de error que se espera. Una implementación cumple si acepta todo `validos/` y rechaza cada caso de `invalidos/` con ese código.

| Código | Qué rechaza |
|---|---|
| `falta_campo` | falta un campo obligatorio |
| `version_incompatible` | `oamf_version` distinta de `0.1` |
| `ruta_peligrosa` | ruta de nota con `..`, absoluta, con unidad de Windows, barra invertida, nombre reservado o sin `.md` |
| `ruta_repetida` | dos notas con la misma ruta (sin distinguir mayúsculas) |
| `fecha_invalida` | fecha que no es `AAAA-MM-DD` real o instante que no es UTC ISO 8601 |
| `ciclo_supersedes` | una cadena de `supersedes` vuelve sobre sí misma |
| `supersedes_inexistente` | `supersedes` apunta a una id que no está |
| `confianza_desconocida` | confianza distinta de `verificada` o `cuarentena` |
| `canal_desconocido` | canal de procedencia fuera de la lista |
| `estado_desconocido` | `status` fuera de la lista |
| `campo_desconocido` | campo no previsto donde el esquema no admite extensiones |
| `huella` | el SHA-256 no coincide con el contenido |
| `propiedades` | las propiedades no coinciden con el encabezado de la nota |
| `texto_original` | `texto_original` no da los mismos registros |

Los registros de decisiones sí admiten campos desconocidos: se conservan sin tocar en la ida y vuelta.

## Interoperabilidad

- **LoreKit.** El artículo "Agent memory needs its OpenTelemetry moment" (2026-11-07, https://www.lorekit.io/blog/open-agent-memory-format) propone que un formato compartido se compruebe con pruebas de conformidad y no con una implementación de referencia: ida y vuelta sin perder nada, atributos desconocidos que sobreviven a una reescritura y registros sustituidos que se leen como sustituidos. Esta suite hace esas tres comprobaciones. Correspondencias con su registro de ejemplo: `supersedes` = `supersedes`, `procedencia` = `written_by`, propiedades del encabezado = su envoltorio YAML. Su esquema y su formato en disco son MIT: https://github.com/mthines/lorekit
- **W3C.** El AI Agent Memory Interoperability Community Group (https://www.w3.org/community/ai-agent-memory-interop/, carta v1.1 adoptada el 2026-11-23) trabaja en perfiles de interoperabilidad, criterios de conformidad, vectores de prueba y una suite para memoria de agentes portable entre proveedores. El AI Knowledge Representation Community Group (https://www.w3.org/community/aikr/) mantiene vocabularios compartidos. La procedencia de OAMF se puede llevar a W3C PROV-O (https://www.w3.org/TR/prov-o/). Un grupo comunitario del W3C no publica Recomendaciones del W3C: OAMF es un formato abierto de `certeza`, no un estándar del W3C.

## Seguridad

- El exportador se niega si ve una clave o contraseña (dice el archivo y la línea, nunca el valor). Con `--sin-secretos` las tapa con `[SECRETO-REDACTADO]` y lo anota en `filtros.secretos`.
- Por defecto deja fuera lo que está en cuarentena (`filtros.cuarentena: excluida`); con `--incluir-cuarentena` lo lleva.
- Exportar e importar rechazan enlaces simbólicos, rutas que salgan de `memoria/` y archivos de más de 8 MB; un paquete no puede pasar de 64 MB.
- Importar solo escribe en una `memoria/` vacía o inexistente, valida antes de escribir y deja la memoria entera o nada.
