# 2026-12-08 — Courrier : adresses IP des clients SMTP en clair dans les journaux

*Taille : M (confidentialité, petite) · Statut : livré (08/12)*
*Fichiers concernés : `logs.py` (`PeerFilter`, `mask_smtp_peers`), `mailin.py` (`serve`), `tests/test_usage.py`*

## Problème

Règle intangible : pas d'adresse IP en clair dans les journaux. Le serveur SMTP (conteneur `cop31-mail-1`,
aiosmtpd) écrit l'adresse de chaque client qui envoie une commande inconnue ou dont la session échoue
(`('203.0.113.57', 4242) unrecognised: GET`, `… SMTP session exception`). Ce sont surtout des robots qui sondent le
port 25, mais la règle ne distingue pas. Constaté par la surveillance du 08/12.

## Faits mesurés

| Fait | Valeur | Comment mesuré |
|---|---|---|
| lignes du journal du conteneur mail contenant une IPv4, 24 h | 147 | `docker logs --since 24h cop31-mail-1 \| grep -acE '[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+'`, 08/12 |
| logger d'aiosmtpd | `mail.log` (`smtp.py`), `mail.debug` (handlers, proxy) | source d'aiosmtpd dans le conteneur |
| forme des appels | `log.warning("%r unrecognised: %s", self.session.peer, …)` ; `session.peer` = `(ip, port)` (IPv6 : 4 éléments) | idem, lignes 523–1391 |
| rotation des journaux Docker | json-file, 3 × 10 Mo | `docker inspect … LogConfig` |

## Modes de panne

| Composant | Panne possible | Après le changement |
|---|---|---|
| filtre | exception dans le filtre → message perdu | le filtre ne touche que les couples dont le 1er élément est une chaîne ; `mask_ip` ne lève pas (renvoie « - ») |
| aiosmtpd change de nom de logger | IP de nouveau en clair | test : `smtp.log.name == "mail.log"` |

## Critères d'acceptation

1. Un message d'aiosmtpd portant `session.peer` s'écrit avec l'adresse tronquée (/24 IPv4, /48 IPv6), sans le port
   ni l'adresse complète, y compris pour `log.exception` (testé).
2. Les messages sans couple d'adresse sont inchangés ; le filtre n'est posé qu'une fois (testé).
3. En prod, après déploiement : aucune IPv4 complète nouvelle dans `docker logs cop31-mail-1` (les lignes `[mail]`
   de démarrage exceptées) ; le courrier entrant est toujours accepté (`/healthz/deep` sain).

## Conception

Filtre `logging.Filter` sur les loggers d'aiosmtpd, posé dans `mailin.serve` avant le démarrage : même troncature
que le journal d'accès du site (`logs.mask_ip`). Le pair tronqué est une sous-classe de `str` dont `repr` n'a pas
de guillemets (aiosmtpd formate avec `%r`).

Hors périmètre : l'en-tête `X-Cop-Peer` des messages déposés dans `data/mail/spool` (fichiers traités puis
supprimés par le worker, pas des journaux) ; les anciennes lignes du journal Docker, qui disparaissent avec la
rotation (pas de suppression à la main).

## Déploiement

`scripts/ship.sh` (reconstruit le conteneur mail). Vérifier le critère 3 à la surveillance suivante.

## Revue

Agent `reviewer`, tour 1 : déployable ; constats mineurs (index des notes, piège à promouvoir) traités dans le même commit.
