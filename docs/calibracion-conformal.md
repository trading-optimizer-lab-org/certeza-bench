# Calibración Conformal Sintética por Proyecto (2026-12-10)

Evaluación científica de la **calibración conformal sintética por proyecto** implementada en `calibracion_conformal.py`
con integración opt-in (`--calibracion-conformal` en `mem.py index` y `evaluar.py`, o variable de entorno `MEM_CONFORMAL=1`).

- **Base de comparación:** `20b7061` (Tanda 2, Turbo CI en `certeza-bench`, run `48498527993`).
- **Configuración congelada:** commit `171e4d6` en rama `exp/calibracion-conformal` (snapshot limpio `0467ce8` en `bench/conformal`).
- **Paso A (diseño y ajuste):** solo `dev` (`brezo`, `ortzadar`, `klinik`) + `calibracion` ciega (runs `48524788893` y `48526189152`).
- **Paso B (medición única completa):** `dev`, `test` sellado (`solaris`, `academia`), `estres-escala`, `calibracion` y baterías clásicas (run `48526729553`, 33 shards).

## 1. Diseño del módulo (`calibracion_conformal.py`)

El calibrador opera 100 % en local, sin LLM externo y sin leer nunca preguntas de benchmark: únicamente consulta los
documentos activos de `memoria/.mem/index.sqlite`.

1. **Generación sintética determinista por proyecto (`generar_conjunto_sintetico`):**
   - **Positivas (12 por defecto):** hechos verificables repartidos round-robin por familia de archivo (evitando que actas o
     sprints seriados acaparen la muestra) cubriendo importes, fechas/horarios, cifras/porcentajes, responsables, filas de
     tabla, decisiones vigentes y pares `Clave: valor`, con reformulación léxica ligera (sinónimos neutros) y sin códigos
     estrictos que cortocircuiten el reranker.
   - **Negativas / trampas (18 por defecto, 6 por subtipo):**
     - `neg_entidad`: entidades inventadas verificadas 100 % ausentes del vocabulario del proyecto, formuladas sobre temas reales.
     - `neg_atributo`: atributos ausentes (verificados contra el vocabulario global del proyecto) preguntados sobre entidades reales.
     - `neg_premisa`: premisas falsas alterando importes, porcentajes, cifras, meses o años de líneas reales verificando que el valor alterado no aparece en la nota.
2. **Evaluación y Split Conformal Prediction (`calcular_umbrales_conformal`):**
   - Evalúa las 30 consultas con `search_ctx` real (mismo pool híbrido `RERANK_BUDGET = 15` y reranker del proyecto).
   - Aplica Split Conformal Prediction de muestra finita ($\lceil (n+1)(1-\alpha) \rceil / n$) sobre el score combinado
     $S(l, g) = l + 0{,}50 \cdot g$ (`alpha_score = 0.25` en negativas; protección de cobertura con cuantil inferior
     `alpha_pos = 0.10` en positivas acertadas; y `alpha_high = 0.05` sobre la puerta `high` firme).
   - Aplica contracción Empirical Bayes ($w = n_{\text{eff}} / (n_{\text{eff}} + 12)$), guardia mínima para proyectos pequeños
     (`min_neg = 6`, `min_pos = 4`) y cotas duras (`delta_score` en `[0, +0.25]`, `delta_high` en `[0, +0.25]`).
   - **Preservación de internos:** guarda `score_min` y `score_beta` como gate adicional en `rerank_accepts` sin alterar `rer["mid"]`,
     de modo que no degrada `_lineas_vigentes`, `_seccion_sujeto` ni el suelo de zona gris.
3. **Persistencia y coste en consulta:**
   - Se guarda en `memoria/.mem/conformal.json` junto al índice SQLite.
   - En consulta se cachea en memoria por `(ruta, mtime_ns, size)`: coste efectivo ~0 ms.

## 2. Hallazgos del Paso A (ajuste exclusivo en `dev` + `calibracion`)

La primera versión (v1, run `48524788893`) sobrescribía directamente `rer["mid"]` y `rer["high"]` usando un cuantil agresivo
(`alpha_mid = 0.15`):
- En `dev` bajó la precisión útil de `75,9 %` a `72,2 %` (`123 -> 117/162`) y en `calibracion` hundió el techo agente top-3
  de `77,5 %` a `57,5 %`.
