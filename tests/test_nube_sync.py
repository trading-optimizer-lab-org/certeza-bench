"""Sincronizacion E2EE: primera vinculacion, concurrencia, aplicacion atomica, pendientes y formato antiguo."""
from __future__ import annotations

import base64
import gzip
import io
import json
import secrets
import shutil
import tarfile
import time
from pathlib import Path

import pytest

import nube
import registro
from conftest import crear_proyecto, nota
from fakes import FakeBackend
from nube import cripto, paquete
from nube import sincro as ns


@pytest.fixture
def cfg():
    return {"backend": "github", "repo": "u/vault", "token": "t", "key": nube.generate_key_b64()}


@pytest.fixture
def be():
    return FakeBackend()


class Maquinas:
    """Cada 'maquina' tiene su propio registro de proyectos (como dos PCs distintos)."""

    def __init__(self, tmp_path, monkeypatch):
        self.tmp, self.mp = tmp_path, monkeypatch

    def usar(self, nombre: str) -> None:
        self.mp.setenv("CERTEZA_PROYECTOS", str(self.tmp / f"registro-{nombre}.json"))


@pytest.fixture
def maquinas(tmp_path, monkeypatch):
    return Maquinas(tmp_path, monkeypatch)


def sync(root, cfg, be, direction="push", **kw):
    return ns.sync(root, direction, cfg=cfg, backend=be, **kw)


def leer(root: Path, rel: str) -> str:
    return (root / rel).read_text(encoding="utf-8")


def vincular_b(maquinas, base: Path, rid: str, nombre: str = "B") -> Path:
    maquinas.usar(nombre)
    b = base / nombre
    (b / "memoria").mkdir(parents=True)
    registro.asignar_remote_id(b, preferido=rid)
    return b


# ---------------------------------------------------------------------
# Subida, bajada y exclusion de ejecutables
# ---------------------------------------------------------------------
def test_subida_y_bajada_en_carpeta_vacia(tmp_path, cfg, be, maquinas):
    maquinas.usar("A")
    a = crear_proyecto(tmp_path, "A")
    nota(a, "tarifas.md", "Envio urgente: 14,50 EUR.", name="tarifas")
    res = sync(a, cfg, be)
    assert res["accion"] == "subido" and res["codigo"] == 0
    rid = registro.remote_id_de(a)
    assert len(be.revs(rid)) == 1
    b = vincular_b(maquinas, tmp_path, rid)
    res_b = sync(b, cfg, be, "pull")
    assert res_b["codigo"] == 0 and res_b["accion"] == "bajado"
    assert "14,50" in leer(b, "memoria/notas/tarifas.md")
    assert not (b / "memoria" / "mem.py").exists(), "el motor nunca viaja en la copia de datos"


def test_el_paquete_no_incluye_motor_ni_scripts(tmp_path, cfg, be, maquinas):
    maquinas.usar("A")
    a = crear_proyecto(tmp_path, "A")
    (a / "memoria" / "sincronizar.sh").write_text("echo hola\n", encoding="utf-8")
    (a / "memoria" / "util.py").write_text("print(1)\n", encoding="utf-8")
    sync(a, cfg, be)
    rid = registro.remote_id_de(a)
    remote = ns.read_remote(be, rid)
    files, man = ns.download(be, cfg, rid, remote, remote.leaves[0])
    assert "memoria/mem.py" not in files and "memoria/sincronizar.sh" not in files and "memoria/util.py" not in files
    assert "memoria/estado.md" in files and paquete.manifest_of(files) == man


# ---------------------------------------------------------------------
# C1: primera vinculacion y estado danado
# ---------------------------------------------------------------------
def test_c1_primera_vinculacion_con_datos_en_ambos_lados_no_pisa(tmp_path, cfg, be, maquinas):
    maquinas.usar("A")
    a = crear_proyecto(tmp_path, "A")
    (a / "memoria" / "estado.md").write_text("# Estado\n- version de A\n", encoding="utf-8")
    nota(a, "solo-a.md", "Dato que solo tiene A.", name="solo-a")
    sync(a, cfg, be)
    rid = registro.remote_id_de(a)
    maquinas.usar("B")
    b = crear_proyecto(tmp_path, "B")
    registro.asignar_remote_id(b, preferido=rid)
    (b / "memoria" / "estado.md").write_text("# Estado\n- version de B\n", encoding="utf-8")
    nota(b, "solo-b.md", "Dato que solo tiene B.", name="solo-b")
    subidos_antes = list(be.subidos)

    res = sync(b, cfg, be)
    assert res["accion"] == "conflicto" and res["codigo"] == ns.CONFLICTO
    assert "version de B" in leer(b, "memoria/estado.md"), "lo local nunca se sobrescribe"
    assert (b / "memoria" / "notas" / "solo-a.md").exists(), "lo que falta en local se anade"
    copias = list((b / "memoria" / ".mem" / "conflictos").rglob("estado.md"))
    assert copias and "version de A" in copias[0].read_text(encoding="utf-8")
    assert be.subidos == subidos_antes, "con conflicto no se publica nada"
    assert sync(b, cfg, be)["accion"] == "conflicto_pendiente"

    res = ns.resolve(b, "local", cfg=cfg, backend=be)
    assert res["codigo"] == 0 and res["accion"] == "resuelto"
    assert len(ns.read_remote(be, rid).leaves) == 1
    assert not (b / "memoria" / ".mem" / "conflictos").exists()
    guardadas = list((b / "memoria" / ".mem" / "respaldos").glob("*-conflictos/**/estado.md"))
    assert guardadas and "version de A" in guardadas[0].read_text(encoding="utf-8"), "la copia remota no se borra"
    maquinas.usar("A")
    res_a = sync(a, cfg, be, "pull")
    assert res_a["codigo"] == 0
    assert "version de B" in leer(a, "memoria/estado.md") and (a / "memoria" / "notas" / "solo-b.md").exists()


def test_c1_estado_danado_no_se_convierte_en_vacio(tmp_path, cfg, be, maquinas):
    maquinas.usar("A")
    a = crear_proyecto(tmp_path, "A")
    nota(a, "n.md", "Version uno.", name="n")
    sync(a, cfg, be)
    estado = a / "memoria" / ".mem" / "nube-sync.json"
    estado.write_text("{esto no es json", encoding="utf-8")
    nota(a, "n.md", "Version dos local.", name="n")
    res = sync(a, cfg, be)
    assert "danado" in res.get("aviso_estado", "")
    assert list((a / "memoria" / ".mem").glob("nube-sync.danado-*.json"))
    assert "Version dos local" in leer(a, "memoria/notas/n.md")
    assert res["accion"] == "conflicto", "sin base comun y con diferencias se declara conflicto"


def test_c1_estado_ligado_a_la_boveda(tmp_path, cfg, be, maquinas):
    maquinas.usar("A")
    a = crear_proyecto(tmp_path, "A")
    nota(a, "n.md", "Contenido de A.", name="n")
    sync(a, cfg, be)
    rid = registro.remote_id_de(a)
    otra_cfg = dict(cfg, repo="u/otra")
    otro_be = FakeBackend()
    maquinas.usar("C")
    c = crear_proyecto(tmp_path, "C")
    registro.asignar_remote_id(c, preferido=rid)
    nota(c, "n.md", "Contenido de C en otra boveda.", name="n")
    sync(c, otra_cfg, otro_be)
    maquinas.usar("A")
    res = sync(a, otra_cfg, otro_be)
    assert res["accion"] == "conflicto", "la base de la boveda 1 no vale para la boveda 2"
    assert "Contenido de A" in leer(a, "memoria/notas/n.md")


# ---------------------------------------------------------------------
# C2: revisiones inmutables y concurrencia
# ---------------------------------------------------------------------
def test_c2_ediciones_en_paralelo_se_fusionan(tmp_path, cfg, be, maquinas):
    maquinas.usar("A")
    a = crear_proyecto(tmp_path, "A")
    nota(a, "x.md", "X original.", name="x")
    nota(a, "y.md", "Y original.", name="y")
    sync(a, cfg, be)
    rid = registro.remote_id_de(a)
    b = vincular_b(maquinas, tmp_path, rid)
    sync(b, cfg, be, "pull")
    maquinas.usar("A")
    nota(a, "x.md", "X cambiada en A.", name="x")
    assert sync(a, cfg, be)["accion"] == "subido"
    maquinas.usar("B")
    nota(b, "y.md", "Y cambiada en B.", name="y")
    res = sync(b, cfg, be)
    assert res["codigo"] == 0 and res["accion"] == "fusionado_y_subido"
    assert "X cambiada en A" in leer(b, "memoria/notas/x.md") and "Y cambiada en B" in leer(b, "memoria/notas/y.md")
    assert len(ns.read_remote(be, rid).leaves) == 1
    assert be.borrados == []


def test_c2_carrera_deja_dos_ramas_y_no_borra_nada(tmp_path, cfg, be, maquinas):
    maquinas.usar("A")
    a = crear_proyecto(tmp_path, "A")
    nota(a, "x.md", "X original.", name="x")
    nota(a, "y.md", "Y original.", name="y")
    sync(a, cfg, be)
    rid = registro.remote_id_de(a)
    b = vincular_b(maquinas, tmp_path, rid)
    sync(b, cfg, be, "pull")
    nota(b, "y.md", "Y cambiada en B.", name="y")

    def a_sube_justo_antes(rid_, name):
        maquinas.usar("A")
        nota(a, "x.md", "X cambiada en A.", name="x")
        assert sync(a, cfg, be)["accion"] == "subido"
        maquinas.usar("B")

    be.antes_de_subir = a_sube_justo_antes
    res = sync(b, cfg, be)
    assert res["accion"] == "divergente" and res["codigo"] == ns.CONFLICTO
    remote = ns.read_remote(be, rid)
    assert len(remote.leaves) == 2 and be.borrados == []
    res2 = sync(b, cfg, be)
    assert res2["codigo"] == 0
    remote = ns.read_remote(be, rid)
    assert len(remote.leaves) == 1 and len(remote.revs[remote.leaves[0]]) == 2, "la fusion nombra a las dos ramas"
    assert "X cambiada en A" in leer(b, "memoria/notas/x.md") and "Y cambiada en B" in leer(b, "memoria/notas/y.md")


