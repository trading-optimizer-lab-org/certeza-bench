# Clientes MCP que conecta `certeza conectar`

`certeza conectar --cliente <nombre>` (o `--todos`) añade el servidor MCP `certeza` a la configuración del cliente.
Fuentes consultadas el 2026-12-11.

- **Vista previa por defecto:** enseña el cambio exacto (diff) y no escribe nada.
- **`--aplicar` (o `--apply`):** guarda antes un respaldo en `~/.certeza/respaldos/conectar/<id>/` y escribe de forma atómica: archivo temporal en la misma carpeta y `os.replace`. Si el archivo cambia entre la lectura y la escritura, no lo toca.
- **`--restaurar <id>`:** devuelve los bytes de antes, o borra el archivo si lo creó `conectar`. No restaura si el archivo cambió después de conectar.
- **Idempotente:** si la entrada `certeza` ya es igual, no escribe ni un byte ni crea otro respaldo.
- **Nunca escribe a ciegas:** solo imprime el fragmento para pegarlo a mano en estos casos:
  - el cliente no tiene ruta oficial para ese alcance;
  - no parece instalado, porque falta su carpeta;
  - el JSON lleva comentarios (`//`, `/* */`), está roto o la clave no es un objeto;
  - el archivo es de solo lectura;
  - en Codex, las marcas del bloque están rotas.
- **Alcance:** con `--alcance usuario` vale para todos tus proyectos y con `--alcance proyecto` solo para esta carpeta. Si no se indica, se usa el de la columna "Por defecto".
- La entrada siempre lanza el intérprete actual con `certeza.py mcp --carpeta <proyecto> --read-only`. Con `--write`, el cliente puede añadir decisiones.

| Cliente (`--cliente`) | Por defecto | Usuario: Windows | Usuario: macOS | Usuario: Linux | Proyecto | Clave |
|---|---|---|---|---|---|---|
| Claude Code (`claude-code`) | proyecto | solo fragmento | solo fragmento | solo fragmento | `.mcp.json` | `mcpServers` (`type: stdio`) |
| Claude Desktop (`claude-desktop`) | usuario | ver abajo (clásico y MSIX) | `~/Library/Application Support/Claude/claude_desktop_config.json` | `~/.config/Claude/claude_desktop_config.json` | no | `mcpServers` |
| Codex (`codex`) | usuario | `%USERPROFILE%\.codex\config.toml` | `~/.codex/config.toml` | `~/.codex/config.toml` | `.codex/config.toml` | `[mcp_servers.certeza]` |
| Cursor (`cursor`) | usuario | `%USERPROFILE%\.cursor\mcp.json` | `~/.cursor/mcp.json` | `~/.cursor/mcp.json` | `.cursor/mcp.json` | `mcpServers` (`type: stdio`) |
| Windsurf (`windsurf`) | usuario | `%APPDATA%\devin\mcp_config.json` o `%USERPROFILE%\.codeium\windsurf\mcp_config.json` | `~/.config/devin/mcp_config.json` o `~/.codeium/windsurf/mcp_config.json` | igual que macOS | no | `mcpServers` |
| VS Code / Copilot (`vscode`, alias `copilot`) | usuario | `%USERPROFILE%\.copilot\mcp-config.json` | `~/.copilot/mcp-config.json` | `~/.copilot/mcp-config.json` | solo fragmento | `mcpServers` (`type: stdio`, `tools: ["*"]`) |
| Cline (`cline`) | usuario | `%USERPROFILE%\.cline\data\settings\cline_mcp_settings.json` | `~/.cline/data/settings/cline_mcp_settings.json` | igual que macOS | no | `mcpServers` |
| Roo Code (`roo`) | proyecto | solo fragmento | solo fragmento | solo fragmento | `.roo/mcp.json` | `mcpServers` |
| Continue (`continue`) | usuario | `%USERPROFILE%\.continue\mcpServers\certeza.json` | `~/.continue/mcpServers/certeza.json` | igual que macOS | `.continue/mcpServers/certeza.json` | `mcpServers` |
| Zed (`zed`) | usuario | `%APPDATA%\Zed\settings.json` | `~/.config/zed/settings.json` | `$XDG_CONFIG_HOME/zed/settings.json` o `~/.config/zed/settings.json` | no | `context_servers` |
| Antigravity / Gemini CLI (`antigravity`, alias `gemini`) | usuario | `%USERPROFILE%\.gemini\config\mcp_config.json` | `~/.gemini/config/mcp_config.json` | igual que macOS | `.agents/mcp_config.json` | `mcpServers` |

