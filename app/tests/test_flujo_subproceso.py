"""Flujo completo por el proceso real `python -I -m certeza_app.rpc` (como lo lanza la app de escritorio): el motor
carga con -I, las notas conservan sus bytes por el tubo, la huella base frena un conflicto, la barrera de secretos
actua y ni stdout ni stderr llevan nada que no sea protocolo o codigos."""
from __future__ import annotations

import hashlib
import json
import subprocess

from ayuda_app import ESQUEMA, SECRETO, cumple


def _pet(rid, metodo, **params) -> bytes:
    return json.dumps({"jsonrpc": "2.0", "id": rid, "method": metodo, "params": params},
                      ensure_ascii=False).encode("utf-8") + b"\n"


def test_flujo_completo_por_subproceso(python_app, proyecto, tmp_path):
    cwd = tmp_path / "cwd"
    cwd.mkdir()
    (cwd / "json.py").write_text("raise SystemExit(99)\n", encoding="utf-8")
    contenido = "﻿---\r\nconfirmada: 2099-01-01\r\nfuente: prueba\r\n---\r\n# Flujo\r\n\r\n" \
                "La clave del almacen de Vigo es la puerta azul.\r\n| a | b |\r\n|---|---|\r\nsin salto final"
    datos = contenido.encode("utf-8")
    etag = "sha256:" + hashlib.sha256(datos).hexdigest()
    viejo = "sha256:" + hashlib.sha256(b"# Uno\n").hexdigest()
    entrada = b"".join([
        _pet(1, "sistema.info"),
        _pet(2, "notas.crear", ruta="notas/flujo.md", contenido=contenido),
        _pet(3, "notas.leer", ruta="notas/flujo.md"),
        _pet(4, "notas.escribir", ruta="notas/flujo.md", contenido=contenido, etag_base=etag),
        _pet(5, "notas.escribir", ruta="notas/flujo.md", contenido="pisada", etag_base=viejo),
        _pet(6, "decisiones.decidir", titulo="Almacen de Vigo", decision="La puerta del almacen de Vigo es azul"),
        _pet(7, "buscar.ask", q="puerta del almacen de Vigo", recibo=True),
        _pet(8, "decisiones.listar"),
        _pet(9, "bandeja.listar"),
        _pet(10, "notas.escribir", ruta="notas/flujo.md", contenido=f"token {SECRETO}", etag_base=etag),
        _pet(11, "notas.listar"),
        _pet(12, "sistema.ping"),
    ])
    r = subprocess.run([python_app, "-I", "-m", "certeza_app.rpc", "--carpeta", str(proyecto)], input=entrada,
                       capture_output=True, cwd=str(cwd), timeout=300)
    assert r.returncode == 0, r.stderr
    lineas = r.stdout.split(b"\n")
    assert lineas[-1] == b"" and len(lineas) == 13
    resp = {x["id"]: x for x in map(json.loads, lineas[:-1])}
    info = resp[1]["result"]
    assert info["metodos_disponibles"] == sorted(ESQUEMA["x-metodos"]) and len(info["metodos_disponibles"]) == 29
    assert resp[2]["result"] == {"ruta": "notas/flujo.md", "etag": etag}
    assert resp[3]["result"]["contenido"] == contenido and resp[3]["result"]["etag"] == etag
    assert resp[4]["result"]["etag"] == etag
    assert (proyecto / "memoria" / "notas" / "flujo.md").read_bytes() == datos
    err = resp[5]["error"]
    assert (err["code"], err["data"]["codigo"], err["data"]["etag_actual"]) == (-32000, "CONFLICTO", etag)
    did = resp[6]["result"]["id"]
    ask = resp[7]["result"]
    cumple("buscar.ask", "result", ask)
    assert ask["estado"] == "respuesta" and did in ask["ids"] and ask["recibo"].startswith("[RECIBO] ")
    assert did in {d["id"] for d in resp[8]["result"]["decisiones"]}
    cumple("bandeja.listar", "result", resp[9]["result"])
    assert resp[10]["error"]["data"]["codigo"] == "SECRETO_BLOQUEADO"
    assert (proyecto / "memoria" / "notas" / "flujo.md").read_bytes() == datos
    assert "notas/flujo.md" in {n["ruta"] for n in resp[11]["result"]["notas"]}
    assert resp[12]["result"] == {"ok": True}
    assert SECRETO.encode() not in r.stdout + r.stderr and b"Traceback" not in r.stderr
    assert b"almacen" not in r.stderr.lower() and b"Vigo" not in r.stderr
