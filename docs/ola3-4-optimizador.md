# Ola 3 y Ola 4 del optimizador (2026-12-10)

Rama `exp/ola3-4-optimizador` desde `de08946` (= `ad5df70`). Plan: `plan-optimizador-ola3-4.md`. Todas las medidas en
Turbo CI de `certeza-bench`, con ramas temporales anónimas `bench/ola3-4-*` (instantáneas huérfanas sin `memoria/`),
borradas al cierre. Ninguna medida pesada en local.

Protocolo: cada pieza tras su interruptor en `motor/_cabecera.py`. La ablación se hizo solo con `dev`, retirada,
estrés, calibración y clásicas, sin tocar `test`. En la Ola 4 se añadió `dev2`, escrito a ciegas. Entra solo lo que gana
sin regresiones. Al final hubo una única medida congelada en `test`.

## 1. Arnés

- **G1. Retirada sin fugas.** `elegibles_retirada` cuenta las decisiones vigentes y los binarios. Solo aparta
  `.md .txt .csv .tsv .jsonl`, y salta la pregunta si alguno de sus documentos no se puede apartar. En `dev` la
  retirada medida pasa de 68 % a 72,4 %.
- **Base pareada en las baterías extra.** Estrés, calibración y clásicas ya corren también con la base, en el mismo
  runner. Antes se comparaban runs distintos, y el ruido int8 de cada CPU movía las cifras.
- **`dev2` ciego.** Son 144 preguntas en `duro/dev2/`, 36 por corpus sobre `brezo`, `ortzadar`, `klinik` y el estrés.
  - Las escribieron cuatro agentes que solo veían esos corpus.
  - Hay códigos escritos de otra forma, gemelas, notas largas, multisalto, paráfrasis y trampas.
  - Un script comprobó cada dato literal en su documento y cada entidad ausente: 0 errores.
  - Entradas `--dev2` en `plan`/`shard`/`merge` y en el workflow.
- **Arreglos del arnés:**
  - `sin_test` también salta las claves std de solaris y academia en `ab_responde_a`.
  - La comprobación de rescate MCP acepta las líneas con sangría de la zona gris agrupada (ver 4.2).

## 2. Ola 3: ablación (solo `dev`, cada pieza sola contra la base pareada)

| # | Pieza | Resultado en `dev`, retirada, estrés y calibración | Veredicto |
|---|---|---|---|
| 2 | Unidad contada | `ortzadar-004` pasa de errónea a abstención. Retirada +2, trampas del estrés +1, trampas de calibración +2. En la 1.ª versión perdía una paráfrasis; arreglado con los nombres genéricos (personas, veces...) | **Entra** |
| 2 | Persona en "quién" | `brezo-042` (trampa) arreglada. Trampas del estrés +1 | **Entra** |
| 2 | Importe v2 | En la 1.ª versión (todos los nombres) perdía `ortzadar-009` y 2 de anti_overfit. La versión acotada pide "cuánto" o "qué/cuál es" + sueldo/salario/cuota/honorarios: trampas del estrés +1 y 0 pérdidas | **Entra** |
| 3 | Premisa v2 | `brezo-069` arreglada | **Entra** |
| 4 | Fuente pedida ("según X") | `klinik-038` pasa de errónea a acierto | **Entra** |
| 5 | Vigente frente a nota caducada | `ortzadar-026` pasa de errónea a acierto | **Entra** |
| 6 | FIRME con doble evidencia | `brezo-027` y `ortzadar-062` pasan de FIRME a VERIFICA (la 2.ª era errónea). 0 pérdidas | **Entra** |
| 7 | Entidad ya en el título | Estrés: +4 aciertos y -4 erróneas | **Entra** |
| 9 | Zona gris compacta | Tokens por acierto 164,7 -> 146,7, techo 134,6 -> 119,9, MCP 126,9 -> 117,3. Mismos rescates | **Entra** |
| 12 | Modo lista | 1.ª versión: 0 aciertos. 2.ª versión (respuesta desde la zona gris): +1 acierto y +2 erróneas en el estrés | **Fuera** |
| 14 | Caché de pares y respuestas | Neutra en el benchmark. Solo el MCP la activa, con clave por contenido y meta y TTL de 300 s | **Entra** |

