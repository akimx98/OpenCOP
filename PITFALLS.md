# PITFALLS.md — pièges déjà payés

Chaque entrée : ce qui s'est passé ou ce qui trompe, la règle, comment vérifier. On ajoute une entrée après chaque
incident ou chaque constat bloquant de revue ; on n'en retire que si le code rend le piège impossible (et testé).

## Liste à passer sur un diff avant revue

- [ ] Un plantage natif, une exception non rattrapée, un arrêt brutal (SIGKILL, mémoire) pendant ce code : qui le
      voit, en combien de temps ? Que reste-t-il à moitié fait (fichier déplacé, statut intermédiaire) ?
- [ ] Un traitement qui peut échouer sur une entrée précise : est-il réessayé sans fin ? Bloque-t-il la suite ?
- [ ] Mémoire : quel conteneur, quelle marge **mesurée** (mémoire anonyme, pas `docker stats`) ?
- [ ] Code synchrone appelé depuis la boucle d'événements du site (outil MCP `def`, route `async def`) ?
- [ ] Transaction SQLite ouverte pendant un appel réseau, une attente ou un sous-processus ?
- [ ] Deux processus (site, worker) ou deux fils écrivent-ils la même clé `meta`, la même ligne, le même fichier ?
      **Un écrivain par donnée** : clé `meta` déclarée dans `db.META_OWNERS` (testé) ; le site lit, le worker
      écrit (alertes, chien de garde, indexation : `WORKER_ONLY`, testé).
- [ ] Ce qui part vers Telegram, l'e-mail, les journaux : aucun titre ou extrait restreint, aucune question
      d'utilisateur, aucun secret, aucune IP en clair ?
- [ ] Premier déploiement : fausses alertes (données anciennes, colonnes NULL), rattrapage d'un arriéré
      (salve de notifications) ?
- [ ] Arrêt pendant un déploiement (SIGTERM, 10 s par défaut) : l'état est-il cohérent, est-ce compté comme panne ?
- [ ] Réglage nouveau : dans `config.py` et dans architecture.md §7 ? Outil MCP : dans le tableau de la doc ?
- [ ] Page publique ajoutée ou texte de présentation modifié : architecture.md §10 (sitemap ou `NOT_INDEXED`,
      description, `llms.txt`, même accroche partout) ? Les tests le rattrapent en partie, pas le sens du texte.

## Processus, Docker, signaux

- **Un plantage natif (segfault) ne passe par aucun `except`.** PyMuPDF (`find_tables`, modèle de mise en page) a
  planté le worker sur un PDF, 50 fois en 3 jours (19–22/11/2026). → Tout code natif sur une entrée externe (PDF)
  s'exécute dans un sous-processus ; l'appelant ne voit qu'une exception.
- **`restart: unless-stopped` masque les boucles de plantage.** `docker inspect` montre l'état du conteneur
  *relancé* (ExitCode 0, OOMKilled false). → Les vrais codes : `sudo journalctl -u docker | grep exitCode`
  (139 = segfault, 137 = SIGKILL/mémoire). Un redémarrage non demandé doit être détecté par l'application.
- **Python en PID 1 ignore SIGTERM sans gestionnaire** : Docker attend 10 s puis SIGKILL. → Gestionnaire explicite,
  `stop_grace_period` suffisant. Le serveur de courrier en a été privé jusqu'au 17/12 (tué à chaque déploiement).
  Vérifier : `grep SigCgt /proc/1/status` dans chaque conteneur contient le bit 0x4000 (SIGTERM).
