"""Schéma SQLite unique : documents, passages (FTS5), vecteurs, utilisateurs,
abonnements, alertes, journal de collecte, données chiffrées."""

from __future__ import annotations

import json
import sqlite3
import sys
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
  id            INTEGER PRIMARY KEY,
  sha256        TEXT NOT NULL UNIQUE,
  url           TEXT,
  source_id     TEXT,
  title         TEXT,
  level         TEXT,          -- '1'..'5', 'G'
  org           TEXT,
  doc_type      TEXT,
  session       TEXT,
  symbol        TEXT,
  parties       TEXT,          -- JSON
  topics        TEXT,          -- JSON
  lang          TEXT,
  published     TEXT,
  fetched_at    TEXT NOT NULL,
  mime          TEXT,
  raw_path      TEXT,
  size          INTEGER,
  access        TEXT NOT NULL DEFAULT 'public',   -- public | restreint
  lineage_key   TEXT,
  version       INTEGER DEFAULT 1,
  status        TEXT NOT NULL DEFAULT 'pending',  -- pending | indexed | empty | error | data
  error         TEXT,
  n_pages       INTEGER,
  n_passages    INTEGER,
  uploaded_by   INTEGER,
  note          TEXT
);
CREATE INDEX IF NOT EXISTS documents_lineage ON documents(lineage_key);
CREATE INDEX IF NOT EXISTS documents_status ON documents(status);
CREATE INDEX IF NOT EXISTS documents_url ON documents(url);

CREATE TABLE IF NOT EXISTS url_state (
  url           TEXT PRIMARY KEY,
  source_id     TEXT,
  etag          TEXT,
  last_modified TEXT,
  last_sha      TEXT,
  last_status   INTEGER,
  last_checked  TEXT,
  first_seen    TEXT
);

