# Fase B · Tanda 3 (2026-12-10)

Infraestructura de medida y experimento ciego de `Responde a:` en `trading-optimizer-lab-org/certeza-bench` (rama
temporal limpia `bench/tanda3`, borrada al cierre). Sin cambios en `plantilla/mem.py`.

## 1. Turbo CI v3: caché de vectores desacoplada y 39 shards equilibrados

### Cambios
- **Clave de caché desacoplada del motor** (`turbo_bench.py`): `clave_corpus` y `clave_estres` dependen solo del hash
  del contenido indexable del corpus (sin `preguntas`), el modo `Responde a:` y `huella_indexador_vectores()`
  (`SCHEMA_VERSION`, constantes `SEM_CHUNK_*`, `SEM_PREFIX_CHARS`, `SEM_MIN_CONTENT_CHARS`, `RESPONDE_A_CHARS`,
  `SEM_MODELS` y `nube/modelos.py`). Los commits en `plantilla/mem.py` (lógica de `ask`, reranker, pasajes) o
  `evaluar.py` ya no invalidan los embeddings.
- **Refresco léxico seguro sobre vectores cacheados**: al restaurar un corpus o `estres-escala` desde caché,
  `preparar_corpus` y `preparar_estres` ejecutan `build_index(root, force=True)` (reconstruye FTS/enlaces con el motor
  actual en ~0,1-0,3 s sin borrar `docs_vec`) y `_ensure_vectors` comprueba los `text_hash`, recalculando **0 vectores**
  en caliente (en `estres-escala`: `vectores_s = 0.0 s`, `vectores_recalculados = 0`, `trozos = 1202`).
- **Preindexado bajo demanda sin cuello de botella en caliente** (`.github/workflows/benchmark-turbo.yml`): el job
  `plan` hace `lookup-only` de las cachés; si están calientes, `preindex` se salta en **0 s**. Las dependencias Python
  (`semantic` + `docs`, sin código de `certeza`) van en una caché `.turbo-venv` dedicada y se omite la verificación
  ONNX en proceso aparte (se comprueba en el propio shard con `TURBO_EXIGIR_SEMANTICA=1`).
- **Retiradas sin re-vectorizar** (`evaluar.evaluar_trampas_tema`): toma un snapshot SQLite (`backup()`) antes del
  bucle y lo restaura al reponer cada archivo apartado, evitando recalcular embeddings ONNX en cada una de las 20-35
  preguntas de retirada (`academia-retirada` baja de 100 s a 38 s).
- **Equilibrio de 39 shards (<= `max-parallel: 40`)**: se separan `clasicas-estandar`, `clasicas-desarrollo`,
  `clasicas-notas-largas`, `clasicas-anti-overfit` (preguntas + 2 lotes de trampas), `calibracion-0`/`1` y
  `estres-federado` aparte de `estres-q0`.

### Tiempos punta a punta reales en `certeza-bench`

| Corrida | Run | Estado caché | Shards | `plan` | `preindex` | `bench` (máx) | Total punta a punta |
|---|---|---|---|---|---|---|---|
| Tanda 1 (pre-Turbo v2) | 48492822566 | sin caché | 30 | — | — | — | **220 s (3m40s)** |
| Tanda 2 (Turbo v2) | 48498527993 | sin caché | 33 | 6 s | skipped | 106 s (`estres-q2`) | **131 s (2m11s)** |
| Turbo v3 en frío | 48524492889 | frío (construye venv + 5 duro + estrés) | 33 | 10 s | 82 s (`estres`) | 84 s (`clasicas-estandar`) | **197 s (3m17s)** |
| Turbo v3 en caliente (38 sh.) | 48525580220 | 100 % caliente (SHA nuevo, 25/25 + 4/4) | 38 | 7 s | **0 s** (skipped) | 62 s (`ao-trampas`) | **88 s (1m28s)** |
| **Turbo v3 en caliente (39 sh.)** | **48526121533** | **100 % caliente (SHA nuevo, 25/25 + 4/4)** | **39** | **6 s** | **0 s** (skipped) | **52 s** (`ao-trampas-1`) | **80 s (1m20s)** |

