"""Workflow de publicacion: solo manual, OIDC solo en los jobs de publicacion y sin secretos."""
import re
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]
WORKFLOW = RAIZ / ".github" / "workflows" / "release.yml"
ACCION = "pypa/gh-action-pypi-publish@"


def _texto():
    return WORKFLOW.read_text(encoding="utf-8")


def _seccion(texto, clave):
    lineas = texto.splitlines()
    i = lineas.index(f"{clave}:")
    fin = next((j for j in range(i + 1, len(lineas)) if lineas[j] and not lineas[j].startswith(" ")), len(lineas))
    return "\n".join(lineas[i + 1:fin])


def _jobs(texto):
    cuerpo = texto.split("\njobs:\n", 1)[1]
    cabeceras = list(re.finditer(r"(?m)^  ([\w-]+):\s*$", cuerpo))
    bloques = {}
    for i, m in enumerate(cabeceras):
        fin = cabeceras[i + 1].start() if i + 1 < len(cabeceras) else len(cuerpo)
        bloques[m.group(1)] = cuerpo[m.end():fin]
    return bloques


def test_solo_se_lanza_a_mano():
    disparadores = re.findall(r"(?m)^  ([a-z_]+):", _seccion(_texto(), "on"))
    assert disparadores == ["workflow_dispatch"]


def test_permisos_por_defecto_solo_lectura():
    assert _seccion(_texto(), "permissions").strip() == "contents: read"


def test_publicacion_con_oidc_entorno_y_acción_fijada():
    jobs = _jobs(_texto())
    publicadores = {n: b for n, b in jobs.items() if ACCION in b}
    assert set(publicadores) == {"publicar-certeza", "publicar-certeza-server"}
    for nombre, bloque in publicadores.items():
        assert "id-token: write" in bloque, nombre
        assert re.search(r"(?m)^    environment:\n      name: pypi$", bloque), nombre
        assert re.search(ACCION + r"[0-9a-f]{40}", bloque), f"{nombre}: la accion debe ir fijada por SHA"
        assert "needs: construir" in bloque, nombre
        assert "if: github.ref == 'refs/heads/main'" in bloque, nombre
        assert "username:" not in bloque and "password:" not in bloque, nombre


def test_solo_los_jobs_de_publicacion_piden_id_token():
    jobs = _jobs(_texto())
    for nombre, bloque in jobs.items():
        if nombre not in ("publicar-certeza", "publicar-certeza-server"):
            assert "id-token" not in bloque, nombre


def test_sin_secretos_ni_tokens_en_el_texto():
    texto = _texto()
    assert "secrets." not in texto
    assert not re.search(r"pypi-[A-Za-z0-9_-]{16,}", texto)
    assert "password" not in texto.lower()


def test_yaml_es_valido():
    yaml = pytest.importorskip("yaml")
    datos = yaml.safe_load(_texto())
    assert set(datos["jobs"]) == {"construir", "publicar-certeza", "publicar-certeza-server"}


def test_documento_de_publicacion_cubre_los_cuatro_canales():
    texto = (RAIZ / "docs" / "publicar.md").read_text(encoding="utf-8")
    for canal in ("PyPI", "MCP Registry", "Claude", "GitHub Releases"):
        assert canal in texto, canal
