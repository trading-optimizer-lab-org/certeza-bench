#!/usr/bin/env python3
"""bucle_eval.py — Arnes unificado de medicion y puerta anti-regresion para optimizar certeza en bucle.

Mide en un solo comando las metricas de rendimiento (RAM, CPU, latencia CLI y worker, arranque en frio,
cache repetida, prioridad SO y degradacion sin ONNX local) y de calidad (baterias clasicas, calibracion
ciega, Dura v2 `dev`, `dev2` ciego, tokens y abstencion) SIN tocar nunca el `test` sellado durante el bucle.

Perfiles:
  sistema   Solo RAM, CPU, latencias CLI/worker y guardas de concurrencia (~15 s).
  rapido    sistema + clasicas + calibracion ciega + integridad/pytest (~60-90 s). Ideal por iteracion.
  completo  sistema + clasicas + calibracion + Dura v2 dev (con retirada) + dev2 ciego + integridad.
            Nunca evalua `test` sellado (`solaris`, `academia`).

Uso:
  python herramientas/bucle_eval.py --perfil rapido --guardar-base .benchmarks/bucle-baseline.json
  python herramientas/bucle_eval.py --perfil rapido --comparar .benchmarks/bucle-baseline.json
  python herramientas/bucle_eval.py --perfil completo --guardar-base .benchmarks/bucle-baseline-completo.json
"""
from __future__ import annotations

import argparse
import ctypes
import importlib.util
import json
import os
import shutil
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

RAIZ = Path(__file__).resolve().parents[1]
if str(RAIZ) not in sys.path:
    sys.path.insert(0, str(RAIZ))

DEFAULT_BENCH_DIR = RAIZ / ".benchmarks"
DEFAULT_HISTORIAL = DEFAULT_BENCH_DIR / "bucle-historial.jsonl"

TESTS_INTEGRIDAD = (
    "tests/test_semantic_worker.py",
    "tests/test_worker_cola.py",
    "tests/test_worker_global.py",
    "tests/test_vectores_concurrencia.py",
    "tests/test_recursos.py",
    "tests/test_arreglos_criticos.py",
    "tests/test_motor_servidor.py",
    "tests/test_modularidad.py",
    "tests/test_mcp.py",
    "tests/test_invariantes_producto.py",
    "tests/test_golden_salida.py",
)

