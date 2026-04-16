# vista-docs-api

A small read-only HTTP service that lets you browse and search the VA
VistA Document Library (VDL) as structured JSON instead of 2,800+ raw
markdown files.

## What problem it solves

The VDL is the public catalog of every technical manual, user guide,
release note, and installation guide for VistA — the VA's electronic
health record system. It's tens of thousands of pages across ~130
packages. The raw documents live on `va.gov/vdl/` as DOCX/PDF files;
the [`vista-docs`](https://github.com/rafael5/vista-docs) pipeline
downloads them, converts to markdown, and extracts structured metadata
into a single SQLite database (`frontmatter.db`).

`vista-docs-api` is the HTTP layer on top of that database. It answers
questions like:

- Which packages document FileMan file #200 (NEW PERSON)?
- Show me every section that mentions XUPROGMODE and audit trails.
- What are the current (latest-version) docs for the Kernel package?
- Which M routines and globals does the Pharmacy package describe?
- Give me the full markdown body + extracted sections for one document.

Without this service, each of those is a multi-step grep-and-join
against a large markdown corpus. With it, they're a single HTTP call.

## What's in the database

Built by the [`vista-docs`](https://github.com/rafael5/vista-docs)
pipeline (stages 6 – 6.7). As of the last full run:

| Thing | Count |
|---|---:|
| Documents | 2,842 (616 current / `is_latest=1`) |
| Packages (`app_code`) | 137 |
| Sections (parent-linked tree) | 138,711 |
| FileMan files referenced | 3,563 unique |
| Security keys referenced | 468 unique |
| M routines referenced | 4,740 unique |
| VistA globals referenced | 848 unique |
| Menu options referenced | 8,559 unique |
| RPCs referenced | 236 unique (strict match) |
| Terminology codes (ICD-10, LOINC, …) | 448 unique |

Every document also carries:
- Full normalized YAML frontmatter (title, pkg_ns, patch_id, doc_type, …)
- A `quality_score` (0 – 100) derived from length, structure, and coverage
- An `is_latest` flag marking the current patch version of each document
  group (so you can filter out historical noise)

## Endpoints

All endpoints return JSON. Run locally at `http://127.0.0.1:8765` (see
"Running" below).

```
GET /health                 liveness + DB path
GET /stats                  corpus totals
GET /packages               list of packages with counts + avg quality
GET /packages/{code}        package detail + its current docs + top files
GET /docs/{id}              full doc: metadata + markdown body + sections + refs
GET /search                 full-text search (SQLite FTS5)
    ?q=<expr>               MATCH expression — supports AND/OR/NEAR, phrases
    &mode=body|heading|both default: body
    &pkg=XU                 scope to one package
    &limit=1..200           default: 25
GET /files/{n}              docs that reference FileMan file N
GET /keys/{k}               docs that reference security key K
GET /routines/{name}        docs that reference M routine NAME
GET /globals/{name}         docs that reference VistA global NAME
GET /codes/{system}/{code}  docs that reference a terminology code
                            (system: ICD10 | LOINC | RXNORM | SNOMED | CPT)
```

Interactive API docs (auto-generated): `http://127.0.0.1:8765/docs`.

## Running

### Prerequisites
- Python 3.12 and `uv`.
- The vista-docs pipeline has produced `~/data/vista-docs/state/frontmatter.db`
  (run the stages under `~/projects/vista-docs/pipeline/` first if not).

### First-time setup
```bash
git clone https://github.com/rafael5/vista-docs-api
cd vista-docs-api
uv sync --extra dev
```

### Start the server
```bash
.venv/bin/uvicorn vista_docs_api.app:app --host 127.0.0.1 --port 8765
# or, with auto-reload during development:
.venv/bin/uvicorn vista_docs_api.app:app --reload
```

The database is opened **read-only** (`?mode=ro` + `PRAGMA query_only=1`)
so the server can run safely alongside a live pipeline re-ingest.

### Point at a different database
```bash
VISTA_DOCS_DB=/path/to/frontmatter.db .venv/bin/uvicorn vista_docs_api.app:app
```

### Run the tests
```bash
.venv/bin/pytest -q
```
Nine integration tests hit the live database; they auto-skip if
`frontmatter.db` isn't present.

## Example calls

```bash
# Overall corpus statistics
curl -s localhost:8765/stats | jq

# List every package with its current-doc count and average quality
curl -s localhost:8765/packages | jq '.[0:5]'

# Get the Kernel package's current docs
curl -s localhost:8765/packages/XU | jq '.latest_docs[0:5]'

# Full-text search — find sections covering both XUPROGMODE and audit
curl -s "localhost:8765/search?q=XUPROGMODE%20AND%20audit&limit=3" | jq

# Which packages document the PATIENT file (#2)?
curl -s localhost:8765/files/2 | jq '.docs[0:5]'

# Who uses $$GET1^DIQ?
curl -s localhost:8765/routines/DIQ | jq '.docs[0:5]'

# One document in full (metadata + body + section tree)
curl -s localhost:8765/docs/3157 | jq '{title, quality_score, files, keys, n_sections: (.sections|length)}'
```

## How it relates to the rest of the pipeline

```
VDL website
   ↓ crawl + fetch + ingest + enrich + sync         (vista-docs, stages 1-5)
~/data/vista-docs/md-img/               ← canonical markdown corpus
   ↓ audit + chunk + entities + quality             (vista-docs/pipeline, 6-6.7)
~/data/vista-docs/state/frontmatter.db  ← normalized DB + FTS5 + cross-refs
   ↓ HTTP                                           (vista-docs-api, this repo)
JSON endpoints                           ← consumed by React / scripts / LLMs
```

## Design choices worth knowing

- **Read-only.** The service never writes. Re-ingesting the pipeline and
  restarting (or `SIGHUP` with `--reload`) is the only way to update data.
- **SQLite is the config.** Swap databases by setting `VISTA_DOCS_DB`; no
  code or schema migration needed on the server side.
- **Nothing is paginated yet.** Endpoints cap their result sets with a
  `limit` parameter instead. Add cursor pagination only when you actually
  have a consumer that needs it.
- **Snippet / rank come from SQLite FTS5 directly.** No heavy search
  infrastructure. Semantic embeddings (via `sqlite-vec`) are a planned
  add-on, not a dependency.
- **Conservative entity extraction.** `routines`, `globals`, `options`,
  `codes`, and especially `rpcs` favor precision over recall — a match
  is unlikely to be a false positive, but you will miss entities that
  aren't mentioned in a canonical syntactic form.

## Future work (nothing required to use it)

- `sqlite-vec` + sentence-transformer embeddings for semantic `/search`
  (currently keyword-only via FTS5).
- A React client for browse + doc view + search, built against this API.
- A `/graph` endpoint returning neighbor docs via shared file/key/routine.
- Richer RPC extraction (read the FileMan `#8994 REMOTE PROCEDURE` file
  format when it shows up in documentation tables).

## Related repos

- [rafael5/vista-docs](https://github.com/rafael5/vista-docs) — the
  ETL pipeline that builds the database this server reads.

## License
Private hobby project; no license attached. The underlying VDL content
is public domain (U.S. Government work).
