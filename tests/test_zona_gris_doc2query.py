"""Tres mejoras sin RAM ni CPU extra en la respuesta normal:
1. zona gris de `ask`: si se abstiene por el umbral del reranker, ensena hasta 3 pasajes cortos aparte (no puntua),
2. tipo de dato pedido (version, cifra, fecha): lo aceptado solo por nota media debe traerlo,
3. "Responde a:" (doc2query en escritura) en notas y decisiones, sin tocar umbrales."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import nota

RAIZ = Path(__file__).resolve().parents[1]


def _modelos_falsos(motor, monkeypatch, nota_de):
    """Embedder de 2 dimensiones y reranker cuya nota sale de `nota_de(consulta, pasaje)`."""
    np = pytest.importorskip("numpy")
    vistos: list = []

    def emb(ctx, texts, batch_size=1):
        return np.array([[1.0, 0.0] if ("zeta" in t or "proveedor" in t) else [0.0, 1.0] for t in texts],
                        dtype=np.float32)

    def rerank(ctx, pares):
        vistos.extend(pares)
        return [nota_de(q, p) for q, p in pares]

    sem = {"np": np, "name": "falso", "q_prefix": "", "p_prefix": "", "cand_sim": 0.5, "confirm_sim": 0.6,
           "strong_sim": 0.9, "solo_sim": 0.8, "solo_margin": 0.2, "solo_z": 2.5, "key": "falso@1"}
    rer = {"name": "rer-falso", "high": 1.0, "mid": -0.22, "gap": 0.6}
    monkeypatch.setattr(motor, "get_semantic_ctx", lambda cfg=None: sem)
    monkeypatch.setattr(motor, "get_reranker_ctx", lambda cfg=None: rer)
    monkeypatch.setattr(motor, "embed_texts", emb)
    monkeypatch.setattr(motor, "rerank_pairs", rerank)
    return vistos


def _corpus(proyecto):
    nota(proyecto, "compras.md", "zeta: se puede adelantar hasta un 30 % del pedido.", name="compras")
    nota(proyecto, "otra.md", "El proveedor de cajas entrega los martes por la tarde.", name="otra")
    nota(proyecto, "tercera.md", "La nave cierra en agosto por vacaciones del personal.", name="tercera")


# ---------------------------------------------------------------------
# 1. Zona gris
# ---------------------------------------------------------------------
def test_zona_gris_ensena_candidatos_sin_contar_como_respuesta(proyecto, motor, monkeypatch):
    _corpus(proyecto)
    # -0,8: por debajo del medio (-0,22) y por encima del suelo (-0,22 - 1,22 = -1,44).
    _modelos_falsos(motor, monkeypatch, lambda q, p: -0.8 if "zeta" in p else -3.0)
    r = motor.ask(proyecto, "porcentaje que se puede adelantar al proveedor")
    assert r["top"] is None and r["texto"].startswith("Sin resultados."), r["texto"]
    assert r["sin_resultados"] is True and r["estado"] == "zona_gris"
    assert [c["file"].rsplit("/", 1)[-1] for c in r["candidatos"]] == ["compras.md"]
    assert "30 %" in r["candidatos"][0]["pasaje"]
    assert r["texto_zona_gris"].startswith(motor.ZONA_GRIS_AVISO_CORTO if motor.GRIS_COMPACTA_ON else motor.ZONA_GRIS_AVISO) and "30 %" in r["texto_zona_gris"]
    assert "ZONA GRIS" not in r["texto"], "el texto de la abstencion no cambia"
    assert "_gris" not in r["meta"] and "_rer" not in r["meta"]
    json.dumps(r)


def test_por_debajo_del_suelo_no_hay_zona_gris(proyecto, motor, monkeypatch):
    _corpus(proyecto)
    _modelos_falsos(motor, monkeypatch, lambda q, p: -2.0 if "zeta" in p else -3.0)
    r = motor.ask(proyecto, "porcentaje que se puede adelantar al proveedor")
    assert r["top"] is None and r["estado"] == "sin_resultados" and r["candidatos"] == []
    assert r["texto_zona_gris"] == ""


def test_zona_gris_respeta_los_calificadores(proyecto, motor, monkeypatch):
    _corpus(proyecto)
    _modelos_falsos(motor, monkeypatch, lambda q, p: -0.8 if "zeta" in p else -3.0)
    r = motor.ask(proyecto, "porcentaje que se puede adelantar al proveedor en octubre")
    assert r["top"] is None and r["candidatos"] == [], "ningun candidato cubre 'octubre'"


def test_zona_gris_como_mucho_tres_y_cortos(proyecto, motor, monkeypatch):
    for i in range(5):
        nota(proyecto, f"p{i}.md", f"zeta proveedor {i}: " + "texto de relleno largo " * 20, name=f"p{i}")
    _modelos_falsos(motor, monkeypatch, lambda q, p: -0.9)
    r = motor.ask(proyecto, "zeta proveedor")
    assert r["top"] is None and 1 <= len(r["candidatos"]) <= motor.ZONA_GRIS_MAX
    assert all(len(c["pasaje"]) <= motor.ZONA_GRIS_VENTANA for c in r["candidatos"])


def test_respuesta_normal_lleva_estado_respuesta(proyecto, motor, monkeypatch):
    _corpus(proyecto)
    _modelos_falsos(motor, monkeypatch, lambda q, p: 2.0 if "zeta" in p else -3.0)
    r = motor.ask(proyecto, "porcentaje que se puede adelantar al proveedor")
    assert r["top"] and r["estado"] == "respuesta" and r["sin_resultados"] is False and r["candidatos"] == []


def test_evaluar_mide_cobertura_de_zona_gris_sin_tocar_la_precision(proyecto, motor, monkeypatch):
    sys.path.insert(0, str(RAIZ))
    import evaluar

    _corpus(proyecto)
    _modelos_falsos(motor, monkeypatch, lambda q, p: -0.8 if "zeta" in p else -3.0)
    preguntas = [{"pregunta": "porcentaje que se puede adelantar al proveedor", "doc": "compras.md", "dato": "30 %"},
                 {"pregunta": "cuantos camiones tiene la flota", "tipo": "sin_respuesta"}]
    filas, _, _ = evaluar.filas_preguntas(proyecto, motor, preguntas)
    assert not filas[0]["respondio"] and not filas[0]["dato_ok"], "la zona gris no cuenta como acierto"
    assert filas[0]["zg_doc"] and filas[0]["zg_dato"] and filas[0]["zg_tokens"] > 0
    zg = evaluar.resumir_zona_gris(filas)
    assert zg["abstenciones"] == 1 and zg["rescate_dato"] == 1 and zg["cobertura_zona_gris"] == 100.0
    assert zg["fallos"] == 1 and zg["fallos_rescatables"] == 1 and zg["trampas"] == 1


# ---------------------------------------------------------------------
# 2. Tipo de dato pedido
# ---------------------------------------------------------------------
@pytest.mark.parametrize("consulta,tipo", [
    ("que version trajo el arreglo de sesiones", "version"),
    ("which release fixed the login", "version"),
    ("cuanto cuesta el alquiler de la nave", "cifra"),
    ("importe de la factura de Garbitu", "cifra"),
    ("how much is the deposit", "cifra"),
    ("¿Cuándo se paga la nomina?", "fecha"),
    ("desde cuando vale la tarifa nueva", "fecha"),
    ("fecha de la ITV de la furgoneta", "fecha"),
    ("a que hora abre el almacen", "fecha"),
    ("when is the next release", "fecha"),
    ("que hago cuando falla el login", ""),
    ("en cuanto a la nave, quien la limpia", ""),
    ("quien lleva las nominas", ""),
])
def test_tipo_pedido(motor, consulta, tipo):
    assert motor.tipo_pedido(consulta) == tipo


@pytest.mark.parametrize("texto,tipo,ok", [
    ("Se arreglo en la 2.6.1", "version", True),
    ("Se arreglo en la ultima version", "version", False),
    ("Cuesta 1.200 € al mes", "cifra", True),
    ("Cuesta doce euros", "cifra", True),
    ("Lo paga la gestoria", "cifra", False),
    ("Se paga el dia 5", "fecha", True),
    ("Se paga los viernes", "fecha", True),
    ("Se paga a final de mes", "fecha", True),
    ("La paga la gestoria", "fecha", False),
    ("Cualquier cosa", "", True),
])
def test_cumple_tipo(motor, texto, tipo, ok):
    assert motor.cumple_tipo(texto, tipo) is ok


def test_aceptado_por_nota_media_necesita_el_tipo_pedido(proyecto, motor, monkeypatch):
    nota(proyecto, "compras.md", "zeta: el anticipo lo decide la gerente del proveedor.", name="compras")
    nota(proyecto, "otra.md", "La nave cierra en agosto por vacaciones del personal.", name="otra")
    nota(proyecto, "tercera.md", "El almacen abre a las ocho de la manana.", name="tercera")
    # 0,6: aceptado por nota media + salto (zona gris; en un pool de 3 el salto se mide sobre la referencia fija),
    # pero el pasaje no trae ninguna cifra.
    _modelos_falsos(motor, monkeypatch, lambda q, p: 0.6 if "zeta" in p else -3.0)
    r = motor.ask(proyecto, "cuanto anticipo se adelanta al proveedor")
    assert r["top"] is None and "dato pedido" in r["meta"]["abstencion"], r["texto"]
    assert motor.ask(proyecto, "quien decide el anticipo del proveedor")["top"], "sin tipo pedido, contesta"


def test_nota_firme_no_necesita_el_tipo_pedido(proyecto, motor, monkeypatch):
    nota(proyecto, "compras.md", "zeta: el anticipo lo decide la gerente del proveedor.", name="compras")
    nota(proyecto, "otra.md", "La nave cierra en agosto por vacaciones del personal.", name="otra")
    _modelos_falsos(motor, monkeypatch, lambda q, p: 2.0 if "zeta" in p else -3.0)
    assert motor.ask(proyecto, "cuanto anticipo se adelanta al proveedor")["top"]


# ---------------------------------------------------------------------
# 3. "Responde a:" (doc2query en escritura)
# ---------------------------------------------------------------------
def test_responde_a_separa_las_lineas(motor):
    ra, body = motor.responde_a("Pagamos a 60 dias.\n- Responde a: cuanto tardamos en pagar | plazo de abono\nFin.")
    assert ra == "cuanto tardamos en pagar | plazo de abono"
    assert "Responde" not in body and "60 dias" in body and "Fin." in body
    assert motor.responde_a("Sin alias.") == ("", "Sin alias.")


def test_cada_trozo_vectorial_lleva_responde_a_delante(motor):
    cuerpo = ("Frase de relleno sobre la nave. " * 40) + "\nResponde a: donde se guardan los palets"
    trozos = motor.chunk_texts("almacen", "", "Normas", cuerpo)
    assert len(trozos) > 1 and all("Responde a: donde se guardan los palets" in t for t in trozos)
    assert all(t.count("Responde a:") == 1 for t in trozos), "la linea sale del cuerpo y va solo delante"


def test_el_pasaje_nunca_es_la_linea_responde_a(motor):
    terms = motor._query_terms(motor.tokenize_query("cuanto tardamos en pagar"), {})
    p = motor.extract_passage("Las facturas se liquidan a 60 dias.\nResponde a: cuanto tardamos en pagar",
                              "", terms, query="cuanto tardamos en pagar")
    assert p == "Las facturas se liquidan a 60 dias."


PARAFRASIS = "cuanto tardamos en abonar a los suministradores"


@pytest.mark.parametrize("forma", ["linea", "cabecera"])
def test_nota_con_responde_a_rescata_una_parafrasis(proyecto, motor, forma):
    cuerpo = "## Pagos\nLas facturas recibidas se liquidan a 60 dias fecha factura."
    nota(proyecto, "tesoreria.md", cuerpo, name="tesoreria")
    assert motor.ask(proyecto, PARAFRASIS)["top"] is None, "sin alias la paráfrasis no encuentra nada"
    if forma == "linea":
        nota(proyecto, "tesoreria.md", cuerpo + "\nResponde a: plazo para abonar a suministradores", name="tesoreria")
    else:
        nota(proyecto, "tesoreria.md", cuerpo, name="tesoreria",
             responde_a="plazo para abonar a suministradores")
    r = motor.ask(proyecto, PARAFRASIS)
    assert r["top"] and r["top"]["file"].endswith("tesoreria.md"), r["texto"]
    assert "60 dias" in r["pasaje"] and "Responde" not in r["pasaje"]


def test_el_reranker_ve_el_responde_a(proyecto, motor, monkeypatch):
    nota(proyecto, "tesoreria.md", "Las facturas del proveedor se liquidan a 60 dias.\n"
                                   "Responde a: cuanto tardamos en abonar", name="tesoreria")
    nota(proyecto, "otra.md", "El proveedor de cajas entrega los martes por la tarde.", name="otra")
    vistos = _modelos_falsos(motor, monkeypatch, lambda q, p: 2.0 if "Responde a: cuanto tardamos" in p else -3.0)
    r = motor.ask(proyecto, "plazo de abono al proveedor")
    assert r["top"] and "60 dias" in r["pasaje"], r["texto"]
    assert any("Responde a: cuanto tardamos en abonar" in p for _, p in vistos)


def test_decide_responde_a_por_cli_y_api(proyecto, motor):
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    r = subprocess.run([sys.executable, str(proyecto / "memoria" / "mem.py"), "decide", "--title", "Plazo de pago",
                        "--decision", "Las facturas recibidas se liquidan a 60 dias.",
                        "--responde-a", "cuanto tardamos en abonar a los suministradores"],
                       cwd=proyecto, capture_output=True, text=True, encoding="utf-8", env=env, timeout=60)
    assert r.returncode == 0, r.stderr
    rec = json.loads((proyecto / "memoria" / "decisiones.jsonl").read_text(encoding="utf-8").splitlines()[-1])
    assert rec["responde_a"] == "cuanto tardamos en abonar a los suministradores"
    assert rec["body"].endswith("- Responde a: cuanto tardamos en abonar a los suministradores")
    res = motor.ask(proyecto, "cuanto tardamos en abonar a los suministradores")
    assert res["top"] and res["top"]["id"] == rec["id"], res["texto"]
    assert "60 dias" in res["pasaje"] and "Responde" not in res["pasaje"]
    sin = motor.add_decision(proyecto, "Otra", "Sin alias.")
    assert "responde_a" not in sin and "Responde a" not in sin["body"], "sin --responde-a el registro no cambia"


def test_decision_antigua_con_campo_responde_a_sin_linea_en_el_cuerpo(proyecto, motor):
    rec = {"id": "dec-0123456789ab", "date": "2026-12-01", "title": "Plazo de pago", "decision": "A 60 dias.",
           "discarded": "", "why": "", "body": "- Decisión: A 60 dias.", "status": "active", "supersedes": "",
           "verified_commit": "", "referenced_paths": [], "responde_a": "cuanto tardamos en abonar"}
    (proyecto / "memoria" / "decisiones.jsonl").write_text(json.dumps(rec, ensure_ascii=False) + "\n", encoding="utf-8")
    r = motor.ask(proyecto, "cuanto tardamos en abonar")
    assert r["top"] and r["top"]["id"] == rec["id"], r["texto"]


def test_responde_a_con_interrogativos_no_provoca_abstencion_falsa(proyecto, motor):
    nota(proyecto, "tarifa-a.md", "## Envío estándar\nEl porte peninsular cuesta 18 EUR.\n"
                                  "Responde a: ¿Cuánto cuesta el porte peninsular? | ¿Quién paga el envío?",
         name="tarifa-a")
    nota(proyecto, "tarifa-b.md", "## Seguro\nEl seguro de mercancía cuesta 6 EUR.\n"
                                  "Responde a: ¿Cuánto cuesta el seguro? | What is the insurance fee?",
         name="tarifa-b")
    nota(proyecto, "tarifa-c.md", "## Embalaje\nEl embalaje especial cuesta 9 EUR.\n"
                                  "Responde a: ¿Cuánto cuesta el embalaje? | What is the packing fee?",
         name="tarifa-c")
    r = motor.ask(proyecto, "¿Cuánto cuesta el porte peninsular?")
    assert r["top"] and "18 EUR" in r["pasaje"], r["texto"]
    assert "ningun pasaje une" not in r["texto"]
    with motor.Ctx(proyecto) as ctx:
        for w in ("cuanto", "cuanta", "cuantos", "cuantas", "cuando", "donde", "quien", "quienes",
                  "como", "cual", "cuales", "what", "when", "where", "who", "how"):
            assert not motor._es_entidad(ctx, w, 1), f"{w} no debe tratarse como entidad"


def test_mayuscula_tras_apertura_de_pregunta_no_es_nombre_propio(proyecto, motor):
    # Tras "¿" o "¡" la mayuscula marca inicio de frase, igual que en la consulta (_mayusculas).
    for i, tema in enumerate(("porte", "seguro", "embalaje")):
        nota(proyecto, f"plazo-{i}.md", f"## Plazo {tema}\nEl {tema} se liquida a 30 dias.\n"
                                        f"Responde a: ¿Tarifa del {tema}? | ¡Recargo del {tema} pendiente!",
             name=f"plazo-{i}")
    with motor.Ctx(proyecto) as ctx:
        assert not motor._es_entidad(ctx, "Tarifa", 2)
        assert not motor._es_entidad(ctx, "Recargo", 2)
        for w in ("que", "which", "why", "whose", "whom"):
            assert not motor._es_entidad(ctx, w, 1), f"{w} no debe tratarse como entidad"
