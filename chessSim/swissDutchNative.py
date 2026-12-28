"""
Fast solver for swissDutch.pair_round: builds swissDutch.cpp with g++ on first
use and calls it through ctypes. Results are identical to the Python version.

    from swissDutchNative import solver          # falls back to Python without g++
    pair_round(players, solver=solver)
"""

import ctypes
import hashlib
import os
import subprocess
import sys
import tempfile

import numpy as np

from swissDutch import FULL_LOOKAHEAD, PairingError, _bye_score, _pair_python

_SRC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "swissDutch.cpp")


def _load():
    with open(_SRC, "rb") as f:
        tag = hashlib.sha256(f.read()).hexdigest()[:12]
    folder = os.path.join(os.path.dirname(_SRC), "__pycache__")
    lib = os.path.join(folder, f"swissDutch-{tag}.so")
    if not os.path.exists(lib):
        os.makedirs(folder, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=folder, suffix=".so")
        os.close(fd)
        subprocess.run(["g++", "-O3", "-march=native", "-std=c++17", "-shared", "-fPIC",
                        "-o", tmp, _SRC], check=True)
        os.replace(tmp, lib)
    fn = ctypes.CDLL(lib).dutch_pair
    fn.restype = ctypes.c_int
    fn.argtypes = [ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int,
                   ctypes.c_int, ctypes.c_void_p]
    return fn


try:
    _fn = _load()
except (OSError, subprocess.CalledProcessError) as err:
    print(f"swissDutch.cpp not built ({err}); using the slow Python solver", file=sys.stderr)
    _fn = None


def _pair_native(players):
    n = len(players)
    row = {p.id: k for k, p in enumerate(players)}
    data = np.array([(p.score, p.diff, p.double, p.side, p.strength, p.top, p.float1, p.float2,
                      len(p.colors), p.had_bye) for p in players], np.int32)
    met = np.zeros((n, n), np.int8)
    for k, p in enumerate(players):
        met[k, [row[o] for o in p.opponents if o in row]] = 1
    out = np.empty(n + 1, np.int32)
    bye = _fn(n, data.ctypes.data, met.ctypes.data, _bye_score(players) if n % 2 else -1,
              FULL_LOOKAHEAD, out.ctypes.data)
    if bye == -2:
        raise PairingError("round cannot be completed")
    ids = [p.id for p in players]
    pairs = [(ids[out[2 * k]], ids[out[2 * k + 1]]) for k in range(n // 2)]
    return pairs, (ids[bye] if bye >= 0 else None)


solver = _pair_native if _fn else _pair_python