En el run 48526121533 (en caliente sobre un SHA nuevo), los 4 shards de `estres-escala` terminan en **37-39 s** (18-21 s
de shard) con **0 vectores recalculados**, y el camino crítico queda en 80 s (~6 s `plan` + 52 s `bench` + ~10 s `merge`
+ ~12 s de planificación entre jobs de GitHub Actions).

## 2. Modo A/B pareado en el mismo runner (0 ruido Intel/AMD INT8)

Se añade `base_ref` (y `ab_responde_a`) en `.github/workflows/benchmark-turbo.yml` y `--motor` + `resumir_ab_pareado()`
en `turbo_bench.py`: cada shard ejecuta candidata y base secuencialmente en la misma VM, garantizando la misma CPU y
misma instrucción AVX2/VNNI por pregunta.

Validación real: **Tanda 2 (`HEAD`, `20b7061`) frente a `exp-fase-b-tanda2-base3`**, run **48526461764** (duración
total **98 s / 1m38s** en caliente).

- **Verificación de CPU**: **345/345 pares en la misma CPU (100,0 %, distintos: 0)**.

| Métrica (`base3` -> `HEAD`, delta) | Global | `dev` | `test` sellado | `parafrasis` |
|---|---|---|---|---|
| Precisión útil | 68,4 % -> 70,3 % (+1,9 %) | 73,5 % -> 75,9 % (+2,4 %) | 60,7 % -> 61,7 % (+1,0 %) | 22,2 % -> 22,2 % (0,0 %) |
| Tasa de no-engaño | 88,7 % -> 90,1 % (+1,4 %) | 90,5 % -> 92,4 % (+1,9 %) | 85,8 % -> 86,6 % (+0,8 %) | 88,9 % -> 88,9 % (0,0 %) |
| Tokens por acierto | 105,4 -> 102,4 (-3,0) | 100,7 -> 97,2 (-3,5) | 113,8 -> 112,1 (-1,7) | 422,3 -> 422,3 (0,0) |
| Aciertos / Erróneas / Trampas | 184 -> 189 (+5) / 31 -> 26 / 8 -> 8 | 119 -> 123 (+4) / 14 -> 10 / 6 -> 6 | 65 -> 66 (+1) / 17 -> 16 / 2 -> 2 | 6 -> 6 (0) / 3 -> 3 / 0 -> 0 |

| McNemar pareado (0 ruido CPU) | n | base | cand | wins (+) | losses (-) | neto | p exacto |
|---|---|---|---|---|---|---|---|
| Global | 345 | 252 | 257 | **5** | **0** | **+5** | **0,0625** |
| `dev` (`brezo`, `ortzadar`, `klinik`) | 211 | 162 | 166 | 4 | 0 | +4 | 0,125 |
| `test` sellado (`solaris`, `academia`) | 134 | 90 | 91 | 1 | 0 | +1 | 1,0 |

**Hallazgo de medida**: en `docs/fase-b-tanda2.md` (dos corridas separadas), `base3` vs Tanda 2 figuraba como 7/0 (6/0
descontando `ortzadar-042`). En el mismo runner (345/345 pares en idéntica CPU), se confirma que tanto `ortzadar-042`
como `klinik-028` eran ruido de CPU INT8; la mejora real libre de ruido de Tanda 2 es **+5 / 0 (`p = 0,0625`)**:
`brezo-003`, `klinik-008`, `klinik-048`, `ortzadar-006` en `dev` y `academia-036` en `test`.

## 3. Experimento 100 % ciego de `Responde a:` en paráfrasis

