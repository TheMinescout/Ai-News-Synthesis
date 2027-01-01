"""Search tests.

No network. Provider HTTP responses are served by httpx.MockTransport, so the
real request, status handling and parsing code runs; only the socket is replaced.
The news-index fixture is a captured response from the live feed.
"""
from __future__ import annotations

import asyncio
import json
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import httpx

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.search import curated, resolve_provider  # noqa: E402
from app.search.base import SearchError, SearchProvider, SearchResult  # noqa: E402
from app.search.bing import BingNewsProvider  # noqa: E402
from app.search.normalize import (deduplicate, detect_wire, diversify, filter_by_date,  # noqa: E402
                                  is_aggregator, paginate, rank)
from app.search.null import NullProvider  # noqa: E402
from app.search.service import run_search, sources_payload  # noqa: E402
from app.search.tavily import TavilyProvider  # noqa: E402

FIXTURES = ROOT / "tests" / "fixtures"
RSS = (FIXTURES / "bing_news.xml").read_text()


def transport(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def run(coro):
    return asyncio.run(coro)


def result(title, url, description="", published=None, rank=0, publisher=None):
    domain = urllib_domain(url)
    return SearchResult(
        title=title, url=url, domain=domain,
        publisher=publisher or domain, published=published,
        description=description, provider_rank=rank, provider="test",
    )


def urllib_domain(url: str) -> str:
    from urllib.parse import urlparse
    host = urlparse(url).netloc.lower()
    return host[4:] if host.startswith("www.") else host


class FixedProvider(SearchProvider):
    """A provider that returns exactly what a test hands it."""

    name = "fixed"
    label = "Fixed test provider"

    def __init__(self, results=None, error=None):
        self.results = results or []
        self.error = error

    def availability(self):
        return True, "always available"

    async def search(self, query, *, limit=20, days=None, client=None):
        if self.error:
            raise self.error
        return list(self.results)


class TestBingParsing(unittest.TestCase):
    def test_parses_captured_feed(self):
        rows = BingNewsProvider().parse(RSS)
        self.assertGreater(len(rows), 0)
        first = rows[0]
        self.assertTrue(first.title)
        self.assertTrue(first.url.startswith("http"))
        self.assertNotIn("bing.com", first.domain, "the redirect must be unwrapped")
        self.assertIsNotNone(first.published)
        self.assertEqual(first.provider, "bing_news")

    def test_redirect_is_unwrapped_to_publisher(self):
        rows = BingNewsProvider().parse(RSS)
        for row in rows:
            self.assertNotIn("apiclick", row.url)
            self.assertNotIn("bing.com/news", row.url)

    def test_unparseable_payload_raises_provider_error(self):
        with self.assertRaises(SearchError) as ctx:
            BingNewsProvider().parse("this is not xml")
        self.assertEqual(ctx.exception.kind, "provider_error")

    def test_empty_payload_raises_provider_error(self):
        with self.assertRaises(SearchError):
            BingNewsProvider().parse("   ")

    def test_date_filter_drops_old_items(self):
        payload = """<?xml version="1.0"?><rss><channel>
          <item><title>Old</title><link>https://example.com/a</link>
            <pubDate>Mon, 01 Jan 2024 00:00:00 GMT</pubDate></item>
          <item><title>New</title><link>https://example.com/b</link>
            <pubDate>{now}</pubDate></item>
        </channel></rss>""".format(now=datetime.now(timezone.utc).strftime("%a, %d %b %Y %H:%M:%S GMT"))
        rows = BingNewsProvider().parse(payload, days=7)
        self.assertEqual([r.title for r in rows], ["New"])


class TestBingTransport(unittest.TestCase):
    def test_rate_limit_is_reported_as_rate_limit(self):
        def handler(request):
            return httpx.Response(429, text="slow down")

        async def go():
            async with transport(handler) as client:
                await BingNewsProvider().search("gaza", client=client)

        with self.assertRaises(SearchError) as ctx:
            run(go())
        self.assertEqual(ctx.exception.kind, "rate_limit")

    def test_server_error_is_reported(self):
        def handler(request):
            return httpx.Response(503, text="down")

        async def go():
            async with transport(handler) as client:
                await BingNewsProvider().search("gaza", client=client)

        with self.assertRaises(SearchError) as ctx:
            run(go())
        self.assertEqual(ctx.exception.kind, "provider_error")

    def test_timeout_is_reported(self):
        def handler(request):
            raise httpx.ConnectTimeout("too slow")

        async def go():
            async with transport(handler) as client:
                await BingNewsProvider().search("gaza", client=client)

        with self.assertRaises(SearchError) as ctx:
            run(go())
        self.assertEqual(ctx.exception.kind, "timeout")

    def test_empty_query_is_rejected(self):
        async def go():
            await BingNewsProvider().search("   ")

        with self.assertRaises(SearchError):
            run(go())


class TestTavily(unittest.TestCase):
    def test_unavailable_without_key(self):
        provider = TavilyProvider(api_key="")
        usable, reason = provider.availability()
        self.assertFalse(usable)
        self.assertIn("TAVILY_API_KEY", reason)

    def test_search_without_key_refuses(self):
        provider = TavilyProvider(api_key="")

        async def go():
            await provider.search("gaza")

        with self.assertRaises(SearchError) as ctx:
            run(go())
        self.assertEqual(ctx.exception.kind, "not_configured")

    def test_parses_results_with_dates(self):
        payload = {"results": [
            {"title": "A report", "url": "https://www.bbc.co.uk/news/a",
             "content": "text", "score": 0.9, "published_date": "2027-01-01"},
            {"title": "No url"},
        ]}
        rows = TavilyProvider(api_key="k").parse(payload)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].domain, "bbc.co.uk")
        self.assertIsNotNone(rows[0].published)

    def test_rejects_bad_payload(self):
        with self.assertRaises(SearchError):
            TavilyProvider(api_key="k").parse({"unexpected": True})

    def test_auth_error_mapped(self):
        def handler(request):
            return httpx.Response(401, json={"detail": "bad key"})

        async def go():
            async with transport(handler) as client:
                await TavilyProvider(api_key="k").search("gaza", client=client)

        with self.assertRaises(SearchError) as ctx:
            run(go())
        self.assertEqual(ctx.exception.kind, "auth")


