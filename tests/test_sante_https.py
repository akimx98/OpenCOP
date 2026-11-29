"""Rapport de santé par HTTPS (note 2026-11-29-phase4-acces-sante, critères 7 et 8) : `/healthz/report` n'existe pas
sans réglage, refuse tout jeton absent ou faux, rend sinon le rapport de l'hôte (fichier du cron, avec son âge) et
celui de l'application, sans rien écrire ni rien laisser sortir de sensible. Fichier cron de l'hôte : forme de la
ligne, utilisateur, remplacement seulement par un JSON non vide."""

import json
import os
import re
import subprocess
import time
from pathlib import Path

import pytest

from test_parcours_question import env  # noqa: F401  (fixture)
from test_sante import EMAIL, IPV4, IPV6, QUESTION, TITRE, _empreintes, _pieger

ROOT = Path(__file__).resolve().parents[1]
JETON = "jeton-de-test-0123456789abcdef0123456789"
SECRETS = (TITRE, "TITRE-PIEGE", QUESTION, "QUESTION-PIEGE", "EXTRAIT-PIEGE", EMAIL, "exemple.org", IPV4,
           "2001:db8", "8a2e:370", JETON)


def _client():
    from starlette.applications import Starlette
    from starlette.testclient import TestClient
    from cop_corpus import web

    return TestClient(Starlette(routes=web.routes))


@pytest.fixture()
def jeton(env, monkeypatch):  # noqa: F811
    from cop_corpus import config

    monkeypatch.setattr(config, "HEALTH_TOKEN", JETON)
    return env


def _hote(contenu: str, age_min: int = 0) -> Path:
    from cop_corpus import config

    p = Path(config.DATA_DIR) / "health_host.json"
    p.write_text(contenu, encoding="utf-8")
    t = time.time() - age_min * 60
    os.utime(p, (t, t))
    return p


def test_404_sans_reglage(env):  # noqa: F811
    from cop_corpus import config

    assert config.HEALTH_TOKEN == ""
    r = _client().get("/healthz/report", headers={"Authorization": "Bearer "})
    assert r.status_code == 404 and r.headers["cache-control"] == "no-store"


@pytest.mark.parametrize("entete", [None, "", "Bearer", "Bearer ", f"Basic {JETON}", f"Token {JETON}",
                                    "Bearer faux", f"Bearer {JETON}x", f"Bearer {JETON[:-1]}", JETON])
def test_401_sans_jeton_mauvais_schema_ou_mauvais_jeton(jeton, entete):
    headers = {} if entete is None else {"Authorization": entete}
    r = _client().get("/healthz/report", headers=headers)
    assert r.status_code == 401 and r.json() == {"erreur": "non autorisé"}
    assert r.headers["cache-control"] == "no-store"


def test_comparaison_en_temps_constant(jeton, monkeypatch):
    import hmac

    vus = []
    vrai = hmac.compare_digest

    def espion(a, b):
        vus.append((type(a), type(b)))
        return vrai(a, b)

    monkeypatch.setattr(hmac, "compare_digest", espion)
    assert _client().get("/healthz/report", headers={"Authorization": "Bearer faux"}).status_code == 401
    assert _client().get("/healthz/report", headers={"Authorization": f"Bearer {JETON}"}).status_code == 200
    assert vus == [(bytes, bytes), (bytes, bytes)]


def test_200_json_sans_donnee_sensible_et_sans_ecriture(jeton):
    from cop_corpus import config

    conn = jeton
    _pieger(conn)
    _hote(json.dumps({"conteneurs": [{"nom": "cop31-app-1", "etat": "running"}],
                      "fuite": f"{EMAIL} {IPV4} {IPV6}"}), age_min=3)
    path = Path(config.DB_PATH)
    avant, changes = _empreintes(path), conn.total_changes
    n_usage = conn.execute("SELECT COUNT(*) FROM usage_events").fetchone()[0]
    r = _client().get("/healthz/report", headers={"Authorization": f"bearer {JETON}"})
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    rep = json.loads(r.text)
    assert set(rep) == {"hote", "application"}
    assert rep["hote"]["conteneurs"] == [{"nom": "cop31-app-1", "etat": "running"}]
    assert rep["hote"]["age_min"] == 3 and "perime" not in rep["hote"]
    assert rep["application"]["documents"] == {"indexed": 1, "pending": 1}
    for secret in SECRETS:
        assert secret not in r.text, secret
    assert _empreintes(path) == avant and conn.total_changes == changes   # rien écrit
    assert conn.execute("SELECT COUNT(*) FROM usage_events").fetchone()[0] == n_usage


def test_hote_absent(jeton):
    r = _client().get("/healthz/report", headers={"Authorization": f"Bearer {JETON}"})
    assert r.status_code == 200 and r.json()["hote"] == {"erreur": "absent"}


@pytest.mark.parametrize("contenu", ["", "{tronqué", "[1, 2]", "\x00\xff"])
def test_hote_illisible(jeton, contenu):
    _hote(contenu)
    r = _client().get("/healthz/report", headers={"Authorization": f"Bearer {JETON}"})
    assert r.status_code == 200 and r.json()["hote"] == {"erreur": "illisible"}


def test_hote_perime(jeton):
    _hote('{"duree_s": 4}', age_min=45)
    hote = _client().get("/healthz/report", headers={"Authorization": f"Bearer {JETON}"}).json()["hote"]
    assert hote["perime"] is True and hote["age_min"] >= 45 and hote["duree_s"] == 4


