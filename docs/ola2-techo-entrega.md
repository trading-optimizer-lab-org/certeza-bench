# Ola 2: techo de entrega y latencia (2026-12-10)

Rama `exp/ola2-techo-entrega` desde `b547772`. Diseño y ablación solo con `dev` (`brezo`, `ortzadar`, `klinik`) y
`calibracion`; una única medida en `test` sellado (`solaris`, `academia`), estrés, retirada y clásicas. Todo en Turbo CI
de `certeza-bench` (rama temporal `bench/ola2`, instantáneas huérfanas anónimas, borrada al cierre), A/B pareado en el
mismo runner contra `main` de `certeza-bench` (su `plantilla/mem.py` es idéntico byte a byte al de `b547772`).

## 1. Diagnóstico en `dev` (traza del run `48535812995`, motor de `main`)

- 162 respondibles: 123 aciertos, 8 erróneas, 31 abstenciones; techo top-3 87,7 %.
- **En casi todos los fallos el dato ya está en el trozo que lee el reranker** (`rer_text` del documento correcto). Solo
  2 fallos tenían el dato en otro trozo de la sección (`ortzadar-013`, `klinik-041`). El techo de las paráfrasis no lo
  pone el trozo elegido, sino la nota baja del reranker (-0,3 a -0,7 con el documento bueno el primero).
- 3 abstenciones tienen el documento en la zona gris pero con otra línea de su trozo (`brezo-017`, `ortzadar-013`,
  `ortzadar-019`): terreno de la 2B.
- 4 abstenciones del filtro de entidades (`ortzadar-057`, `klinik-011`, `klinik-012`, `klinik-016`): el reranker acepta
  el documento correcto el primero (nota 0,25-0,83) y su pasaje nombra la entidad y trae el dato, pero no repite ninguna
  otra palabra de la consulta ("trabaja" frente a "entró", "days" frente a "días", "especialidad" frente a "odontóloga").
  Sin zona gris porque los candidatos grises pasan el mismo filtro.

## 2. Ablación pieza a pieza (solo `dev` + calibración, cada una sola contra `main`, 211/211 pares en la misma CPU)

| Pieza | Run | Motor (McNemar) | Techo top-3 | Tokens/acierto | p50 base -> cand | Veredicto |
|---|---|---|---|---|---|---|
| 2A doble trozo (vector + léxico, vale el máximo) | 48548319961 | 0 / 0 | 0 / 0 | igual | 650 -> 654 ms | **Fuera**: sin casos que mover |
| 2B línea por reranker (empate o < 50 % de cobertura) | 48549153040 | 0 / -2 | 0 / -3 | +2,4 | 582 -> 621 ms | **Fuera** |
| 2B con margen 1,0 sobre la línea de siempre | 48550508360 | 0 / -1 | 0 / -2 | +1,0 | 729 -> 785 ms | **Fuera** |
| 2C zona gris laxa (todos los candidatos) | 48549595580 | 0 / 0 | **+3 / 0** | +7,8 | 602 -> 604 ms | Afinada |
| **2C solo lo que aceptó el reranker** | 48550042797 | 0 / 0 | **+3 / 0** | **+2,9** | 480 -> 474 ms | **Entra** |
| **2D paralelo + LRU + atajo de vectores** | 48550983945 | 0 / 0 | 0 / 0 | igual | 673 -> 624 ms | **Entra** |
| 2D reranker por lotes de 16 (medida) | 48552027382 | +5 / -11 | +7 / -5 | +12,3 | 658 -> **1086** ms | **Fuera** |
| Presupuesto del reranker 15 -> 10 (exploración) | 48552981511 | +3 / -10 | +7 / -3 | +17,9 | 681 -> **497** ms | **Fuera** |

- **2A.** Ninguna respuesta mejora; 3 cambian de texto. Coherente con el diagnóstico: el dato ya estaba en el trozo leído.
- **2B.** Puntuar líneas sueltas con el reranker es menos fiable que la cuenta de palabras más la similitud: ante
  "almuerzo en un viaje de un solo día" elige "Dieta con pernocta: 26,67 EUR" en vez de "sin pernocta: 13,30 EUR"
  (`ortzadar-017`), y en `brezo-003` la línea elegida hace saltar a otra sección. Con margen 1,0 sigue sin ganar nada.
  Calibración: paráfrasis 7/40 -> 8/40 en la primera variante, sin parear. Dos hipótesis distintas, ambas negativas.
