"""certeza-server: servir la API y administrar espacios y claves.

  certeza-server servir [--host 127.0.0.1] [--puerto 8080] [--datos DIR] [--procesos N] [--proxies IP,CIDR]
  certeza-server espacio crear --nombre NOMBRE [--max-alts 2] [--pares-dia 60000] [--pares-minuto 600]
  certeza-server espacio listar
  certeza-server clave crear --espacio ID --permiso lectura|escritura|confirmar|admin [--archivo RUTA]
  certeza-server clave revocar --id ID

La clave completa solo se muestra al crearla; con --archivo se guarda en un archivo nuevo (permisos 600) y no se
imprime. En la base de control solo queda su hash scrypt. `escritura` es para agentes (lo suyo entra en cuarentena);
`confirmar`, para la persona que revisa y saca de la cuarentena lo de otros; `admin`, para quien administra el espacio.

Detras de un proxy con TLS (Caddy, Traefik o nginx), pasa su IP o su red con --proxies (o
CERTEZA_SERVER_PROXIES_CONFIABLES): solo entonces se cree `X-Forwarded-For`, y los fallos de credencial se cuentan
por la IP real de cada cliente y no por la del proxy.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path


def _datos(args) -> Path:
    return Path(args.datos or os.environ.get("CERTEZA_SERVER_DATOS") or "datos")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="certeza-server", description="Servidor opcional de certeza para varios usuarios")
    ap.add_argument("--datos", help="Carpeta de datos (CERTEZA_SERVER_DATOS); por defecto ./datos")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("servir", help="Arranca la API (uvicorn)")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--puerto", type=int, default=8080)
    s.add_argument("--procesos", type=int, default=None, help="Procesos del grupo (CERTEZA_SERVER_PROCESOS)")
    s.add_argument("--proxies", default=None,
                   help="IPs o redes de los proxies de confianza, separadas por comas (CERTEZA_SERVER_PROXIES_CONFIABLES)")
    e = sub.add_parser("espacio", help="Espacios de trabajo").add_subparsers(dest="accion", required=True)
    ec = e.add_parser("crear")
    ec.add_argument("--nombre", required=True)
    ec.add_argument("--max-alts", type=int, default=2)
    ec.add_argument("--pares-dia", type=int, default=60000)
    ec.add_argument("--pares-minuto", type=int, default=600)
    e.add_parser("listar")
    c = sub.add_parser("clave", help="Claves de API").add_subparsers(dest="accion", required=True)
    cc = c.add_parser("crear")
    cc.add_argument("--espacio", required=True)
    cc.add_argument("--permiso", choices=("lectura", "escritura", "confirmar", "admin"), required=True)
    cc.add_argument("--archivo", help="Guarda la clave en este archivo nuevo en vez de imprimirla")
    cr = c.add_parser("revocar")
    cr.add_argument("--id", required=True)
    args = ap.parse_args(argv)

    from .acceso import Control

    if args.cmd == "servir":
        import uvicorn

        from .app import Config, crear_app

        cfg = Config.desde_entorno()
        cfg.datos = _datos(args)
        if args.procesos is not None:
            cfg.procesos = args.procesos
        if args.proxies is not None:
            cfg.proxies = [x.strip() for x in args.proxies.split(",") if x.strip()]
        if args.host not in ("127.0.0.1", "::1", "localhost"):
            print("Aviso: la API sirve HTTP sin cifrar. Ponle delante un proxy con TLS (Caddy, Traefik o nginx) "
                  "antes de exponerla: las claves viajan en cada peticion.", file=sys.stderr)
            if not cfg.proxies:
                print("Aviso: sin --proxies, todos los clientes que lleguen por un proxy comparten su IP en el "
                      "limite de fallos de credencial.", file=sys.stderr)
        # proxy_headers=False: X-Forwarded-For lo lee la propia app, y solo de los proxies de --proxies.
        uvicorn.run(crear_app(cfg), host=args.host, port=args.puerto, proxy_headers=False, server_header=False)
        return 0
    control = Control(_datos(args))
    if args.cmd == "espacio" and args.accion == "crear":
        print(control.crear_espacio(args.nombre, args.max_alts, args.pares_dia, args.pares_minuto))
    elif args.cmd == "espacio":
        print(json.dumps(control.espacios(), ensure_ascii=False, indent=1))
    elif args.accion == "crear":
        clave = control.crear_clave(args.espacio, args.permiso)
        if args.archivo:
            fd = os.open(args.archivo, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(clave + "\n")
            print(f"Clave guardada en {args.archivo} (id {clave.split('_')[1]}).")
        else:
            print(clave)
    else:
        if not control.revocar(args.id):
            print("No existe esa clave.", file=sys.stderr)
            return 1
        print("Revocada.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
