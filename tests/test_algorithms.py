"""Unit tests for BFS, Dijkstra, longest road DFS, merge sort and binary search."""

import os
import random
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from core.algorithms.bfs import NO_PARENT, UNSET, bfs, reconstruct_path  # noqa: E402
from core.algorithms.binary_search import lower_bound, upper_bound  # noqa: E402
from core.algorithms.dijkstra import INF, dijkstra  # noqa: E402
from core.algorithms.longest_road import longest_road  # noqa: E402
from core.algorithms.merge_sort import merge_sort  # noqa: E402


def build_graph(vertex_count, edges, directed=False):
    """edges: iterable of (u, v, w). Returns adjacency lists of (v, w)."""
    adjacency = [[] for _ in range(vertex_count)]
    for u, v, w in edges:
        adjacency[u].append((v, w))
        if not directed:
            adjacency[v].append((u, w))
    return adjacency


class BFSTests(unittest.TestCase):
    def test_multi_source_distances_and_path(self):
        #  0 - 1 - 2 - 3
        #      |       |
        #      4 ----- 5 (disconnected component 6)
        adjacency = build_graph(7, [(0, 1, 1), (1, 2, 1), (2, 3, 1), (1, 4, 1), (4, 5, 1), (5, 3, 1)])

        def neighbors(u):
            return [v for v, _ in adjacency[u]]

        dist, parent = bfs(7, [0], neighbors)
        self.assertEqual(dist, [0, 1, 2, 3, 2, 3, UNSET])
        self.assertEqual(reconstruct_path(parent, 3), [0, 1, 2, 3])
        self.assertEqual(reconstruct_path(parent, 5), [0, 1, 4, 5])
        self.assertEqual(reconstruct_path(parent, 0), [0])

        dist2, parent2 = bfs(7, [0, 5], neighbors)
        self.assertEqual(dist2[0], 0)
        self.assertEqual(dist2[5], 0)
        self.assertEqual(dist2[4], 1)
        self.assertEqual(dist2[3], 1)
        self.assertEqual(dist2[2], 2)
        self.assertEqual(dist2[1], 1)
        self.assertEqual(dist2[6], UNSET)
        self.assertEqual(parent2[6], NO_PARENT)
        # shortest hop count from 5 to 2 is 2 (5-4-1-2 is 3, 5-3-2 is 2)
        self.assertEqual(dist2[2], 2)

    def test_random_graph_matches_reference(self):
        rng = random.Random(3)
        n = 60
        adjacency = build_graph(n, [])
        # random spanning tree + extra edges
        for v in range(1, n):
            u = rng.randrange(v)
            adjacency[u].append((v, 0))
            adjacency[v].append((u, 0))
        for _ in range(80):
            u, v = rng.randrange(n), rng.randrange(n)
            if u != v:
                adjacency[u].append((v, 0))
                adjacency[v].append((u, 0))
        sources = [0, 7]
        dist, parent = bfs(n, sources, lambda u: [v for v, _ in adjacency[u]])

        # reference: repeated relaxation (Bellman-Ford style) for hop counts
        expected = [UNSET] * n
        for s in sources:
            expected[s] = 0
        changed = True
        while changed:
            changed = False
            for u in range(n):
                if expected[u] == UNSET:
                    continue
                for v, _ in adjacency[u]:
                    if expected[v] == UNSET or expected[v] > expected[u] + 1:
                        expected[v] = expected[u] + 1
                        changed = True
        self.assertEqual(dist, expected)
        for target in range(n):
            if dist[target] == UNSET:
                continue
            path = reconstruct_path(parent, target)
            self.assertEqual(path[0] in sources, True)
            self.assertEqual(path[-1], target)
            self.assertEqual(len(path) - 1, dist[target])
            for a, b in zip(path, path[1:]):
                self.assertIn(b, [v for v, _ in adjacency[a]])


