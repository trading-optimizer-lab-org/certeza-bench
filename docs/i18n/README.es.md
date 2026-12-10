# memori

[English](../../README.md) · **Español** · [中文](README.zh.md) · [हिन्दी](README.hi.md) · [Português](README.pt.md) · [Français](README.fr.md) · [Deutsch](README.de.md) · [日本語](README.ja.md) · [한국어](README.ko.md) · [Русский](README.ru.md) · [العربية](README.ar.md)

Memoria de proyecto local para agentes de IA (Claude Code, Codex, Antigravity y cualquier agente que pueda ejecutar Python).
Guarda lo que sabe un proyecto en archivos de texto plano dentro del propio proyecto, responde a las preguntas con la frase exacta que contiene la respuesta y **se abstiene en lugar de adivinar** cuando la memoria no la tiene.

- **Archivos de texto plano que puedes leer y comparar:** Markdown para el estado, las lecciones y las notas, JSONL para las decisiones y un índice SQLite local que se puede reconstruir en cualquier momento.
- **0 dependencias obligatorias:** el motor es un único archivo de Python que funciona solo con la biblioteca estándar.
- **0 servidores residentes:** cada función es un comando corto o un hook del agente.
- **Búsqueda que prioriza la abstención:** si ningún pasaje relaciona las palabras por las que has preguntado, `ask` lo dice.
- **Copia opcional en la nube con cifrado de extremo a extremo:** AES-256-GCM, cifrada en tu equipo y guardada en un almacén que es tuyo.
- **Proyectos técnicos y no técnicos:** repositorios de código, pero también carpetas de correo, ventas, operaciones o estudio, siempre que las gestione un agente de IA.

> Estado: primera versión de código abierto. El código, los mensajes de la línea de comandos y las plantillas están mayoritariamente en español; la documentación se escribe primero en inglés.

---

## Inicio rápido (2 minutos)

Necesitas Python 3.10+ y Git. El motor busca memori en `~/memori` o en `$MEMORI_HOME`.

**Linux y macOS**

```bash
git clone https://github.com/<owner>/memori.git ~/memori
python3 ~/memori/memori.py montar ~/path/to/your-project     # "montar" = set up
cd ~/path/to/your-project
python3 memoria/mem.py arranque                               # boot summary: state, lessons, warnings
python3 memoria/mem.py decide --title "Database" --decision "Use SQLite in a single local file" --why "No server to run"
python3 memoria/mem.py ask "which database do we use?"
```

**Windows (PowerShell)**

```powershell
git clone https://github.com/<owner>/memori.git $HOME\memori
python $HOME\memori\memori.py montar C:\path\to\your-project
cd C:\path\to\your-project
python memoria\mem.py arranque
python memoria\mem.py decide --title "Database" --decision "Use SQLite in a single local file" --why "No server to run"
python memoria\mem.py ask "which database do we use?"
```

Si lo clonas en otra carpeta, define `MEMORI_HOME` con esa ruta. Opcional: `python -m pip install -e ".[cloud,docs]"` dentro del clon añade el comando `memori`, además del almacén en la nube y la indexación de PDF, Excel y Word.

`montar` crea `memoria/` en tu proyecto, añade una sección gestionada a `AGENTS.md` e instala hooks para que el agente cargue la memoria al empezar cada sesión. A partir de ahí, el agente lee y escribe la memoria por su cuenta; tú también puedes, porque son solo archivos.

### Servidor MCP (Claude Desktop, Cursor, Windsurf, Claude Code, Zed)

```bash
python ~/memori/memori.py mcp-config --client cursor --carpeta ~/ruta/a/tu-proyecto
```

Imprime solo el fragmento JSON para ese cliente (el archivo de destino sale por stderr). El servidor es un proceso local `stdio` sin dependencias extra: por defecto ofrece `ask` y `expand` (221 tokens de definiciones), `--write` añade un `decide` idempotente y `--lectura alias=RUTA` añade `ask_todos` y `pulso` de solo lectura sobre otros proyectos. Habla MCP de `2024-11-05` a `2025-11-25` (con saludo) y `2026-07-28` (metadatos por petición, `server/discover`). Las herramientas no aceptan rutas; solo se indexan fuentes de `memoria/`, en un índice privado en memoria, sin seguir enlaces y sin nada que parezca una clave. Usado en solo lectura, no escribe nada en tu proyecto.

