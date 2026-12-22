"""Board construction: 19 hexes, 54 vertices and 72 edges.

Hexes use axial coordinates (q, r) inside the radius-2 hexagon
(rows 3, 4, 5, 4, 3).  Every corner is mapped to an exact integer key
``(u, v2)`` with ``u = 2q + r`` and ``v2 = 3r`` so that shared corners of
neighbouring hexes produce *exactly* the same key (no floating point
comparisons).  A hand written hash table de-duplicates the keys.
"""

import math

from .constants import (
    NUMBER_TOKENS,
    TILE_RESOURCE,
    TILE_SUPPLY,
    TILE_TYPES,
)
from .ds.hash_table import HashTable

SQRT3_2 = math.sqrt(3.0) / 2.0

# Corner k of a pointy-top hexagon, in the exact (u, v2) coordinate space.
CORNER_OFFSETS = ((1, 1), (0, 2), (-1, 1), (-1, -1), (0, -2), (1, -1))


def corner_keys(q: int, r: int):
    u = 2 * q + r
    v2 = 3 * r
    return [(u + du, v2 + dv) for du, dv in CORNER_OFFSETS]


def key_to_xy(key):
    u, v2 = key
    return u * SQRT3_2, v2 * 0.5


class Tile:
    __slots__ = ("id", "q", "r", "type", "resource", "number", "vertices", "edges", "x", "y")

    def __init__(self, tid, q, r):
        self.id = tid
        self.q = q
        self.r = r
        self.type = "desert"
        self.resource = None
        self.number = None
        self.vertices = []      # 6 vertex ids in corner order
        self.edges = []         # 6 edge ids, edge k joins corner k and k+1
        self.x = 0.0
        self.y = 0.0

    def to_dict(self):
        return {
            "id": self.id,
            "type": self.type,
            "number": self.number,
            "resource": self.resource,
            "vertices": list(self.vertices),
            "edges": list(self.edges),
            "x": round(self.x, 4),
            "y": round(self.y, 4),
        }


class Vertex:
    __slots__ = ("id", "key", "neighbors", "tiles", "edges", "building", "x", "y")

    def __init__(self, vid, key):
        self.id = vid
        self.key = key
        self.neighbors = []     # adjacent vertices (share an edge)
        self.tiles = []         # adjacent tiles
        self.edges = []         # incident edges
        self.building = None    # {"type": "settlement"|"city", "owner": pid}
        self.x, self.y = key_to_xy(key)

    def to_dict(self):
        return {
            "id": self.id,
            "x": round(self.x, 4),
            "y": round(self.y, 4),
            "neighbors": list(self.neighbors),
            "tiles": list(self.tiles),
            "building": dict(self.building) if self.building else None,
        }


class Edge:
    __slots__ = ("id", "a", "b", "weight", "owner", "tiles", "x", "y")

    def __init__(self, eid, a, b):
        self.id = eid
        self.a = a
        self.b = b
        self.weight = 1
        self.owner = None       # player id or None
        self.tiles = []         # 1 (border) or 2 tiles
        self.x = 0.0
        self.y = 0.0

    def to_dict(self):
        return {
            "id": self.id,
            "a": self.a,
            "b": self.b,
            "weight": self.weight,
            "owner": self.owner,
            "x": round(self.x, 4),
            "y": round(self.y, 4),
        }


class Board:
    __slots__ = ("tiles", "vertices", "edges", "coord_index", "edge_index", "robber_tile")

    def __init__(self):
        self.tiles = []
        self.vertices = []
        self.edges = []
        self.coord_index = HashTable(64)   # (u, v2) -> vertex id
        self.edge_index = HashTable(128)   # (min, max) -> edge id
        self.robber_tile = -1

    # ------------------------------------------------------------------ #
    def vertex_between(self, a: int, b: int):
        if a > b:
            a, b = b, a
        return self.edge_index.get((a, b))

    def vertices_with_number(self, number: int):
        return [t for t in self.tiles if t.number == number]

    def to_dict(self):
        return {
            "tiles": [t.to_dict() for t in self.tiles],
            "vertices": [v.to_dict() for v in self.vertices],
            "edges": [e.to_dict() for e in self.edges],
            "robberTile": self.robber_tile,
        }


