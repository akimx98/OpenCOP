"""Un seul point de migration du schéma (note docs/notes/2026-11-27-phase3-schema-code-mort.md, critères 1 à 6).

`schema_reference.json` : relevé d'une base neuve créée par le code d'AVANT ce changement (tous les `ensure_schema`
de 4838c70, plus `monitor._ensure`), avec `releve` ci-dessous. Une nouvelle étape de migration le met à jour
volontairement (`python tests/test_schema.py > tests/schema_reference.json`, puis relire le diff)."""

import ast
import json
import re
import sqlite3
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src" / "cop_corpus"
REFERENCE = Path(__file__).with_name("schema_reference.json")


def _norm(sql):
    return re.sub(r"\s+", " ", sql or "").strip()


def releve(conn) -> dict:
    """Relevé structurel : tables (colonnes dans l'ordre : nom, type, non nul, défaut, clé), tables virtuelles
    (déclaration), index (table, unicité, colonnes), déclencheurs et vues."""
    out = {"tables": {}, "index": {}, "triggers": {}, "views": {}}
    for typ, name, tbl, sql in conn.execute("SELECT type, name, tbl_name, sql FROM sqlite_master ORDER BY name"):
        if typ == "table":
            entry = {"colonnes": [[r[1], r[2], r[3], r[4], r[5]] for r in conn.execute(f"PRAGMA table_info('{name}')")]}
            if (sql or "").upper().startswith("CREATE VIRTUAL"):
                entry["virtuelle"] = _norm(sql)
            out["tables"][name] = entry
        elif typ == "index":
            info = {r[1]: r for r in conn.execute(f"PRAGMA index_list('{tbl}')")}.get(name)
            out["index"][name] = {"table": tbl, "unique": info[2] if info else None,
                                  "colonnes": [r[2] for r in conn.execute(f"PRAGMA index_info('{name}')")],
                                  "partiel": info[4] if info else None}
        elif typ == "trigger":
            out["triggers"][name] = {"table": tbl, "sql": _norm(sql)}
        elif typ == "view":
            out["views"][name] = _norm(sql)
    return out


@pytest.fixture
def base(tmp_path, monkeypatch):
    """Base neuve, migrée en repli par `db.connect`."""
    from cop_corpus import config, db

    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "cop.sqlite3")
    db._initialized.discard(str(config.DB_PATH))
    conn = db.connect(config.DB_PATH)
    yield conn
    conn.close()
    db._initialized.discard(str(config.DB_PATH))


# --- critère 1 : DDL seulement dans db.py ---------------------------------------------------------------------------

_DDL = re.compile(r"\b(CREATE|ALTER|DROP)\s+(?!TEMP\b|TEMPORARY\b)(UNIQUE\s+)?(TABLE|INDEX|VIRTUAL|TRIGGER|VIEW)\b", re.I)


def _ddl_hors_db(sources: dict[str, str]) -> list[str]:
    """Chaînes littérales contenant une instruction DDL (les tables temporaires d'un traitement sont permises),
    appels à executescript, lectures de sqlite_master, et restes des anciens `ensure_schema`, hors de db.py."""
    bad = []
    for mod, text in sources.items():
        if mod == "db":
            continue
        tree = ast.parse(text)
        for n in ast.walk(tree):
            if isinstance(n, ast.Constant) and isinstance(n.value, str):
                if _DDL.search(n.value):
                    bad.append(f"{mod}.py:{n.lineno} DDL")
                if "sqlite_master" in n.value:
                    bad.append(f"{mod}.py:{n.lineno} sqlite_master")
            elif isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name in ("ensure_schema", "_ensure"):
                bad.append(f"{mod}.py:{n.lineno} def {n.name}")
            elif isinstance(n, ast.Attribute) and n.attr in ("executescript", "ensure_schema", "_ready"):
                bad.append(f"{mod}.py:{n.lineno} .{n.attr}")
            elif isinstance(n, ast.Name) and n.id in ("_ready", "ensure_schema"):
                bad.append(f"{mod}.py:{n.lineno} {n.id}")
    return bad


def test_ddl_seulement_dans_db():
    sources = {p.stem: p.read_text(encoding="utf-8") for p in SRC.glob("*.py")}
    assert len(sources) > 30
    assert _ddl_hors_db(sources) == []
    tree = ast.parse(sources["db"])                        # db.py non plus (il validerait la transaction d'une étape),
    garde = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "_Connexion")   # hors la garde du verrou
    autorises = {id(n) for n in ast.walk(garde)}
    calls = [n.lineno for n in ast.walk(tree)
             if isinstance(n, ast.Attribute) and n.attr == "executescript" and id(n) not in autorises]
    assert calls == []


