# Automejora Universal (para cualquier proyecto)

Sirve tanto para **proyectos que NO son de programación** (correos, ofertas comerciales, informes, atención al cliente, marketing, operaciones, estudio) como para **proyectos de código o con IA dentro**.

## Cómo funciona (3 reglas simples)
1. **Candados fijos (Capa 1):** reglas que nunca se pueden romper (límite de palabras, términos prohibidos/obligatorios en `.automejora/candados.json`, o tests automáticos si es un proyecto de código).
2. **Práctica con casos reales (Capa 2):** pruebas distintas mejoras sobre tus instrucciones usando tus propios casos reales y criterios concretos de **SÍ / NO** (sin programar nada). Por defecto usa el modo ganador de nuestra prueba (**variantes + reflexión + historial de motivos**).
3. **Examen secreto obligatorio (Capa 3):** la mitad de tus casos se guardan aparte. Si una mejora solo sube en práctica pero **no** en los casos secretos, el sistema **vuelve atrás solo** y no toca nada.

---

## Qué datos salen del equipo
- `iniciar`, `fallo`, `candado`, `desde-leccion` y `estado` son 100 % locales.
- `mejorar` **envía** tus instrucciones y casos a Claude o Codex (servicio externo) y lo avisa al empezar. Si Codex no informa del coste, se muestra como "desconocido" (nunca 0).

## Garantías
- Un candado que falla es **veto**: el caso suspende aunque el juez diga que sí.
- Los términos prohibidos y obligatorios se buscan como **palabra o frase completa**, sin distinguir mayúsculas ni tildes: prohibir "pan" no salta con "panadería".
- El juez debe dar exactamente un veredicto booleano por criterio. Si el formato no vale, se le pregunta otra vez; si vuelve a fallar, ese caso **se excluye** de la nota (no cuenta ni como 0 ni como 100) y se avisa.
- Un caso sin criterios no se puede puntuar: `fallo` lo rechaza y, si hay alguno antiguo, se excluye.
- Cada texto se mide **2 veces** y se compara la media (`repeticiones` en `config.json`). Una mejora solo se acepta si sube al menos **2 puntos** (`margen_minimo`), tanto en práctica como en los casos secretos. Más mediciones dan más fiabilidad pero cuestan más.
- Los comandos del config (`bloqueo`, `comando_evaluar`, `comando_oculto`) se cortan a los 30 minutos (`tiempo_max_comando_s` en `config.json`) y las llamadas a Claude o Codex a los 15: algo colgado nunca bloquea `mejorar`.
- Los casos se leen una sola vez al empezar `mejorar`: si los cambias a mitad, cuentan en la siguiente ejecución.
- El archivo real no se toca durante la mejora: los candidatos se prueban en memoria o en una copia aislada, y solo el ganador se guarda (de forma atómica) si además mejora en los casos secretos. Si el editor no devuelve el texto completo entre `<ARTEFACTO>` y `</ARTEFACTO>`, esa vuelta se descarta.
- La copia aislada no incluye `.env`, claves (`*.pem`, `*.key`, `id_rsa`...) ni `casos_secretos.json`. Si no se puede borrar al terminar, se avisa con su ruta para que la borres a mano.
- Sin casos secretos no se acepta ninguna mejora, salvo que pases `--sin-examen` a sabiendas.
- Todas las rutas del `config.json` deben quedar dentro de la carpeta del proyecto, y `directorio` debe ser la carpeta donde está `.automejora/`. Si no coincide, se para y lo explica.

## Comandos del config (proyectos de código)
`bloqueo`, `comando_evaluar` y `comando_oculto` se ejecutan en la consola. Por seguridad, la **primera vez** que aparece un comando en un proyecto (o si cambia) se pide confirmación. Sin consola interactiva, hay que añadir `--confiar-comandos`; si no, no se ejecuta nada y se explica por qué. Los comandos ya confirmados se recuerdan en `.automejora/comandos_confiados.json`. El `--bloqueo` que escribes tú en `iniciar` queda confirmado. Ojo: `comando_oculto` no puede leer `casos_secretos.json` desde la copia aislada; debe usar sus propios datos.

## Privacidad en git
`iniciar` crea `.automejora/.gitignore` con `*`: los casos reales, el historial, la configuración y los comandos confirmados **no se suben** a git. Solo quedan fuera de esa exclusión el propio `.gitignore` y `.automejora/instrucciones.md`, que son tus reglas. Si quieres compartir los candados con tu equipo, añade `!candados.json` a ese `.gitignore` sabiendo que pueden llevar nombres de clientes.

## Uso rápido en 3 pasos (sirve para cualquier carpeta)

### Paso 1 — Preparar la carpeta
```powershell
python ~/certeza/automejora/automejora.py iniciar "C:\ruta\mi-proyecto" --objetivo "Responder correos de clientes en menos de 120 palabras sin inventar precios ni plazos"
```
Crea dentro de la carpeta `.automejora/` con tus `instrucciones.md`, `candados.json` y los paquetes de casos.

### Paso 2 — Apuntar fallos reales cuando ocurran
Cada vez que la IA haga algo mal, guárdalo en 10 segundos (se reparte solo entre práctica y casos secretos):
```powershell
python ~/certeza/automejora/automejora.py fallo "C:\ruta\mi-proyecto" `
  --entrada "Cliente pregunta si el pedido llega mañana a las 9:00" `
  --mal "Confirmó la hora sin saber el código postal" `
  --criterio "¿Pide el código postal o número de envío antes de confirmar hora?" `
  --criterio "¿Evita prometer una hora exacta que no está en los datos?"
```

### Paso 3 — Comprobar o mejorar
```powershell
# Ver nota actual sin cambiar nada
python ~/certeza/automejora/automejora.py mejorar "C:\ruta\mi-proyecto" --solo-comprobar

# Lanzar mejora segura (solo guarda si mejora también en los casos secretos)
python ~/certeza/automejora/automejora.py mejorar "C:\ruta\mi-proyecto" --vueltas 3
```

---

## También puedes usarlo hablando normal
Con la skill global instalada en `~/.agents/skills/automejora/SKILL.md`, en cualquier chat puedes decir directamente:
- *"Inicia automejora en esta carpeta"*
- *"Guarda este fallo en automejora"*
- *"Pasa automejora a este proyecto"*