Las variables de entorno que cambian la ruta se respetan:

- `CODEX_HOME` en Codex;
- `COPILOT_HOME` en VS Code / Copilot;
- `CLINE_MCP_SETTINGS_PATH` y `CLINE_DATA_DIR` en Cline;
- `XDG_CONFIG_HOME` en Linux.

Si hay varios archivos candidatos y existe más de uno, se usa el primero de la tabla y se avisa de los demás. Si no existe ninguno, el archivo se crea en el primero cuya carpeta del cliente exista. Si no existe ninguna, solo se imprime el fragmento.

## Claude Code

- **Proyecto:** `.mcp.json` en la raíz del proyecto, con la clave `mcpServers` y `"type": "stdio"`. Claude Code pide aprobación antes de usar servidores de `.mcp.json`.
- **Usuario y local:** van en `~/.claude.json`, un archivo de estado que Claude Code reescribe mientras funciona. `conectar` no lo edita: imprime el fragmento, que puedes añadir con `claude mcp add-json certeza '<json>' --scope user`.
- **Fuentes:**
  - https://code.claude.com/docs/en/mcp (sección "MCP installation scopes")
  - https://code.claude.com/docs/en/mcp-quickstart (sección "Find your configuration on disk")

## Claude Desktop

- **macOS:** `~/Library/Application Support/Claude/claude_desktop_config.json`.
- **Windows:** `%APPDATA%\Claude\claude_desktop_config.json`.
- **Linux:** `~/.config/Claude/claude_desktop_config.json`.
- **Clave:** `mcpServers`.
- **Fuente:** https://modelcontextprotocol.io/docs/2026-07-28/develop/connect-local-servers

**Windows con instalación MSIX (Microsoft Store o instalador oficial empaquetado):** la app virtualiza `%APPDATA%`. Lee `%LOCALAPPDATA%\Packages\Claude_<id>\LocalCache\Roaming\Claude\claude_desktop_config.json`, por ejemplo con `Claude_pzs8sxrjxfjjc`. El botón "Edit Config" abre en cambio el archivo clásico.

En builds recientes se ha visto también `%LOCALAPPDATA%\Claude-Data\<paquete>\claude_desktop_config.json`. Esto sale de informes de usuarios, no de la documentación oficial:

- https://github.com/anthropics/claude-code/issues/25579
- https://github.com/anthropics/claude-code/issues/26073

`conectar` busca en este orden:

1. `Packages\Claude_*\LocalCache\Roaming\Claude\`
2. `Claude-Data\*\`
3. `%APPDATA%\Claude\`

Usa el primer archivo que exista. Si existen el MSIX y el clásico, prefiere el MSIX y avisa del otro. Si no existe ninguno, crea el archivo en la primera de esas carpetas que exista. Si no hay ninguna, solo imprime el fragmento. Abre Claude Desktop una vez para que cree su carpeta.

## Codex

- **Ruta:** `$CODEX_HOME/config.toml`. `CODEX_HOME` vale `~/.codex` si no se define.
- **Proyecto:** `.codex/config.toml`, solo en proyectos de confianza.
- **Tabla:** `[mcp_servers.<nombre>]` con `command` y `args`.
- **Fuentes:**
  - https://learn.chatgpt.com/docs/extend/mcp
  - https://github.com/openai/codex/blob/88abbf58cec9843a7cebe250d71146314ebbcf1a/docs/config.md (sección `mcp_servers`)

`conectar` escribe un bloque entre `# certeza:mcp-inicio` y `# certeza:mcp-fin` sin usar `tomllib`, que no existe en Python 3.10.

- Si las marcas ya están, sustituye solo ese bloque.
- Si no están, lo añade al final.
- Rechaza el archivo si las marcas están rotas o si ya hay una tabla `[mcp_servers.certeza]` fuera del bloque.
- Con Python 3.11 o superior, valida con `tomllib` el TOML de antes y el de después antes de reemplazar.

## Cursor

- **Global:** `~/.cursor/mcp.json`.
- **Proyecto:** `.cursor/mcp.json`.
- **Clave:** `mcpServers`, con `"type": "stdio"` en servidores locales.
- **Fuente:** https://cursor.com/docs/mcp (apartado de ubicaciones de la configuración)

## Windsurf

