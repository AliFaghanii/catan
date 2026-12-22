"""Binary min-heap (array representation) used as Dijkstra's priority queue."""

from .dynamic_array import DynamicArray


class MinHeap:
    __slots__ = ("_data",)

    def __init__(self):
        self._data = DynamicArray()

    # ------------------------------------------------------------------ #
    def size(self) -> int:
        return self._data.size()

    def is_empty(self) -> bool:
        return self._data.is_empty()

    def peek(self):
        if self._data.is_empty():
            raise IndexError("peek on an empty MinHeap")
        return self._data.get(0)

    def insert(self, item) -> None:
        self._data.append(item)
        self._sift_up(self._data.size() - 1)

    def extract_min(self):
        if self._data.is_empty():
            raise IndexError("extract_min on an empty MinHeap")
        root = self._data.get(0)
        last_index = self._data.size() - 1
        last = self._data.get(last_index)
        self._data.remove_at(last_index)
        if not self._data.is_empty():
            self._data.set(0, last)
            self._sift_down(0)
        return root

    # ------------------------------------------------------------------ #
    def _sift_up(self, index: int) -> None:
        data = self._data
        while index > 0:
            parent = (index - 1) // 2
            if data.get(index) < data.get(parent):
                data[index], data[parent] = data.get(parent), data.get(index)
                index = parent
            else:
                break

    def _sift_down(self, index: int) -> None:
        data = self._data
        size = data.size()
        while True:
            left = 2 * index + 1
            right = 2 * index + 2
            smallest = index
            if left < size and data.get(left) < data.get(smallest):
                smallest = left
            if right < size and data.get(right) < data.get(smallest):
                smallest = right
            if smallest == index:
                break
            data[index], data[smallest] = data.get(smallest), data.get(index)
            index = smallest

    # ------------------------------------------------------------------ #
    def to_list(self) -> list:
        return self._data.to_list()

    def __len__(self):
        return self._data.size()

    def __repr__(self):
        return f"MinHeap({self.to_list()!r})"
