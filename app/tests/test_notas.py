"""Pruebas de `notas.*`: bytes exactos (test de oro de 200 notas), huella base, barrera de secretos y arbol."""
from __future__ import annotations

import os
import random
import unicodedata
from pathlib import Path

import pytest
from ayuda_app import SECRETO, cumple, escribir_nota, fallo, hablar, llamar, montar_rico

from certeza_app.metodos import Contexto
from certeza_app.metodos.notas import etag_de


@pytest.fixture
def ctx(proyecto) -> Contexto:
    return Contexto(proyecto.resolve())


# ---------------------------------------------------------------------
# Test de oro: 200 notas sinteticas variadas
# ---------------------------------------------------------------------
FRONTMATTER = [
    "",
    "---\nconfirmada: 2026-12-01\nfuente: acta\n---\n",
    "---\ntags:\n  - proyecto\n  - \"cliente/alfa\"\naliases: [Alfa, \"A. Alfa\"]\ncssclasses: ancha\n"
    "description: >\n  texto en bloque\n  de dos lineas\ncreated: 2026-01-02T10:11:12\n---\n",
    "---\ntitle: 'Comillas \"dobles\" y simples'\npublish: true\nrating: 4.5\nlista: []\nvacio:\n---\n",
    "---\r\nconfianza: cuarentena\r\nautor: Ana\r\n---\r\n",
]
TROZOS = [
    "# Título con acentos: áéíóú ñ Ü ç\n",
    "Emoji 🧠✅🇪🇸 y ZWJ 👩‍💻 juntos.\n",
    "日本語の記憶と中文笔记，한국어도.\n",
    "שלום עולם — texto RTL مرحبا\n",
    "Combinado é frente a precompuesto é (" + unicodedata.normalize("NFD", "camión") + ").\n",
    "| col A | col B |\n|:--|--:|\n| 1 | 2 |\n| `x|y` | **negrita** |\n",
    "Enlaces [[otra nota]], [[carpeta/nota#Sección|alias]] y ![[imagen.png]].\n",
    "> [!note] Aviso\n> dentro de un callout\n",
    "```python\ndef f():\n\treturn 'tab'\n```\n",
    "Espacios al final   \nY un tabulador\tdentro.\n",
    "- [ ] tarea pendiente\n- [x] hecha\n  - sublista con NBSP aquí\n",
    "<!-- comentario html --> y %%comentario obsidian%%\n",
    "Linea muy larga " + "palabra " * 300 + "\n",
    "\n\n\n",
    "Salto de pagina\x0cy caracter nulo\x00en medio.\n",
    "$$ e^{i\\pi} + 1 = 0 $$ y footnote[^1]\n\n[^1]: nota al pie\n",
]


def _nota_sintetica(i: int) -> bytes:
    rnd = random.Random(i)
    cuerpo = rnd.choice(FRONTMATTER) + "".join(rnd.sample(TROZOS, rnd.randint(1, 6)))
    salto = rnd.choice(["\n", "\r\n", "mixto", "\r"])
    if salto == "\r\n":
        cuerpo = cuerpo.replace("\r\n", "\n").replace("\n", "\r\n")
    elif salto == "\r":
        cuerpo = cuerpo.replace("\r\n", "\n").replace("\n", "\r")
    elif salto == "mixto":
        cuerpo = "".join(c + ("\r" if c == "\n" and rnd.random() < 0.3 else "") for c in cuerpo)
    if rnd.random() < 0.3:
        cuerpo = cuerpo.rstrip("\r\n")  # sin salto final
    datos = cuerpo.encode("utf-8")
    if rnd.random() < 0.35:
        datos = b"\xef\xbb\xbf" + datos
    if i == 0:
        return b""
    if i == 1:
        return b"\xef\xbb\xbf"
    return datos


