"""Turn aligned claims into findings with calibrated certainty.

Two rules are enforced in code, not in prose:

1. A finding may only be labelled `established` when at least three independent
   outlets report it. Two outlets is `corroborated`, one is `single_source`.
2. Every status has a hard confidence ceiling. No amount of source count can push
   a single-source claim above the ceiling, because the bottleneck is corroboration,
   not repetition.

Sentences are generated from the status, so the wording cannot drift more certain
than the status allows.
"""
from __future__ import annotations

from .align_feats import Corpus, primary_figure
from .models import Claim, Cluster, Conflict, Finding, SourceDoc
from .text import STOP, WORD_NUM

_LOWER_START = set(STOP) | set(WORD_NUM) | {
    "dozens", "at", "more", "hundreds", "thousands", "over", "under", "nearly", "about",
}

BASE = {"established": 0.70, "corroborated": 0.58, "contested": 0.35,
        "single_source": 0.30, "opinion": 0.28}
CAPS = {"established": 0.85, "corroborated": 0.75, "contested": 0.55,
        "single_source": 0.42, "opinion": 0.35}
LABELS = ((0.80, "strong"), (0.62, "good"), (0.42, "moderate"), (0.0, "low"))

STATUS_TITLE = {
    "established": "Reported consistently across outlets",
    "corroborated": "Corroborated by more than one outlet",
    "contested": "Accounts conflict",
    "single_source": "Reported by one outlet only",
    "opinion": "Interpretation, not a reported fact",
}


def confidence_label(c: float) -> str:
    for threshold, label in LABELS:
        if c >= threshold:
            return label
    return "low"


def score_confidence(status: str, n_support: int, n_sources: int,
                     n_conflicts: int = 0, attributed: bool = False) -> float:
    c = BASE.get(status, 0.3)
    c += min(0.10, 0.04 * max(0, n_support - 1))
    if status in ("established", "corroborated") and n_sources:
        c += 0.10 * min(1.0, n_support / n_sources)
    if attributed:
        c += 0.03
    if status == "contested":
        c -= 0.03 * min(n_conflicts, 3)
    c = min(c, CAPS.get(status, 0.55))
    return round(max(0.05, min(0.92, c)), 3)


def _status_for(cluster: Cluster, conflicts: list[Conflict]) -> tuple[str, str]:
    n = len(cluster.source_ids)
    if conflicts:
        return "contested", f"{len(cluster.source_ids)} outlets report this, but disagree on the details."
    if n >= 3:
        return "established", f"{n} independent outlets report this consistently."
    if n == 2:
        return "corroborated", "Two outlets report this; a third would make it robust."
    if cluster.claims and cluster.claims[0].opinion:
        return "opinion", "This is interpretation, not a reported fact."
    return "single_source", "Only one outlet in this comparison reports this."


def _quote(claim: Claim, name: str) -> dict:
    return {"source": claim.source_id, "source_name": name,
            "text": claim.text, "url_source": claim.source_id}


def _embed(text: str) -> str:
    """Lowercase a sentence's opening word when embedding it mid-sentence, so prose
    does not read 'reports that The Israeli military' or 'that Seven people'."""
    first = text.split(" ", 1)[0].strip(",;:")
    if first.lower() in _LOWER_START:
        return text[0].lower() + text[1:]
    return text


def _contested_prose(conflicts: list[Conflict], names: dict[str, str]) -> str:
    """A contested finding must lead with the disagreement itself. Printing one
    outlet's sentence as the headline would smuggle a side into the summary."""
    if not conflicts:
        return "The outlets report this differently."
    c = conflicts[0]
    a = names.get(c.source_a, c.source_a)
    b = names.get(c.source_b, c.source_b)
    if c.kind == "numeric":
        return (f"The outlets disagree on a figure for the same event: {a} reports "
                f"{c.value_a}, while {b} reports {c.value_b}.")
    if c.kind == "negation":
        return f"{a} and {b} contradict each other on this point."
    if c.kind == "opposition":
        return f"{a} and {b} describe this moving in opposite directions."
    if c.kind == "timing":
        return f"The outlets attach different dates to this event: {a} says {c.value_a}, {b} says {c.value_b}."
    return "The outlets report this differently."


