"""Pruebas de la capa federada del Meta-Harness: `pulso` y `ask-todos`."""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import federacion
import registro
from conftest import RAIZ, crear_proyecto, nota


def _registrar(root: Path, tipo: str = "general") -> dict:
    return registro.registrar(root, tipo=tipo)


def test_pulso_ordena_activos_reales_antes_de_plantillas_y_respeta_tope(tmp_path):
    p_real = crear_proyecto(tmp_path, "proyecto-real")
    (p_real / "memoria" / "estado.md").write_text(
        "# proyecto-real · estado\n\nÚltima revisión: 2026-12-08.\n\n"
        "## En curso\n- Despliegue de pagos listo en staging.\n\n"
        "## Siguiente\n- Activar webhooks en produccion.\n",
        encoding="utf-8",
    )
    p_nuevo = crear_proyecto(tmp_path, "proyecto-nuevo")
    (p_nuevo / "memoria" / "estado.md").write_text(
        "# proyecto-nuevo · estado\n\n## En curso\n- Proyecto inicializado con `certeza`.\n",
        encoding="utf-8",
    )
    p_roto = tmp_path / "no-existe"
    entries = [
        _registrar(p_nuevo),
        _registrar(p_real, tipo="codigo"),
        {"nombre": "fantasma", "ruta": str(p_roto), "tipo": "general", "remote_id": "fantasma-000001"},
    ]

    items = federacion.generar_pulso(proyectos=entries)
    assert [i["nombre"] for i in items] == ["proyecto-real", "proyecto-nuevo", "fantasma"]
    assert items[0]["actualizado"] == "2026-12-08"
    assert "Despliegue de pagos" in items[0]["resumen"]
    assert "Activar webhooks" in items[0]["siguiente"]
    assert items[2]["existe"] is False

    md = federacion.formatear_pulso(items, max_bytes=350)
    assert len(md.encode("utf-8")) <= 480
    assert "proyecto-real" in md


def test_pulso_refleja_estado_de_nube(tmp_path):
    p = crear_proyecto(tmp_path, "con-nube")
    mem_dir = p / "memoria" / ".mem"
    mem_dir.mkdir(parents=True, exist_ok=True)
    (mem_dir / "nube-sync.json").write_text(json.dumps({"ultimo_ok": "2026-12-01T10:00:00"}), encoding="utf-8")
    (mem_dir / "nube-pendiente").write_text("{}", encoding="utf-8")  # el marcador real de mem.py
    it = federacion.extraer_pulso_proyecto({"nombre": "con-nube", "ruta": str(p), "tipo": "general"})
    assert it["nube"] == "pendiente"

    (mem_dir / "nube-sync.json").write_text(
        json.dumps({"ultimo_error": {"accion": "retenido_secretos"}}), encoding="utf-8"
    )
    it2 = federacion.extraer_pulso_proyecto({"nombre": "con-nube", "ruta": str(p), "tipo": "general"})
    assert it2["nube"] == "retenido:retenido_secretos"


def test_ask_todos_busca_en_paralelo_y_filtra_abstenciones(tmp_path):
    p1 = crear_proyecto(tmp_path, "alfa")
    nota(p1, "infra.md", "# Infraestructura\n\n## Servidor\nEl conector corre en Oracle Always Free Madrid 3.\n")
    p2 = crear_proyecto(tmp_path, "beta")
    nota(p2, "cocina.md", "# Recetas\n\n## Postres\nLa tarta de queso lleva 400 gramos de mascarpone.\n")

    entries = [_registrar(p1), _registrar(p2)]
    hits = federacion.buscar_en_todos("Oracle Madrid", proyectos=entries)
    assert len(hits) == 1
    assert hits[0]["proyecto"] == "alfa"
    assert "Oracle" in hits[0]["respuesta"]

    hits_filtrado = federacion.buscar_en_todos("Oracle Madrid", proyecto_filtro="beta", proyectos=entries)
    assert hits_filtrado == []

    hits_vacio = federacion.buscar_en_todos("termino_inexistente_xyz_999", proyectos=entries)
    assert hits_vacio == []


