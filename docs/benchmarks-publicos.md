# Benchmarks publicos: LongMemEval, LoCoMo y MIRACL

`benchmarks_publicos.py` mide certeza con tres datasets publicos oficiales, sin ningun LLM ni juez de pago.
Se lanza en GitHub Actions con `.github/workflows/benchmark-public.yml` (bajo demanda, trabajos en paralelo).

## Que se mide

- **Recuperacion R@k (k = 1, 3, 5, 10), MRR@10 y NDCG@10.** Orden del reranker de certeza antes del umbral de
  abstencion: el pool hibrido (lexico + denso, 15 secciones) que puntua el reranker, sin repetir documento.
  - LongMemEval y LoCoMo: el documento es la sesion. R@k = alguna sesion con evidencia en el top-k
  (`recall_any`); R_todas@k = todas (`recall_all`).
  - MIRACL: el documento es el pasaje. R@k = fraccion de pasajes relevantes en el top-k (recall clasico);
  Hit@k = alguno.
- **Flujo real de `ask`** (con su umbral, limite 3, como lo usa un agente):
  - ask_responde: % que contesta en vez de abstenerse.
  - ask_top1: % cuyo primer resultado es la evidencia.
  - zona_gris_cobertura: de las respondibles en que se abstiene, % con la evidencia entre los candidatos de zona
    gris. `ask` ensena como mucho 3, asi que top-5 no existe.
  - turno@1: la seccion del primer resultado es exactamente el turno con la evidencia.
  - dato_pasaje: solo para respuestas cortas (hasta 8 palabras); la respuesta oficial esta literal en el pasaje.
    Es informativo: no sustituye a un juez.
  - abstencion_ok: se abstiene en las preguntas sin respuesta (LongMemEval `*_abs`, LoCoMo categoria 5).
- Latencia de `ask` sin el indexado (los vectores se calculan antes), tiempo de indexado y RAM pico.

## Adaptadores

- **LongMemEval_S limpio** (`xiaowu0162/longmemeval-cleaned`, `longmemeval_s_cleaned.json`, revision fijada).
  - Cada pregunta trae su historial (38-62 sesiones, mediana 48) y se indexa en un proyecto propio.
  - Una nota por sesion con su fecha real (`confirmada:`) y una seccion por turno.
  - Los nombres de archivo son neutros (`s000.md`...): no delatan la sesion con la respuesta.
- **LoCoMo** (`snap-research/locomo`, `data/locomo10.json`, commit fijado).
  - 10 conversaciones de 19 a 32 sesiones; una nota por sesion con su fecha y una seccion por turno (`D1:3 Nombre`).
  - Categorias oficiales segun el evaluador de LoCoMo: 1 multi-hop, 2 temporal, 3 open-domain, 4 single-hop,
    5 adversarial.
- **MIRACL dev** (`miracl/miracl` + `miracl/miracl-corpus`, revisiones fijadas), espanol e ingles.
  - Corpus por idioma: todos los pasajes juzgados (relevantes y no relevantes) de las consultas de la muestra, mas
    ~2.000 distractores aleatorios del corpus completo; una nota por pasaje.
  - **No es el corpus entero de Wikipedia**: sus cifras no se comparan con las tablas oficiales de MIRACL, que
    buscan en millones de pasajes.

Muestra estratificada y determinista (`--muestra N`, semilla fija). `--shard i/n` reparte el trabajo y
`--unir` junta las partes y recalcula todo desde las filas. Las descargas se cachean y nunca ocurren en pytest.

## Resultados (2026-12-09, motor 3.0.0, datasets completos)

Ejecucion: GitHub Actions, Ubuntu, 32 trabajos en paralelo, 50 minutos de reloj. 0 errores de la capa semantica.

### LongMemEval_S (500 preguntas)

| grupo | n | R@1 | R@3 | R@5 | R@10 | R_todas@5 | MRR@10 | NDCG@10 | ask responde | ask top-1 | zona gris | turno@1 | dato pasaje | abstencion |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| single-session-user | 64 | 93,8 | 96,9 | 96,9 | 96,9 | 96,9 | 0,953 | 0,957 | 64,1 | 60,9 | 82,6 | 48,4 | 52,4 | - |
| single-session-assistant | 56 | 94,6 | 96,4 | 96,4 | 96,4 | 96,4 | 0,955 | 0,958 | 82,1 | 82,1 | 20,0 | 73,2 | 20,5 | - |
| single-session-preference | 30 | 70,0 | 83,3 | 90,0 | 90,0 | 90,0 | 0,771 | 0,803 | 36,7 | 33,3 | 68,4 | 13,3 | - | - |
| multi-session | 121 | 93,4 | 98,3 | 98,3 | 98,3 | 81,8 | 0,957 | 0,915 | 26,4 | 25,6 | 71,9 | 12,4 | 0,0 | - |
| temporal-reasoning | 127 | 85,0 | 93,7 | 94,5 | 96,1 | 82,7 | 0,893 | 0,875 | 7,9 | 7,1 | 45,3 | 4,7 | 1,2 | - |
| knowledge-update | 72 | 95,8 | 100 | 100 | 100 | 98,6 | 0,979 | 0,979 | 70,8 | 69,4 | 95,2 | 45,8 | 25,0 | - |
| abstention | 30 | - | - | - | - | - | - | - | - | - | - | - | - | 86,7 |
| **global** | 500 | 90,2 | 96,0 | 96,6 | 97,0 | 88,9 | 0,930 | 0,918 | 40,6 | 39,4 | 61,3 | 27,7 | 16,3 | 86,7 |