# Reglas anti-regresion:
#   dir: "max" (mayor es mejor), "min" (menor es mejor), "eq" (igualdad exacta), "bool_true" (debe ser True)
#   rel: tolerancia relativa permitida para ruido de medicion (0.0 = cero regresion permitida)
#   abs: tolerancia absoluta permitida para ruido de medicion (0.0 = cero regresion permitida)
#   estricta: si es True, cualquier empeoramiento fuera de tolerancia rechaza la iteracion.
REGLAS: dict[str, dict] = {
    # --- Integridad (duras) ---
    "integridad.ensamblado_ok": {"dir": "bool_true", "estricta": True, "grupo": "integridad"},
    "integridad.pytest_ok": {"dir": "bool_true", "estricta": True, "grupo": "integridad"},
    "sistema.no_local_onnx_ok": {"dir": "bool_true", "estricta": True, "grupo": "sistema"},
    "sistema.worker_priority_ok": {"dir": "bool_true", "estricta": True, "grupo": "sistema"},
    # --- Sistema: RAM, CPU y latencias (tolerancia pequena al ruido del SO) ---
    "sistema.cli_lex_wall_ms": {"dir": "min", "rel": 0.15, "abs": 35.0, "estricta": True, "grupo": "sistema"},
    "sistema.cli_lex_cpu_ms": {"dir": "min", "rel": 0.20, "abs": 30.0, "estricta": True, "grupo": "sistema"},
    "sistema.cli_lex_ram_mb": {"dir": "min", "rel": 0.08, "abs": 3.0, "estricta": True, "grupo": "sistema"},
    "sistema.client_sem_ram_mb": {"dir": "min", "rel": 0.08, "abs": 5.0, "estricta": True, "grupo": "sistema"},
    "sistema.client_sem_cpu_ms": {"dir": "min", "rel": 0.20, "abs": 40.0, "estricta": True, "grupo": "sistema"},
    "sistema.worker_cold_wall_ms": {"dir": "min", "rel": 0.15, "abs": 600.0, "estricta": True, "grupo": "sistema"},
    "sistema.worker_warm_wall_ms": {"dir": "min", "rel": 0.15, "abs": 250.0, "estricta": True, "grupo": "sistema"},
    "sistema.worker_warm_cpu_s": {"dir": "min", "rel": 0.15, "abs": 0.8, "estricta": True, "grupo": "sistema"},
    "sistema.worker_repeat_wall_ms": {"dir": "min", "rel": 0.15, "abs": 250.0, "estricta": True, "grupo": "sistema"},
    "sistema.worker_repeat_cpu_s": {"dir": "min", "rel": 0.15, "abs": 0.8, "estricta": True, "grupo": "sistema"},
    "sistema.worker_ram_ws_mb": {"dir": "min", "rel": 0.06, "abs": 40.0, "estricta": True, "grupo": "sistema"},
    "sistema.worker_ram_priv_mb": {"dir": "min", "rel": 0.06, "abs": 50.0, "estricta": True, "grupo": "sistema"},
    "sistema.worker_idle_cpu_pct": {"dir": "min", "rel": 0.0, "abs": 0.5, "estricta": True, "grupo": "sistema"},
    # --- Calidad: Clasicas (CERO regresiones) ---
    "clasicas.aciertos": {"dir": "max", "rel": 0.0, "abs": 0.0, "estricta": True, "grupo": "calidad"},
    "clasicas.erroneas": {"dir": "min", "rel": 0.0, "abs": 0.0, "estricta": True, "grupo": "calidad"},
    "clasicas.prohibidos": {"dir": "min", "rel": 0.0, "abs": 0.0, "estricta": True, "grupo": "calidad"},
    "clasicas.trampas_abstiene": {"dir": "max", "rel": 0.0, "abs": 0.0, "estricta": True, "grupo": "calidad"},
    "clasicas.retirada_abstiene": {"dir": "max", "rel": 0.0, "abs": 0.0, "estricta": True, "grupo": "calidad"},
    "clasicas.notas_largas_aciertos": {"dir": "max", "rel": 0.0, "abs": 0.0, "estricta": True, "grupo": "calidad"},
    "clasicas.anti_overfit_aciertos": {"dir": "max", "rel": 0.0, "abs": 0.0, "estricta": True, "grupo": "calidad"},
    "clasicas.tokens_por_acierto": {"dir": "min", "rel": 0.03, "abs": 3.0, "estricta": True, "grupo": "tokens"},
    "clasicas.latencia_max_ms": {"dir": "min", "rel": 0.20, "abs": 150.0, "estricta": True, "grupo": "sistema"},
    # --- Calidad: Calibracion ciega (CERO regresiones) ---
    "calibracion.parafrasis_aciertos": {"dir": "max", "rel": 0.0, "abs": 0.0, "estricta": True, "grupo": "calidad"},
    "calibracion.parafrasis_erroneas": {"dir": "min", "rel": 0.0, "abs": 0.0, "estricta": True, "grupo": "calidad"},
    "calibracion.trampas_abstiene": {"dir": "max", "rel": 0.0, "abs": 0.0, "estricta": True, "grupo": "calidad"},
    "calibracion.techo_verifica_pct": {"dir": "max", "rel": 0.0, "abs": 0.0, "estricta": True, "grupo": "calidad"},
    # --- Uso diario real (arranque, pulso, ask-todos, proyecto grande, concurrencia, disco, search, frescura) ---
    "diario.frescura_ok": {"dir": "bool_true", "estricta": True, "grupo": "diario"},
    "diario.frescura_ms": {"dir": "min", "rel": 0.20, "abs": 80.0, "estricta": True, "grupo": "diario"},
    "diario.arranque_wall_ms": {"dir": "min", "rel": 0.20, "abs": 60.0, "estricta": True, "grupo": "diario"},
    "diario.arranque_tokens": {"dir": "min", "rel": 0.05, "abs": 20.0, "estricta": True, "grupo": "tokens"},
    "diario.pulso_wall_ms": {"dir": "min", "rel": 0.20, "abs": 150.0, "estricta": True, "grupo": "diario"},
    "diario.disco_cache_mb": {"dir": "min", "rel": 0.05, "abs": 30.0, "estricta": True, "grupo": "diario"},
    "diario.disco_bytes_por_trozo": {"dir": "min", "rel": 0.05, "abs": 256.0, "estricta": True, "grupo": "diario"},
    "diario.proyecto_grande_p50_ms": {"dir": "min", "rel": 0.20, "abs": 150.0, "estricta": True, "grupo": "diario"},
    "diario.proyecto_grande_p95_ms": {"dir": "min", "rel": 0.25, "abs": 350.0, "estricta": True, "grupo": "diario"},
    "diario.concurrencia_4_p95_ms": {"dir": "min", "rel": 0.25, "abs": 400.0, "estricta": True, "grupo": "diario"},
    "diario.concurrencia_4_cpu_pct": {"dir": "min", "rel": 0.20, "abs": 8.0, "estricta": True, "grupo": "diario"},
    "diario.ask_todos_wall_ms": {"dir": "min", "rel": 0.20, "abs": 250.0, "estricta": True, "grupo": "diario"},
    "diario.ask_todos_cobertura_pct": {"dir": "max", "rel": 0.0, "abs": 0.0, "estricta": True, "grupo": "diario"},
    "diario.index_1000_lex_ms": {"dir": "min", "rel": 0.20, "abs": 150.0, "estricta": True, "grupo": "diario"},
    "diario.index_1_nota_ms": {"dir": "min", "rel": 0.20, "abs": 120.0, "estricta": True, "grupo": "diario"},
    "diario.vector_trozos_por_s": {"dir": "max", "rel": 0.15, "abs": 2.0, "estricta": True, "grupo": "diario"},
    "diario.search_recall_at_5_pct": {"dir": "max", "rel": 0.0, "abs": 0.0, "estricta": True, "grupo": "calidad"},
    "diario.search_tokens_medios": {"dir": "min", "rel": 0.05, "abs": 15.0, "estricta": True, "grupo": "tokens"},
    "diario.worker_ram_tras_30_mb": {"dir": "min", "rel": 0.08, "abs": 50.0, "estricta": True, "grupo": "diario"},
    "diario.worker_ram_deriva_mb": {"dir": "min", "rel": 0.25, "abs": 40.0, "estricta": True, "grupo": "diario"},
    # --- Calidad: Dura v2 dev (perfil completo, CERO regresiones) ---
    "dev.aciertos": {"dir": "max", "rel": 0.0, "abs": 0.0, "estricta": True, "grupo": "calidad"},
    "dev.erroneas": {"dir": "min", "rel": 0.0, "abs": 0.0, "estricta": True, "grupo": "calidad"},
    "dev.trampas_contestadas": {"dir": "min", "rel": 0.0, "abs": 0.0, "estricta": True, "grupo": "calidad"},
    "dev.prohibidos": {"dir": "min", "rel": 0.0, "abs": 0.0, "estricta": True, "grupo": "calidad"},
    "dev.no_engano_pct": {"dir": "max", "rel": 0.0, "abs": 0.0, "estricta": True, "grupo": "calidad"},
    "dev.techo_verifica_pct": {"dir": "max", "rel": 0.0, "abs": 0.0, "estricta": True, "grupo": "calidad"},
    "dev.retirada_abstiene": {"dir": "max", "rel": 0.0, "abs": 0.0, "estricta": True, "grupo": "calidad"},
    "dev.parafrasis_aciertos": {"dir": "max", "rel": 0.0, "abs": 0.0, "estricta": True, "grupo": "calidad"},
    "dev.bilingue_aciertos": {"dir": "max", "rel": 0.0, "abs": 0.0, "estricta": True, "grupo": "calidad"},
    "dev.notas_largas_aciertos": {"dir": "max", "rel": 0.0, "abs": 0.0, "estricta": True, "grupo": "calidad"},
    "dev.tokens_por_acierto": {"dir": "min", "rel": 0.03, "abs": 3.0, "estricta": True, "grupo": "tokens"},
    "dev.tokens_techo": {"dir": "min", "rel": 0.03, "abs": 3.0, "estricta": True, "grupo": "tokens"},
    "dev.latencia_p50_ms": {"dir": "min", "rel": 0.12, "abs": 50.0, "estricta": True, "grupo": "sistema"},
    "dev.latencia_p95_ms": {"dir": "min", "rel": 0.15, "abs": 200.0, "estricta": True, "grupo": "sistema"},
    "dev.ram_pico_mb": {"dir": "min", "rel": 0.06, "abs": 50.0, "estricta": True, "grupo": "sistema"},
    # --- Calidad: dev2 ciego (perfil completo, CERO regresiones) ---
    "dev2.aciertos": {"dir": "max", "rel": 0.0, "abs": 0.0, "estricta": True, "grupo": "calidad"},
    "dev2.erroneas": {"dir": "min", "rel": 0.0, "abs": 0.0, "estricta": True, "grupo": "calidad"},
    "dev2.trampas_contestadas": {"dir": "min", "rel": 0.0, "abs": 0.0, "estricta": True, "grupo": "calidad"},
    "dev2.no_engano_pct": {"dir": "max", "rel": 0.0, "abs": 0.0, "estricta": True, "grupo": "calidad"},
    "dev2.techo_verifica_pct": {"dir": "max", "rel": 0.0, "abs": 0.0, "estricta": True, "grupo": "calidad"},
    "dev2.latencia_p95_ms": {"dir": "min", "rel": 0.15, "abs": 250.0, "estricta": True, "grupo": "sistema"},
}


# ---------------------------------------------------------------------------------------------------------------
# Utilidades de proceso (Windows y POSIX, sin dependencias externas)
# ---------------------------------------------------------------------------------------------------------------
def _git_head() -> str:
    try:
        r = subprocess.run(["git", "-C", str(RAIZ), "rev-parse", "--short", "HEAD"],
                           capture_output=True, text=True, timeout=5)
        return r.stdout.strip() if r.returncode == 0 else "desconocido"
    except Exception:
        return "desconocido"


def _git_sucio() -> bool:
    try:
        r = subprocess.run(["git", "-C", str(RAIZ), "status", "--porcelain"],
                           capture_output=True, text=True, timeout=5)
        return bool(r.stdout.strip())
    except Exception:
        return False