- **`atexit` tourne aussi après une exception non rattrapée** : ne s'en servir pour noter un « arrêt propre ».
  → Seul le gestionnaire de SIGTERM (ou le retour normal d'uvicorn) note un arrêt voulu ; dans un fichier, pas
  dans SQLite (un gestionnaire de signal ne doit pas attendre un verrou).
- **uvicorn attend sans fin la fermeture des connexions** (flux MCP ouverts) à l'arrêt. → `timeout_graceful_shutdown`.
- **`docker compose up --build worker` tue les `docker compose exec` en cours dans ce conteneur** (calcul
  d'embeddings, réindexation). → Expériences risquées dans un conteneur jetable : `docker compose run --rm --no-deps`.

- **Un conteneur sans `max-size` a un journal sans fin** : celui du proxy commun pesait 4,8 Go (disque à 94 %, 22/12/2026,
  #41), alors qu'on accusait le cache de construction. → Disque qui monte : chercher d'abord les gros fichiers modifiés
  récemment (`find / -xdev -mmin -2880 -size +15M`), puis `docker inspect` (LogConfig).
- **Le filtre `log` d'un site Caddy ne couvre que les accès** : les erreurs (`http.log.error`, 502) partent dans le journal
  par défaut, chemin et IP en clair (#42). Un filtre par liste de retraits laisse passer tout en-tête imprévu : retirer
  tous les en-têtes, ajouter à part ceux qu'on garde (`log_append`).

## Mémoire

- **Mesurer la mémoire anonyme** (`/sys/fs/cgroup/memory.stat` : `anon`), pas `docker stats` (inclut le cache).
  Mesures du 22/11/2026 : site ≈ 490 Mo / 700, worker ≈ 130 Mo / 600.
- **Les vecteurs sont chargés dans chaque processus qui cherche** (≈ 200 000 × 512 × 4 octets ≈ 410 Mo) : c'est
  l'essentiel de la mémoire du site.
- **Un sous-processus PyMuPDF pèse ≈ 245 Mo** (modèle de mise en page). Il compte dans la limite du conteneur ;
  le tueur OOM du cgroup tue le plus gros processus, souvent le parent. → Jamais d'extraction de PDF dans le site ;
  une seule à la fois dans le worker.
- **Vider un cache Python ne rend pas la mémoire au système.** Un tour de frises monte le worker de 27 à 103 Mo
  d'anon ; après `_CACHE.clear()` + `gc.collect()`, toujours 98–103 Mo (glibc garde 36 Mo libres dans ses arènes,
  une par fil) ; `malloc_trim(0)` en rend ≈ 30 Mo en 6 ms (mesuré le 29/11). Les pics de fils différents
  s'additionnent sans jamais redescendre (worker 90 → 357 Mo en 32 h, #33). → Après un tour lourd du worker :
  `memoire.rendre(nom)` ; arènes limitées à 2 au démarrage (`memoire.limiter_arenes`). Mesurer un gain par `anon`
  avant/après le trim, pas par la taille des caches.
- **Un gros tableau temporaire par requête, dans un pool de fils, ne redescend jamais.** `embed.search` convertissait
  chaque bloc en float32 (16 Mo alloués par recherche) : site + 205 Mo en 180 recherches sur 12 fils, et
  `malloc_trim` n'en rendait que 23 (mesuré le 03/12, #34). → Tampon réutilisé (au plus un par appel simultané),
  rien d'alloué à la taille du corpus par requête ; mesurer par un rejeu en conteneur jetable avant de choisir.
- **La mémoire du site monte sans fuite d'objets** : rejeu de 252 000 pages réelles, 85 → 309 Mo, dont objets Python
  +15 Mo et SQLite +26 Mo par 10 000 pages ; le reste = trous gardés par glibc dans les arènes des 12 fils (seuil mmap
  dynamique relevé après chaque gros bloc libéré). `gc` ne rend rien. → Site : 2 arènes + seuils mmap/trim fixes +
  `malloc_trim` toutes les 10 min (`memoire.regler_site`, `rendre_periodiquement`) : plafond 200–215 Mo au même rejeu
  (07/12, #34). Diagnostiquer par tracemalloc + `sqlite3_memory_used` avant de chercher une fuite.
- **`swapcached` est compté dans anon ET dans le swap** : anon + swap affichait 101 % pour 620 Mo réels (07/12). →
  anon + max(0, swap − swapcached) (`watchdog._cgroup_memory`).
- **Copier la base depuis un conteneur remplit son cache de fichiers** jusqu'au plafond et pousse son anon en swap
  (site : 340 Mo en swap, alerte `mem:app`, 07/12). → Copies depuis l'hôte ou un conteneur jetable, jamais dans
  `cop31-app-1` ni `cop31-worker-1`.
- **Mesurer la pression mémoire d'un conteneur = anon + swap**, pas `memory.current − inactive_file` : le cache de
  fichiers actif est récupérable (fausses alertes worker, #35) et le swap est le vrai signe d'un plafond atteint.

## Boucle d'événements du site

- **Le SDK MCP appelle les outils `def` directement dans la boucle d'événements** : un outil lent fige tout le
  site (pages, MCP, /healthz). → Outil lent ou bloquant : `async def` + `anyio.to_thread.run_sync`.
- Une route Starlette `async def` qui appelle du code bloquant (base, extraction, réseau) fige aussi la boucle.
- Un battement de cœur écrit par un fil séparé ne prouve pas que la boucle tourne : il doit partir de la boucle.
- **Une page `async def` sans `await` s'exécute dans la boucle** : ses requêtes SQLite figeaient tout le site
  (p90 7,5 s, 25/11/2026, pages dossier de 8 à 15 s). → Page sans `await` : `def` (Starlette la passe au pool de
  fils) ; testé par `test_page_async_sans_await_interdite`. Une page `async` qui fait du synchrone après son
  `await` : `run_in_threadpool` (#15).
- **Le SDK MCP exécute un outil `def` dans la boucle d'événements** (`rechercher` : 3,4 s de site figé). → Outils
  déclarés par `mcp_server._tool` (enveloppe async + fil) ; testé (`all(t.is_async …)`).
- **Une page `async def` fait tout son travail dans la boucle après son `await`** (indexation d'une lettre, scrypt,
  nouveautés). → Page à formulaire : `def` sous `web.body_first` ; liste fermée des `async` permises
  (`tests/test_lenteur.py`, `ASYNC_PERMIS`).
- **Un cache publié en deux temps sur un objet partagé entre fils** (`doc._plains` puis `doc._alltext`) : un autre
  fil voit la moitié et lève `KeyError`. Même chose pour « tester puis lire » un dict qu'un autre fil peut vider.
  → Publier une seule valeur (tuple) ; une seule lecture (`d.get(k)`) (`formulations.occurrences`, `_doc`).
- **Boucle par caractère ou parcours imbriqué dans un calcul de page** (frises : 13 s, découpage : lignes ×
  passages) : invisible sur un petit corpus de test. → Profiler sur la production (`docker compose run --rm`,
  base en lecture seule) avant d'optimiser ; vérifier l'égalité des résultats ancien/nouveau sur les vraies données.
- **Passer du code de la boucle dans des fils révèle des courses que la boucle masquait.** « Lire `meta` puis
  écrire » laissait un lien de connexion à usage unique ouvrir deux sessions (revue, 25/11). → Avant de passer une
  page en `def`, chercher les « tester puis écrire » ; écriture atomique (`INSERT OR IGNORE` + `rowcount`).
- **Le site lit, le worker calcule** : un calcul lourd (frises : 26 s à froid, 80 Mo de documents découpés) ne
  tourne jamais dans le processus du site, même en fil de fond (GIL partagé, mémoire). → Le worker calcule et
  range en table ; le site lit et filtre par accès (`frises.py`, liste fermée des fils du site testée).
- **Un cache invalidé à chaque document indexé ne sert presque jamais** sur un site peu visité (nouveautés des pages
  dossier : ≈ 200 documents/jour, 12 affichages/jour, #32) : chaque visite paie le calcul. → Rendre le calcul froid
  rapide d'abord ; filtre de date en FTS5 : borne `passages_fts.rowid >= MIN(id des passages récents)`, déduite
  du filtre (résultats identiques, lexical ×5, 09/12) ; vérifier l'égalité ancien/nouveau sur la base de prod.
- **Un cache ne garde jamais un échec** : un « database is locked » gardé 10 min = une page en 500 pendant
  10 min. → L'exception remonte, rien n'est mis en cache (`web._ttl_cached`, testé).

## SQLite partagée (site + worker + fils)

- **En WAL, la date de la base principale ne change qu'aux checkpoints, et le fichier WAL ne rétrécit pas**
  (321 Mo gardés après l'incident du 26/11). Ni l'une ni l'autre ne mesure un lecteur coincé. → `journal_size_limit`
  (64 Mo, `db.connect`) ; mesure directe par `PRAGMA wal_checkpoint(PASSIVE)` (`log − checkpointed`), jamais dans
  une transaction (`watchdog.issues`).
- **Annoncer avant d'enregistrer** : une connexion qui lit une version figée croit le problème réglé, envoie
  « Rétabli », puis ne peut pas écrire son état (26/11). → État écrit d'abord, annonce ensuite (`watchdog.check`).

- **Charger une table entière par `fetchall` puis la convertir** coûte 2 à 3 fois sa taille (lignes Python +
  `join` + `vstack`) : les vecteurs (212 Mo) mettaient le site à son plafond de 700 Mo (27/11/2026). → Lecture par
  `fetchmany` dans des blocs préalloués jamais recopiés (`embed._refresh`, `tests/test_vecteurs.py`).

- **« database is locked »** déjà vu (collecte, 20/11). Une base, plusieurs conteneurs, `busy_timeout` 30 s. →
  Transactions courtes ; jamais d'appel réseau (Telegram, LLM, HTTP) ni de sous-processus transaction ouverte.
- **Une écriture en échec sur verrou laisse la transaction ouverte** (module `sqlite3`) : la connexion lit ensuite
  une version figée et toute écriture suivante échoue aussitôt, sans fin ; le WAL ne se reporte plus dans la base.
  Gel du VPS de 4 min le 26/11/2026 → boucle d'indexation coincée 3 h, WAL à 303 Mo, jusqu'au redémarrage. →
  `db.connect` annule la transaction sur `SQLITE_BUSY`/`SQLITE_LOCKED` (`db._Connexion`, `tests/test_verrou.py`) ;
  toute connexion passe par `db.connect`, jamais `sqlite3.connect` directement.
- **La table `meta` sert de coordination** (curseurs, créneaux, état) : lecture-modification-écriture non
  atomique entre processus. → Une clé = un seul écrivain, ou un écrasement sans conséquence.
- **`executescript` valide tout seul** : il commence par valider la transaction en cours puis exécute chaque
  instruction hors transaction ; une migration « dans une transaction » qui l'appelle n'est ni atomique ni annulable.
  → `db.migrate` exécute les instructions une à une (`db._instructions`) dans `BEGIN IMMEDIATE` ; aucun appel hors de
  la garde `db._Connexion` (`tests/test_schema.py`).
- **Schéma créé par chaque module, à chaque démarrage, sans version** (10 modules, ≈ 94 `ensure_schema`, jusqu'au
  27/11/2026) : impossible de savoir quel schéma a une base, ni qui le change. → **DDL seulement dans `db.py`**
  (testé) ; migrations par étapes numérotées (`db.STEPS`, clé `schema_version`), lancées par `cop migrate` dans
  `ship.sh` avant la mise en service. Une étape est **additive** (jamais de DROP ni de RENAME d'un objet que la
  version précédente lit : `--app` laisse l'ancien worker tourner, `--rollback` remet l'ancien code), **légère**
  (une transaction courte, le site et le worker attendent le verrou) et **rejouable** (`IF NOT EXISTS`, colonne
  ajoutée si absente, drapeau). Changer le schéma : nouvelle étape + référence régénérée (`tests/test_schema.py`).
- **Horodatages** : texte UTC `YYYY-MM-DDTHH:MM:SSZ` (`db.now()`), comparés comme chaînes ; créneaux et affichage
  à l'heure de la COP (`config.TIMEZONE`).

## Collecte, indexation, alertes

- **Le curseur des alertes s'arrête au premier document `pending`** (`alerts.run`) : un seul document coincé
  arrête toutes les alertes, en silence. → Un document ne doit pas pouvoir rester `pending` (quarantaine).
- **Un document `pending` peut être en cours d'indexation par un autre fil** (enregistrement puis indexation).
- **Décision prise sur une ligne lue avant un long traitement** : `_index_document` décidait de la lignée sur une
  lecture faite avant l'extraction, et écrasait la lignée posée entre-temps par `tidy_texts`. → Relire sous le
  verrou, dans la transaction qui écrit (`ingest._index_document`, test de course).
- **`fetch_log` ne journalise que `new`, `error`, `crash`** (pas `unchanged`) : on ne peut pas y lire le dernier
  succès d'une source.
- Plusieurs URL de sources officielles renvoient 404 ou 500 depuis des jours sans que rien ne le signale
  (22/11 : `unfccc-cop31-auv-draft-texts`, `-outcomes`, `-presidency-consultations`, `-daily-programme`).
- **Une erreur définitive réessayée avec attente** : clé d'embeddings expirée (401, 15/12/2026), `embed.encode`
  réessayait 5 fois (1+2+4+8 s) → chaque recherche nouvelle du site, du MCP et des pages dossier à 15,5 s, pour
  des résultats seulement lexicaux. → Réessayer seulement le passager (429, 408, 409, 5xx, réseau) ; 4xx : échec
  immédiat (`embed._definitive`, `tests/test_embed_erreur.py`).
- Le courrier entrant est archivé **avant** traitement : un arrêt pendant le traitement perd la lettre en silence.

## Surveillance

- **`monitor.report` ne voit que les exceptions Python** : ni segfault, ni arrêt mémoire, ni boucle arrêtée, ni
  blocage. Table `error_events` vide ≠ tout va bien.
- **Hors session, une erreur comptée n'est pas une erreur signalée** : clé OpenAI expirée le 15/12/2026, 1 658 erreurs
  dans `error_events`, aucune alerte en 37 h (#40). → Une panne que seul un administrateur peut régler (clé, quota) est
  un **état** (premier refus noté, effacé au premier succès : `embed_refus`) lu par le chien de garde, avec `urgent`.
  Ne jamais recopier le message d'erreur de l'API : il peut citer un morceau de clé.
- Une alerte envoyée seulement à Telegram se perd si le jeton est révoqué ou l'admin non relié.
- Le site et le worker peuvent se surveiller l'un l'autre, mais pas une panne des deux (VPS) : sonde externe.

- **Le VPS n'a pas cron** (Debian 13 : timers systemd seulement). Un fichier `/etc/cron.d/…` y est inerte, sans
  erreur. → Tâche périodique de l'hôte : timer systemd (`deploy/systemd/`), et vérifier qu'elle a tourné
  (`systemctl list-timers`, date du fichier produit). Ne pas installer cron : des crontabs dormantes se réveilleraient.

## Domaines, edge

- **La route Caddy sert trois noms** (`opencop.org, www.opencop.org, cop31.akimx.fr`), mémorisés dans
  `deploy/edge/.env` sur le VPS. Réinstaller la route avec un seul nom retire les autres : plus servis, plus
  renouvelés ; sans `cop31.akimx.fr`, le courrier entrant perd son certificat. → Toujours la liste complète.
- **`MAIL_DOMAIN` est déduit de `COP_PUBLIC_BASE` s'il n'est pas fixé** : changer l'adresse publique déplacerait la
  réception du courrier. → `COP_MAIL_DOMAIN` fixé explicitement dans `.env`.
- **Domaine neuf : réponse négative en cache** chez le résolveur du poste (jusqu'à 1 h) même une fois la délégation
  publiée. → Vérifier avec `dig @1.1.1.1` et `curl --resolve`, pas avec le résolveur local.

## Confidentialité, sécurité

- Telegram n'est pas chiffré de bout en bout : jamais de titre ni d'extrait de document restreint (alertes,
  /cherche, /nouveau, récapitulatif, alertes d'erreur).
- **Les bibliothèques journalisent l'adresse du client à notre place** : aiosmtpd écrit `session.peer` ((ip, port)) en
  clair sur les loggers `mail.log`/`mail.debug` (147 lignes en 24 h, constaté le 08/12/2026). → Filtre
  `logs.PeerFilter` posé dans `mailin.serve` (testé) ; tout nouveau serveur réseau : chercher ce que journalise sa
  bibliothèque (`docker logs … | grep -E '[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+'`).
- `login_codes.sent_at` garde l'adresse IP en clair (constaté le 22/11/2026), contre la règle : issue #3.
- Chemins à secret (`/u/<jeton>`, `/entrer/`, `/join/`…) masqués dans les journaux d'accès (`logs.py`, Caddy).
- **Exposer un outil MCP à la démo (`/ask`, `/try`)** : masquer un paramètre (`demo.HIDDEN`) ne suffit pas ; les
  consignes renvoyées par le serveur (`consigne`, `suite`, `methode`) peuvent pointer vers l'étape masquée, et les
  objets document doivent porter titre, cote, niveau pour que `Refs.tag` affiche la source. → Réécrire la sortie
  dans `demo.call_tool` et tester chaque forme de sortie (note 2026-11-29-ask-comparaison-plafond).

## Tests

- La fixture `env` recharge `config`, `db` et plusieurs modules : un module importé ailleurs garde l'ancien état
  (recharger aussi celui qu'on teste).
- Pas de test dépendant de l'heure réelle : passer `now=`.
- **`tests/conftest.py` force `COP_SESSION=1`** (les tests historiques décrivent la session) alors que la
  production tourne à 0 : tout comportement hors session doit avoir son test explicite (fixture `hors`,
  `tests/test_hors_session.py`).
- Tester l'échec, pas seulement le succès : un faux interpréteur qui se tue (SIGSEGV) reproduit un plantage natif
  (`tests/test_extraction_isolee.py`).

## Méthode (agents)

- **Coder avant de mesurer** a coûté trois tours de revue le 22/11 : mémoire du site, outils MCP synchrones,
  `atexit`, arrêt d'uvicorn, tous vérifiables en cinq minutes. → Faits mesurés dans la note, avant le code.
- **Corriger un constat de revue localement** en crée d'autres (isoler partout → risque mémoire sur le site). →
  Reporter d'abord le constat dans la note, revérifier tous les critères.
- **Un relecteur repris d'un tour à l'autre s'ancre** sur ses constats ; « trouve des problèmes » ne rend jamais
  rien de vide. → Relecteur neuf, jugement contre les critères d'acceptation, deux tours au plus.
- **Laisser la prod bloquée pendant qu'on conçoit** : la mitigation manuelle (un `UPDATE`) passe d'abord.
