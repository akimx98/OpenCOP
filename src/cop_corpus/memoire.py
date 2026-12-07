"""Mémoire du worker et du site : rendre au système ce que glibc garde après un pic (notes
docs/notes/2026-11-29-memoire-worker.md et 2026-12-07-memoire-site-allocateur.md).

glibc garde la mémoire libérée dans ses arènes (une par fil, jusqu'à 8 par processeur) au lieu de la rendre : un tour
de frises monte la mémoire anonyme de 27 à 103 Mo, et après le vidage des caches elle reste à 98–103 Mo ;
`malloc_trim(0)` en rend ≈ 30 Mo en ≈ 6 ms (mesuré le 29/11). Les pics de fils différents s'additionnent : worker à
357 Mo après 32 h (#33). Sans glibc (macOS, musl) : sans effet, jamais d'exception.
"""

from __future__ import annotations

import ctypes
import sys
import threading
import time
from pathlib import Path

GAIN_MIN_MO = 5        # gain en dessous duquel `rendre` n'écrit rien dans le journal
M_TRIM_THRESHOLD, M_MMAP_THRESHOLD, M_ARENA_MAX = -1, -3, -8   # constantes de mallopt (malloc.h)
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


def regler_site(arenes: int = 2, seuil: int = 128 * 1024) -> None:
    """Allocateur du site : `arenes` arènes au plus, et seuils mmap / trim FIXES à `seuil` octets. Par défaut, glibc
    relève son seuil mmap après chaque gros bloc libéré : les gros blocs suivants (pages, lignes SQLite) restent
    ensuite dans les arènes des 12 fils et y laissent des trous jamais rendus. Rejeu de 130 000 pages réelles :
    268 → 233 Mo (−13 %). À appeler avant le démarrage des fils (les arènes déjà créées restent)."""
    lib = _glibc()
    if lib:
        for param, valeur in ((M_ARENA_MAX, arenes), (M_MMAP_THRESHOLD, seuil), (M_TRIM_THRESHOLD, seuil)):
            try:
                lib.mallopt(param, valeur)
            except Exception:  # noqa: BLE001
                pass


def rendre_periodiquement(nom: str, every: float = 600, stop: threading.Event | None = None) -> threading.Thread:
    """Fil qui appelle `rendre(nom)` toutes les `every` secondes (site : pas de « fin de tour » où le faire).
    Ne s'arrête jamais sur une erreur."""
    def boucle():
        while not (stop and stop.is_set()):
            if stop:
                stop.wait(every)
            else:
                time.sleep(every)
            try:
                rendre(nom)
            except Exception:  # noqa: BLE001
                pass

    t = threading.Thread(target=boucle, daemon=True, name="memoire")
    t.start()
    return t
