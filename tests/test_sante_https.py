"""Rapport de santé par HTTPS (note 2026-11-29-phase4-acces-sante, critères 7 et 8) : `/healthz/report` n'existe pas
sans réglage, refuse tout jeton absent ou faux, rend sinon le rapport de l'hôte (fichier du timer, avec son âge) et
celui de l'application, sans rien écrire ni rien laisser sortir de sensible. Hôte : script d'écriture, unités
systemd et installateur (faux sudo/systemctl)."""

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


# --- Hôte : script d'écriture, unités systemd, installateur -------------------------------------------------------

ECRIT = ROOT / "scripts/opencop-health-write.sh"
SERVICE = ROOT / "deploy/systemd/opencop-health.service"
TIMER = ROOT / "deploy/systemd/opencop-health.timer"
INSTALL = ROOT / "scripts/install-health-timer.sh"


def test_anciens_fichiers_cron_supprimes():
    assert not (ROOT / "scripts/opencop-health-cron").exists()
    assert not (ROOT / "scripts/install-health-cron.sh").exists()


def _executer(tmp_path: Path, sortie: str) -> subprocess.CompletedProcess:
    """Exécute le script d'écriture avec des chemins de test et un faux script de santé (qui écrit aussi sur stderr)."""
    data = tmp_path / "data"
    data.mkdir(exist_ok=True)
    faux = tmp_path / "opencop-health.sh"
    (tmp_path / "sortie").write_text(sortie, encoding="utf-8")
    faux.write_text(f'#!/bin/bash\ncat "{tmp_path / "sortie"}"\necho bruit >&2\n')
    faux.chmod(0o755)
    return subprocess.run(["bash", str(ECRIT)], capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL,
                          env={**os.environ, "_OPENCOP_HEALTH_DATA": str(data), "_OPENCOP_HEALTH_SCRIPT": str(faux)})


def test_ecriture_forme():
    texte = ECRIT.read_text(encoding="utf-8")
    assert texte.startswith("#!/bin/bash") and "set -u" in texte
    assert re.search(r"^PATH=/usr/local/sbin:", texte, re.M)
    assert "/home/debian/RAG_cop_climat/data" in texte and "/home/debian/opencop-health.sh" in texte
    assert ECRIT.stat().st_mode & 0o111   # exécutable
    assert subprocess.run(["bash", "-n", str(ECRIT)]).returncode == 0


def test_ecriture_remplace_seulement_par_un_objet_json_valide(tmp_path):
    final = tmp_path / "data" / "health_host.json"
    r = _executer(tmp_path, '{"duree_s": 3}\n')
    assert r.returncode == 0 and r.stdout == "" and r.stderr == ""
    assert json.loads(final.read_text()) == {"duree_s": 3}
    assert final.stat().st_mode & 0o777 == 0o644
    assert not (tmp_path / "data" / "health_host.json.tmp").exists()
    for mauvais in ("", "pas du json", '{"tronqué": ', "null", "[1, 2]", '{"erreur": "occupe"}'):
        r = _executer(tmp_path, mauvais)
        assert r.stdout == "" and r.stderr == ""
        assert json.loads(final.read_text()) == {"duree_s": 3}, mauvais   # l'ancien fichier reste
        assert not (tmp_path / "data" / "health_host.json.tmp").exists()