---

## Qué guarda

| Archivo | Para qué sirve | Límite |
| --- | --- | --- |
| `memoria/estado.md` | Lo que está en curso y lo que viene después. Se reescribe, no se va ampliando. | 4 KB |
| `memoria/lecciones.md` | Correcciones del usuario, cada una en una línea con fecha. | 3 KB |
| `memoria/decisiones.jsonl` | Decisiones y lo que se descartó. Solo se añaden entradas; `supersede` sustituye la vigente. | sin límite |
| `memoria/notas/*.md` | Datos que merece la pena conservar, cada uno con `confirmada:` (fecha) y `fuente:` (origen). | sin límite |
| `AGENTS.md` + estado + lecciones | Lo que carga el agente al arrancar. | 12 KB en total |

La búsqueda es local: SQLite FTS5 con BM25, singular/plural y números escritos con letra, sinónimos genéricos del idioma más sinónimos propios de cada proyecto, y cadenas de decisiones para que una decisión sustituida nunca gane a la vigente. Una capa semántica opcional (`memori.py instalar-semantico`) añade un modelo de embeddings y un reranker en ONNX (`snowflake-arctic-embed-m-v2.0` y `gte-multilingual-reranker-base`, ambos con licencia Apache-2.0), que procesan un texto cada vez y sin servidor. Las secciones largas se parten en trozos de unos 450 caracteres que se solapan, cada uno con su título, descripción y sección, así que no se pierde nada más allá del primer párrafo. Los candidatos léxicos y semánticos entran en un solo grupo de unos 15; el reranker ve solo el mejor trozo de cada uno, los ordena, y el mismo umbral decide para todos si se responde o se abstiene. Los identificadores exactos (ids, códigos, matrículas, versiones) no cargan los modelos.

---

## Benchmarks

`evaluar.py` ejecuta el flujo real de `ask`: toma su primera respuesta, sin mirar la solución esperada, y la puntúa. **Respuesta** significa que el primer documento es el correcto, que su pasaje contiene el valor esperado y que no se cuela ningún valor ya sustituido. **Erróneas** cuenta las preguntas con respuesta que recibieron una respuesta equivocada en vez de una abstención. **Abstención** es el porcentaje de preguntas sin respuesta posible en las que `ask` no devolvió nada, como debía. Las **trampas del mismo tema** se generan solas: se quita el archivo que tiene la respuesta y se repite la pregunta, así que lo correcto es "no encontrado".

| Batería | Preguntas | Respuesta | Erróneas | Abstención | Trampas del mismo tema |
| --- | --- | --- | --- | --- | --- |
| Estándar (logística y administración, el ámbito sobre el que se construyó el sistema) | 38 (32 con respuesta + 6 sin respuesta) | 87,5 % | 0 | 100 % | 100 % (21) |
| Examen de desarrollo (tienda online; está en el repositorio, no es secreto) | 12 (10 + 2) | 100 % | 0 | 100 % | 100 % (8) |
| Notas largas (6 notas de más de 1.500 caracteres, 30 actas parecidas) | 34 (29 + 5) | 82,8 % | 2 | 80 % | 100 % (28) |
| Antisobreajuste (6 ámbitos nuevos, 100 notas de distracción) | 60 (48 + 12) | 83,3 % | 0 | 100 % | 100 % (35) |
| Federada (`ask-todos` sobre 5 proyectos sintéticos) | 10 (8 + 2 trampas) | 100 % | 0 | 100 % | - |
| Examen externo reservado (reformas y obra civil) | 36 (30 + 6) | 90,0 % | 0 | 100 % | 95,5 % (22) |
| **Duro v2** (`--duro`: 5 proyectos inventados grandes, 309 archivos, 1.471 secciones, 128 decisiones) | 345 (269 + 76) | 68,0 % | 32 | 90,8 % | 65,0 % (100) |

