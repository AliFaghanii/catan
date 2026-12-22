"""Stable merge sort (returns a new list, the input is untouched)."""


def merge_sort(array, key=None, reverse: bool = False) -> list:
    data = list(array)
    if key is None:
        key = lambda item: item
    _sort(data, 0, len(data) - 1, key, reverse)
    return data


def _sort(data, low, high, key, reverse):
    if low >= high:
        return
    mid = (low + high) // 2
    _sort(data, low, mid, key, reverse)
    _sort(data, mid + 1, high, key, reverse)
    _merge(data, low, mid, high, key, reverse)


def _merge(data, low, mid, high, key, reverse):
    left = data[low:mid + 1]
    right = data[mid + 1:high + 1]
    i = j = 0
    k = low
    while i < len(left) and j < len(right):
        if reverse:
            take_left = key(left[i]) >= key(right[j])
        else:
            take_left = key(left[i]) <= key(right[j])
        # taking from the left on ties keeps equal elements in input order
        # for both ascending and descending sorts -> the sort is stable.
        if take_left:
            data[k] = left[i]
            i += 1
        else:
            data[k] = right[j]
            j += 1
        k += 1
    while i < len(left):
        data[k] = left[i]
        i += 1
        k += 1
    while j < len(right):
        data[k] = right[j]
        j += 1
        k += 1
