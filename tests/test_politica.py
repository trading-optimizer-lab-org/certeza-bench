"""F29: politica de privacidad por codigo (motor/politica.py, comandos/politica.py).

Cada prueba deja `socket`, `subprocess` y CERTEZA_PRIVACIDAD como estaban (fixture `politica_limpia`).
La trampa `espia` va por debajo de la guarda: si la guarda deja pasar UN intento de salir a la red, lo apunta
(y lo corta, para que nada llegue a salir).
"""
from __future__ import annotations

import importlib.util
import json
import os
import socket
import subprocess
import sys
import threading

import pytest

from conftest import RAIZ, crear_proyecto, nota

ENV = "CERTEZA_PRIVACIDAD"


@pytest.fixture(autouse=True)
def politica_limpia(monkeypatch, motor):
    monkeypatch.delenv(ENV, raising=False)
    motor.politica_desactivar()
    yield
    motor.politica_desactivar()  # antes de que monkeypatch deshaga la trampa y el sin_red de conftest
    assert not getattr(socket.socket.connect, "_politica", False)
    assert not getattr(socket.getaddrinfo, "_politica", False)
    assert not getattr(subprocess.Popen, "_politica", False)


def _proyecto(tmp_path, modo: str | None, nombre: str = "proyecto"):
    root = crear_proyecto(tmp_path, nombre)
    if modo:
        cfg_p = root / "memoria" / ".mem-config.json"
        cfg = json.loads(cfg_p.read_text(encoding="utf-8"))
        cfg["privacidad"] = modo
        cfg_p.write_text(json.dumps(cfg), encoding="utf-8")
    nota(root, "clientes.md", "# Clientes\n\n## Tarifa\nLa tarifa de Lumbre es de 40 euros la hora.\n")
    return root


@pytest.fixture
def espia(monkeypatch, motor):
    """Trampa por debajo de la guarda: apunta cualquier intento externo (socket o programa de red) y lo corta."""
    intentos: list = []
    lanzados: list = []
    real = {"connect": socket.socket.connect, "connect_ex": socket.socket.connect_ex,
            "create_connection": socket.create_connection, "getaddrinfo": socket.getaddrinfo}

    def externo(host) -> bool:
        return not motor.politica_direccion_local(host)

    def connect(self, address):
        if self.family in (socket.AF_INET, socket.AF_INET6) and externo(address[0]):
            intentos.append(("connect", address))
            raise OSError("espia: conexion externa")
        return real["connect"](self, address)

    def connect_ex(self, address):
        if self.family in (socket.AF_INET, socket.AF_INET6) and externo(address[0]):
            intentos.append(("connect_ex", address))
            raise OSError("espia: conexion externa")
        return real["connect_ex"](self, address)

    def create_connection(address, *a, **kw):
        if externo(address[0]):
            intentos.append(("create_connection", address))
            raise OSError("espia: conexion externa")
        return real["create_connection"](address, *a, **kw)

    def getaddrinfo(host, *a, **kw):
        if externo(host):
            intentos.append(("getaddrinfo", host))
            raise OSError("espia: dns externo")
        return real["getaddrinfo"](host, *a, **kw)

    class Popen(subprocess.Popen):
        def __init__(self, args, *a, **kw):
            lanzados.append((args, kw.get("env")))
            if motor.politica_comando_de_red(args):
                intentos.append(("popen", args))
                raise OSError("espia: programa de red")
            super().__init__(args, *a, **kw)

    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket.socket, "connect_ex", connect_ex)
    monkeypatch.setattr(socket, "create_connection", create_connection)
    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    monkeypatch.setattr(subprocess, "Popen", Popen)
    return {"intentos": intentos, "lanzados": lanzados}


def _servidor_local():
    """Socket que escucha en 127.0.0.1 (como el worker semantico) y contesta 'ok' a una conexion."""
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)

    def atender():
        conn, _ = srv.accept()
        with conn:
            conn.sendall(b"ok")

    threading.Thread(target=atender, daemon=True).start()
    return srv


# ---------------------------------------------------------------------
# Modo: lectura, el mas estricto gana y falla cerrado
# ---------------------------------------------------------------------
def test_modo_por_defecto_es_privado_y_sin_guarda(tmp_path, motor):
    root = _proyecto(tmp_path, None)
    assert motor.politica_modo_proyecto(root) == ("privado", "por defecto")
    assert motor.politica_activar(root) == "privado"
    assert not motor.politica_guarda_activa()
    assert ENV not in os.environ