El paquete entero de la ronda 2 (run `48616993046`) en `dev`:
- aciertos 125 -> 127, erróneas 7 -> 4 y trampas contestadas 6 -> 4;
- techo 94,4 % sin cambios y tokens por acierto 164 -> 144;
- retirada 41 -> 43/58;
- estrés 38 -> 43, con las trampas 10 -> 13/15;
- trampas de calibración 25 -> 27/40, sin perder paráfrasis;
- clásicas iguales.

## 3. Ola 4: ablación (`dev` + `dev2`, cada pieza sola contra la Ola 3 congelada, `bench/ola3-4-ola3`)

| # | Pieza | Resultado | Veredicto |
|---|---|---|---|
| 8 | Verificar el pasaje afirmado | No separa. En VERIFICA hay 83 aciertos (mínimo -0,58) y 28 malos, casi todos por encima. Con τ = -0,6: -1 errónea en `dev2`, +1 en retirada y -1 errónea en calibración, pero -1 acierto en anti_overfit y +27 ms | **Fuera** |
| 10 | Zona gris adaptativa | Tokens -14 %, pero el corte de 0,3 en VERIFICA pierde 7 rescates. Solo con abstención (0,5 y mínimo 2): tokens -3 % y techo -2 | **Fuera** |
| 11 | `Responde a:` ciego (A/B `ab_responde_a`) | Aciertos +1, erróneas +1, techo 95,1 -> 92,6 %, +112 ms | **Fuera** (sin cambio de motor) |
| 13 | Hermanas con evidencia | 0 cambios y retirada -1 | **Fuera** |
| 15 | Reranker en dos tandas | Mismas respuestas; mediana -2 %, dentro del ruido | **Fuera** |
| 16 | Reranker sin descripción | -5 aciertos en `dev` y -2 en benchmark | **Fuera** |
| 17 | Opciones de memoria de ORT | RAM -1 MB y +15 % de mediana | **Fuera** |
| 18 | Contexto del turno anterior | -13 aciertos en `dev` + `dev2`. LoCoMo: R@1 single-hop +1,2, pero turno@1 41 -> 31,5 % y ask_top1 53 -> 48 % | **Fuera** |
| 19 | Hablante en conversaciones | Duro igual. LoCoMo adversarial 60,8 -> 60,5 % | **Fuera** |

`dev2` resulta duro para el motor actual: 56/108 aciertos, 17 erróneas y 14/36 trampas contestadas. Es un buen banco
para la siguiente ola.

## 4. Medida final única

Run `48625117311`. Ganadoras de la Ola 3 (`df84593`) frente a `ad5df70` (rama `bench/ola3-4-base`), en el mismo runner:
345/345 pares en la misma CPU.