def test_cli_pulso_y_ask_todos_json(tmp_path):
    p = crear_proyecto(tmp_path, "demo")
    (p / "memoria" / "estado.md").write_text(
        "# demo · estado\n\n## En curso\n- Motor de facturacion operativo.\n\n## Siguiente\n- Probar PDF.\n",
        encoding="utf-8",
    )
    nota(p, "facturas.md", "# Facturas\n\n## IVA\nEl tipo de IVA general aplicado es el 21 por ciento.\n")
    _registrar(p)

    env = dict(os.environ)
    r_pulso = subprocess.run(
        [sys.executable, str(RAIZ / "certeza.py"), "pulso", "--json"],
        capture_output=True, text=True, encoding="utf-8", env=env, check=True,
    )
    data = json.loads(r_pulso.stdout)
    assert data["total"] == 1
    assert data["proyectos"][0]["nombre"] == "demo"

    r_ask = subprocess.run(
        [sys.executable, str(RAIZ / "certeza.py"), "ask-todos", "IVA general", "--json"],
        capture_output=True, text=True, encoding="utf-8", env=env, check=True,
    )
    ask_data = json.loads(r_ask.stdout)
    assert ask_data["total"] == 1
    assert ask_data["resultados"][0]["proyecto"] == "demo"
    assert "21" in ask_data["resultados"][0]["respuesta"]


# ---------------------------------------------------------------------
# Ranking justo en ask-todos
# ---------------------------------------------------------------------
def _ask_falso(monkeypatch, respuestas: dict[str, dict]):
    """Sustituye la llamada a `mem.py ask --json`: devuelve el JSON fijado para cada carpeta."""

    def run(cmd, cwd=None, **kw):
        return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(respuestas[Path(cwd).name]), stderr="")

    monkeypatch.setattr(federacion.subprocess, "run", run)


def _json_ask(capa: str, pasaje: str, score: float, titulo: str = "Nota", seccion: str = "", **top) -> dict:
    return {"meta": {"capa": capa, "abstencion": None}, "pasaje": pasaje,
            "top": {"id": "n-1", "title": titulo, "section": seccion, "file": "memoria/notas/x.md",
                    "score": score, **top}}


def test_ask_todos_descarta_lexica_parcial_ruidosa_y_guarda_origen_stale_y_cita(tmp_path, monkeypatch):
    ruido = crear_proyecto(tmp_path, "ruido")
    casi = crear_proyecto(tmp_path, "casi")
    limpio = crear_proyecto(tmp_path, "limpio")
    _ask_falso(monkeypatch, {
        # 2 de 5 palabras: ruido entre proyectos -> fuera aunque su BM25 sea enorme.
        "ruido": _json_ask("lexica-parcial", "El precio por hora del transporte de palets es de 40 EUR.", 90.0),
        # le falta solo "precio": se rescata, pero en el ultimo tier.
        "casi": _json_ask("lexica-parcial", "La mano de obra del taller se cobra a 38 EUR la hora.", 6.7),
        "limpio": _json_ask("lexica", "Precio por hora de mano de obra en el taller: 41 EUR.", 1.2,
                            origen="and", stale=True, cita_anulada=False),
    })
    entries = [_registrar(ruido), _registrar(casi), _registrar(limpio)]

    hits = federacion.buscar_en_todos("precio por hora de la mano de obra del taller", proyectos=entries)

    assert [h["proyecto"] for h in hits] == ["limpio", "casi"]
    assert hits[0]["origen"] == "and" and hits[0]["stale"] is True and hits[0]["cita_anulada"] is False
    assert hits[0]["cobertura"] == 1.0
    assert hits[1]["capa"] == "lexica-parcial" and hits[1]["cobertura"] == 0.8