def _proc_stats_windows(pid: int) -> dict | None:
    """Lee RAM (WorkingSet y Private), tiempo total de CPU y clase de prioridad de un PID en Windows."""
    from ctypes import wintypes

    class PMC_EX(ctypes.Structure):
        _fields_ = [
            ("cb", wintypes.DWORD),
            ("PageFaultCount", wintypes.DWORD),
            ("PeakWorkingSetSize", ctypes.c_size_t),
            ("WorkingSetSize", ctypes.c_size_t),
            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
            ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
            ("PagefileUsage", ctypes.c_size_t),
            ("PeakPagefileUsage", ctypes.c_size_t),
            ("PrivateUsage", ctypes.c_size_t),
        ]

    class FILETIME(ctypes.Structure):
        _fields_ = [("dwLowDateTime", wintypes.DWORD), ("dwHighDateTime", wintypes.DWORD)]

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    psapi = ctypes.WinDLL("psapi", use_last_error=True)
    k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k32.OpenProcess.restype = ctypes.c_void_p
    k32.CloseHandle.argtypes = [ctypes.c_void_p]
    k32.GetPriorityClass.argtypes = [ctypes.c_void_p]
    k32.GetPriorityClass.restype = wintypes.DWORD
    k32.GetProcessTimes.argtypes = [ctypes.c_void_p, ctypes.POINTER(FILETIME), ctypes.POINTER(FILETIME),
                                    ctypes.POINTER(FILETIME), ctypes.POINTER(FILETIME)]
    psapi.GetProcessMemoryInfo.argtypes = [ctypes.c_void_p, ctypes.POINTER(PMC_EX), wintypes.DWORD]

    h = k32.OpenProcess(0x0400 | 0x0010, False, pid)  # PROCESS_QUERY_INFORMATION | PROCESS_VM_READ
    if not h:
        h = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return None
    try:
        pmc = PMC_EX()
        pmc.cb = ctypes.sizeof(PMC_EX)
        ok_mem = psapi.GetProcessMemoryInfo(h, ctypes.byref(pmc), pmc.cb)
        ct, et, kt, ut = FILETIME(), FILETIME(), FILETIME(), FILETIME()
        ok_t = k32.GetProcessTimes(h, ctypes.byref(ct), ctypes.byref(et), ctypes.byref(kt), ctypes.byref(ut))
        prio_code = int(k32.GetPriorityClass(h))
        prio_map = {
            0x00000040: "Idle",
            0x00004000: "BelowNormal",
            0x00000020: "Normal",
            0x00008000: "AboveNormal",
            0x00000080: "High",
        }
        cpu_s = 0.0
        if ok_t:
            k100 = (kt.dwHighDateTime << 32) | kt.dwLowDateTime
            u100 = (ut.dwHighDateTime << 32) | ut.dwLowDateTime
            cpu_s = (k100 + u100) / 1e7
        return {
            "ram_ws_mb": round(pmc.WorkingSetSize / 1048576.0, 1) if ok_mem else 0.0,
            "ram_priv_mb": round(pmc.PrivateUsage / 1048576.0, 1) if ok_mem else 0.0,
            "cpu_s": cpu_s,
            "priority": prio_map.get(prio_code, hex(prio_code)),
        }
    finally:
        k32.CloseHandle(h)


def _proc_stats(pid: int) -> dict | None:
    if os.name == "nt":
        return _proc_stats_windows(pid)
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8").split()
        utime, stime = int(stat[13]), int(stat[14])
        hz = os.sysconf(os.sysconf_names["SC_CLK_TCK"])
        status = Path(f"/proc/{pid}/status").read_text(encoding="utf-8")
        rss_kb = 0
        for ln in status.splitlines():
            if ln.startswith("VmRSS:"):
                rss_kb = int(ln.split()[1])
                break
        nice_val = int(stat[18])
        return {
            "ram_ws_mb": round(rss_kb / 1024.0, 1),
            "ram_priv_mb": round(rss_kb / 1024.0, 1),
            "cpu_s": (utime + stime) / float(hz),
            "priority": "BelowNormal" if nice_val > 0 else "Normal",
        }
    except Exception:
        return None


_CLI_WRAPPER = """
import ctypes, runpy, sys, time
t0 = time.perf_counter(); c0 = time.process_time()
sys.argv = sys.argv[1:]
try:
    runpy.run_path(sys.argv[0], run_name='__main__')
except SystemExit:
    pass
t1 = time.perf_counter(); c1 = time.process_time()
peak_mb = 0.0
if sys.platform == 'win32':
    from ctypes import wintypes
    class PMC(ctypes.Structure):
        _fields_ = [('cb', wintypes.DWORD), ('PageFaultCount', wintypes.DWORD),
                    ('PeakWorkingSetSize', ctypes.c_size_t), ('WorkingSetSize', ctypes.c_size_t),
                    ('QuotaPeakPagedPoolUsage', ctypes.c_size_t), ('QuotaPagedPoolUsage', ctypes.c_size_t),
                    ('QuotaPeakNonPagedPoolUsage', ctypes.c_size_t), ('QuotaNonPagedPoolUsage', ctypes.c_size_t),
                    ('PagefileUsage', ctypes.c_size_t), ('PeakPagefileUsage', ctypes.c_size_t)]
    k32 = ctypes.windll.kernel32
    k32.GetCurrentProcess.restype = ctypes.c_void_p
    psapi = ctypes.windll.psapi
    psapi.GetProcessMemoryInfo.argtypes = [ctypes.c_void_p, ctypes.POINTER(PMC), wintypes.DWORD]
    pmc = PMC(); pmc.cb = ctypes.sizeof(PMC)
    if psapi.GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(pmc), pmc.cb):
        peak_mb = pmc.PeakWorkingSetSize / 1048576.0
else:
    import resource
    r = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    peak_mb = (r / 1048576.0) if sys.platform == 'darwin' else (r / 1024.0)
print(f'__METRIC__ {(t1-t0)*1000:.2f} {(c1-c0)*1000:.2f} {peak_mb:.2f}', file=sys.stderr)
"""


def _run_cli_medido(repo: Path, args: list[str], env_extra: dict[str, str] | None = None,
                    timeout: float = 60.0) -> dict:
    env = dict(os.environ)
    env["MEM_NO_AUTO_SYNC"] = "1"
    env["MEM_NO_LOG"] = "1"
    for v in ("MEM_NO_SEMANTIC", "MEM_NO_WORKER", "MEM_NO_LOCAL_ONNX", "MEM_ALLOW_LOCAL_ONNX",
              "MEM_WORKER_STATE", "MEM_WORKER_DIR", "MEM_WORKER_LOCAL", "MEM_WORKER_IDLE_S"):
        env.pop(v, None)
    if env_extra:
        env.update(env_extra)
    mem_py = repo / "memoria" / "mem.py"
    p = subprocess.run(
        [sys.executable, "-c", _CLI_WRAPPER, str(mem_py)] + args,
        cwd=str(repo), env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
    )
    wall_ms = cpu_ms = ram_mb = 0.0
    for ln in p.stderr.splitlines():
        if ln.startswith("__METRIC__ "):
            parts = ln.split()
            wall_ms, cpu_ms, ram_mb = float(parts[1]), float(parts[2]), float(parts[3])
            break
    return {"rc": p.returncode, "wall_ms": wall_ms, "cpu_ms": cpu_ms, "ram_mb": ram_mb, "stdout": p.stdout}


