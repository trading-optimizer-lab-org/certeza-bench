"""Arquitectura v6 del motor: seis pilares generales (sin reglas de ningun proyecto ni de ninguna pregunta):
1. pasaje guiado por el trozo que prefiere el reranker,
2. multi-salto de 1 enlace ([[nota]], [texto](nota.md), dec-xxxx),
3. consultas en otro idioma que la memoria (raiz comun y nota alta),
4. erratas y consultas muy largas,
5. vigencia (nota caducada frente a vigente firme) y formatos de numeros, ordinales y matriculas,
6. vectores calculados al indexar (sin arranque en frio)."""
from __future__ import annotations

import sqlite3

import pytest

from conftest import nota


def _modelos_falsos(motor, monkeypatch, nota_de, emb_de=None):
    """Embedder de 2 dimensiones y reranker cuya nota sale de `nota_de(consulta, pasaje)`."""
    np = pytest.importorskip("numpy")
    vistos: list = []

    def emb(ctx, texts, batch_size=1):
        f = emb_de or (lambda t: [1.0, 0.0])
        return np.array([f(t) for t in texts], dtype=np.float32)

    def rerank(ctx, pares):
        vistos.extend(pares)
        return [nota_de(q, p) for q, p in pares]

    sem = {"np": np, "name": "falso", "q_prefix": "", "p_prefix": "", "cand_sim": -1.0, "confirm_sim": 0.6,
           "strong_sim": 0.9, "solo_sim": 0.8, "solo_margin": 0.2, "solo_z": 2.5, "key": "falso@1"}
    rer = {"name": "rer-falso", "high": 1.0, "mid": -0.22, "gap": 0.6}
    monkeypatch.setattr(motor, "get_semantic_ctx", lambda cfg=None: sem)
    monkeypatch.setattr(motor, "get_reranker_ctx", lambda cfg=None: rer)
    monkeypatch.setattr(motor, "embed_texts", emb)
    monkeypatch.setattr(motor, "rerank_pairs", rerank)
    return vistos, sem


def _relleno(n: int, tema: str = "la nave") -> str:
    frases = ["Se barre {t} cada tarde al cerrar.", "Las llaves de {t} estan en recepcion.",
              "El turno de noche revisa {t} antes de irse.", "Los visitantes firman al entrar en {t}.",
              "Hay extintores junto a cada puerta de {t}.", "El cartel de horarios de {t} se cambia en enero."]
    return "\n".join(f"- {frases[i % len(frases)].format(t=tema)} Linea {i}." for i in range(n))


# ---------------------------------------------------------------------
# 1. Pasaje guiado por el trozo que prefiere el reranker
# ---------------------------------------------------------------------
def test_pasaje_sale_del_trozo_que_prefiere_el_reranker(proyecto, motor, monkeypatch):
    cuerpo = ("- La caldera debe marcar en verde el piloto de la caldera al encender.\n" + _relleno(14, "la sala")
              + "\n- Presion correcta: 1,5 bar en frio.\n" + _relleno(6, "el patio"))
    nota(proyecto, "caldera.md", cuerpo, name="caldera")
    nota(proyecto, "otra.md", "El patio se riega los lunes.", name="otra")
    nota(proyecto, "tercera.md", "La furgoneta pasa la revision en marzo.", name="tercera")
    nota(proyecto, "cuarta.md", "Las facturas se archivan por trimestre.", name="cuarta")
    _modelos_falsos(motor, monkeypatch, lambda q, p: 2.0 if "1,5 bar" in p else (0.5 if "caldera" in p else -3.0))
    r = motor.ask(proyecto, "que presion debe marcar la caldera")
    assert r["top"] is not None and "1,5 bar" in r["pasaje"], r["texto"]


def test_sin_modelos_el_pasaje_no_cambia(proyecto, motor):
    cuerpo = "- La caldera debe marcar en verde el piloto de la caldera.\n" + _relleno(14) + "\n- Presion: 1,5 bar."
    nota(proyecto, "caldera.md", cuerpo, name="caldera")
    r = motor.ask(proyecto, "que presion debe marcar la caldera")
    assert r["top"] is not None and "piloto" in r["pasaje"], r["texto"]


