"""Hash table with separate chaining.

The buckets are a dynamic array of singly linked lists; each node stores the
original key together with the value so collisions are resolved by comparing
the real keys.  A controlled load factor triggers a rehash.
"""

from .dynamic_array import DynamicArray
from .singly_linked_list import SinglyLinkedList


def hash_key(key) -> int:
    """Deterministic hash for int / str / tuple keys (djb2 style)."""
    if isinstance(key, bool):
        return 1 if key else 0
    if isinstance(key, int):
        return key & 0xFFFFFFFF
    if isinstance(key, str):
        h = 5381
        for ch in key:
            h = ((h * 33) ^ ord(ch)) & 0xFFFFFFFF
        return h
    if isinstance(key, tuple):
        h = 17
        for part in key:
            h = (h * 31 + hash_key(part)) & 0xFFFFFFFF
        return h
    # fallback: anything hashable
    return hash(key) & 0xFFFFFFFF


class HashTable:
    __slots__ = ("_buckets", "_capacity", "_size", "_max_load", "_collisions")

    def __init__(self, capacity: int = 16, max_load: float = 0.75):
        self._capacity = max(4, int(capacity))
        self._max_load = float(max_load)
        self._buckets = DynamicArray(self._capacity)
        for _ in range(self._capacity):
            self._buckets.append(SinglyLinkedList())
        self._size = 0
        self._collisions = 0  # number of buckets holding more than one key

    # ------------------------------------------------------------------ #
    # internals
    # ------------------------------------------------------------------ #
    def _index(self, key) -> int:
        return hash_key(key) % self._capacity

    def _recount_collisions(self) -> None:
        collisions = 0
        for bucket in self._buckets:
            if bucket.size() > 1:
                collisions += 1
        self._collisions = collisions

    def _rehash(self, new_capacity: int) -> None:
        old_items = self.items()
        self._capacity = max(4, new_capacity)
        self._buckets = DynamicArray(self._capacity)
        for _ in range(self._capacity):
            self._buckets.append(SinglyLinkedList())
        self._size = 0
        for key, value in old_items:
            self._buckets[self._index(key)].prepend(key, value)
            self._size += 1
        self._recount_collisions()

    # ------------------------------------------------------------------ #
    # public API
    # ------------------------------------------------------------------ #
    def put(self, key, value) -> bool:
        """Insert or overwrite. Returns True when a new key was inserted."""
        index = self._index(key)
        bucket = self._buckets[index]
        node = bucket.find(key)
        if node is not None:
            node.value = value
            return False
        bucket.prepend(key, value)
        self._size += 1
        if bucket.size() > 1:
            self._collisions += 1
        if self._size > self._capacity * self._max_load:
            self._rehash(self._capacity * 2)
        return True

    def get(self, key, default=None):
        index = self._index(key)
        return self._buckets[index].get(key, default)

    def require(self, key):
        index = self._index(key)
        node = self._buckets[index].find(key)
        if node is None:
            raise KeyError(key)
        return node.value

    def remove(self, key) -> bool:
        index = self._index(key)
        bucket = self._buckets[index]
        before = bucket.size()
        removed = bucket.remove(key)
        if removed:
            self._size -= 1
            if before > 1 and bucket.size() <= 1:
                self._collisions -= 1
            if self._size < self._capacity * 0.2 and self._capacity > 16:
                self._rehash(max(16, self._capacity // 2))
        return removed

    def contains(self, key) -> bool:
        return self._buckets[self._index(key)].find(key) is not None

    def size(self) -> int:
        return self._size

    def capacity(self) -> int:
        return self._capacity

    def load_factor(self) -> float:
        return self._size / self._capacity

    def collisions(self) -> int:
        """Buckets that currently hold more than one key."""
        return self._collisions

    def keys(self) -> list:
        out = []
        for bucket in self._buckets:
            for key, _ in bucket:
                out.append(key)
        return out

    def values(self) -> list:
        out = []
        for bucket in self._buckets:
            for _, value in bucket:
                out.append(value)
        return out

    def items(self) -> list:
        out = []
        for bucket in self._buckets:
            for key, value in bucket:
                out.append((key, value))
        return out

    def clear(self) -> None:
        self._capacity = 16
        self._buckets = DynamicArray(self._capacity)
        for _ in range(self._capacity):
            self._buckets.append(SinglyLinkedList())
        self._size = 0
        self._collisions = 0

    def __len__(self):
        return self._size

    def __contains__(self, key):
        return self.contains(key)

    def __getitem__(self, key):
        return self.require(key)

    def __setitem__(self, key, value):
        self.put(key, value)

    def __delitem__(self, key):
        if not self.remove(key):
            raise KeyError(key)

    def __repr__(self):
        return f"HashTable(size={self._size}, capacity={self._capacity})"
