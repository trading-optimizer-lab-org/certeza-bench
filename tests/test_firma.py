"""`certeza firma`: firma SSH de decisiones (ssh-keygen -Y), integridad byte a byte y degradacion limpia."""
from __future__ import annotations

import ast
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import certeza
from comandos import firma

RAIZ = Path(__file__).resolve().parents[1]
SSH_KEYGEN = shutil.which("ssh-keygen")
con_ssh = pytest.mark.skipif(SSH_KEYGEN is None, reason="ssh-keygen no esta instalado")


@pytest.fixture
def proyecto(tmp_path):
    root = tmp_path / "proyecto"
    (root / "memoria").mkdir(parents=True)
    m = certeza.motor()
    a = m.add_decision(root, "Nucleo sin red", "PROHIBIDO: requests", why="Funciona sin conexion",
                       paths=["motor/"], reindex=False, git=False)
    b = m.add_decision(root, "Subprocesos sin shell", "PROHIBIDO: `shell=True`", why="Inyeccion",
                       reindex=False, git=False)
    return root, a["id"], b["id"]


def _clave(tmp_path, nombre="clave") -> Path:
    ruta = tmp_path / nombre
    r = subprocess.run([SSH_KEYGEN, "-q", "-t", "ed25519", "-N", "", "-C", nombre, "-f", str(ruta)],
                       capture_output=True, text=True, shell=False)
    assert r.returncode == 0, r.stderr
    return ruta


def _cli(monkeypatch, capsys, *argv) -> tuple[int, str]:
    monkeypatch.setattr(sys, "argv", ["certeza", *argv])
    with pytest.raises(SystemExit) as exc:
        certeza.main()
    return exc.value.code, capsys.readouterr().out


def _firmas(root: Path) -> list[str]:
    return (root / "memoria" / "firmas.jsonl").read_text(encoding="utf-8").splitlines()


def _escribir_firmas(root: Path, lineas: list[str]) -> None:
    (root / "memoria" / "firmas.jsonl").write_text("\n".join(lineas) + "\n", encoding="utf-8")


def _otro_caracter(c: str) -> str:
    return "B" if c == "A" else "A"


@con_ssh
def test_firma_y_verifica_una_decision_real(proyecto, tmp_path, monkeypatch, capsys):
    root, dec_a, dec_b = proyecto
    clave = _clave(tmp_path)
    codigo, salida = _cli(monkeypatch, capsys, "firma", "firmar", dec_a, "--clave", str(clave),
                          "--firmante", "ana@example.com", "--carpeta", str(root))
    assert codigo == 0, salida
    assert f"[OK] Decision {dec_a} firmada por ana@example.com" in salida
    reg = json.loads(_firmas(root)[0])
    assert reg["namespace"] == "certeza-decision" and reg["decision"] == dec_a and reg["version"] == 1
    assert reg["clave"].startswith("ssh-ed25519 ") and reg["huella"].startswith("SHA256:")
    assert reg["firma"].startswith("-----BEGIN SSH SIGNATURE-----")
    raw = {r["id"]: r for r in certeza.motor().read_decisions_raw(root)[0]}
    assert reg["sha256"] == firma.huella_decision(raw[dec_a])

    codigo, salida = _cli(monkeypatch, capsys, "firma", "verificar", dec_a, "--carpeta", str(root))
    assert codigo == 4 and "firma valida de ana@example.com" in salida, salida  # integra, sin lista: 4
    codigo, salida = _cli(monkeypatch, capsys, "firma", "verificar", "--todas", "--carpeta", str(root), "--json")
    res = json.loads(salida)
    assert codigo == 4 and res["ok"] is True and res["autorizada"] is False and [r["estado"] for r in res["resultados"]] == ["valida"]
    # La otra decision no esta firmada.
    codigo, salida = _cli(monkeypatch, capsys, "firma", "verificar", dec_b, "--carpeta", str(root))
    assert codigo == 1 and "no tiene ninguna firma" in salida