@pytest.mark.parametrize("valor, esperado", [
    ("air-gapped", ("air-gapped", "proyecto")), ("equipo", ("equipo", "proyecto")),
    ("Privado", ("privado", "proyecto")),
    ("abierto", ("air-gapped", "valor desconocido")), (7, ("air-gapped", "valor desconocido")),
])
def test_modo_del_proyecto_y_valores_desconocidos_fallan_cerrado(tmp_path, motor, valor, esperado):
    root = _proyecto(tmp_path, None)
    cfg_p = root / "memoria" / ".mem-config.json"
    cfg_p.write_text(json.dumps({"privacidad": valor}), encoding="utf-8")
    assert motor.politica_modo_proyecto(root) == esperado


def test_config_danado_vale_air_gapped(tmp_path, motor):
    root = _proyecto(tmp_path, None)
    (root / "memoria" / ".mem-config.json").write_text("{roto", encoding="utf-8")
    assert motor.politica_modo_proyecto(root) == ("air-gapped", "config danado")


def test_la_variable_solo_endurece(tmp_path, motor, monkeypatch):
    root = _proyecto(tmp_path, "equipo")
    monkeypatch.setenv(ENV, "privado")
    assert motor.politica_modo(root) == "privado"
    root2 = _proyecto(tmp_path, "air-gapped", "otro")
    monkeypatch.setenv(ENV, "equipo")
    assert motor.politica_modo(root2) == "air-gapped"
    assert motor.politica_mas_estricto("equipo", "privado", "air-gapped") == "air-gapped"
    assert motor.politica_mas_estricto() == "privado"


def test_un_modo_activo_no_se_relaja(tmp_path, motor):
    assert motor.politica_activar(_proyecto(tmp_path, "air-gapped")) == "air-gapped"
    assert motor.politica_activar(_proyecto(tmp_path, "equipo", "otro")) == "air-gapped"
    assert motor.politica_guarda_activa()


def test_desactivar_restaura_socket_subprocess_y_entorno(tmp_path, motor):
    antes = (socket.socket.connect, socket.socket.connect_ex, socket.socket.sendto, socket.socket.bind,
             socket.create_connection, socket.getaddrinfo, subprocess.Popen, os.system)
    motor.politica_activar(_proyecto(tmp_path, "air-gapped"))
    assert os.environ[ENV] == "air-gapped"
    assert socket.socket.connect is not antes[0] and subprocess.Popen is not antes[6]
    motor.politica_desactivar()
    despues = (socket.socket.connect, socket.socket.connect_ex, socket.socket.sendto, socket.socket.bind,
               socket.create_connection, socket.getaddrinfo, subprocess.Popen, os.system)
    assert despues == antes
    assert ENV not in os.environ


# ---------------------------------------------------------------------
# air-gapped: guarda de sockets y de subprocesos
# ---------------------------------------------------------------------
def test_air_gapped_bloquea_sockets_y_dns_externos(tmp_path, motor, espia):
    motor.politica_activar(_proyecto(tmp_path, "air-gapped"))
    err = motor.politica_ErrorRed
    with pytest.raises(err, match="air-gapped"):
        socket.getaddrinfo("example.com", 443)
    with pytest.raises(err):
        socket.create_connection(("93.184.216.34", 443), timeout=0.1)
    for fam, destino in ((socket.AF_INET, ("8.8.8.8", 53)), (socket.AF_INET6, ("2001:4860:4860::8888", 53))):
        with socket.socket(fam, socket.SOCK_STREAM) as s:
            with pytest.raises(err):
                s.connect(destino)
            with pytest.raises(err):
                s.connect_ex(destino)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as u:
        with pytest.raises(err):
            u.sendto(b"x", ("1.1.1.1", 53))
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        with pytest.raises(err):
            s.bind(("0.0.0.0", 0))
    assert isinstance(err("x"), OSError)  # el codigo que ya trata "sin red" lo trata igual
    assert err.__name__ == "ErrorPoliticaRed"
    assert espia["intentos"] == []


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost"])
def test_air_gapped_deja_conectar_al_propio_equipo(tmp_path, motor, espia, host):
    motor.politica_activar(_proyecto(tmp_path, "air-gapped"))
    srv = _servidor_local()
    try:
        with socket.create_connection((host, srv.getsockname()[1]), timeout=5) as c:
            assert c.recv(2) == b"ok"
    finally:
        srv.close()
    assert socket.getaddrinfo("localhost", 80)
    assert socket.getaddrinfo("::1", 80)
    assert espia["intentos"] == []