CREATE TABLE IF NOT EXISTS passages (
  id        INTEGER PRIMARY KEY,
  doc_id    INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
  seq       INTEGER NOT NULL,
  page      INTEGER,
  para      TEXT,
  text      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS passages_doc ON passages(doc_id, seq);

CREATE VIRTUAL TABLE IF NOT EXISTS passages_fts USING fts5(
  text, title,
  content='', contentless_delete=1,
  tokenize='unicode61 remove_diacritics 2'
);

CREATE TABLE IF NOT EXISTS vectors (
  passage_id INTEGER PRIMARY KEY,
  vec        BLOB NOT NULL
);

CREATE TABLE IF NOT EXISTS users (
  id                INTEGER PRIMARY KEY,
  email             TEXT UNIQUE,
  name              TEXT,
  token_hash        TEXT UNIQUE,
  is_admin          INTEGER DEFAULT 0,
  can_restricted    INTEGER DEFAULT 1,
  telegram_chat_id  TEXT,
  telegram_code     TEXT UNIQUE,
  active            INTEGER DEFAULT 1,
  created_at        TEXT
);

CREATE TABLE IF NOT EXISTS subscriptions (
  id                 INTEGER PRIMARY KEY,
  user_id            INTEGER NOT NULL REFERENCES users(id),
  label              TEXT NOT NULL,
  query              TEXT NOT NULL,
  levels             TEXT,       -- JSON list ou NULL = tous
  doc_types          TEXT,       -- JSON list ou NULL = tous
  notify_telegram    INTEGER DEFAULT 1,
  active             INTEGER DEFAULT 1,
  created_at         TEXT
);

CREATE TABLE IF NOT EXISTS notifications (
  id               INTEGER PRIMARY KEY,
  user_id          INTEGER NOT NULL,
  subscription_id  INTEGER,
  doc_id           INTEGER NOT NULL,
  passage_id       INTEGER,
  snippet          TEXT,
  created_at       TEXT NOT NULL,
  telegram_sent_at TEXT,
  UNIQUE(user_id, subscription_id, doc_id)
);
CREATE INDEX IF NOT EXISTS notifications_user ON notifications(user_id, id);

CREATE TABLE IF NOT EXISTS fetch_log (
  id        INTEGER PRIMARY KEY,
  ts        TEXT NOT NULL,
  source_id TEXT,
  url       TEXT,
  outcome   TEXT,
  detail    TEXT
);

CREATE TABLE IF NOT EXISTS source_state (
  source_id   TEXT PRIMARY KEY,
  last_run    TEXT,
  last_result TEXT
);

CREATE TABLE IF NOT EXISTS mail_inbox (
  id           INTEGER PRIMARY KEY,
  received_at  TEXT,
  mailbox      TEXT,        -- 'veille' ou 'depot'
  user_id      INTEGER,     -- déposant (adresse depot-)
  sender       TEXT,
  subject      TEXT,
  path         TEXT,        -- .eml relatif à DATA_DIR
  status       TEXT,        -- ingere | attente | ignore | erreur
  detail       TEXT,
  doc_ids      TEXT         -- JSON
);

CREATE TABLE IF NOT EXISTS login_codes (   -- code de connexion envoyé par e-mail (comptes sans mot de passe)
  user_id     INTEGER PRIMARY KEY,
  code_hash   TEXT,
  expires     REAL,
  tries       INTEGER DEFAULT 0,
  sent_at     TEXT       -- JSON : horodatages des derniers envois (limite par heure)
);

CREATE TABLE IF NOT EXISTS meta (
  key   TEXT PRIMARY KEY,
  value TEXT
);

-- Frises « Au fil des versions » des pages dossier : écrites par frises.py seul (fil `frises` du worker), lues
-- par le site. Variante 'public', et 'restreint' si un document des lignées du dossier est restreint.
CREATE TABLE IF NOT EXISTS dossier_frises (
  slug         TEXT NOT NULL,
  variant      TEXT NOT NULL,   -- public | restreint
  value        TEXT NOT NULL,   -- JSON : liste des frises (frises.compute)
  signature    TEXT NOT NULL,   -- frises.state : recalcul quand elle change
  computed_at  TEXT NOT NULL,
  duration_ms  INTEGER,
  PRIMARY KEY (slug, variant)
);

CREATE TABLE IF NOT EXISTS emissions (
  iso3       TEXT,
  country    TEXT,
  year       INTEGER,
  indicator  TEXT,
  value      REAL,
  unit       TEXT,
  source     TEXT,
  PRIMARY KEY (iso3, year, indicator, source)
);

-- Doublons de contenu (doublons.py) : empreintes des documents.
CREATE TABLE IF NOT EXISTS doc_sketch (doc_id INTEGER NOT NULL, h INTEGER NOT NULL, PRIMARY KEY (doc_id, h));
CREATE INDEX IF NOT EXISTS doc_sketch_h ON doc_sketch(h);

-- Veille en direct (live.py) : textes en cours, positions, réseaux sociaux, suivi des dossiers, coûts IA.
CREATE TABLE IF NOT EXISTS live_texts (
  id INTEGER PRIMARY KEY,
  key TEXT UNIQUE,
  body TEXT, agenda_item TEXT, symbol TEXT, title TEXT, cb_type TEXT,
  published TEXT, pdf_url TEXT, cb_topic TEXT, dossier TEXT,
  pages INTEGER, brackets INTEGER, options INTEGER, note TEXT,
  first_seen TEXT, updated_at TEXT,
  doc_id INTEGER, status TEXT DEFAULT 'a_recuperer',
  attempts INTEGER DEFAULT 0, last_attempt TEXT, last_error TEXT,
  notified INTEGER DEFAULT 0, diff_notified INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS live_texts_dossier ON live_texts(dossier, published);
CREATE TABLE IF NOT EXISTS dossier_status (cb_topic TEXT PRIMARY KEY, dossier TEXT, status TEXT, updated_at TEXT);
CREATE TABLE IF NOT EXISTS positions (
  id INTEGER PRIMARY KEY,
  key TEXT UNIQUE,
  dossier TEXT, actor TEXT, issue TEXT, stance TEXT, summary TEXT, quote TEXT,
  source_kind TEXT, source_label TEXT, source_url TEXT, doc_id INTEGER,
  said_on TEXT, created_at TEXT, access TEXT DEFAULT 'public'
);
CREATE INDEX IF NOT EXISTS positions_dossier ON positions(dossier, actor);
CREATE TABLE IF NOT EXISTS extraction_log (doc_id INTEGER PRIMARY KEY, at TEXT, model TEXT, n INTEGER, error TEXT);
CREATE TABLE IF NOT EXISTS social_posts (
  uri TEXT PRIMARY KEY, handle TEXT, author TEXT, level TEXT, text TEXT, url TEXT,
  created_at TEXT, fetched_at TEXT, links TEXT, extracted INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS social_posts_created ON social_posts(created_at);
CREATE TABLE IF NOT EXISTS field_notes (
  id INTEGER PRIMARY KEY, dossier TEXT, user_id INTEGER, text TEXT, created_at TEXT, doc_id INTEGER, via TEXT
);
CREATE TABLE IF NOT EXISTS briefs (
  id INTEGER PRIMARY KEY, dossier TEXT, created_at TEXT, period_start TEXT, body TEXT, sources TEXT, model TEXT
);
CREATE TABLE IF NOT EXISTS dossier_follows (user_id INTEGER, dossier TEXT, created_at TEXT, PRIMARY KEY(user_id, dossier));
CREATE TABLE IF NOT EXISTS llm_usage (
  id INTEGER PRIMARY KEY, at TEXT, model TEXT, purpose TEXT, input_tokens INTEGER, output_tokens INTEGER, cost REAL
);

-- Statistiques d'usage (usage.py).
CREATE TABLE IF NOT EXISTS usage_events (
  id       INTEGER PRIMARY KEY,
  at       TEXT NOT NULL,   -- UTC, à la seconde
  channel  TEXT NOT NULL,   -- mcp | telegram | web
  kind     TEXT NOT NULL,   -- tool | prompt | connect | command | page
  name     TEXT,            -- outil, prompt, commande ou page
  uid      TEXT,            -- pseudonyme du compte (NULL : visiteur anonyme)
  client   TEXT,            -- client LLM (clientInfo à la connexion, sinon User-Agent)
  lang     TEXT,
  dossiers TEXT,            -- slugs détectés, séparés par des virgules
  params   TEXT,            -- JSON : paramètres non textuels (filtres, cotes, partie…)
  text     TEXT,            -- JSON : paramètres en texte libre ; effacé après COP_USAGE_TEXT_DAYS jours
  n        INTEGER,         -- nombre de résultats principaux
  outcome  TEXT,            -- ok | vide | partiel | refus | erreur
  ms       INTEGER,
  detail   TEXT             -- message d'erreur court
);
CREATE INDEX IF NOT EXISTS usage_at ON usage_events(at);
CREATE INDEX IF NOT EXISTS usage_uid ON usage_events(uid, at);

-- Soumissions officielles (soumissions.py).
CREATE TABLE IF NOT EXISTS sub_calls (
  id INTEGER PRIMARY KEY, title TEXT, issue TEXT, session TEXT, mandate TEXT, deadline TEXT, themes TEXT,
  bodies TEXT, audience TEXT, call_type TEXT, open INTEGER, upcoming INTEGER, modified TEXT
);
CREATE TABLE IF NOT EXISTS sub_items (
  id INTEGER PRIMARY KEY, call_id INTEGER, title TEXT, file_name TEXT, path TEXT, lang TEXT, submitted TEXT,
  entity TEXT, entity_type TEXT, kind TEXT, co_submitters TEXT, modified TEXT,
  doc_id INTEGER, status TEXT DEFAULT 'pending', tries INTEGER DEFAULT 0, error TEXT
);
CREATE INDEX IF NOT EXISTS sub_items_call ON sub_items(call_id);
CREATE INDEX IF NOT EXISTS sub_items_entity ON sub_items(entity);
CREATE INDEX IF NOT EXISTS sub_items_doc ON sub_items(doc_id);
CREATE TABLE IF NOT EXISTS sub_actors (sub_id INTEGER, actor TEXT, role TEXT, PRIMARY KEY(sub_id, actor));
CREATE INDEX IF NOT EXISTS sub_actors_actor ON sub_actors(actor);
CREATE TABLE IF NOT EXISTS sub_call_dossiers (
  call_id INTEGER, dossier TEXT, methode TEXT, score REAL, at TEXT, PRIMARY KEY(call_id, dossier)
);
CREATE INDEX IF NOT EXISTS sub_call_dossiers_dossier ON sub_call_dossiers(dossier);
CREATE TABLE IF NOT EXISTS sub_analysis (
  doc_id INTEGER PRIMARY KEY, sub_id INTEGER, summary TEXT, summary_en TEXT, matters TEXT, rejected INTEGER,
  model TEXT, prompt TEXT, at TEXT, error TEXT
);
CREATE TABLE IF NOT EXISTS sub_comparisons (
  key TEXT PRIMARY KEY, a_doc INTEGER, b_doc INTEGER, points TEXT, verdict TEXT, counts TEXT, model TEXT, at TEXT
);

-- Programme (agenda.py).
CREATE TABLE IF NOT EXISTS agenda_events (
  key TEXT PRIMARY KEY, kind TEXT, source TEXT, days TEXT, start TEXT, end TEXT, room TEXT,
  title TEXT, organisers TEXT, summary TEXT, speakers TEXT, topics TEXT, type TEXT, access TEXT,
  link TEXT, note TEXT, fetched_at TEXT
);
CREATE INDEX IF NOT EXISTS agenda_events_kind ON agenda_events(kind, source);
CREATE TABLE IF NOT EXISTS agenda_overview (day INTEGER PRIMARY KEY, text TEXT, fetched_at TEXT);

-- Programmes des pavillons (pavillons.py).
CREATE TABLE IF NOT EXISTS pav_events (
  key TEXT PRIMARY KEY, source TEXT, zone TEXT, date TEXT, start TEXT, end TEXT, area TEXT, pavilion TEXT,
  organizer TEXT, title TEXT, description TEXT, speakers TEXT, session_type TEXT, themes TEXT, subtopics TEXT,
  keywords TEXT, organiser_types TEXT, participation TEXT, audience TEXT, cancelled INTEGER DEFAULT 0, link TEXT,
  fetched_at TEXT, vec_hash TEXT, vec BLOB
);
CREATE INDEX IF NOT EXISTS pav_events_pavilion ON pav_events(pavilion);
CREATE VIRTUAL TABLE IF NOT EXISTS pav_fts USING fts5(
  key UNINDEXED, title, description, pavilion, organizer, tags, speakers, tokenize='unicode61 remove_diacritics 2'
);

-- Groupes de négociation (groupes.py).
CREATE TABLE IF NOT EXISTS grp_groups (
  id TEXT PRIMARY KEY, nom TEXT, type TEXT, source TEXT, attendu INTEGER, n INTEGER, statut TEXT,
  recupere_le TEXT, erreur TEXT, non_resolus TEXT
);
CREATE TABLE IF NOT EXISTS grp_members (
  groupe TEXT, iso3 TEXT, nom TEXT, nom_source TEXT, depuis TEXT, source TEXT, recupere_le TEXT,
  PRIMARY KEY (groupe, nom_source)
);
CREATE INDEX IF NOT EXISTS grp_members_iso3 ON grp_members(iso3);

-- Démo /ask (demo.py) : réponses, et conversations des comptes (fil de questions gardé dans l'historique).
CREATE TABLE IF NOT EXISTS demo_answers (
  id         TEXT PRIMARY KEY,
  created_at TEXT NOT NULL,
  session    TEXT,
  ip_hash    TEXT,
  user_id    INTEGER,
  lang       TEXT,
  question   TEXT NOT NULL,
  payload    TEXT,            -- JSON : html, sources, événements, vérification, trace
  cost       REAL DEFAULT 0,
  error      TEXT
);
CREATE INDEX IF NOT EXISTS demo_answers_session ON demo_answers(session);
CREATE INDEX IF NOT EXISTS demo_answers_ip ON demo_answers(ip_hash, created_at);
CREATE TABLE IF NOT EXISTS conversations (
  id         TEXT PRIMARY KEY,
  user_id    INTEGER NOT NULL,
  title      TEXT NOT NULL,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS conversations_user ON conversations(user_id, updated_at);

-- Erreurs du site et du worker (monitor.py).
CREATE TABLE IF NOT EXISTS error_events (
  key TEXT PRIMARY KEY, place TEXT, kind TEXT, message TEXT, first_at TEXT, last_at TEXT,
  count INTEGER DEFAULT 0, unsent INTEGER DEFAULT 0, sent_at TEXT
);
"""

_local = threading.local()
_schema_lock = threading.Lock()
_initialized: set[str] = set()


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# Colonnes ajoutées après la création de leur table : ajoutées si absentes (bases d'avant), dans cet ordre.
_COLUMNS = {
    "source_state": {
        "failing_since": "TEXT",   # premier passage d'une série d'échecs ; NULL dès un succès (chien de garde)
    },
    "users": {
        "password_hash": "TEXT",   # scrypt ; NULL = pas de mot de passe défini
        "token_enc": "TEXT",       # jeton MCP chiffré (clé dérivée de COP_SECRET) pour pouvoir le réafficher
        "mail_code": "TEXT",       # obsolète (dépôt par courrier retiré, #8) : vidée par l'étape 2, plus lue
        "organisation": "TEXT",    # déclarée à l'inscription par invitation
        "source": "TEXT",          # comptes invités : 'invitation' (lien/QR) ou 'inscription' (libre) ; NULL = créé par un admin
        "lang": "TEXT",            # 'en' | 'fr' choisi par l'utilisateur ; NULL = anglais
        "mcp_seen_at": "TEXT",     # dernier appel MCP (prise en main : « LLM connecté »), mis à jour au plus 1×/h
        "session_epoch": "INTEGER DEFAULT 0",  # +1 = toutes les sessions du compte sont fermées
        "email_verified_at": "TEXT",           # adresse prouvée (code e-mail, lien admin) ; NULL = pas encore
        "telegram_trusted": "INTEGER",         # 1 = Telegram relié après preuve de l'adresse : peut recevoir les codes
        "usage_optout": "INTEGER",  # 1 = activité exclue des statistiques d'usage (droit d'opposition)
        "profil": "TEXT",          # profil déclaré, facultatif (usage.PROFILES) : statistiques d'usage par public
    },
    "login_codes": {
        "fail_log": "TEXT",        # JSON : horodatages des codes faux (plafond par compte et par 24 h)
    },
    "documents": {
        "duplicate_of": "INTEGER",  # doublon de contenu : document de référence (doublons.py)
    },
    "sub_items": {
        "iso3": "TEXT",            # pays de l'auteur (groupes.to_iso3)
    },
    "demo_answers": {
        "conv_id": "TEXT",         # conversation d'un compte (page /ask)
    },
}
# Index sur des colonnes ajoutées : créés après elles.
_INDEXES = """
CREATE INDEX IF NOT EXISTS documents_dup ON documents(duplicate_of);
CREATE INDEX IF NOT EXISTS sub_items_iso3 ON sub_items(iso3);
CREATE INDEX IF NOT EXISTS demo_answers_conv ON demo_answers(conv_id, created_at);
"""


def _instructions(sql: str) -> list[str]:
    """Instructions d'un script SQL, une à une : `executescript` validerait la transaction en cours et passerait
    chaque instruction hors transaction (PITFALLS)."""
    out, buf = [], ""
    for line in sql.splitlines(keepends=True):
        buf += line
        if sqlite3.complete_statement(buf):
            out.append(buf.strip())
            buf = ""
    if any(l.strip() and not l.strip().startswith("--") for l in buf.splitlines()):
        raise ValueError(f"instruction SQL incomplète : {buf.strip()[:80]}")
    return out


def _socle(conn: sqlite3.Connection) -> None:
    """Étape 1 : tables, index et colonnes ajoutées (tous rejouables : IF NOT EXISTS, colonne ajoutée si absente)."""
    for sql in _instructions(SCHEMA):
        conn.execute(sql)
    for table, cols in _COLUMNS.items():
        have = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
        for name, decl in cols.items():
            if name not in have:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {decl}")
    have = {r[1] for r in conn.execute("PRAGMA table_info(live_texts)")}
    if "diff_notified" not in have:   # base d'avant la colonne : ne pas ré-alerter l'historique déjà traité
        conn.execute("ALTER TABLE live_texts ADD COLUMN diff_notified INTEGER DEFAULT 0")
        conn.execute("UPDATE live_texts SET diff_notified=1")
    for sql in _instructions(_INDEXES):
        conn.execute(sql)


def _flag(conn: sqlite3.Connection, key: str) -> str | None:
    row = conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return row[0] if row else None


def _donnees(conn: sqlite3.Connection) -> None:
    """Étape 2 : migrations de données d'avant le numéro de version, chacune gardée par son drapeau (déjà posés
    en production le 27/11/2026 : l'étape n'y change rien, hors le ménage des journaux de login_codes)."""
    # Dépôt par courrier retiré (#8) : les codes secrets d'adresse depot-<code>@ ne servent plus (minimisation).
    conn.execute("UPDATE users SET mail_code=NULL WHERE mail_code IS NOT NULL")
    # Les comptes d'avant la vérification d'adresse sont considérés comme prouvés, et leur Telegram déjà relié reste
    # digne de recevoir les codes (rien ne change pour eux).
    if not _flag(conn, "auth_backfill_v1"):
        conn.execute("UPDATE users SET email_verified_at=COALESCE(created_at, 'avant') "
                     "WHERE email IS NOT NULL AND email_verified_at IS NULL")
        conn.execute("UPDATE users SET telegram_trusted=1 WHERE telegram_chat_id IS NOT NULL")
        conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES('auth_backfill_v1', ?)", (now(),))
    # L'ACE avait été rangée dans « technologie-capacites ». Textes et états suivent le thème Carbon Brief, positions
    # selon leur enjeu ou leur citation, et qui suivait l'ancien dossier suit aussi le nouveau.
    if _flag(conn, "migration_ace") != "1":
        import re

        from .live import ACE_PATTERN

        for table in ("live_texts", "dossier_status"):
            conn.execute(f"UPDATE {table} SET dossier='ace' WHERE lower(COALESCE(cb_topic,'')) "
                         "IN ('action for climate empowerment','ace')")
        rx = re.compile(ACE_PATTERN, re.I)
        rows = conn.execute("SELECT id, issue, summary, quote FROM positions WHERE dossier='technologie-capacites'")
        for pid, *texts in rows.fetchall():
            if rx.search(" ".join(str(t or "") for t in texts)):
                conn.execute("UPDATE positions SET dossier='ace' WHERE id=?", (pid,))
        conn.execute("""INSERT OR IGNORE INTO dossier_follows(user_id,dossier,created_at)
                        SELECT user_id, 'ace', created_at FROM dossier_follows WHERE dossier='technologie-capacites'""")
        conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES('migration_ace', '1')")
    # Les déclarations et comptes rendus de négociation déjà lus en un seul appel (positions manquantes, ex. la
    # section ACE de la déclaration du G77) sont relus section par section ; les positions relevées restent.
    if _flag(conn, "positions_par_section_v1") != "1":
        from .positions import POSITION_ORGS, SINCE

        prefixes = ("enb-", "twn-", "g77-", "aosis-", "tr-cop31-", "eu-dgclima", "eu-statements")
        likes = " OR ".join("COALESCE(d.source_id,'') LIKE ?" for _ in prefixes)
        likes += " OR " + " OR ".join("COALESCE(d.org,'') LIKE ?" for _ in POSITION_ORGS)
        conn.execute(f"""DELETE FROM extraction_log WHERE doc_id IN (SELECT d.id FROM documents d WHERE ({likes})
                           AND COALESCE(d.published, d.fetched_at) >= ?)""",
                     (*[f"{p}%" for p in prefixes], *POSITION_ORGS, SINCE))
        conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES('positions_par_section_v1', '1')")
    # Réseaux en clair dans login_codes (avant #3) remplacés par leur empreinte ; entrées de plus de 24 h retirées.
    from .auth import hash_stored_networks

    hash_stored_networks(conn)


# Étapes de migration, dans l'ordre : l'étape n amène la base en version n (clé meta `schema_version`).
# Règles (PITFALLS) : additives (jamais de DROP ni de RENAME d'un objet que la version précédente lit), légères
# (une transaction courte : le site et le worker attendent le verrou), rejouables (IF NOT EXISTS, drapeaux).
# Une étape n'appelle jamais commit ni executescript : `migrate` valide la transaction.
STEPS = (_socle, _donnees)


def version(conn: sqlite3.Connection) -> int:
    """Version du schéma de la base ; 0 : base vide ou d'avant le numéro de version."""
    try:
        row = conn.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()
    except sqlite3.OperationalError as exc:
        if "no such table" in str(exc):
            return 0
        raise
    return int(row[0]) if row else 0


def _journal(msg: str) -> None:
    print(f"[schéma] {msg}", file=sys.stderr, flush=True)


def migrate(conn: sqlite3.Connection) -> tuple[int, int]:
    """Amène la base à la version du code, une transaction `BEGIN IMMEDIATE` par étape (version relue sous le
    verrou : deux processus peuvent migrer ensemble). Une étape en échec est annulée en entier et l'exception
    remonte ; les étapes déjà validées restent. Base plus récente que le code : une ligne de journal, aucune
    écriture. Renvoie (version avant, version après)."""
    if conn.in_transaction:
        raise RuntimeError("migrate : une transaction est déjà ouverte sur cette connexion")
    cible, avant = len(STEPS), version(conn)
    if avant > cible:
        _journal(f"base en version {avant}, plus récente que le code ({cible}) : rien n'est écrit")
        return avant, avant
    if avant == cible:
        return avant, avant
    if str(conn.execute("PRAGMA journal_mode").fetchone()[0]).lower() != "wal":
        conn.execute("PRAGMA journal_mode=WAL")   # hors transaction (refusé dedans) ; réglage gardé par le fichier
    for n, etape in enumerate(STEPS, 1):
        if n <= avant:
            continue
        conn.execute("BEGIN IMMEDIATE")
        try:
            if version(conn) < n:
                etape(conn)
                conn.execute("INSERT INTO meta(key, value) VALUES('schema_version', ?) "
                             "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (str(n),))
            conn.commit()
        except BaseException:
            if conn.in_transaction:
                conn.rollback()
            raise
    return avant, version(conn)


WAL_LIMIT = 64 * 2**20
_VERROU = {sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED}


class _Connexion(sqlite3.Connection):
    """Annule la transaction quand une écriture échoue sur un verrou (« database is locked »).

    Sans cela, la transaction restait ouverte : le tour suivant y lisait une version figée de la base, et toute
    écriture ultérieure échouait aussitôt, sans fin (SQLITE_BUSY_SNAPSHOT), jusqu'au redémarrage ; le WAL ne pouvait
    plus être reporté dans la base. Incident du 26/11/2026 (docs/notes/2026-11-26-connexion-sqlite-coincee.md).
    Les autres erreurs (syntaxe FTS, colonne en double) gardent la transaction : des appelants les rattrapent."""

    def _annuler_si_verrou(self, exc: sqlite3.OperationalError) -> None:
        if (getattr(exc, "sqlite_errorcode", 0) & 0xFF) in _VERROU and self.in_transaction:
            try:
                self.rollback()
            except sqlite3.Error:
                pass  # l'erreur d'origine compte seule

    def execute(self, *args, **kwargs):
        try:
            return super().execute(*args, **kwargs)
        except sqlite3.OperationalError as exc:
            self._annuler_si_verrou(exc)
            raise

    def executemany(self, *args, **kwargs):
        try:
            return super().executemany(*args, **kwargs)
        except sqlite3.OperationalError as exc:
            self._annuler_si_verrou(exc)
            raise

    def executescript(self, *args, **kwargs):   # garde pour tout appelant ; jamais utilisé par la migration
        try:
            return super().executescript(*args, **kwargs)
        except sqlite3.OperationalError as exc:
            self._annuler_si_verrou(exc)
            raise

    def commit(self):
        try:
            return super().commit()
        except sqlite3.OperationalError as exc:
            self._annuler_si_verrou(exc)
            raise


def connect(path: Path | None = None, *, migrer: bool = True) -> sqlite3.Connection:
    """Connexion à la base. Première connexion du processus à ce fichier : lecture de la version du schéma ; en
    production `cop migrate` l'a déjà mise à jour (scripts/ship.sh). Sinon (poste de développement, tests, conteneur
    démarré hors ship.sh) : migration en repli, signalée dans le journal. `migrer=False` : aucune des deux
    (`cop migrate` lui-même)."""
    path = path or config.DB_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=30, check_same_thread=False, factory=_Connexion)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=30000")
    conn.execute(f"PRAGMA journal_size_limit={WAL_LIMIT}")   # WAL ramené à 64 Mo au checkpoint (sinon gardé à sa taille max)
    if migrer:
        with _schema_lock:
            if str(path) not in _initialized:
                avant = version(conn)
                if avant < len(STEPS):
                    _journal(f"migration au démarrage : version {avant} → {len(STEPS)} ({path.name})")
                migrate(conn)   # à jour : rien ; plus récente : une ligne de journal, aucune écriture
                _initialized.add(str(path))
    return conn


def get() -> sqlite3.Connection:
    """Connexion propre au thread courant."""
    conn = getattr(_local, "conn", None)
    if conn is None:
        conn = connect()
        _local.conn = conn
    return conn


# Un écrivain par donnée (note docs/notes/2026-11-27-phase1-un-ecrivain.md) : module seul autorisé à écrire chaque
# clé de `meta` (clé exacte, ou préfixe terminé par « : »). Vérifié par tests/test_un_ecrivain.py, qui relève tous
# les `meta_set` et `INSERT|UPDATE|DELETE … meta` du paquet. Limite : le module, pas le fil ni le processus.
META_OWNERS: dict[str, str] = {
    "alerts_last_doc_id": "alerts",          # fil `alertes` du worker
    "schema_version": "db",                  # migrate
    "auth_backfill_v1": "db",                # migration (étape 2)
    "login_link_used:": "auth",
    "invite_code": "auth", "invite_open": "auth", "invite_max": "auth",   # réglages admin
    "signup_open": "auth", "signup_max": "auth",
    "mail_allow": "mailin",
    "digest_slot": "digest", "digest_last:": "digest",
    "brief_slot": "briefs",
    "pav_ext:": "pavillons", "pav_synced_at": "pavillons",
    "agenda_planner_built": "agenda", "agenda_planner_at": "agenda", "agenda_seors_auto": "agenda",
    "agenda_seors_at": "agenda", "agenda_unfccc_at": "agenda", "agenda_platform_at": "agenda",
    "docs_unfccc_last": "docs_unfccc",
    "soumissions_index": "soumissions",
    "groupes_sync": "groupes",
    "positions_par_section_v1": "db",       # migration (étape 2)
    "migration_ace": "db",                  # migration (étape 2)
    "telegram_offset": "telegram",
    "embed_lock": "embed",
    # Chien de garde : un état par processus (`watchdog_state:app` / `:worker`, `watchdog_check:…`) ;
    # `watchdog_pending` par le worker seul ; `watchdog_state` (ancien état commun) supprimé par le worker.
    "hb:": "watchdog", "hb_expect:": "watchdog",
    "watchdog_pending": "watchdog", "watchdog_state": "watchdog", "watchdog_state:": "watchdog",
    "watchdog_check:": "watchdog",
}


def meta_get(conn: sqlite3.Connection, key: str, default: str | None = None) -> str | None:
    row = conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return row["value"] if row else default


def meta_set(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO meta(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, value),
    )
    conn.commit()


def log(conn: sqlite3.Connection, source_id: str | None, url: str | None, outcome: str, detail: str = "") -> None:
    conn.execute(
        "INSERT INTO fetch_log(ts,source_id,url,outcome,detail) VALUES(?,?,?,?,?)",
        (now(), source_id, url, outcome, detail[:500]),
    )
    conn.commit()


def jdump(value: Iterable[Any] | None) -> str | None:
    if not value:
        return None
    return json.dumps(list(value), ensure_ascii=False)


def jload(value: str | None) -> list[Any]:
    if not value:
        return []
    try:
        return json.loads(value)
    except ValueError:
        return []
