# certeza

Repositorio maestro del sistema estandarizado de memoria y automejora `certeza`.

## Reglas del repositorio
- Cualquier mejora a `mem.py`, hooks, `seccion-memoria.md` o `automejora.py` se hace aquí primero y luego se propaga a los proyectos con `python certeza.py propagar`.
- Debe funcionar al 100% tanto en **proyectos de programación** como en **proyectos no técnicos** (sin exigir GitHub ni tests de código).
- Cero servidores residentes obligatorios, cero dependencias externas de pago y 100% compatible con Windows + entornos en la nube.
- No guardar secretos ni datos reales de clientes de otros proyectos en este repositorio.
- Antes de propagar: `python -m pytest -q tests` y `python -m pytest -q servidor/tests` en verde (por separado), y A/B pareado sin regresiones en Turbo CI (`benchmark-turbo.yml` en `certeza-bench`, `base_ref` = rama o SHA completo). `evaluar.py` no se ejecuta en local. Los tests nunca tocan `~/.certeza` ni la bóveda real.

<!-- certeza:seccion-memoria -->
## Memoria

Al empezar ejecuta `python memoria/mem.py arranque`: avisos, estado y lecciones. Claude Code ya lo lanza.
**Antes de abrir notas enteras, proponer algo ya decidido o editar un archivo**, usa el buscador local:
- `python memoria/mem.py ask "<tema>"`: la frase del mejor resultado y los ids siguientes; con `[VERIFICA]`/`[ZONA GRIS]`, compruébala o no consta. Con sinónimos, añade `--alt "<otra forma>"`.
- `mem.py search "<tema>" --limit 5` y `mem.py expand <id> --query "<tema>"` para comparar opciones.
- `mem.py for-file "<ruta>"` antes de tocar código.
- `python memoria/mem.py decide` y `supersede <id>` para decisiones (solo se sustituye la vigente; con `--responde-a`, o `Responde a:` en notas, se hallan con otras palabras). `mem.py confirm <nota.md>` renueva una nota `[REVISAR]`.
- `mem.py estado`: cambios sin subir a la nube o conflictos.

Qué va dónde:
- **Lo que falta y lo siguiente:** `memoria/estado.md` (máximo **4 KB**). Se reescribe entero al cerrar tarea o antes de resumir. No es un diario: lo hecho va a `decisiones.jsonl` o a una nota.
- **Correcciones del usuario:** `memoria/lecciones.md` (máximo **3 KB**). Una línea con fecha y motivo. El histórico va a `memoria/notas/lecciones-historico.md`.
  - **Candado antes que texto:** si un fallo se repite **2 veces**, bloquéalo con un candado automático (código, hook o `.automejora/candados.json`). Solo si es imposible, propón la regla para `AGENTS.md` con el sí del usuario.
- **Decisiones (y lo descartado con su motivo):** `memoria/decisiones.jsonl`, solo vía `mem.py decide` / `supersede`. Nunca se edita a mano.
- **Datos sueltos:** `memoria/notas/`, con su línea en `memoria/notas/MEMORY.md`. Cada nota lleva `confirmada: AAAA-MM-DD` y `fuente:`. Si cambia un dato, reescribe la nota en vez de duplicarla; si creas otra, ponle `sustituye: [[vieja]]`.
- **Arranque acotado:** `AGENTS.md` + `estado.md` + `lecciones.md` (y `pendientes.md` si existe) suman **≤ 12 KB**.
- **Fechas siempre completas** (nunca "hoy" ni "ayer"). **Nunca** guardes claves, contraseñas ni datos personales de terceros: si `lint` ve una clave, la copia en la nube se retiene.
- **Conflicto con la nube** (`[AVISO SYNC] ... conflicto` al arrancar): la remota está en `memoria/.mem/conflictos/`; compárala y resuelve con `python ~/certeza/certeza.py nube resolver --carpeta . --usar local|remoto`.
- **Lo que valga para todos los proyectos:** propón subirlo al estándar en `~/certeza`.
<!-- /certeza:seccion-memoria -->