def test_air_gapped_deja_hablar_con_el_worker_semantico_local(tmp_path, motor, espia, monkeypatch):
    """El cliente real del worker (_worker_send, con su reto HMAC) habla con un worker falso en 127.0.0.1."""
    import secrets

    motor.politica_activar(_proyecto(tmp_path, "air-gapped"))
    token = secrets.token_hex(8)
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    recibido = {}

    def atender():
        conn, _ = srv.accept()
        with conn:
            fh = conn.makefile("rb")
            nonce_c = json.loads(fh.readline())["hello"]
            nonce_s = secrets.token_hex(16)
            prueba = motor._worker_firma(token, "s", nonce_c, nonce_s)
            conn.sendall((json.dumps({"nonce": nonce_s, "proof": prueba}) + "\n").encode())
            recibido["peticion"] = json.loads(fh.readline())
            conn.sendall(b'{"ok": true, "resultado": "hola"}\n')

    threading.Thread(target=atender, daemon=True).start()
    try:
        resp = motor._worker_send({"host": "127.0.0.1", "port": srv.getsockname()[1], "token": token},
                                  {"op": "ping"}, timeout=5)
    finally:
        srv.close()
    assert resp == {"ok": True, "resultado": "hola"}
    assert recibido["peticion"]["op"] == "ping"
    assert espia["intentos"] == []


@pytest.mark.parametrize("orden, motivo", [
    (["git", "push"], "git push"), (["git", "-C", "x", "fetch", "origin"], "git fetch"), (["git", "pull"], "git pull"),
    (["git", "clone", "https://x/y"], "git clone"), (["git", "ls-remote"], "git ls-remote"),
    (["git", "remote", "update"], "git remote update"), (["C:\\Git\\cmd\\git.exe", "push"], "git push"),
    (["gh", "api", "user"], "gh"), (["/usr/bin/curl", "https://x"], "curl"), (["wget.exe", "u"], "wget"),
    ("git status && git push origin main", "git push"), ('cmd /c "curl https://x"', "curl"),
    (["bash", "-c", "gh auth token"], "gh"), (["env", "A=1", "git", "fetch"], "git fetch"),
])
def test_detector_de_comandos_de_red(motor, orden, motivo):
    assert motor.politica_comando_de_red(orden) == motivo


@pytest.mark.parametrize("orden", [
    ["git", "status"], ["git", "log", "--oneline"], ["git", "diff"], ["git", "rev-parse", "HEAD"], ["git", "remote", "-v"],
    ["git", "-C", "x", "add", "-A"], [sys.executable, "mem.py", "ask", "curl wget gh"], "git log | head",
    ["python", "-V"],
])
def test_detector_deja_los_comandos_locales(motor, orden):
    assert motor.politica_comando_de_red(orden) == ""


def test_air_gapped_bloquea_git_de_red_gh_y_curl_sin_lanzarlos(tmp_path, motor, espia):
    motor.politica_activar(_proyecto(tmp_path, "air-gapped"))
    err = motor.politica_ErrorRed
    for orden in (["git", "push"], ["git", "fetch", "--all"], ["gh", "auth", "token"], ["curl", "https://x"]):
        with pytest.raises(err, match="comando de red"):
            subprocess.run(orden, capture_output=True)
    with pytest.raises(err):
        subprocess.Popen("git pull", shell=True)
    with pytest.raises(err):
        os.system("wget https://x")
    assert espia["lanzados"] == []  # ni siquiera llegaron a la trampa: la guarda corta antes
    r = subprocess.run([sys.executable, "-c", "print('local')"], capture_output=True, text=True)
    assert r.stdout.strip() == "local"
    git = subprocess.run(["git", "--version"], capture_output=True, text=True)
    assert git.returncode == 0
    assert espia["intentos"] == []


