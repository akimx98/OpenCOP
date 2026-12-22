# 2026-12-22 — Disque du VPS : journal du proxy commun et cache de construction

*Taille : M (déploiement, VPS partagé) · Statut : livré (22/12)*
*Fichiers concernés : `scripts/ship.sh`, `deploy/edge/sites/cop31.caddy.template`, `tests/test_disque.py`*

## Problème

Disque du VPS à 94 % (chien de garde `disk` depuis le 21/12 16:43 UTC), de nouveau, deux jours après une purge
manuelle du cache de construction (#41). Disque plein = base SQLite en échec d'écriture pour tous les services.

## Faits mesurés (22/12, vers 10:15 UTC, lecture seule)

| Fait | Valeur | Comment mesuré |
|---|---|---|
| Espace libre | 2,6 Go sur 40 (94 %) | `df` |
| Cache de construction Docker | 1,49 Go, dont 0,72 Go propres au cache | `docker builder du` |
| **Journal de `mcp-edge-caddy-1`** | **4,77 Go**, un seul fichier, aucune rotation | `docker inspect` (LogConfig vide), `stat` |
| Croissance de ce journal | 2,38 → 4,77 Go du 17/12 11:26 au 22/12 10:12 : ≈ 0,49 Go/jour, pic du 20/12 compris (≈ 0,7 Go en 1 h 30) ; ≈ 0,24 Go sur les dernières 24 h | dates lues à 41 positions du fichier |
| Part d'opencop.org | 88 à 99 % des octets de quatre tranches de 15 Mo ; presque tout `/doc` et `/lang`, surtout des robots | lignes d'accès, par hôte |
| Taille d'une ligne d'opencop.org | 1 410 caractères : en-têtes de réponse 333, User-Agent 168, `tls` 121, `Accept` 107, `Sec-*` ≈ 150 | 1 500 lignes récentes |
| Autres journaux | cop31 : rotation 3 × 10 Mo ; voisins sans rotation mais < 20 Mo | `docker inspect` |

L'issue #41 attribuait le remplissage au cache de construction : faux pour l'essentiel. Sa purge rend au plus 0,7 Go.

## Modes de panne

| Composant | Panne possible | Aujourd'hui | Après |
|---|---|---|---|
| Purge du cache | échec de la commande | — | avertissement ; le déploiement reste réussi |
| Purge du cache | image du retour arrière supprimée | — | impossible : `builder prune` ne touche pas aux images |
| Route Caddy | syntaxe fausse : tout l'edge garde l'ancienne configuration | validée avant écriture | inchangé (`install-edge-site.sh`) |
| Route Caddy | un secret réapparaît dans le journal | filtres existants | filtres gardés ; les en-têtes de réponse disparaissent en entier |

## Critères d'acceptation

1. `ship.sh` lance, seulement après les contrôles de production et les voisins vérifiés, exactement
   `docker builder prune -f --filter until=168h` ; ni `system prune`, ni `--volumes`, ni suppression d'image.
2. L'espace libre est écrit avant et après ; un échec de la purge ne fait pas échouer le déploiement.
3. Une ligne d'accès d'opencop.org garde date, hôte, méthode, chemin masqué, statut, durée, taille, User-Agent
   (champ `user_agent`) et IP tronquée ; elle ne contient **aucun** en-tête de requête ni de réponse. Taille moyenne au moins divisée par 2 en production.
4. Les trois noms de domaine répondent, les voisins tournent, le conteneur Caddy n'est pas redémarré.

Le critère de clôture de #41 (disque < 85 %) n'est pas atteignable par ce changement seul : voir « Reste ».

## Conception

- Purge dans `ship.sh` (décidée dans #41).
- Journal : filtrer les champs dans **notre** route, rechargée à chaud. Rien n'est effacé, retour arrière par
  réinstallation de la version précédente. Écartés : ne plus journaliser les robots (le suivi #16 et #32 s'en sert) ;
  bloquer des robots (visible, autre sujet).

**Reste (hors périmètre)** : borner et vider le journal existant. Il faut recréer le proxy commun (dépôt `mcp-edge`,
rotation `max-size`/`max-file`), ce qui efface 4,8 Go d'historique d'accès de tous les services, dont celui d'Alix, et
coupe tous les sites quelques secondes. Effacement de données partagées : accord d'Akim d'abord.

## Déploiement

1. `scripts/ship.sh` ; 2. `sudo -E bash scripts/install-edge-site.sh` sur le VPS (`DOMAIN` lu dans `deploy/edge/.env`,
   trois noms). Vérifier : `curl` des trois noms, date de démarrage de `mcp-edge-caddy-1` inchangée, taille des lignes,
   `df`. Retour arrière de la route : `git checkout` de l'ancien gabarit, même script.

## Revue

Tour 1 : non déployable. Accepté : la liste de retraits laissait `Mcp-Session-Id`, `X-Real-Ip`, etc. → liste fermée
(aucun en-tête, `log_append` pour le User-Agent) ; Referer retiré (peut porter un lien secret) ; critère 5 sorti des
critères. Accepté en suite : le journal d'**erreurs** de Caddy échappe au filtre de la route (chemin, IP et en-têtes en
clair sur un 502) ; correctif dans le `Caddyfile` commun (`mcp-edge`).

Tour 2 : déployable. Suivis : lire des lignes réelles après l'installation ; format changé (`user_agent` à la racine)
signalé dans #16 et #32.

## Suites

#41 : rotation et vidage du journal, faits le 22/12 avec l'accord d'Akim (dépôt `mcp-edge`). #42 : journal d'erreurs du proxy non filtré, et chaîne de
requête (`?q=`) à masquer dans les deux journaux.
