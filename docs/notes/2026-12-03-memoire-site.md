# 2026-12-03 — Mémoire du site : recherche sémantique sans allocation par recherche ; mesure du chien de garde

*Taille : M (mémoire du site, alertes) · Statut : livré (voir commit) · Issues : #34, #35*
*Fichiers concernés : `embed.py` (`search`, `_block_scores`, `_bufs`), `watchdog.py` (`_cgroup_memory`),
`tests/test_lenteur.py`, `tests/test_watchdog.py`*

## Problème

#34 : la mémoire du site monte jusqu'au plafond (700 Mo) : 558 Mo d'anon + 124 Mo de swap après 45 h (02/12) ;
redémarré le 03/12 à 10:09 UTC (323 Mo), de nouveau **477 Mo à 15 h** (5 h plus tard). Au plafond : swap, lenteurs,
puis arrêt brutal possible.
#35 : le chien de garde compte le cache de fichiers actif comme pression mémoire : fausses alertes `mem:worker`
(« 94 % ») alors que le worker n'a que 129 Mo d'anon ; et il ne compte pas le swap, vrai signe de pression (#34).

## Faits mesurés (03/12, VPS, lecture seule ou conteneurs jetables `docker compose run --rm --no-deps`)

| Fait | Valeur | Comment mesuré |
|---|---|---|
| Trafic du site 10:09–15:15 UTC | 14 482 requêtes, dont 13 499 pages `/doc` (robots ElevenLabs, DataForSEO, Meta) et 72 requêtes MCP (Claude-User) | journaux Caddy |
| Répartition de l'anon du site (477 Mo) | tas principal 35 Mo ; 6 arènes de fil 44 Mo ; autres régions anonymes 395 Mo, dont 32 × 8 Mo de vecteurs | `/proc/1/smaps` |
| Rejeu des 13 399 pages `/doc` (12 fils, copie de la base) | anon **stable 145–147 Mo** du début à la fin | conteneur jetable, `TestClient` |
| 3 × 180 recherches sémantiques sur 12 fils, code actuel | vecteurs 261 → **466, 474, 482 Mo** ; `malloc_trim(0)` : 459 Mo (rend 23 Mo seulement) | conteneur jetable, base en lecture seule, requêtes aléatoires (aucun appel réseau) |
| Même essai, correctif monté | 261 → **303, 303, 303 Mo** ; après `malloc_trim` 280 | idem, `embed.py` corrigé monté par-dessus |

Cause : `embed.search` convertissait chaque bloc de vecteurs en float32 par une allocation de 16 Mo, puis allouait
des tableaux à la taille du corpus (scores, identifiants, `argpartition`). Sur 12 fils, glibc garde ces pics dans
l'arène de chaque fil ; `malloc_trim` ne les rend presque pas. Les pages `/doc` (robots) ne sont pas en cause.

## Modes de panne

| Composant | Panne possible | Aujourd'hui | Après le changement |
|---|---|---|---|
| Recherche sémantique (MCP, /ask, pages) | site au plafond en quelques heures à jours, swap, arrêt | redémarrages manuels (#34) | 2 tampons de 16 Mo gardés à vie ; plus rien à la taille du corpus par recherche |
| Tampon partagé entre fils | deux recherches écrivent le même tampon | — | un tampon pris sous le sémaphore et retiré de la liste pendant l'usage ; rendu dans `finally` |
| Dimension des vecteurs changée | tampon de mauvaise forme | — | forme vérifiée, tampon réalloué |
| Ordre des résultats | top-k différent | — | top-k global = top-k de l'union des top-k par bloc (test contre le calcul de référence) |
| Chien de garde, cgroup v2 | fausse alerte (cache) ou alerte manquée (swap) | #35, #34 | anon + swap contre `memory.max` |
| Chien de garde, cgroup v1 ou fichiers absents | exception | — | repli inchangé (v1) ; None sinon ; jamais d'exception |

## Critères d'acceptation

1. `embed.search` n'alloue par recherche aucun tableau à la taille d'un bloc float32 ni du corpus : conversion dans
   un tampon réutilisé (au plus `SEARCH_CONCURRENCY`), k meilleurs gardés par bloc (tests : tampon réutilisé, nombre
   de tampons borné).
2. Résultats identiques au calcul de référence (`mat.astype(float32) @ q`, tri) sur plusieurs blocs (test existant).
3. Au plus `SEARCH_CONCURRENCY` produits simultanés (test existant, adapté).
4. `watchdog._cgroup_memory` en cgroup v2 = anon + `memory.swap.current`, contre `memory.max` ; cache de fichiers
   non compté ; sans limite → None ; sans fichier de swap → anon seul ; jamais d'exception (tests).
5. Suite complète verte.
6. **En production** : anon + swap du site **< 450 Mo 24 h après** le déploiement et < 500 Mo à 72 h ; plus d'alerte
   `mem:worker` tant que l'anon du worker reste sous 550 Mo.

## Conception

- Rejeté : `malloc_trim` périodique dans le site (recette du worker) : mesuré, il ne rend que 23 Mo sur 205.
- Rejeté : redémarrage programmé du site : coupure visible et ne traite pas la cause.
- Choisi : tampon float32 réutilisé + top-k par bloc ; mesuré stable.
Hors périmètre : #32 (lenteur des pages dossier), sonde externe (#36).

## Déploiement

`scripts/ship.sh` (redémarre le site : mémoire repart de ≈ 300 Mo). Vérifier ensuite : `/healthz/deep`, une recherche
sémantique en production, anon + swap du site à +24 h et +72 h (surveillance quotidienne), `watchdog.issues`.
Retour arrière : `scripts/ship.sh --rollback`.

## Revue

Tour 1 (`reviewer`, Sonnet) : déployable, aucun bloquant ; critères 1 à 5 conformes. Non bloquants appliqués :
`int(memory.max)` dans le `try` (jamais d'exception), test cgroup v1, limite de la mesure (noyau, shmem non comptés)
écrite dans la docstring, pièges promus dans PITFALLS (Mémoire).
