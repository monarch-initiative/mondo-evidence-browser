# mondo-evidence-browser

A schema-driven browser over Mondo's evidence records. Mondo is moving to
evidence-backed statements: a computed inclusion score ranks the curation queue, and a
human sign-off is what puts a claim into Mondo (requirements D-044, D-048). Curators
use the browser to look at the evidence and sign off. A link from inside Mondo ("see
the full evidence record") resolves to the record's page here.

The requirements (*Mondo evidence, provenance and confidence requirements*) and the
schemas are still moving. Everything the browser shows comes from one LinkML schema, so
a schema change means rebuilding, not editing UI code.

[SPEC.md](SPEC.md) holds the instructions the browser is built from (curator feedback
and proposals, word for word) and where each one stands.

## Quick start

```bash
just install          # uv, npm (sql.js-httpvfs), Playwright's Chromium, pre-commit hooks
cp .env.example .env  # then set ORCID_CLIENT_ID to enable login (see "ORCID client")
just fetch-mondo      # the current Mondo release, for checking what is in Mondo
just fetch-packets    # mondo-ai's current packet store, into data/packet_store
just build            # index + static site from data/packet_store
just serve            # http://127.0.0.1:8000 (site + sign-off service)
```

`just test` runs everything: unit tests, doctests, the browser smoke tests, mypy and
ruff. `just test-unit` and `just test-browser` run each half on its own.

## What it does

- **A tab per claim type** (#35): synonyms, subclass placements, mappings, and any
  other claim type once it has records. Each statement is also marked **In Mondo** or
  **Candidate**, as a column and a filter next to the search box.
  - Membership is checked against the Mondo release used for the build. A synonym
    counts as in Mondo when the term has the same text with the same scope, ignoring
    case and spacing. A subclass counts when the term has that `is_a`. A mapping
    counts when the term has a `property_value` with the same `skos:` predicate and
    id; id prefixes compare without regard to case (Mondo writes `icd10cm:`), and
    OMIM phenotypic series match as `OMIMPS:` or `OMIM:PS`.
  - Claim types the build can't compare with a release yet are marked **Not
    checked** rather than guessed.
  - On mondo-ai's SIEVE profile store of 2026-11-23 against Mondo 2026-10-06:
    synonyms 48,071 (19,017 in Mondo, 29,054 candidates), subclass placements 28,824
    (14,200 / 14,624), mappings 32,646 (30,396 / 2,250).
- **A lazy, sortable table**, sorted by inclusion score by default. Columns, sortable
  columns, filters and search all come from the schema.
  - Expanding a row shows what the record page opens with: the statement as a sentence
    and its verdict line, then the evidence. The table itself stays columns, for
    scanning, sorting and filtering; the sentence is read only for the row opened.
  - For every sortable column the index stores each row's rank within its tab, with
    its own index. Any page of any sort order is a range read of that index, whatever
    its depth, and a direct link to page 10,000 costs the same as page 1.
  - Each filter option shows how many records it would show, within the other filters
    chosen, from per-combination counts stored at build time. With a search, which
    those counts can't include, each option and tab is counted by the search index
    instead, one query each, after the search's rows show.
  - Filtered views continue from the page shown. In another column's order, the
    browser either walks the rank index until it has a page of matches (a common
    filter value) or reads the rarest value's few rows through its filter index and
    sorts them, whichever reads fewer rows. It decides from counts stored at build
    time and names the index in the query, since SQLite's own choice depends on the
    index's statistics. On the 109,541-record index, a rare value sorted by term (34
    broad synonyms) reads 60 KB in 10 requests; leaving it to SQLite read 11.6 MB in
    2,566.
  - The browser fetches only the database pages it needs. Tested on a 6,900-record
    index: opening page 100 directly reads under 10% of the file, and loading,
    re-sorting and paging under 20%.
- **The score with its components,** as mondo-ai computed it with the rule frozen in
  the packet (see "Inclusion score" below):
  - the score S;
  - its band;
  - the rule and rule version;
  - the claim prior L0, the scaling k and the log-odds L;
  - one row per evidence line: d, s, q and c with their bases, w, independence
    cluster, whether the line counted, and why not.
- **A stable URL per record:** `record.html?id=<record id>`. It works as a direct link
  on GitHub Pages too. The record id is mondo-ai's packet id (`mondoai:pkt/…`), so
  Mondo can reference it; links to an id a record had in an older packet format still
  open it.
- **A record page that reads like the curators' mockup (#6):** the statement as a
  sentence in words for its predicate ("“X” is an exact synonym of …", from
  `StatementPredicate` in the schema), the verdict and score, and a **Supported by**
  box per evidence line: the source, which way and how strongly, what the line says,
  the source's record ⟷ the Mondo term, and what the source asserts. Everything else
  in the packet is under each box's "Full evidence" or the folds below.
- **A stable URL per Mondo term:** `term.html?id=MONDO:0003593` lists every evidence
  record about that term, by claim type. Each row says its statement without the
  subject, which is the page's term ("“Christmas disease” is an exact synonym", "is an
  exact match to hemophilia B (OMIM:306900)"), with the verdict line from the record
  page under it (#24), then whether it is in Mondo, its score, sources and review
  status, linking to its record page. Mondo, OLS or a Mondo browser can link to it. The
  term is the slot with `browser_role: term`; the sentences are `browser_term_title` on
  the predicate's values. The index keeps each term's rows in their own table
  (`term_rows`, clustered on term, tab and order), so a term with thousands of records
  still reads only a few pages, and never the list's rows. Under the records, "In Mondo,
  no evidence record" lists the term's Mondo synonyms that no IN_MONDO record backs
  (#23), compared as membership is (text and scope; the label is left out), from their
  own table in the index (`mondo_synonyms`), so they change no tab, count or search. A
  term with no records still lists them. The Mondo id on record pages and in the list
  links here.
- **ORCID login and sign-off:**
  - Curators log in with ORCID using the OpenID Connect implicit flow. That works
    from a static page, so there's no client secret in the browser.
  - The sign-off form is generated from the schema's `SignOff` class.
  - A small sign-off service checks ORCID's signature on the token, checks the curator
    registry and the form, and appends the decision to a log that is never edited or
    deleted.
  - Each sign-off records the record version, score and rule version on screen
    (D-048, D-051). A later change to any of them sends the record back to the queue
    as "signed off on an older version".
  - Each curator has one review per record. Signing off again replaces their earlier
    review, which stays in the history marked as replaced; other curators keep their
    own reviews. The record's status is the consensus of the current reviews: if they
    agree, that outcome; if they differ, Controversial. A deferral abstains, and a
    review of an older version does not count (if none is current, the record is
    "signed off on an older version").
  - A curator's current Agree or Disagree also shows under "Supported by" as an
    "Expert knowledge" box (supporting or disputing), with their ORCID and rationale.
    It is not counted in the score, which stays mondo-ai's, from the packet. Which
    outcomes count, and which way, is `browser_support` on the `Outcome` values.
  - Curators can also agree or disagree with one part of one support (#45): each
    "Supported by" box states the mapping ("OMIM:306900 (hemophilia B) is an exact
    match for MONDO:0010604 (hemophilia B).") and what the source asserts, each with
    👍 Agree / 👎 Disagree, a tally ("1 agrees, 1 disagrees"), who
    voted which way, and an optional note.
    A vote is kept with the sign-offs, with the record version and rule it was given
    on, but it is not a sign-off: it leaves the record's status and the score alone.
    Each curator has one current vote per part. The parts come from the schema:
    `browser_votes` on the claim classes, the `SupportAspect` values (each with its
    `browser_statement`), and the `SupportVote` form.
  - Curators can add support (#44): "Add support" under "Supported by" takes a paper's
    PMID (the page shows its title from PubMed as it is typed, so a typo shows the wrong
    paper or none), which way it points and an optional note. It shows as a "Reported
    in literature" box with the PMID linked to PubMed, "Confirmed by" the curator and
    their ORCID. Like a vote it is kept with the sign-offs but is not one, and it is not
    counted in the score. A curator adds a paper once, and can withdraw it; the
    withdrawal is appended, and the addition stays on record. The form comes from the
    `AddedSupport` class (`browser_addition_form`, `browser_lookup: pubmed`).
  - Curators working in parallel see each other's decisions straight away, without
    waiting for a rebuild:
    - the list shows the up-to-date status of records signed off since the build
      (hover for who and when), from one cached service call every 30 seconds whatever
      the number of curators;
    - a record page always shows the live history and status;
    - a sign-off names the latest decision its page showed. If another curator has
      decided since, it is refused with who decided what, and the page shows their
      decision first.
  - Filter counts such as "Unreviewed (2,596)" still change only at the next build.

## Where sign-offs are kept

A sign-off is a new, append-only record pointing at (record ID, record version). It
never edits the evidence record: evidence lines are immutable (D-052), and a later
change to the record shows as "signed off on an older version".

Record ids can change when the packet format does (mondo-ai's SIEVE profile changed
every id). A sign-off also records its statement (subject, predicate, object), so the
build attaches sign-offs on an old id to the record that has the same statement now:
they stay in its review history, count as "signed off on an older version", and a
curator's new review replaces their old one. The record lists its earlier ids, and a
link to one opens the record. Sign-offs whose statement no packet has any more stay in
the decisions repository; the build counts them.

There were three ways to get sign-offs back to a source of record:

| | How | Signers need | Trade-off |
|---|---|---|---|
| (a) | The site opens a prefilled GitHub issue form; an Action verifies the ORCID token and commits the file | a GitHub account | no backend, but minutes of latency and public issues |
| **(b)** | **A small serverless endpoint verifies the ORCID login and commits as a GitHub App** | **only ORCID** | **what's built** ([`app.py`](app.py) on Vercel) |
| (c) | A database (e.g. Postgres or Supabase) as the system of record, exported to GitHub | only ORCID | the likely end state at scale |

Git works as a store of sign-offs at prototype volume. It is the wrong store at
300K+ records times several reviewers: one file per decision means a checkout of
millions of files for every build, and listing recent sign-offs leans on GitHub's
API (5,000 requests an hour). So the stores sit behind one interface,
`DecisionStore` in [`decisions.py`](src/mondo_evidence_browser/decisions.py), with a
contract test that every store passes
([`test_decision_store_contract.py`](tests/test_decision_store_contract.py)):

- a JSONL file, for local runs;
- a folder of decision files (a checkout of the decisions repository), which the
  build reads;
- the GitHub repository, which the deployed service writes to.

Moving to (c) is a new store class that passes the same tests, a setting to pick it
in the service and the build, and a scheduled export of decisions to GitHub for an
open, versioned record. Nothing else changes: the site, the sign-off rules and the
decision format stay as they are.

## Scale

Measured on 600,000 records: the 6,495 real packets copied under new ids, with
statements unchanged, so the tab split stays realistic. Measured in Chromium against
a local server.

| Action | Read from the 906 MB index | HTTP requests |
|---|---|---|
| Open the list (default order) | 44 KB | 12 |
| Re-sort by another column | 76 KB | 18 |
| Open page 3,597 by link | 44 KB | 12 |
| Common filter, then Next twice | 80 KB | 15 |
| Two filters at once | 192 KB | 43 |
| Rare filter, sorted by another column (109,541-record index) | 60 KB | 10 |
| Search a rare word | 244 KB | 53 |
| Search a common word ("syndrome") | 3.8 MB | 85 |

Opening a record, or expanding a row, does not read the index: it fetches one small file
of about 11 KB (at 109,541 records) that holds the record and some neighbours. Leaving the
records out of the published index took it from 358 MB to 96 MB, plus 45 MB of record
files. The table was measured before that, on an index that still held the records.

The build takes about 4 minutes, and its peak memory stays near 235 MB whatever the
size. The index grows by about 1.5 KB per record. The service's lookup shards come to
36 MB, about 9 KB fetched per sign-off.

What makes this work:

- **Records in their own files.** The full records are published as 4,096 small gzipped
  files ([`record_files.py`](src/mondo_evidence_browser/record_files.py)), so a record page
  needs neither the index nor the database engine.
- **Default order on disk.** Rows are stored in the default order, so a page is a run
  of neighbouring rows.
- **Indexed sort ranks.** Every sortable column has an indexed rank, so any page of any
  order is a range read.
- **The search index answers on its own.** It holds exact tokens for the tab and every
  filter value, so searches and filters, and their counts, never read the rows.
- **Stored counts.** Counts for every combination of filter values are stored at build
  time.

A search with more than 500 matches can only be shown in the default order. The page
says so; sorting it by another column would mean reading every matching row.

## How it is built

```
schema/browser.yaml ──► view-spec.json ──┬─► front end (tabs, columns, sort, detail, form)
  imports vendor/*.yaml                  └─► SQLite layout (columns, indexes, search)
packets + mondo.obo + decision log ──► BrowserRecords ──► index ──► static site
```

- **[`schema/browser.yaml`](src/mondo_evidence_browser/schema/browser.yaml)**
  imports the vendored mondo-ai SIEVE schema and specialises its packet into a
  `BrowserRecord`. The record adds the computed slots: Mondo membership, inclusion
  score with components, review status, and record version. It also defines the
  `SignOff` form and the `Decision` log record.
- **Display hints are slot annotations**, documented at the top of that file:
  `browser_column`, `browser_sortable`, `browser_default_sort`, `browser_tab`,
  `browser_search`, `browser_filter`, `browser_format`, `browser_layout`,
  `browser_widget`, `browser_status`, and a few class annotations.
- **[`viewspec.py`](src/mondo_evidence_browser/viewspec.py)** turns the schema into
  `view-spec.json`. Mistakes fail the build instead of quietly dropping a column:
  - a misspelled `browser_*` key;
  - a class-valued column without `browser_field`;
  - a tab slot that isn't an enum;
  - two default sorts;
  - a `slot_usage` on a slot the evidence schema no longer has (an upstream rename).
- **The front end** ([`frontend/`](src/mondo_evidence_browser/frontend/)) is plain
  ES modules with no build step.
  - It renders tables, records, forms and history only from the spec.
  - Polymorphic evidence items render as their class (the `type` designator).
  - Fields the schema doesn't know are shown raw, never dropped.
- **The CI schema-swap test**
  ([`tests/browser/test_schema_swap.py`](tests/browser/test_schema_swap.py)) builds
  with a modified schema and checks the index, the API and the rendered app. The
  modifications are a new sortable, searchable column, a retitled column, a removed
  column, renamed tabs and a new form field.

To see what the app will show, run `just spec`.

## Changing things

Requirements, schemas and data will keep changing. Each kind of change has one place,
and the build fails loudly when something no longer fits, instead of quietly showing
wrong data.

| When this changes… | …change only | What guards it |
|---|---|---|
| What is shown: columns (and their names on each tab), sort, filters, tabs, row preview, form, votes on supports, the "Add support" form, the reviewer profile form and its perspectives, labels, explanations | [`schema/browser.yaml`](src/mondo_evidence_browser/schema/browser.yaml) annotations | Mistakes fail the build; the CI schema-swap test rebuilds with a modified schema |
| The upstream evidence schema | `just vendor-schema`, then fix what the build names | A renamed or removed slot that `browser.yaml` refines fails the build |
| The source packet format | one adapter in [`adapters.py`](src/mondo_evidence_browser/adapters.py) | Unrecognised packets are counted and reported |
| Score numbers: strengths, priors, k, floor, source quality | upstream: mondo-ai's aggregation rules, frozen in each packet's `reference_snapshot` | The build recomputes every score from its packet and refuses one that does not match; sign-offs record the rule version, so older ones become "signed off on an older version" |
| Agent trust, who may sign off | [`config/agents.yaml`](config/agents.yaml) | Levels are dated, so re-rating does not rewrite past sign-offs |
| The D-063 formula itself | [`score.py`](src/mondo_evidence_browser/score.py) | `tests/test_score.py`, including the requirements' worked examples |
| Where an id links to (OLS, a source's own site) | [`config/links.yaml`](config/links.yaml): a URL template per prefix; others go through bioregistry.io | A template without `{id}` fails the build |
| Which claim types are checked against Mondo | `CHECKED_PREDICATES`, `MAPPINGS` and `contains` in [`mondo.py`](src/mondo_evidence_browser/mondo.py) | Unsupported claim types show as "Not checked" |
| Record ids | upstream (mondo-ai) | Two statements with one id, or one packet twice, fail the build; sign-offs and links follow a statement to its new id |
| Where the data is hosted | `--data-url` / `--data-dir` (or `MEB_DATA_URL`) | A browser test reads the data from another origin |
| How the page looks up a typed id (a PMID's title) | a `browser_lookup` in [`lookups.js`](src/mondo_evidence_browser/frontend/assets/lookups.js), and its name in `LOOKUPS` in [`viewspec.py`](src/mondo_evidence_browser/viewspec.py) | A lookup the browser does not know fails the build |
| How Mondo terms are picked (a reviewer's specialties) | `browser_lookup: mondo_terms` on a multivalued field; the terms come from the Mondo release the build checks against, in the index ([`index.py`](src/mondo_evidence_browser/index.py)), searched in [`forms.js`](src/mondo_evidence_browser/frontend/assets/forms.js) | `tests/test_build.py` and the profile browser test |
| How the browser reads the data | [`db.js`](src/mondo_evidence_browser/frontend/assets/db.js) only | The browser smoke tests |
| How full records are published | [`record_files.py`](src/mondo_evidence_browser/record_files.py), read by `getRecord` in [`db.js`](src/mondo_evidence_browser/frontend/assets/db.js) | The file naming is shared with the lookups (`shard_of` in [`lookup.py`](src/mondo_evidence_browser/lookup.py)) |
| The index layout (columns, ranks, indexes) | [`index.py`](src/mondo_evidence_browser/index.py), derived from the spec | It writes its naming into the index metadata, which the front end reads |

## Deploying

Everything is free with no payment card. [**DEPLOY.md**](DEPLOY.md) is the
step-by-step setup.

| Part | Where | Notes |
|---|---|---|
| Site | GitHub Pages | Static; content-hashed asset paths, so a redeploy is never served stale |
| Data (index, record files, lookup shards) | Pages, or a Hugging Face dataset for 600K+ records | Range requests and CORS, uncompressed; pinned per build |
| Sign-off service | A free Vercel function (Hobby plan; `app.py`), deployed from GitHub Actions ([`service.yaml`](.github/workflows/service.yaml)) or by Vercel | Stateless: per-record lookup shards, decisions committed to GitHub |
| Decisions | A GitHub repository, one file per decision | Append-only, versioned; the build reads it for review statuses |
| Builds | GitHub Actions ([`pages.yaml`](.github/workflows/pages.yaml)) | On pushes to main, weekly, and on demand |

Notes:

- **Data on Pages.** Without a Hugging Face dataset the index is published on Pages
  as `evidence.<content hash>.sqlite.png`. Pages gzips most content types, which
  breaks range reads, but leaves images alone. The hash gives every build its own URL:
  browsers and Pages' CDN cache range reads by URL for up to 10 minutes, and a reader
  given pages of two builds under one URL gets "database disk image is malformed".
  Pages allows 1 GB per site; the 2026-11-23 store's index is 325 MB.
- **Data on Hugging Face.** Each build gets its own folder, so a rebuild never mixes
  two index versions in one browser session.
- **The SQLite-over-HTTP library.** sql.js-httpvfs 0.8.12 is unmaintained, and its
  chunked mode loses pages when a read crosses a chunk boundary, so the index isn't
  split. Only `db.js` uses it, so it can be swapped (for example for DuckDB-WASM)
  without touching the rest.
- **Local runs** (`just serve`) use a local index and decision log instead; every
  setting is documented in [`service.py`](src/mondo_evidence_browser/service.py).

**ORCID client.** Register a public API client (the sandbox for testing). Its redirect
URI is the site's `auth.html`, for example
`https://monarch-initiative.github.io/mondo-evidence-browser/auth.html`. The browser
asks for the `openid` scope; the service only needs the client id.

- **Locally:** put the client id in `.env` (gitignored; template in `.env.example`).
  `just build` and `just serve` load it.
- **Redirect URIs are matched exactly, host included.** Open the browser at the
  address you registered (for example `http://127.0.0.1:8000`, not `localhost:8000`).
- **Sandbox accounts:** sandbox.orcid.org only sends email to `@mailinator.com`
  addresses. Use one of those to register a test account, and never reuse a real
  password there.
- **Who can sign off:** add your ORCID iD to `config/agents.yaml` with
  `can_sign_off: true`. Without it, login works but sign-off is refused.
- **The client secret is never needed;** keep it out of the project.

## Inclusion score (D-063)

```
w_i = d_i · s_i · q_i · c_i                         per evidence line
L   = L0 + k · Σ over independence clusters of w      (strongest line per cluster, D-046)
S   = tanh(L / 2) ∈ (−1, 1)
```

mondo-ai computes S with SIEVE's reference implementation and writes it on the
statement. Everything it used travels in the packet's `reference_snapshot`: the claim
type's aggregation rule (k, the claim prior per proposing channel, the confidence
floor, the default quality, the strength bands) and each resource's quality rating.
Each line carries its strength s and independence cluster.

The browser shows S as stored and recomputes it from those, line by line
([`score.py`](src/mondo_evidence_browser/score.py)), to show curators how it came
about. If the recomputed S differs from the stored one, the build stops: it never
shows a score it cannot explain. On the 2026-11-23 store all 109,541 match.

mondo-ai describes its numbers as illustrative: calibration is still the D-063 design
task. Claim types without a rule show as unscored rather than 0.

## Data and repository

- **Packets:** the real mondo-ai packet store (SIEVE profile, `packets_*.jsonl.gz`).
  The test fixtures are 24 of those packets (every packet for arginase deficiency and
  for amyotrophic lateral sclerosis, and one disputed mapping) plus the real Mondo
  stanzas of their terms. The browser tests' 7,200-record laziness check replicates
  those packets under new ids; nothing synthetic ships.
- **Repository:** generated from
  [monarch-project-copier](https://github.com/monarch-initiative/monarch-project-copier)
  (`.copier-answers.yml`, update with `just _update-template`), then modernised. CI
  ([`main.yaml`](.github/workflows/main.yaml)) has three jobs:
  - `lint`: pre-commit hooks and mypy;
  - `test`: Python 3.11–3.13;
  - `smoke`: Playwright in Chromium, keeping traces when a test fails.

## Not done yet

- **Settle the record id contract with mondo-ai.** Ids are 12 hex digits of a
  SHA-256 (48 bits); at 600K records the chance of a collision is about 1 in 1,500.
  The build fails if one happens, but a longer id upstream would prevent it.
- **Pages for records that disappear.** A record that drops out of the store leaves
  its Mondo link showing "No evidence record". D-053 keeps rejected claims on record,
  so removed records need a page that says what happened.
- **A custom domain** for the Pages site, so Mondo's links don't depend on this repo's
  name and org.

- **Invalidating an evidence line** (D-052), sign-off as an evidence line (D-049), and
  collective sign-offs (D-046).
- **Calibrated strengths and priors** (D-063), and rules for more claim types.
- **Rebuilding after sign-offs**, batched, so filter counts catch up within minutes
  rather than at the next push or weekly build.
