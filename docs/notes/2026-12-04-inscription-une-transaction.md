# 2026-12-04 — Inscription : compte, profil et mot de passe en une seule transaction

*Taille : M (authentification) · Statut : livré (voir commit) · Issue : #27*
*Fichiers concernés : `auth.py` (`signup`, `create_user`, `_insert_user`, `set_password`, `_password_value`),
`tests/test_lenteur.py`*

## Problème

`auth.signup` écrit en trois transactions : `create_user` (INSERT + commit), puis organisation / source / langue /
profil (commit), puis `set_password` (commit). Si la deuxième ou la troisième échoue (verrou SQLite au-delà de
`busy_timeout`, arrêt du conteneur), le compte existe sans mot de passe et sans `source` : l'utilisateur voit une
erreur, puis « adresse déjà inscrite » s'il réessaie, et doit passer par « mot de passe oublié ». Un compte sans
`source` n'est pas non plus reconnu comme invité (`delete_guest`, `GUEST_SOURCES`).

## Faits mesurés

| Fait | Valeur | Comment mesuré |
|---|---|---|
| Comptes `inscription` en production | 7, tous avec mot de passe ; 10 `invitation` sans mot de passe (attendu) ; aucun compte orphelin attribuable à ce défaut | `users` groupé par `source`, `password_hash IS NULL`, base en lecture seule, 04/12 |
| Écritures de `signup` | 3 commits successifs (`create_user`, UPDATE du profil, `set_password`) | lecture de `auth.py` |
| scrypt | calculé dans `set_password`, donc entre deux transactions | lecture de `auth.py` |

## Modes de panne

| Composant | Panne possible | Aujourd'hui | Après le changement |
|---|---|---|---|
| Inscription libre | échec après la création du compte | compte sans mot de passe ni source | rien n'est écrit ; l'utilisateur peut réessayer |
| Inscription sur invitation | échec après la création du compte | compte sans source ni organisation | rien n'est écrit |
| Transaction tenue pendant scrypt | verrou d'écriture tenu ≈ 50–100 ms de plus | — | scrypt calculé avant d'ouvrir la transaction |
| Adresse créée entre-temps (autre processus) | IntegrityError | « exists », transaction refermée (test existant) | inchangé |

## Critères d'acceptation

1. `signup` écrit le compte, son profil (organisation, source, langue, profil) et, en inscription libre, son mot de
   passe dans **une seule** transaction ; une erreur pendant cette transaction n'écrit rien et ne laisse aucune
   transaction ouverte (test : échec simulé sur l'UPDATE du profil → aucune ligne `users`, `in_transaction` faux).
2. Le hachage scrypt est calculé avant l'ouverture de la transaction.
3. `create_user` et `set_password` gardent leur comportement (commit inclus) pour leurs autres appelants.
4. Tests existants d'inscription (double inscription simultanée, adresse créée ailleurs, invitation) verts ; suite
   complète verte.

## Conception

`_insert_user` (INSERT sans commit) est extrait de `create_user`, qui l'appelle puis valide ; `_password_value`
(scrypt) est extrait de `set_password`. `signup` calcule le hachage, puis `with conn:` : INSERT + un seul UPDATE
(profil et mot de passe) ; `with` valide ou annule. Rejeté : réparer le compte orphelin après coup (plus de code,
même résultat moins sûr).
Hors périmètre : #25 (`_login_lock` tenu pendant l'attente d'un verrou), #26.

## Déploiement

`scripts/ship.sh` (aucune migration). Vérifier ensuite : `/healthz/deep`, page d'inscription en 200. Pas
d'inscription de test en production (ce serait un faux compte). Retour arrière : `scripts/ship.sh --rollback`.

## Revue
Tour 1 (`reviewer`, Sonnet) : déployable, aucun bloquant ; critères 1 à 4 conformes (`with conn` sur `db._Connexion`
valide ou annule, IntegrityError rattrapée après l'annulation, invitations sans mot de passe comme avant). Mineur non
retenu : le test simule l'échec sur l'UPDATE, pas au commit (`with conn` annule sur toute exception).
