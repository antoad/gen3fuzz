"""Small statistics helpers (no SciPy dependency)."""

from __future__ import annotations

import math
from collections import Counter


def _gamma_q(a: float, x: float) -> float:
    """Regularized upper incomplete gamma Q(a, x)."""
    if x <= 0:
        return 1.0
    if x < a + 1:  # series for P, then 1 - P
        term = total = 1.0 / a
        n = a
        for _ in range(1000):
            n += 1
            term *= x / n
            total += term
            if abs(term) < abs(total) * 1e-15:
                break
        return max(0.0, 1.0 - total * math.exp(-x + a * math.log(x) - math.lgamma(a)))
    # Continued fraction (Lentz) for Q.
    tiny = 1e-300
    b = x + 1 - a
    c = 1 / tiny
    d = 1 / b
    h = d
    for i in range(1, 1000):
        an = -i * (i - a)
        b += 2
        d = an * d + b
        d = tiny if abs(d) < tiny else d
        c = b + an / c
        c = tiny if abs(c) < tiny else c
        d = 1 / d
        delta = d * c
        h *= delta
        if abs(delta - 1) < 1e-15:
            break
    return math.exp(-x + a * math.log(x) - math.lgamma(a)) * h


def chi2_sf(x: float, dof: int) -> float:
    return _gamma_q(dof / 2, x / 2) if dof > 0 else 1.0


def homogeneity(a: Counter, b: Counter, min_expected: float = 5.0) -> tuple[float, int, float]:
    """Chi-square test that two samples come from one distribution.

    Categories whose expected count is under ``min_expected`` in either sample
    are pooled into one. Returns (statistic, degrees of freedom, p-value).
    """
    na, nb = sum(a.values()), sum(b.values())
    n = na + nb
    keys = set(a) | set(b)
    rows: list[tuple[int, int]] = []
    pooled = [0, 0]
    for k in keys:
        total = a[k] + b[k]
        if min(total * na / n, total * nb / n) < min_expected:
            pooled[0] += a[k]
            pooled[1] += b[k]
        else:
            rows.append((a[k], b[k]))
    if sum(pooled):
        rows.append((pooled[0], pooled[1]))
    if len(rows) < 2:
        return 0.0, 0, 1.0
    stat = 0.0
    for ca, cb in rows:
        total = ca + cb
        for count, size in ((ca, na), (cb, nb)):
            expected = total * size / n
            stat += (count - expected) ** 2 / expected
    dof = len(rows) - 1
    return stat, dof, chi2_sf(stat, dof)
