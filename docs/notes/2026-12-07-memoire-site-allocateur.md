# 2026-12-07 — Mémoire du site : allocateur réglé, mémoire libre rendue ; swap relu compté une fois

*Taille : M (mémoire du site, fil durable, alertes) · Statut : livré (07/12) ; vérif. 24 h / 72 h · Issue : #34 (suite de la note
[2026-12-03-memoire-site](2026-12-03-memoire-site.md))*
*Fichiers concernés : `memoire.py` (`regler_site`, `rendre_periodiquement`), `server.py` (`run`), `watchdog.py`
(`_cgroup_memory`), `tests/test_memoire.py`, `tests/test_watchdog.py`, `tests/test_un_ecrivain.py` (`FILS_SITE`)*

## Problème

Le correctif du 03/12 (tampons de la recherche sémantique) n'a pas suffi : critère 6 de la note du 03/12 **échoué**.
Site à 434 Mo d'anon à 18,5 h, **645 Mo à 90 h** (07/12 09:44 UTC ; critère : < 500 Mo à 72 h) pour un plafond de
700 Mo (734 003 200 octets). Au plafond : swap, lenteurs, arrêt brutal possible. Le trafic du site est à 93 % fait de
robots qui lisent les pages `/doc` (≈ 2 400 pages par heure).

## Faits mesurés (07/12, VPS ; conteneurs jetables `docker run --rm --network none`, copie de la base)

| Fait | Valeur | Comment mesuré |
|---|---|---|
| Mémoire du site à 90 h | anon 645 Mo, swap 0, file 41 Mo ; memory.events max 2 768, oom 0 | `memory.stat`, `memory.events` |
| Répartition de l'anon (645 Mo) | vecteurs 34 × 8 Mo : 186 Mo ; tas 37 Mo ; régions de 10 à 65 Mo (arènes glibc des fils) ≈ 300 Mo ; 8 fils | `/proc/1/smaps` |
| Trafic du site sur 96 h | 244 000 requêtes, dont 226 000 pages `/doc` (10 420 documents différents ; ElevenLabs 101 000, DataForSEO 80 000, Meta 15 000), 1 375 `/diff`, 287 requêtes MCP | journaux Caddy |
| Rejeu des 251 875 GET publics de ces 96 h (12 fils, sans recherche) | anon **85 → 309 Mo** (167 à 10 000, 243 à 120 000, 300 à 200 000) ; après `gc.collect()` : 309 ; après `malloc_trim(0)` : 259 | `TestClient`, image de production |
| Même rejeu, 10 000 premières pages, avec tracemalloc et `sqlite3_memory_used` | anon +123 Mo ; objets Python vivants +15 Mo ; SQLite +26 Mo → **≈ 80 Mo de mémoire libre gardée par glibc** | idem |
| 130 000 pages, quatre allocateurs | glibc par défaut **268 Mo** ; 2 arènes 242 (trim : 217) ; 2 arènes + seuils mmap/trim fixes à 128 Kio **233** (trim : 212) ; jemalloc 243 (trim : 243) | idem, `MALLOC_ARENA_MAX`, `MALLOC_MMAP_THRESHOLD_`, `MALLOC_TRIM_THRESHOLD_`, `LD_PRELOAD` |
| Combinaison retenue (2 arènes, seuils fixes, trim toutes les 10 000 pages), même rejeu | anon **plafonne à 200–215 Mo** de 150 000 à 240 000 pages (référence : 274–308) ; 193 Mo à 80 000 (référence 228) | idem, lancé seul comme la référence |
| Durée du rejeu (coût des 2 arènes et du seuil mmap bas) | 80 000 pages en 766 s (référence 834 s) ; 240 000 en 2 568 s (référence 2 655 s) : pas de ralentissement | idem |
| Swap relu compté deux fois | après un swap (copie de la base dans le conteneur, 07/12 ~09:50), anon 539 + swap 205 Mo dont **swapcached 124 Mo** : le chien de garde lisait 744 Mo (101 %, alerte `mem:app`) pour 620 Mo réels | `memory.stat`, `memory.swap.current` |

Lecture : la croissance n'est pas une fuite d'objets (gc ne rend rien, Python +15 Mo) mais de la mémoire libérée que
glibc garde dans les arènes des 12 fils, en trous que `malloc_trim` ne rend qu'en partie. Le seuil mmap dynamique de
glibc (relevé à chaque gros bloc libéré) range ensuite les gros blocs (pages rendues, lignes de passages) dans les
arènes. jemalloc ne fait pas mieux et ajoute une dépendance : écarté.