def test_ecriture_script_de_sante_absent(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    r = subprocess.run(["bash", str(ECRIT)], capture_output=True, text=True, timeout=30,
                       env={**os.environ, "_OPENCOP_HEALTH_DATA": str(data),
                            "_OPENCOP_HEALTH_SCRIPT": str(tmp_path / "absent.sh")})
    assert r.stdout == "" and r.stderr == "" and not (data / "health_host.json").exists()


def _section(chemin: Path) -> dict[str, list[str]]:
    sections: dict[str, list[str]] = {}
    cour = None
    for ligne in chemin.read_text(encoding="utf-8").splitlines():
        if not ligne.strip() or ligne.startswith("#"):
            continue
        if ligne.startswith("["):
            cour = sections.setdefault(ligne.strip("[]"), [])
        else:
            cour.append(ligne)
    return sections


def test_unites_systemd_forme():
    srv = _section(SERVICE)["Service"]
    assert {"Type=oneshot", "User=debian", "ExecStart=/home/debian/opencop-health-write.sh", "Nice=10",
            "TimeoutStartSec=90", "PrivateTmp=yes"} <= set(srv)
    assert not any("NoNewPrivileges" in l for l in srv)   # casserait le sudo docker
    tim = _section(TIMER)
    assert {"OnBootSec=2min", "OnUnitActiveSec=10min", "AccuracySec=30s", "Persistent=false"} <= set(tim["Timer"])
    assert tim["Install"] == ["WantedBy=timers.target"]
    assert "[Install]" not in SERVICE.read_text()   # le service n'est lancé que par le timer


def test_installateur_forme():
    texte = INSTALL.read_text(encoding="utf-8")
    assert texte.startswith("#!/usr/bin/env bash") and "set -euo pipefail" in texte
    assert "sudo install -m 644 -o root -g root" in texte
    assert "sudo systemctl daemon-reload" in texte and "sudo systemctl enable --now opencop-health.timer" in texte
    assert subprocess.run(["bash", "-n", str(INSTALL)]).returncode == 0


def test_installateur_idempotent_avec_faux_sudo(tmp_path):
    """Partie distante, avec faux sudo/systemctl (journal des appels), dossier d'unités et cron de test."""
    b = tmp_path / "bin"
    b.mkdir()
    journal = tmp_path / "appels.log"
    # faux sudo : journalise ; `install` copie réellement ; `rm` agit sur les chemins de test ; le reste ne fait rien
    (b / "sudo").write_text(f'#!/bin/bash\necho "sudo $*" >> "{journal}"\n'
                            'case "$1" in install) cp "${@: -2:1}" "${@: -1}";; rm) shift; rm "$@";; esac\n')
    (b / "systemctl").write_text(f'#!/bin/bash\necho "systemctl $*" >> "{journal}"\n')
    for f in b.iterdir():
        f.chmod(0o755)
    etc, cron, cible, tmp = tmp_path / "etc", tmp_path / "opencop-health.cron", tmp_path / "write.sh", tmp_path / "tmp"
    etc.mkdir()

    def lancer(version: str, avec_cron: bool = False) -> str:
        tmp.mkdir()
        (tmp / "opencop-health-write.sh").write_text("#!/bin/bash\n# " + version + "\n")
        (tmp / "opencop-health.service").write_text("[Service]\n# " + version + "\n")
        (tmp / "opencop-health.timer").write_text("[Timer]\n")
        if avec_cron:
            cron.write_text("* * * * * debian true\n")
        gen = subprocess.run(["bash", "-c", f'source "{INSTALL}"; script_distant "{tmp}" "{cible}"'],
                             capture_output=True, text=True, timeout=10)
        r = subprocess.run(["bash", "-s"], input=gen.stdout, capture_output=True, text=True, timeout=10,
                           env={**os.environ, "PATH": f"{b}:{os.environ['PATH']}", "_OPENCOP_ETC": str(etc),
                                "_OPENCOP_CRON": str(cron)})
        assert r.returncode == 0, r.stderr
        assert not tmp.exists()   # temporaire toujours retiré
        return r.stdout

    sortie = lancer("v1", avec_cron=True)
    assert sortie.count("installé") == 2 and "supprimé" in sortie and not cron.exists()
    assert cible.read_text().endswith("# v1\n") and cible.stat().st_mode & 0o777 == 0o755
    assert (etc / "opencop-health.timer").read_text() == "[Timer]\n"
    sortie = lancer("v1")   # identique : rien à réinstaller, mais enable --now reste idempotent
    assert sortie.count("identique") == 2 and "installé" not in sortie
    sortie = lancer("v2")   # le service change seulement
    assert sortie.count("identique") == 1 and sortie.count("installé") == 1
    assert (etc / "opencop-health.service").read_text().endswith("# v2\n")
    appels = journal.read_text().splitlines()
    installs = [a for a in appels if a.startswith("sudo install")]
    assert len(installs) == 3 and all(a.startswith("sudo install -m 644 -o root -g root ") for a in installs)
    assert appels.count("sudo systemctl daemon-reload") == 3
    assert appels.count("sudo systemctl enable --now opencop-health.timer") == 3
    assert sum(a.startswith("sudo rm") for a in appels) == 1
