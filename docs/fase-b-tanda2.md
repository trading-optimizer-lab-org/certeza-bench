# Fase B · Tanda 2 (2026-12-10)

Diseño solo con las baterías de desarrollo (brezo, ortzadar, klinik). Validación en Turbo CI de certeza-bench, rama
`exp-fase-b-tanda2`, run 48498527993. Base limpia: run 48498592830 (rama `exp-fase-b-tanda2-base3`), mismo código de
medida con ids fijas y el motor de `94e3c5e` sin cambios. Base de la tanda 1: run 48492822566.

## Ruido de medida

- Las ids de las decisiones del benchmark ya son fijas (`add_decision(semilla=...)`, hash de semilla, título y
  decisión) en el duro, el estrés de escala, el federado y las baterías clásicas (`evaluar.decision_fija`). Dos
  montajes del mismo corpus dan las mismas ids. Sin semilla, las ids siguen siendo aleatorias como siempre.
- Queda una fuente de ruido: la máquina de GitHub. Los modelos int8 dan otra nota en un AMD EPYC sin VNNI que en un
  Intel con VNNI (ortzadar-042: 0,475 frente a 0,546) y eso cambia 1 resultado. La traza guarda la CPU de cada
  pregunta: antes de atribuir un cambio a una pieza, comprobar que las dos corridas usaron la misma CPU.

## Cifras (base3 -> tanda 2)

| | Global | dev | test sellado |
|---|---|---|---|
| Precisión útil | 68,0 % -> 70,3 % (183 -> 189) | 72,8 % -> 75,9 % (118 -> 123) | 60,7 % -> 61,7 % (65 -> 66) |
| No-engaño | 88,4 % -> 90,4 % | 90,0 % -> 92,9 % | 85,8 % -> 86,6 % |
| Erróneas / trampas contestadas | 32 / 8 -> 26 / 7 | 15 / 6 -> 10 / 5 | 17 / 2 -> 16 / 2 |
| Tokens por acierto (con zona gris) | 105,9 -> 102,9 | 101,6 -> 97,9 | 113,7 -> 112,2 |
| Tokens por acierto (sin zona gris) | 67,5 -> 64,9 | | |

Techo con agente top-3: 77,3 % -> 79,6 %. Latencia p50 597 -> 688 ms y p95 1456 -> 1457 ms. Ninguna pieza añade
llamadas a modelos; la p50 ya variaba entre corridas del mismo motor (622 ms en la tanda 1, 653 ms en la base2),
así que hay que confirmarla en la próxima corrida.
Estrés de escala sin cambios: 27/50 aciertos, 10/15 trampas, 49,4 tokens por consulta.

McNemar exacto (aciertos pareados, trampas incluidas): 7 a favor y 0 en contra, p = 0,016. Sin ortzadar-042, que
es ruido de CPU, quedan 6 a 0 y p = 0,031: dev 5/0 (p = 0,0625) y test 1/0 (p = 1). Frente a la tanda 1 (run
48492822566) también 6 a 0, p = 0,031.

## Qué aportó cada pieza (ablación en Turbo CI, runs 48497253785, 48497285987, 48497306331, 48497326350)

- Sección con el sujeto en su título (`_seccion_sujeto`): si la sección que representa a una nota no tiene en su
  título lo que pide la consulta y una sola hermana con nota media del reranker sí lo tiene ("Sede Centro",
  "Mutua Arrano"), la hermana pasa delante. La sección inicial de la nota no cuenta. No toca umbrales. Gana
  klinik-028, klinik-048 y ortzadar-006 en dev; 0 cambios en test.
- Entidad exacta: el plus de +10 del pasaje exige la palabra tal cual; "las dos sedes" ya no cuenta como "Sede
  Centro". Gana klinik-008 en dev; 0 cambios en test.
- Una flexión no es una errata: "llego" -> "llega" ya no suma aparte al elegir la línea, y una palabra que no sale
  nunca pesa lo que su familia (prefijo de la raíz) en vez de como la más rara. Gana brezo-003 en dev (la fila
  07:42 de la cronología). En dev solo actúa en 3 preguntas. Es la que gana academia-036 en test: la nota del
  reranker es idéntica en todas las corridas.

## Descartado en esta tanda

- Plus del foco del reranker solo para desempatar filas de tabla: 0 cambios en dev y en test. La causa de
  brezo-003 no era el foco sino la errata de flexión.
- Fila de tabla o "columna: valor" que solo casa con el sujeto (zona gris): 0 cambios en dev y pierde academia-008
  en test. En ortzadar-040 no llegó a actuar porque los sinónimos del corpus hacen que "pago" case con "importe".
- Regla de cobertura de palabras entre secciones hermanas: simulada en la traza de dev, 0 cambios.

## Turbo CI más rápido

- Por defecto ya no espera al preindexado: su clave incluye el hash de `mem.py`, así que con cada commit nuevo
  nunca acertaba y costaba unos 45 s de espera; cada trabajo indexa su corpus en 8-13 s.
- El estrés de escala va en 4 lotes (33 trabajos). Cada lote vectoriza el corpus entero (unos 52 s) y contesta un
  cuarto de las preguntas; el lote 0 mide la primera consulta en frío y el federado.
- Tiempo total del run: 220 s (run 48492822566) -> 136 s (48495681360, solo) y 131 s (48498527993, con otra corrida
  a la vez). El objetivo de 90 s no se alcanza: el camino crítico son los lotes del estrés (unos 100 s, de ellos
  52 s de vectores, 25 s de instalación y 13 s de espera al plan). Bajar de ahí exige cachear los vectores del
  estrés con una clave que no cambie en cada commit de `mem.py`.

## Anti-sobreajuste: 77,1 % frente al 83,3 % del README

El 83,3 % (40/48) del README se escribió el 2026-12-09 con el buscador v5 y no salió de Turbo CI. En CI esa batería
ha dado siempre 37 o 38 de 48: 79,2 % en la base v5 (run 48359779653), 77,1 % en la v6 (48359803035) y en la
tanda 1. La diferencia entre 77,1 y 79,2 era una pregunta que bailaba por las ids aleatorias. Con ids fijas da
79,2 % estable (base3 y tanda 2 iguales), 0 erróneas y 34 de 35 trampas del mismo tema. El README queda con las
cifras de CI.
