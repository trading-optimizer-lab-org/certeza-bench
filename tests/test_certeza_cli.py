"""Pruebas de certeza.py: hooks, seccion de AGENTS.md, .gitignore, propagacion, registro, doctor y nube (CLI)."""
from __future__ import annotations

import importlib.util
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

import registro
from conftest import crear_proyecto

RAIZ = Path(__file__).resolve().parents[1]
LEGADO_ECHO = ("echo 'Pon como primer paso reescribir memoria/estado.md antes de compactar "
               "y apuntar lo decidido con mem.py decide.'")
HOOKS_SUCIOS = {
    "SessionStart": [
        {"hooks": [{"type": "command", "command": 'python "$CLAUDE_PROJECT_DIR/memoria/mem.py" session-start'}]},
        {"hooks": [{"type": "command", "command": "python memoria/mem.py session-start"}]},
    ],
    "PostToolUse": [
        {"matcher": "*", "hooks": [{"type": "command", "command": "C:/x/registrar_accion.py claude"}]},
    ],
    "PreCompact": [
        {"hooks": [{"type": "command", "command": LEGADO_ECHO}]},
        {"hooks": [{"type": "command", "command": "echo otro"}]},
    ],
}


@pytest.fixture
def certeza():
    spec = importlib.util.spec_from_file_location("certeza_cli", RAIZ / "certeza.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["certeza_cli"] = mod
    spec.loader.exec_module(mod)
    return mod


def _cli(*args: str, extra_env: dict | None = None) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env.update(extra_env or {})
    return subprocess.run([sys.executable, str(RAIZ / "certeza.py"), *args], cwd=RAIZ, env=env,
                          capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)


def _escribir_settings(carpeta: Path, hooks: dict) -> Path:
    dst = carpeta / ".claude" / "settings.json"
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_text(json.dumps({"hooks": hooks}, ensure_ascii=False, indent=2), encoding="utf-8")
    return dst


def _comandos_por_evento(hooks: dict) -> dict[str, list[str]]:
    return {ev: [h.get("command", "") for b in bloques for h in b.get("hooks", [])] for ev, bloques in hooks.items()}


def _seccion_antigua() -> str:
    r = subprocess.run(["git", "show", "ddcf594:plantilla/seccion-memoria.md"], cwd=RAIZ, capture_output=True)
    if r.returncode != 0:
        pytest.skip("requiere el historial de git con el commit ddcf594 (plantilla antigua)")
    return r.stdout.decode("utf-8")


# ---------------------------------------------------------------------
# 1-2. Hooks de Claude
# ---------------------------------------------------------------------
def test_fusion_hooks_claude_deduplica_y_conserva_ajenos(certeza, tmp_path):
    carpeta = crear_proyecto(tmp_path)
    dst = _escribir_settings(carpeta, HOOKS_SUCIOS)

    cambios = certeza.fusionar_hooks_claude(carpeta)

    assert cambios
    hooks = json.loads(dst.read_text(encoding="utf-8"))["hooks"]
    cmds = _comandos_por_evento(hooks)
    py = certeza.interprete_hook()
    assert cmds["SessionStart"] == [certeza.hook_command("session-start", py)]
    assert cmds["PostToolUse"] == ["C:/x/registrar_accion.py claude", certeza.hook_command("hook-check", py)]
    assert any(b.get("matcher") == "*" for b in hooks["PostToolUse"])
    assert cmds["PreCompact"] == ["echo otro", certeza.hook_command("pre-compact", py)]
    assert certeza.fusionar_hooks_claude(carpeta) == []


def test_fusion_hooks_claude_dry_run_no_escribe(certeza, tmp_path):
    carpeta = crear_proyecto(tmp_path)
    dst = _escribir_settings(carpeta, HOOKS_SUCIOS)
    antes = dst.read_bytes()

    cambios = certeza.fusionar_hooks_claude(carpeta, dry_run=True)

    assert cambios
    assert dst.read_bytes() == antes


def test_settings_json_invalido_no_se_toca(certeza, tmp_path):
    carpeta = crear_proyecto(tmp_path)
    dst = carpeta / ".claude" / "settings.json"
    dst.parent.mkdir(parents=True)
    dst.write_text("{ esto no es json", encoding="utf-8")
    antes = dst.read_bytes()

    res = certeza.fusionar_hooks_claude(carpeta)

    assert isinstance(res, list)
    assert res[0].startswith("ERROR")
    assert dst.read_bytes() == antes


# ---------------------------------------------------------------------
# 3. Hook de Antigravity
# ---------------------------------------------------------------------
def test_antigravity_reemplaza_certeza_check_y_conserva_otras_claves(certeza, tmp_path):
    carpeta = crear_proyecto(tmp_path)
    dst = carpeta / ".agents" / "hooks.json"
    dst.parent.mkdir(parents=True)
    registro_acciones = {"PostToolUse": [{"matcher": "*", "hooks": [{"type": "command", "command": "python registrar.py"}]}]}
    viejo = {"PostToolUse": [{"matcher": "Edit", "hooks": [{"type": "command", "command": "python memoria/mem.py viejo"}]}]}
    dst.write_text(json.dumps({"certeza-check": viejo, "registro-acciones": registro_acciones}), encoding="utf-8")
    plantilla = certeza._plantilla_hooks("hooks-antigravity.json")

    cambios = certeza.fusionar_hooks_antigravity(carpeta)

    assert cambios == ["Hook Antigravity certeza-check actualizado"]
    data = json.loads(dst.read_text(encoding="utf-8"))
    assert data["certeza-check"] == plantilla["certeza-check"]
    assert data["registro-acciones"] == registro_acciones
    assert certeza.fusionar_hooks_antigravity(carpeta) == []


# ---------------------------------------------------------------------
# 4. Seccion Memoria de AGENTS.md
# ---------------------------------------------------------------------
def test_bloque_gestionado_viejo_se_reemplaza(certeza):
    viejo = (f"# Proyecto\n\n{certeza.SECCION_INICIO}\n## Memoria\ntexto viejo\n{certeza.SECCION_FIN}\n"
             "\n## Otra\nlibre\n")

    nuevo, motivo = certeza.actualizar_seccion(viejo)

    assert motivo == "bloque gestionado actualizado"
    assert nuevo == "# Proyecto\n\n" + certeza.bloque_seccion() + "\n\n## Otra\nlibre\n"
    assert certeza.actualizar_seccion(nuevo) == (None, "al dia")


def test_plantilla_antigua_se_convierte_y_conserva_marcador(certeza):
    texto = "# Proyecto\n\n" + _seccion_antigua() + "\n<!-- BEGIN:x -->\ncontenido de x\n"

    nuevo, motivo = certeza.actualizar_seccion(texto)

    assert motivo == "plantilla antigua convertida en bloque gestionado"
    assert certeza.bloque_seccion() in nuevo
    assert nuevo.count(certeza.SECCION_INICIO) == 1
    assert "Regla de ascenso" not in nuevo
    assert nuevo.index(certeza.bloque_seccion()) < nuevo.index("<!-- BEGIN:x -->")
    assert nuevo.endswith("<!-- BEGIN:x -->\ncontenido de x\n")


def test_seccion_personalizada_no_se_toca(certeza):
    texto = "# Proyecto\n\n## Memoria\n\nMi propia nota de memoria, distinta de la plantilla.\n"

    nuevo, motivo = certeza.actualizar_seccion(texto)

    assert nuevo is None
    assert "personalizada" in motivo


def test_sin_seccion_memoria_se_anade_el_bloque(certeza):
    texto = "# Proyecto\n\nSin memoria.\n"

    nuevo, motivo = certeza.actualizar_seccion(texto)

    assert motivo == "seccion Memoria anadida"
    assert nuevo == texto.rstrip() + "\n\n" + certeza.bloque_seccion() + "\n"


# ---------------------------------------------------------------------
# 5. .gitignore del proyecto
# ---------------------------------------------------------------------
def test_asegurar_lineas_anade_solo_las_que_faltan(certeza, tmp_path):
    gi = tmp_path / "memoria" / ".gitignore"
    gi.parent.mkdir(parents=True)
    gi.write_text("mis-datos/\n*.tmp\n", encoding="utf-8")
    requeridas = certeza.GITIGNORE_REQUERIDO
    faltan = [l for l in requeridas if l not in ("mis-datos/", "*.tmp")]

    cambios = certeza.asegurar_lineas(gi, requeridas, dry_run=False)

    lineas = gi.read_text(encoding="utf-8").splitlines()
    assert lineas[:2] == ["mis-datos/", "*.tmp"]
    assert lineas[2:] == faltan
    assert cambios == [f".gitignore: anadidas {', '.join(faltan)}"]
    antes = gi.read_bytes()
    assert certeza.asegurar_lineas(gi, requeridas, dry_run=False) == []
    assert gi.read_bytes() == antes


# ---------------------------------------------------------------------
# 6. Propagacion
# ---------------------------------------------------------------------
def test_propagar_actualiza_motor_y_asigna_id_en_config_y_registro(certeza, tmp_path):
    carpeta = crear_proyecto(tmp_path, "tienda")
    (carpeta / "memoria" / "mem.py").write_text("# version antigua\n", encoding="utf-8")

    cambios = certeza.propagar_proyecto(carpeta, dry_run=False)

    assert "Actualizado memoria/mem.py" in cambios
    assert not [c for c in cambios if c.startswith("ERROR")]
    assert certeza.sha256_file(carpeta / "memoria" / "mem.py") == certeza.sha256_file(RAIZ / "plantilla" / "mem_lanzador.py")
    assert certeza.sha256_file(carpeta / "memoria" / "_mem_motor.py") == certeza.sha256_file(RAIZ / "plantilla" / "mem.py")
    rid = json.loads((carpeta / "memoria" / ".mem-config.json").read_text(encoding="utf-8"))["remote_id"]
    assert registro.es_remote_id_valido(rid)
    registrados = [p for p in registro.cargar_proyectos() if Path(p["ruta"]).resolve() == carpeta.resolve()]
    assert len(registrados) == 1
    assert registrados[0]["remote_id"] == rid


# ---------------------------------------------------------------------
# 7. Registro e ids remotos
# ---------------------------------------------------------------------
def test_slug_y_nuevo_id_remoto():
    assert registro.slug("Tienda Norte") == "tienda-norte"
    assert re.match(r"^tienda-norte-[0-9a-f]{6}$", registro.nuevo_remote_id("Tienda Norte"))


@pytest.mark.parametrize("rid", ["a b", "x..y", "x.lock", ""])
def test_id_remoto_invalido(rid):
    assert not registro.es_remote_id_valido(rid)


@pytest.mark.parametrize("rid", ["LOGISTICA-ADMIN", "tienda-norte-3fa9c2"])
def test_id_remoto_valido(rid):
    assert registro.es_remote_id_valido(rid)


def test_ids_validos_son_nombres_de_tag_git():
    ids = ["LOGISTICA-ADMIN", "tienda-norte-3fa9c2", "a", "a_b-c", registro.nuevo_remote_id("Tienda Norte")]
    for rid in ids:
        assert registro.es_remote_id_valido(rid), rid
        r = subprocess.run(["git", "check-ref-format", f"refs/tags/certeza-proy-{rid}"], cwd=RAIZ, capture_output=True)
        assert r.returncode == 0, rid


# ---------------------------------------------------------------------
# 8. Colisiones de id remoto
# ---------------------------------------------------------------------
def test_colision_de_id_preferido_lanza_error(tmp_path):
    p1 = crear_proyecto(tmp_path / "a", "ventas")
    p2 = crear_proyecto(tmp_path / "b", "ventas")
    assert registro.asignar_remote_id(p1, preferido="ventas-aaaaaa") == "ventas-aaaaaa"

    with pytest.raises(registro.ColisionError):
        registro.asignar_remote_id(p2, preferido="ventas-aaaaaa")

    otro = registro.asignar_remote_id(p2)
    assert otro != "ventas-aaaaaa"
    assert registro.remote_id_de(p2) == otro


def test_dos_carpetas_con_el_mismo_nombre_reciben_ids_distintos(tmp_path):
    p1 = crear_proyecto(tmp_path / "a", "ventas")
    p2 = crear_proyecto(tmp_path / "b", "ventas")

    r1 = registro.asignar_remote_id(p1)
    r2 = registro.asignar_remote_id(p2)

    assert r1 != r2
    assert registro.colisiones_registro() == {}


# ---------------------------------------------------------------------
# 9. Diagnostico (doctor)
# ---------------------------------------------------------------------
def test_diagnostico_sin_estado_es_incompleto(certeza, tmp_path):
    carpeta = crear_proyecto(tmp_path)
    (carpeta / "memoria" / "estado.md").unlink()

    res = certeza.diagnosticar_proyecto(carpeta)

    assert res["estado"] == "incompleto"
    assert "Falta memoria/estado.md" in res["avisos"]


def test_diagnostico_mem_py_que_falla_es_fallo(certeza, tmp_path):
    carpeta = crear_proyecto(tmp_path)
    (carpeta / "memoria" / "mem.py").write_text("import sys; sys.exit(3)\n", encoding="utf-8")

    res = certeza.diagnosticar_proyecto(carpeta)

    assert res["estado"] == "fallo"
    assert any("mem.py lint fallo (codigo 3)" in a for a in res["avisos"])


# ---------------------------------------------------------------------
# 10-11. CLI de nube
# ---------------------------------------------------------------------
def test_nube_configurar_rechaza_token_en_argumentos(entorno_aislado):
    r = _cli("nube", "configurar", "--token", "abc")

    assert r.returncode == 4
    assert "[ERROR]" in r.stdout
    assert not (entorno_aislado / ".certeza" / "nube.json").exists()


def test_nube_subir_sin_destino_sale_con_4():
    r = _cli("nube", "subir")

    assert r.returncode == 4


def test_nube_configurar_repo_guarda_clave_sin_secretos(entorno_aislado):
    import nube
    import nube.config

    r = _cli("nube", "configurar", "--repo", "u/vault", extra_env={"GITHUB_TOKEN": "secreto"})

    assert r.returncode == 0, r.stdout + r.stderr
    path = entorno_aislado / ".certeza" / "nube.json"
    assert path.exists()
    texto = path.read_text(encoding="utf-8")
    assert "secreto" not in texto
    datos = json.loads(texto)
    assert "key" in datos
    assert nube.config.parse_key(datos["key"])[0] == "raw"
    if os.name == "nt":
        assert nube.describe_permissions(path) == "privado"


def test_nube_configurar_olvidar_token_limpia_uno_viejo(entorno_aislado):
    import nube

    path = entorno_aislado / ".certeza" / "nube.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"backend": "github", "repo": "u/v", "token": "ghp_viejo",
                                "key": nube.generate_key_b64()}), encoding="utf-8")
    r = _cli("nube", "configurar", "--repo", "u/v")
    assert r.returncode == 4 and "olvidar-token" in r.stdout
    r = _cli("nube", "configurar", "--olvidar-token")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "token" not in json.loads(path.read_text(encoding="utf-8"))


