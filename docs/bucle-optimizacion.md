# Bucle de optimización de `certeza` (sin regresiones)

Fecha de preparación: 2026-12-19. Herramienta: `herramientas/bucle_eval.py`. Pruebas: `tests/test_bucle_eval.py`.

## Reglas del bucle

1. **Un cambio acotado por iteración**, preferiblemente detrás de un interruptor en `motor/_cabecera.py`.
2. **Nunca tocar ni consultar `test` sellado** (`solaris`, `academia`) durante el bucle. Solo se mide una vez al cerrar la ola.
3. **Cero regresiones:** una iteración entra únicamente si `bucle_eval.py --comparar` devuelve **código 0 (`ACEPTADO`)** y mejora al menos una métrica objetivo. Si empeora cualquier métrica protegida (1 acierto perdido, 1 errónea nueva, 1 trampa contestada más, subida de RAM/CPU/latencia fuera de tolerancia o fallo de `pytest`/`ensamblar_mem`), se revierte.
4. **Actualizar línea base tras cada iteración aceptada** (`--guardar-base`) y anotar el resultado en `.benchmarks/bucle-historial.jsonl`.

## Comandos

```powershell
# 1. Solo rendimiento + uso diario base (RAM, CPU, arranque, pulso, proyecto grande ~1.000 trozos, concurrencia 4x, disco, frescura)
python herramientas/bucle_eval.py --perfil sistema --comparar .benchmarks/bucle-baseline-rapido.json

# 2. Bucle rápido por iteración (sistema + diario completo con ask-todos/indexado/search + clásicas + calibración ciega + integridad/pytest)
python herramientas/bucle_eval.py --perfil rapido --comparar .benchmarks/bucle-baseline-rapido.json --anotar-historial "iter-N: <cambio>"

# 3. Validación completa antes de consolidar (añade estabilidad RAM tras 30 consultas, Dura v2 dev + retirada + dev2 ciego, sin test sellado)
python herramientas/bucle_eval.py --perfil completo --comparar .benchmarks/bucle-baseline-completo.json --anotar-historial "cierre-N: <cambio>"

# 4. Actualizar línea base cuando una iteración es ACEPTADA y commiteada
python herramientas/bucle_eval.py --perfil rapido --guardar-base .benchmarks/bucle-baseline-rapido.json
```

## Cola priorizada de optimizaciones (de mayor ROI y menor riesgo a mayor complejidad)

1. **Caché LRU de embeddings de consulta (`embed` ≤ 8 textos) en el `_semantic-worker`:** el worker ya cachea pares del reranker (`worker_repeat` baja de 6,77 s a 0,78 s CPU), pero recalcula siempre el vector de consulta; cachearlo baja `worker_repeat_cpu_s` de 0,78 s a ~0,01 s con riesgo 0 en precisión.
2. **Carga diferida (lazy) + TTL escalonado del reranker en el worker:** no cargar el reranker si la consulta se resuelve por código/léxico y descargarlo antes que el embedder (p. ej. 60 s vs 300 s) -> baja `worker_cold_wall_ms` y `worker_ram_ws_mb` (~50 % menos RAM en reposo activo).
3. **Imports diferidos en `_mem_motor.py` (`motor/_cabecera.py`):** diferir módulos no usados en el camino corto de `ask`/`search` -> baja `cli_lex_wall_ms`, `cli_lex_cpu_ms` y `cli_lex_ram_mb`.
4. **Salto temprano del reranker cuando léxico + denso coinciden con margen muy alto** (verificando 0 pérdidas en `calibracion`, `clasicas`, `dev` y `dev2`) -> baja `worker_warm_wall_ms` y `worker_warm_cpu_s`.
5. **Calibración conformal / ajuste de abstención en trampas de borrado y `calibracion`** (`trampas_abstiene` y `retirada_abstiene`).
6. **Ajuste de `UNIDAD_ON`** (pendiente de Ola 3-4 en `docs/ola3-4-optimizador.md` §4.1: unidades de tiempo y detección de idioma por pasaje, medido en `dev2` sin mirar `test`).
7. **Paráfrasis sin palabras compartidas** (`calibracion.parafrasis_aciertos` y `dev.parafrasis_aciertos`): reformulación selectiva / expansión ligera sin subir erróneas ni trampas.
8. **Tokens por acierto (`tokens_por_acierto` y `tokens_techo`)**: compactar redundancias en micro-ventanas sin perder rescates del techo agente.