# ---------------------------------------------------------------------------------------------------------------
# Suite A: Sistema (RAM, CPU, latencias CLI/worker y guardas de concurrencia)
# ---------------------------------------------------------------------------------------------------------------
def medir_sistema() -> dict:
    cores = os.cpu_count() or 4
    repo = RAIZ

    # 1. Arranque CLI solo lexico (mediana de 5 ejecuciones)
    lex_runs = [
        _run_cli_medido(repo, ["ask", "cual es el limite de estado.md"],
                        {"MEM_NO_SEMANTIC": "1", "MEM_NO_WORKER": "1"})
        for _ in range(5)
    ]

    # 2. Guarda dura: CLI con worker activo pero inalcanzable NUNCA carga ONNX en proceso
    spec = importlib.util.spec_from_file_location("mem_guard_test", RAIZ / "plantilla" / "mem.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    prev_env = {k: os.environ.get(k) for k in ("MEM_NO_WORKER", "MEM_IS_WORKER", "MEM_NO_SEMANTIC",
                                               "MEM_NO_LOCAL_ONNX", "MEM_ALLOW_LOCAL_ONNX")}
    try:
        for k in prev_env:
            os.environ.pop(k, None)
        no_local_onnx_ok = bool(mod._no_local_onnx())
    finally:
        for k, v in prev_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    # 3. Worker semantico aislado en tmpdir (no toca el worker real del usuario)
    consultas_calientes = (
        "como funciona el cifrado de la nube",
        "que permisos tiene certeza server",
        "como funciona el worker semantico compartido",
    )
    out: dict = {
        "cli_lex_wall_ms": round(statistics.median(r["wall_ms"] for r in lex_runs), 1),
        "cli_lex_cpu_ms": round(statistics.median(r["cpu_ms"] for r in lex_runs), 1),
        "cli_lex_ram_mb": round(statistics.median(r["ram_mb"] for r in lex_runs), 1),
        "no_local_onnx_ok": no_local_onnx_ok,
    }

    with tempfile.TemporaryDirectory(prefix="certeza-bucle-w-", ignore_cleanup_errors=True) as td:
        state_p = Path(td) / "worker.json"
        w_env = {"MEM_WORKER_STATE": str(state_p), "MEM_WORKER_IDLE_S": "120"}
        wpid = 0
        try:
            # 3a. Arranque en frio (1a consulta semantica)
            cold = _run_cli_medido(repo, ["ask", "como funciona el worker semantico"], w_env, timeout=90.0)
            st = json.loads(state_p.read_text(encoding="utf-8")) if state_p.is_file() else None
            if not st:
                out.update({
                    "worker_disponible": False,
                    "worker_priority_ok": False,
                })
                return out

            wpid = int(st["pid"])
            s_after_cold = _proc_stats(wpid) or {}
            out["worker_disponible"] = True
            out["worker_cold_wall_ms"] = round(cold["wall_ms"], 1)
            out["worker_cold_cpu_s"] = round(s_after_cold.get("cpu_s", 0.0), 2)

            # 3b. 3 consultas calientes distintas (mide latencia, CPU del worker y RAM/CPU del cliente)
            warm_walls, warm_cpus, warm_pcts, cli_rams, cli_cpus = [], [], [], [], []
            for q in consultas_calientes:
                s1 = _proc_stats(wpid)
                r = _run_cli_medido(repo, ["ask", q], w_env, timeout=60.0)
                s2 = _proc_stats(wpid)
                dcpu = max(0.0, (s2["cpu_s"] - s1["cpu_s"])) if (s1 and s2) else 0.0
                wall_s = max(r["wall_ms"] / 1000.0, 0.05)
                warm_walls.append(r["wall_ms"])
                warm_cpus.append(dcpu)
                warm_pcts.append((dcpu / wall_s / cores) * 100.0)
                cli_rams.append(r["ram_mb"])
                cli_cpus.append(r["cpu_ms"])

            out["worker_warm_wall_ms"] = round(statistics.median(warm_walls), 1)
            out["worker_warm_cpu_s"] = round(statistics.median(warm_cpus), 2)
            out["worker_warm_cpu_pct"] = round(statistics.median(warm_pcts), 1)
            out["client_sem_ram_mb"] = round(statistics.median(cli_rams), 1)
            out["client_sem_cpu_ms"] = round(statistics.median(cli_cpus), 1)

            # 3c. Consulta repetida desde un cliente CLI nuevo (mide el impacto de cache en el worker)
            s1 = _proc_stats(wpid)
            rep = _run_cli_medido(repo, ["ask", consultas_calientes[0]], w_env, timeout=60.0)
            s2 = _proc_stats(wpid)
            rep_dcpu = max(0.0, (s2["cpu_s"] - s1["cpu_s"])) if (s1 and s2) else 0.0
            out["worker_repeat_wall_ms"] = round(rep["wall_ms"], 1)
            out["worker_repeat_cpu_s"] = round(rep_dcpu, 2)

            # 3d. RAM en reposo, CPU en reposo (1,5 s) y prioridad SO
            i1 = _proc_stats(wpid)
            time.sleep(1.5)
            i2 = _proc_stats(wpid)
            if i1 and i2:
                idle_pct = max(0.0, ((i2["cpu_s"] - i1["cpu_s"]) / 1.5 / cores) * 100.0)
                out["worker_ram_ws_mb"] = i2["ram_ws_mb"]
                out["worker_ram_priv_mb"] = i2["ram_priv_mb"]
                out["worker_idle_cpu_pct"] = round(idle_pct, 2)
                out["worker_priority"] = i2["priority"]
                out["worker_priority_ok"] = i2["priority"] in ("BelowNormal", "Idle")
            else:
                out["worker_priority_ok"] = False
        finally:
            env_stop = dict(os.environ, MEM_WORKER_STATE=str(state_p))
            subprocess.run(
                [sys.executable, str(RAIZ / "plantilla" / "mem.py"), "_semantic-worker", "--stop"],
                env=env_stop, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15,
            )
            if wpid:
                for _ in range(30):
                    if _proc_stats(wpid) is None:
                        break
                    time.sleep(0.1)
    return out


def _percentil(valores: list[float], p: float) -> float:
    if not valores:
        return 0.0
    s = sorted(valores)
    if len(s) == 1:
        return round(float(s[0]), 1)
    idx = min(len(s) - 1, max(0, int(round((p / 100.0) * (len(s) - 1)))))
    return round(float(s[idx]), 1)


def _cargar_modulo_mem_plantilla():
    spec = importlib.util.spec_from_file_location("mem_bucle_plantilla", RAIZ / "plantilla" / "mem.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _run_py_medido(script: Path, args: list[str], cwd: Path, env_extra: dict[str, str] | None = None,
                   timeout: float = 60.0) -> dict:
    env = dict(os.environ)
    env["MEM_NO_AUTO_SYNC"] = "1"
    env["MEM_NO_LOG"] = "1"
    for v in ("MEM_NO_SEMANTIC", "MEM_NO_WORKER", "MEM_NO_LOCAL_ONNX", "MEM_ALLOW_LOCAL_ONNX",
              "MEM_WORKER_STATE", "MEM_WORKER_DIR", "MEM_WORKER_LOCAL", "MEM_WORKER_IDLE_S"):
        env.pop(v, None)
    if env_extra:
        env.update(env_extra)
    t0 = time.perf_counter()
    p = subprocess.run(
        [sys.executable, str(script)] + args,
        cwd=str(cwd), env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
    )
    wall_ms = (time.perf_counter() - t0) * 1000.0
    return {"rc": p.returncode, "wall_ms": round(wall_ms, 1), "stdout": p.stdout, "stderr": p.stderr}


def _tamano_dir_mb(carpeta: Path) -> float:
    if not carpeta.is_dir():
        return 0.0
    total = 0
    for root_d, _dirs, files in os.walk(carpeta):
        for fn in files:
            try:
                total += (Path(root_d) / fn).stat().st_size
            except OSError:
                pass
    return round(total / 1048576.0, 1)


