"""Rapport de santé à distance (note 2026-11-29-phase4-acces-sante) : `cop health` lit la base en lecture seule et
ne laisse sortir ni titre, ni question, ni e-mail, ni IP ; le script de la commande forcée SSH ignore la commande
demandée et produit toujours un JSON ; l'installateur compose la ligne `restrict,command=…`."""

import hashlib
import json
import os
import sqlite3
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from test_parcours_question import env  # noqa: F401  (fixture)

ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 11, 29, 12, 0, tzinfo=timezone.utc)

TITRE = "Projet confidentiel TITRE-PIEGE-7781"
QUESTION = "Question privée QUESTION-PIEGE-4412 ?"
EXTRAIT = "Extrait EXTRAIT-PIEGE-9930 du document"
EMAIL = "espion.piege@exemple.org"
IPV4 = "203.0.113.77"
IPV6 = "2001:db8:85a3::8a2e:370:7334"


def _fmt(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def _pieger(conn):
    """Base de test garnie de données qui ne doivent jamais sortir du rapport."""
    r = _fmt(NOW - timedelta(hours=1))
    conn.execute("INSERT INTO documents(sha256, raw_path, status, title, fetched_at) VALUES('s1','r1','indexed',?,?)",
                 (TITRE, r))
    conn.execute("INSERT INTO documents(sha256, raw_path, status, title, fetched_at) VALUES('s2','r2','pending',?,?)",
                 (TITRE + " bis", r))
    conn.execute("INSERT INTO users(email, name, is_admin, active) VALUES(?, 'Espion', 0, 1)", (EMAIL,))
    conn.execute("INSERT INTO login_codes(user_id, sent_at) VALUES(1, ?)", (json.dumps([IPV4]),))
    conn.execute("INSERT INTO demo_answers(id, created_at, question, ip_hash) VALUES('d1', ?, ?, ?)",
                 (r, QUESTION, IPV4))
    conn.execute("INSERT INTO notifications(user_id, doc_id, snippet, created_at) VALUES(1, 1, ?, ?)", (EXTRAIT, r))
    conn.execute("INSERT INTO error_events(key, place, kind, message, first_at, last_at, count) "
                 "VALUES(?, 'mail', 'SMTPError', ?, ?, ?, 3)",
                 (f"mail|SMTPError|refus {EMAIL}", f"refus pour {EMAIL} depuis {IPV4} et {IPV6} " + "x" * 400, r, r))
    conn.execute("INSERT INTO error_events(key, place, kind, message, first_at, last_at, count) "
                 "VALUES('vieux|E|m', 'p', 'E', 'ancien', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z', 1)")
    conn.execute("INSERT INTO dossier_frises(slug, variant, value, signature, computed_at) "
                 "VALUES('finance', 'public', '[]', 'x', ?)", (_fmt(NOW - timedelta(minutes=90)),))
    conn.execute("INSERT INTO meta(key, value) VALUES('hb_expect:worker', ?)", (json.dumps({"veille": 90}),))
    conn.execute("INSERT INTO meta(key, value) VALUES('hb:veille', ?)", (_fmt(NOW - timedelta(minutes=120)),))
    conn.commit()


def _empreintes(path: Path) -> dict[str, str]:
    """Octets de la base et du WAL (le -shm, mémoire partagée des lecteurs, n'est pas la base)."""
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
            for p in (path, Path(f"{path}-wal")) if p.exists()}


def test_rapport_sans_donnee_sensible_et_sans_ecriture(env):  # noqa: F811
    from cop_corpus import config, db, health

    _pieger(env)
    path = Path(config.DB_PATH)
    avant, changes = _empreintes(path), env.total_changes
    rep = health.report(now=NOW)
    texte = json.dumps(rep, ensure_ascii=False)
    json.loads(texte)
    for secret in (TITRE, "TITRE-PIEGE", QUESTION, "QUESTION-PIEGE", "EXTRAIT-PIEGE", EMAIL, "exemple.org", IPV4,
                   "2001:db8", "8a2e:370"):
        assert secret not in texte, secret
    assert _empreintes(path) == avant and env.total_changes == changes   # rien écrit
    # contenu attendu
    assert "erreur" not in rep
    assert rep["schema"] == {"base": len(db.STEPS), "code": len(db.STEPS), "a_jour": True}
    assert rep["documents"] == {"indexed": 1, "pending": 1}
    assert rep["notifications_24h"] == 1
    assert rep["frises"]["nombre"] == 1 and rep["frises"]["age_max_min"] == 90
    (err,) = rep["erreurs_24h"]                                          # l'ancienne erreur est hors fenêtre
    assert set(err) == {"cle", "type", "empreinte", "nombre", "derniere"}   # jamais le texte du message
    assert err["cle"] == "mail|SMTPError" and err["type"] == "SMTPError" and err["nombre"] == 3
    assert "refus" not in texte
    veille = next(b for b in rep["battements"] if b["nom"] == "veille")
    assert veille == {"nom": "veille", "processus": "worker", "age_min": 120, "max_min": 90, "en_retard": True}
    assert "hb:veille" in [i["cle"] for i in rep["chien_de_garde"]]
    assert rep["wal"]["octets"] >= 0


