"""Dynamic array implemented on top of the language's base array.

Operations
----------
get(i), set(i, v)      O(1)
append(v)              amortised O(1)  (geometric growth)
insert(i, v)           O(n)
remove_at(i) / pop()   O(n)
size / capacity        O(1)

When the capacity is exhausted it doubles; when the occupancy drops to a
quarter it halves, so the amortised cost of appends stays constant.
"""


class DynamicArray:
    __slots__ = ("_data", "_capacity", "_size")

    def __init__(self, capacity: int = 4):
        self._capacity = max(1, int(capacity))
        self._data = [None] * self._capacity
        self._size = 0

    # ------------------------------------------------------------------ #
    # access
    # ------------------------------------------------------------------ #
    def size(self) -> int:
        return self._size

    def capacity(self) -> int:
        return self._capacity

    def is_empty(self) -> bool:
        return self._size == 0

    def _normalize(self, index: int) -> int:
        if index < 0:
            index += self._size
        if index < 0 or index >= self._size:
            raise IndexError(f"DynamicArray index out of range: {index}")
        return index

    def get(self, index: int):
        return self._data[self._normalize(index)]

    def set(self, index: int, value) -> None:
        self._data[self._normalize(index)] = value

    def __getitem__(self, index):
        return self.get(index)

    def __setitem__(self, index, value):
        self.set(index, value)

    def __len__(self):
        return self._size

    def __iter__(self):
        for i in range(self._size):
            yield self._data[i]

    def __repr__(self):
        return f"DynamicArray(size={self._size}, capacity={self._capacity}, data={self.to_list()!r})"

    # ------------------------------------------------------------------ #
    # mutation
    # ------------------------------------------------------------------ #
    def append(self, value) -> None:
        if self._size == self._capacity:
            self._resize(self._capacity * 2)
        self._data[self._size] = value
        self._size += 1

    def insert(self, index: int, value) -> None:
        if index < 0:
            index += self._size
        if index < 0 or index > self._size:
            raise IndexError(f"DynamicArray insert out of range: {index}")
        if self._size == self._capacity:
            self._resize(self._capacity * 2)
        for i in range(self._size, index, -1):
            self._data[i] = self._data[i - 1]
        self._data[index] = value
        self._size += 1

    def remove_at(self, index: int):
        index = self._normalize(index)
        value = self._data[index]
        for i in range(index, self._size - 1):
            self._data[i] = self._data[i + 1]
        self._data[self._size - 1] = None
        self._size -= 1
        if 0 < self._size <= self._capacity // 4 and self._capacity > 4:
            self._resize(max(4, self._capacity // 2))
        return value

    def pop(self):
        if self._size == 0:
            raise IndexError("pop from empty DynamicArray")
        return self.remove_at(self._size - 1)

    def clear(self) -> None:
        self._data = [None] * self._capacity
        self._size = 0

    def _resize(self, new_capacity: int) -> None:
        new_data = [None] * new_capacity
        for i in range(self._size):
            new_data[i] = self._data[i]
        self._data = new_data
        self._capacity = new_capacity

    # ------------------------------------------------------------------ #
    # helpers
    # ------------------------------------------------------------------ #
    def to_list(self) -> list:
        return [self._data[i] for i in range(self._size)]

    def index_of(self, value) -> int:
        for i in range(self._size):
            if self._data[i] == value:
                return i
        return -1
