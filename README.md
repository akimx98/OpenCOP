# OpenCOP

**Follow the UN climate negotiations directly in the texts.** OpenCOP is a free and open-source tool that gathers
draft decisions and their successive versions, adopted decisions, and the positions of countries and groups into
one verifiable corpus, and makes it usable from a website, from your AI assistant (MCP) and from Telegram.

- Website: **https://opencop.org**
- Independent project, not affiliated with the UNFCCC, the COP Presidency or any delegation. Free, no ads.
- Code under the MIT licence ([LICENSE](LICENSE)).

The first edition covers **COP31** (Antalya, 9–20 November 2026); the corpus stays online. OpenCOP was created by
Akim Viennet and Alix de Thoisy to help small delegations, NGOs and civil-society observers get past the technical
barrier of the negotiations: understand what is being negotiated, build and defend their advocacy.

## What you can do with it

- **Search and read the corpus** ([database](https://opencop.org/database)): every document is split into citable
  passages, with a link to the official source and a SHA-256 receipt of the file as downloaded.
- **See what changed between two versions of a draft**: paragraph by paragraph, brackets and options, shifts in
  wording (*shall* → *should*), and how a notion (1.5 °C, transition away from fossil fuels…) evolved across versions.
- **Know who wants what**: positions of Parties and groups taken from reports of the sessions, official
  submissions to the UNFCCC, membership of negotiating groups.
- **Plan your day**: official meetings, side events and pavilion programmes filtered by your topics.
- **Get alerts** on your topics (keywords or negotiation tracks) on Telegram, plus a digest at 7:00 and 19:00 (no AI).
- **Connect an LLM** ([connect](https://opencop.org/connect)): a free account gives a personal MCP connector address
  for Claude, ChatGPT or Le Chat; the tools return exact passages to quote.

### Reliability levels

Every document carries a level, and every answer says which level each statement comes from:

| Level | Nature | Examples |
|---|---|---|
| 1 | Adopted text | UNFCCC, Paris Agreement, COP/CMA decisions, EU law |
| 2 | Official, not adopted | draft texts (with version), NDCs, a Party's submission |
| 3 | Science and data | IPCC, UNEP, Our World in Data |
| 4 | Reference report | Earth Negotiations Bulletin, Carbon Brief, newsletters |
| 5 | Actor's position | press releases, observer submissions: never proof |

Rules given to every connected LLM: nothing factual without a quoted passage; a draft always carries its version,
its date and "not adopted"; nothing found → say so.

## Using it with an AI assistant

1. Create a free account on https://opencop.org and open **Connect an LLM** to get your personal MCP address
   (`https://opencop.org/u/<token>/mcp`).
2. Add it as a connector in Claude, ChatGPT or Le Chat (step-by-step instructions on the same page).
3. Optional, for Claude: install the skills (fact-check, negotiation update, decode a text, daily brief, plan my
   day…). In Claude Code:

   ```
   /plugin marketplace add akimx98/OpenCOP
   /plugin install cop31@cop31
   ```

   For claude.ai, download the skills from the Connect page. Instructions to paste into ChatGPT or Le Chat are in
   [clients/](clients/).

**MCP tools**: `rechercher` (hybrid search), `lire_passage`, `document`, `comparer_versions`,
`historique_formulation`, `crochets` (bracketed text), `nouveautes`, `donnees` (emissions), `glossaire`,
`dossiers` / `dossier` (negotiation tracks), `positions`, `soumissions`, `comparer_soumissions`, `groupes`,
`programme`, `pavillons`, `mes_sujets`, `suivre`, `deposer_url`, `etat_corpus`. Tool names are in French; tools
accept and answer in English. Guided methods (MCP prompts): `point_negociation`, `position_pays`,
`preparer_rencontre`, `plaidoyer`, `decouvrir_sujet`, `quoi_de_neuf`.

## How it works

```
public sources (UN ODS, UNFCCC submissions portal, EUR-Lex, Council of the EU, IPCC, UNEP, ENB, Carbon Brief,
cop31.tr, Our World in Data…) + newsletters received by e-mail
   │  worker: document watch, live negotiations (texts, positions), submissions, groups, pavilions
   ▼
data/cop.sqlite3   one SQLite database: documents, passages (FTS5), vectors, users, topics, alerts
   │
   ├── website        /                 home, connect an LLM, plan my day, my topics, database, about
   ├── MCP            /u/<token>/mcp    Claude (plugin in clients/claude-plugin), ChatGPT, Le Chat
   └── Telegram bot   alerts on your topics, digest at 7:00 and 19:00, quick search
```

- Python, Starlette, the MCP Python SDK, SQLite (FTS5 + in-memory vectors, `text-embedding-3-small`).
- Anti-bot protections are **never** bypassed: UNFCCC documents come through the UN Official Document System;
  what remains blocked is uploaded by hand.
- Internal documents (restricted) are never sent to an embeddings API or a language model, and never shown in
  Telegram.
- Runs on a small shared VPS with three Docker containers: `app` (website + MCP), `worker` (scheduled tasks,
  Telegram bot), `mail` (incoming newsletters).

Reference documentation (in French): [docs/architecture.md](docs/architecture.md) (data, MCP tools, scheduled
tasks, settings, privacy, costs). Lessons learned: [PITFALLS.md](PITFALLS.md). Design notes: [docs/notes/](docs/notes/).

## Running it locally

```bash
python3 -m venv .venv && .venv/bin/pip install -e '.[dev]'
cop fetch                      # collect the whole catalogue (catalog/sources/*.yaml)
cop build                      # index pending documents
cop embed                      # missing embeddings (needs OPENAI_API_KEY)
cop search "transitioning away from fossil fuels" --level 1
cop serve --port 8000 --with-worker   # website + MCP + worker, all in one
pytest
```

Settings are environment variables, all read in `src/cop_corpus/config.py` and listed in
[docs/architecture.md §7](docs/architecture.md); template: [deploy/.env.example](deploy/.env.example).

<details>
<summary>Other commands</summary>

```bash
cop fetch --source unfccc_     # one source file or id
cop fetch --watched            # only continuously watched sources
cop build --all                # re-index everything
cop load-data                  # emissions data (Our World in Data)
cop stats ; cop sources ; cop log --outcome antibot
cop user-add first.last@example.org --name "First Last"   # 24 h link + MCP address
cop user-link first.last@example.org                       # forgotten password: new 24 h link
cop soumissions etat|index|telecharger|appels|appel|rattacher|dossiers   # UNFCCC submissions
cop groupes --sync ; cop groupes --groupe LDC ; cop groupes --partie China   # negotiating groups
cop pavillons-sync ; cop pavillons --sujet "rainforest, Amazon"             # pavilion programmes
cop programme --jour demain --sujet "water, indigenous"   # where to go (side events, official meetings)
cop programme-sync                                         # refresh the planner (worker: every 6 h)
cop programme-seors releve.tsv                             # import a SEORS snapshot
cop mail-allow iisd.org carbonbrief.org                    # newsletter senders accepted
cop lettres-relire [--essai]       # re-read archived newsletters
cop enb annoter|couverture         # ENB PDF headers; coverage of ENB issues
cop reextraire --source twn-%      # re-extract documents, same id
cop recuperer --url presscorner/detail --vides   # re-download documents that came in empty
cop doublons --calculer            # content fingerprints and duplicates
cop ingest-file note.pdf --title "Internal note"   # local upload (restricted by default)
cop worker                         # watch + Telegram bot + digests
cop migrate [--check]              # database schema (versioned)
```

</details>

## Production (maintainers)

- Deployment **only** through `scripts/ship.sh` from the development machine: clean commit, tests, VPS convention
  checks, image backup, schema migration, rebuild, `/healthz`, end-to-end question. `scripts/ship.sh --app`
  rebuilds only the website; `scripts/ship.sh --rollback` restores the previous images.
- The VPS database is the source of truth (accounts, subscriptions, documents): never overwrite it from a
  development machine. Only one instance of the Telegram bot may run at a time.
- `opencop.org`, `www.opencop.org` and the former `cop31.akimx.fr` serve the same site (existing MCP connectors,
  QR codes, incoming mail on `veille@cop31.akimx.fr`). Reinstall the edge route with all three names.
- Guest accounts: invitation link or QR code, passwordless sign-up (name + e-mail), one-year session; on another
  device, a 6-digit code by e-mail (and Telegram if linked).

First install (for the record): `deploy/.env` from `deploy/.env.example` (at least a non-empty `COP_SECRET`),
`HOST=debian@… bash scripts/transfer-data.sh`, `mv data/cop.incoming.sqlite3 data/cop.sqlite3`,
`sudo docker compose -f deploy/docker-compose.yml up -d --build`,
`sudo -E DOMAIN="opencop.org, www.opencop.org, cop31.akimx.fr" bash scripts/install-edge-site.sh`.

## Contributing and contact

Issues and pull requests are welcome; the code, comments and documentation are mostly in French. Contact form:
https://opencop.org/contact.
