# Fase B · Tanda 1 (2026-12-10)

Diseño solo con las baterías de desarrollo (brezo, ortzadar, klinik). Validación en Turbo CI de certeza-bench, rama
`exp-fase-b-tanda1`, run 48492822566, frente a la base `cbcc892` (run 48484370135, mismo día y mismo corpus).

## Cifras (base -> tanda 1)

| | Global | dev | test sellado |
|---|---|---|---|
| Precisión útil | 67,7 % -> 68,0 % (182 -> 183) | 72,8 % -> 72,8 % (118) | 59,8 % -> 60,7 % (64 -> 65) |
| No-engaño | 86,4 % -> 88,7 % | 88,6 % -> 90,5 % | 82,8 % -> 85,8 % |
| Erróneas / trampas contestadas | 35 / 12 -> 32 / 7 | 16 / 8 -> 15 / 5 | 19 / 4 -> 17 / 2 |
| Tokens por acierto (con zona gris) | 111,7 -> 106,0 | 107,2 -> 101,6 | 119,8 -> 113,9 |
| Tokens por acierto (sin zona gris) | 72,2 -> 67,0 | | |

Techo con agente top-3: 76,6 % -> 77,3 %. Latencia p50 681 -> 622 ms, p95 1458 -> 1431 ms.
McNemar exacto (aciertos pareados, trampas incluidas): global 9 a favor y 3 en contra, p = 0,146; dev 5/2, p = 0,45;
test 4/1, p = 0,375. No es significativo.

Ruido: dos corridas con el mismo código (48480431474 y 48479642834) difieren en 2 resultados, porque las ids de
las decisiones son aleatorias en cada montaje y mueven la nota del reranker hasta 1,2 puntos.

## Qué aportó cada pieza (run 48492822566)

- Cita seguida (`seguir_cita`): se activa en 4 preguntas (2 dev, 2 test) y las 4 pasan de error a acierto.
- Hora e importe estrictos (`subtipo_pedido`): 3 trampas menos contestadas (1 dev, 2 test) y 1 acierto perdido en
  test. Suma no-engaño y resta precisión.
- Premisas ("no sale" con el mismo verbo, número distinto para la misma palabra): 2 trampas menos en dev, nada en test.
- Tres bandas y respuesta FIRME sin ids alternativas: es la mayor parte de la bajada de tokens.
- Dos pérdidas en dev (klinik-028, klinik-035) no pasan por ninguna pieza nueva: es el ruido del reranker.
- `sustituye: [[nota]]` en notas: ningún corpus del benchmark lo usa, así que no se puede medir. Va con prueba propia.

## Descartado en esta tanda

- Conflicto entre candidatas vigentes: en dev hay otra candidata aceptada de otro archivo en 38 aciertos, frente a
  8 erróneas y 6 trampas. Degradarlas costaría más aciertos de los que salva.
- Caché `.pyc` (P9): compilar mem.py cuesta unos 92 ms por llamada (`mem.py --help` 253 ms frente a 145 ms
  importándolo con caché). Python compila el archivo entero antes de ejecutar nada, así que desde un único
  `memoria/mem.py` no se puede evitar. Hace falta un lanzador mínimo que haga `import mem`, con `memoria/__pycache__`
  fuera de la nube. Queda para la fase modular.
