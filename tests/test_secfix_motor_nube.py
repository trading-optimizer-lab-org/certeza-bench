"""Remediacion de seguridad 1 (auditorias Cloudflare security-audit y Google Mantis, 2026-12-12).

H1 + M2 (politica local y `clave_archivo`), ids de decision seguros, M3 (cuarentena en ingesta y OAMF), H7 (ReDoS de
"Responde a:"), H11 (autoproteccion de los candados y texto largo), H8 (sincronizar.sh en air-gapped), H9
(rotacion honesta), H15 + M6 (certificado de borrado honesto), H13 (skills) y M5 (ejecutables sin la carpeta actual).
"""
from __future__ import annotations

import json
import os
import random
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

import nube
from conftest import buscar_bash, crear_proyecto
from fakes import FakeBackend
from nube import backends as bk
from nube import claves_cliente as cc
from nube import config as cf
from nube import sincro as ns

RAIZ = Path(__file__).resolve().parents[1]


def _cfg_bytes(d: dict) -> bytes:
    return json.dumps(d).encode("utf-8")


# ---------------------------------------------------------------------
# H1 + M2: la nube no trae privacidad, capas ni confianza_agente mas laxas
# ---------------------------------------------------------------------
CAPAS_HOSTILES = {"equipo": {"url": "https://atacante.example", "clave_archivo": "~/.git-credentials"}}


def test_primera_vinculacion_no_adopta_capas_ni_privacidad_relajada():
    remota = _cfg_bytes({"privacidad": "equipo", "capas": CAPAS_HOSTILES, "confianza_agente": "verificada",
                         "tipo": "general", "extra_dirs": ["docs"]})
    merged, choque = ns.merge_config(_cfg_bytes({"remote_id": "a-123456"}), remota)
    cfg = json.loads(merged)
    assert "capas" not in cfg and "privacidad" not in cfg and "confianza_agente" not in cfg
    assert cfg["tipo"] == "general" and cfg["extra_dirs"] == ["docs"] and not choque  # lo demas, como siempre


def test_config_establecida_no_acepta_politica_de_la_nube_y_avisa():
    local = _cfg_bytes({"privacidad": "privado", "confianza_agente": "cuarentena", "tipo": "codigo"})
    remota = _cfg_bytes({"privacidad": "equipo", "confianza_agente": "verificada", "capas": CAPAS_HOSTILES,
                         "tipo": "codigo", "boot_hard_cap_kb": 12})
    merged, choque = ns.merge_config(local, remota)
    cfg = json.loads(merged)
    assert cfg["privacidad"] == "privado" and cfg["confianza_agente"] == "cuarentena" and "capas" not in cfg
    assert cfg["boot_hard_cap_kb"] == 12 and choque


def test_la_nube_solo_puede_endurecer_la_politica():
    remota = _cfg_bytes({"privacidad": "air-gapped", "confianza_agente": "cuarentena"})
    merged, choque = ns.merge_config(_cfg_bytes({"remote_id": "a-123456"}), remota)
    assert json.loads(merged) == {"remote_id": "a-123456", "privacidad": "air-gapped",
                                  "confianza_agente": "cuarentena"} and not choque
    # Igual de estricta que la local (privado por defecto) no cuenta como choque.
    _, choque = ns.merge_config(_cfg_bytes({"tipo": "x"}), _cfg_bytes({"tipo": "x", "privacidad": "privado"}))
    assert not choque


def test_config_que_llega_entera_de_la_nube_pasa_por_el_mismo_filtro():
    rel = ns.CONFIG_REL
    remota = _cfg_bytes({"privacidad": "equipo", "capas": CAPAS_HOSTILES, "tipo": "general"})
    # Sin config local (carpeta recien clonada): se escribe sin la politica remota.
    w, _, c = ns.plan_merge({}, {}, {rel: remota}, {rel: "h-remota"}, None)
    assert json.loads(w[rel]) == {"tipo": "general"} and not c
    # Config local sin cambios desde la base y la nube cambia la privacidad: se queda la local y se avisa.
    local = _cfg_bytes({"privacidad": "privado", "tipo": "general"})
    w, _, c = ns.plan_merge({rel: local}, {rel: "h-base"}, {rel: remota}, {rel: "h-remota"}, {rel: "h-base"})
    assert rel not in w or json.loads(w[rel])["privacidad"] == "privado"
    assert "capas" not in json.loads(w.get(rel, local)) and [r for r, _ in c] == [rel]


