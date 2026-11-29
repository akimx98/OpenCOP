"""Mémoire du worker : pics rendus au système (note docs/notes/2026-11-29-memoire-worker.md, critères 1 à 5)."""

import threading
from pathlib import Path

from tests.test_frises import _dossier, env  # noqa: F401  (fixture de la base des frises)

SRC = Path(__file__).resolve().parents[1] / "src" / "cop_corpus"


class FausseLibc:
    def __init__(self, erreur=False):
        self.trims, self.opts, self.erreur = [], [], erreur

    def malloc_trim(self, pad):
        if self.erreur:
            raise OSError("trim")
        self.trims.append(pad)
        return 1

    def mallopt(self, param, value):
        self.opts.append((param, value))
        return 1


def _anon(monkeypatch, valeurs):
    from cop_corpus import memoire

    it = iter(valeurs)
    monkeypatch.setattr(memoire, "anon_mo", lambda: next(it))


# --- critère 1 : sans glibc, sans effet ni exception ---------------------------------------------------------------

def test_sans_glibc_rien(monkeypatch, capsys):
    from cop_corpus import memoire

    monkeypatch.setattr(memoire, "_libc", False)
    memoire.rendre("frises")
    memoire.limiter_arenes(2)
    assert capsys.readouterr().err == ""


def test_glibc_introuvable_ne_leve_pas(monkeypatch):
    from cop_corpus import memoire

    monkeypatch.setattr(memoire, "_libc", None)
    monkeypatch.setattr(memoire.ctypes, "CDLL", lambda name: (_ for _ in ()).throw(OSError(name)))
    assert memoire._glibc() is None
    memoire.rendre("x")


def test_trim_en_erreur_ne_leve_pas(monkeypatch, capsys):
    from cop_corpus import memoire

    monkeypatch.setattr(memoire, "_libc", FausseLibc(erreur=True))
    _anon(monkeypatch, [300.0, 200.0])
    memoire.rendre("frises")
    assert capsys.readouterr().err == ""


# --- critère 2 : une ligne de journal seulement au-delà de 5 Mo ----------------------------------------------------

def test_rendre_appelle_malloc_trim_et_journalise(monkeypatch, capsys):
    from cop_corpus import memoire

    lib = FausseLibc()
    monkeypatch.setattr(memoire, "_libc", lib)
    _anon(monkeypatch, [103.4, 72.1])
    memoire.rendre("frises")
    assert lib.trims == [0]
    assert capsys.readouterr().err.strip() == "[mémoire] frises : anon 103 → 72 Mo"


def test_petit_gain_silencieux(monkeypatch, capsys):
    from cop_corpus import memoire

    lib = FausseLibc()
    monkeypatch.setattr(memoire, "_libc", lib)
    _anon(monkeypatch, [90.0, 87.0])
    memoire.rendre("veille")
    assert lib.trims == [0] and capsys.readouterr().err == ""
    _anon(monkeypatch, [None, None])   # hors conteneur : trim quand même, rien au journal
    memoire.rendre("veille")
    assert lib.trims == [0, 0] and capsys.readouterr().err == ""


def test_anon_lu_dans_le_cgroup(monkeypatch, tmp_path):
    from cop_corpus import memoire

    stat = tmp_path / "memory.stat"
    stat.write_text("file 1000\nanon 94371840\nshmem 0\n")
    monkeypatch.setattr(memoire, "_STAT", stat)
    assert memoire.anon_mo() == 90.0
    monkeypatch.setattr(memoire, "_STAT", tmp_path / "absent")
    assert memoire.anon_mo() is None


# --- critère 3 : appelé après les tours lourds ---------------------------------------------------------------------

def test_frises_rend_apres_un_recalcul_seulement(env, monkeypatch):  # noqa: F811
    from cop_corpus import formulations, frises, memoire

    noms = []
    monkeypatch.setattr(memoire, "rendre", lambda nom: noms.append((nom, len(formulations._CACHE))))
    assert frises.compute_all(env, _dossier())["recalcules"] == 1
    assert noms == [("frises", 0)]   # après le vidage des caches
    assert frises.compute_all(env, _dossier())["inchanges"] == 1
    assert noms == [("frises", 0)]   # rien recalculé : pas d'appel


def test_indexation_rend_apres_un_document(monkeypatch):
    from cop_corpus import ingest, memoire, watchdog, worker

    stop, noms, sorties = threading.Event(), [], [{"indexed": 1}, {}]

    def passage(conn):
        out = sorties.pop(0)
        if not sorties:
            stop.set()
        return out

    monkeypatch.setattr(worker.db, "connect", lambda: None)
    monkeypatch.setattr(ingest, "reindex_pending", passage)
    monkeypatch.setattr(watchdog, "beat", lambda *a, **k: None)
    monkeypatch.setattr(memoire, "rendre", noms.append)
    worker.indexing_forever(stop, interval=0)
    assert noms == ["indexation"]   # un seul : le passage vide n'appelle pas


def test_veille_et_soumissions_rendent():
    from cop_corpus import worker

    import inspect

    assert 'memoire.rendre("veille")' in inspect.getsource(worker.watch_once)
    assert 'memoire.rendre("soumissions")' in inspect.getsource(worker.submissions_once)


# --- critère 4 : arènes limitées avant les fils ----------------------------------------------------------------------

def test_limiter_arenes(monkeypatch):
    from cop_corpus import memoire

    lib = FausseLibc()
    monkeypatch.setattr(memoire, "_libc", lib)
    memoire.limiter_arenes(2)
    assert lib.opts == [(memoire.M_ARENA_MAX, 2)] and memoire.M_ARENA_MAX == -8


def test_worker_limite_les_arenes_avant_les_fils():
    src = (SRC / "worker.py").read_text(encoding="utf-8").split("def run_forever(")[1]
    assert "memoire.limiter_arenes(2)" in src
    assert src.index("memoire.limiter_arenes(2)") < src.index("threading.Thread(")


# --- critère 5 : rien pour le site -----------------------------------------------------------------------------------

def test_site_n_appelle_pas_memoire():
    for name in ("server.py", "web.py", "web_live.py", "mcp_server.py"):
        assert "memoire" not in (SRC / name).read_text(encoding="utf-8"), name