class TestProviderSelection(unittest.TestCase):
    def test_auto_prefers_keyless_without_key(self):
        with mock.patch.dict("os.environ", {"SYNTHESIS_SEARCH_PROVIDER": "auto"}, clear=False):
            os_key = mock.patch.dict("os.environ", {"TAVILY_API_KEY": ""}, clear=False)
            with os_key:
                self.assertEqual(resolve_provider().name, "bing_news")

    def test_auto_uses_tavily_when_key_present(self):
        with mock.patch.dict("os.environ", {"SYNTHESIS_SEARCH_PROVIDER": "auto",
                                            "TAVILY_API_KEY": "secret"}, clear=False):
            self.assertEqual(resolve_provider().name, "tavily")

    def test_disabled_provider_reports_why(self):
        with mock.patch.dict("os.environ", {"SYNTHESIS_SEARCH_PROVIDER": "off"}, clear=False):
            provider = resolve_provider()
            self.assertFalse(provider.availability()[0])
            self.assertIn("No search provider", provider.availability()[1])

    def test_unknown_provider_does_not_invent_results(self):
        with mock.patch.dict("os.environ", {"SYNTHESIS_SEARCH_PROVIDER": "wat"}, clear=False):
            provider = resolve_provider()
            self.assertIsInstance(provider, NullProvider)
            self.assertFalse(provider.availability()[0])