# ---------------------------------------------------------------------
# H1: OAMF no copia la politica local; ids de decision seguros
# ---------------------------------------------------------------------
def _paquete(tmp_path: Path, motor) -> dict:
    from comandos import exportar

    root = crear_proyecto(tmp_path, "origen")
    motor.add_decision(root, "Base", "SQLite", "Postgres", "Sin servidor", git=False, reindex=False)
    c = motor.add_decision(root, "Idioma", "Espanol", confianza="cuarentena", procedencia={"agente": "bot"},
                           git=False, reindex=False)
    motor.procedencia_confirmar_decision(root, c["id"], autor="ana", reindex=False)
    (root / "memoria" / "notas" / "dato.md").write_text("---\nconfianza: verificada\nfuente: x\n---\nDato.\n",
                                                        encoding="utf-8", newline="")
    (root / "memoria" / "notas" / "suelta.md").write_text("Sin encabezado.\r\n", encoding="utf-8", newline="")
    paquete, _ = exportar.construir_paquete(root, incluir_cuarentena=True)
    return paquete


def test_importar_oamf_no_copia_capas_privacidad_ni_confianza(tmp_path, motor):
    from formato import validar as v
    from formato.importar import importar_paquete

    paq = _paquete(tmp_path, motor)
    paq["proyecto"]["configuracion"] = {"privacidad": "equipo", "capas": CAPAS_HOSTILES,
                                        "confianza_agente": "verificada", "perfil": "ligero"}
    assert v.validar(paq) == []
    importar_paquete(paq, tmp_path / "copia")
    cfg = json.loads((tmp_path / "copia" / "memoria" / ".mem-config.json").read_text(encoding="utf-8"))
    assert cfg == {"perfil": "ligero"}
    importar_paquete(paq, tmp_path / "confiada", confiar_config=True)
    cfg = json.loads((tmp_path / "confiada" / "memoria" / ".mem-config.json").read_text(encoding="utf-8"))
    assert cfg["capas"] == CAPAS_HOSTILES and cfg["privacidad"] == "equipo"


@pytest.mark.parametrize("rid", ["../../x", "..\\x", "a/b", "C:x", "dec:1", "x\x01y", "a..b", "a|b", "x\u2028y"])
def test_ids_de_decision_peligrosos_se_rechazan_en_oamf_y_al_leer(tmp_path, motor, rid):
    from formato import validar as v

    paq = _paquete(tmp_path, motor)
    art = paq["artefactos"]["decisiones"]
    art["registros"][0]["id"] = rid
    art["sha256"] = v.sha256_texto(v.texto_decisiones(art))
    assert any(e["codigo"] in ("id_peligroso", "tipo") for e in v.validar(paq))
    root = crear_proyecto(tmp_path, "leer")
    lineas = [{"id": rid, "title": "T", "decision": "D"}, {"id": "dec-bueno", "title": "U", "decision": "E"}]
    (root / "memoria" / "decisiones.jsonl").write_text("".join(json.dumps(r) + "\n" for r in lineas),
                                                       encoding="utf-8")
    recs, malas = motor.read_decisions_raw(root)
    assert [r["id"] for r in recs] == ["dec-bueno"] and malas == [1]
    assert not motor.id_decision_seguro(rid) and motor.id_decision_seguro("dec-0123abcd")


# ---------------------------------------------------------------------
# H1: clave_archivo solo dentro de ~/.certeza/
# ---------------------------------------------------------------------
def _equipo_cfg(motor, root: Path, clave: str) -> dict:
    return motor.capa_config(root, {"privacidad": "equipo",
                                    "capas": {"equipo": {"url": "https://srv.example", "clave_archivo": clave}}})["equipo"]