def test_ddl_hors_db_detecte():
    bad = _ddl_hors_db({
        "a": 'X = """\nCREATE TABLE IF NOT EXISTS t (a)\n"""\n',
        "b": "def f(conn):\n    conn.execute('alter table t add column b')\n",
        "c": "def ensure_schema(conn):\n    conn.executescript('')\n",
        "d": "def f(conn):\n    conn.execute(\"SELECT 1 FROM sqlite_master\")\n",
        "e": "def f(conn):\n    conn.execute('CREATE TEMP TABLE IF NOT EXISTS _k(x)')\n",   # permis
    })
    assert {b.split(":")[0] for b in bad} == {"a.py", "b.py", "c.py", "d.py"}


# --- critère 2 : base neuve = schéma de référence relevé avant le changement ----------------------------------------

def test_base_neuve_conforme_a_la_reference(base):
    from cop_corpus import db

    assert db.version(base) == len(db.STEPS) == 2
    assert releve(base) == json.loads(REFERENCE.read_text(encoding="utf-8"))
    assert base.execute("PRAGMA journal_mode").fetchone()[0] == "wal"


def test_base_d_avant_le_numero_de_version_inchangee(base):
    """Base de production (schéma complet, drapeaux posés, pas de schema_version) : la migration n'y change que le
    numéro de version (et le ménage des journaux de login_codes)."""
    from cop_corpus import db

    base.execute("INSERT INTO users(email, created_at, email_verified_at) VALUES('p@x.org', '2026-11-01', NULL)")
    base.execute("INSERT INTO positions(key, dossier, issue) VALUES('k', 'technologie-capacites', 'ACE')")
    base.execute("INSERT INTO extraction_log(doc_id, at) VALUES(1, 'x')")
    base.execute("DELETE FROM meta WHERE key='schema_version'")
    base.commit()
    meta = dict(base.execute("SELECT key, value FROM meta").fetchall())
    assert db.version(base) == 0
    assert db.migrate(base) == (0, 2)
    assert releve(base) == json.loads(REFERENCE.read_text(encoding="utf-8"))
    after = dict(base.execute("SELECT key, value FROM meta").fetchall())
    assert after.pop("schema_version") == "2" and after == meta
    assert base.execute("SELECT email_verified_at FROM users").fetchone()[0] is None   # drapeau posé : pas rejoué
    assert base.execute("SELECT dossier FROM positions").fetchone()[0] == "technologie-capacites"
    assert base.execute("SELECT COUNT(*) FROM extraction_log").fetchone()[0] == 1


def test_base_ancienne_recoit_les_colonnes(tmp_path):
    """Base d'avant les colonnes ajoutées (documents sans duplicate_of, live_texts sans diff_notified) : colonnes et
    index ajoutés, historique des textes non ré-alerté."""
    from cop_corpus import db

    conn = sqlite3.connect(tmp_path / "vieille.sqlite3")
    conn.execute(next(s for s in db._instructions(db.SCHEMA) if "CREATE TABLE IF NOT EXISTS documents" in s))
    live = next(s for s in db._instructions(db.SCHEMA) if "CREATE TABLE IF NOT EXISTS live_texts" in s)
    conn.execute(live.replace(", diff_notified INTEGER DEFAULT 0", ""))
    conn.execute("INSERT INTO live_texts(key) VALUES('t')")
    conn.commit()
    assert db.migrate(conn) == (0, 2)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(documents)")}
    assert "duplicate_of" in cols
    assert conn.execute("SELECT 1 FROM sqlite_master WHERE name='documents_dup'").fetchone()
    assert conn.execute("SELECT diff_notified FROM live_texts").fetchone()[0] == 1


# --- critère 3 : idempotence, base plus récente, étape en échec -----------------------------------------------------

def test_migrate_idempotente(base):
    from cop_corpus import db

    before = releve(base)
    changes = base.total_changes
    assert db.migrate(base) == (2, 2)
    assert base.total_changes == changes and releve(base) == before


def test_base_plus_recente_ni_ecriture_ni_exception(base, capsys):
    from cop_corpus import config, db

    base.execute("UPDATE meta SET value='9' WHERE key='schema_version'")
    base.commit()
    changes = base.total_changes
    assert db.migrate(base) == (9, 9)
    assert base.total_changes == changes
    db._initialized.discard(str(config.DB_PATH))
    other = db.connect(config.DB_PATH)                    # repli au démarrage : une ligne de journal, rien d'écrit
    assert other.total_changes == 0 and db.version(other) == 9
    assert "plus récente que le code" in capsys.readouterr().err
    other.close()