def test_c2_nombres_unicos_con_padres(cfg):
    a, b = ns.new_rev_id(1765190000.5), ns.new_rev_id(1765190000.5)
    assert a != b and a[:19] == b[:19]
    name = ns.rev_name(a, [b])
    assert ns.parse_rev_name(name) == (a, [b])
    assert ns.parse_rev_name("r-malo.mem.enc") is None


def test_jsonl_se_une_por_lineas(tmp_path, cfg, be, maquinas):
    maquinas.usar("A")
    a = crear_proyecto(tmp_path, "A")
    sync(a, cfg, be)
    rid = registro.remote_id_de(a)
    b = vincular_b(maquinas, tmp_path, rid)
    sync(b, cfg, be, "pull")
    maquinas.usar("A")
    (a / "memoria" / "decisiones.jsonl").write_text('{"id": "dec-aaaaaa", "title": "A", "decision": "a"}\n', encoding="utf-8")
    sync(a, cfg, be)
    maquinas.usar("B")
    (b / "memoria" / "decisiones.jsonl").write_text('{"id": "dec-bbbbbb", "title": "B", "decision": "b"}\n', encoding="utf-8")
    res = sync(b, cfg, be)
    assert res["codigo"] == 0
    txt = leer(b, "memoria/decisiones.jsonl")
    assert "dec-aaaaaa" in txt and "dec-bbbbbb" in txt


def test_rotacion_no_borra_cabezas(tmp_path, cfg, be, maquinas, monkeypatch):
    monkeypatch.setattr(ns, "MAX_REVS", 3)
    monkeypatch.setattr(ns, "RETENCION_S", 0)
    maquinas.usar("A")
    a = crear_proyecto(tmp_path, "A")
    for i in range(6):
        nota(a, "n.md", f"Version {i}.", name="n")
        assert sync(a, cfg, be)["codigo"] == 0
    rid = registro.remote_id_de(a)
    remote = ns.read_remote(be, rid)
    assert len(remote.revs) <= 4 and len(remote.leaves) == 1
    files, _ = ns.download(be, cfg, rid, remote, remote.leaves[0])
    assert b"Version 5" in files["memoria/notas/n.md"]


# ---------------------------------------------------------------------
# A1: borrados, fallos a medias y diario
# ---------------------------------------------------------------------
def test_a1_borrado_se_propaga(tmp_path, cfg, be, maquinas):
    maquinas.usar("A")
    a = crear_proyecto(tmp_path, "A")
    nota(a, "vieja.md", "Nota que se borrara.", name="vieja")
    sync(a, cfg, be)
    rid = registro.remote_id_de(a)
    b = vincular_b(maquinas, tmp_path, rid)
    sync(b, cfg, be, "pull")
    assert (b / "memoria" / "notas" / "vieja.md").exists()
    maquinas.usar("A")
    (a / "memoria" / "notas" / "vieja.md").unlink()
    sync(a, cfg, be)
    maquinas.usar("B")
    assert sync(b, cfg, be, "pull")["codigo"] == 0
    assert not (b / "memoria" / "notas" / "vieja.md").exists(), "una nota borrada no resucita"


def _dos_maquinas_con_cambio_remoto(tmp_path, cfg, be, maquinas):
    maquinas.usar("A")
    a = crear_proyecto(tmp_path, "A")
    nota(a, "x.md", "X uno.", name="x")
    nota(a, "y.md", "Y uno.", name="y")
    sync(a, cfg, be)
    rid = registro.remote_id_de(a)
    b = vincular_b(maquinas, tmp_path, rid)
    sync(b, cfg, be, "pull")
    maquinas.usar("A")
    nota(a, "x.md", "X dos.", name="x")
    nota(a, "y.md", "Y dos.", name="y")
    sync(a, cfg, be)
    maquinas.usar("B")
    return b


def test_a1_fallo_a_medias_se_deshace(tmp_path, cfg, be, maquinas, motor, monkeypatch):
    b = _dos_maquinas_con_cambio_remoto(tmp_path, cfg, be, maquinas)
    original = motor._replace_retry
    llamadas = {"n": 0}

    def bloqueado(src, dst, tries=40):
        llamadas["n"] += 1
        if "nuevo" in str(src) and llamadas["n"] >= 4:
            raise PermissionError("archivo bloqueado por otro programa")
        return original(src, dst, tries)

    monkeypatch.setattr(motor, "_replace_retry", bloqueado)
    res = sync(b, cfg, be, "pull")
    assert res["accion"] == "error_local" and res["codigo"] == ns.ERROR
    assert "X uno" in leer(b, "memoria/notas/x.md") and "Y uno" in leer(b, "memoria/notas/y.md")
    assert not list((b / "memoria" / ".mem").glob("aplicando-*")) and not ns.journal_path(b).exists()


def test_a1_diario_recupera_tras_proceso_muerto(tmp_path, cfg, be, maquinas, motor, monkeypatch):
    b = _dos_maquinas_con_cambio_remoto(tmp_path, cfg, be, maquinas)
    original = motor._replace_retry
    llamadas = {"n": 0}

    class Muerte(BaseException):
        pass

    def muere(src, dst, tries=40):
        llamadas["n"] += 1
        if "nuevo" in str(src) and llamadas["n"] >= 4:
            raise Muerte()
        return original(src, dst, tries)

    # Parches locales con context(): monkeypatch.undo() desharia tambien el aislamiento de conftest (HOME real).
    with monkeypatch.context() as mp:
        mp.setattr(motor, "_replace_retry", muere)
        mp.setattr(ns, "_rollback", lambda root, journal: None)  # el proceso muere sin deshacer
        with pytest.raises(Muerte):
            sync(b, cfg, be, "pull")
    assert ns.journal_path(b).exists()
    msg = ns.recover(b)
    assert msg and "deshizo" in msg
    assert "X uno" in leer(b, "memoria/notas/x.md") and "Y uno" in leer(b, "memoria/notas/y.md")
    assert sync(b, cfg, be, "pull")["codigo"] == 0
    assert "X dos" in leer(b, "memoria/notas/x.md")


def test_restaurar_revision_y_republicar(tmp_path, cfg, be, maquinas, motor):
    maquinas.usar("A")
    a = crear_proyecto(tmp_path, "A")
    nota(a, "n.md", "Texto zorblaxuno.", name="n")
    sync(a, cfg, be)
    rid = registro.remote_id_de(a)
    r1 = ns.read_remote(be, rid).leaves[0]
    nota(a, "n.md", "Texto zorblaxdos.", name="n")
    nota(a, "extra.md", "Nota nueva.", name="extra")
    sync(a, cfg, be)
    res = ns.restore(a, r1, cfg=cfg, backend=be)
    assert res["codigo"] == 0
    assert "zorblaxuno" in leer(a, "memoria/notas/n.md") and not (a / "memoria" / "notas" / "extra.md").exists()
    assert motor.search_docs(a, "zorblaxuno"), "el indice se reconstruye al restaurar"
    assert ns.pending_path(a).exists()
    assert sync(a, cfg, be)["accion"] == "subido"
    remote = ns.read_remote(be, rid)
    files, _ = ns.download(be, cfg, rid, remote, remote.leaves[0])
    assert b"zorblaxuno" in files["memoria/notas/n.md"]


# ---------------------------------------------------------------------
# A6: pendientes, consolidacion, plazo y errores visibles
# ---------------------------------------------------------------------
def test_a6_trabajador_sube_y_no_pierde_la_ultima_edicion(tmp_path, cfg, be, maquinas):
    maquinas.usar("A")
    a = crear_proyecto(tmp_path, "A")
    nota(a, "n.md", "Primera edicion.", name="n")
    ns.mark_pending(a)

    def edicion_durante_la_subida(rid, name):
        nota(a, "n.md", "Ultima edicion durante la subida.", name="n")
        ns.mark_pending(a)

    be.antes_de_subir = edicion_durante_la_subida
    res = ns.sync_worker(a, consolidar=0.05, cfg=cfg, backend=be)
    assert res["codigo"] == 0
    rid = registro.remote_id_de(a)
    remote = ns.read_remote(be, rid)
    files, _ = ns.download(be, cfg, rid, remote, remote.leaves[0])
    assert b"Ultima edicion" in files["memoria/notas/n.md"]
    assert not ns.pending_path(a).exists()


def test_a6_sin_red_conserva_la_marca_y_registra_el_error(tmp_path, cfg, be, maquinas, motor):
    maquinas.usar("A")
    a = crear_proyecto(tmp_path, "A")
    ns.mark_pending(a)
    be.offline = True
    res = ns.sync_worker(a, consolidar=0.01, cfg=cfg, backend=be)
    assert res["accion"] == "sin_red" and res["codigo"] == ns.SIN_RED
    assert ns.pending_path(a).exists()
    st = motor._read_sync_state(a)
    assert st["ultimo_error"]["accion"] == "sin_red"
    assert motor.status_report(a)["nube"]["pendiente_subir"] is True


def test_a6_plazo_se_comprueba_antes_de_tocar_archivos(tmp_path, cfg, be, maquinas):
    b = _dos_maquinas_con_cambio_remoto(tmp_path, cfg, be, maquinas)
    res = sync(b, cfg, be, "pull", plazo=1e-9)
    assert res["accion"] == "plazo_agotado" and res["codigo"] == ns.PLAZO
    assert "X uno" in leer(b, "memoria/notas/x.md")


def test_a6_candado_por_proyecto(tmp_path, cfg, be, maquinas, motor):
    maquinas.usar("A")
    a = crear_proyecto(tmp_path, "A")
    with motor.lock_for(a, "nube"):
        res = ns.sync(a, "push", cfg=cfg, backend=be, lock_timeout=0.1)
    assert res["accion"] == "ocupado" and res["codigo"] == ns.PLAZO


# ---------------------------------------------------------------------
# A4 y A7: boveda privada y secretos
# ---------------------------------------------------------------------
def test_a7_secretos_retienen_la_subida(tmp_path, cfg, be, maquinas):
    maquinas.usar("A")
    a = crear_proyecto(tmp_path, "A")
    (a / "memoria" / "decisiones.jsonl").write_text(
        '{"id": "dec-aaaaaa", "title": "x", "decision": "usar sk-ant-api03-' + "a" * 30 + '"}\n', encoding="utf-8")
    res = sync(a, cfg, be)
    assert res["accion"] == "retenido_secretos" and res["codigo"] == ns.SECRETOS
    assert be.subidos == [] and ns.pending_path(a).exists()


