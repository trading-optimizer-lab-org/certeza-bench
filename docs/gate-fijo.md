# Gate fijo `logit + 0,50 * gap >= 0,20` (2026-12-10)

Experimento sugerido al cierre de [calibracion-conformal.md](calibracion-conformal.md): capturar con un umbral fijo,
sin calibración al indexar, la mejora de no-engaño del gate conformal.

- **Dónde actúa:** `rerank_accepts` (`motor/busqueda.py`). Solo en la banda media del reranker
  `gte-multilingual-reranker-base` (`mid <= logit < high` y `gap >= 0,60`): un candidato aceptado solo por nota media y salto
  necesita además `logit + 0,50 * gap >= 0,20`. La nota alta, la línea vigente y la evidencia exacta no cambian. Otros
  rerankers no tienen gate (su escala de logits es otra).
- **Con `--calibracion-conformal` / `MEM_CONFORMAL=1`:** manda el `score_min` calibrado por proyecto, también cuando es más
  bajo que 0,20 (p. ej. `0,0925` en `estudio-arquitectura-lindero`).
- **Coste:** 0 ms al indexar y 0 ms en consulta (una suma y una comparación).
- **Configuración congelada:** commit `f19d778` en `exp/gate-fijo` (tests `tests/test_gate_fijo.py`).

## 1. Elección de τ (solo `dev` + `calibracion`)

Simulación sin modelos sobre las trazas del run de referencia `48532181098` (motor de `main`): la partición `dev`
(`brezo`, `ortzadar`, `klinik`, 211 preguntas, top-15 con logit y salto) y las 80 preguntas de calibración ciega (top-5).
`test` sellado no se miró. Regla fijada antes de medir: **el τ más alto que no pierda ningún acierto en `dev` ni en
calibración**, al centro del hueco.

| τ | `dev` aciertos | `dev` erróneas | Calibración paráfrasis | Calibración trampas frenadas |
|---|---:|---:|---:|---:|
| 0,08 (sin gate) | 123/162 | 10 | 7/40 | 24/40 |
| 0,20 | 123/162 | **8** | **7/40** | **25/40** |
| 0,25-0,34 | 123/162 | 8 | 6/40 | 25-26/40 |
| 0,35 | 123/162 | 8 | 6/40 | 27/40 |
| 0,40 | 123/162 | 8 | 4/40 | 28/40 |

Puntos que fijan el hueco: trampa de calibración en `S = 0,171` (frenada) y paráfrasis buena de
`estudio-arquitectura-lindero` en `S = 0,221` ("How many old bricks were salvaged...", conservada). En `dev`, las dos
erróneas están en `S = 0,140` y `0,168` y el primer acierto en `0,409`.

**La hipótesis inicial τ ≈ 0,33 se descarta:** cualquier τ entre 0,25 y 0,40 tumba esa paráfrasis buena. El conformal la
salvaba porque en `lindero` calibró `score_min = 0,0925`: esa diferencia por proyecto es justo lo que un umbral fijo no da.

## 2. Medición única en `certeza-bench` (`bench/gate-fijo`, snapshot `0077635`)

**A/B pareado en el mismo runner** (run `48535812995`, `base_ref = main` de `certeza-bench` = motor de `da64a68`):
345/345 pares en la misma CPU.

| Métrica | Base | Gate fijo | McNemar exacto |
|---|---:|---:|---|
| Precisión útil global | 70,3 % (189/269) | **70,3 %** (189/269) | 0 / 0, `p = 1,0` |
| No-engaño global | 90,1 % | **90,7 %** | 2 evitados / 0 nuevos, `p = 0,5` |
| Erróneas / trampas contestadas | 27 / 7 | **25 / 7** | |
| Tokens por acierto | 102,8 | 103,6 | |
| Techo agente top-3 (con zona gris) | 79,6 % | **79,9 %** | |
| `dev` precisión útil / no-engaño | 75,9 % / 92,9 % | **75,9 % / 93,8 %** | 2 / 0, `p = 0,5` |
| `test` sellado precisión útil / no-engaño | 61,7 % / 85,8 % | **61,7 % / 85,8 %** | 0 / 0, `p = 1,0` |
| Trampas por retirada | 66/100 | **66/100** | |
| Estrés de escala | 27/50, err 12, trampas 10/15 | **27/50, err 12, trampas 10/15** | |

Las dos erróneas bloqueadas son las que predijo la simulación: `ortzadar-013` y `ortzadar-016` (paráfrasis, pasan a
abstención con zona gris). Tokens por acierto sube 0,8 porque esas dos preguntas pasan a enseñar zona gris
(134 y 152 tokens), y `ortzadar-016` se rescata en ella con el dato (techo top-3 +1).

**Baterías sin base pareada** (en modo A/B solo la candidata las corre): calibración ciega en la misma CPU que el run de
referencia (EPYC 7763 en ambos trozos): paráfrasis **7/40 = 7/40**, trampas **24/40 -> 25/40**. Clásicas: estándar 28/32,
desarrollo 10/10, notas largas 25/29, antisobreajuste 38/48, federado 100 % / 100 %, sin erróneas nuevas. El gate solo
retira aceptados, así que no puede hacer contestar una trampa en la que antes se abstenía: el 60 % de trampas de notas
largas (100 % en el run de referencia) es ruido de CPU (EPYC 9V45 frente a 7763), el mismo 60 % que mide la base de
[calibracion-conformal.md](calibracion-conformal.md).

**Corrida completa en caliente** (run `48535524624`, CPU mezcladas): precisión útil 70,3 %, `dev` 123/162 con 8 erróneas,
`test` 66/107, retirada 67/100, calibración 7/40 y 25/40, estrés 27/50. Coincide con el A/B salvo el ruido de CPU ya
documentado.

## 3. Veredicto

**Se activa por defecto.** Gana limpio pero poco: +2 erróneas bloqueadas en Duro v2 y +1 trampa en calibración, sin perder
ningún acierto en ninguna batería ni tocar `test` sellado, estrés o retirada, a coste cero. No es significativo
(`p = 0,5`), y así se dice.

Frente al conformal captura 2 de sus 3 erróneas bloqueadas en Duro v2 (no `academia-041`, `S = 0,289`, que queda por encima
de 0,20), 1 de sus 4 trampas de calibración y nada de su +5 en retirada. Para proyectos sensibles a respuestas falsas,
`--calibracion-conformal` sigue siendo la opción fuerte y sustituye a este gate.
