# Eduardo OS eReport connector

Silent sidecar for any project: clone this repo as **`.ereport/`** at your project root. Keeps your tree clean while agents sync Issue Tracker reports via the public API and keep a **local execution log** under `.ereport/execution/`.

**Design (docs-first):** the client stays thin — require an API key, fetch `GET /api/v1/docs` **before any API action**, then craft authenticated requests from the live catalog (`routes` + `payloadSchema`).

**POST modes (live docs):**

- `mode: "append"` (default) — additive merge; new items need `incidencia` + `status: "reprobado"`; cannot edit existing ids.
- `mode: "replace"` + `confirmOverwrite: true` — full seed bootstrap (mixed statuses).

**Web projects:** mount `https://eduardoos.com/ereport/embed.js` — adds a host menu control and opens `/ereport/web-connector` (session + eReport subscription; no API key in the browser). Prefer the owner’s **website registration** org/report ids.

**eduardoos.com shell:** with eReport entitlement + a website-registration report, the header **bug_report** (left of the menu opener) asks **Details** or **Screenshot**. Details opens the quick issue modal. Screenshot captures the viewport, opens a fullscreen editor (**Crop**, **Draw**), then asks for a title and an optional description, and attaches the image. The gear opens a **settings** dialog (default section/subsection in `localStorage`); Advanced opens the full web connector. CLI below stays unchanged.

**Android:** in the eReport hub, set report purpose to **Android app** (or Manage reports → registration kind **Android app**) and save the applicationId (`com.example.app`). `GET /api/ereport/access` lists `androidRegistrations`. An app files an issue with `POST /api/v1/ereport/embed/quick-issue` and `androidPackage` (no `hostOrigin`). Upload the screenshot first with `POST /api/v1/ereport/.../images`, then pass `imagesIncidencia`.

**Execution log (optional):** local only, under `.ereport/execution/`. Agents **must ask the user to ACCEPT or REJECT** before `enable`. Accept → detailed ledger becomes a standing agent rule. Reject → sync the Issue Tracker without that ledger. Runtime files belong to the **consumer project** and are gitignored in this upstream connector repo.


## Install (recommended)

From your project root:

```bash
git clone --depth 1 https://github.com/EduardoOsteicoechea/eduardoos-ereport-connector.git .ereport
```

Or run the installer (also wires the Cursor skill):

```bash
# Unix
curl -fsSL https://raw.githubusercontent.com/EduardoOsteicoechea/eduardoos-ereport-connector/main/install.sh | bash

# Windows PowerShell (from project root)
irm https://raw.githubusercontent.com/EduardoOsteicoechea/eduardoos-ereport-connector/main/install.ps1 | iex
```

Then:

```bash
cp .ereport/.env.example .ereport/.env   # required: EDUARDOOS_API_KEY; org/report ids for edits
```

**Consumer gitignore (suggested):**

```gitignore
.ereport/.env
.ereport/report.payload.json
.ereport/docs.catalog.json
.ereport/execution_append_body.json
# optional — keep execution history private, or commit it in YOUR repo:
# .ereport/execution/
```

> `.ereport/` is a **directory** (this connector). A `*.ereport` **file** is a report payload export — different things.

## Cursor skill

After install, skill files live at `.ereport/skill/eduardoos-ereport/`.  
Installers copy them to `.cursor/skills/eduardoos-ereport/` so Cursor can load skill `eduardoos-ereport`.

Read **CAVEATS** before Mode B/C: `.ereport/skill/eduardoos-ereport/CAVEATS.md`

## CLI (docs-first API)

```bash
cd .ereport
python ereport_client.py docs
python ereport_client.py request GET /api/v1/ereport/access
python ereport_client.py request GET /api/v1/ereport/orgs/{orgId}/reports/{reportId}
python ereport_client.py request POST /api/v1/ereport/orgs/{orgId}/reports/{reportId} --file body.json
python ereport_client.py branches
python ereport_client.py branch use USER_ID
python ereport_client.py branch compare main USER_ID
python ereport_client.py get

# Issue images (API key only — not cookie /api/ereport/…/images)
python ereport_client.py upload-image --file ./shot.png
# or: request POST …/images --upload ./shot.png  → prints {id,url,mime,name}
python ereport_client.py request GET /api/v1/ereport/orgs/{orgId}/reports/{reportId}/images/{imageId} --out ./tmp/incidencia.jpg
# or: download-image {imageId} --out ./tmp/incidencia.jpg
```

Attach returned `id`/`url` on item `imagesIncidencia` / `imagesSolucion` / `images` before PATCH item or append. GET report rewrites image URLs to v1 paths for agents.

`branches` prints how many snapshots the connected report has. `branch use` stores `EDUARDOOS_BRANCH_ID` (the Branch ID from the eReport IDs dialog). After that, `get` (and a GET of that report path) downloads the frozen snapshot, not later edits on the main report. `branch snapshot` creates the key owner's snapshot once and does not refresh it. `branch clear` returns `get` to the main report. `branch compare LEFT RIGHT` diffs two sides (`main` or a creator user id) and writes nothing. Every command loads `GET /api/v1/docs` first and stops if that call fails. This is not version control: there is no merge and no history sync.

## Local execution log

```bash
cd .ereport
python execution_log.py prompt          # show consent text to the user first
python execution_log.py accept          # or: reject
python execution_log.py enable          # only after accept
python execution_log.py identity --file identity.json
python execution_log.py ingest --file run.json
python execution_log.py status
python execution_log.py digest --stream C20MCB-100 --step-id "CU 6.2.1"
python execution_log.py to-ereport
```

Read protocol: `last_status` → `identity` → `executions.index.json` → one run — never dump full DB into chat.

Full schema: [EXECUTION_LOG.md](EXECUTION_LOG.md)

Docs: https://eduardoos.com/api-docs  
Catalog: https://eduardoos.com/api/v1/docs

## License

MIT — see [LICENSE](LICENSE).