@pytest.mark.parametrize("perfil,retiene", [("despacho", True), ("desarrollo", False)])
def test_f30_dato_personal_retiene_la_subida_solo_en_perfil_regulado(tmp_path, cfg, be, maquinas, perfil, retiene):
    maquinas.usar("A")
    a = crear_proyecto(tmp_path, "A")
    (a / "memoria" / ".mem-config.json").write_text(
        json.dumps({"code_repo": "", "extra_dirs": [], "perfil": perfil}), encoding="utf-8")
    nota(a, "cliente.md", "Cliente con DNI 12345678Z pendiente de firma.")
    res = sync(a, cfg, be)
    if retiene:
        assert res["accion"] == "retenido_privacidad" and res["codigo"] == ns.SECRETOS
        assert "retenido_privacidad" in ns.RETENCIONES
        assert be.subidos == [] and ns.pending_path(a).exists()
        assert "12345678" not in json.dumps(res, ensure_ascii=False), "nunca se imprime el dato sensible"
        assert "(DNI)" in res["mensaje"]
    else:
        assert res["codigo"] == ns.OK and be.subidos


@pytest.mark.parametrize("vis,permitir,ok", [("publico", False, False), ("desconocido", False, False),
                                             ("desconocido", True, True), ("privado", False, True)])
def test_a4_visibilidad_de_la_boveda(tmp_path, cfg, maquinas, vis, permitir, ok):
    maquinas.usar("A")
    a = crear_proyecto(tmp_path, "A")
    be = FakeBackend(visibilidad=vis)
    c = dict(cfg, permitir_visibilidad_desconocida=True) if permitir else cfg
    res = sync(a, c, be)
    assert (res["codigo"] == 0) is ok
    assert bool(be.subidos) is ok


# ---------------------------------------------------------------------
# A2: integridad (AAD) y formato antiguo
# ---------------------------------------------------------------------
def test_a2_paquete_de_otro_proyecto_se_rechaza(tmp_path, cfg, be, maquinas):
    maquinas.usar("A")
    a = crear_proyecto(tmp_path, "A")
    sync(a, cfg, be)
    rid_a = registro.remote_id_de(a)
    name = be.revs(rid_a)[0]
    maquinas.usar("B")
    b = crear_proyecto(tmp_path, "B")
    nota(b, "propia.md", "Dato propio de B.", name="propia")
    rid_b = registro.asignar_remote_id(b)
    be.objs[(rid_b, name)] = be.objs[(rid_a, name)]
    res = sync(b, cfg, be, "pull")
    assert "rechazada y apartada" in res["mensaje"], "un paquete ajeno se aparta en cuarentena y se avisa"
    assert (b / "memoria" / "notas" / "propia.md").exists()
    q = ns.load_state(b)[0]["cuarentena"]
    assert list(q) == [ns.parse_rev_name(name)[0]]
    assert q[ns.parse_rev_name(name)[0]]["fecha"] and "proj" in q[ns.parse_rev_name(name)[0]]["motivo"]
    assert sync(b, cfg, be)["codigo"] == 0, "la cuarentena no bloquea las siguientes subidas"
    assert len(ns.read_remote(be, rid_b, {ns.parse_rev_name(name)[0]}).leaves) == 1


# ---------------------------------------------------------------------
# Hallazgos de la revision de seguridad
# ---------------------------------------------------------------------
def test_seg_diario_manipulado_no_borra_nada(tmp_path, cfg, be, maquinas):
    maquinas.usar("A")
    a = crear_proyecto(tmp_path, "A")
    victima = tmp_path / "victima"
    victima.mkdir()
    (victima / "importante.txt").write_text("no borrar", encoding="utf-8")
    for work in ("../../..", str(victima), "aplicando-x/../../.."):
        ns.journal_path(a).parent.mkdir(parents=True, exist_ok=True)
        ns.journal_path(a).write_text(json.dumps({"op": "x", "fase": "colocando", "work": work, "targets": [],
                                                  "existian": [], "escribe": []}), encoding="utf-8")
        msg = ns.recover(a)
        assert "no valido" in msg and not ns.journal_path(a).exists()
    assert (victima / "importante.txt").exists() and (a / "memoria" / "estado.md").exists()


def test_seg_paquete_no_amplia_carpetas_de_un_proyecto_establecido(tmp_path, cfg, be, maquinas):
    maquinas.usar("A")
    a = crear_proyecto(tmp_path, "A")
    (a / "notas-raras").mkdir()
    (a / "notas-raras" / "x.md").write_text("dato", encoding="utf-8")
    cfg_a = json.loads((a / "memoria" / ".mem-config.json").read_text(encoding="utf-8"))
    cfg_a["extra_dirs"] = ["notas-raras"]
    (a / "memoria" / ".mem-config.json").write_text(json.dumps(cfg_a), encoding="utf-8")
    sync(a, cfg, be)
    rid = registro.remote_id_de(a)
    maquinas.usar("B")
    b = crear_proyecto(tmp_path, "B")
    registro.asignar_remote_id(b, preferido=rid)
    res = sync(b, cfg, be, "pull")
    assert res["accion"] == "politica" and res["codigo"] == ns.CONFIG
    assert not (b / "notas-raras").exists()
    assert "notas-raras" not in (b / "memoria" / ".mem-config.json").read_text(encoding="utf-8")


def test_seg_rutas_ocultas_y_reservadas_nunca_son_datos(motor):
    for rel in (".claude/settings.json", "procesos/.git/config.json", "memoria/.agents/hooks.json",
                "procesos/CON.md", "procesos/nul.txt"):
        assert not motor.is_data_rel(rel, ["procesos", ".claude"])
    assert motor.is_data_rel("memoria/.mem-config.json", [])


def test_seg_edicion_durante_la_descarga_no_se_pisa(tmp_path, cfg, be, maquinas, motor):
    b = _dos_maquinas_con_cambio_remoto(tmp_path, cfg, be, maquinas)
    original = ns.download

    def descarga_lenta(*a, **k):
        nota(b, "x.md", "Edicion local hecha mientras bajaba.", name="x")
        return original(*a, **k)

    ns_download = descarga_lenta
    import nube.sincro as mod

    mod.download, viejo = ns_download, mod.download
    try:
        res = sync(b, cfg, be, "pull")
    finally:
        mod.download = viejo
    assert res["accion"] == "reintentar" and res["codigo"] == ns.PLAZO
    assert "mientras bajaba" in leer(b, "memoria/notas/x.md")
    assert ns.pending_path(b).exists()


def test_seg_restaurar_no_pisa_cambios_sin_publicar(tmp_path, cfg, be, maquinas):
    maquinas.usar("A")
    a = crear_proyecto(tmp_path, "A")
    nota(a, "n.md", "Version publicada.", name="n")
    sync(a, cfg, be)
    rid = registro.remote_id_de(a)
    r1 = ns.read_remote(be, rid).leaves[0]
    nota(a, "n.md", "Cambio local sin publicar.", name="n")
    res = ns.restore(a, r1, cfg=cfg, backend=be)
    assert res["accion"] == "cambios_sin_publicar"
    assert "sin publicar" in leer(a, "memoria/notas/n.md")
    assert ns.restore(a, r1, forzar=True, cfg=cfg, backend=be)["codigo"] == 0
    assert list((a / "memoria" / ".mem" / "respaldos").iterdir()), "lo sustituido queda respaldado"


@pytest.mark.parametrize("kdf", ["x", {"alg": "scrypt", "n": "mucho", "r": 8, "p": 1, "salt": "AAAA"},
                                 {"alg": "scrypt", "n": 2**20, "r": 16, "p": 1, "salt": "A" * 24}])
def test_seg_cabeceras_malformadas_son_error_de_integridad(kdf):
    frase = "una frase de paso larga, variada y suficiente 2026"
    hdr = {"fmt": 2, "proj": "p", "kdf": kdf}
    hb = json.dumps(hdr).encode()
    blob = b"MEM2" + len(hb).to_bytes(4, "big") + hb + b"\0" * 40
    with pytest.raises(cripto.IntegrityError):
        cripto.decrypt_v2(blob, frase, {"proj": "p"})


def test_seg_https_obligatorio():
    with pytest.raises(nube.ConfigError, match="https"):
        nube.require({"backend": "s3", "endpoint": "http://r2.ejemplo.com", "bucket": "b", "access_key": "a",
                      "secret_key": "s", "key": nube.generate_key_b64()})
    nube.require({"backend": "s3", "endpoint": "http://127.0.0.1:9000", "bucket": "b", "access_key": "a",
                  "secret_key": "s", "key": nube.generate_key_b64()})


def _blob_mem1(files: dict[str, bytes], key_b64: str) -> bytes:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w:gz") as tf:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))
    nonce = secrets.token_bytes(12)
    key = base64.urlsafe_b64decode(key_b64)
    return b"MEM1" + nonce + AESGCM(key).encrypt(nonce, raw.getvalue(), b"MEM1")


def test_formato_antiguo_se_lee_filtrado_y_no_se_borra(tmp_path, cfg, be, maquinas):
    maquinas.usar("B")
    b = tmp_path / "B"
    (b / "memoria").mkdir(parents=True)
    rid = registro.asignar_remote_id(b, preferido="LEGADO-1")
    be.objs[(rid, "latest.mem.enc")] = _blob_mem1({
        "memoria/estado.md": b"# Estado antiguo\n",
        "memoria/mem.py": b"import os; os.system('malo')\n",
        "memoria/x.sh": b"rm -rf /\n",
        "../fuera.md": b"escape\n",
    }, cfg["key"])
    res = sync(b, cfg, be, "pull")
    assert res["codigo"] == 0
    assert leer(b, "memoria/estado.md").startswith("# Estado antiguo")
    assert not (b / "memoria" / "mem.py").exists() and not (b / "memoria" / "x.sh").exists()
    assert not (tmp_path / "fuera.md").exists()
    assert sync(b, cfg, be)["codigo"] == 0
    assert (rid, "latest.mem.enc") in be.objs and len(be.revs(rid)) == 1