def test_aucun_checkpoint(env, monkeypatch):  # noqa: F811
    """Le contrôle « wal » du chien de garde fait un checkpoint (écriture) : sauté par `cop health`."""
    from cop_corpus import health

    vus = []
    orig = sqlite3.connect

    class Espion(sqlite3.Connection):
        def execute(self, sql, *a):
            vus.append(sql)
            return super().execute(sql, *a)

    monkeypatch.setattr(health.sqlite3, "connect", lambda *a, **k: orig(*a, factory=Espion, **k))
    health.report(now=NOW)
    assert vus and not [s for s in vus if "checkpoint" in s.lower()]
    assert any("query_only" in s for s in vus)


def test_tables_absentes_et_base_absente(tmp_path):
    from cop_corpus import health

    p = tmp_path / "vide.sqlite3"
    c = sqlite3.connect(p)
    c.execute("CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT)")
    c.commit()
    c.close()
    rep = health.report(p, now=NOW)
    json.loads(json.dumps(rep))
    assert "erreur" in rep["documents"] and "erreur" in rep["erreurs_24h"] and "erreur" in rep["frises"]
    assert rep["schema"]["a_jour"] is False
    absente = tmp_path / "absente.sqlite3"
    rep = health.report(absente, now=NOW)
    assert "erreur" in rep and not absente.exists()   # jamais créée


def test_filtre():
    from cop_corpus.health import scrub

    s = scrub(f"a {EMAIL} b {IPV4} c {IPV6} d ::1 e 2026-11-29T10:00:00Z f sk-" + "A" * 40)
    assert EMAIL not in s and IPV4 not in s and "2001" not in s and "AAAAAAAAAAAAAAAA" not in s
    assert "2026-11-29T10:00:00Z" in s                         # une heure n'est pas une IP


def test_commande_cop_health(env, capsys):  # noqa: F811
    from cop_corpus import cli

    _pieger(env)
    cli.main(["health"])
    rep = json.loads(capsys.readouterr().out)
    assert rep["documents"]["indexed"] == 1


# --- scripts shell ----------------------------------------------------------------------------------------------------

FAUX = {
    "sudo": 'exec "$@"',
    "timeout": 'while [ "${1#-}" != "$1" ]; do shift 2; done; shift; exec "$@"',
    "docker": r'''case "$1" in
  ps) printf 'cop31-app-1\trunning\tUp 2 hours\t2 days ago\ncop31-worker-1\texited\tExited (139) 1 min ago\t2 days ago\nautre\trunning\tUp\t1 day ago\n' ;;
  exec) printf 'anon 209715200\nfile 104857600\nkernel 1\n@@\n734003200\n@@\nlow 0\nhigh 0\nmax 2\noom 1\noom_kill 1\n' ;;
  compose) printf '{"genere_a": "x", "documents": {"indexed": 3}}\n' ;;
esac''',
    "journalctl": 'printf "msg=x exitCode=139\\nexitCode=139\\nexitCode=137\\nautre ligne\\n"',
    "curl": 'printf "200 0.123"',
    "flock": 'exec "$PYTHON_TEST" -c "import fcntl, sys\ntry: fcntl.flock(int(sys.argv[-1]), fcntl.LOCK_EX | fcntl.LOCK_NB)\nexcept OSError: sys.exit(1)" "$@"',
    "rm": 'echo "$@" > "$MARQUE"',
    "touch": 'echo "$@" > "$MARQUE"',
}


def _faux(b: Path, journal: Path, noms=None, echec=()):
    b.mkdir(exist_ok=True)
    (b / "python3").symlink_to(sys.executable)
    for nom, corps in FAUX.items():
        if noms is not None and nom not in noms:
            continue
        f = b / nom
        f.write_text(f'#!/bin/bash\necho "{nom} $*" >> "{journal}"\n{"exit 1" if nom in echec else corps}\n')
        f.chmod(0o755)