- Dos causas claras: (a) las `neg_premisa` conservan el tema exacto cambiando solo el número, y un cross-encoder mide
  relevancia tópica (logits `+0,30` a `+0,95`), dominando la cola superior; (b) modificar `rer["mid"]` rompió colateralmente
  `_lineas_vigentes`, `_seccion_sujeto` y el suelo de la zona gris (`mid - (high - mid)`).

El diseño v2 (gate conformal combinado `S(l, g) = l + 0,50 * g` separado del `mid` interno, `12` positivas + `18` negativas,
commit `171e4d6`, confirmado en `dev` + `calibracion` en run `48526189152`) resolvió ambas pegas: mantuvo el `100 %` de los
aciertos en `dev` (`75,9 %`) y en `calibracion` (`7/40`, techo top-3 `77,5 %`), redujo las erróneas en `dev` (`10 -> 8`) y
subió las trampas frenadas en `calibracion` (`24/40 -> 28/40`).

## 3. Resultados completos del Paso B (`20b7061` -> `171e4d6`)

### Benchmark Duro v2 (345 preguntas: 269 respondibles + 76 trampas)

| Métrica | Global (`20b7061` -> `conformal`) | `dev` (`brezo`, `ortzadar`, `klinik`) | `test` sellado (`solaris`, `academia`) |
|---|---|---|---|
| Precisión útil (motor solo) | 70,3 % -> **70,3 %** (189 -> 189/269) | 75,9 % -> **75,9 %** (123 -> 123/162) | 61,7 % -> **61,7 %** (66 -> 66/107) |
| Techo agente top-3 (con zona gris) | 79,6 % -> **79,9 %** (214 -> 215/269) | 87,0 % -> **87,7 %** (141 -> 142/162) | 68,2 % -> **68,2 %** (73 -> 73/107) |
| Tasa de no-engaño | 90,4 % -> **91,0 %** | 92,9 % -> **93,8 %** | 86,6 % -> **86,6 %** |
| Erróneas / trampas contestadas | 26 / 7 -> **24 / 7** | 10 / 5 -> **8 / 5** | 16 / 2 -> **16 / 2** |
| Tokens por acierto (con zona gris) | 102,9 -> **103,5** | 97,9 -> **99,4** | 112,2 -> **111,2** |
| Tokens por acierto (sin zona gris) | 64,9 -> **63,9** | 61,1 -> **59,8** | 72,0 -> **71,5** |
| Trampas por retirada (100 total) | 66/100 -> **71/100 (+5,0 pp)** | 36/60 -> **40/60** (`14->15`, `13->14`, `9->11`) | 30/40 -> **31/40** (`14->14`, `16->17`) |

Latencia de consulta en Duro v2: p50 `688 -> 725 ms`, p95 `1457 -> 1567 ms` (diferencia dentro de la variabilidad normal entre
runners AMD EPYC de GitHub Actions; RAM pico `1582 -> 1509 MB`).

### McNemar exacto y separación del ruido de CPU

| Dimensión (Duro v2) | Global (crudo) | `dev` (crudo) | `test` sellado (crudo) | Efecto puro sin ruido de CPU |
|---|---|---|---|---|
| Precisión útil (respondibles, n=269) | 0 / 0 (`p = 1,0`) | 0 / 0 (`p = 1,0`) | 0 / 0 (`p = 1,0`) | **0 / 0** (`p = 1,0`) |
| Techo agente top-3 (n=269) | +1 / 0 (`p = 1,0`) | +1 / 0 (`p = 1,0`) | 0 / 0 (`p = 1,0`) | **+1 / 0** (`p = 1,0`, `ortzadar-016`) |
| Aciertos pareados (trampas incl., n=345) | +1 / -1 (`p = 1,0`) | +1 / -1 (`p = 1,0`) | 0 / 0 (`p = 1,0`) | **0 / 0** (`p = 1,0`) |
| No-engaño (ni errónea ni trampa cont., n=345) | +4 / -2 (`p = 0,6875`) | +3 / -1 (`p = 0,625`) | +1 / -1 (`p = 1,0`) | **+3 / 0** (`p = 0,25`: `ortzadar-013`, `ortzadar-016`, `academia-041`) |