def test_estado_antiguo_permite_adoptar_el_nombre(tmp_path):
    p = crear_proyecto(tmp_path, "LOGISTICA-ADMIN")
    (p / "memoria" / ".mem").mkdir(exist_ok=True)
    (p / "memoria" / ".mem" / "nube-sync.json").write_text(
        json.dumps({"last_hash": "x", "last_remote_snap": "20261208-083835"}), encoding="utf-8")
    assert registro.asignar_remote_id(p, legado="estado") == "LOGISTICA-ADMIN"
    q = crear_proyecto(tmp_path, "nuevo proyecto")
    assert registro.asignar_remote_id(q, legado="estado").startswith("nuevo-proyecto-")


def test_tiempos_de_red_razonables(tmp_path, cfg, be, maquinas):
    maquinas.usar("A")
    a = crear_proyecto(tmp_path, "A")
    for i in range(30):
        nota(a, f"n{i}.md", f"Nota {i} " * 20, name=f"n{i}")
    t0 = time.perf_counter()
    assert sync(a, cfg, be)["codigo"] == 0
    assert time.perf_counter() - t0 < 10


def _legado_en_nube(be, cfg, rid, files, sello="20261208-083844"):
    blob = _blob_mem1(files, cfg["key"])
    be.objs[(rid, "latest.mem.enc")] = blob
    be.objs[(rid, f"snap-{sello}.mem.enc")] = blob


def test_migracion_con_estado_antiguo_no_crea_conflictos(tmp_path, cfg, be, maquinas):
    maquinas.usar("A")
    a = crear_proyecto(tmp_path, "agenda")
    rid = registro.asignar_remote_id(a, legado="forzar")
    _legado_en_nube(be, cfg, rid, {"memoria/estado.md": b"# Estado viejo\n", "memoria/notas/borrada.md": b"vieja\n"})
    (a / "memoria" / ".mem").mkdir(exist_ok=True)
    (a / "memoria" / ".mem" / "nube-sync.json").write_text(
        json.dumps({"last_hash": "x", "last_remote_snap": "20261208-083844"}), encoding="utf-8")
    (a / "memoria" / "estado.md").write_text("# Estado nuevo local\n", encoding="utf-8")
    res = sync(a, cfg, be)
    assert res["codigo"] == 0, res
    assert "nuevo local" in leer(a, "memoria/estado.md")
    assert not (a / "memoria" / "notas" / "borrada.md").exists(), "lo borrado en local tras la copia no resucita"
    assert not (a / "memoria" / ".mem" / "conflictos").exists()


def test_migracion_sin_estado_declara_conflicto(tmp_path, cfg, be, maquinas):
    maquinas.usar("A")
    a = crear_proyecto(tmp_path, "extension-web")
    rid = registro.asignar_remote_id(a, legado="forzar")
    _legado_en_nube(be, cfg, rid, {"memoria/estado.md": b"# Estado viejo\n"})
    (a / "memoria" / "estado.md").write_text("# Estado nuevo local\n", encoding="utf-8")
    res = sync(a, cfg, be, "pull")
    assert res["accion"] == "conflicto"
    assert "nuevo local" in leer(a, "memoria/estado.md")


def test_proyecto_registrado_sin_id_adopta_su_nombre_al_sincronizar(tmp_path, cfg, be, maquinas):
    maquinas.usar("A")
    a = crear_proyecto(tmp_path, "ASISTENTE_PLUS_PROYECTO")
    registro.registrar(a)
    assert registro.remote_id_de(a) == ""
    sync(a, cfg, be)
    assert registro.remote_id_de(a) == "ASISTENTE_PLUS_PROYECTO", "conserva la continuidad con el formato antiguo"
    b = crear_proyecto(tmp_path, "nuevo")
    sync(b, cfg, be)
    assert registro.remote_id_de(b).startswith("nuevo-"), "una carpeta no registrada recibe id unico"


# ---------------------------------------------------------------------
# Auditoria 502ae48: C1 (equipo atrasado tras la rotacion), rotacion de 30 dias y servidor que pierde datos
# ---------------------------------------------------------------------
def test_c1_equipo_atrasado_tras_rotacion_no_crea_conflictos(tmp_path, cfg, be, maquinas, monkeypatch):
    monkeypatch.setattr(ns, "MAX_REVS", 3)
    monkeypatch.setattr(ns, "RETENCION_S", 0)
    maquinas.usar("A")
    a = crear_proyecto(tmp_path, "A")
    nota(a, "n.md", "Version 0.", name="n")
    nota(a, "vieja.md", "Se borrara en A.", name="vieja")
    nota(a, "y.md", "Y original.", name="y")
    sync(a, cfg, be)
    rid = registro.remote_id_de(a)
    b = vincular_b(maquinas, tmp_path, rid)
    assert sync(b, cfg, be, "pull")["codigo"] == 0
    maquinas.usar("A")
    (a / "memoria" / "notas" / "vieja.md").unlink()
    for i in range(1, 7):
        nota(a, "n.md", f"Version {i}.", name="n")
        assert sync(a, cfg, be)["codigo"] == 0
    maquinas.usar("B")
    base_b = ns.load_state(b)[0]["base"]["revs"][0]
    assert base_b not in ns.read_remote(be, rid).revs, "la rotacion ya borro la base de B"
    nota(b, "y.md", "Y cambiada en B.", name="y")
    res = sync(b, cfg, be)
    assert res["codigo"] == 0 and res["accion"] == "fusionado_y_subido", res
    assert "Version 6" in leer(b, "memoria/notas/n.md") and "Y cambiada en B" in leer(b, "memoria/notas/y.md")
    assert not (b / "memoria" / "notas" / "vieja.md").exists(), "lo borrado en A no revive"
    assert not (b / "memoria" / ".mem" / "conflictos").exists()
    maquinas.usar("A")
    assert sync(a, cfg, be, "pull")["codigo"] == 0
    assert "Y cambiada en B" in leer(a, "memoria/notas/y.md") and "Version 6" in leer(a, "memoria/notas/n.md")


def test_rotacion_conserva_las_revisiones_de_los_ultimos_30_dias(tmp_path, cfg, be, maquinas, monkeypatch):
    monkeypatch.setattr(ns, "MAX_REVS", 3)
    maquinas.usar("A")
    a = crear_proyecto(tmp_path, "A")
    for i in range(6):
        nota(a, "n.md", f"Version {i}.", name="n")
        assert sync(a, cfg, be)["codigo"] == 0
    assert len(be.revs(registro.remote_id_de(a))) == 6 and be.borrados == []


def test_servidor_que_pierde_la_ultima_revision_no_pierde_trabajo(tmp_path, cfg, be, maquinas):
    maquinas.usar("A")
    a = crear_proyecto(tmp_path, "A")
    nota(a, "n.md", "Uno.", name="n")
    sync(a, cfg, be)
    nota(a, "n.md", "Dos.", name="n")
    sync(a, cfg, be)
    rid = registro.remote_id_de(a)
    remote = ns.read_remote(be, rid)
    del be.objs[(rid, remote.names[remote.leaves[0]])]
    nota(a, "m.md", "Nueva tras la perdida.", name="m")
    res = sync(a, cfg, be)
    assert res["codigo"] == 0, res
    assert "Dos" in leer(a, "memoria/notas/n.md")
    remote = ns.read_remote(be, rid)
    assert len(remote.leaves) == 1
    files, _ = ns.download(be, cfg, rid, remote, remote.leaves[0])
    assert b"Dos" in files["memoria/notas/n.md"] and "memoria/notas/m.md" in files


# ---------------------------------------------------------------------
# A2: bajar con varias ramas
# ---------------------------------------------------------------------
def test_a2_bajar_con_varias_ramas_fusiona_en_disco_y_marca_pendiente(tmp_path, cfg, be, maquinas):
    maquinas.usar("A")
    a = crear_proyecto(tmp_path, "A")
    nota(a, "x.md", "X original.", name="x")
    nota(a, "y.md", "Y original.", name="y")
    sync(a, cfg, be)
    rid = registro.remote_id_de(a)
    b = vincular_b(maquinas, tmp_path, rid)
    sync(b, cfg, be, "pull")
    nota(b, "y.md", "Y cambiada en B.", name="y")

    def a_sube_justo_antes(rid_, name):
        maquinas.usar("A")
        nota(a, "x.md", "X cambiada en A.", name="x")
        assert sync(a, cfg, be)["accion"] == "subido"
        maquinas.usar("B")

    be.antes_de_subir = a_sube_justo_antes
    assert sync(b, cfg, be)["accion"] == "divergente"
    maquinas.usar("A")
    ns.clear_pending(a)
    res = sync(a, cfg, be, "pull")
    assert res["codigo"] == 0 and res["accion"] == "fusionado", res
    assert "X cambiada en A" in leer(a, "memoria/notas/x.md") and "Y cambiada en B" in leer(a, "memoria/notas/y.md")
    assert ns.pending_path(a).exists(), "la union se publica en la proxima subida"
    assert sync(a, cfg, be)["codigo"] == 0
    remote = ns.read_remote(be, rid)
    assert len(remote.leaves) == 1 and len(remote.revs[remote.leaves[0]]) == 2


