"""Binary search bounds over an array sorted ascending by ``key``."""


def lower_bound(array, target, key=None) -> int:
    """First index whose key is >= target (len(array) when none)."""
    if key is None:
        key = lambda item: item
    low, high = 0, len(array)
    while low < high:
        mid = (low + high) // 2
        if key(array[mid]) < target:
            low = mid + 1
        else:
            high = mid
    return low


def upper_bound(array, target, key=None) -> int:
    """First index whose key is > target (len(array) when none)."""
    if key is None:
        key = lambda item: item
    low, high = 0, len(array)
    while low < high:
        mid = (low + high) // 2
        if key(array[mid]) <= target:
            low = mid + 1
        else:
            high = mid
    return low
