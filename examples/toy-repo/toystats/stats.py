"""Small descriptive-statistics helpers."""

from collections import Counter


def mean(values):
    if not values:
        raise ValueError("mean() of empty data")
    return sum(values) / len(values)


def median(values):
    if not values:
        raise ValueError("median() of empty data")
    mid = len(values) // 2
    return values[mid]


def mode(values):
    if not values:
        raise ValueError("mode() of empty data")
    return Counter(values).most_common(1)[0][0]