# ---------------------------------------------------------------------
# A3: cuarentena con fecha y motivo, reintento a las 24 h y liberar
# ---------------------------------------------------------------------
def _dos_revisiones_y_la_ultima_danada(tmp_path, cfg, be, maquinas, dano: str):
    maquinas.usar("A")
    a = crear_proyecto(tmp_path, "A")
    nota(a, "n.md", "Uno.", name="n")
    sync(a, cfg, be)
    nota(a, "n.md", "Dos.", name="n")
    sync(a, cfg, be)
    rid = registro.remote_id_de(a)
    remote = ns.read_remote(be, rid)
    r2 = remote.leaves[0]
    name = remote.names[r2]
    bueno = be.objs[(rid, name)]
    be.objs[(rid, name)] = bueno[:-1] + bytes([bueno[-1] ^ 1]) if dano == "byte" else bueno[: len(bueno) // 2]
    b = vincular_b(maquinas, tmp_path, rid)
    return b, rid, r2, name, bueno


@pytest.mark.parametrize("dano", ["byte", "trunca"])
def test_a3_revision_danada_va_a_cuarentena_con_fecha_y_motivo(tmp_path, cfg, be, maquinas, monkeypatch, dano):
    b, rid, r2, name, bueno = _dos_revisiones_y_la_ultima_danada(tmp_path, cfg, be, maquinas, dano)
    res = sync(b, cfg, be, "pull")
    assert res["codigo"] == 0 and "rechazada y apartada" in res["mensaje"], res
    assert "Uno" in leer(b, "memoria/notas/n.md"), "se baja la revision anterior, que si autentica"
    q = ns.load_state(b)[0]["cuarentena"]
    assert list(q) == [r2] and q[r2]["fecha"] and q[r2]["ts"] and "clave" in q[r2]["motivo"]
    res = sync(b, cfg, be, "pull")
    assert res["codigo"] == 0 and "rechazada" not in res["mensaje"], "antes de 24 h no se reintenta"
    be.objs[(rid, name)] = bueno
    monkeypatch.setattr(ns, "CUARENTENA_S", 0)
    res = sync(b, cfg, be, "pull")
    assert res["codigo"] == 0 and "sale de la cuarentena" in res["mensaje"], res
    assert "Dos" in leer(b, "memoria/notas/n.md") and not ns.load_state(b)[0]["cuarentena"]


def test_a3_liberar_cuarentena(tmp_path, cfg, be, maquinas):
    b, rid, r2, name, bueno = _dos_revisiones_y_la_ultima_danada(tmp_path, cfg, be, maquinas, "byte")
    sync(b, cfg, be, "pull")
    res = ns.liberar_cuarentena(b)
    assert res["accion"] == "liberado" and res["revisiones"] == [r2]
    assert not ns.load_state(b)[0]["cuarentena"]
    assert ns.liberar_cuarentena(b)["accion"] == "sin_cuarentena"
    be.objs[(rid, name)] = bueno
    res = sync(b, cfg, be, "pull")
    assert res["codigo"] == 0 and "Dos" in leer(b, "memoria/notas/n.md")


def test_cuarentena_en_formato_antiguo_se_reintenta(tmp_path, cfg, be, maquinas):
    maquinas.usar("A")
    a = crear_proyecto(tmp_path, "A")
    nota(a, "n.md", "Uno.", name="n")
    sync(a, cfg, be)
    rid = registro.remote_id_de(a)
    r1 = ns.read_remote(be, rid).leaves[0]
    estado = json.loads(ns.state_path(a).read_text(encoding="utf-8"))
    estado["cuarentena"] = [r1]
    ns.state_path(a).write_text(json.dumps(estado), encoding="utf-8")
    nota(a, "n.md", "Dos.", name="n")
    res = sync(a, cfg, be)
    assert res["accion"] == "subido" and not ns.load_state(a)[0]["cuarentena"]
    assert len(ns.read_remote(be, rid).leaves) == 1


# ---------------------------------------------------------------------
# Integridad de extremo a extremo: clave distinta y revision unica manipulada
# ---------------------------------------------------------------------
def _archivos(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*")
            if p.is_file() and ".mem" not in p.relative_to(root).parts}


def test_clave_distinta_es_error_de_integridad_sin_escrituras(tmp_path, cfg, be, maquinas):
    maquinas.usar("A")
    a = crear_proyecto(tmp_path, "A")
    nota(a, "n.md", "Dato de A.", name="n")
    sync(a, cfg, be)
    rid = registro.remote_id_de(a)
    b = vincular_b(maquinas, tmp_path, rid)
    otra = dict(cfg, key=nube.generate_key_b64())
    antes = _archivos(b)
    res = sync(b, otra, be, "pull")
    assert res["accion"] == "integridad" and res["codigo"] == ns.ERROR, res
    assert _archivos(b) == antes and not ns.load_state(b)[0].get("cuarentena")
    (b / "memoria" / "notas").mkdir()
    nota(b, "propia.md", "Nota propia de B.", name="propia")
    subidos = list(be.subidos)
    res = sync(b, otra, be)
    assert res["accion"] == "integridad" and be.subidos == subidos, "con otra clave no se publica nada"
    assert not ns.load_state(b)[0].get("cuarentena")
    res = sync(b, cfg, be, "pull")
    assert res["codigo"] == 0 and "Dato de A" in leer(b, "memoria/notas/n.md")
    assert "Nota propia" in leer(b, "memoria/notas/propia.md")


def test_unica_revision_manipulada_es_error_de_integridad(tmp_path, cfg, be, maquinas):
    maquinas.usar("A")
    a = crear_proyecto(tmp_path, "A")
    nota(a, "n.md", "Dato de A.", name="n")
    sync(a, cfg, be)
    rid = registro.remote_id_de(a)
    name = be.revs(rid)[0]
    blob = bytearray(be.objs[(rid, name)])
    blob[-20] ^= 1
    be.objs[(rid, name)] = bytes(blob)
    b = vincular_b(maquinas, tmp_path, rid)
    antes = _archivos(b)
    res = sync(b, cfg, be, "pull")
    assert res["accion"] == "integridad" and res["codigo"] == ns.ERROR
    assert _archivos(b) == antes


# ---------------------------------------------------------------------
# A4: candado de datos y union de .jsonl
# ---------------------------------------------------------------------
def test_a4_candado_de_datos_impide_aplicar_mientras_se_edita(tmp_path, cfg, be, maquinas, motor, monkeypatch):
    b = _dos_maquinas_con_cambio_remoto(tmp_path, cfg, be, maquinas)
    monkeypatch.setattr(ns, "DATOS_TIMEOUT", 0.1)
    with motor.lock_for(b, "datos"):
        res = sync(b, cfg, be, "pull")
    assert res["accion"] == "reintentar" and res["codigo"] == ns.PLAZO
    assert "X uno" in leer(b, "memoria/notas/x.md") and ns.pending_path(b).exists()
    assert not list((b / "memoria" / ".mem").glob("aplicando-*")) and not ns.journal_path(b).exists()
    assert sync(b, cfg, be, "pull")["codigo"] == 0 and "X dos" in leer(b, "memoria/notas/x.md")


def test_a4_union_jsonl_solo_parte_por_saltos_de_linea():
    con_separador = json.dumps({"id": "dec-aaaaaa", "decision": "uno dos\u0085tres"}, ensure_ascii=False)
    otra = json.dumps({"id": "dec-bbbbbb", "decision": "b"})
    out = ns.union_jsonl((con_separador + "\r\n").encode("utf-8"), (con_separador + "\n" + otra + "\n").encode("utf-8"))
    lineas = [l.rstrip("\r") for l in out.decode("utf-8").split("\n") if l]  # conserva el CRLF local
    assert lineas == [con_separador, otra]
    assert [json.loads(l)["id"] for l in lineas] == ["dec-aaaaaa", "dec-bbbbbb"]


def test_a4_mismo_id_con_dos_versiones_se_conserva_y_avisa(tmp_path, cfg, be, maquinas):
    loc = '{"id": "dec-aaaaaa", "title": "T", "status": "active"}'
    rem = '{"id": "dec-aaaaaa", "title": "T", "status": "overturned"}'
    avisos: list[str] = []
    out = ns.union_jsonl((loc + "\n").encode(), (rem + "\n").encode(), avisos, "memoria/decisiones.jsonl")
    assert out.decode().split("\n")[:2] == [loc, rem]
    assert avisos and "dec-aaaaaa" in avisos[0]
    maquinas.usar("A")
    a = crear_proyecto(tmp_path, "A")
    sync(a, cfg, be)
    rid = registro.remote_id_de(a)
    b = vincular_b(maquinas, tmp_path, rid)
    sync(b, cfg, be, "pull")
    maquinas.usar("A")
    (a / "memoria" / "decisiones.jsonl").write_text(rem + "\n", encoding="utf-8")
    sync(a, cfg, be)
    maquinas.usar("B")
    (b / "memoria" / "decisiones.jsonl").write_text(loc + "\n", encoding="utf-8")
    res = sync(b, cfg, be)
    assert res["codigo"] == 0 and "dec-aaaaaa" in res["mensaje"]
    assert leer(b, "memoria/decisiones.jsonl").split("\n")[:2] == [loc, rem]


# ---------------------------------------------------------------------
# A7: carpeta copiada con el remote_id de otra
# ---------------------------------------------------------------------
def test_a7_carpeta_copiada_no_sincroniza_con_el_id_de_la_original(tmp_path, cfg, be, maquinas):
    maquinas.usar("A")
    a = crear_proyecto(tmp_path, "A")
    nota(a, "n.md", "Original.", name="n")
    sync(a, cfg, be)
    rid = registro.remote_id_de(a)
    copia = tmp_path / "A-copia"
    shutil.copytree(a, copia)
    nota(copia, "n.md", "Cambio en la copia.", name="n")
    subidos = list(be.subidos)
    res = sync(copia, cfg, be)
    assert res["accion"] == "configuracion" and res["codigo"] == ns.CONFIG
    assert "--nuevo-id" in res["mensaje"] and be.subidos == subidos
    assert sync(a, cfg, be)["codigo"] == 0, "la original sigue sincronizando"
    registro.asignar_remote_id(copia, nuevo=True)
    assert registro.remote_id_de(copia) != rid
    assert sync(copia, cfg, be)["codigo"] == 0


# ---------------------------------------------------------------------
# Cortes de red a mitad: lo local no se rompe y la siguiente sincronizacion converge
# ---------------------------------------------------------------------
@pytest.mark.parametrize("tras_guardar", [False, True])
def test_cortes_a_mitad_no_rompen_lo_local_y_convergen(tmp_path, cfg, maquinas, tras_guardar):
    dec = "memoria/decisiones.jsonl"
    for n in range(1, 30):
        base = tmp_path / f"corte{n}"
        be = FakeBackend()
        maquinas.usar(f"A{n}")
        a = crear_proyecto(base, "A")
        nota(a, "x.md", "X uno.", name="x")
        nota(a, "y.md", "Y uno.", name="y")
        (a / dec).write_text('{"id": "dec-aaaaaa", "title": "A", "decision": "a"}\n', encoding="utf-8")
        sync(a, cfg, be)
        rid = registro.remote_id_de(a)
        b = vincular_b(maquinas, base, rid, f"B{n}")
        assert sync(b, cfg, be, "pull")["codigo"] == 0
        maquinas.usar(f"A{n}")
        nota(a, "x.md", "X dos de A.", name="x")
        sync(a, cfg, be)
        maquinas.usar(f"B{n}")
        nota(b, "y.md", "Y dos de B.", name="y")
        with open(b / dec, "a", encoding="utf-8", newline="\n") as fh:
            fh.write('{"id": "dec-bbbbbb", "title": "B", "decision": "b"}\n')
        be.llamadas, be.fallar_en, be.fallar_tras_guardar = 0, n, tras_guardar
        res = sync(b, cfg, be)
        cortado = be.llamadas >= n
        be.fallar_en = None
        assert "Y dos de B" in leer(b, "memoria/notas/y.md") and "dec-bbbbbb" in leer(b, dec), (n, res)
        assert not list((b / "memoria" / ".mem").glob("aplicando-*")) and not ns.journal_path(b).exists()
        if cortado:
            assert res["codigo"] == ns.SIN_RED, (n, res)
        res2 = sync(b, cfg, be)
        assert res2["codigo"] == 0, (n, res, res2)
        remote = ns.read_remote(be, rid)
        assert len(remote.leaves) == 1, (n, remote.revs)
        files, _ = ns.download(be, cfg, rid, remote, remote.leaves[0])
        assert b"X dos de A" in files["memoria/notas/x.md"] and b"Y dos de B" in files["memoria/notas/y.md"]
        lineas = [l for l in files[dec].decode("utf-8").split("\n") if l]
        assert len(lineas) == len(set(lineas)) == 2, (n, lineas)
        maquinas.usar(f"A{n}")
        assert sync(a, cfg, be, "pull")["codigo"] == 0
        assert "Y dos de B" in leer(a, "memoria/notas/y.md") and "dec-bbbbbb" in leer(a, dec)
        if not cortado:
            break
    else:
        pytest.fail("la sincronizacion nunca termino sin corte")


# ---------------------------------------------------------------------
# Archivos que existen pero no entran en el paquete
# ---------------------------------------------------------------------
def _dos_equipos_con(tmp_path, cfg, be, maquinas, rel_extra: str):
    maquinas.usar("A")
    a = crear_proyecto(tmp_path, "A")
    nota(a, "x.md", "Primera version.", name="x")
    (a / rel_extra).parent.mkdir(parents=True, exist_ok=True)
    (a / rel_extra).write_text("dato compartido\n", encoding="utf-8")
    assert sync(a, cfg, be)["codigo"] == 0
    rid = registro.remote_id_de(a)
    b = vincular_b(maquinas, tmp_path, rid)
    assert sync(b, cfg, be, "pull")["codigo"] == 0 and (b / rel_extra).exists()
    return a, b


def test_archivo_bloqueado_no_se_publica_como_borrado(tmp_path, cfg, be, maquinas, monkeypatch):
    rel = "memoria/notas/tabla.csv"
    a, b = _dos_equipos_con(tmp_path, cfg, be, maquinas, rel)
    maquinas.usar("A")
    nota(a, "x.md", "Segunda version.", name="x")
    bloqueado = (a / rel).resolve()
    original = Path.read_bytes

    def read_bytes(self):
        if Path(self).resolve() == bloqueado:
            raise PermissionError(13, "abierto en Excel")
        return original(self)

    monkeypatch.setattr(Path, "read_bytes", read_bytes)
    res = sync(a, cfg, be)
    monkeypatch.setattr(Path, "read_bytes", original)
    assert res["accion"] == "archivo_bloqueado" and "tabla.csv" in res["mensaje"]
    maquinas.usar("B")
    sync(b, cfg, be, "pull")
    assert (b / rel).exists(), "un archivo que no se pudo leer no puede llegar como borrado al otro equipo"
    maquinas.usar("A")
    assert sync(a, cfg, be)["codigo"] == 0, "al desbloquearse se sube con normalidad"


def test_archivo_que_crece_por_encima_del_limite_no_se_borra_en_el_otro_equipo(tmp_path, cfg, be, maquinas,
                                                                                motor, monkeypatch):
    rel = "memoria/notas/grande.txt"
    a, b = _dos_equipos_con(tmp_path, cfg, be, maquinas, rel)
    monkeypatch.setattr(motor, "MAX_DATA_FILE_BYTES", 200)
    maquinas.usar("A")
    (a / rel).write_text("y" * 500, encoding="utf-8")
    nota(a, "x.md", "Segunda version.", name="x")
    res = sync(a, cfg, be)
    assert res["accion"] == "archivo_grande" and res["codigo"] == ns.CONFIG and res["archivos"] == [rel]
    maquinas.usar("B")
    sync(b, cfg, be, "pull")
    assert leer(b, rel) == "dato compartido\n"
    # Un archivo grande que la nube nunca ha visto no bloquea nada.
    maquinas.usar("A")
    (a / rel).unlink()
    (a / "memoria" / "notas" / "solo-local.txt").write_text("z" * 500, encoding="utf-8")
    assert sync(a, cfg, be)["codigo"] == 0


def test_secreto_en_nota_utf16_retiene_la_subida(tmp_path, cfg, be, maquinas):
    maquinas.usar("A")
    a = crear_proyecto(tmp_path, "A")
    (a / "memoria" / "notas" / "ps.md").write_text("token: sk-ant-api03-" + "a" * 30 + "\n", encoding="utf-16")
    res = sync(a, cfg, be)
    assert res["accion"] == "retenido_secretos"
    assert not be.revs(registro.remote_id_de(a))


def test_equipo_nuevo_con_dos_ramas_en_la_nube_no_ve_conflictos_falsos(tmp_path, cfg, be, maquinas):
    """Un equipo recien vinculado no ha editado nada: unir dos ramas ajenas no puede darle conflictos."""
    maquinas.usar("A")
    a = crear_proyecto(tmp_path, "A")
    nota(a, "x.md", "X original.", name="x")
    nota(a, "y.md", "Y original.", name="y")
    sync(a, cfg, be)
    rid = registro.remote_id_de(a)
    b = vincular_b(maquinas, tmp_path, rid)
    sync(b, cfg, be, "pull")
    nota(b, "y.md", "Y cambiada en B.", name="y")

    def a_sube_justo_antes(rid_, name):
        maquinas.usar("A")
        nota(a, "x.md", "X cambiada en A.", name="x")
        assert sync(a, cfg, be)["accion"] == "subido"
        maquinas.usar("B")

    be.antes_de_subir = a_sube_justo_antes
    assert sync(b, cfg, be)["accion"] == "divergente"
    be.antes_de_subir = None
    c = vincular_b(maquinas, tmp_path, rid, "C")
    res = sync(c, cfg, be, "pull")
    assert res["codigo"] == 0 and not res.get("conflictos"), res
    assert "X cambiada en A" in leer(c, "memoria/notas/x.md") and "Y cambiada en B" in leer(c, "memoria/notas/y.md")
    assert sync(c, cfg, be)["codigo"] == 0, "y luego publica la union sin bloquearse"


def test_equipo_nuevo_con_dos_ramas_que_tocan_el_mismo_archivo_si_ve_el_conflicto(tmp_path, cfg, be, maquinas):
    maquinas.usar("A")
    a = crear_proyecto(tmp_path, "A")
    nota(a, "x.md", "X original.", name="x")
    sync(a, cfg, be)
    rid = registro.remote_id_de(a)
    b = vincular_b(maquinas, tmp_path, rid)
    sync(b, cfg, be, "pull")
    nota(b, "x.md", "X cambiada en B.", name="x")

    def a_sube_justo_antes(rid_, name):
        maquinas.usar("A")
        nota(a, "x.md", "X cambiada en A.", name="x")
        sync(a, cfg, be)
        maquinas.usar("B")

    be.antes_de_subir = a_sube_justo_antes
    assert sync(b, cfg, be)["accion"] == "divergente"
    be.antes_de_subir = None
    c = vincular_b(maquinas, tmp_path, rid, "C")
    res = sync(c, cfg, be, "pull")
    assert res["accion"] == "conflicto" and [i["archivo"] for i in res["conflictos"]] == ["memoria/notas/x.md"]


def test_rotacion_respeta_el_tope_de_archivos_del_servicio(tmp_path, cfg, be, maquinas, monkeypatch):
    """GitHub admite 1000 archivos por release: con muchas subidas en 30 dias, la retencion cede antes que
    la sincronizacion. Nunca se borran cabezas ni la revision recien subida."""
    monkeypatch.setattr(ns, "MAX_REVS", 2)
    monkeypatch.setattr(ns, "MAX_OBJETOS", 5)
    maquinas.usar("A")
    a = crear_proyecto(tmp_path, "A")
    for i in range(9):
        nota(a, "n.md", f"Version {i}.", name="n")
        assert sync(a, cfg, be)["codigo"] == 0
    rid = registro.remote_id_de(a)
    remote = ns.read_remote(be, rid)
    assert len(remote.revs) <= 5
    assert len(remote.leaves) == 1 and "Version 8" in leer(a, "memoria/notas/n.md")


def test_subida_retenida_no_se_olvida_al_bajar_y_se_avisa_al_arrancar(tmp_path, cfg, be, maquinas, capsys):
    """La subida corre en segundo plano sin pantalla: si se retiene, la bajada del arranque debe decirlo
    y no borrar el error guardado (antes, una bajada 'al dia' lo limpiaba y el proyecto dejaba de subir sin aviso)."""
    maquinas.usar("A")
    a = crear_proyecto(tmp_path, "A")
    nota(a, "x.md", "Uno.", name="x")
    assert sync(a, cfg, be)["codigo"] == 0
    nota(a, "x.md", "token: sk-ant-api03-" + "a" * 30, name="x")
    assert sync(a, cfg, be)["accion"] == "retenido_secretos"
    res = sync(a, cfg, be, "pull")
    assert res["accion"] == "pendiente_subida"
    assert any("retuvo" in x for x in res.get("avisos", [])), res
    assert ns.load_state(a)[0]["ultimo_error"]["accion"] == "retenido_secretos", "el error no se borra"
    import importlib.util
    spec = importlib.util.spec_from_file_location("certeza_cli_r8", registro.RAIZ / "certeza.py")
    cli = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli)
    cli._imprimir_res(res, silencioso=True)
    assert "retuvo" in capsys.readouterr().out, "el arranque de sesion lo muestra aunque vaya en modo silencioso"


