"""F30: escaner de datos personales (motor/privacidad.py), su uso en la ingesta y su aviso en el lint."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from conftest import RAIZ, crear_proyecto, nota
from ingesta import limpieza
from motor import privacidad as p

# Fuera del escaneo del repositorio: tests y memoria (datos de prueba y del usuario) y las carpetas de herramientas.
EXCLUIR_DIRS = {"tests", "memoria", ".git", "__pycache__", ".pytest_cache", ".ruff_cache", ".benchmarks",
                ".venv", "venv", "build", "dist", "node_modules"}
BINARIOS = {".png", ".jpg", ".jpeg", ".gif", ".ico", ".pdf", ".docx", ".xlsx", ".zip", ".gz", ".whl", ".pyc",
            ".onnx", ".bin", ".db", ".sqlite", ".woff", ".woff2", ".ttf"}
# Excepciones con motivo. Los tres benchmark inventan datos personales a proposito para medir el enmascarado.
# La tabla de docs/palanca3 tiene tamanos en bytes con puntos de miles: el patron de telefono con puntos la toma
# por un numero de 9 cifras. Quitar los puntos cambiaria el enmascarado de la ingesta: decision pendiente.
EXCEPCIONES = {
    "benchmark_duro.py": "corpus sintetico con telefonos inventados",
    "benchmark_ingesta.py": "corpus sintetico con telefonos, tarjeta de prueba y datos inventados",
    "evaluar.py": "corpus sintetico de evaluacion con telefonos inventados",
    "docs/palanca3-reranker-fp16.md": "tabla de tamanos en bytes con puntos (falso positivo de telefono)",
    "app/ui/src/iconos.tsx": "trazos SVG con coordenadas numericas (falso positivo de telefono)",
    "app/ui/src/pantallas/Privacidad.tsx": "trazos SVG con coordenadas numericas (falso positivo de telefono)",
}


def _config(root: Path, perfil: str) -> None:
    cfg = {"perfil": perfil, "code_repo": "", "extra_dirs": []}
    (root / "memoria" / ".mem-config.json").write_text(json.dumps(cfg), encoding="utf-8")


def test_dni_nie_cif_iban_y_tarjeta_solo_con_digito_de_control():
    assert p.privacidad_dni_valido("12345678", "Z")
    assert not p.privacidad_dni_valido("12345678", "A")
    assert p.privacidad_nie_valido("X", "1234567", "L")
    assert not p.privacidad_nie_valido("X", "1234567", "A")
    assert p.privacidad_cif_valido("A58818501")  # digito de control 1
    assert not p.privacidad_cif_valido("A58818502")
    assert p.privacidad_iban_valido("ES91 2100 0418 4502 0005 1332")
    assert not p.privacidad_iban_valido("ES00 2100 0418 4502 0005 1332")
    assert p.privacidad_tarjeta_valida("4111 1111 1111 1111")
    assert not p.privacidad_tarjeta_valida("4111 1111 1111 1112")


def test_hallazgos_dan_linea_y_tipo_y_respetan_dominios_de_ejemplo():
    texto = "Hola\nLlama al 612 345 678 o escribe a ana@empresa.es\nDNI 12345678Z\nSin datos\nescribe a x@example.com"
    assert p.privacidad_hallazgos(texto) == [(2, "email"), (2, "telefono"), (3, "DNI")]


def test_letra_de_dni_incorrecta_no_es_hallazgo():
    assert p.privacidad_hallazgos("ref 12345678A") == []


@pytest.mark.parametrize("bom,codec", [(b"\xff\xfe", "utf-16-le"), (b"\xfe\xff", "utf-16-be")])
def test_nota_utf16_con_bom_se_escanea(bom, codec):
    datos = bom + "Primera linea\nCliente: DNI 12345678Z".encode(codec)
    assert p.privacidad_hallazgos(p.privacidad_leer_texto(datos)) == [(2, "DNI")]


def test_utf8_con_bom_sin_bom_y_bytes_rotos_no_rompen_el_escaneo():
    assert p.privacidad_hallazgos(p.privacidad_leer_texto(b"\xef\xbb\xbfDNI 12345678Z")) == [(1, "DNI")]
    assert p.privacidad_hallazgos(p.privacidad_leer_texto(b"DNI 12345678Z")) == [(1, "DNI")]
    assert p.privacidad_hallazgos(p.privacidad_leer_texto(b"\xff DNI 12345678Z")) == [(1, "DNI")]


def test_ingesta_usa_los_validadores_de_privacidad():
    assert limpieza.iban_valido is p.privacidad_iban_valido
    assert limpieza.dni_valido is p.privacidad_dni_valido
    assert limpieza.TELEFONO is p.PRIVACIDAD_TELEFONO


def test_repositorio_sin_falsos_positivos():
    hallazgos = []
    for f in RAIZ.rglob("*"):
        rel = f.relative_to(RAIZ)
        if not f.is_file() or f.suffix.lower() in BINARIOS or rel.as_posix() in EXCEPCIONES:
            continue
        if any(parte in EXCLUIR_DIRS or parte.endswith(".egg-info") for parte in rel.parts):
            continue
        hallazgos += [f"{rel.as_posix()}:{n} ({tipo})" for n, tipo in
                      p.privacidad_hallazgos(p.privacidad_leer_texto(f.read_bytes()))]
    assert not hallazgos, "\n".join(hallazgos)


def test_avisos_solo_en_perfil_regulado_y_sin_el_dato(tmp_path):
    ruta = tmp_path / "cliente.md"
    ruta.write_bytes(b"\xff\xfe" + "Cliente con DNI 12345678Z".encode("utf-16-le"))
    archivos = [("memoria/notas/cliente.md", ruta)]
    avisos = p.privacidad_avisos(archivos, {"perfil": "despacho"})
    assert avisos == ["memoria/notas/cliente.md:1 posible dato personal (DNI): la subida a la nube queda retenida "
                      "en este perfil"]
    assert p.privacidad_avisos(archivos, {"perfil": "personal"}) == []


def test_lint_de_perfil_regulado_retiene_la_subida(motor, tmp_path):
    root = crear_proyecto(tmp_path, "despacho")
    _config(root, "despacho")
    nota(root, "cliente.md", "El cliente tiene DNI 12345678Z y pidio la cita.")
    avisos = motor.lint_project(root)
    assert any("cliente.md:" in a and "retenida" in a for a in avisos), avisos
    assert "12345678Z" not in "\n".join(avisos)


def test_lint_de_perfil_no_regulado_no_retiene_por_dato_personal(motor, tmp_path):
    root = crear_proyecto(tmp_path, "personal")
    _config(root, "personal")
    nota(root, "contacto.md", "Telefono de Ana: 612 345 678.")
    assert not [a for a in motor.lint_project(root) if "retenida" in a]