def test_en_foco_reconoce_lineas_dentro_del_trozo(motor):
    foco = motor._palabras("Presion correcta: 1,5 bar en frio. Se barre la nave cada tarde.")
    assert motor._en_foco("- **Presion correcta**: 1,5 bar en frio.", foco)
    assert not motor._en_foco("La caldera debe marcar en verde.", foco)


# ---------------------------------------------------------------------
# 2. Multi-salto por enlaces
# ---------------------------------------------------------------------
def _corpus_enlaces(proyecto):
    nota(proyecto, "obra-faro.md", "El proveedor de la obra Faro es [[talleres-ubago]] desde marzo.", name="obra-faro")
    nota(proyecto, "talleres-ubago.md", "Telefono de contacto: 600 111 222. Atienden de 8 a 15.", name="talleres-ubago")
    _relleno_notas(proyecto)


def _relleno_notas(proyecto, n: int = 4):
    temas = ["La nave cierra en agosto por vacaciones.", "Las facturas se archivan por trimestre.",
             "El patio se riega los lunes.", "La furgoneta pasa la revision en marzo.", "El cafe se compra los viernes."]
    for i in range(n):
        nota(proyecto, f"relleno{i}.md", temas[i % len(temas)], name=f"relleno{i}")


def _nota_enlaces(q, p):
    if "600 111 222" in p:
        return 2.0 if "obra Faro" in p or "obra-faro" in p else 0.0
    return 0.5 if "Faro" in p else -3.0


def test_multisalto_trae_el_dato_de_la_nota_enlazada(proyecto, motor, monkeypatch):
    _corpus_enlaces(proyecto)
    _modelos_falsos(motor, monkeypatch, _nota_enlaces)
    r = motor.ask(proyecto, "telefono del proveedor de la obra Faro")
    assert r["top"] is not None and r["top"]["file"].endswith("talleres-ubago.md"), r["texto"]
    assert "600 111 222" in r["pasaje"] and "(vía " in r["texto"], r["texto"]


def test_multisalto_no_salta_si_el_puente_ya_lo_tiene_todo(proyecto, motor, monkeypatch):
    _corpus_enlaces(proyecto)
    vistos, _ = _modelos_falsos(motor, monkeypatch, _nota_enlaces)
    r = motor.ask(proyecto, "proveedor de la obra Faro")
    assert r["top"] is not None and r["top"]["file"].endswith("obra-faro.md"), r["texto"]
    assert not any(p.startswith("obra-faro") for _, p in vistos)  # ningun destino puntuado con el puente delante


def test_multisalto_sigue_un_id_de_decision(proyecto, motor, monkeypatch):
    dec = motor.add_decision(proyecto, "Proveedor de embalaje", "Cajas de carton doble a 0,42 euros la unidad.",
                             "Precio cerrado para todo el ano.")
    nota(proyecto, "almacen.md", f"El embalaje del almacen sigue {dec['id']}.", name="almacen")
    _relleno_notas(proyecto)
    _modelos_falsos(motor, monkeypatch,
                    lambda q, p: (2.0 if "almacen" in p else 0.0) if "0,42" in p else (0.5 if "almacen" in p else -3.0))
    r = motor.ask(proyecto, "cuanto cuestan las cajas del almacen")
    assert r["top"] is not None and r["top"]["id"] == dec["id"] and "0,42" in r["pasaje"], r["texto"]


# ---------------------------------------------------------------------
# 3. Consulta en otro idioma que la memoria
# ---------------------------------------------------------------------
def _corpus_es(proyecto):
    nota(proyecto, "almacen.md", "El almacen Norte abre a las 7 de la manana y cierra a las 15 para los repartos.",
         name="almacen")
    nota(proyecto, "turnos.md", "Los turnos de la tienda se reparten cada lunes con la lista de la semana.",
         name="turnos")
    nota(proyecto, "pagos.md", "Las facturas de los proveedores se pagan el dia 5 de cada mes por transferencia.",
         name="pagos")


