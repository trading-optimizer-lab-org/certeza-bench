#!/usr/bin/env python3
"""certeza — Sistema estandarizado de memoria y automejora para cualquier proyecto.

Fuente unica de verdad (este repositorio, normalmente en ~/certeza o $CERTEZA_HOME) para proyectos tecnicos y no tecnicos.

Funciones 100 % locales: montar, registrar, listar, propagar, doctor, evaluar, nube manifiesto.
Funciones que usan la red (y que datos envian):
  - instalar-semantico: descarga modelos de Hugging Face (no envia datos tuyos).
  - nube ...: sube y baja tu memoria CIFRADA en el cliente (AES-256-GCM) a tu boveda privada.
  - automejora.py mejorar: envia instrucciones y casos a Claude o Codex (ver automejora/LEEME.md).
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

# Despacho temprano de subcomandos ligeros (mcp, pulso, ask-todos): evita importar 23 modulos de comandos/.
# Con `-I` la carpeta del script no esta en sys.path: se anade a mano.
if __name__ == "__main__" and sys.argv[1:2] in (["mcp"], ["mcp-config"], ["skills"]):
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    if sys.argv[1] == "skills":
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        import skills_catalogo

        sys.exit(skills_catalogo.cli_main(sys.argv[2:]))
    if sys.argv[1] == "mcp":
        import mcp_server

        sys.exit(mcp_server.main(sys.argv[2:]))
    import mcp_config

    sys.exit(mcp_config.main(sys.argv[2:]))

if (
    __name__ == "__main__"
    and sys.argv[1:2]
    and sys.argv[1] in ("pulso", "pulse", "ask-todos", "buscar-todos", "ask-all")
    and "-h" not in sys.argv[2:]
    and "--help" not in sys.argv[2:]
    and "--lang" not in sys.argv[1:]
    and os.environ.get("CERTEZA_LANG", "").lower() in ("", "es")
):
    _cmd_fast = sys.argv[1]
    _rest = sys.argv[2:]
    _ok_fast = True
    if _cmd_fast in ("pulso", "pulse"):
        _solo_activos = 0
        _limite = 0
        _max_bytes = 4000
        _guardar = ""
        _as_json = False
        _j = 0
        while _j < len(_rest):
            _t = _rest[_j]
            if _t == "--json":
                _as_json = True
                _j += 1
            elif _t == "--solo-activos" and _j + 1 < len(_rest):
                try:
                    _solo_activos = int(_rest[_j + 1])
                except ValueError:
                    _ok_fast = False
                    break
                _j += 2
            elif _t == "--limite" and _j + 1 < len(_rest):
                try:
                    _limite = int(_rest[_j + 1])
                except ValueError:
                    _ok_fast = False
                    break
                _j += 2
            elif _t == "--max-bytes" and _j + 1 < len(_rest):
                try:
                    _max_bytes = int(_rest[_j + 1])
                except ValueError:
                    _ok_fast = False
                    break
                _j += 2
            elif _t == "--guardar" and _j + 1 < len(_rest):
                _guardar = _rest[_j + 1]
                _j += 2
            else:
                _ok_fast = False
                break
        if _ok_fast:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
            sys.path.insert(0, str(Path(__file__).resolve().parent))
            import federacion as _fed

            _items = _fed.generar_pulso(solo_activos_dias=_solo_activos, limite=_limite)
            if _as_json:
                print(json.dumps({"proyectos": _items, "total": len(_items)}, ensure_ascii=False, indent=2))
            else:
                _txt = _fed.formatear_pulso(_items, max_bytes=_max_bytes)
                if _guardar:
                    from comandos import i18n as _i18n

                    _dest = Path(_guardar).expanduser().resolve()
                    _dest.parent.mkdir(parents=True, exist_ok=True)
                    _dest.write_text(_txt, encoding="utf-8")
                    print(_i18n.t("cli.pulso.guardado", dest=_dest, n=len(_items), octetos=len(_txt.encode("utf-8"))))
                else:
                    print(_txt, end="")
            sys.exit(0)
    else:
        _pos_at: list[str] = []
        _limit_at = 8
        _proy_at = ""
        _sem_at = False
        _to_at = 15.0
        _json_at = False
        _j = 0
        while _j < len(_rest):
            _t = _rest[_j]
            if _t == "--json":
                _json_at = True
                _j += 1
            elif _t == "--semantico":
                _sem_at = True
                _j += 1
            elif _t == "--limit" and _j + 1 < len(_rest):
                try:
                    _limit_at = int(_rest[_j + 1])
                except ValueError:
                    _ok_fast = False
                    break
                _j += 2
            elif _t == "--proyecto" and _j + 1 < len(_rest):
                _proy_at = _rest[_j + 1]
                _j += 2
            elif _t == "--timeout" and _j + 1 < len(_rest):
                try:
                    _to_at = float(_rest[_j + 1])
                except ValueError:
                    _ok_fast = False
                    break
                _j += 2
            elif _t.startswith("-"):
                _ok_fast = False
                break
            else:
                _pos_at.append(_t)
                _j += 1
        if _ok_fast and len(_pos_at) == 1:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
            sys.path.insert(0, str(Path(__file__).resolve().parent))
            import federacion as _fed

            _cob: dict = {}
            _hits = _fed.buscar_en_todos(
                _pos_at[0], limite=_limit_at, proyecto_filtro=_proy_at,
                semantico=_sem_at, timeout_s=_to_at, cobertura=_cob,
            )
            _fall = _cob.get("fallidos") or []
            if _json_at:
                print(json.dumps({
                    "consulta": _pos_at[0], "resultados": _hits, "total": len(_hits),
                    "cobertura": {"parcial": bool(_fall), "consultados": _cob.get("consultados", 0), "fallidos": _fall},
                }, ensure_ascii=False, indent=2))
            else:
                if not _hits:
                    from comandos import i18n as _i18n

                    _donde = _i18n.t("cli.ask.donde_respondieron") if _fall else _i18n.t("cli.ask.donde_registrados")
                    print(_i18n.t("cli.ask.sin_resultados", donde=_donde, consulta=_pos_at[0]))
                for _h in _hits:
                    _sec = f" · {_h['seccion']}" if _h["seccion"] else ""
                    _hid = f" [{_h['id']}]" if _h["id"] else ""
                    print(f"[{_h['proyecto']}]{_sec}{_hid}")
                    print(f"  {_h['respuesta']}")
                if _fall:
                    from comandos import i18n as _i18n

                    print(_i18n.t("cli.ask.cobertura", n=len(_fall)))
                    for _f in _fall:
                        print(f"  - {_f['proyecto']}: {_f['motivo']}")
            sys.exit(0)

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
import argparse  # noqa: E402
import hashlib  # noqa: E402
import re  # noqa: E402
import shutil  # noqa: E402
import subprocess  # noqa: E402
from copy import deepcopy  # noqa: E402

RAIZ = Path(__file__).resolve().parent
if str(RAIZ) not in sys.path:
    sys.path.insert(0, str(RAIZ))
if __name__ == "__main__":
    # Los comandos de comandos/ piden `certeza` al ejecutarse: que reciban este mismo modulo y no una segunda copia.
    sys.modules.setdefault("certeza", sys.modules[__name__])

import comandos  # noqa: E402
import registro  # noqa: E402
from comandos import i18n  # noqa: E402

# Textos de la CLI principal (ayuda y mensajes de los subcomandos de este archivo).
MENSAJES_CERTEZA = {
    "es": {
        "cli.descripcion": "certeza {version} — memoria y automejora para cualquier proyecto.",
        "cli.epilogo": (
            "Flujo habitual:\n"
            "  0. Servidor MCP          : python certeza.py mcp-config --client cursor --carpeta RUTA\n"
            "  1. Montar en un proyecto : python certeza.py montar \"C:\\ruta\\proyecto\" --con-automejora\n"
            "  2. ONNX opcional (red)   : python certeza.py instalar-semantico\n"
            "  3. Auditar salud global  : python certeza.py doctor --todos\n"
            "  4. Propagar mejoras      : python certeza.py propagar --con-skills\n"
            "  5. Medir precision       : python certeza.py evaluar --benchmark --anti-overfit\n"
            "  6. Nube E2EE (red)       : python certeza.py nube subir --carpeta X | nube subir --todos\n"
            "  7. Ingerir chats         : python certeza.py ingerir preparar chat.zip --carpeta X (skill ingerir)\n"
        ),
        "cli.ayuda.registrar": "Registra un proyecto existente en proyectos.json (local)",
        "cli.ayuda.listar": "Lista los proyectos registrados (local)",
        "cli.ayuda.propagar": "Actualiza motor, hooks gestionados, seccion y .gitignore (local)",
        "cli.ayuda.propagar.sin_hooks": "No tocar los hooks",
        "cli.ayuda.propagar.con_skills": "Sincroniza tambien las skills globales",
        "cli.ayuda.propagar.con_reglas": "Sincroniza tambien las reglas globales entre entornos",
        "cli.ayuda.propagar_skills": "Sincroniza skills maestras (local)",
        "cli.ayuda.propagar_reglas": "Sincroniza reglas globales compartidas en Claude, Codex, Antigravity y Hermes (local)",
        "cli.ayuda.evaluar": "Mide precision y tokens (local)",
        "cli.ayuda.pulso": "Resumen vivo (< 4 KB) de todos los proyectos registrados (local)",
        "cli.ayuda.pulso.solo_activos": "Solo proyectos tocados en los ultimos N dias",
        "cli.ayuda.pulso.limite": "Maximo de proyectos a mostrar",
        "cli.ayuda.pulso.max_bytes": "Tope de tamano del resumen Markdown",
        "cli.ayuda.pulso.guardar": "Guarda el pulso en un archivo Markdown",
        "cli.ayuda.ask_todos": "Busca una consulta en paralelo en todos los proyectos registrados (local)",
        "cli.ayuda.ask_todos.consulta": "Pregunta o tema a buscar",
        "cli.ayuda.ask_todos.limit": "Maximo de proyectos devueltos",
        "cli.ayuda.ask_todos.proyecto": "Filtra proyectos por nombre o id remoto",
        "cli.ayuda.ask_todos.semantico": "Activa la capa semantica ONNX (mas lento)",
        "cli.ayuda.ask_todos.timeout": "Segundos maximos por proyecto",
        "cli.ayuda.instalar_semantico": "Descarga modelos ONNX verificados (red: Hugging Face)",
        "cli.ayuda.instalar_semantico.verificar": "Con --estado, comprueba el hash de cada archivo",
        "cli.ayuda.ingerir": "Ingiere chats (WhatsApp, correo, sesiones de agentes, texto) en la memoria (local)",
        "cli.ayuda.ingerir.objetivo": "Archivo a ingerir, resultado JSON o id de lote",
        "cli.ayuda.ingerir.carpeta": "Proyecto con memoria/ (por defecto, la carpeta actual)",
        "cli.ayuda.ingerir.modo": "agente: lotes para que el agente extraiga hechos; sin-llm: solo transcripcion limpia",
        "cli.ayuda.ingerir.fuente": "Nombre de la fuente (por defecto, el del archivo o la sesion)",
        "cli.ayuda.ingerir.fecha": "Fecha AAAA-MM-DD para textos que no la llevan",
        "cli.ayuda.ingerir.guardar_transcripcion": "Guarda ademas la transcripcion limpia en memoria/documentos/ingesta/<fuente>/AAAA-MM.md",
        "cli.ayuda.ingerir.conservar_pii": "No tapa DNI/NIE ni IBAN",
        "cli.ayuda.ingerir.anonimizar_pii": "Tapa tambien telefonos y correos",
        "cli.ayuda.ingerir.json": "Salida en JSON",
        "cli.ayuda.consolidar": "Auto-hidrata la memoria: sesiones de agentes recientes y notas [REVISAR] (local)",
        "cli.ayuda.consolidar.preparar": "Crea los lotes para el agente",
        "cli.ayuda.consolidar.aplicar": "Aplica el resultado JSON (o el id) de un lote",
        "cli.ayuda.consolidar.disparo": "Llamada automatica: solo actua si ingesta.modo coincide (por defecto es manual)",
        "cli.propagar.skip": "[SKIP] {carpeta} (sin memoria/)",
        "cli.propagar.resumen": "[{etiqueta}] {nombre}: {n} cambio(s)",
        "cli.propagar.skills": "[{etiqueta}] Skills globales: {n} cambio(s)",
        "cli.propagar.reglas": "[{etiqueta}] Reglas globales: {n} cambio(s)",
        "cli.pulso.guardado": "[OK] Pulso guardado en {dest} ({n} proyectos, {octetos} B)",
        "cli.ask.sin_resultados": "Sin resultados en {donde} para: {consulta}",
        "cli.ask.donde_respondieron": "los proyectos que respondieron",
        "cli.ask.donde_registrados": "los proyectos registrados",
        "cli.ask.cobertura": "[AVISO] Cobertura parcial: {n} proyecto(s) no se pudieron consultar (el dato podria estar ahi):",
        "cli.semantico.titulo": "=== CAPA SEMANTICA OPCIONAL (ONNX CPU, 0 EUR, todo en local tras descargar) ===",
        "cli.semantico.carpeta": "Carpeta de modelos: {carpeta}",
        "cli.semantico.falta": "FALTA",
        "cli.semantico.perfil": "   Perfil '{perfil}':",
        "cli.semantico.modelo": "     [{estado}] {rol}: {carpeta} ({tamano}, licencia {licencia})",
        "cli.semantico.dependencias": "\nPara instalar dependencias: pip install {paquetes}",
        "cli.semantico.faltan": "[!] Faltan paquetes: {faltan}. Instala con: pip install {paquetes}",
        "cli.semantico.sin_ellos": "    Sin ellos certeza sigue funcionando al 100 % con la capa lexica (SQLite FTS5).",
        "cli.semantico.jina": "[AVISO] jina-reranker-v2 tiene licencia CC-BY-NC-4.0: solo uso NO comercial.",
        "cli.semantico.instalando": "=== INSTALANDO CAPA SEMANTICA (perfil: {perfil}) en {carpeta} ===",
        "cli.semantico.descargado": "[OK] {carpeta} ({licencia}): {n} archivo(s) descargados y verificados",
        "cli.semantico.fallo_prueba": "[FALLO] La prueba de inferencia fallo: {error}",
        "cli.semantico.sin_embedder": "no se cargo el embedder",
        "cli.semantico.prueba_ok": "[OK] Prueba de inferencia: {embedder} | {reranker}",
        "cli.semantico.uso_perfil": "Para usar este perfil en un proyecto: \"embedder\": \"{embedder}\", \"reranker\": \"{reranker}\" en memoria/.mem-config.json",
        "cli.registrar.ok": "[OK] Registrado: {carpeta}",
        "cli.listar.linea": "- {nombre:24s} [{tipo:7s}] id={remote_id:28s} {estado}  {ruta}",
        "cli.listar.no_existe": "NO EXISTE",
        "cli.ingerir.analizar": "Formato {formato} | fuente '{fuente}' | {mensajes} mensajes ({ruido} de ruido fuera) del {desde} al {hasta}",
        "cli.ingerir.orden_fecha": "Orden de fecha: {orden}{sufijo}",
        "cli.ingerir.orden_ambiguo": " (ambiguo: se fija la primera vez)",
        "cli.ingerir.nuevos": "Nuevos: {nuevos} | ya ingeridos: {ya_vistos} | lotes: {lotes} | tokens estimados: {tokens}",
        "cli.ingerir.sensibles": "Datos sensibles detectados: {detectados}; se taparan: {tapados}; se conservan: {conservados}",
        "cli.ingerir.ninguno": "ninguno",
        "cli.ingerir.nada": "nada",
        "cli.ingerir.preparar": "{pre}Fuente '{fuente}' ({formato}, modo {modalidad}): {nuevos} mensajes nuevos, {ya_vistos} ya ingeridos, {ruido} de ruido",
        "cli.ingerir.lote_entrada": "  lote {lote}: memoria/.mem/ingesta/lotes/{lote}/entrada.json",
        "cli.ingerir.tokens_lote": "  tokens estimados: {tokens}. El agente escribe resultado.json en cada lote y luego: certeza ingerir aplicar <lote>",
        "cli.ingerir.transcripcion": "  transcripcion: {ruta}",
        "cli.ingerir.tapado": "  tapado: {tapados}; conservado: {conservados}",
        "cli.ingerir.ya_aplicado": "[YA APLICADO] Lote {lote}: 0 cambios",
        "cli.ingerir.aplicar": "{pre}Lote {lote}: {validos} hechos validos ({nuevos} nuevos), {rechazados} rechazados, {archivos} archivo(s)",
        "cli.ingerir.rechazado": "  rechazado #{indice}: {motivo}",
        "cli.ingerir.conflicto_aplicar": "  [CONFLICTO] {c} se edito a mano: la propuesta esta en memoria/.mem/ingesta/conflictos/",
        "cli.ingerir.deshacer": "Lote {lote} deshecho: {restauradas} restaurado(s), {regeneradas} regenerado(s), {anuladas} decision(es) anulada(s), {reactivadas} reactivada(s)",
        "cli.ingerir.conflicto_deshacer": "  [CONFLICTO] {c} cambio a mano despues del lote: no se ha tocado",
        "cli.ingerir.estado": "Disparo: {modalidad} | hechos registrados: {hechos} | rechazados: {rechazos}",
        "cli.ingerir.fuente": "  fuente {fuente} ({formato}): {mensajes} mensajes, {desde} a {hasta}",
        "cli.ingerir.lote_estado": "  lote {lote}: {estado} ({mensajes} mensajes)",
        "cli.ingerir.consolidar": "{pre}Disparo: {modalidad} | sesiones recientes: {sesiones} ({con_nuevos} con mensajes nuevos) | notas [REVISAR]: {revisar} | posibles duplicados: {duplicados} | lotes pendientes: {pendientes}",
        "cli.ingerir.lote_creado": "  lote creado: {lote}",
        "cli.error.json_no_objeto": "{path} no es un objeto JSON",
        "cli.error.sin_memoria_ingesta": "{root} no tiene memoria/: monta la memoria antes (certeza montar)",
        "cli.error.ingerir_sin_objetivo": "ingerir {accion} necesita una ruta o un lote",
    },
    "en": {
        "cli.descripcion": "certeza {version} - memory and self-improvement for any project.",
        "cli.epilogo": (
            "Typical workflow:\n"
            "  0. MCP server             : python certeza.py mcp-config --client cursor --carpeta PATH\n"
            "  1. Set up a project       : python certeza.py montar \"C:\\path\\project\" --con-automejora\n"
            "  2. Optional ONNX (network): python certeza.py instalar-semantico\n"
            "  3. Audit global health    : python certeza.py doctor --todos\n"
            "  4. Propagate improvements : python certeza.py propagar --con-skills\n"
            "  5. Measure accuracy       : python certeza.py evaluar --benchmark --anti-overfit\n"
            "  6. E2EE cloud (network)   : python certeza.py nube subir --carpeta X | nube subir --todos\n"
            "  7. Ingest chats           : python certeza.py ingerir preparar chat.zip --carpeta X (skill ingerir)\n"
        ),
        "cli.ayuda.registrar": "Register an existing project in proyectos.json (local)",
        "cli.ayuda.listar": "List the registered projects (local)",
        "cli.ayuda.propagar": "Update the engine, managed hooks, section and .gitignore (local)",
        "cli.ayuda.propagar.sin_hooks": "Do not touch the hooks",
        "cli.ayuda.propagar.con_skills": "Also sync the global skills",
        "cli.ayuda.propagar.con_reglas": "Also sync the global rules across environments",
        "cli.ayuda.propagar_skills": "Sync the master skills (local)",
        "cli.ayuda.propagar_reglas": "Sync the shared global rules in Claude, Codex, Antigravity and Hermes (local)",
        "cli.ayuda.evaluar": "Measure accuracy and tokens (local)",
        "cli.ayuda.pulso": "Live summary (< 4 KB) of all registered projects (local)",
        "cli.ayuda.pulso.solo_activos": "Only projects touched in the last N days",
        "cli.ayuda.pulso.limite": "Maximum number of projects to show",
        "cli.ayuda.pulso.max_bytes": "Size limit of the Markdown summary",
        "cli.ayuda.pulso.guardar": "Save the pulse to a Markdown file",
        "cli.ayuda.ask_todos": "Search a query in parallel across all registered projects (local)",
        "cli.ayuda.ask_todos.consulta": "Question or topic to search for",
        "cli.ayuda.ask_todos.limit": "Maximum number of projects returned",
        "cli.ayuda.ask_todos.proyecto": "Filter projects by name or remote id",
        "cli.ayuda.ask_todos.semantico": "Enable the ONNX semantic layer (slower)",
        "cli.ayuda.ask_todos.timeout": "Maximum seconds per project",
        "cli.ayuda.instalar_semantico": "Download verified ONNX models (network: Hugging Face)",
        "cli.ayuda.instalar_semantico.verificar": "With --estado, check the hash of each file",
        "cli.ayuda.ingerir": "Ingest chats (WhatsApp, email, agent sessions, text) into memory (local)",
        "cli.ayuda.ingerir.objetivo": "File to ingest, JSON result or batch id",
        "cli.ayuda.ingerir.carpeta": "Project with memoria/ (default: the current folder)",
        "cli.ayuda.ingerir.modo": "agente: batches for the agent to extract facts; sin-llm: clean transcript only",
        "cli.ayuda.ingerir.fuente": "Source name (default: the file or session name)",
        "cli.ayuda.ingerir.fecha": "Date (YYYY-MM-DD) for texts that have none",
        "cli.ayuda.ingerir.guardar_transcripcion": "Also save the clean transcript in memoria/documentos/ingesta/<fuente>/YYYY-MM.md",
        "cli.ayuda.ingerir.conservar_pii": "Do not mask DNI/NIE or IBAN numbers",
        "cli.ayuda.ingerir.anonimizar_pii": "Also mask phone numbers and emails",
        "cli.ayuda.ingerir.json": "Output as JSON",
        "cli.ayuda.consolidar": "Auto-fill the memory: recent agent sessions and [REVISAR] notes (local)",
        "cli.ayuda.consolidar.preparar": "Create the batches for the agent",
        "cli.ayuda.consolidar.aplicar": "Apply the JSON result (or the id) of a batch",
        "cli.ayuda.consolidar.disparo": "Automatic call: acts only if ingesta.modo matches (default: manual)",
        "cli.propagar.skip": "[SKIP] {carpeta} (no memoria/ folder)",
        "cli.propagar.resumen": "[{etiqueta}] {nombre}: {n} change(s)",
        "cli.propagar.skills": "[{etiqueta}] Global skills: {n} change(s)",
        "cli.propagar.reglas": "[{etiqueta}] Global rules: {n} change(s)",
        "cli.pulso.guardado": "[OK] Pulse saved to {dest} ({n} projects, {octetos} B)",
        "cli.ask.sin_resultados": "No results in {donde} for: {consulta}",
        "cli.ask.donde_respondieron": "the projects that answered",
        "cli.ask.donde_registrados": "the registered projects",
        "cli.ask.cobertura": "[AVISO] Partial coverage: {n} project(s) could not be queried (the answer may be there):",
        "cli.semantico.titulo": "=== OPTIONAL SEMANTIC LAYER (ONNX CPU, free, all local after download) ===",
        "cli.semantico.carpeta": "Models folder: {carpeta}",
        "cli.semantico.falta": "MISSING",
        "cli.semantico.perfil": "   Profile '{perfil}':",
        "cli.semantico.modelo": "     [{estado}] {rol}: {carpeta} ({tamano}, license {licencia})",
        "cli.semantico.dependencias": "\nTo install the dependencies: pip install {paquetes}",
        "cli.semantico.faltan": "[!] Missing packages: {faltan}. Install with: pip install {paquetes}",
        "cli.semantico.sin_ellos": "    Without them certeza still works at 100 % with the lexical layer (SQLite FTS5).",
        "cli.semantico.jina": "[AVISO] jina-reranker-v2 has a CC-BY-NC-4.0 license: non-commercial use only.",
        "cli.semantico.instalando": "=== INSTALLING SEMANTIC LAYER (profile: {perfil}) in {carpeta} ===",
        "cli.semantico.descargado": "[OK] {carpeta} ({licencia}): {n} file(s) downloaded and verified",
        "cli.semantico.fallo_prueba": "[FALLO] The inference test failed: {error}",
        "cli.semantico.sin_embedder": "the embedder did not load",
        "cli.semantico.prueba_ok": "[OK] Inference test: {embedder} | {reranker}",
        "cli.semantico.uso_perfil": "To use this profile in a project: \"embedder\": \"{embedder}\", \"reranker\": \"{reranker}\" in memoria/.mem-config.json",
        "cli.registrar.ok": "[OK] Registered: {carpeta}",
        "cli.listar.linea": "- {nombre:24s} [{tipo:7s}] id={remote_id:28s} {estado}  {ruta}",
        "cli.listar.no_existe": "NOT FOUND",
        "cli.ingerir.analizar": "Format {formato} | source '{fuente}' | {mensajes} messages ({ruido} noise messages filtered out) from {desde} to {hasta}",
        "cli.ingerir.orden_fecha": "Date order: {orden}{sufijo}",
        "cli.ingerir.orden_ambiguo": " (ambiguous: fixed on first use)",
        "cli.ingerir.nuevos": "New: {nuevos} | already ingested: {ya_vistos} | batches: {lotes} | estimated tokens: {tokens}",
        "cli.ingerir.sensibles": "Sensitive data detected: {detectados}; to be masked: {tapados}; kept: {conservados}",
        "cli.ingerir.ninguno": "none",
        "cli.ingerir.nada": "nothing",
        "cli.ingerir.preparar": "{pre}Source '{fuente}' ({formato}, mode {modalidad}): {nuevos} new messages, {ya_vistos} already ingested, {ruido} noise messages",
        "cli.ingerir.lote_entrada": "  batch {lote}: memoria/.mem/ingesta/lotes/{lote}/entrada.json",
        "cli.ingerir.tokens_lote": "  estimated tokens: {tokens}. The agent writes resultado.json in each batch and then runs: certeza ingerir aplicar <batch>",
        "cli.ingerir.transcripcion": "  transcript: {ruta}",
        "cli.ingerir.tapado": "  masked: {tapados}; kept: {conservados}",
        "cli.ingerir.ya_aplicado": "[YA APLICADO] Batch {lote}: 0 changes",
        "cli.ingerir.aplicar": "{pre}Batch {lote}: {validos} valid facts ({nuevos} new), {rechazados} rejected, {archivos} file(s)",
        "cli.ingerir.rechazado": "  rejected #{indice}: {motivo}",
        "cli.ingerir.conflicto_aplicar": "  [CONFLICTO] {c} was edited by hand: the proposal is in memoria/.mem/ingesta/conflictos/",
        "cli.ingerir.deshacer": "Batch {lote} undone: {restauradas} restored, {regeneradas} regenerated, {anuladas} decision(s) cancelled, {reactivadas} reactivated",
        "cli.ingerir.conflicto_deshacer": "  [CONFLICTO] {c} was changed by hand after the batch: not touched",
        "cli.ingerir.estado": "Trigger: {modalidad} | facts recorded: {hechos} | rejected: {rechazos}",
        "cli.ingerir.fuente": "  source {fuente} ({formato}): {mensajes} messages, {desde} to {hasta}",
        "cli.ingerir.lote_estado": "  batch {lote}: {estado} ({mensajes} messages)",
        "cli.ingerir.consolidar": "{pre}Trigger: {modalidad} | recent sessions: {sesiones} ({con_nuevos} with new messages) | [REVISAR] notes: {revisar} | possible duplicates: {duplicados} | pending batches: {pendientes}",
        "cli.ingerir.lote_creado": "  batch created: {lote}",
        "cli.error.json_no_objeto": "{path} is not a JSON object",
        "cli.error.sin_memoria_ingesta": "{root} has no memoria/: set up the memory first (certeza init)",
        "cli.error.ingerir_sin_objetivo": "ingerir {accion} needs a file or a batch id",
    },
}
for _lang, _msgs in MENSAJES_CERTEZA.items():
    i18n.MENSAJES.setdefault(_lang, {}).update(_msgs)

PLANTILLA = RAIZ / "plantilla"
SKILLS_DIR = RAIZ / "skills"
AUTOMEJORA_PY = RAIZ / "automejora" / "automejora.py"
DESTINOS_SKILLS = [Path.home() / ".claude" / "skills", Path.home() / ".agents" / "skills"]
REGLAS_GLOBALES = PLANTILLA / "reglas-globales.md"
REGLAS_INICIO = "<!-- certeza:reglas-globales -->"
REGLAS_FIN = "<!-- /certeza:reglas-globales -->"
SECCION_INICIO = "<!-- certeza:seccion-memoria -->"
SECCION_FIN = "<!-- /certeza:seccion-memoria -->"
# Marcas de bloque con el nombre anterior del producto: propagar las renombra en el sitio, sin duplicar el bloque.
MARCA_LEGADO_RE = re.compile(r"<!-- (/?)(?!certeza:)[a-z][a-z0-9-]*:(seccion-memoria|reglas-globales) -->")
# Huellas de versiones antiguas de plantilla/seccion-memoria.md (git ddcf594 y 9a1a93d): solo una
# seccion identica a una plantilla antigua se convierte en bloque gestionado; las personalizadas no se tocan.
SECCION_LEGADO_SHA = {
    "d433dd18de4138fe2ccc5836a2a0a8dc52e904e92c751592642999071effbe2d",
    "eeb288f217093c845f8af5b226aafa3b01385ad69bab0b82a62ba995a0195c1b",
}
GITIGNORE_REQUERIDO = [".mem/*", "!.mem/eval-preguntas.json", "*.tmp", "__pycache__/", "*.pyc"]
# Debe coincidir linea a linea con plantilla/.gitattributes (lo comprueba tests/test_andamiaje_cli.py).
GITATTRIBUTES_REQUERIDO = ["*.sh text eol=lf", "decisiones.jsonl merge=union", "lecciones.md merge=union",
                           "firmas.jsonl merge=union"]
MANAGED_HOOK_RE = re.compile(r"memoria/mem\.py\"?\s+(session-start|pre-compact|hook-check|pre-tool)\b")
# `pre-tool` (candados) no va en plantilla/hooks-claude.json: solo lo instala `certeza candado instalar-hook`
# y propagar lo mantiene al dia donde ya esta. doctor solo exige los que lleva la plantilla.
HOOK_SUBCOMANDOS = ("session-start", "pre-compact", "hook-check", "pre-tool")
HOOK_MARCA = "'certeza-hook'"
# Mismo lanzador con la marca del nombre anterior del producto: se trata como hook gestionado y se sustituye.
HOOK_LEGADO_RE = re.compile(r"'[a-z][a-z0-9]*-hook';import os,sys,runpy;")
CLAVE_ANTIGRAVITY = "certeza-check"
# Lanzador portable (bash, cmd y PowerShell): sin comillas dobles, $, %, ` ni barras invertidas.
# Busca la raiz con memoria/mem.py en CLAUDE_PROJECT_DIR y luego subiendo desde la carpeta actual,
# entra en ella y ejecuta el motor en el mismo proceso (stdin intacto). Sin motor: sale con 0.
HOOK_LANZADOR = (
    f"{HOOK_MARCA};import os,sys,runpy;from pathlib import Path as P;"
    "e=os.environ.get('CLAUDE_PROJECT_DIR');c=[P(e)] if e else [];c+=[P.cwd(),*P.cwd().parents];"
    "r=next((x for x in c if (x/'memoria'/'mem.py').is_file()),None);r or sys.exit(0);"
    "os.chdir(r);sys.argv=[str(r/'memoria'/'mem.py')]+sys.argv[1:];runpy.run_path(sys.argv[0],run_name='__main__')"
)


def hook_command(sub: str, interprete: str = "python") -> str:
    return f'{interprete} -c "{HOOK_LANZADOR}" {sub}'


# Hook PreToolUse de candados. Busca memoria/_mem_motor.py (o un mem.py con el motor entero, de montajes antiguos)
# igual que HOOK_LANZADOR, pero solo ejecuta la parte de motor/candados.py que va entre dos CANDADO_MARCA (no carga
# el motor entero) y `-S` se salta site: asi cabe en 150 ms. Sin motor o sin marcas sale con 0 y deja pasar.
# Mismas reglas de caracteres que HOOK_LANZADOR.
CANDADO_MARCA = "#@candado-ligero@#"
HOOK_CANDADOS_LANZADOR = (
    f"{HOOK_MARCA};import os,sys,json,re,time;e=os.environ.get('CLAUDE_PROJECT_DIR');q=os.getcwd();"
    "c=([e] if e else [])+[q]+[q:=os.path.dirname(q) for _ in range(64)];"
    "f=next((y for y in (os.path.join(x,'memoria',n) for x in c for n in ('_mem_motor.py','mem.py')) if os.path.isfile(y)),'');"
    f"f or sys.exit(0);t=open(f,encoding='utf-8').read().split('{CANDADO_MARCA}');t[2:] or sys.exit(0);"
    "exec(t[1]);candado_hook_main(os.path.dirname(os.path.dirname(f)))"
)
# Herramientas que mira siempre el hook de candados; las de las reglas se anaden al instalarlo o propagar.
HOOK_CANDADOS_HERRAMIENTAS = ("Bash", "PowerShell", "Edit", "Write", "MultiEdit", "NotebookEdit")


def hook_candados_command(interprete: str = "python") -> str:
    return f'{interprete} -S -c "{HOOK_CANDADOS_LANZADOR}" pre-tool'


def interprete_hook() -> str:
    """Interprete para los hooks: `python` si esta en el PATH (Windows y la mayoria de equipos); si no,
    `python3` (Linux y macOS suelen tener solo ese); si tampoco, la ruta de este interprete con barras
    normales. Sin espacios, comillas ni barras invertidas para que valga en bash, cmd y PowerShell."""
    for nombre in ("python", "python3"):
        if shutil.which(nombre):
            return nombre
    exe = Path(sys.executable).as_posix()
    return exe if exe and not re.search(r"[\s\"'$%`]", exe) else "python"


# H10: el mem.py de un proyecto se lanza sin su carpeta ni la actual en sys.path (-P; -I en Python 3.10, que no
# tiene -P) y se carga por ruta con un nombre que no es __main__. Asi el lanzador de la plantilla carga
# _mem_motor.py tambien por ruta y no pone memoria/ delante: un memoria/json.py nunca sombrea la biblioteca estandar.
_CARGADOR_MOTOR = ("import sys,importlib.util as u;p=sys.argv[1];sys.argv=sys.argv[1:];"
                   "s=u.spec_from_file_location('certeza_mem_proyecto',p);m=u.module_from_spec(s);"
                   "sys.modules[s.name]=m;s.loader.exec_module(m);m.main()")


def orden_motor(mem_py: Path | str, *args: str) -> list[str]:
    aislado = "-P" if sys.version_info >= (3, 11) else "-I"
    return [sys.executable, aislado, "-c", _CARGADOR_MOTOR, str(mem_py), *args]


def buscar_ejecutable(nombre: str) -> str | None:
    """Ruta absoluta de una herramienta (git, ssh-keygen) buscada solo en las carpetas absolutas del PATH, nunca en
    la carpeta actual (M5): en Windows, shutil.which y CreateProcess miran antes la carpeta actual, y un repositorio
    ajeno podria traer su propio git.exe. En Windows solo se admiten .exe."""
    actual = os.path.normcase(os.path.realpath(os.getcwd()))
    nombres = [nombre if nombre.lower().endswith(".exe") else nombre + ".exe"] if os.name == "nt" else [nombre]
    for d in os.environ.get("PATH", "").split(os.pathsep):
        d = d.strip().strip('"')
        if not d or not os.path.isabs(d) or os.path.normcase(os.path.realpath(d)) == actual:
            continue
        for n in nombres:
            p = os.path.join(d, n)
            if os.path.isfile(p) and os.access(p, os.X_OK):
                return p
    return None


def entorno_sin_carpeta_actual(base: dict | None = None) -> dict:
    """Entorno para procesos hijos: en Windows, que tampoco ellos busquen ejecutables en la carpeta actual."""
    return {**(os.environ if base is None else base), "NoDefaultCurrentDirectoryInExePath": "1"}


def _plantilla_hooks(nombre: str) -> dict:
    """Plantilla de hooks con el interprete de esta maquina (las plantillas usan `python`)."""
    tpl = _leer_json(PLANTILLA / nombre)
    interp = interprete_hook()
    if interp == "python":
        return tpl
    texto = json.dumps(tpl, ensure_ascii=False).replace('"command": "python -c ', f'"command": "{interp} -c ')
    return json.loads(texto)


def motor():
    return registro.cargar_motor()


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else ""


def _leer_json(path: Path) -> dict:
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict):
        raise ValueError(i18n.t("cli.error.json_no_objeto", path=path))
    return data


def _escribir(path: Path, texto: str) -> None:
    motor().write_atomic(path, texto)


def _copiar(src: Path, dst: Path) -> None:
    """Copia a un temporal y sustituye de golpe: un hook de una sesion abierta que arranca justo
    entonces lee el motor viejo o el nuevo, nunca uno a medio copiar."""
    tmp = dst.with_name(f".{dst.name}.{os.getpid()}.tmp")
    try:
        shutil.copy2(src, tmp)
        motor()._replace_retry(tmp, dst)
    finally:
        tmp.unlink(missing_ok=True)


def _desplegar_motor(mem: Path, dry_run: bool = False) -> bool:
    """Despliega memoria/_mem_motor.py (copia de plantilla/mem.py) y memoria/mem.py (lanzador fino
    que permite a Python reutilizar __pycache__/_mem_motor.*.pyc). Devuelve True si hubo cambios."""
    lanzador = PLANTILLA / "mem_lanzador.py"
    motor_src = PLANTILLA / "mem.py"
    motor_dst = mem / "_mem_motor.py"
    mem_dst = mem / "mem.py"
    if not lanzador.is_file():
        if sha256_file(mem_dst) == sha256_file(motor_src):
            return False
        if not dry_run:
            _copiar(motor_src, mem_dst)
        return True
    cambio_motor = sha256_file(motor_dst) != sha256_file(motor_src)
    cambio_lanz = sha256_file(mem_dst) != sha256_file(lanzador)
    if not cambio_motor and not cambio_lanz:
        return False
    if not dry_run:
        # Primero el motor, luego el lanzador: un hook concurrente nunca ve un lanzador sin motor.
        if cambio_motor:
            _copiar(motor_src, motor_dst)
        if cambio_lanz:
            _copiar(lanzador, mem_dst)
    return True


def _actualizar_agents(agents_p: Path, dry_run: bool) -> tuple[str | None, str]:
    """Actualiza la seccion gestionada de AGENTS.md. Lectura estricta (UTF-8 o UTF-16 con BOM, se
    conserva el BOM UTF-8): un AGENTS.md en ANSI no se reescribe, porque sus tildes quedarian rotas."""
    m = motor()
    try:
        texto, bom = m.read_text_strict(agents_p)
    except m.CodificacionError as exc:
        return None, f"ERROR AGENTS.md: {exc}"
    crlf = "\r\n" in texto
    nuevo, motivo = actualizar_seccion(texto.replace("\r\n", "\n"))
    if nuevo is not None and not dry_run:
        # Se conservan los saltos de linea del archivo (CRLF si git los convierte al descargar en Windows).
        _escribir(agents_p, ("\ufeff" if bom else "") + (nuevo.replace("\n", "\r\n") if crlf else nuevo))
    return nuevo, motivo


# =====================================================================
# BLOQUES GESTIONADOS: hooks, seccion de AGENTS.md, .gitignore
# =====================================================================
def _hook_gestionado(h: dict) -> bool:
    cmd = str(h.get("command", ""))
    if HOOK_MARCA in cmd or HOOK_LEGADO_RE.search(cmd) or MANAGED_HOOK_RE.search(cmd):
        return True
    # Version antigua de certeza: un echo que recordaba reescribir estado.md antes de compactar.
    return cmd.lstrip().startswith("echo") and "memoria/estado.md" in cmd and "mem.py decide" in cmd


def fusionar_hooks_claude(carpeta: Path, dry_run: bool = False) -> list[str]:
    """Sustituye solo los hooks de certeza (deduplicados) y conserva los ajenos."""
    dst = carpeta / ".claude" / "settings.json"
    tpl = _plantilla_hooks("hooks-claude.json")
    try:
        actual = _leer_json(dst)
    except (ValueError, json.JSONDecodeError) as exc:
        return [f"ERROR: {dst} no es JSON valido; no se toca ({exc})"]
    nuevo = deepcopy(actual)
    hooks = nuevo.setdefault("hooks", {})
    cambios = []
    for evento, bloques_tpl in tpl["hooks"].items():
        antes = hooks.get(evento, [])
        lista = []
        quitados = 0
        for b in antes:
            hs = b.get("hooks", []) if isinstance(b, dict) else []
            keep = [h for h in hs if not _hook_gestionado(h)]
            quitados += len(hs) - len(keep)
            if keep or not hs:
                lista.append({**b, "hooks": keep} if hs else b)
        lista.extend(deepcopy(bloques_tpl))
        if lista != antes:
            hooks[evento] = lista
            cambios.append(f"Hooks Claude {evento}: {quitados} de certeza sustituido(s) por la version actual")
    if cambios and not dry_run:
        _escribir(dst, json.dumps(nuevo, ensure_ascii=False, indent=2) + "\n")
    return cambios


def _es_hook_candados(h) -> bool:
    return isinstance(h, dict) and _hook_gestionado(h) and str(h.get("command", "")).rstrip().endswith("pre-tool")


def _matcher_candados(carpeta: Path) -> str:
    """Herramientas fijas mas las que nombran las reglas; con un comodin en una regla, todas (`*`)."""
    nombres = list(HOOK_CANDADOS_HERRAMIENTAS)
    for regla in motor().candado_leer(carpeta).get("herramientas") or []:
        for h in str(regla.get("herramienta") or "").split("|") if isinstance(regla, dict) else ():
            h = h.strip()
            if h == "*" or h.endswith("*"):
                return "*"
            if re.fullmatch(r"[A-Za-z0-9_]+", h) and h not in nombres:
                nombres.append(h)
    return "|".join(nombres)


def fusionar_hook_pre_tool(carpeta: Path, dry_run: bool = False, instalar: bool = False) -> list[str]:
    """Hook PreToolUse de candados en .claude/settings.json. Sin `instalar` solo actualiza el que ya esta
    (propagar nunca lo pone por su cuenta). Conserva los hooks ajenos y deja un solo hook de candados."""
    dst = carpeta / ".claude" / "settings.json"
    try:
        actual = _leer_json(dst)
    except (ValueError, json.JSONDecodeError) as exc:
        return [f"ERROR: {dst} no es JSON valido; no se toca ({exc})"]
    antes = (actual.get("hooks") or {}).get("PreToolUse") or []
    instalado = any(_es_hook_candados(h) for b in antes if isinstance(b, dict) for h in b.get("hooks", []))
    if not instalado and not instalar:
        return []
    nuevo = deepcopy(actual)
    lista = []
    for b in antes:
        hs = b.get("hooks", []) if isinstance(b, dict) else []
        keep = [h for h in hs if not _es_hook_candados(h)]
        if keep or not hs:
            lista.append({**b, "hooks": keep} if hs else b)
    lista.append({"matcher": _matcher_candados(carpeta),
                  "hooks": [{"type": "command", "command": hook_candados_command(interprete_hook()), "timeout": 10}]})
    if lista == antes:
        return []
    nuevo.setdefault("hooks", {})["PreToolUse"] = lista
    if not dry_run:
        _escribir(dst, json.dumps(nuevo, ensure_ascii=False, indent=2) + "\n")
    return [f"Hook Claude PreToolUse (candados) {'actualizado' if instalado else 'instalado'}"]


def fusionar_hooks_antigravity(carpeta: Path, dry_run: bool = False) -> list[str]:
    dst = carpeta / ".agents" / "hooks.json"
    tpl = _plantilla_hooks("hooks-antigravity.json")
    try:
        actual = _leer_json(dst)
    except (ValueError, json.JSONDecodeError) as exc:
        return [f"ERROR: {dst} no es JSON valido; no se toca ({exc})"]
    legado = [k for k, v in actual.items() if k != CLAVE_ANTIGRAVITY and k.endswith("-check")
              and HOOK_LEGADO_RE.search(json.dumps(v, ensure_ascii=False))]
    if actual.get(CLAVE_ANTIGRAVITY) == tpl[CLAVE_ANTIGRAVITY] and not legado:
        return []
    nuevo = {k: v for k, v in actual.items() if k not in legado}
    nuevo[CLAVE_ANTIGRAVITY] = tpl[CLAVE_ANTIGRAVITY]
    if not dry_run:
        _escribir(dst, json.dumps(nuevo, ensure_ascii=False, indent=2) + "\n")
    return [f"Hook Antigravity {CLAVE_ANTIGRAVITY} actualizado" + (f" (sustituye a {', '.join(legado)})" if legado else "")]


def _norm_seccion(texto: str) -> str:
    lineas = [linea.rstrip() for linea in texto.replace("\r\n", "\n").split("\n")]
    while lineas and not lineas[0].strip():
        lineas.pop(0)
    while lineas and not lineas[-1].strip():
        lineas.pop()
    return "\n".join(lineas)


def bloque_seccion() -> str:
    return f"{SECCION_INICIO}\n{(PLANTILLA / 'seccion-memoria.md').read_text(encoding='utf-8').strip()}\n{SECCION_FIN}"


def _migrar_marcas(texto: str) -> str:
    return MARCA_LEGADO_RE.sub(r"<!-- \1certeza:\2 -->", texto)


def actualizar_seccion(texto: str) -> tuple[str | None, str]:
    """Devuelve (texto nuevo o None si no se toca, motivo). Renombra antes las marcas del nombre anterior."""
    migrado = _migrar_marcas(texto)
    nuevo, motivo = _actualizar_seccion(migrado)
    if nuevo is None and motivo == "al dia" and migrado != texto:
        return migrado, "marcas del bloque gestionado renombradas"
    return nuevo, motivo


def _actualizar_seccion(texto: str) -> tuple[str | None, str]:
    bloque = bloque_seccion()
    ini = texto.find(SECCION_INICIO)
    fin = texto.find(SECCION_FIN, ini + 1) if ini >= 0 else -1
    if ini >= 0 and fin >= 0:
        fin += len(SECCION_FIN)
        if texto[ini:fin] == bloque:
            return None, "al dia"
        return texto[:ini] + bloque + texto[fin:], "bloque gestionado actualizado"
    if ini >= 0 or SECCION_FIN in texto:
        return None, "marcadores de certeza incompletos o desordenados (no se toca; revisalo a mano)"
    lineas = texto.split("\n")
    ini = next((i for i, linea in enumerate(lineas) if linea.strip() == "## Memoria"), None)
    if ini is None:
        return texto.rstrip() + "\n\n" + bloque + "\n", "seccion Memoria anadida"
    fin = next((j for j in range(ini + 1, len(lineas)) if lineas[j].startswith("## ") or lineas[j].startswith("<!--")),
               len(lineas))
    actual = "\n".join(lineas[ini:fin])
    if hashlib.sha256(_norm_seccion(actual).encode("utf-8")).hexdigest() in SECCION_LEGADO_SHA:
        nuevo = lineas[:ini] + bloque.split("\n") + ([""] if fin < len(lineas) else []) + lineas[fin:]
        return "\n".join(nuevo).rstrip() + "\n", "plantilla antigua convertida en bloque gestionado"
    return None, "seccion Memoria personalizada (no se toca)"


def asegurar_lineas(path: Path, requeridas: list[str], dry_run: bool) -> list[str]:
    """Anade las lineas que falten. Lectura estricta: un archivo en ANSI no se reescribe (se informa con
    ERROR) y no corta la propagacion del resto de proyectos."""
    m = motor()
    try:
        texto, bom = m.read_text_strict(path) if path.exists() else ("", False)
    except m.CodificacionError as exc:
        return [f"ERROR {path.name}: {exc}"]
    actual = texto.splitlines()
    faltan = [linea for linea in requeridas if linea not in actual]
    if faltan and not dry_run:
        fin = "\r\n" if "\r\n" in texto else "\n"
        _escribir(path, ("\ufeff" if bom else "") + fin.join(actual + faltan) + fin)
    return [f"{path.name}: anadidas {', '.join(faltan)}"] if faltan else []


# =====================================================================
# DOCTOR
# =====================================================================
from comandos.doctor import (  # noqa: E402,F401  re-exportados: los tests y otros modulos los usan desde certeza
    USO_ETIQUETA, _hooks_exigidos, _lint_proyecto, cmd_doctor, diagnosticar_proyecto, imprimir_diagnostico)


# =====================================================================
# MONTAR Y PROPAGAR
# =====================================================================
from comandos.montar import cmd_montar  # noqa: E402,F401


def destinos_skills() -> list[Path]:
    """Devuelve los destinos de skills globales (Claude, Codex/Antigravity y Hermes si esta instalado)."""
    destinos: list[Path] = []
    vistos: set[str] = set()

    def _anadir(p: Path) -> None:
        clave = os.path.normcase(str(p.resolve(strict=False)))
        if clave not in vistos:
            vistos.add(clave)
            destinos.append(p)

    for d in DESTINOS_SKILLS:
        _anadir(d)
    local_app = os.environ.get("LOCALAPPDATA", "").strip()
    if local_app:
        hermes_local = Path(local_app) / "hermes" / "skills"
        if hermes_local.is_dir():
            _anadir(hermes_local / "productivity")
    hermes_home = Path.home() / ".hermes" / "skills"
    if hermes_home.is_dir():
        _anadir(hermes_home / "productivity")
    return destinos


def propagar_skills(dry_run: bool = False) -> list[str]:
    cambios = []
    if not SKILLS_DIR.exists():
        return cambios
    destinos = destinos_skills()
    for skill_dir in sorted(p for p in SKILLS_DIR.iterdir() if p.is_dir() and (p / "SKILL.md").exists()):
        src = skill_dir / "SKILL.md"
        for base_dst in destinos:
            dst = base_dst / skill_dir.name / "SKILL.md"
            if sha256_file(dst) != sha256_file(src):
                cambios.append(f"Sincronizada skill '{skill_dir.name}' -> {dst}")
                if not dry_run:
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(src, dst)
    return cambios


def diagnosticar_skills_globales() -> list[str]:
    avisos = []
    if not SKILLS_DIR.exists():
        return avisos
    destinos = destinos_skills()
    for skill_dir in sorted(SKILLS_DIR.iterdir()):
        src = skill_dir / "SKILL.md"
        if not skill_dir.is_dir() or not src.exists():
            continue
        for base_dst in destinos:
            dst = base_dst / skill_dir.name / "SKILL.md"
            if not dst.exists():
                avisos.append(f"Falta skill '{skill_dir.name}' en {base_dst}")
            elif sha256_file(dst) != sha256_file(src):
                avisos.append(f"Skill '{skill_dir.name}' desactualizada en {base_dst}")
    return avisos


def destinos_reglas_globales() -> list[tuple[str, Path]]:
    """Devuelve los archivos de reglas globales existentes en este equipo (Claude, Codex, Antigravity, Hermes)."""
    candidatos: list[tuple[str, Path]] = [
        ("Claude", Path.home() / ".claude" / "CLAUDE.md"),
        ("Codex", Path.home() / ".codex" / "AGENTS.md"),
        ("Antigravity", Path.home() / ".gemini" / "config" / "GEMINI.md"),
    ]
    local_app = os.environ.get("LOCALAPPDATA", "").strip()
    if local_app:
        candidatos.append(("Hermes", Path(local_app) / "hermes" / "SOUL.md"))
    candidatos.append(("Hermes (~/.hermes)", Path.home() / ".hermes" / "SOUL.md"))
    destinos: list[tuple[str, Path]] = []
    vistos: set[str] = set()
    for etiqueta, ruta in candidatos:
        if not ruta.is_file():
            continue
        clave = os.path.normcase(str(ruta.resolve(strict=False)))
        if clave not in vistos:
            vistos.add(clave)
            destinos.append((etiqueta, ruta))
    return destinos


def reglas_personales() -> Path:
    """Preferencias propias de este equipo (idioma, rutas, herramientas): fuera de git, en ~/.certeza."""
    return Path.home() / ".certeza" / "reglas-personales.md"


def bloque_reglas_globales() -> str:
    cuerpo = REGLAS_GLOBALES.read_text(encoding="utf-8").replace("\r\n", "\n").strip()
    personal = reglas_personales()
    if personal.is_file():
        extra = personal.read_text(encoding="utf-8-sig").replace("\r\n", "\n").strip()
        if extra:
            cuerpo += "\n\n" + extra
    return f"{REGLAS_INICIO}\n{cuerpo}\n{REGLAS_FIN}"


def actualizar_bloque_reglas(texto: str) -> tuple[str | None, str]:
    migrado = _migrar_marcas(texto)
    nuevo, motivo = _actualizar_bloque_reglas(migrado)
    if nuevo is None and migrado != texto:
        return migrado, "marcas del bloque de reglas globales renombradas"
    return nuevo, motivo


def _actualizar_bloque_reglas(texto: str) -> tuple[str | None, str]:
    bloque = bloque_reglas_globales()
    if REGLAS_INICIO in texto and REGLAS_FIN in texto:
        i = texto.index(REGLAS_INICIO)
        f = texto.index(REGLAS_FIN, i) + len(REGLAS_FIN)
        if texto[i:f] == bloque:
            return None, "al_dia"
        return texto[:i] + bloque + texto[f:], "bloque de reglas globales actualizado"
    base = texto.rstrip("\n")
    nuevo = (base + "\n\n" + bloque + "\n") if base else (bloque + "\n")
    return nuevo, "bloque de reglas globales anadido"


def propagar_reglas_globales(dry_run: bool = False) -> list[str]:
    cambios = []
    if not REGLAS_GLOBALES.is_file():
        return cambios
    m = motor()
    for etiqueta, ruta in destinos_reglas_globales():
        try:
            texto, bom = m.read_text_strict(ruta)
        except m.CodificacionError as exc:
            cambios.append(f"ERROR {etiqueta} ({ruta}): {exc}")
            continue
        crlf = "\r\n" in texto
        nuevo, motivo = actualizar_bloque_reglas(texto.replace("\r\n", "\n"))
        if nuevo is not None:
            if not dry_run:
                try:
                    _escribir(ruta, ("\ufeff" if bom else "") + (nuevo.replace("\n", "\r\n") if crlf else nuevo))
                except OSError as exc:  # un destino bloqueado no impide actualizar los demas, pero cuenta
                    cambios.append(f"ERROR {etiqueta} ({ruta}): no se pudo escribir ({exc})")
                    continue
            cambios.append(f"{etiqueta} ({ruta}): {motivo}")
    return cambios


def diagnosticar_reglas_globales() -> list[str]:
    avisos = []
    if not REGLAS_GLOBALES.is_file():
        return avisos
    m = motor()
    for etiqueta, ruta in destinos_reglas_globales():
        try:
            texto, _ = m.read_text_strict(ruta)
        except m.CodificacionError as exc:
            avisos.append(f"{etiqueta} ({ruta}): codificacion no valida ({exc})")
            continue
        nuevo, motivo = actualizar_bloque_reglas(texto.replace("\r\n", "\n"))
        if nuevo is not None:
            avisos.append(f"{etiqueta} ({ruta}): {motivo}")
    return avisos


def _git_en(carpeta: Path, *args: str) -> subprocess.CompletedProcess | None:
    git = buscar_ejecutable("git")
    if git is None:
        return None
    try:
        return subprocess.run([git, *args], cwd=carpeta, capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=15, env=entorno_sin_carpeta_actual())
    except (OSError, subprocess.SubprocessError):
        return None


def destrackear_mem(mem: Path, dry_run: bool) -> list[str]:
    """Saca del indice de git lo de memoria/.mem/ que .gitignore excluye pero entro antes en git.
    No borra nada del disco ni hace commit ni push: lo guarda el propio proyecto (sincronizar.sh o su chat)."""
    if not (mem / ".mem").is_dir():
        return []
    r = _git_en(mem, "ls-files", "-z", "-ci", "--exclude-standard", "--", ".mem")
    if r is None or r.returncode != 0:
        return []  # sin git, sin repositorio o git ocupado: no hay nada que hacer aqui
    rutas = [x for x in r.stdout.split("\0") if x]
    if not rutas:
        return []
    nombres = ", ".join(Path(x).name for x in rutas[:4]) + (f" y {len(rutas) - 4} mas" if len(rutas) > 4 else "")
    if dry_run:
        return [f"Se sacaran de git {len(rutas)} archivo(s) ignorados de .mem/ ({nombres}), sin borrarlos del disco"]
    r = _git_en(mem, "rm", "-q", "--cached", "--ignore-unmatch", "--", *rutas)
    if r is None or r.returncode != 0:
        err = "" if r is None else (r.stderr or r.stdout).strip()[-200:]
        return [f"AVISO: no se pudieron sacar de git {len(rutas)} archivo(s) de .mem/: {err}"]
    return [f"Sacados de git {len(rutas)} archivo(s) ignorados de .mem/ ({nombres}); siguen en disco, sin commit"]


def propagar_proyecto(carpeta: Path, dry_run: bool, con_hooks: bool = True) -> list[str]:
    mem = carpeta / "memoria"
    cambios = []
    # El id remoto va antes que el motor: un hook de una sesion abierta puede sincronizar en cuanto
    # se copia el motor nuevo, y debe encontrar ya el id (si no, crearia uno distinto).
    if not registro.remote_id_de(carpeta):
        if dry_run:
            cambios.append("Se asignara id remoto")
        else:
            try:
                rid = registro.asignar_remote_id(carpeta, legado="forzar")
                cambios.append(f"Id remoto asignado: {rid}")
            except registro.RegistroError as exc:
                cambios.append(f"ERROR id remoto: {exc}")
    if _desplegar_motor(mem, dry_run=dry_run):
        cambios.append("Actualizado memoria/mem.py")
    if (mem / "sincronizar.sh").exists() and sha256_file(mem / "sincronizar.sh") != sha256_file(PLANTILLA / "sincronizar.sh"):
        cambios.append("Actualizado memoria/sincronizar.sh")
        if not dry_run:
            _copiar(PLANTILLA / "sincronizar.sh", mem / "sincronizar.sh")
    cambios += asegurar_lineas(mem / ".gitignore", GITIGNORE_REQUERIDO, dry_run)
    cambios += asegurar_lineas(mem / ".gitattributes", GITATTRIBUTES_REQUERIDO, dry_run)
    cambios += destrackear_mem(mem, dry_run)
    if con_hooks:
        hooks_claude = fusionar_hooks_claude(carpeta, dry_run)
        cambios += hooks_claude + fusionar_hooks_antigravity(carpeta, dry_run)
        if not any(c.startswith("ERROR") for c in hooks_claude):  # un settings.json roto se avisa una sola vez
            cambios += fusionar_hook_pre_tool(carpeta, dry_run)  # solo si ya estaba; candados.json no se toca
    agents_p = carpeta / "AGENTS.md"
    if agents_p.exists():
        nuevo, motivo = _actualizar_agents(agents_p, dry_run)
        if motivo.startswith("ERROR"):
            cambios.append(motivo)
        elif nuevo is not None:
            cambios.append(f"AGENTS.md: {motivo}")
        elif "personalizada" in motivo or "desordenados" in motivo:
            cambios.append(f"AGENTS.md: {motivo}")
    return cambios


def cmd_propagar(args) -> None:
    rutas = [Path(args.proyecto).resolve()] if args.proyecto else [Path(p["ruta"]).resolve() for p in registro.cargar_proyectos()]
    etiqueta = "SIMULACION" if args.dry_run else "APLICADO"
    errores = 0
    for carpeta in rutas:
        try:
            if not (carpeta / "memoria").exists():
                print(i18n.t("cli.propagar.skip", carpeta=carpeta))
                continue
            cambios = propagar_proyecto(carpeta, args.dry_run, con_hooks=not args.sin_hooks)
            errores += sum(1 for c in cambios if c.startswith("ERROR"))
            print(i18n.t("cli.propagar.resumen", etiqueta=etiqueta, nombre=carpeta.name, n=len(cambios)))
            for c in cambios:
                print(f"  - {c}")
        except Exception as exc:
            print(f"[ERROR] {carpeta.name}: {type(exc).__name__}: {exc}")
            errores += 1
    if args.con_skills:
        sk = propagar_skills(dry_run=args.dry_run)
        print(i18n.t("cli.propagar.skills", etiqueta=etiqueta, n=len(sk)))
        for c in sk:
            print(f"  - {c}")
    if getattr(args, "con_reglas", False):
        rg = propagar_reglas_globales(dry_run=args.dry_run)
        errores += sum(1 for c in rg if c.startswith("ERROR"))
        print(i18n.t("cli.propagar.reglas", etiqueta=etiqueta, n=len(rg)))
        for c in rg:
            print(f"  - {c}")
    sys.exit(1 if errores else 0)


def cmd_propagar_skills(args) -> None:
    cambios = propagar_skills(dry_run=args.dry_run)
    print(i18n.t("cli.propagar.skills", etiqueta="SIMULACION" if args.dry_run else "APLICADO", n=len(cambios)))
    for c in cambios:
        print(f"  - {c}")


def cmd_propagar_reglas(args) -> None:
    cambios = propagar_reglas_globales(dry_run=args.dry_run)
    print(i18n.t("cli.propagar.reglas", etiqueta="SIMULACION" if args.dry_run else "APLICADO", n=len(cambios)))
    for c in cambios:
        print(f"  - {c}")
    if any(c.startswith("ERROR") for c in cambios):
        sys.exit(1)


def cmd_evaluar(args) -> None:
    cmd = [sys.executable, str(RAIZ / "evaluar.py")]
    for flag in ("benchmark", "anti_overfit", "federado", "todos", "json"):
        if getattr(args, flag):
            cmd.append("--" + flag.replace("_", "-"))
    if args.proyecto:
        cmd += ["--proyecto", args.proyecto]
    sys.exit(subprocess.run(cmd, check=False).returncode)


def cmd_estado(args) -> None:
    """`certeza estado` (alias `status`): el `mem.py estado` del propio proyecto, con su salida y su codigo."""
    carpeta = Path(args.carpeta).resolve()
    mem_py = carpeta / "memoria" / "mem.py"
    if not mem_py.is_file():
        print(i18n.t("estado.sin_memoria", carpeta=carpeta), file=sys.stderr)
        sys.exit(2)
    sys.exit(subprocess.run(orden_motor(mem_py, "estado", *(["--json"] if args.json else [])),
                            cwd=carpeta, check=False).returncode)


def cmd_pulso(args) -> None:
    import federacion

    items = federacion.generar_pulso(solo_activos_dias=args.solo_activos, limite=args.limite)
    if args.json:
        print(json.dumps({"proyectos": items, "total": len(items)}, ensure_ascii=False, indent=2))
        return
    texto = federacion.formatear_pulso(items, max_bytes=args.max_bytes)
    if args.guardar:
        dest = Path(args.guardar).expanduser().resolve()
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(texto, encoding="utf-8")
        print(i18n.t("cli.pulso.guardado", dest=dest, n=len(items), octetos=len(texto.encode("utf-8"))))
        return
    print(texto, end="")


def cmd_ask_todos(args) -> None:
    import federacion

    cobertura: dict = {}
    hits = federacion.buscar_en_todos(
        args.consulta,
        limite=args.limit,
        proyecto_filtro=args.proyecto,
        semantico=args.semantico,
        timeout_s=args.timeout,
        cobertura=cobertura,
    )
    fallidos = cobertura.get("fallidos") or []
    if args.json:
        print(json.dumps({"consulta": args.consulta, "resultados": hits, "total": len(hits),
                          "cobertura": {"parcial": bool(fallidos), "consultados": cobertura.get("consultados", 0),
                                        "fallidos": fallidos}}, ensure_ascii=False, indent=2))
        return
    if not hits:
        donde = i18n.t("cli.ask.donde_respondieron") if fallidos else i18n.t("cli.ask.donde_registrados")
        print(i18n.t("cli.ask.sin_resultados", donde=donde, consulta=args.consulta))
    for h in hits:
        sec = f" · {h['seccion']}" if h["seccion"] else ""
        hid = f" [{h['id']}]" if h["id"] else ""
        print(f"[{h['proyecto']}]{sec}{hid}")
        print(f"  {h['respuesta']}")
    if fallidos:
        print(i18n.t("cli.ask.cobertura", n=len(fallidos)))
        for f in fallidos:
            print(f"  - {f['proyecto']}: {f['motivo']}")


# =====================================================================
# CAPA SEMANTICA (modelos con revision y hash fijados)
# =====================================================================
def _check_pkg(mod_name: str) -> bool:
    try:
        __import__(mod_name)
        return True
    except Exception:
        return False


def cmd_instalar_semantico(args) -> None:
    from nube import modelos

    pkgs = ["onnxruntime", "tokenizers", "numpy", "huggingface_hub"]
    faltan = [p for p in pkgs if not _check_pkg(p)]
    if args.estado:
        print(i18n.t("cli.semantico.titulo"))
        print(i18n.t("cli.semantico.carpeta", carpeta=modelos.models_dir()))
        for p in pkgs:
            print(f"   [{'OK' if p not in faltan else i18n.t('cli.semantico.falta')}] {p}")
        for perfil, specs in modelos.PROFILES.items():
            print(i18n.t("cli.semantico.perfil", perfil=perfil))
            for s in specs:
                ok = modelos.installed(s, verify=args.verificar)
                print(i18n.t("cli.semantico.modelo", estado="OK" if ok else "--", rol=s["rol"], carpeta=s["carpeta"],
                             tamano=s["tamano"], licencia=s["licencia"]))
        if faltan:
            print(i18n.t("cli.semantico.dependencias", paquetes=" ".join(faltan)))
        return
    motor().politica_exigir_red("la instalacion de la capa semantica (descarga de modelos)")
    if faltan:
        print(i18n.t("cli.semantico.faltan", faltan=", ".join(faltan), paquetes=" ".join(faltan)))
        print(i18n.t("cli.semantico.sin_ellos"))
        sys.exit(1)
    specs = modelos.PROFILES[args.perfil]
    if args.perfil == "jina-nc":
        print(i18n.t("cli.semantico.jina"))
    print(i18n.t("cli.semantico.instalando", perfil=args.perfil, carpeta=modelos.models_dir()))
    for s in specs:
        hechos = modelos.install_from_hf(s, force=args.forzar)
        print(i18n.t("cli.semantico.descargado", carpeta=s["carpeta"], licencia=s["licencia"], n=len(hechos)))
    prueba = modelos.smoke_test({"reranker": specs[1]["carpeta"], "embedder": specs[0]["carpeta"]})
    if prueba["errores"] or not prueba["embedder"]:
        error = prueba["errores"] or i18n.t("cli.semantico.sin_embedder")
        print(i18n.t("cli.semantico.fallo_prueba", error=error))
        sys.exit(1)
    print(i18n.t("cli.semantico.prueba_ok", embedder=prueba["embedder"], reranker=prueba["reranker"]))
    if args.perfil != "completo":
        print(i18n.t("cli.semantico.uso_perfil", embedder=specs[0]["carpeta"], reranker=specs[1]["carpeta"]))


# =====================================================================
# NUBE
# =====================================================================
from comandos.nube import (  # noqa: E402,F401
    SILENCIABLES, _carpeta_de, _credenciales_ok, _destino_desde_args, _imprimir_res, _nube_configurar,
    _nube_espejo, _nube_espejo_sincronizar, _nube_estado, cmd_nube)


def _asegurar_motor(carpeta: Path) -> None:
    """El motor viene siempre de la plantilla maestra (fuente de confianza), nunca de la nube."""
    mem = carpeta / "memoria"
    if mem.exists() and not ((mem / "mem.py").exists() and (mem / "_mem_motor.py").exists()):
        _desplegar_motor(mem)
    if mem.exists():
        motor().build_index(carpeta)


# =====================================================================
# OTROS
# =====================================================================
def cmd_registrar(args) -> None:
    carpeta = Path(args.carpeta).resolve()
    registro.registrar(carpeta, tipo=args.tipo)
    if (carpeta / "memoria").exists():
        registro.asignar_remote_id(carpeta)
    print(i18n.t("cli.registrar.ok", carpeta=carpeta))


def cmd_listar(_args) -> None:
    for p in registro.cargar_proyectos():
        existe = Path(p["ruta"]).exists()
        print(i18n.t("cli.listar.linea", nombre=p["nombre"], tipo=p.get("tipo", "?"), remote_id=p.get("remote_id") or "-",
                     estado="OK" if existe else i18n.t("cli.listar.no_existe"), ruta=p["ruta"]))


def _raiz_ingesta(carpeta: str) -> Path:
    from ingesta import IngestaError

    root = Path(carpeta or ".").resolve()
    if not (root / "memoria").is_dir():
        raise IngestaError(i18n.t("cli.error.sin_memoria_ingesta", root=root))
    return root


def _imprimir_ingesta(accion: str, out: dict) -> None:
    pre = "[SIMULACION] " if out.get("dry_run") else ""
    if out.get("omitido"):
        print(f"[OMITIDO] {out['motivo']}")
        return
    if accion == "analizar":
        print(i18n.t("cli.ingerir.analizar", formato=out["formato"], fuente=out["fuente"], mensajes=out["mensajes"],
                     ruido=out["ruido"], desde=out["desde"], hasta=out["hasta"]))
        if out.get("orden_fecha"):
            print(i18n.t("cli.ingerir.orden_fecha", orden=out["orden_fecha"],
                         sufijo=i18n.t("cli.ingerir.orden_ambiguo") if out["orden_ambiguo"] else ""))
        print(i18n.t("cli.ingerir.nuevos", nuevos=out["nuevos"], ya_vistos=out["ya_vistos"], lotes=out["lotes"],
                     tokens=out["tokens_estimados"]))
        s = out["sensibles"]
        print(i18n.t("cli.ingerir.sensibles", detectados=s["detectados"] or i18n.t("cli.ingerir.ninguno"),
                     tapados=s["tapados"] or i18n.t("cli.ingerir.nada"),
                     conservados=s["conservados"] or i18n.t("cli.ingerir.nada")))
    elif accion == "preparar":
        print(i18n.t("cli.ingerir.preparar", pre=pre, fuente=out["fuente"], formato=out["formato"], modalidad=out["modo"],
                     nuevos=out["nuevos"], ya_vistos=out["ya_vistos"], ruido=out["ruido"]))
        for lote in out["lotes"]:
            print(i18n.t("cli.ingerir.lote_entrada", lote=lote))
        if out["lotes"]:
            print(i18n.t("cli.ingerir.tokens_lote", tokens=out["tokens_estimados"]))
        for t in out["transcripcion"]:
            print(i18n.t("cli.ingerir.transcripcion", ruta=t))
        print(i18n.t("cli.ingerir.tapado", tapados=out["sensibles"]["tapados"] or i18n.t("cli.ingerir.nada"),
                     conservados=out["sensibles"]["conservados"] or i18n.t("cli.ingerir.nada")))
    elif accion in ("aplicar", "consolidar-aplicar"):
        if out.get("ya_aplicado"):
            print(i18n.t("cli.ingerir.ya_aplicado", lote=out["lote"]))
            return
        print(i18n.t("cli.ingerir.aplicar", pre=pre, lote=out["lote"], validos=out["validos"], nuevos=out["nuevos"],
                     rechazados=len(out["rechazos"]), archivos=len(out["archivos"])))
        for a in out["archivos"]:
            print(f"  - {a}")
        for d in out["decisiones"]:
            print(f"  decision {d}")
        for r in out["rechazos"]:
            print(i18n.t("cli.ingerir.rechazado", indice=r["indice"], motivo=r["motivo"]))
        for c in out["conflictos"]:
            print(i18n.t("cli.ingerir.conflicto_aplicar", c=c))
    elif accion == "deshacer":
        print(i18n.t("cli.ingerir.deshacer", lote=out["lote"], restauradas=len(out["restauradas"]),
                     regeneradas=len(out["regeneradas"]), anuladas=len(out["decisiones_anuladas"]),
                     reactivadas=len(out["decisiones_reactivadas"])))
        for c in out["conflictos"]:
            print(i18n.t("cli.ingerir.conflicto_deshacer", c=c))
    elif accion == "estado":
        print(i18n.t("cli.ingerir.estado", modalidad=out["modo"], hechos=out["hechos"], rechazos=out["rechazos"]))
        for f in out["fuentes"]:
            print(i18n.t("cli.ingerir.fuente", fuente=f["fuente"], formato=f["formato"], mensajes=f["mensajes"],
                         desde=f["desde"], hasta=f["hasta"]))
        for lote in out["lotes"]:
            print(i18n.t("cli.ingerir.lote_estado", lote=lote["lote"], estado=lote["estado"], mensajes=lote["mensajes"]))
    elif accion == "consolidar":
        print(i18n.t("cli.ingerir.consolidar", pre=pre, modalidad=out["modo"], sesiones=len(out["sesiones"]),
                     con_nuevos=sum(1 for s in out["sesiones"] if s.get("nuevos")), revisar=len(out["revisar"]),
                     duplicados=len(out["duplicados"]), pendientes=len(out["pendientes"])))
        for lote in out["lotes_creados"]:
            print(i18n.t("cli.ingerir.lote_creado", lote=lote))


def cmd_ingerir(args) -> None:
    from ingesta import IngestaError, escribir, flujo

    try:
        root = _raiz_ingesta(args.carpeta)
        if args.accion in ("analizar", "preparar", "aplicar", "deshacer") and not args.objetivo:
            raise IngestaError(i18n.t("cli.error.ingerir_sin_objetivo", accion=args.accion))
        if args.accion == "analizar":
            out = flujo.analizar(root, Path(args.objetivo), args.fuente, args.fecha, args.anonimizar_pii,
                                 args.conservar_pii)
        elif args.accion == "preparar":
            out = flujo.preparar(root, Path(args.objetivo), args.modo, args.guardar_transcripcion, args.conservar_pii,
                                 args.anonimizar_pii, args.dry_run, args.fuente, args.fecha)
        elif args.accion == "aplicar":
            out = escribir.aplicar(root, args.objetivo, dry_run=args.dry_run)
        elif args.accion == "deshacer":
            out = escribir.deshacer(root, args.objetivo)
        else:
            out = flujo.estado(root)
    except (IngestaError, ValueError) as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        sys.exit(1)
    if args.json:
        print(json.dumps(out, ensure_ascii=False, indent=1))
    else:
        _imprimir_ingesta(args.accion, out)


def cmd_consolidar(args) -> None:
    from ingesta import IngestaError, flujo

    try:
        root = _raiz_ingesta(args.carpeta)
        out = flujo.consolidar(root, preparar_lotes=args.preparar, aplicar=args.aplicar, dry_run=args.dry_run,
                               disparo=args.disparo)
    except (IngestaError, ValueError) as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        sys.exit(1)
    if args.json:
        print(json.dumps(out, ensure_ascii=False, indent=1))
    else:
        _imprimir_ingesta("consolidar-aplicar" if args.aplicar else "consolidar", out)


def main() -> None:
    if sys.argv[1:2] == ["skills"]:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        import skills_catalogo

        sys.exit(skills_catalogo.cli_main(sys.argv[2:]))
    if sys.argv[1:2] in (["mcp"], ["mcp-config"]):  # entrada `certeza mcp` instalada con pip
        import mcp_config
        import mcp_server

        sys.exit((mcp_server.main if sys.argv[1] == "mcp" else mcp_config.main)(sys.argv[2:]))
    # El idioma se lee antes de montar el analizador, para que --help salga ya en ese idioma.
    previo = argparse.ArgumentParser(add_help=False)
    previo.add_argument("--lang", nargs="?", default="")
    i18n.fijar_idioma(previo.parse_known_args(sys.argv[1:])[0].lang)
    epilog = i18n.t("cli.epilogo")
    from motor._version import VERSION

    ap = argparse.ArgumentParser(prog="certeza", description=i18n.t("cli.descripcion", version=VERSION),
                                 epilog=epilog, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--version", action="version", version=f"certeza {VERSION}")
    ap.add_argument("--lang", choices=list(i18n.IDIOMAS), default="", help=i18n.t("ayuda.lang"))
    sub = ap.add_subparsers(dest="cmd", required=True, metavar="COMANDO")

    comandos.registrar(sub, "montar")
    p_r = sub.add_parser("registrar", help=i18n.t("cli.ayuda.registrar"))
    p_r.add_argument("carpeta")
    p_r.add_argument("--tipo", choices=["auto", "codigo", "general"], default="auto")
    sub.add_parser("listar", help=i18n.t("cli.ayuda.listar"))

    p_p = sub.add_parser("propagar", help=i18n.t("cli.ayuda.propagar"))
    p_p.add_argument("--proyecto", default="")
    p_p.add_argument("--sin-hooks", action="store_true", help=i18n.t("cli.ayuda.propagar.sin_hooks"))
    p_p.add_argument("--con-hooks", action="store_true", help=argparse.SUPPRESS)
    p_p.add_argument("--con-skills", action="store_true", help=i18n.t("cli.ayuda.propagar.con_skills"))
    p_p.add_argument("--con-reglas", action="store_true", help=i18n.t("cli.ayuda.propagar.con_reglas"))
    p_p.add_argument("--dry-run", action="store_true")
    sub.add_parser("propagar-skills", help=i18n.t("cli.ayuda.propagar_skills")).add_argument("--dry-run", action="store_true")
    sub.add_parser("propagar-reglas", help=i18n.t("cli.ayuda.propagar_reglas")).add_argument("--dry-run", action="store_true")

    comandos.registrar(sub, "doctor")
    p_es = sub.add_parser("estado", aliases=["status"], help=i18n.t("ayuda.estado"))
    p_es.add_argument("carpeta", nargs="?", default=".", help=i18n.t("ayuda.estado.carpeta"))
    p_es.add_argument("--json", action="store_true")
    p_ev =sub.add_parser("evaluar", help=i18n.t("cli.ayuda.evaluar"))
    for f in ("--benchmark", "--anti-overfit", "--federado", "--todos", "--json"):
        p_ev.add_argument(f, action="store_true")
    p_ev.add_argument("--proyecto", default="")

    p_pu = sub.add_parser("pulso", aliases=["pulse"], help=i18n.t("cli.ayuda.pulso"))
    p_pu.add_argument("--solo-activos", type=int, default=0, help=i18n.t("cli.ayuda.pulso.solo_activos"))
    p_pu.add_argument("--limite", type=int, default=0, help=i18n.t("cli.ayuda.pulso.limite"))
    p_pu.add_argument("--max-bytes", type=int, default=4000, help=i18n.t("cli.ayuda.pulso.max_bytes"))
    p_pu.add_argument("--guardar", default="", help=i18n.t("cli.ayuda.pulso.guardar"))
    p_pu.add_argument("--json", action="store_true")

    p_at = sub.add_parser("ask-todos", aliases=["buscar-todos", "ask-all"],
                          help=i18n.t("cli.ayuda.ask_todos"))
    p_at.add_argument("consulta", help=i18n.t("cli.ayuda.ask_todos.consulta"))
    p_at.add_argument("--limit", type=int, default=8, help=i18n.t("cli.ayuda.ask_todos.limit"))
    p_at.add_argument("--proyecto", default="", help=i18n.t("cli.ayuda.ask_todos.proyecto"))
    p_at.add_argument("--semantico", action="store_true", help=i18n.t("cli.ayuda.ask_todos.semantico"))
    p_at.add_argument("--timeout", type=float, default=15.0, help=i18n.t("cli.ayuda.ask_todos.timeout"))
    p_at.add_argument("--json", action="store_true")

    p_sem = sub.add_parser("instalar-semantico", help=i18n.t("cli.ayuda.instalar_semantico"))
    p_sem.add_argument("--perfil", choices=["completo", "ligero", "jina-nc"], default="completo")
    p_sem.add_argument("--estado", action="store_true")
    p_sem.add_argument("--verificar", action="store_true", help=i18n.t("cli.ayuda.instalar_semantico.verificar"))
    p_sem.add_argument("--forzar", action="store_true")

    comandos.registrar(sub, "nube")

    p_i = sub.add_parser("ingerir", help=i18n.t("cli.ayuda.ingerir"))
    p_i.add_argument("accion", choices=["analizar", "preparar", "aplicar", "deshacer", "estado"])
    p_i.add_argument("objetivo", nargs="?", default="", help=i18n.t("cli.ayuda.ingerir.objetivo"))
    p_i.add_argument("--carpeta", default=".", help=i18n.t("cli.ayuda.ingerir.carpeta"))
    p_i.add_argument("--modo", choices=["agente", "sin-llm"], default="agente",
                     help=i18n.t("cli.ayuda.ingerir.modo"))
    p_i.add_argument("--fuente", default="", help=i18n.t("cli.ayuda.ingerir.fuente"))
    p_i.add_argument("--fecha", default="", help=i18n.t("cli.ayuda.ingerir.fecha"))
    p_i.add_argument("--guardar-transcripcion", action="store_true",
                     help=i18n.t("cli.ayuda.ingerir.guardar_transcripcion"))
    p_i.add_argument("--conservar-pii", action="store_true", help=i18n.t("cli.ayuda.ingerir.conservar_pii"))
    p_i.add_argument("--anonimizar-pii", action="store_true", help=i18n.t("cli.ayuda.ingerir.anonimizar_pii"))
    p_i.add_argument("--dry-run", action="store_true")
    p_i.add_argument("--json", action="store_true", help=i18n.t("cli.ayuda.ingerir.json"))

    p_c = sub.add_parser("consolidar", help=i18n.t("cli.ayuda.consolidar"))
    p_c.add_argument("--carpeta", default=".")
    grupo_c = p_c.add_mutually_exclusive_group()
    grupo_c.add_argument("--preparar", action="store_true", help=i18n.t("cli.ayuda.consolidar.preparar"))
    grupo_c.add_argument("--aplicar", default="", help=i18n.t("cli.ayuda.consolidar.aplicar"))
    grupo_c.add_argument("--disparo", choices=["cierre", "umbral", "programado"], default="",
                         help=i18n.t("cli.ayuda.consolidar.disparo"))
    p_c.add_argument("--dry-run", action="store_true")
    p_c.add_argument("--json", action="store_true")
    comandos.registrar_resto(sub)  # comandos/*.py nuevos con registrar(sub) y ejecutar(args)

    args = ap.parse_args()
    if args.lang:
        i18n.fijar_idioma(args.lang)
    m = motor()
    try:
        m.politica_activar(*_raices_politica(args))
        if args.cmd == "nube" and args.accion not in _NUBE_LOCAL:
            m.politica_exigir_red(f"la nube ({args.accion})")  # air-gapped: antes de leer config ni credenciales
        if comandos.despachar(args):
            return
        {
            "registrar": cmd_registrar, "listar": cmd_listar, "propagar": cmd_propagar,
            "propagar-skills": cmd_propagar_skills, "propagar-reglas": cmd_propagar_reglas,
            "estado": cmd_estado, "status": cmd_estado, "evaluar": cmd_evaluar,
            "pulso": cmd_pulso, "pulse": cmd_pulso, "ask-todos": cmd_ask_todos, "buscar-todos": cmd_ask_todos,
            "ask-all": cmd_ask_todos, "instalar-semantico": cmd_instalar_semantico,
            "ingerir": cmd_ingerir, "consolidar": cmd_consolidar,
        }[args.cmd](args)
    except m.politica_ErrorRed as exc:
        print(f"[BLOQUEADO] {exc}", file=sys.stderr)
        sys.exit(3)


# Acciones de `nube` que no salen del equipo ni leen la configuracion o las credenciales de la nube: siguen en
# air-gapped (la guarda de sockets corta lo demas). `estado` y `resolver` no estan (B8): leen la configuracion
# efectiva, que mira credenciales y puede lanzar `gh auth token`, asi que en air-gapped se paran antes.
_NUBE_LOCAL = frozenset({"proteger", "vincular", "manifiesto", "liberar-cuarentena"})


def _raices_politica(args) -> list:
    """Proyectos a los que afecta la orden; manda la privacidad mas estricta de ellos (motor/politica.py).
    `nube subir --todos` mira todos los registrados: si uno es air-gapped, no sube ninguno (falla cerrado)."""
    raices = [getattr(args, "carpeta", "") or "."]
    try:
        if getattr(args, "proyecto", ""):
            p = registro.buscar_proyecto(args.proyecto)
            raices += [p["ruta"]] if p and p.get("ruta") else []
        if args.cmd == "nube" and getattr(args, "todos", False):
            raices += [p["ruta"] for p in registro.cargar_proyectos() if p.get("ruta")]
    except (registro.RegistroError, OSError, ValueError):
        pass  # el propio comando dara el error del registro
    return raices


if __name__ == "__main__":
    main()