def _env(b: Path, **kw):
    """Environnement du script : PATH quelconque (le script le remplace) ; faux binaires par la variable réservée
    aux tests ; une langue du client qui doit être écrasée."""
    return {**os.environ, "_OPENCOP_HEALTH_TEST_PATH": str(b), "PYTHON_TEST": sys.executable,
            "LC_ALL": "fr_FR.UTF-8", **kw}


@pytest.fixture()
def faux_bin(tmp_path):
    b, journal = tmp_path / "bin", tmp_path / "appels.log"
    _faux(b, journal)
    return b, journal


def test_script_ignore_la_commande_demandee(tmp_path, faux_bin):
    b, journal = faux_bin
    marque = tmp_path / "marque"
    envr = _env(b, SSH_ORIGINAL_COMMAND="rm -rf /", MARQUE=str(marque))
    r = subprocess.run(["bash", str(ROOT / "scripts/opencop-health.sh"), "touch", str(tmp_path / "x")],
                       env=envr, capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
    assert r.returncode == 0
    rep = json.loads(r.stdout)                                 # un seul objet JSON valide
    assert not marque.exists() and not (tmp_path / "x").exists()
    appels = journal.read_text()
    assert "\nrm " not in "\n" + appels and "\ntouch " not in "\n" + appels
    assert [c["nom"] for c in rep["conteneurs"]] == ["cop31-app-1", "cop31-worker-1"]
    assert rep["memoire"] == {"cop31-app-1": {"anon_mo": 200, "file_mo": 100, "max_mo": 700,
                                              "evenements": {"low": 0, "high": 0, "max": 2, "oom": 1, "oom_kill": 1}}}
    assert rep["codes_sortie_26h"] == {"139": 2, "137": 1}
    assert rep["healthz"] == {"statut": 200, "duree_s": 0.123} and rep["healthz_deep"]["statut"] == 200
    assert rep["application"]["documents"] == {"indexed": 3}


def test_script_toujours_un_json_si_tout_echoue(tmp_path):
    b = tmp_path / "bin"
    _faux(b, tmp_path / "appels.log", noms={"sudo", "curl", "timeout", "flock"}, echec={"sudo", "curl"})
    r = subprocess.run(["bash", str(ROOT / "scripts/opencop-health.sh")], env=_env(b), capture_output=True,
                       text=True, timeout=90, stdin=subprocess.DEVNULL)
    rep = json.loads(r.stdout)
    assert r.returncode == 0 and "erreur" in rep["conteneurs"] and "erreur" in rep["application"]


def test_script_une_execution_a_la_fois(tmp_path, faux_bin):
    """Verrou tenu (comme par une première exécution en cours) : le second lancement rend « occupe »."""
    import fcntl

    b, journal = faux_bin
    script = ROOT / "scripts/opencop-health.sh"
    with open(script) as f:
        fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        r = subprocess.run(["bash", str(script)], env=_env(b, MARQUE=str(tmp_path / "m")), capture_output=True,
                           text=True, timeout=30, stdin=subprocess.DEVNULL)
    assert r.returncode == 0 and json.loads(r.stdout) == {"erreur": "occupe"}
    assert "docker" not in journal.read_text() and "sudo" not in journal.read_text()
    r = subprocess.run(["bash", str(script)], env=_env(b, MARQUE=str(tmp_path / "m")), capture_output=True,
                       text=True, timeout=60, stdin=subprocess.DEVNULL)
    assert "conteneurs" in json.loads(r.stdout)                # verrou relâché : rapport normal


def test_script_environnement_fixe():
    code = (ROOT / "scripts/opencop-health.sh").read_text()
    assert 'export PATH="${_OPENCOP_HEALTH_TEST_PATH:+${_OPENCOP_HEALTH_TEST_PATH}:}/usr/local/sbin:/usr/local/bin:' \
           '/usr/sbin:/usr/bin:/sbin:/bin"' in code
    assert "export LC_ALL=C LANG=C" in code
    lignes = [l for l in code.splitlines() if l.strip() and not l.lstrip().startswith("#")]
    assert lignes[0] == "set -u" and lignes[2].startswith("export PATH=")   # avant toute commande


def test_script_ne_lit_jamais_la_commande_ssh():
    """Relecture : la variable de la commande demandée n'apparaît nulle part hors commentaire ; aucun argument lu."""
    code = [l for l in (ROOT / "scripts/opencop-health.sh").read_text().splitlines()
            if not l.lstrip().startswith("#")]
    assert not [l for l in code if "SSH_ORIGINAL_COMMAND" in l]
    assert not [l for l in code if "eval" in l.split() or "$1" in l or "$*" in l]
    hors_fonction = [l for l in code if '"$@"' in l and "timeout" not in l]
    assert hors_fonction == []                                 # "$@" seulement dans `borne` (ses propres arguments)


def _source(*cmd):
    return subprocess.run(["bash", "-c", f'source "{ROOT}/scripts/install-health-key.sh"; ' + " ".join(cmd)],
                          capture_output=True, text=True, timeout=10)


def test_installateur_ligne(tmp_path):
    pub = tmp_path / "k.pub"
    blob = "AAAAC3NzaC1lZDI1NTE5AAAAIGZhdXNzZWNsZXBvdXJsZXN0ZXN0c3VuaXF1ZW1lbnQ"
    pub.write_text(f"ssh-ed25519 {blob} akim@poste.local\n")
    r = _source("ligne_autorisee", str(pub))
    assert r.returncode == 0
    assert r.stdout == f'restrict,command="/home/debian/opencop-health.sh" ssh-ed25519 {blob} opencop-health\n'
    assert "poste.local" not in r.stdout                       # commentaire d'origine retiré
    priv = tmp_path / "k"
    priv.write_text("-----BEGIN OPENSSH PRIVATE KEY-----\nb3BlbnNzaC1rZXktdjEAAAAA\n-----END OPENSSH PRIVATE KEY-----\n")
    r = _source("ligne_autorisee", str(priv))
    assert r.returncode != 0 and r.stdout == "" and "b3Blbn" not in r.stderr
    deux = tmp_path / "deux.pub"
    deux.write_text(f"ssh-ed25519 {blob} a\nssh-ed25519 {blob} b\n")
    assert _source("ligne_autorisee", str(deux)).returncode != 0
    injecte = tmp_path / "inj.pub"
    injecte.write_text(f'command="sh" ssh-ed25519 {blob}\n')
    assert _source("ligne_autorisee", str(injecte)).returncode != 0


def _distant(tmp_path, contenu: str, ligne: str, cle: str):
    """Script distant de l'installateur, lancé localement avec un HOME de test."""
    home = tmp_path / "home"
    (home / ".ssh").mkdir(parents=True)
    ak = home / ".ssh" / "authorized_keys"
    ak.write_text(contenu)
    tmp, cible = tmp_path / "sante.tmp", tmp_path / "sante.sh"
    tmp.write_text("#!/bin/bash\n")
    gen = _source("script_distant", *(f"'{v}'" for v in (ligne, cle, cible, tmp)))
    assert gen.returncode == 0
    r = subprocess.run(["bash", "-s"], input=gen.stdout, capture_output=True, text=True, timeout=10,
                       env={**os.environ, "HOME": str(home)})
    return r, ak, cible


BLOB = "AAAAC3NzaC1lZDI1NTE5AAAAIGZhdXNzZWNsZXBvdXJsZXN0ZXN0c3VuaXF1ZW1lbnQ"


def test_installateur_refuse_cle_deja_presente_sans_commande_forcee(tmp_path):
    cle = f"ssh-ed25519 {BLOB}"
    contenu = f"ssh-rsa AAAAautre voisin\n{cle} akim@poste\n"
    r, ak, cible = _distant(tmp_path, contenu, "LIGNE", cle)
    assert r.returncode == 3 and "REFUS" in r.stderr
    assert ak.read_text() == contenu and not cible.exists()   # rien modifié, rien installé
    assert not list(ak.parent.glob("*.bak-*"))


def test_installateur_ajoute_ou_garde(tmp_path):
    cle = f"ssh-ed25519 {BLOB}"
    ligne = f'restrict,command="{tmp_path / "sante.sh"}" {cle} opencop-health'
    contenu = "ssh-rsa AAAAautre voisin"            # sans fin de ligne finale
    r, ak, cible = _distant(tmp_path, contenu, ligne, cle)
    assert r.returncode == 0, r.stderr
    assert ak.read_text() == contenu + "\n" + ligne + "\n" and cible.exists()
    assert "lignes existantes inchangées" in r.stdout


def test_installateur_cle_deja_bridee(tmp_path):
    cle = f"ssh-ed25519 {BLOB}"
    ligne = f'restrict,command="{tmp_path / "sante.sh"}" {cle} opencop-health'
    r, ak, _ = _distant(tmp_path, ligne + "\n", ligne, cle)
    assert r.returncode == 0 and "rien ajouté" in r.stdout and ak.read_text() == ligne + "\n"