def _prose(status: str, claim_text: str, names: list[str]) -> str:
    embedded = _embed(claim_text)
    if status == "established":
        return f"Multiple outlets report that {embedded}"
    if status == "corroborated":
        return f"At least two outlets report that {embedded}"
    if status == "single_source":
        return f"Only {names[0]} reports that {embedded}"
    if status == "opinion":
        return f"{names[0]} frames this as interpretation: {embedded}"
    return claim_text


def build_findings(claims: list[Claim], clusters: list[Cluster],
                   conflicts: list[Conflict], docs: dict[str, SourceDoc],
                   corpus=None) -> list[Finding]:
    by_id = {c.id: c for c in claims}
    cluster_of: dict[str, int] = {}
    for i, cl in enumerate(clusters):
        for c in cl.claims:
            cluster_of[c.id] = i
    names = {k: v.name for k, v in docs.items()}
    n_sources = max(1, len(docs))

    findings: list[Finding] = []
    used: set[str] = set()

    # Group conflicts so each contested event is emitted once, even when several
    # figure disagreements land on the same pair of clusters.
    groups: dict[tuple, list[Conflict]] = {}
    for cfl in conflicts:
        a, b = by_id.get(cfl.claim_a_id), by_id.get(cfl.claim_b_id)
        if not a or not b:
            continue
        ia, ib = cluster_of.get(a.id), cluster_of.get(b.id)
        key = (min(ia, ib), max(ia, ib)) if ia is not None and ib is not None else ("x", a.id, b.id)
        groups.setdefault(key, []).append(cfl)

    for key, cfls in groups.items():
        member_ids: list[str] = []
        for cfl in cfls:
            for cid in (cfl.claim_a_id, cfl.claim_b_id):
                if cid not in member_ids:
                    member_ids.append(cid)
        members = [by_id[cid] for cid in member_ids if cid in by_id]
        if not members:
            continue
        clusters_touched = {cluster_of.get(m.id) for m in members} - {None}
        if len(clusters_touched) == 1:
            cl = clusters[clusters_touched.pop()]
            members = cl.claims
        merged = Cluster(id=f"K{members[0].id}", claims=members,
                         source_ids=list(dict.fromkeys(m.source_id for m in members)))
        candidates = [c for c in clusters if c.id in {clusters[k].id for k in clusters_touched}] \
            if len(clusters_touched) > 1 else []
        reasons: list[str] = []
        for cl in candidates:
            for r in getattr(cl, "alignment_reasons", []):
                if r not in reasons:
                    reasons.append(r)
        merged.alignment_reasons = reasons[:4]
        findings.append(_make_finding(merged, cfls, docs, names, n_sources,
                                     status_override="contested", corpus=corpus))
        for m in members:
            used.add(m.id)

    for cl in clusters:
        remaining = [c for c in cl.claims if c.id not in used]
        if not remaining:
            continue
        trimmed = Cluster(id=cl.id, claims=remaining,
                          source_ids=list(dict.fromkeys(c.source_id for c in remaining)))
        trimmed.alignment_reasons = getattr(cl, "alignment_reasons", [])
        findings.append(_make_finding(trimmed, [], docs, names, n_sources, corpus=corpus))

    findings.sort(key=lambda f: (f.status != "contested", -f.confidence))
    return findings


SUPPORT_THRESHOLD = 0.45


