# Ola 1: higiene del motor, federacion, MCP y nube, y adaptadores publicos

Rama `exp/ola1-higiene-publicos` desde `b547772` (2026-12-10). Medido solo en `trading-optimizer-lab-org/certeza-bench`
(GitHub Actions), con ramas temporales huerfanas `bench/ola1` y `bench/ola1-sin-contenedor`, borradas al cierre.

## 1. Que entra

### Motor (`motor/`, `plantilla/mem.py` regenerado)
- **Premisa registrada en todas las vias.** `ask_ctx` llama a `premisa_registrada` antes de buscar: CLI, federado,
  MCP y benchmarks devuelven `estado = premisa_desmentida` (sin cargar modelos). El MCP ya no la comprueba aparte.
- **Nota caducada detras de lo mas reciente aceptado.** Si el primer resultado es una nota caducada, pasa detras de
  cualquier candidato aceptado del mismo tema que sea estado, pendiente, decision o una nota confirmada despues,
  aunque este en VERIFICA. Antes solo cedia ante una nota FIRME.
- **Pool corto en proyectos pequenos.** Si el proyecto cabe entero en el pool del reranker (<= 15 secciones) y el
  pool tiene menos de 5 candidatos, el salto se mide sobre la nota media fija (o la mediana real si es mayor):
  hace falta nota media + salto sobre ella (gte: logit >= 0,38) o nota alta. Antes, con < 3 candidatos, la
  referencia era `medio - 1,0` y pasaba cualquier candidato con nota media.
  - Primera version (en todo pool < 5): el A/B pareado perdio `brezo-024` (1 candidato de 272 secciones, logit
    0,277) y las notas largas clasicas cayeron a 18/29. En un proyecto grande un pool corto ya es evidencia: los
    demas no pasaron el filtro de similitud. Se restringio a proyectos que caben enteros en el pool (`407e35e`).
- **`firme` solo con evidencia.** Sin reranker ya no hay FIRME por defecto: solo el codigo o version exactos de la
  consulta (`con_id`), el camino rapido de codigo o, en `ask`, la entidad nombrada presente en el pasaje. Lo demas
  sale como VERIFICA y debe traer el tipo de dato pedido. El camino rapido de codigo ya no mete parciales.
- **Titulo contenedor.** Una entidad que sale en el titulo de mas del 30 % de las notas (y de 3 como minimo), como
  "Conversation between Caroline and Melanie, session N" o "Cliente X - visita N", no distingue ninguna nota: para
  ella el filtro de entidad mira la seccion y el cuerpo, no el titulo. Interruptor: `FILTRO_CONTENEDOR` en
  `motor/pasaje.py`.
  - Desviacion del encargo: se mide por entidad (fraccion de notas con la entidad en el titulo), no por titulo
    exacto repetido. En LoCoMo cada titulo lleva sesion y fecha y ninguno se repite literalmente.
- **ask en solo lectura** (`MEM_SOLO_LECTURA=1`): abre el indice sin reindexar si existe. Lo usa `ask-todos`.

### Federacion, CLI, MCP y nube
- `federacion._leer_texto_seguro` y `mcp_workspace._decodificar`: BOM UTF-16, despues UTF-8, cp1252 y por ultimo
  UTF-16 sin BOM (antes UTF-16 sin BOM convertia binarios y cp1252 en basura).
- `ask-todos` pasa `MEM_SOLO_LECTURA=1` a cada proyecto: sin reindexar ni gastar el plazo de 15 s en indexar.
- `certeza.py propagar`: un error en un proyecto se cuenta y se sigue con los demas.
- MCP: `expand` y `ask_todos` neutralizan lineas que empiezan por `[` (no pueden fingir `[PREMISA DESMENTIDA]`);
  `refrescar` conserva lo indexado si un archivo esta bloqueado (`OSError`); el error de id repetido responde con
  id null para no casar con la peticion en curso.
