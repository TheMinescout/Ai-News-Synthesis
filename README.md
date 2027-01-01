# AI News Synthesis

Start with a question, or paste links to several outlets covering the same story.
Get back what the reporting says, where sources contradict each other, and what none
of them establishes.

This is the successor to **Cognisearch**, rebuilt rather than revived. It is a
[Minescout Studio](https://minescout.net/studio) project.

---

## The one rule

**A synthesis may never sound more certain than its sources justify.**

Everything else in this repository follows from that sentence:

- One outlet reporting something is never described as agreement.
- Repeating a claim ten times inside one article does not raise its confidence.
- Two outlets agreeing is described as *corroboration*, which is not proof.
- Nothing is labelled "established" unless three or more independent outlets carry it.
- When sources disagree, both versions are printed and the tool refuses to pick one.

There is no "truth score", no accuracy rating and no left/right verdict. The tool
compares the articles you gave it and reports the shape of their agreement.

---

## What it does not do

Worth stating plainly, because the honest version of this product is smaller than
the version people imagine:

- **It does not verify anything.** It compares text you supplied against other text
  you supplied. If every outlet is wrong in the same way, this tool reports
  agreement and is no wiser.
- **It does not detect a political leaning of an outlet.** It cannot. It has no
  ground truth about a publisher's politics, and inferring it from wording would be
  the fabrication this project exists to avoid. What it *can* measure from the text
  in front of you is how loaded the prose is, how often claims are attributed, whose
  voices are quoted, and how much each outlet covers relative to the others. Those
  are observable properties, and they are labelled as observations, not verdicts.
- **It cannot read every outlet.** Many publishers block automated requests.
  Paywalled and blocking sites are rejected with a reason rather than guessed at.

---

## Finding the reporting first

Search is part of the product, not a box bolted onto a summariser. The workflow is
**search → discover → select → investigate → compare → synthesise**: you start with a
question, the engine finds reporting that may answer it, you choose which articles to
compare, and only then does the existing analysis run.

Discovery does not produce analysis. It returns candidate articles, and the same
pipeline handles them as it handles a pasted URL, so the two entry points cannot
drift apart.

Two scopes, both real:

| Scope | What it searches |
|---|---|
| **Wider web** | Everything the provider returns. No publisher is excluded for being off a list. |
| **Curated news sources** | Only the recognised publishers in `app/search/curated_sources.json` (49 by default), listed in the UI. |

The curated list is data, not code: point `SYNTHESIS_CURATED_SOURCES_FILE` at your own
JSON to change it, or drop domains with `SYNTHESIS_EXCLUDE_DOMAINS`.

Membership of that list is **not** an endorsement. The interface says so wherever the
list is used, because a list of recognised publishers is not a list of trustworthy ones.

### Copies are not corroboration

Search results are deduplicated before you see them, conservatively:

- An identical headline (ignoring the trailing publisher name) across hosts is one
  story, and the extra hosts are listed as "also carried by".
- Near-identical body copy counts as the same story.
- **Similar wording does not.** "Strikes kill 14" and "strikes kill 18" are conflicting
  reports of one event, so both are kept and both are shown. Collapsing them would
  hide the disagreement this tool exists to surface.
- Aggregators (MSN, Yahoo, Flipboard) are marked and never counted as independent
  hosts. A story with no non-aggregator host says so.

Every result carries its original publisher URL, publication date and a relevance score
computed from visible query overlap — no hidden model, no invented confidence.

See [docs/SEARCH.md](docs/SEARCH.md) for the provider evaluation, the API and the
decisions behind them.

---

## How a synthesis is built

```
URLs ─▶ fetch & extract ─▶ clean text ─▶ claims ─▶ cluster ─▶ align
                                                              │
                              findings ◀── confidence ◀───────┤
                                   │                          │
                                   └──▶ conflicts ◀───────────┘
```

1. **Fetch and extract** (`app/extract.py`) — `httpx` with a real user agent, then
   `trafilatura` for the article body. Failures are reported per URL, never silently
   dropped, because a missing source changes what "no other outlet reports this" means.
2. **Clean** (`app/text.py`) — sentence splitting that survives `U.S.`, `Dr.` and
   decimals. Punctuation is preserved so quoted material stays verbatim.
3. **Claims** (`app/claims.py`) — reporting sentences, with attribution and hedging
   detected (`"said"`, `"according to"`, `"reportedly"`).
4. **Cluster** (`app/cluster.py`) — average-linkage grouping. Single-linkage was tried
   first and chained unrelated sub-events together through shared vocabulary.
5. **Align** (`app/align_feats.py`) — are two sentences the same event? Structured
   evidence only: event type, distinctive entities, numeric category, whether both
   lead the article, and shared figures whose surrounding nouns also agree. Plain bag
   of words scored the *wrong* sentence higher (0.204 vs 0.360) on real articles.
6. **Conflicts** (`app/conflict.py`) — numeric, negation, direction and timing
   disagreements, each keeping both original sentences.
7. **Synthesis** (`app/synthesis.py`) — findings, confidence, narrative.
8. **Bias** (`app/bias.py`) — textual properties, stated as observations.

### Support is re-checked per finding

A cluster is a *topic* group and over-grouping is tolerable. Presenting grouped
claims as *support* is not. Listing "seven soldiers killed" under a claim about
seven civilians would inflate apparent corroboration, so each cluster member is
re-tested against the finding's lead claim and the outlet count is recomputed from
what survives.

---

## The certainty model

Every finding gets a status, and the status caps its confidence. The cap cannot be
exceeded by any amount of evidence:

| Status | Meaning | Cap |
|---|---|---|
| `established` | Three or more outlets report it | 0.85 |
| `corroborated` | Two outlets report it | 0.75 |
| `contested` | Outlets report incompatible versions | 0.55 |
| `single_source` | One outlet only | 0.42 |
| `opinion` | Analysis or commentary, not reporting | 0.35 |

Labels: `strong` ≥ 0.80, `good` ≥ 0.62, `moderate` ≥ 0.42, otherwise `low`. Only
`established` can reach `strong`, which is why a two-outlet corroboration reads
"good" and never "strong".

The overall certainty is capped by source count as well (one source cannot exceed
0.42 overall) and is reduced when disagreements are found, so a disputed story cannot
present a confident headline.

---

## Running it

```bash
pip install -r requirements.txt

./run.sh 12000 work-1     # first instance
./run.sh 12001 work-2     # second instance, same database
```

Open `http://localhost:12000/` and paste two or more URLs. The backend serves the
same `docs/` folder GitHub Pages hosts, so local and deployed frontends are the same
files. Both instances share one SQLite file in WAL mode, so concurrent writes are
safe and both report identical behaviour.

```bash
python3 -m unittest discover -s tests -p 'test_*.py'
```

The suite runs against captured article fixtures and needs no network.

### API

| Endpoint | Purpose |
|---|---|
| `GET /api/search` | `?q=&scope=web|curated&days=&page=` → discovered articles |
| `GET /api/search/sources` | Scopes, curated collection, provider availability |
| `POST /api/analyze` | `{"urls": [...], "query"?, "scope"?}` → full synthesis |
| `GET /api/analyses` | Recent analyses |
| `GET /api/analyses/{id}` | One stored analysis |
| `GET /api/sources` | Outlets seen, with textual metrics |
| `GET /api/sources/{domain}` | One outlet's history |
| `GET /api/methodology` | The certainty model, as data |
| `GET /api/capabilities` | What this instance can do |
| `GET /api/runtime` | Instance identity, PID, port, DB state |
| `GET /api/health` | Liveness |

---

## Deployment

The frontend and backend deploy separately. `docs/` is a static site with no build
step, published directly by GitHub Pages; the FastAPI backend runs wherever Python
can run and accepts cross-origin calls from it.

```
GitHub Pages  ──▶  docs/ (HTML, CSS, JS)  ──▶  FastAPI backend  ──▶  extraction + synthesis
```

**Enable Pages:** Settings → Pages → Source: *Deploy from a branch* →
Branch `main`, Folder `/docs`. The site appears at
`https://theminescout.github.io/Ai-News-Synthesis/`.

The backend URL is written in exactly one place, `docs/config.js`:

```js
window.APP_CONFIG = {
  remoteDefault: 'work-1',
  environments: {
    'work-1': { label: 'work-1 (port 12000)', apiBase: 'https://work-1-….all-hands.dev' },
    'work-2': { label: 'work-2 (port 12001)', apiBase: 'https://work-2-….all-hands.dev' },
  },
};
```

A visitor picks work-1 or work-2 from the header dropdown, or overrides for one
visit with `?env=work-2` or `?api=https://host`. Choices persist in `localStorage`.
Locally the site falls back to same-origin, so `./run.sh` needs no configuration.

Two constraints follow from GitHub Pages being static and HTTPS-only:

- **Pages cannot run Python.** The backend must be hosted separately, at an HTTPS
  origin, with CORS enabled (already configured in `app/main.py`).
- **Mixed content is fatal.** An HTTPS page cannot call an `http://` backend. The
  frontend detects this case and says so rather than failing silently.

Full instructions, verification commands and a troubleshooting table:
**[docs/DEPLOYMENT.md](docs/DEPLOYMENT.md)**.

---

## On a phone

The site is designed at 320px first and grows from there, because the honest use
case is one hand, one small screen, and a story you are unsure about.

- **Base layout is a phone.** Breakpoints at 400, 560, 768 and 1024px only add
  room. There are no `max-width` queries, and a guard test fails the build if one
  appears.
- **The synthesis is unchanged.** Same query, same sources, same certainty
  language. The coverage table becomes labelled stacked cards below 768px, so no
  part of the product scrolls sideways.
- **Touch first.** 44px targets, a full-width selection row per story, a sticky
  action bar with the running count, and no affordance that depends on hover.
- **Measured, not assumed.** At 320/375/390/430/768/1440 the layout width equals the
  viewport and nothing overflows. Before this work the page's minimum width was
  626px, so a small phone rendered it zoomed out.

Design contracts, viewport results and the verification recipe:
**[docs/RESPONSIVE.md](docs/RESPONSIVE.md)**.

---

## Optional LLM provider

Synthesis is deterministic and local by default. No API key, no network call, same
input gives the same output.

An OpenAI-compatible provider (`app/providers/`) is **off by default**:

```bash
export SYNTHESIS_PROVIDER=openai
export OPENAI_API_KEY=...
export OPENAI_BASE_URL=https://api.openai.com/v1   # optional
```

It is constrained: it may rephrase findings that were already computed
deterministically, and output that introduces figures or outlet names not present in
the grounded findings is rejected and the deterministic text is used instead. The
provider cannot create findings, change statuses or raise confidence.

If no key is configured the provider is inert, which is why this repository runs
without one.

---

## Configuration

| Variable | Default | Meaning |
|---|---|---|
| `SYNTHESIS_DB` | `data/synthesis.db` | SQLite path |
| `SYNTHESIS_INSTANCE` | `local` | Instance label, shown in the UI |
| `PORT` | `12000` | Listen port |
| `SYNTHESIS_PROVIDER` | `deterministic` | Or `openai` |
| `SYNTHESIS_MAX_SOURCES` | `8` | URLs per analysis |
| `SYNTHESIS_CORS_ORIGINS` | `*` | Browser origins allowed to call the API |
| `SYNTHESIS_STATIC_DIR` | `docs/` | Static site the backend serves locally |
| `SYNTHESIS_SEARCH_PROVIDER` | `auto` | `auto`, `bing_news`, `tavily` or `disabled` |
| `TAVILY_API_KEY` | unset | Enables wider-web search; without it the keyless news index is used |
| `TAVILY_SEARCH_DEPTH` | `basic` | Tavily search depth |
| `SYNTHESIS_CURATED_SOURCES_FILE` | `app/search/curated_sources.json` | Custom curated collection |
| `SYNTHESIS_EXCLUDE_DOMAINS` | unset | Comma-separated domains to exclude from all scopes |

---

## Known limitations

Stated because a tool that hides these is not trustworthy:

- **Blocking outlets.** Reuters, WSJ, NYT, the Guardian, France 24 and Sky were
  blocked or unreadable during development. They are rejected with a reason.
- **Understated corroboration.** If an outlet states a fact in a very short
  sentence, it may not be grouped with the others, so a finding can show fewer
  supporting outlets than genuinely exist. This errs toward under-claiming.
- **The intensity lexicon is finite.** Charged wording it does not list scores low.
- **Percentages need much stronger evidence than casualty counts** before they are
  treated as the same quantity, because economic coverage is dense with them.
- **Two outlets is a thin basis for anything.** The interface says so at every point
  where it could be misread.
- **Aggregators in results.** MSN, Yahoo and similar hosts republish other outlets'
  copy. They are flagged as aggregators and never counted as independent reporting,
  but they still take up a slot in a result list.
- **Search needs a working provider.** With no reachable provider the interface says
  search is unavailable and offers the URL path. It never shows placeholder results.
- **Duplicate detection is conservative.** Lightly reworded copies of one wire story
  can appear as separate stories. That is the deliberate trade: showing a possible
  duplicate is safer than hiding a genuine disagreement.
- **Narrow screens stack.** At 320px the header takes three rows and the backend
  picker sits on its own line. That is deliberate: clipping the instance name was
  worse than wrapping it.
- **English-language, article-shaped pages.** The heuristics are tuned for news
  prose; opinion columns and live blogs read poorly.
