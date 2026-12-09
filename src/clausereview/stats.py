"""Uncertainty for small eval sets: contract-clustered percentile bootstrap and Wilson intervals.

Questions about the same contract are not independent (one hard contract can sink several questions), so the
bootstrap resamples contracts, not questions.
"""

from __future__ import annotations

import math
import random
from collections import defaultdict


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float] | None:
    if n == 0:
        return None
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return round(max(0.0, c - h), 3), round(min(1.0, c + h), 3)


def cluster_bootstrap(values: list[float], clusters: list[str], n_boot: int = 2000, seed: int = 0,
                      alpha: float = 0.05) -> tuple[float, float] | None:
    """95% percentile CI of mean(values), resampling clusters with replacement."""
    if not values:
        return None
    by: dict[str, list[float]] = defaultdict(list)
    for v, c in zip(values, clusters):
        by[c].append(v)
    keys = sorted(by)
    rng = random.Random(seed)
    means = []
    for _ in range(n_boot):
        s = n = 0.0
        for _ in keys:
            vs = by[keys[rng.randrange(len(keys))]]
            s += sum(vs)
            n += len(vs)
        means.append(s / n if n else 0.0)
    means.sort()
    lo = means[int(alpha / 2 * n_boot)]
    hi = means[min(n_boot - 1, int((1 - alpha / 2) * n_boot))]
    return round(lo, 3), round(hi, 3)


def paired_bootstrap_diff(a: list[float], b: list[float], clusters: list[str], n_boot: int = 2000,
                          seed: int = 0) -> dict:
    """Mean(b - a) with a clustered 95% CI and the share of resamples where b <= a (one-sided p-ish)."""
    diffs = [y - x for x, y in zip(a, b)]
    ci = cluster_bootstrap(diffs, clusters, n_boot, seed)
    by: dict[str, list[float]] = defaultdict(list)
    for d, c in zip(diffs, clusters):
        by[c].append(d)
    keys = sorted(by)
    rng = random.Random(seed + 1)
    worse = 0
    for _ in range(n_boot):
        s = n = 0.0
        for _ in keys:
            vs = by[keys[rng.randrange(len(keys))]]
            s += sum(vs)
            n += len(vs)
        worse += (s / n if n else 0) <= 0
    return {"mean_diff": round(sum(diffs) / len(diffs), 3) if diffs else None, "ci95": ci,
            "share_resamples_not_better": round(worse / n_boot, 3)}
