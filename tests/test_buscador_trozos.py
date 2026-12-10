"""Buscador v5: trozos con solape y contexto, pool hibrido unico ordenado por el reranker, variantes
lexicas generales, pasaje mejorado y evaluador con aciertos/erroneas/abstenciones y trampas del mismo tema."""
import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest

from conftest import crear_proyecto, nota

RAIZ = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def ev():
    spec = importlib.util.spec_from_file_location("evaluar_trozos", RAIZ / "evaluar.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ---------------------------------------------------------------------
# Troceo
# ---------------------------------------------------------------------
def _texto_largo(n: int = 14) -> str:
    return " ".join(f"La frase numero {i} habla de la pieza {i * 7} y de su revision anual en el taller." for i in range(n))


def test_trozos_cubren_todo_el_texto_con_solape(motor):
    texto = _texto_largo()
    assert len(texto) > 1000
    trozos = motor.chunk_body(texto)
    assert len(trozos) >= 3
    assert all(len(t) <= motor.SEM_CHUNK_CHARS for t in trozos)
    palabras = set(texto.split())
    assert palabras == set(" ".join(trozos).split()), "ninguna palabra queda fuera"
    for a, b in zip(trozos, trozos[1:]):
        assert a.split()[-1] in b.split()[:40] or set(a.split()[-12:]) & set(b.split()[:20]), "hay solape"
        assert texto.find(b) >= 0, "cada trozo empieza en palabra completa"


def test_cada_trozo_lleva_titulo_descripcion_y_seccion(motor):
    trozos = motor.chunk_texts("manual-taller", "Normas del taller mecanico", "Revisiones", _texto_largo())
    assert len(trozos) >= 3
    assert all(t.startswith("manual taller. Normas del taller mecanico. Revisiones. ") for t in trozos)


def test_seccion_corta_es_un_solo_trozo(motor):
    assert motor.chunk_texts("n", "", "", "texto breve") == ["n. texto breve"]


# ---------------------------------------------------------------------
# Lexica: singular/plural y numeros escritos
# ---------------------------------------------------------------------
def test_variantes_generales(motor):
    assert "vehículo" in motor.word_variants("vehículos")
    assert "proveedores" in motor.word_variants("proveedor")
    assert "6" in motor.word_variants("seis") and "seis" in motor.word_variants("6")
    assert motor.word_variants("2026") == ["2026"]


def test_busqueda_encuentra_plural_y_numero_en_letra(proyecto, motor):
    nota(proyecto, "flota.md", "Los vehículos de reparto pasan la revisión cada 6 meses.", name="flota")
    assert motor.search_docs(proyecto, "revisión vehículo")[0]["file"].endswith("flota.md")
    assert motor.search_docs(proyecto, "revisión cada seis meses")[0]["file"].endswith("flota.md")


@pytest.mark.parametrize("consulta,esperado", [
    ("FRA_271 pendiente", True), ("dec-abcdef123456", True), ("version v1.2.3", True), ("matricula 4821 MNB", True),
    ("despacho 2.14 contraseña", False), ("derrama de 1.240 EUR", True), ("informe de 2026", False),
    ("horario de la tienda", False),
])
def test_identificadores_exactos(motor, consulta, esperado):
    assert motor._tiene_codigo(consulta, motor.tokenize_query(consulta)) is esperado


# ---------------------------------------------------------------------
# Pasaje
# ---------------------------------------------------------------------
def test_pasaje_de_decision_prefiere_la_linea_decision(motor):
    body = "Decisión: Usar la nube propia para copias\nDescartado: Usar la nube externa para copias\nPor qué: Copias mas baratas en la nube propia"
    terms = {"nube", "copias"}
    assert motor.extract_passage(body, "", terms).startswith("Decisión:")


def test_pasaje_da_menos_peso_a_palabras_del_titulo(motor):
    body = "Las tarifas de la tarifa general cambian en enero.\nEl envio urgente cuesta 14,50 EUR."
    p = motor.extract_passage(body, "", {"tarifa", "envio", "urgente"}, head="tarifa tarifa")
    assert "14,50" in p


def test_pasaje_sale_de_la_mencion_real_de_la_entidad(proyecto, motor):
    relleno = " ".join(f"La revisión de la furgoneta número {i} fue favorable y sin incidencias." for i in range(12))
    nota(proyecto, "flota.md", f"## Furgonetas\n{relleno}\nFenoyar tiene asignada la unidad 7731 KLP desde marzo; "
                               "lo confirmó Fenoyar por teléfono.\n", name="flota")
    nota(proyecto, "turnos.md", "El lunes entra Fenoyar a las 7 y el martes a las 8.", name="turnos")
    assert len(relleno) > 600
    r = motor.ask(proyecto, "revisión furgoneta de Fenoyar")
    assert r["top"] and "7731" in r["pasaje"], r["texto"]


# ---------------------------------------------------------------------
# Pool hibrido unico ordenado por el reranker (modelos falsos)
# ---------------------------------------------------------------------
def _modelos_falsos(motor, monkeypatch, pares: list):
    np = pytest.importorskip("numpy")

    def emb(ctx, texts, batch_size=1):
        return np.array([[1.0, 0.0] if ("zeta" in t or "apertura nueva" in t) else [0.0, 1.0] for t in texts],
                        dtype=np.float32)

    def rerank(ctx, ps):
        pares.extend(ps)
        return [2.0 if "zeta" in p else -1.5 for _, p in ps]

    sem = {"np": np, "name": "falso", "q_prefix": "", "p_prefix": "", "cand_sim": 0.5, "confirm_sim": 0.6,
           "strong_sim": 0.9, "solo_sim": 0.8, "solo_margin": 0.2, "solo_z": 2.5, "key": "falso@1"}
    rer = {"name": "rer-falso", "high": 1.0, "mid": -0.22, "gap": 0.6}
    monkeypatch.setattr(motor, "get_semantic_ctx", lambda cfg=None: sem)
    monkeypatch.setattr(motor, "get_reranker_ctx", lambda cfg=None: rer)
    monkeypatch.setattr(motor, "embed_texts", emb)
    monkeypatch.setattr(motor, "rerank_pairs", rerank)


def test_el_reranker_manda_sobre_la_coincidencia_lexica(proyecto, motor, monkeypatch):
    nota(proyecto, "vieja.md", "El horario de apertura nueva de la tienda vieja era de 9 a 14.", name="vieja")
    relleno = " ".join(f"Parrafo de relleno {i} sobre el inventario y los pedidos del almacen." for i in range(14))
    nota(proyecto, "nueva.md", f"{relleno}\nzeta: la tienda abre de 10 a 20.", name="nueva")
    pares: list = []
    _modelos_falsos(motor, monkeypatch, pares)
    meta: dict = {}
    res = motor.search_docs(proyecto, "horario de apertura nueva", meta_out=meta)
    assert [r["file"].rsplit("/", 1)[-1] for r in res] == ["nueva.md"], "el lexico flojo ya no va delante ni pasa el umbral"
    assert meta["capa"] == "hibrida"
    pasaje_nueva = next(p for _, p in pares if "zeta" in p)
    assert "Parrafo de relleno 0 " not in pasaje_nueva, "al reranker va solo el mejor trozo, no la seccion entera"
    assert len(pares) <= motor.RERANK_BUDGET


def test_un_codigo_exacto_no_carga_el_reranker(proyecto, motor, monkeypatch):
    nota(proyecto, "pagos.md", "La factura FRA_271 queda pendiente de abono hasta enero.", name="pagos")
    pares: list = []
    _modelos_falsos(motor, monkeypatch, pares)
    meta: dict = {}
    res = motor.search_docs(proyecto, "FRA_271 pendiente", meta_out=meta)
    assert res and res[0]["file"].endswith("pagos.md")
    assert meta.get("ruta") == "codigo" and pares == []


def test_todo_por_debajo_del_umbral_se_abstiene(proyecto, motor, monkeypatch):
    nota(proyecto, "a.md", "El horario de apertura de la tienda es de 9 a 14.", name="a")
    pares: list = []
    _modelos_falsos(motor, monkeypatch, pares)
    meta: dict = {}
    assert motor.search_docs(proyecto, "horario de apertura", meta_out=meta) == []
    assert "reranker" in meta["abstencion"]


# ---------------------------------------------------------------------
# Descripcion desde MEMORY.md
# ---------------------------------------------------------------------
def test_nota_sin_descripcion_toma_la_de_memory_md(proyecto, motor):
    nota(proyecto, "almacen.md", "Texto sin pistas del tema.", name="almacen")
    assert motor.search_docs(proyecto, "quelbrino") == []
    idx = proyecto / "memoria" / "notas" / "MEMORY.md"
    idx.write_text("# Indice\n- [Almacen](almacen.md) — pedidos de quelbrino y estanterias\n", encoding="utf-8")
    assert motor.search_docs(proyecto, "quelbrino")[0]["file"].endswith("almacen.md")


# ---------------------------------------------------------------------
# Evaluador
# ---------------------------------------------------------------------
def _mem_falso(respuestas):
    return SimpleNamespace(boot_check=lambda root: {"total_bytes": 100, "total_kb": 0.1},
                           data_files=lambda root: ([], []), ask=lambda root, pregunta: respuestas[pregunta])


def _resp(doc, pasaje):
    if doc is None:
        return {"texto": "Sin resultados.", "top": None, "resultados": [], "pasaje": "", "meta": {"capa": "ninguna"}}
    return {"texto": f"[{doc['id']}] x: {pasaje}", "top": doc, "resultados": [doc], "pasaje": pasaje,
            "meta": {"capa": "lexica"}}


def test_esperado_en_lista_acepta_cualquier_documento(ev, tmp_path):
    b = {"id": "not-b", "file": "memoria/notas/b.md", "title": "b"}
    mem = _mem_falso({"q": _resp(b, "dato 7")})
    r = ev.evaluar_preguntas(tmp_path, mem, [{"pregunta": "q", "esperado": ["a.md", "b.md"]},
                                             {"pregunta": "q", "doc": ["a.md", "b.md"], "dato": "dato 7"}])
    assert r["respondibles"]["documento_1_pct"] == 100.0 and r["respondibles"]["dato_pct"] == 100.0


def test_aciertos_erroneas_y_abstenciones_por_separado(ev, tmp_path):
    a = {"id": "not-a", "file": "memoria/notas/a.md", "title": "a"}
    otro = {"id": "not-o", "file": "memoria/notas/o.md", "title": "o"}
    mem = _mem_falso({"bien": _resp(a, "14,50"), "mal": _resp(otro, "nada"), "mudo": _resp(None, "")})
    preg = [{"pregunta": q, "doc": "a.md", "dato": "14,50"} for q in ("bien", "mal", "mudo")]
    rp = ev.evaluar_preguntas(tmp_path, mem, preg)["respondibles"]
    assert (rp["aciertos_n"], rp["erroneas_n"], rp["abstenciones_n"]) == (1, 1, 1)


def test_trampas_del_mismo_tema_apartan_el_documento_y_lo_restauran(ev, tmp_path):
    root = crear_proyecto(tmp_path, "p")
    p = nota(root, "tarifas.md", "El envio urgente nacional cuesta 14,50 EUR.", name="tarifas")
    nota(root, "otra.md", "El envio ordinario tarda tres dias.", name="otra")
    original = p.read_text(encoding="utf-8")
    mem = ev.cargar_modulo_mem(ev.PLANTILLA_MEM)
    preg = [{"pregunta": "precio envio urgente", "doc": "tarifas.md", "dato": "14,50"},
            {"pregunta": "plazo envio ordinario", "doc": "otra.md", "dato": "tres dias"},
            {"tipo": "cambio", "pregunta": "x", "doc": "dec-1", "dato": "y"}]
    (root / "memoria" / "estado.md").write_text("# Estado\n- El ordinario tarda tres dias.\n", encoding="utf-8")
    tt = ev.evaluar_trampas_tema(root, mem, preg)
    assert tt["n"] == 1, "se salta la del dato repetido en otro archivo y la de decisiones"
    assert tt["abstencion_pct"] == 100.0
    assert p.read_text(encoding="utf-8") == original