- **2C.** La versión laxa daba zona gris a 5 trampas más en `dev`; 3 de ellas sin ningún candidato aceptado. Limitar la
  relajación a lo que el reranker aceptó conserva los 3 rescates y deja 1 trampa más con zona gris (`brezo-039`).
  `ortzadar-057` recibe zona gris pero con otra frase de la sección (la del dato no comparte palabras): sin rescate.
- **2D, determinismo.** Paralelo: **0 de 2.632 notas distintas** y 0 respuestas cambiadas. Lotes: 2.622 de 2.627 notas
  distintas (media |Δ| 0,25, máximo 2,16): en INT8 dinámico la escala de cuantización sale de todo el lote, y el relleno
  hasta el par más largo lo hace además más lento.
- **2D, de dónde sale la latencia** (desglose nuevo de la traza, run `48551559144`, mediana por consulta): ask 697 ms, de
  ellos **reranker 629 ms (15 pares, ~42 ms por par)**, embedder 14 ms, matriz de vectores 0 ms, índice y registro 6 ms.
  El runner de 4 núcleos usa 2 hilos (`onnx_hilos()`); 2 pares a la vez con 1 hilo rinden casi lo mismo que 1 par con 2
  hilos. Con la misma cantidad de cálculo no hay margen para bajar de ~600 ms: hacen falta menos pares o un modelo menor,
  y el presupuesto 10 ya pierde 7 aciertos netos.

Confirmación de la combinación 2C + 2D en `dev` (run `48552530709`): motor 0 / 0, techo +3 / 0, 0 notas distintas,
p50 590 -> 570 ms.

## 3. Configuración congelada

Commit `8b27333`:
- **2C** (`GRIS_ENTIDAD`, `motor/pasaje.py`): si la consulta nombra una entidad y la abstención viene del filtro de
  entidades, los pasajes que el reranker aceptó y nombran la entidad van los primeros a la zona gris aunque no repitan
  otra palabra de la consulta. La decisión del motor no cambia (sigue `Sin resultados.`), nada entra en `FIRME`, y a los
  candidatos que el reranker rechazó se les sigue exigiendo todo.
- **2D** (`motor/semantica.py`): `_VEC_CACHE` guarda los 4 últimos proyectos (antes se vaciaba al cambiar de proyecto);
  con la misma generación del índice y el mismo modelo no se vuelve a recorrer `docs_vec`; el reranker usa una sesión de
  1 hilo y puntúa hasta `onnx_hilos()` pares a la vez (mismo tope de hilos que antes). De paso, `_reset_corrupt_index`
  ya sí suelta la matriz del proyecto (antes buscaba una clave que no existía).
- **Traza** (solo con `TRAZA`): `perfil` con ms y llamadas de embedder y reranker por consulta, para seguir midiendo latencia.
- Tests: `tests/test_ola2.py` (2C, 2D). `pytest` 897 passed, 2 skipped.

## 4. Medida única (run `48554110863`, A/B pareado, 345/345 pares en la misma CPU)