def test_nube_estado_muestra_cuarentena_y_aviso_r2_y_se_puede_liberar(certeza, tmp_path, capsys):
    import argparse

    import nube

    nube.save_persisted({"backend": "s3", "endpoint": "https://abc.r2.cloudflarestorage.com", "bucket": "b",
                         "key": nube.generate_key_b64()})
    p = crear_proyecto(tmp_path, "proy")
    registro.registrar(p)
    rev = "20261208T101010000Z-0a1b2c3d"
    estado = {"version": 2, "cuarentena": {rev: {"fecha": "2026-12-08T11:10:10", "ts": 1.0,
                                                 "motivo": "Paquete manipulado o clave incorrecta"}}}
    sp = p / "memoria" / ".mem" / "nube-sync.json"
    sp.parent.mkdir(parents=True, exist_ok=True)
    sp.write_text(json.dumps(estado), encoding="utf-8")
    assert certeza._nube_estado(nube, argparse.Namespace()) == 0
    out = capsys.readouterr().out
    assert "cuarentena=1" in out and rev in out and "manipulado" in out and "liberar-cuarentena" in out
    assert "r2.dev" in out
    r = _cli("nube", "liberar-cuarentena", "--carpeta", str(p))
    assert r.returncode == 0, r.stdout + r.stderr
    assert json.loads(sp.read_text(encoding="utf-8"))["cuarentena"] == {}


