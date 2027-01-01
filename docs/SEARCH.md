# Search and information discovery

Search exists to find reporting worth comparing. It does not summarise, score or
judge anything. It hands back candidate articles with their provenance intact, and
the synthesis engine does the rest.

```
 query ──▶ provider ──▶ normalise ──▶ scope filter ──▶ rank ──▶ diversify ──▶ page
                            │
                     dedup + syndication
                            │
                    selected URLs ──▶ POST /api/analyze ──▶ synthesis
```

The last step is the existing pipeline, unchanged. Search adds a way to *find*
articles; it does not add a second, softer path to a conclusion.

---

## The rule applies to discovery too

The one rule — a synthesis may never sound more certain than its sources justify —
starts before the synthesis. Discovery can fake certainty in three ways, and each is
handled explicitly:

| Temptation | What this does instead |
|---|---|
| Invent results when a provider is down | Returns `ok: false` with the reason and the kind of failure. The UI disables search and offers the URL path. |
| Count copies as sources | Deduplicates, marks wire copy, flags aggregators, and reports an independent-host count per story. |
| Show anything rather than nothing | Returns an empty list with `matched: 0`. No placeholder stories, ever. |

---

## Providers

Only providers that return real articles are wired in. Two are supported.

| Provider | Credentials | What it searches | Role |
|---|---|---|---|
| `bing_news` | none | Bing's news index | Default when no key is set |
| `tavily` | `TAVILY_API_KEY` | Wider web, including primary sources | Default when a key is present |
| `disabled` | — | Nothing | Selected by `SYNTHESIS_SEARCH_PROVIDER=none` to run without search |

### Why these, and not the obvious alternatives

The alternatives were tested rather than assumed:

- **Google News RSS** — reachable and keyless, but every item links to a
  `news.google.com/rss/articles/...` JavaScript interstitial, not to the publisher.
  The original article URL is not in the feed and does not come back on redirect, so
  the engine would have nothing to extract. Rejected: it cannot satisfy "original
  article URL" without guessing.
- **GDELT** — genuinely good metadata and it does expose the document URL, but it
  throttles to one request every five seconds and refused requests from this host
  outright. A search that fails most of the time is worse than one that says it is
  unavailable. Rejected for interactive use; a batch mode would be the way to use it.
- **Bing News RSS** — returns the publisher URL inside the redirect's `url`
  parameter, plus a real `pubDate`. Keyless. Chosen as the default.
- **Tavily** — a paid, keyed search API with wider coverage than a news index. It is
  the supported upgrade, not a requirement.

`auto` (the default) uses Tavily when `TAVILY_API_KEY` is set and the keyless news
index otherwise. An explicitly named provider is honoured even when it cannot work,
so the error message can name the thing that is misconfigured rather than silently
falling back to something else.

---

## Scopes

| Scope | Behaviour |
|---|---|
| `web` | Everything the provider returns. No publisher excluded for being off a list. |
| `curated` | Only domains in the curated collection. Others are dropped and counted. |

The curated collection lives in `app/search/curated_sources.json`: 49 publishers,
grouped by category (wire service, public broadcaster, newspaper, investigative,
primary source and so on). The UI lists every entry under "What is included?".

**Inclusion is not endorsement.** The JSON carries that note, the API returns it, and
the interface prints it next to the list. A list of recognised publishers is not a
list of accurate ones, and this project does not have the standing to make the second
list.

Configuration:

```bash
# Your own collection
export SYNTHESIS_CURATED_SOURCES_FILE=/etc/synthesis/my_sources.json

# Drop domains everywhere, both scopes
export SYNTHESIS_EXCLUDE_DOMAINS=example-tabloid.com,another-site.example
```

Exclusions apply to both scopes: a domain you do not want read is not wanted in the
wider web either. Parent-domain matching means `news.sky.com` matches an entry for
`sky.com`.

---

## Normalisation

### Copies

Results are grouped before ranking. Grouping is deliberately conservative:

1. Same URL (ignoring a trailing slash) → one result.
2. Identical headline after removing a trailing ` - Publisher` suffix → one story,
   with the other hosts listed under "also carried by".
3. Body text with Jaccard similarity ≥ 0.82 and at least 10 meaningful tokens each →
   same story.

Similar headline wording alone is **not** enough. "Israeli strikes kill 14" and
"Israeli strikes kill 18" describe one event with different tolls; merging them would
present one number and quietly drop the conflict. They stay separate so you can select
both and let the engine report the disagreement.

The cost: a lightly reworded syndicated copy can survive as its own row. That is the
intended trade — a visible possible duplicate is cheaper than an invisible conflict.

### Aggregators

`msn.com`, `yahoo.com`, `flipboard.com`, `news.google.com` and similar hosts republish
other outlets' work. They are flagged in the UI and excluded from the independent-host
count. A story carried only by aggregators reports "aggregator copy only" instead of
claiming one independent source.

### Wire copy

Text matching `(Reuters)`, `(AP)`, `(AFP)`, `(Bloomberg)` and similar markers sets a
wire tag. Wire copy republished by ten outlets is one original report. The interface
says so rather than letting five hosts look like five confirmations.

### Dates

`days` filters on publication date. Results with **no** date are kept and marked
`date_unknown` rather than dropped: dropping them would hide them, and keeping them
unmarked would fake a date match.

### Ordering

