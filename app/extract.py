"""Fetching and article-body extraction."""
from __future__ import annotations

import re
from urllib.parse import urlparse

import httpx
import trafilatura

from .models import SourceDoc
from .text import content_set, split_sentences

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36")
HEADERS = {
    "User-Agent": UA,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    "Upgrade-Insecure-Requests": "1",
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "none",
}

BLOCK_MARKERS = re.compile(
    r"(access denied|are you a robot|captcha|enable javascript|subscribe to continue|"
    r"this content is not available|403 forbidden|paywall|create a free account)", re.I)

OUTLET_NAMES = {
    "bbc.co.uk": "BBC News", "bbc.com": "BBC News", "aljazeera.com": "Al Jazeera",
    "france24.com": "France 24", "nbcnews.com": "NBC News", "cbsnews.com": "CBS News",
    "news.sky.com": "Sky News", "sky.com": "Sky News", "reuters.com": "Reuters",
    "apnews.com": "AP", "nytimes.com": "The New York Times", "washingtonpost.com": "The Washington Post",
    "theguardian.com": "The Guardian", "foxnews.com": "Fox News", "npr.org": "NPR",
    "wsj.com": "The Wall Street Journal", "politico.com": "Politico", "vox.com": "Vox",
    "theverge.com": "The Verge", "arstechnica.com": "Ars Technica", "dw.com": "DW",
    "smh.com.au": "The Sydney Morning Herald", "abc.net.au": "ABC News (AU)",
    "huffpost.com": "HuffPost", "nationalreview.com": "National Review",
    "breitbart.com": "Breitbart", "propublica.org": "ProPublica", "time.com": "TIME",
    "theatlantic.com": "The Atlantic", "economist.com": "The Economist",
    "bloomberg.com": "Bloomberg", "ft.com": "Financial Times", "cnbc.com": "CNBC",
    "usatoday.com": "USA Today", "axios.com": "Axios", "newsweek.com": "Newsweek",
    "latimes.com": "Los Angeles Times", "npr.org": "NPR", "csmonitor.com": "CS Monitor",
    "thehill.com": "The Hill", "thedailybeast.com": "The Daily Beast",
    # Domains that appear in news search results rather than in pasted URLs.
    "usnews.com": "U.S. News", "msn.com": "MSN", "aol.co.uk": "AOL UK",
    "arabnews.com": "Arab News", "trtworld.com": "TRT World",
    "timesofisrael.com": "The Times of Israel", "thedailystar.net": "The Daily Star",
    "aa.com.tr": "Anadolu Agency", "newarab.com": "The New Arab",
    "middleeastmonitor.com": "Middle East Monitor", "myjoyonline.com": "MyJoyOnline",
    "chicagotribune.com": "Chicago Tribune", "wfla.com": "WFLA",
    "israelnationalnews.com": "Israel National News", "moderndiplomacy.eu": "Modern Diplomacy",
    "yahoo.com": "Yahoo News", "newsbreak.com": "NewsBreak", "biztoc.com": "Biztoc",
    "memri.org": "MEMRI", "i24news.tv": "i24NEWS", "jpost.com": "The Jerusalem Post",
    "haaretz.com": "Haaretz", "middleeasteye.net": "Middle East Eye",
    "presstv.ir": "Press TV", "english.alarabiya.net": "Al Arabiya English",
}


def domain_of(url: str) -> str:
    host = urlparse(url).netloc.lower()
    return host[4:] if host.startswith("www.") else host


def outlet_name(domain: str) -> str:
    if domain in OUTLET_NAMES:
        return OUTLET_NAMES[domain]
    for d, name in OUTLET_NAMES.items():
        if domain.endswith("." + d):
            return name
    base = domain.split(".")[0]
    return base.replace("-", " ").title()


class FetchError(Exception):
    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind
        self.message = message


async def fetch_html(client: httpx.AsyncClient, url: str) -> str:
    try:
        r = await client.get(url, headers=HEADERS, follow_redirects=True)
    except httpx.TimeoutException:
        raise FetchError("timeout", "The site did not respond in time.")
    except httpx.HTTPError as exc:
        raise FetchError("network", f"Could not reach the site ({type(exc).__name__}).")

    if r.status_code in (401, 402, 403, 429):
        raise FetchError("blocked", f"The publisher refused automated access (HTTP {r.status_code}).")
    if r.status_code >= 400:
        raise FetchError("http", f"The publisher returned HTTP {r.status_code}.")

    html = r.text
    if len(html) < 600 and BLOCK_MARKERS.search(html):
        raise FetchError("blocked", "The publisher served a bot-check or paywall page.")
    return html


def extract_article(url: str, html: str) -> tuple[str, str, str | None, str | None]:
    body = trafilatura.extract(html, include_comments=False, include_tables=False,
                               include_formatting=False, favor_recall=True)
    meta = trafilatura.extract_metadata(html)
    title = getattr(meta, "title", None) if meta else None
    published = getattr(meta, "date", None) if meta else None
    author = getattr(meta, "author", None) if meta else None
    if not body:
        raise FetchError("no_content", "No readable article body was found on the page.")
    if len(body) < 400:
        raise FetchError("too_short", "The extracted body was too short to analyse "
                                      "(likely a paywall or a video-only page).")
    return body, (title or ""), published, author


def clean_article_text(text: str, title: str | None) -> str:
    """Drop the headline and trailing boilerplate so the headline is not itself
    counted as a claim (it would double-count the story's framing)."""
    lines = [ln.strip() for ln in text.split("\n")]
    if title and lines:
        tt = content_set(title)
        for _ in range(2):
            if not lines:
                break
            lt = content_set(lines[0])
            if tt and lt and len(tt & lt) / len(tt | lt) >= 0.5:
                lines.pop(0)
            else:
                break
    if lines:
        sents = split_sentences(lines[0])
        if sents and len(sents[0]) < 60 and lines[0].lower().startswith("published"):
            lines.pop(0)
    lines = [ln for ln in lines if ln and ln.lower() not in ("published", "updated")]
    return "\n".join(lines)


async def load_document(client: httpx.AsyncClient, doc_id: str, url: str) -> tuple[SourceDoc, str]:
    dom = domain_of(url)
    name = outlet_name(dom)
    try:
        html = await fetch_html(client, url)
        body, title, published, author = extract_article(url, html)
    except FetchError as exc:
        return (SourceDoc(id=doc_id, url=url, domain=dom, name=name, title="", text="",
                          ok=False, error=exc.message, error_kind=exc.kind), "")
    text = clean_article_text(body, title)
    doc = SourceDoc(id=doc_id, url=url, domain=dom, name=name, title=title or name,
                    text=text, published=published, author=author, ok=True,
                    word_count=len(text.split()))
    return doc, text