# ---------------------------------------------------------------------
# Hooks en equipos sin `python` (solo python3) y registro por maquina
# ---------------------------------------------------------------------
def test_hooks_usan_python3_si_no_hay_python(certeza, tmp_path, monkeypatch):
    monkeypatch.setattr(certeza.shutil, "which", lambda n: "/usr/bin/python3" if n == "python3" else None)
    carpeta = crear_proyecto(tmp_path)
    certeza.propagar_proyecto(carpeta, dry_run=False)
    cmds = _comandos_por_evento(json.loads((carpeta / ".claude" / "settings.json").read_text(encoding="utf-8"))["hooks"])
    assert cmds["SessionStart"] == [certeza.hook_command("session-start", "python3")]
    assert cmds["PreCompact"] == [certeza.hook_command("pre-compact", "python3")]
    anti = json.loads((carpeta / ".agents" / "hooks.json").read_text(encoding="utf-8"))
    assert anti["certeza-check"]["PostToolUse"][0]["hooks"][0]["command"] == certeza.hook_command("hook-check", "python3")
    assert certeza.fusionar_hooks_claude(carpeta, dry_run=True) == [], "doctor no lo ve como antiguo"
    assert certeza.fusionar_hooks_antigravity(carpeta, dry_run=True) == []


def test_interprete_hook_sin_python_en_el_path(certeza, monkeypatch):
    monkeypatch.setattr(certeza.shutil, "which", lambda n: None)
    monkeypatch.setattr(certeza.sys, "executable", "/opt/py3/bin/python3.12")
    assert certeza.interprete_hook() == "/opt/py3/bin/python3.12"
    monkeypatch.setattr(certeza.sys, "executable", "/opt/mi py/bin/python3")
    assert certeza.interprete_hook() == "python", "una ruta con espacios romperia el comando"
    monkeypatch.setattr(certeza.shutil, "which", lambda n: "C:/Python/python.exe" if n == "python" else None)
    assert certeza.interprete_hook() == "python"


