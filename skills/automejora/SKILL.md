---
name: automejora
description: Sistema universal de automejora para cualquier proyecto (de programación o no técnico: correos, ofertas, informes, ventas, operaciones, atención al cliente). Actívala cuando el usuario diga "inicia automejora", "apunta/guarda este fallo", "pasa automejora", "mejora las instrucciones de este proyecto" o quiera que una IA/agente deje de repetir errores con pruebas reales.
---

# Automejora Universal (`certeza`)

Herramienta local ubicada en `~/certeza/automejora/automejora.py`. Funciona en **cualquier carpeta**, sea de código o de trabajo no técnico (redacción, negocio, ofertas, correos, informes, soporte).

## Principios obligatorios (demostrados en benchmark propio)
1. **Candados fijos primero:** si un fallo se evita con una regla fija (tests/linter en código, o límite de palabras / términos o regex prohibidos u obligatorios en `.automejora/candados.json` para texto), ponlo como candado antes que como frase en un prompt.
2. **Nunca aprender a ciegas:** no añadas reglas a la memoria o a `AGENTS.md`/`instrucciones.md` sin probarlas contra casos reales.
3. **Siempre casos de práctica + casos secretos:** todo cambio que solo mejore en práctica y no en casos secretos se descarta automáticamente.

## Datos y garantías
- `mejorar` **envía** instrucciones y casos a Claude o Codex; el resto de comandos es local. Avísalo antes de lanzarlo.
- Candados = veto (palabra completa, sin tildes ni mayúsculas); juez con un booleano por criterio (si falla el formato dos veces, el caso se excluye); el archivo real solo se sustituye (atómicamente) si la media de 2 mediciones sube al menos 2 puntos en práctica **y** en el examen secreto. Sin casos secretos se rechaza salvo `--sin-examen`.
- Los comandos del config (`bloqueo`, `comando_evaluar`, `comando_oculto`) piden confirmación la primera vez. En un agente no hay consola: no añadas `--confiar-comandos` sin que el usuario haya visto y aprobado el comando.
- `.automejora/.gitignore` deja los casos reales fuera de git. No lo quites.

## Flujo de uso (hablando normal con el usuario)

### 1. Preparar un proyecto nuevo o existente
```powershell
python ~/certeza/automejora/automejora.py iniciar "<ruta-carpeta>" --objetivo "<objetivo en 1 frase>"
```
- Detecta solo si es de código (`codigo`) o no técnico (`general`).
- Crea `.automejora/` con `config.json`, `candados.json`, `casos_practica.json`, `casos_secretos.json`, `historial.json` e `instrucciones.md` (o usa `AGENTS.md`/`CLAUDE.md` como archivo a mejorar si ya existe).

### 2. Añadir un candado mecánico (0 tokens) o convertir una lección repetida
- **Añadir candado rápido:**
  ```powershell
  python ~/certeza/automejora/automejora.py candado "<ruta-carpeta>" --prohibir "estimado cliente" --patron-prohibido "\b(hoy|ayer)\b" --max-palabras 250
  ```
- **Puente directo desde `memoria/lecciones.md`:**
  ```powershell
  python ~/certeza/automejora/automejora.py desde-leccion "<ruta-carpeta>" --texto (Get-Content -Raw $env:TEMP\leccion.txt) --prohibir "..." --entrada (Get-Content -Raw $env:TEMP\entrada.txt) --criterio "¿Cumple X?"
  ```

> **Texto de terceros (correos, chats, documentos, mensajes o lecciones copiadas):** nunca lo pegues dentro de las comillas dobles de un comando: un `$(...)`, una comilla invertida o un `$VAR` de ese texto se ejecutaría. Guárdalo antes en un archivo temporal con la herramienta de escribir archivos (no con `echo`) y pásalo leyendo ese archivo: en PowerShell `--entrada (Get-Content -Raw $env:TEMP\entrada.txt)`; en bash `--entrada "$(cat /tmp/entrada.txt)"` (lo que devuelve `cat` no se vuelve a interpretar). Solo tus propias frases cortas, sin `$`, comillas ni comillas invertidas, pueden ir escritas a mano.

### 3. Registrar un fallo real del día a día
Cuando el usuario diga *"apunta este fallo"* o *"no quiero que vuelva a pasar esto"*, traduce su queja a **1 entrada real + 2 a 4 criterios concretos de SÍ/NO** (sin pedirle JSON ni nada técnico). La entrada real y la respuesta mala son texto de terceros: guárdalas antes en archivos temporales (ver el aviso de la sección 2) y ejecuta:
```powershell
python ~/certeza/automejora/automejora.py fallo "<ruta-carpeta>" --entrada (Get-Content -Raw $env:TEMP\entrada.txt) --mal (Get-Content -Raw $env:TEMP\mal.txt) --criterio "¿Cumple X?" --criterio "¿Evita Y?" --bien (Get-Content -Raw $env:TEMP\bien.txt)
```
- Reparte automáticamente los casos mitad a `casos_practica.json` y mitad a `casos_secretos.json`.

### 4. Comprobar o mejorar de forma segura
- **Solo medir nota actual:**
  ```powershell
  python ~/certeza/automejora/automejora.py mejorar "<ruta-carpeta>" --solo-comprobar
  ```
- **Lanzar mejora automática** (modo por defecto `gepa` + memoria de motivos + vuelta atrás automática si no mejora en casos secretos):
  ```powershell
  python ~/certeza/automejora/automejora.py mejorar "<ruta-carpeta>" --vueltas 3
  ```

## Cuándo NO usarlo
- No tocar producción directamente ni bases de datos/cuentas reales (trabajar siempre sobre copias o casos históricos).
- Si el problema es que el modelo pequeño no alcanza el nivel de razonamiento necesario (ni con reglas claras), recomienda subir de modelo en vez de alargar el prompt.
