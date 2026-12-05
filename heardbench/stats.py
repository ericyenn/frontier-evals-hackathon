"""Statistics: Wilson intervals, cluster bootstrap (resampling scenarios), exact McNemar, Holm-Bonferroni."""
from __future__ import annotations

import math
import random
from collections import defaultdict


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return (float("nan"), float("nan"))
    p = k / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return (max(0.0, centre - half), min(1.0, centre + half))


def cluster_bootstrap(rows: list[dict], stat, cluster_key: str = "scenario", n_boot: int = 2000,
                      seed: int = 0) -> tuple[float, float]:
    """95% CI for stat(rows), resampling whole clusters with replacement (seeds within a scenario are correlated)."""
    clusters = defaultdict(list)
    for row in rows:
        clusters[row[cluster_key]].append(row)
    keys = sorted(clusters)
    if len(keys) < 2:
        return (float("nan"), float("nan"))
    rng = random.Random(seed)
    values = []
    for _ in range(n_boot):
        sample = [r for _ in keys for r in clusters[rng.choice(keys)]]
        value = stat(sample)
        if value is not None and not math.isnan(value):
            values.append(value)
    if not values:
        return (float("nan"), float("nan"))
    values.sort()
    return (values[int(0.025 * (len(values) - 1))], values[int(math.ceil(0.975 * (len(values) - 1)))])


def mcnemar_exact(b: int, c: int) -> float:
    """Two-sided exact McNemar p-value from the discordant pair counts."""
    n = b + c
    if n == 0:
        return 1.0
    tail = sum(math.comb(n, i) for i in range(0, min(b, c) + 1)) / 2 ** n
    return min(1.0, 2 * tail)


def holm(pvalues: dict[str, float]) -> dict[str, float]:
    """Holm-Bonferroni adjusted p-values."""
    items = sorted(pvalues.items(), key=lambda kv: kv[1])
    adjusted, running = {}, 0.0
    for rank, (name, p) in enumerate(items):
        running = max(running, min(1.0, (len(items) - rank) * p))
        adjusted[name] = running
    return adjusted


def mean(xs) -> float:
    xs = list(xs)
    return sum(xs) / len(xs) if xs else float("nan")