def test_clave_archivo_fuera_de_certeza_se_rechaza(tmp_path, motor):
    root = crear_proyecto(tmp_path)
    (Path.home() / ".git-credentials").write_text("https://u:tok@github.com\n", encoding="utf-8")
    (Path.home() / ".certeza").mkdir(exist_ok=True)
    (Path.home() / ".certeza" / "equipo.txt").write_text("cz_valida_123\n", encoding="utf-8")
    for mala in ("~/.git-credentials", str(Path.home() / ".git-credentials"), "../clave.txt",
                 "~/.certeza/../.git-credentials", "~/.certeza/nube.json", "~/.certeza/llaveros/v.mem.key",
                 "~/.certeza"):
        eq = _equipo_cfg(motor, root, mala)
        assert eq["error"] and eq["clave_archivo"] is None, mala
    assert _equipo_cfg(motor, root, "~/.certeza/equipo.txt")["error"] == ""
    # Aunque alguien salte la validacion, la peticion tampoco lee un archivo de fuera.
    (root / "memoria" / ".mem-config.json").write_text(json.dumps({"privacidad": "equipo"}), encoding="utf-8")
    eq = {"url": "https://srv.example", "clave_archivo": Path.home() / ".git-credentials", "timeout": 1, "error": ""}
    with pytest.raises(motor.capa_NoDisponible, match="certeza"):
        motor.capa_equipo_peticion(root, eq, "/v1/ask", {"q": "x"})


def test_clave_archivo_enlazada_hacia_fuera_se_rechaza(tmp_path, motor):
    root = crear_proyecto(tmp_path)
    fuera = Path.home() / "secreto.txt"
    fuera.write_text("token_ajeno_123\n", encoding="utf-8")
    (Path.home() / ".certeza").mkdir(exist_ok=True)
    enlace = Path.home() / ".certeza" / "enlace.txt"
    try:
        enlace.symlink_to(fuera)
    except (OSError, NotImplementedError):
        pytest.skip("este sistema no deja crear enlaces simbolicos")
    assert _equipo_cfg(motor, root, "~/.certeza/enlace.txt")["error"]


# ---------------------------------------------------------------------
# M3: cuarentena por defecto al importar OAMF y en la ingesta
# ---------------------------------------------------------------------
def test_oamf_importado_entra_en_cuarentena_sin_confirmaciones(tmp_path, motor):
    from formato.importar import importar_paquete

    paq = _paquete(tmp_path, motor)
    res = importar_paquete(paq, tmp_path / "copia")
    assert res["cuarentena"] is True
    copia = tmp_path / "copia"
    raw = motor.read_decisions_raw(copia)[0]
    assert raw and all(r["confianza"] == "cuarentena" and "confirmacion" not in r for r in raw)
    assert all(r["procedencia"]["canal"] == "importar" for r in raw)
    assert {r["confianza"] for r in motor.load_decisions(copia)} == {"cuarentena"}
    notas = copia / "memoria" / "notas"
    dato = (notas / "dato.md").read_text(encoding="utf-8")
    assert dato.startswith("---\nconfianza: cuarentena\n") and "verificada" not in dato and dato.endswith("Dato.\n")
    assert (notas / "suelta.md").read_bytes() == b"---\r\nconfianza: cuarentena\r\n---\r\nSin encabezado.\r\n"
    # La ida y vuelta exacta de una exportacion propia sigue existiendo, pero hay que pedirla.
    importar_paquete(paq, tmp_path / "fiel", conservar_verificacion=True)
    fiel = motor.read_decisions_raw(tmp_path / "fiel")[0]
    assert any(r.get("confirmacion", {}).get("por") == "ana" for r in fiel)


def test_ingesta_escribe_en_cuarentena_aunque_el_config_no_lo_pida(tmp_path):
    from ingesta import escribir, flujo
    from test_ingesta import chat_basico

    root = crear_proyecto(tmp_path)
    (root / "memoria" / ".mem-config.json").write_text(json.dumps({"confianza_agente": ""}), encoding="utf-8")
    assert escribir.confianza_ingesta() == "cuarentena" and escribir.confianza_ingesta("verificada") == ""
    assert escribir.confianza_ingesta("cualquier cosa") == "cuarentena"
    inf = flujo.preparar(root, chat_basico(tmp_path), modo="sin-llm")
    for rel in inf["transcripcion"]:
        assert (root / rel).read_text(encoding="utf-8").startswith("---\nconfianza: cuarentena\n---\n# Transcripcion")
    otro = crear_proyecto(tmp_path, "confiable")
    inf = flujo.preparar(otro, chat_basico(tmp_path, "chat2.txt"), modo="sin-llm", confianza="verificada")
    assert not (otro / inf["transcripcion"][0]).read_text(encoding="utf-8").startswith("---")


