"""Fase 0, contrato: el servidor responde lo mismo que certeza en local, pregunta a pregunta.

Para los 5 corpus del duro v2 (brezo, ortzadar, klinik, solaris, academia) se monta el corpus en una carpeta, se
consulta con `mem.ask` (flujo local: build_index desde disco) y se importa el paquete de la nube del mismo corpus en un
espacio del servidor (index_verified desde bytes). Las salidas deben ser identicas en todas las preguntas.
Sin modelos (capa lexica): la parte semantica la cubre el A/B pareado del motor en Turbo CI.
"""
from __future__ import annotations

import uuid
from datetime import date

import pytest

CORPUS = ("brezo", "ortzadar", "klinik", "solaris", "academia")
HOY = date(2026, 12, 10)


def _firma(out: dict, formatear) -> tuple:
    ids, texto = formatear(out)
    return out["estado"], out.get("banda"), tuple(out.get("ids") or ()), tuple(ids), texto


@pytest.mark.parametrize("nombre", CORPUS)
def test_servidor_y_local_dan_las_mismas_respuestas(nombre, tmp_path, datos):
    import benchmark_duro
    import evaluar

    from certeza_server import almacen
    from certeza_server.motor_ref import mcp_tools, motor, paquete

    data = benchmark_duro.corpus_por_nombre(nombre, HOY)
    root = (tmp_path / nombre).resolve()
    preguntas = evaluar.montar_corpus(root, data, motor, reindex=False)
    # Lo mismo que sube el agente: datos de memoria/ (los de la nube), AGENTS.md y los .docx de documentos/.
    archivos = {}
    for f in sorted(root.rglob("*")):
        rel = f.relative_to(root).as_posix()
        if f.is_file() and ".mem" not in f.relative_to(root).parts and almacen.ruta_valida(rel):
            archivos[rel] = f.read_bytes()
    nube, _ = paquete.read_local(root)
    assert set(nube) <= set(archivos)
    eid = str(uuid.uuid4())
    almacen.crear_espacio(datos, eid)
    esp = almacen.Espacio(datos, eid)
    esp.importar(paquete.pack(archivos))
    distintas = []
    for p in preguntas:
        local = _firma(motor.ask(root, p["pregunta"]), mcp_tools.formatear_ask)
        servidor = _firma(motor.ask_ctx(esp.contexto(), p["pregunta"]), mcp_tools.formatear_ask)
        if local != servidor:
            distintas.append((p["pregunta"], local[:4], servidor[:4]))
    indexadas_srv = {r[0] for r in esp.conn.execute("SELECT path FROM files")}
    indexadas_loc = {r[0] for r in motor.connect(motor.index_path(root)).execute("SELECT path FROM files")}
    assert indexadas_srv == indexadas_loc, "mismos archivos en el indice"
    assert not distintas, f"{len(distintas)}/{len(preguntas)} distintas en {nombre}: {distintas[:3]}"
    assert len(preguntas) > 20