def test_proyecto_pequeno_con_dato_exacto_gana_a_grande_con_bm25_inflado(tmp_path, monkeypatch):
    grande = crear_proyecto(tmp_path, "grande")
    pequeno = crear_proyecto(tmp_path, "pequeno")
    _ask_falso(monkeypatch, {
        "grande": _json_ask("lexica", "El proveedor de cajas de plastico del almacen de Getafe entrega cada 3 dias.",
                            27.8, titulo="Almacen Getafe", seccion="Proveedor de cajas", origen="or"),
        "pequeno": _json_ask("lexica", "Las cajas de carton reforzado para bicicletas las compramos a Cartonajes Ibarra.",
                             2.1, titulo="Proveedores del taller", seccion="Carton reforzado", origen="or"),
    })
    entries = [_registrar(grande), _registrar(pequeno)]

    hits = federacion.buscar_en_todos("proveedor de cajas de carton reforzado para bicicletas", proyectos=entries)

    assert hits[0]["proyecto"] == "pequeno"
    assert hits[0]["cobertura"] > hits[1]["cobertura"]
    assert hits[1]["score"] > hits[0]["score"], "el BM25 del grande es mayor y aun asi pierde"


def test_clave_ranking_limpieza_tier_y_score_semantico_comparable():
    q = federacion.tokens_contenido("horario de la clinica los sabados")
    anulada = {"capa": "hibrida", "origen": "semantica", "score": 9.0, "cita_anulada": True,
               "titulo": "Horario", "seccion": "", "respuesta": "La clinica abre los sabados."}
    lexica = {"capa": "lexica", "origen": "and", "score": 50.0, "titulo": "Horario", "seccion": "",
              "respuesta": "La clinica abre los sabados de 9 a 13."}
    sem_alto = {"capa": "hibrida", "origen": "semantica", "score": 4.0, "titulo": "Agenda", "seccion": "",
                "respuesta": "Fin de semana: solo por la manana."}
    sem_bajo = {"capa": "hibrida", "origen": "semantica", "score": 1.0, "titulo": "Horario clinica", "seccion": "",
                "respuesta": "La clinica abre los sabados."}
    sem_viejo = {**sem_alto, "score": 8.0, "stale": True}
    orden = sorted([anulada, lexica, sem_bajo, sem_alto, sem_viejo],
                   key=lambda h: federacion._clave_ranking_federado(h, q), reverse=True)

    assert orden[-1] is anulada, "una cita anulada siempre va la ultima"
    assert orden[:3] == [sem_alto, sem_bajo, sem_viejo], "cross-encoder: manda no-stale y luego el score"
    assert orden[3] is lexica, "una hibrida va antes que una lexica"


def test_tokens_contenido_quita_tildes_stopwords_y_plurales():
    assert federacion.tokens_contenido("¿Qué días se riegan las tomateras?") == {"dia", "riegan", "tomatera"}
    assert federacion.tokens_contenido("proveedores clases") == federacion.tokens_contenido("proveedor clase")


# ---------------------------------------------------------------------
# Linea Resumen y uso real en pulso
# ---------------------------------------------------------------------
def test_linea_resumen_explicita_tiene_prioridad():
    base = "# P · estado\n\n## En curso\n- Cliente ACME debe 12.300 EUR.\n\n"
    for linea in ("Resumen: Cobros al dia, sin cifras.", "- Resumen: Cobros al dia, sin cifras.",
                  "**Resumen:** Cobros al dia, sin cifras.", "- **Resumen**: Cobros al dia, sin cifras."):
        _, resumen, _ = federacion._extraer_secciones_estado(base + linea + "\n")
        assert resumen == "Cobros al dia, sin cifras.", linea

    _, resumen, siguiente = federacion._extraer_secciones_estado(
        base + "## Resumen\n- Facturacion estable.\n\n## Siguiente\n- Cerrar trimestre.\n")
    assert resumen == "Facturacion estable."
    assert siguiente == "Cerrar trimestre."

    _, resumen, _ = federacion._extraer_secciones_estado(base)
    assert "ACME" in resumen, "sin linea Resumen se mantiene el comportamiento anterior"