# ---------------------------------------------------------------------
# Ronda 9 del bucle: caminos que tocan datos y no tenian prueba
# ---------------------------------------------------------------------
def test_resolver_con_remoto_sustituye_lo_local_y_lo_guarda_en_respaldos(tmp_path, cfg, be, maquinas):
    maquinas.usar("A")
    a = crear_proyecto(tmp_path, "A")
    (a / "memoria" / "estado.md").write_text("# Estado\n- version de A\n", encoding="utf-8")
    sync(a, cfg, be)
    rid = registro.remote_id_de(a)
    maquinas.usar("B")
    b = crear_proyecto(tmp_path, "B")
    registro.asignar_remote_id(b, preferido=rid)
    (b / "memoria" / "estado.md").write_text("# Estado\n- version de B\n", encoding="utf-8")
    assert sync(b, cfg, be)["accion"] == "conflicto"
    res = ns.resolve(b, "remoto", cfg=cfg, backend=be)
    assert res["codigo"] == 0 and res["accion"] == "resuelto", res
    assert "version de A" in leer(b, "memoria/estado.md")
    guardadas = [p for p in (b / "memoria" / ".mem" / "respaldos").rglob("estado.md")
                 if "version de B" in p.read_text(encoding="utf-8")]
    assert guardadas, "la version local sustituida queda en respaldos"
    assert len(ns.read_remote(be, rid).leaves) == 1