- Nube: `recover()` va dentro del bloque que registra `ultimo_error` (un fallo al deshacer queda como `error_local`
  y no se sincroniza encima). Los `.jsonl` se fusionan a 3 bandas con la revision base si se puede leer (su huella
  debe casar con el manifiesto): una linea borrada en un lado no resucita. Si no cambia nada se devuelven los bytes
  locales y, si cambia, se conservan su BOM y su CRLF.

### Adaptadores publicos (`benchmarks_publicos.py`)
- LongMemEval: `question_date` es el "hoy" del motor (`fijar_hoy`: solo mueve la edad de las notas). Si la
  pregunta pide una fecha (`when...`, `what date`, `on what day`; solo por su texto, nunca por su categoria), la
  fecha de la sesion va en el titulo de cada turno y el motor la antepone al pasaje.
- LoCoMo: la categoria 5 guarda `adversarial_answer` como `trampa` y los turnos de evidencia como
  `turnos_trampa`. Metricas nuevas: `trampa_turno` (contesta con el turno de la otra persona) y `trampa_dato`
  (su dato sale en el pasaje; "yes"/"no" no cuentan). Lo correcto sigue siendo abstenerse (evaluador oficial).

## 2. Duro v2: A/B pareado en el mismo runner

Run `48556952525` (`bench/ola1` = `407e35e` frente a `main` de `certeza-bench` = motor de `b547772`), 345/345 pares
en la misma CPU.

| Metrica | Base | Ola 1 | McNemar |
|---|---:|---:|---|
| Precision util global | 70,3 % (189/269) | 70,3 % | 0 / 0, `p = 1,0` |
| No-engano global | 90,4 % | 90,4 % | |
| `dev` precision util / no-engano | 75,9 % / 93,4 % | 75,9 % / 93,4 % | 0 / 0 |
| `test` sellado | 61,7 % / 85,8 % | 61,7 % / 85,8 % | 0 / 0 |
| Erroneas / trampas contestadas | 25 / 8 | 25 / 8 | |
| Trampas por retirada | 66/100 | 66/100 | |
| Estres de escala | 27/50, err 12, trampas 10/15 | igual | |

Baterias sin pareja en modo A/B: se corrieron `main` (run `48560991760`) y `bench/ola1` (run `48561083903`) solos
en la misma tanda. Clasicas iguales: estandar 28/32, desarrollo 10/10, notas largas 25/29 con los mismos 6 fallos,
federado 100 %, calibracion ciega paráfrasis 7/40. Antisobreajuste: 38 en `main` (Intel con VNNI), 38 en el A/B de
Ola 1 (AMD EPYC 9V74, VNNI) y 37 con el mismo commit en otro runner (AMD EPYC 7763, sin VNNI): ruido de CPU.

Ablacion del titulo contenedor en Duro (run `48550985498`, `bench/ola1-sin-contenedor` frente a `bench/ola1`, misma
CPU): 0 ganadas, 0 perdidas en global, `dev` y `test`.

## 3. Publicos

Datasets completos. Base fresca: `main` de `certeza-bench` (run `48550997755`, adaptador viejo). Ola 1: `bench/ola1`
= `407e35e` (run `48556959243`). Runners distintos: diferencias de 1-2 preguntas son ruido de CPU (medido en LoCoMo:
+12/-10 en single-hop entre dos ramas sin el cambio).

| Cifra | `main` | Ola 1 |
|---|---:|---:|
| LongMemEval temporal: ask responde / top-1 | 7,1 % / 6,3 % | 7,1 % / 6,3 % |
| LongMemEval global: ask responde / top-1 | 42,1 % / 40,9 % | 41,7 % / 40,4 % |
| LongMemEval knowledge-update top-1 | 73,6 % | 75,0 % |
| LongMemEval abstencion | 83,3 % | 83,3 % |
| LoCoMo adversarial: abstencion | 40,6 % | **59,2 %** |
| LoCoMo adversarial: turno de la otra persona / dato trampa | 33,9 % / 22,5 % (*) | **14,3 % / 9,8 %** |
| LoCoMo single-hop: ask responde / top-1 (sesion) | 62,9 % / 58,0 % | 57,8 % / 53,7 % |
| LoCoMo single-hop: turno@1 / dato en el pasaje | 41,4 % / 28,0 % | 41,4 % / 28,7 % |
| LoCoMo multi-hop / temporal / open-domain top-1 | 28,4 / 46,7 / 19,8 % | 26,6 / 47,0 / 15,6 % |
| MIRACL global: R@5 / ask top-1 | 75,4 % / 61,4 % | 75,6 % / 61,2 % |

