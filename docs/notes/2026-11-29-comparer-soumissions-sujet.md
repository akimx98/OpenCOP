# 2026-11-29 — `comparer_soumissions` : jamais sans sujet

*Taille : M (sortie MCP) · Statut : livré (29/11), déploiement groupé avec la phase 4 · Décision d'Akim du 29/11 : « en principe, comparer_soumissions ne
devrait jamais être utilisé sans sujet ou dossier ou appels précis » puis « Oui, fais-le »*
*Fichiers concernés : `mcp_server.py` (`comparer_soumissions`), `soumissions.py` (nouveau `topic_choices`),
`clients/*-instructions.md`, skill `eu-position`, `docs/architecture.md`, tests*

## Problème

Appelé avec deux acteurs sans `dossier` ni `appel`, l'outil compare le dernier appel commun, quel qu'en soit le
thème, et à défaut d'appel commun la dernière soumission de chacun (deux questions différentes, simple
avertissement). Même chose pour « un acteur contre tout l'appel » (`b` absent) : sa dernière soumission, tout thème.
La description de l'outil, architecture.md et le skill `eu-position` présentent l'appel sans sujet comme normal ;
les consignes ChatGPT, Le Chat et générique ne disent rien.

## Faits

- `resolve_pair_info` (soumissions.py) : sans `dossier`, appel commun le plus récent, sinon dernières soumissions.
- `latest_doc(a, appel)` : sans `appel`, dernière soumission indexée de `a`.
- Déjà avec `dossier=` : protocole du plugin, skill `negotiation-update`, questions guidées du serveur.
- `/ask` et `/try` n'exposent pas l'outil (`demo.TOOLS`) : aucun effet.
- Production : `sub_comparisons` vide (mesuré le 29/11) : aucune comparaison existante à préserver.

## Conception

Sujet précis = `dossier`, ou `appel`, ou des `doc_id` (un document désigne déjà son appel). Sans sujet, l'outil ne
compare plus et renvoie `sujet_requis` (consigne : choisir d'après la question, sinon demander à l'utilisateur ;
jamais comparer sans sujet), avec les appels communs (les plus récents d'abord, 8 au plus) et les dossiers de ces
appels. `b` absent : appels et dossiers de `a`. Un groupe sans soumission propre : listes vides et renvoi vers
`dossiers` / `soumissions(groupe=…)`. Acteur inconnu (pas un groupe) : même erreur qu'avant (noms proches).
Inchangé : comportement avec `dossier` ou `appel`, étape 2 (`qualifications`), matrice (`acteurs` exige déjà
`dossier`).

## Critères d'acceptation

1. Sans `dossier` ni `appel`, avec au moins un acteur désigné par son nom : pas de texte, pas de comparaison, pas
   de lecture du cache ; `sujet_requis` + `appels_communs` + `dossiers` (test, paire et `b` absent).
2. `a`/`b` en `doc_id` : inchangé (test).
3. Avec `dossier` ou `appel` : inchangé (tests existants, adaptés seulement pour passer un sujet).
4. Description de l'outil, architecture.md (§ soumissions, tableau des outils), skill `eu-position`, consignes des
   trois clients : « toujours avec un dossier ou un appel » ; version du plugin passée (`sync_clients.py`).
5. Suite complète verte.

## Hors périmètre

Ajout de l'outil à `/ask` ; sujet en texte libre ; repli « dernières soumissions » à l'intérieur d'un dossier
(même thème : gardé, avec l'avertissement).

## Déploiement

`scripts/ship.sh --app` (site seul). Vérification : appel sans sujet (`sujet_requis`), puis avec `dossier=`.

## Revue

Tour 1 (`reviewer`, 29/11) : **non bloquant**, critères 1–5 remplis. Corrigés : `b` absent avec `dossier=` prenait
la dernière soumission de `a` tout thème (`latest_doc` restreint désormais au dossier, erreur sinon) ; document
inconnu mêlé à un nom d'acteur : erreur explicite au lieu de « aucune soumission pour « 123 » ». Accepté : un
document et un nom d'acteur fixent l'appel du document (erreur si l'acteur n'y a pas répondu, comme voulu).

## Vérification en production (29/11, après cf4efb6 déployé à 11 h 43 UTC)

- `comparer_soumissions("EU", "LMDC")` : `sujet_requis`, aucun texte ; 8 appels communs (le plus récent : 1552,
  transition juste — c'est lui qu'on aurait comparé sans rien dire avant ce changement ; 1514 parmi eux) et 6 dossiers
  (atténuation, transition juste, adaptation, riposte et commerce, technologie, transparence).
- `comparer_soumissions("EU", "LMDC", dossier="adaptation")` : appel 1514 (feuille de route de Bakou), les deux
  textes et la consigne, 5 autres appels communs du dossier listés, écart de dates de 71 jours signalé.
