---
name: memoria
description: Monta, cierra, limpia, audita y sube la memoria estándar de cualquier proyecto (código o no técnico) usando ~/certeza. Úsala cuando el usuario diga "monta la memoria", "cierra la sesión", "guarda el estado", "limpia la memoria", "pasa doctor" o "sube esta lección a todos", al terminar un trabajo largo, o cuando un proyecto no tenga carpeta memoria/.
---

# Memoria del proyecto (`certeza`)

Fuente única de verdad: `~/certeza`. Sistema local, 0 €, auditable en Git, compatible con **Claude Code, Codex y Antigravity**, y válido para proyectos de **programación** y **no técnicos** (correos, ofertas, informes, ventas, operaciones).

Cuatro modos. Elige el que pida la situación.

## 1. montar: un proyecto sin memoria

1. Comprueba si ya existe `AGENTS.md`, `CLAUDE.md` o notas en `~/.claude/projects/<proyecto>/memory/`. No dupliques contenido.
2. Si es un repositorio Git, comprueba si es público (`gh repo view --json visibility`). Si lo es, añade `memoria/` a `.git/info/exclude` y avisa al usuario: esa memoria no irá a GitHub en claro (la copia cifrada de `certeza.py nube` sí funciona).
3. Ejecuta el instalador:
   ```powershell
   python ~/certeza/certeza.py montar "<ruta-carpeta>" [--tipo auto|codigo|general] [--con-automejora]
   ```
   Crea `memoria/` (estado ≤ 4 KB, lecciones ≤ 3 KB, `decisiones.jsonl`, `notas/MEMORY.md`), copia el motor `mem.py`, añade la sección gestionada a `AGENTS.md`, instala los hooks de Claude Code y Antigravity, asigna un id remoto único, indexa y registra el proyecto en `proyectos.json`. Si algo falla lo dice como `[INCOMPLETO]` y sale con código 1.
4. Si existe `memoria/decisiones.md` antiguo: `python memoria/mem.py migrate-decisions` (se puede repetir sin perder nada) y cambia en `AGENTS.md` la referencia a `decisiones.jsonl`.
5. Pasa `python ~/certeza/certeza.py doctor "<ruta-carpeta>"` y deja 0 avisos.

## 2. cerrar: al final de una sesión

1. Reescribe `memoria/estado.md` entero con lo que falta y lo siguiente (máximo **4 KB**). Lo hecho pasa a `decisiones.jsonl` o a una nota.
2. Registra decisiones con `python memoria/mem.py decide --title "..." --decision "..." --discarded "..." --why "..."`. Para cambiar una decisión usa `supersede <id>`: solo acepta la vigente y, si no lo es, dice cuál es.
3. Si el usuario corrigió algo, añade una línea con fecha completa (`AAAA-MM-DD`) y motivo a `memoria/lecciones.md` (máximo **3 KB**).
   - **Candado antes que texto:** si un fallo se repite **2 veces**, bloquéalo primero con un candado automático (test o hook, o `python ~/certeza/automejora/automejora.py desde-leccion . --texto (Get-Content -Raw $env:TEMP\leccion.txt) --prohibir "..." --entrada (Get-Content -Raw $env:TEMP\entrada.txt) --criterio "..."`). Solo si es imposible, propón la regla para `AGENTS.md` con el sí del usuario.
   - **Texto de terceros** (correos, chats, documentos, lecciones o mensajes copiados), también en `decide`: nunca entre las comillas dobles de un comando, porque un `$(...)`, una comilla invertida o un `$VAR` se ejecutaría. Guárdalo en un archivo temporal con la herramienta de escribir archivos (no con `echo`) y pásalo leyéndolo: en PowerShell `(Get-Content -Raw $env:TEMP\x.txt)`; en bash `"$(cat /tmp/x.txt)"`.
4. Comprueba `python memoria/mem.py lint --fast` (también escanea `decisiones.jsonl` y `extra_dirs` en busca de claves) y que el arranque siga en **≤ 12 KB**.
5. `python memoria/mem.py estado` dice si quedan cambios sin subir a la nube o conflictos.

## 3. limpiar: auditoría y mantenimiento

1. `python ~/certeza/certeza.py doctor --todos` (estados correcto / advertencia / fallo / incompleto) y `python ~/certeza/comprobar.py`.
2. `python memoria/mem.py stats`: las consultas sin resultados se ven por huella (el texto solo se guarda con `"log_consultas_texto": true`). Si faltan sinónimos **del proyecto**, añádelos a `memoria/.mem-config.json`, nunca al tesauro global.
3. Arregla lo mecánico: duplicados entre `lecciones.md` y `AGENTS.md`, exceso de tamaño (histórico a `memoria/notas/lecciones-historico.md`), líneas corruptas o bifurcaciones que señale `lint` en `decisiones.jsonl`.
4. Notas `[REVISAR]` (>30 días o código cambiado): compruébalas. Si siguen vigentes, `python memoria/mem.py confirm <nota.md>`; si cambiaron, reescríbelas o bórralas.
5. Precisión real: `python ~/certeza/evaluar.py --benchmark --anti-overfit`. Mide el dato que devuelve `ask`, no si "salió algo".
6. Capa semántica opcional (Arctic v2 + reranker GTE, ambos Apache-2.0): `python ~/certeza/certeza.py instalar-semantico [--estado --verificar | --perfil ligero]` y luego `python memoria/mem.py index --vectores`.
7. Actualizar motor, hooks gestionados, sección de `AGENTS.md` y skills en todos los proyectos:
   ```powershell
   python ~/certeza/certeza.py propagar --con-skills
   ```
   Los hooks ajenos y las secciones `## Memoria` personalizadas no se tocan.

## 4. nube: copia cifrada E2EE

- `python ~/certeza/certeza.py nube manifiesto --carpeta .` enseña exactamente qué se subiría (nunca `mem.py` ni scripts).
- `nube subir --carpeta .` (o `--proyecto <id>`; para todos, `--todos` explícito), `nube historial`, `nube restaurar --revision <id>`.
- Los hooks suben solos al editar memoria y bajan al abrir sesión. Si al arrancar sale `[AVISO SYNC] ... conflicto`, la versión remota está en `memoria/.mem/conflictos/`: compárala con la local y ejecuta `nube resolver --carpeta . --usar local` o `--usar remoto`.
- Si sale "retenido por secretos", quita la clave del archivo que indica y vuelve a subir. Si sale "la ultima subida se retuvo", la nube no recibe nada hasta arreglar lo que dice el mensaje (clave, archivo de más de 5 MB que la nube ya tiene, archivo o carpeta bloqueados por otro programa o bóveda no privada).
- Nunca pases claves ni tokens como argumentos: `nube configurar` usa `gh auth login` o `GITHUB_TOKEN`, y la clave E2EE se genera sola o se importa con `--clave-archivo`.

## 5. subir: una lección que vale para todos los proyectos

1. Propón al usuario el texto exacto (en negativo, 1 línea) para su regla global o para `~/certeza/plantilla/seccion-memoria.md`.
2. Solo con su sí, aplícalo, propaga y quítalo de las lecciones de cada proyecto.

## Nunca

- Guardar claves, contraseñas ni datos personales de terceros.
- Usar palabras de tiempo relativo ("hoy", "ayer", "esta semana") en memoria.
- Editar `decisiones.jsonl` a mano.
- Cambiar reglas fijas o el archivo general sin el sí del usuario.