class TestNormalization(unittest.TestCase):
    def test_duplicate_urls_collapse(self):
        rows, stats = deduplicate([
            result("Same story", "https://example.com/a"),
            result("Same story", "https://example.com/a"),
        ])
        self.assertEqual(len(rows), 1)
        self.assertEqual(stats["duplicate_urls_collapsed"], 1)

    def test_same_headline_across_domains_is_one_story(self):
        rows, stats = deduplicate([
            result("Israeli strikes kill 14 in Gaza", "https://bbc.co.uk/a"),
            result("Israeli strikes kill 14 in Gaza", "https://msn.com/b"),
        ])
        self.assertEqual(len(rows), 1)
        self.assertEqual(stats["syndicated_copies_collapsed"], 1)
        self.assertEqual(len(rows[0].also_reported_by), 1)

    def test_aggregator_is_not_preferred_as_primary(self):
        rows, _ = deduplicate([
            result("Gaza strikes kill 14", "https://www.msn.com/x", rank=0),
            result("Gaza strikes kill 14", "https://bbc.co.uk/y", rank=1),
        ])
        self.assertEqual(rows[0].domain, "bbc.co.uk")
        self.assertTrue(rows[0].also_reported_by[0]["is_aggregator"])

    def test_different_stories_are_not_merged(self):
        rows, _ = deduplicate([
            result("Gaza strikes kill 14", "https://bbc.co.uk/a"),
            result("Economy grows in 2027", "https://bbc.co.uk/b"),
        ])
        self.assertEqual(len(rows), 2)

    def test_wire_copy_detected(self):
        self.assertEqual(detect_wire("Gaza toll rises (Reuters)"), "Reuters")
        self.assertEqual(detect_wire("By A. Reporter", "GAZA (AP) - Strikes continued"), "Associated Press")
        self.assertIsNone(detect_wire("Plain headline about Gaza"))

    def test_aggregators_identified(self):
        self.assertTrue(is_aggregator("msn.com"))
        self.assertTrue(is_aggregator("news.yahoo.com"))
        self.assertFalse(is_aggregator("bbc.co.uk"))

    def test_unknown_dates_are_kept_and_flagged(self):
        recent = datetime.now(timezone.utc) - timedelta(days=1)
        stale = datetime.now(timezone.utc) - timedelta(days=90)
        rows, _ = deduplicate([
            result("Recent", "https://a.com/1", published=recent),
            result("Stale", "https://b.com/2", published=stale),
            result("Undated", "https://c.com/3", published=None),
        ])
        kept, dropped = filter_by_date(rows, days=7)
        titles = sorted(r.result.title for r in kept)
        self.assertEqual(titles, ["Recent", "Undated"])
        self.assertEqual(dropped, 1)
        undated = [r for r in kept if r.result.title == "Undated"][0]
        self.assertTrue(undated.date_unknown, "unknown dates must be marked, not silently kept")

    def test_relevance_orders_by_query_overlap(self):
        rows, _ = deduplicate([
            result("Unrelated market report", "https://a.com/1", "stocks rose"),
            result("Gaza ceasefire collapse talks", "https://b.com/2", "gaza ceasefire"),
        ])
        ranked = rank(rows, "gaza ceasefire collapse")
        self.assertEqual(ranked[0].result.domain, "b.com")
        self.assertGreater(ranked[0].relevance, ranked[1].relevance)

    def test_original_publisher_outranks_aggregator(self):
        rows, _ = deduplicate([
            result("Gaza ceasefire talks resume", "https://www.msn.com/x", publisher="MSN"),
            result("Gaza ceasefire talks restart", "https://www.bbc.co.uk/y", publisher="BBC News"),
        ])
        ordered = rank(rows, "gaza ceasefire talks")
        self.assertFalse(is_aggregator(ordered[0].domain))
        self.assertTrue(is_aggregator(ordered[-1].domain))

    def test_diversity_spreads_hosts(self):
        rows, _ = deduplicate([
            result("Gaza hospital strike", "https://a.com/1"),
            result("Economy shrinks again", "https://a.com/2"),
            result("Election result challenged", "https://a.com/3"),
            result("Cyclone warning issued", "https://b.com/4"),
        ])
        ordered = diversify(rank(rows, "gaza"), per_domain=1)
        self.assertEqual(len(ordered), 4)
        # One host has three stories and one has a single story: the algorithm
        # must interleave as far as it can, so the lone second host comes before
        # the first host's second story.
        self.assertEqual(ordered[0].domain, "a.com")
        self.assertEqual(ordered[1].domain, "b.com")

    def test_pagination(self):
        rows, _ = deduplicate([result(f"S{i}", f"https://d{i}.com/x") for i in range(5)])
        window, more = paginate(rows, 1, 2)
        self.assertEqual(len(window), 2)
        self.assertTrue(more)
        window, more = paginate(rows, 3, 2)
        self.assertEqual(len(window), 1)
        self.assertFalse(more)