def test_idioma_de_consulta_y_de_corpus(proyecto, motor):
    _corpus_es(proyecto)
    assert motor.idioma("What time does the North warehouse open?") == "en"
    assert motor.idioma("¿A qué hora abre el almacén?") == "es"
    assert motor.idioma("almacen Norte") == ""
    with motor.Ctx(proyecto) as ctx:
        assert motor.idioma_corpus(ctx) == "es"
        assert motor._cognado(ctx, "North") and not motor._cognado(ctx, "Kowalczyk")


def test_palabra_inglesa_con_raiz_comun_no_bloquea(proyecto, motor):
    _corpus_es(proyecto)
    r = motor.ask(proyecto, "What time does the North warehouse open?")
    assert "North" not in (r["meta"].get("abstencion") or ""), r["texto"]


def test_nombre_ausente_en_el_mismo_idioma_sigue_bloqueando(proyecto, motor):
    _corpus_es(proyecto)
    r = motor.ask(proyecto, "a que hora abre el almacen de Kowalczyk")
    assert r["top"] is None and "Kowalczyk" in r["meta"]["abstencion"], r["texto"]


def test_nombre_ausente_en_otro_idioma_exige_nota_alta(proyecto, motor, monkeypatch):
    _corpus_es(proyecto)
    nota_rer = {"v": 0.3}
    _modelos_falsos(motor, monkeypatch, lambda q, p: nota_rer["v"] if "almacen" in p else -3.0)
    r = motor.ask(proyecto, "What time does the Kowalczyk warehouse open?")
    assert r["top"] is None and "Kowalczyk" in r["meta"]["abstencion"], r["texto"]
    nota_rer["v"] = 1.5
    r = motor.ask(proyecto, "What time does the Kowalczyk warehouse open?")
    assert r["top"] is not None and r["top"]["file"].endswith("almacen.md"), r["texto"]


def test_dias_en_ingles_no_son_nombres_ausentes(proyecto, motor):
    _corpus_es(proyecto)
    with motor.Ctx(proyecto) as ctx:
        assert motor._nombres_ausentes(ctx, "who prepares the shifts on Monday") == []


# ---------------------------------------------------------------------
# 4. Erratas y consultas extremas
# ---------------------------------------------------------------------
def test_distancia_con_trasposicion(motor):
    assert motor._distancia("alojamiento", "alojamineto", 2) == 1
    assert motor._distancia("factura", "factira", 1) == 1
    assert motor._distancia("factura", "fractura", 1) == 1
    assert motor._distancia("factura", "frutas", 1) == 2


def test_errata_se_corrige_con_el_vocabulario_de_la_memoria(proyecto, motor):
    nota(proyecto, "web.md", "El alojamiento web cuesta 20 euros al mes y se renueva en mayo.", name="web")
    nota(proyecto, "otra.md", "La nave cierra en agosto por vacaciones.", name="otra")
    with motor.Ctx(proyecto) as ctx:
        assert motor.corregir_erratas(ctx, "cuanto cuesta el alojamineto web") == {"alojamineto": "alojamiento"}
        assert motor.corregir_erratas(ctx, "cuanto cuesta el alojamiento web") == {}
        assert motor.corregir_erratas(ctx, "que dice Alojamineto") == {}  # con mayuscula es un nombre: no se toca
        assert motor.corregir_erratas(ctx, "cuanto cuesta el submarino") == {}  # nada parecido en la memoria
    r = motor.ask(proyecto, "cuanto cuesta el alojamineto web")
    assert r["top"] is not None and "20 euros" in r["pasaje"], r["texto"]
    assert r["meta"].get("erratas") == {"alojamineto": "alojamiento"}


