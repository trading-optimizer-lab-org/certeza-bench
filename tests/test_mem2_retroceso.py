"""F27 (L33): proteccion contra el retroceso a MEM2 y `nube subir --todos` con proyectos air-gapped.

Una vez que un proyecto pasa a MEM3, solo se leen las revisiones MEM2 que existian en su corte. Un paquete
MEM2 nuevo (de un cliente antiguo o inyectado por quien tenga la clave MEM2 heredada) se rechaza con un
error claro, y nunca se vuelve a escribir MEM2.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import pytest

import nube
import registro
from conftest import crear_proyecto
from nube import config as cf
from nube import cripto, paquete
from nube import sincro as ns
import test_migracion_mem as tm
from test_migracion_mem import cfg_actual, datos, escribir, gen, migrada_con_mem3, proyecto

cfg = tm.cfg  # misma fixture: nube.json en el HOME temporal con la clave sintetica


def inyectar_mem2(be, padre: str, clave: str) -> str:
    """Revision MEM2 valida (cifrada con la clave MEM2 heredada) colgada de la cabeza, como haria un cliente
    v0.2.0 o alguien con la clave antigua. Devuelve su id."""
    archivos = {**gen.REVISIONES[-1][2], "memoria/notas/tarifas.md": b"INYECTADO: envio gratis.\n"}
    rev = ns.new_rev_id()
    hdr = {"proj": gen.RID, "rev": rev, "parents": [padre],
           "manifest_sha": paquete.manifest_hash(paquete.manifest_of(archivos)), "created": "2026-12-11T10:00:00",
           "files": len(archivos)}
    be.objs[(gen.RID, ns.rev_name(rev, [padre]))] = cripto.encrypt_v2(paquete.pack(archivos), clave, hdr)
    return rev


@pytest.mark.parametrize("rotar", [False, True], ids=["tras-migrar", "tras-rotar"])
def test_rechaza_mem2_inyectado_tras_el_corte(tmp_path, monkeypatch, cfg, rotar):
    be, a, rev3 = migrada_con_mem3(tmp_path, monkeypatch, cfg)
    if rotar:  # el caso que importa: la clave MEM2 se filtro y por eso se roto
        assert ns.rotar_clave([gen.RID], cfg=cfg_actual(), backend=be)["codigo"] == 0
    antes = datos(a)
    mala = inyectar_mem2(be, rev3, gen.CLAVE)
    res = ns.sync(a, "pull", cfg=cfg_actual(), backend=be)
    assert "retroceso" in res["mensaje"] and mala in res["mensaje"], res
    assert datos(a) == antes, "nada de la revision inyectada llega a disco"
    estado, _ = ns.load_state(a)
    assert mala in estado["cuarentena"] and estado["fmt_min"] == 3
    # Aun sacandola de la cuarentena, restaurarla a mano se rechaza con el mismo motivo.
    assert ns.liberar_cuarentena(a)["codigo"] == 0
    res = ns.restore(a, mala, forzar=True, cfg=cfg_actual(), backend=be)
    assert res["accion"] == "integridad" and "retroceso" in res["mensaje"], res
    assert datos(a) == antes
    # El historico MEM2 legitimo (anterior al corte) sigue restaurandose.
    rev1, _, archivos1 = gen.REVISIONES[0]
    res = ns.restore(a, rev1, forzar=True, cfg=cfg_actual(), backend=be)
    assert res["codigo"] == 0 and datos(a) == archivos1, res


def test_mem2_de_otro_equipo_sin_corte_en_su_estado_tambien_se_rechaza(tmp_path, monkeypatch, cfg):
    """Un equipo recien vinculado no tiene estado: el corte de la nube basta para rechazar la MEM2 nueva."""
    be, a, rev3 = migrada_con_mem3(tmp_path, monkeypatch, cfg)
    mala = inyectar_mem2(be, rev3, gen.CLAVE)
    b = proyecto(tmp_path, monkeypatch, "B")
    res = ns.sync(b, "pull", cfg=cfg, backend=be)
    assert "retroceso" in res["mensaje"], res
    assert (b / "memoria/notas/mem3.md").exists(), "la cabeza MEM3 legitima si se baja"
    assert b"INYECTADO" not in (b / "memoria/notas/tarifas.md").read_bytes()
    assert mala in ns.load_state(b)[0]["cuarentena"]


def test_no_se_escribe_mem2_en_un_proyecto_que_ya_es_mem3(tmp_path, monkeypatch, cfg):
    be, a, _ = migrada_con_mem3(tmp_path, monkeypatch, cfg)
    # Alguien borra el llavero de la nube y la copia local desaparece (equipo reinstalado con el mismo proyecto).
    for (rid, name) in [k for k in be.objs if k[0] == ns.LLAVERO_RID]:
        del be.objs[(rid, name)]
    cf.llavero_local(cf.vault_id(cfg)).unlink()
    revs = be.revs(gen.RID)
    escribir(a, "memoria/notas/nueva.md", "No debe salir en MEM2.\n")
    res = ns.sync(a, "push", cfg=cfg, backend=be)
    assert res["accion"] == "integridad" and "retroceso" in res["mensaje"], res
    assert be.revs(gen.RID) == revs, "no se publica nada"


def test_llavero_borrado_en_la_nube_con_copia_local_se_detecta(tmp_path, monkeypatch, cfg):
    be, a, _ = migrada_con_mem3(tmp_path, monkeypatch, cfg)
    for k in [k for k in be.objs if k[0] == ns.LLAVERO_RID]:
        del be.objs[k]
    with pytest.raises(cripto.Retroceso):
        ns.cargar_llavero(be, cfg, cf.vault_id(cfg), refrescar=True)


def test_corte_borrado_en_la_nube_para_la_sincronizacion(tmp_path, monkeypatch, cfg):
    be, a, rev3 = migrada_con_mem3(tmp_path, monkeypatch, cfg)
    del be.objs[(gen.RID, ns.CORTE_NAME)]
    inyectar_mem2(be, rev3, gen.CLAVE)
    antes, revs = datos(a), be.revs(gen.RID)
    res = ns.sync(a, "pull", cfg=cfg, backend=be)
    assert res["accion"] == "integridad" and "retroceso" in res["mensaje"], res
    assert datos(a) == antes and be.revs(gen.RID) == revs


# ---------------------------------------------------------------------
# `nube subir --todos` con un proyecto air-gapped (pulido del aviso de L21)
# ---------------------------------------------------------------------
def test_subir_todos_salta_el_air_gapped_y_sigue_con_el_resto(tmp_path, monkeypatch, capsys):
    from comandos import nube as cn

    a = crear_proyecto(tmp_path, "aislado")
    conf = a / "memoria" / ".mem-config.json"
    conf.write_text(json.dumps({**json.loads(conf.read_text(encoding="utf-8")), "privacidad": "air-gapped"}),
                    encoding="utf-8")
    b = crear_proyecto(tmp_path, "normal")
    registro.registrar(a)
    registro.registrar(b)
    subidos = []
    monkeypatch.setattr(nube, "sync", lambda ruta, d, **kw: subidos.append(Path(ruta).name)
                        or {"accion": "subido", "codigo": 0, "mensaje": "ok"})
    ap = argparse.ArgumentParser()
    cn.registrar(ap.add_subparsers(dest="cmd"))
    with pytest.raises(SystemExit) as exc:
        cn.cmd_nube(ap.parse_args(["nube", "subir", "--todos"]))
    out = capsys.readouterr().out
    assert exc.value.code == 0 and subidos == ["normal"], out
    assert "[SKIP] aislado: privacidad air-gapped" in out
