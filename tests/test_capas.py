"""Capas de memoria (F16, L60): proyecto, privada y equipo (certeza-server real por HTTP)."""
from __future__ import annotations

import http.server
import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

import pytest

from conftest import RAIZ, crear_proyecto, nota

sys.path.insert(0, str(RAIZ))
import mcp_tools  # noqa: E402


@pytest.fixture(autouse=True)
def politica_limpia(motor, monkeypatch):
    monkeypatch.delenv("CERTEZA_PRIVACIDAD", raising=False)
    monkeypatch.delenv("MEM_SOLO_LECTURA", raising=False)
    motor.politica_desactivar()
    yield
    motor.politica_desactivar()


def _config(root: Path, **extra) -> None:
    p = root / "memoria" / ".mem-config.json"
    cfg = json.loads(p.read_text(encoding="utf-8"))
    cfg.update(extra)
    p.write_text(json.dumps(cfg), encoding="utf-8")


def _mem(root: Path, *args: str, env: dict | None = None) -> str:
    r = subprocess.run([sys.executable, str(root / "memoria" / "mem.py"), "--root", str(root), *args],
                       capture_output=True, text=True, encoding="utf-8", timeout=120,
                       env={**os.environ, **(env or {})})
    assert r.returncode == 0, r.stderr
    return r.stdout


def _proyecto_y_privada(tmp_path: Path) -> tuple[Path, Path]:
    root = crear_proyecto(tmp_path, "proyecto")
    nota(root, "proveedores.md", "## Transporte\nEl proveedor de transporte es Logística Ébano desde 2026-11.")
    priv = crear_proyecto(tmp_path, "privada")
    nota(priv, "personal.md", "## Salud\nMi médico de cabecera es la doctora Iratxe Zubia.")
    return root, priv


# ---------------------------------------------------------------------
# Identidad: sin capas, la salida es la de siempre
# ---------------------------------------------------------------------
def test_sin_capas_la_salida_es_identica_byte_a_byte(tmp_path):
    root, _ = _proyecto_y_privada(tmp_path)
    ordenes = [("ask", "proveedor de transporte"), ("ask", "médico de cabecera"), ("ask", "--json", "transporte"),
               ("search", "transporte"), ("search", "--json", "transporte"), ("for-file", "memoria/notas/proveedores.md")]
    base = [_mem(root, *o) for o in ordenes]
    for capas in ({}, {"privada": {"carpeta": "../privada", "activa": False}}, {"equipo": {"url": ""}}, []):
        _config(root, capas=capas)
        assert [_mem(root, *o) for o in ordenes] == base, capas
    assert not any("[capa:" in s for s in base)


def test_sin_capas_mcp_y_arranque_no_cambian(tmp_path, motor):
    root, _ = _proyecto_y_privada(tmp_path)
    antes = mcp_tools.Ejecutor({"carpeta": str(root)}).herramienta("ask", {"q": "proveedor de transporte"}, 15)
    _config(root, capas={})
    despues = mcp_tools.Ejecutor({"carpeta": str(root)}).herramienta("ask", {"q": "proveedor de transporte"}, 15)
    assert antes == despues and "Ébano" in antes[0] and "[capa:" not in antes[0]
    assert motor.capa_config(root) == {} and motor._capa_al_arrancar(root) == []


# ---------------------------------------------------------------------
# Capa privada
# ---------------------------------------------------------------------
def test_privada_cli_etiqueta_cada_capa_y_ordena_por_banda(tmp_path):
    root, priv = _proyecto_y_privada(tmp_path)
    _config(root, capas={"privada": {"carpeta": "../privada"}})
    texto = _mem(root, "ask", "médico de cabecera").strip().splitlines()
    assert texto[0].startswith("[capa: privada] ") and "Iratxe Zubia" in texto[0]
    assert texto[-1].startswith("[capa: proyecto] Sin resultados.")
    otra = _mem(root, "ask", "proveedor de transporte").strip().splitlines()
    assert otra[0].startswith("[capa: proyecto] ") and "Ébano" in otra[0]
    assert otra[-1].startswith("[capa: privada] Sin resultados.")
    datos = json.loads(_mem(root, "ask", "--json", "médico de cabecera"))
    assert datos["capa"] == "privada" and datos["estado"] == "respuesta"
    assert [c["capa"] for c in datos["capas"]] == ["privada", "proyecto"]
    ident = datos["ids"][0]
    ampliado = _mem(root, "expand", f"privada:{ident}")
    assert ampliado.startswith("[capa: privada] ") and f"[{ident}]" in ampliado and "Iratxe" in ampliado
    busca = _mem(root, "search", "médico")
    assert busca.startswith("[capa: proyecto]\nSin resultados.\n[capa: privada]\n") and "Iratxe" in busca
    filas = json.loads(_mem(root, "search", "--json", "médico"))
    assert filas and {f["capa"] for f in filas} == {"privada"}
    # La memoria del proyecto nunca indexa la privada.
    assert "Iratxe" not in _mem(root, "search", "--json", "médico", env={"MEM_SOLO_LECTURA": "1"})


