# Contrato entre `motor/` y `servidor/` (congelado)

Congelado en la oleada 0 del plan maestro (2026-12-11). `certeza-server` usa funciones internas del motor a través de `servidor/certeza_server/motor_ref.py` y fija `certeza==` a la versión exacta. Este documento dice qué no se puede romper.

## Símbolos que usa hoy el servidor

Comprobado en `servidor/certeza_server/` el 2026-12-11. **Cambiar la firma o el comportamiento de cualquiera exige `python -m pytest -q servidor/tests` en verde en el mismo lote.**

| Símbolo | Módulo | Uso en el servidor |
|---|---|---|
| `ask_ctx(ctx, query, limit, max_chars, alts, lista, cache)` | `motor/pasaje.py` | `trabajo.py`, con `alts=` por nombre |
| `Ctx(root, index, conn, cfg, db_key, indexar_vectores)` | `motor/busqueda.py` | contexto con conexión propia |
| `construir_decision(raw, bad, title, decision, discarded, why, paths, supersedes, responde_a, clave, head, date_iso, semilla, procedencia, confianza)` | `motor/decisiones.py` | `almacen.py`: **10 argumentos posicionales**; `head=`, `procedencia=` y `confianza=` por nombre |
| `resolve_decisions(raw)` | `motor/decisiones.py` | `almacen.py`: usa el primer elemento de la tupla (registros con `status` y `superseded_by` resueltos) |
| `procedencia_confianza(valor)` | `motor/procedencia.py` | `almacen.py`, `trabajo.py`: devuelve `cuarentena` o `verificada` |
| `ensure_schema(conn)` | `motor/indice.py` | `almacen.py` |
| `index_verified(conn, root, changed, removed, memory_desc)` | `motor/indice.py` | `almacen.py` |
| `get_semantic_ctx(cfg)` | `motor/semantica.py` | `almacen.py` |
| `_ensure_vectors(conn, sem)` | `motor/semantica.py` | `almacen.py` |
| `_extract_doc_sections(p, data)` | `motor/indice.py` | `almacen.py` |
| `parse_memory_md(text)` | `motor/indice.py` | `almacen.py` |
| `jsonl_line(rec)` | `motor/decisiones.py` | `almacen.py` |
| `is_data_rel(rel, extra_rels)` | `motor/datos.py` | `almacen.py` |
| `secret_lines(text)` | `motor/datos.py` | `almacen.py`, `trabajo.py` |
| `decode_text(data)` | `motor/util.py` | `almacen.py` |
| `ASK_MAX_ALTS` | `motor/_cabecera.py` | `app.py`, `cuotas.py` |
| `RERANK_BUDGET` | `motor/worker.py` | `cuotas.py` |
| `DecisionError`, `ClaveEnConflicto`, `DatosInvalidos` | `motor/decisiones.py` | `almacen.py`, se capturan por nombre |
| `SemanticUnavailable` | `motor/worker.py` | `almacen.py`, `trabajo.py` |
| `motor._version.VERSION` | `motor/_version.py` | `motor_ref.py`, versión fijada |

El servidor usa los símbolos por nombre sobre el `plantilla/mem.py` ensamblado, así que moverlos de módulo no rompe el contrato; cambiar su nombre, su firma o lo que devuelven, sí.

## Procedencia

- `construir_decision` admite `procedencia=None`.
- Se añade **al final y por nombre**. No se reordenan ni se insertan posicionales: el servidor pasa hoy 10 posicionales.
- Con `procedencia=None` el registro sale igual que hoy.
- `construir_decision` admite también `confianza=""`, al final y por nombre. Vale `""`, `verificada` o `cuarentena`; otra cosa lanza `DecisionError`. Con `""` el registro sale igual que hoy.
- `procedencia` es un objeto con `autor`, `agente`, `modelo` y `canal`. Un campo fuera de esa lista lanza `DecisionError`. Ni `procedencia` ni `confianza` entran en el id, en la huella de la clave ni en el texto indexado.
- El servidor escribe con `procedencia={"canal": "servidor" | "mcp", "autor": <identidad autenticada>, "agente": <lo que declara el cliente o la misma identidad>}` y `confianza="cuarentena"`: lo que llega por HTTP entra siempre en cuarentena. Un dato de procedencia que parezca una clave se deja vacío.
- `procedencia_confianza(valor)` lee la confianza de un registro o de una nota: solo `cuarentena` cuenta como tal; vacío u otro valor es `verificada`. El servidor la usa para filtrar lo que está en cuarentena.
- `resolve_decisions(raw)` devuelve `(registros, info)`. El servidor solo usa `registros`; cambiar el orden de la tupla o los campos `status` y `superseded_by` rompe el contrato.

## Backend `servidor` (L51)

- `GET /v1/exportar` devuelve `ETag: "sha256:<hex>"`.
- `POST /v1/importar` exige `If-Match`. Si no coincide, responde `412 REVISION_CONFLICT`.
- La importación es atómica y conserva la versión anterior del espacio para poder restaurarla.
- El registro de accesos de cada espacio guarda la huella de la pregunta, nunca el texto.

## Capa de equipo remota (L60)

- Usa `POST /v1/ask` con la biblioteca estándar.
- Mezcla resultados por banda (FIRME, luego VERIFICA, luego zona gris) y por prioridad de capa. **Nunca compara BM25 entre bases distintas.**
- Si el servidor tarda, la capa queda como "no disponible" y nunca bloquea la respuesta local.

## Privacidad

**El servidor no cifra de extremo a extremo.** Por eso el backend `servidor` y la capa remota solo funcionan con `privacidad: equipo` (ver `docs/esquema-registros.md`).
