# Usar la memoria de certeza con Obsidian (sin plugin)

La memoria de certeza son archivos Markdown normales dentro de `memoria/`. Obsidian los abre tal cual: no hace falta instalar ningún plugin ni cambiar nada en certeza. Puedes leer y editar las notas en Obsidian y seguir buscando con `certeza` a la vez.

## Qué entiende certeza de Obsidian

| Lo que escribes en Obsidian | Qué hace certeza |
|---|---|
| `[[nota]]` | Enlace a otra nota. Cuenta para la red de enlaces (`mem.py expand`). |
| `[[nota\|Texto visible]]` | El destino es `nota`. Se busca por las dos cosas: el nombre de la nota y el texto visible. |
| `[[nota#Sección]]` | El destino es `nota`. La sección también se puede buscar. |
| `[[nota\|Alias]]` dentro de una tabla, escrito `[[nota\\|Alias]]` | Igual que el anterior: el destino es `nota`. |
| Propiedades `tags` y `aliases` | Se pueden buscar: un alias encuentra la nota igual que su nombre. No cambian el título que se muestra. |
| Propiedades `created` y `updated` | Se guardan en la cabecera y no se mezclan con el texto que se busca. |
| Texto en bloque (`description: >` o `description: \|`) | Se lee como una sola línea. |
| Callouts `> [!note] Título`, `> [!warning]` | El texto se busca normal. Para los vectores y el reordenado se lee como `> Título`, sin la marca `[!note]`. |
| Carpetas `.obsidian/` y `.trash/` | No se leen, no se indexan y nunca se tocan. Tampoco entran en la copia en la nube. |

Lo que certeza no hace sin plugin: no resuelve un enlace `[[Alias]]` hacia la nota que tiene ese alias en `aliases` (la nota sí se encuentra al buscar por el alias) y no lee propiedades anidadas, es decir, una propiedad con otras propiedades dentro.

## Opción A: abrir `memoria/` como bóveda

Es lo más sencillo si solo quieres ver la memoria de un proyecto.

1. Abre Obsidian y pulsa **Abrir carpeta como bóveda**.
2. Elige la carpeta `memoria` del proyecto, por ejemplo `C:\Users\tu-usuario\mi-proyecto\memoria`.
3. Obsidian crea dentro una carpeta `.obsidian/` con sus ajustes. Para que no acabe en Git, añade estas dos líneas al archivo `memoria/.gitignore`:

   ```
   .obsidian/
   .trash/
   ```

   `.trash/` es la papelera de Obsidian, si la tienes activada en **Ajustes > Archivos y enlaces > Archivos eliminados**.
4. Las notas están en `notas/`. `estado.md` y `lecciones.md` también se ven, pero edítalos con cuidado: tienen límite de tamaño.

## Opción B: enlazar `memoria/` dentro de una bóveda que ya tienes

Útil si ya usas una bóveda grande y quieres la memoria de uno o varios proyectos dentro. Los ajustes de Obsidian se quedan en tu bóveda y no tocan el proyecto.

En Windows, abre una consola **cmd** y ejecuta, cambiando las rutas:

```
mklink /J "C:\Users\tu-usuario\MiBoveda\certeza-mi-proyecto" "C:\Users\tu-usuario\mi-proyecto\memoria"
```

En macOS o Linux:

```
ln -s ~/mi-proyecto/memoria ~/MiBoveda/certeza-mi-proyecto
```

Obsidian muestra la carpeta enlazada como una carpeta más. Si alguna vez quitas el enlace, borra solo el enlace, nunca el contenido.

## Escribir notas que se entiendan bien en los dos lados

Un ejemplo de nota que funciona igual en Obsidian y en certeza:

```markdown
---
confirmada: 2026-12-01
fuente: reunión de reparto
tags:
  - logistica
aliases:
  - Reparto norte
---
# Ruta norte

> [!note] Horario
> La furgoneta sale a las 7:00 del almacén.

La coordina [[equipo-reparto|el equipo de reparto]]. Pasos de carga en [[procedimientos#Carga]].
```

- Mantén `confirmada:` y `fuente:`: certeza los usa para avisar con `[REVISAR]` de las notas viejas.
- Usa listas en bloque, un elemento por línea con `- `, como en el ejemplo. Evita las listas en línea `[a, b]`.
- Fechas como `AAAA-MM-DD`, sin hora.
- Si una nota sustituye a otra, pon en la cabecera `sustituye: "[[nota-vieja]]"`. Obsidian lo muestra como enlace y certeza deja de dar la vieja como vigente.
- Si añades una nota nueva, pon su línea en `notas/MEMORY.md`, como siempre.

## Vista de grafo y propiedades

- **Graph View** (vista de grafo) muestra los enlaces `[[...]]` entre notas. Son los mismos que sigue `mem.py expand`.
- **Properties** (propiedades) muestra la cabecera de cada nota. En las notas que genera `certeza ingerir` verás `generada: certeza-ingerir` y `fuente_sha`, la huella del archivo del que salió la nota. No las cambies a mano: sirven para avisar si esa fuente cambia.

## Buscar con certeza mientras Obsidian está abierto

Obsidian y certeza pueden estar abiertos a la vez. certeza vuelve a indexar sola lo que cambias en Obsidian la próxima vez que buscas:

```
python memoria/mem.py ask "a qué hora sale la ruta norte"
```

También responde al buscar por un alias, como `"Reparto norte"`, o por una etiqueta.

Si una nota generada por `certeza ingerir` sale con `[REVISAR] ... sale de la fuente ...` en `python memoria/mem.py lint`, es que el chat o archivo del que salió ha cambiado después. certeza no toca la nota: revísala contra la fuente y, cuando esté bien, confírmala con `python memoria/mem.py confirm <nota.md>`.