El benchmark duro (`python evaluar.py --duro`, v2 desde el 2026-12-09) es el realista y está pensado para encontrar agujeros, no para quedar bien: cinco proyectos inventados de dominios muy distintos, 16 categorías de pregunta y cuatro tipos de trampa. Motor actual en GitHub Actions, Ubuntu, el 2026-12-10, con tres métricas clave:

- **Precisión útil 68,0 %** (183/269, intervalo del 95 % 62,2-73,3 %): el primer pasaje trae el dato exacto y ningún valor sustituido. Un agente que lea también los 3 candidatos de la zona gris llegaría al **77,3 %**.
- **Tasa de no-engaño 88,7 %**: 1 - (respuestas erróneas + trampas contestadas) / las 345 preguntas. Abstenerse no engaña.
- **Tokens por acierto 106,0** con la zona gris incluida (67,0 contando solo las respuestas).

Primer documento correcto 75,1 %, 32 erróneas, 54 abstenciones y 1 valor sustituido colado; 7 trampas contestadas, antes 12. Lo mejor: negaciones 84,2 %, `estado.md` 82,4 %, gemelas 81,8 %, cadenas de decisiones 77,4 %. Lo peor: paráfrasis 22,2 %, erratas 61,9 %, notas largas 65,5 %, idioma cruzado 66,7 %; el multisalto sube al 70,6 %. Trampas: 100 % en gemelas inexistentes y otro dominio, 85,7 % en presuposiciones falsas, 78,3 % en el mismo tema, 65,0 % al retirar el documento. Latencia p50 622 ms, p95 1,4 s, p99 1,9 s. RAM pico 1,68 GB. Vive en el repositorio, así que es una prueba dura, no ciega.

**Estrés de escala** (`--estres-escala`): un proyecto con 260 decisiones y tres notas gigantes de 72-82 KB, más un federado duro de 4 proyectos. 56,0 % de aciertos (28/50), la decisión vigente encontrada entre 260 en 6 de 6 casos, 0 respuestas que mezclan proyectos en el federado, 51,8 tokens por consulta.

**Benchmarks públicos** (solo recuperación, sin LLM, en CPU, 0 $; detalle en [benchmarks-publicos.md](../benchmarks-publicos.md)): LongMemEval_S (500 preguntas) R@5 96,6 %, R@1 90,2 %, abstención 86,7 %; LoCoMo (1.986 preguntas) R@5 93,8 %, R@1 74,7 %; MIRACL dev (648 consultas en español y 799 en inglés, con unos 2.000 distractores aleatorios por idioma) nDCG@10 0,845 y 0,836. Miden recuperación, no una respuesta redactada por un modelo, así que no se comparan con clasificaciones que usan un LLM para leer y juzgar.

**Turbo CI**: la batería entera corre en 30 trabajos en paralelo en GitHub Actions en unos 3 minutos, y una repetición sin conexión de la traza vuelve a puntuar todas las preguntas en 0,1 s sin cargar modelos.

Los umbrales priman la precisión: entre estas baterías y sus trampas el motor da 4 respuestas erróneas donde la versión anterior daba 22, a cambio de abstenerse en algunas preguntas muy parafraseadas. Se calibraron solo con las baterías estándar, de desarrollo y de notas largas; la de antisobreajuste, el examen externo y los proyectos reales solo se usaron para comprobar.

Reprodúcelo con `python evaluar.py --benchmark --anti-overfit --federado` y `python evaluar.py --duro` (de uno en uno). El examen externo reservado es un JSON privado que se guarda fuera del repositorio para que nadie ajuste el sistema contra él; apunta `MEMORI_EXAMEN_EXTERNO` a tu propio archivo para ejecutar uno. Su formato aparece en `python evaluar.py --help`.

**Lee estas cifras con cautela.** Salen de memorias sintéticas y ordenadas. Las memorias reales son más caóticas: las notas usan palabras distintas de las de la pregunta, los nombres se repiten entre clientes y los datos se quedan anticuados. En proyectos reales la tasa de acierto es menor, y la mayoría de los fallos son preguntas formuladas con otras palabras que no comparten ninguna con la nota. La decisión de diseño es **abstenerse antes que inventar**: una respuesta equivocada dicha con seguridad cuesta más que un "no lo encuentro, mira aquí".