- **Ruta de docs.windsurf.com:** `~/.codeium/windsurf/mcp_config.json`, con la clave `mcpServers`.
- **Ruta de la documentación más reciente:** el botón "Open MCP config file" de Cascade abre `~/.config/devin/mcp_config.json`, o `%AppData%/devin/mcp_config.json` en Windows. La de `~/.codeium/windsurf/` queda para el descubrimiento del editor.
- `conectar` prefiere el archivo de `devin` si existe y avisa si existen los dos.
- **Fuentes:**
  - https://docs.windsurf.com/windsurf/cascade/mcp (sección `mcp_config.json`)
  - https://docs.devin.ai/windsurf/plugins/cascade/mcp

## VS Code / GitHub Copilot

- **Ruta para el arnés Copilot:** `$COPILOT_HOME/mcp-config.json`. Si `COPILOT_HOME` no está definido, `~/.copilot/mcp-config.json`.
- **Formato portable:** `mcpServers` con `"type": "stdio"` y `"tools": ["*"]`.
- **Formato antiguo:** `.vscode/mcp.json` y el `mcp.json` del perfil usan la clave `servers`. Pertenecen al arnés Local, que se retira en febrero de 2027. `conectar` no los toca.
- **Proyecto:** el `.mcp.json` de la raíz es experimental y es el mismo archivo que usa Claude Code, así que para VS Code solo se imprime el fragmento.
- **Fuente:** https://code.visualstudio.com/docs/agents/reference/mcp-configuration

## Cline

- **Ruta:** `~/.cline/data/settings/cline_mcp_settings.json`, con la clave `mcpServers`. Vale para la extensión, el CLI y el SDK.
- Se puede cambiar con `CLINE_MCP_SETTINGS_PATH`. Según el código citado en la incidencia, también con `CLINE_DATA_DIR`.
- **Fuentes:**
  - https://docs.cline.bot/mcp/mcp-overview
  - https://docs.cline.bot/getting-started/config
  - https://github.com/cline/cline/issues/11671

## Roo Code

- **Proyecto:** `.roo/mcp.json`, con la clave `mcpServers`.
- **Global:** `mcp_settings.json`, que la documentación solo describe como "accesible desde los ajustes de VS Code", sin ruta. Por eso en alcance usuario solo se imprime el fragmento.
- **Fuente:** https://roocodeinc.github.io/Roo-Code/features/mcp/using-mcp-in-roo/

## Continue

- **Carpeta:** Continue carga archivos JSON con formato `mcpServers`, al estilo de Claude Desktop o Cursor, desde la carpeta `.continue/mcpServers/` del proyecto o de `~/.continue/`.
- `conectar` usa un archivo propio, `certeza.json`.
- **Fuentes:**
  - https://docs.continue.dev/customize/deep-dives/mcp (sección "Using JSON MCP Format from Claude, Cursor, Cline, etc")
  - https://github.com/continuedev/continue/pull/7956 (archivos en la carpeta del proyecto o global)

## Zed

- **Ajustes de usuario:**
  - macOS: `~/.config/zed/settings.json`
  - Linux: `$XDG_CONFIG_HOME/zed/settings.json` o `~/.config/zed/settings.json`
  - Windows: `%APPDATA%\Zed\settings.json`
- **Clave:** `context_servers`, con `command`, `args` y `env`.
- **Comentarios:** el archivo admite comentarios `//`. Si los tiene, `conectar` no lo toca y solo imprime el fragmento.
- **Proyecto:** no hay confirmación oficial de que `context_servers` funcione en `.zed/settings.json`, así que no se escribe ahí.
- **Fuentes:**
  - https://zed.dev/docs/ai/mcp (sección "As Custom Servers")
  - https://github.com/zed-industries/zed/blob/main/docs/src/configuring-zed.md (sección "Settings Files")

## Antigravity / Gemini CLI

- **Global:** `~/.gemini/config/mcp_config.json`, compartido por Antigravity App, IDE y CLI.
- **Proyecto:** `.agents/mcp_config.json`.
- **Clave:** `mcpServers`.
- **Gemini CLI antiguo:** declaraba los servidores dentro de `~/.gemini/settings.json`. La guía de migración los lleva a `mcp_config.json`, y `conectar` solo escribe ahí.
- **Fuentes:**
  - https://antigravity.google/docs/mcp/
  - https://antigravity.google/docs/cli/gcli-migration/