PLANTILLA_MONTAR = ("# X · estado\n\nMáximo 4 KB. Se reescribe entero al cerrar tarea. Última revisión: 2026-12-08.\n\n"
                    "## En curso\n- Proyecto inicializado con `certeza`.\n\n## Siguiente\n- Definir objetivo y primeras tareas.\n")


def test_actividad_clasifica_vivo_solo_notas_y_sin_uso(tmp_path):
    sin_uso = crear_proyecto(tmp_path, "sin-uso")
    (sin_uso / "memoria" / "estado.md").write_text(PLANTILLA_MONTAR, encoding="utf-8")
    aun_no = crear_proyecto(tmp_path, "aun-no")
    (aun_no / "memoria" / "estado.md").write_text("# E\n\n## En curso\n- Aún no hay estado de trabajo.\n",
                                                  encoding="utf-8")
    solo_notas = crear_proyecto(tmp_path, "solo-notas", extra_dirs=["docs"])
    (solo_notas / "docs" / "guia.md").write_text("# Guia\n", encoding="utf-8")
    con_lecc = crear_proyecto(tmp_path, "con-lecciones")
    (con_lecc / "memoria" / "lecciones.md").write_text("# L\n- 2026-12-01: probar antes.\n", encoding="utf-8")
    con_dec = crear_proyecto(tmp_path, "con-decisiones")
    (con_dec / "memoria" / "decisiones.jsonl").write_text('{"id": "d-1"}\n\n', encoding="utf-8")

    for p in (sin_uso, aun_no):
        act = federacion.actividad_proyecto(p)
        assert act["uso"] == "sin-uso" and act["mtime_real"] == 0.0 and act["estado_real"] is False, p.name
    act = federacion.actividad_proyecto(solo_notas)
    assert (act["uso"], act["notas"]) == ("solo-notas", 1) and act["mtime_real"] > 0
    nota(solo_notas, "otra.md", "# Otra\n")
    assert federacion.actividad_proyecto(solo_notas)["notas"] == 2, "MEMORY.md no cuenta, las notas si"
    act = federacion.actividad_proyecto(con_lecc)
    assert (act["uso"], act["lecciones"]) == ("vivo", 1)
    act = federacion.actividad_proyecto(con_dec)
    assert (act["uso"], act["decisiones"]) == ("vivo", 1)
    assert federacion.actividad_proyecto(tmp_path / "no-existe")["uso"] == "sin-uso"


def test_caso_index_estado_plantilla_pero_estado_pc_real_es_vivo(tmp_path):
    p = crear_proyecto(tmp_path, "Index")
    (p / "memoria" / "estado.md").write_text(PLANTILLA_MONTAR, encoding="utf-8")
    (p / "memoria" / "estado-pc.md").write_text(
        "# Estado de la linea PC\n\nSe reescribe al cerrar cada sesion. Maximo 40 lineas.\nActualizado: 2026-11-23.\n\n"
        "## En qué punto está\n\n- Web real publicada con todos los comparadores.\n", encoding="utf-8")

    act = federacion.actividad_proyecto(p)
    assert act["uso"] == "vivo" and act["estado_real"] is True and act["estados_reales"] == ["estado-pc.md"]
    it = federacion.extraer_pulso_proyecto({"nombre": "Index", "ruta": str(p)})
    assert it["uso"] == "vivo"
    assert it["actividad"] == {"decisiones": 0, "notas": 0, "lecciones": 0, "estado_real": True}
    assert "Web real publicada" in it["resumen"]


