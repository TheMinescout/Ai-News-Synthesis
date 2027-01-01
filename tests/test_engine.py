"""Engine tests. All use captured article fixtures, so they need no network."""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.analyze import normalize_urls  # noqa: E402
from app.bias import assess_article, comparative_framing  # noqa: E402
from app.claims import extract_claims  # noqa: E402
from app.cluster import align  # noqa: E402
from app.conflict import detect_conflicts  # noqa: E402
from app.extract import clean_article_text, domain_of, outlet_name  # noqa: E402
from app.models import Claim, Cluster, SourceDoc  # noqa: E402
from app.align_feats import Corpus, pair_features  # noqa: E402
from app.synthesis import (CAPS, SUPPORT_THRESHOLD, build_findings,  # noqa: E402
                           confidence_label, score_confidence)
from app.text import extract_numbers, split_sentences  # noqa: E402

FIXTURES = json.loads((ROOT / "tests" / "fixtures" / "articles.json").read_text())


def build_story(name: str):
    docs: dict[str, SourceDoc] = {}
    claims: list[Claim] = []
    for article in FIXTURES[name]:
        if not article.get("text"):
            continue
        text = clean_article_text(article["text"], article["title"])
        domain = domain_of(article["url"])
        docs[article["source"]] = SourceDoc(
            id=article["source"], url=article["url"], domain=domain,
            name=outlet_name(domain), title=article["title"], text=text,
            word_count=len(text.split()))
        claims.extend(extract_claims(article["source"], text))
    return docs, claims


class TestCertaintyCeilings(unittest.TestCase):
    """The product promise: no finding may outrank the corroboration behind it."""

    def test_confidence_never_exceeds_status_cap(self):
        for status, cap in CAPS.items():
            for n_support in range(1, 9):
                for n_sources in (1, 2, 3, 5, 8):
                    c = score_confidence(status, n_support, n_sources, 0, True)
                    self.assertLessEqual(c, cap + 1e-9,
                                         f"{status} n={n_support} produced {c} > cap {cap}")

    def test_single_source_cannot_be_high_confidence(self):
        c = score_confidence("single_source", 1, 1, 0, True)
        self.assertLessEqual(c, CAPS["single_source"])
        self.assertIn(confidence_label(c), ("low",))

    def test_repetition_within_one_source_does_not_raise_confidence(self):
        """Ten mentions by the same outlet must not approach a corroborated score."""
        repeated = score_confidence("single_source", 9, 1, 0, True)
        corroborated = score_confidence("corroborated", 2, 2, 0, False)
        self.assertLess(repeated, corroborated)

    def test_conflicts_lower_confidence(self):
        clean = score_confidence("contested", 2, 3, 0)
        fought = score_confidence("contested", 2, 3, 3)
        self.assertLess(fought, clean)

    def test_only_established_reaches_strong_label(self):
        self.assertEqual(confidence_label(CAPS["established"]), "strong")
        for status in ("corroborated", "contested", "single_source", "opinion"):
            self.assertNotEqual(confidence_label(CAPS[status]), "strong",
                                f"{status} must not read as strong")


class TestStatusWording(unittest.TestCase):
    def _finding(self, n_sources: int, conflicts=None):
        claims = [Claim(id=f"s{i}-c0", source_id=f"s{i}", text="Officials said the bridge closed on Friday.",
                        index=0, score=0.5, content={"offic", "bridg", "clos", "friday"})
                  for i in range(n_sources)]
        docs = {f"s{i}": SourceDoc(id=f"s{i}", url="https://x.test/a", domain="x.test",
                                   name=f"Outlet{i}", title="t", text="body") for i in range(n_sources)}
        cluster = Cluster(id="K1", claims=claims, source_ids=[c.source_id for c in claims])
        return build_findings(claims, [cluster], conflicts or [], docs)[0]

    def test_one_source_is_never_phrased_as_agreement(self):
        f = self._finding(1)
        self.assertEqual(f.status, "single_source")
        self.assertTrue(f.claim.startswith("Only "), f.claim)
        for phrase in ("Multiple outlets", "At least two outlets", "agree"):
            self.assertNotIn(phrase, f.claim)

    def test_two_sources_are_corroborated_not_established(self):
        f = self._finding(2)
        self.assertEqual(f.status, "corroborated")
        self.assertNotIn("Multiple outlets", f.claim)

    def test_three_sources_are_established(self):
        f = self._finding(3)
        self.assertEqual(f.status, "established")
        self.assertTrue(f.claim.startswith("Multiple outlets"))

    def test_wording_does_not_capitalise_mid_sentence(self):
        f = self._finding(1)
        self.assertNotIn("that The", f.claim)
        self.assertNotIn("that Seven", f.claim)