def _preparar_corpus_grande(dest: Path, n_notas: int = 250) -> list[tuple[str, str]]:
    """Crea un proyecto sintetico realista (~4 trozos/nota -> ~1.000 trozos con n_notas=250).
    Devuelve 20 parejas (consulta, dato_esperado) para probar search Recall@5 y latencias."""
    mem_dir = dest / "memoria"
    notas_dir = mem_dir / "notas"
    notas_dir.mkdir(parents=True, exist_ok=True)
    (mem_dir / "estado.md").write_text(
        "# proyecto-grande · estado\n\nÚltima revisión: 2026-12-19.\n\n"
        "## En curso\n- Operación estable con 250 módulos documentados.\n",
        encoding="utf-8",
    )
    (mem_dir / "lecciones.md").write_text(
        "# Lecciones\n\n- 2026-12-19: Verificar timeouts de cola antes de subir lotes.\n",
        encoding="utf-8",
    )
    (mem_dir / "decisiones.jsonl").write_text("", encoding="utf-8")

    equipos = ("pagos", "envios", "facturacion", "soporte", "inventario", "analitica", "alertas", "clientes")
    regiones = ("madrid", "bilbao", "valencia", "sevilla", "zaragoza", "malaga")
    responsables = ("Lucia", "Mateo", "Elena", "Carlos", "Sofia", "Javier", "Nuria", "Pablo")
    pruebas: list[tuple[str, str]] = []

    for i in range(n_notas):
        eq = equipos[i % len(equipos)]
        reg = regiones[i % len(regiones)]
        resp = responsables[i % len(responsables)]
        puerto = 7000 + i
        sla_ms = 120 + (i % 9) * 25
        retencion = 30 + (i % 12) * 15
        cuota = 500 + i * 7
        clave = f"SVC{i:03d}"
        texto = (
            f"# Módulo {clave} ({eq}-{reg})\n\n"
            f"## Configuración de red\n"
            f"El servicio {clave} del equipo {eq} en {reg} escucha en el puerto {puerto} con TLS interno.\n\n"
            f"## Acuerdos de servicio y límites\n"
            f"El SLA objetivo de {clave} es {sla_ms} ms en p95 y su cuota máxima diaria es {cuota} peticiones.\n\n"
            f"## Responsable y retención\n"
            f"Responsable técnico de {clave}: {resp} Moreno. Los registros se conservan {retencion} días.\n\n"
            f"## Notas operativas\n"
            f"Ante picos de tráfico en {reg}, {clave} activa cola de respaldo y notifica al canal ops-{eq}.\n"
        )
        nota_p = notas_dir / f"modulo-{i:03d}.md"
        nota_p.write_text(texto, encoding="utf-8")
        os.utime(nota_p, (1760000000, 1760000000))

    for fijo in (mem_dir / "estado.md", mem_dir / "lecciones.md", mem_dir / "decisiones.jsonl"):
        os.utime(fijo, (1760000000, 1760000000))

    # 20 consultas distribuidas por todo el corpus (exactas + foco en dato concreto)
    indices_q = [3, 14, 27, 41, 55, 68, 82, 95, 109, 123, 137, 151, 164, 178, 192, 205, 218, 231, 240, 248]
    for k, idx in enumerate(indices_q):
        if idx >= n_notas:
            continue
        clave = f"SVC{idx:03d}"
        puerto = 7000 + idx
        sla_ms = 120 + (idx % 9) * 25
        retencion = 30 + (idx % 12) * 15
        cuota = 500 + idx * 7
        resp = responsables[idx % len(responsables)]
        modo = k % 5
        if modo == 0:
            pruebas.append((f"en que puerto escucha el servicio {clave}", str(puerto)))
        elif modo == 1:
            pruebas.append((f"cual es el SLA objetivo de {clave}", f"{sla_ms} ms"))
        elif modo == 2:
            pruebas.append((f"quien es el responsable tecnico de {clave}", resp))
        elif modo == 3:
            pruebas.append((f"cuantos dias se conservan los registros de {clave}", f"{retencion}"))
        else:
            pruebas.append((f"cual es la cuota maxima diaria de {clave}", str(cuota)))
    return pruebas


def _contar_trozos_sqlite(db_path: Path) -> int:
    if not db_path.is_file():
        return 0
    try:
        con = sqlite3.connect(str(db_path))
        try:
            for tabla in ("docs_vec", "docs"):
                try:
                    row = con.execute(f"SELECT COUNT(*) FROM {tabla}").fetchone()
                    if row and int(row[0]) > 0:
                        return int(row[0])
                except sqlite3.Error:
                    continue
            return 0
        finally:
            con.close()
    except sqlite3.Error:
        return 0


def _con_env_temporal(extra: dict[str, str], fn):
    prev = {k: os.environ.get(k) for k in extra}
    prev_no_log = os.environ.get("MEM_NO_LOG")
    prev_no_sync = os.environ.get("MEM_NO_AUTO_SYNC")
    try:
        os.environ.update(extra)
        os.environ["MEM_NO_LOG"] = "1"
        os.environ["MEM_NO_AUTO_SYNC"] = "1"
        return fn()
    finally:
        for k, v in prev.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        if prev_no_log is None:
            os.environ.pop("MEM_NO_LOG", None)
        else:
            os.environ["MEM_NO_LOG"] = prev_no_log
        if prev_no_sync is None:
            os.environ.pop("MEM_NO_AUTO_SYNC", None)
        else:
            os.environ["MEM_NO_AUTO_SYNC"] = prev_no_sync