class TestCuratedScope(unittest.TestCase):
    def test_recognised_domain_matches(self):
        self.assertTrue(curated.is_curated("bbc.co.uk"))
        self.assertTrue(curated.is_curated("news.bbc.co.uk"))
        self.assertFalse(curated.is_curated("random-blog.example"))

    def test_scope_filtering(self):
        self.assertTrue(curated.in_scope("bbc.co.uk", "curated"))
        self.assertFalse(curated.in_scope("random-blog.example", "curated"))
        self.assertTrue(curated.in_scope("random-blog.example", "web"))

    def test_exclusions_remove_curated_domains(self):
        with mock.patch.dict("os.environ", {"SYNTHESIS_EXCLUDE_DOMAINS": "bbc.co.uk"}, clear=False):
            curated._load.cache_clear()
            try:
                self.assertFalse(curated.is_curated("bbc.co.uk"))
                self.assertFalse(curated.in_scope("bbc.co.uk", "web"))
            finally:
                curated._load.cache_clear()

    def test_custom_collection_file(self):
        tmp = FIXTURES / "custom_curated.json"
        tmp.write_text(json.dumps({
            "name": "My list", "note": "note",
            "sources": [{"domain": "example.org", "label": "Example", "category": "Test"}],
        }))
        try:
            with mock.patch.dict("os.environ", {"SYNTHESIS_CURATED_SOURCES_FILE": str(tmp)}, clear=False):
                curated._load.cache_clear()
                self.assertTrue(curated.is_curated("example.org"))
                self.assertFalse(curated.is_curated("bbc.co.uk"))
                self.assertEqual(curated.collection_name(), "My list")
        finally:
            curated._load.cache_clear()
            tmp.unlink(missing_ok=True)

    def test_collection_declares_it_is_not_endorsement(self):
        note = curated.describe()["note"].lower()
        self.assertIn("not a claim", note)


class TestRunSearch(unittest.TestCase):
    def search(self, provider, **kwargs):
        return run(run_search(kwargs.pop("query", "gaza"), provider=provider, **kwargs))

    def test_query_required(self):
        out = self.search(FixedProvider(), query="  ")
        self.assertFalse(out["ok"])
        self.assertEqual(out["error_kind"], "query_required")

    def test_unavailable_provider_is_honest(self):
        with mock.patch.dict("os.environ", {"SYNTHESIS_SEARCH_PROVIDER": "off"}, clear=False):
            out = self.search(resolve_provider())
        self.assertFalse(out["ok"])
        self.assertFalse(out["search_available"])
        self.assertIn("No search provider", out["error"])

    def test_provider_failure_surfaces_kind(self):
        provider = FixedProvider(error=SearchError("rate_limit", "slow down", 429))
        out = self.search(provider)
        self.assertFalse(out["ok"])
        self.assertEqual(out["error_kind"], "rate_limit")
        self.assertEqual(out["results"], [])

    def test_results_carry_required_fields(self):
        provider = FixedProvider([result(
            "Gaza strikes kill 14", "https://www.bbc.co.uk/news/a", "At least 14 died",
            datetime.now(timezone.utc),
        )])
        out = self.search(provider)
        self.assertTrue(out["ok"])
        row = out["results"][0]
        for field in ("title", "url", "domain", "publisher", "published", "published_display",
                      "description", "relevance", "relevance_label", "syndication"):
            self.assertIn(field, row)
        self.assertEqual(row["url"], "https://www.bbc.co.uk/news/a")
        self.assertEqual(row["publisher"], "BBC News")
        self.assertTrue(row["curated"])

    def test_curated_scope_hides_others_and_says_so(self):
        provider = FixedProvider([
            result("Gaza strikes kill at least 14", "https://www.bbc.co.uk/news/a"),
            result("Hamas responds to latest proposal", "https://random-blog.example/b"),
        ])
        out = self.search(provider, scope="curated")
        self.assertEqual(out["counts"]["out_of_scope"], 1)
        self.assertEqual(len(out["results"]), 1)
        self.assertTrue(any("outside the curated collection" in n for n in out["notes"]))

    def test_web_scope_keeps_everything(self):
        provider = FixedProvider([
            result("Gaza strikes", "https://random-blog.example/b"),
        ])
        out = self.search(provider, scope="web")
        self.assertEqual(len(out["results"]), 1)

    def test_syndicated_copies_are_reported(self):
        provider = FixedProvider([
            result("Israeli strikes kill 14 in Gaza", "https://www.bbc.co.uk/a"),
            result("Israeli strikes kill 14 in Gaza", "https://www.msn.com/b"),
        ])
        out = self.search(provider)
        self.assertEqual(out["counts"]["syndicated_copies_collapsed"], 1)
        self.assertTrue(any("Republished wire copy" in n or "copies were collapsed" in n
                            for n in out["notes"]))
        self.assertEqual(out["results"][0]["syndication"]["independent_sources"], 1)

    def test_empty_result_set_is_not_an_error(self):
        out = self.search(FixedProvider([]))
        self.assertTrue(out["ok"])
        self.assertEqual(out["results"], [])
        self.assertEqual(out["counts"]["matched"], 0)

    def test_pagination_marks_more(self):
        titles = ["Gaza hospital strike", "Gaza aid convoy halted", "Gaza ceasefire talks",
                  "Gaza fuel shortage", "Gaza school damaged", "Gaza border crossing"]
        provider = FixedProvider([result(t, f"https://d{i}.com/x") for i, t in enumerate(titles)])
        first = self.search(provider, page=1, page_size=2)
        self.assertEqual(len(first["results"]), 2)
        self.assertTrue(first["has_more"])
        last = self.search(provider, page=3, page_size=2)
        self.assertFalse(last["has_more"])

    def test_sources_payload_lists_scopes_and_providers(self):
        with mock.patch.dict("os.environ", {"SYNTHESIS_SEARCH_PROVIDER": "off"}, clear=False):
            payload = sources_payload()
        self.assertEqual({s["id"] for s in payload["scopes"]}, {"web", "curated"})
        self.assertGreater(payload["curated"]["count"], 0)
        self.assertFalse(payload["search"]["available"])


