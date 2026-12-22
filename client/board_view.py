"""Tkinter canvas that draws the Catan board from a server state."""

import math
import tkinter as tk

from core.constants import TILE_COLORS, TILE_FA


def _dist_point_segment(px, py, ax, ay, bx, by):
    dx, dy = bx - ax, by - ay
    if dx == 0 and dy == 0:
        return math.hypot(px - ax, py - ay)
    t = ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy)
    t = max(0.0, min(1.0, t))
    cx, cy = ax + t * dx, ay + t * dy
    return math.hypot(px - cx, py - cy)


def _point_in_polygon(px, py, points):
    inside = False
    n = len(points)
    j = n - 1
    for i in range(n):
        xi, yi = points[i]
        xj, yj = points[j]
        if ((yi > py) != (yj > py)) and px < (xj - xi) * (py - yi) / (yj - yi) + xi:
            inside = not inside
        j = i
    return inside


class BoardView(tk.Canvas):
    def __init__(self, master, **kwargs):
        kwargs.setdefault("background", "#1e6091")
        kwargs.setdefault("highlightthickness", 0)
        super().__init__(master, **kwargs)
        self.state = None
        self.scale = 60.0
        self.cx = 0.0
        self.cy = 0.0
        self.highlight = {"vertices": [], "edges": [], "route": []}
        self.selected_vertex = None

    # ------------------------------------------------------------------ #
    # geometry
    # ------------------------------------------------------------------ #
    def _board(self):
        return self.state.get("board") if self.state else None

    def _compute_view(self, width, height):
        board = self._board()
        if not board:
            return
        xs = [v["x"] for v in board["vertices"]]
        ys = [v["y"] for v in board["vertices"]]
        min_x, max_x = min(xs), max(xs)
        min_y, max_y = min(ys), max(ys)
        pad = 0.55  # world units of padding around the outer vertices
        world_w = (max_x - min_x) + 2 * pad
        world_h = (max_y - min_y) + 2 * pad
        self.scale = min(width / world_w, height / world_h) * 0.92
        self.cx = (min_x + max_x) / 2.0
        self.cy = (min_y + max_y) / 2.0

    def _to_screen(self, x, y):
        w = max(1, self.winfo_width())
        h = max(1, self.winfo_height())
        return w / 2.0 + (x - self.cx) * self.scale, h / 2.0 - (y - self.cy) * self.scale

    def _to_world(self, sx, sy):
        w = max(1, self.winfo_width())
        h = max(1, self.winfo_height())
        return self.cx + (sx - w / 2.0) / self.scale, self.cy - (sy - h / 2.0) / self.scale

    # ------------------------------------------------------------------ #
    # rendering
    # ------------------------------------------------------------------ #
    def render(self, state, highlight=None, selected_vertex=None):
        self.state = state
        self.highlight = highlight or {"vertices": [], "edges": [], "route": []}
        self.selected_vertex = selected_vertex
        self.redraw()

    def redraw(self):
        self.delete("all")
        board = self._board()
        if not board:
            w = max(1, self.winfo_width())
            h = max(1, self.winfo_height())
            self.create_text(w / 2, h / 2, text="در انتظار شروع بازی…",
                             fill="white", font=("Segoe UI", 16))
            return
        width = max(1, self.winfo_width())
        height = max(1, self.winfo_height())
        self._compute_view(width, height)

        R = self.scale
        vertices = board["vertices"]
        screen_v = [self._to_screen(v["x"], v["y"]) for v in vertices]

        # ---- tiles ------------------------------------------------- #
        for tile in board["tiles"]:
            corners = [screen_v[vid] for vid in tile["vertices"]]
            flat = [coord for point in corners for coord in point]
            self.create_polygon(flat, fill=TILE_COLORS.get(tile["type"], "#888888"),
                                outline="#0b2545", width=2)
            self.create_text(
                sum(p[0] for p in corners) / 6.0,
                sum(p[1] for p in corners) / 6.0 + R * 0.36,
                text=TILE_FA.get(tile["type"], tile["type"]),
                fill="#0b1a2a", font=("Tahoma", max(7, int(R * 0.12))))

        # ---- number tokens & robber -------------------------------- #
        for tile in board["tiles"]:
            tx, ty = self._to_screen(tile["x"], tile["y"])
            if tile.get("number") is not None:
                r = R * 0.21
                hot = tile["number"] in (6, 8)
                self.create_oval(tx - r, ty - r, tx + r, ty + r,
                                 fill="#f6e7c1", outline="#4a3b23", width=2)
                self.create_text(tx, ty, text=str(tile["number"]),
                                 fill="#b3261e" if hot else "#1b1b1b",
                                 font=("Tahoma", max(8, int(R * 0.24)), "bold"))
            if tile["id"] == board.get("robberTile"):
                rx, ry = tx + R * 0.42, ty - R * 0.33
                rr = R * 0.19
                self.create_oval(rx - rr, ry - rr, rx + rr, ry + rr,
                                 fill="#111111", outline="#f8f9fa", width=2)
                self.create_text(rx, ry, text="", fill="white")
            if tile["id"] in self.highlight.get("tiles", []):
                self._dashed_polygon([screen_v[vid] for vid in tile["vertices"]],
                                     "#ffe066", 4)

        # ---- edges (roads) ----------------------------------------- */
        route_edges = set(self.highlight.get("route", []))
        for edge in board["edges"]:
            ax, ay = screen_v[edge["a"]]
            bx, by = screen_v[edge["b"]]
            if edge["owner"] is not None:
                color = self._player_color(edge["owner"])
                self.create_line(ax, ay, bx, by, fill=color,
                                 width=max(4, int(R * 0.13)), capstyle=tk.ROUND)
                self.create_line(ax, ay, bx, by, fill="#000000",
                                 width=1, capstyle=tk.ROUND, dash=(1, 6))
            if edge["id"] in route_edges:
                self.create_line(ax, ay, bx, by, fill="#00e5ff",
                                 width=max(3, int(R * 0.08)), dash=(6, 4))
            if edge["id"] in self.highlight.get("edges", []):
                self.create_line(ax, ay, bx, by, fill="#ffe066",
                                 width=max(3, int(R * 0.09)), dash=(5, 3))

        # ---- vertices (buildings) ---------------------------------- #
        for vertex in vertices:
            building = vertex.get("building")
            sx, sy = screen_v[vertex["id"]]
            if vertex["id"] in self.highlight.get("vertices", []):
                r = R * 0.2
                self.create_oval(sx - r, sy - r, sx + r, sy + r,
                                 outline="#ffe066", width=3)
            if building:
                color = self._player_color(building["owner"])
                self._draw_building(sx, sy, color, building["type"], R)
            if self.selected_vertex == vertex["id"]:
                r = R * 0.24
                self.create_oval(sx - r, sy - r, sx + r, sy + r,
                                 outline="#ffffff", width=3)

        # ---- labels for edge weights? (tooltip-like hint) ---------- #
        if self.highlight.get("edge_labels"):
            for eid, label in self.highlight["edge_labels"].items():
                edge = board["edges"][eid]
                ax, ay = screen_v[edge["a"]]
                bx, by = screen_v[edge["b"]]
                mx, my = (ax + bx) / 2.0, (ay + by) / 2.0
                self.create_text(mx, my, text=str(label), fill="#ffe066",
                                 font=("Tahoma", max(7, int(R * 0.15)), "bold"))

    def _draw_building(self, sx, sy, color, building_type, R):
        if building_type == "settlement":
            pts = [(-0.19, 0.17), (-0.19, -0.02), (0.0, -0.21),
                   (0.19, -0.02), (0.19, 0.17)]
        else:
            pts = [(-0.27, 0.22), (-0.27, -0.03), (-0.09, -0.03),
                   (-0.09, -0.11), (0.08, -0.29), (0.25, -0.11),
                   (0.25, 0.22)]
        flat = []
        for px, py in pts:
            flat.extend((sx + px * R, sy + py * R))
        self.create_polygon(flat, fill=color, outline="#101010", width=2)

    def _dashed_polygon(self, corners, color, width):
        n = len(corners)
        for i in range(n):
            ax, ay = corners[i]
            bx, by = corners[(i + 1) % n]
            self.create_line(ax, ay, bx, by, fill=color, width=width, dash=(6, 4))

    def _player_color(self, pid):
        for player in (self.state or {}).get("players", []):
            if player["id"] == pid:
                return player.get("color", "#ffffff")
        return "#ffffff"

    # ------------------------------------------------------------------ #
    # hit testing (screen coords -> board ids)
    # ------------------------------------------------------------------ #
    def nearest_vertex(self, sx, sy, max_pixels=20):
        board = self._board()
        if not board:
            return None
        best, best_d = None, max_pixels
        for vertex in board["vertices"]:
            vx, vy = self._to_screen(vertex["x"], vertex["y"])
            d = math.hypot(sx - vx, sy - vy)
            if d < best_d:
                best, best_d = vertex["id"], d
        return best

    def nearest_edge(self, sx, sy, max_pixels=14):
        board = self._board()
        if not board:
            return None
        vertices = board["vertices"]
        best, best_d = None, max_pixels
        for edge in board["edges"]:
            va = vertices[edge["a"]]
            vb = vertices[edge["b"]]
            ax, ay = self._to_screen(va["x"], va["y"])
            bx, by = self._to_screen(vb["x"], vb["y"])
            d = _dist_point_segment(sx, sy, ax, ay, bx, by)
            if d < best_d:
                best, best_d = edge["id"], d
        return best

    def tile_at(self, sx, sy, max_pixels=12):
        board = self._board()
        if not board:
            return None
        vertices = board["vertices"]
        screen_v = [self._to_screen(v["x"], v["y"]) for v in vertices]
        for tile in board["tiles"]:
            corners = [screen_v[vid] for vid in tile["vertices"]]
            if _point_in_polygon(sx, sy, corners):
                return tile["id"]
        # fallback: closest tile centre
        best, best_d = None, 10 ** 9
        for tile in board["tiles"]:
            tx, ty = self._to_screen(tile["x"], tile["y"])
            d = math.hypot(sx - tx, sy - ty)
            if d < best_d:
                best, best_d = tile["id"], d
        if best_d <= self.scale * 0.9:
            return best
        return None