def test_los_hijos_heredan_la_guarda_por_el_entorno(tmp_path, motor):
    """Un proceso hijo (mem.py, mcp_tools.py) instala la guarda al cargar el motor. La sonda no sale a la red:
    getaddrinfo con una direccion literal no consulta ningun DNS."""
    motor.politica_activar(_proyecto(tmp_path, "air-gapped"))
    sonda = (
        "import socket, sys\n"
        f"sys.path.insert(0, {str(RAIZ)!r})\n"
        "import registro\n"
        "m = registro.cargar_motor()\n"
        "try:\n"
        "    socket.getaddrinfo('192.0.2.1', 9)\n"
        "    print('ABIERTO')\n"
        "except m.politica_ErrorRed:\n"
        "    print('BLOQUEADO', m.politica_guarda_activa(), m.politica_modo_proceso())\n"
    )
    r = subprocess.run([sys.executable, "-c", sonda], capture_output=True, text=True, env=dict(os.environ))
    assert r.stdout.split() == ["BLOQUEADO", "True", "air-gapped"], r.stderr


# ---------------------------------------------------------------------
# air-gapped de punta a punta: arranque, ask, nube, instalar-semantico, federacion, automejora y MCP
# ---------------------------------------------------------------------
def test_air_gapped_recorrido_completo_sin_un_solo_intento_externo(tmp_path, motor, espia, monkeypatch, capsys):
    root = _proyecto(tmp_path, "air-gapped")
    err = motor.politica_ErrorRed
    # Nube configurada a proposito: en privado, el arranque lanzaria `certeza.py nube sync`.
    monkeypatch.delenv("MEM_NO_AUTO_SYNC", raising=False)
    monkeypatch.setenv("CERTEZA_GH_REPO", "dueno/boveda")
    monkeypatch.setenv("GITHUB_TOKEN", "token-de-prueba")
    monkeypatch.setenv("CERTEZA_HOME", str(RAIZ))

    # 1. arranque (hook session-start): activa la guarda y no lanza la sincronizacion.
    res = motor._arranque_con_extensiones(root)
    assert motor.politica_guarda_activa() and os.environ[ENV] == "air-gapped"
    assert not any("nube" in str(a) for a, _ in espia["lanzados"])
    assert motor.trigger_cloud_sync(root, "pull") == "" and motor.trigger_cloud_sync(root, "push") == ""
    assert isinstance(res, dict)

    # 2. ask: todo local.
    out = motor.ask(root, "tarifa de Lumbre")
    assert "40 euros" in json.dumps(out, ensure_ascii=False)

    # 3. nube: ningun backend, ni siquiera la carpeta sincronizada; la orden sale limpia con codigo 3.
    import nube
    from nube import gdrive_auth, modelos

    for cfg in ({"backend": "github", "repo": "a/b", "token": "t"}, {"backend": "carpeta", "ruta": str(tmp_path)},
                {"backend": "gdrive", "client_id": "c", "refresh_token": "r"}, {"backend": "servidor"}):
        with pytest.raises(err, match="nube"):
            nube.backend_from_config(cfg)
    with pytest.raises(err):
        gdrive_auth.alta_interactiva("cliente", abrir_navegador=False, pedir=lambda *_: "", avisar=lambda *_: None)
    with pytest.raises(err):
        gdrive_auth.canjear_codigo("c", "id", "", "v", "http://127.0.0.1:1")
    import certeza

    for argv in (["nube", "subir", "--carpeta", str(root)], ["nube", "sync", "--carpeta", str(root)],
                 ["nube", "bajar", "--carpeta", str(root)]):
        monkeypatch.setattr(sys, "argv", ["certeza", *argv])
        with pytest.raises(SystemExit) as exc:
            certeza.main()
        assert exc.value.code == 3, argv
        assert "[BLOQUEADO]" in capsys.readouterr().err

    # 4. instalar-semantico: falla antes de descargar nada.
    llamado = []
    with pytest.raises(err, match="Hugging Face"):
        modelos.install_from_hf(modelos.PROFILES[next(iter(modelos.PROFILES))][0],
                                downloader=lambda *a, **k: llamado.append(a))
    assert llamado == []
    monkeypatch.chdir(root)
    monkeypatch.setattr(sys, "argv", ["certeza", "instalar-semantico"])
    with pytest.raises(SystemExit) as exc:
        certeza.main()
    assert exc.value.code == 3
    assert "[BLOQUEADO]" in capsys.readouterr().err

    # 5. federacion: el mem.py del proyecto corre con la guarda heredada y contesta en local.
    import federacion

    espia["lanzados"].clear()
    resultado, fallo = federacion._consultar_proyecto({"ruta": str(root)}, "tarifa de Lumbre")
    assert fallo is None and "40 euros" in json.dumps(resultado, ensure_ascii=False)
    assert espia["lanzados"] and all((env or {}).get(ENV) == "air-gapped" for _, env in espia["lanzados"])

    # 6. automejora: no envia nada a Claude ni a Codex.
    spec = importlib.util.spec_from_file_location("automejora_politica", RAIZ / "automejora" / "automejora.py")
    am = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(am)
    espia["lanzados"].clear()
    for motor_ia in ("claude", "codex"):
        with pytest.raises(err, match=motor_ia):
            am.llamar_modelo("hola", motor=motor_ia)
    assert espia["lanzados"] == []

    # 7. servidor MCP: activa la politica y el hijo la hereda.
    import mcp_server

    args = mcp_server.parser().parse_args(["--carpeta", str(root)])
    srv = mcp_server.Servidor(args, 1)
    assert srv._env_hijo()[ENV] == "air-gapped"
    assert mcp_server.activar_politica(str(root)) == "air-gapped"

    assert espia["intentos"] == [], espia["intentos"]


