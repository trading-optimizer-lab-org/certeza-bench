"""F27 (L33): formato MEM3 con llavero, migracion desde MEM2 y rotacion de la clave maestra.

Contrato en docs/politica-cripto.md. Usa los paquetes MEM2 sinteticos de tests/fixtures/mem2 (clave inventada).
"""
from __future__ import annotations

import base64
import importlib
import importlib.util
import secrets
import subprocess
import sys
from pathlib import Path

import pytest

import nube
import registro
from fakes import FakeBackend
from nube import backends as bk
from nube import config as cf
from nube import cripto, paquete
from nube import sincro as ns

RAIZ = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("fixtures_mem2_generar",
                                               Path(__file__).resolve().parent / "fixtures" / "mem2" / "generar.py")
gen = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gen)

PASOS_MIGRAR = ["migrar:llavero", "migrar:subido", "migrar:corte"]
PASOS_ROTAR = ["rotar:diario", "rotar:leer", "rotar:subir", "rotar:subido", "rotar:clave", "rotar:limpiar",
               "rotar:fin"]


# ---------------------------------------------------------------------
# Ayudantes (tambien los usa test_mem2_retroceso.py)
# ---------------------------------------------------------------------
@pytest.fixture
def cfg():
    c = {"backend": "github", "repo": "u/vault", "key": gen.CLAVE}
    nube.save_persisted(c)  # rotar-clave guarda la clave nueva en nube.json (HOME temporal de conftest)
    return c


def cfg_actual() -> dict:
    return dict(nube.load_persisted())


def boveda_mem2() -> FakeBackend:
    be = FakeBackend()
    for n, blob in gen.guardados().items():
        be.objs[(gen.RID, n)] = blob
    return be


def proyecto(tmp_path: Path, monkeypatch, nombre: str = "A", rid: str = gen.RID) -> Path:
    """Carpeta vacia vinculada al proyecto de los fixtures, con su propio registro (otro equipo)."""
    monkeypatch.setenv("CERTEZA_PROYECTOS", str(tmp_path / f"registro-{nombre}.json"))
    root = tmp_path / nombre
    (root / "memoria").mkdir(parents=True)
    registro.asignar_remote_id(root, preferido=rid)
    return root


def datos(root: Path) -> dict[str, bytes]:
    return paquete.read_local(root)[0]


def escribir(root: Path, rel: str, texto: str) -> None:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(texto.encode("utf-8"))


def migrada_con_mem3(tmp_path, monkeypatch, cfg) -> tuple[FakeBackend, Path, str]:
    """Boveda con las 3 MEM2 de los fixtures, migrada, y una revision MEM3 encima. Devuelve (be, A, rev MEM3)."""
    be = boveda_mem2()
    a = proyecto(tmp_path, monkeypatch)
    assert ns.sync(a, "pull", cfg=cfg, backend=be)["codigo"] == 0
    res = ns.migrar([gen.RID], cfg=cfg, backend=be)
    assert res["codigo"] == 0 and res["accion"] == "migrado", res
    escribir(a, "memoria/notas/mem3.md", "Primera nota escrita ya en MEM3.\n")
    res = ns.sync(a, "push", cfg=cfg, backend=be)
    assert res["codigo"] == 0, res
    return be, a, res["revision"]


def blob_de(be: FakeBackend, rev: str) -> bytes:
    remote = ns.read_remote(be, gen.RID)
    return be.objs[(gen.RID, remote.names[rev])]


def comprobar_todo_legible(be: FakeBackend, rev_mem3: str | None) -> None:
    """Con la configuracion que haya ahora en disco (y el diario, si lo hay), cada revision se lee entera."""
    c = cfg_actual()
    remote = ns.read_remote(be, gen.RID)
    for rev, _, archivos in gen.REVISIONES:
        files, _ = ns.download(be, c, gen.RID, remote, rev)
        assert files == archivos, rev
    if rev_mem3:
        files, _ = ns.download(be, c, gen.RID, remote, rev_mem3)
        assert files["memoria/notas/mem3.md"] == b"Primera nota escrita ya en MEM3.\n"


