"""Longest continuous road of one player, found with a backtracking DFS.

The naive "mark vertices permanently" DFS is wrong here: a vertex can be
visited several times inside one walk as long as no *edge* is repeated.
Therefore the visited marker is kept on the edges and cleared on backtrack.

A walk may start or end on a vertex holding an opponent building, but it must
never pass *through* such a vertex.
"""


def longest_road(edge_count: int, start_vertices, incident_edges, blocked_vertices):
    """Return ``(best_length, best_edge_path)``.

    Parameters
    ----------
    edge_count        : total number of edges (for the visited array)
    start_vertices    : vertices where a walk may start
    incident_edges    : callable(v) -> iterable of (edge_id, other_vertex)
    blocked_vertices  : callable(v) -> bool, True when v holds an opponent
                        building.
    """
    used = [False] * edge_count
    best_len = 0
    best_path = []

    def record(path):
        nonlocal best_len, best_path
        if len(path) > best_len:
            best_len = len(path)
            best_path = list(path)

    def dfs(vertex, path):
        record(path)
        for edge_id, other in incident_edges(vertex):
            if used[edge_id]:
                continue
            used[edge_id] = True
            path.append(edge_id)
            if blocked_vertices(other):
                record(path)  # the walk ends on the blocked vertex
            else:
                dfs(other, path)
            path.pop()
            used[edge_id] = False

    for start in start_vertices:
        dfs(start, [])

    return best_len, best_path