def test_federacion_pasa_air_gapped_solo_al_proyecto_que_lo_pide(tmp_path, motor):
    root_a = _proyecto(tmp_path, "air-gapped", "a")
    root_b = _proyecto(tmp_path, None, "b")
    assert motor.politica_entorno_hijo({}, root_a) == {ENV: "air-gapped"}
    assert motor.politica_entorno_hijo({}, root_b) == {}
    assert not motor.politica_guarda_activa()  # preparar el entorno del hijo no endurece este proceso


def test_nube_todos_con_un_proyecto_air_gapped_no_sube_ninguno(tmp_path, motor, espia, monkeypatch):
    import certeza
    import registro

    root_a = _proyecto(tmp_path, "air-gapped", "a")
    root_b = _proyecto(tmp_path, None, "b")
    registro.registrar(root_a)
    registro.registrar(root_b)
    monkeypatch.chdir(root_b)
    monkeypatch.setattr(sys, "argv", ["certeza", "nube", "subir", "--todos"])
    with pytest.raises(SystemExit):
        certeza.main()
    assert motor.politica_modo_proceso() == "air-gapped"
    assert espia["intentos"] == []


# ---------------------------------------------------------------------
# privado y equipo: el backend `servidor`
# ---------------------------------------------------------------------
def test_privado_bloquea_un_backend_servidor_y_deja_los_cifrados(tmp_path, motor):
    import nube
    from nube.backends import BackendError

    motor.politica_activar(_proyecto(tmp_path, "privado"))
    assert not motor.politica_guarda_activa()
    with pytest.raises(motor.politica_ErrorRed, match="servidor"):
        nube.backend_from_config({"backend": "servidor", "url": "https://equipo.example"})
    with pytest.raises(motor.politica_ErrorRed):
        motor.politica_comprobar_backend("servidor")
    assert isinstance(nube.backend_from_config({"backend": "carpeta", "ruta": str(tmp_path / "b")}),
                      nube.FolderBackend)
    for tipo in ("github", "gdrive", "carpeta", "s3"):
        motor.politica_comprobar_backend(tipo)
    # Un espejo `servidor` se omite con aviso; el primario sigue.
    espejado = nube.backend_from_config({"backend": "carpeta", "ruta": str(tmp_path / "b"),
                                         "espejos": [{"backend": "servidor", "nombre": "central"}]})
    assert any("central" in a and "politica" in a for a in espejado.avisos)
    with pytest.raises(BackendError):  # lo de siempre sigue igual: un backend desconocido es error de config
        nube.backend_from_config({"backend": "otro"})


def test_privado_por_defecto_no_cambia_nada_de_hoy(tmp_path, motor):
    import nube

    motor.politica_activar(_proyecto(tmp_path, None))
    assert motor.politica_modo_proceso() == "privado"
    assert isinstance(nube.backend_from_config({"backend": "carpeta", "ruta": str(tmp_path / "b")}),
                      nube.FolderBackend)
    motor.politica_exigir_red("algo")  # privado no veta la red


def test_equipo_permite_el_backend_servidor(tmp_path, motor):
    import nube
    from nube.backends import BackendError

    motor.politica_activar(_proyecto(tmp_path, "equipo"))
    motor.politica_comprobar_backend("servidor")  # no lanza
    # La politica lo deja pasar: lo que responde es la fabrica de backends, no la guarda.
    with pytest.raises(BackendError) as exc:
        nube.backend_from_config({"backend": "servidor"})
    assert not isinstance(exc.value, motor.politica_ErrorRed)
    assert "URL de certeza-server" in str(exc.value)


