# 2026-12-14 — Dépôt MCP : date et titre corrigés par le worker, plus par le site

*Taille : M · Statut : livré (14/12)*
*Fichiers concernés : `mcp_server.py` (`verify_deposit`, `_deposer_url`), `ingest.py` (`_index_document`, `_fields`),
nouveau `depot.py`, `tests/test_outils_mcp.py`, `tests/test_un_ecrivain.py`* · issue #31

## Problème

`deposer_url` (outil MCP, processus du site) attend que le worker indexe le document déposé, puis
`verify_deposit` **écrit depuis le site** : `documents.published` (date lue dans le document) et, si le titre saisi
porte une date contredite par le document, `ingest._set_title` (titre + réécriture de `passages_fts` pour tous les
passages). Contraire au principe « un écrivain par donnée » (phase 1, note 2026-11-27-phase1-un-ecrivain.md) :
le site et le fil d'indexation du worker peuvent écrire la même ligne ; l'écriture du site se fait hors de
`ingest._write_lock` du worker (autre processus) et peut attendre jusqu'à 30 s le verrou SQLite.

Deux défauts de comportement en découlent :
- dépôt d'un document **déjà connu** (même empreinte, `nouveau: false`) : le site réécrit la date et parfois le
  titre d'un document qu'il n'a pas créé (venu d'une autre source) ;
- indexation plus longue que l'attente (90 s, PDF lourds) : aucune vérification, la date n'est jamais posée.

## Faits mesurés

| Fait | Valeur | Comment mesuré |
|---|---|---|
| documents déposés par `deposer_url` | 40, du 13/11 au 23/11, tous `indexed` ; 3 avec une date | base de prod (lecture seule), 14/12 |
| appels de l'outil | 16 dans `usage_events` | idem |
| clés `meta` `depot*` | 0 | idem |
| colonne `documents.note` | affichée sur la page du document (`doc.html`) : inutilisable comme mémoire interne | `templates/doc.html:14` |
| titre avant indexation d'un dépôt MCP | = titre saisi (`register` : `meta["title"]`), sinon NULL | `ingest.register` |

## Modes de panne

| Composant | Panne possible | Aujourd'hui | Après |
|---|---|---|---|
| site | écriture concurrente du worker sur la même ligne / FTS | possible (rare) | le site n'écrit plus rien |
| worker | arrêt brutal pendant l'indexation | transaction annulée, document `pending`, repris | idem : correction dans la même transaction que le statut `indexed` |
| dépôt d'un document connu | métadonnées d'un autre document écrasées | oui | non : rien n'est réécrit, le rapport ne prétend aucune correction |
| indexation > 90 s | date jamais posée | oui | posée par le worker quand il indexe |

## Critères d'acceptation

1. Le site n'écrit plus rien dans `deposer_url` après l'enregistrement : `verify_deposit` fonctionne sur une
   connexion **en lecture seule** (`mode=ro`) (test) ; `ingest._set_title` et `ingest.fix_titles` sont dans
   `WORKER_ONLY` (test existant `test_fonctions_du_worker_interdites_au_site`).
2. Dépôt MCP neuf (`source_id='depot-mcp'`) : le worker pose `published` = date lue, et remplace la date du titre
   saisi contredite par le document, **dans la transaction qui passe le document en `indexed`** ; le titre corrigé
   est aussi celui de `passages_fts` (test : `passages_fts.title` = `documents.title`).
3. La sortie de `deposer_url` pour un dépôt neuf indexé dans l'attente est inchangée : mêmes clés, mêmes textes
   d'écart (test existant `test_deposer_url_checks_date_and_title` vert sans modification de ses assertions).
4. Dépôt d'un document déjà connu : ni `published` ni `title` ne changent ; le rapport ne contient ni « replaced »
   ni « title corrected » (test).
5. Les autres sources ne sont pas touchées : la correction ne s'applique qu'à `depot-mcp` (test : document d'une
   autre source avec une date dans le titre, titre inchangé).
6. Le site et le worker lisent la date avec la même fonction sur le même texte (texte relu des passages, regroupés
   par page) : la date du rapport est celle écrite en base.
7. Suite de tests complète verte.

## Conception

- **Nouveau module `depot.py`** (pur, sans base) : `pages_from_chunks` (texte par page, dans l'ordre), `date_read`
  (`extract.detect_date`), `typed_date` (`extract.parse_date`), `fix_title(titre, date)` (regex `_DATE_IN_TEXT`
  déplacée de `mcp_server`). Utilisé par le worker (écrit) et le site (rapport).
- **Worker** (`ingest._index_document`) : pour `depot-mcp`, sous le verrou, sur la ligne relue : titre d'entrée de
  `_fields` = `fix_title(doc.title, date)` (le préfixe de cote éventuel s'applique donc aussi au titre corrigé,
  alors que le site l'écrasait) ; `published` = date lue (si lue) dans le même `UPDATE`.
- **Site** (`verify_deposit(conn, doc_id, titre, before)`) : lecture seule. `before` = ligne lue juste après
  `register_bytes`. « publication date … replaced » seulement si `published` a réellement changé ; « title
  corrected » seulement si le document est neuf et que le titre retenu ne porte plus la date saisie. Les écarts
  en lecture (« no readable date », « does not resemble ») restent.
- Options écartées : file d'attente en `meta` (clé, écrivain, nettoyage : plus lourd pour un outil appelé 16 fois) ;
  colonne nouvelle (migration pour rien) ; `documents.note` (visible des utilisateurs).

Hors périmètre : dépôts par le tableau de bord et Telegram (aucune vérification aujourd'hui, inchangé) ; textes
renvoyés à l'utilisateur (aucun nouveau texte) ; réindexation des 40 dépôts existants.

## Déploiement

`scripts/ship.sh`. Aucune migration, aucun effet au démarrage. Retour arrière : `ship.sh --rollback`.
Vérification après coup : `cop migrate --check`, `/healthz/deep`, journaux sans Traceback ; aucun dépôt réel à
provoquer (ce serait ajouter un document au corpus public).

## Revue

Tour 1 (agent `reviewer`, Sonnet) : **vert**, critères 1 à 7 conformes, aucun bloquant. Constats mineurs acceptés
sans changement de code : le titre retenu d'un dépôt portant une cote garde désormais le préfixe de cote (voulu,
cf. Conception) ; course théorique sur `before` sans effet (un dépôt neuf n'a pas de date avant indexation) ;
test du critère 5 jugé faible mais la garde est correcte.

## Suites

- `published=COALESCE(?, published)` remplace à chaque réindexation d'un dépôt `depot-mcp` une date qu'on aurait
  saisie à la main : aucun chemin ne le fait aujourd'hui (comportement identique à l'ancien code du site) ; pas
  d'issue.

## Promotion (à la livraison)

- [x] faits → architecture (§ indexation : dépôt corrigé par le worker) ; pas de piège nouveau (règle déjà dans
  PITFALLS : « un écrivain par donnée »)
- [x] suites → aucune issue
- [x] statut « livré » ici et dans l'index