### Diseño ciego
`duro/responde_a_ciego.py` anota de forma determinista y local (sin LLM) cada nota `memoria/notas/*.md` (sección por
sección) y las decisiones antes de indexar. Nunca lee ni depende de `data["preguntas"]` (comprobado en
`tests/test_turbo_bench.py`) y usa exclusivamente 10 facetas factuales universales en español (coste, horario, plazo,
límite, responsable, fallo, privacidad/baja, ubicación, procedimiento, contrato), sin vocabulario específico de ningún
corpus del benchmark. Se evaluaron dos variantes con **A/B pareado en el mismo runner** (`ab_responde_a=true`,
**345/345 pares en idéntica CPU**).

### Intento 1 · Preguntas interrogativas en `Responde a:` (run 48526848659, 2m33s)
Generación de preguntas naturales cortas (`¿Cuánto cuesta ...?`, `¿Cuándo ...?`, `¿Dónde ...?`, hasta 190 chars) en
secciones y decisiones.

| Métrica (sin -> con `Responde a:` v1) | Global | `dev` | `test` sellado | `parafrasis` |
|---|---|---|---|---|
| Precisión útil | 70,3 % -> 58,0 % (-12,3 %) | 75,9 % -> 63,0 % (-12,9 %) | 61,7 % -> 50,5 % (-11,2 %) | 22,2 % -> 14,8 % (-7,4 %) |
| Tasa de no-engaño | 90,1 % -> 90,7 % (+0,6 %) | 92,4 % -> 92,4 % (0,0 %) | 86,6 % -> 88,1 % (+1,5 %) | 88,9 % -> 92,6 % (+3,7 %) |
| Tokens por acierto | 102,5 -> 110,2 (+7,7) | 97,3 -> 109,0 (+11,7) | 112,4 -> 112,5 (+0,1) | 427,3 -> 551,8 (+124,5) |
| Aciertos / Erróneas / Trampas | 189 -> 156 (-33) / 26 -> 24 / 8 -> 8 | 123 -> 102 (-21) / 10 -> 10 / 6 -> 6 | 66 -> 54 (-12) / 16 -> 14 / 2 -> 2 | 6 -> 4 (-2) / 3 -> 2 / 0 -> 0 |
| McNemar pareado (wins / losses / p) | **6 / 39 (-33, p = 0,0000)** | 3 / 24 (-21, p = 0,00005) | 3 / 15 (-12, p = 0,00754) | 0 / 2 (-2, p = 0,5) |

Retirada: `64,0 % -> 70,0 % (+6,0 %)`.

**Diagnóstico causal en la traza (hecho comprobado)**:
1. **23 de las 39 pérdidas (59 %)** se producen con `motivo = "ningun pasaje une '<interrogativo>' con el resto de la consulta"`
   (por ejemplo `klinik-005` con `logit = +1,47` firme, `klinik-033`, `ortzadar-003`). Al incluir palabras interrogativas
   (`cuanto`, `cuando`, `donde`, `quien`) en `Responde a:`, esas palabras entran en `docs_fts` y el filtro de
   calificadores de `plantilla/mem.py` exige que co-ocurran en el pasaje real; pero `responde_a()` elimina la línea
   `Responde a:` del cuerpo, provocando abstenciones falsas masivas.
2. **Dilución del `rer_text` y relleno en decisiones**: el logit top-0 medio cayó **-0,0777** (7 pérdidas directas por
   umbral/salto del reranker y 8 pérdidas en `cadena`).

### Intento 2 · Alias nominales concisos sin interrogativos (run 48527649710, 2m30s)
Se rediseña `duro/responde_a_ciego.py` para emitir solo alias nominales nuevos (no presentes ya en la sección/decisión),
acotados a `<= 96` caracteres, **sin interrogativos** y **sin relleno genérico en decisiones**.

- **Verificación de CPU**: **345/345 pares en la misma CPU (100,0 %, distintos: 0)**.