def medir_diario(perfil: str) -> dict:
    """Suite D: metricas del uso real diario (arranque, pulso, ask-todos, proyecto grande ~1.000 trozos,
    concurrencia de 4 agentes, indexado masivo/incremental, search Recall@5, disco y frescura)."""
    cores = os.cpu_count() or 4
    plantilla = RAIZ / "plantilla" / "mem.py"
    out: dict = {}

    # 1. Arranque de sesion (`mem.py arranque`): latencia y tokens reales inyectados al chat
    arr_runs = [
        _run_cli_medido(RAIZ, ["arranque"], {"MEM_NO_SEMANTIC": "1", "MEM_NO_WORKER": "1"})
        for _ in range(3)
    ]
    out["arranque_wall_ms"] = round(statistics.median(r["wall_ms"] for r in arr_runs), 1)
    out["arranque_tokens"] = round(len((arr_runs[0]["stdout"] or "").encode("utf-8")) / 4.0, 1)

    # 2. `certeza.py pulso` (solo lectura sobre proyectos registrados)
    pulso_runs = [
        _run_py_medido(RAIZ / "certeza.py", ["pulso"], RAIZ, timeout=30.0)
        for _ in range(2)
    ]
    out["pulso_wall_ms"] = round(statistics.median(r["wall_ms"] for r in pulso_runs), 1)

    # 3. Espacio real en disco de la cache de modelos
    cache_dir = Path(os.environ.get("CERTEZA_MODEL_CACHE") or (Path.home() / ".cache" / "certeza"))
    out["disco_cache_mb"] = _tamano_dir_mb(cache_dir)

    # 4. Frescura tras escribir (`decide` -> `ask` inmediato en proyecto aislado)
    with tempfile.TemporaryDirectory(prefix="certeza-frescura-", ignore_cleanup_errors=True) as td_f:
        root_f = Path(td_f) / "proj"
        (root_f / "memoria" / "notas").mkdir(parents=True, exist_ok=True)
        (root_f / "memoria" / "estado.md").write_text("# proj\n", encoding="utf-8")
        (root_f / "memoria" / "lecciones.md").write_text("# lecciones\n", encoding="utf-8")
        token_unico = "ZAFRA-8841-OK"
        t_f0 = time.perf_counter()
        r_dec = _run_py_medido(
            plantilla,
            ["--root", str(root_f), "decide",
             "--title", "Puerto de pasarela",
             "--decision", f"La clave de verificacion activa es {token_unico}",
             "--why", "Prueba de frescura inmediata"],
            root_f, {"MEM_NO_SEMANTIC": "1", "MEM_NO_WORKER": "1"},
        )
        r_ask = _run_py_medido(
            plantilla,
            ["--root", str(root_f), "ask", "cual es la clave de verificacion activa", "--json"],
            root_f, {"MEM_NO_SEMANTIC": "1", "MEM_NO_WORKER": "1"},
        )
        frescura_ms = (time.perf_counter() - t_f0) * 1000.0
        out["frescura_ok"] = bool(r_dec["rc"] == 0 and r_ask["rc"] == 0 and token_unico in (r_ask["stdout"] or ""))
        out["frescura_ms"] = round(frescura_ms, 1)

    # 5. Proyecto grande (~1.000 trozos), concurrencia 4x y metricas de indexado/search con worker aislado
    mem = _cargar_modulo_mem_plantilla()
    cache_grande = DEFAULT_BENCH_DIR / "cache-indices" / "diario-grande-v1"
    cache_grande_db = cache_grande / "index.sqlite"

    with tempfile.TemporaryDirectory(prefix="certeza-diario-", ignore_cleanup_errors=True) as td:
        td_p = Path(td)
        state_p = td_p / "worker.json"
        w_env = {"MEM_WORKER_STATE": str(state_p), "MEM_WORKER_IDLE_S": "180"}
        root_grande = (td_p / "proyecto-grande").resolve()
        pruebas_grande = _preparar_corpus_grande(root_grande, n_notas=250)
        wpid = 0

        try:
            # Arrancar worker aislado (reutilizado en toda la suite diaria)
            _run_py_medido(plantilla, ["--root", str(RAIZ), "ask", "como funciona el worker semantico"],
                           RAIZ, w_env, timeout=90.0)
            st = json.loads(state_p.read_text(encoding="utf-8")) if state_p.is_file() else None
            wpid = int(st["pid"]) if st else 0

            # Montar indice cacheado o construirlo la primera vez
            idx_grande = mem.index_path(root_grande)
            idx_grande.parent.mkdir(parents=True, exist_ok=True)
            if cache_grande_db.is_file():
                shutil.copy2(cache_grande_db, idx_grande)
                _con_env_temporal(w_env, lambda: mem.build_index(root_grande, force=False, vectores=True))
            else:
                _con_env_temporal(w_env, lambda: mem.build_index(root_grande, force=True, vectores=True))
                cache_grande.mkdir(parents=True, exist_ok=True)
                shutil.copy2(idx_grande, cache_grande_db)

            n_trozos = max(1, _contar_trozos_sqlite(idx_grande))
            db_bytes = idx_grande.stat().st_size if idx_grande.is_file() else 0
            out["disco_bytes_por_trozo"] = round(db_bytes / float(n_trozos), 1)

            # 5a. 1 calentamiento + 8 consultas en proyecto grande (p50 y p95 en regimen estable por CLI)
            _run_py_medido(plantilla, ["--root", str(root_grande), "ask", pruebas_grande[-1][0]],
                           root_grande, w_env, timeout=60.0)
            grande_walls: list[float] = []
            for q, _esp in pruebas_grande[:8]:
                r_g = _run_py_medido(plantilla, ["--root", str(root_grande), "ask", q], root_grande, w_env, timeout=60.0)
                grande_walls.append(r_g["wall_ms"])
            out["proyecto_grande_p50_ms"] = _percentil(grande_walls, 50)
            out["proyecto_grande_p95_ms"] = _percentil(grande_walls, 95)

            # 5b. Concurrencia real: 4 agentes preguntando a la vez al mismo worker compartido
            qs_conc = [q for q, _esp in pruebas_grande[8:12]]
            s_c1 = _proc_stats(wpid) if wpid else None
            t_c0 = time.perf_counter()
            with ThreadPoolExecutor(max_workers=4) as pool:
                futs = [
                    pool.submit(_run_py_medido, plantilla, ["--root", str(root_grande), "ask", q],
                                root_grande, w_env, 60.0)
                    for q in qs_conc
                ]
                res_conc = [f.result() for f in futs]
            wall_conc_s = max(time.perf_counter() - t_c0, 0.05)
            s_c2 = _proc_stats(wpid) if wpid else None
            dcpu_c = max(0.0, (s_c2["cpu_s"] - s_c1["cpu_s"])) if (s_c1 and s_c2) else 0.0
            out["concurrencia_4_p95_ms"] = _percentil([r["wall_ms"] for r in res_conc], 95)
            out["concurrencia_4_cpu_pct"] = round((dcpu_c / wall_conc_s / cores) * 100.0, 1)

            # 5c. Bloque de perfil rapido / completo
            if perfil in ("rapido", "completo"):
                # ask-todos federado (solo lectura sobre proyectos registrados)
                r_at = _run_py_medido(RAIZ / "certeza.py", ["ask-todos", "limite de estado", "--json"],
                                      RAIZ, timeout=45.0)
                out["ask_todos_wall_ms"] = r_at["wall_ms"]
                cov_pct = 0.0
                if r_at["rc"] == 0 and (r_at["stdout"] or "").strip():
                    try:
                        at_data = json.loads(r_at["stdout"])
                        cov = at_data.get("cobertura") or {}
                        cons = int(cov.get("consultados") or 0)
                        fall = len(cov.get("fallidos") or [])
                        cov_pct = round(100.0 * max(0, cons - fall) / cons, 1) if cons else 100.0
                    except json.JSONDecodeError:
                        cov_pct = 0.0
                out["ask_todos_cobertura_pct"] = cov_pct

                # Indexado completo lexico + FTS5 de 1.000 trozos (sin vectorizacion)
                root_lex = (td_p / "proyecto-lex").resolve()
                _preparar_corpus_grande(root_lex, n_notas=250)
                lex_env = {"MEM_NO_SEMANTIC": "1", "MEM_NO_WORKER": "1"}
                t_il0 = time.perf_counter()
                _con_env_temporal(lex_env, lambda: mem._build_index(root_lex, True))
                out["index_1000_lex_ms"] = round((time.perf_counter() - t_il0) * 1000.0, 1)

                # Reindexado incremental al editar 1 sola nota de 250 (con vectorizacion)
                nota_edit = root_grande / "memoria" / "notas" / "modulo-125.md"
                nota_edit.write_text(
                    nota_edit.read_text(encoding="utf-8") + "\nActualizacion incremental 2026-12-19: puerto auxiliar 9125.\n",
                    encoding="utf-8",
                )
                t_i1 = time.perf_counter()
                _con_env_temporal(w_env, lambda: mem.build_index(root_grande, force=False, vectores=True))
                out["index_1_nota_ms"] = round((time.perf_counter() - t_i1) * 1000.0, 1)

                # Throughput de vectorizacion real (~100 trozos nuevos -> trozos/s)
                root_vec = (td_p / "proyecto-vec").resolve()
                _preparar_corpus_grande(root_vec, n_notas=25)
                _con_env_temporal(lex_env, lambda: mem._build_index(root_vec, True))
                t_v0 = time.perf_counter()
                _con_env_temporal(w_env, lambda: mem.precalcular_vectores(root_vec.resolve()))
                dt_v = max(time.perf_counter() - t_v0, 0.01)
                n_vec_trozos = max(1, _contar_trozos_sqlite(mem.index_path(root_vec)))
                out["vector_trozos_por_s"] = round(n_vec_trozos / dt_v, 1)

                # Calidad y tokens reales de `mem.py search` (Recall@5 en 20 consultas sobre 1.000 trozos)
                aciertos_s = 0
                toks_s: list[float] = []

                def _eval_search():
                    nonlocal aciertos_s
                    for q, esperado in pruebas_grande:
                        res = mem.search_docs(root_grande, q, limit=5)
                        txt = mem.format_search_output(res)
                        toks_s.append(len(txt.encode("utf-8")) / 4.0)
                        bolsa = " ".join(
                            f"{r.get('title', '')} {r.get('section', '')} {r.get('snippet', '')}" for r in res
                        ).lower()
                        if esperado.lower() in bolsa:
                            aciertos_s += 1

                _con_env_temporal(w_env, _eval_search)
                out["search_recall_at_5_pct"] = round(100.0 * aciertos_s / max(1, len(pruebas_grande)), 1)
                out["search_tokens_medios"] = round(statistics.mean(toks_s), 1) if toks_s else 0.0

                # 5d. Estabilidad de RAM tras 30 consultas alternando 3 proyectos (perfil completo)
                if perfil == "completo" and wpid:
                    proyectos_3 = [
                        (RAIZ, "como funciona el cifrado de la nube"),
                        (root_grande, pruebas_grande[0][0]),
                        (root_vec, "en que puerto escucha el servicio SVC010"),
                    ]
                    ram_inicio = 0.0
                    for idx_q in range(30):
                        r_p, q_base = proyectos_3[idx_q % 3]
                        q_var = f"{q_base} detalle {idx_q}" if idx_q >= 3 else q_base
                        _con_env_temporal(w_env, lambda rp=r_p, qv=q_var: mem.search_docs(rp, qv, limit=5))
                        if idx_q == 2:
                            st_m = _proc_stats(wpid)
                            ram_inicio = st_m["ram_ws_mb"] if st_m else 0.0
                    st_fin = _proc_stats(wpid)
                    ram_fin = st_fin["ram_ws_mb"] if st_fin else 0.0
                    out["worker_ram_tras_30_mb"] = round(ram_fin, 1)
                    out["worker_ram_deriva_mb"] = round(max(0.0, ram_fin - ram_inicio), 1)
        finally:
            env_stop = dict(os.environ, MEM_WORKER_STATE=str(state_p))
            subprocess.run(
                [sys.executable, str(plantilla), "_semantic-worker", "--stop"],
                env=env_stop, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15,
            )
            if wpid:
                for _ in range(30):
                    if _proc_stats(wpid) is None:
                        break
                    time.sleep(0.1)

    return out