def test_registro_por_maquina_en_home_con_migracion(tmp_path, monkeypatch, entorno_aislado):
    monkeypatch.delenv("CERTEZA_PROYECTOS")
    repo = tmp_path / "repo"
    repo.mkdir()
    monkeypatch.setattr(registro, "RAIZ", repo)
    viejo = [{"nombre": "x", "ruta": "C:/x"}]
    (repo / "proyectos.json").write_text(json.dumps(viejo), encoding="utf-8")
    assert registro.ruta_registro() == entorno_aislado / ".certeza" / "proyectos.json"
    assert registro.cargar_proyectos() == viejo
    (repo / "proyectos.json").write_text("[]", encoding="utf-8")
    assert registro.cargar_proyectos() == viejo, "la migracion es una sola vez"
    assert (repo / "proyectos.json").exists(), "el antiguo no se borra"
    monkeypatch.setenv("CERTEZA_PROYECTOS", str(tmp_path / "otro.json"))
    assert registro.ruta_registro() == tmp_path / "otro.json"
    assert "proyectos.json" in (RAIZ / ".gitignore").read_text(encoding="utf-8").split()


@pytest.mark.parametrize("contenido,rompe", [
    ("# Proyecto de José\n\nReglas: año fiscal.\n".encode("cp1252"), True),
    ("\ufeff# Proyecto de José\n".encode("utf-8"), False),
    ("# Proyecto de José\n".encode("utf-16"), False),
])
def test_propagar_no_rompe_las_tildes_de_un_agents_md_que_no_esta_en_utf8(certeza, tmp_path, contenido, rompe):
    carpeta = crear_proyecto(tmp_path, "tienda")
    agents = carpeta / "AGENTS.md"
    agents.write_bytes(contenido)
    cambios = certeza.propagar_proyecto(carpeta, dry_run=False)
    if rompe:
        assert any(c.startswith("ERROR AGENTS.md") for c in cambios)
        assert agents.read_bytes() == contenido, "un AGENTS.md en ANSI no se reescribe"
    else:
        texto = agents.read_bytes()
        assert "José".encode("utf-8") in texto and certeza.SECCION_INICIO.encode("utf-8") in texto
        assert texto.startswith(b"\xef\xbb\xbf") == contenido.startswith(b"\xef\xbb\xbf"), "se conserva el BOM UTF-8"
        assert b"\xef\xbf\xbd" not in texto