| Métrica | Global base -> Ola 2 | `dev` | `test` sellado | `parafrasis` (dev + test) |
|---|---|---|---|---|
| Precisión útil (motor solo) | 70,3 % -> 70,3 % | 75,9 % -> 75,9 % | 61,7 % -> 61,7 % | 22,2 % -> 22,2 % |
| No-engaño | 90,7 % -> 90,7 % | 93,4 % -> 93,4 % | 86,6 % -> 86,6 % | 96,3 % -> 96,3 % |
| Erróneas / trampas contestadas | 24 / 8 -> 24 / 8 | 8 / 6 -> 8 / 6 | 16 / 2 -> 16 / 2 | 1 / 0 -> 1 / 0 |
| **Techo agente top-3** | **79,9 % -> 81,8 %** | 87,7 % -> 89,5 % | 68,2 % -> 70,1 % | 59,3 % -> 59,3 % |
| Techo agente top-5 | 80,3 % -> 82,2 % | 88,3 % -> 90,1 % | 68,2 % -> 70,1 % | 63,0 % -> 63,0 % |
| Tokens por acierto (motor solo) | 64,4 -> 64,4 | 60,5 -> 60,5 | 71,8 -> 71,8 | 70,8 -> 70,8 |
| Tokens por acierto (con zona gris) | 103,7 -> 106,2 | 99,1 -> 102,1 | 112,3 -> 114,0 | 458,8 -> 458,8 |
| Tokens por acierto del techo | 91,2 -> 91,3 | 85,8 -> 86,6 | 101,5 -> 100,3 | 172,1 -> 172,1 |
| Trampas con zona gris | 22 -> 23 | 13 -> 14 | 9 -> 9 | — |
| Zona gris con valor prohibido | 2 -> 2 | 1 -> 1 | 1 -> 1 | 0 -> 0 |
| Latencia p50 / p95 | 708 / 1492 -> 693 / 1517 ms | 662 / 1554 -> 645 / 1498 | 757 / 1492 -> 750 / 1563 | 759 / 1994 -> 761 / 1877 |

| McNemar pareado | Motor solo | Techo top-3 |
|---|---|---|
| Global (n = 345) | 0 / 0, `p = 1,0` | **+5 / 0, `p = 0,0625`** |
| `dev` (n = 211) | 0 / 0 | +3 / 0, `p = 0,25` (`klinik-011`, `-012`, `-016`) |
| `test` (n = 134) | 0 / 0 | +2 / 0, `p = 0,5` (`academia-013`, `academia-015`) |

- **Notas del reranker:** 0 de 4.274 pares distintos entre base y Ola 2.
- **Retirada:** 66/100 -> 66/100. **Estrés de escala:** aciertos 29/50 y trampas 10/15 iguales; techo top-3 58 % -> 60 %;
  trampas con zona gris 2 -> 3; p50 1.195 -> 1.131 ms (-5 %), p95 2.034 -> 1.969 ms.
- **Calibración ciega** (solo candidata): paráfrasis 7/40, trampas iguales que la referencia; techo top-3 77,5 %, trampas
  con zona gris 17 (14-15 en las corridas sin 2C: +2-3 por la 2C).
- **Clásicas** (solo candidata): estándar 28/32, desarrollo 10/10, notas largas 25/29, anti-sobreajuste 38/48,
  federado 100 %: iguales que en [gate-fijo.md](gate-fijo.md).

## 5. Veredicto

- **2C entra**: +1,9 puntos de techo global (+5 / 0, `p = 0,0625`), también en `test` sellado (+2 / 0), con el motor
  solo, el no-engaño, la retirada y el estrés idénticos. Coste: +2,5 tokens por acierto y 1 trampa más con zona gris.
- **2D entra** por ser gratis y determinista (0 notas distintas), pero **no cumple el objetivo de latencia**: -2 % de p50
  global, -5 % en estrés. El dato real es que el reranker se lleva ~90 % del tiempo con 15 pares a ~42 ms en un runner de
  2 hilos útiles; el paralelo solo gana donde `onnx_hilos()` es mayor que el rendimiento de un par con varios hilos.
- **2A, 2B, lotes y presupuesto 10 no entran** (tabla 2).
- El techo de entrega pasa de 79,9 % a 81,8 %; el hueco con `doc@5` sigue siendo de búsqueda y nota del reranker en
  paráfrasis, no de presentación.

## 6. Siguiente

- **Latencia:** el único camino sin perder aciertos es menos cálculo por par sin cambiar la nota: probar a recortar el
  prefijo del trozo (título y descripción repetidos en cada par) o la truncación de 160 tokens, midiendo con `logdiff`
  las notas que cambian; después, un reranker más pequeño con umbrales recalibrados solo en `dev`.
- **Techo:** `ortzadar-057` muestra que la línea del dato puede no compartir ninguna palabra con la consulta; la 2B
  demostró que el reranker por línea no lo resuelve. Un pasaje de 2 líneas en zona gris (Palanca 1, micro-ventana) sí
  lo cubriría; conviene medirlo junto a la 2C al integrar.
