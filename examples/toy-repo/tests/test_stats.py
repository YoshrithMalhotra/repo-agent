import pytest

from toystats import mean, median, mode


def test_mean():
    assert mean([1, 2, 3, 4]) == 2.5


def test_median_sorted_odd():
    assert median([1, 2, 3]) == 2


def test_mode():
    assert mode([1, 2, 2, 3]) == 2


def test_empty_raises():
    for fn in (mean, median, mode):
        with pytest.raises(ValueError):
            fn([])