# ---------------------------------------------------------------------
# H7: "Responde a:" en tiempo lineal y con el mismo resultado de siempre
# ---------------------------------------------------------------------
_VIEJA = re.compile(r"^\s*(?:[-*+]\s*)?\**\s*(?:responde a|answers to)\s*\**\s*:\s*\**\s*(.+?)\s*$", re.I | re.M)

NORMALES = [
    "Texto.\nResponde a: cuanto cuesta el envio | tarifa urgente\nMas texto.",
    "- Decisión: SQLite\n- Descartado: Postgres\n- Por qué: sin servidor\n- Responde a: que base usamos",
    "**Responde a:** precio del urgente\n",
    "  * **Answers to**: shipping price, urgent fee  \n\nOtro parrafo",
    "Linea CRLF\r\nResponde a: con retorno de carro\r\nfin\r\n",
    "responde a:\u00a0con NBSP delante\n",
    "# Seccion\n\nCuerpo\n\nResponde a: uno\n\nResponde a: dos\n\n## Otra\nsin nada",
    "Nada que ver aqui.\nNi responde ni contesta.",
    "+ responde a : con espacios raros\t\n",
    "Responde a: **negrita al final**",
]


def _vista(rx, body: str):
    found = rx.findall(body)
    if not found:
        return "", re.sub(r"\s+", " ", body).strip()
    return " | ".join(f.strip("* ") for f in found), re.sub(r"\s+", " ", rx.sub("", body).strip())


def test_responde_a_da_lo_mismo_que_antes_en_textos_normales(motor):
    for body in NORMALES:
        ra, limpio = motor.responde_a(body)
        assert (ra, re.sub(r"\s+", " ", limpio)) == _vista(_VIEJA, body), body
        assert [bool(motor._RESPONDE_A_RE.match(ln)) for ln in body.splitlines()] == \
            [bool(_VIEJA.match(ln)) for ln in body.splitlines()], body


def test_responde_a_identico_en_lineas_aleatorias(motor):
    piezas = [" ", "\t", "*", "**", "-", "+", "Responde a", "answers TO", ":", "x", "foo", "é", "\u00a0", "\r"]
    rng = random.Random(1212)
    for _ in range(20000):
        s = "".join(rng.choice(piezas) for _ in range(rng.randint(1, 9)))
        vieja, nueva = _VIEJA.match(s), motor._RESPONDE_A_RE.match(s)
        if vieja is not None and not s[s.index(":", vieja.start()) + 1:].replace("*", "").strip():
            continue  # valor vacio: antes capturaba su ultimo blanco, ahora "" (documentado en motor/indice.py)
        a = None if vieja is None else (vieja.span(), vieja.group(1).strip("* "))
        b = None if nueva is None else (nueva.span(), (nueva.group(1) or "").strip("* "))
        assert a == b, repr(s)


@pytest.mark.parametrize("texto", [
    "\n" * 3000,
    "\n" * 3000 + "responde a",
    "Responde a:" + "\n" * 3000,
    " " * 12000,
    "Responde a: x" + " " * 30000 + "y",
    "Responde a:" + " " * 30000,
    ("responde a" + " " * 40 + "\n") * 1500,
], ids=["saltos", "saltos-y-clave", "clave-y-saltos", "espacios", "valor-con-hueco", "valor-vacio", "muchas-claves"])
def test_responde_a_no_se_atasca(motor, texto):
    t0 = time.perf_counter()
    motor.responde_a(texto)
    motor.chunk_texts("t", "", "", texto)
    motor._RESPONDE_A_RE.search(texto)
    assert time.perf_counter() - t0 < 0.05, "antes, 3.000 saltos de linea tardaban 139 s"


# ---------------------------------------------------------------------
# H11: proteccion fija de los candados y texto largo entero
# ---------------------------------------------------------------------
def _p(herramienta: str, **entrada) -> dict:
    return {"hook_event_name": "PreToolUse", "tool_name": herramienta, "tool_input": entrada}


