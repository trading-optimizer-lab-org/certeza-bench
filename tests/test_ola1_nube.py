"""Ola 1 (2026-12-10): fusion a 3 bandas de .jsonl con borrados, sin reescribir CRLF/BOM, y recover() dentro
del bloque que registra ultimo_error."""
from __future__ import annotations

import json

import pytest

import nube
import registro
from conftest import crear_proyecto
from fakes import FakeBackend
from nube import sincro as ns

L1 = json.dumps({"id": "dec-111111", "decision": "uno"})
L2 = json.dumps({"id": "dec-222222", "decision": "dos"})
L3 = json.dumps({"id": "dec-333333", "decision": "tres"})
L4 = json.dumps({"id": "dec-444444", "decision": "cuatro"})


def _b(*lineas: str, eol: str = "\n", bom: bool = False) -> bytes:
    return (b"\xef\xbb\xbf" if bom else b"") + "".join(l + eol for l in lineas).encode("utf-8")


def test_union_con_base_respeta_borrados_de_los_dos_lados():
    base = _b(L1, L2)
    local = _b(L2, L3)  # aqui se borro L1 y se anadio L3
    remota = _b(L1, L4)  # alli se borro L2 y se anadio L4
    out = ns.union_jsonl(local, remota, base=base).decode("utf-8").split("\n")
    assert [l for l in out if l] == [L3, L4]


def test_union_sin_base_sigue_uniendo_como_antes():
    out = ns.union_jsonl(_b(L2, L3), _b(L1, L4)).decode("utf-8").split("\n")
    assert [l for l in out if l] == [L2, L3, L1, L4]


def test_union_sin_cambios_devuelve_los_bytes_locales_tal_cual():
    local = _b(L1, L2, eol="\r\n", bom=True)
    assert ns.union_jsonl(local, _b(L1)) is local
    assert ns.union_jsonl(local, _b(L1), base=_b(L1)) is local


def test_union_con_cambios_conserva_crlf_y_bom():
    out = ns.union_jsonl(_b(L1, eol="\r\n", bom=True), _b(L1, L2))
    assert out == _b(L1, L2, eol="\r\n", bom=True)


def test_plan_merge_usa_la_base_solo_si_su_huella_coincide():
    rel = "memoria/decisiones.jsonl"
    base, local, remota = _b(L1, L2), _b(L2, L3), _b(L1, L4)
    man = ns.paquete.manifest_of
    w, _, _ = ns.plan_merge({rel: local}, man({rel: local}), {rel: remota}, man({rel: remota}), man({rel: base}),
                            base_files=lambda: {rel: base})
    assert [l for l in w[rel].decode().split("\n") if l] == [L3, L4]
    otra = _b(L2)  # base que no casa con la huella del manifiesto: se ignora y se une como siempre
    w, _, _ = ns.plan_merge({rel: local}, man({rel: local}), {rel: remota}, man({rel: remota}), man({rel: base}),
                            base_files=lambda: {rel: otra})
    assert [l for l in w[rel].decode().split("\n") if l] == [L2, L3, L1, L4]


@pytest.fixture
def cfg():
    return {"backend": "github", "repo": "u/vault", "token": "t", "key": nube.generate_key_b64()}


def test_borrado_de_una_decision_no_resucita_al_fusionar(tmp_path, cfg, monkeypatch):
    be = FakeBackend()
    rel = "memoria/decisiones.jsonl"
    monkeypatch.setenv("CERTEZA_PROYECTOS", str(tmp_path / "registro-A.json"))
    a = crear_proyecto(tmp_path, "A")
    (a / rel).write_bytes(_b(L1, L2))
    assert ns.sync(a, "push", cfg=cfg, backend=be)["codigo"] == 0
    rid = registro.remote_id_de(a)
    monkeypatch.setenv("CERTEZA_PROYECTOS", str(tmp_path / "registro-B.json"))
    b = tmp_path / "B"
    (b / "memoria").mkdir(parents=True)
    registro.asignar_remote_id(b, preferido=rid)
    assert ns.sync(b, "pull", cfg=cfg, backend=be)["codigo"] == 0
    monkeypatch.setenv("CERTEZA_PROYECTOS", str(tmp_path / "registro-A.json"))
    (a / rel).write_bytes(_b(L2, L3))  # A borra L1 y anade L3
    assert ns.sync(a, "push", cfg=cfg, backend=be)["codigo"] == 0
    monkeypatch.setenv("CERTEZA_PROYECTOS", str(tmp_path / "registro-B.json"))
    (b / rel).write_bytes(_b(L1, L2, L4))  # B, sin saberlo, anade L4
    assert ns.sync(b, "push", cfg=cfg, backend=be)["codigo"] == 0
    lineas = [l for l in (b / rel).read_text(encoding="utf-8").split("\n") if l]
    assert L1 not in lineas and set(lineas) == {L2, L3, L4}


def test_fallo_al_deshacer_queda_registrado_como_error(tmp_path, cfg, monkeypatch):
    be = FakeBackend()
    monkeypatch.setenv("CERTEZA_PROYECTOS", str(tmp_path / "registro-A.json"))
    a = crear_proyecto(tmp_path, "A")
    assert ns.sync(a, "push", cfg=cfg, backend=be)["codigo"] == 0

    def bloqueado(root):
        raise PermissionError("archivo bloqueado por otro programa")

    monkeypatch.setattr(ns, "recover", bloqueado)
    res = ns.sync(a, "push", cfg=cfg, backend=be)
    assert res["accion"] == "error_local" and res["codigo"] == ns.ERROR
    assert ns.load_state(a)[0]["ultimo_error"]["accion"] == "error_local"
