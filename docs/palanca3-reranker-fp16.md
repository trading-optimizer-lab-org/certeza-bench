# Palanca 3: precisión numérica del reranker (INT8 frente a FP16, FP32, UINT8 e híbrido)

Fecha: 2026-12-10. Rama `exp/p3-reranker-precision` desde `e5260c9`. Banco: `certeza-bench`, Turbo CI v3, rama temporal
`bench/p3-fp16` (instantánea huérfana anónima, borrada al cierre).

> Solo se integra este informe. El código de la rama (variantes de precisión en `motor/semantica.py` y el modo
> `variantes` de `turbo_bench.py`) no entró en `main` el 2026-12-10: los comandos de medida de abajo solo existen en
> el commit `b8b0966`.

## Veredicto

**Se mantiene INT8 por defecto. No se sustituye ni se añade perfil.** FP16 y FP32 ganan 4 aciertos netos de 345
(11 a favor y 7 en contra, McNemar exacto `p = 0,48`), sin mejorar el no-engaño: contestan 2 trampas más y bajan
5 puntos en las trampas de retirada. A cambio multiplican la latencia por 2,4, suman de 530 a 1.390 MB de RAM y
de 288 a 917 MB de descarga. El híbrido, INT8 sobre los 15 candidatos y FP16 sobre los 3 mejores, logra la misma
ganancia no significativa con +55 % de latencia, pero pierde la estabilidad entre CPUs y obliga a cargar los dos
modelos. UINT8 empeora y es más lento.

La única ventaja firme de FP es la **reproducibilidad**. Con FP16 o FP32, 0 de las 345 respuestas cambian entre dos
tandas en máquinas distintas. Con INT8 cambian 9, sin que ninguna pase de acierto a fallo. Turbo CI ya neutraliza
esa deriva comparando en el mismo runner, así que esta ventaja no justifica el coste.

## Modelo y variantes

El reranker es `onnx-community/gte-multilingual-reranker-base`, revisión `ee64367e`, licencia Apache-2.0. Se carga
con `onnxruntime` en CPU, con 2 hilos en un runner de 4 núcleos. Hasta ahora el motor solo usaba `onnx/model_int8.onnx`.
Tamaños exactos según la API de Hugging Face, con el SHA-256 del LFS:

| Archivo | Bytes | MB | SHA-256 (inicio) |
|---|---|---|---|
| `onnx/model_int8.onnx` (= `model_quantized.onnx`), actual | 340.858.200 | 341 | `ccf51dba` |
| `onnx/model_uint8.onnx` | 340.858.200 | 341 | `42593339` |
| `onnx/model_fp16.onnx` | 629.118.152 | 629 | `baba50ee` |
| `onnx/model.onnx` (FP32) | 1.257.814.850 | 1.258 | `4712afa6` |

También existen `model_q4`, `model_q4f16` y `model_bnb4`, que no se midieron: son cuantizaciones más agresivas y
no resuelven ni la precisión ni la deriva.

## Método

- **Interruptores solo para medir.** Sin ellos el motor no cambia: el A/B de la rama contra `main` en el mismo runner
  dio 345/345 pares, 0 cambios y `p = 1,0`.
  - `MEM_RER_PRECISION` elige `int8`, `uint8`, `fp16` o `fp32`, con los mismos umbrales. Si falta la variante, no hay
    reranker: nunca se mide otra en silencio.
  - `MEM_RER_BUDGET` fija los candidatos puntuados, 15 por defecto.
  - `MEM_RER_FINO` y `MEM_RER_FINO_K` activan el híbrido: se puntúa todo con INT8 y la variante fina vuelve a puntuar
    los K mejores.
- **Emparejado en la misma máquina.** Cada uno de los 25 trabajos de preguntas y retirada ejecuta primero INT8 de
  referencia y luego cada variante en procesos separados, para que la RAM pico sea la de cada variante. El 100 % de
  los pares se midió en la misma CPU. Las variantes se descargan en cada trabajo desde Hugging Face con la revisión
  fijada y el SHA-256 comprobado, fuera de la caché de modelos.
- **Control de orden.** En la tanda 1, repetir INT8 al final dio 0 cambios y la misma latencia: p50 592 frente a
  588 ms. El orden no sesga.
- **Tandas.**
  - Tanda 1, run `48538435472`: `base_ref=main` con `uint8,fp16,fp32,int8,int8@8,fp16@8,fp32@8`.
  - Tanda 2, run `48539946220`: `fp16,fp32,uint8,int8+fp16x3,int8+fp16x5`.
  - La tanda 2 repite las variantes en otras máquinas para medir la estabilidad entre CPUs.

## Resultados (duro v2, 345 preguntas: 269 con respuesta y 76 trampas)

Cifras de la tanda 2. La tanda 1 da exactamente los mismos aciertos en FP16, FP32 y UINT8. INT8 de referencia
difiere en 1 errónea entre tandas: es la deriva entre CPUs.

