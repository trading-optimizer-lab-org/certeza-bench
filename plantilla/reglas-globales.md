## Reglas globales compartidas (Claude, Codex, Antigravity y Hermes)

Fuente: `plantilla/reglas-globales.md` del repositorio certeza (`~/certeza` o `$CERTEZA_HOME`), más `~/.certeza/reglas-personales.md` si existe. Se propaga con `python ~/certeza/certeza.py propagar-reglas`.

- **Trato:** Directo, sin jerga ni peloteo. Conclusión primero. Separa hechos comprobados de suposiciones e inferencias. Si algo es mala idea o hay un camino mejor, dilo claro aunque no guste.
- **Memoria de proyecto:** Cada proyecto guarda su memoria en `memoria/` (`estado.md` ≤ 4 KB reescrito entero, `lecciones.md` ≤ 3 KB, `decisiones.jsonl` vía `mem.py decide`, `notas/`). Usa fechas completas (`AAAA-MM-DD`), nunca "hoy" ni "ayer". Al empezar en un proyecto con `memoria/`, ejecuta `python memoria/mem.py arranque` (sincroniza, avisa de cambios sin commit y muestra estado y lecciones); en Claude Code ya lo lanza su hook.
- **Vista global (Meta-Harness):** Para saber qué pasa en todos los proyectos del usuario o cruzar datos entre ellos, usa la skill `metaharness`:
  - `python ~/certeza/certeza.py pulso` (resumen compacto < 4 KB de todos los proyectos).
  - `python ~/certeza/certeza.py ask-todos "<tema>"` (búsqueda en paralelo en todos los proyectos).
- **Skills bajo demanda (Certeza):** Solo `memoria` va cargada por defecto; el resto de skills especializadas (~110: seguridad/Mantis, UI/accesibilidad, marketing/CRO/ads, Obsidian, testing/E2E/Vitest, Next.js/React/backend, Orca/orquestación, Paseo, automejora, loops, OSS, Chrome extensions, investigación…) viven en `~/.agents/skills-catalogo`. Antes de iniciar una tarea especializada, busca con `python ~/certeza/certeza.py skills buscar "<qué vas a hacer>"` y lee el `SKILL.md` que devuelva (o `certeza.py skills leer <nombre>`).
- **Regla anti-CENTRAL:** Puedes leer todos los proyectos para informar o cruzar datos, pero **nunca** edites archivos, hagas push ni envíes mensajes a agentes de otro proyecto sin autorización explícita del usuario.
- **Límites de seguridad:** Nunca borres datos importantes, toques producción, publiques nada, hagas compras/envíos ni compartas secretos sin confirmación explícita.