- **Relevance**: overlap between query tokens and title (weight 2), description
  (weight 1) and publisher (weight 0.5), plus a small prior from the provider's own
  ranking. Scores are transparent arithmetic on visible text, not a model.
- **Diversity**: results are interleaved so one publisher cannot fill the page (at
  most two per host per page, by default). This spreads attention; it does not create
  independence.

---

## API

### `GET /api/search`

| Parameter | Default | Meaning |
|---|---|---|
| `q` | — | Required. Topic, question, event, person or organisation |
| `scope` | `web` | `web` or `curated` |
| `days` | none | Restrict to the last N days |
| `page` | `1` | 1-based page |
| `page_size` | `20` | Max 50 |

```json
{
  "ok": true,
  "query": "gaza strikes",
  "scope": "curated",
  "scope_label": "Curated news sources",
  "search_available": true,
  "provider": {"name": "bing_news", "label": "Bing News RSS", "available": true},
  "results": [
    {
      "id": "R1",
      "title": "Israeli strikes in Gaza kill at least 18",
      "url": "https://www.nbcnews.com/world/gaza/...",
      "domain": "nbcnews.com",
      "publisher": "NBC News",
      "published": "2027-01-01T09:12:00+00:00",
      "published_display": "01 Jan 2027",
      "description": "A spokesperson for the health ministry ...",
      "relevance": 0.71,
      "relevance_label": "high",
      "is_aggregator": false,
      "curated": true,
      "curated_category": "US broadcast",
      "syndication": {
        "wire": "Reuters",
        "independent_sources": 2,
        "also_reported_by": [
          {"publisher": "MSN", "domain": "msn.com", "url": "https://...", "is_aggregator": true}
        ]
      }
    }
  ],
  "counts": {
    "returned": 20, "matched": 3, "raw_results": 14,
    "duplicate_urls_collapsed": 0, "syndicated_copies_collapsed": 0,
    "out_of_scope": 11, "out_of_date_window": 0
  },
  "page": 1, "page_size": 20, "has_more": false, "days": null,
  "notes": ["11 results were outside the curated collection and are hidden."],
  "generated_at": "2027-01-01T14:41:00+00:00"
}
```

Failure shapes, all with `results: []`:

| `error_kind` | Cause |
|---|---|
| `query_required` | Empty query |
| `not_configured` | No usable provider |
| `auth` | Provider rejected the credentials |
| `rate_limit` | Provider quota or rate limit |
| `timeout` | Provider did not answer in time |
| `network` | Provider unreachable |
| `provider_error` | Unusable response from the provider |

### `GET /api/search/sources`

Returns the scopes, the whole curated collection grouped by category, configured
exclusions, and provider availability with reasons. This is what the homepage uses to
render "What is included?" and to decide whether search can be offered at all.

### Feeding the analysis

Selected URLs go to the existing endpoint unchanged, with optional provenance:

```bash
curl -X POST "$API/api/analyze" -H 'Content-Type: application/json' -d '{
  "urls": ["https://www.nbcnews.com/...", "https://www.abc.net.au/..."],
  "query": "gaza strikes",
  "scope": "curated"
}'
```

The stored analysis keeps `search_origin`, so a synthesis can be traced back to the
question and scope that produced it.

---

## Frontend

The homepage is search-first: one field, a scope toggle, a date filter, and results you
select from. `docs/search.js` owns discovery and selection; `docs/app.js` owns
analysis. Selection calls `runAnalysisForUrls()`, the same function the URL box uses,
so both entry points share one pipeline and one renderer.

Nothing about search is a stub. If the backend is unreachable, the banner says so and
search is disabled. If the provider is missing, the results panel says why and points
at the URL path. If the provider fails, the classified reason is printed.

---

## Configuration reference

| Variable | Default | Meaning |
|---|---|---|
| `SYNTHESIS_SEARCH_PROVIDER` | `auto` | `auto`, `bing_news`, `tavily`, `disabled` |
| `TAVILY_API_KEY` | unset | Enables the Tavily provider |
| `TAVILY_SEARCH_DEPTH` | `basic` | Tavily search depth |
| `SYNTHESIS_CURATED_SOURCES_FILE` | `app/search/curated_sources.json` | Curated collection |
| `SYNTHESIS_EXCLUDE_DOMAINS` | unset | Comma-separated domains excluded from all scopes |

---

## Tests

`tests/test_search.py` (45 tests) covers provider parsing from a captured feed,
redirect unwrapping, each failure kind through `httpx.MockTransport`, dedup and
syndication behaviour, aggregator handling, date filtering with unknown dates,
relevance ordering, diversity, pagination, scope filtering, exclusions, a custom
collection file, honest unavailability, and an end-to-end test that discovered URLs
reach the synthesis engine and produce findings.

The provider tests replace the network socket, not the code: parsing, status handling
and error mapping all run for real.

```bash
python3 -m unittest discover -s tests
```

---

## Known gaps

- Duplicate detection is conservative; light rewording can defeat it (by design).
- Bing News RSS is an undocumented endpoint. It can rate limit or change shape; the
  failure paths above exist because that is a real possibility, not a hypothetical.
- No search-result caching, so an identical query costs a provider request.
- Relevance is lexical. A relevant article phrased in unexpected words can rank low,
  and there is no semantic fallback. This under-claims instead of over-claiming.
- `days` relies on provider-supplied dates, which are sometimes absent or shallow.
