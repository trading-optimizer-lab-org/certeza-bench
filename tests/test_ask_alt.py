"""`mem.py ask --alt`: reformulaciones en cascada, aceptadas solo con la nota media de todas las formulaciones."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import nota

RAIZ = Path(__file__).resolve().parents[1]


def _modelos_falsos(motor, monkeypatch, notas_rer: dict[str, float], consultas: list):
    """Embedder de 2 dimensiones y reranker cuya nota depende de la consulta (clave contenida en ella)."""
    np = pytest.importorskip("numpy")

    def emb(ctx, texts, batch_size=1):
        return np.array([[1.0, 0.0] if ("zeta" in t or "proveedor" in t) else [0.0, 1.0] for t in texts],
                        dtype=np.float32)

    def rerank(ctx, pares):
        out = []
        for q, p in pares:
            consultas.append(q)
            clave = next((k for k in notas_rer if k in q), "")
            out.append(notas_rer.get(clave, -1.5) if "zeta" in p else -1.5)
        return out

    sem = {"np": np, "name": "falso", "q_prefix": "", "p_prefix": "", "cand_sim": 0.5, "confirm_sim": 0.6,
           "strong_sim": 0.9, "solo_sim": 0.8, "solo_margin": 0.2, "solo_z": 2.5, "key": "falso@1"}
    rer = {"name": "rer-falso", "high": 1.0, "mid": -0.22, "gap": 0.6}
    monkeypatch.setattr(motor, "get_semantic_ctx", lambda cfg=None: sem)
    monkeypatch.setattr(motor, "get_reranker_ctx", lambda cfg=None: rer)
    monkeypatch.setattr(motor, "embed_texts", emb)
    monkeypatch.setattr(motor, "rerank_pairs", rerank)


def _corpus(proyecto):
    nota(proyecto, "compras.md", "zeta: se puede adelantar hasta un 30 % del pedido.", name="compras")
    nota(proyecto, "otra.md", "El proveedor de cajas entrega los martes por la tarde.", name="otra")


def test_si_la_original_contesta_no_prueba_las_reformulaciones(proyecto, motor, monkeypatch):
    _corpus(proyecto)
    consultas: list = []
    _modelos_falsos(motor, monkeypatch, {"adelantar": 2.0}, consultas)
    r = motor.ask(proyecto, "porcentaje que se puede adelantar al proveedor", alts=["anticipo al proveedor"])
    assert r["top"] and "30 %" in r["pasaje"]
    assert "alt" not in r["meta"] and not any("anticipo" in q for q in consultas), "cascada: 0 trabajo extra"


def test_reformulacion_rescata_si_la_media_pasa_el_umbral(proyecto, motor, monkeypatch):
    _corpus(proyecto)
    consultas: list = []
    _modelos_falsos(motor, monkeypatch, {"porcentaje": -0.5, "anticipo": 2.0}, consultas)
    sin = motor.ask(proyecto, "porcentaje al proveedor")
    assert sin["top"] is None, sin["texto"]
    r = motor.ask(proyecto, "porcentaje al proveedor", alts=["anticipo al proveedor", "  ", "porcentaje al proveedor"])
    assert r["top"] and "30 %" in r["pasaje"], r["texto"]
    assert r["meta"]["alt"] == 1 and r["meta"]["consulta"] == "anticipo al proveedor"
    assert "_rer" not in r["meta"]
    json.dumps(r)  # la salida --json sigue siendo serializable


def test_un_intento_suelto_que_roza_el_umbral_no_basta(proyecto, motor, monkeypatch):
    _corpus(proyecto)
    consultas: list = []
    # La reformulacion pasa sola (-0,1 > -0,22 con salto amplio), pero la media con la original (-1,4) no.
    _modelos_falsos(motor, monkeypatch, {"porcentaje": -1.4, "anticipo": -0.1}, consultas)
    r = motor.ask(proyecto, "porcentaje al proveedor", alts=["anticipo al proveedor", "otra forma de decirlo"])
    assert r["top"] is None, r["texto"]
    assert "2 reformulaciones" in r["meta"]["abstencion"]


def test_si_la_original_nombra_algo_ausente_no_prueba_reformulaciones(proyecto, motor, monkeypatch):
    _corpus(proyecto)
    consultas: list = []
    _modelos_falsos(motor, monkeypatch, {"anticipo": 2.0}, consultas)
    r = motor.ask(proyecto, "porcentaje que adelanta Popescu", alts=["anticipo al proveedor"])
    assert r["top"] is None and "Popescu" in r["meta"]["abstencion"]
    assert consultas == []


def test_reformulacion_no_puede_perder_la_entidad_de_la_original(proyecto, motor):
    nota(proyecto, "flota.md", "La furgoneta 5520 está asignada a otro conductor del turno de tarde.", name="flota")
    nota(proyecto, "turnos.md", "El lunes entra Fenoyar a las 7 y el martes sale Fenoyar a las 8.", name="turnos")
    assert motor.ask(proyecto, "furgoneta asignada")["top"] is not None, "sin la entidad, la reformulacion contesta"
    r = motor.ask(proyecto, "furgoneta asignada a Fenoyar", alts=["furgoneta asignada"])
    assert r["top"] is None, r["texto"]


def test_sin_modelos_semanticos_vale_la_cascada_lexica(proyecto, motor):
    # MEM_NO_SEMANTIC=1 (conftest): sin fastembed ni reranker no hay nota que promediar.
    nota(proyecto, "compras.md", "El anticipo maximo a un proveedor es del 30 % del pedido.", name="compras")
    assert motor.ask(proyecto, "cuanto se adelanta")["top"] is None
    r = motor.ask(proyecto, "cuanto se adelanta", alts=["anticipo maximo proveedor"])
    assert r["top"] and "30 %" in r["pasaje"] and r["meta"]["alt"] == 1


def test_cli_alt_repetible_y_json(proyecto):
    nota(proyecto, "compras.md", "El anticipo maximo a un proveedor es del 30 % del pedido.", name="compras")
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    r = subprocess.run([sys.executable, str(proyecto / "memoria" / "mem.py"), "ask", "cuanto se adelanta",
                        "--alt", "algo que no esta", "--alt", "anticipo maximo proveedor", "--json"],
                       cwd=proyecto, capture_output=True, text=True, encoding="utf-8", env=env, timeout=60)
    assert r.returncode == 0, r.stderr
    data = json.loads(r.stdout)
    assert data["meta"]["alt"] == 2 and "30 %" in data["pasaje"]
    assert "_rer" not in data["meta"]


def test_evaluar_acepta_la_clave_alt_y_la_pasa_a_ask(proyecto):
    sys.path.insert(0, str(RAIZ))
    import evaluar

    llamadas = []

    class Mem:
        @staticmethod
        def ask(root, q, alts=None):
            llamadas.append(alts)
            return {}

    evaluar.validar_preguntas([{"pregunta": "a", "doc": "x.md", "alt": ["b", "c"]}])
    with pytest.raises(ValueError, match="alt"):
        evaluar.validar_preguntas([{"pregunta": "a", "doc": "x.md", "alt": [""]}])
    evaluar.preguntar(Mem, proyecto, {"pregunta": "a", "alt": ["b"]})
    evaluar.preguntar(Mem, proyecto, {"pregunta": "a"})
    assert llamadas == [["b"], None]


def test_ask_todos_pasa_alt_al_motor_maestro_y_no_al_mem_py_del_proyecto(tmp_path, monkeypatch):
    sys.path.insert(0, str(RAIZ))
    import federacion

    root = tmp_path / "viejo"
    (root / "memoria").mkdir(parents=True)
    # Un mem.py antiguo (o manipulado) del proyecto nunca se ejecuta: ask-todos lanza el motor del maestro.
    (root / "memoria" / "mem.py").write_text("raise SystemExit('no deberia ejecutarse')\n", encoding="utf-8")
    vistos = []

    def run(cmd, **kw):
        vistos.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, stderr="", stdout=json.dumps(
            {"texto": "t", "pasaje": "abre a las 9", "meta": {"capa": "lexica"},
             "top": {"id": "not-1", "title": "Horario", "section": "", "file": "h.md", "score": 1.0}}))

    monkeypatch.setattr(federacion.subprocess, "run", run)
    hit = federacion._preguntar_un_proyecto({"nombre": "viejo", "ruta": str(root)}, "horario", alts=["a que hora abre"])
    assert hit and hit["respuesta"] == "abre a las 9"
    (cmd,) = vistos
    assert cmd[1] == str(federacion.MOTOR_MAESTRO) and cmd[2:4] == ["--root", str(root)]
    assert cmd[-2:] == ["--alt", "a que hora abre"]