@con_ssh
def test_un_byte_cambiado_en_la_decision_hace_fallar_la_verificacion(proyecto, tmp_path):
    root, dec_a, _ = proyecto
    m = certeza.motor()
    assert firma.firmar(m, root, dec_a, str(_clave(tmp_path)), "ana")["codigo"] == 0
    ruta = root / "memoria" / "decisiones.jsonl"
    original = ruta.read_bytes()
    pos = original.index(b"Nucleo sin red") + 1  # una letra del titulo
    alterado = original[:pos] + b"U" + original[pos + 1:]
    assert len(alterado) == len(original) and alterado != original
    ruta.write_bytes(alterado)
    res = firma.verificar(m, root, dec_a)
    assert res["codigo"] == 1 and res["resultados"][0]["estado"] == "alterada"
    ruta.write_bytes(original)
    assert firma.verificar(m, root, dec_a)["codigo"] == 4


@con_ssh
def test_un_byte_cambiado_en_la_firma_hace_fallar_la_verificacion(proyecto, tmp_path):
    root, dec_a, _ = proyecto
    m = certeza.motor()
    assert firma.firmar(m, root, dec_a, str(_clave(tmp_path)), "ana")["codigo"] == 0
    linea = _firmas(root)[0]
    reg = json.loads(linea)
    armada = reg["firma"]
    lineas_b64 = armada.split("\n")[1:-1]
    fin_b64 = armada.index(lineas_b64[-1]) + len(lineas_b64[-1].rstrip("=")) - 1  # ultimo caracter con datos
    posiciones = [0, 12, len(armada) // 2, fin_b64, len(armada) - 1]
    for pos in posiciones:
        mal = armada[:pos] + _otro_caracter(armada[pos]) + armada[pos + 1:]
        _escribir_firmas(root, [json.dumps({**reg, "firma": mal}, ensure_ascii=False)])
        res = firma.verificar(m, root, dec_a)
        assert res["codigo"] == 1 and res["resultados"][0]["estado"] == "firma_invalida", pos
    for campo in ("sha256", "firmante", "fecha", "clave", "huella", "decision"):
        valor = reg[campo]
        pos = len(valor) - 2
        mal = valor[:pos] + ("1" if valor[pos] != "1" else "2") + valor[pos + 1:]
        _escribir_firmas(root, [json.dumps({**reg, campo: mal}, ensure_ascii=False)])
        assert firma.verificar(m, root, None)["codigo"] == 1, campo
    _escribir_firmas(root, [linea[:-1]])  # JSON roto
    assert firma.verificar(m, root, None)["resultados"][0]["estado"] == "corrupta"
    _escribir_firmas(root, [linea])
    assert firma.verificar(m, root, None)["codigo"] == 4


@con_ssh
def test_lista_de_firmantes_de_confianza(proyecto, tmp_path):
    root, dec_a, _ = proyecto
    m = certeza.motor()
    buena, otra = _clave(tmp_path, "buena"), _clave(tmp_path, "otra")
    assert firma.firmar(m, root, dec_a, str(buena), "ana")["codigo"] == 0
    publica = lambda p: Path(str(p) + ".pub").read_text(encoding="utf-8").split()[:2]  # noqa: E731
    lista = tmp_path / "allowed_signers"
    lista.write_text(f'ana namespaces="certeza-decision" {" ".join(publica(otra))}\n', encoding="utf-8")
    res = firma.verificar(m, root, dec_a, str(lista))
    assert res["codigo"] == 1 and res["resultados"][0]["estado"] == "firma_invalida"
    lista.write_text(f'ana namespaces="certeza-decision" {" ".join(publica(buena))}\n', encoding="utf-8")
    res = firma.verificar(m, root, dec_a, str(lista))
    assert res["codigo"] == 0 and res["autorizada"] is True


def test_sin_ssh_keygen_avisa_sin_romper(proyecto, tmp_path, monkeypatch, capsys):
    root, dec_a, _ = proyecto
    monkeypatch.setattr(firma, "ssh_keygen", lambda: None)
    codigo, salida = _cli(monkeypatch, capsys, "firma", "firmar", dec_a, "--clave", str(tmp_path / "no-hace-falta"),
                          "--carpeta", str(root))
    assert codigo == 3 and "No se encuentra ssh-keygen" in salida and "sigue funcionando" in salida
    assert not (root / "memoria" / "firmas.jsonl").exists()
    codigo, salida = _cli(monkeypatch, capsys, "firma", "firmar", dec_a, "--clave", "x", "--carpeta", str(root),
                          "--json")
    assert codigo == 3 and json.loads(salida)["disponible"] is False
    # Sin firmas no hay nada que comprobar; el resto de la CLI sigue igual.
    codigo, salida = _cli(monkeypatch, capsys, "firma", "verificar", "--todas", "--carpeta", str(root))
    assert codigo == 0 and "No hay firmas" in salida
    codigo, _ = _cli(monkeypatch, capsys, "politica", "ver", "--carpeta", str(root))
    assert codigo == 0


def test_sin_ssh_keygen_la_verificacion_aun_detecta_la_decision_alterada(proyecto, monkeypatch):
    root, dec_a, dec_b = proyecto
    m = certeza.motor()
    raw = {r["id"]: r for r in m.read_decisions_raw(root)[0]}
    registro = {"version": 1, "tipo": "decision", "decision": dec_a, "sha256": firma.huella_decision(raw[dec_a]),
                "namespace": "certeza-decision", "firmante": "ana", "fecha": "2026-12-11", "clave": "x", "huella": "y",
                "firma": "z"}
    monkeypatch.setattr(firma, "leer_firma_ssh", lambda _a: {"clave": "x", "huella": "y",
                                                             "namespace": "certeza-decision"})
    monkeypatch.setattr(firma, "ssh_keygen", lambda: None)
    _escribir_firmas(root, [json.dumps(registro)])
    res = firma.verificar(m, root, None)
    assert res["codigo"] == 3 and res["resultados"][0]["estado"] == "no_comprobada"
    assert "No se encuentra ssh-keygen" in res["lineas"][0]
    _escribir_firmas(root, [json.dumps({**registro, "sha256": firma.huella_decision(raw[dec_b])})])
    res = firma.verificar(m, root, None)
    assert res["codigo"] == 1 and res["resultados"][0]["estado"] == "alterada"


def test_ssh_keygen_sin_soporte_de_y_avisa(proyecto, tmp_path, monkeypatch):
    root, dec_a, _ = proyecto
    clave = tmp_path / "clave"
    clave.write_text("no importa", encoding="utf-8")
    monkeypatch.setattr(firma, "ssh_keygen", lambda: "ssh-keygen-antiguo")
    monkeypatch.setattr(firma.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(
        a[0], 1, b"", b"ssh-keygen: unknown option -- Y\nusage: ssh-keygen ..."))
    res = firma.firmar(certeza.motor(), root, dec_a, str(clave), "ana")
    assert res["codigo"] == 3 and "no admite -Y" in res["lineas"][0]
    assert not (root / "memoria" / "firmas.jsonl").exists()


def test_ninguna_llamada_usa_shell(proyecto, tmp_path, monkeypatch):
    arbol = ast.parse((RAIZ / "comandos" / "firma.py").read_text(encoding="utf-8"))
    for nodo in ast.walk(arbol):
        if isinstance(nodo, ast.keyword) and nodo.arg == "shell":
            assert isinstance(nodo.value, ast.Constant) and nodo.value.value is False
        assert not (isinstance(nodo, ast.Attribute) and nodo.attr in ("system", "popen", "Popen", "getoutput"))
    if SSH_KEYGEN is None:
        return
    llamadas = []
    real = subprocess.run

    def espia(cmd, *a, **k):
        llamadas.append((cmd, k.get("shell")))
        return real(cmd, *a, **k)

    root, dec_a, _ = proyecto
    clave = _clave(tmp_path)
    monkeypatch.setattr(firma.subprocess, "run", espia)
    m = certeza.motor()
    assert firma.firmar(m, root, dec_a, str(clave), "")["codigo"] == 0
    assert firma.verificar(m, root, None)["codigo"] == 4
    assert llamadas and all(isinstance(c, list) and s is False for c, s in llamadas)
    assert any(c[1:3] == ["-Y", "sign"] for c, _ in llamadas) and any(c[1:3] == ["-Y", "verify"] for c, _ in llamadas)


def test_mensajes_en_ingles():
    from comandos import i18n

    assert "ssh-keygen not found" in i18n.t("firma.sin_ssh_keygen", lang="en")
    assert set(firma.MENSAJES_FIRMA["es"]) == set(firma.MENSAJES_FIRMA["en"])


def test_huella_canonica_ignora_formato_y_campos_del_sistema():
    rec = {"id": "dec-1", "title": "T", "decision": "D", "confianza": "cuarentena"}
    igual = {"decision": "D", "title": "T", "id": "dec-1", "confianza": "verificada", "superseded_by": "dec-2"}
    assert firma.huella_decision(rec) == firma.huella_decision(igual)
    assert firma.huella_decision(rec) != firma.huella_decision({**rec, "title": "U"})
