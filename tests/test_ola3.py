"""Ola 3 y Ola 4 del optimizador (2026-12-11): medida de retirada sin fugas y piezas del motor tras su interruptor."""
import importlib.util
import json
import sys
from pathlib import Path

import pytest

from conftest import crear_proyecto, nota

RAIZ = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def ev():
    spec = importlib.util.spec_from_file_location("evaluar_ola3", RAIZ / "evaluar.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ---------------------------------------------------------------------------------------------------------------
# G1: medida de retirada sin fugas
# ---------------------------------------------------------------------------------------------------------------
def test_retirada_no_elige_preguntas_con_el_dato_en_una_decision_vigente(ev, tmp_path):
    root = crear_proyecto(tmp_path, "p")
    nota(root, "tarifas.md", "La limpieza dental cuesta 45 EUR.", name="tarifas")
    nota(root, "otra.md", "El envio ordinario tarda tres dias.", name="otra")
    dec = {"id": "dec-aaaa11112222", "date": "2026-12-01", "decision": "La limpieza dental pasa a 45 EUR",
           "discarded": "", "why": "subida de costes", "status": "active"}
    (root / "memoria" / "decisiones.jsonl").write_text(json.dumps(dec) + "\n", encoding="utf-8")
    mem = ev.cargar_modulo_mem(ev.PLANTILLA_MEM)
    preg = [{"pregunta": "precio limpieza", "doc": "tarifas.md", "dato": "45 EUR"},
            {"pregunta": "plazo ordinario", "doc": "otra.md", "dato": "tres dias"}]
    el = ev.elegibles_retirada(root, mem, preg)
    assert [p["pregunta"] for p, _ in el] == ["plazo ordinario"]


def test_retirada_no_elige_preguntas_con_el_dato_en_un_docx(ev, tmp_path):
    sys.path.insert(0, str(RAIZ))
    from duro.comun import docx

    root = crear_proyecto(tmp_path, "p")
    nota(root, "tarifas.md", "La limpieza dental cuesta 45 EUR.", name="tarifas")
    docs = root / "memoria" / "documentos"
    docs.mkdir(parents=True, exist_ok=True)
    (docs / "tarifas.docx").write_bytes(docx([("h1", "Tarifas"), ("p", "Limpieza dental: 45 EUR")]))
    mem = ev.cargar_modulo_mem(ev.PLANTILLA_MEM)
    assert ev.elegibles_retirada(root, mem, [{"pregunta": "precio limpieza", "doc": "tarifas.md",
                                              "dato": "45 EUR"}]) == []


def test_retirada_salta_preguntas_con_un_documento_que_no_se_aparta(ev, tmp_path):
    root = crear_proyecto(tmp_path, "p")
    nota(root, "horarios.md", "La Sede Norte cierra a las 15:00 en verano.", name="horarios")
    mem = ev.cargar_modulo_mem(ev.PLANTILLA_MEM)
    preg = [{"pregunta": "cierre sede norte verano", "doc": ["horarios.md", "dec-0ff4a947c5f8"], "dato": "15:00"}]
    assert ev.elegibles_retirada(root, mem, preg) == []
    preg[0]["doc"] = ["horarios.md"]
    assert len(ev.elegibles_retirada(root, mem, preg)) == 1


# ---------------------------------------------------------------------------------------------------------------
# Ola 3: piezas del motor (funciones puras)
# ---------------------------------------------------------------------------------------------------------------
def test_unidad_contada_exige_numero_junto_al_nombre(motor):
    assert motor.unidad_pedida(None, "cuantos metros cuadrados tiene la nave") == "metros"
    assert not motor.cumple_unidad("La nave tiene dos ventanas grandes.", "metros")
    assert motor.cumple_unidad("La nave mide 120 metros cuadrados.", "metros")
    assert motor.cumple_unidad("Superficie: 120m2", "metros")
    assert motor.cumple_unidad("Cada lunes hay dos jornadas de guardia.", "dias")
    assert motor.cumple_unidad("| Curso | Dias |\n| A | 3 |", "dias")
    assert motor.unidad_pedida(None, "cuanto cuesta la limpieza") == ""
    assert motor.unidad_pedida(None, "cuantas personas eventuales se ficharon") == ""


def test_persona_exige_nombre_propio_u_organizacion(motor):
    assert motor.pide_persona("quien arreglo BRZ-1423")
    assert not motor.cumple_persona("BRZ-1423: el icono se quedaba gris tras actualizar.", "quien arreglo BRZ-1423")
    assert motor.cumple_persona("El fallo lo arreglo Telmo Arriaga en la 2.6.3.", "quien arreglo BRZ-1423")
    assert motor.cumple_persona("Lo lleva la gestoria del barrio.", "quien lleva las nominas")
    assert not motor.pide_persona("cuando se arreglo BRZ-1423")


def test_importe_v2_y_sin_fecha(motor):
    assert motor.subtipo_pedido("cual es la cuota del gimnasio") == "importe"
    assert motor.subtipo_pedido("que sueldo cobra el practico") == "importe"
    assert motor.subtipo_pedido("cuando se paga la nomina") == ""
    assert motor.subtipo_pedido("desde que banco pagamos las nominas") == ""
    assert motor.subtipo_pedido("fianza dos mensualidades") == ""
    assert motor.subtipo_pedido("quien cobra la cuota") == ""


def test_premisa_v2_sin_no_niega_y_se_retira_desmiente(motor):
    q = "cuanto tarda en sincronizar el modo sin conexion del icono"
    p = "Se retira el modo sin conexion del icono; la extension ya no guarda sesiones sin red"
    assert motor.premisa_desmentida(q, p)
    assert not motor.premisa_desmentida("cuando se aplazo la reunion", "La reunion se aplazo al lunes.")


def test_fuente_pedida_ordena_esa_fuente(motor):
    f = motor.fuente_pedida("Cuanto cuesta la primera visita segun la agenda de tarifas")
    assert f == ["agenda", "tarifas"]
    assert motor.es_fuente({"file": "memoria/documentos/agenda-tarifas.docx", "title": "agenda-tarifas"}, f)
    assert not motor.es_fuente({"file": "memoria/decisiones.jsonl", "title": "Subida de tarifas"}, f)


def test_zona_gris_compacta_agrupa_por_nota(motor, monkeypatch):
    monkeypatch.setattr(motor, "GRIS_COMPACTA_ON", True)
    cands = [{"id": "not-1", "file": "a.md", "title": "a", "section": "S1", "pasaje": "x 1"},
             {"id": "not-2", "file": "a.md", "title": "a", "section": "S2", "pasaje": "x 2", "marcas": " [REVISAR:40d]"},
             {"id": "not-3", "file": "b.md", "title": "b", "section": "b", "pasaje": "y"}]
    assert motor._texto_zona_gris(cands).splitlines() == [
        "[ZONA GRIS]", "1. a", "   [not-1] S1: x 1", "   [not-2] S2 [REVISAR:40d]: x 2", "2. [not-3] b: y"]


# ---------------------------------------------------------------------------------------------------------------
# Ola 4: conversaciones (ideas 18 y 19)
# ---------------------------------------------------------------------------------------------------------------
def _conversacion(n=10):
    turnos = []
    for i in range(1, n + 1):
        quien = "Caroline" if i % 2 else "Melanie"
        texto = "I ran a charity race last weekend." if i == 3 else f"Turno numero {i} sobre cosas varias."
        turnos.append(f"## D1:{i} {quien}\n{texto}\n")
    return "\n".join(turnos)


def test_contexto_del_turno_anterior_solo_en_conversaciones(motor, monkeypatch):
    raw = "---\nname: Conversation between Caroline and Melanie, session 1\n---\n" + _conversacion()
    monkeypatch.setattr(motor, "CONVERSACION_CONTEXTO_ON", False)
    assert not any("Responde a:" in d["body"] for d in motor._docs_for_file(Path("."), "memoria/notas/s.md", "nota", raw, {}))
    monkeypatch.setattr(motor, "CONVERSACION_CONTEXTO_ON", True)
    docs = motor._docs_for_file(Path("."), "memoria/notas/s.md", "nota", raw, {})
    assert "Responde a:" not in docs[0]["body"]
    assert "Responde a: D1:3 Caroline: I ran a charity race last weekend." in docs[3]["body"]
    largo = "---\nname: Manual\n---\n" + "\n".join(f"## Parte {i}\n" + "texto largo " * 60 for i in range(10))
    assert not any("Responde a:" in d["body"] for d in motor._docs_for_file(Path("."), "memoria/notas/m.md", "nota", largo, {}))


def test_hablante_el_turno_de_otro_no_vale(motor, tmp_path):
    root = crear_proyecto(tmp_path, "p")
    nota(root, "session_01.md", _conversacion(), name="Conversation between Caroline and Melanie, session 1")
    nota(root, "otra.md", "## Parte A\nMelanie corre.\n## Parte B\nCaroline nada.", name="otra")
    with motor.Ctx(root) as ctx:
        fila = ctx.conn.execute("SELECT id, kind, file, section FROM docs WHERE section = 'D1:3 Caroline'").fetchone()
        c = {"id": fila[0], "kind": fila[1], "file": fila[2], "section": fila[3]}
        assert motor._hablantes(ctx, c["file"]) == {"Caroline", "Melanie"}
        assert motor.otro_hablante(ctx, c, "What did Melanie run last weekend?", "I ran a charity race last weekend.")
        assert not motor.otro_hablante(ctx, c, "What did Caroline run last weekend?", "I ran a charity race last weekend.")
        assert not motor.otro_hablante(ctx, c, "What did Caroline tell Melanie?", "I ran a charity race.")
        assert not motor.otro_hablante(ctx, c, "What did Melanie run?", "Melanie, I ran a charity race.")
        otra = ctx.conn.execute("SELECT file FROM docs WHERE file LIKE '%otra.md'").fetchone()[0]
        assert motor._hablantes(ctx, otra) == set()