def mem1(tar: bytes, clave: str) -> bytes:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    nonce = secrets.token_bytes(12)
    return b"MEM1" + nonce + AESGCM(base64.urlsafe_b64decode(clave)).encrypt(nonce, tar, b"MEM1")


# ---------------------------------------------------------------------
# Lectura de MEM1, MEM2 y MEM3
# ---------------------------------------------------------------------
def test_fixtures_mem2_reproducibles_y_con_el_contenido_declarado():
    guardados, nuevos = gen.guardados(), gen.construir()
    assert sorted(guardados) == sorted(nuevos) and len(guardados) == len(gen.REVISIONES)
    for rev, padres, archivos in gen.REVISIONES:
        n = gen.nombre(rev, padres)
        for blob in (guardados[n], nuevos[n]):
            hdr, tar = cripto.decrypt_v2(blob, gen.CLAVE, {"proj": gen.RID, "rev": rev, "parents": padres})
            files, man = paquete.unpack_verified(tar)
            assert files == archivos and hdr["manifest_sha"] == paquete.manifest_hash(man)


def test_lee_mem1(tmp_path, monkeypatch, cfg):
    be = FakeBackend()
    archivos = {"memoria/notas/viejo.md": "Formato antiguo: año 2024.\r\n".encode("utf-8")}
    be.objs[("legado-mem1", "latest.mem.enc")] = mem1(paquete.pack(archivos), gen.CLAVE)
    c = proyecto(tmp_path, monkeypatch, "C", rid="legado-mem1")
    res = ns.sync(c, "pull", cfg=cfg, backend=be)
    assert res["codigo"] == 0, res
    assert (c / "memoria/notas/viejo.md").read_bytes() == archivos["memoria/notas/viejo.md"]


def test_lee_mem2_de_los_fixtures(tmp_path, monkeypatch, cfg):
    be = boveda_mem2()
    a = proyecto(tmp_path, monkeypatch)
    assert ns.sync(a, "pull", cfg=cfg, backend=be)["codigo"] == 0
    for rev, _, archivos in gen.REVISIONES:
        res = ns.restore(a, rev, forzar=True, cfg=cfg, backend=be)
        assert res["codigo"] == 0, res
        assert datos(a) == archivos, rev
    assert not ns._llaveros_remotos(be), "sin migrar no aparece ningun llavero"


def test_sin_migrar_se_sigue_escribiendo_mem2(tmp_path, monkeypatch, cfg):
    be = boveda_mem2()
    a = proyecto(tmp_path, monkeypatch)
    assert ns.sync(a, "pull", cfg=cfg, backend=be)["codigo"] == 0
    escribir(a, "memoria/notas/otra.md", "Sigue en MEM2.\n")
    res = ns.sync(a, "push", cfg=cfg, backend=be)
    assert res["codigo"] == 0 and blob_de(be, res["revision"])[:4] == b"MEM2"


def test_migrar_escribe_mem3_y_otro_equipo_lo_lee(tmp_path, monkeypatch, cfg):
    be, a, rev = migrada_con_mem3(tmp_path, monkeypatch, cfg)
    blob = blob_de(be, rev)
    hdr = cripto.peek_header(blob)
    assert blob[:4] == b"MEM3" and hdr["fmt"] == 3
    llavero = ns.cargar_llavero(be, cfg, cf.vault_id(cfg))
    assert hdr["key_id"] == llavero["activa"] and llavero["mem2"] == gen.CLAVE
    assert [b["id"] for b in hdr["bloques"]] == [paquete.BLOQUE_COMUN]
    assert ns.read_remote(be, gen.RID).corte
    # Migrar otra vez no cambia nada.
    assert ns.migrar([gen.RID], cfg=cfg, backend=be)["accion"] == "ya_migrado"
    # Otro equipo sin copia local del llavero: lo baja de la nube y lee la MEM3 y el historico MEM2.
    cf.llavero_local(cf.vault_id(cfg)).unlink()
    b = proyecto(tmp_path, monkeypatch, "B")
    res = ns.sync(b, "pull", cfg=cfg, backend=be)
    assert res["codigo"] == 0, res
    assert (b / "memoria/notas/mem3.md").read_bytes() == b"Primera nota escrita ya en MEM3.\n"
    comprobar_todo_legible(be, rev)


