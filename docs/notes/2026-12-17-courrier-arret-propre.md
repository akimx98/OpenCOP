# 2026-12-17 — Courrier : arrêt propre du serveur SMTP sur SIGTERM

*Taille : M (signaux, petite) · Statut : livré (17/12)*
*Fichiers concernés : `mailin.py` (`serve`, `_install_stop_handler`), `tests/test_courrier_arret.py`*

## Problème

À chaque déploiement, Docker attend 10 s puis tue de force (SIGKILL) le conteneur `cop31-mail-1` : le serveur
SMTP (`cop mail-server`, Python en PID 1) n'a aucun gestionnaire de SIGTERM, que Python ignore alors en PID 1
(piège déjà listé dans PITFALLS, « Processus, Docker, signaux »). Le site et le worker en ont un. Constaté par la
surveillance du 17/12.

Effet pour les utilisateurs : aucun mesuré (l'écriture d'une lettre est atomique, `.tmp` puis renommage ; une
lettre non acquittée est renvoyée par l'expéditeur). Effet d'exploitation : 10 s de plus par déploiement, une
session SMTP en cours coupée net au lieu d'être fermée, un arrêt « tué » qui ressemble à une panne dans le
journal de Docker.

## Faits mesurés

| Fait | Valeur | Comment mesuré |
|---|---|---|
| signaux interceptés par le PID 1, mail | `SigCgt 0000000100000002` (SIGINT seulement, pas SIGTERM = bit 0x4000) | `/proc/1/status` dans le conteneur, 17/12 |
| idem, app et worker | `SigCgt 0000000100004002` (SIGTERM intercepté) | idem |
| arrêts forcés « failed to exit within 10s of signal 15 » | 14/12, 15/12, 16/12 (×2), un par déploiement | `journalctl -u docker` depuis le 10/12 |
| délai d'arrêt du service mail | 10 s (défaut ; pas de `stop_grace_period`) ; app 30 s, worker 45 s | `deploy/docker-compose.yml` |
| fichiers `.tmp` orphelins dans `data/mail` | 0 | `find data/mail -name '.*.tmp'`, 17/12 |
| `Controller.stop()` d'aiosmtpd | `call_soon_threadsafe(cancel_tasks)` puis `join()` du fil de la boucle | `aiosmtpd/controller.py` l. 307–316 |

## Modes de panne

| Composant | Panne possible | Aujourd'hui | Après le changement |
|---|---|---|---|
| arrêt demandé | SIGTERM ignoré | SIGKILL après 10 s | sortie propre (`ctl.stop()`), code 0, en < 2 s |
| lettre en cours d'écriture | coupée au milieu | `.tmp` orphelin possible, non acquittée | l'écriture (synchrone dans le fil de la boucle) se termine avant `cancel_tasks` ; sinon non acquittée, renvoyée |
| `ctl.stop()` bloqué | arrêt jamais fini | — | Docker garde son SIGKILL à 10 s : pas pire qu'aujourd'hui |
| gestionnaire posé hors du fil principal | `ValueError` de `signal.signal` | — | posé seulement depuis le fil principal |

## Critères d'acceptation

1. `cop mail-server` lancé en sous-processus, puis SIGTERM : le processus se termine en moins de 5 s avec le
   code 0 (test qui échoue sans le correctif).
2. Le port SMTP est refermé à l'arrêt (`ctl.stop()` appelé) : le test vérifie qu'une connexion au port échoue
   après la sortie.
3. Aucun autre comportement du serveur ne change (routage, écriture atomique, filtre des IP) ; suite de tests verte.
4. En production après déploiement : `SigCgt` du PID 1 de `cop31-mail-1` contient SIGTERM (bit 0x4000) ; au
   déploiement suivant, plus de « failed to exit within 10s » pour ce conteneur.

## Conception

Options : (a) `stop_signal: SIGINT` dans le compose (Python lève `KeyboardInterrupt`, le `finally` arrête le
contrôleur) ; (b) `init: true` (tini) ; (c) gestionnaire explicite dans `serve`. → (c) : même règle que le
worker et le site (PITFALLS : « gestionnaire explicite »), testable sans Docker, sans toucher au compose. Le
gestionnaire lève `SystemExit(0)` dans le fil principal (qui dort dans `time.sleep`) : le `finally` existant
appelle `ctl.stop()`. Pas de `os._exit` : il sauterait `ctl.stop()`.

Hors périmètre : #7 (marqueurs `mail/en_cours` et reprise côté worker) ; le serveur mail n'a pas de marqueur
« arrêt propre » pour le chien de garde (il n'en a jamais eu).

## Déploiement

`scripts/ship.sh` (recrée les trois services). Après : `SigCgt` du PID 1 de `cop31-mail-1` ; `docker logs` du
mail sans erreur ; le critère 4 (plus d'arrêt forcé) se vérifie au déploiement suivant par
`journalctl -u docker | grep "failed to exit"`. Retour arrière : `scripts/ship.sh --rollback`.

## Revue

Tour 1 (relecteur neuf, Sonnet) : **vert**, aucun bloquant. Remarques : le test attendait 0,2 s après l'annonce,
imprimée avant la pose du gestionnaire (faux échec possible sur machine lente) → acceptée : l'annonce est imprimée
après `_install_stop_handler()`, plus d'attente dans le test. Fenêtre de quelques ms entre `ctl.start()` et la pose
du gestionnaire (SIGTERM ignoré en PID 1, comme avant) et second SIGTERM pendant `ctl.stop()` (fil démon, sortie
propre) : sans conséquence, non traitées.

## Suites

Aucune.

## Promotion (à la livraison)

- [x] pièges → PITFALLS (entrée « PID 1 » complétée : les trois services)
- [x] statut « livré » ici et dans l'index