def test_oro_200_notas_abrir_y_guardar_deja_los_mismos_bytes(ctx):
    originales = {}
    for i in range(200):
        rel = f"notas/oro/n{i:03d}.md" if i % 3 else f"notas/oro-{i:03d}.md"
        originales[rel] = _nota_sintetica(i)
        p = ctx.memoria / Path(rel)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(originales[rel])
    assert len(set(originales.values())) > 150  # variedad real
    assert any(d.startswith(b"\xef\xbb\xbf") for d in originales.values())
    assert any(b"\r\n" in d for d in originales.values()) and any(b"\n" in d.replace(b"\r\n", b"") for d in
                                                                    originales.values())
    for rel, datos in originales.items():
        leida = llamar(ctx, "notas.leer", ruta=rel)
        cumple("notas.leer", "result", leida)
        assert leida["etag"] == etag_de(datos) and leida["contenido"].encode("utf-8") == datos, rel
        # 1) Guardar sin cambios: mismos bytes.
        r = llamar(ctx, "notas.escribir", ruta=rel, contenido=leida["contenido"], etag_base=leida["etag"])
        assert r == {"ruta": rel, "etag": etag_de(datos)}
        assert (ctx.memoria / Path(rel)).read_bytes() == datos, rel
        # 2) Editar y deshacer (dos escrituras atomicas reales): otra vez los mismos bytes.
        r2 = llamar(ctx, "notas.escribir", ruta=rel, contenido=leida["contenido"] + "x", etag_base=r["etag"])
        assert (ctx.memoria / Path(rel)).read_bytes() == datos + b"x"
        r3 = llamar(ctx, "notas.escribir", ruta=rel, contenido=leida["contenido"], etag_base=r2["etag"])
        assert r3["etag"] == etag_de(datos) and (ctx.memoria / Path(rel)).read_bytes() == datos, rel
    restos = [p for p in ctx.memoria.rglob("*") if p.name.endswith(".certeza-tmp")]
    assert restos == []


def test_escribir_respeta_exactamente_lo_que_manda_la_interfaz(ctx):
    rel = "notas/uno.md"
    leida = llamar(ctx, "notas.leer", ruta=rel)
    nuevo = "﻿---\r\ntags: [a]\r\n---\r\n# Uno\r\n\r\n| a | b |\n|---|---|\r\nfin sin salto"
    r = llamar(ctx, "notas.escribir", ruta=rel, contenido=nuevo, etag_base=leida["etag"])
    assert (ctx.memoria / "notas" / "uno.md").read_bytes() == nuevo.encode("utf-8")
    assert r["etag"] == etag_de(nuevo.encode("utf-8"))


# ---------------------------------------------------------------------
# Huella base (conflicto)
# ---------------------------------------------------------------------
def test_conflicto_si_la_nota_cambio_en_disco(ctx):
    rel = "notas/uno.md"
    leida = llamar(ctx, "notas.leer", ruta=rel)
    otra = b"# Uno\r\nEditada en Obsidian mientras tanto.\r\n"
    (ctx.memoria / "notas" / "uno.md").write_bytes(otra)
    code, codigo, data = fallo(ctx, "notas.escribir", ruta=rel, contenido="# Uno\npisada\n", etag_base=leida["etag"])
    assert (code, codigo) == (-32000, "CONFLICTO")
    assert data["etag_actual"] == etag_de(otra) and data["sha_actual"] == etag_de(otra)[7:]
    assert (ctx.memoria / "notas" / "uno.md").read_bytes() == otra
    # Con la huella nueva si escribe.
    llamar(ctx, "notas.escribir", ruta=rel, contenido="# Uno\nbien\n", etag_base=data["etag_actual"])
    assert (ctx.memoria / "notas" / "uno.md").read_bytes() == b"# Uno\nbien\n"


def test_conflicto_justo_antes_de_sustituir(ctx, monkeypatch):
    """La huella se comprueba otra vez despues de escribir el temporal: un cambio entre medias no se pisa."""
    from certeza_app.metodos import notas

    rel = "notas/uno.md"
    leida = llamar(ctx, "notas.leer", ruta=rel)
    def colar(tmp, destino):
        raise AssertionError("no debe llegar a sustituir")

    real_sha = notas._sha_actual

    def sha_con_carrera(destino):
        destino.write_bytes(b"carrera\n")
        return real_sha(destino)

    monkeypatch.setattr(notas, "_reemplazar", colar)
    monkeypatch.setattr(notas, "_sha_actual", sha_con_carrera)
    code, codigo, _ = fallo(ctx, "notas.escribir", ruta=rel, contenido="# nuevo\n", etag_base=leida["etag"])
    assert (code, codigo) == (-32000, "CONFLICTO")
    assert (ctx.memoria / "notas" / "uno.md").read_bytes() == b"carrera\n"
    assert not [p for p in (ctx.memoria / "notas").iterdir() if p.name.endswith(".certeza-tmp")]


