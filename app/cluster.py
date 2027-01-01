"""Cross-source claim alignment.

Average-linkage agglomerative clustering over structured pair features. Single
linkage was rejected because it chains unrelated sub-events into one blob.
"""
from __future__ import annotations

from .align_feats import Corpus, pair_features
from .models import Claim, Cluster


def align(claims: list[Claim], threshold: float = 0.46) -> list[Cluster]:
    if not claims:
        return []
    corpus = Corpus(claims)
    n = len(claims)
    sim: dict[tuple[int, int], float] = {}
    reasons: dict[tuple[int, int], list[str]] = {}
    for i in range(n):
        for j in range(i + 1, n):
            s, why = pair_features(claims[i], claims[j], corpus)
            sim[(i, j)] = s
            reasons[(i, j)] = why

    groups: list[list[int]] = [[i] for i in range(n)]

    def avg_link(g1: list[int], g2: list[int]) -> float:
        vals = [sim[(min(a, b), max(a, b))] for a in g1 for b in g2]
        return sum(vals) / len(vals) if vals else 0.0

    while True:
        best: tuple[float, int, int] | None = None
        for gi in range(len(groups)):
            for gj in range(gi + 1, len(groups)):
                s = avg_link(groups[gi], groups[gj])
                if best is None or s > best[0]:
                    best = (s, gi, gj)
        if best is None or best[0] < threshold:
            break
        _, gi, gj = best
        groups[gi] = groups[gi] + groups[gj]
        del groups[gj]

    groups.sort(key=lambda g: -len(g))
    clusters: list[Cluster] = []
    for gi, idxs in enumerate(groups):
        members = sorted((claims[i] for i in idxs), key=lambda c: (-c.score, c.index))
        srcs: list[str] = []
        for c in members:
            if c.source_id not in srcs:
                srcs.append(c.source_id)
        why: list[str] = []
        for x in range(len(idxs)):
            for y in range(x + 1, len(idxs)):
                key = (min(idxs[x], idxs[y]), max(idxs[x], idxs[y]))
                for r in reasons.get(key, []):
                    if r not in why:
                        why.append(r)
        cl = Cluster(id=f"K{gi + 1}", claims=members, source_ids=srcs)
        cl.alignment_reasons = why[:4]
        clusters.append(cl)
    return clusters