---

## Diseño

**Por qué `mem.py` es un único archivo portable.** Cada proyecto lleva su propia copia del motor en `memoria/mem.py`, así que funciona en cualquier máquina con Python sin instalar nada, incluidos los entornos aislados en la nube y la integración continua. La copia maestra está en este repositorio y `python memori.py propagar` actualiza todos los proyectos registrados. El motor nunca se sincroniza a través de la nube: solo viajan los datos, y el código siempre sale de esta plantilla.

**Cómo funciona la nube cifrada (`memori.py nube ...`).** Solo se empaquetan los archivos de datos (`.md`, `.jsonl`, `.json`, `.txt`, `.csv`) de `memoria/` y de las carpetas que indiques. El paquete se cifra en tu equipo con AES-256-GCM, con una clave aleatoria de 32 bytes guardada en `~/.memori/nube.json` (o con una frase de contraseña larga reforzada con scrypt). La cabecera (proyecto, revisión, revisiones padre, resumen del manifiesto) va autenticada, así que un paquete de otro proyecto o manipulado se rechaza antes de cambiar nada en local. Cada subida es una revisión inmutable que indica sus revisiones padre; si dos máquinas suben a la vez, se crean ramas visibles que la siguiente sincronización fusiona, y los archivos que difieren se apartan en `memoria/.mem/conflictos/` hasta que los resuelvas. Los destinos de almacenamiento son GitHub Releases en un repositorio **privado** o un bucket compatible con S3, como Cloudflare R2; memori comprueba que el almacén es privado antes de subir y retiene la subida si ve algo que parece un secreto. Si pierdes la clave, la copia en la nube queda ilegible, y es así a propósito.

**Por qué funciona en proyectos no técnicos.** Nada exige código, tests ni GitHub. Una carpeta de correos de clientes o de apuntes de estudio recibe el mismo archivo de estado, las mismas lecciones, las mismas decisiones y la misma búsqueda. El agente lleva el registro: reescribe el estado al terminar una tarea, anota las decisiones con sus motivos y consulta la memoria antes de volver a decidir algo.

**Otras garantías.**

- Qué sale de tu equipo: nada, salvo `instalar-semantico` (descarga modelos de versión fijada), `nube` (paquetes cifrados hacia tu almacén), `automejora.py mejorar` (envía tus instrucciones al modelo que elijas, y lo avisa antes) y el hook opcional `memoria/sincronizar.sh` (push en texto plano solo a un repositorio de GitHub que `gh` confirme como privado, y solo después de que pase `mem.py lint --fast`).
- Concurrencia: bloqueos de archivos del sistema operativo, escrituras atómicas y una bandeja de entrada idempotente para chats en paralelo.
- Los errores repetidos reciben un candado, no más texto: un test, un hook o una regla en `.automejora/candados.json`.

---

## Estructura del repositorio

```text
memori/
├── memori.py          # Master CLI: montar, propagar, doctor, pulso, ask-todos, nube, instalar-semantico
├── registro.py        # Per-machine project registry in ~/.memori/proyectos.json
├── federacion.py      # Cross-project pulse and search
├── evaluar.py         # Benchmarks of the real ask flow
├── comprobar.py       # Fast health check without AI
├── nube/              # Encrypted cloud copy (crypto, packaging, backends, sync)
├── plantilla/         # What gets copied into each project: mem.py, hooks, AGENTS.md section, sync script
├── automejora/        # Self-improvement loop with locks and a held-out exam
├── skills/            # Agent skills (memoria, metaharness, automejora)
└── tests/             # python -m pytest -q tests
```

Las preferencias personales (idioma, rutas locales, herramientas) van en `~/.memori/reglas-personales.md`, fuera de Git; `memori.py propagar-reglas` las añade después de las reglas genéricas en los archivos de instrucciones globales de tus agentes.

---

## Contribuir y seguridad

Consulta [CONTRIBUTING.md](../../CONTRIBUTING.md) y [SECURITY.md](../../SECURITY.md). Publicado bajo la [licencia MIT](../../LICENSE).