| Métrica (sin -> con `Responde a:` v2) | Global | `dev` | `test` sellado | `parafrasis` |
|---|---|---|---|---|
| Precisión útil | 70,3 % -> 69,9 % (-0,4 %) | 75,9 % -> 75,9 % (0,0 %) | 61,7 % -> 60,7 % (-1,0 %) | 22,2 % -> 22,2 % (0,0 %) |
| Tasa de no-engaño | 90,4 % -> 90,7 % (+0,3 %) | 92,9 % -> 93,4 % (+0,5 %) | 86,6 % -> 86,6 % (0,0 %) | 88,9 % -> 92,6 % (+3,7 %) |
| Tokens por acierto | 102,6 -> 103,6 (+1,0) | 97,4 -> 96,6 (-0,8) | 112,4 -> 116,8 (+4,4) | 427,7 -> 447,5 (+19,8) |
| Aciertos / Erróneas / Trampas | 189 -> 188 (-1) / 26 -> 25 / 7 -> 7 | 123 -> 123 (0) / 10 -> 9 / 5 -> 5 | 66 -> 65 (-1) / 16 -> 16 / 2 -> 2 | 6 -> 6 (0) / 3 -> 2 / 0 -> 0 |

| McNemar pareado (`Responde a:` v2) | n | base | cand | wins (+) | losses (-) | neto | p exacto |
|---|---|---|---|---|---|---|---|
| Global | 345 | 258 | 257 | **5** | **6** | **-1** | **1,0** |
| `dev` (`brezo`, `ortzadar`, `klinik`) | 211 | 167 | 167 | 3 | 3 | 0 | 1,0 |
| `test` sellado (`solaris`, `academia`) | 134 | 91 | 90 | 2 | 3 | -1 | 1,0 |
| `cat: parafrasis` (total) | 27 | 6 | 6 | 1 | 1 | 0 | 1,0 |
| `cat: parafrasis` (`dev`, n=18) | 18 | 3 | 4 | 1 | 0 | +1 | 1,0 |
| `cat: parafrasis` (`test`, n=9) | 9 | 3 | 2 | 0 | 1 | -1 | 1,0 |
| `cat: cadena` | 31 | 25 | 27 | 2 | 0 | +2 | 0,5 |
| `cat: cross_lingual` | 21 | 14 | 12 | 0 | 2 | -2 | 0,5 |
| `cat: estado_vs_antiguo` | 17 | 15 | 13 | 0 | 2 | -2 | 0,5 |

Retirada: `65,0 % -> 67,0 % (+2,0 %)`.
Por corpus (precisión útil): `brezo` 78,2 % -> 78,2 % (0), `ortzadar` 75,9 % -> 77,8 % (+1), `klinik` 73,6 % -> 71,7 % (-1),
`solaris` 70,4 % -> 68,5 % (-1), `academia` 52,8 % -> 52,8 % (0).

### Conclusiones honestas del experimento `Responde a:`
1. **Reglas deterministas locales sin LLM no mueven `parafrasis`** (global 5/6, `p = 1,0`; `parafrasis` 1/1, `p = 1,0`:
   gana `brezo-014` en `dev` y pierde `academia-033` en `test`). Eliminar los interrogativos y el relleno en decisiones
   redujo las pérdidas de 39 a 6, pero los alias genéricos de faceta no cierran las paráfrasis difíciles de dominio y
   compiten por espacio de prefijo en `cross_lingual` (-2) y `estado_vs_antiguo` (-2). Por tanto **no debe activarse
   anotación automática por reglas por defecto**.
2. **Bug real detectado en `plantilla/mem.py` (para la próxima tanda del motor)**: cuando una nota o decisión lleva
   `Responde a:` escrito en forma de pregunta natural (`¿Cuánto...?`, `¿Cuándo...?`, `¿Dónde...?`, `¿Quién...?`),
   los interrogativos entran en FTS y activan el filtro de calificadores contra un cuerpo del que `responde_a()` ya
   eliminó esa línea, causando **23 abstenciones falsas** en el duro v2. Arreglar ese filtro (ignorar interrogativos o
   no exigir en el cuerpo palabras cuya única aparición estaba en `Responde a:`) es prerequisito antes de probar
   `Responde a:` redactado por humanos o por un LLM en escritura.