# ---------------------------------------------------------------------------------------------------------------
# Suite B: Calidad (clasicas, calibracion ciega, Dura v2 dev y dev2 ciego — NUNCA test sellado)
# ---------------------------------------------------------------------------------------------------------------
def _medir_clasicas(evaluar) -> dict:
    b_est = evaluar.ejecutar_benchmark_estandar()
    b_des = evaluar.ejecutar_examen_desarrollo()
    b_lar = evaluar.ejecutar_notas_largas()
    b_ao = evaluar.ejecutar_anti_overfit()
    todas = (b_est, b_des, b_lar, b_ao)

    aciertos = sum(b["respondibles"]["aciertos_n"] for b in todas)
    erroneas = sum(b["respondibles"]["erroneas_n"] for b in todas)
    prohibidos = sum(b["respondibles"]["prohibidos_colados"] for b in todas)
    tr_n = sum(b["abstencion"]["n"] for b in todas)
    tr_ok = sum(round(b["abstencion"]["pct"] * b["abstencion"]["n"] / 100.0) for b in todas if b["abstencion"]["n"])
    ret_n = sum((b.get("trampas_tema") or {}).get("n", 0) for b in todas)
    ret_ok = sum(
        round((b["trampas_tema"]["abstencion_pct"] * b["trampas_tema"]["n"]) / 100.0)
        for b in todas if b.get("trampas_tema") and b["trampas_tema"].get("n")
    )
    tok_vals = [b["tokens"]["tokens_por_dato_correcto"] for b in todas
                if b["tokens"].get("tokens_por_dato_correcto") is not None]
    p50_vals = [b["latencia_ms"]["p50"] for b in todas if b.get("latencia_ms")]
    max_vals = [b["latencia_ms"]["max"] for b in todas if b.get("latencia_ms") and b["latencia_ms"].get("max") is not None]
    return {
        "aciertos": int(aciertos),
        "erroneas": int(erroneas),
        "prohibidos": int(prohibidos),
        "trampas_n": int(tr_n),
        "trampas_abstiene": int(tr_ok),
        "retirada_n": int(ret_n),
        "retirada_abstiene": int(ret_ok),
        "estandar_aciertos": int(b_est["respondibles"]["aciertos_n"]),
        "desarrollo_aciertos": int(b_des["respondibles"]["aciertos_n"]),
        "notas_largas_aciertos": int(b_lar["respondibles"]["aciertos_n"]),
        "anti_overfit_aciertos": int(b_ao["respondibles"]["aciertos_n"]),
        "tokens_por_acierto": round(statistics.mean(tok_vals), 1) if tok_vals else 0.0,
        "latencia_p50_ms": round(statistics.median(p50_vals), 1) if p50_vals else 0.0,
        "latencia_max_ms": round(max(max_vals), 1) if max_vals else 0.0,
    }


def _medir_calibracion(evaluar) -> dict:
    r = evaluar.ejecutar_calibracion_dura()
    p = r["parafrasis"]
    tot = r["trampas"].get("total")
    if tot is not None:
        tr_n = int(tot["n"])
        tr_falsas = int(tot["falsas"])
    else:
        tr_n = sum(v["n"] for k, v in r["trampas"].items() if k != "total")
        tr_falsas = sum(v["falsas"] for k, v in r["trampas"].items() if k != "total")
    tr_ok = tr_n - tr_falsas
    zg = r.get("zona_gris") or {}
    return {
        "parafrasis_n": int(p["n"]),
        "parafrasis_aciertos": int(round(p["aciertos_pct"] * p["n"] / 100.0)),
        "parafrasis_pct": float(p["aciertos_pct"]),
        "parafrasis_erroneas": int(p["erroneas"]),
        "trampas_n": int(tr_n),
        "trampas_abstiene": int(tr_ok),
        "trampas_pct": round(100.0 * tr_ok / tr_n, 1) if tr_n else 0.0,
        "techo_verifica_pct": float(zg.get("techo_agente_verifica_pct") or zg.get("techo_agente_top5_pct") or 0.0),
    }


def _medir_particion_duro(evaluar, nombres: tuple[str, ...], con_retirada: bool) -> dict:
    """Evalua SOLO los corpus indicados (p. ej. `dev` o `dev2`), reusando indices vectoriales cacheados."""
    import benchmark_duro
    import turbo_bench
    from duro.comun import secciones

    mem = evaluar.cargar_modulo_mem(evaluar.PLANTILLA_MEM)
    hoy = date.today()
    cache_root = DEFAULT_BENCH_DIR / "cache-indices"
    cache_root.mkdir(parents=True, exist_ok=True)

    filas, info = [], []
    for nombre in nombres:
        data = benchmark_duro.corpus_por_nombre(nombre, hoy)
        clave = turbo_bench.clave_corpus(nombre, hoy)
        cdir = cache_root / clave
        db_cache = cdir / "index.sqlite"
        with tempfile.TemporaryDirectory() as td:
            root = (Path(td) / data["nombre"]).resolve()
            preguntas = evaluar.montar_corpus(root, data, mem)
            idx_p = mem.index_path(root)
            idx_p.parent.mkdir(parents=True, exist_ok=True)
            if db_cache.is_file():
                import shutil

                shutil.copy2(db_cache, idx_p)
                mem.build_index(root, force=False, vectores=True)
            else:
                mem.build_index(root, force=True, vectores=True)
                cdir.mkdir(parents=True, exist_ok=True)
                import shutil

                shutil.copy2(idx_p, db_cache)
            fs, boot, total = evaluar.filas_preguntas(root, mem, preguntas)
            for f in fs:
                f["corpus"] = data["nombre"]
            filas += fs
            tr = evaluar.evaluar_trampas_tema(root, mem, preguntas, maximo=20) if con_retirada else None
            info.append({
                "nombre": data["nombre"], "archivos": len(data["archivos"]),
                "secciones": sum(secciones(t) for t in data["archivos"].values()),
                "decisiones": len(data["decisiones"]), "preguntas": len(preguntas),
                "memoria_total_tokens": total, "arranque_tokens": evaluar.est_tokens(boot["total_bytes"]),
                "trampas_retirada": tr,
            })

    r = evaluar.resumir_duro(filas, info)
    res = r.get("global") or {}
    tr = (r.get("trampas") or {}).get("total") or {}
    zg = r.get("zona_gris") or {}
    por_cat = r.get("categorias") or {}
    resp_n = int(res.get("n", 0))
    tr_n = int(tr.get("n", 0))
    total_q = resp_n + tr_n
    err = int(res.get("erroneas", 0))
    tr_cont = int(tr.get("falsas", 0))
    no_engano = round(100.0 * (1.0 - (err + tr_cont) / total_q), 1) if total_q else 0.0
    tok_total = sum(f.get("tokens", 0) for f in filas)
    aciertos = int(res.get("aciertos", 0))
    tok_acierto = round(tok_total / aciertos, 1) if aciertos else 0.0
    techo_pct = float(zg.get("techo_agente_verifica_pct") or zg.get("techo_agente_top5_pct") or res.get("aciertos_pct", 0.0))
    rescatados = round(techo_pct * resp_n / 100.0) if resp_n else 0
    tok_techo = round(tok_total / rescatados, 1) if rescatados else 0.0

    def _cat_aciertos(clave_cat: str) -> int:
        c = por_cat.get(clave_cat)
        if not c:
            return 0
        return int(c.get("aciertos", 0))

    ret_abs = int((r.get("retirada") or {}).get("abstiene", 0)) if con_retirada else 0

    out = {
        "n": int(total_q),
        "respondibles": resp_n,
        "aciertos": aciertos,
        "precision_pct": float(res.get("aciertos_pct", 0.0)),
        "erroneas": err,
        "trampas_contestadas": tr_cont,
        "prohibidos": int(res.get("prohibidos", 0)),
        "no_engano_pct": no_engano,
        "techo_verifica_pct": techo_pct,
        "tokens_por_acierto": tok_acierto,
        "tokens_techo": tok_techo,
        "latencia_p50_ms": float((r.get("latencia_ms") or {}).get("p50") or 0.0),
        "latencia_p95_ms": float((r.get("latencia_ms") or {}).get("p95") or 0.0),
        "ram_pico_mb": float(evaluar.ram_pico_mb() or 0.0),
    }
    if con_retirada:
        out["retirada_abstiene"] = ret_abs
        out["parafrasis_aciertos"] = _cat_aciertos("parafrasis")
        out["bilingue_aciertos"] = _cat_aciertos("bilingue")
        out["notas_largas_aciertos"] = _cat_aciertos("nota_larga")
    return out


