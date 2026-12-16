"""Panne durable de l'API d'IA (note docs/notes/2026-12-16-alerte-api-ia.md, #40) : la clé a expiré le 15/12/2026 et
personne n'a été prévenu pendant 37 h. Le worker note le premier refus, le chien de garde prévient les administrateurs,
même hors session."""

import importlib
import json
from datetime import datetime, timedelta, timezone

import httpx
import numpy as np
import openai
import pytest

from test_hors_session import hors  # noqa: F401  (fixture)
from test_parcours_question import admin_chat, env  # noqa: F401  (fixtures)

SECRET = "Incorrect API key provided: sk-proj-abcd"


def _err(cls, code, body=None):
    req = httpx.Request("POST", "https://api.openai.com/v1/embeddings")
    return cls(SECRET, response=httpx.Response(code, request=req), body=body)


EXPIREE = _err(openai.AuthenticationError, 401)
QUOTA = _err(openai.RateLimitError, 429, {"code": "insufficient_quota"})


@pytest.fixture()
def ia(env, admin_chat, monkeypatch):  # noqa: F811  (admin_chat recharge `monitor` : avant nos remplacements)
    """(embed, watchdog, api) : un passage public en attente ; api["exc"] = erreur à lever, None = succès."""
    from cop_corpus import config, embed, monitor, watchdog

    importlib.reload(embed)
    importlib.reload(watchdog)
    monkeypatch.setattr(config, "EMBED_PROVIDER", "openai")
    monkeypatch.setattr(config, "DIGEST_HOURS", [])
    monkeypatch.setattr(monitor, "_spawn", lambda fn, *a: fn(*a))
    monkeypatch.setattr(watchdog, "_cgroup_memory", lambda: None)
    monkeypatch.setattr(watchdog, "DISK_MIN_RATIO", 0)
    api = {"exc": None}

    def encode(texts):
        if api["exc"]:
            raise api["exc"]
        return np.ones((len(texts), config.EMBED_DIM), dtype=np.float32)

    monkeypatch.setattr(embed, "encode", encode)
    doc = env.execute("INSERT INTO documents(sha256, raw_path, status, title, access, fetched_at) "
                      "VALUES('ia','r','indexed','T','public','2026-12-15')").lastrowid
    env.execute("INSERT INTO passages(doc_id, seq, text) VALUES(?,0,'climate finance')", (doc,))
    env.commit()
    return embed, watchdog, api


def _refus(conn):
    from cop_corpus import db

    return json.loads(db.meta_get(conn, "embed_refus") or "null")


def _echoue(embed, conn, exc):
    with pytest.raises(type(exc)):
        embed.embed_pending(conn)


def _depuis(conn, minutes):
    from cop_corpus import db

    t = datetime.now(timezone.utc) - timedelta(minutes=minutes)
    db.meta_set(conn, "embed_refus", json.dumps({"since": t.strftime("%Y-%m-%dT%H:%M:%SZ"),
                                                 "error": "AuthenticationError 401"}))


@pytest.mark.parametrize("exc,attendu", [(EXPIREE, "AuthenticationError 401"), (QUOTA, "RateLimitError 429")])
def test_premier_refus_note_sans_texte_de_l_api(env, ia, monkeypatch, exc, attendu):  # noqa: F811
    from cop_corpus import db

    embed, _, api = ia
    api["exc"] = exc
    monkeypatch.setattr(db, "now", lambda: "2026-12-15T09:20:00Z")
    _echoue(embed, env, exc)
    monkeypatch.setattr(db, "now", lambda: "2026-12-15T09:21:00Z")
    _echoue(embed, env, exc)
    assert _refus(env) == {"since": "2026-12-15T09:20:00Z", "error": attendu}   # premier refus, type et code seulement
    assert not db.meta_get(env, "embed_lock")                                   # verrou rendu


@pytest.mark.parametrize("exc", [_err(openai.InternalServerError, 500), _err(openai.RateLimitError, 429),
                                 RuntimeError("réseau")])
def test_erreur_passagere_ne_change_pas_l_etat(env, ia, exc):  # noqa: F811
    embed, _, api = ia
    api["exc"] = exc
    _echoue(embed, env, exc)
    assert _refus(env) is None
    _depuis(env, 60)
    avant = _refus(env)
    _echoue(embed, env, exc)
    assert _refus(env) == avant


def test_succes_efface_et_rien_a_faire_conserve(env, ia):  # noqa: F811
    embed, _, _ = ia
    _depuis(env, 60)
    assert embed.embed_pending(env) == 1
    assert _refus(env) is None
    _depuis(env, 60)
    assert embed.embed_pending(env) == 0     # plus de passage en attente : l'API n'a pas été appelée
    assert _refus(env) is not None


def test_alerte_hors_session_une_par_jour_puis_retabli(env, ia, admin_chat, hors):  # noqa: F811
    embed, watchdog, _ = ia
    _depuis(env, 20)
    assert watchdog.check(env, "worker") == [] and admin_chat == []
    _depuis(env, 40)
    assert [(i["key"], i["level"]) for i in watchdog.check(env, "worker")] == [("ia", "degrade")]
    assert len(admin_chat) == 1 and "API d'IA" in admin_chat[0][1].replace("&#x27;", "'")
    assert "AuthenticationError 401" in admin_chat[0][1]
    now = datetime.now(timezone.utc)
    watchdog.check(env, "worker", now=now + timedelta(hours=23))
    assert len(admin_chat) == 1
    watchdog.check(env, "worker", now=now + timedelta(hours=25))
    assert len(admin_chat) == 2
    assert embed.embed_pending(env) == 1
    watchdog.check(env, "worker")
    assert len(admin_chat) == 3 and "Rétabli" in admin_chat[2][1]
    watchdog.check(env, "worker")
    assert len(admin_chat) == 3


def test_sonde_reste_verte_et_cite_le_probleme(env, ia):  # noqa: F811
    _, watchdog, _ = ia
    _depuis(env, 40)
    st = watchdog.status(env)
    assert st["ok"] is True and st["bloquant"] == [] and "ia" in st["degrade"]
