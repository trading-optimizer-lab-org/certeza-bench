---
name: metaharness
description: Vista global y coordinacion segura de todos los proyectos del usuario usando certeza federado (pulso y ask-todos). Usala cuando el usuario pregunte que esta pasando en todos sus proyectos, quiera priorizar, buscar un dato entre varios proyectos o coordinar trabajo desde Claude Code, Codex, Antigravity u otro agente.
---

# Meta-Harness global

Capa comun de contexto transversal sobre `~/certeza` (o `$CERTEZA_HOME`) y los proyectos registrados en `~/.certeza/proyectos.json`.
Funciona igual desde **Claude Code**, **Codex**, **Antigravity** y cualquier agente que pueda ejecutar Python.

## Reglas obligatorias
1. **Lectura libre, escritura con permiso:** puedes leer el estado y buscar en todos los proyectos registrados cuando haga falta.
2. **Nunca empujes ni escribas a agentes de otros proyectos sin el si explicito del usuario** (un coordinador que lo hacia sin permiso mezclaba los chats).
3. **Nunca mezcles datos ni secretos entre proyectos:** cada proyecto conserva su propia `memoria/` aislada y cifrada en la boveda. Nunca leas `~/.certeza/nube.json` ni archivos de contraseñas.

## Comandos del Meta-Harness

### 1. Ver el estado vivo de todos los proyectos (< 4 KB, en < 1 s)
```bash
python ~/certeza/certeza.py pulso
```
- Con `--solo-activos 7` muestra solo proyectos tocados en los ultimos 7 dias.
- Con `--json` devuelve datos estructurados para filtrar o cruzar con otras herramientas.
- Siempre refleja el `estado.md` real de cada proyecto.

### 2. Buscar cualquier decision, nota o dato a traves de todos los proyectos
```bash
python ~/certeza/certeza.py ask-todos "<pregunta o tema>"
```
- Busca en paralelo en todos los proyectos registrados respetando su aislamiento.
- Devuelve solo los proyectos con respuesta real (descarta abstenciones y ruido).
- Añade `--semantico` si la pregunta usa palabras distintas a las guardadas (parafraseo).
- Añade `--proyecto <nombre>` para acotar a un subconjunto.

### 3. Consultar el contexto personal y preferencias del usuario
- Si `~/.certeza/reglas-personales.md` (ya incluido en las reglas globales) indica un proyecto de perfil personal, usa su buscador: `python <ruta-del-perfil>/memoria/mem.py ask "<tema>"`.
- Usa ese buscador antes de abrir notas enteras del perfil.

## Flujo recomendado al atender una peticion transversal
1. Ejecuta `python ~/certeza/certeza.py pulso` para tener la foto viva de todos los proyectos.
2. Si necesitas un dato concreto de algun proyecto, usa `ask-todos "<tema>"` en vez de abrir carpetas enteras.
3. Si el usuario pide actuar sobre otro proyecto concreto, confirma alcance (si no lo dio ya) y delega limpio o edita solo ese proyecto.
