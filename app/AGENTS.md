# certeza-app

App de escritorio de certeza: la capa de confianza sobre `memoria/`. Su valor es verificar, revisar y demostrar
privacidad: bandeja de revisión, respuestas con recibo (FIRME, `[VERIFICA]` o "no consta"), línea temporal de
decisiones con procedencia y privacidad comprobable. Editar notas es secundario.

## Lo que certeza-app NUNCA debe ser
- **Nada de bloques tipo Notion**, bases de datos, lienzo ni grafo decorativo.
- **Nada de plugins** ni sistema de extensiones.
- **Nada de formato propio**: las notas son Markdown y `decisiones.jsonl`, los mismos archivos que leen Obsidian,
  VS Code, Git y los agentes.
- **Nada de editor WYSIWYG que reformatee el Markdown**: el editor trabaja sobre el texto fuente y abrir y guardar
  sin cambios deja los mismos bytes (saltos de línea, BOM y todo lo demás).
- **Nada de chat con un modelo propio**: la app no lleva modelo de lenguaje. Lo que necesite IA va por la IA que
  el usuario ya tiene conectada o por una clave de API opcional, nunca en `air-gapped`.

Toda función nueva debe servir para verificar, revisar o demostrar privacidad. Si solo sirve para editar mejor,
no entra.

## Reglas
- `app/` es un paquete hermano, como `servidor/` y `puerta/`: no entra en el wheel base y no toca archivos del
  núcleo.
- **Sin puertos en escritorio.** La interfaz habla con `python -I -m certeza_app.rpc --carpeta <proyecto>` por
  stdin/stdout (JSON-RPC 2.0, una línea JSON UTF-8 por mensaje). En modo equipo la misma interfaz usa
  `certeza-server` por HTTP.
- **Contrato único:** `contrato/app-rpc.schema.json`. De él salen los tipos TypeScript
  (`contrato/generar_tipos.py`) y la tabla `contrato/equivalencias-servidor.md`. Un método nuevo se añade primero
  al esquema y a la tabla, y luego a `certeza_app/metodos/`.
- **Lista cerrada de métodos:** solo existe lo que está en `certeza_app/metodos/__init__.py` (`METODOS`).
  `sistema.info` la anuncia y la interfaz oculta lo que el motor no tiene. Ninguna pantalla con datos falsos.
- **Rutas:** toda ruta que llega de la interfaz es relativa a `memoria/` y pasa por `certeza_app/rutas.py`.
- **Escritura:** una sola autoridad, el proceso Python. Escritura condicionada al sha256 base, atómica y sin
  reformatear.
- **Registros:** stderr solo lleva códigos. Nunca texto de notas, consultas, rutas de notas ni secretos.
- Python 3.10 o superior y solo biblioteca estándar mientras no se llame al motor. Pruebas:
  `python -m pytest -q app/tests`.
