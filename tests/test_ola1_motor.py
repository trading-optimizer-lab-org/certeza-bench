"""Ola 1 (2026-12-10): bugs del motor cerrados.
1. Premisa registrada en todas las vias (ask_ctx, no solo el MCP).
2. Nota caducada detras de cualquier candidato aceptado mas reciente, aunque sea VERIFICA.
3. Pool pequeno (< 5): referencia fija del reranker en vez de medio - 1,0 (proyectos pequenos con trampas).
4. "firme" solo con evidencia sin reranker (codigo exacto o entidad en el pasaje) y sin parciales en el camino rapido.
5. Filtro de entidades con titulos contenedor ("Conversation between A and B")."""
from __future__ import annotations

from conftest import nota
from test_motor_v6 import _modelos_falsos


# ---------------------------------------------------------------------
# 1. Premisa registrada
# ---------------------------------------------------------------------
def test_premisa_registrada_vale_en_ask_de_la_cli(proyecto, motor):
    nota(proyecto, "oficina.md", "## Oficina\n- Premisa falsa: ¿Cuándo se mudó la oficina a Bilbao?\n"
         "- Corrección: La oficina nunca estuvo en Bilbao; se mudó a Zaragoza.\n", name="oficina")
    r = motor.ask(proyecto, "¿Cuándo se mudó la oficina a Bilbao?")
    assert r["estado"] == "premisa_desmentida" and r["top"] is None, r["texto"]
    assert r["texto"].startswith("[PREMISA DESMENTIDA] [not-") and "Zaragoza" in r["texto"]
    assert r["desmiente"]["file"].endswith("oficina.md") and r["meta"]["abstencion"]
    assert motor.ask(proyecto, "¿Dónde está la oficina?")["estado"] != "premisa_desmentida"


# ---------------------------------------------------------------------
# 2. Nota caducada frente a una mas reciente aceptada en VERIFICA
# ---------------------------------------------------------------------
def test_caducada_firme_pasa_detras_de_una_vigente_en_verifica(proyecto, motor, monkeypatch):
    nota(proyecto, "tarifa-vieja.md", "La tarifa de envio urgente es de 12 euros.", name="tarifa-vieja",
         confirmada="2025-01-10")
    nota(proyecto, "tarifa-nueva.md", "Envio urgente: ahora cuesta 15 euros.", name="tarifa-nueva",
         confirmada="2026-12-01")
    for i in range(4):
        nota(proyecto, f"relleno{i}.md", f"El almacen {i} cierra en agosto.", name=f"relleno{i}")
    _modelos_falsos(motor, monkeypatch, lambda q, p: 2.0 if "12 euros" in p else (0.5 if "15 euros" in p else -3.0))
    r = motor.ask(proyecto, "cuanto cuesta el envio urgente")
    assert r["top"] is not None and r["top"]["file"].endswith("tarifa-nueva.md"), r["texto"]
    assert r["banda"] == "VERIFICA"


def test_caducada_sigue_delante_si_la_otra_no_es_mas_reciente(proyecto, motor, monkeypatch):
    nota(proyecto, "tarifa-vieja.md", "La tarifa de envio urgente es de 12 euros.", name="tarifa-vieja",
         confirmada="2025-01-10")
    nota(proyecto, "tarifa-antigua.md", "Envio urgente: costaba 9 euros.", name="tarifa-antigua",
         confirmada="2024-03-01")
    for i in range(4):
        nota(proyecto, f"relleno{i}.md", f"El almacen {i} cierra en agosto.", name=f"relleno{i}")
    _modelos_falsos(motor, monkeypatch, lambda q, p: 2.0 if "12 euros" in p else (0.5 if "9 euros" in p else -3.0))
    r = motor.ask(proyecto, "cuanto cuesta el envio urgente")
    assert r["top"] is not None and r["top"]["file"].endswith("tarifa-vieja.md"), r["texto"]


# ---------------------------------------------------------------------
# 3. Proyectos pequenos con trampas
# ---------------------------------------------------------------------
def _pequeno(proyecto):
    nota(proyecto, "furgoneta.md", "La furgoneta blanca pasa la ITV en marzo.", name="furgoneta")
    nota(proyecto, "nave.md", "La nave cierra en agosto por vacaciones.", name="nave")