| Métrica | INT8 (actual) | FP16 | FP32 | INT8 + FP16 top-3 | UINT8 |
|---|---|---|---|---|---|
| Precisión útil global | 70,3 % (189/269) | **72,5 %** (195) | 72,5 % | 72,5 % | 67,7 % |
| `dev` | 75,9 % | 77,2 % | 77,2 % | **78,4 %** | 74,7 % |
| `test` sellado | 61,7 % | **65,4 %** | 65,4 % | 63,6 % | 57,0 % |
| Paráfrasis (n = 27) | 22,2 % (6) | **25,9 %** (7) | 25,9 % | 22,2 % | 14,8 % |
| Techo agente top-3 | **79,6 %** | 78,8 % | 78,8 % | 78,8 % | 78,4 % |
| Tasa de no-engaño | **90,1 %** | 89,9 % | 89,9 % | 89,6 % | 90,4 % |
| Erróneas / trampas contestadas | 26 / 8 | 25 / 10 | 25 / 10 | 26 / 10 | 25 / 8 |
| Trampas de retirada (abstención) | **64 %** | 59 % | 59 % | 62 % | 63 % |
| Tokens por acierto | 102,8 | **95,7** | 95,7 | 95,9 | 110,2 |
| Latencia p50 / p95 (ms) | **603 / 1.410** | 1.472 / 2.578 | 1.458 / 2.568 | 938 / 1.998 | 1.083 / 1.965 |
| RAM pico del proceso (MB) | **1.480** | 2.008 | 2.871 | 2.606 | 1.479 |
| Descarga del reranker (MB) | **341** | 629 | 1.258 | 970 (los dos) | 341 |
| McNemar frente a INT8 (+ / -, p) | - | +11 / -7, 0,48 | +11 / -7, 0,48 | +10 / -6, 0,45 | +5 / -12, 0,14 |
| McNemar `dev` / `test` | - | +6/-5, 1,0 / +5/-2, 0,45 | igual que FP16 | +6/-3, 0,51 / +4/-3, 1,0 | +4/-5, 1,0 / +1/-7, 0,07 |
| Respuestas distintas entre tandas | 9 / 345 | **0** | **0** | (no medido) | 6 / 345 |

- **Híbrido con FP16 sobre los 5 mejores:** los mismos aciertos que con 3 y más lento, p50 1.140 ms.
- **Con 8 candidatos en vez de 15** (tanda 1), todo empeora:
  - INT8: -20 netos, `p = 0,0003`.
  - FP16 y FP32: -9 netos, `p = 0,14`.
  - El no-engaño sube porque se abstiene más.
  - Reducir el pool no sirve para pagar el coste de FP.

## Estabilidad entre CPUs

En los runners de GitHub, la diferencia real no es Intel contra AMD. Es tener VNNI o no tenerlo: el AMD EPYC 7763
solo tiene AVX2, y los EPYC 9V74 y 9V45 y los Xeon tienen AVX-512 VNNI. Diferencia absoluta de logit del mismo
candidato en la misma pregunta entre las dos tandas:

| Variante | Misma clase de CPU | VNNI frente a sin VNNI (media / p95 / máx.) |
|---|---|---|
| INT8 | 0 al bit sin VNNI; algún caso aislado entre CPUs VNNI distintas (máx. 1,74) | 0,045 / 0,19 / 1,20 |
| UINT8 | igual que INT8 | 0,041 / 0,17 / 1,24 |
| FP16 / FP32 | 0 | 0,002 / 0,00 / 2,13 |

- **De dónde sale la diferencia en FP32.** Las 22 notas de FP32 que cambian entre tandas puntúan otro texto: el
  bi-encoder, que sigue en INT8, eligió otro trozo de la nota. Con el mismo texto, FP32 da la misma nota al bit en
  cualquier CPU. En INT8, 500 de 521 diferencias son con el mismo texto.
- **Error de cuantización.** Diferencia de INT8 frente a FP32 en la misma máquina: media 0,22, p95 0,71, máximo
  2,07. El sesgo medio es -0,02, así que no hay desplazamiento y los umbrales siguen valiendo. Es cuatro veces mayor
  que la deriva de INT8 entre CPUs, pero no tiene dirección.
- **FP16 frente a FP32:** diferencia media de 0,0008, con los mismos aciertos y la misma latencia. En CPU, FP16 no es
  más rápido que FP32: solo ahorra descarga y unos 860 MB de RAM.

## Umbrales recalibrados para FP16 (simulación sin modelos con `simular_umbrales`, solo `dev`)

El criterio se fijó antes de mirar: el máximo de aciertos en `dev` sin superar las erróneas y trampas que tiene hoy
INT8 en `dev`, que son 16.

- FP16 con los umbrales actuales ya pasa de ese tope: 19.
- Con el tope, FP16 baja a 120 aciertos en `dev` con umbrales `1,4 / 0,02 / 0,7`. En `test` queda en 69 frente a 70.
- La recalibración no aporta nada. Maximizar solo aciertos sube las trampas a 6 en `test`, lo que es sobreajuste.

## Qué cambiaría la decisión

- **Si se pudiera usar GPU, o si la latencia dejara de importar:** el coste en tiempo de FP16 desaparece y la ganancia
  en reproducibilidad, más los +4 no significativos, bastaría para usar FP16, que pesa la mitad que FP32 con el mismo
  resultado.
- **Para confirmar o descartar los +4 con significación:** con la misma proporción de 11 a 7, `p` no baja de 0,05
  hasta unos 90 pares discordantes. Eso son unas 5 veces más preguntas en el duro: unas 1.700 en vez de 345.

## Reproducir

```bash
gh workflow run benchmark-turbo.yml -R trading-optimizer-lab-org/certeza-bench --ref bench/p3-fp16 \
  -f variantes_rer="fp16,fp32,uint8,int8+fp16x3"
python turbo_bench.py variantes partes --json variantes.json --guardar-trazas vtrazas
```
