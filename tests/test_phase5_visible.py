"""Phase 5 (note docs/notes/2026-11-29-phase5-hors-session-visible.md) : hors session, le site dit que la COP31 est
terminée (programme, pavillons) et que les alertes Telegram sont suspendues. En session : rendu inchangé."""

import importlib

import pytest

from test_hors_session import hors  # noqa: F401  (fixture)
from test_parcours_question import env  # noqa: F401  (fixture)

from cop_corpus import i18n

FIN = {"fr": i18n.COP_FINIE[0], "en": i18n.COP_FINIE[1]}
PAUSE = {"fr": i18n.TG_PAUSE[0], "en": i18n.TG_PAUSE[1]}
# html.escape des guillemets français : aucun ; l'apostrophe n'apparaît pas dans les textes
PAGES_TG = ["/", "/about", "/how-it-works", "/for/delegations", "/for/press", "/for/activists", "/topics", "/account"]


@pytest.fixture()
def site(env):  # noqa: F811
    from starlette.applications import Starlette
    from starlette.testclient import TestClient

    from cop_corpus import auth, web, web_live

    importlib.reload(web)
    importlib.reload(web_live)
    app = Starlette(routes=[*web.routes, *web_live.routes])
    uid, _ = auth.create_user(env, "m@test.org", "M")
    auth.set_password(env, uid, "mot-de-passe-membre")
    anon = TestClient(app, base_url="https://testserver")
    member = TestClient(app, base_url="https://testserver")
    member.post("/connexion", data={"email": "m@test.org", "password": "mot-de-passe-membre"})
    return anon, member


def _page(client, path, lang):
    r = client.get(path, params={"lang": lang})
    assert r.status_code == 200, path
    return r.text


def test_textes_definis_une_fois():
    assert FIN["en"].startswith("COP31 (Antalya, 9–20 November 2026) has ended")
    assert PAUSE["fr"].startswith("Les alertes Telegram sont suspendues")


@pytest.mark.parametrize("lang", ["fr", "en"])
def test_en_session_rendu_inchange(site, lang):
    """Critère 1 : SESSION vrai (défaut des tests), aucune mention ajoutée sur aucun gabarit touché."""
    anon, member = site
    assert FIN[lang] not in _page(anon, "/plan", lang)
    for path in PAGES_TG:
        client = member if path in ("/topics", "/account") else anon
        assert PAUSE[lang] not in _page(client, path, lang), path


@pytest.mark.parametrize("lang", ["fr", "en"])
def test_hors_session_plan_et_alertes(site, hors, lang):  # noqa: F811
    """Critères 2 et 3 : bandeau sur /plan, mention sur chaque page qui propose ou promet Telegram."""
    anon, member = site
    assert FIN[lang] in _page(anon, "/plan", lang)
    for path in PAGES_TG:
        client = member if path in ("/topics", "/account") else anon
        assert PAUSE[lang] in _page(client, path, lang), path
    # formulaire de liaison et réglages conservés
    assert "id=\"telegram\"" in _page(member, "/topics", lang)


def test_accueil_connecte_etape_telegram(site, hors):  # noqa: F811
    _, member = site
    for lang in ("fr", "en"):
        assert PAUSE[lang] in _page(member, "/", lang)


def test_aide_du_bot(hors):  # noqa: F811
    from cop_corpus import telegram

    assert i18n.TG_PAUSE[1] in telegram.help_for({"lang": "en"})
    assert i18n.TG_PAUSE[0] in telegram.help_for({"lang": "fr"})


def test_aide_du_bot_en_session(monkeypatch):
    from cop_corpus import config, telegram

    assert config.SESSION
    assert "suspendues" not in telegram.help_for({"lang": "fr"}) and "paused" not in telegram.help_for({"lang": "en"})


def test_outils_mcp_note_hors_session(env, hors):  # noqa: F811
    from cop_corpus import mcp_server

    for out in (mcp_server.programme(), mcp_server.pavillons(sujet="forests"), mcp_server.pavillons(couverture=True)):
        assert i18n.COP_FINIE[1] in out["note"]
    assert "programme" in mcp_server.programme(jour="2026-11-14")["note"].lower()


def test_outils_mcp_sans_note_en_session(env):  # noqa: F811
    from cop_corpus import mcp_server

    assert i18n.COP_FINIE[1] not in str(mcp_server.programme().get("note", ""))
    assert "note" not in mcp_server.pavillons(sujet="forests")