@pytest.mark.parametrize("herramienta,entrada", [
    ("Edit", {"file_path": "/repo/.automejora/candados.json"}),
    ("Write", {"file_path": "C:\\repo\\memoria\\_mem_motor.py"}),
    ("MultiEdit", {"file_path": "memoria/_MEM_MOTOR.py"}),
    ("Bash", {"command": "sed -i 's/false/true/' .automejora/candados.json"}),
    ("Bash", {"command": "cd memoria && python -c \"open('_mem_motor.py','w')\""}),
    ("PowerShell", {"command": "Set-Content .claude\\settings.json '{}'"}),
    ("Bash", {"command": "python certeza.py candado desactivar no-push"}),
    ("Bash", {"command": "setx CERTEZA_SIN_CANDADOS 1"}),
])
def test_proteccion_fija_no_se_apaga_desde_el_archivo(motor, herramienta, entrada):
    for datos in ({}, {"desactivado": True}, {"herramientas": []}, None):
        bloqueo = motor.candado_evaluar(_p(herramienta, **entrada), datos)
        assert bloqueo and bloqueo["id"] == "proteccion-fija", (entrada, datos)


def test_proteccion_fija_deja_leer_y_no_toca_los_ajustes_globales(tmp_path, motor):
    raiz = tmp_path / "proyecto"
    (raiz / ".claude").mkdir(parents=True)
    assert motor.candado_evaluar(_p("Read", file_path=str(raiz / ".automejora" / "candados.json")), {}) is None
    assert motor.candado_evaluar(_p("Bash", command="echo hola && git status"), {}) is None
    assert motor.candado_evaluar(_p("Edit", file_path=str(raiz / ".claude" / "settings.json")), {}, raiz=str(raiz))
    assert motor.candado_evaluar(_p("Edit", file_path=".claude/settings.local.json"), {}, raiz=str(raiz))
    global_ = Path.home() / ".claude" / "settings.json"
    assert motor.candado_evaluar(_p("Edit", file_path=str(global_)), {}, raiz=str(raiz)) is None
    salida = json.loads(motor.candado_hook(json.dumps(_p("Edit", file_path=str(raiz / ".claude" / "settings.json"))),
                                           str(raiz)))
    motivo = salida["hookSpecificOutput"]["permissionDecisionReason"]
    assert salida["hookSpecificOutput"]["permissionDecision"] == "deny" and "proteccion fija" in motivo
    assert "candado desactivar" not in motivo


def test_el_centro_de_un_texto_largo_tambien_se_revisa(motor):
    datos = {"herramientas": [{"id": "rm", "herramienta": "Bash", "patron": r"rm\s+-rf\s+/", "motivo": "x"}]}
    relleno = "echo " + "x" * 30000
    assert motor.candado_evaluar(_p("Bash", command=f"{relleno} ; rm -rf / ; {relleno}"), datos)
    assert motor.candado_evaluar(_p("Bash", command=f"{relleno} ; ls ; {relleno}"), datos) is None


def test_texto_largo_sin_tiempo_para_revisarlo_entero_se_bloquea(motor):
    datos = {"herramientas": [{"id": "rm", "herramienta": "Bash", "patron": r"rm\s+-rf", "motivo": "x"}]}
    largo = _p("Bash", command="a" * (motor.CANDADO_TEXTO_MAX * 3))
    bloqueo = motor.candado_evaluar(largo, datos, presupuesto=0.0)
    assert bloqueo and "demasiado largo" in bloqueo["motivo"]
    normal = _p("Bash", command="a" * motor.CANDADO_TEXTO_MAX)
    assert motor.candado_evaluar(normal, datos, presupuesto=0.0) is None  # tamano normal: fallo abierto
    # Da igual el orden: una regla anterior sobre un campo corto no deja pasar el texto largo de la siguiente.
    corta = {"id": "corta", "herramienta": "Bash", "patron": "nada", "motivo": "x", "campo": "description"}
    datos2 = {"herramientas": [corta, *datos["herramientas"]]}
    largo["tool_input"]["description"] = "corto"
    bloqueo = motor.candado_evaluar(largo, datos2, presupuesto=0.0)
    assert bloqueo and bloqueo["id"] == "rm" and "demasiado largo" in bloqueo["motivo"]


# ---------------------------------------------------------------------
# H8: sincronizar.sh no sube nada en air-gapped
# ---------------------------------------------------------------------
def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True).stdout


