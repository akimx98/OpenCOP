"""Une erreur définitive de l'API d'embeddings (clé expirée, 401) n'est pas réessayée : sinon chaque recherche attend
15 s avant de se replier sur le lexical (constaté le 15/12/2026)."""

import httpx
import openai
import pytest

from cop_corpus import embed


def _err(cls, code):
    resp = httpx.Response(code, request=httpx.Request("POST", "https://api.openai.com/v1/embeddings"))
    return cls("refus", response=resp, body=None)


class _Faux:
    def __init__(self, exc):
        self.exc, self.appels = exc, 0
        self.embeddings = self

    def create(self, **_):
        self.appels += 1
        raise self.exc


@pytest.fixture
def faux(monkeypatch):
    attentes = []
    monkeypatch.setattr(embed.time, "sleep", attentes.append)

    def poser(exc):
        client = _Faux(exc)
        monkeypatch.setattr(embed, "_client", lambda: client)
        return client, attentes
    return poser


@pytest.mark.parametrize("cls,code", [(openai.AuthenticationError, 401), (openai.PermissionDeniedError, 403),
                                      (openai.BadRequestError, 400)])
def test_erreur_definitive_sans_reessai(faux, cls, code):
    client, attentes = faux(_err(cls, code))
    with pytest.raises(cls):
        embed.encode(["x"])
    assert client.appels == 1 and attentes == []


def test_quota_epuise_sans_reessai(faux):
    """429 lui aussi, mais attendre n'y change rien (contrairement au 429 de débit)."""
    exc = openai.RateLimitError("refus", response=_err(openai.RateLimitError, 429).response,
                                body={"code": "insufficient_quota"})
    client, attentes = faux(exc)
    with pytest.raises(openai.RateLimitError):
        embed.encode(["x"])
    assert client.appels == 1 and attentes == []


@pytest.mark.parametrize("exc", [_err(openai.RateLimitError, 429), _err(openai.InternalServerError, 500),
                                 RuntimeError("réseau")])
def test_erreur_passagere_reessayee(faux, exc):
    client, attentes = faux(exc)
    with pytest.raises(type(exc)):
        embed.encode(["x"])
    assert client.appels == 5 and attentes == [1, 2, 4, 8]