def test_cabecera_bloques_y_manipulacion_de_mem3():
    llavero = cripto.nuevo_llavero(gen.CLAVE)
    tar = paquete.pack({"memoria/estado.md": b"# Estado\n"})
    blob = cripto.encrypt_v3(paquete.bloques_de(tar), llavero, {"proj": "p", "rev": "r"})
    hdr, bloques = cripto.decrypt_v3(blob, llavero, {"proj": "p", "rev": "r"})
    assert cripto.formato(blob) == 3 and paquete.tar_de_bloques(bloques) == tar
    malo = bytearray(blob)
    malo[-5] ^= 1
    with pytest.raises(cripto.ClaveIncorrecta):
        cripto.decrypt_v3(bytes(malo), llavero, {})
    with pytest.raises(cripto.IntegrityError, match="no corresponde"):
        cripto.decrypt_v3(blob, llavero, {"rev": "otra"})
    with pytest.raises(cripto.ClaveDesconocida):
        cripto.decrypt_v3(blob, cripto.nuevo_llavero(gen.CLAVE), {})
    # Un bloque que esta version no sabe unir (los de cliente de L40) falla cerrado.
    con_cliente = cripto.encrypt_v3({"comun": tar, "cliente-x": tar}, llavero, {})
    with pytest.raises(paquete.PaqueteError, match="actualiza certeza"):
        paquete.tar_de_bloques(cripto.decrypt_v3(con_cliente, llavero, {})[1])
    with pytest.raises(cripto.IntegrityError, match="desconocido"):
        cripto.formato(b"MEM9" + blob[4:])
    # El llavero solo abre con su clave maestra.
    sellado = cripto.sellar_llavero(llavero, gen.CLAVE)
    assert cripto.abrir_llavero(sellado, ["x" * 30, gen.CLAVE]) == llavero
    with pytest.raises(cripto.LlaveroIlegible):
        cripto.abrir_llavero(sellado, [nube.generate_key_b64()])


# ---------------------------------------------------------------------
# Cliente v0.2.0: falla cerrado ante MEM3
# ---------------------------------------------------------------------
def _cripto_v020(tmp_path, monkeypatch):
    fuentes = {}
    for f in ("cripto", "config"):
        try:
            fuentes[f] = subprocess.run(["git", "show", f"ola-1-ok:nube/{f}.py"], cwd=RAIZ, capture_output=True,
                                        check=True, timeout=30).stdout
        except (OSError, subprocess.SubprocessError):
            pytest.skip("no esta la etiqueta ola-1-ok (cliente v0.2.0) en este clon")
    pkg = tmp_path / "v020" / "nube_v020"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_bytes(b"")
    for f, src in fuentes.items():
        (pkg / f"{f}.py").write_bytes(src)
    monkeypatch.syspath_prepend(str(pkg.parent))
    for k in [k for k in sys.modules if k.startswith("nube_v020")]:
        monkeypatch.delitem(sys.modules, k)
    mod = importlib.import_module("nube_v020.cripto")
    assert "MEM3" not in fuentes["cripto"].decode("utf-8"), "debe ser el cripto anterior a MEM3"
    return mod