def test_errores_de_lectura_y_escritura(ctx):
    (ctx.memoria / "notas" / "latin1.md").write_bytes("Año".encode("latin-1"))
    assert fallo(ctx, "notas.leer", ruta="notas/latin1.md")[:2] == (-32000, "NO_ES_TEXTO")
    assert fallo(ctx, "notas.leer", ruta="notas/falta.md")[:2] == (-32000, "NO_EXISTE")
    assert fallo(ctx, "notas.leer", ruta="../fuera.md")[:2] == (-32602, "RUTA_SUBE")
    assert fallo(ctx, "notas.leer", ruta="notas/uno.md", extra=1)[:2] == (-32602, "PARAMETRO_DESCONOCIDO")
    assert fallo(ctx, "notas.leer")[:2] == (-32602, "PARAMETRO_INVALIDO")
    e = "sha256:" + "0" * 64
    assert fallo(ctx, "notas.escribir", ruta="notas/falta.md", contenido="x", etag_base=e)[:2] == \
        (-32000, "NO_EXISTE")
    assert fallo(ctx, "notas.escribir", ruta="notas/uno.md", contenido="x", etag_base="sha256:XYZ")[:2] == \
        (-32602, "PARAMETRO_INVALIDO")
    assert fallo(ctx, "notas.escribir", ruta="notas/uno.md", contenido=5, etag_base=e)[:2] == \
        (-32602, "PARAMETRO_INVALIDO")


def test_decisiones_jsonl_nunca_se_escribe_como_texto(ctx):
    ids = montar_rico(ctx.raiz)
    for rel in ("decisiones.jsonl", "decisiones-indice.md"):
        antes = (ctx.memoria / rel).read_bytes()
        leida = llamar(ctx, "notas.leer", ruta=rel)
        r = fallo(ctx, "notas.escribir", ruta=rel, contenido=leida["contenido"] + "x", etag_base=leida["etag"])
        assert r[:2] == (-32602, "PARAMETRO_INVALIDO") and (ctx.memoria / rel).read_bytes() == antes
    assert ids["cuarentena"] in (ctx.memoria / "decisiones.jsonl").read_text(encoding="utf-8")


def test_barrera_de_secretos_al_escribir_y_al_crear(ctx):
    rel = "notas/uno.md"
    antes = (ctx.memoria / "notas" / "uno.md").read_bytes()
    leida = llamar(ctx, "notas.leer", ruta=rel)
    r = hablar(ctx, "notas.escribir", {"ruta": rel, "contenido": f"# Uno\nclave: {SECRETO}\n",
                                       "etag_base": leida["etag"]})
    assert r["error"]["data"]["codigo"] == "SECRETO_BLOQUEADO" and SECRETO not in str(r)
    assert (ctx.memoria / "notas" / "uno.md").read_bytes() == antes
    r = hablar(ctx, "notas.crear", {"ruta": "notas/nueva.md", "contenido": f"token {SECRETO}\n"})
    assert r["error"]["data"]["codigo"] == "SECRETO_BLOQUEADO"
    assert not (ctx.memoria / "notas" / "nueva.md").exists()