def test_consulta_larga_usa_sus_palabras_raras_en_la_capa_lexica(proyecto, motor):
    nota(proyecto, "furgoneta.md", "La furgoneta blanca pasa la inspeccion tecnica cada octubre en el taller.",
         name="furgoneta")
    for i in range(6):
        nota(proyecto, f"relleno{i}.md", f"Hoy toca revisar la lista numero {i} de tareas pendientes de la semana.",
             name=f"relleno{i}")
    q = ("hola perdona que te moleste otra vez hoy con esto pero necesito saber por favor cuando pasa la furgoneta "
         "blanca la inspeccion tecnica porque tengo que revisar la lista de tareas de la semana")
    with motor.Ctx(proyecto) as ctx:
        toks = motor.tokenize_query(q)
        clave = motor.tokens_clave(ctx, toks)
    assert len(toks) > motor.LEX_MAX_TOKENS and len(clave) <= motor.LEX_CLAVE_TOKENS
    assert {"furgoneta", "inspeccion"} <= set(clave)
    r = motor.ask(proyecto, q)
    assert r["top"] is not None and r["top"]["file"].endswith("furgoneta.md"), r["texto"]


def test_consulta_telegrafica(proyecto, motor):
    nota(proyecto, "furgoneta.md", "La furgoneta blanca pasa la inspeccion tecnica cada octubre.", name="furgoneta")
    nota(proyecto, "otra.md", "La nave cierra en agosto por vacaciones.", name="otra")
    r = motor.ask(proyecto, "inspeccion furgoneta")
    assert r["top"] is not None and "octubre" in r["pasaje"], r["texto"]


# ---------------------------------------------------------------------
# 5. Vigencia y formatos
# ---------------------------------------------------------------------
@pytest.mark.parametrize("tok,esperada", [
    ("1500", "1.500"), ("1.500", "1500"), ("treinta", "30"), ("cien", "100"), ("doscientos", "200"),
    ("mil", "1000"), ("primero", "1º"), ("3ª", "tercera"), ("monday", "lunes"), ("twenty", "20"),
])
def test_variantes_de_numeros_ordinales_y_dias(motor, tok, esperada):
    assert esperada in motor.word_variants(tok)


def test_anos_no_llevan_punto_de_miles(motor):
    assert "2.026" not in motor.word_variants("2026")


def test_numero_compuesto_escrito(motor):
    assert "35" in motor.tokenize_query("treinta y cinco cajas")
    assert motor.numeros_compuestos("noventa y nueve") == "99"


@pytest.mark.parametrize("texto,consulta", [
    ("El alquiler sube a 1.500 euros desde enero.", "alquiler 1500 euros"),
    ("El alquiler sube a 1500 euros desde enero.", "alquiler 1.500 euros"),
    ("Quedo 2º en la carrera de empresas.", "segundo puesto carrera empresas"),
    ("El pedido trae treinta cajas de carton.", "pedido de 30 cajas"),
])
def test_formatos_equivalentes_encuentran_la_nota(proyecto, motor, texto, consulta):
    nota(proyecto, "dato.md", texto, name="dato")
    nota(proyecto, "otra.md", "La nave cierra en agosto por vacaciones.", name="otra")
    res = motor.search_docs(proyecto, consulta)
    assert res and res[0]["file"].endswith("dato.md"), res


@pytest.mark.parametrize("escrita", ["5190LHP", "5190-LHP", "5190 LHP"])
def test_matricula_con_o_sin_separador(proyecto, motor, escrita):
    nota(proyecto, "flota.md", f"La furgoneta {escrita} la conduce Olatz Ibarguren.", name="flota")
    nota(proyecto, "otra.md", "La nave cierra en agosto por vacaciones.", name="otra")
    for consulta in ("quien conduce la 5190 LHP", "quien conduce la 5190LHP", "quien conduce la 5190-LHP"):
        r = motor.ask(proyecto, consulta)
        assert r["top"] is not None and "Ibarguren" in r["pasaje"], (consulta, r["texto"])


def test_nota_caducada_no_gana_a_una_vigente_firme(proyecto, motor, monkeypatch):
    nota(proyecto, "tarifa-vieja.md", "La tarifa de limpieza es de 40 euros la hora.", name="tarifa-vieja",
         confirmada="2026-01-10")
    nota(proyecto, "tarifa.md", "La tarifa de limpieza es de 45 euros la hora desde noviembre.", name="tarifa",
         confirmada="2099-01-01")
    nota(proyecto, "otra.md", "La nave cierra en agosto por vacaciones.", name="otra")
    _modelos_falsos(motor, monkeypatch, lambda q, p: 1.8 if "40 euros" in p else (1.2 if "45 euros" in p else -3.0))
    r = motor.ask(proyecto, "tarifa de limpieza por hora")
    assert r["top"] is not None and "45 euros" in r["pasaje"] and "40 euros" not in r["texto"].split(" | ")[0], r["texto"]