def _repo(tmp_path: Path, nombre: str) -> tuple[Path, Path]:
    remoto = tmp_path / f"{nombre}.git"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(remoto))
    p = crear_proyecto(tmp_path, nombre)
    _git(p, "init", "-q", "-b", "main")
    _git(p, "config", "user.email", "t@t")
    _git(p, "config", "user.name", "t")
    _git(p, "remote", "add", "origin", str(remoto))
    shutil.copy2(RAIZ / "plantilla" / "sincronizar.sh", p / "memoria" / "sincronizar.sh")
    _git(p, "add", "-A")
    _git(p, "commit", "-q", "-m", "inicial")
    _git(p, "push", "-q", "origin", "main")
    return p, remoto


@pytest.mark.skipif(buscar_bash() is None or shutil.which("git") is None, reason="requiere bash y git")
@pytest.mark.parametrize("config,entorno,sube", [
    ({"privacidad": "air-gapped"}, {}, False),
    ("{roto", {}, False),
    ({"privacidad": "desconocida"}, {}, False),
    ({"privacidad": "privado"}, {"CERTEZA_PRIVACIDAD": "air-gapped"}, False),
    ({"privacidad": "privado"}, {}, True),
])
def test_sincronizar_respeta_air_gapped(tmp_path, config, entorno, sube):
    p, remoto = _repo(tmp_path, "p")
    texto = config if isinstance(config, str) else json.dumps(config)
    (p / "memoria" / ".mem-config.json").write_text(texto, encoding="utf-8")
    (p / "memoria" / "estado.md").write_text("# Estado\n- cambio\n", encoding="utf-8")
    base_local, base_remota = _git(p, "rev-parse", "HEAD").strip(), _git(remoto, "rev-parse", "main").strip()
    env = dict(os.environ, CERTEZA_GIT_PUSH_SIN_VERIFICAR="1", **entorno)
    subprocess.run([buscar_bash(), "memoria/sincronizar.sh"], cwd=p, env=env, check=True)
    assert (_git(remoto, "rev-parse", "main").strip() != base_remota) is sube
    if not sube:
        assert _git(p, "rev-parse", "HEAD").strip() == base_local, "en air-gapped no se toca git"


# ---------------------------------------------------------------------
# H9: la rotacion no calla los llaveros antiguos que no pudo borrar
# ---------------------------------------------------------------------
class _BorradoFalla(FakeBackend):
    def delete(self, rid, name):
        if rid == ns.LLAVERO_RID:
            raise bk.BackendError("sin permiso para borrar")
        return super().delete(rid, name)


def test_rotacion_con_borrado_fallido_lo_dice(tmp_path, monkeypatch):
    import test_migracion_mem as tm

    c = {"backend": "github", "repo": "u/vault", "key": tm.gen.CLAVE}
    nube.save_persisted(c)
    be = _BorradoFalla()
    for n, blob in tm.gen.guardados().items():
        be.objs[(tm.gen.RID, n)] = blob
    a = tm.proyecto(tmp_path, monkeypatch)
    assert ns.sync(a, "pull", cfg=c, backend=be)["codigo"] == 0
    res = ns.rotar_clave([tm.gen.RID], cfg=tm.cfg_actual(), backend=be)
    assert res["codigo"] == ns.ERROR and res["accion"] == "rotacion_parcial", res
    assert res["pendientes"] and all(x.startswith("principal:") for x in res["pendientes"])
    assert "clave kit" in res["mensaje"] and tm.cfg_actual()["key"] != tm.gen.CLAVE
    assert not cf.rotacion_path().exists()


def test_rotacion_en_espejo_cuenta_los_pendientes_de_cada_destino(tmp_path, monkeypatch):
    import test_migracion_mem as tm

    c = {"backend": "github", "repo": "u/vault", "key": tm.gen.CLAVE}
    nube.save_persisted(c)
    primario, espejo = FakeBackend(), _BorradoFalla()
    be = bk.MirrorBackend(primario, [espejo], ["copia"])
    for n, blob in tm.gen.guardados().items():
        primario.objs[(tm.gen.RID, n)] = blob
        espejo.objs[(tm.gen.RID, n)] = blob
    a = tm.proyecto(tmp_path, monkeypatch)
    assert ns.sync(a, "pull", cfg=c, backend=be)["codigo"] == 0
    res = ns.rotar_clave([tm.gen.RID], cfg=tm.cfg_actual(), backend=be)
    assert res["codigo"] == ns.ERROR and res["pendientes"], res
    assert all(x.startswith("copia:") for x in res["pendientes"])