def test_privada_nunca_llega_al_federado(tmp_path):
    root, _ = _proyecto_y_privada(tmp_path)
    _config(root, capas={"privada": {"carpeta": "../privada"}})
    federado = _mem(root, "ask", "médico de cabecera", env={"MEM_SOLO_LECTURA": "1"})
    assert "Iratxe" not in federado and "[capa:" not in federado


@pytest.mark.parametrize("carpeta, error", [
    ("memoria/privada", "dentro de memoria/"),
    (".", "dentro de memoria/"),
    ("../no-existe", "su propia carpeta memoria/"),
    (7, "debe ser una ruta"),
])
def test_privada_mal_situada_queda_desactivada(tmp_path, motor, carpeta, error):
    root, _ = _proyecto_y_privada(tmp_path)
    (root / "memoria" / "privada" / "memoria").mkdir(parents=True)
    _config(root, capas={"privada": {"carpeta": carpeta}})
    assert error in motor.capa_config(root)["privada"]["error"]
    assert any("Capa privada desactivada" in a for a in motor._capa_al_arrancar(root))
    salida = _mem(root, "ask", "proveedor de transporte")
    assert "[capa: privada] No disponible (" in salida and "[capa: proyecto]" in salida


def test_privada_en_mcp_ask_y_expand(tmp_path):
    root, priv = _proyecto_y_privada(tmp_path)
    _config(root, capas={"privada": {"carpeta": str(priv)}})
    ej = mcp_tools.Ejecutor({"carpeta": str(root)})
    texto, err = ej.herramienta("ask", {"q": "médico de cabecera"}, 15)
    assert not err
    lineas = texto.splitlines()
    assert lineas[0].startswith("[capa: privada] ") and "Iratxe" in lineas[0]
    assert lineas[-1].startswith("[capa: proyecto] Sin resultados.")
    ident = re.search(r"\[capa: privada\] (?:\[VERIFICA\] )?\[([^\]]+)\]", texto).group(1)
    ampliado, err = ej.herramienta("expand", {"id": f"privada:{ident}"}, 15)
    assert not err and ampliado.startswith(f"[capa: privada] [{ident}]") and "Iratxe" in ampliado
    assert ej.herramienta("expand", {"id": "equipo:abc"}, 15)[0].startswith("NOT_FOUND")
    # El catalogo MCP no cambia: las capas salen de la configuracion.
    assert len(mcp_tools.json_canonico(mcp_tools.catalogo(True, True)).encode("utf-8")) == 2300


# ---------------------------------------------------------------------
# Orden: por banda y prioridad de capa, nunca por puntuacion
# ---------------------------------------------------------------------
def test_orden_por_banda_y_capa_sin_mirar_puntuaciones(motor):
    rs = [
        {"capa": "proyecto", "estado": "zona_gris", "banda": "VERIFICA", "score": 99.0, "texto": "a"},
        {"capa": "equipo", "estado": "respuesta", "banda": "VERIFICA", "score": 0.1, "texto": "b"},
        {"capa": "privada", "estado": "respuesta", "banda": "FIRME", "score": 0.0, "texto": "c"},
        {"capa": "proyecto", "estado": "respuesta", "banda": "FIRME", "score": -5.0, "texto": "d"},
        motor.capa_no_disponible("equipo", "x"),
    ]
    orden = [(r["capa"], r["texto"]) for r in motor.capa_ordenar(rs)]
    assert orden == [("proyecto", "d"), ("privada", "c"), ("equipo", "b"), ("proyecto", "a"),
                     ("equipo", "No disponible (x).")]


# ---------------------------------------------------------------------
# Capa de equipo: politica, servidor real y fallos
# ---------------------------------------------------------------------
def _equipo(root: Path, url: str, clave: str = "cz_prueba_123", **extra) -> None:
    # clave_archivo solo vale dentro de ~/.certeza/ (H1); el HOME de las pruebas es temporal.
    (Path.home() / ".certeza").mkdir(exist_ok=True)
    (Path.home() / ".certeza" / "clave.txt").write_text(clave + "\n", encoding="utf-8")
    _config(root, privacidad=extra.pop("privacidad", "equipo"),
            capas={"equipo": {"url": url, "clave_archivo": "~/.certeza/clave.txt", **extra}})


