# 2026-11-29 — Mémoire du worker : pics jamais rendus au système

*Taille : M (mémoire, fils du worker) · Statut : livré (29/11) (codé, non commité, non déployé) · Issue : #33*
*Fichiers concernés : nouveau `memoire.py` (`rendre`, `limiter_arenes`, `anon_mo`), `worker.py` (`run_forever`,
`watch_once`, `indexing_forever`, `submissions_once`), `frises.py` (`compute_all`), tests `test_memoire.py`*

## Problème

Issue #33 : mémoire anonyme du worker **357 Mo après 32 h** (plafond 600 Mo), contre ≈ 90 Mo après démarrage.
Un sous-processus d'extraction PDF (≈ 250 Mo, même cgroup) arrivant à ce moment dépasse le plafond : le tueur OOM
tue le plus gros processus, souvent le worker lui-même.

## Faits mesurés (29/11, 10 h–10 h 40 UTC, lecture seule)

Conteneur jetable `docker compose run --rm --no-deps -T worker python -` (même image, même plafond), base ouverte en
`mode=ro`, frises des 18 dossiers par `frises.state` + `frises.compute` (rien d'écrit), calcul dans un fil comme le
fil `frises`. `anon` = `memory.stat` du cgroup ; tas glibc = `mallinfo2` ; pymalloc = `sys._debugmallocstats`.

| Étape | anon | Détail |
|---|---|---|
| Démarrage (imports, base `ro`) | 27 Mo | 15 arènes pymalloc |
| Pendant un tour de frises (pic) | 102–103 Mo | 26 s ; `_CACHE` 146 documents, `_DIFFS` 45 |
| Fin du tour, caches pleins | 103 Mo | |
| Après `_CACHE.clear()` + `_DIFFS.clear()` + `gc.collect()` | **98–103 Mo** | données Python vivantes : 17,6 Mo (13,8 au départ) ; 36 Mo libres dans le tas glibc, non rendus |
| Après `malloc_trim(0)` | **66–74 Mo** | **≈ 30 Mo rendus** ; durée 5,7 ms |
| Reste après le tour (+ 40 Mo) | | 46 arènes pymalloc (1 Mo chacune, 31 de plus qu'au départ, presque vides : fragmentation) ; connexion SQLite ≈ 12 Mo (rendus à sa fermeture) |
| Tours 2 et 3 (même processus) | pic 102–103, après trim 72–74 Mo | **pas de croissance d'un tour à l'autre** |
| `embed._refresh` (219 524 vecteurs) | +235 Mo | non appelé par le worker hors session (voir plus bas) |
| Worker en production, 14 min après redémarrage | 90 Mo | 9 fils ; 7 arènes glibc de fil déjà ouvertes (32 Mo), 2 processeurs (jusqu'à 16 arènes) |

Lecture du code (caches de module joignables depuis le worker) : `formulations._CACHE` (≤ 200) et `_DIFFS` (≤ 100),
`search._DF` (≤ 5 000), `embed._encode_query` (512), `pavillons._vec_cache` (une valeur), `fetch.Client` (par hôte,
recréé à chaque passage), `ingest._indexing` (retiré en fin d'indexation), `frises._failed` (≤ 18), `watchdog`,
`monitor._mem_sent` : **tous bornés**. Seul chargeur des vecteurs dans le worker : la commande `/cherche` du bot
Telegram (`telegram.py:198`), fil démarré seulement en session ; `COP_SESSION` absent du `.env` du VPS (modifié le
25/11) → bot coupé depuis la phase 0 (27/11), donc pas de vecteurs dans le worker pendant les 32 h de #33.

Conclusions :
- Les frises ne croissent pas d'un tour à l'autre : **+75 Mo au pic, +45 Mo gardés après le tour**, dont ≈ 30 Mo
  que glibc garde libres sans les rendre (`malloc_trim` les rend) et ≈ 31 Mo d'arènes pymalloc fragmentées.
- Aucun cache sans borne trouvé.

Hypothèse non vérifiée (la plus probable, à confirmer en production par la journalisation ci-dessous) : les 267 Mo
gagnés en 32 h sont des **pics jamais rendus** : chaque fil (veille et ses 4 fils de collecte, indexation — textes
extraits rendus par le sous-processus —, embeddings par lots, soumissions, frises, direct, courrier) a sa propre arène
glibc (jusqu'à 16 sur 2 processeurs), qui garde la mémoire libérée de son plus haut pic. Le cumul des pics de fils
différents fait la croissance ; rien ne la fait redescendre.

## Modes de panne

| Composant | Panne possible | Aujourd'hui | Après le changement |
|---|---|---|---|
| Worker à ≈ 360 Mo + extraction PDF 250 Mo | dépassement du plafond, OOM | possible, non observé (`oom_kill 0`) | mémoire libre rendue après chaque tour lourd ; 2 arènes glibc au lieu de 16 |
| `malloc_trim` absent (musl, macOS, tests) | `AttributeError`/`OSError` | — | sans effet, jamais d'exception |
| `malloc_trim` pendant que d'autres fils allouent | attente des verrous d'arène | — | ≈ 6 ms mesurés ; appelé au plus quelques fois par minute |
| Moins d'arènes (2) | contention sur `malloc` entre fils | — | négligeable : le GIL sérialise déjà le Python ; les fils attendent surtout le réseau et la base |
| Hypothèse fausse (croissance ailleurs) | anon remonte quand même | — | visible dans les lignes `[mémoire]` (gain faible, anon qui monte) → option sous-processus (ci-dessous) |

## Critères d'acceptation

1. `memoire.rendre(nom)` appelle `malloc_trim(0)` de la glibc ; sans glibc, ne fait rien et ne lève jamais (test).
2. Il écrit une ligne de journal `[mémoire] <nom> : anon A → B Mo` quand le gain dépasse 5 Mo (aucune donnée de
   document ni d'utilisateur) ; sinon rien (test).
3. Appelé : à la fin d'un tour de frises qui a recalculé ou échoué (après le vidage des caches de `formulations`) ;
   après un passage d'indexation qui a traité un document ; après un passage de veille (collecte + embeddings) ;
   après un passage de soumissions qui a fait quelque chose (tests sur les deux premiers).
4. `memoire.limiter_arenes(2)` appelé par `worker.run_forever` avant le démarrage des fils (`mallopt(M_ARENA_MAX)`) ;
   sans glibc, sans effet (test).
5. Rien de changé pour le site (aucun appel dans `server.py`, `web*.py`, `mcp_server.py`).
6. Piège ajouté à PITFALLS (Mémoire) avec les chiffres mesurés.
7. Suite complète verte.
8. **En production** (après déploiement) : anon du worker **< 200 Mo 24 h après**, puis < 250 Mo à 72 h ; lignes
   `[mémoire]` présentes après les tours de frises ou d'indexation. Échec → on passe aux frises en sous-processus.

## Conception

- **`malloc_trim(0)` après chaque tour lourd** (choisi) : mesuré, il rend ≈ 30 Mo sur les 76 du pic des frises, en
  6 ms ; il agit sur toutes les arènes, donc aussi sur les pics des autres fils. Coût nul, réversible.
- **`M_ARENA_MAX=2`** par `mallopt` au démarrage du worker (choisi) : moins d'arènes, moins de pics gardés en
  parallèle ; dans le code plutôt que `MALLOC_ARENA_MAX` dans le compose (pas de changement Docker, pas de réglage
  d'environnement). Non mesuré isolément : jugé sur le critère 8.
- **Frises dans un sous-processus** (écarté pour l'instant) : supprimerait aussi les 31 Mo d'arènes pymalloc
  fragmentées, mais ajoute un processus à surveiller (≈ 27 Mo d'imports + 76 Mo, jamais en même temps qu'un PDF
  grâce à `extract._slots`), une sortie à sérialiser, et ne corrige pas les pics des autres fils, que l'hypothèse
  désigne. Repli si le critère 8 échoue.
- Fermer la connexion du fil `frises` à chaque tour (≈ 12 Mo) : écarté, gain borné et constant.

Hors périmètre : la mesure du chien de garde (`_cgroup_memory` compte `active_file`, cause de l'alerte « 92 % » de
#33) ; le plafond du conteneur (règles du VPS partagé) ; la fragmentation pymalloc ; le site.

## Déploiement

1. `scripts/ship.sh` (worker). Aucun effet au premier démarrage hormis les lignes `[mémoire]`.
2. Vérifications (lecture seule), à 1 h, 24 h, 72 h :
   `ssh debian@152.228.141.68 'sudo docker exec cop31-worker-1 grep -E "^(anon|file) " /sys/fs/cgroup/memory.stat;
   sudo docker logs --since 24h cop31-worker-1 2>&1 | grep "^\[mémoire\]" | tail -20'`
3. Retour arrière : `ship.sh --rollback` (aucune donnée touchée).

## Revue

Tour 1 (`reviewer`, 29/11) : **non bloquant**, critères 1–7 remplis. Acceptés : le gain journalisé mesure tout le
cgroup (une extraction PDF concomitante peut le fausser : lire les valeurs absolues pour le critère 8) ; le code de
retour de `mallopt` n'est pas vérifié (le critère 8 le révélerait).

## Suites

- Mesure du chien de garde (anon plutôt que « courant − inactive_file ») : reste dans #33.

## Promotion (à la livraison)

- [x] PITFALLS (Mémoire : pics gardés par glibc, `malloc_trim`)
- [ ] statut « livré » ici et dans l'index ; résultat du critère 8 dans #33