class TestSearchFeedsAnalysis(unittest.TestCase):
    """The point of the milestone: discovered reporting reaches the real engine."""

    def test_selected_urls_reach_the_synthesis_engine(self):
        from app.analyze import analyze
        from app.extract import clean_article_text, domain_of, outlet_name
        from app.models import SourceDoc

        news = json.loads((FIXTURES / "articles.json").read_text())["gaza"]
        by_url = {a["url"]: a for a in news if a.get("text")}
        urls = list(by_url)[:3]

        provider = FixedProvider([result(a["title"], a["url"], published=datetime.now(timezone.utc))
                                  for a in list(by_url.values())[:3]])
        found = run(run_search("gaza", provider=provider))
        self.assertTrue(found["ok"])
        selected = [r["url"] for r in found["results"]]
        self.assertEqual(sorted(selected), sorted(urls))
        # "kills 13" and "kills 17" are conflicting reports of one event, not
        # copies of each other, so both must survive discovery for comparison.
        self.assertEqual(len(selected), 2)

        async def fake_load_document(client, doc_id, url):
            article = by_url[url]
            text = clean_article_text(article["text"], article["title"])
            domain = domain_of(url)
            doc = SourceDoc(id=doc_id, url=url, domain=domain, name=outlet_name(domain),
                            title=article["title"], text=text, word_count=len(text.split()))
            return doc, text

        with mock.patch("app.analyze.load_document", fake_load_document):
            analysis = run(analyze(selected))

        self.assertTrue(analysis["ok"])
        self.assertEqual(analysis["counts"]["sources"], len(urls))
        self.assertTrue(analysis["findings"], "search results must produce findings")
        self.assertIn("narrative", analysis)

    def test_analysis_accepts_provenance(self):
        from app.main import AnalyzeRequest
        req = AnalyzeRequest(urls=["https://a.com/x"], query="gaza", scope="web")
        self.assertEqual(req.query, "gaza")
        self.assertEqual(req.scope, "web")


if __name__ == "__main__":
    unittest.main()