def test_repli_au_demarrage_signale(tmp_path, capsys):
    from cop_corpus import db

    conn = db.connect(tmp_path / "neuve.sqlite3")
    assert db.version(conn) == 2
    assert "migration au démarrage : version 0 → 2" in capsys.readouterr().err
    db.connect(tmp_path / "neuve.sqlite3")                 # déjà à jour : rien à signaler
    assert capsys.readouterr().err == ""


def _etape_en_echec(conn):
    conn.execute("CREATE TABLE etape_trois (a)")
    conn.execute("INSERT INTO meta(key, value) VALUES('trace_etape_trois', '1')")
    raise RuntimeError("panne au milieu de l'étape")


def test_etape_en_echec_version_et_schema_intacts(base, monkeypatch, capsys):
    from cop_corpus import cli, db

    before = releve(base)
    monkeypatch.setattr(db, "STEPS", (*db.STEPS, _etape_en_echec))
    with pytest.raises(RuntimeError):
        db.migrate(base)
    assert not base.in_transaction
    assert db.version(base) == 2 and releve(base) == before
    assert base.execute("SELECT 1 FROM meta WHERE key='trace_etape_trois'").fetchone() is None
    with pytest.raises(SystemExit) as exc:                 # `cop migrate` : code de sortie non nul
        cli.main(["migrate"])
    assert exc.value.code == 1
    assert "la base reste en version 2" in capsys.readouterr().err
    assert db.version(base) == 2 and releve(base) == before


def test_cop_migrate_et_check(base, monkeypatch, capsys):
    from cop_corpus import cli, db

    cli.main(["migrate", "--check"])
    assert capsys.readouterr().out.strip() == "à jour (2)"
    base.execute("UPDATE meta SET value='1' WHERE key='schema_version'")
    base.commit()
    with pytest.raises(SystemExit) as exc:
        cli.main(["migrate", "--check"])
    assert exc.value.code == 1 and "à migrer (1 → 2)" in capsys.readouterr().out
    assert db.version(base) == 1                           # --check n'écrit rien
    cli.main(["migrate"])
    assert capsys.readouterr().out.strip() == "migrée (1 → 2)"
    assert db.version(base) == 2


def test_migrate_refuse_une_transaction_ouverte(base):
    from cop_corpus import db

    base.execute("INSERT INTO meta(key, value) VALUES('x', '1')")
    assert base.in_transaction
    with pytest.raises(RuntimeError):
        db.migrate(base)
    base.rollback()


# --- critère 4 : ship.sh migre après la construction, avant la mise en service --------------------------------------

def test_ship_migre_entre_construction_et_mise_en_service():
    text = (ROOT / "scripts" / "ship.sh").read_text(encoding="utf-8")
    deploy = text[text.index('TARGET="$SERVICES"'):]
    build = deploy.index('remote "$COMPOSE build $TARGET"')
    migrate = deploy.index('remote "$COMPOSE run --rm --no-deps -T app cop migrate"')
    up = deploy.index('remote "$COMPOSE up -d --no-build $TARGET"')
    assert build < migrate < up
    assert "up -d --build" not in text                     # plus de mise en service qui reconstruit (et sauterait la migration)
    assert "|| fail" in deploy[migrate:up]                 # échec : arrêt avant de toucher aux conteneurs en service
    rollback = text[text.index('"--rollback" ]'):text.index('TARGET="$SERVICES"')]
    assert "migrate" not in rollback.replace("migration descendante", "")   # pas de migration descendante


# --- critère 6 : propriétaires des clés meta de migration -----------------------------------------------------------

def test_cles_de_migration_a_db():
    from cop_corpus import db

    for key in ("schema_version", "auth_backfill_v1", "migration_ace", "positions_par_section_v1"):
        assert db.META_OWNERS[key] == "db"


if __name__ == "__main__":   # régénérer la référence (nouvelle étape de migration, voulue)
    import tempfile

    sys.path.insert(0, str(ROOT / "src"))
    from cop_corpus import db

    with tempfile.TemporaryDirectory() as d:
        print(json.dumps(releve(db.connect(Path(d) / "cop.sqlite3")), indent=1, ensure_ascii=False, sort_keys=True))
