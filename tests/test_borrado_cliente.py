"""F33 + F46 (L40): borrado criptografico por cliente sobre MEM3, con informe honesto de MEM2 y Git.

Boveda con dos clientes (cliente-a y cliente-b) y notas comunes en varias revisiones MEM3. Tras borrar
cliente-a: ninguna revision suya se puede descifrar, no queda ninguna version anterior del llavero en ningun
destino, y cliente-b y lo comun siguen intactos. `--simular` no toca nada y el certificado no lleva datos
personales. Los restos que la clave del cliente no cubre (MEM2, bloque comun, Git) se declaran.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import nube
import registro
from comandos import cliente as cmd
from fakes import FakeBackend
from nube import backends as bk
from nube import claves_cliente as cc
from nube import config as cf
from nube import cripto, paquete
from nube import sincro as ns

RID = "clientes-l40"
A = "memoria/clientes/cliente-a/ficha.md"
A2 = "memoria/notas/clientes/cliente-a/visitas.md"
B = "memoria/clientes/cliente-b/ficha.md"
COMUN = "memoria/notas/comun.md"
SECRETO_A = "Ficha A: dato reservado alfa"


@pytest.fixture
def cfg():
    c = {"backend": "github", "repo": "u/vault", "key": nube.generate_key_b64()}
    nube.save_persisted(c)
    return c


def proyecto(tmp_path: Path, monkeypatch, nombre: str = "A") -> Path:
    monkeypatch.setenv("CERTEZA_PROYECTOS", str(tmp_path / f"registro-{nombre}.json"))
    root = tmp_path / nombre
    (root / "memoria").mkdir(parents=True)
    registro.asignar_remote_id(root, preferido=RID)
    return root


def escribir(root: Path, rel: str, texto: str) -> None:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(texto.encode("utf-8"))


def datos(root: Path) -> dict[str, bytes]:
    return paquete.read_local(root)[0]


def subir(root: Path, cfg: dict, be) -> str:
    res = ns.sync(root, "push", cfg=cfg, backend=be)
    assert res["codigo"] == 0, res
    return res["revision"]


def llaveros(be: FakeBackend) -> dict[str, bytes]:
    return {n: b for (rid, n), b in be.objs.items() if rid == ns.LLAVERO_RID}


def boveda_con_clientes(tmp_path, monkeypatch, cfg, be=None) -> tuple:
    """Boveda MEM3 con 3 revisiones de cliente-a, cliente-b y comun. Devuelve (be, root, revs, versiones)."""
    be = be or FakeBackend()
    root = proyecto(tmp_path, monkeypatch)
    assert ns.migrar([RID], cfg=cfg, backend=be)["codigo"] == 0
    revs, versiones = [], []
    for i in range(3):
        escribir(root, COMUN, f"Nota comun v{i}.\n")
        escribir(root, A, f"{SECRETO_A} v{i}.\n")
        escribir(root, A2, f"Visita {i} al cliente A.\n")
        escribir(root, B, f"Ficha B v{i}.\n")
        revs.append(subir(root, cfg, be))
        versiones.append(datos(root))
    return be, root, revs, versiones


def principal(be):
    return be.primario if hasattr(be, "primario") else be


def kid_de(be, cfg, cliente: str) -> str:
    ll = cc._mas_reciente(be, cfg, cf.vault_id(cfg))
    return cc.claves_de(ll, RID)[cliente]


# ---------------------------------------------------------------------
# Bloques por cliente
# ---------------------------------------------------------------------
def test_cada_cliente_va_en_su_bloque_con_su_clave(tmp_path, monkeypatch, cfg):
    be, root, revs, versiones = boveda_con_clientes(tmp_path, monkeypatch, cfg)
    ka, kb = kid_de(be, cfg, "cliente-a"), kid_de(be, cfg, "cliente-b")
    ll = cc._mas_reciente(be, cfg, cf.vault_id(cfg))
    assert len({ka, kb, ll["activa"]}) == 3
    remote = ns.read_remote(be, RID)
    for rev, esperado in zip(revs, versiones):
        hdr = cripto.peek_header(be.objs[(RID, remote.names[rev])])
        assert {b["id"]: b["key_id"] for b in hdr["bloques"]} == {
            "comun": ll["activa"], f"cliente-{ka}": ka, f"cliente-{kb}": kb}
        assert ns.download(be, cfg, RID, remote, rev)[0] == esperado
    # El nombre del cliente no va en claro en la cabecera (solo el key_id).
    # Se quitan antes los ids legitimos `cliente-<key_id>`: un key_id aleatorio que empieza por "a" o "b"
    # contiene "cliente-a" o "cliente-b" sin que el nombre vaya en claro (fallaba ~1 de cada 8 veces).
    cabecera = be.objs[(RID, remote.names[revs[-1]])].split(b"MEM3", 1)[1][:4096]
    for kid in (ka, kb):
        cabecera = cabecera.replace(f"cliente-{kid}".encode(), b"")
    assert b"cliente-a" not in cabecera and b"cliente-b" not in cabecera
    # Otro equipo lo baja entero.
    otro = proyecto(tmp_path, monkeypatch, "B")
    assert ns.sync(otro, "pull", cfg=cfg, backend=be)["codigo"] == 0
    assert datos(otro) == versiones[-1]


def test_sin_clientes_el_paquete_es_un_solo_bloque_comun():
    files = {COMUN: b"x\n"}
    bloques, claves = paquete.bloques_por_cliente(files, {})
    assert bloques == {"comun": paquete.pack(files)} and claves == {}
    assert paquete.cliente_de(A) == "cliente-a" and paquete.cliente_de(A2) == "cliente-a"
    assert paquete.cliente_de("memoria/clientes/suelto.md") is None


# ---------------------------------------------------------------------
# Borrado
# ---------------------------------------------------------------------
@pytest.mark.parametrize("espejo", [False, True], ids=["un-destino", "con-espejo"])
def test_borrar_cliente_a_es_irrecuperable_y_deja_intacto_lo_demas(tmp_path, monkeypatch, cfg, espejo):
    be = bk.MirrorBackend(FakeBackend(), [FakeBackend()], ["espejo-1"]) if espejo else FakeBackend()
    be, root, revs, versiones = boveda_con_clientes(tmp_path, monkeypatch, cfg, be)
    ka, kb = kid_de(be, cfg, "cliente-a"), kid_de(be, cfg, "cliente-b")
    destinos = [principal(be), *(be.espejos if espejo else [])]
    antiguos = {id(d): set(llaveros(d)) for d in destinos}
    assert all(len(v) >= 2 for v in antiguos.values())  # migrar + alta de claves de cliente
    # Antes del borrado, alguna version del llavero tiene la clave de cliente-a.
    assert any(ka in cripto.abrir_llavero(b, [cfg["key"]])["deks"] for b in llaveros(principal(be)).values())

    res = cmd.borrar(root, "cliente-a", cfg=cfg, backend=be)
    assert res["codigo"] == 0 and res["accion"] == "borrado", res
    cert = res["certificado_datos"]
    assert cert["clave_destruida"] == ka and sorted(cert["mem3_irrecuperables"]) == sorted(revs)

    # Todas las versiones anteriores del llavero se borraron en cada destino; queda solo la nueva.
    for d in destinos:
        quedan = llaveros(d)
        assert len(quedan) == 1 and not (set(quedan) & antiguos[id(d)]), quedan
        ll = cripto.abrir_llavero(next(iter(quedan.values())), [cfg["key"]])
        assert ka not in ll["deks"] and ka in ll["borradas"] and kb in ll["deks"]
    local = cripto.abrir_llavero(cf.llavero_local(cf.vault_id(cfg)).read_bytes(), [cfg["key"]])
    assert ka not in local["deks"]

    # Ninguna revision MEM3 de cliente-a se puede descifrar: ni la actual ni las antiguas.
    remote = ns.read_remote(be, RID)
    sin_marca = dict(local, borradas=[])
    for rev, esperado in zip(revs, versiones):
        blob = principal(be).objs[(RID, remote.names[rev])]
        with pytest.raises(cripto.ClaveDesconocida):
            cripto.decrypt_v3(blob, sin_marca, {})
        hdr, bloques = cripto.decrypt_v3(blob, local, {})
        assert hdr["_omitidos"] == [f"cliente-{ka}"] and f"cliente-{ka}" not in bloques
        # cliente-b y lo comun siguen 100 % legibles e intactos en cada revision.
        files, _ = ns.download(be, cfg, RID, remote, rev)
        assert files == {k: v for k, v in esperado.items() if paquete.cliente_de(k) != "cliente-a"}
        assert files[B] == esperado[B] and files[COMUN] == esperado[COMUN]

    # En local: cliente-a fuera, el resto igual.
    assert not (root / "memoria" / "clientes" / "cliente-a").exists()
    assert not (root / "memoria" / "notas" / "clientes" / "cliente-a").exists()
    assert datos(root) == {k: v for k, v in versiones[-1].items() if paquete.cliente_de(k) != "cliente-a"}

    # La siguiente sincronizacion publica la version sin cliente-a; otro equipo baja cliente-b y lo comun.
    assert ns.sync(root, "push", cfg=cfg, backend=be)["codigo"] == 0
    otro = proyecto(tmp_path, monkeypatch, "B")
    assert ns.sync(otro, "pull", cfg=cfg, backend=be)["codigo"] == 0
    assert datos(otro) == datos(root)


def test_un_cliente_borrado_no_se_vuelve_a_subir(tmp_path, monkeypatch, cfg):
    be, root, _, _ = boveda_con_clientes(tmp_path, monkeypatch, cfg)
    assert cmd.borrar(root, "cliente-a", cfg=cfg, backend=be)["codigo"] == 0
    escribir(root, A, "Reaparece por error.\n")
    res = ns.sync(root, "push", cfg=cfg, backend=be)
    assert res["accion"] == "cliente_borrado" and "cliente-a" in res["mensaje"], res
    # Repetir el borrado es idempotente: no hay clave que destruir y la purga se vuelve a comprobar.
    res = cmd.borrar(root, "cliente-a", cfg=cfg, backend=be)
    assert res["codigo"] == 0 and res["certificado_datos"]["clave_destruida"] is None, res
    assert len(llaveros(be)) == 1
    assert ns.sync(root, "push", cfg=cfg, backend=be)["codigo"] == 0


def test_simular_no_toca_nada(tmp_path, monkeypatch, cfg):
    be, root, revs, _ = boveda_con_clientes(tmp_path, monkeypatch, cfg)
    escribir(root, "memoria/.mem/respaldos/op1/" + A, "copia vieja\n")
    objs = dict(be.objs)
    local_ll = cf.llavero_local(cf.vault_id(cfg)).read_bytes()
    arbol = {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}
    res = cmd.borrar(root, "cliente-a", simular=True, cfg=cfg, backend=be)
    assert res["codigo"] == 0 and res["accion"] == "simulado", res
    inv = res["inventario"]
    assert sorted(inv["local"]) == sorted([A, A2]) and len(inv["restos_locales"]) == 1
    assert sorted(inv["nube"]["mem3_bloque"]) == sorted(revs) and inv["nube"]["clave_cliente"]
    assert be.objs == objs and be.borrados == []
    assert cf.llavero_local(cf.vault_id(cfg)).read_bytes() == local_ll
    assert {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()} == arbol
    assert not (root / "memoria" / ".mem" / cc.CERTIFICADOS).exists()
    assert any("MEM3" in linea for linea in res["lineas"])


def test_certificado_valido_y_sin_datos_personales(tmp_path, monkeypatch, cfg):
    be, root, _, _ = boveda_con_clientes(tmp_path, monkeypatch, cfg)
    escribir(root, "memoria/.mem/conflictos/r1/" + A, f"{SECRETO_A} en conflicto\n")
    res = cmd.borrar(root, "cliente-a", cfg=cfg, backend=be)
    ruta = Path(res["certificado"])
    assert ruta.parent == root / "memoria" / ".mem" / "certificados-borrado"
    assert ruta.name.startswith("borrado-cliente-a-") and ruta.suffix == ".json"
    texto = ruta.read_text(encoding="utf-8")
    cert = json.loads(texto)
    huella = cert.pop("huella_sha256")
    canon = json.dumps(cert, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    assert huella == hashlib.sha256(canon).hexdigest()
    assert cert["cliente"] == "cliente-a" and cert["tipo"] == "borrado-cliente" and "T" in cert["fecha"]
    assert cert["locales_borrados"] == 2 and cert["restos_locales_borrados"] == 1
    assert cert["llaveros_purgados"]["principal"] and not cert["llaveros_pendientes"]
    assert set(cert["restos"]) >= {"mem2", "mem3_bloque_comun", "git_commits"} and cert["resumen"]
    # Sin datos del cliente: ni contenidos ni nombres de archivo.
    for prohibido in ("dato reservado", "ficha.md", "visitas.md", "Visita"):
        assert prohibido not in texto
    assert not (root / "memoria" / ".mem" / "conflictos" / "r1" / A).exists()


# ---------------------------------------------------------------------
# Informe honesto: MEM2, bloque comun y Git
# ---------------------------------------------------------------------
def _git(root: Path, *args: str) -> str:
    r = subprocess.run(["git", "-C", str(root), "-c", "user.name=prueba", "-c", "user.email=prueba@localhost",
                        "-c", "commit.gpgsign=false", *args], capture_output=True, text=True, check=True)
    return r.stdout.strip()


@pytest.mark.skipif(shutil.which("git") is None, reason="sin git")
def test_informe_honesto_con_restos_en_mem2_y_git(tmp_path, monkeypatch, cfg):
    be = FakeBackend()
    root = proyecto(tmp_path, monkeypatch)
    escribir(root, COMUN, "Comun en MEM2.\n")
    escribir(root, A, f"{SECRETO_A} en MEM2.\n")
    rev_mem2 = subir(root, cfg, be)  # boveda sin migrar: MEM2
    assert cripto.formato(be.objs[(RID, ns.read_remote(be, RID).names[rev_mem2])]) == 2
    _git(root, "init", "-q")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "inicio")
    commit = _git(root, "rev-parse", "HEAD")
    assert ns.migrar([RID], cfg=cfg, backend=be)["codigo"] == 0
    escribir(root, A, f"{SECRETO_A} en MEM3.\n")
    escribir(root, B, "Ficha B.\n")
    rev_mem3 = subir(root, cfg, be)

    sim = cmd.borrar(root, "cliente-a", simular=True, cfg=cfg, backend=be)
    assert sim["inventario"]["nube"]["mem2"] == [rev_mem2]
    assert sim["inventario"]["git"]["commits"] == [commit]
    texto_sim = "\n".join(sim["lineas"])
    assert "MEM2" in texto_sim and "git filter-repo" in texto_sim and "--purgar-historico" in texto_sim

    res = cmd.borrar(root, "cliente-a", cfg=cfg, backend=be)
    assert res["codigo"] == 0, res
    cert = res["certificado_datos"]
    assert cert["garantia"] == "parcial"
    assert cert["mem3_irrecuperables"] == [rev_mem3]
    assert cert["restos"]["mem2"] == [rev_mem2] and cert["restos"]["git_commits"] == [commit]
    resumen = "\n".join(cert["resumen"])
    assert "MEM2" in resumen and "NO" in resumen and "Git" in resumen and "parcial" in resumen
    # El restos MEM2 es real: con la clave maestra se sigue leyendo (por eso se declara).
    remote = ns.read_remote(be, RID)
    assert A in ns.download(be, cfg, RID, remote, rev_mem2)[0]

    # La purga del historico pide doble confirmacion y luego borra la MEM2 (no la cabeza).
    assert cmd.borrar(root, "cliente-a", purgar_historico=True, cfg=cfg, backend=be)["accion"] == "falta_confirmacion"
    res = cmd.borrar(root, "cliente-a", purgar_historico=True, confirmar="cliente-a", cfg=cfg, backend=be)
    assert res["codigo"] == 0 and res["certificado_datos"]["historico_purgado"] == [rev_mem2], res
    assert rev_mem2 not in ns.read_remote(be, RID).revs
    assert res["certificado_datos"]["restos"]["mem2"] == []
    assert res["certificado_datos"]["restos"]["git_commits"] == [commit]  # Git se informa, no se reescribe


def test_mem3_antiguo_con_el_cliente_en_el_bloque_comun_se_declara(tmp_path, monkeypatch, cfg):
    be, root, revs, versiones = boveda_con_clientes(tmp_path, monkeypatch, cfg)
    # Revision MEM3 como las de antes de L40: todo en el bloque comun.
    ll = cc._mas_reciente(be, cfg, cf.vault_id(cfg))
    archivos = versiones[0]
    rev = ns.new_rev_id()
    hdr = {"proj": RID, "rev": rev, "parents": [], "manifest_sha": paquete.manifest_hash(paquete.manifest_of(archivos)),
           "created": "2026-12-01T10:00:00", "files": len(archivos)}
    be.objs[(RID, ns.rev_name(rev, []))] = cripto.encrypt_v3(paquete.bloques_de(paquete.pack(archivos)), ll, hdr)
    res = cmd.borrar(root, "cliente-a", cfg=cfg, backend=be)
    assert res["certificado_datos"]["restos"]["mem3_bloque_comun"] == [rev]
    assert res["certificado_datos"]["garantia"] == "parcial"
    assert any("bloque comun" in linea for linea in res["lineas"])


def test_sin_nube_borra_en_local_y_lo_dice(tmp_path, monkeypatch):
    root = proyecto(tmp_path, monkeypatch)
    escribir(root, A, "x\n")
    escribir(root, B, "y\n")
    res = cmd.borrar(root, "cliente-a")
    assert res["codigo"] == 0 and res["certificado_datos"]["nube"] is False, res
    assert not (root / A).exists() and (root / B).exists()


def test_listar_estado_y_cli(tmp_path, monkeypatch, cfg, capsys):
    be, root, _, _ = boveda_con_clientes(tmp_path, monkeypatch, cfg)
    res = cmd.listar(root, cfg=cfg, backend=be)
    assert res["clientes"] == [{"cliente": "cliente-a", "clave": True}, {"cliente": "cliente-b", "clave": True}]
    est = cmd.estado(root, "cliente-b", cfg=cfg, backend=be)
    assert est["accion"] == "estado" and est["inventario"]["local"] == [B]
    monkeypatch.setattr(bk, "backend_from_config", lambda c: be)
    args = argparse.Namespace(accion="borrar", id="cliente-a", carpeta=str(root), simular=True,
                              purgar_historico=False, confirmar="", json=True)
    with pytest.raises(SystemExit) as fin:
        cmd.ejecutar(args)
    assert fin.value.code == 0
    salida = json.loads(capsys.readouterr().out)
    assert salida["accion"] == "simulado" and (root / A).exists()
    args = argparse.Namespace(accion="borrar", id="../fuera", carpeta=str(root), simular=False,
                              purgar_historico=False, confirmar="", json=False)
    with pytest.raises(SystemExit) as fin:
        cmd.ejecutar(args)
    assert fin.value.code != 0


# ---------------------------------------------------------------------
# P4: air-gapped borra en local sin tocar la nube y no promete garantia total
# ---------------------------------------------------------------------
def _air_gapped(root: Path) -> None:
    p = root / "memoria" / ".mem-config.json"
    datos = json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}
    datos["privacidad"] = "air-gapped"
    p.write_text(json.dumps(datos), encoding="utf-8")


def test_air_gapped_borra_en_local_sin_tocar_la_nube(tmp_path, monkeypatch, cfg):
    be, root, _, _ = boveda_con_clientes(tmp_path, monkeypatch, cfg)
    kid = kid_de(be, cfg, "cliente-a")
    llaveros = sorted(o.name for o in principal(be).list_project(ns.LLAVERO_RID))
    _air_gapped(root)
    res = cmd.borrar(root, "cliente-a", cfg=cfg, backend=be)
    assert res["codigo"] == 0 and res["accion"] == "borrado", res
    assert not (root / A).exists() and not (root / A2).exists() and (root / B).exists()
    # La nube no se ha tocado: la clave sigue y no hay llaveros nuevos ni purgados.
    assert kid_de(be, cfg, "cliente-a") == kid
    assert sorted(o.name for o in principal(be).list_project(ns.LLAVERO_RID)) == llaveros
    cert = res["certificado_datos"]
    assert cert["nube"] is False and cert["restos"]["nube_sin_comprobar"] is True
    assert cert["garantia"] == "parcial" and "air-gapped" in cert["nube_motivo"]
    assert any("ya se sincronizo con la nube" in linea for linea in res["lineas"])


def test_air_gapped_cli_no_se_bloquea_con_la_nube_configurada(tmp_path, monkeypatch, cfg):
    root = proyecto(tmp_path, monkeypatch)
    escribir(root, A, "x\n")
    _air_gapped(root)
    raiz = Path(__file__).resolve().parents[1]
    r = subprocess.run([sys.executable, str(raiz / "certeza.py"), "cliente", "borrar", "cliente-a", "--carpeta",
                        str(root), "--json"], env=dict(os.environ, GITHUB_TOKEN="falso", CERTEZA_LANG="es"),
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)
    assert r.returncode == 0, r.stderr
    salida = json.loads(r.stdout)
    assert salida["accion"] == "borrado" and "air-gapped" in salida["inventario"]["nube"]["motivo"]
    assert not (root / A).exists()


def test_llavero_devuelto_a_una_epoca_anterior_se_rechaza(tmp_path, monkeypatch, cfg):
    """P4: si la nube vuelve a un llavero antiguo (copia restaurada), no se acepta ni pisa la copia local."""
    be, root, _, _ = boveda_con_clientes(tmp_path, monkeypatch, cfg)
    viejos = llaveros(be)
    assert cmd.borrar(root, "cliente-a", cfg=cfg, backend=be)["codigo"] == 0
    vid = cf.vault_id(cfg)
    local = cf.llavero_local(vid).read_bytes()
    # El almacen "restaura" el llavero anterior al borrado (con la clave del cliente) y pierde el nuevo.
    for nombre in list(llaveros(be)):
        del be.objs[(ns.LLAVERO_RID, nombre)]
    nombre, blob = max(viejos.items())
    be.objs[(ns.LLAVERO_RID, nombre)] = blob
    with pytest.raises(cripto.Retroceso):
        ns.cargar_llavero(be, cfg, vid, refrescar=True)
    with pytest.raises(cripto.Retroceso):
        cc._mas_reciente(be, cfg, vid)
    assert cf.llavero_local(vid).read_bytes() == local
    escribir(root, A, "vuelve\n")
    assert ns.sync(root, "push", cfg=cfg, backend=be)["codigo"] != 0


@pytest.mark.parametrize("slug", ["cliente-a.", "cliente-a ", "cliente-a..", "con", "nul.txt", "COM1", "a<b", "a\tb"])
def test_slug_que_windows_normaliza_se_rechaza(tmp_path, monkeypatch, slug):
    """P4: en Windows "cliente-a." abre la carpeta cliente-a; borrarla asi no destruiria su clave."""
    root = proyecto(tmp_path, monkeypatch)
    escribir(root, A, "x\n")
    res = cmd.borrar(root, slug)
    assert res["accion"] == "cliente_invalido" and res["codigo"] != 0
    assert (root / A).exists()
    assert not (root / "memoria" / ".mem" / "certificados-borrado").exists()


def test_espejo_omitido_queda_pendiente_y_la_garantia_es_parcial(tmp_path, monkeypatch, cfg):
    """P4: un espejo que se omitio por su configuracion no se purgo: el certificado no puede decir total."""
    be = bk.MirrorBackend(FakeBackend(), [], [], ["espejo viejo: falta repo; se omite"])
    be, root, _, _ = boveda_con_clientes(tmp_path, monkeypatch, cfg, be)
    res = cmd.borrar(root, "cliente-a", cfg=cfg, backend=be)
    cert = res["certificado_datos"]
    assert cert["llaveros_pendientes"] == {"espejo viejo": ["sin comprobar: espejo omitido por su configuracion"]}
    assert cert["garantia"] == "parcial" and res["codigo"] != 0
    assert not (root / A).exists()
