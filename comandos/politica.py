"""`certeza politica`: ver, fijar y comprobar la privacidad del proyecto (air-gapped, privado o equipo).

La garantia esta en motor/politica.py: este comando solo la ensena, cambia la clave `privacidad` de
memoria/.mem-config.json y prueba en vivo que la guarda de red de air-gapped esta puesta.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from comandos import i18n, raiz

MODOS = ("air-gapped", "privado", "equipo")

MENSAJES_POLITICA = {
    "es": {
        "politica.ayuda": "Privacidad del proyecto: ver, fijar (air-gapped, privado, equipo) o comprobar la guarda",
        "politica.modo": "Privacidad: {nivel} (origen: {origen}).",
        "politica.variable": "CERTEZA_PRIVACIDAD={valor} en este entorno: manda el modo más estricto.",
        "politica.air-gapped": "air-gapped: nada sale del equipo. Solo 127.0.0.1, ::1 y localhost; sin nube, sin "
                               "git fetch/pull/push, sin gh, curl ni wget y sin descargas de modelos.",
        "politica.privado": "privado: nube solo cifrada de extremo a extremo ({backends}); 'servidor' bloqueado.",
        "politica.equipo": "equipo: nube cifrada y también el backend 'servidor' ({backends}).",
        "politica.sin_memoria": "[ERROR] {carpeta} no tiene memoria/. Móntala con: certeza montar \"{carpeta}\"",
        "politica.config_rota": "[ERROR] memoria/.mem-config.json no es un objeto JSON válido; arréglalo antes de "
                                "fijar la privacidad (no se ha tocado).",
        "politica.falta_modo": "[ERROR] Indica el modo: certeza politica fijar air-gapped|privado|equipo",
        "politica.fijada": "[OK] Privacidad de {carpeta}: {nivel}. Se aplica en cada orden desde ahora.",
        "politica.mas_estricta": "[AVISO] En este entorno sigue mandando {nivel} (CERTEZA_PRIVACIDAD).",
        "politica.ok": "[OK] {detalle}",
        "politica.fallo": "[FALLO] {detalle}",
        "politica.chk_dns": "La resolución DNS externa queda bloqueada.",
        "politica.chk_conexion": "La conexión a una dirección externa queda bloqueada.",
        "politica.chk_git": "git push, git fetch, gh y curl quedan bloqueados; git status sigue permitido.",
        "politica.chk_local": "La conexión al propio equipo (127.0.0.1, worker semántico) funciona.",
        "politica.chk_guarda": "Guarda de red instalada en este proceso.",
        "politica.chk_backend": "Backend 'servidor': {estado}.",
        "politica.bloqueado": "bloqueado",
        "politica.permitido": "permitido",
        "politica.sin_guarda": "El modo {nivel} permite red: no hace falta guarda de sockets.",
    },
    "en": {
        "politica.ayuda": "Project privacy: show, set (air-gapped, privado, equipo) or check the guard",
        "politica.modo": "Privacy: {nivel} (source: {origen}).",
        "politica.variable": "CERTEZA_PRIVACIDAD={valor} in this environment: the strictest mode wins.",
        "politica.air-gapped": "air-gapped: nothing leaves this machine. Only 127.0.0.1, ::1 and localhost; no cloud, "
                               "no git fetch/pull/push, no gh, curl or wget and no model downloads.",
        "politica.privado": "privado: end-to-end encrypted cloud only ({backends}); 'servidor' blocked.",
        "politica.equipo": "equipo: encrypted cloud and the 'servidor' backend too ({backends}).",
        "politica.sin_memoria": "[ERROR] {carpeta} has no memoria/. Set it up with: certeza init \"{carpeta}\"",
        "politica.config_rota": "[ERROR] memoria/.mem-config.json is not a valid JSON object; fix it before setting "
                                "the privacy mode (left untouched).",
        "politica.falta_modo": "[ERROR] Give the mode: certeza politica fijar air-gapped|privado|equipo",
        "politica.fijada": "[OK] Privacy of {carpeta}: {nivel}. It applies to every command from now on.",
        "politica.mas_estricta": "[WARNING] In this environment {nivel} still wins (CERTEZA_PRIVACIDAD).",
        "politica.ok": "[OK] {detalle}",
        "politica.fallo": "[FAIL] {detalle}",
        "politica.chk_dns": "External DNS resolution is blocked.",
        "politica.chk_conexion": "Connections to external addresses are blocked.",
        "politica.chk_git": "git push, git fetch, gh and curl are blocked; git status is still allowed.",
        "politica.chk_local": "Connections to this machine (127.0.0.1, semantic worker) work.",
        "politica.chk_guarda": "Network guard installed in this process.",
        "politica.chk_backend": "'servidor' backend: {estado}.",
        "politica.bloqueado": "blocked",
        "politica.permitido": "allowed",
        "politica.sin_guarda": "Mode {nivel} allows network: no socket guard is needed.",
    },
}
for _lang, _msgs in MENSAJES_POLITICA.items():
    i18n.MENSAJES.setdefault(_lang, {}).update(_msgs)


def registrar(sub) -> None:
    p = sub.add_parser("politica", aliases=["policy"], help=i18n.t("politica.ayuda"))
    p.add_argument("accion", choices=["ver", "fijar", "comprobar"])
    p.add_argument("modo", nargs="?", choices=MODOS, default=None)
    p.add_argument("--carpeta", default=".", help="Proyecto con memoria/ (por defecto, la carpeta actual)")
    p.add_argument("--json", action="store_true")


def ejecutar(args) -> None:
    m = raiz().motor()
    carpeta = Path(args.carpeta).resolve()
    if args.accion == "fijar":  # solo escribe en la carpeta indicada: nunca sube a buscar otro proyecto
        sys.exit(_fijar(m, carpeta.parent if carpeta.name == "memoria" else carpeta, args.modo, args.json))
    root = m.find_project_root(carpeta)
    if args.accion == "ver":
        _salir(_ver(m, root), args.json, 0)
    res = comprobar(m, root)
    _salir(res, args.json, 0 if res["ok"] else 1)


def _salir(res: dict, como_json: bool, codigo: int) -> None:
    if como_json:
        print(json.dumps(res, ensure_ascii=False, indent=1))
    else:
        for linea in res.get("lineas", []):
            print(linea)
    sys.exit(codigo)


def _ver(m, root: Path) -> dict:
    inf = m.politica_informe(root)
    lineas = [i18n.t("politica.modo", nivel=inf["modo"], origen=inf["origen"])]
    if inf["variable"]:
        lineas.append(i18n.t("politica.variable", valor=inf["variable"]))
    lineas.append(i18n.t(f"politica.{inf['modo']}", backends=", ".join(inf["backends_permitidos"])))
    return {**inf, "carpeta": str(root), "lineas": lineas}


def _fijar(m, root: Path, modo: str | None, como_json: bool) -> int:
    def fallo(clave: str, codigo: int) -> int:
        texto = i18n.t(clave, carpeta=root)
        print(json.dumps({"ok": False, "error": texto}, ensure_ascii=False) if como_json else texto)
        return codigo

    if not modo:
        return fallo("politica.falta_modo", 2)
    if not (root / "memoria").is_dir():
        return fallo("politica.sin_memoria", 2)
    ruta = root / "memoria" / ".mem-config.json"
    cfg: dict = {}
    if ruta.exists():
        try:
            cfg = json.loads(ruta.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            cfg = None  # type: ignore[assignment]
        if not isinstance(cfg, dict):
            return fallo("politica.config_rota", 1)
    cfg["privacidad"] = modo
    m.write_atomic(ruta, json.dumps(cfg, ensure_ascii=False, indent=2) + "\n")
    efectivo = m.politica_mas_estricto(modo, m.politica_variable_externa())
    lineas = [i18n.t("politica.fijada", carpeta=root, nivel=modo)]
    if efectivo != modo:
        lineas.append(i18n.t("politica.mas_estricta", nivel=efectivo))
    if como_json:
        print(json.dumps({"ok": True, "carpeta": str(root), "privacidad": modo, "modo_efectivo": efectivo},
                         ensure_ascii=False))
    else:
        print("\n".join(lineas))
    return 0


def comprobar(m, root: Path) -> dict:
    """Prueba en vivo la politica en este proceso. Nunca sale a la red: las pruebas externas usan direcciones
    literales (sin DNS) y solo se lanzan si la guarda esta puesta; si no lo esta, falla sin probar."""
    modo = m.politica_activar(root)
    checks: list[tuple[str, bool]] = []
    if modo == "air-gapped":
        guarda = m.politica_guarda_activa()
        checks.append(("politica.chk_guarda", guarda))
        if guarda:
            checks.append(("politica.chk_dns",
                           _bloquea(m, lambda: __import__("socket").getaddrinfo("example.com", 443))))
            checks.append(("politica.chk_conexion",
                           _bloquea(m, lambda: __import__("socket").create_connection(("192.0.2.1", 9), timeout=0.01))))
            git_ok = all(m.politica_comando_de_red(c) for c in (["git", "push"], ["git", "fetch"], ["gh", "api"],
                                                               ["curl", "x"])) \
                and not m.politica_comando_de_red(["git", "status"])
            checks.append(("politica.chk_git", git_ok and _bloquea(m, lambda: m.politica_comprobar_subproceso(
                ["git", "push"]))))
            checks.append(("politica.chk_local", _loopback_funciona()))
    else:
        checks.append(("politica.sin_guarda", True))
    servidor_bloqueado = _bloquea(m, lambda: m.politica_comprobar_backend("servidor"))
    checks.append(("politica.chk_backend", servidor_bloqueado == (modo != "equipo")))
    lineas = []
    for clave, ok in checks:
        detalle = i18n.t(clave, nivel=modo, estado=i18n.t("politica.bloqueado" if servidor_bloqueado
                                                           else "politica.permitido"))
        lineas.append(i18n.t("politica.ok" if ok else "politica.fallo", detalle=detalle))
    return {"modo": modo, "carpeta": str(root), "ok": all(ok for _, ok in checks),
            "comprobaciones": {clave.split(".", 1)[1]: ok for clave, ok in checks}, "lineas": lineas}


def _bloquea(m, fn) -> bool:
    try:
        fn()
    except m.politica_ErrorRed:
        return True
    except OSError:
        return False
    return False


def _loopback_funciona() -> bool:
    import socket

    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as srv:
            srv.bind(("127.0.0.1", 0))
            srv.listen(1)
            with socket.create_connection(srv.getsockname(), timeout=2):
                return True
    except OSError:
        return False
