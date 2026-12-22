"""Breadth first search over an unweighted graph (multi-source)."""

from ..ds.circular_queue import CircularQueue

UNSET = -1
NO_PARENT = -1


def bfs(vertex_count: int, sources, neighbor_fn):
    """Multi-source BFS.

    Parameters
    ----------
    vertex_count : number of vertices (ids are 0 .. vertex_count-1)
    sources      : iterable of start vertices, all with distance 0
    neighbor_fn  : callable(u) -> iterable of allowed neighbour vertex ids

    Returns
    -------
    dist, parent : plain base arrays of length vertex_count
    """
    dist = [UNSET] * vertex_count
    parent = [NO_PARENT] * vertex_count
    queue = CircularQueue(max(4, vertex_count))

    for source in sources:
        if dist[source] == UNSET:
            dist[source] = 0
            queue.enqueue(source)

    while not queue.is_empty():
        u = queue.dequeue()
        for v in neighbor_fn(u):
            if dist[v] == UNSET:
                dist[v] = dist[u] + 1
                parent[v] = u
                queue.enqueue(v)

    return dist, parent


def reconstruct_path(parent, target: int) -> list:
    """Walk the parent array backwards to the source.

    Callers must make sure ``target`` is reachable (dist[target] set);
    otherwise the result is meaningless.
    """
    path = []
    node = target
    limit = len(parent) + 1
    while node != NO_PARENT and limit > 0:
        path.append(node)
        node = parent[node]
        limit -= 1
    path.reverse()
    return path