Latencia de ask: p50 986 ms, p95 1.912 ms, p99 2.076 ms. RAM pico 2,4 GB.

### LoCoMo (1.986 preguntas)

| grupo | n | R@1 | R@3 | R@5 | R@10 | R_todas@5 | MRR@10 | NDCG@10 | ask responde | ask top-1 | zona gris | turno@1 | dato pasaje | abstencion |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| single-hop | 841 | 81,8 | 94,9 | 97,4 | 98,7 | 97,4 | 0,886 | 0,911 | 62,9 | 57,4 | 79,2 | 42,0 | 28,3 | - |
| multi-hop | 282 | 62,8 | 83,0 | 92,6 | 95,7 | 40,1 | 0,745 | 0,670 | 37,9 | 28,4 | 74,3 | 23,0 | 1,9 | - |
| temporal | 321 | 75,1 | 88,5 | 91,6 | 94,7 | 89,1 | 0,824 | 0,847 | 51,1 | 47,0 | 64,3 | 38,9 | 2,8 | - |
| open-domain | 96 | 44,6 | 67,4 | 71,7 | 79,3 | 46,7 | 0,566 | 0,545 | 26,0 | 18,8 | 44,8 | 10,9 | 0,0 | - |
| adversarial | 446 | - | - | - | - | - | - | - | - | - | - | - | - | 41,9 |
| **global** | 1.986 | 74,7 | 89,7 | 93,8 | 96,2 | 82,1 | 0,828 | 0,832 | 53,6 | 47,5 | 71,4 | 36,0 | 16,2 | 41,9 |

Latencia de ask: p50 1.089 ms, p95 1.379 ms, p99 1.513 ms. RAM pico 1,5 GB.

### MIRACL dev (1.447 consultas: 648 es + 799 en)

| idioma | n | pasajes | R@1 | R@3 | R@5 | R@10 | Hit@1 | Hit@5 | Hit@10 | MRR@10 | NDCG@10 | ask top-1 | ask responde |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| es | 648 | 8.354 | 23,1 | 52,2 | 70,2 | 96,5 | 76,9 | 97,2 | 99,5 | 0,854 | 0,845 | 62,8 | 79,2 |
| en | 799 | 9.941 | 37,1 | 66,9 | 79,4 | 96,5 | 75,7 | 95,7 | 98,7 | 0,843 | 0,836 | 61,1 | 76,3 |
| **global** | 1.447 | | 30,8 | 60,3 | 75,3 | 96,5 | 76,2 | 96,4 | 99,1 | 0,848 | 0,840 | 61,9 | 77,6 |

R@1 es bajo por definicion cuando una consulta tiene varios relevantes (en es, 4,6 de media): con 4 relevantes, el
maximo de R@1 es 25 %. Latencia de ask: p50 1.286 ms, p95 1.422 ms. RAM pico 1,6 GB.

## Con que se puede comparar y con que no

- **Mem0, Zep y Letta** publican aciertos de respuesta corregidos por un LLM juez. LoCoMo: Mem0 66,9 % (base) y
  68,5 % (grafo), Zep 75,1 %, Letta 74,0 % con gpt-4o-mini. LongMemEval_S: Zep 71,2 % con gpt-4o. La pagina actual
  de Zep da 94,7 % y 90,2 % con gpt-5.4 como lector y juez. Esas cifras incluyen un LLM que lee y contesta; las de
  certeza aqui son recuperacion sin LLM. **No se comparan cifra a cifra.** Fuentes: arXiv 2504.19413 (Mem0),
  arXiv 2501.13956 (Zep), getzep.com "Is Mem0 really SOTA" y "Benchmarks for agent memory", letta.com
  "Benchmarking AI agent memory".
- **El articulo de LongMemEval** (arXiv 2410.10813, tablas 2 y 9) si publica recuperacion por sesion (Recall@5 0,63-0,76,
  NDCG@5 0,52-0,64), pero sobre LongMemEval_M (~500 sesiones por pregunta), no sobre _S (~50). Para compararlo de
  verdad hay que correr _M con este mismo adaptador.
- LoCoMo y LongMemEval_S tienen pocas sesiones por pregunta (19-62): R@5 alto es mas facil que en un corpus grande.