**Auditoría de los 6 cambios individuales (comprobando CPU de cada shard):**
- **Efecto real del gate conformal (3 mejoras, 0 pérdidas):**
  - `ortzadar-013` (`dev`): logit `-0,214`, gap `0,750` ($S = 0,161 < 0,33$) -> errónea bloqueada a abstención limpia.
  - `ortzadar-016` (`dev`): logit `-0,187`, gap `0,655` ($S = 0,140 < 0,33$) -> errónea bloqueada a abstención limpia **y rescatada en zona gris** (`zg_dato: False -> True`, +1 techo top-3).
  - `academia-041` (`test` sellado): logit `-0,064`, gap `0,705` ($S = 0,289 < 0,33$) -> errónea bloqueada a abstención limpia.
- **Ruido de CPU entre runners AMD EPYC AVX2 vs AVX512-VNNI (3 cambios no atribuibles al gate):**
  - `ortzadar-042` (`dev`, trampa): cambió de EPYC 7763 (`[avx2]`, `0,475 / 0,558`) a EPYC 9V74 (`[avx512_vnni]`, `0,546 / 0,653`), idéntico al ruido documentado en `docs/fase-b-tanda2.md`.
  - `academia-035` (`test`): cambió de EPYC 9V74 (`0,065 / 0,527`) a EPYC 7763 (`0,091 / 0,667`, $S = 0,425 \ge 0,330$).
  - `brezo-069` (`dev`, presuposición falsa): mismo top-1 (`0,676 / 1,343`, aceptado por el reranker en ambas corridas), abstención posterior por filtro de tipo en distinta CPU.

### Calibración ciega, estrés de escala y baterías clásicas

| Batería | Base (`20b7061`) | Conformal (`171e4d6`) | Diferencia |
|---|---|---|---|
| **Calibración ciega** (80 preg., 2 proyectos) | Paráfrasis 7/40 (17,5 %, err 1), Trampas 24/40 (60,0 %, falsas 16), Techo top-3 77,5 % | Paráfrasis **7/40** (17,5 %, err 1), Trampas **28/40 (70,0 %, falsas 12)**, Techo top-3 **77,5 %** | **+10,0 pp** abstención trampas (-4 falsas), 0 pérdidas |
| **Estrés de escala** (970 docs, 65 preg.) | Aciertos 27/50 (54,0 %, err 12), Trampas 10/15 (66,7 %) | Aciertos **27/50** (54,0 %, err 12), Trampas **10/15** (66,7 %) | Sin cambios (+26,0 s al indexar) |
| **Estándar clásica** (38 preg.) | 28/32 (87,5 %), err 0, trampas 100 %, techo3 96,9 %, ret 21/21 | **28/32 (87,5 %)**, err 0, trampas 100 %, techo3 96,9 %, ret 21/21 | Idéntica |
| **Desarrollo clásica** (12 preg.) | 10/10 (100 %), err 0, trampas 100 %, ret 8/8 | **10/10 (100 %)**, err 0, trampas 100 %, ret 8/8 | Idéntica |
| **Notas largas clásica** (34 preg.) | 25/29 (86,2 %), err 1, trampas 60,0 %, techo3 89,7 %, ret 28/28 | **25/29 (86,2 %)**, err 1, **trampas 80,0 %**, **techo3 93,1 %**, ret 28/28 | **+20 pp** trampas, **+3,4 pp** techo3 |
| **Anti-sobreajuste clásica** (60 preg.) | 38/48 (79,2 %), err 0, trampas 100 %, techo3 93,8 %, ret 34/35 | **37/48 (77,1 %)**, err 0, trampas 100 %, techo3 93,8 %, ret 34/35 | -1 acierto motor (rescatado en zona gris) |
| **Federado clásico** (5 proyectos) | Dato 100 %, abstención 100 % | Dato **100 %**, abstención **100 %** | Idéntica |

## 4. Coste de calibración al indexar y observación sobre saturación

En las 26 medidas de indexado con calibración conformal en GitHub Actions (CPU sin GPU):
- **p50:** `22,9 s` (`22 943 ms`)
- **p95:** `42,2 s` (`42 194 ms`)
- **Rango:** `5,5 s` (proyecto mediano de 54 docs) a `42,8 s` (proyecto grande de ~300 docs en CPU lenta).

