"""Tests unitarios de calibracion_conformal.py (100 % sin ONNX ni red)."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

import calibracion_conformal as cc

RAIZ = Path(__file__).resolve().parents[1]


def _cargar_mem():
    spec = importlib.util.spec_from_file_location("mem_test_conformal", RAIZ / "plantilla" / "mem.py")
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(mod)
    return mod


def _docs_muestra() -> list[dict]:
    return [
        {
            "id": "not-10000001", "kind": "nota", "file": "memoria/notas/tarifas.md",
            "title": "Tarifas de logistica", "description": "", "section": "Envios nacionales",
            "body": (
                "- Precio por paquete estandar: 12,50 € en peninsula.\n"
                "- Recargo por entrega en sabado: 6,20 € por bulto.\n"
                "- Plazo de entrega garantizado: 48 horas habiles.\n"
            ),
            "status": "active",
        },
        {
            "id": "not-10000002", "kind": "nota", "file": "memoria/notas/calendario.md",
            "title": "Calendario operativo", "description": "", "section": "Campana anual",
            "body": (
                "El arranque de temporada esta fijado para el 14 de septiembre de 2026.\n"
                "El cierre contable se realiza el 30 de noviembre.\n"
                "Responsable de operaciones: Lucia Mendoza.\n"
            ),
            "status": "active",
        },
        {
            "id": "not-10000003", "kind": "nota", "file": "memoria/notas/sedes.md",
            "title": "Sedes y turnos", "description": "", "section": "Horarios",
            "body": (
                "| Sede | Apertura | Capacidad |\n"
                "| --- | --- | --- |\n"
                "| Nave Norte | 07:30 | 240 palets |\n"
                "| Almacen Este | 08:00 | 180 palets |\n"
                "En Nave Norte trabajan 18 operarios y cubre el 65 % del volumen.\n"
            ),
            "status": "active",
        },
        {
            "id": "not-10000004", "kind": "nota", "file": "memoria/notas/proveedores.md",
            "title": "Proveedores clave", "description": "", "section": "Embalaje",
            "body": (
                "Proveedor de cartones: Cartonera Mirador, pedido minimo de 450 €.\n"
                "Martin Olazabal (director de compras) aprueba los contratos en mayo.\n"
                "Incoterm habitual: FCA almacen central.\n"
            ),
            "status": "active",
        },
        {
            "id": "dec-20000001", "kind": "decision", "file": "memoria/decisiones.jsonl",
            "title": "Politica de copias de seguridad", "description": "", "section": "Politica de copias de seguridad",
            "body": "Decision: Copias cifradas diarias a las 03:00 con retencion de 30 dias.",
            "status": "active",
        },
        {
            "id": "dec-20000002", "kind": "decision", "file": "memoria/decisiones.jsonl",
            "title": "Decision anulada vieja", "description": "", "section": "Decision anulada vieja",
            "body": "Decision: Usar tarifa antigua de 99 €.",
            "status": "overturned",
        },
        {
            "id": "not-10000005", "kind": "nota", "file": "memoria/notas/lecciones-historico.md",
            "title": "Historico", "description": "", "section": "Historico",
            "body": "Dato archivado de 2018: 500 €.",
            "status": "active",
        },
    ]


def test_generador_sintetico_determinista_y_completo():
    docs = _docs_muestra()
    s1 = cc.generar_conjunto_sintetico(docs, max_pos=12, max_neg=18)
    s2 = cc.generar_conjunto_sintetico(docs, max_pos=12, max_neg=18)
    assert s1 == s2
    assert s1["docs_activos"] == 6  # excluye la decision overturned
    assert len(s1["positivas"]) >= 6
    assert len(s1["negativas"]) >= 12

    # Ninguna positiva sale de la decision anulada ni del historico
    assert all(p["doc_id"] != "dec-20000002" for p in s1["positivas"])
    assert all("historico" not in p["file"] for p in s1["positivas"])

    # Las negativas cubren los 3 subtipos: entidad inventada, atributo ausente y premisa falsa
    subtipos_neg = {n["subtipo"] for n in s1["negativas"]}
    assert {"neg_entidad", "neg_atributo", "neg_premisa"}.issubset(subtipos_neg)

    # Verificar que las entidades inventadas NO estan en el texto del proyecto
    texto_proj = cc.fold(" ".join(f"{d['title']} {d['section']} {d['body']}" for d in docs if d["status"] == "active"))
    vocab_proj = cc._palabras(texto_proj)
    for n in s1["negativas"]:
        if n["subtipo"] == "neg_entidad":
            pals = [w for w in cc._palabras(n["entidad"]) if len(w) >= 4]
            assert pals and all(w not in vocab_proj for w in pals)
        elif n["subtipo"] == "neg_premisa":
            assert cc.fold(n["valor_falso"]) not in texto_proj


def test_cuantiles_conformales_finitos():
    vals = [0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0]
    # n=10, alpha=0.10 -> ceil(11 * 0.90) = ceil(9.9) = 10 -> idx 9 -> 1.0
    assert cc.cuantil_conformal_superior(vals, 0.10) == 1.0
    # n=10, alpha=0.20 -> ceil(11 * 0.80) = ceil(8.8) = 9 -> idx 8 -> 0.9
    assert cc.cuantil_conformal_superior(vals, 0.20) == 0.9
    # n=10, alpha=0.10 inferior -> floor(11 * 0.10) = 1 -> idx 0 -> 0.1
    assert cc.cuantil_conformal_inferior(vals, 0.10) == 0.1
    # n=10, alpha=0.20 inferior -> floor(11 * 0.20) = 2 -> idx 1 -> 0.2
    assert cc.cuantil_conformal_inferior(vals, 0.20) == 0.2


def test_proyecto_pequeno_no_descalibra():
    base = {"high": 1.00, "mid": -0.22, "gap": 0.60}
    pos = [{"logit": 0.8, "gap": 1.1, "doc_ok": True, "llego_reranker": True} for _ in range(3)]
    neg = [{"logit": 0.5, "gap": 0.9, "llego_reranker": True} for _ in range(3)]
    r = cc.calcular_umbrales_conformal(base, pos, neg)
    assert r["aplicado"] is False
    assert r["calibrado"]["high"] == base["high"]
    assert r["calibrado"]["mid"] == base["mid"]
    assert r["calibrado"]["gap"] == base["gap"]
    assert r["delta"]["score_min"] == 0.0


def test_conformal_sube_gate_acotado_cuando_negativas_altas():
    base = {"high": 1.00, "mid": -0.22, "gap": 0.60}
    pos = [{"logit": 0.85 + 0.05 * i, "gap": 1.3, "doc_ok": True, "llego_reranker": True} for i in range(12)]
    # Proyecto con ruido de fondo alto: negativas sacan logits entre +0.10 y +0.55 con gap alto
    neg = [{"logit": 0.10 + 0.025 * i, "gap": 0.85, "llego_reranker": True} for i in range(18)]
    r = cc.calcular_umbrales_conformal(base, pos, neg)
    s_base = base["mid"] + cc.DEFAULT_PARAMS["score_beta"] * base["gap"]
    assert r["aplicado"] is True
    assert r["calibrado"]["mid"] == base["mid"]  # mid base no se degrada (protege zona gris y lineas vigentes)
    assert r["calibrado"]["score_min"] > s_base
    assert r["calibrado"]["score_min"] <= s_base + cc.DEFAULT_PARAMS["cotas"]["score"][1] + 1e-6


def test_conformal_respeta_cotas_inferiores():
    base = {"high": 1.00, "mid": -0.22, "gap": 0.60}
    pos = [{"logit": 0.30 + 0.05 * i, "gap": 1.2, "doc_ok": True, "llego_reranker": True} for i in range(12)]
    # Negativas muy bajas (-2.0): las cotas impiden relajar el suelo base
    neg = [{"logit": -2.0 + 0.01 * i, "gap": 0.8, "llego_reranker": True} for i in range(18)]
    r = cc.calcular_umbrales_conformal(base, pos, neg)
    s_base = base["mid"] + cc.DEFAULT_PARAMS["score_beta"] * base["gap"]
    assert r["aplicado"] is True
    assert r["calibrado"]["score_min"] >= s_base + cc.DEFAULT_PARAMS["cotas"]["score"][0] - 1e-6
    assert r["calibrado"]["high"] >= base["high"] + cc.DEFAULT_PARAMS["cotas"]["high"][0] - 1e-6


def test_proteccion_positivas_modera_subida():
    base = {"high": 1.00, "mid": -0.22, "gap": 0.60}
    # Positivas con logits modestos (-0.05 a +0.17) y negativas solapadas (+0.30 a +0.47)
    pos = [{"logit": -0.05 + 0.02 * i, "gap": 0.70, "doc_ok": True, "llego_reranker": True} for i in range(12)]
    neg = [{"logit": 0.30 + 0.01 * i, "gap": 0.90, "llego_reranker": True} for i in range(18)]
    r_prot = cc.calcular_umbrales_conformal(base, pos, neg, {"proteger_pos": True, "cotas": {"score": [0.0, 0.80]}})
    r_sin = cc.calcular_umbrales_conformal(base, pos, neg, {"proteger_pos": False, "cotas": {"score": [0.0, 0.80]}})
    assert r_prot["calibrado"]["score_min"] < r_sin["calibrado"]["score_min"]


def test_persistencia_y_aplicacion_en_mem_sin_onnx(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    mem = _cargar_mem()
    root = tmp_path / "proj"
    (root / "memoria" / "notas").mkdir(parents=True)
    (root / "memoria" / "estado.md").write_text("# Estado\n\nEn curso: entrega el 15 de octubre.\n", encoding="utf-8")
    (root / "memoria" / "notas" / "tarifas.md").write_text(
        "---\nname: tarifas\nconfirmada: 2026-12-01\nfuente: comercial\n---\n"
        "# Tarifas\n\n## Estandar\nPrecio del servicio base: 120 € al mes.\n",
        encoding="utf-8",
    )
    mem.build_index(root, force=True)

    datos = {
        "version": cc.VERSION_CONFORMAL,
        "modelo": "gte-multilingual-reranker-base",
        "generation": "1",
        "base": {"high": 1.0, "mid": -0.22, "gap": 0.6, "score_beta": 0.5, "score_min": 0.08},
        "calibrado": {"high": 1.0, "mid": -0.22, "gap": 0.6, "score_beta": 0.5, "score_min": 0.33},
        "delta": {"high": 0.0, "mid": 0.0, "gap": 0.0, "score_min": 0.25},
        "aplicado": True,
    }
    ruta = cc.guardar_calibracion(root, datos, mem)
    assert ruta == root / "memoria" / ".mem" / "conformal.json"
    assert cc.leer_calibracion(root, mem)["calibrado"]["score_min"] == 0.33

    rer_base = {"name": "gte-multilingual-reranker-base", "high": 1.0, "mid": -0.22, "gap": 0.6}
    with mem.Ctx(root, index=False) as ctx:
        # 1. Desactivado por defecto
        monkeypatch.delenv("MEM_CONFORMAL", raising=False)
        out_off = mem._aplicar_umbrales_conformal(ctx, rer_base)
        assert out_off is rer_base
        # Sin conformal manda el gate fijo (0,20): 0,145 no pasa y 0,225 si
        assert mem.rerank_accepts(out_off, -0.18, 0.65) is False
        assert mem.rerank_accepts(out_off, -0.10, 0.65) is True

        # 2. Activado con MEM_CONFORMAL=1: devuelve copia calibrada sin mutar rer_base
        monkeypatch.setenv("MEM_CONFORMAL", "1")
        out_on = mem._aplicar_umbrales_conformal(ctx, rer_base)
        assert out_on is not rer_base
        assert out_on["conformal_score_min"] == 0.33
        assert "conformal_score_min" not in rer_base
        # (-0.18 + 0.5 * 0.65) = 0.145 < 0.33 -> rechazado por gate conformal
        assert mem.rerank_accepts(out_on, -0.18, 0.65) is False
        # 0,225 pasa el gate fijo pero no el conformal de este proyecto (0,33)
        assert mem.rerank_accepts(out_on, -0.10, 0.65) is False
        # (-0.05 + 0.5 * 1.80) = 0.85 >= 0.33 -> aceptado (parafrasis con gap alto)
        assert mem.rerank_accepts(out_on, -0.05, 1.80) is True
        # logit >= high siempre aceptado
        assert mem.rerank_accepts(out_on, 1.05, 0.10) is True

        # 3. Otro modelo no aplica umbrales ajenos
        rer_otro = {"name": "otro-reranker", "high": -1.2, "mid": -2.25, "gap": 0.95}
        assert mem._aplicar_umbrales_conformal(ctx, rer_otro) is rer_otro


def test_calibrar_proyecto_end_to_end_con_mock(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    mem = _cargar_mem()
    root = tmp_path / "proj_e2e"
    (root / "memoria" / "notas").mkdir(parents=True)
    (root / "memoria" / "estado.md").write_text(
        "# Estado\n\n## En curso\n- Cierre previsto el 20 de octubre con presupuesto de 4.500 €.\n",
        encoding="utf-8",
    )
    for i in range(1, 6):
        (root / "memoria" / "notas" / f"tema-{i}.md").write_text(
            f"---\nname: tema-{i}\nconfirmada: 2026-12-01\nfuente: equipo\n---\n"
            f"# Servicio Area {i}\n\n## Condiciones\n"
            f"- Tarifa mensual Area {i}: {150 * i} €.\n"
            f"- Responsable Area {i}: Marta Alonso.\n"
            f"- Revision programada el {10 + i} de noviembre con tope de {20 * i} horas.\n",
            encoding="utf-8",
        )
    mem.build_index(root, force=True)

    # Mock ligero de reranker y search_ctx (sin cargar ONNX)
    monkeypatch.setattr(
        mem, "get_reranker_ctx",
        lambda cfg=None: {"name": "mock-reranker", "high": 1.0, "mid": -0.22, "gap": 0.60},
    )

    def fake_search_ctx(ctx, query, limit=5, include_overturned=False, erratas=None):
        rows = ctx.conn.execute("SELECT id, title, body FROM docs WHERE status = 'active' LIMIT 5").fetchall()
        # Si la consulta menciona una entidad/atributo ajeno -> logit moderado-alto (0.15); si no -> 1.25
        fq = cc.fold(query)
        es_pos = any(w in fq for w in ("tarifa", "importe", "coste", "responsable", "encarga", "fecha", "cuando", "cifra", "valor"))
        if any(w in fq for w in ("emergencias", "swift", "iban", "cancelacion", "dpo", "apagon", "auditoria", "garantia", "festivos", "aparcamiento", "nocturna", "dietas", "vpn", "pronto pago", "devolucion", "fianza", "demora", "homologacion", "formacion", "iso", "adjuntos", "postal", "por que se fijo", "tramo de", "aprobo el cambio", "entraron en vigor")):
            es_pos = False
        if any(cc.fold(e.split()[-1]) in fq for e in cc._ENTIDADES_INVENTADAS):
            es_pos = False
        # Elegir doc coincidente si es positiva
        notas = {}
        for idx, (did, title, body) in enumerate(rows):
            score = (1.20 - 0.1 * idx) if es_pos else (0.12 - 0.05 * idx)
            notas[did] = (score, 1.10 if es_pos else 0.75)
        return {"results": [], "meta": {"_rer": {"med": -0.5, "notas": notas}}, "cands": [], "ids": []}

    monkeypatch.setattr(mem, "search_ctx", fake_search_ctx)
    res = cc.calibrar_proyecto(root, mem, guardar_muestras=True)
    assert res["modelo"] == "mock-reranker"
    assert res["calibracion_ms"] >= 0
    assert (root / "memoria" / ".mem" / "conformal.json").is_file()
    guardado = json.loads((root / "memoria" / ".mem" / "conformal.json").read_text(encoding="utf-8"))
    assert guardado["modelo"] == "mock-reranker"
    assert "muestras" in guardado

    # Verificar que build_index(..., calibrar_conformal=True) funciona aunque mem no este en sys.modules
    info_idx = mem.build_index(root, force=False, calibrar_conformal=True)
    assert info_idx["conformal"]["modelo"] == "mock-reranker"