| Métrica | Base `ad5df70` | Ola 3 + 4 | Δ |
|---|---:|---:|---:|
| Global Duro v2: precisión útil | 71,0 % (191/269) | **71,4 %** (192/269) | +0,4 |
| Global: erróneas / trampas contestadas | 24 / 7 | **19 / 5** | -5 / -2 |
| Global: no-engaño | 91,0 % | **93,0 %** | +2,0 |
| Global: techo top-5 + `[VERIFICA]` | 86,2 % | 86,2 % | 0 |
| `dev`: precisión / no-engaño / techo | 77,2 / 94,3 / 94,4 % | **78,4 / 96,7 / 95,1 %** | +1,2 / +2,4 / +0,7 |
| `test` sellado: precisión / no-engaño / techo | 61,7 / 85,8 / 73,8 % | 60,7 / **87,3** / 72,9 % | -1,0 / +1,5 / -0,9 |
| Estrés: aciertos / erróneas / trampas | 38 / 8 / 10 de 15 | **42 / 4 / 13 de 15** | +4 / -4 / +3 |
| Retirada (G1) | 76,5 % (75/98) | **79,6 %** (78/98) | +3,1 |
| Calibración: paráfrasis / trampas | 7/40 / 25/40 | 7/40 / **27/40** | 0 / +2 |
| Clásicas (benchmark, desarrollo, notas largas, anti_overfit) | 28, 10, 25, 38 | 28, 10, 25, 38 | 0 |
| Tokens por acierto (CLI) | 170,6 | **151,5** | -11 % |
| Tokens por acierto con techo / por MCP | 140,4 / 130,6 | **125,4 / 120,5** | -11 % / -8 % |
| Latencia p50 / p95 | 673 / 1.438 ms | 681 / 1.450 ms | +1 % |
| RAM pico | 1.480 MB | 1.480 MB | 0 |
| McNemar exacto, aciertos (global / `dev` / `test`) | | p = 0,45 / 0,125 / 1,0 | +3 / +4 / -1 |
| McNemar exacto, techo (global / `dev` / `test`) | | p = 0,69 / 0,25 / 1,0 | +2 / +3 / -1 |

### 4.1 Qué pasó en `test`

- **Ganancias:**
  - `solaris-003` pasa de errónea a acierto.
  - `academia-035` pasa de errónea a abstención.
  - `solaris-005` sigue errónea, pero pasa de FIRME a VERIFICA.
- **Pérdidas, por la unidad contada:**
  - `solaris-000`: "cuántos mensajes" frente a "184,000 messages". La salvaguarda de idioma no salta porque el corpus
    está mezclado.
  - `academia-037`: "cuántas semanas" frente a "175 días". Hay una conversión de unidad.
- **Siguiente intento, a diseñar con `dev2` y sin mirar `test`:** que la unidad solo se exija a nombres contados (no a
  unidades de tiempo) y que mire el idioma del pasaje, no el del corpus.

### 4.2 Techo por MCP

El run da 84,0 % de techo por MCP para la candidata, con 6 casos distintos de la CLI. Es un fallo del arnés: la zona gris
compacta agrupa candidatos bajo su nota con sangría, y la comprobación exigía que la línea empezara por `[id]`.
Recalculado sin modelos sobre la misma traza (`traza-completa.jsonl`): esos 6 casos sí llegan, y el techo por MCP es
86,2 %, igual que la CLI y que la base. La comprobación ya está arreglada en `turbo_bench.salida_mcp` y tiene su prueba.

### 4.3 Riesgos abiertos

- La zona gris con valor prohibido pasa de 6 a 8 consultas. Son valores antiguos que salen en la zona gris con su
  marca, como ya pasaba en la Ola 2.
- Ninguna diferencia es significativa en el McNemar global (p = 0,45). La señal más clara es la de no-engaño:
  -5 erróneas y -2 trampas contestadas, y -4 erróneas en el estrés.

## 5. Estado del código

- Ganadoras en True: `UNIDAD_ON`, `PERSONA_ON`, `IMPORTE_V2_ON`, `PREMISA_V2_ON`, `FUENTE_ON`, `VIGENTE_CADUCA_ON`,
  `FIRME_DOBLE_ON`, `ENTIDAD_TITULO_ON`, `GRIS_COMPACTA_ON` y `CACHE_ON`.
- Descartadas en False, con su motivo en `_cabecera.py`: `LISTA_ON` y las de la Ola 4. La opción `lista` sale del MCP y
  de la CLI.
- `seccion-memoria.md` (2.473 bytes) explica `[VERIFICA]` y `[ZONA GRIS]`, porque el aviso de la zona gris ya es corto.
