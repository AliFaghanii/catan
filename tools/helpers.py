"""Tiny helper used by the smoke test and the bot client: pick legal moves."""

from core.constants import ACTION, SETUP_FORWARD, SETUP_REVERSE


def free_setup_choice(game, pid):
    board = game.board
    for vertex in board.vertices:
        if not game._vertex_free_for_settlement(vertex.id):
            continue
        for eid in vertex.edges:
            if board.edges[eid].owner is None:
                return vertex.id, eid
    return None


def legal_road(game, pid):
    board = game.board
    for edge in board.edges:
        if edge.owner is None and game._road_connected(pid, edge):
            return edge.id
    return None


def legal_settlement(game, pid):
    board = game.board
    for vertex in board.vertices:
        if (game._vertex_free_for_settlement(vertex.id)
                and game._vertex_has_own_road(pid, vertex.id)):
            return vertex.id
    return None


def legal_city(game, pid):
    for vertex in game.board.vertices:
        building = vertex.building
        if building and building["owner"] == pid and building["type"] == "settlement":
            return vertex.id
    return None


def do_setup(game, pid):
    choice = free_setup_choice(game, pid)
    if choice is None:
        return False
    ok, _ = game.handle(pid, "PLACE_INITIAL",
                        {"vertexId": choice[0], "edgeId": choice[1]})
    return ok
