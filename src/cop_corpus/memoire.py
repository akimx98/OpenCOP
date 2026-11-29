"""Mémoire du worker : rendre au système ce que glibc garde après un pic (note docs/notes/2026-11-29-memoire-worker.md).

glibc garde la mémoire libérée dans ses arènes (une par fil, jusqu'à 8 par processeur) au lieu de la rendre : un tour
de frises monte la mémoire anonyme de 27 à 103 Mo, et après le vidage des caches elle reste à 98–103 Mo ;
`malloc_trim(0)` en rend ≈ 30 Mo en ≈ 6 ms (mesuré le 29/11). Les pics de fils différents s'additionnent : worker à
357 Mo après 32 h (#33). Sans glibc (macOS, musl) : sans effet, jamais d'exception.
"""

from __future__ import annotations

import ctypes
import sys
from pathlib import Path

GAIN_MIN_MO = 5        # gain en dessous duquel `rendre` n'écrit rien dans le journal
M_ARENA_MAX = -8       # constante de mallopt (malloc.h)
_STAT = Path("/sys/fs/cgroup/memory.stat")
_libc = None


def _glibc():
    """La glibc chargée, ou None (autre libc, autre système)."""
    global _libc
    if _libc is None:
        try:
            lib = ctypes.CDLL("libc.so.6")
            lib.malloc_trim, lib.mallopt   # absents hors glibc : AttributeError
            _libc = lib
        except (OSError, AttributeError):
            _libc = False
    return _libc or None


def anon_mo() -> float | None:
    """Mémoire anonyme du conteneur (cgroup v2), en Mo ; None hors conteneur."""
    try:
        for line in _STAT.read_text().splitlines():
            if line.startswith("anon "):
                return int(line.split()[1]) / 2**20
    except (OSError, ValueError):
        pass
    return None


def rendre(nom: str) -> None:
    """Rend au système la mémoire libre de toutes les arènes (`malloc_trim(0)`). À appeler après un tour lourd (frises,
    indexation, veille), quand les caches ont été vidés. Une ligne de journal si le gain dépasse GAIN_MIN_MO."""
    lib = _glibc()
    if not lib:
        return
    try:
        avant = anon_mo()
        lib.malloc_trim(0)
        apres = anon_mo()
    except Exception:  # noqa: BLE001  (jamais d'échec du tour pour une mesure)
        return
    if avant is not None and apres is not None and avant - apres >= GAIN_MIN_MO:
        print(f"[mémoire] {nom} : anon {avant:.0f} → {apres:.0f} Mo", file=sys.stderr, flush=True)


def limiter_arenes(n: int = 2) -> None:
    """Au plus `n` arènes glibc (au lieu de 8 par processeur) : moins de pics gardés en parallèle. À appeler avant le
    démarrage des fils (les arènes déjà créées restent)."""
    lib = _glibc()
    if lib:
        try:
            lib.mallopt(M_ARENA_MAX, n)
        except Exception:  # noqa: BLE001
            pass
