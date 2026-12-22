"""Array based circular queue: enqueue / dequeue in O(1) without shifting."""


class CircularQueue:
    __slots__ = ("_data", "_capacity", "_head", "_tail", "_size")

    def __init__(self, capacity: int = 8):
        self._capacity = max(1, int(capacity))
        self._data = [None] * self._capacity
        self._head = 0
        self._tail = 0
        self._size = 0

    # ------------------------------------------------------------------ #
    def is_empty(self) -> bool:
        return self._size == 0

    def is_full(self) -> bool:
        return self._size == self._capacity

    def size(self) -> int:
        return self._size

    def capacity(self) -> int:
        return self._capacity

    def enqueue(self, value) -> None:
        if self._size == self._capacity:
            self._resize(self._capacity * 2)
        self._data[self._tail] = value
        self._tail = (self._tail + 1) % self._capacity
        self._size += 1

    def dequeue(self):
        if self._size == 0:
            raise IndexError("dequeue from an empty CircularQueue")
        value = self._data[self._head]
        self._data[self._head] = None
        self._head = (self._head + 1) % self._capacity
        self._size -= 1
        if 0 < self._size <= self._capacity // 4 and self._capacity > 4:
            self._resize(max(4, self._capacity // 2))
        return value

    def peek(self):
        if self._size == 0:
            raise IndexError("peek on an empty CircularQueue")
        return self._data[self._head]

    def clear(self) -> None:
        self._data = [None] * self._capacity
        self._head = 0
        self._tail = 0
        self._size = 0

    def _resize(self, new_capacity: int) -> None:
        new_data = [None] * new_capacity
        for i in range(self._size):
            new_data[i] = self._data[(self._head + i) % self._capacity]
        self._data = new_data
        self._capacity = new_capacity
        self._head = 0
        self._tail = self._size % new_capacity

    def to_list(self) -> list:
        """Front -> back order."""
        return [self._data[(self._head + i) % self._capacity] for i in range(self._size)]

    def __len__(self):
        return self._size

    def __repr__(self):
        return f"CircularQueue(size={self._size}, data={self.to_list()!r})"