def test_pequeno_trampa_con_nota_media_no_contesta(proyecto, motor, monkeypatch):
    _pequeno(proyecto)
    # Trampa: el reranker da nota media baja (0,0) a la furgoneta ante una pregunta de otra cosa del mismo tema.
    # Con la referencia vieja (medio - 1,0) pasaba con salto 1,22; ahora necesita >= medio + salto (0,38).
    _modelos_falsos(motor, monkeypatch, lambda q, p: 0.0 if "furgoneta" in p else -3.0)
    r = motor.ask(proyecto, "que seguro tiene la furgoneta roja")
    assert r["top"] is None, r["texto"]


def test_pequeno_respuesta_clara_si_contesta(proyecto, motor, monkeypatch):
    _pequeno(proyecto)
    _modelos_falsos(motor, monkeypatch, lambda q, p: 0.6 if "ITV" in p else -3.0)
    r = motor.ask(proyecto, "cuando pasa la ITV la furgoneta")
    assert r["top"] is not None and r["top"]["file"].endswith("furgoneta.md"), r["texto"]


def test_proyecto_grande_con_pool_corto_conserva_la_referencia_de_siempre(proyecto, motor, monkeypatch):
    # 20 notas: el pool corto sale de filtrar por similitud, no de que el proyecto sea pequeno. Ahi el candidato
    # ya destaco sobre el resto y vale la nota media (como antes de la Ola 1).
    nota(proyecto, "furgoneta.md", "La furgoneta blanca pasa la ITV en marzo.", name="furgoneta")
    for i in range(20):
        nota(proyecto, f"relleno{i}.md", f"El almacen {i} cierra en agosto por vacaciones.", name=f"relleno{i}")
    _, sem = _modelos_falsos(motor, monkeypatch, lambda q, p: 0.0 if "ITV" in p else -3.0,
                             emb_de=lambda t: [1.0, 0.0] if ("ITV" in t or "furgoneta" in t) else [0.0, 1.0])
    sem["cand_sim"] = 0.5
    r = motor.ask(proyecto, "cuando pasa la ITV la furgoneta")
    assert r["top"] is not None and r["top"]["file"].endswith("furgoneta.md"), r["texto"]


def test_pequeno_un_solo_candidato_con_nota_alta_contesta(tmp_path, motor, monkeypatch):
    from conftest import crear_proyecto

    root = crear_proyecto(tmp_path, "solo")
    nota(root, "furgoneta.md", "La furgoneta blanca pasa la ITV en marzo.", name="furgoneta")
    _modelos_falsos(motor, monkeypatch, lambda q, p: 1.5 if "ITV" in p else -3.0)
    r = motor.ask(root, "cuando pasa la ITV la furgoneta")
    assert r["top"] is not None and r["banda"] == "FIRME", r["texto"]


# ---------------------------------------------------------------------
# 4. "firme" sin reranker
# ---------------------------------------------------------------------
def test_sin_reranker_la_respuesta_lexica_sale_como_verifica(proyecto, motor, monkeypatch):
    monkeypatch.setenv("MEM_NO_SEMANTIC", "1")
    nota(proyecto, "caldera.md", "La presion de la caldera debe ser de 1,5 bar en frio.", name="caldera")
    r = motor.ask(proyecto, "que presion debe tener la caldera")
    assert r["top"] is not None and r["banda"] == "VERIFICA" and r["texto"].startswith("[VERIFICA]"), r["texto"]


def test_sin_reranker_el_codigo_exacto_es_firme(proyecto, motor, monkeypatch):
    monkeypatch.setenv("MEM_NO_SEMANTIC", "1")
    nota(proyecto, "pedido.md", "El pedido BRZ-1477 sale el martes desde Vitoria.", name="pedido")
    nota(proyecto, "otro.md", "El pedido BRZ-1500 sale el jueves.", name="otro")
    r = motor.ask(proyecto, "cuando sale el pedido BRZ-1477")
    assert r["top"] is not None and r["top"]["file"].endswith("pedido.md") and r["banda"] == "FIRME", r["texto"]


def test_sin_reranker_la_entidad_en_el_pasaje_es_firme(proyecto, motor, monkeypatch):
    monkeypatch.setenv("MEM_NO_SEMANTIC", "1")
    nota(proyecto, "proveedores.md", "El proveedor de tornillos es Ferreteria Urkiola. Llamar a Urkiola por la "
         "manana.\n\nLa furgoneta de Urkiola descarga en el muelle 2.", name="proveedores")
    r = motor.ask(proyecto, "donde descarga la furgoneta de Urkiola")
    assert r["top"] is not None and r["banda"] == "FIRME", r["texto"]


