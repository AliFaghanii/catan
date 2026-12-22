"""Undirected weighted graph stored as an adjacency list."""

from .dynamic_array import DynamicArray


class Graph:
    __slots__ = ("_adj", "_edge_count")

    def __init__(self, vertex_count: int = 0):
        self._adj = DynamicArray(max(4, vertex_count))
        for _ in range(vertex_count):
            self.add_vertex()
        self._edge_count = 0

    # ------------------------------------------------------------------ #
    def add_vertex(self) -> int:
        self._adj.append(DynamicArray(3))
        return self._adj.size() - 1

    def add_edge(self, u: int, v: int, weight: int = 1, edge_id=None) -> None:
        if edge_id is None:
            edge_id = self._edge_count
        self._adj.get(u).append((v, weight, edge_id))
        self._adj.get(v).append((u, weight, edge_id))
        self._edge_count += 1

    def neighbors(self, u: int):
        """Iterable of (neighbour, weight, edge_id)."""
        return self._adj.get(u)

    def degree(self, u: int) -> int:
        return self._adj.get(u).size()

    def vertex_count(self) -> int:
        return self._adj.size()

    def edge_count(self) -> int:
        return self._edge_count

    def clear(self) -> None:
        self._adj = DynamicArray(4)
        self._edge_count = 0

    def __len__(self):
        return self._adj.size()

    def __repr__(self):
        return f"Graph(V={self.vertex_count()}, E={self._edge_count})"