def _support_claims(cluster: Cluster, corpus) -> tuple[list[Claim], list[str], list[str]]:
    """Keep only cluster members that genuinely support the lead claim.

    A cluster is a topic group, and over-grouping is tolerable. Presenting grouped
    claims as *support* is not: listing "seven soldiers killed" under a claim about
    seven civilians would inflate apparent corroboration. Support is re-tested
    against the lead claim, and the source count is recomputed from what survives.
    """
    lead = cluster.claims[0]
    if len(cluster.claims) == 1:
        return [lead], list(cluster.source_ids), list(getattr(cluster, "alignment_reasons", []))
    from .align_feats import pair_features

    support = [lead]
    reasons: list[str] = []
    for cand in cluster.claims[1:]:
        score, why = pair_features(lead, cand, corpus)
        if score >= SUPPORT_THRESHOLD:
            support.append(cand)
            for r in why:
                if r not in reasons:
                    reasons.append(r)
    source_ids = list(dict.fromkeys(c.source_id for c in support))
    return support, source_ids, reasons


def _make_finding(cluster: Cluster, conflicts: list[Conflict], docs: dict[str, SourceDoc],
                  names: dict[str, str], n_sources: int,
                  status_override: str | None = None,
                  corpus=None) -> Finding:
    if corpus:
        support, support_sources, support_reasons = _support_claims(cluster, corpus)
    else:
        support = cluster.claims
        support_sources = list(cluster.source_ids)
        support_reasons = list(getattr(cluster, "alignment_reasons", []))
    lead = support[0]
    support_cluster = Cluster(id=cluster.id, claims=support, source_ids=support_sources)

    status, reason = _status_for(support_cluster, conflicts)
    if status_override:
        status = status_override
        reason = "The outlets report the same event but give different details."
        # Contested findings come from a conflict pair, whose members support the
        # comparison by construction, so the full set is kept.
        support = cluster.claims
        support_sources = list(cluster.source_ids)

    n_support = len(support_sources)
    conf = score_confidence(status, n_support, n_sources, len(conflicts), lead.attributed)
    src_names = [names.get(s, s) for s in support_sources]
    caveats: list[str] = []
    if status == "single_source":
        caveats.append("Not corroborated by any other outlet in this comparison.")
    if status == "corroborated":
        caveats.append("Two outlets is the minimum for corroboration, not proof.")
    if conflict_text := [c for c in conflicts]:
        vals = {c.value_a for c in conflict_text if c.value_a}
        vals |= {c.value_b for c in conflict_text if c.value_b}
        if vals:
            caveats.append("Reported figures differ between sources.")
    quotes = []
    for c in support[:4]:
        quotes.append({"source": c.source_id, "source_name": names.get(c.source_id, c.source_id),
                       "text": c.text, "attributed": c.attributed, "hedged": c.hedged})

    # For a contested finding the conflict box already shows why the two sentences
    # are about the same quantity; the cluster's notes would describe a different
    # claim pair and read as a contradiction.
    reasons = [] if status == "contested" else support_reasons[:4]

    return Finding(
        id=cluster.id,
        status=status,
        claim=(_contested_prose(conflicts, names) if status == "contested"
               else _prose(status, lead.text, src_names)),
        sources=support_sources,
        source_names=src_names,
        confidence=conf,
        confidence_label=confidence_label(conf),
        status_reason=reason,
        quotes=quotes,
        conflicts=conflicts,
        caveats=caveats,
        alignment_reasons=reasons,
    )


def coverage_matrix(clusters: list[Cluster], docs: dict[str, SourceDoc]) -> list[dict]:
    """Which outlets cover which shared events. Omission is context, not deception."""
    rows = []
    for cl in clusters:
        if len(cl.source_ids) < 2:
            continue
        rows.append({
            "id": cl.id,
            "claim": cl.claims[0].text,
            "covered_by": list(cl.source_ids),
            "missing_from": [d for d in docs if d not in cl.source_ids],
            "alignment_reasons": getattr(cl, "alignment_reasons", []),
        })
    rows.sort(key=lambda r: -len(r["covered_by"]))
    return rows