(*) `main` no tiene esas metricas (adaptador viejo): es la rama sin filtro contenedor con el adaptador nuevo.

**LongMemEval temporal no se mueve, y no podia moverse con este arreglo:** ninguna de sus 127 preguntas temporales
pide una fecha (0 casan con `when...`). 54 empiezan por "how many" (dias o semanas entre dos hechos), 10 por "which
event" y 8 por "how long": piden calcular con dos fechas, que un buscador sin LLM no contesta. La fecha de sesion
en preguntas de fecha queda (es correcta y no cuesta nada), pero en LongMemEval_S no actua. Usar la fecha de la
pregunta como "hoy" deja LongMemEval en +2/-4 respuestas de 470 frente a `main`, dentro del ruido entre runners.
Tampoco se antepone la fecha a preguntas "how many": sus cifras harian pasar `cumple_tipo` de cifra con el ano.

### Ablacion del titulo contenedor en LoCoMo (primera version del pool corto en los dos lados)

Runs `48550991768` (con filtro) y `48551003549` (sin filtro). Ruido entre runners medido con `main` frente a la
rama sin filtro: +12/-10 en el primer resultado de single-hop.

| LoCoMo | Sin filtro | Con filtro |
|---|---:|---:|
| Adversarial: abstencion | 41,7 % | **59,4 %** |
| Adversarial: contesta con el turno de la otra persona | 33,9 % | **14,8 %** |
| Adversarial: el dato trampa sale en el pasaje | 22,5 % | **10,6 %** |
| Single-hop: primer resultado en la sesion correcta | 58,3 % | 53,0 % |
| Single-hop: turno correcto (por pregunta) | | +22 / -35 (neto -13 de 841, -1,5 puntos) |
| Single-hop: dato en el pasaje (por pregunta) | | +10 / -21 (neto -11 de 711, -1,5 puntos) |

La caida de 5,3 puntos de single-hop mide la sesion, no el turno: de las 64 preguntas que pierde, 30 contestaban
con un turno equivocado de la sesion correcta. Lo que se pierde de verdad (turno o dato correcto) es 1,5 puntos,
frente a +17,7 puntos de abstencion adversarial y la mitad de respuestas con el turno ajeno. Duro `dev` no cambia.
Con la version final frente a `main`, single-hop queda igual en turno@1 (41,4 %) y en dato del pasaje (28,0 -> 28,7 %).
**Se conserva.** De las 35 perdidas de turno, 13 nombran a las dos personas ("que libro le recomendo Caroline a
Melanie"): el turno de quien habla no nombra a quien escucha. Exigir una sola de dos entidades contenedor lo
arreglaria, pero se ha visto en LoCoMo, que no tiene particion de desarrollo: queda como propuesta para medir.

## 4. Pruebas

`python -m pytest -q tests`: 923 passed, 2 skipped (con `MEM_NO_SEMANTIC=1` en local, sin modelos). Nuevas:
`tests/test_ola1_motor.py` (15), `tests/test_ola1_nube.py` (7), `tests/test_ola1_federacion_mcp.py` (6) y 3 en
`tests/test_benchmarks_publicos.py`. Los tests clave fallan en `b547772`. Dos tests antiguos cambian de 0,3 a 0,6 la
nota media de su reranker falso: en un proyecto de 3 notas 0,3 ya no basta, que es justo el arreglo.
`ensamblar_mem.py --check` OK; `plantilla/seccion-memoria.md` 2.478 bytes; `tests/test_higiene_oss.py` en verde
dentro de cada copia subida a `certeza-bench`.