Hypothèses non vérifiées : le reste de l'écart avec la production (645 contre ≈ 186 de vecteurs + 309 du rejeu) vient
des requêtes MCP, recherches et sessions MCP, non rejouées (pas de recherche sans appel réseau d'embeddings).

## Modes de panne

| Composant | Panne possible | Aujourd'hui | Après le changement |
|---|---|---|---|
| Site sous trafic de robots | anon au plafond en ≈ 4 jours, swap, lenteurs, arrêt | redémarrages manuels | moins de trous (seuils fixes, 2 arènes) ; mémoire libre rendue toutes les 10 min |
| `malloc_trim` dans un fil | verrou des arènes pendant le trim | — | ≈ 6 ms mesurés sur le worker (29/11) ; toutes les 10 min ; jamais d'exception |
| Seuil mmap fixe bas (128 Kio) | plus d'appels mmap/munmap pour les gros blocs | — | coût système faible au regard du trafic ; rejeu un peu plus rapide que la référence (766 s contre 834 s à 80 000 pages) |
| Fil `memoire` qui plante | plus de rendu, en silence | — | boucle qui rattrape toute exception (test) |
| Chien de garde après un swap | fausse alerte (pages relues comptées deux fois) | 07/12 : 101 % affiché pour 620 Mo | swap − swapcached, jamais négatif (test) |
| `cop serve --with-worker` (poste de dev) | réglage du site appliqué au worker | — | réglage et fil seulement sans `--with-worker` |

## Critères d'acceptation

1. `memoire.regler_site()` : `mallopt` 2 arènes, `M_MMAP_THRESHOLD` et `M_TRIM_THRESHOLD` à 131 072 ; sans glibc, rien
   et jamais d'exception ; appelé dans `server.run` avant tout fil (fil `memoire`, chien de garde, uvicorn) (tests).
2. `memoire.rendre_periodiquement(nom, every)` : fil démon `memoire` qui appelle `rendre(nom)` à chaque période,
   survit à une exception, s'arrête sur `stop` (test) ; déclaré dans la liste fermée `FILS_SITE` (test existant).
3. Le site n'appelle `memoire` que dans `server.run`, jamais dans une requête (web, web_live, mcp_server) (test).
4. `watchdog._cgroup_memory` (cgroup v2) = anon + max(0, swap − swapcached) (test avec les valeurs du 07/12).
5. Suite complète verte.
6. Rejeu des 251 875 pages avec la combinaison : anon ≤ 250 Mo (glibc par défaut : 309). **Tenu** : 200–215 Mo de
   150 000 à 240 000 pages, sans ralentissement.
7. **En production** : anon + swap − swapcached du site < 600 Mo à 72 h et aucune alerte `mem:app` (92 % = 675 Mo)
   sur 72 h. Lecture par la surveillance quotidienne, qui commente #34 et le ferme au critère.

## Conception

- Rejeté : redémarrage programmé (coupure, ne traite pas la cause) ; jemalloc (mesuré : pas mieux, dépendance de
  plus) ; relever le plafond du site (VPS partagé déjà en swap : 1,7 Go de swap utilisé sur 4).
- Choisi : seuils fixes + 2 arènes (le meilleur des réglages mesurés) et `malloc_trim` toutes les 10 min (rend 20 à
  50 Mo de plus au rejeu). Code dans `memoire.py`, à côté de la recette du worker, appliqué seulement par `server.run`.
- Levier suivant si le critère 7 échoue : vecteurs en `np.memmap` d'un fichier écrit par le worker (186 Mo passent
  d'anon à cache de fichiers, récupérable) : taille M à part.
Hors périmètre : #32 (pages dossier lentes), sessions MCP jamais fermées (non mesuré), worker (déjà réglé le 29/11).

## Déploiement

`scripts/ship.sh` (redémarre le site ; embarque aussi 2709967, #27, en attente de déploiement). Vérifier : `/healthz/deep`,
une ligne `[mémoire] site` possible dans `docker logs cop31-app-1` (gain ≥ 5 Mo), anon du site à +24 h et +72 h,
`watchdog.issues`. Retour arrière : `scripts/ship.sh --rollback`.

## Revue

Tour 1 (`reviewer`, Sonnet) : déployable, aucun bloquant. Non bloquants : coût en latence non mesuré → mesuré
(critère 6, tableau des faits) ; soustraction de swapcached à recouper au prochain swap avec `memory.current − file`
(suivi par la surveillance) ; fils OpenBLAS éventuels créés à l'import de numpy avant `regler_site` (impact faible,
non vérifié) ; promotion PITFALLS faite à la livraison.

## Suites

Aucune issue nouvelle : le levier `np.memmap` des vecteurs ne sera ouvert que si le critère 7 échoue (suivi dans #34).

## Promotion (à la livraison)

- [x] PITFALLS (Mémoire) : la mémoire du site monte sans fuite d'objets (trous des arènes glibc, seuil mmap
      dynamique) ; swapcached compté deux fois ; une copie de la base faite depuis un conteneur remplit son cache et
      pousse son anon en swap (faire les copies depuis l'hôte ou un conteneur jetable).
