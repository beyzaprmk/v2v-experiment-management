import math

import pytest

from v2v_experiment_manager.analysis.descriptive import summarize


def test_missing_values_are_counted_not_zeroed():
    s = summarize([1.0, None, 3.0, float("nan")])
    assert (s.n_total, s.n_missing, s.n_valid) == (4, 2, 2)
    assert s.mean == 2.0  # a zero-filled mean would be 1.0
    assert math.isclose(s.sample_std, math.sqrt(2))
    assert (s.minimum, s.median, s.maximum) == (1.0, 2.0, 3.0)


def test_insufficient_data_gives_none():
    empty = summarize([None, None])
    assert empty.n_valid == 0 and empty.mean is None and empty.median is None
    single = summarize([5])
    assert single.mean == 5.0 and single.sample_std is None


@pytest.mark.parametrize("bad", [[float("inf")], ["3"], [True]])
def test_invalid_values_rejected(bad):
    with pytest.raises((TypeError, ValueError)):
        summarize(bad)