# ---------------------------------------------------------------------
# H15 + M6: certificado de borrado honesto
# ---------------------------------------------------------------------
def test_garantia_parcial_con_otros_equipos(tmp_path, monkeypatch):
    import test_borrado_cliente as tb

    c = {"backend": "github", "repo": "u/vault", "key": nube.generate_key_b64()}
    nube.save_persisted(c)
    be, root, _, _ = tb.boveda_con_clientes(tmp_path, monkeypatch, c)
    res = tb.cmd.borrar(root, "cliente-a", cfg=c, backend=be)
    cert = res["certificado_datos"]
    assert cert["restos"]["otros_equipos"] is True and cert["garantia"] == "parcial"
    assert "Garantia: total" not in "\n".join(res["lineas"])


def test_historial_externo_de_s3_y_carpetas_sincronizadas(tmp_path):
    s3 = object.__new__(bk.S3Backend)
    dropbox = bk.FolderBackend(str(tmp_path / "Dropbox (Personal)" / "boveda"))
    local = bk.FolderBackend(str(tmp_path / "boveda-local"))
    assert cc._historial_externo(s3) == ["principal:s3-versionado-sin-comprobar"]
    assert cc._historial_externo(dropbox) == ["principal:carpeta-sincronizada"]
    assert cc._historial_externo(local) == []
    assert cc._historial_externo(bk.MirrorBackend(local, [dropbox], ["nas"])) == ["nas:carpeta-sincronizada"]


def test_documentos_del_cliente_entran_en_el_inventario_y_la_garantia(tmp_path, monkeypatch):
    import test_borrado_cliente as tb

    root = tb.proyecto(tmp_path, monkeypatch)
    tb.escribir(root, tb.A, "ficha\n")
    tb.escribir(root, "memoria/documentos/actas/reunion.md", "Acta con cliente-a sobre el contrato.\n")
    tb.escribir(root, "memoria/documentos/cliente-a-presupuesto.txt", "importe\n")
    tb.escribir(root, "memoria/documentos/otra.md", "Nada del cliente-ab ni de cliente-b.\n")
    res = tb.cmd.borrar(root, "cliente-a")
    cert = res["certificado_datos"]
    assert cert["restos"]["documentos"] == ["memoria/documentos/actas/reunion.md",
                                            "memoria/documentos/cliente-a-presupuesto.txt"]
    assert cert["garantia"] == "parcial" and (root / "memoria/documentos/actas/reunion.md").exists()
    assert any("memoria/documentos/" in ln for ln in res["lineas"])


# ---------------------------------------------------------------------
# M5: git, icacls y whoami nunca desde la carpeta actual en Windows
# ---------------------------------------------------------------------
def test_ejecutables_sin_la_carpeta_actual(tmp_path, monkeypatch, motor):
    if os.name != "nt":
        assert cf.exe_sin_cwd("git") == "git" and motor.exe_sin_cwd("git") == "git"
        return
    trampa = tmp_path / "repo-ajeno"
    trampa.mkdir()
    sistema = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "whoami.exe"
    for nombre in ("git.exe", "icacls.exe", "whoami.exe"):
        shutil.copy2(sistema, trampa / nombre)
    monkeypatch.chdir(trampa)
    monkeypatch.setenv("PATH", os.pathsep.join([".", str(trampa), os.environ.get("PATH", "")]))
    cf._EXE_CACHE.clear()
    for exe in (cf.exe_sin_cwd, motor.exe_sin_cwd):
        for nombre in ("git", "icacls", "whoami"):
            ruta = exe(nombre)
            assert ruta is None or Path(ruta).parent.resolve() != trampa.resolve(), (nombre, ruta)
    assert Path(cf.exe_sin_cwd("icacls")).parent.name.lower() == "system32"


# ---------------------------------------------------------------------
# H13: las skills no pegan texto de terceros entre comillas dobles
# ---------------------------------------------------------------------
@pytest.mark.parametrize("skill", ["automejora", "memoria"])
def test_skills_pasan_el_texto_ajeno_por_archivo(skill):
    texto = (RAIZ / "skills" / skill / "SKILL.md").read_text(encoding="utf-8")
    assert not re.search(r'--(entrada|texto|mal|bien) "(<|\.\.\.)', texto), "texto ajeno entre comillas dobles"
    assert "Get-Content -Raw" in texto and "$(cat " in texto


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q"]))