class DijkstraTests(unittest.TestCase):
    def test_shortest_path_prefers_weight_not_hops(self):
        # direct 0-4 has weight 10 (1 hop), 0-1-2-4 has weight 3 (3 hops)
        adjacency = build_graph(5, [(0, 4, 10), (0, 1, 1), (1, 2, 1), (2, 4, 1), (0, 3, 5), (3, 4, 5)])

        def neighbors(u):
            return adjacency[u]

        dist, parent = dijkstra(5, [0], neighbors)
        self.assertEqual(dist[4], 3)
        self.assertEqual(reconstruct_path(parent, 4), [0, 1, 2, 4])
        self.assertEqual(dist[3], 5)

        # early stop at target still returns the final distance
        dist_t, parent_t = dijkstra(5, [0], neighbors, target=4)
        self.assertEqual(dist_t[4], 3)
        self.assertEqual(reconstruct_path(parent_t, 4), [0, 1, 2, 4])

    def test_unreachable_and_sources(self):
        adjacency = build_graph(4, [(0, 1, 2), (2, 3, 1)])

        def neighbors(u):
            return adjacency[u]

        dist, parent = dijkstra(4, [0], neighbors)
        self.assertEqual(dist[0], 0)
        self.assertEqual(dist[1], 2)
        self.assertEqual(dist[2], INF)
        self.assertEqual(dist[3], INF)
        self.assertEqual(parent[2], -1)
        multi, _ = dijkstra(4, [0, 3], neighbors)
        self.assertEqual(multi[3], 0)
        self.assertEqual(multi[2], 1)

    def test_random_graph_matches_bellman_ford_reference(self):
        rng = random.Random(21)
        n = 45
        edges = []
        for v in range(1, n):
            u = rng.randrange(v)
            edges.append((u, v, rng.randint(1, 9)))
        for _ in range(160):
            u, v = rng.randrange(n), rng.randrange(n)
            if u != v:
                edges.append((u, v, rng.randint(1, 9)))
        adjacency = build_graph(n, edges)
        sources = [0, 5]

        expected = [INF] * n
        for s in sources:
            expected[s] = 0
        for _ in range(n - 1):
            changed = False
            for u, v, w in edges:
                if expected[u] + w < expected[v]:
                    expected[v] = expected[u] + w
                    changed = True
                if expected[v] + w < expected[u]:
                    expected[u] = expected[v] + w
                    changed = True
            if not changed:
                break

        dist, parent = dijkstra(n, sources, lambda u: adjacency[u])
        self.assertEqual(dist, expected)
        for target in range(n):
            if dist[target] == INF:
                continue
            path = reconstruct_path(parent, target)
            self.assertEqual(path[0] in sources, True)
            self.assertEqual(path[-1], target)
            total = 0
            for a, b in zip(path, path[1:]):
                # parallel edges may exist; the shortest path uses the cheapest
                weight = min(w for v, w in adjacency[a] if v == b)
                total += weight
            self.assertEqual(total, dist[target])


