# Invariantes del producto (contrato congelado)

Congelado en la oleada 0 del plan maestro (2026-12-11). Ningún lote puede romper estas reglas. Cada una tiene su prueba en `tests/test_invariantes_producto.py`, salvo donde se indica otra.

## Invariantes

| # | Invariante | Dónde se comprueba |
|---:|---|---|
| 1 | `dependencies == []` en `pyproject.toml` | `test_invariantes_producto` |
| 2 | Ninguna importación de terceros a nivel de módulo en el núcleo | `test_invariantes_producto` |
| 3 | Compatible con Python 3.10: nada de `tomllib` ni sintaxis de 3.11 o posterior | `test_invariantes_producto` y la matriz de CI |
| 4 | `plantilla/seccion-memoria.md` ocupa como mucho 2.483 B normalizado a LF y nadie lo edita | `test_invariantes_producto` |
| 5 | `plantilla/mem.py` y `memoria/_mem_motor.py` van en LF y solo los regenera `ensamblar_mem.py` | `test_modularidad` y `ensamblar_mem.py --check` |
| 6 | `plantilla/.gitattributes` coincide con `GITATTRIBUTES_REQUERIDO` | `test_invariantes_producto` |
| 7 | El catálogo MCP no supera la base medida en P0b multiplicada por 1,35 | `test_invariantes_producto` |
| 8 | Ningún paquete hermano entra en el wheel base | `test_invariantes_producto` |
| 9 | El ensamblador rechaza nombres repetidos de nivel superior entre módulos de `motor/` | `test_modularidad` y `test_andamiaje_motor` |

## Reglas del motor

- `motor/` se ensambla en un solo archivo. Un nombre de nivel superior repetido entre dos módulos (función, clase, asignación o import) rompe el ensamblado. Los duplicados a propósito van en `DUPLICADOS_PERMITIDOS` de `ensamblar_mem.py`, con su motivo. Hoy no hay ninguno.
- Los módulos reservados (`procedencia`, `privacidad`, `politica`, `temporal`, `capas`, `recibo` y `candados`) usan su prefijo reservado en todo nombre de nivel superior. Cada módulo dice el suyo en su cabecera.
- **Ningún lote toca `motor/cli.py` después de la O2.** Los subcomandos y opciones nuevos se registran en `_EXTENSIONES_CLI` y los avisos de arranque en `_AL_ARRANCAR`, los dos en `motor/_cabecera.py`:
  - `_EXTENSIONES_CLI.append(registrar)`, con `registrar(sub, parsers)`. `sub.add_parser(...)` añade un subcomando y `parsers["ask"].add_argument(...)` añade una opción. Devuelve `None` o `{subcomando: manejador}`.
  - `manejador(root, args)` devuelve `True` si atendió la orden. Con `False` sigue el siguiente y, al final, el de serie. Los hooks y `_semantic-worker` no pasan por los manejadores.
  - `_AL_ARRANCAR.append(f)`, con `f(root) -> list[str]`: avisos que se añaden al final de `arranque` y del hook `session-start`. Si una falla, su aviso lo dice y el arranque sigue.
  - Con los dos registros vacíos, la salida y la ayuda son las de siempre.

## Versiones que se mueven juntas

Lo hace `herramientas/subir_version.py` y una prueba exige que coincidan.

| # | Punto |
|---:|---|
| 1 | `pyproject.toml` `version` |
| 2 | `motor/_version.py` `VERSION` |
| 3 | `motor/_cabecera.py` `MOTOR_VERSION` |
| 4 | `mcp_tools.py` `VERSION` |
| 5 | `mcp_server.py` `SERVER_INFO["version"]` |
| 6 | `plantilla/mem.py` (regenerado) |
| 7 | `memoria/_mem_motor.py` (regenerado) |
| 8 | `servidor/pyproject.toml`: `version`, `certeza==` en `dependencies` y `certeza[semantic]==` en el extra `semantic` |
| 9 | `distribucion/mcpb/manifest.json` |
| 10 | `distribucion/registro-mcp/server.json` |
| 11 | `distribucion/claude-plugin/.claude-plugin/plugin.json` |

Los puntos 9 a 11 los añade al guion el lote que crea esos archivos (L13).