| Corpus | Docs activos | Tiempo calibración | `score_min` calibrado (base `0,08`) | `high` calibrado (base `1,00`) | Positivas ok | Negativas eval |
|---|---:|---:|---:|---:|---:|---:|
| `estudio-arquitectura-lindero` | 54 | 5,5 s | `0,0925` (`+0,0125`) | `1,0000` | 12/12 | 18 |
| `coop-vinicola-albar` | 65 | 8,7 s | `0,3300` (`+0,2500`) | `1,0000` | 12/12 | 17 |
| `solaris` (`test`) | 290+ | 19,3 s | `0,3300` (`+0,2500`) | `1,0000` | 12/12 | 18 |
| `academia` (`test`) | 290+ | 22,4 s | `0,3300` (`+0,2500`) | `1,0637` | 9/11 | 18 |
| `ortzadar` (`dev`) | 304 | 22,9 s | `0,3300` (`+0,2500`) | `1,0000` | 12/12 | 18 |
| `estres_escala` | 918 | 26,0 s | `0,3300` (`+0,2500`) | `1,0000` | 12/12 | 17 |
| `klinik` (`dev`) | 323 | 33,7 s | `0,3179` (`+0,2379`) | `1,0000` | 10/12 | 18 |
| `brezo` (`dev`) | 292 | 39,3 s | `0,3300` (`+0,2500`) | `1,0000` | 12/12 | 18 |

**Observación científica clave (honestidad metodológica):** en **7 de los 8 corpus** el umbral `score_min` se acercó o
saturó la cota superior de seguridad (`0,318–0,330`), y solo en `estudio-arquitectura-lindero` se quedó junto al valor base
(`0,0925`). Esto indica que gran parte del beneficio observado proviene de la geometría del **gate lineal `logit + 0,50 * gap`**
(frenar candidatos simultáneamente cerca de `mid` y cerca de `gap` sin castigar paráfrasis con `gap` alto), más que de una
diferenciación fina entre proyectos grandes.

## 5. Veredicto honesto

- **¿Activar por defecto?** **NO.**
  - En el Benchmark Duro v2 no alcanza significación estadística en McNemar en ninguna métrica (`p = 1,0` en precisión útil y
    techo top-3; `p = 0,6875` crudo y `p = 0,25` sin ruido de CPU en no-engaño; `test` sellado `0` neto crudo y `+1/0` sin ruido).
  - Pagar **22,9 s p50 / 42,2 s p95 extra al indexar** en CPU (el doble o triple que el propio vectorizado de un proyecto típico)
    no se justifica por defecto para una ganancia de `+0,6 pp` en no-engaño global y `-1` acierto en `anti-overfit` clásica.
- **¿Mantener como flag opcional (`--calibracion-conformal` / `MEM_CONFORMAL=1`)?** **SÍ.**
  - Tiene **coste 0 ms en consulta**, **0 regresiones en Duro v2** (precisión útil `70,3 %`, techo top-3 `79,6 % -> 79,9 %`),
    y mejora de forma consistente la seguridad frente a engaños en las baterías de abstención:
    - No-engaño Duro v2: `90,4 % -> 91,0 %` (`+3/0` erróneas bloqueadas sin ruido de CPU, incluida `academia-041` en `test`).
    - Trampas por retirada: `66/100 -> 71/100 (+5,0 pp)` mejorando en 4 de 5 proyectos y sin empeorar ninguno.
    - Calibración ciega: `+10,0 pp` en abstención de trampas (`24/40 -> 28/40`) con `0` pérdida en paráfrasis.
    - Notas largas clásica: `+20,0 pp` en abstención de trampas (`60 % -> 80 %`) y `+3,4 pp` en techo top-3.
  - Es útil como opción explícita en proyectos sensibles a respuestas falsas o con rerankers/dominios nuevos.
- **Siguiente experimento sugerido (a coste 0 ms de indexado):** evaluar en una rama separada el **gate fijo**
  `logit + 0,50 * gap >= τ` (p. ej. `τ = 0,30–0,33` calibrado solo en `dev` + `calibracion`, sin calibración sintética al indexar)
  para comprobar si captura la misma ganancia de no-engaño (`+3/0` en Duro v2, `+5/100` en retirada, `+4/40` en calibración)
  a **0 ms de indexado y 0 ms de consulta**.
