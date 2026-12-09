"""Nouveautés (`added_since`) : la borne sur les ids de passages ne change pas les résultats (#32)."""

from test_core import env  # noqa: F401  (fixture)

TEXTE = "Global goal on adaptation indicators and the UAE framework for climate resilience. "
VIEUX = "2026-01-01T00:00:00Z"
DEPUIS = "2026-06-01T00:00:00Z"


def _docs(conn, since):
    from cop_corpus import search

    hits = search.search(conn, "adaptation indicators", {"added_since": since}, None, limit=10, per_doc=1,
                         semantic=False)
    return {h["doc_id"] for h in hits}


def test_borne_garde_les_documents_recents(env):  # noqa: F811
    from cop_corpus import ingest

    conn = env
    ids = [ingest.ingest_bytes(conn, (TEXTE * 8 + f" doc {i}").encode(), url=f"https://x/{i}.txt",
                               filename=f"{i}.txt")[0] for i in range(3)]
    a, b, c = ids
    # a : plus petits ids de passages mais récupéré récemment ; b : ancien, entre les deux ; c : récent.
    conn.execute("UPDATE documents SET fetched_at=? WHERE id=?", (VIEUX, b))
    conn.commit()
    assert _docs(conn, DEPUIS) == {a, c}
    # Seul c récent : a et b, sous la borne, restent exclus.
    conn.execute("UPDATE documents SET fetched_at=? WHERE id=?", (VIEUX, a))
    conn.commit()
    assert _docs(conn, DEPUIS) == {c}
    # Aucun document récent : borne NULL, aucun résultat (comme le filtre seul).
    assert _docs(conn, "2099-01-01T00:00:00Z") == set()
    # Sans added_since : pas de borne, les trois.
    from cop_corpus import search

    assert {h["doc_id"] for h in search.search(conn, "adaptation indicators", {}, None, limit=10, per_doc=1,
                                                semantic=False)} == {a, b, c}
