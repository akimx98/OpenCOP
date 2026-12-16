# 2026-12-16 — Panne durable de l'API d'IA : alerte aux administrateurs, même hors session

*Taille : M (chien de garde, sorties Telegram aux administrateurs) · Statut : livré (16/12) · Issue : #40*
*Fichiers concernés : `embed.py` (`embed_pending`, `encode`, `_refused`), `watchdog.py` (`issues`, `check`), `db.py`
(`META_OWNERS`), `tests/test_alerte_ia.py`*

## Problème

La clé OpenAI a expiré le 15/12/2026 à 09:20 UTC. Questions du site en échec, recherche réduite aux mots-clés, jusqu'au
remplacement de la clé le 16/12 vers 22:30 UTC. **Aucune alerte n'est partie** ; `/healthz/deep` ne disait rien. Seule
la surveillance quotidienne, sur le Mac, l'a vu ; elle n'a pas abouti le 11/12 ni tourné le 12/12.

## Faits mesurés

| Fait | Valeur | Comment mesuré |
|---|---|---|
| Durée de la panne | ≈ 37 h (15/12 09:20 → 16/12 22:30 UTC) | `error_events`, relance des conteneurs |
| Erreurs comptées, alertes envoyées | 1 658 ; 0 (`sent_at` vide le 16/12 au matin) | `error_events`, clé `worker : embeddings` |
| Cause du silence | `COP_SESSION=0` : `monitor.report` n'envoie que l'`urgent` ; aucun contrôle de l'API dans `watchdog.issues` | lecture du code |
| Cadence des échecs du worker | ≈ 1 par 80 s tant qu'un passage attend son vecteur (1 115 en 25 h) | `error_events` |
| Passages en attente pendant la panne | 40 (4 documents) le matin, 133 (8) le soir | requête de `_embed_pending` |
| Destinataires | 1 administrateur, relié à Telegram, avec e-mail | `users` |

Hypothèse non vérifiée : un quota épuisé arrive en 429 avec `code = insufficient_quota` (documentation d'OpenAI ; jamais
vu en production).

## Modes de panne

| Composant | Panne possible | Aujourd'hui | Après |
|---|---|---|---|
| Clé | expirée, révoquée (401, 403) | compté en silence | un message par jour, puis « Rétabli » |
| Compte | quota épuisé | compté en silence | idem |
| API | coupure passagère (5xx, réseau, 429 de débit) | compté | inchangé : pas de message |
| Worker | passages jamais en attente : clé morte non constatée | — | inchangé : constaté au premier document suivant |
| Alerte | base verrouillée pendant l'écriture de l'état | — | réessayé au tour suivant (≈ 1 min) |

## Critères d'acceptation

1. `embed_pending` refusé (4xx définitif de `_definitive`, ou 429 `insufficient_quota`) : date du **premier** refus notée
   dans `meta` (`embed_refus`), jamais repoussée par les suivants. L'exception remonte comme avant.
2. Erreur passagère (5xx, réseau, 429 de débit) : état inchangé (ni créé, ni effacé).
3. Premier lot vectorisé avec succès : état effacé. Sans passage en attente : état inchangé (rien n'est prouvé).
4. Refus depuis plus de 30 min : problème `ia`, niveau `degrade`, dans `watchdog.issues` ; avant 30 min : rien.
5. Hors session, `ia` part aux administrateurs (Telegram, à défaut e-mail) : un message, rappel au plus une fois par 24 h,
   puis un « Rétabli ». Les autres problèmes dégradés restent muets hors session.
6. `/healthz/deep` reste en 200 (le site répond) et cite `ia` dans `degrade`.
7. Ni l'état ni le message ne reprennent le texte d'erreur de l'API (il peut citer un morceau de clé) : type
   d'exception et code HTTP seulement.
8. Un seul écrivain : `embed_refus` déclarée à `embed` dans `db.META_OWNERS`, écrite sous `embed_lock`.
9. Quota épuisé : aucun réessai (`encode`), comme une clé expirée ; 429 de débit : réessayé comme avant (ajouté après la
   revue, testé dans `tests/test_embed_erreur.py`).
10. Aucun message aux utilisateurs, aucun texte du site modifié ; suite de tests complète verte.

## Conception

Une erreur ne dit pas quand la panne a commencé ni si elle est finie ; un **état** posé au premier refus et effacé au
premier succès le dit. Le worker est le bon témoin : il appelle l'API à chaque tour tant qu'un passage attend.

- Niveau `degrade` avec `urgent: True`, plutôt que `bloquant` : `bloquant` rappellerait toutes les 30 min (48 messages
  par jour pour un problème que seul Akim peut régler) et mettrait `/healthz/deep` en 503 alors que le site répond.
- Conforme à la décision d'Akim du 27/11 (« couper Telegram sauf les alertes qui méritent de passer par moi ») : une clé
  ou un quota ne peut être réglé que par lui.

Hors périmètre : `monitor.check_answers`, réessais de `llm.json_call`, textes d'erreur du site, date d'expiration des clés.

## Déploiement

`scripts/ship.sh`. Premier démarrage : aucun état, aucune alerte attendue. Retour arrière : `ship.sh --rollback` (la clé
`meta` est ignorée par l'ancien code). Vérifications : `cop smoke` ; `/healthz/deep` sans `ia` ; `embed_refus` absente ou
vide ; aucun message envoyé. Le message réel ne peut être vérifié en production sans couper la clé : couvert par les tests.

## Revue

Tour 1 (`reviewer`, Sonnet) : **déployable**, critères remplis, aucune régression. Deux remarques mineures :
- quota épuisé réessayé 4 fois, soit ≈ 15 s d'attente par recherche : corrigé après la revue (critère 9, une ligne) ;
- `pavillons.embed_pending` ne pose ni n'efface l'état : sans effet, le worker appelle l'API à chaque tour. Pas d'issue.

## Suites

—