# ---------------------------------------------------------------------
# certeza politica ver | fijar | comprobar
# ---------------------------------------------------------------------
def _cli(monkeypatch, capsys, *argv) -> tuple[int, str]:
    import certeza

    monkeypatch.setattr(sys, "argv", ["certeza", *argv])
    codigo = 0
    try:
        certeza.main()
    except SystemExit as exc:
        codigo = exc.code or 0
    return codigo, capsys.readouterr().out


def test_cli_ver_fijar_y_comprobar(tmp_path, motor, monkeypatch, capsys):
    root = _proyecto(tmp_path, None)
    codigo, out = _cli(monkeypatch, capsys, "politica", "ver", "--carpeta", str(root), "--json")
    assert codigo == 0 and json.loads(out)["modo"] == "privado" and json.loads(out)["origen"] == "por defecto"

    codigo, out = _cli(monkeypatch, capsys, "politica", "fijar", "air-gapped", "--carpeta", str(root), "--json")
    assert codigo == 0 and json.loads(out)["privacidad"] == "air-gapped"
    cfg = json.loads((root / "memoria" / ".mem-config.json").read_text(encoding="utf-8"))
    assert cfg["privacidad"] == "air-gapped" and cfg["extra_dirs"] == []  # el resto del config se conserva

    codigo, out = _cli(monkeypatch, capsys, "politica", "comprobar", "--carpeta", str(root), "--json")
    res = json.loads(out)
    assert codigo == 0 and res["ok"] and res["modo"] == "air-gapped"
    assert all(res["comprobaciones"].values()) and {"chk_dns", "chk_conexion", "chk_git", "chk_local"} <= set(
        res["comprobaciones"])
    motor.politica_desactivar()

    codigo, out = _cli(monkeypatch, capsys, "politica", "fijar", "equipo", "--carpeta", str(root))
    assert codigo == 0 and "equipo" in out
    codigo, out = _cli(monkeypatch, capsys, "politica", "comprobar", "--carpeta", str(root))
    assert codigo == 0 and "[OK]" in out and "[FALLO]" not in out


def test_cli_textos_en_ingles_y_errores(tmp_path, motor, monkeypatch, capsys):
    from comandos import i18n

    monkeypatch.setattr(i18n, "_idioma", "")  # --lang fija el idioma del proceso: se deshace al acabar
    root = _proyecto(tmp_path, "equipo")
    codigo, out = _cli(monkeypatch, capsys, "politica", "fijar", "--carpeta", str(root))
    assert codigo == 2 and "Indica el modo" in out
    sin_memoria = tmp_path / "vacia"
    sin_memoria.mkdir()
    codigo, out = _cli(monkeypatch, capsys, "politica", "fijar", "privado", "--carpeta", str(sin_memoria))
    assert codigo == 2 and "no tiene memoria/" in out
    assert not (sin_memoria / "memoria").exists()
    motor.politica_desactivar()  # cada orden real es un proceso nuevo
    codigo, out = _cli(monkeypatch, capsys, "--lang", "en", "politica", "ver", "--carpeta", str(root))
    assert codigo == 0 and "Privacy: equipo" in out


def test_cli_fijar_no_pisa_un_config_roto(tmp_path, monkeypatch, capsys):
    root = _proyecto(tmp_path, None)
    cfg_p = root / "memoria" / ".mem-config.json"
    cfg_p.write_text("[1, 2]", encoding="utf-8")
    codigo, out = _cli(monkeypatch, capsys, "politica", "fijar", "equipo", "--carpeta", str(root))
    assert codigo == 1 and "no se ha tocado" in out
    assert cfg_p.read_text(encoding="utf-8") == "[1, 2]"


def test_cli_ver_dice_cuando_manda_la_variable(tmp_path, monkeypatch, capsys):
    root = _proyecto(tmp_path, "equipo")
    monkeypatch.setenv(ENV, "air-gapped")
    codigo, out = _cli(monkeypatch, capsys, "politica", "ver", "--carpeta", str(root), "--json")
    res = json.loads(out)
    assert res["modo"] == "air-gapped" and res["modo_proyecto"] == "equipo" and res["origen"] == ENV
    assert res["variable"] == "air-gapped"
