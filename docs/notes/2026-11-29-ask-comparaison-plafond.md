# 2026-11-29 — `/ask` : comparaison de soumissions et coupe des réponses d'outils relevée

*Taille : M (coûts LLM, démo publique) · Statut : livré (29/11) · Décision d'Akim du 29/11 : « Oui, les deux »*
*Fichiers concernés : `demo.py` (`TOOLS`, `HIDDEN`, `MAX_TOOL_CHARS`, `call_tool`, `SYSTEM`, boucle `ask`),
`tests/test_demo.py`, `docs/architecture.md`*

## Faits mesurés (production, 29/11, lecture seule)

- 38 réponses publiques (18–24/11) : 0,073 $ en moyenne, p90 0,11 $, max 0,31 $ ; 6,4 appels d'outils par
  question, une seule à 14.
- Taille des réponses d'outils telles que `/ask` les reçoit (`demo.call_tool`) : recherche 12 100 ; soumission UE
  10 700, LMDC 15 000 ; `soumissions(dossier="adaptation")` 21 700 ; `positions(dossier="adaptation")` 52 800 ;
  `comparer_soumissions("EU","LMDC",dossier="adaptation")` 26 400 ; sans sujet 2 900. Coupe actuelle : 14 000
  (coupe brute du JSON).
- Modèle `gpt-6.1-terra` : 1 $ / 5 $ le million de jetons ; contexte renvoyé à chaque tour (`previous_response_id`).

## Conception

- `MAX_TOOL_CHARS` 14 000 → 40 000 par réponse d'outil, et **plafond par question** de 120 000 caractères de
  réponses d'outils en tout (au-delà : réponse remplacée par « limite atteinte, réponds avec ce que tu as »),
  pour borner le pire cas (avant : 14 × 14 000 = 196 000).
- `comparer_soumissions` dans `TOOLS`, en lecture seule : paramètre `qualifications` masqué (`HIDDEN`), donc
  aucune écriture dans `sub_comparisons` ; la `consigne` renvoyée est remplacée dans `call_tool` par une consigne
  « compare dans ta réponse, citations exactes, aide à l'analyse » ; consigne système : toujours avec `dossier` ou
  `appel`. Les passages portent `passage_id` sous un objet à `doc_id` : sources numérotées et citations vérifiées
  comme pour les autres outils.

## Modes de panne

| Cas | Effet | Parade |
|---|---|---|
| Le modèle tente l'étape 2 | `qualifications` ignoré, il relit les textes | paramètre absent du schéma ; consigne remplacée |
| Question qui enchaîne de gros résultats | coût par question plus élevé | plafond de 120 000 par question ; plafonds journaliers inchangés |
| Document restreint | — | utilisateur de démo sans accès restreint (inchangé) |

## Critères d'acceptation

1. `comparer_soumissions` exposé à `/ask` sans le paramètre `qualifications` ; un appel avec `qualifications`
   n'écrit rien dans `sub_comparisons` (test).
2. La réponse de l'outil dans `/ask` ne contient plus la consigne d'étape 2 (`qualifications`) (test).
3. Réponse d'outil coupée à 40 000 ; total par question borné à 120 000 (test).
4. architecture.md (démo) à jour ; suite complète verte.
5. En production : une question « UE contre LMDC sur l'adaptation » sur `/ask` répond avec des citations vérifiées
   des deux soumissions ; coût relevé.

## Hors périmètre

Plafonds journaliers ; modèle ; autres outils.

## Revue

Tour 1 (`reviewer`, 29/11) : **déployable**, critères 1–4 remplis ; aucune voie d'écriture vers `sub_comparisons`.
Corrigés : `suite` et `methode` (b absent, groupe par ses membres, cache) renvoyaient encore vers l'étape 2 →
réécrits dans `demo._demo_compare` ; soumissions lues sans titre, cote, niveau ni auteur (sources muettes sous la
réponse) → complétés depuis `documents` (publics seulement, sinon « not available »). Acceptés : description de
l'outil qui mentionne encore l'étape 2 (paramètre absent du schéma) ; une comparaison en cache n'a pas de
`passage_id` (citations du cache non rattachées à une source) ; pire cas de coût calculé en baisse (≈ 0,40 $ →
≈ 0,27 $), cas courant en hausse, à mesurer avec le critère 5 ; un tour d'outils perdu si le total tombe pile à
120 000.

## Vérification en production

Premier essai (8a79345, question « UE contre LMDC sur la feuille de route de Bakou ») : **échec**. Le modèle a passé
`dossier="Baku adaptation roadmap"`, inconnu ; l'outil a renvoyé l'erreur et la liste des dossiers, le modèle n'a
pas réessayé et a répondu « non trouvé » (0,02 $). Corrigé : alias `bar`, « baku adaptation roadmap », « feuille de
route de bakou » pour `adaptation` ; dossier non reconnu → l'erreur plus les appels et dossiers communs
(`topic_choices`) ; consigne de la démo : réessayer avec un slug listé, jamais « non trouvé » après un échec de
résolution.

Second essai (a29a3d0, même question, mode admin) : **réussi**. `comparer_soumissions` résout désormais « Baku
adaptation roadmap » → appel 1514 ; réponse en quatre divergences (architecture, financement, niveaux de
réchauffement, participation) et un point commun, 7 citations vérifiées mot pour mot, sources nommées
(UNFCCC-SUB/12615 UE, UNFCCC-SUB/13085 LMDC, niveau 2) ; coût 0,050 $ (5 appels d'outils).

## Suites

- `soumissions.client_text` ne filtre pas `access` (soumissions CCNUCC publiques : pas de fuite démontrée).