def test_cripto_de_v020_falla_cerrado_ante_mem3(tmp_path, monkeypatch):
    viejo = _cripto_v020(tmp_path, monkeypatch)
    llavero = cripto.nuevo_llavero(gen.CLAVE)
    blob = cripto.encrypt_v3(paquete.bloques_de(paquete.pack({"memoria/estado.md": b"x\n"})), llavero,
                             {"proj": gen.RID, "rev": "r"})
    for intento in (lambda: viejo.decrypt_v2(blob, gen.CLAVE, {"proj": gen.RID}),
                    lambda: viejo.peek_header(blob),
                    lambda: viejo.decrypt_v2(cripto.sellar_llavero(llavero, gen.CLAVE), gen.CLAVE, {})):
        with pytest.raises(viejo.IntegrityError, match="No es un paquete MEM2"):
            intento()
    with pytest.raises(viejo.IntegrityError):
        viejo.decrypt_legacy_v1(blob, gen.CLAVE)
    # Y sigue leyendo lo MEM2 de siempre (el error es por el formato, no por la clave).
    n = gen.nombre(*gen.REVISIONES[0][:2])
    assert viejo.decrypt_v2(gen.guardados()[n], gen.CLAVE, {"proj": gen.RID})[0]["fmt"] == 2


# ---------------------------------------------------------------------
# Rotacion de la clave maestra
# ---------------------------------------------------------------------
def test_dos_rotaciones_y_la_mem2_mas_antigua_se_restaura_bit_a_bit(tmp_path, monkeypatch, cfg):
    be, a, rev3 = migrada_con_mem3(tmp_path, monkeypatch, cfg)
    claves = [cfg["key"]]
    for epoca in (2, 3):
        res = ns.rotar_clave([gen.RID], cfg=cfg_actual(), backend=be)
        assert res["codigo"] == 0 and res["epoca"] == epoca, res
        claves.append(cfg_actual()["key"])
    assert len(set(claves)) == 3 and not cf.rotacion_path().exists()
    remotos = ns._llaveros_remotos(be)
    assert sorted(remotos) == [3], "los llaveros cifrados con claves retiradas se borran"
    sellado = be.objs[(ns.LLAVERO_RID, remotos[3])]
    for vieja in claves[:2]:
        with pytest.raises(cripto.LlaveroIlegible):
            cripto.abrir_llavero(sellado, [vieja])
    assert cripto.abrir_llavero(sellado, [claves[2]])["mem2"] == gen.CLAVE
    # La revision MEM2 mas antigua vuelve bit a bit (CRLF y no ASCII incluidos), y la MEM3 tambien.
    rev1, _, archivos1 = gen.REVISIONES[0]
    res = ns.restore(a, rev1, forzar=True, cfg=cfg_actual(), backend=be)
    assert res["codigo"] == 0, res
    assert datos(a) == archivos1
    assert ns.restore(a, rev3, forzar=True, cfg=cfg_actual(), backend=be)["codigo"] == 0
    assert (a / "memoria/notas/mem3.md").exists()
    # Un equipo nuevo con solo la clave actual lo lee todo.
    cf.llavero_local(cf.vault_id(cfg)).unlink()
    comprobar_todo_legible(be, rev3)
    # Y uno que se quedo con la clave anterior falla cerrado, sin tocar nada.
    b = proyecto(tmp_path, monkeypatch, "B")
    subidos = list(be.subidos)
    res = ns.sync(b, "pull", cfg=dict(cfg_actual(), key=claves[1]), backend=be)
    assert res["accion"] == "integridad" and "trae aqui la nueva" in res["mensaje"], res
    assert be.subidos == subidos and not (b / "memoria/notas/mem3.md").exists()


