"""Rapport de santé en lecture seule (`cop health`), lu par la surveillance à distance (scripts/opencop-health.sh,
note 2026-11-29-phase4-acces-sante).

Règles : la base est ouverte en lecture seule (`mode=ro`, `query_only`), jamais par `db.connect` (qui pourrait
migrer) ; aucun checkpoint. Le rapport ne contient que des comptes, des âges et des clés d'erreur (lieu et type, jamais le texte
du message) : jamais de titre ni d'extrait de document, de question d'utilisateur, d'adresse e-mail, d'IP ni de
secret (filtre défensif sur toutes les chaînes). Ne lève jamais : une partie illisible donne un champ `erreur`."""

from __future__ import annotations

import json
import re
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from . import config

CLE_MAX = 120        # clé d'erreur (lieu|type) tronquée
ERREURS_MAX = 30     # clés d'erreur au plus dans le rapport

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_IPV4 = re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}\b")
_IPV6 = re.compile(r"(?<![\w:])(?:[0-9A-Fa-f]{0,4}:){2,7}[0-9A-Fa-f]{0,4}(?![\w:])")
_JETON = re.compile(r"[A-Za-z0-9_\-]{32,}|\b\d{6,12}:[A-Za-z0-9_\-]{20,}")


def _ipv6(m: re.Match) -> str:
    s = m.group(0)
    # Une heure (10:00:00) a deux deux-points et aucun « :: » : on la garde.
    return "[ip]" if "::" in s or s.count(":") >= 5 else s


def scrub(text: str) -> str:
    """Retire adresses e-mail, IP et chaînes à allure de jeton."""
    text = _EMAIL.sub("[e-mail]", text)
    text = _IPV4.sub("[ip]", text)
    text = _IPV6.sub(_ipv6, text)
    return _JETON.sub("[jeton]", text)


