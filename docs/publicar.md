# Publicar certeza

Este documento lista los pasos manuales para publicar una versión en PyPI, GitHub Releases, el MCP Registry y el plugin de Claude Code. El orden importa: PyPI primero (certeza-server depende de certeza), después GitHub Releases (el registro apunta al archivo .mcpb de esa release) y por último el registro MCP y el plugin.

## Antes de publicar

El repositorio usa `OWNER` como marcador en lugar del usuario de GitHub. Antes de publicar, sustitúyelo por el usuario de GitHub de la cuenta que publica, en `pyproject.toml` (los tres enlaces), `distribucion/mcpb/manifest.json`, `distribucion/registro-mcp/server.json` y `distribucion/claude-plugin/.claude-plugin/plugin.json`. El espacio de nombres del registro (`io.github.<usuario>`) debe coincidir con esa cuenta. Los comandos de este documento usan `OWNER` como marcador y no hace falta cambiarlos.

1. Sube la versión en todos los puntos con `python herramientas/subir_version.py --version X.Y.Z`. Esto cambia también los manifiestos de distribucion/ (puntos 9 a 11).
2. Cambia a mano las fijaciones `certeza==X.Y.Z` de distribucion/mcpb/manifest.json, distribucion/mcpb/pyproject.toml y distribucion/claude-plugin/.mcp.json. La versión de paquete de distribucion/registro-mcp/server.json (también en `packages`) tampoco la cambia ese script.
3. Construye el paquete: `python distribucion/construir.py --salida dist`. Imprime la ruta del .mcpb y su SHA-256. Si el hash de distribucion/registro-mcp/server.json no coincide, el script indica cuál poner.
4. Comprueba: `python herramientas/subir_version.py --check` y `python -m pytest -q tests/test_distribucion.py tests/test_release_workflow.py`. Ambos deben acabar con código 0.

## 1. PyPI (certeza y certeza-server)

Solo la primera vez:

1. En pypi.org, entra en la gestión de publicación de cada proyecto (certeza y certeza-server) y añade un publicador de confianza de GitHub Actions con estos datos: propietario `OWNER`, repositorio `certeza`, flujo de trabajo `release.yml` y entorno `pypi`. Si el proyecto no existe todavía, usa la opción de publicador pendiente.
2. En GitHub, en Settings, Environments, crea el entorno `pypi`. Activa "Required reviewers" para que cada publicación pida aprobación, y limita los despliegues a la rama `main`.

Cada vez que se publique:

1. Haz commit y sube `main` con los cambios de versión.
2. En GitHub, en Actions, abre "Publicar en PyPI" y pulsa "Run workflow" sobre `main`.
3. Aprueba el entorno `pypi` cuando GitHub lo pida. El flujo publica certeza y después certeza-server.
4. Comprueba: `uvx --from certeza==X.Y.Z certeza-mcp --version`.

PyPI no admite reutilizar un número de versión. Si algo sale mal, se sube X.Y.Z+1.

## 2. GitHub Releases

1. Crea la etiqueta: `git tag vX.Y.Z` y súbela con `git push origin vX.Y.Z`.
2. Crea la release con el .mcpb: `gh release create vX.Y.Z dist/certeza-X.Y.Z.mcpb --title "certeza X.Y.Z" --notes-file NOTAS.md`.
3. Comprueba que la URL `https://github.com/OWNER/certeza/releases/download/vX.Y.Z/certeza-X.Y.Z.mcpb` descarga el archivo sin iniciar sesión.

## 3. MCP Registry

1. Instala `mcp-publisher`, con `brew install mcp-publisher` o el binario de https://github.com/modelcontextprotocol/registry/releases.
2. Edita distribucion/registro-mcp/server.json: `version`, `packages[0].version`, el `identifier` (URL del paso 2) y el `fileSha256` (hash del paso 3 de "Antes de publicar").
3. Valida: `mcp-publisher validate distribucion/registro-mcp/server.json`.
4. Inicia sesión: `mcp-publisher login github`. Se abre el flujo de GitHub para el espacio de nombres `io.github.OWNER`.
5. Publica: `mcp-publisher publish distribucion/registro-mcp/server.json`.
6. Comprueba: `curl "https://registry.modelcontextprotocol.io/v0.1/servers?search=io.github.OWNER/certeza"`.

Antes del paso 5, revisa en la guía del registro qué verifica para paquetes de tipo mcpb. Esa comprobación no está confirmada en este repositorio.

## 4. Plugin de Claude Code

1. Valida la carpeta del plugin: `claude plugin validate distribucion/claude-plugin`.
2. Prueba en local: `claude --plugin-dir distribucion/claude-plugin`.
3. Publicación pendiente. El plugin necesita un marketplace (un repositorio con `.claude-plugin/marketplace.json`) que todavía no existe. Hasta que exista, el plugin solo se instala con `--plugin-dir`.

Notas del plugin:

- Los hooks llaman a `python`. En un equipo donde `python` no está en el PATH, no arrancan.
- Para desactivar los hooks del plugin en un equipo, define `CERTEZA_PLUGIN_HOOKS=0`.
- Si el proyecto ya tiene hooks de certeza (`certeza montar`), el plugin no los dispara por segunda vez.

## Lo que este proceso no hace

El workflow de PyPI no crea la release de GitHub, no publica en el MCP Registry y no publica el plugin. Esos tres pasos son los de las secciones 2, 3 y 4.
