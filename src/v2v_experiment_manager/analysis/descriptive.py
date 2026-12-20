"""Descriptive statistics with explicit missing-data accounting.

``None`` and NaN are *missing*: they are counted, never replaced by 0. Statistics that need
more valid values than available are ``None``. Inferential methods (confidence intervals,
tests) are intentionally not provided until the experiment design defines them.
"""

import math
import statistics
from collections.abc import Iterable
from dataclasses import dataclass


@dataclass(frozen=True)
class DescriptiveSummary:
    n_total: int
    n_missing: int
    n_valid: int
    mean: float | None
    sample_std: float | None
    minimum: float | None
    median: float | None
    maximum: float | None


def summarize(values: Iterable[float | int | None]) -> DescriptiveSummary:
    valid: list[float] = []
    missing = 0
    for value in values:
        if value is None or (isinstance(value, float) and math.isnan(value)):
            missing += 1
            continue
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise TypeError(f"unsupported value {value!r}")
        if math.isinf(value):
            raise ValueError("infinite values are not valid measurements")
        valid.append(float(value))
    n = len(valid)
    return DescriptiveSummary(
        n_total=n + missing,
        n_missing=missing,
        n_valid=n,
        mean=statistics.fmean(valid) if n else None,
        sample_std=statistics.stdev(valid) if n >= 2 else None,
        minimum=min(valid) if n else None,
        median=statistics.median(valid) if n else None,
        maximum=max(valid) if n else None,
    )