@pytest.mark.parametrize("paso", PASOS_MIGRAR + PASOS_ROTAR)
def test_fallo_en_cada_paso_no_deja_nada_ilegible_y_reintentar_termina(tmp_path, monkeypatch, cfg, paso):
    if paso.startswith("migrar"):
        be = boveda_mem2()
        a = proyecto(tmp_path, monkeypatch)
        assert ns.sync(a, "pull", cfg=cfg, backend=be)["codigo"] == 0
        rev3, accion = None, ns.migrar
    else:
        be, a, rev3 = migrada_con_mem3(tmp_path, monkeypatch, cfg)
        accion = ns.rotar_clave
    vistos = []

    def fallar(nombre):
        vistos.append(nombre)
        if nombre == paso and vistos.count(paso) == 1:
            raise RuntimeError(f"fallo inyectado en {paso}")

    monkeypatch.setattr(ns, "_paso", fallar)
    res = accion([gen.RID], cfg=cfg_actual(), backend=be)
    assert res["codigo"] != 0 and paso in res["mensaje"], res
    comprobar_todo_legible(be, rev3)
    cf.llavero_local(cf.vault_id(cfg)).unlink(missing_ok=True)  # como un equipo sin copia local
    comprobar_todo_legible(be, rev3)
    res = accion([gen.RID], cfg=cfg_actual(), backend=be)
    assert res["codigo"] == 0, res
    comprobar_todo_legible(be, rev3)
    assert not cf.rotacion_path().exists()
    assert ns.read_remote(be, gen.RID).corte
    if accion is ns.rotar_clave:
        assert sorted(ns._llaveros_remotos(be)) == [2] and cfg_actual()["key"] != gen.CLAVE
        # Tras la rotacion se sigue publicando MEM3 con la misma clave de datos.
        escribir(a, "memoria/notas/tras.md", "Despues de rotar.\n")
        res = ns.sync(a, "push", cfg=cfg_actual(), backend=be)
        assert res["codigo"] == 0 and blob_de(be, res["revision"])[:4] == b"MEM3", res


def test_subida_del_llavero_cortada_tras_guardarse(tmp_path, monkeypatch, cfg):
    """La nube guarda el llavero nuevo pero se pierde la respuesta: reintentar lo reconoce y termina."""
    be, a, rev3 = migrada_con_mem3(tmp_path, monkeypatch, cfg)
    original = be.put_new

    def put_cortado(rid, name, data):
        original(rid, name, data)
        if rid == ns.LLAVERO_RID:
            be.put_new = original
            raise bk.OfflineError("corte simulado tras guardar el llavero")

    be.put_new = put_cortado
    res = ns.rotar_clave([gen.RID], cfg=cfg_actual(), backend=be)
    assert res["accion"] == "sin_red" and cf.rotacion_path().exists(), res
    assert cfg_actual()["key"] == gen.CLAVE
    comprobar_todo_legible(be, rev3)
    res = ns.rotar_clave([gen.RID], cfg=cfg_actual(), backend=be)
    assert res["codigo"] == 0 and "reanudada" in res["mensaje"], res
    comprobar_todo_legible(be, rev3)


def test_rotar_sin_migrar_migra_antes(tmp_path, monkeypatch, cfg):
    be = boveda_mem2()
    a = proyecto(tmp_path, monkeypatch)
    assert ns.sync(a, "pull", cfg=cfg, backend=be)["codigo"] == 0
    res = ns.rotar_clave([gen.RID], cfg=cfg_actual(), backend=be)
    assert res["codigo"] == 0 and res["epoca"] == 2, res
    assert ns.read_remote(be, gen.RID).corte
    comprobar_todo_legible(be, None)


def test_rotar_con_clave_de_entorno_no_toca_nada(tmp_path, monkeypatch, cfg):
    be = boveda_mem2()
    monkeypatch.setenv("CERTEZA_KEY", gen.CLAVE)
    res = ns.rotar_clave([gen.RID], cfg=cfg_actual(), backend=be)
    assert res["accion"] == "configuracion" and "CERTEZA_KEY" in res["mensaje"]
    assert not ns._llaveros_remotos(be) and not cf.rotacion_path().exists()
