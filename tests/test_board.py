"""Tests for the generated board topology (19 tiles / 54 vertices / 72 edges)."""

import os
import random
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from core.algorithms.bfs import bfs  # noqa: E402
from core.board import board_stats, build_board, corner_keys  # noqa: E402
from core.constants import (  # noqa: E402
    NUMBER_TOKENS,
    RESOURCES,
    TILE_SUPPLY,
    TILE_TYPES,
)


class BoardTopologyTests(unittest.TestCase):
    def setUp(self):
        self.board = build_board(random.Random(42))

    def test_counts_and_euler(self):
        stats = board_stats(self.board)
        self.assertEqual(stats["tiles"], 19)
        self.assertEqual(stats["vertices"], 54)
        self.assertEqual(stats["edges"], 72)
        self.assertEqual(stats["euler"], 2)
        self.assertEqual(stats["min_degree"], 2)
        self.assertEqual(stats["max_degree"], 3)
        self.assertEqual(stats["tiles_per_edge_max"], 2)

    def test_tile_types_and_numbers(self):
        counts = {t: 0 for t in TILE_TYPES}
        numbers = []
        deserts = 0
        for tile in self.board.tiles:
            counts[tile.type] += 1
            if tile.type == "desert":
                deserts += 1
                self.assertIsNone(tile.number)
                self.assertIsNone(tile.resource)
            else:
                numbers.append(tile.number)
        self.assertEqual(counts, TILE_SUPPLY)
        self.assertEqual(deserts, 1)
        self.assertEqual(sorted(numbers), sorted(NUMBER_TOKENS))
        self.assertEqual(numbers.count(7), 0)
        self.assertEqual(numbers.count(6), 2)
        self.assertEqual(numbers.count(8), 2)
        self.assertEqual(numbers.count(2), 1)
        self.assertEqual(numbers.count(12), 1)
        self.assertEqual(self.board.robber_tile, next(t.id for t in self.board.tiles if t.type == "desert"))

    def test_vertex_sharing_and_corner_keys(self):
        # every hex has 6 distinct corners
        for tile in self.board.tiles:
            self.assertEqual(len(set(tile.vertices)), 6)
        # work out the expected number of vertices from shared keys
        keys = set()
        for tile in self.board.tiles:
            for key in corner_keys(tile.q, tile.r):
                keys.add((key[0] // 1, key[1]))
        # corner_keys returns integer keys, each shared by the right hexes
        all_keys = set()
        for tile in self.board.tiles:
            for key in corner_keys(tile.q, tile.r):
                all_keys.add(key)
        self.assertEqual(len(all_keys), 54)
        self.assertEqual(len(keys), 54)

    def test_vertex_degrees_and_adjacency_symmetry(self):
        board = self.board
        degree_hist = {}
        for vertex in board.vertices:
            degree_hist[len(vertex.edges)] = degree_hist.get(len(vertex.edges), 0) + 1
            self.assertIn(len(vertex.edges), (2, 3))
            self.assertEqual(len(vertex.neighbors), len(vertex.edges))
            for neighbour in vertex.neighbors:
                self.assertIn(vertex.id, board.vertices[neighbour].neighbors)
        self.assertEqual(degree_hist, {2: 18, 3: 36})
        # every tile sits next to 6 vertices and 6 edges
        for tile in board.tiles:
            self.assertEqual(len(tile.vertices), 6)
            self.assertEqual(len(tile.edges), 6)
            for vertex_id in tile.vertices:
                self.assertIn(tile.id, board.vertices[vertex_id].tiles)
        # 30 border edges (1 tile) and 42 inner edges (2 tiles)
        border = sum(1 for e in board.edges if len(e.tiles) == 1)
        inner = sum(1 for e in board.edges if len(e.tiles) == 2)
        self.assertEqual((border, inner), (30, 42))
        tile_vertex_hist = {}
        for vertex in board.vertices:
            tile_vertex_hist[len(vertex.tiles)] = tile_vertex_hist.get(len(vertex.tiles), 0) + 1
        self.assertEqual(tile_vertex_hist, {1: 18, 2: 12, 3: 24})

    def test_edges_are_unique_and_consistent(self):
        board = self.board
        seen = set()
        for edge in board.edges:
            self.assertLess(edge.a, edge.b)
            self.assertNotEqual(edge.a, edge.b)
            self.assertNotIn((edge.a, edge.b), seen)
            seen.add((edge.a, edge.b))
            self.assertIn(edge.weight, (1, 2, 3))
            self.assertIsNone(edge.owner)
            self.assertEqual(board.vertex_between(edge.a, edge.b), edge.id)
            self.assertIn(edge.id, board.vertices[edge.a].edges)
            self.assertIn(edge.id, board.vertices[edge.b].edges)
            self.assertIn(edge.b, board.vertices[edge.a].neighbors)
        # weights are shared identically across all players and stay fixed
        weights_1 = [edge.weight for edge in board.edges]
        second = build_board(random.Random(42))
        self.assertEqual(weights_1, [edge.weight for edge in second.edges])

    def test_board_graph_is_connected(self):
        board = self.board

        def neighbours(u):
            return board.vertices[u].neighbors

        dist, _ = bfs(len(board.vertices), [0], neighbours)
        self.assertTrue(all(d >= 0 for d in dist))  # connected
        diameter = 0
        for source in range(len(board.vertices)):
            dist, _ = bfs(len(board.vertices), [source], neighbours)
            diameter = max(diameter, max(dist))
        self.assertEqual(diameter, 11)

    def test_buildings_start_empty_and_tiles_have_six_edges_forming_ring(self):
        board = self.board
        for vertex in board.vertices:
            self.assertIsNone(vertex.building)
        for tile in board.tiles:
            for k in range(6):
                edge = board.edges[tile.edges[k]]
                a = tile.vertices[k]
                b = tile.vertices[(k + 1) % 6]
                self.assertEqual({edge.a, edge.b}, {a, b})

    def test_resource_mapping(self):
        expected = {"forest": "wood", "hills": "brick", "field": "wheat",
                    "pasture": "wool", "mountains": "ore"}
        for tile in self.board.tiles:
            if tile.type == "desert":
                continue
            self.assertEqual(RESOURCES[tile.resource], expected[tile.type])


if __name__ == "__main__":
    unittest.main()