@pytest.mark.parametrize("modo", ["privado", "air-gapped", None])
def test_equipo_bloqueada_sin_privacidad_equipo_no_abre_red(tmp_path, motor, monkeypatch, modo):
    root, _ = _proyecto_y_privada(tmp_path)
    _equipo(root, "https://memoria.ejemplo.test", privacidad=modo)

    def prohibido():
        raise AssertionError("no debe abrir ninguna conexion")

    monkeypatch.setattr(motor, "_capa_opener", prohibido)
    res = motor.capa_ask(root, "proveedor de transporte")
    eq = next(r for r in res["capas"] if r["capa"] == "equipo")
    assert eq["estado"] == "no_disponible" and "bloqueada por la privacidad" in eq["texto"]
    assert res["capa"] == "proyecto" and "Ébano" in res["texto"]
    assert any("bloqueada por la privacidad" in a for a in motor._capa_al_arrancar(root))


def test_equipo_variable_de_entorno_endurece_y_bloquea(tmp_path, motor, monkeypatch):
    root, _ = _proyecto_y_privada(tmp_path)
    _equipo(root, "https://memoria.ejemplo.test")
    monkeypatch.setenv("CERTEZA_PRIVACIDAD", "air-gapped")
    monkeypatch.setattr(motor, "_capa_opener", lambda: (_ for _ in ()).throw(AssertionError("red")))
    eq = motor.capa_equipo_ask(root, motor.capa_config(root)["equipo"], "x")
    assert "bloqueada por la privacidad air-gapped" in eq["texto"]


def test_equipo_exige_https_fuera_del_propio_equipo(tmp_path, motor):
    root, _ = _proyecto_y_privada(tmp_path)
    _equipo(root, "http://memoria.ejemplo.test")
    assert motor.capa_config(root)["equipo"]["error"] == "exige https:// salvo en el propio equipo"
    _equipo(root, "http://127.0.0.1:9")
    assert motor.capa_config(root)["equipo"]["error"] == ""


@pytest.fixture
def certeza_server(tmp_path):
    """certeza-server real (Starlette + uvicorn) en un puerto efimero de 127.0.0.1, con un espacio y su clave."""
    pytest.importorskip("starlette")
    uvicorn = pytest.importorskip("uvicorn")
    if str(RAIZ / "servidor") not in sys.path:
        sys.path.insert(0, str(RAIZ / "servidor"))
    from certeza_server.app import Config, crear_app

    app = crear_app(Config(datos=tmp_path / "datos", procesos=0))
    espacio = app.state.control.crear_espacio("Equipo")
    clave = app.state.control.crear_clave(espacio, "escritura")
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_level="error", ws="none"))
    hilo = threading.Thread(target=server.run, daemon=True)
    hilo.start()
    limite = time.monotonic() + 20
    while not server.started and time.monotonic() < limite:
        time.sleep(0.05)
    assert server.started
    url = f"http://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}"
    cuerpo = ("---\nname: impresora\ndescription: impresora\nconfirmada: 2026-12-10\nfuente: prueba\n---\n"
              "## Oficina\nLa impresora del equipo es una Brother HL-L2350 en la segunda planta.\n").encode("utf-8")
    req = urllib.request.Request(f"{url}/v1/notas/notas/impresora.md", data=cuerpo, method="PUT",
                                 headers={"Authorization": f"Bearer {clave}"})
    with urllib.request.urlopen(req, timeout=20) as r:
        assert r.status in (200, 201)
    yield url, clave
    server.should_exit = True
    hilo.join(10)


def test_equipo_contra_certeza_server_real(tmp_path, motor, certeza_server):
    url, clave = certeza_server
    root, priv = _proyecto_y_privada(tmp_path)
    _equipo(root, url, clave)
    res = motor.capa_ask(root, "impresora del equipo")
    eq = next(r for r in res["capas"] if r["capa"] == "equipo")
    assert eq["estado"] == "respuesta" and "Brother" in eq["texto"] and eq["ids"]
    assert res["capa"] == "equipo" and res["texto"].startswith("[capa: equipo] ")
    assert "[capa: proyecto] Sin resultados." in res["texto"]
    # CLI y MCP con el mismo servidor.
    cli = _mem(root, "ask", "impresora del equipo")
    assert cli.startswith("[capa: equipo] ") and "Brother" in cli
    ampliado = _mem(root, "expand", f"equipo:{eq['ids'][0]}")
    assert ampliado.startswith("[capa: equipo] ") and "Brother" in ampliado
    ej = mcp_tools.Ejecutor({"carpeta": str(root)})
    texto, err = ej.herramienta("ask", {"q": "impresora del equipo"}, 15)
    assert not err and texto.startswith("[capa: equipo] ") and "Brother" in texto
    texto, err = ej.herramienta("expand", {"id": f"equipo:{eq['ids'][0]}"}, 15)
    assert not err and texto.startswith("[capa: equipo] ") and "Brother" in texto
    # Clave mala: la capa remota queda no disponible y la local responde igual.
    _equipo(root, url, "cz_falsa_000")
    res = motor.capa_ask(root, "proveedor de transporte")
    eq = next(r for r in res["capas"] if r["capa"] == "equipo")
    assert eq["texto"] == "No disponible (credencial rechazada)."
    assert res["capa"] == "proyecto" and "Ébano" in res["texto"]


