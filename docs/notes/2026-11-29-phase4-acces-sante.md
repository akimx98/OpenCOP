# 2026-11-29 — Phase 4 : accès bridé au VPS pour un rapport de santé

*Taille : M (sécurité, VPS partagé) · Statut : livré (29/11, cf4efb6) ; jeton cloud à poser par Akim (accord d'Akim le 29/11 : « Oui, prépare-le ») · Programme :
[revue d'architecture](2026-11-27-revue-architecture.md)*
*Fichiers concernés : `cli.py` (`cop health`), nouveau `health.py`, nouveau `scripts/opencop-health.sh`,
`scripts/install-health-key.sh`, `~/.ssh/authorized_keys` du VPS (ajout d'une ligne), tests*

## Problème

La surveillance quotidienne tourne sur le Mac : rien ne la lance quand il est éteint ou en veille, et les réseaux
d'hôtel bloquent le port 22. Une surveillance dans le cloud demanderait une clé SSH : avec l'accès habituel
(`debian`, sudo sans mot de passe), une clé volée donnerait tout le VPS, voisins compris.

## Faits

- `~/.ssh/authorized_keys` du VPS : 3 lignes, dont deux clés à commande forcée pour des déploiements voisins
  (`command="/home/debian/deploy.sh",no-port-forwarding,no-agent-forwarding,no-X11-forwarding,no-pty`) : précédent
  sur ce VPS. `debian` a sudo sans mot de passe.
- CONVENTIONS (mcp-edge) §8 : sur un fichier partagé, **ajouter**, jamais réécrire ; remplacement par un temporaire
  puis `mv`.

## Conception

- Une clé ed25519 dédiée, créée sur le Mac (`~/.ssh/opencop_health`, jamais dans le dépôt ni dans un journal ni
  dans la conversation), dont la partie publique est **ajoutée** à `authorized_keys` avec
  `restrict,command="/home/debian/opencop-health.sh"` (`restrict` coupe redirections, agent, X11, pty, rc).
- `/home/debian/opencop-health.sh` (copie de `scripts/opencop-health.sh`, installée par
  `scripts/install-health-key.sh`) : **ignore** `SSH_ORIGINAL_COMMAND`, ne prend aucun argument, n'écrit rien,
  affiche un rapport JSON : état des conteneurs cop31-* (actif, depuis quand), mémoire anonyme / plafond /
  événements du cgroup, codes de sortie Docker sur 26 h (comptes), `/healthz` et `/healthz/deep`, puis
  `cop health` exécuté dans le conteneur `app`.
- `cop health` (dans le conteneur) : base ouverte en lecture seule ; problèmes du chien de garde (`watchdog.issues`
  sans checkpoint), âges des battements, version du schéma, taille du WAL, documents par statut, erreurs des 24 h
  agrégées par clé (nombre, dernière date, message tronqué à 160 caractères), fraîcheur des frises ; **jamais** de
  titre ou extrait de document, de question d'utilisateur, d'adresse e-mail, d'IP ni de secret.
- La surveillance dans le cloud (routine Claude) recevra la clé privée par un secret de son environnement, posé par
  Akim (Claude ne manipule pas de secret dans un formulaire).

## Modes de panne

| Cas | Effet | Parade |
|---|---|---|
| Clé privée volée | lecture du rapport de santé seulement | commande forcée + `restrict` ; aucune donnée sensible dans le rapport ; révocation = retirer la ligne |
| Script modifié par erreur dans le dépôt | la clé exécuterait autre chose | la clé pointe une **copie** dans `/home/debian`, installée à la main par le script d'installation, pas par `ship.sh` |
| `authorized_keys` corrompu | perte d'accès SSH | ajout par `>>` après sauvegarde ; vérification de connexion par la clé habituelle avant de fermer |
| Rapport trop long ou lent | délai | sorties bornées, délai de 60 s |

## Critères d'acceptation

1. `cop health` n'écrit rien (base `mode=ro`, aucun checkpoint) ; test : aucun champ texte ne contient un titre de
   document, une question, une adresse e-mail ni une IP présents dans une base de test piégée.
2. `scripts/opencop-health.sh` ignore tout argument et `SSH_ORIGINAL_COMMAND` (test shell ou relecture) ; sortie
   JSON valide.
3. En production : la clé dédiée donne le rapport ; `ssh -i … debian@VPS 'id; ls /'` renvoie **le rapport**, pas
   le résultat de la commande ; `ssh -N -L …` (redirection) refusé ; pas de shell interactif.
4. `authorized_keys` : seule une ligne ajoutée, les trois autres identiques (empreinte avant / après) ; l'accès
   habituel fonctionne toujours.
5. La clé privée n'apparaît ni dans le dépôt, ni dans un journal, ni dans la conversation.
6. Suite complète verte ; architecture.md (surveillance) et CLAUDE.md (« Production ») à jour.

## Hors périmètre

Tailscale ; mise en place de la routine cloud (elle suit une fois le secret posé par Akim).

## Revue

Tour 1 (`reviewer`, en adversaire, 29/11) : **non bloquant** ; ni exécution détournée, ni écriture, ni fuite avérée.
Durcissements faits avant installation : une exécution à la fois (`flock` sur le script, réponse « occupe ») ;
`PATH`, `LC_ALL`, `LANG` fixés en tête (sshd du VPS accepte `LANG` et `LC_*` du client ; `PermitUserEnvironment
no`) ; le rapport ne publie plus le texte des erreurs (lieu|type, empreinte, nombre, date) ; l'installateur refuse
une clé déjà présente sans la commande forcée. Vérifié sur le VPS : `python3`, `timeout`, `flock` présents ;
lignes `exitCode=NNN` dans `journalctl -u docker`.

## Vérifications en production (29/11, 11 h 25 UTC)

- Clé `opencop_health` (ed25519, empreinte `SHA256:t6j1QReIafvlD/0bpLMYe656qUjI6Wiz6OSH2Ky5Vyw`, privée sur le
  Mac seulement) ajoutée par `install-health-key.sh` : `authorized_keys` passe de 3 à 4 lignes, sha256 des
  542 octets existants identique avant/après ; sauvegarde `authorized_keys.bak-20261129-112202`.
- `ssh -i ~/.ssh/opencop_health debian@VPS 'id; ls /'` → le rapport JSON (3 s), aucune trace de `id` ni de `ls`.
- Redirection de port (`-N -L`) : aucune connexion ; pty refusé (« PTY allocation request failed ») ; accès
  habituel intact. Critères 3, 4, 5 remplis.

## Voie cloud : bloquée par la plateforme (documentation officielle, 29/11)

- Les environnements cloud n'ont **pas de coffre pour une clé privée** : les variables d'environnement et le
  setup script sont lisibles par quiconque utilise l'environnement, et l'interface déconseille d'y mettre des
  secrets. Les « network secrets » existent, mais seulement pour des requêtes **HTTP(S)** (jeton injecté par le
  proxy d'Anthropic, jamais visible dans la machine).
- Le SSH sortant (port 22) n'est pas documenté ; le trafic passe par un proxy HTTP/HTTPS.
- Conséquence : la clé SSH sert depuis le Mac ou tout poste de confiance, pas depuis une routine cloud.
  **Voie proposée** : exposer le même rapport en HTTPS (`/healthz/report`), protégé par un jeton posé comme
  network secret par Akim pour l'hôte `opencop.org` ; la partie « hôte » (codes de sortie, mémoire des conteneurs)
  écrite toutes les 10 min par une tâche cron de l'hôte dans `data/` (lecture par le site). À décider.

## Voie retenue pour le cloud : rapport HTTPS protégé par un jeton (décidée le 29/11)

Conception :
- **Hôte** : un fichier `/etc/cron.d/opencop-health` (nouveau fichier, rien d'existant modifié) lance
  `/home/debian/opencop-health.sh` toutes les 10 min et écrit sa sortie dans `data/health_host.json`
  (temporaire puis `mv`). Le répertoire `data/` est monté dans le conteneur du site.
- **Site** : `GET /healthz/report` ; jeton comparé par `hmac.compare_digest` à `COP_HEALTH_TOKEN` (`config.py`,
  architecture §7) dans l'en-tête `Authorization: Bearer` ; sans réglage → 404 ; jeton faux ou absent → 401 sans
  détail ; réponse `{"hote": <fichier, avec son âge>, "application": health.report()}` calculée dans un fil
  (page `def`), rien n'est écrit ; `NOT_INDEXED` + `ROBOTS` ; l'en-tête n'est jamais journalisé.
- **Jeton** : généré sur le Mac dans `~/.config/opencop/health_token` (600), ajouté à `deploy/.env` du VPS par
  `>>` sans être affiché ; Akim le copie une fois (`pbcopy`) dans un *network secret* de l'environnement cloud,
  hôte `opencop.org`, type Bearer : le proxy d'Anthropic l'ajoute aux requêtes, la machine cloud ne le voit jamais.
- **Routine cloud quotidienne** : lit `https://opencop.org/healthz/report`, applique les seuils, ouvre une issue
  GitHub `suite` (e-mail de GitHub à Akim) si quelque chose ne va pas ; ne déploie rien.

Critères :
7. `/healthz/report` : 404 sans réglage, 401 sans jeton ou avec un mauvais jeton (temps constant), 200 et JSON avec
   le bon ; aucune écriture ; rien de sensible (mêmes tests que `cop health`) ; page `def` (liste fermée des pages
   async) ; classée `NOT_INDEXED` et dans `ROBOTS`.
8. Fichier de l'hôte absent ou vieux de plus de 30 min : signalé dans la réponse (`hote.erreur` ou `hote.age_min`).
9. En production : `curl` sans jeton → 401 ; avec le jeton (lu depuis le fichier, jamais affiché) → 200 ; le
   fichier de l'hôte se renouvelle toutes les 10 min ; `/etc/cron.d` ne gagne qu'un fichier.

Revue de la voie HTTPS (`reviewer`, 29/11) : **non bloquant** ; comparaison à temps constant, 401 identique dans
tous les cas, jeton jamais journalisé (uvicorn sans en-têtes, Caddy retire `Authorization`), aucune écriture.
Corrigé : le cron n'accepte qu'un objet JSON et refuse la réponse « occupe ». Acceptés : pas de limitation de débit
sur le 401 (jeton de 43 caractères aléatoires) ; `data/` appartient à `debian` (vérifié sur le VPS).

Vérifications en production (29/11, 11 h 45 UTC, cf4efb6) : `/healthz/report` sans jeton → 401, mauvais jeton → 401,
bon jeton (passé par un fichier de configuration de curl, jamais affiché) → 200 avec `hote.age_min` 0, trois
conteneurs actifs, schéma à jour, chien de garde vide ; `robots.txt` l'exclut ; `/etc/cron.d` passe de
`e2scrub_all` à `e2scrub_all opencop-health` ; `data/health_host.json` écrit (644, debian). Routine cloud
« OpenCOP — surveillance cloud » (trig_01Y1RJdox1EY8HcxBg14jwtn), chaque jour 6 h 30 UTC, sans connecteurs.
Reste : le *network secret* (hôte `opencop.org`, Bearer) posé par Akim dans l'environnement cloud « Default ».

Premier passage de la routine cloud (29/11, 11 h 49 UTC, lancé à la main après la pose du jeton par Akim) :
rapport lu (200) avec le jeton injecté par le proxy. Corrigé dans la consigne : GitHub refuse la création
d'issues depuis le cloud (403) → alerte par notification au téléphone ; l'ancienne adresse est bloquée par le
proxy cloud (ne plus la tester) ; l'âge des frises n'est pas une anomalie (recalcul seulement quand les textes
changent : fausse alerte envoyée une fois lors de ce test).

Correctif du 29/11, 12 h UTC : le VPS n'a pas cron (paquet non installé ; les tâches de l'hôte sont des timers
systemd) : `/etc/cron.d/opencop-health` ne tournait jamais. Remplacé par `opencop-health.timer` /
`opencop-health.service` (`deploy/systemd/`, `scripts/install-health-timer.sh`) ; on n'installe pas cron (des
crontabs dormantes d'autres projets se réveilleraient). Vérifié : passage manuel réussi (`Result=success`),
fichier rafraîchi, prochain passage planifié 10 min plus tard, fichier cron retiré.