def test_propagar_sustituye_el_motor_de_golpe(certeza, tmp_path, monkeypatch):
    """Un hook que arranca durante la copia nunca debe ver medio mem.py: se copia a un temporal y se sustituye."""
    carpeta = crear_proyecto(tmp_path, "tienda")
    (carpeta / "memoria" / "mem.py").write_text("# version antigua\n", encoding="utf-8")
    destinos = []
    original = certeza.shutil.copy2
    monkeypatch.setattr(certeza.shutil, "copy2", lambda s, d, **k: destinos.append(Path(d).name) or original(s, d, **k))
    certeza.propagar_proyecto(carpeta, dry_run=False)
    assert destinos and all(d.endswith(".tmp") for d in destinos)
    assert certeza.sha256_file(carpeta / "memoria" / "mem.py") == certeza.sha256_file(RAIZ / "plantilla" / "mem_lanzador.py")
    assert certeza.sha256_file(carpeta / "memoria" / "_mem_motor.py") == certeza.sha256_file(RAIZ / "plantilla" / "mem.py")
    assert not list((carpeta / "memoria").glob("*.tmp"))


def test_gitignore_en_ansi_no_corta_la_propagacion_ni_se_reescribe(certeza, tmp_path):
    carpeta = crear_proyecto(tmp_path, "tienda")
    gi = carpeta / "memoria" / ".gitignore"
    contenido = "borrador-é.md\n".encode("cp1252")
    gi.write_bytes(contenido)
    cambios = certeza.propagar_proyecto(carpeta, dry_run=False)
    assert any(c.startswith("ERROR .gitignore") for c in cambios)
    assert gi.read_bytes() == contenido
    assert certeza.sha256_file(carpeta / "memoria" / "mem.py") == certeza.sha256_file(RAIZ / "plantilla" / "mem_lanzador.py")
    assert certeza.sha256_file(carpeta / "memoria" / "_mem_motor.py") == certeza.sha256_file(RAIZ / "plantilla" / "mem.py")