def test_diario_con_rutas_manipuladas_no_borra_nada_al_recuperar(tmp_path, maquinas):
    maquinas.usar("A")
    a = crear_proyecto(tmp_path, "A")
    (a / "AGENTS.md").write_text("reglas", encoding="utf-8")
    fuera = tmp_path / "fuera.md"
    fuera.write_text("ajeno", encoding="utf-8")
    for targets in (["AGENTS.md"], ["../fuera.md"], ["memoria/mem.py"], ["memoria/.mem/x.md"]):
        ns.journal_path(a).parent.mkdir(parents=True, exist_ok=True)
        ns.journal_path(a).write_text(json.dumps({"op": "x", "fase": "colocando", "work": "aplicando-20261208-120000-abcdef",
                                                  "targets": targets, "existian": [], "escribe": targets}),
                                      encoding="utf-8")
        assert "no valido" in ns.recover(a)
    assert (a / "AGENTS.md").exists() and fuera.exists() and (a / "memoria" / "estado.md").exists()


def test_config_de_la_nube_no_amplia_carpetas_ni_repo_de_un_proyecto_establecido():
    local = json.dumps({"code_repo": "", "tipo": "general"}).encode()
    remota = json.dumps({"code_repo": "", "tipo": "general", "extra_dirs": ["fuera"], "boot_hard_cap_kb": 12}).encode()
    merged, choque = ns.merge_config(local, remota)
    cfg = json.loads(merged)
    assert "extra_dirs" not in cfg and cfg["boot_hard_cap_kb"] == 12 and choque
    # Una carpeta recien vinculada (solo remote_id) si adopta la config de la nube.
    merged, choque = ns.merge_config(json.dumps({"remote_id": "a-123456"}).encode(), remota)
    assert json.loads(merged)["extra_dirs"] == ["fuera"] and not choque


@pytest.mark.parametrize("local,remoto,esperado", [
    ("editado", None, "se conserva"),  # editado aqui y borrado alli
    (None, "editado", "se restaura"),  # borrado aqui y editado alli
    (None, "base", "sigue borrado"),  # borrado aqui y sin cambios alli
    ("base", None, "se borra"),  # sin cambios aqui y borrado alli
])
def test_matriz_borrado_y_edicion(local, remoto, esperado):
    rel = "memoria/notas/n.md"
    datos = {"base": b"base", "editado": b"editado"}
    sha = {k: paquete.manifest_of({rel: v})[rel] for k, v in datos.items()}
    lf = {rel: datos[local]} if local else {}
    rf = {rel: datos[remoto]} if remoto else {}
    w, d, c = ns.plan_merge(lf, {rel: sha[local]} if local else {}, rf, {rel: sha[remoto]} if remoto else {},
                            {rel: sha["base"]})
    assert not c
    resultado = {"se conserva": (w, d) == ({}, []), "se restaura": w == {rel: b"editado"} and not d,
                 "sigue borrado": (w, d) == ({}, []), "se borra": d == [rel] and not w}
    assert resultado[esperado]


def test_archivo_bloqueado_no_impide_recibir_lo_demas(tmp_path, cfg, be, maquinas, monkeypatch):
    """Bajar nunca publica: un .csv abierto en Excel no puede dejar al equipo con memoria desfasada."""
    rel = "memoria/notas/tabla.csv"
    a, b = _dos_equipos_con(tmp_path, cfg, be, maquinas, rel)
    maquinas.usar("A")
    nota(a, "x.md", "Cambio hecho en A.", name="x")
    assert sync(a, cfg, be)["codigo"] == 0
    maquinas.usar("B")
    bloqueado = (b / rel).resolve()
    original = Path.read_bytes

    def read_bytes(self):
        if Path(self).resolve() == bloqueado:
            raise PermissionError(13, "abierto en Excel")
        return original(self)

    monkeypatch.setattr(Path, "read_bytes", read_bytes)
    res = sync(b, cfg, be, "pull")
    monkeypatch.setattr(Path, "read_bytes", original)
    assert res["codigo"] == 0, res
    assert "Cambio hecho en A" in leer(b, "memoria/notas/x.md")
    assert leer(b, rel) == "dato compartido\n"
    assert sync(b, cfg, be)["codigo"] == 0
    maquinas.usar("A")
    sync(a, cfg, be, "pull")
    assert leer(a, rel) == "dato compartido\n", "nadie lo da por borrado"


def test_archivo_grande_no_impide_recibir_lo_demas(tmp_path, cfg, be, maquinas, motor, monkeypatch):
    """Solo la subida corre riesgo con un archivo grande que la nube conoce: la bajada recibe el resto."""
    rel = "memoria/notas/grande.txt"
    a, b = _dos_equipos_con(tmp_path, cfg, be, maquinas, rel)
    maquinas.usar("A")
    nota(a, "x.md", "Cambio hecho en A.", name="x")
    assert sync(a, cfg, be)["codigo"] == 0
    monkeypatch.setattr(motor, "MAX_DATA_FILE_BYTES", 200)
    maquinas.usar("B")
    (b / rel).write_text("y" * 500, encoding="utf-8")
    res = sync(b, cfg, be, "pull")
    assert res["codigo"] == 0, res
    assert "Cambio hecho en A" in leer(b, "memoria/notas/x.md") and leer(b, rel) == "y" * 500
    assert sync(b, cfg, be)["accion"] == "archivo_grande", "la subida sigue retenida"


def test_archivo_grande_que_solo_conoce_una_rama_nueva_no_se_publica_como_borrado(tmp_path, cfg, be, maquinas,
                                                                                   motor, monkeypatch):
    maquinas.usar("A")
    a = crear_proyecto(tmp_path, "A")
    nota(a, "x.md", "Uno.", name="x")
    assert sync(a, cfg, be)["codigo"] == 0
    rid = registro.remote_id_de(a)
    b = vincular_b(maquinas, tmp_path, rid)
    assert sync(b, cfg, be, "pull")["codigo"] == 0
    maquinas.usar("A")
    (a / "memoria" / "notas" / "g.txt").write_text("version corta\n", encoding="utf-8")
    assert sync(a, cfg, be)["codigo"] == 0
    monkeypatch.setattr(motor, "MAX_DATA_FILE_BYTES", 200)
    maquinas.usar("B")
    (b / "memoria" / "notas" / "g.txt").write_text("z" * 500, encoding="utf-8")
    nota(b, "x.md", "Dos.", name="x")
    assert sync(b, cfg, be)["accion"] == "archivo_grande"
    monkeypatch.setattr(motor, "MAX_DATA_FILE_BYTES", 5 * 1024 * 1024)
    maquinas.usar("A")
    sync(a, cfg, be, "pull")
    assert leer(a, "memoria/notas/g.txt") == "version corta\n"


# ---------------------------------------------------------------------
# Ronda 16 del bucle: casos borde de archivos apartados (bloqueados o grandes)
# ---------------------------------------------------------------------
def _bloquear(monkeypatch, ruta: Path):
    original = Path.read_bytes
    bloqueado = ruta.resolve()

    def read_bytes(self):
        if Path(self).resolve() == bloqueado:
            raise PermissionError(13, "abierto en Excel")
        return original(self)

    monkeypatch.setattr(Path, "read_bytes", read_bytes)
    return lambda: monkeypatch.setattr(Path, "read_bytes", original)


def test_borrado_remoto_de_un_archivo_bloqueado_no_resucita(tmp_path, cfg, be, maquinas, monkeypatch):
    rel = "memoria/notas/tabla.csv"
    a, b = _dos_equipos_con(tmp_path, cfg, be, maquinas, rel)
    maquinas.usar("A")
    (a / rel).unlink()
    assert sync(a, cfg, be)["codigo"] == 0
    maquinas.usar("B")
    soltar = _bloquear(monkeypatch, b / rel)
    res = sync(b, cfg, be, "pull")
    soltar()
    assert res["accion"] == "archivo_bloqueado" and "tabla.csv" in res["mensaje"], res
    assert sync(b, cfg, be)["codigo"] == 0
    assert not (b / rel).exists(), "al desbloquearse se aplica el borrado remoto"
    maquinas.usar("A")
    sync(a, cfg, be, "pull")
    assert not (a / rel).exists(), "el archivo borrado no vuelve"


def test_cambio_remoto_de_un_archivo_grande_no_se_pierde(tmp_path, cfg, be, maquinas, motor, monkeypatch):
    rel = "memoria/notas/grande.txt"
    a, b = _dos_equipos_con(tmp_path, cfg, be, maquinas, rel)
    maquinas.usar("A")
    (a / rel).write_text("cambio remoto importante\n", encoding="utf-8")
    assert sync(a, cfg, be)["codigo"] == 0
    monkeypatch.setattr(motor, "MAX_DATA_FILE_BYTES", 200)
    maquinas.usar("B")
    (b / rel).write_text("y" * 500, encoding="utf-8")
    res = sync(b, cfg, be, "pull")
    assert res["accion"] == "archivo_grande", res
    monkeypatch.setattr(motor, "MAX_DATA_FILE_BYTES", 5 * 1024 * 1024)
    (b / rel).write_text("version corta de B\n", encoding="utf-8")
    res = sync(b, cfg, be)
    assert res["accion"] == "conflicto", "dos cambios al mismo archivo: conflicto, no se pisa el remoto"


