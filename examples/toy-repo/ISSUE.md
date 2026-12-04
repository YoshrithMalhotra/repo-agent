# median() returns wrong results

`median()` gives incorrect answers in two cases:

```python
>>> from toystats import median
>>> median([3, 1, 2])
1        # expected 2
>>> median([1, 2, 3, 4])
3        # expected 2.5
```

It looks like it doesn't handle unsorted input or even-length lists.