@pytest.mark.parametrize("vieja", ["Antes: 40 euros la hora.", "~~40 euros la hora~~", "40 euros la hora (antiguo).",
                                   "40 euros la hora, sustituido por la tarifa de noviembre."])
def test_linea_antigua_no_es_el_pasaje(motor, vieja):
    cuerpo = f"- {vieja}\n- La tarifa: 45 euros la hora."
    p = motor.extract_passage(cuerpo, "", {"tarifa", "euros", "hora"}, query="tarifa euros hora",
                              head="Limpieza", foco=cuerpo)
    assert "45" in p and "40" not in p, p


def test_nota_caducada_gana_si_la_otra_no_es_firme(proyecto, motor, monkeypatch):
    nota(proyecto, "tarifa-vieja.md", "La tarifa de limpieza es de 40 euros la hora.", name="tarifa-vieja",
         confirmada="2026-01-10")
    nota(proyecto, "tarifa.md", "La limpieza de cristales se hace en primavera.", name="tarifa", confirmada="2099-01-01")
    nota(proyecto, "otra.md", "La nave cierra en agosto por vacaciones.", name="otra")
    # La nota vigente solo pasa por nota media + salto (no es firme): no es una alternativa clara.
    _modelos_falsos(motor, monkeypatch, lambda q, p: 1.8 if "40 euros" in p else (0.5 if "cristales" in p else -3.0))
    r = motor.ask(proyecto, "tarifa de limpieza por hora")
    assert r["top"] is not None and "40 euros" in r["pasaje"], r["texto"]


# ---------------------------------------------------------------------
# 6. Vectores al indexar
# ---------------------------------------------------------------------
def _vectores(proyecto) -> int:
    conn = sqlite3.connect(proyecto / "memoria" / ".mem" / "index.sqlite")
    try:
        return conn.execute("SELECT COUNT(*) FROM docs_vec").fetchone()[0]
    finally:
        conn.close()


def test_index_con_vectores_los_precalcula(proyecto, motor, monkeypatch):
    nota(proyecto, "a.md", "La nave cierra en agosto por vacaciones del personal.", name="a")
    _modelos_falsos(motor, monkeypatch, lambda q, p: 0.0)
    info = motor.build_index(proyecto, force=True, vectores=True)
    assert info["vectores"]["calculados"] > 0 and _vectores(proyecto) > 0


def test_index_sin_modelos_cargados_no_calcula(proyecto, motor, monkeypatch):
    nota(proyecto, "a.md", "La nave cierra en agosto por vacaciones del personal.", name="a")
    _modelos_falsos(motor, monkeypatch, lambda q, p: 0.0)
    monkeypatch.setattr(motor, "_SEM_CACHE", {})
    info = motor.build_index(proyecto, force=True)
    assert "vectores" not in info and _vectores(proyecto) == 0


def test_index_con_modelos_ya_cargados_calcula_lo_que_cambia(proyecto, motor, monkeypatch):
    nota(proyecto, "a.md", "La nave cierra en agosto por vacaciones del personal.", name="a")
    _, sem = _modelos_falsos(motor, monkeypatch, lambda q, p: 0.0)
    monkeypatch.setattr(motor, "_SEM_CACHE", {("sem", "falso"): sem})
    info = motor.build_index(proyecto, force=True)
    assert info["vectores"]["calculados"] > 0 and _vectores(proyecto) > 0
    assert "vectores" not in motor.build_index(proyecto)  # sin cambios no hay nada que calcular


def test_index_sin_capa_semantica_no_hace_nada(proyecto, motor):
    nota(proyecto, "a.md", "La nave cierra en agosto por vacaciones del personal.", name="a")
    info = motor.build_index(proyecto, force=True, vectores=True)
    assert info["vectores"] == {"calculados": 0, "modelo": None} and _vectores(proyecto) == 0
