"""Disque du VPS partagé (#41) : purge bornée dans ship.sh, journal d'accès court et toujours sans secret."""

import re
import subprocess
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
SHIP = (RACINE / "scripts/ship.sh").read_text()
ROUTE = (RACINE / "deploy/edge/sites/cop31.caddy.template").read_text()


def _code(texte):
    return "\n".join(ligne for ligne in texte.splitlines() if not ligne.lstrip().startswith("#"))


def test_purge_seulement_le_cache_ancien():
    code = _code(SHIP)
    assert re.findall(r"docker (?:\w+ )?prune[^|;\"]*", code) == ["docker builder prune -f --filter until=168h "]
    assert "--volumes" not in code and "docker rmi" not in code and "image rm" not in code


def test_purge_apres_les_controles():
    code = _code(SHIP)
    assert code.rindex("check_prod ||") < code.index("neighbors /tmp") < code.index("builder prune")


def _purge(tmp_path, code_docker):
    """Exécute le vrai bloc de purge avec un faux docker ; `remote` lance la commande sur place."""
    bloc = SHIP[SHIP.index('step "Purge du cache'):SHIP.index('green ""')]
    faux = tmp_path / "sudo"
    faux.write_text(f'#!/bin/sh\necho "$@" >> {tmp_path}/appels\necho "Total: 1GB"\nexit {code_docker}\n')
    faux.chmod(0o755)
    script = ('set -euo pipefail\nstep() { echo "$*"; }\nred() { echo "ROUGE $*"; }\n'
              f'remote() {{ PATH="{tmp_path}:$PATH" bash -c "$*"; }}\n{bloc}\necho FIN\n')
    r = subprocess.run(["bash", "-c", script], capture_output=True, text=True)
    return r, (tmp_path / "appels").read_text()


def test_purge_ecrit_l_espace_avant_et_apres(tmp_path):
    r, appels = _purge(tmp_path, 0)
    assert r.returncode == 0 and "FIN" in r.stdout and "ROUGE" not in r.stdout, r.stderr
    assert re.search(r"avant : \S+ libres, \d+% utilisés", r.stdout)
    assert re.search(r"après : \S+ libres, \d+% utilisés", r.stdout)
    assert appels == "docker builder prune -f --filter until=168h\n"


def test_purge_en_echec_ne_fait_pas_echouer_le_deploiement(tmp_path):
    r, _ = _purge(tmp_path, 1)
    assert r.returncode == 0 and "ROUGE" in r.stdout and "FIN" in r.stdout


def test_journal_court_et_sans_secret():
    champs = _code(ROUTE)
    # Liste fermée : tous les en-têtes retirés d'un coup, seul le User-Agent est ajouté à part.
    for retire in ("resp_headers", "request>tls", "request>headers"):
        assert re.search(rf"^\s*{re.escape(retire)} delete$", champs, re.M), retire
    assert re.findall(r"log_append .*", champs) == ["log_append user_agent {http.request.header.User-Agent}"]
    for masque in ("request>uri regexp", "request>remote_ip ip_mask", "request>client_ip ip_mask"):
        assert masque in champs


def test_journal_masque_jetons_et_recherches():
    """Applique la vraie expression de la route (syntaxe commune à Go et Python) à des chemins à secret."""
    motif, remplace = re.search(r'request>uri regexp "(.+?)" "(.+?)"', _code(ROUTE)).groups()
    masque = lambda uri: re.sub(motif, lambda m: remplace.replace("$1", m.group(1) or ""), uri)   # noqa: E731
    assert masque("/u/SECRET/mcp?q=SECRET") == "/u/***/mcp***"
    assert masque("/ask?q=SECRET&lang=fr") == "/ask***"
    for debut in ("entrer", "login", "join", "rejoindre"):
        assert masque(f"/{debut}/SECRET") == f"/{debut}/***"
    assert masque("/database/negotiations/mitigation") == "/database/negotiations/mitigation"