def _clean(obj: Any) -> Any:
    if isinstance(obj, str):
        return scrub(obj)
    if isinstance(obj, dict):
        return {scrub(str(k)): _clean(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_clean(v) for v in obj]
    return obj


def _fmt(t: datetime) -> str:
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse(s: str | None) -> datetime | None:
    try:
        return datetime.strptime((s or "")[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _age_min(s: str | None, now: datetime) -> int | None:
    t = _parse(s)
    return None if t is None else int((now - t).total_seconds() // 60)


def connect_ro(path: Path) -> sqlite3.Connection:
    """Connexion en lecture seule ; ne crée pas la base si elle manque (erreur)."""
    conn = sqlite3.connect(f"{Path(path).resolve().as_uri()}?mode=ro", uri=True, timeout=10,
                           check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA query_only=1")
    return conn


def _meta(conn, key: str) -> str | None:
    row = conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return row[0] if row else None


def _watchdog(conn, now: datetime) -> list[dict[str, Any]]:
    from . import watchdog

    return [{"cle": i["key"], "niveau": i["level"], "message": i["message"][:300]}
            for i in watchdog.issues(conn, "app", now, checkpoint=False)]


def _battements(conn, now: datetime) -> list[dict[str, Any]]:
    attendus: dict[str, tuple[str, int]] = {}
    for k, v in conn.execute("SELECT key, value FROM meta WHERE key LIKE 'hb_expect:%'").fetchall():
        try:
            for nom, minutes in (json.loads(v or "{}") or {}).items():
                attendus[nom] = (k.split(":", 1)[1], int(minutes))
        except (ValueError, TypeError, AttributeError):
            continue
    out = []
    vus = set()
    for k, v in conn.execute("SELECT key, value FROM meta WHERE key LIKE 'hb:%' ORDER BY key").fetchall():
        nom = k.split(":", 1)[1]
        vus.add(nom)
        proc, mx = attendus.get(nom, (None, None))
        age = _age_min(v, now)
        out.append({"nom": nom, "processus": proc, "age_min": age, "max_min": mx,
                    "en_retard": bool(mx is not None and (age is None or age > mx))})
    for nom, (proc, mx) in sorted(attendus.items()):
        if nom not in vus:
            out.append({"nom": nom, "processus": proc, "age_min": None, "max_min": mx, "en_retard": True})
    return out


def _schema(conn) -> dict[str, Any]:
    from . import db

    v = _meta(conn, "schema_version")
    base, code = (int(v) if v else 0), len(db.STEPS)
    return {"base": base, "code": code, "a_jour": base == code}


def _wal(path: Path) -> dict[str, Any]:
    wal = Path(f"{path}-wal")
    return {"octets": wal.stat().st_size if wal.exists() else 0}


def _documents(conn) -> dict[str, int]:
    return {str(s): n for s, n in conn.execute(
        "SELECT COALESCE(status, '?'), COUNT(*) FROM documents GROUP BY 1 ORDER BY 1").fetchall()}


def _erreurs(conn, now: datetime) -> list[dict[str, Any]]:
    """Erreurs vues sur 24 h, SANS leur texte (lisible par l'accès SSH habituel) : la clé `error_events` est
    « lieu|type|début du message » (monitor._key), on n'en garde que le lieu et le type ; `empreinte` distingue deux
    clés de même lieu et type et permet de retrouver la ligne. `nombre` : compteur cumulé de la clé (error_events
    garde une ligne par clé, pas un historique)."""
    import hashlib

    since = _fmt(now - timedelta(hours=24))
    rows = conn.execute("SELECT key, place, kind, count, last_at FROM error_events WHERE last_at>=? "
                        "ORDER BY last_at DESC LIMIT ?", (since, ERREURS_MAX)).fetchall()
    out = []
    for r in rows:
        key = r["key"] or ""
        lieu, kind = (r["place"] or key.split("|")[0]), (r["kind"] or "")
        out.append({"cle": f"{lieu}|{kind}"[:CLE_MAX], "type": kind[:CLE_MAX] or None,
                    "empreinte": hashlib.sha256(key.encode()).hexdigest()[:12],
                    "nombre": r["count"], "derniere": r["last_at"]})
    return out


def _frises(conn, now: datetime) -> dict[str, Any]:
    n, oldest = conn.execute("SELECT COUNT(*), MIN(computed_at) FROM dossier_frises").fetchone()
    return {"nombre": n, "plus_ancienne": oldest, "age_max_min": _age_min(oldest, now)}


def _notifications(conn, now: datetime) -> int:
    since = _fmt(now - timedelta(hours=24))
    return conn.execute("SELECT COUNT(*) FROM notifications WHERE created_at>=?", (since,)).fetchone()[0]


def report(path: Path | None = None, now: datetime | None = None) -> dict[str, Any]:
    """Rapport de santé. Ne lève jamais ; ne contient que des données sans caractère personnel ni confidentiel."""
    now = now or datetime.now(timezone.utc)
    out: dict[str, Any] = {"genere_a": _fmt(now)}
    try:
        path = Path(path or config.DB_PATH)
        conn = connect_ro(path)
    except Exception as exc:  # noqa: BLE001
        out["erreur"] = f"base illisible : {type(exc).__name__}: {exc}"[:300]
        return _clean(out)
    parts: list[tuple[str, Callable[[], Any]]] = [
        ("schema", lambda: _schema(conn)),
        ("wal", lambda: _wal(path)),
        ("chien_de_garde", lambda: _watchdog(conn, now)),
        ("battements", lambda: _battements(conn, now)),
        ("documents", lambda: _documents(conn)),
        ("erreurs_24h", lambda: _erreurs(conn, now)),
        ("frises", lambda: _frises(conn, now)),
        ("notifications_24h", lambda: _notifications(conn, now)),
    ]
    try:
        for name, fn in parts:
            try:
                out[name] = fn()
            except Exception as exc:  # noqa: BLE001  (table absente…) : une partie en erreur, pas le rapport
                out[name] = {"erreur": f"{type(exc).__name__}: {exc}"[:300]}
    finally:
        try:
            conn.close()
        except Exception:  # noqa: BLE001
            pass
    return _clean(out)
