"""F39: recibo verificable de `ask` (motor/recibo.py, `mem.py ask --recibo` y `ask` del MCP con `recibo: true`)."""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

from conftest import nota

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ))

import mcp_tools  # noqa: E402

RECIBO_RE = re.compile(r'^\[RECIBO\] (?P<rel>\S+):L(?P<a>\d+)(?:-(?P<b>\d+))? sha256:(?P<h>[0-9a-f]{16}) "(?P<frase>.*)"$')
CUERPO = ("## Transporte\n"
          "El proveedor de transporte es Logística Ébano 🚚 desde 2026-11.\n"
          "Los envíos urgentes salen los martes.\n")


def _comprobar(linea: str, root: Path) -> re.Match:
    """Lo que haria quien recibe el recibo: releer el archivo y casar huella, linea y frase byte a byte."""
    assert len(linea.encode("utf-8")) <= 400, linea
    m = RECIBO_RE.match(linea)
    assert m, linea
    data = (root / m["rel"]).read_bytes()
    assert hashlib.sha256(data).hexdigest()[:16] == m["h"]
    frase = m["frase"].encode("utf-8")
    assert frase and frase in data
    lineas = data.split(b"\n")
    assert frase in lineas[int(m["a"]) - 1]
    return m


def _mem(root: Path, *args: str) -> str:
    r = subprocess.run([sys.executable, str(root / "memoria" / "mem.py"), *args], cwd=root, capture_output=True,
                       env=dict(os.environ, PYTHONIOENCODING="utf-8"), timeout=120)
    assert r.returncode == 0, r.stderr.decode("utf-8", "replace")
    return r.stdout.decode("utf-8")


def test_recibo_de_bytes_frase_exacta_tope_y_casos_limite(motor):
    data = ("---\nconfirmada: 2026-12-05\n---\n" + CUERPO).encode("utf-8")
    linea = motor.recibo_de_bytes("memoria/notas/proveedores.md", data,
                                  "Transporte: El proveedor de transporte es Logística Ébano 🚚 desde 2026-11.")
    assert linea.endswith('"El proveedor de transporte es Logística Ébano 🚚 desde 2026-11."')
    m = RECIBO_RE.match(linea)
    assert m and m["a"] == "5" and m["frase"].encode("utf-8") in data
    # Pasaje normalizado (sin la frase literal): se cita la linea del archivo que mas palabras comparte.
    linea = motor.recibo_de_bytes("n.md", data, "envios  urgentes … salen los martes")
    assert RECIBO_RE.match(linea)["frase"] == "Los envíos urgentes salen los martes."
    # Linea enorme con multibyte: recorta por el final sin partir un caracter y sigue casando byte a byte.
    largo = ("ñandú " * 400).encode("utf-8")
    linea = motor.recibo_de_bytes("memoria/notas/" + "x" * 150 + ".md", b"# T\n" + largo + b"\n", "ñandú ñandú ñandú")
    assert len(linea.encode("utf-8")) <= 400
    assert RECIBO_RE.match(linea)["frase"].encode("utf-8") in largo
    # CRLF: la frase no arrastra el \r.
    crlf = "# T\r\nEl almacén cierra a las 19:00.\r\n".encode("utf-8")
    frase = RECIBO_RE.match(motor.recibo_de_bytes("c.md", crlf, "almacén cierra"))["frase"]
    assert frase == "El almacén cierra a las 19:00." and frase.encode("utf-8") in crlf
    # Sin frase localizable o archivo que no es UTF-8: archivo y huella, nunca una frase inventada.
    assert motor.recibo_de_bytes("a.md", data, "zzz qqq").endswith("sin frase verificable")
    utf16 = "Hola mundo entero".encode("utf-16")
    assert motor.recibo_de_bytes("b.docx", utf16, "Hola mundo") == \
        f"[RECIBO] b.docx sha256:{hashlib.sha256(utf16).hexdigest()[:16]} sin frase verificable"


def test_cli_ask_con_recibo_y_sin_recibo_identico(proyecto):
    nota(proyecto, "proveedores.md", CUERPO)
    sin = _mem(proyecto, "ask", "proveedor de transporte")
    con = _mem(proyecto, "ask", "proveedor de transporte", "--recibo")
    assert "[RECIBO]" not in sin
    assert con.startswith(sin.rstrip("\n") + "\n")
    _comprobar(con.rstrip("\n").splitlines()[-1], proyecto)
    assert _mem(proyecto, "ask", "proveedor de transporte") == sin  # sin la opcion, igual que antes
    js = json.loads(_mem(proyecto, "ask", "proveedor de transporte", "--json", "--recibo"))
    _comprobar(js["recibo"], proyecto)
    assert "recibo" not in json.loads(_mem(proyecto, "ask", "proveedor de transporte", "--json"))


def test_mcp_ask_con_recibo_y_sin_recibo_identico(proyecto, motor):
    nota(proyecto, "proveedores.md", CUERPO)
    ej = mcp_tools.Ejecutor({"carpeta": str(proyecto)})
    sin, err = ej.herramienta("ask", {"q": "proveedor de transporte"}, 15)
    assert not err and "Ébano" in sin and "[RECIBO]" not in sin
    assert ej.herramienta("ask", {"q": "proveedor de transporte", "recibo": False}, 15) == (sin, False)
    con, err = ej.herramienta("ask", {"q": "proveedor de transporte", "recibo": True}, 15)
    assert not err and con.startswith(sin + "\n")
    m = _comprobar(con.splitlines()[-1], proyecto)
    assert m["rel"] == "memoria/notas/proveedores.md"
    # Sin cita unica no hay recibo.
    assert ej.herramienta("ask", {"q": "kumquat zorrocotroco", "recibo": True}, 15) == ("Sin resultados.", False)
    # El validador del catalogo exige un booleano.
    esquema = mcp_tools.HERRAMIENTAS["ask"][1]
    assert mcp_tools.validar(esquema, {"q": "x", "recibo": True}) is None
    assert mcp_tools.validar(esquema, {"q": "x", "recibo": "si"}) == "recibo debe ser true o false"
    assert mcp_tools.validar(esquema, {"q": "x", "recibo": 1})