def test_pulso_solo_activos_excluye_sin_uso_y_usa_mtime_real(tmp_path):
    vivo = crear_proyecto(tmp_path, "vivo")
    (vivo / "memoria" / "estado.md").write_text("# V\n\n## En curso\n- Migrando facturas.\n", encoding="utf-8")
    plantilla = crear_proyecto(tmp_path, "plantilla")  # recien creado, pero sin uso real
    viejo = crear_proyecto(tmp_path, "viejo")
    nota_vieja = nota(viejo, "dato.md", "# Dato\n")
    hace_30d = time.time() - 30 * 86400
    os.utime(nota_vieja, (hace_30d, hace_30d))
    entries = [_registrar(plantilla), _registrar(viejo), _registrar(vivo)]

    assert [i["nombre"] for i in federacion.generar_pulso(solo_activos_dias=7, proyectos=entries)] == ["vivo"]
    todos = federacion.generar_pulso(proyectos=entries)
    assert [i["nombre"] for i in todos] == ["vivo", "viejo", "plantilla"]
    assert [i["uso"] for i in todos] == ["vivo", "solo-notas", "sin-uso"]


def test_formatear_pulso_colapsa_sin_uso_en_una_linea(tmp_path):
    vivo = crear_proyecto(tmp_path, "vivo")
    (vivo / "memoria" / "estado.md").write_text("# V\n\nResumen: Todo en marcha.\n", encoding="utf-8")
    a, b = crear_proyecto(tmp_path, "aaa"), crear_proyecto(tmp_path, "bbb")
    entries = [_registrar(vivo), _registrar(a), _registrar(b),
               {"nombre": "fantasma", "ruta": str(tmp_path / "no-existe")}]

    items = federacion.generar_pulso(proyectos=entries)
    md = federacion.formatear_pulso(items)
    lineas = md.strip().splitlines()
    assert "- **vivo**" in md and "Todo en marcha." in md
    assert "- **fantasma**" in md, "un proyecto sin carpeta se sigue detallando"
    assert lineas[-1] == "- *Sin uso aun (2)*: bbb, aaa."
    assert "**aaa**" not in md

    solo_plantillas = federacion.formatear_pulso(federacion.generar_pulso(proyectos=entries[1:3]))
    assert "- **aaa**" in solo_plantillas and "Sin uso aun" not in solo_plantillas

    corto = federacion.formatear_pulso(items, max_bytes=200)
    assert corto.strip().splitlines()[-1].startswith("- *Sin uso aun (2)*")


def test_pulso_json_incluye_uso_y_actividad(tmp_path):
    p = crear_proyecto(tmp_path, "demo")
    nota(p, "a.md", "# A\n")
    _registrar(p)
    r = subprocess.run([sys.executable, str(RAIZ / "certeza.py"), "pulso", "--json"],
                       capture_output=True, text=True, encoding="utf-8", env=dict(os.environ), check=True)
    item = json.loads(r.stdout)["proyectos"][0]
    assert item["uso"] == "solo-notas"
    assert item["actividad"] == {"decisiones": 0, "notas": 1, "lecciones": 0, "estado_real": False}


# ---------------------------------------------------------------------
# Benchmark federado
# ---------------------------------------------------------------------
def test_benchmark_federado_mide_proyecto_dato_y_abstencion():
    spec = importlib.util.spec_from_file_location("evaluar_fed", RAIZ / "evaluar.py")
    ev = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ev)

    r = ev.ejecutar_benchmark_federado()

    assert (r["n_respondibles"], r["n_trampas"]) == (8, 2)
    assert r["proyecto_1_pct"] == 100.0 and r["dato_pct"] == 100.0, r["fallos"]
    assert r["abstencion_pct"] == 100.0, r["fallos"]
    assert r["prohibidos_colados"] == 0


def test_limpiar_linea_no_se_come_versiones():
    assert federacion._limpiar_linea("0.16.615 en revision de la tienda") == "0.16.615 en revision de la tienda"
    assert federacion._limpiar_linea("- tarea pendiente") == "tarea pendiente"
    assert federacion._limpiar_linea("* otra") == "otra"
    assert federacion._limpiar_linea("• punto") == "punto"
    assert federacion._limpiar_linea("1. primero") == "primero"
    assert federacion._limpiar_linea("2) segundo") == "segundo"
