"""Dépôt par l'outil MCP `deposer_url` : date et titre lus dans le contenu (fonctions pures, sans base).

Le worker s'en sert pour corriger le document à l'indexation (ingest._index_document), le site pour le rapport
renvoyé à l'utilisateur (mcp_server.verify_deposit) : même fonction, même texte, donc même date (note
docs/notes/2026-12-14-depot-verifie-par-le-worker.md)."""
from __future__ import annotations

import re
from typing import Iterable

from . import extract

SOURCE = "depot-mcp"

DATE_IN_TEXT = re.compile(
    r"\b\d{1,2}(?:er|st|nd|rd|th)?\s+[A-Za-zéûè]{3,9}\.?,?\s+20\d\d\b|\b[A-Z][a-z]{2,8}\.?\s+\d{1,2},\s+20\d\d\b|"
    r"\b20\d\d-\d{2}-\d{2}\b")


def pages_from_chunks(rows: Iterable[tuple[int | None, str | None]]) -> list[extract.Page]:
    """Texte relu par page, à partir des passages (page, texte) dans l'ordre de découpe."""
    pages: dict[int, list[str]] = {}
    for page, text in rows:
        pages.setdefault(page or 1, []).append(text or "")
    return [extract.Page(p, "\n".join(t)) for p, t in sorted(pages.items())]


def date_read(pages: list[extract.Page]) -> str | None:
    """Date de publication lue dans l'en-tête du document (ISO)."""
    return extract.detect_date(pages)


def typed_date(titre: str | None) -> str | None:
    """Date en toutes lettres portée par le titre saisi (ISO)."""
    return extract.parse_date(titre) if titre else None


def fix_title(titre: str | None, date: str | None) -> str | None:
    """Titre saisi dont la date, contredite par celle lue dans le document, est remplacée ; sinon inchangé."""
    typed = typed_date(titre)
    if not titre or not date or not typed or typed == date:
        return titre
    return " ".join(DATE_IN_TEXT.sub(date, titre).split())[:250]