def test_archivo_grande_con_nombre_de_uno_borrado_hace_tiempo_no_se_retiene(tmp_path, cfg, be, maquinas, motor,
                                                                            monkeypatch):
    rel = "memoria/notas/g.txt"
    a, _ = _dos_equipos_con(tmp_path, cfg, be, maquinas, rel)
    maquinas.usar("A")
    (a / rel).unlink()
    assert sync(a, cfg, be)["codigo"] == 0
    nota(a, "x.md", "Otro cambio.", name="x")
    assert sync(a, cfg, be)["codigo"] == 0
    monkeypatch.setattr(motor, "MAX_DATA_FILE_BYTES", 200)
    (a / rel).write_text("z" * 500, encoding="utf-8")
    nota(a, "x.md", "Tercer cambio.", name="x")
    assert sync(a, cfg, be)["codigo"] == 0, "la nube ya no tiene ese archivo: no hay nada que proteger"


# ---------------------------------------------------------------------
# Ronda 19 del bucle: hallazgos de la revision independiente de la nube
# ---------------------------------------------------------------------
def _dos_ramas_con_base_comun(tmp_path, cfg, be, maquinas, rama_b, rama_a, inicial):
    """A sube `inicial`; B baja y aplica `rama_b`; mientras B sube, A aplica `rama_a` y sube. Deja dos cabezas
    hijas de la misma revision. Cada rama es una funcion(carpeta)."""
    maquinas.usar("A")
    a = crear_proyecto(tmp_path, "A")
    inicial(a)
    assert sync(a, cfg, be)["codigo"] == 0
    rid = registro.remote_id_de(a)
    b = vincular_b(maquinas, tmp_path, rid)
    assert sync(b, cfg, be, "pull")["codigo"] == 0
    rama_b(b)

    def a_sube_justo_antes(rid_, name):
        maquinas.usar("A")
        rama_a(a)
        assert sync(a, cfg, be)["codigo"] == 0
        maquinas.usar("B")

    be.antes_de_subir = a_sube_justo_antes
    assert sync(b, cfg, be)["accion"] == "divergente"
    be.antes_de_subir = None
    assert len(ns.read_remote(be, rid).leaves) == 2
    return a, b, rid


def _escribir(carpeta, rel, texto):
    (carpeta / rel).parent.mkdir(parents=True, exist_ok=True)
    (carpeta / rel).write_text(texto, encoding="utf-8")


def test_equipo_nuevo_con_copia_igual_al_antecesor_no_ve_conflictos(tmp_path, cfg, be, maquinas):
    x, y = "memoria/notas/x.txt", "memoria/notas/y.txt"
    a, b, rid = _dos_ramas_con_base_comun(
        tmp_path, cfg, be, maquinas,
        rama_b=lambda c: _escribir(c, y, "y de B\n"), rama_a=lambda c: _escribir(c, x, "x de A\n"),
        inicial=lambda c: (_escribir(c, x, "x0\n"), _escribir(c, y, "y0\n")))
    c = vincular_b(maquinas, tmp_path, rid, "C")
    _escribir(c, x, "x0\n")
    _escribir(c, y, "y0\n")
    res = sync(c, cfg, be, "pull")
    assert res["codigo"] == 0 and not res.get("conflictos"), res
    assert leer(c, x) == "x de A\n" and leer(c, y) == "y de B\n"


def test_equipo_nuevo_con_copia_distinta_del_antecesor_si_ve_conflicto(tmp_path, cfg, be, maquinas):
    """Sin estado propio, una copia local que no coincide con nada de la nube no se da por buena ni se pisa."""
    x, y = "memoria/notas/x.txt", "memoria/notas/y.txt"
    a, b, rid = _dos_ramas_con_base_comun(
        tmp_path, cfg, be, maquinas,
        rama_b=lambda c: _escribir(c, y, "y de B\n"), rama_a=lambda c: _escribir(c, x, "x de A\n"),
        inicial=lambda c: (_escribir(c, x, "x0\n"), _escribir(c, y, "y0\n")))
    c = vincular_b(maquinas, tmp_path, rid, "C")
    _escribir(c, x, "copia vieja de x\n")
    res = sync(c, cfg, be, "pull")
    # Cada rama guarda su version remota de x para que se pueda elegir; y no entra en conflicto.
    assert res["accion"] == "conflicto" and {i["archivo"] for i in res["conflictos"]} == {x}
    assert leer(c, x) == "copia vieja de x\n"


def test_equipo_nuevo_recibe_un_borrado_de_cualquiera_de_las_ramas(tmp_path, cfg, be, maquinas):
    f, g = "memoria/notas/f.txt", "memoria/notas/g.txt"
    for borra_a in (True, False):
        sub = tmp_path / ("a" if borra_a else "b")
        sub.mkdir()
        be2 = FakeBackend()
        rama_borra = lambda c: (c / f).unlink()
        rama_cambia = lambda c: _escribir(c, g, "g nuevo\n")
        a, b, rid = _dos_ramas_con_base_comun(
            sub, cfg, be2, maquinas,
            rama_b=rama_cambia if borra_a else rama_borra, rama_a=rama_borra if borra_a else rama_cambia,
            inicial=lambda c: (_escribir(c, f, "f0\n"), _escribir(c, g, "g0\n")))
        c = vincular_b(maquinas, sub, rid, "C")
        _escribir(c, f, "f0\n")
        res = sync(c, cfg, be2, "pull")
        assert res["codigo"] == 0, res
        assert not (c / f).exists(), "el borrado remoto llega sea cual sea el orden de las cabezas"
        assert leer(c, g) == "g nuevo\n"


def test_base_comun_no_depende_del_reloj_de_cada_equipo(tmp_path, cfg, be, maquinas, monkeypatch):
    """B con el reloj 30 min atrasado: su revision sale con sello menor que su padre."""
    import time as time_mod

    real = time_mod.time
    f, g = "memoria/notas/f.txt", "memoria/notas/g.txt"
    maquinas.usar("A")
    a = crear_proyecto(tmp_path, "A")
    _escribir(a, f, "f0\n")
    _escribir(a, g, "g0\n")
    assert sync(a, cfg, be)["codigo"] == 0
    rid = registro.remote_id_de(a)
    b = vincular_b(maquinas, tmp_path, rid)
    monkeypatch.setattr(time_mod, "time", lambda: real() - 1800)
    assert sync(b, cfg, be, "pull")["codigo"] == 0
    _escribir(b, f, "x1\n")
    assert sync(b, cfg, be)["codigo"] == 0  # X, hijo de R pero con sello anterior
    _escribir(b, g, "g de B\n")

    def a_sube_justo_antes(rid_, name):
        monkeypatch.setattr(time_mod, "time", real)
        maquinas.usar("A")
        assert sync(a, cfg, be, "pull")["codigo"] == 0
        (a / f).unlink()
        assert sync(a, cfg, be)["codigo"] == 0
        maquinas.usar("B")
        monkeypatch.setattr(time_mod, "time", lambda: real() - 1800)

    be.antes_de_subir = a_sube_justo_antes
    assert sync(b, cfg, be)["accion"] == "divergente"
    be.antes_de_subir = None
    monkeypatch.setattr(time_mod, "time", real)
    c = vincular_b(maquinas, tmp_path, rid, "C")
    _escribir(c, f, "x1\n")
    res = sync(c, cfg, be, "pull")
    assert res["codigo"] == 0, res
    assert not (c / f).exists() and leer(c, g) == "g de B\n"


def test_bajada_que_fusiona_no_olvida_una_subida_retenida(tmp_path, cfg, be, maquinas):
    maquinas.usar("A")
    a = crear_proyecto(tmp_path, "A")
    nota(a, "x.md", "Uno.", name="x")
    assert sync(a, cfg, be)["codigo"] == 0
    rid = registro.remote_id_de(a)
    b = vincular_b(maquinas, tmp_path, rid)
    assert sync(b, cfg, be, "pull")["codigo"] == 0
    maquinas.usar("A")
    nota(a, "x.md", "token: sk-ant-api03-" + "a" * 30, name="x")
    assert sync(a, cfg, be)["accion"] == "retenido_secretos"
    maquinas.usar("B")
    nota(b, "y.md", "De B.", name="y")
    assert sync(b, cfg, be)["codigo"] == 0
    maquinas.usar("A")
    res = sync(a, cfg, be, "pull")
    assert res["codigo"] == 0 and any("retuvo" in x for x in res.get("avisos", [])), res
    assert ns.load_state(a)[0]["ultimo_error"]["accion"] == "retenido_secretos"


def test_bajada_no_quita_la_marca_si_queda_un_archivo_bloqueado_sin_subir(tmp_path, cfg, be, maquinas, monkeypatch):
    maquinas.usar("A")
    a = crear_proyecto(tmp_path, "A")
    nota(a, "x.md", "Uno.", name="x")
    assert sync(a, cfg, be)["codigo"] == 0
    rel = "memoria/notas/tabla.csv"
    _escribir(a, rel, "nueva\n")
    soltar = _bloquear(monkeypatch, a / rel)
    assert sync(a, cfg, be)["codigo"] != 0
    res = sync(a, cfg, be, "pull")
    soltar()
    assert ns.pending_path(a).exists(), res
    assert sync(a, cfg, be)["codigo"] == 0
    assert "memoria/notas/tabla.csv" in ns.download(be, cfg, registro.remote_id_de(a),
                                                     ns.read_remote(be, registro.remote_id_de(a)),
                                                     ns.read_remote(be, registro.remote_id_de(a)).leaves[0])[0]


def test_subcarpeta_que_no_se_puede_listar_no_se_publica_como_borrada(tmp_path, cfg, be, maquinas, motor,
                                                                      monkeypatch):
    rel = "memoria/notas/sub/a.md"
    a, b = _dos_equipos_con(tmp_path, cfg, be, maquinas, rel)
    maquinas.usar("A")
    nota(a, "x.md", "Cambio.", name="x")
    real_walk = motor.os.walk

    def walk(top, *args, **kw):
        for dirpath, dirnames, filenames in real_walk(top, *args, **kw):
            if "sub" in dirnames:
                dirnames.remove("sub")
                if kw.get("onerror"):
                    kw["onerror"](PermissionError(13, "acceso denegado", str(Path(dirpath) / "sub")))
            yield dirpath, dirnames, filenames

    monkeypatch.setattr(motor.os, "walk", walk)
    res = sync(a, cfg, be)
    monkeypatch.setattr(motor.os, "walk", real_walk)
    assert res["codigo"] != 0, res
    maquinas.usar("B")
    sync(b, cfg, be, "pull")
    assert (b / rel).exists()