def test_config_en_utf16_se_lee_igual_que_en_el_motor(tmp_path):
    carpeta = crear_proyecto(tmp_path, "ps")
    cfg = carpeta / "memoria" / ".mem-config.json"
    cfg.write_text(json.dumps({"extra_dirs": [], "remote_id": "ps-a1b2c3"}), encoding="utf-16")
    assert registro.remote_id_de(carpeta) == "ps-a1b2c3"


def test_agents_md_con_crlf_se_reconoce_al_dia_y_conserva_sus_saltos(certeza, tmp_path):
    carpeta = crear_proyecto(tmp_path, "tienda")
    agents = carpeta / "AGENTS.md"
    agents.write_bytes(("# Tienda\r\n\r\n" + certeza.bloque_seccion().replace("\n", "\r\n") + "\r\n").encode("utf-8"))
    assert certeza._actualizar_agents(agents, False)[1] == "al dia"
    agents.write_bytes(b"# Tienda\r\n\r\nReglas propias.\r\n")
    certeza._actualizar_agents(agents, False)
    datos = agents.read_bytes()
    assert datos.count(b"\n") == datos.count(b"\r\n"), "sin saltos mezclados"
    gi = carpeta / "memoria" / ".gitignore"
    gi.write_bytes(b"propio.md\r\n")
    certeza.asegurar_lineas(gi, ["*.tmp"], False)
    assert gi.read_bytes() == b"propio.md\r\n*.tmp\r\n"