class LongestRoadTests(unittest.TestCase):
    @staticmethod
    def make_graph(vertex_count, edge_pairs):
        """Returns (incident(vertex) -> [(edge_id, other)], edge_count)."""
        incident = [[] for _ in range(vertex_count)]
        for eid, (a, b) in enumerate(edge_pairs):
            incident[a].append((eid, b))
            incident[b].append((eid, a))
        return incident

    def test_simple_path(self):
        edges = [(0, 1), (1, 2), (2, 3), (3, 4), (4, 5), (5, 6), (6, 7)]
        incident = self.make_graph(8, edges)
        length, path = longest_road(len(edges), [0], lambda v: incident[v], lambda v: False)
        self.assertEqual(length, 7)
        self.assertEqual(len(path), 7)
        self.assertEqual(len(set(path)), 7)

    def test_branching_chain_picks_longest(self):
        # main chain 0-1-2-3-4-5 with a short side branch 2-6
        edges = [(0, 1), (1, 2), (2, 3), (3, 4), (4, 5), (2, 6)]
        incident = self.make_graph(7, edges)
        length, _ = longest_road(len(edges), [0], lambda v: incident[v], lambda v: False)
        self.assertEqual(length, 5)

    def test_cycle_detour_uses_all_edges(self):
        # two triangles sharing the centre vertex 0: an Euler circuit exists
        # (6 edges) that *revisits* the centre, so a vertex-visited DFS would
        # return at most 4 here.
        edges = [(0, 1), (1, 2), (2, 0), (0, 3), (3, 4), (4, 0)]
        incident = self.make_graph(5, edges)
        length, path = longest_road(len(edges), [0], lambda v: incident[v], lambda v: False)
        self.assertEqual(length, 6)
        self.assertEqual(len(set(path)), 6)

    def test_blocked_vertex_ends_walk_but_cannot_be_crossed(self):
        # chain 0-1-2-3-4-5-6 where vertex 3 holds an opponent building.
        # Starting at 0 we may end on 3 (length 3) but never continue to 4.
        edges = [(0, 1), (1, 2), (2, 3), (3, 4), (4, 5), (5, 6)]
        incident = self.make_graph(7, edges)
        blocked = {3}
        length, path = longest_road(len(edges), [0], lambda v: incident[v],
                                    lambda v: v in blocked)
        self.assertEqual(length, 3)
        self.assertEqual(len(path), 3)

    def test_no_edges(self):
        incident = self.make_graph(3, [])
        length, path = longest_road(0, [0, 1], lambda v: incident[v], lambda v: False)
        self.assertEqual(length, 0)
        self.assertEqual(path, [])


class MergeSortTests(unittest.TestCase):
    def test_sorts_and_does_not_mutate_input(self):
        data = [5, 1, 4, 2, 8, 0, 3, 3, 7]
        original = list(data)
        result = merge_sort(data)
        self.assertEqual(result, sorted(data))
        self.assertEqual(data, original)
        self.assertEqual(merge_sort([]), [])
        self.assertEqual(merge_sort([1]), [1])
        self.assertEqual(merge_sort([2, 1]), [1, 2])

    def test_stability_and_key(self):
        records = [("b", 1), ("a", 1), ("c", 0), ("d", 1), ("e", 0)]
        ordered = merge_sort(records, key=lambda item: item[1])
        self.assertEqual([r[0] for r in ordered], ["c", "e", "b", "a", "d"])
        descending = merge_sort(records, key=lambda item: item[1], reverse=True)
        self.assertEqual([r[0] for r in descending], ["b", "a", "d", "c", "e"])

    def test_random_matches_reference_and_stable(self):
        rng = random.Random(5)
        records = [(rng.randrange(20), index) for index in range(300)]
        result = merge_sort(records, key=lambda item: item[0])
        expected = sorted(records, key=lambda item: item[0])
        self.assertEqual(result, expected)
        # equal keys keep their original relative order
        for key in range(20):
            self.assertEqual([i for k, i in result if k == key], sorted(i for k, i in records if k == key))


class BinarySearchTests(unittest.TestCase):
    def test_bounds_with_duplicates(self):
        data = [1, 2, 2, 2, 4, 6, 6, 9]
        self.assertEqual(lower_bound(data, 2), 1)
        self.assertEqual(upper_bound(data, 2), 4)
        self.assertEqual(lower_bound(data, 3), 4)
        self.assertEqual(upper_bound(data, 3), 4)
        self.assertEqual(lower_bound(data, 0), 0)
        self.assertEqual(upper_bound(data, 10), len(data))
        self.assertEqual(lower_bound([], 5), 0)
        self.assertEqual(upper_bound([], 5), 0)

    def test_key_and_random_reference(self):
        rng = random.Random(8)
        for _ in range(30):
            records = [{"k": rng.randrange(25), "i": i} for i in range(rng.randrange(0, 80))]
            records.sort(key=lambda r: r["k"])
            target = rng.randrange(25)
            expected_low = sum(1 for r in records if r["k"] < target)
            expected_high = sum(1 for r in records if r["k"] <= target)
            self.assertEqual(lower_bound(records, target, key=lambda r: r["k"]), expected_low)
            self.assertEqual(upper_bound(records, target, key=lambda r: r["k"]), expected_high)


if __name__ == "__main__":
    unittest.main()