def test_crear_sin_pisar_nunca(ctx):
    r = llamar(ctx, "notas.crear", ruta="notas/proyectos/alfa/nueva.md", contenido="﻿# Nueva\r\n")
    cumple("notas.crear", "result", r)
    p = ctx.memoria / "notas" / "proyectos" / "alfa" / "nueva.md"
    assert p.read_bytes() == b"\xef\xbb\xbf# Nueva\r\n" and r["etag"] == etag_de(p.read_bytes())
    assert fallo(ctx, "notas.crear", ruta="notas/proyectos/alfa/nueva.md", contenido="otra")[:2] == \
        (-32000, "YA_EXISTE")
    assert p.read_bytes() == b"\xef\xbb\xbf# Nueva\r\n"
    assert fallo(ctx, "notas.crear", ruta="notas/uno.md", contenido="x")[:2] == (-32000, "YA_EXISTE")
    assert fallo(ctx, "notas.crear", ruta="notas/script.py", contenido="x")[:2] == (-32602, "PARAMETRO_INVALIDO")
    assert fallo(ctx, "notas.crear", ruta="notas/../../x.md", contenido="x")[:2] == (-32602, "RUTA_SUBE")
    assert fallo(ctx, "notas.crear", ruta=".mem/x.md", contenido="x")[:2] == (-32602, "RUTA_NOMBRE")
    assert not [q for q in ctx.memoria.rglob("*") if q.name.endswith(".certeza-tmp")]


def test_no_sigue_enlaces(ctx, tmp_path):
    fuera = tmp_path / "fuera.md"
    fuera.write_text("secreto de fuera\n", encoding="utf-8")
    enlace = ctx.memoria / "notas" / "enlace.md"
    try:
        os.symlink(fuera, enlace)
    except (OSError, NotImplementedError):
        pytest.skip("sin permiso para crear enlaces simbolicos")
    assert fallo(ctx, "notas.leer", ruta="notas/enlace.md")[:2] == (-32602, "RUTA_ENLACE")
    e = etag_de(fuera.read_bytes())
    assert fallo(ctx, "notas.escribir", ruta="notas/enlace.md", contenido="x", etag_base=e)[:2] == \
        (-32602, "RUTA_ENLACE")
    assert fuera.read_text(encoding="utf-8") == "secreto de fuera\n"
    assert "notas/enlace.md" not in {n["ruta"] for n in llamar(ctx, "notas.listar")["notas"]}


# ---------------------------------------------------------------------
# Arbol
# ---------------------------------------------------------------------
def test_listar_con_propiedades_enlaces_y_decisiones(ctx):
    ids = montar_rico(ctx.raiz)
    (ctx.memoria / ".git").mkdir()
    (ctx.memoria / ".git" / "HEAD").write_text("x", encoding="utf-8")
    res = llamar(ctx, "notas.listar")
    cumple("notas.listar", "result", res)
    por_ruta = {n["ruta"]: n for n in res["notas"]}
    assert not [r for r in por_ruta if r.startswith((".mem", ".obsidian", ".git"))]
    assert "decisiones.jsonl" in por_ruta and por_ruta["decisiones.jsonl"]["tipo"] == "decision"
    cuota = por_ruta["notas/cuota.md"]
    datos = (ctx.memoria / "notas" / "cuota.md").read_bytes()
    assert cuota["etag"] == etag_de(datos) and cuota["sha256"] == etag_de(datos)[7:] and cuota["tamano"] == len(datos)
    assert cuota["tipo"] == "nota" and cuota["confianza"] == "verificada" and cuota["revisar"] is False
    assert cuota["confirmada"] == "2099-01-01" and cuota["fuente"] == "contrato marco"
    assert cuota["enlaces_entrantes"] == ["notas/precios.md"] and cuota["decisiones"] == [ids["cita"]]
    precios = por_ruta["notas/precios.md"]
    assert precios["enlaces_entrantes"] == ["notas/cuota.md"] and precios["decisiones"] == [ids["cita"]]
    imp = por_ruta["notas/importada.md"]
    assert imp["confianza"] == "cuarentena" and imp["autor"] == "Ana" and imp["modelo"] == "modelo-x"
    assert por_ruta["notas/vieja.md"]["revisar"] is True
    assert por_ruta["notas/MEMORY.md"]["tipo"] == "memory"


def test_leer_devuelve_crlf_y_bom_tal_cual(ctx):
    escribir_nota(ctx.raiz, "notas/crlf.md", "﻿# CRLF\nlinea\n", crlf=True)
    leida = llamar(ctx, "notas.leer", ruta="notas/crlf.md")
    assert leida["contenido"] == "﻿# CRLF\r\nlinea\r\n"
