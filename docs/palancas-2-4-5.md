# Palancas 2, 4 y 5: RRF en `--alt`, multisalto y listados/temporal (2026-12-10)

Rama `exp/p245-rrf-hop-listados`. Configuración congelada: commit `17b4502`. Todo medido en Turbo CI v3
(`certeza-bench`, rama temporal `bench/p245`), nunca con `evaluar.py` en local.

## Resultado en una línea

Entran 7 piezas de las palancas 4 y 5, cada una con su interruptor en `motor/_cabecera.py`. En el estrés de escala
suben los aciertos de 37 a 48 de 65 (+11 / -0, McNemar p = 0,001). Dev gana las 2 preguntas de multisalto
(+2 / -0). El test sellado queda igual (91/134, 0 pares distintos). Ninguna corrida tiene respuestas erróneas nuevas.
La palanca 2, la fusión RRF en `--alt`, se descarta: no gana nada y mete una errónea.

## Método

1. Diseño y ajuste solo con `dev` (`brezo`, `ortzadar`, `klinik`), `calibracion` y `estres-escala`. Los scripts de
   lectura bajaban solo esos artefactos.
2. Cada pieza tiene un interruptor `*_ON`. Ablación: una corrida A/B pareada por pieza, con esa pieza apagada y las
   demás encendidas, frente a `main` en el mismo runner. Cuenta qué preguntas pierde cada una y si mete erróneas.
3. Congelado en `17b4502`. Una sola corrida completa con A/B pareado (`48547823487`, `base_ref=main`, 345/345 pares
   con la misma CPU). Solo entonces se abrió el test sellado.

## Cifras finales (run `48547823487`, `main` frente a `17b4502`)

| Métrica | `main` | P245 | Cambio |
|---|---:|---:|---|
| Global duro: aciertos (345) | 189 | 191 | +2 / -0, p = 0,5 |
| Global: precisión útil | 70,3 % | 71,0 % | +0,7 |
| Global: no-engaño | 90,7 % | 91,0 % | +0,3 |
| Global: tokens por acierto | 103,2 | 102,3 | -0,9 |
| Global: erróneas | 25 | 24 | -1 |
| Dev: aciertos (211) | 167 | 169 | +2 / -0, p = 0,5 |
| Dev: precisión útil / no-engaño | 75,9 / 93,8 % | 77,2 / 94,3 % | +1,3 / +0,5 |
| Test sellado: aciertos (134) | 91 | 91 | 0 / 0, p = 1,0 |
| Test: precisión útil / no-engaño | 61,7 / 85,8 % | 61,7 / 85,8 % | igual |
| Estrés: aciertos (65) | 37 | 48 | +11 / -0, p = 0,001 |
| Estrés: temporal (15) | 6 | 13 | +7 |
| Estrés: listados de una tabla (10) | 5 | 8 | +3 |
| Estrés: listados repartidos (5) | 0 | 1 | +1 |
| Estrés: erróneas (65) | 17 | 13 | -4 |
| Estrés: trampas frenadas (15) | 10 | 10 | igual |
| Estrés: tokens por acierto | 86,5 | 79,5 | -7,0 |
| Estrés: tokens por consulta | 49,2 | 58,7 | +9,5 (pasajes de varias líneas) |
| Estrés: latencia p50 / p95 | 630 / 1.775 ms | 651 / 1.779 ms | ruido |
| Retirada (100) | 65 % | 65 % | igual |

Las pruebas que solo corre la candidata salen idénticas a la última referencia de `main` (run `48535812995`):

- Calibración ciega: paráfrasis 7/40 y trampas frenadas 25/40.
- Clásicas: 28/32, notas largas 25/29 y anti-overfit 38/48.
- Federado: 100 %.
- 0 prohibidos colados.

## Piezas que entran (ablación)

Cada corrida apaga una pieza y deja el resto encendido. "Pierde" es lo que deja de acertar sin esa pieza. En las 7
corridas, las respuestas erróneas nuevas frente a `main` fueron 0 en dev y 0 en el estrés.