def test_route_classee_et_hors_des_robots():
    from cop_corpus import web

    assert "/healthz/report" in web.NOT_INDEXED
    assert "Disallow: /healthz/report" in web.ROBOTS


# --- Fichier cron de l'hôte ---------------------------------------------------------------------------------------

CRON = ROOT / "scripts/opencop-health-cron"


def _lignes():
    return [l for l in CRON.read_text(encoding="utf-8").splitlines() if l.strip() and not l.startswith("#")]


def test_cron_forme():
    texte = CRON.read_text(encoding="utf-8")
    assert texte.endswith("\n")   # sinon cron ignore la dernière ligne
    lignes = _lignes()
    assert lignes[0] == "SHELL=/bin/bash"
    assert lignes[1].startswith("PATH=/usr/local/sbin:")
    taches = [l for l in lignes if not re.match(r"^[A-Z_]+=", l)]
    assert len(taches) == 1
    champs = taches[0].split(None, 6)
    assert champs[:6] == ["*/10", "*", "*", "*", "*", "debian"]
    cmd = champs[6]
    assert "%" not in cmd
    assert "/home/debian/opencop-health.sh" in cmd
    assert cmd.rstrip().endswith(">/dev/null 2>&1")   # aucune sortie vers cron (pas de courriel)
    # le fichier final n'est remplacé que par un JSON valide et non vide
    assert re.search(r'\[ -s "\$T" \] && python3 -c .*json\.load.* && chmod 644 "\$T" && mv -f "\$T"', cmd)


def _executer(tmp_path: Path, sortie: str) -> subprocess.CompletedProcess:
    """Exécute la commande du cron, chemins remplacés par des chemins de test et faux script de santé."""
    cmd = _lignes()[-1].split(None, 6)[6]
    data = tmp_path / "data"
    data.mkdir(exist_ok=True)
    faux = tmp_path / "opencop-health.sh"
    (tmp_path / "sortie").write_text(sortie, encoding="utf-8")
    faux.write_text(f'#!/bin/bash\ncat "{tmp_path / "sortie"}"\necho bruit >&2\n')
    faux.chmod(0o755)
    cmd = cmd.replace("/home/debian/RAG_cop_climat/data", str(data)).replace("/home/debian/opencop-health.sh",
                                                                              str(faux))
    return subprocess.run(["bash", "-c", cmd], capture_output=True, text=True, timeout=30,
                          stdin=subprocess.DEVNULL)


def test_cron_remplace_seulement_par_un_json_non_vide(tmp_path):
    final = tmp_path / "data" / "health_host.json"
    r = _executer(tmp_path, '{"duree_s": 3}\n')
    assert r.stdout == "" and r.stderr == ""
    assert json.loads(final.read_text()) == {"duree_s": 3}
    assert final.stat().st_mode & 0o777 == 0o644
    assert not (tmp_path / "data" / "health_host.json.tmp").exists()
    for mauvais in ("", "pas du json", '{"tronqué": ', "null", "[1, 2]", '{"erreur": "occupe"}'):
        r = _executer(tmp_path, mauvais)
        assert r.stdout == "" and r.stderr == ""
        assert json.loads(final.read_text()) == {"duree_s": 3}, mauvais   # l'ancien fichier reste


def test_installateur_cron_controles(tmp_path):
    def verifier(contenu: str):
        f = tmp_path / "c"
        f.write_text(contenu)
        return subprocess.run(["bash", "-c", f'source "{ROOT}/scripts/install-health-cron.sh"; verifier "{f}"'],
                              capture_output=True, text=True, timeout=10)

    assert verifier(CRON.read_text()).returncode == 0
    assert verifier("*/10 * * * * debian date +%s\n").returncode != 0
    assert verifier("*/10 * * * * debian true").returncode != 0
    script = (ROOT / "scripts/install-health-cron.sh").read_text()
    assert "sudo install -m 644 -o root -g root" in script


def test_installateur_cron_installe_seulement_si_absent_ou_different(tmp_path):
    """Partie distante, avec un faux sudo (journal des appels) et une cible de test."""
    b = tmp_path / "bin"
    b.mkdir()
    journal = tmp_path / "sudo.log"
    (b / "sudo").write_text(f'#!/bin/bash\necho "$*" >> "{journal}"\ncp "${{@: -2:1}}" "${{@: -1}}"\n')
    (b / "sudo").chmod(0o755)
    cible, tmp = tmp_path / "opencop-health", tmp_path / "tmp"

    def lancer(contenu: str):
        tmp.write_text(contenu)
        gen = subprocess.run(["bash", "-c", f'source "{ROOT}/scripts/install-health-cron.sh"; '
                              f'script_distant "{cible}" "{tmp}"'], capture_output=True, text=True, timeout=10)
        r = subprocess.run(["bash", "-s"], input=gen.stdout, capture_output=True, text=True, timeout=10,
                           env={**os.environ, "PATH": f"{b}:{os.environ['PATH']}"})
        assert r.returncode == 0, r.stderr
        assert not tmp.exists()   # temporaire toujours retiré
        return r.stdout

    assert "installé" in lancer("v1\n") and cible.read_text() == "v1\n"
    assert "rien à faire" in lancer("v1\n")
    assert "installé" in lancer("v2\n") and cible.read_text() == "v2\n"
    appels = journal.read_text().splitlines()
    assert len(appels) == 2 and all(a.startswith("install -m 644 -o root -g root ") for a in appels)
