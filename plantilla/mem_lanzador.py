"""Lanzador fino del motor de certeza: delega en _mem_motor.py para reutilizar la cache .pyc de Python."""
from __future__ import annotations

import os
import sys

_DIR = os.path.dirname(os.path.abspath(__file__))
_MOTOR_PATH = os.path.join(_DIR, "_mem_motor.py")


def _cargar_motor():
    if not os.path.isfile(_MOTOR_PATH):
        sys.stderr.write("ERROR: Falta memoria/_mem_motor.py (ejecuta: certeza propagar)\n")
        raise SystemExit(2)
    if __name__ == "__main__":
        if _DIR not in sys.path:
            sys.path.insert(0, _DIR)
        import _mem_motor

        return _mem_motor
    import importlib.util

    spec = importlib.util.spec_from_file_location(f"{__name__}__motor", _MOTOR_PATH)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


if __name__ == "__main__":
    _cargar_motor().main()
else:
    _m = _cargar_motor()
    globals().update(
        {
            k: v
            for k, v in _m.__dict__.items()
            if k not in ("__name__", "__file__", "__package__", "__loader__", "__spec__")
        }
    )