| Pieza (interruptor) | Qué hace | Sin ella pierde | Run |
|---|---|---|---|
| `CRONO_ON` (P5) | En notas de historial o cronología con 3 o más líneas `AAAA-MM-DD:`, responde "antes de X", "dejamos de X", "en <mes> [de <año>]" y "cuándo" por fecha. Devuelve la entrada vigente y la vecina. | albor-001, 002, 004, 007, 008, 013, 014 (temporal) | 48544674924 |
| `LISTADO_FILTRO_ON` (P5) | En un listado con condición sobre una columna de tabla, sea numérica ("superan los 1.200 TEU") o de sí/no, devuelve las filas que la cumplen. | albor-023 | 48545152440 |
| `LISTADO_RESERVA_ON` (P5) | En un listado con condición, prueba primero la sección de la nota cuya tabla la cumple. | albor-024 (cláusula reefer) | 48548247871 |
| `LISTADO_TIPO_ON` (P5) | Un pasaje de varias filas de tabla no se descarta por el tipo de dato de una palabra suelta. | albor-018 (tarifa especial) | 48548626155 |
| `LISTADO_BLOQUES_ON` (P5) | En un listado repartido, junta hasta 8 líneas con la misma etiqueta y las mismas palabras de la consulta, de otras secciones o notas. Solo notas y solo sin códigos concretos. | albor-029 | 48545517707 |
| `CITA_TIPO_ON` (P4) | Al seguir un `[[enlace]]`, prueba primero la sección del destino que trae el tipo de dato pedido. | brezo-067 | 48545865727 |
| `SALTO_HERMANA_ON` (P4) | Multisalto en 2 pasos. Si la nota de la entidad A no trae una palabra pedida, busca una sección hermana que la nombre y cite otro documento B, y sigue la cita hasta la línea de B con esa palabra y el tipo pedido. | ortzadar-065 | 48546214107 |

Coste:

- 0 ms al indexar y ninguna dependencia nueva.
- `plantilla/seccion-memoria.md` sigue en 2.478 bytes y el catálogo MCP no cambia.
- Tests en `tests/test_palancas_245.py`: cada uno falla al apagar su pieza.

## Piezas descartadas

- **Palanca 2: fusión RRF multi-consulta en `--alt`** (commits `3baa1c3` y `b87dac1`, revertida en `6eaa842`).
  - Cómo funcionaba: cada formulación hacía su búsqueda léxica y su vector. Las listas se fundían por rango recíproco
    (k = 60) antes del reranker, que puntuaba con la media de todas las formulaciones. Se mantenía la cascada: solo
    entraba si la pregunta original se abstenía.
  - Cómo se midió: con 2 reformulaciones ciegas por pregunta (`docs/alts-duro-ciegas.json`, 406 preguntas). Las
    escribió un modelo que solo vio el texto de las preguntas, sin corpus ni respuestas. Run `48541749488` (`alts=true`).
  - Resultado: 0 aciertos nuevos frente a la cascada media de `main`, en dev y en el estrés. Además, una errónea
    nueva (brezo-036 "donde se crean los worktrees": `main` se abstiene y la fusión contesta con la tabla equivocada).
  - Motivo: el cuello de botella es el reranker, no la recuperación. Los candidatos buenos ya estaban en el pool y
    seguían por debajo del umbral.
  - Run inválido: el `48538822869`, porque su base llevaba el gate fijo y la rama no.
  - Se queda solo la medida: entrada `alts` del flujo turbo y traza de candidatos en el estrés.

## Lo que sigue fallando en el estrés (8 preguntas de listado y temporal)

- **Listados por debajo del umbral del reranker:** avería de motor, hallazgos abiertos y dique seco. La nota correcta
  no pasa el filtro de confianza y no hay pasaje que agregar.
- **"¿Quién puede firmar contratos de fletamento?":** "quién puede" no se detecta como listado.
- **Contenedores caídos o perdidos:** las líneas usan etiquetas distintas.
- **Terminales con calado por debajo de 10 m:** defecto del banco. El dato "Terminal Muelle Nuevo de Santander" no
  aparece literal en el corpus, que dice "Santander · Terminal Muelle Nuevo", así que no se puede acertar.
- **Temporal:** "¿Qué se decidió en febrero frente a mayo...?" (decisiones, no cronología) y "¿En qué fecha empezamos
  a comprar el combustible de Algeciras...?".

## Siguiente paso recomendado

La palanca 2 confirma lo que ya decía el estado: las paráfrasis difíciles no se arreglan multiplicando consultas.
La vía con más recorrido es redactar `Responde a:` con un LLM al escribir la nota, y medirla con A/B pareado.