class TestRealArticles(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.docs, cls.claims = build_story("gaza")
        cls.clusters = align(cls.claims)
        cls.conflicts = detect_conflicts(cls.claims)
        cls.corpus = Corpus(cls.claims)
        cls.findings = build_findings(cls.claims, cls.clusters, cls.conflicts, cls.docs,
                                      corpus=cls.corpus)

    def test_two_sources_were_parsed(self):
        self.assertGreaterEqual(len(self.docs), 2)

    def test_casualty_toll_disagreement_is_detected(self):
        """BBC reports 13 killed, Al Jazeera 17. This is the headline disagreement."""
        numeric = [c for c in self.conflicts if c.kind == "numeric"]
        self.assertTrue(numeric, "the 13-vs-17 discrepancy was not detected")
        pairs = {(c.source_a, c.source_b) for c in numeric}
        self.assertIn(("bbc", "aljazeera"), pairs)
        values = {c.value_a for c in numeric} | {c.value_b for c in numeric}
        self.assertIn("13", values)
        self.assertIn("17", values)

    def test_contested_finding_states_both_sides(self):
        contested = [f for f in self.findings if f.status == "contested"]
        self.assertTrue(contested)
        f = contested[0]
        self.assertIn("13", f.claim)
        self.assertIn("17", f.claim)
        self.assertIn("BBC", f.claim)
        self.assertIn("Al Jazeera", f.claim)

    def test_no_finding_exceeds_its_cap(self):
        for f in self.findings:
            self.assertLessEqual(f.confidence, CAPS[f.status] + 1e-9,
                                 f"{f.status} finding at {f.confidence}")

    def test_no_established_with_only_two_sources(self):
        self.assertFalse([f for f in self.findings if f.status == "established"])

    def test_contested_findings_carry_both_original_sentences(self):
        for f in self.findings:
            if f.status == "contested" and f.conflicts:
                c = f.conflicts[0]
                self.assertTrue(c.claim_a and c.claim_b)
                self.assertNotEqual(c.claim_a, c.claim_b)

    def test_every_finding_cites_sources(self):
        for f in self.findings:
            self.assertTrue(f.sources)
            self.assertTrue(f.quotes)
            for q in f.quotes:
                self.assertIn(q["source"], self.docs)

    def test_cited_support_really_supports_the_lead_claim(self):
        """Every quote under a corroborated or established finding must itself pair
        with that finding's lead claim. Otherwise an over-wide cluster would present
        unrelated sentences as agreement."""
        by_text = {c.text: c for c in self.claims}
        for f in self.findings:
            if f.status in ("single_source", "contested"):
                continue
            lead = by_text[f.quotes[0]["text"]]
            for q in f.quotes[1:]:
                score, _ = pair_features(lead, by_text[q["text"]], self.corpus)
                self.assertGreaterEqual(score, SUPPORT_THRESHOLD,
                                        f"quote not supporting lead: {q['text'][:60]}")

    def test_different_casualty_populations_are_not_merged_as_support(self):
        """BBC's 'seven civilians' must not be propped up by a claim about
        'seven soldiers' that only happens to share the number seven."""
        for f in self.findings:
            if f.status not in ("corroborated", "established"):
                continue
            texts = [q["text"].lower() for q in f.quotes]
            if any("civilian" in t or "children" in t for t in texts):
                self.assertFalse(any("soldier" in t for t in texts),
                                 "civilians and soldiers merged into one support set")

    def test_claim_text_comes_from_the_article(self):
        joined = " ".join(d.text for d in self.docs.values())
        for f in self.findings:
            for q in f.quotes:
                self.assertIn(q["text"][:40], joined)


class TestNumberHandling(unittest.TestCase):
    def test_word_numbers_are_read_as_quantities(self):
        nums = extract_numbers("Thirteen Palestinians have been killed in the strikes.")
        self.assertIn(13.0, [n["value"] for n in nums])

    def test_dates_are_not_quantities(self):
        nums = extract_numbers("The vote was held on 1 January 2027 in Washington.")
        values = [n["value"] for n in nums]
        self.assertNotIn(2027.0, values)
        self.assertNotIn(1.0, values)

    def test_abbreviations_do_not_split_sentences(self):
        sents = split_sentences("The U.S. Treasury said Mr. Smith would visit. It was brief.")
        self.assertEqual(len(sents), 2)


class TestBiasHonesty(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.docs, cls.claims = build_story("gaza")
        cls.biases = {sid: assess_article(d) for sid, d in cls.docs.items()}

    def test_stance_is_not_invented(self):
        for b in self.biases.values():
            self.assertIsNone(b.stance)
            self.assertEqual(b.stance_confidence, "unknown")
            self.assertIn("cannot be checked", b.stance_basis)

    def test_no_accuracy_field_is_produced(self):
        payload = json.dumps([b.__dict__ for b in self.biases.values()], default=str).lower()
        self.assertNotIn('"accuracy"', payload)

    def test_disclaimer_present(self):
        for b in self.biases.values():
            self.assertIn("not measures of accuracy", b.disclaimer)

    def test_intensity_evidence_is_traceable_to_the_text(self):
        for sid, b in self.biases.items():
            intensity = next(d for d in b.dimensions if d.key == "intensity")
            for item in intensity.evidence:
                self.assertIn(item["term"].lower(), self.docs[sid].text.lower())

    def test_comparative_framing_is_relative_and_flagged(self):
        framing = comparative_framing(self.docs, self.biases, self.claims)
        self.assertEqual(len(framing), len(self.docs))
        for item in framing:
            self.assertIn("comparison only", item["basis"])
            self.assertIn("Not a political classification", item["basis"])


class TestUrlHandling(unittest.TestCase):
    def test_rejects_non_urls(self):
        urls, rejected = normalize_urls(["not a url"])
        self.assertEqual(urls, [])
        self.assertTrue(rejected)

    def test_deduplicates(self):
        urls, _ = normalize_urls(["https://a.test/x", "https://a.test/x"])
        self.assertEqual(len(urls), 1)

    def test_caps_at_eight(self):
        urls, rejected = normalize_urls([f"https://a.test/{i}" for i in range(12)])
        self.assertEqual(len(urls), 8)
        self.assertEqual(len(rejected), 4)

    def test_adds_scheme(self):
        urls, _ = normalize_urls(["bbc.co.uk/news"])
        self.assertEqual(urls[0], "https://bbc.co.uk/news")


class TestStorage(unittest.TestCase):
    def test_roundtrip(self):
        import os
        import tempfile
        from app import config, storage

        with tempfile.TemporaryDirectory() as tmp:
            original = config.DB_PATH
            config.DB_PATH = Path(tmp) / "t.db"
            storage.DB_PATH = config.DB_PATH
            storage._ready = False
            try:
                storage.init()
                payload = {"topic": "Test", "counts": {"sources": 2},
                           "narrative": {"certainty": {"score": 0.4}},
                           "sources": [{"domain": "a.test", "url": "https://a.test/1",
                                        "word_count": 100,
                                        "bias": {"dimensions": [{"key": "intensity", "score": 0.1}]}}]}
                aid = storage.save_analysis(payload)
                stored = storage.get_analysis(aid)
                self.assertIsNotNone(stored)
                self.assertEqual(stored["payload"]["topic"], "Test")
                self.assertEqual(storage.source_metric_rows("a.test")[0]["intensity"], 0.1)
                self.assertEqual(storage.source_domains()[0]["domain"], "a.test")
            finally:
                config.DB_PATH = original
                storage.DB_PATH = original
                storage._ready = False


if __name__ == "__main__":
    unittest.main(verbosity=2)
