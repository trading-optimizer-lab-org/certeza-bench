# Lanzamiento de certeza 0.2.0

Estado: preparado en el repositorio, **sin publicar**. Ningún botón de esta lista se ha pulsado. El proceso
completo, con los comandos, está en `docs/publicar.md`; aquí solo va la lista de comprobación de esta versión.

## Qué trae

Resumen en `CHANGELOG.md`: `certeza conectar` (11 clientes MCP), `certeza doctor --arreglar`, `certeza demo`,
`certeza ver`, `certeza relevo`, perfiles sectoriales en `montar` y la distribución por PyPI/uvx, `.mcpb`,
MCP Registry y plugin de Claude Code. La recuperación no cambia: el A/B pareado del banco da las mismas
respuestas que la 0.1.0 en las 345 preguntas.

## Ya hecho y comprobado en local

- Versión 0.2.0 en los 11 puntos: `python herramientas/subir_version.py --check` acaba con código 0.
- Motor regenerado: `python ensamblar_mem.py --check` acaba con código 0.
- Fijaciones `certeza==0.2.0` en `distribucion/mcpb/manifest.json`, `distribucion/mcpb/pyproject.toml`,
  `distribucion/claude-plugin/.mcp.json` y `distribucion/registro-mcp/server.json`.
- `fileSha256` de `distribucion/registro-mcp/server.json` calculado con `python distribucion/construir.py`.
  El `.mcpb` se construye con fechas fijas, así que el mismo contenido da el mismo hash.
- Se construyen sin errores, en una carpeta temporal, el wheel de `certeza`, el wheel de `certeza-server` y
  el `.mcpb`.
- `tests` y `servidor/tests` en verde, ejecutados por separado.

## Botones manuales pendientes (en este orden)

Antes de empezar, sustituye `OWNER` por el usuario de GitHub que publica, en los archivos que indica
`docs/publicar.md` ("Antes de publicar"), y vuelve a calcular el `fileSha256` si cambia el manifiesto del
`.mcpb`.

1. [ ] PyPI, solo la primera vez: publicador de confianza en pypi.org para `certeza` y `certeza-server`
   (propietario `OWNER`, repositorio `certeza`, flujo `release.yml`, entorno `pypi`).
2. [ ] GitHub, solo la primera vez: entorno `pypi` con aprobación obligatoria y limitado a `main`.
3. [ ] GitHub Actions: "Publicar en PyPI", botón "Run workflow" sobre `main`, y aprobar el entorno `pypi`.
4. [ ] Comprobar PyPI: `uvx --from certeza==0.2.0 certeza-mcp --version`.
5. [ ] Etiqueta `v0.2.0` en GitHub y release con `dist/certeza-0.2.0.mcpb`.
6. [ ] Comprobar que `https://github.com/OWNER/certeza/releases/download/v0.2.0/certeza-0.2.0.mcpb` descarga sin
   iniciar sesión y que su SHA-256 coincide con `fileSha256`.
7. [ ] MCP Registry: `mcp-publisher validate`, `mcp-publisher login github` y `mcp-publisher publish` con
   `distribucion/registro-mcp/server.json`.
8. [ ] Plugin de Claude Code: `claude plugin validate distribucion/claude-plugin`. La publicación espera a que
   exista un marketplace; hasta entonces se instala con `--plugin-dir`.

## Riesgos conocidos

- PyPI no deja reutilizar un número de versión: si algo sale mal tras el paso 3, se publica 0.2.1.
- Los hooks del plugin llaman a `python`; en un equipo sin `python` en el PATH no arrancan.
- `certeza conectar` no toca archivos con comentarios (JSONC). En los clientes que guardan la configuración
  así (por ejemplo, los ajustes de Zed), imprime el fragmento para pegarlo a mano.
