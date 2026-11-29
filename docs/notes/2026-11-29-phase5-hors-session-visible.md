# 2026-11-29 — Phase 5 : ce que voit l'utilisateur hors session

*Taille : M (textes visibles, sur décision d'Akim) · Statut : livré (29/11) · Programme :
[revue d'architecture](2026-11-27-revue-architecture.md) §7*
*Fichiers concernés : gabarits (`templates/*.html`), `i18n.py`, `web.py` (contexte des gabarits), `mcp_server.py`
(outils `programme`, `pavillons`), `telegram.py` (aide), tests*

## Problème

Depuis la phase 0 (hors session, `COP_SESSION=0`), Telegram n'envoie plus rien aux utilisateurs (décision d'Akim
du 27/11), mais le site propose et promet encore des alertes Telegram. Le programme et les pavillons de la COP31
(terminée le 20/11) sont présentés comme actuels. Décisions d'Akim (§7 de la revue) : 2 « couper Telegram sauf
alertes qui méritent de passer par moi, plus rien sur la COP » ; 4 « COP31 terminée » sur programme et pavillons.

## Critères d'acceptation

1. Hors session seulement (`config.SESSION` faux) ; en session, rendu strictement inchangé (test sur chaque
   gabarit touché, les deux modes).
2. Page « Plan my day » (`/plan`) : un bandeau en tête, FR et EN, disant que la COP31 (Antalya, 9–20 novembre 2026)
   est terminée et que le programme reste consultable pour mémoire. Outils MCP `programme` et `pavillons` : un champ
   `note` court au même sens dans leur réponse (les LLM clients le relaient). Aucune donnée retirée.
3. Partout où le site **propose ou promet** des alertes Telegram (accueil, pages par public, « Mes sujets »,
   compte, connexion d'un LLM, aide du bot si elle s'affiche encore) : une mention courte, FR et EN, que les alertes
   Telegram sont suspendues entre deux sessions de négociation et que les nouveautés restent sur « My topics » et
   par le connecteur. On ne retire ni le formulaire de liaison ni les réglages (ils resservent à la prochaine
   session).
4. Textes courts, sobres, cohérents avec le ton du site ; une seule formulation par idée, définie une fois dans
   `i18n.py` (ou l'équivalent du dépôt) et réutilisée.
5. Inventaire, dans le compte rendu, de **chaque** texte ajouté (FR et EN) et de chaque endroit : Akim peut les
   reformuler (les textes relèvent de lui).
6. architecture.md §10 si une page publique change de présentation ; suite complète verte.

## Hors périmètre

Changer les parcours, retirer des pages, modifier la démo, renommer le service.

## Déploiement

`scripts/ship.sh --app` (site seul). Vérification : `/plan`, `/`, `/topics` (connecté : non vérifiable sans compte
→ test), réponse de l'outil `programme`.

## Revue

Tour 1 (`reviewer`, 29/11) : **non bloquant**, critères 1–4 et 6 remplis. Corrigés : doublon sur les pages par
public, mention de « Mes sujets » remontée sous l'introduction, mention ajoutée sous l'introduction de
`/how-it-works`. Laissés tels quels : schéma de `/how-it-works` (« Alertes — Telegram, site… »), sous-titre de
l'accueil, `privacy.html` (description des traitements).

## Textes ajoutés (Akim peut les reformuler : `i18n.py`, `COP_FINIE` et `TG_PAUSE`)

- `COP_FINIE` — FR « La COP31 (Antalya, 9–20 novembre 2026) est terminée. Ce programme reste consultable pour
  mémoire. » / EN « COP31 (Antalya, 9–20 November 2026) has ended. This programme is kept for reference. » —
  bandeau de `/plan` ; champ `note` des outils MCP `programme` et `pavillons` (anglais).
- `TG_PAUSE` — FR « Les alertes Telegram sont suspendues entre deux sessions de négociation. Les nouveautés de vos
  sujets restent sur « Mes sujets » et par le connecteur. » / EN « Telegram alerts are paused between negotiation
  sessions. New items on your topics stay on My topics and through the connector. » — accueil (carte « Être
  alerté », étape Telegram connecté), pages par public, `/topics`, `/account`, `/about`, `/how-it-works`, aide du
  bot.
