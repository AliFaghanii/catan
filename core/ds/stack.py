"""LIFO stack on a fixed capacity base array (used for the development deck)."""


class Stack:
    __slots__ = ("_data", "_capacity", "_top")

    def __init__(self, capacity: int = 8):
        self._capacity = max(1, int(capacity))
        self._data = [None] * self._capacity
        self._top = -1

    # ------------------------------------------------------------------ #
    def is_empty(self) -> bool:
        return self._top < 0

    def is_full(self) -> bool:
        return self._top == self._capacity - 1

    def size(self) -> int:
        return self._top + 1

    def capacity(self) -> int:
        return self._capacity

    def push(self, value) -> None:
        if self.is_full():
            raise OverflowError("push on a full Stack")
        self._top += 1
        self._data[self._top] = value

    def pop(self):
        if self.is_empty():
            raise IndexError("pop from an empty Stack")
        value = self._data[self._top]
        self._data[self._top] = None
        self._top -= 1
        return value

    def peek(self):
        if self.is_empty():
            raise IndexError("peek on an empty Stack")
        return self._data[self._top]

    def clear(self) -> None:
        for i in range(self._top + 1):
            self._data[i] = None
        self._top = -1

    def to_list(self) -> list:
        """Bottom -> top order."""
        return [self._data[i] for i in range(self._top + 1)]

    def __len__(self):
        return self.size()

    def __repr__(self):
        return f"Stack(size={self.size()}, data={self.to_list()!r})"
