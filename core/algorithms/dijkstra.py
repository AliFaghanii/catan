"""Dijkstra's shortest path with a hand written min-heap priority queue."""

from ..ds.min_heap import MinHeap

INF = float("inf")
NO_PARENT = -1


def dijkstra(vertex_count: int, sources, neighbor_fn, target=None):
    """Shortest paths with non-negative edge weights.

    ``neighbor_fn(u)`` must yield ``(v, weight)`` pairs.

    Returns ``(dist, parent)``.  When ``target`` is given the search stops as
    soon as that vertex is extracted with its final distance.
    """
    dist = [INF] * vertex_count
    parent = [NO_PARENT] * vertex_count
    heap = MinHeap()

    for source in sources:
        if dist[source] != 0:
            dist[source] = 0
            heap.insert((0, source))

    while not heap.is_empty():
        d, u = heap.extract_min()
        if d != dist[u]:
            continue  # stale record left over from a relaxation
        if target is not None and u == target:
            break
        for v, w in neighbor_fn(u):
            nd = d + w
            if nd < dist[v]:
                dist[v] = nd
                parent[v] = u
                heap.insert((nd, v))

    return dist, parent
