"""Regresiones de seguridad de certeza-app: A1/C1 (id de decision manipulado en la papelera de la bandeja) y
B1/C4 (notas.escribir y notas.crear solo tocan notas .md, sin alias cortos 8.3)."""
from __future__ import annotations

import json
import os

import pytest
from ayuda_app import fallo, llamar, montar_rico

from certeza_app.metodos import Contexto, bandeja
from certeza_app.metodos.notas import etag_de

MALO = "x/../../../../.claude/settings"


@pytest.fixture
def ctx(proyecto) -> Contexto:
    c = Contexto(proyecto.resolve())
    object.__setattr__(c, "ids", montar_rico(c.raiz))
    return c


def _decision_con_id(ctx: Contexto, nuevo_id: str) -> None:
    """Copia la decision en cuarentena con otro id, como llegaria por Git, la nube o un paquete."""
    jsonl = ctx.memoria / "decisiones.jsonl"
    lineas = jsonl.read_text(encoding="utf-8").splitlines()
    registro = next(json.loads(x) for x in lineas if json.loads(x)["id"] == ctx.ids["cuarentena"])
    registro["id"] = nuevo_id
    with open(jsonl, "a", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(registro, ensure_ascii=False) + "\n")


def _fuera_de_la_papelera(ctx: Contexto) -> list[str]:
    papelera = (ctx.memoria / ".mem" / bandeja.PAPELERA).resolve()
    sospechosos = []
    for base in (ctx.raiz.parent, ctx.raiz, ctx.memoria, ctx.memoria / ".mem"):
        for p in base.rglob("settings*"):
            if papelera not in p.resolve().parents:
                sospechosos.append(str(p))
    return sospechosos


@pytest.mark.parametrize("rid", [MALO, "a\\..\\..\\x", "C:evil", "..", "x\x01y", "a:b"])
def test_rechazar_id_manipulado_nunca_sale_de_la_papelera(ctx, rid):
    _decision_con_id(ctx, rid)
    assert fallo(ctx, "bandeja.rechazar", id=rid)[:2] == (-32602, "PARAMETRO_INVALIDO")
    assert fallo(ctx, "bandeja.aprobar", id=rid)[:2] == (-32602, "PARAMETRO_INVALIDO")
    assert not (ctx.raiz / ".claude").exists()
    assert _fuera_de_la_papelera(ctx) == []


def test_papelera_nombra_la_decision_solo_con_un_hash(ctx):
    nombre = bandeja.nombre_papelera("20260101T000000-000000-abcd", MALO)
    assert "/" not in nombre and "\\" not in nombre and ".." not in nombre and "settings" not in nombre
    carpeta = bandeja.papelera(ctx)
    assert (carpeta / nombre).resolve().parent == carpeta.resolve()
    # Un rechazo legitimo deja en la papelera un archivo con el hash, nunca el id.
    assert llamar(ctx, "bandeja.rechazar", id=ctx.ids["cuarentena"])["rechazada"] is True
    nombres = [p.name for p in carpeta.iterdir() if p.name.endswith(".json")]
    assert len(nombres) == 1 and ctx.ids["cuarentena"] not in nombres[0]
    registro = json.loads((carpeta / bandeja.REGISTRO).read_text(encoding="utf-8").splitlines()[-1])
    assert registro["archivo"] == nombres[0] and registro["id"] == ctx.ids["cuarentena"]


@pytest.mark.parametrize("rel", ["mem.py", "_mem_motor.py", "decisiones.jsonl", "DECISIONES.JSONL",
                                 ".mem-config.json", "notas/script.py", "decisiones-indice.md",
                                 "DECISIONES-INDICE.md", "DECISI~1.JSO", "notas/NOTA~1.MD"])
def test_escribir_solo_notas_md(ctx, rel):
    p = ctx.memoria / rel
    if not p.exists() and "~" not in rel:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"original\n")
    datos = p.read_bytes() if p.exists() else b""
    code, _, _ = fallo(ctx, "notas.escribir", ruta=rel, contenido="import os\n", etag_base=etag_de(datos))
    assert code == -32602
    if p.exists():
        assert p.read_bytes() == datos


@pytest.mark.parametrize("rel", ["notas/x.py", "mem.py", "notas/x.jsonl", "notas/A~1.md", "decisiones-indice.md"])
def test_crear_solo_notas_md(ctx, rel):
    assert fallo(ctx, "notas.crear", ruta=rel, contenido="x")[0] == -32602
    assert not (ctx.memoria / rel).exists() or rel == "decisiones-indice.md"


@pytest.mark.skipif(os.name != "nt", reason="los alias cortos 8.3 solo existen en Windows")
def test_alias_corto_real_de_windows_no_escribe_otro_archivo(ctx):
    import ctypes

    largo = ctx.memoria / "decisiones-largas.jsonl"
    largo.write_bytes(b"{}\n")
    buf = ctypes.create_unicode_buffer(1024)
    ctypes.windll.kernel32.GetShortPathNameW.restype = ctypes.c_uint32
    ctypes.windll.kernel32.GetShortPathNameW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint32]
    if not ctypes.windll.kernel32.GetShortPathNameW(str(largo), buf, 1024) or "~" not in os.path.basename(buf.value):
        pytest.skip("este volumen no crea nombres cortos 8.3")
    corto = os.path.basename(buf.value)
    assert fallo(ctx, "notas.escribir", ruta=corto, contenido="x", etag_base=etag_de(b"{}\n"))[0] == -32602
    assert largo.read_bytes() == b"{}\n"


def test_escribir_nota_md_sigue_funcionando_y_admite_mayusculas_en_windows(ctx):
    rel = "notas/cuota.md"
    leida = llamar(ctx, "notas.leer", ruta=rel)
    r = llamar(ctx, "notas.escribir", ruta=rel, contenido=leida["contenido"] + "x", etag_base=leida["etag"])
    assert r["ruta"] == rel
    if os.name == "nt":
        r2 = llamar(ctx, "notas.escribir", ruta="notas/CUOTA.md", contenido=leida["contenido"],
                    etag_base=r["etag"])
        assert r2["ruta"] == "notas/CUOTA.md"