def test_doctor_avisa_de_cualquier_subida_retenida(certeza, tmp_path):
    from nube.sincro import RETENCIONES

    carpeta = crear_proyecto(tmp_path, "tienda")
    estado = carpeta / "memoria" / ".mem" / "nube-sync.json"
    estado.parent.mkdir(parents=True, exist_ok=True)
    for accion in sorted(RETENCIONES):
        estado.write_text(json.dumps({"ultimo_error": {"accion": accion, "mensaje": f"motivo {accion}"}}),
                          encoding="utf-8")
        avisos = certeza.diagnosticar_proyecto(carpeta)["avisos"]
        assert any(f"motivo {accion}" in a for a in avisos), accion


# ---------------------------------------------------------------------
# Uso real en doctor y "nube": false
# ---------------------------------------------------------------------
def test_doctor_json_incluye_uso_y_actividad_sin_penalizar_la_nota(certeza, tmp_path):
    import federacion

    plantilla = crear_proyecto(tmp_path, "plantilla")
    vivo = crear_proyecto(tmp_path, "vivo")
    (vivo / "memoria" / "lecciones.md").write_text("# L\n- 2026-12-01: probar antes.\n", encoding="utf-8")
    (vivo / "memoria" / "notas" / "dato.md").write_text("---\nconfirmada: 2026-12-01\nfuente: x\n---\n# Dato\n",
                                                        encoding="utf-8")

    r = _cli("doctor", str(plantilla), "--json")
    res = json.loads(r.stdout)
    assert res["uso"] == "sin-uso"
    assert res["actividad"] == {"decisiones": 0, "notas": 0, "lecciones": 0, "estado_real": False}

    res_vivo = certeza.diagnosticar_proyecto(vivo)
    assert res_vivo["uso"] == "vivo"
    assert res_vivo["actividad"] == {"decisiones": 0, "notas": 1, "lecciones": 1, "estado_real": False}
    assert res["nota"] == res_vivo["nota"], "el uso se informa, no resta nota"
    item = federacion.extraer_pulso_proyecto({"nombre": "vivo", "ruta": str(vivo)})
    assert (item["uso"], item["actividad"]) == (res_vivo["uso"], res_vivo["actividad"]), "doctor y pulso coinciden"


def test_doctor_muestra_etiqueta_de_uso_y_resumen_de_uso(certeza, tmp_path, capsys):
    vivo = crear_proyecto(tmp_path, "vivo")
    (vivo / "memoria" / "decisiones.jsonl").write_text('{"id": "d-1"}\n', encoding="utf-8")
    plantilla = crear_proyecto(tmp_path, "plantilla")
    registro.registrar(vivo)
    registro.registrar(plantilla)

    certeza.imprimir_diagnostico(certeza.diagnosticar_proyecto(vivo))
    salida = capsys.readouterr().out
    assert re.search(r"\[(CORRECTO|ADVERTENCIA) · VIVO\] vivo — \d+/100  \(1 dec, 0 notas, 0 lecc\)", salida)

    r = _cli("doctor", "--todos")
    assert re.search(r"\[(CORRECTO|ADVERTENCIA) · SIN USO\] plantilla", r.stdout)
    assert "Uso real: 1 vivos, 0 solo-notas, 1 sin uso (plantilla)" in r.stdout