def build_board(rng) -> Board:
    board = Board()

    # ---- 1. tiles ---------------------------------------------------- #
    type_pool = []
    for tile_type in TILE_TYPES:
        type_pool.extend([tile_type] * TILE_SUPPLY[tile_type])
    rng.shuffle(type_pool)

    coords = board.coord_index
    edge_index = board.edge_index
    pending_edges = []  # (vertex_a, vertex_b, tile_id)

    tile_cursor = 0
    for r in range(-2, 3):
        q_min = max(-2, -2 - r)
        q_max = min(2, 2 - r)
        for q in range(q_min, q_max + 1):
            tile = Tile(len(board.tiles), q, r)
            tile.type = type_pool[tile_cursor]
            tile_cursor += 1
            tile.resource = TILE_RESOURCE[tile.type]
            tile.x, tile.y = key_to_xy((2 * q + r, 3 * r))

            keys = corner_keys(q, r)
            for k in range(6):
                key = keys[k]
                vid = coords.get(key)
                if vid is None:
                    vid = len(board.vertices)
                    coords.put(key, vid)
                    board.vertices.append(Vertex(vid, key))
                tile.vertices.append(vid)

            for k in range(6):
                a = tile.vertices[k]
                b = tile.vertices[(k + 1) % 6]
                lo, hi = (a, b) if a < b else (b, a)
                eid = edge_index.get((lo, hi))
                if eid is None:
                    eid = len(board.edges)
                    edge_index.put((lo, hi), eid)
                    board.edges.append(Edge(eid, lo, hi))
                tile.edges.append(eid)
                pending_edges.append((a, b, tile.id))

            board.tiles.append(tile)

    # ---- 2. vertex / edge adjacency ---------------------------------- #
    for edge in board.edges:
        board.vertices[edge.a].edges.append(edge.id)
        board.vertices[edge.b].edges.append(edge.id)
        if edge.b not in board.vertices[edge.a].neighbors:
            board.vertices[edge.a].neighbors.append(edge.b)
        if edge.a not in board.vertices[edge.b].neighbors:
            board.vertices[edge.b].neighbors.append(edge.a)
        va, vb = board.vertices[edge.a], board.vertices[edge.b]
        edge.x = (va.x + vb.x) / 2.0
        edge.y = (va.y + vb.y) / 2.0

    for a, b, tid in pending_edges:
        edge = board.edges[edge_index.require((a, b) if a < b else (b, a))]
        if tid not in edge.tiles:
            edge.tiles.append(tid)

    for tile in board.tiles:
        for vid in tile.vertices:
            if tile.id not in board.vertices[vid].tiles:
                board.vertices[vid].tiles.append(tile.id)

    # ---- 3. numbers --------------------------------------------------- #
    tokens = list(NUMBER_TOKENS)
    rng.shuffle(tokens)
    cursor = 0
    for tile in board.tiles:
        if tile.type == "desert":
            tile.number = None
            board.robber_tile = tile.id
        else:
            tile.number = tokens[cursor]
            cursor += 1

    # ---- 4. road build weights (1..3, identical for everybody) -------- #
    for edge in board.edges:
        edge.weight = rng.randint(1, 3)

    return board


def board_stats(board: Board) -> dict:
    """Used by the self tests."""
    degree = [len(v.edges) for v in board.vertices]
    return {
        "tiles": len(board.tiles),
        "vertices": len(board.vertices),
        "edges": len(board.edges),
        "max_degree": max(degree),
        "min_degree": min(degree),
        "tiles_per_edge_max": max(len(e.tiles) for e in board.edges),
        "euler": len(board.vertices) - len(board.edges) + (len(board.tiles) + 1),
    }