class _Falso(http.server.BaseHTTPRequestHandler):
    """Servidor HTTP minimo para los fallos: guarda las peticiones y responde lo que diga `modo`."""
    peticiones: list = []
    modo = "ok"
    destino = ""

    def log_message(self, *a):
        pass

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        type(self).peticiones.append({"ruta": self.path, "auth": self.headers.get("Authorization"),
                                      "cuerpo": json.loads(self.rfile.read(n) or b"{}")})
        if self.modo == "lento":
            time.sleep(3)
        if self.modo == "redirige":
            self.send_response(302)
            self.send_header("Location", self.destino)
            self.end_headers()
            return
        texto = {"secreto": "clave " + "sk-ant-" + "a1B2" * 8}.get(self.modo, "[abc] Nota: dato del equipo")
        datos = json.dumps({"estado": "respuesta", "banda": "VERIFICA", "ids": ["abc"], "texto": texto}).encode()
        try:
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(datos)))
            self.end_headers()
            self.wfile.write(datos)
        except OSError:
            pass  # el cliente ya se fue (prueba del plazo)


@pytest.fixture
def falso():
    servidores = []

    def arrancar(modo: str):
        cls = type("H", (_Falso,), {"peticiones": [], "modo": modo})
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), cls)
        srv.daemon_threads = True
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        servidores.append(srv)
        return f"http://127.0.0.1:{srv.server_address[1]}", cls

    yield arrancar
    for srv in servidores:
        srv.shutdown()
        srv.server_close()


def test_equipo_lento_no_bloquea_la_respuesta_local(tmp_path, motor, falso):
    url, _ = falso("lento")
    root, _ = _proyecto_y_privada(tmp_path)
    _equipo(root, url, timeout=0.5)
    t0 = time.perf_counter()
    res = motor.capa_ask(root, "proveedor de transporte")
    assert time.perf_counter() - t0 < 2.5
    eq = next(r for r in res["capas"] if r["capa"] == "equipo")
    assert eq["texto"] == "No disponible (tiempo agotado)."
    assert res["texto"].startswith("[capa: proyecto] ") and "Ébano" in res["texto"]


def test_equipo_no_sigue_redirecciones_ni_envia_la_privada(tmp_path, motor, falso):
    otro, cls_otro = falso("ok")
    url, cls = falso("redirige")
    cls.destino = f"{otro}/v1/ask"
    root, priv = _proyecto_y_privada(tmp_path)
    _equipo(root, url, "cz_prueba_123")
    _config(root, capas={"privada": {"carpeta": "../privada"},
                         "equipo": {"url": url, "clave_archivo": "~/.certeza/clave.txt"}})
    res = motor.capa_ask(root, "médico de cabecera", alts=["doctora de familia"])
    eq = next(r for r in res["capas"] if r["capa"] == "equipo")
    assert eq["texto"] == "No disponible (el servidor respondio 302)."
    assert cls_otro.peticiones == []  # la credencial no salio hacia otro destino
    assert cls.peticiones == [{"ruta": "/v1/ask", "auth": "Bearer cz_prueba_123",
                               "cuerpo": {"q": "médico de cabecera", "alt": ["doctora de familia"]}}]
    assert res["capa"] == "privada" and "Iratxe" in res["texto"]


def test_equipo_retiene_lo_que_parece_una_clave(tmp_path, motor, falso):
    url, _ = falso("secreto")
    root, _ = _proyecto_y_privada(tmp_path)
    _equipo(root, url)
    eq = motor.capa_equipo_ask(root, motor.capa_config(root)["equipo"], "x")
    assert eq["estado"] == "no_disponible" and "parece contener una clave" in eq["texto"]
    url, _ = falso("ok")
    _equipo(root, url)
    eq = motor.capa_equipo_ask(root, motor.capa_config(root)["equipo"], "x")
    assert eq == {"capa": "equipo", "estado": "respuesta", "banda": "VERIFICA", "ids": ["abc"],
                  "texto": "[abc] Nota: dato del equipo"}