def test_nube_false_no_avisa_de_pendiente_en_doctor(certeza, motor, tmp_path):
    carpeta = crear_proyecto(tmp_path, "local")
    pendiente = motor.cloud_pending_path(carpeta)
    pendiente.parent.mkdir(parents=True, exist_ok=True)
    pendiente.write_text("1", encoding="utf-8")
    aviso = "Hay cambios de memoria pendientes de subir a la nube"
    assert aviso in certeza.diagnosticar_proyecto(carpeta)["avisos"]

    cfg_p = carpeta / "memoria" / ".mem-config.json"
    cfg_p.write_text(json.dumps({**json.loads(cfg_p.read_text(encoding="utf-8")), "nube": False}), encoding="utf-8")
    assert aviso not in certeza.diagnosticar_proyecto(carpeta)["avisos"]


def test_nube_subir_todos_salta_proyectos_con_nube_false_salvo_forzar(tmp_path):
    carpeta = crear_proyecto(tmp_path, "solo-local")
    cfg_p = carpeta / "memoria" / ".mem-config.json"
    cfg_p.write_text(json.dumps({**json.loads(cfg_p.read_text(encoding="utf-8")), "nube": False}), encoding="utf-8")
    registro.registrar(carpeta)
    skip = "[SKIP] solo-local: nube desactivada en .mem-config.json"

    r = _cli("nube", "subir", "--todos")
    assert skip in r.stdout
    assert r.returncode == 0

    r_forzado = _cli("nube", "subir", "--todos", "--forzar")
    assert skip not in r_forzado.stdout
    assert "- solo-local:" in r_forzado.stdout, "con --forzar se intenta subir"


def test_nube_sync_y_subir_carpeta_respetan_nube_false(tmp_path):
    import nube

    carpeta = crear_proyecto(tmp_path, "solo-local")
    cfg_p = carpeta / "memoria" / ".mem-config.json"
    cfg_p.write_text(json.dumps({**json.loads(cfg_p.read_text(encoding="utf-8")), "nube": False}), encoding="utf-8")
    skip = "[SKIP] solo-local: nube desactivada en .mem-config.json"
    for accion in ("sync", "subir"):
        r = _cli("nube", accion, "--carpeta", str(carpeta))
        assert r.returncode == 0 and skip in r.stdout, r.stdout + r.stderr
    # Modo hook con la nube configurada: sale limpio y sin imprimir nada.
    nube.save_persisted({"backend": "s3", "endpoint": "https://abc.r2.cloudflarestorage.com", "bucket": "b",
                         "key": nube.generate_key_b64()})
    r = _cli("nube", "sync", "--carpeta", str(carpeta), "--silencioso", extra_env={"MEM_NO_AUTO_SYNC": "0"})
    assert r.returncode == 0 and r.stdout.strip() == "", r.stdout + r.stderr
    r_forzado = _cli("nube", "subir", "--carpeta", str(carpeta), "--forzar")
    assert skip not in r_forzado.stdout, "con --forzar se intenta subir"


def test_certeza_evaluar_pasa_federado_a_evaluar(certeza, monkeypatch):
    llamadas = []
    monkeypatch.setattr(certeza.subprocess, "run",
                        lambda cmd, check=False: llamadas.append(cmd) or subprocess.CompletedProcess(cmd, 0))
    monkeypatch.setattr(sys, "argv", ["certeza.py", "evaluar", "--federado", "--json"])
    with pytest.raises(SystemExit) as fin:
        certeza.main()
    assert fin.value.code == 0
    assert llamadas[0][-2:] == ["--federado", "--json"]


def test_bajar_de_la_nube_despliega_lanzador_y_motor(certeza, tmp_path):
    carpeta = crear_proyecto(tmp_path, "nueva")
    (carpeta / "memoria" / "mem.py").unlink()
    certeza._asegurar_motor(carpeta)
    assert certeza.sha256_file(carpeta / "memoria" / "mem.py") == certeza.sha256_file(RAIZ / "plantilla" / "mem_lanzador.py")
    assert certeza.sha256_file(carpeta / "memoria" / "_mem_motor.py") == certeza.sha256_file(RAIZ / "plantilla" / "mem.py")