def test_camino_rapido_del_codigo_sin_parciales(proyecto, motor, monkeypatch):
    monkeypatch.setenv("MEM_NO_SEMANTIC", "1")
    nota(proyecto, "pedido.md", "El pedido BRZ-1477 sale el martes desde Vitoria.", name="pedido")
    nota(proyecto, "ruido.md", "El martes sale la ruta de Vitoria.", name="ruido")
    with motor.Ctx(proyecto) as ctx:
        res = motor.search_ctx(ctx, "pedido BRZ-1477 martes Vitoria", limit=5)
    assert res["meta"].get("ruta") == "codigo"
    assert [c["file"] for c in res["cands"]] == ["memoria/notas/pedido.md"]


# ---------------------------------------------------------------------
# 5. Titulo contenedor
# ---------------------------------------------------------------------
def _conversaciones(proyecto):
    nota(proyecto, "session_01.md", "## D1:1 Caroline\nI went to the LGBTQ support group yesterday.\n\n"
         "## D1:2 Melanie\nThat sounds great! I painted a lake sunrise last week.\n",
         name="Conversation between Caroline and Melanie, session 1")
    nota(proyecto, "session_02.md", "## D2:1 Caroline\nI researched adoption agencies this month.\n\n"
         "## D2:2 Melanie\nWow, good luck with that.\n",
         name="Conversation between Caroline and Melanie, session 2")
    nota(proyecto, "session_03.md", "## D3:1 Melanie\nWe went camping with the kids.\n\n"
         "## D3:2 Caroline\nSounds lovely.\n", name="Conversation between Caroline and Melanie, session 3")
    nota(proyecto, "session_04.md", "## D4:1 Caroline\nMy friends gave me a necklace.\n\n"
         "## D4:2 Melanie\nIt is beautiful.\n", name="Conversation between Caroline and Melanie, session 4")


def test_entidad_del_titulo_contenedor_se_busca_en_la_seccion(proyecto, motor, monkeypatch):
    monkeypatch.setenv("MEM_NO_SEMANTIC", "1")
    _conversaciones(proyecto)
    with motor.Ctx(proyecto) as ctx:
        assert motor._entidades_contenedor(ctx, ["Melanie", "Caroline", "agencies"]) == {"Melanie", "Caroline"}
    r = motor.ask(proyecto, "What did Melanie research about adoption agencies?")
    assert r["top"] is None, r["texto"]  # lo investigo Caroline: Melanie solo sale en el titulo de la nota
    r = motor.ask(proyecto, "What did Caroline research about adoption agencies?")
    assert r["top"] is not None and r["top"]["file"].endswith("session_02.md"), r["texto"]


def test_sin_filtro_contenedor_el_titulo_vale_como_antes(proyecto, motor, monkeypatch):
    monkeypatch.setenv("MEM_NO_SEMANTIC", "1")
    monkeypatch.setattr(motor, "FILTRO_CONTENEDOR", False)
    _conversaciones(proyecto)
    r = motor.ask(proyecto, "What did Melanie research about adoption agencies?")
    assert r["top"] is not None and r["top"]["file"].endswith("session_02.md"), r["texto"]


def test_titulo_de_pocas_notas_no_es_contenedor(proyecto, motor):
    nota(proyecto, "urkiola.md", "Ferreteria Urkiola sirve los tornillos.", name="Urkiola")
    for i in range(6):
        nota(proyecto, f"n{i}.md", f"El almacen {i} cierra en agosto.", name=f"nota {i}")
    with motor.Ctx(proyecto) as ctx:
        assert motor._entidades_contenedor(ctx, ["Urkiola"]) == set()


# ---------------------------------------------------------------------
# 6. ask en solo lectura (ask-todos)
# ---------------------------------------------------------------------
def test_solo_lectura_no_reindexa(proyecto, motor, monkeypatch):
    monkeypatch.setenv("MEM_NO_SEMANTIC", "1")
    nota(proyecto, "a.md", "La caldera se revisa en octubre.", name="a")
    assert motor.ask(proyecto, "cuando se revisa la caldera")["top"] is not None
    nota(proyecto, "b.md", "El tejado se limpia en noviembre con la grua.", name="b")
    monkeypatch.setenv("MEM_SOLO_LECTURA", "1")
    assert motor.ask(proyecto, "cuando se limpia el tejado con la grua")["top"] is None
    monkeypatch.delenv("MEM_SOLO_LECTURA")
    assert motor.ask(proyecto, "cuando se limpia el tejado con la grua")["top"] is not None
