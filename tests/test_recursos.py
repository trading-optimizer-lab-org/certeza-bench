"""Consumo amable: pocos hilos de ONNX, un solo motor por proceso en evaluar.py y modelos compartidos."""
import importlib.util
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]


def _evaluar():
    spec = importlib.util.spec_from_file_location("evaluar_recursos", RAIZ / "evaluar.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_hilos_de_onnx_con_techo(motor, monkeypatch):
    for nucleos, esperado in ((1, 1), (2, 1), (4, 2), (8, 4), (12, 4), (64, 4), (None, 2)):
        monkeypatch.setattr(motor.os, "cpu_count", lambda n=nucleos: n)
        assert motor.onnx_hilos() == esperado


def test_mem_onnx_threads_sobrescribe_hilos(motor, monkeypatch):
    monkeypatch.setenv("MEM_ONNX_THREADS", "2")
    assert motor.onnx_hilos() == 2
    monkeypatch.setenv("MEM_ONNX_THREADS", "0")
    assert motor.onnx_hilos() == 1
    monkeypatch.setenv("MEM_ONNX_THREADS", "invalido")
    monkeypatch.setattr(motor.os, "cpu_count", lambda: 8)
    assert motor.onnx_hilos() == 4


def test_evaluar_carga_el_motor_una_vez(tmp_path):
    ev = _evaluar()
    assert ev.cargar_modulo_mem(ev.PLANTILLA_MEM) is ev.cargar_modulo_mem(ev.PLANTILLA_MEM)


def test_sesiones_onnx_compartidas_entre_copias_del_motor(motor, tmp_path, monkeypatch):
    carpeta = tmp_path / "modelo"
    carpeta.mkdir()
    (carpeta / "m.onnx").write_bytes(b"x")
    (carpeta / "tokenizer.json").write_text("{}", encoding="utf-8")
    clave = str((carpeta / "m.onnx").resolve())
    motor._ONNX_PROCESO[clave] = {"sess": "unica", "np": None, "tok": None, "has_tti": False}
    try:
        a = motor._load_onnx(carpeta, "m.onnx")
        b = motor._load_onnx(carpeta, "m.onnx")
        assert a["sess"] == b["sess"] == "unica" and a is not b, "misma sesion, dict propio para los umbrales"
    finally:
        motor._ONNX_PROCESO.pop(clave, None)
