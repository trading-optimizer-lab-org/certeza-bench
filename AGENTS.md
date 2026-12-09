# memori

Repositorio maestro del sistema estandarizado de memoria y automejora `memori`.

## Reglas del repositorio
- Cualquier mejora a `mem.py`, hooks, `seccion-memoria.md` o `automejora.py` se hace aquí primero y luego se propaga a los proyectos con `python memori.py propagar`.
- Debe funcionar al 100% tanto en **proyectos de programación** como en **proyectos no técnicos** (sin exigir GitHub ni tests de código).
- Cero servidores residentes obligatorios, cero dependencias externas de pago y 100% compatible con Windows + entornos en la nube.
- No guardar secretos ni datos reales de clientes de otros proyectos en este repositorio.
- Antes de propagar: `python -m pytest -q tests` en verde y `python evaluar.py --benchmark --anti-overfit` sin regresiones. Los tests nunca tocan `~/.memori` ni la bóveda real.

<!-- memori:seccion-memoria -->
## Memoria

Al empezar ejecuta `python memoria/mem.py arranque`: avisos, estado y lecciones. Claude Code ya lo lanza.
**Antes de abrir notas enteras, proponer algo ya decidido o editar un archivo**, usa el buscador local:
- `python memoria/mem.py ask "<tema>"`: la frase del mejor resultado, su sección y los ids siguientes. Con sinónimos, añade `--alt "<otra forma>"`.
- `mem.py search "<tema>" --limit 5` y `mem.py expand <id> --query "<tema>"` si necesitas comparar opciones.
- `mem.py for-file "<ruta>"` en proyectos de código, antes de tocar un archivo.
- `python memoria/mem.py decide` y `supersede <id>` para decisiones (solo se sustituye la vigente; con `--responde-a`, o `Responde a:` en notas, se hallan con otras palabras). `mem.py confirm <nota.md>` renueva una nota `[REVISAR]`.
- `mem.py estado`: cambios sin subir a la nube o conflictos.

Qué va dónde:
- **Lo que falta y lo siguiente:** `memoria/estado.md` (máximo **4 KB**). Se reescribe entero al cerrar una tarea o antes de resumir. No es un diario: lo hecho va a `decisiones.jsonl` o a una nota.
- **Correcciones del usuario:** `memoria/lecciones.md` (máximo **3 KB**). Una línea con fecha y motivo. El histórico va a `memoria/notas/lecciones-historico.md`.
  - **Candado antes que texto:** si un fallo se repite **2 veces**, bloquéalo primero con un candado automático (código, hook o `.automejora/candados.json`). Solo si es imposible, propón la regla para `AGENTS.md` con el sí del usuario.
- **Decisiones (y lo descartado con su motivo):** `memoria/decisiones.jsonl`, solo vía `mem.py decide` / `supersede`. Nunca se edita a mano.
- **Datos sueltos útiles:** `memoria/notas/`, con su línea en `memoria/notas/MEMORY.md`. Cada nota lleva `confirmada: AAAA-MM-DD` y `fuente:`. Si cambia un dato, reescribe la nota en vez de duplicarla.
- **Arranque acotado:** `AGENTS.md` + `estado.md` + `lecciones.md` (y `pendientes.md` si existe) suman **≤ 12 KB**.
- **Fechas siempre completas** (nunca "hoy" ni "ayer"). **Nunca** guardes claves, contraseñas ni datos personales de terceros: si `lint` ve algo parecido a una clave, la copia en la nube se retiene.
- **Conflicto con la nube** (`[AVISO SYNC] ... conflicto` al arrancar): la versión remota está en `memoria/.mem/conflictos/`. Compárala y resuelve con `python ~/memori/memori.py nube resolver --carpeta . --usar local|remoto`.
- **Lo que valga para todos los proyectos:** propón subirlo al estándar en `~/memori`.
<!-- /memori:seccion-memoria -->
