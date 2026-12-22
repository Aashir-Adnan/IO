"""Clustering primitives — pure numpy, deterministic, no model call.

A cluster is represented by the unnormalised sum of its members' (unit)
embeddings; its centroid is that sum normalised. A new face joins the nearest
centroid by cosine similarity if it clears `threshold` and the user hasn't said
"not this person" for that cluster; otherwise it starts a new cluster.
"""
from __future__ import annotations

import numpy as np

__all__ = ["unit", "best_cluster", "plan_merges"]


def unit(v) -> np.ndarray:
    v = np.asarray(v, dtype=np.float64)
    n = float(np.linalg.norm(v))
    return v / n if n else v


def best_cluster(emb, ids: list[int], sums: np.ndarray, *, threshold: float,
                 excluded: frozenset[int] | set[int] = frozenset()) -> tuple[int | None, float]:
    """(cluster id, similarity) of the nearest allowed centroid, or (None, best)
    when none clears the threshold. Ties break on the lower id."""
    if not ids:
        return None, -1.0
    e = unit(emb)
    norms = np.linalg.norm(sums, axis=1)
    norms[norms == 0] = 1.0
    sims = (sums / norms[:, None]) @ e
    best, best_sim = None, -1.0
    for i in np.argsort(-sims, kind="stable"):
        cid = ids[int(i)]
        if cid in excluded:
            continue
        best, best_sim = cid, float(sims[int(i)])
        break
    if best is None or best_sim < threshold:
        return None, best_sim
    return best, best_sim


def plan_merges(ids: list[int], sums: np.ndarray, counts: list[int], *, threshold: float,
                forbidden: set[frozenset[int]] | None = None) -> list[tuple[int, int]]:
    """Greedy agglomeration of clusters whose centroids are ≥ threshold apart.
    Returns [(keep, drop)] in the order to apply. The larger cluster survives
    (ties: lower id). A pair in `forbidden` (cannot-link, two different named
    people, hidden vs visible) is never merged — and a merged cluster inherits
    its parts' prohibitions."""
    forbidden = {frozenset(p) for p in (forbidden or set())}
    sums = np.asarray(sums, dtype=np.float64).copy()
    alive = {cid: i for i, cid in enumerate(ids)}
    n = dict(zip(ids, counts))
    out: list[tuple[int, int]] = []
    while len(alive) > 1:
        order = sorted(alive)                      # deterministic scan
        idx = [alive[c] for c in order]
        m = sums[idx]
        norms = np.linalg.norm(m, axis=1)
        norms[norms == 0] = 1.0
        u = m / norms[:, None]
        sim = u @ u.T
        np.fill_diagonal(sim, -1.0)
        pair = None
        # strongest allowed pair above the threshold
        flat = np.dstack(np.unravel_index(np.argsort(-sim, axis=None, kind="stable"), sim.shape))[0]
        for a, b in flat:
            if sim[a, b] < threshold:
                break
            if a < b and frozenset((order[a], order[b])) not in forbidden:
                pair = (order[a], order[b])
                break
        if pair is None:
            break
        a, b = pair
        keep, drop = (a, b) if (n[a], -a) >= (n[b], -b) else (b, a)
        sums[alive[keep]] += sums[alive[drop]]
        n[keep] += n[drop]
        del alive[drop]
        # the survivor inherits the dropped cluster's prohibitions
        forbidden |= {frozenset((keep, next(iter(p - {drop}))))
                      for p in list(forbidden) if drop in p and len(p) == 2}
        out.append((keep, drop))
    return out
