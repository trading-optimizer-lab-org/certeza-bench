# Palanca 1: micro-ventana en `FIRME` + top-5 con ventana corta en `[VERIFICA]`

Rama `exp/p1-microventana-top5` desde `e5260c9`. Diseño solo con `dev` (brezo, ortzadar, klinik) y `calibracion`;
una única medida en `test` sellado (solaris, academia), estrés y clásicas. Todo en Turbo CI de `certeza-bench`, A/B
pareado en el mismo runner contra una instantánea limpia de `e5260c9` (la `main` de `certeza-bench` ya llevaba el
gate fijo 0,20 de otra rama y no servía de base).

## 1. Diagnóstico en `dev` (run base `48532181098`)

- 162 respondibles: 123 aciertos, 10 erróneas, 29 abstenciones. Techo con agente top-3 `87,0 %`, top-5 `87,7 %`.
- **Erróneas con `doc@1` correcto: 3 de 10** (`ortzadar-004`, `ortzadar-065`, `klinik-031`). En las tres el dato
  **no está ni en el trozo del reranker ni en la sección elegida**: está en otra sección de la misma nota. Una
  micro-ventana alrededor de la frase elegida no puede arreglarlas. `klinik-038` cuenta como errónea por la
  equivalencia de documento, no por el pasaje.
- **Por qué el techo se quedaba en ~88 % con el documento casi siempre cerca:** el techo solo contaba abstenciones.
  En 9 de las 10 erróneas el documento bueno con su dato ya estaba entre los 5 primeros candidatos del reranker
  (casi siempre otra sección de la misma nota, rechazada por poco), pero una respuesta `[VERIFICA]` solo enseñaba
  sus ids (`| +id`), sin texto. En abstenciones, 3 tenían el documento en la zona gris con otra frase de su trozo.

## 2. Diseño

**1B (entra).** Coste 0 en `FIRME` y el texto de la respuesta no cambia (lo que puntúa el motor solo es idéntico).
- Abstención con zona gris: hasta **5** candidatos (antes 3).
- Cada candidato lleva una **micro-ventana**: la frase que eligió el reranker más la mejor otra línea de su trozo
  (a igualdad, la más cercana), en el orden del documento, tope 180 caracteres. Una fila de tabla solo se junta con
  otra de su misma tabla.
- Respuesta `[VERIFICA]`: **1 alternativa** del reranker (aceptadas, reservas y rechazadas por poco, en su orden)
  con su micro-ventana, aparte en `candidatos` / `texto_zona_gris`.
- Cada línea de la zona gris lleva las marcas de su nota (`[ANULADA->...]`, `[REVISAR:...]`), 0 tokens si no hay.

**Ajuste en `dev` (replay offline de la traza 1B, run `48539798276`):**

| `[VERIFICA]` alternativas | Techo `dev` | Tokens por acierto del techo |
|---|---|---|
| 0 (solo abstenciones top-5) | 88,9 % | 102,5 |
| **1** | **92,0 %** | **126,3** |
| 2 | 92,0 % | 142,2 |
| 4 (top-5 completo) | 92,6 % | 171,2 |

La primera alternativa trae 5 de los 6 rescates; las tres siguientes, 1 más por +36 % de tokens. Se fija 1. Un margen
de logit frente al primero (0,4-1,0) solo quitaba rescates o casi no ahorraba: descartado por poca muestra.

**1A (no entra).** En `FIRME`, juntar la línea vecina solo si la frase no trae el tipo de dato pedido y la vecina sí.
Ablación en `dev` (run `48541059397`, base = 1B): 0 ganancias / 0 pérdidas en aciertos y techo, y 1 respuesta peor:
`klinik-038` dejaba de seguir la cita a la decisión vigente (58 EUR) y enseñaba "40 EUR" de otra tarifa. Sin casos
que arreglar en `dev` (ver diagnóstico), se revierte.

## 3. Confirmación en `dev` del diseño congelado (run `48542550199`, base `e5260c9`)

211/211 pares en la misma CPU. McNemar del motor solo: 0 / 0 (`p = 1,0`). McNemar del techo: **+7 / 0
(`p = 0,016`)**: `brezo-017`, `klinik-021`, `klinik-031`, `klinik-032`, `ortzadar-004`, `ortzadar-016`, `ortzadar-026`.

| Métrica `dev` | Base | P1 (1B) |
|---|---|---|
| Precisión útil (motor solo) | 75,9 % | 75,9 % |
| No-engaño | 92,4 % | 92,4 % |
| Techo top-3 / top-5 | 87,0 % / 87,7 % | 88,3 % / 88,9 % |
| Techo top-5 + `[VERIFICA]` | 87,7 % | **92,0 %** |
| Tokens por acierto (motor solo) | 61,6 | 61,6 |
| Tokens por acierto (con zona gris) | 97,8 | 160,3 |
| Tokens por acierto del techo | 84,7 | 132,3 |
| Consultas con zona gris | 38 | 103 |
| Zona gris con un valor prohibido | 1 | 3 |
| Latencia p50 / p95 | 629 / 1415 ms | 637 / 1461 ms |
| Retirada | 58,3 % | 58,3 % |

## 4. Medida única: `test` sellado, estrés y clásicas (run `48542979770`, base `e5260c9`)

