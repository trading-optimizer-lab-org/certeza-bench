#!/usr/bin/env python3
"""Herramienta universal de automejora para CUALQUIER proyecto (de programación o no técnico).

Sirve tanto para:
  - Proyectos NO técnicos (correos, ofertas, informes, ventas, atención al cliente, operaciones, estudio):
    NO requiere programar evaluadores. Usa reglas fijas en texto (candados) + casos reales con
    criterios SÍ/NO evaluados automáticamente en práctica y en examen secreto.
  - Proyectos de programación o con IA dentro (asistentes, paneles internos, extensiones, etc.):
    Además de casos reales, puede ejecutar tests/comandos propios como candado y evaluador.

Comandos principales:
  python automejora.py iniciar <carpeta> [--tipo auto|general|codigo] [--objetivo "..."] [--archivo instrucciones.md]
  python automejora.py fallo   <carpeta> --entrada "..." --mal "..." --criterio "..." [--criterio "..."] [--bien "..."]
  python automejora.py estado  <carpeta>
  python automejora.py mejorar <carpeta> [--modo auto|gepa|karpathy|meta] [--vueltas 4] [--solo-comprobar]

Candados absolutos: con "absoluto": true en candados.json (o en los candados de un caso), romperlos en
cualquier caso veta la mejora entera aunque suba la media.
Bloque atribuido: si el archivo de instrucciones tiene <!-- automejora:inicio --> y <!-- automejora:fin -->,
solo se mejora y se escribe lo que hay entre ellos; el resto del archivo no se toca.

Compatibilidad con modo clásico:
  python automejora.py --config proyecto/automejora.json [--solo-comprobar]
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import registro  # noqa: E402
from evaluar import contiene, norm  # noqa: E402

AVISO_EXTERNO = (
    "AVISO: 'mejorar' envia tus instrucciones y casos a {motores} (servicio externo de pago o de tu cuenta). "
    "'iniciar', 'fallo', 'candado', 'desde-leccion' y 'estado' son 100 % locales."
)
IGNORAR_SANDBOX = shutil.ignore_patterns(
    ".git", "node_modules", ".venv", "venv", "__pycache__", ".mem", "dist", "build",
    # secretos y examen reservado: nunca entran en la copia donde corren los comandos
    ".env", ".env.*", "*.pem", "*.key", "*.p12", "*.pfx", "id_rsa*", "id_ed25519*", "id_ecdsa*",
    "casos_secretos.json",
)
CAMPOS_COMANDO = ("bloqueo", "comando_evaluar", "comando_oculto")
AYUDA_CONFIAR = ("Da por buenos los comandos nuevos del config (bloqueo, comando_evaluar, comando_oculto) "
                 "sin preguntar. Úsalo solo si el config es tuyo.")
GITIGNORE_AUTO = (
    "# Casos reales, historial y configuracion local de automejora: datos privados, fuera de git.\n"
    "*\n!.gitignore\n!instrucciones.md\n"
)


def escribir_atomico(path: Path, texto: str) -> None:
    registro.cargar_motor().write_atomic(Path(path), texto)


def _candado(dir_auto: Path):
    return registro.cargar_motor().FileLock(Path(dir_auto) / "casos.lock", timeout=30)


def sumar_costes(*costes):
    """Suma costes conocidos; si alguno es desconocido (None), el total tambien lo es."""
    if any(c is None for c in costes):
        return None
    return round(sum(costes), 5)


def fmt_coste(c) -> str:
    return "desconocido" if c is None else f"${c:.2f}"

ENTORNO_LIMPIO = dict(
    os.environ,
    CLAUDE_CODE_DISABLE_CLAUDE_MDS="1",
    CLAUDE_CODE_DISABLE_AUTO_MEMORY="1",
)

MARCADORES_CODIGO = {
    "package.json", "pyproject.toml", "requirements.txt", "Cargo.toml",
    "go.mod", "pom.xml", "Makefile", "tsconfig.json", "pytest.ini",
}


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def _huella_comando(cwd: Path, cmd: str) -> str:
    return hashlib.sha256(f"{Path(cwd).resolve()}\n{cmd}".encode("utf-8")).hexdigest()


def confirmar_comandos(cfg: dict, cwd: Path, dir_auto: Path, confiar: bool = False) -> None:
    """Un comando del config solo se ejecuta si ya se confirmo en este proyecto (huella en .automejora/).

    La primera vez se pide confirmacion en consola o el flag --confiar-comandos. Sin consola y sin
    flag no se ejecuta nada y se explica por que.
    """
    path = Path(dir_auto) / "comandos_confiados.json"
    conocidos = set(json.loads(path.read_text(encoding="utf-8-sig"))) if path.exists() else set()
    nuevos = [(k, cfg[k]) for k in CAMPOS_COMANDO if cfg.get(k) and _huella_comando(cwd, cfg[k]) not in conocidos]
    if not nuevos:
        return
    for campo, cmd in nuevos:
        if confiar:
            ok = True
        elif sys.stdin is not None and sys.stdin.isatty():
            resp = input(f"El config pide ejecutar en la consola ('{campo}'):\n  {cmd}\nLo permites? [s/N] ")
            ok = resp.strip().lower() in ("s", "si", "sí", "y", "yes")
        else:
            ok = False
        if not ok:
            raise ValueError(
                f"Comando nuevo sin confirmar en '{campo}': {cmd}\n"
                "No se ha ejecutado nada. Revisa que el comando es tuyo y repite en una consola interactiva "
                "para confirmarlo, o con --confiar-comandos.")
        conocidos.add(_huella_comando(cwd, cmd))
    escribir_atomico(path, json.dumps(sorted(conocidos), indent=2) + "\n")


TIEMPO_COMANDO_S = 1800  # un comando del config colgado (p. ej. esperando teclado) no bloquea `mejorar`
TIEMPO_MODELO_S = 900


def _matar_arbol(p: subprocess.Popen) -> None:
    """Con shell=True matar solo el proceso deja vivos a sus hijos (y con ellos la salida abierta)."""
    if os.name == "nt":
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)], capture_output=True)
    else:
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except OSError:
            pass


def _correr(cmd, limite: float, *, shell: bool = False, cwd=None, entrada: str | None = None, env=None):
    """Ejecuta y espera con tiempo maximo. Si se agota, o si el usuario pulsa Ctrl+C, se mata el arbol
    entero: `subprocess.run(timeout=...)` solo mata el proceso y espera a los hijos que tengan la salida
    abierta. Devuelve (codigo, salida, error, agotado)."""
    grupo = {} if os.name == "nt" else {"start_new_session": True}  # taskkill /T no necesita grupo propio
    p = subprocess.Popen(cmd, cwd=cwd, shell=shell, env=env,
                         stdin=subprocess.PIPE if entrada is not None else subprocess.DEVNULL,
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
                         errors="replace", **grupo)
    try:
        out, err = p.communicate(input=entrada, timeout=limite)
    except subprocess.TimeoutExpired:
        _matar_arbol(p)
        out, err = p.communicate()
        return 124, out or "", err or "", True
    except BaseException:
        _matar_arbol(p)
        raise
    return p.returncode, out or "", err or "", False


def ejecutar_comando(cmd, cwd, tiempo: float | None = None):
    limite = tiempo or TIEMPO_COMANDO_S
    rc, out, err, agotado = _correr(cmd, limite, shell=True, cwd=cwd)
    if agotado:
        return 124, out.strip(), f"El comando superó el tiempo máximo ({int(limite)} s) y se cortó."
    return rc, out.strip(), err.strip()


def llamar_modelo(prompt, motor="claude", modelo="sonnet", esfuerzo="high"):
    """Llama a Claude Code o Codex sin herramientas (puro texto)."""
    registro.cargar_motor().politica_exigir_red(f"el envio de instrucciones y casos a {motor}")  # air-gapped
    if motor == "codex":
        cmd = [
            shutil.which("codex") or "codex", "exec",
            "--skip-git-repo-check", "--ephemeral", "--json",
            "-m", modelo, "-c", f"model_reasoning_effort={esfuerzo}", "-",
        ]
        _, salida, error, agotado = _correr(cmd, TIEMPO_MODELO_S, entrada=prompt, env=os.environ)
        if agotado:
            raise RuntimeError(f"Codex no respondió en {TIEMPO_MODELO_S} s")
        texto = ""
        for linea in salida.splitlines():
            try:
                d = json.loads(linea)
            except ValueError:
                continue
            it = d.get("item", {})
            if d.get("type") == "item.completed" and it.get("type") == "agent_message":
                texto = it.get("text") or ""
        if not texto:
            raise RuntimeError(f"Codex no devolvió texto: {error[:300]}")
        return texto.strip(), None  # Codex no informa del coste: desconocido, no 0

    cmd = [
        shutil.which("claude") or "claude", "-p",
        "--model", modelo,
        "--effort", esfuerzo,
        "--setting-sources", "project",
        "--strict-mcp-config",
        "--tools", "",
        "--no-session-persistence",
        "--output-format", "json",
    ]
    ultimo_err = ""
    for _ in range(3):
        rc, salida, error, agotado = _correr(cmd, TIEMPO_MODELO_S, entrada=prompt, env=ENTORNO_LIMPIO)
        if agotado:
            ultimo_err = f"sin respuesta en {TIEMPO_MODELO_S} s"
            continue
        ultimo_err = (error or salida or "")[:300]
        if rc == 0 and salida.strip():
            try:
                d = json.loads(salida)
            except ValueError:
                d = None
            if isinstance(d, dict) and d.get("is_error"):
                ultimo_err = f"is_error: {str(d.get('result') or d.get('subtype') or '')[:280]}"
            elif isinstance(d, dict):
                coste = d.get("total_cost_usd")
                return (d.get("result") or "").strip(), (float(coste) if coste is not None else None)
        time.sleep(5)
    raise RuntimeError(f"Claude falló: {ultimo_err}")


def extraer_bloque(texto, etiqueta):
    m = re.search(rf"<{etiqueta}>(.*?)</{etiqueta}>", texto, re.S)
    return m.group(1).strip() if m else ""


def extraer_json(texto):
    """Extrae el primer objeto JSON válido dentro de una respuesta de texto."""
    texto = texto.strip()
    if texto.startswith("{"):
        try:
            return json.loads(texto)
        except ValueError:
            pass
    m = re.search(r"\{.*\}", texto, re.S)
    if m:
        try:
            return json.loads(m.group(0))
        except ValueError:
            pass
    return None


# =====================================================================
# CAPA 1: CANDADOS FIJOS (código y/o reglas de texto sin tokens)
# =====================================================================

def comprobar_bloqueo_comando(cfg, cwd):
    bloqueo = cfg.get("bloqueo")
    if not bloqueo:
        return True, "sin comando de bloqueo"
    rc, out, err = ejecutar_comando(bloqueo, cwd, cfg.get("tiempo_max_comando_s"))
    detalle = (out or err or "")[-600:]
    return rc == 0, detalle


def comprobar_candados_texto(respuesta, candados):
    """Comprueba reglas mecánicas sobre cualquier texto generado (0 tokens)."""
    fallos = []
    if not candados:
        return True, []

    palabras = len(re.findall(r"\S+", respuesta))
    max_pal = candados.get("max_palabras")
    min_pal = candados.get("min_palabras")
    if max_pal and palabras > int(max_pal):
        fallos.append(f"Supera el máximo de palabras ({palabras} > {max_pal})")
    if min_pal and palabras < int(min_pal):
        fallos.append(f"Por debajo del mínimo de palabras ({palabras} < {min_pal})")

    # Palabra o frase completa, sin distinguir mayusculas ni tildes ("pan" no salta con "panaderia").
    resp_norm = norm(respuesta)
    for prohibida in candados.get("prohibidas") or []:
        if prohibida and contiene(resp_norm, norm(prohibida)):
            fallos.append(f"Contiene término prohibido: '{prohibida}'")

    for obligatoria in candados.get("obligatorias") or []:
        if obligatoria and not contiene(resp_norm, norm(obligatoria)):
            fallos.append(f"Falta término obligatorio: '{obligatoria}'")

    for pat in candados.get("patrones_prohibidos") or []:
        if pat and re.search(pat, respuesta, re.I):
            fallos.append(f"Coincide con patrón prohibido: /{pat}/")

    for pat in candados.get("patrones_obligatorios") or []:
        if pat and not re.search(pat, respuesta, re.I):
            fallos.append(f"Falta patrón obligatorio: /{pat}/")

    return len(fallos) == 0, fallos


# =====================================================================
# EVALUADORES (por comando externo O integrado sin código)
# =====================================================================

def evaluar_por_comando(cmd, cwd, tiempo: float | None = None):
    rc, out, err = ejecutar_comando(cmd, cwd, tiempo)
    if rc != 0:
        raise RuntimeError(f"El evaluador falló (código {rc}): {(err or out)[-500:]}")
    lineas = out.splitlines()
    for i in range(len(lineas)):
        trozo = "\n".join(lineas[i:]).strip()
        if trozo.startswith("{"):
            try:
                data = json.loads(trozo)
                if "nota" in data or "casos" in data:
                    if "nota" not in data and data.get("casos"):
                        cs = data["casos"]
                        data["nota"] = round(100.0 * sum(1 for c in cs if c.get("ok")) / max(1, len(cs)), 2)
                    return data
            except ValueError:
                continue
    raise ValueError(f"El evaluador no devolvió JSON válido. Salida:\n{out[-500:]}")


LISTAS_CANDADO = ("prohibidas", "obligatorias", "patrones_prohibidos", "patrones_obligatorios")
MARCA_INICIO = "<!-- automejora:inicio -->"
MARCA_FIN = "<!-- automejora:fin -->"


def partir_bloque(texto: str):
    """(antes, bloque, despues) si hay exactamente un bloque atribuido a automejora; None si no hay marcas.
    Marcas incompletas, repetidas o al reves: ValueError (nunca se adivina que parte se puede pisar)."""
    n_ini, n_fin = texto.count(MARCA_INICIO), texto.count(MARCA_FIN)
    if n_ini == 0 and n_fin == 0:
        return None
    i, j = texto.find(MARCA_INICIO), texto.find(MARCA_FIN)
    if n_ini != 1 or n_fin != 1 or j < i:
        raise ValueError(f"Marcas de automejora mal puestas: hace falta un solo {MARCA_INICIO} seguido de un "
                         f"solo {MARCA_FIN}.")
    i += len(MARCA_INICIO)
    return texto[:i], texto[i:j], texto[j:]


def comparar_mismos_casos(base: dict, cand: dict) -> tuple:
    """(nota_base, nota_candidato, n_casos) sobre los MISMOS casos: los que la base pudo puntuar.
    Un caso que el candidato no deja puntuar (juez invalido) le cuenta 0: quitarlo del denominador
    premiaria justo al candidato que rompe ese caso. Sin detalle por caso (evaluador por comando),
    se comparan las notas globales."""
    pb, pc = base.get("por_caso"), cand.get("por_caso")
    if not pb:
        return base.get("nota"), cand.get("nota"), 0
    ids = sorted(k for k, v in pb.items() if v is not None)
    if not ids:
        return None, None, 0
    nb = round(sum(pb[k] for k in ids) / len(ids), 2)
    nc = round(sum(pc.get(k) or 0.0 for k in ids) / len(ids), 2)
    return nb, nc, len(ids)


def _clave_caso(c: dict) -> str:
    return f"{c.get('id', '?')}\x00{c.get('entrada', '')}"


def combinar_candados(globales: dict | None, propios: dict | None) -> dict:
    """Acumula reglas globales y del caso sin pisarlas; en limites gana el mas estricto."""
    out: dict = {}
    for k in LISTAS_CANDADO:
        vals: list = []
        for src in (globales or {}, propios or {}):
            for v in src.get(k) or []:
                if v and v not in vals:
                    vals.append(v)
        out[k] = vals
    maxs = [int(x) for x in ((globales or {}).get("max_palabras"), (propios or {}).get("max_palabras")) if x]
    mins = [int(x) for x in ((globales or {}).get("min_palabras"), (propios or {}).get("min_palabras")) if x]
    out["max_palabras"] = min(maxs) if maxs else None
    out["min_palabras"] = max(mins) if mins else None
    return out


def validar_juez(parsed, n_criterios: int):
    """Exige exactamente un veredicto por criterio, numerado 1..n y con booleano real."""
    if not isinstance(parsed, dict) or not isinstance(parsed.get("resultados"), list):
        return None, "el juez no devolvio la lista 'resultados'"
    res = parsed["resultados"]
    if len(res) != n_criterios:
        return None, f"el juez devolvio {len(res)} veredictos para {n_criterios} criterios"
    for idx, item in enumerate(res, 1):
        if not isinstance(item, dict) or type(item.get("n")) is not int or item["n"] != idx \
                or not isinstance(item.get("cumple"), bool):
            return None, f"veredicto {idx} invalido (se exige n={idx} y cumple true/false)"
    return res, None


def _evaluar_un_caso_integrado(caso, instrucciones_txt, candados, cfg):
    """Ejecuta las instrucciones sobre un caso. Los candados son veto: si fallan, el caso suspende.

    Un caso sin criterios, o cuyo juez devuelve un formato invalido dos veces, queda EXCLUIDO
    (nota_caso None): no puntua ni 100 ni 0.
    """
    criterios = [str(c).strip() for c in (caso.get("criterios") or []) if str(c).strip()]
    if not criterios:
        return {"id": caso.get("id", "?"), "entrada": caso.get("entrada", ""), "salida": "", "criterios": [],
                "ok": False, "nota_caso": None, "excluido": True, "candados_ok": None, "juez_valido": None,
                "detalle": "EXCLUIDO: el caso no tiene criterios SI/NO", "coste": 0.0}
    prompt_ej = (
        "Sigue al pie de la letra estas instrucciones del proyecto para responder al caso.\n\n"
        f"INSTRUCCIONES:\n{instrucciones_txt}\n\n"
        f"CASO / ENTRADA:\n{caso['entrada']}\n\n"
        "Devuelve únicamente tu respuesta final para el caso."
    )
    salida, coste_ej = llamar_modelo(prompt_ej, motor=cfg.get("motor_ejecutor", "claude"),
                                     modelo=cfg.get("modelo_ejecutor", "haiku"), esfuerzo=cfg.get("esfuerzo_ejecutor", "medium"))
    base = {"id": caso.get("id", "?"), "entrada": caso.get("entrada", ""), "salida": salida, "criterios": [],
            "excluido": False}
    propios = caso.get("candados") or {}
    ok_cand, fallos_cand = comprobar_candados_texto(salida, combinar_candados(candados, propios))
    if not ok_cand:
        # Candados absolutos: si alguno se rompe, la mejora entera queda vetada (no solo este caso).
        g_abs = candados if (candados or {}).get("absoluto") is True else None
        p_abs = propios if propios.get("absoluto") is True else None
        veto_abs = bool(g_abs or p_abs) and not comprobar_candados_texto(salida, combinar_candados(g_abs, p_abs))[0]
        return {**base, "ok": False, "nota_caso": 0.0, "candados_ok": False, "juez_valido": True,
                "veto_absoluto": veto_abs,
                "detalle": ("VETO ABSOLUTO" if veto_abs else "VETO") + " por candados: " + "; ".join(fallos_cand),
                "coste": coste_ej}
    lista_crit = "\n".join(f"{idx + 1}. {c}" for idx, c in enumerate(criterios))
    ejemplo = f"\nEJEMPLO DE REFERENCIA BUENO (orientativo):\n{caso['ejemplo_bueno']}\n" if caso.get("ejemplo_bueno") else ""
    prompt_jz = (
        "Eres un revisor estricto. Comprueba uno por uno si la RESPUESTA cumple cada criterio SÍ/NO.\n"
        "Sé objetivo y exigente: ante la duda, marca false.\n\n"
        f"ENTRADA ORIGINAL:\n{caso['entrada']}\n{ejemplo}\n"
        f"RESPUESTA A EVALUAR:\n{salida}\n\n"
        f"CRITERIOS (SÍ/NO):\n{lista_crit}\n\n"
        "Responde SOLO con un JSON exacto, un elemento por criterio y en orden:\n"
        '{"resultados": [{"n": 1, "cumple": true, "motivo": "explicación en 1 frase corta"}]}'
    )
    coste = coste_ej
    for _ in range(2):  # un formato invalido se reintenta una vez
        txt_jz, coste_jz = llamar_modelo(prompt_jz, motor=cfg.get("motor_juez", "claude"),
                                         modelo=cfg.get("modelo_juez", "sonnet"), esfuerzo=cfg.get("esfuerzo_juez", "medium"))
        coste = sumar_costes(coste, coste_jz)
        veredictos, err = validar_juez(extraer_json(txt_jz), len(criterios))
        if not err:
            break
    if err:
        return {**base, "ok": False, "nota_caso": None, "excluido": True, "candados_ok": True, "juez_valido": False,
                "detalle": f"EXCLUIDO: juez invalido dos veces ({err})", "coste": coste}
    detalles = [{"criterio": c, "cumple": v["cumple"], "motivo": str(v.get("motivo") or "")}
                for c, v in zip(criterios, veredictos)]
    cumplidos = sum(d["cumple"] for d in detalles)
    fallos = [f"Criterio fallado: {d['criterio']} ({d['motivo']})" for d in detalles if not d["cumple"]]
    return {
        **base,
        "ok": cumplidos == len(criterios),
        "nota_caso": round(100.0 * cumplidos / len(criterios), 2),
        "candados_ok": True, "juez_valido": True, "criterios": detalles,
        "detalle": "; ".join(fallos) if fallos else "Todos los criterios y candados OK",
        "coste": coste,
    }


def evaluar_integrado(casos, instrucciones_txt, candados, cfg):
    """Evalúa una lista de casos en paralelo (sin código). Nota None si ningún caso es evaluable."""
    if not casos:
        return {"nota": None, "casos": [], "excluidos": 0, "coste": 0.0}
    paralelo = min(int(cfg.get("paralelo", 8)), max(1, len(casos)))
    with ThreadPoolExecutor(max_workers=paralelo) as ex:
        resultados = [f.result() for f in as_completed(
            [ex.submit(_evaluar_un_caso_integrado, c, instrucciones_txt, candados, cfg) for c in casos])]
    resultados.sort(key=lambda r: str(r.get("id", "")))
    validos = [r for r in resultados if not r.get("excluido")]
    return {
        "nota": round(sum(r["nota_caso"] for r in validos) / len(validos), 2) if validos else None,
        "aprobados": sum(1 for r in validos if r["ok"]),
        "excluidos": len(resultados) - len(validos),
        "casos": resultados,
        "coste": sumar_costes(*[r["coste"] for r in resultados]),
    }


# =====================================================================
# GESTIÓN DE PROYECTOS: iniciar / fallo / estado
# =====================================================================

def detectar_tipo_proyecto(carpeta):
    nombres = {p.name for p in carpeta.iterdir()} if carpeta.exists() else set()
    if nombres & MARCADORES_CODIGO:
        return "codigo"
    if any(p.suffix in {".py", ".ts", ".tsx", ".js", ".jsx", ".go", ".rs"} for p in carpeta.glob("*")):
        return "codigo"
    return "general"


def detectar_archivo_instrucciones(carpeta, tipo):
    for candidato in ["AGENTS.md", "CLAUDE.md", "instrucciones.md", "guia.md", "prompt.md", "prompt.txt"]:
        if (carpeta / candidato).exists():
            return candidato
    return ".automejora/instrucciones.md"


def _asegurar_gitignore(dir_auto: Path) -> None:
    """Los casos reales y el historial de .automejora/ no se suben a git (salvo instrucciones.md)."""
    gi = Path(dir_auto) / ".gitignore"
    if not gi.exists():
        gi.write_text(GITIGNORE_AUTO, encoding="utf-8")


def _dentro(carpeta: Path, rel) -> Path:
    """Ruta resuelta que debe quedar dentro de la carpeta del proyecto."""
    p = (carpeta / rel).resolve()
    if p != carpeta and carpeta not in p.parents:
        raise ValueError(f"Ruta fuera de la carpeta del proyecto ({carpeta}): {rel}")
    return p


def cmd_iniciar(args):
    carpeta = Path(args.carpeta).resolve()
    tipo = args.tipo if args.tipo != "auto" else detectar_tipo_proyecto(carpeta)
    ruta_archivo = _dentro(carpeta, args.archivo or detectar_archivo_instrucciones(carpeta, tipo))
    archivo = ruta_archivo.relative_to(carpeta).as_posix()
    dir_auto = carpeta / ".automejora"
    dir_auto.mkdir(parents=True, exist_ok=True)
    _asegurar_gitignore(dir_auto)

    if not ruta_archivo.exists():
        ruta_archivo.parent.mkdir(parents=True, exist_ok=True)
        plantilla = (
            f"# Instrucciones — {args.nombre or carpeta.name}\n\n"
            "## Objetivo\n"
            f"{args.objetivo or 'Responder con claridad, precisión y sin inventar datos.'}\n\n"
            "## Reglas básicas\n"
            "- Ve al grano y usa español claro.\n"
            "- Si falta un dato importante para responder bien, pídelo en vez de suponerlo.\n"
            "- No inventes cifras, fechas ni promesas que no estén en la entrada.\n"
        )
        escribir_atomico(ruta_archivo, plantilla)

    candados_path = dir_auto / "candados.json"
    if not candados_path.exists():
        candados_def = {
            "max_palabras": None,
            "min_palabras": None,
            "prohibidas": [],
            "obligatorias": [],
            "patrones_prohibidos": [],
            "patrones_obligatorios": [],
        }
        escribir_atomico(candados_path, json.dumps(candados_def, ensure_ascii=False, indent=2))

    for fname in ["casos_practica.json", "casos_secretos.json", "historial.json"]:
        fp = dir_auto / fname
        if not fp.exists():
            escribir_atomico(fp, "[]")

    cfg_path = dir_auto / "config.json"
    cfg = {
        "nombre": args.nombre or carpeta.name,
        "tipo": tipo,
        "directorio": str(carpeta),
        "artefacto": archivo,
        "modo": "auto",
        "vueltas": 4,
        "max_palabras": 400,
        "objetivo": args.objetivo or "Mejorar la calidad y consistencia en casos reales sin sobreajustar a ejemplos concretos.",
        "restricciones": "Escribe reglas generales y claras; prohibido memorizar respuestas de ejemplos concretos.",
        "bloqueo": args.bloqueo or "",
        "candados_texto": ".automejora/candados.json",
        "casos_practica": ".automejora/casos_practica.json",
        "casos_secretos": ".automejora/casos_secretos.json",
        "memoria_sim": ".automejora/historial.json",
        "comando_evaluar": "",
        "comando_oculto": "",
        "motor_ejecutor": "claude",
        "modelo_ejecutor": "haiku",
        "esfuerzo_ejecutor": "medium",
        "motor_juez": "claude",
        "modelo_juez": "sonnet",
        "esfuerzo_juez": "medium",
        "motor_editor": "claude",
        "modelo_editor": "sonnet",
        "esfuerzo_editor": "high",
        "paralelo": 8,
        "repeticiones": 2,
        "margen_minimo": 2,
        "tiempo_max_comando_s": TIEMPO_COMANDO_S,
    }
    if not cfg_path.exists() or args.forzar:
        escribir_atomico(cfg_path, json.dumps(cfg, ensure_ascii=False, indent=2))
        if args.bloqueo:  # lo ha escrito el propio usuario en la orden: queda confirmado
            confirmar_comandos({"bloqueo": args.bloqueo}, carpeta, dir_auto, confiar=True)
    elif args.bloqueo:
        log("AVISO: ya habia configuracion y --bloqueo no se ha aplicado; edita 'bloqueo' en config.json "
            "o repite con --forzar (reescribe toda la configuracion).")

    log(f"Proyecto '{cfg['nombre']}' listo (tipo: {tipo}).")
    log(f"  Configuración: {cfg_path}")
    log(f"  Instrucciones: {ruta_archivo}")
    log(f"  Candados:      {candados_path}")
    log("Siguiente paso: apunta 2+ casos reales con 'python automejora.py fallo <carpeta> ...' y lanza 'mejorar'.")


def guardar_caso(dir_auto: Path, nuevo: dict, destino: str) -> tuple[str, int, int]:
    """Añade un caso bajo candado y con escritura atómica. Reparte práctica/secreto a la par."""
    p_pract, p_secr = dir_auto / "casos_practica.json", dir_auto / "casos_secretos.json"
    _asegurar_gitignore(dir_auto)
    with _candado(dir_auto):
        pract = json.loads(p_pract.read_text(encoding="utf-8-sig")) if p_pract.exists() else []
        secr = json.loads(p_secr.read_text(encoding="utf-8-sig")) if p_secr.exists() else []
        if destino == "auto":
            destino = "practica" if len(pract) <= len(secr) else "secreto"
        nuevo = dict(nuevo, id=nuevo.get("id") or f"caso-{len(pract) + len(secr) + 1:02d}")
        lista, path = (pract, p_pract) if destino == "practica" else (secr, p_secr)
        lista.append(nuevo)
        escribir_atomico(path, json.dumps(lista, ensure_ascii=False, indent=2))
        return destino, len(pract), len(secr)


def cmd_fallo(args):
    carpeta = Path(args.carpeta).resolve()
    dir_auto = carpeta / ".automejora"
    if not (dir_auto / "config.json").exists():
        raise FileNotFoundError(f"Primero ejecuta: python automejora.py iniciar \"{carpeta}\"")
    criterios = [c.strip() for c in args.criterio if c.strip()]
    if not criterios:
        raise ValueError("Hace falta al menos un --criterio con texto (un caso sin criterios no se puede puntuar).")
    nuevo = {
        "fecha": datetime.now().isoformat(timespec="seconds"),
        "entrada": args.entrada.strip(),
        "fallo_previo": (args.mal or "").strip(),
        "criterios": criterios,
        "ejemplo_bueno": (args.bien or "").strip(),
    }
    destino, n_p, n_s = guardar_caso(dir_auto, nuevo, args.donde)
    log(f"Guardado en {destino.upper()} (total -> práctica: {n_p}, secretos: {n_s}).")
    veces = veces_fallo_repetido(dir_auto, nuevo)
    if veces >= 2:
        log(sugerencia_candado(carpeta, veces))


def veces_fallo_repetido(dir_auto: Path, nuevo: dict) -> int:
    """Cuantos casos guardados (contando el nuevo) describen el mismo fallo. Mismo criterio que las lecciones
    repetidas del motor: 3+ palabras en comun y 45 % de la frase mas corta."""
    tokens = registro.cargar_motor()._lesson_tokens
    clave = tokens(f"{nuevo.get('fallo_previo', '')} {nuevo.get('entrada', '')}")
    if len(clave) < 4:
        return 1
    casos = []
    for nombre in ("casos_practica.json", "casos_secretos.json"):
        p = dir_auto / nombre
        try:
            casos += json.loads(p.read_text(encoding="utf-8-sig")) if p.exists() else []
        except ValueError:
            continue
    veces = 0
    for caso in casos:
        if not isinstance(caso, dict):
            continue
        otro = tokens(f"{caso.get('fallo_previo', '')} {caso.get('entrada', '')}")
        comun = len(clave & otro)
        if len(otro) >= 4 and comun >= 3 and comun / min(len(clave), len(otro)) >= 0.45:
            veces += 1
    return max(1, veces)


def sugerencia_candado(carpeta: Path, veces: int) -> str:
    """Un fallo repetido 2 veces pide candado automatico antes que otra regla de texto."""
    return (f"[Candado] Este fallo ya se ha repetido {veces} veces. Si es una llamada de herramienta (una orden "
            f"o un archivo), bloquéala con un candado PreToolUse en vez de otra regla de texto:\n"
            f'  certeza candado anadir ID --carpeta "{carpeta}" --herramienta Bash --patron "REGEX" --motivo "..."\n'
            f'  certeza candado instalar-hook --carpeta "{carpeta}"\n'
            f"  (o en un paso: automejora.py desde-leccion ... --candado-id ID --candado-patron REGEX)")


def registrar_candado_herramienta(carpeta: Path, rid: str, herramienta: str, patron: str, motivo: str) -> str:
    """Anade o sustituye una regla PreToolUse en .automejora/candados.json (lista `herramientas`). Valida el
    patron con la misma proteccion anti-ReDoS que el hook. Devuelve la descripcion del cambio."""
    m = registro.cargar_motor()
    fallo, _ = m.candado_validar_patron(patron)
    if fallo:
        raise ValueError(f"Patrón de candado rechazado ({rid}): {fallo}")
    if not motivo.strip():
        raise ValueError("El candado necesita un motivo: es lo que lee el agente cuando se le bloquea.")
    cand_path = carpeta / ".automejora" / "candados.json"
    regla = {"id": rid, "herramienta": herramienta, "patron": patron, "motivo": motivo.strip(), "origen": "leccion"}
    with _candado(cand_path.parent):
        data = json.loads(cand_path.read_text(encoding="utf-8-sig")) if cand_path.exists() else {}
        reglas = data.setdefault("herramientas", [])
        previa = next((i for i, r in enumerate(reglas) if isinstance(r, dict) and r.get("id") == rid), None)
        if previa is None:
            reglas.append(regla)
        else:
            reglas[previa] = regla
        escribir_atomico(cand_path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    return f"candado PreToolUse {rid} ({herramienta}): /{patron}/"


def _asegurar_iniciado(carpeta: Path):
    """Inicializa .automejora/ con valores por defecto si aún no existe."""
    if not (carpeta / ".automejora" / "config.json").exists():
        ns = argparse.Namespace(
            carpeta=str(carpeta),
            tipo="auto",
            nombre="",
            objetivo="",
            archivo="",
            bloqueo="",
            forzar=False,
        )
        cmd_iniciar(ns)


def _aplicar_candados(carpeta: Path, prohibir=None, obligar=None, patron_prohibido=None, patron_obligatorio=None, max_palabras=None, min_palabras=None, absoluto=False) -> list[str]:
    cand_path = carpeta / ".automejora" / "candados.json"
    with _candado(cand_path.parent):
        return _aplicar_candados_sin_candado(cand_path, prohibir, obligar, patron_prohibido, patron_obligatorio,
                                             max_palabras, min_palabras, absoluto)


def _aplicar_candados_sin_candado(cand_path: Path, prohibir, obligar, patron_prohibido, patron_obligatorio,
                                  max_palabras, min_palabras, absoluto=False) -> list[str]:
    data = json.loads(cand_path.read_text(encoding="utf-8-sig")) if cand_path.exists() else {}
    data.setdefault("max_palabras", None)
    data.setdefault("min_palabras", None)
    data.setdefault("prohibidas", [])
    data.setdefault("obligatorias", [])
    data.setdefault("patrones_prohibidos", [])
    data.setdefault("patrones_obligatorios", [])
    cambios = []

    for term in (prohibir or []):
        t = term.strip()
        if t and t not in data["prohibidas"]:
            data["prohibidas"].append(t)
            cambios.append(f"prohibida: '{t}'")
    for term in (obligar or []):
        t = term.strip()
        if t and t not in data["obligatorias"]:
            data["obligatorias"].append(t)
            cambios.append(f"obligatoria: '{t}'")
    for pat in (patron_prohibido or []):
        p = pat.strip()
        if p and p not in data["patrones_prohibidos"]:
            re.compile(p)
            data["patrones_prohibidos"].append(p)
            cambios.append(f"patrón prohibido: /{p}/")
    for pat in (patron_obligatorio or []):
        p = pat.strip()
        if p and p not in data["patrones_obligatorios"]:
            re.compile(p)
            data["patrones_obligatorios"].append(p)
            cambios.append(f"patrón obligatorio: /{p}/")
    if max_palabras is not None:
        data["max_palabras"] = int(max_palabras)
        cambios.append(f"max_palabras={max_palabras}")
    if min_palabras is not None:
        data["min_palabras"] = int(min_palabras)
        cambios.append(f"min_palabras={min_palabras}")
    if absoluto and data.get("absoluto") is not True:
        data["absoluto"] = True
        cambios.append("absoluto (romper cualquiera veta la mejora entera)")

    if cambios:
        escribir_atomico(cand_path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    return cambios


def cmd_candado(args):
    carpeta = Path(args.carpeta).resolve()
    _asegurar_iniciado(carpeta)
    cambios = _aplicar_candados(
        carpeta,
        prohibir=args.prohibir,
        obligar=args.obligar,
        patron_prohibido=args.patron_prohibido,
        patron_obligatorio=args.patron_obligatorio,
        max_palabras=args.max_palabras,
        min_palabras=args.min_palabras,
        absoluto=args.absoluto,
    )
    if cambios:
        log(f"Candados actualizados en {carpeta / '.automejora' / 'candados.json'}: {', '.join(cambios)}")
    else:
        log("Sin cambios en candados.json (pasa --prohibir, --obligar, --patron-prohibido, --max-palabras, etc.).")


def cmd_desde_leccion(args):
    """Puente directo desde memoria/lecciones.md a candado mecánico y/o caso real en .automejora/."""
    carpeta = Path(args.carpeta).resolve()
    _asegurar_iniciado(carpeta)
    texto_leccion = args.texto.strip()
    # Se comprueba antes de tocar nada: si no, el candado se anadia y el caso se perdia en silencio.
    if bool(args.entrada) != bool(args.criterio):
        raise ValueError("--entrada y --criterio van juntos: un caso sin entrada o sin criterios no se guarda.")
    cand_id, cand_patron = getattr(args, "candado_id", ""), getattr(args, "candado_patron", "")
    if bool(cand_id) != bool(cand_patron):
        raise ValueError("--candado-id y --candado-patron van juntos.")
    if cand_patron:
        fallo, _ = registro.cargar_motor().candado_validar_patron(cand_patron)
        if fallo:
            raise ValueError(f"Patrón de candado rechazado ({cand_id}): {fallo}")

    cambios_cand = _aplicar_candados(
        carpeta,
        prohibir=args.prohibir,
        obligar=args.obligar,
        patron_prohibido=args.patron_prohibido,
        patron_obligatorio=args.patron_obligatorio,
        max_palabras=args.max_palabras,
        min_palabras=args.min_palabras,
    )
    if cand_patron:
        cambios_cand.append(registrar_candado_herramienta(
            carpeta, cand_id, getattr(args, "candado_herramienta", "") or "Bash", cand_patron,
            getattr(args, "candado_motivo", "") or texto_leccion))
        log("[Capa 1 · Candado] Para que bloquee de verdad: certeza candado instalar-hook --carpeta "
            f'"{carpeta}"')
    if cambios_cand:
        log(f"[Capa 1 · Candado] Añadido desde lección: {', '.join(cambios_cand)}")

    caso_guardado = False
    if args.entrada and args.criterio and not any(c.strip() for c in args.criterio):
        raise ValueError("Los --criterio están vacíos: un caso sin criterios no se puede puntuar.")
    if args.entrada and args.criterio:
        nuevo = {
            "fecha": datetime.now().isoformat(timespec="seconds"),
            "origen": "lecciones.md",
            "leccion": texto_leccion,
            "entrada": args.entrada.strip(),
            "fallo_previo": (args.mal or texto_leccion).strip(),
            "criterios": [c.strip() for c in args.criterio if c.strip()],
            "ejemplo_bueno": (args.bien or "").strip(),
        }
        destino, n_p, n_s = guardar_caso(carpeta / ".automejora", nuevo, args.donde)
        caso_guardado = True
        log(f"[Capa 2/3 · Caso real] Guardado en {destino.upper()} (práctica: {n_p}, secretos: {n_s}).")

    if not cambios_cand and not caso_guardado:
        pend_path = carpeta / ".automejora" / "pendientes_lecciones.json"
        with _candado(carpeta / ".automejora"):
            pend = json.loads(pend_path.read_text(encoding="utf-8-sig")) if pend_path.exists() else []
            pend.append({"fecha": datetime.now().isoformat(timespec="seconds"), "leccion": texto_leccion,
                         "estado": "pendiente_convertir"})
            escribir_atomico(pend_path, json.dumps(pend, ensure_ascii=False, indent=2) + "\n")
        log(f"Lección registrada en {pend_path}. Para cerrarla con candado o caso verificable, ejecuta:")
        log(f'  python "{Path(__file__).resolve()}" desde-leccion "{carpeta}" --texto "{texto_leccion[:60]}" --prohibir "..." --entrada "..." --criterio "..."')


def cmd_estado(args):
    carpeta = Path(args.carpeta).resolve()
    dir_auto = carpeta / ".automejora"
    cfg_path = dir_auto / "config.json"
    if not cfg_path.exists():
        log(f"La carpeta {carpeta} aún no tiene .automejora/config.json.")
        return
    cfg = json.loads(cfg_path.read_text(encoding="utf-8-sig"))
    pract = json.loads((dir_auto / "casos_practica.json").read_text(encoding="utf-8-sig")) if (dir_auto / "casos_practica.json").exists() else []
    secr = json.loads((dir_auto / "casos_secretos.json").read_text(encoding="utf-8-sig")) if (dir_auto / "casos_secretos.json").exists() else []
    hist = json.loads((dir_auto / "historial.json").read_text(encoding="utf-8-sig")) if (dir_auto / "historial.json").exists() else []
    acept = sum(1 for h in hist if h.get("aceptada"))
    print(f"Proyecto: {cfg.get('nombre')} (tipo: {cfg.get('tipo', 'general')})")
    print(f"Instrucciones: {cfg.get('artefacto')}")
    print(f"Casos guardados -> práctica: {len(pract)} | secretos: {len(secr)}")
    print(f"Intentos registrados: {len(hist)} (aceptados en práctica: {acept})")


# =====================================================================
# BUCLE DE MEJORA (Capa 1 + Capa 2 GEPA/Karpathy/Meta + Capa 3 Secreto)
# =====================================================================

def formatear_casos(casos, incluir_traza=False, max_casos=8):
    fallos = [c for c in casos if not c.get("ok")]
    aciertos = [c for c in casos if c.get("ok")]
    seleccion = fallos[:max_casos] + aciertos[:max(0, max_casos - len(fallos))]

    bloques = []
    for c in seleccion:
        est = "ACIERTO" if c.get("ok") else "FALLO"
        partes = [f"### Caso {c.get('id', '?')} -> {est} ({c.get('nota_caso', '')}%)"]
        if c.get("entrada"):
            partes.append(f"Entrada: {str(c['entrada'])[:600]}")
        if c.get("salida"):
            partes.append(f"Respuesta generada: {str(c['salida'])[:700]}")
        if c.get("detalle"):
            partes.append(f"Qué falló / cumplió: {str(c['detalle'])[:500]}")
        if incluir_traza and c.get("traza"):
            tr = str(c["traza"])
            if len(tr) > 2800:
                tr = tr[:1300] + "\n[...recortado...]\n" + tr[-1300:]
            partes.append(f"Traza:\n{tr}")
        bloques.append("\n".join(partes))
    return "\n\n".join(bloques)


def _anadir_historial(path: Path, entrada: dict) -> None:
    """Anade una entrada releyendo el archivo bajo candado: dos `mejorar` a la vez no se pisan."""
    with _candado(path.parent):
        actual = json.loads(path.read_text(encoding="utf-8-sig")) if path.exists() else []
        actual = actual if isinstance(actual, list) else []
        actual.append(entrada)
        escribir_atomico(path, json.dumps(actual, ensure_ascii=False, indent=2))


MAX_COPIAS = 5


def _guardar_copia(carpeta: Path, nombre: str, texto: str) -> None:
    """`<nombre>.backup` es siempre la version anterior a la ultima mejora; ademas se guardan con fecha las
    MAX_COPIAS ultimas, para poder volver a cualquiera aunque se acepten varias mejoras seguidas."""
    escribir_atomico(carpeta / f"{nombre}.backup", texto)
    escribir_atomico(carpeta / f"{nombre}.{datetime.now().strftime('%Y%m%d-%H%M%S')}.backup", texto)
    fechadas = sorted(carpeta.glob(f"{nombre}.????????-??????.backup"))
    for vieja in fechadas[:-MAX_COPIAS]:
        vieja.unlink(missing_ok=True)


def proponer_cambio(modo, artefacto_txt, eval_actual, historial, cfg, pob=None, vuelta=1):
    objetivo = cfg.get("objetivo", "Mejorar la calidad y precisión sin memorizar ejemplos concretos.")
    restricciones = cfg.get("restricciones", "Escribe reglas generales y claras; prohibido copiar ejemplos concretos.")
    max_palabras = cfg.get("max_palabras", 400)
    hist_txt = json.dumps(historial[-10:], ensure_ascii=False, indent=1) if historial else "(sin historial previo)"

    incluir_traza = (modo == "meta")
    resumen = formatear_casos(eval_actual.get("casos", []), incluir_traza=incluir_traza)
    extra_gepa = ""
    if modo == "gepa" and pob and len(pob) > 1:
        otra = pob[-1]
        extra_gepa = f"\nOTRA VARIANTE BUENA (nota {otra['nota']}%):\n{otra['texto'][:1500]}\n"

    estilo = {
        "gepa": "Combina lo que mejor funciona entre las variantes para arreglar los fallos sin estropear los aciertos.",
        "karpathy": "Propón UNA sola mejora clara y quirúrgica que ataque el fallo principal.",
        "meta": "Analiza el detalle completo de cada fallo para atacar su causa raíz con una regla general.",
    }.get(modo, "Propón una mejora clara.")

    prompt = (
        f"Objetivo del proyecto: {objetivo}\n"
        f"Restricciones: {restricciones}\n"
        f"Instrucción: {estilo} Máximo {max_palabras} palabras en el archivo final.\n\n"
        f"INSTRUCCIONES ACTUALES (Nota en práctica: {eval_actual.get('nota', '?')}%):\n{artefacto_txt}\n"
        f"{extra_gepa}\n"
        f"HISTORIAL DE INTENTOS PREVIOS (qué se probó y si funcionó):\n{hist_txt}\n\n"
        f"RESULTADOS EN CASOS DE PRÁCTICA:\n{resumen}\n\n"
        "Formato exacto:\n"
        "<MOTIVO>qué fallo atacas y por qué crees que esta regla general ayudará también en casos nuevos</MOTIVO>\n"
        "<ARTEFACTO>texto completo actualizado del archivo de instrucciones</ARTEFACTO>"
    )
    out, coste = llamar_modelo(
        prompt,
        motor=cfg.get("motor_editor", "claude"),
        modelo=cfg.get("modelo_editor", "sonnet"),
        esfuerzo=cfg.get("esfuerzo_editor", "high"),
    )
    motivo = extraer_bloque(out, "MOTIVO") or f"Propuesta vuelta {vuelta}"
    nuevo = extraer_bloque(out, "ARTEFACTO")  # sin bloque completo y no vacio: None, la vuelta se descarta
    return motivo, (nuevo or None), coste


class Sandbox:
    """Copia aislada del proyecto (sin .env, claves ni casos secretos) para probar un candidato con comandos.
    `quitar`: rutas del proyecto que tampoco pueden quedar en la copia (el examen secreto configurado)."""

    def __init__(self, cwd: Path, artefacto_rel: str, texto: str, quitar=()):
        self.tmp = Path(tempfile.mkdtemp(prefix="automejora-"))
        self.dir = self.tmp / "p"
        try:
            shutil.copytree(cwd, self.dir, ignore=IGNORAR_SANDBOX)
            for q in quitar:
                try:
                    (self.dir / Path(q).resolve().relative_to(Path(cwd).resolve())).unlink(missing_ok=True)
                except ValueError:
                    pass
            destino = self.dir / artefacto_rel
            destino.parent.mkdir(parents=True, exist_ok=True)
            destino.write_text(texto, encoding="utf-8")
        except BaseException:
            self.__exit__()  # una copia a medias del proyecto no se queda en %TEMP%
            raise

    def __enter__(self):
        return self.dir

    def __exit__(self, *exc):
        def quitar_solo_lectura(func, path, _err):
            try:
                os.chmod(path, stat.S_IWRITE)
                func(path)
            except OSError:
                pass

        if sys.version_info >= (3, 12):
            shutil.rmtree(self.tmp, onexc=quitar_solo_lectura)
        else:
            shutil.rmtree(self.tmp, onerror=quitar_solo_lectura)
        if self.tmp.exists():
            log(f"AVISO: no se pudo borrar la copia temporal {self.tmp}; bórrala a mano.")


def ejecutar_mejora(cfg_path, modo_arg="", vueltas_arg=0, solo_comprobar=False, sin_examen=False,
                    confiar_comandos=False):
    cfg_path = Path(cfg_path).resolve()
    cfg = json.loads(cfg_path.read_text(encoding="utf-8-sig"))
    # La carpeta del proyecto es la real del config, no la que diga el propio config.
    cwd = (cfg_path.parent.parent if cfg_path.parent.name == ".automejora" else cfg_path.parent).resolve()
    if cfg.get("directorio") and os.path.normcase(str(Path(cfg["directorio"]).resolve())) != os.path.normcase(str(cwd)):
        raise ValueError(f"El 'directorio' del config ({cfg['directorio']}) no coincide con la carpeta real del config "
                         f"({cwd}). Corrígelo o bórralo de {cfg_path}.")
    registro.cargar_motor().politica_activar(cwd)  # privacidad del proyecto (motor/politica.py)
    artefacto_path = _dentro(cwd, cfg["artefacto"])
    if not artefacto_path.exists():
        raise FileNotFoundError(f"No existe el archivo de instrucciones: {artefacto_path}")
    artefacto_rel = artefacto_path.relative_to(cwd).as_posix()
    modo = modo_arg or cfg.get("modo", "auto")
    modo = "gepa" if modo == "auto" else modo
    vueltas = vueltas_arg or int(cfg.get("vueltas", 4))
    repeticiones = max(1, int(cfg.get("repeticiones", 2)))
    margen = float(cfg.get("margen_minimo", 2))
    sim_path = _dentro(cwd, cfg.get("memoria_sim", ".automejora/historial.json"))
    historial = json.loads(sim_path.read_text(encoding="utf-8-sig")) if sim_path.exists() else []
    candados_texto = {}
    if cfg.get("candados_texto") and _dentro(cwd, cfg["candados_texto"]).exists():
        candados_texto = json.loads(_dentro(cwd, cfg["candados_texto"]).read_text(encoding="utf-8-sig"))
    usa_comando = bool(cfg.get("comando_evaluar"))
    casos_pract_path = _dentro(cwd, cfg.get("casos_practica", ".automejora/casos_practica.json"))
    casos_secr_path = _dentro(cwd, cfg.get("casos_secretos", ".automejora/casos_secretos.json"))
    # Los casos se leen UNA vez por ejecucion: todas las mediciones usan la misma lista.
    casos_pract = json.loads(casos_pract_path.read_text(encoding="utf-8-sig")) if casos_pract_path.exists() else []
    casos_secr = json.loads(casos_secr_path.read_text(encoding="utf-8-sig")) if casos_secr_path.exists() else []
    if not usa_comando and not casos_pract:
        raise ValueError("No hay casos de práctica todavía. Añade al menos 1 caso real con:\n"
                         f"  python automejora.py fallo \"{cwd}\" --entrada \"...\" --mal \"...\" --criterio \"...\"")
    hay_oculto = bool(cfg.get("comando_oculto")) or (not usa_comando and len(casos_secr) > 0)

    if not hay_oculto and not sin_examen and not solo_comprobar:
        raise ValueError("No hay examen reservado (casos secretos): ninguna mejora se puede validar sin él. "
                         "Añade casos secretos (fallo --donde secreto) o usa --sin-examen bajo tu responsabilidad.")
    confirmar_comandos(cfg, cwd, cfg_path.parent, confiar=confiar_comandos)
    if usa_comando and any(candados_texto.get(k) for k in LISTAS_CANDADO + ("max_palabras", "min_palabras")):
        log("AVISO: con 'comando_evaluar' los candados de texto (candados.json) no se aplican; ponlos en tu comando.")

    def evaluar(texto, comando_cfg, casos):
        """Evalúa un texto sin tocar el archivo real."""
        if comando_cfg:
            with Sandbox(cwd, artefacto_rel, texto, quitar=[casos_secr_path]) as sb:
                return evaluar_por_comando(cfg[comando_cfg], sb, cfg.get("tiempo_max_comando_s"))
        return evaluar_integrado(casos, texto, candados_texto, cfg)

    def medir(texto, comando_cfg, casos):
        """Media de `repeticiones` mediciones (el juez y el modelo son ruidosos). Guarda la nota media de
        cada caso (para comparar sobre los mismos casos) y los vetos absolutos de cualquier repeticion."""
        notas, coste, ultimo, por_caso, vetos = [], 0.0, {}, {}, []
        for _ in range(repeticiones):
            ultimo = evaluar(texto, comando_cfg, casos)
            coste = sumar_costes(coste, ultimo.get("coste", 0.0))
            if ultimo.get("nota") is not None:
                notas.append(ultimo["nota"])
            for c in (ultimo.get("casos") or []) if not comando_cfg else []:
                lista = por_caso.setdefault(_clave_caso(c), [])
                if not c.get("excluido") and c.get("nota_caso") is not None:
                    lista.append(c["nota_caso"])
                v = f"[{c.get('id', '?')}] {c.get('detalle', '')}"[:200]
                if c.get("veto_absoluto") and v not in vetos:
                    vetos.append(v)
        nota = round(sum(notas) / len(notas), 2) if notas else None
        return {**ultimo, "nota": nota, "notas": notas, "coste": coste, "vetos_absolutos": vetos,
                "por_caso": {k: (sum(v) / len(v) if v else None) for k, v in por_caso.items()}}

    def supera(base, cand, etiqueta):
        """Promociona solo si no rompe ningun candado absoluto y mejora el margen sobre los mismos casos."""
        if cand["vetos_absolutos"]:
            log(f"{etiqueta}: VETADA por candado absoluto -> {cand['vetos_absolutos'][0]}")
            return False, None, None
        nb, nc, n = comparar_mismos_casos(base, cand)
        if n:
            log(f"{etiqueta}: comparacion sobre los mismos {n} caso(s): {nb}% -> {nc}%")
        return nb is not None and nc is not None and nc >= nb + margen, nb, nc

    def bloqueo_ok(texto):
        if not cfg.get("bloqueo"):
            return True, "sin comando de bloqueo"
        with Sandbox(cwd, artefacto_rel, texto, quitar=[casos_secr_path]) as sb:
            return comprobar_bloqueo_comando(cfg, sb)

    motores = sorted({cfg.get(k, "claude") for k in ("motor_ejecutor", "motor_juez", "motor_editor")})
    log(AVISO_EXTERNO.format(motores=", ".join(motores)))
    log(f"Proyecto: {cfg.get('nombre', cwd.name)} | Tipo: {cfg.get('tipo', 'general')} | Modo: {modo} | "
        f"{repeticiones} mediciones por texto, margen mínimo {margen} puntos")
    original_txt = artefacto_path.read_text(encoding="utf-8")
    partes = partir_bloque(original_txt)
    if partes:
        log(f"Solo se mejora el bloque entre {MARCA_INICIO} y {MARCA_FIN}; el resto de {artefacto_rel} no se toca.")

    def completo(editable):
        """Texto entero del archivo con `editable` como bloque atribuido (o el archivo entero si no hay marcas)."""
        return editable if partes is None else partes[0] + editable + partes[2]

    editable_original = original_txt if partes is None else partes[1]
    ok_bloq, det_bloq = bloqueo_ok(original_txt)
    log(f"Capa 1 (candado fijo): {'OK' if ok_bloq else 'FALLA'} ({det_bloq[:120]})")
    if not ok_bloq:
        log("Falla el candado fijo antes de empezar. Arréglalo primero.")
        sys.exit(1)

    eval_base = medir(original_txt, "comando_evaluar" if usa_comando else "", casos_pract)
    nota_base = eval_base["nota"]
    coste_total = eval_base.get("coste", 0.0)
    if nota_base is None:
        raise ValueError("Ningún caso de práctica se pudo puntuar (sin criterios o juez inválido). Revisa los casos.")
    log(f"Nota inicial en práctica: {nota_base}% (mediciones: {eval_base['notas']})")
    if eval_base.get("excluidos"):
        log(f"AVISO: {eval_base['excluidos']} caso(s) de práctica excluidos (sin criterios o juez inválido).")
    nota_oculta_base, res_oc = None, None
    if hay_oculto:
        res_oc = medir(original_txt, "comando_oculto" if cfg.get("comando_oculto") else "", casos_secr)
        nota_oculta_base = res_oc["nota"]
        coste_total = sumar_costes(coste_total, res_oc.get("coste", 0.0))
        if nota_oculta_base is None:
            raise ValueError("Ningún caso secreto se pudo puntuar (sin criterios o juez inválido). Revisa los casos.")
        log(f"Nota inicial en casos secretos: {nota_oculta_base}%")
    if solo_comprobar:
        for c in eval_base.get("casos", []):
            log(f"  [{c['id']}] {'OK' if c['ok'] else 'FALLO'} ({c.get('nota_caso', '')}%) -> {c.get('detalle', '')[:120]}")
        return {"aceptada": False, "nota_practica": nota_base, "nota_secreta": nota_oculta_base, "coste": coste_total}

    mejor_txt, mejor_eval, mejor_nota = editable_original, eval_base, nota_base
    pob = [{"texto": editable_original, "nota": nota_base, "eval": eval_base}]
    for v in range(1, vueltas + 1):
        log(f"--- Vuelta {v}/{vueltas} ({modo}) ---")
        motivo, candidato_txt, coste_ed = proponer_cambio(modo, mejor_txt, mejor_eval, historial, cfg, pob=pob, vuelta=v)
        coste_total = sumar_costes(coste_total, coste_ed)
        if candidato_txt is None:
            historial.append({"fecha": datetime.now().isoformat(timespec="seconds"), "modo": modo,
                              "motivo": "DESCARTADA: el editor no devolvio un bloque <ARTEFACTO> completo y no vacio",
                              "nota_antes": mejor_nota, "nota_despues": None, "candado_ok": None, "aceptada": False})
            _anadir_historial(sim_path, historial[-1])
            log(f"Vuelta {v} DESCARTADA: la respuesta no trae un bloque <ARTEFACTO> completo.")
            continue
        if partes is not None:
            if MARCA_INICIO in candidato_txt or MARCA_FIN in candidato_txt:
                log(f"Vuelta {v} DESCARTADA: el candidato trae marcas de automejora dentro del bloque.")
                continue
            candidato_txt = "\n" + candidato_txt.strip("\n") + "\n"
        ok_b, det_b = bloqueo_ok(completo(candidato_txt))
        registro_v = {"fecha": datetime.now().isoformat(timespec="seconds"), "modo": modo, "motivo": motivo[:300],
                      "nota_antes": mejor_nota, "nota_despues": None, "candado_ok": ok_b, "aceptada": False}
        if ok_b:
            eval_cand = medir(completo(candidato_txt), "comando_evaluar" if usa_comando else "", casos_pract)
            coste_total = sumar_costes(coste_total, eval_cand.get("coste", 0.0))
            registro_v["nota_despues"] = eval_cand["nota"]
            ok_v, nb_v, nc_v = supera(mejor_eval, eval_cand, f"Vuelta {v}")
            registro_v["aceptada"] = ok_v
            registro_v["mismos_casos"] = {"antes": nb_v, "despues": nc_v}
            if eval_cand["vetos_absolutos"]:
                registro_v["veto_absoluto"] = eval_cand["vetos_absolutos"][:3]
        historial.append(registro_v)
        _anadir_historial(sim_path, registro_v)
        if not ok_b:
            log(f"Vuelta {v} RECHAZADA por candado fijo: {det_b[:140]}")
        elif registro_v["aceptada"]:
            mejor_txt, mejor_eval, mejor_nota = candidato_txt, eval_cand, eval_cand["nota"]
            pob = (pob + [{"texto": candidato_txt, "nota": mejor_nota, "eval": eval_cand}])[-4:]
            log(f"Vuelta {v} mejor en práctica -> {mejor_nota}% (motivo: {motivo[:100]})")
        else:
            log(f"Vuelta {v} DESCARTADA -> {eval_cand['nota']}% vs mejor {mejor_nota}% (hace falta +{margen} puntos "
                "sobre los mismos casos y ningun candado absoluto roto)")

    aceptada = False
    nota_oculta_final = None
    if mejor_txt != editable_original:
        if nota_oculta_base is not None:
            res_fin = medir(completo(mejor_txt), "comando_oculto" if cfg.get("comando_oculto") else "", casos_secr)
            nota_oculta_final = res_fin["nota"]
            coste_total = sumar_costes(coste_total, res_fin.get("coste", 0.0))
            log(f"Examen reservado: {nota_oculta_base}% -> {nota_oculta_final}% (mediciones: {res_fin['notas']})")
            aceptada = supera(res_oc, res_fin, "Examen reservado")[0]
            if not aceptada:
                log(f"No mejoró al menos {margen} puntos en el examen reservado. El archivo real no se toca.")
        else:
            aceptada = True
            log("AVISO: aceptada con --sin-examen (sin validación en casos reservados).")
    if aceptada:
        actual = artefacto_path.read_text(encoding="utf-8")
        if partes is None:
            nuevo_txt = mejor_txt if actual == original_txt else None
        else:
            # Solo cuenta el bloque propio: lo editado fuera de las marcas durante la mejora se conserva.
            try:
                p_act = partir_bloque(actual)
            except ValueError:
                p_act = None
            nuevo_txt = p_act[0] + mejor_txt + p_act[2] if p_act and p_act[1] == partes[1] else None
        if nuevo_txt is None:
            log("El archivo de instrucciones cambió durante la mejora; no se sobrescribe. Repite la mejora.")
            aceptada = False
        else:
            _guardar_copia(sim_path.parent, artefacto_path.name, actual)
            escribir_atomico(artefacto_path, nuevo_txt)
            log(f"CONFIRMADO y guardado. Práctica: {nota_base}% -> {mejor_nota}%")
    log(f"Terminado. Coste total aprox.: {fmt_coste(coste_total)}")
    return {"aceptada": aceptada, "nota_practica": mejor_nota, "nota_secreta": nota_oculta_final, "coste": coste_total}


def main():
    # Compatibilidad directa con --config (uso clásico)
    if len(sys.argv) > 1 and sys.argv[1].startswith("--"):
        ap = argparse.ArgumentParser(description="Automejora universal (modo --config)")
        ap.add_argument("--config", required=True)
        ap.add_argument("--modo", choices=["auto", "gepa", "karpathy", "meta"], default="")
        ap.add_argument("--vueltas", type=int, default=0)
        ap.add_argument("--solo-comprobar", action="store_true")
        ap.add_argument("--sin-examen", action="store_true")
        ap.add_argument("--confiar-comandos", action="store_true", help=AYUDA_CONFIAR)
        args = ap.parse_args()
        ejecutar_mejora(args.config, args.modo, args.vueltas, args.solo_comprobar, args.sin_examen,
                        args.confiar_comandos)
        return

    ap = argparse.ArgumentParser(description="Automejora universal para cualquier proyecto (técnico o no técnico).")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_ini = sub.add_parser("iniciar", help="Prepara .automejora/ en cualquier carpeta")
    p_ini.add_argument("carpeta", help="Ruta del proyecto (puede ser nueva o existente)")
    p_ini.add_argument("--tipo", choices=["auto", "general", "codigo"], default="auto")
    p_ini.add_argument("--nombre", default="")
    p_ini.add_argument("--objetivo", default="")
    p_ini.add_argument("--archivo", default="", help="Archivo de instrucciones a mejorar (por defecto detecta o crea instrucciones.md)")
    p_ini.add_argument("--bloqueo", default="", help="Comando fijo de bloqueo opcional (solo proyectos técnicos)")
    p_ini.add_argument("--forzar", action="store_true", help="Sobrescribe config.json si ya existe")

    p_fal = sub.add_parser("fallo", help="Guarda un fallo real como caso de práctica o secreto")
    p_fal.add_argument("carpeta")
    p_fal.add_argument("--entrada", required=True, help="Qué le pediste o el mensaje/documento de entrada")
    p_fal.add_argument("--mal", default="", help="Qué hizo mal la IA (opcional)")
    p_fal.add_argument("--criterio", action="append", required=True, help="Criterio SÍ/NO que debió cumplir (puedes repetirlo)")
    p_fal.add_argument("--bien", default="", help="Ejemplo de respuesta buena (opcional)")
    p_fal.add_argument("--donde", choices=["auto", "practica", "secreto"], default="auto")

    p_est = sub.add_parser("estado", help="Muestra el estado de automejora del proyecto")
    p_est.add_argument("carpeta")

    p_can = sub.add_parser("candado", help="Añade reglas mecánicas (0 tokens) a .automejora/candados.json")
    p_can.add_argument("carpeta")
    p_can.add_argument("--prohibir", action="append", default=[], help="Término prohibido (repetible)")
    p_can.add_argument("--obligar", action="append", default=[], help="Término obligatorio (repetible)")
    p_can.add_argument("--patron-prohibido", action="append", default=[], help="Regex prohibida (repetible)")
    p_can.add_argument("--patron-obligatorio", action="append", default=[], help="Regex obligatoria (repetible)")
    p_can.add_argument("--max-palabras", type=int, default=None)
    p_can.add_argument("--min-palabras", type=int, default=None)
    p_can.add_argument("--absoluto", action="store_true",
                       help="Los candados globales pasan a ser absolutos: romper uno veta la mejora aunque suba la media")

    p_dl = sub.add_parser("desde-leccion", help="Convierte una lección repetida en candado mecánico y/o caso real")
    p_dl.add_argument("carpeta")
    p_dl.add_argument("--texto", required=True, help="Texto de la lección en memoria/lecciones.md")
    p_dl.add_argument("--prohibir", action="append", default=[])
    p_dl.add_argument("--obligar", action="append", default=[])
    p_dl.add_argument("--patron-prohibido", action="append", default=[])
    p_dl.add_argument("--patron-obligatorio", action="append", default=[])
    p_dl.add_argument("--max-palabras", type=int, default=None)
    p_dl.add_argument("--min-palabras", type=int, default=None)
    p_dl.add_argument("--entrada", default="", help="Entrada real para registrar como caso de prueba")
    p_dl.add_argument("--mal", default="", help="Qué hizo mal la IA (opcional)")
    p_dl.add_argument("--criterio", action="append", default=[], help="Criterio SÍ/NO (repetible)")
    p_dl.add_argument("--bien", default="", help="Ejemplo bueno opcional")
    p_dl.add_argument("--donde", choices=["auto", "practica", "secreto"], default="auto")
    p_dl.add_argument("--candado-id", default="", help="Id del candado PreToolUse que bloquea la llamada repetida")
    p_dl.add_argument("--candado-patron", default="", help="Regex de la orden o ruta a bloquear (con --candado-id)")
    p_dl.add_argument("--candado-herramienta", default="Bash", help="Herramienta: Bash, Edit|Write, ... (Bash)")
    p_dl.add_argument("--candado-motivo", default="", help="Motivo que lee el agente (por defecto, la lección)")

    p_mej = sub.add_parser("mejorar", help="Bucle de mejora (ENVÍA instrucciones y casos a Claude/Codex)")
    p_mej.add_argument("carpeta")
    p_mej.add_argument("--modo", choices=["auto", "gepa", "karpathy", "meta"], default="")
    p_mej.add_argument("--vueltas", type=int, default=0)
    p_mej.add_argument("--solo-comprobar", action="store_true")
    p_mej.add_argument("--sin-examen", action="store_true", help="Acepta mejoras sin casos secretos (no recomendado)")
    p_mej.add_argument("--confiar-comandos", action="store_true", help=AYUDA_CONFIAR)

    args = ap.parse_args()
    if args.cmd == "iniciar":
        cmd_iniciar(args)
    elif args.cmd == "fallo":
        cmd_fallo(args)
    elif args.cmd == "candado":
        cmd_candado(args)
    elif args.cmd == "desde-leccion":
        cmd_desde_leccion(args)
    elif args.cmd == "estado":
        cmd_estado(args)
    elif args.cmd == "mejorar":
        cfg_p = Path(args.carpeta).resolve() / ".automejora" / "config.json"
        if not cfg_p.exists():
            raise FileNotFoundError(f"No existe {cfg_p}. Ejecuta primero: python automejora.py iniciar \"{args.carpeta}\"")
        ejecutar_mejora(cfg_p, args.modo, args.vueltas, args.solo_comprobar, args.sin_examen, args.confiar_comandos)


if __name__ == "__main__":
    try:
        main()
    except registro.cargar_motor().politica_ErrorRed as exc:
        print(f"[BLOQUEADO] {exc}", file=sys.stderr)
        sys.exit(3)