# ---------------------------------------------------------------------------------------------------------------
# Suite C: Integridad (ensamblar_mem --check + pytest)
# ---------------------------------------------------------------------------------------------------------------
def medir_integridad() -> dict:
    r_ens = subprocess.run([sys.executable, str(RAIZ / "ensamblar_mem.py"), "--check"],
                           cwd=str(RAIZ), capture_output=True, text=True, timeout=30)
    r_py = subprocess.run([sys.executable, "-m", "pytest", "-q", *TESTS_INTEGRIDAD],
                          cwd=str(RAIZ), capture_output=True, text=True, timeout=240)
    resumen = ""
    for ln in reversed(r_py.stdout.splitlines()):
        if "passed" in ln or "failed" in ln or "error" in ln:
            resumen = ln.strip()
            break
    return {
        "ensamblado_ok": r_ens.returncode == 0,
        "pytest_ok": r_py.returncode == 0,
        "pytest_resumen": resumen,
    }


# ---------------------------------------------------------------------------------------------------------------
# Comparador anti-regresion
# ---------------------------------------------------------------------------------------------------------------
def aplanar(datos: dict, prefijo: str = "") -> dict[str, object]:
    out: dict[str, object] = {}
    for k, v in datos.items():
        clave = f"{prefijo}.{k}" if prefijo else k
        if isinstance(v, dict):
            out.update(aplanar(v, clave))
        else:
            out[clave] = v
    return out


def comparar_con_base(actual: dict, base: dict, reglas: dict[str, dict] | None = None) -> dict:
    reglas = reglas or REGLAS
    a_flat = aplanar(actual)
    b_flat = aplanar(base)

    filas = []
    regresiones = []
    mejoras = []

    for clave, regla in reglas.items():
        if clave not in a_flat:
            continue
        va = a_flat[clave]
        vb = b_flat.get(clave)
        direc = regla["dir"]
        estado = "OK"
        delta_txt = "-"

        if direc == "bool_true":
            estado = "OK" if va is True else "REGRESION"
            delta_txt = "ok" if va is True else "FALLO"
        elif vb is None or not isinstance(va, (int, float)) or not isinstance(vb, (int, float)):
            continue
        else:
            delta = va - vb
            delta_txt = f"{delta:+.2f}" if isinstance(va, float) or isinstance(vb, float) else f"{delta:+d}"
            tol = max(abs(vb) * float(regla.get("rel", 0.0)), float(regla.get("abs", 0.0)))
            if direc == "max":
                if va < vb - tol:
                    estado = "REGRESION"
                elif va > vb + tol:
                    estado = "MEJORA"
            elif direc == "min":
                if va > vb + tol:
                    estado = "REGRESION"
                elif va < vb - tol:
                    estado = "MEJORA"

        fila = {"metrica": clave, "base": vb, "actual": va, "delta": delta_txt, "estado": estado}
        filas.append(fila)
        if estado == "REGRESION" and regla.get("estricta", True):
            regresiones.append(fila)
        elif estado == "MEJORA":
            mejoras.append(fila)

    return {
        "aceptado": len(regresiones) == 0,
        "regresiones": regresiones,
        "mejoras": mejoras,
        "filas": filas,
    }


def imprimir_resumen(actual: dict, comp: dict | None = None) -> None:
    print(f"\n=== BUCLE EVAL ({actual['perfil']}) | commit {actual['commit']}{' [sucio]' if actual['sucio'] else ''} ===")
    if comp is not None:
        print(f"{'Metrica':36s} | {'Base':>10s} | {'Actual':>10s} | {'Delta':>10s} | Estado")
        print("-" * 86)
        for f in comp["filas"]:
            print(f"{f['metrica']:36s} | {str(f['base']):>10s} | {str(f['actual']):>10s} | {f['delta']:>10s} | {f['estado']}")
        veredicto = "ACEPTADO (0 regresiones)" if comp["aceptado"] else f"RECHAZADO ({len(comp['regresiones'])} regresion(es))"
        print(f"\nVeredicto: {veredicto} | mejoras: {len(comp['mejoras'])}")
        return

    flat = aplanar(actual)
    for clave in REGLAS:
        if clave in flat:
            print(f"  {clave:36s}: {flat[clave]}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Medicion unificada y puerta anti-regresion para optimizar certeza.")
    parser.add_argument("--perfil", choices=("sistema", "rapido", "completo"), default="rapido")
    parser.add_argument("--guardar-base", type=Path, help="Guarda el resultado como linea base JSON")
    parser.add_argument("--comparar", type=Path, help="Compara contra una linea base JSON y falla si hay regresiones")
    parser.add_argument("--anotar-historial", default="", help="Anade una entrada al historial JSONL con esta nota")
    parser.add_argument("--json", action="store_true", help="Imprime el informe completo en JSON")
    args = parser.parse_args(argv)

    t0 = time.perf_counter()
    resultado: dict = {
        "fecha": datetime.now().isoformat(timespec="seconds"),
        "perfil": args.perfil,
        "commit": _git_head(),
        "sucio": _git_sucio(),
        "sistema": medir_sistema(),
        "diario": medir_diario(args.perfil),
    }

    if args.perfil in ("rapido", "completo"):
        import evaluar

        evaluar.prioridad_baja()
        resultado["clasicas"] = _medir_clasicas(evaluar)
        resultado["calibracion"] = _medir_calibracion(evaluar)
        if args.perfil == "completo":
            import turbo_bench

            resultado["dev"] = _medir_particion_duro(evaluar, turbo_bench.DEV, con_retirada=True)
            resultado["dev2"] = _medir_particion_duro(evaluar, turbo_bench.DEV2, con_retirada=False)
        resultado["integridad"] = medir_integridad()

    resultado["duracion_s"] = round(time.perf_counter() - t0, 1)

    comp = None
    if args.comparar:
        base = json.loads(args.comparar.read_text(encoding="utf-8-sig"))
        comp = comparar_con_base(resultado, base)
        resultado["comparacion"] = {
            "aceptado": comp["aceptado"],
            "n_mejoras": len(comp["mejoras"]),
            "n_regresiones": len(comp["regresiones"]),
            "regresiones": comp["regresiones"],
        }

    if args.guardar_base:
        args.guardar_base.parent.mkdir(parents=True, exist_ok=True)
        args.guardar_base.write_text(json.dumps(resultado, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    if args.anotar_historial:
        DEFAULT_HISTORIAL.parent.mkdir(parents=True, exist_ok=True)
        entrada = {
            "fecha": resultado["fecha"],
            "commit": resultado["commit"],
            "perfil": args.perfil,
            "nota": args.anotar_historial,
            "aceptado": comp["aceptado"] if comp is not None else None,
            "mejoras": [m["metrica"] for m in comp["mejoras"]] if comp is not None else [],
            "regresiones": [r["metrica"] for r in comp["regresiones"]] if comp is not None else [],
            "duracion_s": resultado["duracion_s"],
        }
        with DEFAULT_HISTORIAL.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entrada, ensure_ascii=False) + "\n")

    if args.json:
        print(json.dumps(resultado, indent=2, ensure_ascii=False))
    else:
        imprimir_resumen(resultado, comp)
        print(f"Duracion total: {resultado['duracion_s']} s")

    if comp is not None and not comp["aceptado"]:
        return 1
    if args.perfil in ("rapido", "completo"):
        integ = resultado.get("integridad") or {}
        if not (integ.get("ensamblado_ok") and integ.get("pytest_ok")):
            return 1
    if not resultado["sistema"].get("no_local_onnx_ok"):
        return 1
    if not (resultado.get("diario") or {}).get("frescura_ok"):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