345/345 pares en la misma CPU. Motor solo: **0 / 0** en global, `dev` y `test` (`p = 1,0`), retirada `65 % -> 65 %`.

| Métrica | Global base -> P1 | `dev` base -> P1 | `test` base -> P1 |
|---|---|---|---|
| Precisión útil (motor solo) | 70,3 % -> 70,3 % | 75,9 % -> 75,9 % | 61,7 % -> 61,7 % |
| No-engaño | 89,9 % -> 89,9 % | 92,4 % -> 92,4 % | 85,8 % -> 85,8 % |
| Erróneas / trampas contestadas | 27 / 8 -> 27 / 8 | 10 / 6 -> 10 / 6 | 17 / 2 -> 17 / 2 |
| Techo top-3 | 79,6 % -> 80,3 % | 87,0 % -> 88,3 % | 68,2 % -> 68,2 % |
| Techo top-5 | 79,9 % -> 80,7 % | 87,7 % -> 88,9 % | 68,2 % -> 68,2 % |
| **Techo top-5 + `[VERIFICA]`** | **79,9 % -> 84,0 %** | **87,7 % -> 92,0 %** | **68,2 % -> 72,0 %** |
| Tokens por acierto (motor solo) | 65,5 -> 65,5 | 61,7 -> 61,7 | 72,7 -> 72,7 |
| Tokens por acierto (con zona gris) | 102,7 -> 167,7 | 97,8 -> 160,7 | 111,7 -> 180,8 |
| Tokens por acierto del techo | 90,2 -> 140,3 | 84,7 -> 132,7 | 101,0 -> 155,0 |
| Consultas con zona gris | 62 -> 170 | 38 -> 102 | 24 -> 68 |
| Zona gris con un valor prohibido | 2 -> 6 | 1 -> 3 | 1 -> 3 |

| McNemar pareado del techo | Ganancias / pérdidas | p exacto |
|---|---|---|
| Global (n = 345) | +11 / 0 | 0,00098 |
| `dev` (n = 211) | +7 / 0 | 0,016 |
| `test` (n = 134) | +4 / 0 (`solaris-003`, `-018`, `-028`, `-041`) | 0,125 |

- Latencia global p50 `682 -> 693 ms`, p95 `1595 -> 1607 ms`; RAM pico igual (`1479 MB`).
- **Estrés de escala** (A/B en el mismo runner): aciertos `29/50` y trampas `10/15` iguales, techo `58 % -> 58 %`,
  consultas con zona gris `6 -> 25` (tokens medios de la zona gris `111,5 -> 105,8`), p50 `947 -> 974 ms`.
- **Clásicas** (solo candidata, frente al run `48532181098`): estándar `28/32`, anti-sobreajuste `38/48`, desarrollo
  `10/10` iguales; notas largas `24 -> 25/29` (otro runner: ruido de CPU, el motor solo es idéntico en el A/B).
  Techo top-3 de la estándar `96,9 % -> 100 %`.
- **Calibración ciega** (solo candidata, frente a `48532181098`): paráfrasis `7/40` y trampas `24/40` iguales; techo
  top-3 `75,0 % -> 87,5 %` y top-5 `77,5 % -> 90,0 %` (las ventanas traen el dato de 5 paráfrasis más).

**Lo que falta para el 90 % fuera de `dev`** (análisis posterior, sin ajustar nada): en `test` quedan 30 fallos sin
rescate. 8 son erróneas `FIRME` (sin alternativas por diseño), 9 son abstenciones del filtro de entidades (sin zona
gris) y 11 tienen el documento fuera del top-5 del reranker. Es búsqueda y `FIRME`, no presentación.

## 5. Veredicto

- **1B entra** (top-5 en abstención, micro-ventana de 2 líneas, 1 alternativa en `[VERIFICA]`, marcas de la nota):
  +4,1 puntos de techo global, +11 / 0 con `p = 0,001`, 0 cambios en el motor solo, retirada, trampas y estrés; +11 ms
  de p50. Coste: tokens por acierto del techo `90 -> 140` (+56 %), solo en consultas con duda.
- **1A no entra**: sin casos en `dev` y una respuesta peor en la ablación.
- El objetivo del 90-95 % se cumple en `dev` (92,0 %) pero no en `test` sellado (72,0 %).
- Riesgo abierto: en 4 aciertos `[VERIFICA]` del global la alternativa enseña un valor antiguo. La marca
  `[REVISAR:...]` solo sale si la nota está caducada; un agente podría cambiar una respuesta buena por la vieja.
- Para integrar: el servidor MCP (`mcp_tools.py`) sigue recortando a 3 candidatos y no enseña alternativas en
  `[VERIFICA]`; la `main` ya lleva el gate fijo 0,20, que convierte algunas `[VERIFICA]` erróneas en abstenciones
  (que reciben la zona gris top-5 con ventana): conviene un A/B de 1B sobre esa `main` antes de fusionar.

## 6. Métricas nuevas

- `evaluar.py`: el top-3 se mide sobre los 3 primeros candidatos (el motor ya enseña 5); `rescate_verifica`,
  `techo_agente_verifica_pct` y `verifica_con_prohibido`.
- `turbo_bench.py`: techo top-3, top-5 y top-5 + `[VERIFICA]`; tokens por acierto del motor solo y del techo
  (tokens con zona gris / aciertos del techo); McNemar pareado del techo además del de aciertos.
