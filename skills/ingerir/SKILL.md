---
name: ingerir
description: Ingiere chats y sesiones en la memoria de un proyecto con certeza (WhatsApp .txt/.zip, correo .eml/.mbox, sesiones de Claude Code y Codex, notas con "Autor:") y auto-hidrata la memoria con `certeza consolidar`. Úsala cuando el usuario diga "ingiere este chat", "mete este WhatsApp/correo en la memoria", "hidrata la memoria", "consolida las sesiones" o "repasa las notas [REVISAR]".
---

# Ingerir chats y consolidar la memoria (`certeza`)

La ingesta separa **decidir** de **escribir**:
- `certeza` lee, limpia y trocea (determinista). Ningún modelo ve el texto sin limpiar.
- Tú (y tus subagentes) solo extraéis hechos de lotes ya limpios, en un JSON cerrado.
- `certeza ingerir aplicar` valida, descarta lo inventado, decide la vigencia por fecha y escribe. Repetirlo no cambia nada, y `deshacer` revierte un lote entero.

Política fija de datos: contraseñas, tokens, claves, PIN y tarjetas se tapan siempre (también dichos en frase: "la contraseña es…", "el pin de la alarma es…"). DNI/NIE e IBAN se tapan salvo `--conservar-pii`. Teléfonos y correos se conservan salvo `--anonimizar-pii`. Nombres y cargos se conservan. Por defecto se guardan solo los hechos; `--guardar-transcripcion` guarda además la transcripción limpia en `memoria/documentos/ingesta/<fuente>/AAAA-MM.md`.

## 1. Ingerir un archivo

1. Mira qué hay sin escribir nada:
   ```powershell
   python ~/certeza/certeza.py ingerir analizar "<archivo>" --carpeta "<proyecto>"
   ```
   Da formato, mensajes, fechas, orden día/mes, datos sensibles por tipo, mensajes nuevos, lotes y tokens estimados. Si el orden día/mes sale "ambiguo", dilo al usuario antes de seguir: se fija la primera vez.
2. Prepara los lotes (solo los mensajes nuevos: un re-export de 4.000 + 300 mensajes deja 300):
   ```powershell
   python ~/certeza/certeza.py ingerir preparar "<archivo>" --carpeta "<proyecto>" [--fuente nombre] [--guardar-transcripcion] [--conservar-pii | --anonimizar-pii]
   ```
   Sin agente disponible: `--modo sin-llm` guarda solo la transcripción limpia.
3. **Extrae en paralelo.** Lanza un subagente por lote pendiente, todos en el mismo mensaje, con el modelo que manden las reglas del usuario. Cada uno recibe solo la ruta `memoria/.mem/ingesta/lotes/<lote>/entrada.json` (nunca el archivo original) y escribe `resultado.json` en esa carpeta siguiendo `instrucciones` y `esquema` de la entrada. Que devuelva solo `STATUS` y cuántos hechos escribió.
4. Aplica cada lote:
   ```powershell
   python ~/certeza/certeza.py ingerir aplicar <lote> --carpeta "<proyecto>" [--dry-run]
   ```
   Los hechos rechazados salen con su motivo y no frenan el resto. Si hay muchos del mismo tipo, corrige el `resultado.json` de ese lote y vuelve a aplicarlo (antes, `deshacer`).
5. `python ~/certeza/certeza.py ingerir estado --carpeta "<proyecto>"` resume fuentes, lotes y rechazos.

### Reglas para quien extrae (cópialas en el encargo del subagente)
- Un hecho por dato: `tema` (nota), `entidad` + `atributo` (qué cosa y qué dato), `valor`, `texto` (frase completa y autónoma), `desde` (AAAA-MM-DD), `msgs` (ids que lo dicen), `tipo` (`dato`, `decision`, `tarea`, `preferencia`).
- **Mismo tema, entidad y atributo para el mismo dato aunque cambie de valor**: certeza decide qué vale por la fecha y guarda el historial.
- Cada cifra, importe, hora o fecha del `valor` y del `texto` tiene que estar en los mensajes citados. Nada de "hoy", "ayer" ni "mañana": usa la fecha.
- "Al final no" anula un valor: repítelo con `"retirada": true` citando el mensaje que lo anula.
- Los marcadores `[CLAVE]`, `[PIN]`, `[TEL-1]`, `[IBAN-1]`… se copian tal cual. Nunca intentes reconstruir el dato.
- `preguntas`: como mucho 2 formas cortas de preguntar por el dato. Las preguntas reales del chat ya las añade certeza al `Responde a:`.
- `decision` solo para acuerdos de verdad: crean decisiones con su fecha real y se sustituyen en cadena.

## 2. Consolidar (auto-hidratación)

1. `python ~/certeza/certeza.py consolidar --carpeta "<proyecto>"` informa sin escribir: sesiones recientes de Claude Code y Codex de ese proyecto con mensajes nuevos, notas `[REVISAR]`, posibles duplicados y lotes pendientes.
2. `... consolidar --preparar` crea los lotes: uno por sesión con mensajes nuevos y uno `consolidar-NNNN` con las notas a revisar y los duplicados, citables como `nota:<archivo>`.
3. Extrae en paralelo igual que en la sección 1. En el lote `consolidar-*`, además de `hechos`, el resultado admite:
   - `"confirmar": ["nota.md"]` si la nota sigue vigente (renueva `confirmada:`);
   - `"fusionar": [{"conservar": "a.md", "sustituye": ["b.md"]}]` solo para pares listados en `duplicados`.
4. `... consolidar --aplicar <lote o json>` (o `ingerir aplicar`).

## 3. Deshacer

`python ~/certeza/certeza.py ingerir deshacer <lote> --carpeta "<proyecto>"` restaura las notas tocadas tal como estaban y anula con `status: anulada` las decisiones que creó el lote (la anterior vuelve a quedar vigente). Si alguien editó una nota a mano después, no se toca y sale como conflicto.

## 4. Disparo automático

En `memoria/.mem-config.json`: `"ingesta": {"modo": "manual" | "cierre" | "umbral" | "programado", "umbral": 5, "dias": 14, "sesiones": []}`. Por defecto `manual`. Un hook o una tarea programada llaman a `consolidar --disparo cierre|umbral|programado`, que solo prepara lotes si coincide con `modo` (con `umbral`, si hay al menos `umbral` sesiones con mensajes nuevos). La extracción y el `aplicar` siguen siendo pasos del agente.

## Notas
- Las notas generadas llevan `generada: certeza-ingerir`. Una nota escrita a mano con el mismo nombre nunca se pisa: la generada va a `<tema>-ingesta.md`.
- Lo vigente va arriba en la nota del tema; el historial, en una sección `Historial de cambios` de la misma nota con los meses en palabras.
- Todo el estado de la ingesta vive en `memoria/.mem/ingesta/` (fuera de git, de la nube y del índice). Los hechos validados, en `memoria/ingesta/hechos.jsonl`.
